"""몽당분필 뚝딱 - processing worker (JSON Lines over stdin/stdout). See PROTOCOL.md.

    python -X utf8 -u backend\\worker.py

Threads:
  main    reads requests; answers `ping`; hands `plan` and `run` on
  plan    loads the heavy libraries, then answers `plan` requests
          (does not wait for a running `run`; only while MuPDF rewrites a PDF,
          which keeps the interpreter lock, the answer comes when that call returns)
  run     executes `run` requests one at a time, in order; owns all COM objects
stdout carries JSON only. Everything else (logs, library chatter) goes to stderr.
"""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time

# --- claim stdout for JSON before anything can print to it ------------------
_json_fd = os.dup(1)
os.dup2(2, 1)                      # C-level writes to fd 1 now land on stderr
_json_out = os.fdopen(_json_fd, "wb", buffering=0)
sys.stdout = sys.stderr            # Python-level print() too
_out_lock = threading.Lock()

# Keep byte-code caches off the (possibly cloud-synced) project folder.
sys.pycache_prefix = os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "mdbf-ttukttak", "pycache")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ttukttak import VERSION  # noqa: E402  (light import: no heavy libraries yet)


def send(obj: dict) -> None:
    try:
        line = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:     # odd file names (lone surrogates)
        line = json.dumps(obj, ensure_ascii=True).encode("ascii")
    with _out_lock:
        try:
            _json_out.write(line + b"\n")
        except OSError:
            pass                   # the app went away; nothing left to tell


def log(*args) -> None:
    print("[worker]", *args, file=sys.stderr, flush=True)


_plan_q: "queue.Queue[dict | None]" = queue.Queue()
_run_q: "queue.Queue[dict | None]" = queue.Queue()
_stopping = threading.Event()
# The heavy libraries (numpy, OpenCV, Pillow) are imported once, by the plan
# thread, right after `ready`. The run thread waits for this flag before its
# first job, so two threads never import them at the same time.
_imports_ready = threading.Event()
IDLE_TICK_S = 10.0
SHUTDOWN_GRACE_S = 25.0


def plan_loop() -> None:
    warm_up()
    while True:
        req = _plan_q.get()
        if req is None:
            return
        rid = req.get("id")
        try:
            from ttukttak import planner

            paths = req.get("paths")
            if not isinstance(paths, list):
                raise ValueError("paths must be a list")
            # intent: what the teacher already picked (dropped on a character), config.INTENTS.
            # hint / merge_many are on unless the app says false.
            intent = req.get("intent")
            intent = intent if isinstance(intent, str) else None
            hint = req.get("hint") is not False
            merge_many = req.get("merge_many") is not False
            t0 = time.time()
            result = planner.plan(paths, intent=intent, hint=hint, merge_many=merge_many)
            log(f"plan {rid}: {len(paths)} path(s), intent={intent} hint={hint} "
                f"merge_many={merge_many} -> {[g['action'] for g in result['groups']]} "
                f"in {time.time() - t0:.2f}s")
            send({"id": rid, **result})
        except Exception as e:
            log(f"plan {rid} failed: {e!r}")
            send({"id": rid, "ok": False, "error": "무엇을 할지 정하지 못했어요"})


def run_loop() -> None:
    from ttukttak import actions

    while True:
        try:
            req = _run_q.get(timeout=IDLE_TICK_S)
        except queue.Empty:
            actions.idle_tick()    # close an idle 한글, free idle models
            continue
        if req is None:
            break
        _imports_ready.wait()
        rid = req.get("id")
        if _stopping.is_set():
            send({"id": rid, "ok": False, "done": True, "count": 0, "errors": 0,
                  "error": "종료하는 중이에요"})
            continue
        files = req.get("files")
        t0 = time.time()
        try:
            summary = actions.run(str(req.get("action")), files if isinstance(files, list) else [],
                                  req.get("options") or {},
                                  lambda ev: send({"id": rid, **ev}), _stopping.is_set)
        except Exception as e:     # the dispatcher itself must never take the worker down
            log(f"run {rid} crashed: {e!r}")
            summary = {"ok": False, "done": True, "count": 0, "errors": 0,
                       "error": "처리하지 못했어요"}
        log(f"run {rid} {req.get('action')}: {summary} in {time.time() - t0:.1f}s")
        send({"id": rid, **summary})
    actions.shutdown()             # COM objects are closed by the thread that owns them


