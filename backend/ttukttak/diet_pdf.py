"""용량 줄이기 (diet) for PDF - the `pdf_compress` action: pdf.py's rounds with three changes.

  1. A PDF that is already under the limit only gets the gentle rounds (lossless clean-up,
     200 dpi / q80, 150 dpi / q75) and only when that saves 10 %; pdf.compress_file() walks on
     down to 72 dpi / q40 in search of those 10 %.
  2. A PDF without pictures to resample (text, vector drawings) is recognised after the first
     round instead of after seven (26 s for nothing on the 12 MB fixture), and nothing is
     written when under 3 % would be saved.
  3. options["flatten"] = True: every page becomes one JPEG picture (150 -> 72 dpi). Smaller
     for vector-heavy pages, but the text can no longer be selected or searched - only ever
     on request (a second button), never silently.
"""

from __future__ import annotations

import sys

from . import config, paths, pdf
from .config import AlreadySmall, UserError
from .diet_image import leave_small_document

GENTLE = ((200, 80), (150, 75))
FLATTEN = ((150, 75), (120, 68), (100, 60), (85, 50), (72, 42))
MIN_GAIN = 0.10
WORTH_WRITING = 0.97


def _picture_bytes(doc) -> tuple[int, int]:
    """(number of raster pictures, bytes they take) - xref streams, each counted once."""
    seen: set[int] = set()
    total = 0
    for page in doc:
        for img in page.get_images(full=True):
            xref = img[0]
            if xref in seen:
                continue
            seen.add(xref)
            try:
                total += int(doc.xref_get_key(xref, "Length")[1])
            except Exception:
                pass
    return len(seen), total


def _signed(doc) -> bool:
    """True if the PDF carries a real signature (a signature value with a /ByteRange).

    An empty "sign here" box of a form sets /SigFlags too but can be shrunk, and a signed
    file may come without /SigFlags, so the flag alone is not asked.
    """
    try:
        for xref in range(1, doc.xref_length()):
            if doc.xref_get_key(xref, "ByteRange")[0] != "null":
                return True
        return False
    except Exception:
        return doc.get_sigflags() > 0


def _flatten(src: str, dpi: int, quality: int) -> bytes:
    import pymupdf

    doc = pdf._open(src)
    out = pymupdf.open()
    try:
        for page in doc:
            zoom = dpi / 72.0
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False, colorspace=pymupdf.csRGB)
            new = out.new_page(width=page.rect.width, height=page.rect.height)
            new.insert_image(new.rect, stream=pix.tobytes("jpeg", jpg_quality=quality))
        return out.tobytes(garbage=4, deflate=True, use_objstms=1)
    finally:
        out.close()
        doc.close()


def diet_pdf(src: str, options: dict, report) -> dict:
    """Per-file handler: '{이름}_압축.pdf' next to the source."""
    options = options if isinstance(options, dict) else {}
    try:
        target = int(options.get("target_bytes") or config.TARGET)
    except (TypeError, ValueError):
        target = config.TARGET
    size0 = paths.file_size(src)
    report(5, "PDF 여는 중")
    leave_small_document(size0)
    doc = pdf._open(src)
    try:
        if _signed(doc):                # any rewrite breaks the signature (same rule as diet_ooxml)
            raise UserError("전자 서명이 들어 있는 PDF라 줄이지 않았어요")
        n_pics, pic_bytes = _picture_bytes(doc)
        n_pages = doc.page_count
    finally:
        doc.close()
    under = size0 <= target
    flatten = bool(options.get("flatten"))
    if flatten:
        steps = FLATTEN
    else:
        steps = ((None, None),) + ((GENTLE if under else pdf.ROUNDS) if n_pics else ())
    best: tuple[int, bytes, int | None] | None = None
    last_lossy = None
    for i, (dpi, quality) in enumerate(steps):
        report(10 + 80 * i // len(steps), "쪽을 그림으로 바꾸는 중" if flatten else "용량 줄이는 중")
        try:
            data = _flatten(src, dpi, quality) if flatten else pdf._round(src, dpi, quality)
        except UserError:
            raise
        except Exception as e:
            print(f"[pdf] diet round dpi={dpi} failed: {e!r}", file=sys.stderr)
            continue
        print(f"[pdf] diet round dpi={dpi} q={quality}: {len(data)} bytes", file=sys.stderr)
        if best is None or len(data) < best[0]:
            best = (len(data), data, dpi)
        if len(data) <= (size0 * (1 - MIN_GAIN) if under else target):
            break
        if dpi and not flatten:
            if last_lossy is not None and len(data) >= last_lossy * 0.995:
                break                   # nothing left that a lower resolution would shrink
            last_lossy = len(data)
    if best is None:
        raise UserError("PDF를 줄이지 못했어요")
    size, data, dpi = best
    if under and size > size0 * (1 - MIN_GAIN):
        raise AlreadySmall(f"이미 작아서 그대로 뒀어요 ({paths.human_size(size0)})")
    if size > size0 * WORTH_WRITING:
        if pic_bytes < size0 * 0.2:
            raise UserError(f"그림이 거의 없는 PDF라 더 줄이지 못했어요 ({paths.human_size(size0)})")
        raise UserError(f"이미 충분히 눌러 담긴 PDF라 더 줄이지 못했어요 ({paths.human_size(size0)})")
    report(94, "저장하는 중")
    dest = paths.write_bytes(paths.output_path(src, "_압축", ".pdf"), data)
    detail = f"{paths.human_size(size0)} → {paths.human_size(size)}"
    if flatten:
        detail += f" ({n_pages}쪽을 그림으로 바꿨어요. 글자 선택은 안 돼요)"
    if size > target:
        detail += f" (더는 못 줄였어요, 목표 {paths.human_size(target)})"
    return {"outputs": [str(dest)], "detail": detail}
