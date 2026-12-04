"""용량 줄이기 (diet) for pictures: a smaller file of the same type, under the 10 MB limit.

    jpg / jpeg  ->  JPEG      png  ->  PNG
    heic / webp / bmp / tif / gif (one frame)  ->  JPEG, or PNG when the picture has
    transparency or is a flat graphic (logo, chart, screenshot)

Rules (measured on the v0.3 fixtures):
  * JPEG: long side capped at 4000 px, quality 85, 4:2:0; further rungs only while the
    result is still over the target. EXIF orientation is applied to the pixels, the ICC
    profile and EXIF are kept (GPS position is dropped).
  * PNG stays PNG. First everything that costs no quality (unused alpha dropped, exact
    palette for <= 256 colours, best deflate); a flat graphic over the limit is reduced to
    256 colours; a photo saved as PNG is made smaller in pixels (true colour kept) until
    it fits - 256 colours would band a photo, fewer pixels do not show on paper.
  * A file that is already under the limit is only replaced when that saves at least 20 %
    (10 % when nothing is lost); otherwise AlreadySmall is raised and nothing is written.
  * The result is never bigger than the source.

Also here: recompress_embedded(), the same idea for one picture inside a document
(OOXML media part, HWPX BinData); used by diet_ooxml and diet_hwpx.
"""

from __future__ import annotations

import io
import os
import sys

import numpy as np
from PIL import Image

from . import config, imageio, paths
from .config import AlreadySmall, UserError


def leave_small_document(size0: int) -> None:
    """Documents under 1 MB are handed back untouched (resampling would only cost quality)."""
    if 0 < size0 < SMALL_DOC:
        raise AlreadySmall(f"이미 작아서 그대로 뒀어요 ({paths.human_size(size0)})")


# (long side cap in px, JPEG quality); the first rung is the normal result
JPEG_LADDER = ((4000, 85), (3200, 82), (2560, 80), (2000, 78), (1600, 75), (1280, 70), (1024, 62))
# a file that is already under the limit is never taken below these
JPEG_GENTLE = ((4000, 85), (4000, 80))
PNG_CAPS = (4000, 3200, 2560, 2000, 1600, 1280, 1024)
MIN_GAIN = 0.20            # under the limit: replace only when at least this much is saved
MIN_GAIN_LOSSLESS = 0.10   # ... or this much when no quality is lost
TINY = 300_000             # a picture below this is not touched at all
SMALL_DOC = 1_000_000      # a document (hwp, pptx, pdf ...) below this is not touched at all
GRAPHIC_RATIO = 0.02       # distinct colours per sampled pixel: below = flat graphic
GRAPHIC_EXTRA = 1.5        # embedded flat graphics keep this much more resolution than photos


# --- helpers -------------------------------------------------------------------
def _resized(im: Image.Image, cap: int | None) -> Image.Image:
    long_side = max(im.size)
    if not cap or long_side <= cap:
        return im
    s = cap / long_side
    size = (max(1, round(im.width * s)), max(1, round(im.height * s)))
    return im.resize(size, Image.LANCZOS, reducing_gap=3.0)


def _alpha_used(im: Image.Image) -> bool:
    if not imageio.has_alpha(im):
        return False
    a = im.convert("RGBA").getchannel("A")
    return a.getextrema()[0] < 255


def _is_graphic(im: Image.Image) -> bool:
    """Flat graphic (few distinct colours) rather than a photo? Looks at about 1 MP of pixels."""
    arr = np.asarray(im.convert("RGBA"))
    step = max(1, int((arr.shape[0] * arr.shape[1] / 1_000_000) ** 0.5))
    sample = arr[::step, ::step].reshape(-1, 4)
    packed = sample.view(np.uint32).ravel()
    return np.unique(packed).size < GRAPHIC_RATIO * packed.size


def _clean_exif(im: Image.Image) -> bytes | None:
    """EXIF for the upright result: orientation and GPS position removed."""
    try:
        exif = im.getexif()
        if not exif:
            return None
        exif.pop(0x0112, None)      # Orientation (already applied to the pixels)
        exif.pop(0x8825, None)      # GPS IFD: a diet file is made to be attached and passed on
        return exif.tobytes() or None
    except Exception:
        return None


