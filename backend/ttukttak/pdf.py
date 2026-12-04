"""PDF work with PyMuPDF: shrink to a size target, merge, pages to JPEG.

The `pdf_compress` action itself lives in diet_pdf.py; compress_file() here is what brings
a merged or converted PDF under the limit (fit.py).
"""

from __future__ import annotations

import os
import sys

from . import config, paths
from .config import UserError

# Compression rounds: (image dpi, JPEG quality). Each round starts again from
# the original file, so quality is only lost once. The last entry is the floor:
# below ~72 dpi / q40 scanned text stops being readable.
ROUNDS = ((200, 80), (150, 75), (120, 65), (100, 55), (85, 48), (72, 40))


def _open(path: str):
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)   # keep MuPDF chatter off the console
    try:
        doc = pymupdf.open(path)
    except FileNotFoundError:
        raise UserError("파일을 찾을 수 없어요")
    except Exception:
        raise UserError("PDF를 열 수 없어요. 파일이 손상되었을 수 있어요")
    if not doc.is_pdf:
        doc.close()
        raise UserError("PDF 파일이 아니에요")
    if doc.needs_pass:
        doc.close()
        raise UserError("암호가 걸린 PDF예요. 암호를 풀고 다시 넣어 주세요")
    if doc.page_count == 0:
        doc.close()
        raise UserError("쪽이 없는 PDF예요")
    return doc


def check(path: str) -> None:
    """Cheap test used by `plan`: raises UserError if the PDF cannot be processed."""
    _open(path).close()


def _packed(doc) -> bytes:
    """Serialise as small as MuPDF can without touching content."""
    try:
        doc.subset_fonts()
    except Exception as e:   # subsetting is best effort: some fonts cannot be subset
        print(f"[pdf] subset_fonts skipped: {e!r}", file=sys.stderr)
    return doc.tobytes(garbage=4, deflate=True, deflate_images=True, deflate_fonts=True,
                       use_objstms=1)


def _rewrite_images(doc, dpi: int, quality: int) -> None:
    """Resample pictures above `dpi` to exactly `dpi` and re-encode them as JPEG.

    Document.rewrite_images() with its default options only halves pictures
    (300 -> 150 -> 75 dpi), so the ladder would have very uneven steps; with
    our own options MuPDF resamples bicubically to the exact resolution.
    Black-and-white (fax) images are left alone, and a picture is only
    replaced when the new version is smaller.
    """
    from pymupdf import mupdf

    opts = mupdf.PdfImageRewriterOptions()
    for kind in ("color_lossy", "color_lossless", "gray_lossy", "gray_lossless"):
        setattr(opts, f"{kind}_image_recompress_method", mupdf.FZ_RECOMPRESS_JPEG)
        setattr(opts, f"{kind}_image_recompress_quality", str(quality))
        setattr(opts, f"{kind}_image_subsample_method", mupdf.FZ_SUBSAMPLE_BICUBIC)
        setattr(opts, f"{kind}_image_subsample_threshold", int(dpi * 1.1))
        setattr(opts, f"{kind}_image_subsample_to", dpi)
    opts.recompress_when = mupdf.FZ_RECOMPRESS_WHEN_SMALLER
    doc.rewrite_images(options=opts)


def _round(src: str, dpi: int | None, quality: int | None) -> bytes:
    doc = _open(src)
    try:
        if dpi:
            _rewrite_images(doc, dpi, quality)
        return _packed(doc)
    finally:
        doc.close()


def compress_file(src: str, dst: str, target: int, progress=None) -> dict:
    """Write the best version of `src` that fits into `target` bytes to `dst`.

    Returns {"size", "reached", "dpi"}. If no round reaches the target the
    smallest result is written anyway (reached=False). If the source already
    fits, the first round that makes it at least 10 % smaller is used
    ("one notch"); when nothing helps, UserError.
    """
    size0 = paths.file_size(src)
    already_small = size0 <= target
    steps = ((None, None),) + ROUNDS     # first: lossless clean-up only
    best: tuple[int, bytes, int | None] | None = None
    for i, (dpi, quality) in enumerate(steps):
        if progress:
            progress(i, len(steps))
        try:
            data = _round(src, dpi, quality)
        except UserError:
            raise
        except Exception as e:
            print(f"[pdf] round dpi={dpi} failed: {e!r}", file=sys.stderr)
            continue
        print(f"[pdf] round dpi={dpi} q={quality}: {len(data)} bytes", file=sys.stderr)
        if best is None or len(data) < best[0]:
            best = (len(data), data, dpi)
        if already_small:
            if len(data) <= size0 * 0.9:
                break
        elif len(data) <= target:
            break
    if best is None:
        raise UserError("PDF를 줄이지 못했어요")
    size, data, dpi = best
    if size >= size0:
        raise UserError("이미 충분히 작아서 더 줄일 수 없었어요")
    paths.write_bytes(dst, data)
    return {"size": size, "reached": size <= target, "dpi": dpi}


