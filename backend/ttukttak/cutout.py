"""Background removal (누끼): segmentation ONNX -> clean alpha -> cropped PNG.

No rembg dependency. Pre/post-processing follows rembg's sessions
(birefnet_general.py, dis_general_use.py):
  BiRefNet : 1024x1024, ImageNet mean/std, sigmoid on the output
  IS-Net   : 1024x1024, mean 0.5 / std 1.0, min-max normalised output

Two models:
  birefnet_lite  cleanest result, but ~7-9 s and ~6.5 GB of RAM at peak
  isnet          ~1 s and ~1 GB, weaker on busy scenes
"auto" (default) uses BiRefNet only when the PC has the memory for it and
has not proven too slow; otherwise IS-Net.
"""

from __future__ import annotations

import sys
import time

import cv2
import numpy as np
from PIL import Image

from . import config, imageio, models, paths
from .config import UserError

_SPECS = {
    "birefnet_lite": dict(size=1024, mean=(0.485, 0.456, 0.406), std=(0.229, 0.224, 0.225),
                          sigmoid=True),
    "isnet": dict(size=1024, mean=(0.5, 0.5, 0.5), std=(1.0, 1.0, 1.0), sigmoid=False),
}

BIREFNET_MIN_FREE_RAM = 8_000_000_000    # measured peak 6.3-6.6 GB + headroom
BIREFNET_TOO_SLOW_S = 15.0               # slower than this -> use IS-Net from then on
MAX_PIXELS = 40_000_000                  # larger pictures are reduced first


def pick_model(requested: str | None = None) -> str:
    """Resolve "auto" to a concrete model for this PC."""
    if requested in _SPECS:
        return requested
    if config.load_settings().get("cutout_model") in _SPECS:
        return config.load_settings()["cutout_model"]
    try:
        import psutil

        free = psutil.virtual_memory().available
    except Exception:
        free = 0
    return "birefnet_lite" if free >= BIREFNET_MIN_FREE_RAM else "isnet"


def predict_mask(rgb: np.ndarray, model: str, progress=None) -> np.ndarray:
    """Foreground probability, float32 in [0, 1], same height/width as the input."""
    spec = _SPECS[model]
    sess = models.get_session(model, progress)
    h, w = rgb.shape[:2]
    size = spec["size"]
    small = cv2.resize(rgb, (size, size), interpolation=cv2.INTER_AREA if max(h, w) > size
                       else cv2.INTER_LINEAR)
    x = small.astype(np.float32) / 255.0
    x = (x - np.array(spec["mean"], np.float32)) / np.array(spec["std"], np.float32)
    x = np.ascontiguousarray(x.transpose(2, 0, 1)[None])
    t0 = time.time()
    pred = sess.run(None, {sess.get_inputs()[0].name: x})[0][0, 0]
    took = time.time() - t0
    print(f"[cutout] {model} inference {took:.1f}s", file=sys.stderr)
    if model == "birefnet_lite" and took > BIREFNET_TOO_SLOW_S:
        # This PC is too slow for the big model: remember to use the fast one.
        config.save_settings(cutout_model="isnet")
    if spec["sigmoid"]:
        pred = 1.0 / (1.0 + np.exp(-pred))
    lo, hi = float(pred.min()), float(pred.max())
    if hi - lo > 1e-6 and (hi > 0.5 or not spec["sigmoid"]):
        pred = (pred - lo) / (hi - lo)
    return cv2.resize(pred.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR)


def refine_alpha(alpha: np.ndarray) -> np.ndarray:
    """Levels: kill the faint background haze and make the body fully opaque."""
    lo, hi = 0.08, 0.92
    return np.clip((alpha - lo) / (hi - lo), 0.0, 1.0)


def _blur_fusion(image, fg, bg, alpha, r):
    """One round of blur-fusion. Returns (F, smooth F, smooth B), all float32 0..1."""
    a = alpha[:, :, None]
    blurred_a = cv2.blur(alpha, (r, r))[:, :, None]
    smooth_f = cv2.blur(fg * a, (r, r)) / (blurred_a + 1e-5)
    smooth_b = cv2.blur(bg * (1 - a), (r, r)) / ((1 - blurred_a) + 1e-5)
    f = smooth_f + a * (image - a * smooth_f - (1 - a) * smooth_b)
    return np.clip(f, 0.0, 1.0), smooth_f, smooth_b