def _jpeg(im: Image.Image, quality: int, exif: bytes | None = None, icc: bytes | None = None,
          dpi=None) -> bytes:
    if im.mode not in ("RGB", "L"):
        im = imageio.to_rgb(im)
    args: dict = {"quality": quality, "subsampling": 2 if im.mode == "RGB" else 0}
    if im.mode == "L":
        args.pop("subsampling")
    if exif:
        args["exif"] = exif
    if icc:
        args["icc_profile"] = icc
    if dpi:
        args["dpi"] = dpi
    buf = io.BytesIO()
    try:
        im.save(buf, "JPEG", optimize=True, **args)
    except OSError:                       # see imageio.jpeg_bytes
        buf = io.BytesIO()
        im.save(buf, "JPEG", optimize=False, **args)
    return buf.getvalue()


def _png(im: Image.Image, level: int = 9, icc: bytes | None = None, dpi=None) -> bytes:
    args: dict = {"compress_level": level}
    if icc:
        args["icc_profile"] = icc
    if dpi:
        args["dpi"] = dpi
    buf = io.BytesIO()
    im.save(buf, "PNG", **args)
    return buf.getvalue()


def _lossless_form(im: Image.Image, alpha_used: bool) -> Image.Image:
    """The cheapest pixel format that shows exactly the same picture."""
    if im.mode in ("I;16", "I;16B", "I;16L", "I", "F"):
        im = imageio.to_rgb(im)
    if im.mode == "P" and not alpha_used:
        return im
    if im.mode in ("1", "L"):
        return im
    if alpha_used:
        rgba = im.convert("RGBA")
        colours = rgba.getcolors(256)
        if colours is not None:               # <= 256 distinct RGBA values: exact palette
            return rgba.quantize(256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE) \
                if _exact_quantize_ok(rgba) else rgba
        return rgba
    rgb = im.convert("RGB")
    if rgb.getcolors(256) is not None:
        return rgb.convert("P", palette=Image.Palette.ADAPTIVE, colors=256, dither=Image.Dither.NONE)
    return rgb


