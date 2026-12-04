"""Loading and saving images safely on Windows.

Everything goes through Pillow (never cv2.imread / imwrite, which break on
Korean file names). EXIF orientation is applied on load so pixels are upright.
"""

from __future__ import annotations

import io
import os
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from . import paths
from .config import UserError

Image.MAX_IMAGE_PIXELS = 400_000_000   # allow big scans, still stop decompression bombs

_heif_ready = False


def _ensure_heif(path: str | os.PathLike) -> None:
    """Register the HEIC/HEIF opener the first time such a file shows up."""
    global _heif_ready
    if _heif_ready:
        return
    if os.path.splitext(str(path))[1].lower() in (".heic", ".heif", ".avif"):
        try:
            import pillow_heif

            pillow_heif.register_heif_opener()
        except Exception:
            pass
        _heif_ready = True


def open_image(path: str | os.PathLike, max_side: int | None = None) -> Image.Image:
    """Open an image upright (EXIF applied). Raises UserError if unreadable.

    max_side lets the JPEG decoder work at reduced size (much faster), used
    where only a preview is needed. The result may still be larger than max_side.
    """
    _ensure_heif(path)
    try:
        im = Image.open(path)
        full = im.size
        fmt = im.format                      # what the data really is, whatever the file is called
        try:
            frames = int(getattr(im, "n_frames", 1) or 1)
        except Exception:
            frames = 1
        if max_side and im.format == "JPEG":
            im.draft("RGB", (max_side, max_side))
        im.load()
    except FileNotFoundError:
        raise UserError("파일을 찾을 수 없어요")
    except PermissionError:
        raise UserError("파일을 열 수 없어요. 다른 프로그램에서 쓰는 중일 수 있어요")
    except Exception:
        raise UserError("이미지를 열 수 없어요")
    try:
        turned = ImageOps.exif_transpose(im)
        if turned.size != im.size:           # rotated by 90 degrees
            full = (full[1], full[0])
        im = turned
    except Exception:
        pass
    im.info["full_size"] = full              # size before any reduced decoding
    im.info["format"] = fmt                  # exif_transpose() returns a copy without .format
    im.info["n_frames"] = frames             # ... and without .n_frames (animation, several pages)
    return im


def to_rgb(im: Image.Image, background=(255, 255, 255)) -> Image.Image:
    """8-bit RGB; transparency is flattened onto the given background."""
    if im.mode == "RGB":
        return im
    if im.mode in ("I;16", "I;16B", "I;16L", "I", "F"):
        arr = np.asarray(im).astype(np.float32)
        hi = float(arr.max()) or 1.0
        scale = 255.0 / (65535.0 if hi > 255 else 255.0)
        im = Image.fromarray(np.clip(arr * scale, 0, 255).astype(np.uint8), "L")
    if has_alpha(im):
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", rgba.size, background)
        bg.paste(rgba, mask=rgba.getchannel("A"))
        return bg
    return im.convert("RGB")


def has_alpha(im: Image.Image) -> bool:
    return im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info)


def to_rgba(im: Image.Image) -> Image.Image:
    return im if im.mode == "RGBA" else im.convert("RGBA")


def save_png(im: Image.Image, final: str | os.PathLike, compress_level: int = 4) -> Path:
    buf = io.BytesIO()
    im.save(buf, "PNG", compress_level=compress_level)
    return paths.write_bytes(final, buf.getvalue())


def save_jpeg(im: Image.Image, final: str | os.PathLike, quality: int = 92,
              exif: bytes | None = None, icc_profile: bytes | None = None) -> Path:
    return paths.write_bytes(final, jpeg_bytes(im, quality, exif, icc_profile))


def jpeg_bytes(im: Image.Image, quality: int = 92, exif: bytes | None = None,
               icc_profile: bytes | None = None) -> bytes:
    buf = io.BytesIO()
    extra = {}
    if exif:
        extra["exif"] = exif
    if icc_profile:
        extra["icc_profile"] = icc_profile
    rgb = to_rgb(im)
    args = dict(quality=quality, subsampling=0 if quality >= 90 else 2, **extra)
    try:
        rgb.save(buf, "JPEG", optimize=True, **args)
    except OSError:
        # With optimize Pillow wants the whole file in one buffer of width x height bytes;
        # a very detailed picture (dense coloured text, print raster) does not fit in it.
        buf = io.BytesIO()
        rgb.save(buf, "JPEG", optimize=False, **args)
    return buf.getvalue()


def rgb_icc_profile(im: Image.Image) -> bytes | None:
    """The embedded colour profile, if it still applies after to_rgb().

    A CMYK picture carries a CMYK profile; attaching that to the converted RGB
    data would make colour-managed viewers show wrong colours.
    """
    if im.mode in ("RGB", "RGBA", "P", "PA"):
        return im.info.get("icc_profile")
    return None


def upright_exif(im: Image.Image) -> bytes | None:
    """EXIF of an image that was already transposed (orientation tag dropped)."""
    try:
        exif = im.getexif()
        if not exif:
            return None
        exif.pop(0x0112, None)   # Orientation
        return exif.tobytes()
    except Exception:
        return None


SOFTWARE_TAG = 0x0131


def marked_exif(im: Image.Image | None = None) -> bytes | None:
    """EXIF for a JPG we write under the plain name of its source: the picture's own
    EXIF (upright) plus Software = config.MADE_BY, so a later look can tell it is ours."""
    from . import config

    try:
        exif = im.getexif() if im is not None else Image.Exif()
        exif.pop(0x0112, None)
        exif[SOFTWARE_TAG] = config.MADE_BY
        return exif.tobytes()
    except Exception:
        try:
            exif = Image.Exif()
            exif[SOFTWARE_TAG] = config.MADE_BY
            return exif.tobytes()
        except Exception:
            return None


def made_by_us(path: str | os.PathLike) -> bool:
    """Does this JPG carry our Software mark? (header read only; any trouble = no)"""
    from . import config

    try:
        with Image.open(path) as probe:
            return str(probe.getexif().get(SOFTWARE_TAG, "")).strip("\x00 ") == config.MADE_BY
    except Exception:
        return False