def _by_folder_then_name(path: str):
    """Order of the pages: folder by folder, natural file-name order inside each."""
    # (getattr: a worker that was started before this version still holds the older paths module)
    return getattr(paths, "natural_path_key", paths.natural_key)(path)


# --- actions -----------------------------------------------------------------
def pdf_merge(files: list[str], options: dict, report) -> dict:
    """PDFs and pictures, in one list -> one PDF (a picture becomes one page)."""
    import pymupdf

    from . import convert, fit

    if len(files) < 2:
        raise UserError("모으려면 파일이 2개 이상 있어야 해요")
    ordered = list(files) if options.get("keep_order") else sorted(files, key=_by_folder_then_name)
    out = pymupdf.open()
    pages = 0
    try:
        for i, f in enumerate(ordered):
            report(5 + 60 * i // len(ordered), f"PDF로 모으는 중 ({i + 1}/{len(ordered)})")
            try:
                if config.kind_of(f) == "image":
                    convert.add_image_page(out, f)
                    pages += 1
                    continue
                doc = _open(f)
                try:
                    out.insert_pdf(doc)        # PDF pages keep their own size
                    pages += doc.page_count
                finally:
                    doc.close()
            except UserError as e:
                raise UserError(f"‘{os.path.basename(f)}’: {e}")
            except MemoryError:
                raise UserError(f"‘{os.path.basename(f)}’: 메모리가 부족해요. 다른 프로그램을 닫고 다시 해 주세요")
            except Exception as e:             # whatever it is, the teacher learns which file
                print(f"[pdf] merging a {os.path.splitext(f)[1].lower()!r} file failed: "
                      f"{type(e).__name__}", file=sys.stderr)
                raise UserError(f"‘{os.path.basename(f)}’: 이 파일은 PDF에 넣지 못했어요")
        report(66, "저장하는 중")
        # garbage=4 also merges identical streams: the same font embedded in
        # every source file is stored once.
        data = out.tobytes(garbage=4, deflate=True, use_objstms=1)
    finally:
        out.close()
    # several scans together easily pass 10MB: bring the result down so it can be mailed
    data, size_text = fit.fit_merged(data, options, report)
    report(96, "저장하는 중")
    dest = paths.write_bytes(paths.output_path(ordered[0], "_모음", ".pdf"), data)
    return {"outputs": [str(dest)], "detail": f"{len(ordered)}개 → {pages}쪽, {size_text}"}


def pdf_to_images(src: str, options: dict, report) -> dict:
    import pymupdf

    from . import imageio

    mark = imageio.marked_exif()               # Software = ours (the single page is saved as <이름>.jpg)
    dpi = int(options.get("dpi") or 150)
    quality = int(options.get("quality") or 90)
    report(3, "PDF 여는 중")
    doc = _open(src)
    try:
        n = doc.page_count
        stem = os.path.splitext(os.path.basename(src))[0]
        if n == 1:
            targets = [paths.output_path(src, "", ".jpg")]
        else:
            folder = paths.output_folder(src, "_이미지")
            digits = max(2, len(str(n)))
            targets = [folder / f"{stem}_{i + 1:0{digits}d}.jpg" for i in range(n)]
        outputs = []
        for i, page in enumerate(doc):
            report(5 + 90 * i // n, f"이미지로 바꾸는 중 ({i + 1}/{n})")
            zoom = dpi / 72.0
            # Posters / plans: keep the long side within 8000 px.
            longest = max(page.rect.width, page.rect.height) * zoom
            if longest > 8000:
                zoom *= 8000 / longest
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False,
                                  colorspace=pymupdf.csRGB)
            try:
                data = pix.pil_tobytes(format="JPEG", quality=quality, exif=mark) if mark else None
            except Exception:
                data = None
            paths.write_bytes(targets[i], data or pix.tobytes("jpeg", jpg_quality=quality))
            outputs.append(str(targets[i]))
    finally:
        doc.close()
    return {"outputs": outputs, "detail": f"{n}쪽"}
