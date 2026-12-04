"""4x upscaling for logos and flat graphics (Real-ESRGAN x4plus anime 6B, ONNX, CPU).

The picture is processed in overlapping tiles so memory stays flat. An alpha
channel is upscaled separately with the same model and put back; tiles that
are fully transparent are skipped.

Size policy: inputs whose longest side is above MAX_INPUT_SIDE are refused -
they are already large, the result would be enormous and take minutes on CPU.
"""

from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

from . import imageio, models, paths
from .config import UserError

SCALE = 4
TILE = 256            # tile size in input pixels (without padding)
PAD = 12              # context around each tile, cut off again after inference
MAX_INPUT_SIDE = 1600   # `plan` reads this too, to say beforehand what cannot be upscaled


def _run_tiles(sess, img: np.ndarray, skip: np.ndarray | None, tick) -> np.ndarray:
    """img: float32 HxWx3 in 0..1 -> float32 4Hx4Wx3. skip: HxW bool, True = don't care."""
    h, w = img.shape[:2]
    out = np.zeros((h * SCALE, w * SCALE, 3), np.float32)
    name = sess.get_inputs()[0].name
    for y in range(0, h, TILE):
        for x in range(0, w, TILE):
            y1, x1 = min(y + TILE, h), min(x + TILE, w)
            if skip is not None and skip[y:y1, x:x1].all():
                tick()
                continue
            py0, px0 = max(0, y - PAD), max(0, x - PAD)
            py1, px1 = min(h, y1 + PAD), min(w, x1 + PAD)
            tile = img[py0:py1, px0:px1]
            # Tiny tiles confuse the network's border handling: mirror-pad to >= 16 px.
            eh, ew = max(0, 16 - tile.shape[0]), max(0, 16 - tile.shape[1])
            if eh or ew:
                tile = np.pad(tile, ((0, eh), (0, ew), (0, 0)), mode="edge")
            inp = np.ascontiguousarray(tile.transpose(2, 0, 1)[None])
            res = sess.run(None, {name: inp})[0][0].transpose(1, 2, 0)
            oy, ox = (y - py0) * SCALE, (x - px0) * SCALE
            out[y * SCALE:y1 * SCALE, x * SCALE:x1 * SCALE] = \
                res[oy:oy + (y1 - y) * SCALE, ox:ox + (x1 - x) * SCALE]
            tick()
    return np.clip(out, 0.0, 1.0)


def _tile_count(h: int, w: int) -> int:
    return ((h + TILE - 1) // TILE) * ((w + TILE - 1) // TILE)


def _bleed(rgb: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """Give fully transparent pixels the colour of their nearest visible neighbours.

    Editors often leave black or white there; upscaling would drag that into
    the edge as a dark / bright fringe.
    """
    visible = (alpha > 0).astype(np.float32)
    if visible.all() or not visible.any():
        return rgb
    out = rgb.astype(np.float32)
    todo = visible == 0
    weight = visible.copy()
    acc = out * weight[:, :, None]
    for sigma in (1.5, 4, 12, 40, 120):
        wb = cv2.GaussianBlur(weight, (0, 0), sigma)
        cb = cv2.GaussianBlur(acc, (0, 0), sigma)
        ok = todo & (wb > 1e-3)
        out[ok] = cb[ok] / wb[ok][:, None]
        todo &= ~ok
        if not todo.any():
            break
    return np.clip(out, 0, 255).astype(np.uint8)


def upscale_image(im: Image.Image, report=None) -> Image.Image:
    """Return the picture 4x larger (RGB, or RGBA when it had transparency)."""
    sess = models.get_session("realesrgan_anime")
    alpha = None
    if imageio.has_alpha(im):
        rgba = np.asarray(im.convert("RGBA"))
        if (rgba[:, :, 3] < 255).any():
            alpha = rgba[:, :, 3]
            rgb = _bleed(rgba[:, :, :3], alpha)
        else:
            rgb = rgba[:, :, :3]
    else:
        rgb = np.asarray(imageio.to_rgb(im))
    h, w = rgb.shape[:2]

    total = _tile_count(h, w) * (2 if alpha is not None else 1)
    done = 0

    def tick() -> None:
        nonlocal done
        done += 1
        if report:
            report(10 + 80 * done // total, f"해상도 키우는 중 ({100 * done // total}%)")

    skip = None
    if alpha is not None:
        # Nothing visible within reach of the tile -> no need to compute its colours.
        skip = cv2.dilate(alpha, np.ones((2 * PAD + 1, 2 * PAD + 1), np.uint8)) == 0
    big = _run_tiles(sess, rgb.astype(np.float32) / 255.0, skip, tick)
    out = (big * 255.0 + 0.5).astype(np.uint8)

    if alpha is None:
        return Image.fromarray(out, "RGB")

    # Alpha: constant areas are just copied; only tiles with an edge go through the model.
    a = alpha.astype(np.float32) / 255.0
    lo = cv2.erode(alpha, np.ones((2 * PAD + 1, 2 * PAD + 1), np.uint8))
    hi = cv2.dilate(alpha, np.ones((2 * PAD + 1, 2 * PAD + 1), np.uint8))
    flat = lo == hi
    big_a = _run_tiles(sess, np.repeat(a[:, :, None], 3, axis=2), flat, tick).mean(axis=2)
    plain = cv2.resize(a, (w * SCALE, h * SCALE), interpolation=cv2.INTER_NEAREST)
    flat_big = cv2.resize(flat.astype(np.uint8), (w * SCALE, h * SCALE),
                          interpolation=cv2.INTER_NEAREST).astype(bool)
    # Tiles skipped as "flat" hold zeros in big_a: take the plain value there.
    tiles_flat = np.zeros((h, w), bool)
    for y in range(0, h, TILE):
        for x in range(0, w, TILE):
            if flat[y:y + TILE, x:x + TILE].all():
                tiles_flat[y:y + TILE, x:x + TILE] = True
    tiles_flat_big = cv2.resize(tiles_flat.astype(np.uint8), (w * SCALE, h * SCALE),
                                interpolation=cv2.INTER_NEAREST).astype(bool)
    big_a = np.where(tiles_flat_big | flat_big, plain, big_a)
    return Image.fromarray(np.dstack([out, (big_a * 255.0 + 0.5).astype(np.uint8)]), "RGBA")


def upscale(src: str, options: dict, report) -> dict:
    report(5, "그림 여는 중")
    im = imageio.open_image(src)
    if max(im.size) > MAX_INPUT_SIDE:
        raise UserError(f"이미 큰 사진이에요 ({im.width}×{im.height}). "
                        f"긴 변이 {MAX_INPUT_SIDE}픽셀 이하인 사진만 키울 수 있어요")
    result = upscale_image(im, report)
    report(92, "저장하는 중")
    dest = paths.output_path(src, "_4배", ".png")
    imageio.save_png(result, dest, compress_level=6)
    return {"outputs": [str(dest)], "detail": f"{result.width}×{result.height}"}
