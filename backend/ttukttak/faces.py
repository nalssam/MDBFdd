"""Face detection (YuNet, multi-scale + tiles) and face blurring.

The hard requirement is recall on class photos: ~25 small faces in a 12 MP
picture. One pass over a downscaled image misses the small ones, so we run
YuNet on the whole picture at two scales and on overlapping tiles, then merge.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass

import cv2
import numpy as np

from . import imageio, models, paths
from .config import UserError


@dataclass
class Face:
    x: float
    y: float
    w: float
    h: float
    score: float

    @property
    def area(self) -> float:
        return self.w * self.h


# --- detector --------------------------------------------------------------
_local = threading.local()   # FaceDetectorYN is not thread-safe: one per thread
_model_bytes: np.ndarray | None = None
_model_lock = threading.Lock()


def _detector(score_threshold: float):
    global _model_bytes
    det = getattr(_local, "det", None)
    if det is None:
        with _model_lock:
            if _model_bytes is None:
                # Read the file ourselves: cv2 cannot open Korean paths on Windows.
                _model_bytes = np.fromfile(str(models.ensure_model("yunet")), dtype=np.uint8)
        det = cv2.FaceDetectorYN.create("onnx", _model_bytes, np.empty(0, np.uint8),
                                        (320, 320), score_threshold, 0.3, 5000)
        _local.det = det
    det.setScoreThreshold(score_threshold)
    return det


def _detect_once(bgr: np.ndarray, score_threshold: float) -> list[Face]:
    h, w = bgr.shape[:2]
    if h < 16 or w < 16:
        return []
    det = _detector(score_threshold)
    det.setInputSize((w, h))
    _, found = det.detect(bgr)
    if found is None:
        return []
    return [Face(float(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[14])) for r in found]


def _resize_long(bgr: np.ndarray, long_side: int) -> tuple[np.ndarray, float]:
    h, w = bgr.shape[:2]
    scale = long_side / max(h, w)
    if scale >= 1.0:
        return bgr, 1.0
    size = (max(16, round(w * scale)), max(16, round(h * scale)))
    return cv2.resize(bgr, size, interpolation=cv2.INTER_AREA), scale


def _tile_starts(length: int, tile: int, overlap: int) -> list[int]:
    if length <= tile:
        return [0]
    step = tile - overlap
    starts = list(range(0, length - tile, step))
    starts.append(length - tile)
    return starts


def _iou(a: Face, b: Face) -> tuple[float, float]:
    """(intersection over union, intersection over the smaller box)."""
    x1, y1 = max(a.x, b.x), max(a.y, b.y)
    x2, y2 = min(a.x + a.w, b.x + b.w), min(a.y + a.h, b.y + b.h)
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    if inter <= 0:
        return 0.0, 0.0
    return inter / (a.area + b.area - inter), inter / max(1e-6, min(a.area, b.area))


def _merge(faces: list[Face]) -> list[Face]:
    """NMS across passes; also drops a box that mostly sits inside a kept one."""
    kept: list[Face] = []
    for f in sorted(faces, key=lambda f: f.score, reverse=True):
        for k in kept:
            iou, inside = _iou(f, k)
            if iou > 0.3 or inside > 0.6:
                break
        else:
            kept.append(f)
    return kept


# Tunables (see the report for how they were chosen).
QUICK_LONG = 1280         # plan: one pass, picture reduced to this long side
QUICK_SCORE = 0.80        # plan: only trust confident faces
QUICK_MIN_FACE = 12       # plan: ignore specks (pixels at QUICK_LONG scale)
FULL_SCORE = 0.60         # run: whole-picture passes
TILE_SCORE = 0.70         # run: tiles see more clutter, ask for a bit more
TILE = 1280
TILE_OVERLAP = 320
TILE_WORK_LONG = 4480     # tiles are cut from the picture reduced to this long side


def detect_quick(rgb: np.ndarray) -> list[Face]:
    """Cheap check for plan: are there faces at all? (boxes in input pixels)"""
    bgr = np.ascontiguousarray(rgb[:, :, ::-1])
    small, s = _resize_long(bgr, QUICK_LONG)
    faces = [f for f in _detect_once(small, QUICK_SCORE) if min(f.w, f.h) >= QUICK_MIN_FACE]
    return [Face(f.x / s, f.y / s, f.w / s, f.h / s, f.score) for f in _merge(faces)]


def detect_faces(rgb: np.ndarray) -> list[Face]:
    """Thorough detection for face_blur. Boxes are in input pixels."""
    bgr = np.ascontiguousarray(rgb[:, :, ::-1])
    h, w = bgr.shape[:2]
    long_side = max(h, w)
    found: list[Face] = []

    # Whole picture at two sizes: big faces (close-ups) and medium ones.
    for target in (640, 1280):
        if target == 1280 and long_side <= 640:
            break
        small, s = _resize_long(bgr, target)
        found += [Face(f.x / s, f.y / s, f.w / s, f.h / s, f.score)
                  for f in _detect_once(small, FULL_SCORE)]

    # Overlapping tiles near full resolution: the small faces in the back row.
    if long_side > 1600:
        work, s = _resize_long(bgr, TILE_WORK_LONG)
        wh, ww = work.shape[:2]
        for ty in _tile_starts(wh, TILE, TILE_OVERLAP):
            for tx in _tile_starts(ww, TILE, TILE_OVERLAP):
                tile = work[ty:ty + TILE, tx:tx + TILE]
                for f in _detect_once(tile, TILE_SCORE):
                    # A face cut by an inner tile border is seen whole by the neighbour.
                    found.append(Face((f.x + tx) / s, (f.y + ty) / s, f.w / s, f.h / s, f.score))

    faces = [f for f in _merge(found) if f.w >= 6 and f.h >= 6]
    return faces


def detect_any_rotation(rgb: np.ndarray) -> tuple[list[Face], int]:
    """detect_faces, and if nothing is found also try the picture turned by 90/180/270.

    Returns (faces in the coordinates of the ORIGINAL array, quarter turns used).
    """
    faces = detect_faces(rgb)
    if faces:
        return faces, 0
    h, w = rgb.shape[:2]
    for k in (1, 3, 2):
        turned = np.ascontiguousarray(np.rot90(rgb, k))
        got = detect_faces(turned)
        if got:
            return [_unrotate(f, k, w, h) for f in got], k
    return [], 0


def _unrotate(f: Face, k: int, w: int, h: int) -> Face:
    """Map a box found in np.rot90(img, k) back to img coordinates (img is w x h)."""
    if k == 1:    # rot90 once (counter-clockwise): x' = y, y' = w - 1 - x
        return Face(w - (f.y + f.h), f.x, f.h, f.w, f.score)
    if k == 2:
        return Face(w - (f.x + f.w), h - (f.y + f.h), f.w, f.h, f.score)
    return Face(f.y, h - (f.x + f.w), f.h, f.w, f.score)   # k == 3


# --- blur --------------------------------------------------------------------
def blur_faces(rgb: np.ndarray, faces: list[Face]) -> np.ndarray:
    """Return a copy with every face hidden behind a feathered, strongly blurred ellipse."""
    out = rgb.copy()
    H, W = out.shape[:2]
    for f in faces:
        # YuNet boxes are tight (brow to chin): grow to cover forehead, hair line and jaw.
        cx, cy = f.x + f.w / 2, f.y + f.h / 2 - 0.04 * f.h
        rx, ry = f.w * 0.72, f.h * 0.78
        feather = max(2.0, 0.12 * max(f.w, f.h))
        pad = int(np.ceil(feather * 2)) + 2
        x0, x1 = int(max(0, np.floor(cx - rx - pad))), int(min(W, np.ceil(cx + rx + pad)))
        y0, y1 = int(max(0, np.floor(cy - ry - pad))), int(min(H, np.ceil(cy + ry + pad)))
        if x1 - x0 < 2 or y1 - y0 < 2:
            continue
        roi = out[y0:y1, x0:x1]
        rh, rw = roi.shape[:2]

        # Strength follows face size: shrink the patch until the face is ~7 px wide,
        # smooth, and blow it up again. No identity survives that.
        k = max(1.0, max(f.w, f.h) / 7.0)
        sw, sh = max(2, round(rw / k)), max(2, round(rh / k))
        small = cv2.resize(roi, (sw, sh), interpolation=cv2.INTER_AREA)
        small = cv2.GaussianBlur(small, (0, 0), 1.2)
        blurred = cv2.resize(small, (rw, rh), interpolation=cv2.INTER_CUBIC)
        blurred = cv2.GaussianBlur(blurred, (0, 0), max(1.0, k * 0.6))

        mask = np.zeros((rh, rw), np.float32)
        cv2.ellipse(mask, ((cx - x0, cy - y0), (2 * rx, 2 * ry), 0), 1.0, -1, cv2.LINE_AA)
        mask = cv2.GaussianBlur(mask, (0, 0), feather)[:, :, None]
        roi[:] = (roi.astype(np.float32) * (1 - mask) + blurred.astype(np.float32) * mask
                  ).round().clip(0, 255).astype(np.uint8)
    return out


# --- action ------------------------------------------------------------------
def face_blur(src: str, options: dict, report) -> dict:
    report(5, "사진 여는 중")
    im = imageio.open_image(src)
    exif = imageio.upright_exif(im)
    icc = imageio.rgb_icc_profile(im)
    keep_png = os.path.splitext(src)[1].lower() == ".png"
    alpha = im.getchannel("A") if (keep_png and imageio.has_alpha(im)) else None
    rgb = np.asarray(imageio.to_rgb(im))

    report(20, "얼굴 찾는 중")
    faces, _ = detect_any_rotation(rgb)
    if not faces:
        raise UserError("얼굴을 찾지 못했어요")

    report(70, f"얼굴 {len(faces)}개 가리는 중")
    out = blur_faces(rgb, faces)

    from PIL import Image

    result = Image.fromarray(out)
    report(90, "저장하는 중")
    if keep_png:
        if alpha is not None:
            result.putalpha(alpha)
        dest = paths.output_path(src, "_블러", ".png")
        imageio.save_png(result, dest)
    else:
        dest = paths.output_path(src, "_블러", ".jpg")
        imageio.save_jpeg(result, dest, quality=95, exif=exif, icc_profile=icc)
    return {"outputs": [str(dest)], "detail": f"얼굴 {len(faces)}개"}
