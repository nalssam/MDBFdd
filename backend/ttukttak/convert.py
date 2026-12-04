"""Simple image conversions: anything -> JPG, many images -> one PDF."""

from __future__ import annotations

import io
import os
import sys

from PIL import Image

from . import config, imageio, paths
from .config import UserError

# A4 in PDF points
A4_SHORT, A4_LONG = 595.276, 841.89
MARGIN = 28.35                 # 10 mm
PDF_IMAGE_MAX_SIDE = 2480      # ~300 dpi across the short side of A4, plenty for print
PDF_JPEG_QUALITY = 88


def to_jpg(src: str, options: dict, report) -> dict:
    ext = os.path.splitext(src)[1].lower()
    report(10, "그림 여는 중")
    im = imageio.open_image(src)
    # (a WebP that merely carries a .jpg name is not a JPG yet: it is converted, as "이름 (2).jpg")
    if ext in config.JPG_EXTS and im.info.get("format") in ("JPEG", "MPO"):
        raise UserError("이미 JPG 파일이에요")
    try:
        im.seek(0)                 # animated GIF / WebP: first frame
    except (AttributeError, EOFError):
        pass
    quality = int(options.get("quality") or 92)
    report(60, "JPG로 바꾸는 중")
    dest = paths.output_path(src, "", ".jpg")
    imageio.save_jpeg(imageio.to_rgb(im), dest, quality=quality,
                      exif=imageio.marked_exif(im), icc_profile=imageio.rgb_icc_profile(im))
    return {"outputs": [str(dest)], "detail": paths.human_size(paths.file_size(dest))}


def _page_image(path: str) -> tuple[bytes, int, int]:
    """Bytes to embed for one picture (JPEG, or PNG for small flat graphics) and its size."""
    im = imageio.open_image(path)
    w, h = im.size
    # by what the data is, not by the name: a WebP saved as ".jpg" must not go in untouched
    is_plain_jpeg = im.info.get("format") in ("JPEG", "MPO")
    upright = im.info.get("full_size") == im.size and _orientation(path) in (None, 1)
    if im.info.get("format") == "JPEG" and upright and im.mode == "RGB" and max(w, h) <= PDF_IMAGE_MAX_SIDE:
        with open(path, "rb") as f:
            data = f.read()
        # the camera file goes in untouched, but only when it is exactly one picture: a
        # "motion photo" carries a video clip after the picture, and that must stay out
        if data.rstrip(b"\0").endswith(b"\xff\xd9"):
            return data, w, h
    if max(w, h) > PDF_IMAGE_MAX_SIDE:
        k = PDF_IMAGE_MAX_SIDE / max(w, h)
        im = im.resize((max(1, round(w * k)), max(1, round(h * k))), Image.LANCZOS)
        w, h = im.size
    rgb = imageio.to_rgb(im)
    if not is_plain_jpeg and w * h <= 1_500_000:
        colors = rgb.getcolors(maxcolors=4096)
        if colors is not None:                 # screenshot / drawing: keep it crisp
            buf = io.BytesIO()
            rgb.save(buf, "PNG", optimize=True)
            return buf.getvalue(), w, h
    return imageio.jpeg_bytes(rgb, PDF_JPEG_QUALITY), w, h


def _orientation(path: str) -> int | None:
    try:
        with Image.open(path) as probe:
            return probe.getexif().get(0x0112)
    except Exception:
        return None


def add_image_page(doc, path: str) -> None:
    """Append one page holding the picture (shared by images_to_pdf and pdf_merge).

    A4, turned to match the picture; the picture fills the page inside a small margin.
    """
    import pymupdf

    data, w, h = _page_image(path)
    pw, ph = (A4_LONG, A4_SHORT) if w > h else (A4_SHORT, A4_LONG)
    page = doc.new_page(width=pw, height=ph)
    scale = min((pw - 2 * MARGIN) / w, (ph - 2 * MARGIN) / h)
    dw, dh = w * scale, h * scale
    x0, y0 = (pw - dw) / 2, (ph - dh) / 2
    page.insert_image(pymupdf.Rect(x0, y0, x0 + dw, y0 + dh), stream=data)


def _by_folder_then_name(path: str):
    """Order of the pages: folder by folder, natural file-name order inside each."""
    # (getattr: a worker that was started before this version still holds the older paths module)
    return getattr(paths, "natural_path_key", paths.natural_key)(path)


def images_to_pdf(files: list[str], options: dict, report) -> dict:
    import pymupdf

    from . import fit

    ordered = list(files) if options.get("keep_order") else sorted(files, key=_by_folder_then_name)
    if not ordered:
        raise UserError("이미지가 없어요")
    one = len(ordered) == 1                # "PDF로 만들기": nothing is gathered
    doc = pymupdf.open()
    try:
        for i, f in enumerate(ordered):
            report(5 + 60 * i // len(ordered),
                   "PDF로 만드는 중" if one else f"PDF로 모으는 중 ({i + 1}/{len(ordered)})")
            try:
                add_image_page(doc, f)
            except UserError as e:
                raise UserError(f"‘{os.path.basename(f)}’: {e}")
            except MemoryError:
                raise UserError(f"‘{os.path.basename(f)}’: 메모리가 부족해요. 다른 프로그램을 닫고 다시 해 주세요")
            except Exception as e:           # whatever it is, the teacher learns which file
                print(f"[pdf] page from a {os.path.splitext(f)[1].lower()!r} file failed: "
                      f"{type(e).__name__}", file=sys.stderr)
                raise UserError(f"‘{os.path.basename(f)}’: 이 그림은 PDF에 넣지 못했어요")
        report(66, "저장하는 중")
        try:
            doc.set_metadata({"creator": config.MADE_BY})     # so that 사진.pdf can be told from the teacher's own
        except Exception:
            pass
        data = doc.tobytes(garbage=3, deflate=True, use_objstms=1)
    finally:
        doc.close()
    # a pile of phone photos easily passes 10MB: bring it down so it can be mailed
    data, size_text = fit.fit_merged(data, options, report)
    report(96, "저장하는 중")
    # one picture: 사진.pdf; several: <first name>_모음.pdf (an existing name gets " (2)")
    dest = paths.write_bytes(paths.output_path(ordered[0], "" if one else "_모음", ".pdf"), data)
    return {"outputs": [str(dest)], "detail": size_text if one else f"{len(ordered)}장, {size_text}"}
