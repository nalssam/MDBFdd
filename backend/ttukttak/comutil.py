"""Shared plumbing for COM automation of 한글 and MS Office.

* which processes did WE start (never touch anything else),
* a watchdog that closes unexpected dialogs of our hidden instance and, as a
  last resort, kills it when a call hangs,
* a job object (한글) and a pid file (한글 + Office) so hidden instances do not
  outlive the worker, even when the worker is killed.

All COM objects live in the single `run` worker thread (STA).
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from contextlib import contextmanager

import psutil

from . import config

_com_ready = threading.local()


def ensure_com() -> None:
    """CoInitialize once per thread."""
    if not getattr(_com_ready, "done", False):
        import pythoncom

        pythoncom.CoInitialize()
        _com_ready.done = True


# --- process bookkeeping ---------------------------------------------------
def pids_named(exe: str) -> set[int]:
    exe = exe.lower()
    found = set()
    for p in psutil.process_iter(["name"]):
        try:
            if (p.info["name"] or "").lower() == exe:
                found.add(p.pid)
        except (psutil.Error, OSError):
            pass
    return found


def pid_of_window(hwnd: int) -> int | None:
    try:
        import win32process

        return win32process.GetWindowThreadProcessId(int(hwnd))[1] or None
    except Exception:
        return None


def alive(pid: int | None) -> bool:
    try:
        return bool(pid) and psutil.pid_exists(pid) and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except (psutil.Error, OSError):
        return False


def kill_pid(pid: int | None, why: str = "") -> None:
    """Terminate a process WE started."""
    if not pid:
        return
    try:
        psutil.Process(pid).kill()
        print(f"[com] killed our process {pid} {why}", file=sys.stderr)
    except (psutil.Error, OSError):
        pass


def wait_gone(pid: int | None, seconds: float) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if not alive(pid):
            return True
        time.sleep(0.1)
    return not alive(pid)


# Job object: everything assigned to it is killed by Windows when the worker exits.
_job = None


def adopt(pid: int | None, tie_to_worker: bool = True) -> None:
    """Remember a process we started; with tie_to_worker also bind it to our lifetime.

    tie_to_worker=True puts it into a job object, so Windows kills it the
    moment the worker exits, however that happens (used for 한글, whose
    automation instance never receives the user's documents).
    """
    global _job
    if not pid:
        return
    if tie_to_worker:
        try:
            import win32api
            import win32con
            import win32job

            if _job is None:
                _job = win32job.CreateJobObject(None, "")
                info = win32job.QueryInformationJobObject(_job, win32job.JobObjectExtendedLimitInformation)
                info["BasicLimitInformation"]["LimitFlags"] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                win32job.SetInformationJobObject(_job, win32job.JobObjectExtendedLimitInformation, info)
            handle = win32api.OpenProcess(win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE,
                                          False, pid)
            win32job.AssignProcessToJobObject(_job, handle)
            win32api.CloseHandle(handle)
        except Exception as e:   # not fatal: the pid file below is the second safety net
            print(f"[com] could not put {pid} into the job object: {e!r}", file=sys.stderr)
    _remember(pid, hidden_only=not tie_to_worker)


def _pidfile() -> str:
    return str(config.local_app_dir() / "started-processes.json")


def _remember(pid: int, hidden_only: bool) -> None:
    try:
        me = psutil.Process()
        entries = _load_pidfile()
        entries.append({"pid": pid, "name": psutil.Process(pid).name(),
                        "created": psutil.Process(pid).create_time(),
                        "hidden_only": hidden_only,
                        "owner": me.pid, "owner_created": me.create_time()})
        with open(_pidfile(), "w", encoding="utf-8") as f:
            json.dump(entries, f)
    except (psutil.Error, OSError):
        pass


def forget(pid: int | None) -> None:
    try:
        entries = [e for e in _load_pidfile() if e.get("pid") != pid]
        with open(_pidfile(), "w", encoding="utf-8") as f:
            json.dump(entries, f)
    except OSError:
        pass


def _load_pidfile() -> list:
    try:
        with open(_pidfile(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def reap_leftovers() -> None:
    """At start-up: kill hidden instances a crashed earlier worker left behind.

    Only processes whose pid, name AND creation time match what we recorded,
    whose worker is gone, and - for Office - that still show no window (a
    visible one may hold a document the user opened in it).
    """
    entries = _load_pidfile()
    keep = []
    for e in entries:
        try:
            owner = psutil.Process(e["owner"])
            if abs(owner.create_time() - e["owner_created"]) < 1.0:
                keep.append(e)             # that worker is still running: not a leftover
                continue
        except (psutil.Error, OSError, KeyError):
            pass
        try:
            p = psutil.Process(e["pid"])
            if p.name() == e["name"] and abs(p.create_time() - e["created"]) < 1.0:
                if e.get("hidden_only") and _visible_windows(p.pid):
                    continue
                p.kill()
                print(f"[com] removed leftover {e['name']} {e['pid']}", file=sys.stderr)
        except (psutil.Error, OSError, KeyError):
            pass
    try:
        if keep:
            with open(_pidfile(), "w", encoding="utf-8") as f:
                json.dump(keep, f)
        elif entries:
            os.remove(_pidfile())
    except OSError:
        pass


# --- watchdog ----------------------------------------------------------------
def _visible_windows(pid: int) -> list[int]:
    import win32gui
    import win32process

    found: list[int] = []

    def each(hwnd, _):
        try:
            if win32gui.IsWindowVisible(hwnd) and win32process.GetWindowThreadProcessId(hwnd)[1] == pid:
                found.append(hwnd)
        except Exception:
            pass
        return True

    try:
        win32gui.EnumWindows(each, None)
    except Exception:
        pass
    return found


def describe_windows(pid: int) -> list[str]:
    import win32gui

    out = []
    for hwnd in _visible_windows(pid):
        try:
            out.append(f"{win32gui.GetClassName(hwnd)!r} {win32gui.GetWindowText(hwnd)!r}")
        except Exception:
            pass
    return out


def dismiss_dialogs(pid: int) -> list[str]:
    """Close every visible window of a hidden instance (they can only be prompts).

    Returns the titles of the windows that were closed.
    """
    import win32con
    import win32gui

    closed: list[str] = []
    for hwnd in _visible_windows(pid):
        try:
            title = win32gui.GetWindowText(hwnd)
            cls = win32gui.GetClassName(hwnd)
            # (the title can hold the document's name: the log only gets the kind of window)
            what = "password prompt" if ("암호" in title or "password" in title.lower()) else f"{len(title)} chars"
            print(f"[com] closing unexpected window of {pid}: {cls!r} ({what})", file=sys.stderr)
            if cls == "#32770":
                win32gui.PostMessage(hwnd, win32con.WM_COMMAND, win32con.IDCANCEL, 0)
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            closed.append(title)
        except Exception:
            pass
    return closed


class Watch:
    """State shared between a guarded COM call and the watchdog thread."""

    def __init__(self) -> None:
        self.timed_out = False
        self.dialogs: list[str] = []      # titles of pop-ups that were closed

    def asked_for_password(self) -> bool:
        return any("암호" in t or "password" in t.lower() for t in self.dialogs)


@contextmanager
def guard(pid: int | None, timeout: float, dismiss_after: float | None = None):
    """Run a blocking COM call under supervision.

    A helper thread kills the instance if the call takes longer than `timeout`
    seconds - the COM call then fails with an exception instead of hanging
    the worker. With `dismiss_after`, pop-up windows of the (hidden) instance
    that are still there after that many seconds are closed, e.g. a password
    prompt while opening a file.
    """
    watch = Watch()
    stop = threading.Event()

    def run() -> None:
        start = time.time()
        seen: set[str] = set()
        while not stop.wait(0.5):
            if not pid:
                continue
            now = time.time()
            if dismiss_after is not None and now - start >= dismiss_after:
                watch.dialogs.extend(dismiss_dialogs(pid))
            elif os.environ.get("TTUKTTAK_DEBUG_WINDOWS"):
                for w in describe_windows(pid):
                    if w not in seen:
                        seen.add(w)
                        print(f"[com] window while busy: {w}", file=sys.stderr)
            if now - start > timeout:
                watch.timed_out = True
                kill_pid(pid, "(call timed out)")
                return

    t = threading.Thread(target=run, daemon=True)
    t.start()
    try:
        yield watch
    finally:
        stop.set()