def warm_up() -> None:
    """Right after `ready`: tidy up and load the heavy libraries once, in one thread."""
    try:
        from ttukttak import comutil, paths

        comutil.reap_leftovers()
        paths.clean_temp_dir()
        t0 = time.time()
        import numpy  # noqa: F401
        import cv2  # noqa: F401
        import PIL.Image  # noqa: F401
        from ttukttak import actions, planner  # noqa: F401
        log(f"libraries loaded in {time.time() - t0:.2f}s")
    except Exception as e:
        log(f"warm-up: {e!r}")
    finally:
        _imports_ready.set()


def stdin_lines():
    """Yield request lines from stdin without ever blocking inside a pipe read.

    On Windows, while one thread sits in a blocking ReadFile on the stdin pipe,
    other threads hang as soon as they load a DLL whose C runtime probes the
    standard handles - `import numpy` in the plan thread simply never returned
    until the next request arrived. So we poll the pipe and only read what is
    already there.
    """
    fd = sys.stdin.fileno()
    kernel32 = handle = None
    try:
        import ctypes
        import msvcrt
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        kernel32.GetFileType.argtypes = [wintypes.HANDLE]
        kernel32.PeekNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                           ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD),
                                           ctypes.c_void_p]
        handle = msvcrt.get_osfhandle(fd)
        if kernel32.GetFileType(handle) != 3:          # FILE_TYPE_PIPE
            kernel32 = None
    except Exception:
        kernel32 = None
    if kernel32 is None:                               # console or file: plain reads are fine
        yield from sys.stdin.buffer
        return

    available = wintypes.DWORD(0)
    pending = b""
    while True:
        if not kernel32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(available), None):
            break                                      # pipe closed: the app is gone
        if available.value == 0:
            time.sleep(0.02)
            continue
        chunk = os.read(fd, min(available.value, 1 << 16))
        if not chunk:
            break
        pending += chunk
        while b"\n" in pending:
            line, pending = pending.split(b"\n", 1)
            yield line
    if pending.strip():
        yield pending


def main() -> None:
    send({"event": "ready", "version": VERSION})
    plan_thread = threading.Thread(target=plan_loop, name="plan", daemon=True)
    run_thread = threading.Thread(target=run_loop, name="run", daemon=True)
    plan_thread.start()
    run_thread.start()

    shutdown_id = None
    asked = False
    for raw in stdin_lines():
        line = raw.decode("utf-8-sig", errors="replace").strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            if not isinstance(req, dict):
                raise ValueError("not an object")
        except ValueError as e:
            log(f"bad request line: {e}")
            send({"ok": False, "error": "요청을 읽을 수 없어요"})
            continue
        cmd = req.get("cmd")
        if cmd == "ping":
            send({"id": req.get("id"), "ok": True})
        elif cmd == "plan":
            _plan_q.put(req)
        elif cmd == "run":
            _run_q.put(req)
        elif cmd == "shutdown":
            shutdown_id, asked = req.get("id"), True
            break
        else:
            send({"id": req.get("id"), "ok": False, "error": "모르는 명령이에요"})

    # shutdown request or the app closed our stdin: stop cleanly
    _stopping.set()
    _run_q.put(None)
    run_thread.join(SHUTDOWN_GRACE_S)
    if run_thread.is_alive():
        # 한글 dies with us (job object); a hidden Office left behind is removed
        # by the next worker start (pid file).
        log("run thread still busy - exiting anyway")
    if asked:
        send({"id": shutdown_id, "ok": True})
    try:
        _json_out.flush()
    except OSError:
        pass
    os._exit(0)


if __name__ == "__main__":
    main()