def _exact_quantize_ok(rgba: Image.Image) -> bool:
    """Does the 256-colour version give back exactly the same pixels?"""
    q = rgba.quantize(256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
    return np.array_equal(np.asarray(q.convert("RGBA")), np.asarray(rgba))


def _quantized(im: Image.Image, alpha_used: bool) -> Image.Image:
    """256 colours without dithering (for flat graphics: edges stay clean)."""
    if alpha_used:
        return im.convert("RGBA").quantize(256, method=Image.Quantize.FASTOCTREE,
                                           dither=Image.Dither.NONE)
    return im.convert("RGB").quantize(256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)


def _frames(im: Image.Image) -> int:
    try:
        # a file opened here has .n_frames; imageio.open_image() keeps the count in .info
        return int(getattr(im, "n_frames", None) or im.info.get("n_frames") or 1)
    except Exception:
        return 1


# --- one file --------------------------------------------------------------------
def _diet_jpeg(im: Image.Image, size0: int, target: int, report) -> tuple[bytes, str]:
    """-> (bytes, note). Raises AlreadySmall."""
    exif = _clean_exif(im)
    icc = imageio.rgb_icc_profile(im)
    dpi = im.info.get("dpi")
    long0 = max(im.info.get("full_size") or im.size)
    under = size0 <= target
    ladder = JPEG_GENTLE if under else JPEG_LADDER
    best: bytes | None = None
    best_long = long0
    for i, (cap, q) in enumerate(ladder):
        report(30 + 55 * i // len(ladder), "용량 줄이는 중")
        small = _resized(im, cap)
        data = _jpeg(small, q, exif, icc, dpi)
        print(f"[diet] jpeg cap={cap} q={q}: {len(data)} bytes", file=sys.stderr)
        if best is None or len(data) < len(best):
            best, best_long = data, max(small.size)
        if under:
            if len(data) <= size0 * (1 - MIN_GAIN):
                break
        elif len(data) <= target:
            break
    if best is None or len(best) >= size0 or (under and len(best) > size0 * (1 - MIN_GAIN)):
        raise AlreadySmall(f"이미 작아서 그대로 뒀어요 ({paths.human_size(size0)})")
    note = f"긴 쪽 {long0} → {best_long}px" if best_long < long0 else ""
    return best, note


def _diet_png(im: Image.Image, size0: int, target: int, report, same_type: bool) -> tuple[bytes, str]:
    icc = im.info.get("icc_profile") if im.mode in ("RGB", "RGBA", "P") else None
    dpi = im.info.get("dpi")
    alpha_used = _alpha_used(im)
    graphic = _is_graphic(im)
    under = size0 <= target
    long0 = max(im.size)
    hopeless = same_type and not graphic and size0 > target * 1.15     # a photo: lossless gains ~7 %

    # 1) everything that costs no quality
    if not hopeless:
        report(20, "용량 줄이는 중")
        exact = _lossless_form(im, alpha_used)
        data = _png(exact, 9, icc, dpi)
        print(f"[diet] png lossless ({exact.mode}): {len(data)} bytes", file=sys.stderr)
        if data and len(data) <= target and len(data) <= size0 * (1 - MIN_GAIN_LOSSLESS):
            return data, "화질 그대로"

    if under:
        # a big picture may still lose pixels nobody sees (cap 4000), nothing more
        if long0 > PNG_CAPS[0]:
            report(50, "용량 줄이는 중")
            small = _resized(_lossless_form(im, alpha_used).convert("RGBA" if alpha_used else "RGB"),
                             PNG_CAPS[0])
            data = _png(small, 9, icc, dpi)
            if len(data) <= size0 * (1 - MIN_GAIN):
                return data, f"긴 쪽 {long0} → {max(small.size)}px"
        hint = "" if graphic or alpha_used else " 사진은 JPG로 바꾸면 훨씬 작아져요"
        raise AlreadySmall(f"이미 작아서 그대로 뒀어요 ({paths.human_size(size0)}).{hint}".rstrip("."))

    # 2) a flat graphic: 256 colours, full size
    if graphic:
        report(40, "용량 줄이는 중")
        data = _png(_quantized(im, alpha_used), 9, icc, dpi)
        print(f"[diet] png 256 colours: {len(data)} bytes", file=sys.stderr)
        if len(data) <= target:
            return data, "색 256가지로"

    # 3) fewer pixels, true colour kept (a graphic: 256 colours as well)
    base = im.convert("RGBA" if alpha_used else "RGB")
    best: tuple[bytes, int] | None = None
    for i, cap in enumerate(PNG_CAPS):
        if cap >= long0:
            continue
        # fewer pixels cost MORE bytes per pixel (measured x1.0-1.25): a cap whose plain
        # area share is already over the target cannot fit - skip the seconds it would take
        if same_type and not graphic and size0 * (cap / long0) ** 2 > target and cap != PNG_CAPS[-1]:
            continue
        report(45 + 45 * i // len(PNG_CAPS), "용량 줄이는 중")
        small = _resized(base, cap)
        if graphic:
            small = _quantized(small, alpha_used)
        data = _png(small, 6, icc, dpi)
        print(f"[diet] png cap={cap}: {len(data)} bytes (level 6)", file=sys.stderr)
        if len(data) <= target * 1.10:          # level 9 gains 5-8 %: worth the seconds here
            data9 = _png(small, 9, icc, dpi)
            data = data9 if len(data9) < len(data) else data
        if best is None or len(data) < len(best[0]):
            best = (data, max(small.size))
        if len(data) <= target:
            break
    if best is None or len(best[0]) >= size0:
        raise UserError("이 그림은 더 줄이지 못했어요")
    return best[0], f"긴 쪽 {long0} → {best[1]}px"


def diet_image(src: str, options: dict, report) -> dict:
    """Per-file handler: write '{이름}_압축.jpg|png' next to the source."""
    try:
        target = int(options.get("target_bytes") or config.TARGET)
    except (TypeError, ValueError):
        target = config.TARGET
    size0 = paths.file_size(src)
    report(5, "사진 여는 중")
    ext = os.path.splitext(src)[1].lower()
    if size0 and size0 < TINY and size0 <= target:
        raise AlreadySmall(f"이미 작아서 그대로 뒀어요 ({paths.human_size(size0)})")
    # JPEG: let the decoder shrink while it decodes (8000 px -> 4000 px costs a quarter)
    is_jpeg_name = ext in config.JPG_EXTS
    im = imageio.open_image(src, max_side=JPEG_LADDER[0][0] if is_jpeg_name else None)
    fmt = (im.info.get("format") or "").upper()
    if _frames(im) > 1 and fmt != "MPO":
        raise UserError("여러 쪽짜리 그림은 줄일 수 없어요" if fmt == "TIFF" else "움직이는 그림은 줄일 수 없어요")
    if fmt in ("JPEG", "MPO"):
        kind, out_ext = "jpeg", (ext if ext in config.JPG_EXTS else ".jpg")
    elif fmt == "PNG":
        kind, out_ext = "png", ".png"
    else:
        # heic / webp / bmp / tif / gif: there is no "same type" worth keeping
        kind = "png" if (_alpha_used(im) or _is_graphic(im)) else "jpeg"
        out_ext = ".png" if kind == "png" else ".jpg"
    report(15, "용량 줄이는 중")
    try:
        if kind == "jpeg":
            data, note = _diet_jpeg(im, size0, target, report)
        else:
            data, note = _diet_png(im, size0, target, report, same_type=(fmt == "PNG"))
    except MemoryError:
        raise UserError("사진이 너무 커서 메모리가 부족해요")
    report(94, "저장하는 중")
    dest = paths.write_bytes(paths.output_path(src, "_압축", out_ext), data)
    detail = f"{paths.human_size(size0)} → {paths.human_size(len(data))}"
    if note:
        detail += f" ({note})"
    if len(data) > target:
        detail += f" (더는 못 줄였어요, 목표 {paths.human_size(target)})"
    return {"outputs": [str(dest)], "detail": detail}


def diet(src: str, options: dict, report) -> dict:
    """The `diet` action: a picture, or a PPTX / DOCX / XLSX (whose pictures are made smaller)."""
    options = options if isinstance(options, dict) else {}
    if config.kind_of(src) == "office":
        from . import diet_ooxml

        return diet_ooxml.diet_ooxml(src, options, report)
    return diet_image(src, options, report)


# --- one picture inside a document ---------------------------------------------------
def _dpi(dpi0, size: tuple[int, int], size0: tuple[int, int]):
    """Density for a re-encoded embedded picture: the same size in inches as before."""
    try:
        dx, dy = float(dpi0[0]), float(dpi0[1])
        if dx <= 0 or dy <= 0:
            return None
        return (dx * size[0] / size0[0], dy * size[1] / size0[1])
    except Exception:
        return None


def recompress_embedded(data: bytes, need: tuple[float, float] | None, quality: int,
                        allow_jpeg: bool = True, lossless_only: bool = False,
                        keep_pixels: bool = False) -> tuple[bytes, str, dict] | None:
    """Smaller version of an embedded JPEG / PNG / BMP / TIFF, or None to leave it alone.

    need          (width, height) in px the picture needs where it is shown largest
                  (already divided by the visible fraction of a cropped picture);
                  None = unknown, keep the pixel size
    allow_jpeg    a PNG / BMP / TIFF photo without transparency may become a JPEG
                  (the caller then renames the part); False keeps the container type
    lossless_only only re-pack (used when the document applies colour-exact effects)
    keep_pixels   never change width x height (HWPX fallback: geometry is stored per pixel)
    Returns (bytes, "jpeg" | "png", info). Pixels are NOT turned upright here: the EXIF
    orientation tag is passed on unchanged, so the document shows the picture as before.
    """
    try:
        im = Image.open(io.BytesIO(data))
        fmt = (im.format or "").upper()
        if fmt not in ("JPEG", "PNG", "BMP", "TIFF", "MPO") or _frames(im) > 1 and fmt != "MPO":
            return None
        if im.mode == "CMYK" or im.width * im.height > Image.MAX_IMAGE_PIXELS:
            return None
        w0, h0 = im.size
        orientation = 1
        try:
            orientation = int(im.getexif().get(0x0112, 1) or 1)
        except Exception:
            pass
        scale = 1.0
        if need and not keep_pixels and not lossless_only:
            nw, nh = (need[1], need[0]) if orientation in (5, 6, 7, 8) else need
            scale = min(1.0, max(nw / w0, nh / h0))
            if scale > 0.9:                   # not worth a resampling
                scale = 1.0
        size = (max(1, round(w0 * scale)), max(1, round(h0 * scale)))
        if fmt in ("JPEG", "MPO") and scale < 1.0:
            im.draft(im.mode if im.mode in ("L", "RGB") else "RGB", size)
        im.load()
        dpi0 = im.info.get("dpi")              # tiled fills and "original size" depend on it
        icc = im.info.get("icc_profile") if im.mode in ("RGB", "RGBA", "P", "L") else None
        exif = None
        if orientation != 1:
            e = Image.Exif()
            e[0x0112] = orientation
            exif = e.tobytes()
        info = {"from": fmt.lower(), "px0": (w0, h0), "px": size}

        if fmt in ("JPEG", "MPO"):
            if lossless_only:
                return None
            small = im if im.size == size else im.resize(size, Image.LANCZOS, reducing_gap=3.0)
            out = _jpeg(small, quality, exif, icc, _dpi(dpi0, size, (w0, h0)))
            # same pixels, only a second JPEG generation: must pay off clearly
            limit = 0.9 if small.size != (w0, h0) else 0.75
            return (out, "jpeg", info) if len(out) <= len(data) * limit else None

        alpha_used = _alpha_used(im)
        graphic = _is_graphic(im)
        if graphic and scale < 1.0:
            # logos, charts, screenshots: text in them needs half as many pixels again
            scale = min(1.0, scale * GRAPHIC_EXTRA)
            if scale > 0.9:
                scale = 1.0
            size = (max(1, round(w0 * scale)), max(1, round(h0 * scale)))
            info["px"] = size
        dpi = _dpi(dpi0, size, (w0, h0))
        if lossless_only or (graphic and scale == 1.0):
            out = _png(_lossless_form(im, alpha_used), 9, icc, dpi)
            return (out, "png", info) if len(out) <= len(data) * 0.9 else None
        base = im.convert("RGBA" if alpha_used else "RGB") if im.mode not in ("RGB", "RGBA", "L") else im
        small = base if base.size == size else base.resize(size, Image.LANCZOS, reducing_gap=3.0)
        if graphic:
            # charts and logos stay PNG (JPEG rings around text); many colours come from the
            # resampling, so re-quantise only when the source was a palette picture
            out = _png(_quantized(small, alpha_used) if im.mode == "P" else small, 9, icc, dpi)
            return (out, "png", info) if len(out) <= len(data) * 0.9 else None
        if not alpha_used and allow_jpeg:
            out = _jpeg(small, quality, None, icc, dpi)
            return (out, "jpeg", info) if len(out) <= len(data) * 0.9 else None
        # a photo that needs its transparency (cut-out), or the type must stay
        out = _png(small, 9, icc, dpi)
        if len(out) > len(data) * 0.9 and quality < 80:
            out = _png(_quantized(small, alpha_used), 9, icc, dpi)     # last resort on the low rungs
            info["colours"] = 256
        return (out, "png", info) if len(out) <= len(data) * 0.9 else None
    except Exception as e:
        print(f"[diet] embedded picture left alone: {type(e).__name__}", file=sys.stderr)
        return None
