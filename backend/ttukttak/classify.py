"""Fast image triage for `plan`: face photo / small graphic / anything else.

Order of the rules (PROTOCOL.md):
  1. a confident face is visible            -> "face"     (face_blur)
  2. small AND looks like a graphic / logo  -> "graphic"  (upscale)
  3. everything else                        -> "other"    (cutout)

Everything works on a reduced copy so one picture costs ~0.1 s.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass

import numpy as np

from . import faces, imageio

SMALL_SIDE = 700          # "small": longest side at most this many pixels

# "graphic-like" thresholds, tuned on the samples listed in the report
ALPHA_FRACTION = 0.02     # this share of (semi)transparent pixels -> has real transparency
FLAT_MIN = 0.55           # share of pixels equal to their right/bottom neighbour (within +-2)
FLAT_STRONG = 0.80        # ... this flat is enough on its own
TOP8_MIN = 0.50           # share of pixels in the 8 most common colours (4 bit / channel)
COLORS_MAX = 120          # number of 4-bit colours covering at least 0.05 % of the picture
SPREAD_MAX = 450          # 5-bit colours needed for 90 % of the non-background pixels;
                          # above this the content is photographic (e.g. a product photo on white)


@dataclass
class ImageInfo:
    kind: str                 # "face" | "graphic" | "other"
    width: int
    height: int
    faces: int = 0
    features: dict | None = None


def graphic_features(im) -> dict:
    """Flatness / colour statistics of a (small) PIL image."""
    rgba = np.asarray(im.convert("RGBA"))
    alpha = rgba[:, :, 3]
    rgb = rgba[:, :, :3].astype(np.int16)
    opaque = alpha >= 250
    alpha_fraction = float(1.0 - opaque.mean())

    # flat: a pixel that equals its right and lower neighbour (tolerance 2 levels)
    dx = np.abs(rgb[:-1, 1:] - rgb[:-1, :-1]).max(axis=2)
    dy = np.abs(rgb[1:, :-1] - rgb[:-1, :-1]).max(axis=2)
    inside = opaque[:-1, :-1] & opaque[:-1, 1:] & opaque[1:, :-1]
    n_inside = int(inside.sum())
    flat = float(((np.maximum(dx, dy) <= 2) & inside).sum() / n_inside) if n_inside else 1.0

    # colour concentration on opaque pixels, 4 bits per channel
    px = rgba[:, :, :3][opaque]
    if len(px):
        q = (px >> 4).astype(np.int32)
        counts = np.bincount((q[:, 0] << 8) | (q[:, 1] << 4) | q[:, 2], minlength=4096)
        top8 = float(np.sort(counts)[-8:].sum() / len(px))
        colors = int((counts >= max(1, len(px) * 0.0005)).sum())
        # how many finer (5 bit) colours carry 90 % of everything but the main colour
        q = (px >> 3).astype(np.int32)
        fine = np.sort(np.bincount((q[:, 0] << 10) | (q[:, 1] << 5) | q[:, 2], minlength=32768))[::-1][1:]
        total = fine.sum()
        spread = int(np.searchsorted(np.cumsum(fine), 0.9 * total)) + 1 if total else 0
    else:
        top8, colors, spread = 1.0, 0, 0
    return {"alpha": round(alpha_fraction, 3), "flat": round(flat, 3),
            "top8": round(top8, 3), "colors": colors, "spread": spread}


def looks_graphic(f: dict) -> bool:
    if f["alpha"] >= ALPHA_FRACTION:
        return True
    if f["spread"] > SPREAD_MAX:
        return False
    if f["flat"] >= FLAT_STRONG:
        return True
    return f["flat"] >= FLAT_MIN and (f["top8"] >= TOP8_MIN or f["colors"] <= COLORS_MAX)


def classify_image(path: str) -> ImageInfo:
    """Raises UserError when the file cannot be opened as an image."""
    im = imageio.open_image(path, max_side=faces.QUICK_LONG * 2)
    full_w, full_h = im.info.get("full_size", im.size)
    rgb = np.asarray(imageio.to_rgb(im))
    found = faces.detect_quick(rgb)
    if found:
        return ImageInfo("face", full_w, full_h, faces=len(found))
    if max(full_w, full_h) <= SMALL_SIDE:
        feats = graphic_features(im)
        kind = "graphic" if looks_graphic(feats) else "other"
        return ImageInfo(kind, full_w, full_h, features=feats)
    return ImageInfo("other", full_w, full_h)


# --- cache: plan classifies, run reuses it for its "alternatives" -------------
_cache: dict[tuple, ImageInfo] = {}
_cache_lock = threading.Lock()


def _key(path: str) -> tuple | None:
    try:
        st = os.stat(path)
        return (os.path.normcase(os.path.abspath(path)), st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def classify_cached(path: str) -> ImageInfo:
    key = _key(path)
    if key is not None:
        with _cache_lock:
            hit = _cache.get(key)
        if hit is not None:
            return hit
    info = classify_image(path)
    if key is not None:
        with _cache_lock:
            if len(_cache) > 5000:
                _cache.clear()
            _cache[key] = info
    return info
