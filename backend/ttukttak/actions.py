"""Action registry and the `run` dispatcher.

Per-file handlers:  fn(src, options, report) -> {"outputs": [...], "detail": str}
Merge handlers:     fn(files, options, report) -> same, one result for all files
`report(pct, msg)` sends a progress event. Expected failures raise UserError
with a short Korean message; anything else is logged and reported generically.
AlreadySmall ("nothing worth doing") is no failure: it becomes a result without
outputs, marked `unchanged`.
Heavy modules are imported on first use so the worker starts fast.
"""

from __future__ import annotations

import importlib
import os
import sys
import traceback
from typing import Callable

from . import config
from .config import ACTIONS, MERGE_ACTIONS, AlreadySmall, UserError

# action -> (module, function)
_HANDLERS = {
    "cutout": ("cutout", "cutout"),
    "face_blur": ("faces", "face_blur"),
    "upscale": ("upscale", "upscale"),
    "to_jpg": ("convert", "to_jpg"),
    "images_to_pdf": ("convert", "images_to_pdf"),
    "hwp_to_pdf": ("hwp", "hwp_to_pdf"),
    "hwp_slim": ("diet_hwp", "diet_hwp"),          # the names of 0.2, the diet logic of 0.3
    "office_to_pdf": ("office", "office_to_pdf"),
    "pdf_compress": ("diet_pdf", "diet_pdf"),
    "pdf_merge": ("pdf", "pdf_merge"),
    "pdf_to_images": ("pdf", "pdf_to_images"),
    "diet": ("diet_image", "diet"),
    "coloring": ("coloring", "coloring"),
    "mural": ("mural", "mural"),
}

# which kinds of file an action accepts (checked before the handler runs)
_ACCEPTS = {
    "cutout": {"image"}, "face_blur": {"image"}, "upscale": {"image"}, "to_jpg": {"image"},
    "images_to_pdf": {"image"}, "hwp_to_pdf": {"hwp"}, "hwp_slim": {"hwp"},
    "office_to_pdf": {"office"}, "pdf_compress": {"pdf"}, "pdf_to_images": {"pdf"},
    "pdf_merge": {"pdf", "image"},      # photos and PDFs go into one PDF together
    "diet": {"image", "office"},        # office: pptx / docx / xlsx (old formats get a hint)
    "coloring": {"image"}, "mural": {"image"},
}

Emit = Callable[[dict], None]


def _handler(action: str):
    module, name = _HANDLERS[action]
    return getattr(importlib.import_module(f"{__package__}.{module}"), name)


def _check(action: str, path: str) -> None:
    if not os.path.isfile(path):
        raise UserError("파일을 찾을 수 없어요")
    if config.kind_of(path) not in _ACCEPTS[action]:
        raise UserError("이 작업을 할 수 없는 파일이에요")


def _friendly(e: BaseException) -> str:
    if isinstance(e, UserError):
        return str(e)
    if isinstance(e, MemoryError):
        return "메모리가 부족해요. 다른 프로그램을 닫고 다시 해 주세요"
    if isinstance(e, OSError) and (getattr(e, "winerror", None) == 112 or e.errno == 28):
        return "디스크에 남은 공간이 없어요"
    if isinstance(e, PermissionError):
        return "파일을 쓸 수 없어요. 다른 프로그램에서 열려 있는지 확인해 주세요"
    return "처리하지 못했어요"


def run(action: str, files: list[str], options: dict, emit: Emit,
        should_stop: Callable[[], bool] = lambda: False) -> dict:
    """Execute one `run` request. Emits progress / result / error events (without id);
    returns the closing summary {"ok", "done", "count", "errors", "unchanged"}."""
    from . import planner

    if action not in _HANDLERS:
        return {"ok": False, "done": True, "count": 0, "errors": 0,
                "error": "모르는 작업이에요"}
    actor = ACTIONS[action][0]
    files = [f for f in files if isinstance(f, str) and f]
    options = options if isinstance(options, dict) else {}
    total = len(files)
    label = config.label_for(action, total)     # one picture: "PDF로 만들기"
    count = errors = unchanged = 0

    def result_event(file, sources, res) -> dict:
        return {"event": "result", "file": file, "sources": sources, "outputs": res["outputs"],
                "action": action, "actor": actor, "label": label, "detail": res.get("detail", ""),
                "alternatives": planner.alternatives_after(action, files, file)}

    def left_alone(file, sources, e: AlreadySmall) -> None:
        """Nothing was written and nothing went wrong: a result with `unchanged`."""
        nonlocal unchanged
        unchanged += 1
        ev = result_event(file, sources, {"outputs": [], "detail": str(e)})
        emit({**ev, "ok": True, "unchanged": True})

    def fail(file, e: BaseException) -> None:
        nonlocal errors
        errors += 1
        if not isinstance(e, UserError):
            # the log may be sent to somebody for help: the kind of file and of error, never
            # its name (print_exc would end with the message, which names the path for OSError)
            kind = os.path.splitext(file)[1].lower() if file else "(merge)"
            print(f"[run] {action} {kind!r}: {type(e).__name__}", file=sys.stderr)
            traceback.print_tb(e.__traceback__, file=sys.stderr)
        emit({"event": "error", "file": file, "message": _friendly(e)})

    try:
        if action in MERGE_ACTIONS:
            def report(pct: int, msg: str) -> None:
                emit({"event": "progress", "file": None, "index": 0, "total": 1,
                      "pct": int(max(0, min(100, pct))), "msg": msg})
            try:
                if not files:
                    raise UserError("파일이 없어요")
                for f in files:
                    try:
                        _check(action, f)
                    except UserError as e:
                        raise UserError(f"‘{os.path.basename(f)}’: {e}")
                res = _handler(action)(files, options, report)
                emit(result_event(None, files, res))
                count += 1
            except AlreadySmall as e:
                left_alone(None, files, e)
            except Exception as e:
                fail(None, e)
        else:
            for index, f in enumerate(files):
                if should_stop():
                    break

                def report(pct: int, msg: str, _f=f, _i=index) -> None:
                    emit({"event": "progress", "file": _f, "index": _i, "total": total,
                          "pct": int(max(0, min(100, pct))), "msg": msg})
                try:
                    _check(action, f)
                    res = _handler(action)(f, options, report)
                    emit(result_event(f, [f], res))
                    count += 1
                except AlreadySmall as e:
                    left_alone(f, [f], e)
                except Exception as e:
                    fail(f, e)
    finally:
        _after_run(action)
    return {"ok": True, "done": True, "count": count, "errors": errors, "unchanged": unchanged}


def _after_run(action: str) -> None:
    if action == "office_to_pdf":
        try:
            from . import office

            office.after_run()
        except Exception as e:
            print(f"[run] office cleanup: {e!r}", file=sys.stderr)


def idle_tick() -> None:
    """Called now and then by the worker while nothing is running."""
    for name, fn in (("hwp", "idle_tick"), ("models", "release_idle")):
        mod = sys.modules.get(f"{__package__}.{name}")
        if mod is not None:
            try:
                getattr(mod, fn)()
            except Exception as e:
                print(f"[idle] {name}: {e!r}", file=sys.stderr)


def shutdown() -> None:
    """Close every COM application we started (must run in the worker thread)."""
    for name in ("hwp", "office"):
        mod = sys.modules.get(f"{__package__}.{name}")
        if mod is not None:
            try:
                mod.shutdown()
            except Exception as e:
                print(f"[shutdown] {name}: {e!r}", file=sys.stderr)
