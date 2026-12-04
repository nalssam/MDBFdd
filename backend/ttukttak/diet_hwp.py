"""용량 줄이기 (diet) for HWP / HWPX - the `hwp_slim` action: just the smaller document.

Through 한글 itself, with the ladder and the "already small" rule of the other diet handlers:
    * 한글's own "그림 용량 줄이기 > 모든 그림에 적용" (action PictureSaveAsAll, parameter set
      SaveAsImage: ResizeImage, DelCutting, SaveDpiX/Y) at 220 -> 150 -> 110 -> 96 -> 72 dpi,
      every step from the untouched copy, the first that fits is kept;
    * a document already under the limit only gets the 220 dpi step, and only when that
      saves 10 %;
    * the result must open again and have the same page count, otherwise it is dropped.
"[파일] - [모바일 최적화 문서로 저장]" (action FileSaveAsMobileOptimized) is NOT used: it turns
every picture into a 96 dpi PNG (bigger and coarser than the 220 dpi JPEG of the step above),
turns charts / 글맵시 / OLE / grouped objects into pictures, and always writes the HWP 5 binary
format, also for an .hwpx name (measured on 한글 2020).
An HWPX on a PC where 한글 cannot be used is made smaller in its zip (diet_hwpx.py); an HWP
needs 한글.
"""

from __future__ import annotations

import os
import sys

from . import config, hwp, paths
from .config import AlreadySmall, UserError
from .diet_image import leave_small_document

DPI_STEPS = (220, 150, 110, 96, 72)
MIN_GAIN = 0.10


def diet_hwp(src: str, options: dict, report) -> dict:
    """Per-file handler: '{이름}_압축.hwp|hwpx' next to the source."""
    options = options if isinstance(options, dict) else {}
    try:
        target = int(options.get("target_bytes") or config.TARGET)
    except (TypeError, ValueError):
        target = config.TARGET
    ext = os.path.splitext(src)[1].lower()
    fmt = "HWPX" if ext == ".hwpx" else "HWP"
    size0 = paths.file_size(src)
    report(3, "한글 문서 여는 중")
    hwp._precheck(src)
    leave_small_document(size0)
    s = hwp.session()
    try:
        s.ensure()
    except UserError:
        # no 한글 (or no security module): an HWPX can still be done in its zip
        if hwp._sniff(src) != "zip":
            raise
        from . import diet_hwpx

        print("[hwp] 한글 cannot be used, HWPX is made smaller in its zip", file=sys.stderr)
        return diet_hwpx.diet_hwpx_zip(src, options, report)
    staged, is_copy = hwp._stage(src)
    tmp_doc = str(paths.temp_path(ext, "diet"))
    best_doc = str(paths.temp_path(ext, "best"))
    try:
        s.open(staged)
        pages = s.page_count()
        s.close_document()
        under = size0 <= target
        steps = DPI_STEPS[:1] if under else DPI_STEPS
        best_size = best_dpi = None
        for i, dpi in enumerate(steps):
            report(15 + 65 * i // len(steps), "그림 용량 줄이는 중")
            s.open(staged)
            if not s.reduce_pictures(dpi):
                break
            s.save_as(tmp_doc, fmt)
            s.close_document()                       # releases the lock on tmp_doc
            size = paths.file_size(tmp_doc)
            print(f"[hwp] diet {dpi} dpi: {size} bytes", file=sys.stderr)
            if best_size is None or size < best_size:
                os.replace(tmp_doc, best_doc)
                best_size, best_dpi = size, dpi
            if size <= target:
                break
        s.close_document()
        if best_size is None:
            raise UserError("한글에서 그림을 줄이지 못했어요")
        if best_size > size0 * (1 - MIN_GAIN):
            if under:
                raise AlreadySmall(f"이미 작아서 그대로 뒀어요 ({paths.human_size(size0)})")
            raise UserError(f"그림을 줄여도 용량이 거의 그대로예요 ({paths.human_size(size0)})")
        report(85, "줄인 문서 확인하는 중")
        s.open(best_doc)
        same = s.page_count() == pages
        s.close_document()
        if not same:
            print("[hwp] diet copy has a different page count, dropped", file=sys.stderr)
            raise UserError("줄인 문서의 쪽수가 달라져서 버렸어요. 원본은 그대로예요")
        report(94, "저장하는 중")
        dest = paths.publish(best_doc, paths.output_path(src, "_압축", ext))
    finally:
        s.close_document()
        paths.remove_quiet(tmp_doc, best_doc, staged if is_copy else None)
    detail = f"{paths.human_size(size0)} → {paths.human_size(best_size)}"
    if best_size > target:
        detail += f" (더는 못 줄였어요, 목표 {paths.human_size(target)})"
    print(f"[hwp] diet {size0} -> {best_size} at {best_dpi} dpi", file=sys.stderr)
    return {"outputs": [str(dest)], "detail": detail}