def decontaminate(rgb: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """Estimate the true foreground colour so soft edges carry no background tint.

    "Blur fusion" foreground estimation (Forte & Pitie 2021) with the two-pass
    recipe the BiRefNet authors use (r=90, then r=6, on a ~1 MP picture).
    The smooth colour fields are computed on a reduced copy and only the final
    per-pixel step runs at full size, on edge pixels only - a 12 MP photo
    would otherwise need gigabytes of float buffers.
    """
    h, w = alpha.shape
    edge = (alpha > 0.004) & (alpha < 0.996)
    if not edge.any():
        return rgb
    s = min(1.0, 1024.0 / max(h, w))
    sw, sh = max(8, round(w * s)), max(8, round(h * s))
    img_s = cv2.resize(rgb, (sw, sh), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
    a_s = cv2.resize(alpha, (sw, sh), interpolation=cv2.INTER_AREA)
    k = max(sw, sh) / 1024.0
    r1 = max(3, int(90 * k)) | 1
    r2 = max(3, int(6 * k)) | 1
    f, _, b = _blur_fusion(img_s, img_s, img_s, a_s, r1)
    _, smooth_f, smooth_b = _blur_fusion(img_s, f, b, a_s, r2)

    def full(x: np.ndarray) -> np.ndarray:   # smooth field back at full size, as uint8
        x8 = (np.clip(x, 0, 1) * 255.0 + 0.5).astype(np.uint8)
        return x8 if (sw, sh) == (w, h) else cv2.resize(x8, (w, h), interpolation=cv2.INTER_LINEAR)

    ys, xs = np.nonzero(edge)
    a_e = alpha[ys, xs][:, None]
    f_e = full(smooth_f)[ys, xs].astype(np.float32) / 255.0
    b_e = full(smooth_b)[ys, xs].astype(np.float32) / 255.0
    i_e = rgb[ys, xs].astype(np.float32) / 255.0
    fixed = f_e + a_e * (i_e - a_e * f_e - (1 - a_e) * b_e)
    out = rgb.copy()
    out[ys, xs] = (np.clip(fixed, 0, 1) * 255.0 + 0.5).astype(np.uint8)
    return out


def crop_box(alpha: np.ndarray, margin_ratio: float = 0.02) -> tuple[int, int, int, int] | None:
    """Tight box around the subject plus a small margin, or None if nothing is left."""
    solid = alpha > 0.05
    if solid.mean() < 0.0005:
        return None
    ys = np.where(solid.any(axis=1))[0]
    xs = np.where(solid.any(axis=0))[0]
    h, w = alpha.shape
    m = max(4, round(margin_ratio * max(ys[-1] - ys[0], xs[-1] - xs[0])))
    return (max(0, xs[0] - m), max(0, ys[0] - m), min(w, xs[-1] + 1 + m), min(h, ys[-1] + 1 + m))


def remove_background(im: Image.Image, model: str, progress=None) -> Image.Image:
    """RGBA cutout of a PIL image, cropped to the subject. Raises UserError if empty."""
    if im.width * im.height > MAX_PIXELS:
        k = (MAX_PIXELS / (im.width * im.height)) ** 0.5
        im = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
    rgb = np.asarray(imageio.to_rgb(im))
    alpha = refine_alpha(predict_mask(rgb, model, progress))
    if imageio.has_alpha(im):          # keep what was already transparent
        alpha = alpha * (np.asarray(im.convert("RGBA").getchannel("A"), np.float32) / 255.0)
    box = crop_box(alpha)
    if box is None:
        raise UserError("배경과 구분되는 대상을 찾지 못했어요")
    x0, y0, x1, y1 = box
    rgb, alpha = rgb[y0:y1, x0:x1], np.ascontiguousarray(alpha[y0:y1, x0:x1])
    rgb = decontaminate(rgb, alpha)
    rgba = np.dstack([rgb, (alpha * 255.0 + 0.5).astype(np.uint8)])
    return Image.fromarray(rgba, "RGBA")


def _png_within(result: Image.Image, max_bytes: int) -> tuple[bytes, Image.Image]:
    """Encode as PNG; if the file would be "big", reduce the pixel size until it fits.

    A 12 MP cut-out is a 15-20 MB PNG, which nobody can paste into a document.
    """
    import io

    for _ in range(4):
        buf = io.BytesIO()
        result.save(buf, "PNG", compress_level=4)
        data = buf.getvalue()
        if not max_bytes or len(data) <= max_bytes:
            break
        k = (max_bytes / len(data)) ** 0.5 * 0.94
        size = (max(1, round(result.width * k)), max(1, round(result.height * k)))
        # premultiplied resize, so hidden background colour cannot bleed into the edge
        result = result.convert("RGBa").resize(size, Image.LANCZOS).convert("RGBA")
    return data, result


def cutout(src: str, options: dict, report) -> dict:
    report(5, "사진 여는 중")
    im = imageio.open_image(src)
    model = pick_model(options.get("model"))
    max_bytes = options.get("max_bytes")
    max_bytes = config.TARGET if max_bytes is None else int(max_bytes)   # 0 = no limit

    def downloading(pct: int) -> None:
        report(5 + pct // 10, f"처음이라 준비물 챙기는 중 ({pct}%)")

    if not models.is_ready(model):
        models.ensure_model(model, downloading)
    report(20, "누끼 따는 중")
    result = remove_background(im, model)
    report(85, "저장하는 중")
    data, result = _png_within(result, max_bytes)
    dest = paths.write_bytes(paths.output_path(src, "_누끼", ".png"), data)
    return {"outputs": [str(dest)],
            "detail": f"{result.width}×{result.height}, {paths.human_size(len(data))}"}
