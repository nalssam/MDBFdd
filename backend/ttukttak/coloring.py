"""컬러링 도안: picture -> printable colouring page (black outlines on pure white paper).

    coloring(src, options, report)      the action: '{이름}_도안.png', A4 at 300 dpi
    line_art(im, pages_long=k)          the same drawing for a mural (mural.py)
    to_coloring(im, ...)                the pipeline itself, PIL in -> PIL "L" out

Models (models.py): informative-drawings "contour" (bundled, MIT) draws the lines; YuNet
(bundled) finds faces; IS-Net (the light cut-out model, downloaded on first use) tells subject
from background. The page is still made when IS-Net cannot be had - only less tidy.

How it works
  1. upright RGB on white paper; dim photos get their tones stretched
  2. flat drawing or photograph?  (drawings: no smoothing, own dark lines are taken over directly)
  3. line-drawing model (informative-drawings "contour") on a reduced copy -> soft ink map; a second
     source are colour borders (CIE Lab difference): flat colours side by side in a drawing, long
     clean borders the model missed in a photo. Without IS-Net the biggest shape the strokes close
     off stands in for the subject.
  4. background (outside the subject mask of IS-Net / the picture's own alpha) is read from a
     half-size copy, so only its big shapes are drawn
  5. every face (YuNet) is read again at one canonical size and blended in: small faces in a
     class photo gain eyes and a mouth, big close-ups lose wrinkles
  6. hysteresis -> hollow filled blobs -> thinning to centre lines -> prune, take out hatching (rows
     of short parallel strokes; on the subject they become one outline), thin out texture, remove
     the frame of scanned prints (never a line on or touching the subject)
  7. the subject outline is ONE closed line taken from the subject mask; model strokes along it
     give way
  8. loose ends are joined to the nearest line or the page edge, cells too narrow to colour are
     closed, strokes that still close nothing and are short are dropped (no crumbs); background
     strokes that run loose into the subject outline are cut off. Faces get their eyes (a dot, or the
     closed eye shape that is there), nose and mouth back; small faces are drawn plain (outline, two
     eye dots, a mouth) with a pen never under 1 mm.
  9. every centre line is redrawn with ONE bold pen width (colouring-book weight) from a distance
     field that is enlarged to the print size -> smooth, pure black lines on pure white paper

All lengths called *_mm are millimetres on an A4-sized print of the WHOLE picture ("picture mm").
For a mural printed on k sheets along the long side pass pages_long=k: the lines are found exactly
as for one page (same working size), the pen is bolder on each sheet (line_mm * sqrt(k), capped)
and the result is only enlarged more.
"""
from __future__ import annotations

import io
import sys
import time

import cv2
import numpy as np
from PIL import Image, ImageOps

from . import cutout, faces as face_finder, imageio, models, paths
from .config import UserError

SUBJECT_MODEL = "isnet"
PAGE_LONG = 3508            # A4 at 300 dpi
MIN_SIDE = 32               # px; a smaller picture, or one longer than MAX_ASPECT : 1, is refused
MAX_ASPECT = 32

# ---------------------------------------------------------------- user-facing options
LINE_MM = {"thin": 1.1, "normal": 1.7, "bold": 2.4}          # 선 굵기: 얇게 / 보통 / 굵게 (colouring-book pen)
MURAL_PEN_MAX = 2.1         # a mural sheet is drawn with at most this many times the one-page pen
# `loose`: how strict the tidy-up of loose strokes is (multiplies the length limits below)
PRESETS = {                                                    # 그림 단순하게 / 보통 / 자세하게
    "simple": dict(work=768, presmooth=6.0, max_density=0.36, bg_density=0.16, min_line_mm=4.0,
                   bg_min_line_mm=18.0, thr=0.5, hyst=0.3, bg_scale=0.3, loose=1.5),
    "normal": dict(work=1024, presmooth=3.0, max_density=0.50, bg_density=0.22, min_line_mm=2.5,
                   bg_min_line_mm=12.0, thr=0.5, hyst=0.3, bg_scale=0.38, loose=1.0),
    "detailed": dict(work=1280, presmooth=0.0, max_density=0.0, bg_density=0.60, min_line_mm=1.5,
                     bg_min_line_mm=4.0, thr=0.45, hyst=0.25, bg_scale=0.7, loose=0.55),
}
# Tidy-up, in pen widths ("u" = the pen width on the picture):
TIDY = dict(
    close_u=0.45,        # ink closer together than this is one stroke
    spur_u=1.6,          # side twigs shorter than this are cut
    snap_mm=1.0,         # model strokes this close to the subject outline are replaced by it ...
    along_mm=2.4,        # ... and so are strokes that run inside this band for 60 % of their length
    sil_trust=0.22,      # the outline is used when the line model confirms this share of it
    near_u=1.6,          # a loose end this close to another line is joined to it, whatever its direction
    reach_u=4.5,         # ... and up to here when the line lies straight ahead (cos >= reach_cos)
    reach_cos=0.55,
    smooth_u=0.35,       # the centre lines are ironed with a blur of this many pen widths (drawings: draw_smooth_u)
    draw_smooth_u=0.30,
    edge_u=0.30,         # ... and the edge of the drawn stroke with this
    cell_u=0.72,         # a cell whose widest spot is narrower than 2 * (pen/2 * (1 + cell_u)) cannot be coloured
    draw_cell_u=0.5,     # ... drawings: their small shapes are meant
    twig_u=7.0,          # photo: a loose branch on a closed shape stays from this length
    open_u=16.0,         # photo: a stroke that closes nothing stays from this length
    bg_twig_u=60.0, bg_open_u=120.0,          # the same in the background (big shapes only)
    bg_stick_u=120.0,    # a loose background stroke that runs into the subject outline goes up to this length
    bg_island_mm=30.0,   # a shape smaller than this that floats alone in the background is dropped
    draw_twig_u=2.5, draw_open_u=4.5,        # drawings: their strokes are meant, keep whiskers and rays
    face_near=0.02, face_reach=0.05, face_twig=0.025, face_open=0.035,   # in faces: share of the face width
    face_pen=0.040, face_pen_min=0.38,       # face pen: share of the face width, at least this share of the pen
    face_pen_mm=1.3,     # ... and never finer than this on the printed sheet
)

# Colour borders as lines (CIE Lab difference across the border): weak ones count only when
# they hang on a strong one.
COLOUR_EDGE = dict(draw_weak=8.0, draw_strong=18.0, photo_weak=14.0, photo_strong=30.0)

# wording for the teacher (code -> sentence); to_coloring() puts the codes into info["warnings"]
MESSAGES_KO = {
    "too_small": "사진이 너무 작아요. 선이 뭉개질 수 있어요. 긴 변이 1,000픽셀이 넘는 원본 사진으로 다시 해 보세요.",
    "too_dark": "사진이 어두워요. 밝게 고쳐서 그렸지만 빠진 선이 있을 수 있어요. 밝은 곳에서 찍은 사진이 더 잘 나와요.",
    "few_lines": "그릴 선을 거의 찾지 못했어요. 흐리거나 색 차이가 적은 사진 같아요. 또렷한 사진으로 다시 해 보세요.",
    "too_busy": "사진이 복잡해서 선이 많아요. 주인공이 크게 나온 사진을 써 보세요.",
    "tiny_faces": "사람이 작게 찍혀서 얼굴은 윤곽만 그렸어요. 얼굴까지 그리려면 더 가까이에서 찍은 사진을 쓰거나 협동화(여러 장)로 만들어 보세요.",
    "many_people": "사람이 많아서 한 명 한 명이 작아요. 협동화(여러 장으로 나누기)로 만들면 얼굴이 더 또렷해요.",
}


# ---------------------------------------------------------------- input
def _to_rgb_alpha(im: Image.Image):
    """Upright 8-bit RGB flattened on WHITE, plus alpha (float 0..1) when the picture has real transparency."""
    im = ImageOps.exif_transpose(im)
    alpha = None
    if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
        rgba = np.asarray(im.convert("RGBA"))
        a = rgba[:, :, 3].astype(np.float32) / 255.0
        if float(a.min()) < 0.98:
            alpha = a
            rgb = rgba[:, :, :3].astype(np.float32) * a[:, :, None] + 255.0 * (1.0 - a[:, :, None])
            rgb = (rgb + 0.5).astype(np.uint8)
        else:
            rgb = np.ascontiguousarray(rgba[:, :, :3])
    else:
        if im.mode in ("I;16", "I;16B", "I;16L", "I;16N", "I", "F"):
            x = np.asarray(im).astype(np.float32)
            x = (x - x.min()) / max(1e-6, float(x.max() - x.min())) * 255.0
            im = Image.fromarray(x.astype(np.uint8))
        rgb = np.asarray(im.convert("RGB"))
    return np.ascontiguousarray(rgb), alpha


def _resize_long(a: np.ndarray, long_side: int, mult: int = 1) -> np.ndarray:
    h, w = a.shape[:2]
    s = min(1.0, long_side / max(h, w))
    nw = max(mult, int(round(w * s / mult)) * mult)
    nh = max(mult, int(round(h * s / mult)) * mult)
    if (nw, nh) == (w, h):
        return a
    return cv2.resize(a, (nw, nh), interpolation=cv2.INTER_AREA)


def _normalise_tone(rgb: np.ndarray) -> np.ndarray:
    """Dim or flat photos: stretch the 1-99 % luminance range and lift a dark median."""
    g = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    lo, med, hi = np.percentile(g[::4, ::4], [1, 50, 99])
    if hi - lo < 1 or (hi - lo > 215 and med > 80):
        return rgb
    x = np.clip((np.arange(256, dtype=np.float32) - lo) / (hi - lo), 0, 1)
    m = float(np.clip((med - lo) / (hi - lo), 0.05, 0.95))
    if m < 0.38:
        x = x ** (np.log(0.42) / np.log(m))
    return cv2.LUT(rgb, (x * 255 + 0.5).astype(np.uint8))


def _looks_like_drawing(rgb: np.ndarray, flat_share: float = 0.72) -> bool:
    """Flat cartoon / clip-art (large areas with no gradient at all) rather than a photograph."""
    s = _resize_long(rgb, 384)
    lab = cv2.cvtColor(s, cv2.COLOR_RGB2LAB).astype(np.float32)
    gx = cv2.Sobel(lab, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(lab, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.sqrt((gx ** 2 + gy ** 2).sum(axis=2)) / 8.0
    return float(np.mean(mag < 1.5)) >= flat_share


# ---------------------------------------------------------------- models
def _contour(rgb: np.ndarray) -> np.ndarray:
    """rgb uint8 -> ink float32 0..1 (1 = line) at the same size."""
    h, w = rgb.shape[:2]
    ph, pw = (-h) % 4, (-w) % 4
    if ph or pw:
        rgb = cv2.copyMakeBorder(rgb, 0, ph, 0, pw, cv2.BORDER_REPLICATE)
    x = np.ascontiguousarray(rgb.astype(np.float32).transpose(2, 0, 1)[None] / 255.0)
    s = models.get_session("informative_contour")
    y = s.run(None, {s.get_inputs()[0].name: x})[0][0, 0]
    return np.clip(1.0 - y[:h, :w], 0.0, 1.0).astype(np.float32)


def _subject_mask(rgb: np.ndarray) -> np.ndarray | None:
    """IS-Net foreground probability 0..1 (as the cut-out makes it). None if the model is not there."""
    if not models.is_ready(SUBJECT_MODEL):
        return None
    return cutout.predict_mask(rgb, SUBJECT_MODEL)


def _detect_faces(rgb: np.ndarray, score: float = 0.7):
    """YuNet at whole-picture sizes plus tiles. -> list of (x, y, w, h, score, marks) in input
    pixels; marks = (right eye, left eye, nose tip, right and left mouth corner) as 10 numbers."""
    try:
        det = face_finder._detector(score)
    except UserError:                                  # no face model: draw without the face pass
        return []
    bgr = np.ascontiguousarray(rgb[:, :, ::-1])
    H, W = bgr.shape[:2]
    found = []

    def once(img, sx, ox=0.0, oy=0.0):
        h, w = img.shape[:2]
        if h < 16 or w < 16:
            return
        det.setInputSize((w, h))
        _, r = det.detect(img)
        if r is None:
            return
        for f in r:
            marks = tuple(float((f[4 + i] + (oy if i % 2 else ox)) / sx) for i in range(10))
            found.append(((f[0] + ox) / sx, (f[1] + oy) / sx, f[2] / sx, f[3] / sx, float(f[14]), marks))

    for target in (640, 1280):
        s = min(1.0, target / max(H, W))
        small = bgr if s == 1.0 else cv2.resize(bgr, (round(W * s), round(H * s)), interpolation=cv2.INTER_AREA)
        once(small, s)
        if s == 1.0:
            break
    if max(H, W) > 1600:
        T, OV = 1280, 320

        def st(n):
            if n <= T:
                return [0]
            a = list(range(0, n - T, T - OV))
            a.append(n - T)
            return a

        for ty in st(H):
            for tx in st(W):
                once(bgr[ty:ty + T, tx:tx + T], 1.0, tx, ty)
    found.sort(key=lambda f: -f[4])
    kept = []
    for f in found:
        ok = True
        for k in kept:
            x1, y1 = max(f[0], k[0]), max(f[1], k[1])
            x2, y2 = min(f[0] + f[2], k[0] + k[2]), min(f[1] + f[3], k[1] + k[3])
            inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
            if inter <= 0:
                continue
            a, b = f[2] * f[3], k[2] * k[3]
            if inter / (a + b - inter) > 0.3 or inter / max(1e-6, min(a, b)) > 0.6:
                ok = False
                break
        if ok and f[2] >= 6 and f[3] >= 6:
            kept.append(f)
    return kept


# ---------------------------------------------------------------- line clean-up
def _odd(v: float) -> int:
    v = max(1, int(round(v)))
    return v if v % 2 else v + 1


def _ell(k: int) -> np.ndarray:
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))


_NB = np.array([[128, 1, 2], [64, 0, 4], [32, 16, 8]], np.float32)
_K3 = np.ones((3, 3), np.float32)
_U3 = np.ones((3, 3), np.uint8)


def _zs_luts():
    l0 = np.zeros(256, np.uint8)
    l1 = np.zeros(256, np.uint8)
    for c in range(256):
        p = [(c >> i) & 1 for i in range(8)]
        b = sum(p)
        a = sum((p[i] == 0 and p[(i + 1) % 8] == 1) for i in range(8))
        if 2 <= b <= 6 and a == 1:
            p2, p4, p6, p8 = p[0], p[2], p[4], p[6]
            if p2 * p4 * p6 == 0 and p4 * p6 * p8 == 0:
                l0[c] = 1
            if p2 * p4 * p8 == 0 and p2 * p6 * p8 == 0:
                l1[c] = 1
    return l0, l1


_L0, _L1 = _zs_luts()
# neighbour code -> 1 when the ring around the pixel changes from paper to line three times or more
_LJ = np.array([sum(((c >> i) & 1) == 0 and ((c >> ((i + 1) % 8)) & 1) == 1 for i in range(8)) >= 3
                for c in range(256)], np.uint8)


def _thin(mask: np.ndarray, max_iter: int = 300) -> np.ndarray:
    """Zhang-Suen thinning with a neighbour-code lookup table. -> uint8 0/1"""
    img = (mask > 0).astype(np.uint8)
    for _ in range(max_iter):
        changed = False
        for lut in (_L0, _L1):
            code = cv2.filter2D(img, cv2.CV_8U, _NB, borderType=cv2.BORDER_CONSTANT)
            rm = cv2.LUT(code, lut) & img
            if rm.any():
                img &= ~rm & 1
                changed = True
        if not changed:
            break
    return img


def _prune(sk: np.ndarray, n: int) -> np.ndarray:
    """Cut twigs shorter than about n px: every end is eaten n times, then only the ends that are
    left grow back along what was eaten (a twig that vanished has no end to grow from)."""
    if n <= 0:
        return sk
    cur = sk.copy()
    for _ in range(n):
        cnt = cv2.filter2D(cur, cv2.CV_8U, _K3, borderType=cv2.BORDER_CONSTANT)
        ends = (cur == 1) & (cnt <= 2)
        if not ends.any():
            break
        cur[ends] = 0
    cnt = cv2.filter2D(cur, cv2.CV_8U, _K3, borderType=cv2.BORDER_CONSTANT)
    grow = ((cur == 1) & (cnt <= 2)).astype(np.uint8)
    eaten = sk & (1 - cur)
    for _ in range(n):
        new = cv2.dilate(grow, _U3) & eaten
        if not (new & (1 - grow)).any():
            break
        grow |= new
    return cur | grow


def _end_points(sk: np.ndarray) -> np.ndarray:
    cnt = cv2.filter2D(sk, cv2.CV_8U, _K3, borderType=cv2.BORDER_CONSTANT)
    return (sk == 1) & (cnt == 2)


def _link_ends(sk: np.ndarray, near, reach, cos_min: float = 0.55, look: int = 7) -> tuple[np.ndarray, int]:
    """Join loose line ends to the picture.

    For every end the other lines inside a window are looked at (the stroke the end belongs to is
    left out, the page edge counts as a line). The end is joined by a straight stroke to the best
    point: anything within `near` px, or within `reach` px when it lies ahead (angle to the
    stroke's own direction: cos >= cos_min). near / reach: numbers or per-pixel maps.
    -> (skeleton, number of joins)"""
    ys, xs = np.nonzero(_end_points(sk))
    if not len(ys):
        return sk, 0
    H, W = sk.shape
    near_e = near[ys, xs] if isinstance(near, np.ndarray) else np.full(len(ys), float(near), np.float32)
    reach_e = reach[ys, xs] if isinstance(reach, np.ndarray) else np.full(len(ys), float(reach), np.float32)
    R = int(np.ceil(max(float(near_e.max()), float(reach_e.max())))) + 1
    if R < 3:
        return sk, 0
    k = 2 * look + 1
    off = np.arange(-look, look + 1, dtype=np.float32)
    f = sk.astype(np.float32)
    nn = cv2.boxFilter(f, -1, (k, k), normalize=False, borderType=cv2.BORDER_CONSTANT)
    sx = cv2.filter2D(f, cv2.CV_32F, np.tile(off, (k, 1)), borderType=cv2.BORDER_CONSTANT)
    sy = cv2.filter2D(f, cv2.CV_32F, np.tile(off[:, None], (1, k)), borderType=cv2.BORDER_CONSTANT)
    dx = -sx[ys, xs] / np.maximum(nn[ys, xs], 1)
    dy = -sy[ys, xs] / np.maximum(nn[ys, xs], 1)
    norm = np.maximum(np.hypot(dx, dy), 1e-6)
    dx, dy = dx / norm, dy / norm
    pad = cv2.copyMakeBorder(sk, R + 1, R + 1, R + 1, R + 1, cv2.BORDER_CONSTANT, value=0)
    pad[R, R:-R] = 2                                    # the page edge, one px outside the picture
    pad[-R - 1, R:-R] = 2
    pad[R:-R, R] = 2
    pad[R:-R, -R - 1] = 2
    gy, gx = np.mgrid[-R:R + 1, -R:R + 1].astype(np.float32)
    gd = np.maximum(np.hypot(gx, gy), 1e-6)
    joined = 0
    for i in np.argsort(near_e * 0 + reach_e):          # stable order
        y, x = int(ys[i]) + R + 1, int(xs[i]) + R + 1
        win = pad[y - R:y + R + 1, x - R:x + R + 1]
        if int((win[R - 1:R + 2, R - 1:R + 2] > 0).sum()) != 2:
            continue                                    # no longer an end
        n, lab = cv2.connectedComponents((win > 0).astype(np.uint8), connectivity=8)
        if n <= 2:
            continue
        cand = (lab > 0) & (lab != lab[R, R])
        cosv = (gx * dx[i] + gy * dy[i]) / gd
        ok = cand & ((gd <= near_e[i]) | ((gd <= reach_e[i]) & (cosv >= cos_min)))
        if not ok.any():
            continue
        cost = np.where(ok, gd * (1.0 + 1.5 * (1.0 - cosv)), np.inf)
        j = int(np.argmin(cost))
        ty, tx = divmod(j, 2 * R + 1)
        cv2.line(pad, (x, y), (x - R + tx, y - R + ty), 1, 1)
        joined += 1
    out = pad[R + 1:-R - 1, R + 1:-R - 1]
    return (out == 1).astype(np.uint8), joined


def _cells(sk: np.ndarray):
    """The white cells between the lines (the page edge is a wall).
    -> (count, labels of the padded picture, padded skeleton, stats)"""
    pad = cv2.copyMakeBorder(sk, 2, 2, 2, 2, cv2.BORDER_CONSTANT, value=0)
    pad[1, 1:-1] = 1
    pad[-2, 1:-1] = 1
    pad[1:-1, 1] = 1
    pad[1:-1, -2] = 1
    n, lab, stats, _ = cv2.connectedComponentsWithStats(1 - pad, connectivity=4)
    return n, lab, pad, stats


def _closed_part(sk: np.ndarray) -> np.ndarray:
    """Skeleton pixels that separate two different cells (= lie on a closed outline). Everything
    else is a loose stroke: a twig, a bridge or a line that closes nothing. -> bool"""
    n, lab, pad, _ = _cells(sk)
    f = lab.astype(np.float32)
    lo = cv2.erode(np.where(pad > 0, np.float32(1e9), f), _U3)
    hi = cv2.dilate(np.where(pad > 0, np.float32(-1), f), _U3)
    return ((pad > 0) & (hi > lo))[2:-2, 2:-2]


def _inner_marks(sk: np.ndarray, u: float):
    """Short free strokes that stand alone inside a closed shape away from the page edge (the mouth
    of a drawn face, a whisker): a drawing means them. -> bool mask of their pixels, or None"""
    closed = _closed_part(sk)
    free = (sk > 0) & ~closed
    n, lab, stats, _ = cv2.connectedComponentsWithStats(free.astype(np.uint8), connectivity=8)
    if n <= 1:
        return None
    _nc, cell_lab, _pad, cell_stats = _cells(closed.astype(np.uint8))
    cell_lab = cell_lab[2:-2, 2:-2]
    H, W = sk.shape
    out = np.zeros(sk.shape, bool)
    for i in range(1, n):
        a = int(stats[i, cv2.CC_STAT_AREA])
        if not 1.5 * u <= a <= 6.0 * u:
            continue
        x, y, w, h = (int(v) for v in stats[i, :4])
        if max(w, h) > 5.0 * u:
            continue
        x0, y0, x1, y1 = max(0, x - int(u)), max(0, y - int(u)), min(W, x + w + int(u)), min(H, y + h + int(u))
        me = lab[y0:y1, x0:x1] == i
        others = (sk[y0:y1, x0:x1] > 0) & ~me
        if others.any():                                # another line within one pen: a broken line, not a mark
            continue
        cells = np.unique(cell_lab[y0:y1, x0:x1][me])
        cells = cells[cells > 0]
        if len(cells) != 1:
            continue
        cx, cy, cw, ch_ = cell_stats[int(cells[0]), :4]
        if cx <= 2 or cy <= 2 or cx + cw >= W + 2 or cy + ch_ >= H + 2:
            continue                                    # the open ground around the picture
        out |= lab == i
    return out if out.any() else None


def _collapse_narrow_cells(sk: np.ndarray, half: np.ndarray, cell_u: float, dot_ok: np.ndarray | None,
                           dot_max: np.ndarray | None):
    """Cells too narrow to colour once the pen has drawn their outline are closed: the cell is
    filled and thinned again, so a double line becomes one line and a crumb-sized loop a stroke.
    Round little cells inside faces (pupils) become solid dots instead.
    -> (skeleton, dots 0/1, number of cells closed)"""
    n, lab, pad, stats = _cells(sk)
    if n <= 2:
        return sk, np.zeros_like(sk), 0
    dist = cv2.distanceTransform(1 - pad, cv2.DIST_L2, 3)
    need = cv2.copyMakeBorder(half * (1.0 + cell_u) + 1.0, 2, 2, 2, 2, cv2.BORDER_REPLICATE)
    wide = np.zeros(n, bool)
    wide[np.unique(lab[dist >= need])] = True
    wide[0] = True
    wide[lab[0, 0]] = True                              # the strip outside the page edge
    narrow = ~wide
    if not narrow.any():
        return sk, np.zeros_like(sk), 0
    fill = narrow[lab][2:-2, 2:-2]
    dots = np.zeros_like(sk)
    if dot_ok is not None and dot_ok.any():
        labc = lab[2:-2, 2:-2]
        for i in np.nonzero(narrow)[0]:
            x, y, w, h = stats[i, 0] - 2, stats[i, 1] - 2, stats[i, 2], stats[i, 3]
            cy, cx = min(sk.shape[0] - 1, max(0, y + h // 2)), min(sk.shape[1] - 1, max(0, x + w // 2))
            if dot_ok[cy, cx] and max(w, h) <= dot_max[cy, cx] and max(w, h) <= 1.8 * min(w, h) \
                    and stats[i, cv2.CC_STAT_AREA] >= 0.5 * w * h:
                sel = labc[max(0, y):y + h, max(0, x):x + w] == i
                hull = cv2.contourArea(cv2.convexHull(cv2.findNonZero(sel.astype(np.uint8))))
                if sel.sum() < 0.85 * hull:                 # a crescent (a lid crease), not a pupil
                    continue
                dots[max(0, y):y + h, max(0, x):x + w][sel] = 1
    out = _thin(sk | fill.astype(np.uint8))
    return out, dots, int(narrow.sum())


def _drop_loose(sk: np.ndarray, twig_len: np.ndarray, open_len: np.ndarray) -> tuple[np.ndarray, int]:
    """Remove loose strokes that are too short to mean anything: a twig on a closed shape must be
    twig_len px long, a stroke that closes nothing open_len px (per-pixel maps, averaged along the
    stroke). Strokes that join two closed shapes always stay. -> (skeleton, strokes removed)"""
    closed = _closed_part(sk)
    open_ = sk & (~closed).astype(np.uint8)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(open_, connectivity=8)
    if n <= 1:
        return sk, 0
    area = stats[:, cv2.CC_STAT_AREA].astype(np.float32)
    flat = lab.ravel()
    attach = np.zeros(n, bool)
    attach[np.unique(lab[(cv2.dilate(closed.astype(np.uint8), _U3) > 0) & (open_ > 0)])] = True
    edge = np.zeros(sk.shape, bool)                     # the page edge holds a stroke like a closed shape
    edge[0] = edge[-1] = True
    edge[:, 0] = edge[:, -1] = True
    attach[np.unique(lab[edge & (open_ > 0)])] = True
    nend = np.bincount(lab[_end_points(sk) & (open_ > 0) & ~edge], minlength=n)
    lim_t = np.bincount(flat, weights=twig_len.ravel(), minlength=n) / np.maximum(area, 1)
    lim_o = np.bincount(flat, weights=open_len.ravel(), minlength=n) / np.maximum(area, 1)
    keep = np.where(attach, (nend == 0) | (area >= lim_t), area >= lim_o)
    keep[0] = False
    drop = ~keep
    drop[0] = False
    return sk & (1 - drop[lab].astype(np.uint8)), int(drop.sum())


def _hysteresis(ink: np.ndarray, lo, hi) -> np.ndarray:
    """Weak ink (>= lo) stays only where connected to strong ink (>= hi). lo/hi: numbers or maps. -> 0/1"""
    weak = (ink >= lo).astype(np.uint8)
    n, lab = cv2.connectedComponents(weak, connectivity=8)
    if n <= 1:
        return weak
    strong = np.zeros(n, bool)
    strong[np.unique(lab[ink >= hi])] = True
    strong[0] = False
    return strong[lab].astype(np.uint8)


def _hollow_blobs(mask: np.ndarray, max_w: float) -> np.ndarray:
    """Solid black areas wider than max_w px become their outline."""
    r = max(1, int(round(max_w / 2)))
    k = _ell(2 * r + 1)
    core = cv2.erode(mask, k)
    if not core.any():
        return mask
    blob = cv2.dilate(core, k) & mask
    inner = cv2.erode(blob, _ell(2 * max(1, r // 2) + 1))
    return mask & (1 - inner)


def _drop_short(mask: np.ndarray, min_len, protect: np.ndarray | None = None, protect_len=None) -> np.ndarray:
    """Drop components whose bounding-box diagonal is under min_len px (number or per-pixel map,
    read at the component's centre). Inside `protect` (faces) the limit is protect_len (map)."""
    n, lab, stats, cen = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n <= 1:
        return mask
    ext = np.hypot(stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT])
    cy = np.clip(cen[:, 1].round().astype(int), 0, mask.shape[0] - 1)
    cx = np.clip(cen[:, 0].round().astype(int), 0, mask.shape[1] - 1)
    lim = min_len[cy, cx] if isinstance(min_len, np.ndarray) else min_len
    keep = ext >= lim
    if protect is not None:
        fw = protect_len[cy, cx]
        keep = np.where(fw > 0, ext >= fw, keep)
    keep[0] = False
    return keep[lab].astype(np.uint8)


def _bridge_gaps(sk: np.ndarray, max_gap: float, look: int = 5) -> tuple[np.ndarray, int]:
    """Every loose line end is prolonged straight ahead and joined to the first line within max_gap px."""
    G = int(round(max_gap))
    if G < 3:
        return sk, 0
    cnt = cv2.filter2D(sk, cv2.CV_8U, _K3, borderType=cv2.BORDER_CONSTANT)
    ys, xs = np.nonzero((sk == 1) & (cnt == 2))
    if not len(ys):
        return sk, 0
    k = 2 * look + 1
    off = np.arange(-look, look + 1, dtype=np.float32)
    f = sk.astype(np.float32)
    n = cv2.boxFilter(f, -1, (k, k), normalize=False, borderType=cv2.BORDER_CONSTANT)
    sx = cv2.filter2D(f, cv2.CV_32F, np.tile(off, (k, 1)), borderType=cv2.BORDER_CONSTANT)
    sy = cv2.filter2D(f, cv2.CV_32F, np.tile(off[:, None], (1, k)), borderType=cv2.BORDER_CONSTANT)
    dx = -sx[ys, xs] / n[ys, xs]
    dy = -sy[ys, xs] / n[ys, xs]
    norm = np.hypot(dx, dy)
    ok = norm > 0.5
    ys, xs, dx, dy = ys[ok], xs[ok], dx[ok] / norm[ok], dy[ok] / norm[ok]
    H, W = sk.shape
    fat = cv2.dilate(sk, _U3)
    t = np.arange(3, G + 1, dtype=np.float32)
    px = np.rint(xs[:, None] + dx[:, None] * t[None]).astype(np.int32)
    py = np.rint(ys[:, None] + dy[:, None] * t[None]).astype(np.int32)
    inside = (px >= 0) & (px < W) & (py >= 0) & (py < H)
    hit = np.zeros(px.shape, bool)
    hit[inside] = fat[py[inside], px[inside]] > 0
    first = hit.argmax(axis=1)
    has = hit.any(axis=1)
    out = sk.copy()
    for i in np.nonzero(has)[0]:
        j = first[i]
        cv2.line(out, (int(xs[i]), int(ys[i])), (int(px[i, j]), int(py[i, j])), 1, 1)
    return out, int(has.sum())


def _declutter(sk: np.ndarray, px_mm: float, max_density, win_mm: float = 7.0, keep_mm: float = 9.0,
               crumb_mm: float = 7.0, protect: np.ndarray | None = None) -> tuple[np.ndarray, float]:
    """Thin out texture (grass, foliage, crowds, wallpaper): where there is more than max_density mm of
    line per mm^2 only strokes that run at least keep_mm without a junction stay.
    -> (skeleton, share of the picture that was too dense)"""
    win = _odd(win_mm * px_mm)
    dens = cv2.boxFilter(sk.astype(np.float32), -1, (win, win)) * px_mm
    dense = dens > max_density
    if protect is not None:
        dense &= ~protect
    share = float(dense.mean())
    if not dense.any():
        return sk, 0.0
    cnt = cv2.filter2D(sk, cv2.CV_8U, _K3, borderType=cv2.BORDER_CONSTANT)
    junction = ((sk == 1) & (cnt >= 4)).astype(np.uint8)
    seg = sk & (1 - cv2.dilate(junction, _U3))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(seg, connectivity=8)
    long_seg = stats[:, cv2.CC_STAT_AREA] >= keep_mm * px_mm
    long_seg[0] = False
    keep_long = cv2.dilate(long_seg[lab].astype(np.uint8), np.ones((5, 5), np.uint8)) & sk
    out = (sk & (~dense).astype(np.uint8)) | keep_long
    n, lab, stats, _ = cv2.connectedComponentsWithStats(out, connectivity=8)
    ext = np.hypot(stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT])
    near = cv2.dilate(dense.astype(np.uint8), np.ones((win, win), np.uint8)) > 0
    touched = np.zeros(n, bool)
    touched[np.unique(lab[near & (out > 0)])] = True
    drop = touched & (ext < crumb_mm * px_mm)
    drop[0] = False
    out[drop[lab]] = 0
    return out, share


def _drop_frame(sk: np.ndarray, band: float = 0.07, run: float = 0.22,
                protect: np.ndarray | None = None) -> np.ndarray:
    """Scanned prints: long straight lines parallel to the picture edge inside the outer band are a
    photo frame, not part of the picture. Nothing inside `protect` (the subject and what touches it)
    is taken for a frame: a hem or a shoulder near the lower edge is a line of the picture."""
    h, w = sk.shape
    out = sk.copy()
    fat = cv2.dilate(sk, np.ones((13, 13), np.uint8))       # a scanned edge is never quite straight
    bh, bw = max(2, int(h * band)), max(2, int(w * band))
    lh, lw = max(8, int(w * run)), max(8, int(h * run))
    hor = cv2.morphologyEx(fat, cv2.MORPH_OPEN, np.ones((1, lh), np.uint8))
    ver = cv2.morphologyEx(fat, cv2.MORPH_OPEN, np.ones((lw, 1), np.uint8))
    zone_h = np.zeros((h, w), np.uint8)
    zone_h[:bh] = 1
    zone_h[h - bh:] = 1
    zone_v = np.zeros((h, w), np.uint8)
    zone_v[:, :bw] = 1
    zone_v[:, w - bw:] = 1
    kill = cv2.dilate((hor & zone_h) | (ver & zone_v), np.ones((15, 15), np.uint8))
    if protect is not None:
        kill &= 1 - protect.astype(np.uint8)
    out &= 1 - kill
    return out


def _smooth_skeleton(sk: np.ndarray, sigma: float, protect: np.ndarray | None = None) -> np.ndarray:
    """Iron out the pixel wobble of a skeleton: blur it, cut a narrow band around the ridge, thin again."""
    if sigma < 0.8:
        return sk
    b = cv2.GaussianBlur(sk.astype(np.float32), (0, 0), sigma)
    peak = 1.0 / (np.sqrt(2 * np.pi) * sigma)
    out = _thin((b > 0.6 * peak).astype(np.uint8))
    if protect is not None:
        out = np.where(protect, sk, out).astype(np.uint8)
    return out


def _ellipse_mask(h: int, w: int, feather: float = 0.35) -> np.ndarray:
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    r = np.sqrt(((xx - (w - 1) / 2) / (w / 2)) ** 2 + ((yy - (h - 1) / 2) / (h / 2)) ** 2)
    return np.clip((1.0 - r) / feather, 0.0, 1.0)


def _shrink_keep_lines(ink: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    f = ink.shape[1] / size[0]
    if f > 1.3:
        k = int(round(f))
        if k >= 2:
            ink = cv2.dilate(ink, _ell(k))
        return cv2.resize(ink, size, interpolation=cv2.INTER_AREA)
    return cv2.resize(ink, size, interpolation=cv2.INTER_LANCZOS4 if f < 1 else cv2.INTER_AREA)


def _face_layer(rgb, faces, comp_wh, face_px: int, big_px: int, max_up: float = 3.0,
                context: float = 1.7, inner: float = 1.3):
    """Read every face again at a canonical size. -> (ink, weight, face width map, count) at compose size."""
    W, H = comp_wh
    sh, sw = rgb.shape[:2]
    s = W / sw
    ink = np.zeros((H, W), np.float32)
    wgt = np.zeros((H, W), np.float32)
    facew = np.zeros((H, W), np.float32)
    n = 0
    for (x, y, w, h, _sc, _marks) in faces:
        side = max(w, h)
        cx, cy = x + w / 2, y + h / 2 - 0.05 * h
        half = side * context / 2
        x0, y0 = int(max(0, cx - half)), int(max(0, cy - half))
        x1, y1 = int(min(sw, cx + half)), int(min(sh, cy + half))
        if x1 - x0 < 12 or y1 - y0 < 12:
            continue
        # a small face is enlarged to face_px; a big close-up is reduced to big_px (loses wrinkles)
        target = face_px if side * s <= face_px else max(face_px, min(big_px, side * s))
        z = min(max_up, target / side)
        crop = rgb[y0:y1, x0:x1]
        cw, ch = max(16, round((x1 - x0) * z)), max(16, round((y1 - y0) * z))
        crop = cv2.resize(crop, (cw, ch), interpolation=cv2.INTER_CUBIC if z > 1 else cv2.INTER_AREA)
        if z < 0.7:                                   # big close-up: calm the skin texture
            crop = cv2.bilateralFilter(crop, 5, 25, 3)
        fi = _contour(crop)
        X0, Y0, X1, Y1 = round(x0 * s), round(y0 * s), round(x1 * s), round(y1 * s)
        X1, Y1 = min(W, max(X1, X0 + 2)), min(H, max(Y1, Y0 + 2))
        fi = _shrink_keep_lines(fi, (X1 - X0, Y1 - Y0))
        m = np.zeros((Y1 - Y0, X1 - X0), np.float32)
        iw, ih = side * inner * s, side * inner * 1.15 * s
        mx0, my0 = int(round(cx * s - iw / 2)) - X0, int(round(cy * s - ih / 2)) - Y0
        em = _ellipse_mask(max(2, int(round(ih))), max(2, int(round(iw))))
        ax0, ay0 = max(0, mx0), max(0, my0)
        ax1, ay1 = min(m.shape[1], mx0 + em.shape[1]), min(m.shape[0], my0 + em.shape[0])
        if ax1 <= ax0 or ay1 <= ay0:
            continue
        m[ay0:ay1, ax0:ax1] = em[ay0 - my0:ay1 - my0, ax0 - mx0:ax1 - mx0]
        reg = (slice(Y0, Y1), slice(X0, X1))
        better = m > wgt[reg]
        ink[reg] = np.where(better, fi, ink[reg])
        facew[reg] = np.where(better & (m > 0), side * s, facew[reg])
        wgt[reg] = np.maximum(wgt[reg], m)
        n += 1
    return ink, wgt, facew, n


def _own_dark_lines(rgb_c: np.ndarray, px_mm: float, alpha_c: np.ndarray | None):
    """Drawings: the picture's own dark strokes. -> (strokes 0/1 to be thinned, small solid dots 0/1)"""
    g = cv2.cvtColor(rgb_c, cv2.COLOR_RGB2GRAY)
    dark = (g < 110).astype(np.uint8)
    if alpha_c is not None:
        dark &= (alpha_c > 0.5).astype(np.uint8)
    # only "lines on light paper": a mostly dark picture or one without paper has no strokes of its own
    if dark.mean() > 0.35 or not dark.any():
        return np.zeros_like(dark), np.zeros_like(dark)
    if float((g > 200).mean()) < 0.5:
        # coloured ground: no strokes to take over, but small round near-black marks are pupils,
        # noses and buttons all the same
        dots = np.zeros_like(dark)
        deep = dark & (g < 80).astype(np.uint8)
        n, lab, stats, _ = cv2.connectedComponentsWithStats(deep, connectivity=8)
        for i in range(1, min(n, 400)):
            x, y = stats[i, cv2.CC_STAT_LEFT], stats[i, cv2.CC_STAT_TOP]
            w, h, a = stats[i, cv2.CC_STAT_WIDTH], stats[i, cv2.CC_STAT_HEIGHT], stats[i, cv2.CC_STAT_AREA]
            if 0.8 * px_mm <= max(w, h) <= 14.0 * px_mm and max(w, h) <= 1.7 * min(w, h) and a >= 0.55 * w * h:
                # a pupil with its white highlight is ONE solid dot (the highlight hole is filled)
                sel = (lab[y:y + h, x:x + w] == i).astype(np.uint8)
                pts = cv2.findNonZero(sel)
                solid_dot = np.zeros_like(sel)
                cv2.fillConvexPoly(solid_dot, cv2.convexHull(pts), 1)
                dots[y:y + h, x:x + w] |= solid_dot
        return np.zeros_like(dark), dots
    r = max(2, int(round(1.6 * px_mm)))                # strokes are thinner than ~3 mm
    fat = cv2.morphologyEx(dark, cv2.MORPH_OPEN, _ell(2 * r + 1))
    strokes = dark & (1 - cv2.dilate(fat, _U3))
    dots = np.zeros_like(dark)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(fat, connectivity=8)
    for i in range(1, n):
        ext = max(stats[i, cv2.CC_STAT_WIDTH], stats[i, cv2.CC_STAT_HEIGHT])
        # pupils, noses, buttons stay solid black; so do bigger near-black shapes (cartoon eyes)
        if ext <= 12 * px_mm or (ext <= 30 * px_mm and float(g[lab == i].mean()) < 60):
            dots[lab == i] = 1
    # dark specks too small for the test above but compact: pupils, freckles, buttons
    n, lab, stats, _ = cv2.connectedComponentsWithStats(strokes, connectivity=8)
    for i in range(1, n):
        w, h, a = stats[i, cv2.CC_STAT_WIDTH], stats[i, cv2.CC_STAT_HEIGHT], stats[i, cv2.CC_STAT_AREA]
        if 1.0 * px_mm <= max(w, h) <= 4.5 * px_mm and max(w, h) <= 1.7 * min(w, h) and a >= 0.6 * w * h:
            dots[lab == i] = 1
    strokes &= 1 - dots
    big = fat & (1 - dots)
    edge = big & (1 - cv2.erode(big, _ell(_odd(0.8 * px_mm) + 2)))    # big dark areas: outline only
    strokes |= edge
    return strokes, dots


def _colour_edges(rgb: np.ndarray, drawing: bool, long_side: int = 1024) -> np.ndarray:
    """The second source of lines: borders between areas of different colour (CIE Lab difference
    across a few pixels). Finds what the line model overlooks: a red jumper against a brown
    table, fruit of one colour lying side by side, a yellow sun in a blue sky.
    -> 0/1 at the reduced size (long side `long_side`), bands a few pixels wide"""
    s = _resize_long(rgb, long_side)
    if drawing:
        s = cv2.medianBlur(s, 3)                        # anti-aliasing and JPEG specks
        k, weak, strong = 3, COLOUR_EDGE["draw_weak"], COLOUR_EDGE["draw_strong"]
    else:
        for _ in range(3):                              # photographs: texture and noise away, steps stay
            s = cv2.bilateralFilter(s, 9, 30, 6)
        k, weak, strong = 3, COLOUR_EDGE["photo_weak"], COLOUR_EDGE["photo_strong"]
    lab = cv2.cvtColor(s.astype(np.float32) / 255.0, cv2.COLOR_RGB2LAB)
    ker = np.ones((k, k), np.uint8)
    de = cv2.dilate(lab, ker) - cv2.erode(lab, ker)
    de = np.sqrt((de * de).sum(axis=2))
    e = _hysteresis(de, weak, strong)
    if not drawing:
        # a colour border is a narrow band; where the "border" is an area it is texture (leaves, gravel)
        blob = cv2.morphologyEx(e, cv2.MORPH_OPEN, _ell(7))
        e &= 1 - cv2.dilate(blob, _ell(9))
    return e


def _segments(sk: np.ndarray):
    """The strokes between junctions. -> (count, labels, length in px per label)"""
    code = cv2.filter2D(sk, cv2.CV_8U, _NB, borderType=cv2.BORDER_CONSTANT)
    junction = cv2.LUT(code, _LJ) & sk                  # three or more branches leave the pixel
    seg = sk & (1 - cv2.dilate(junction, _U3))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(seg, connectivity=8)
    return n, lab, stats[:, cv2.CC_STAT_AREA].astype(np.float32)


def _drop_hatching(sk: np.ndarray, px_mm: float, narrow_px: float, protect: np.ndarray | None = None,
                   short_mm=(2.5, 26.0), reach_mm: float = 20.0, apart_mm: float = 1.0,
                   mates: int = 3, angle: float = 16.0) -> tuple[np.ndarray, int]:
    """Hatching, pencil shading, vents, the pickets of a fence: rows of short straight strokes that
    lie side by side. Nobody can colour between them and joined up they turn into scribble, so
    they are taken out. A stroke goes when at least `mates` others of about its length run
    parallel beside it within reach_mm, and it either has a loose end or stands closer to its
    neighbour than narrow_px (a row of wide closed cells - a bookshelf - stays).
    -> (skeleton, strokes removed)"""
    n, lab, length = _segments(sk)
    if n <= mates + 1:
        return sk, 0
    ys, xs = np.nonzero(lab)
    l = lab[ys, xs]
    cnt = np.maximum(length.astype(np.float64), 1.0)
    mx = np.bincount(l, weights=xs, minlength=n) / cnt
    my = np.bincount(l, weights=ys, minlength=n) / cnt
    dx, dy = xs - mx[l], ys - my[l]
    sxx = np.bincount(l, weights=dx * dx, minlength=n) / cnt
    syy = np.bincount(l, weights=dy * dy, minlength=n) / cnt
    sxy = np.bincount(l, weights=dx * dy, minlength=n) / cnt
    tr, det = sxx + syy, sxx * syy - sxy * sxy
    disc = np.sqrt(np.maximum(tr * tr / 4 - det, 0.0))
    span = np.sqrt(12.0 * (tr / 2 + disc))               # length of a straight stroke with this spread
    bend = np.sqrt(np.maximum(tr / 2 - disc, 0.0))
    theta = 0.5 * np.arctan2(2 * sxy, sxx - syy)
    # (a thinned slanting stroke is a staircase: its pixel count misstates its length, `span` does not)
    cand = (span >= short_mm[0] * px_mm) & (span <= short_mm[1] * px_mm) \
        & (bend <= 0.035 * span + 0.8) & (length <= 1.6 * span)
    cand[0] = False
    if protect is not None:
        cy = np.clip(my.round().astype(int), 0, sk.shape[0] - 1)
        cx = np.clip(mx.round().astype(int), 0, sk.shape[1] - 1)
        cand &= ~protect[cy, cx]
    idx = np.nonzero(cand)[0]
    if len(idx) <= mates:
        return sk, 0
    if len(idx) > 2500:                                  # a forest of strokes: the longest ones
        idx = idx[np.argsort(-span[idx])[:2500]]
    X, Y, TH, LEN = mx[idx], my[idx], theta[idx], span[idx]
    ddx, ddy = X[None, :] - X[:, None], Y[None, :] - Y[:, None]
    dth = np.abs(TH[None, :] - TH[:, None])
    dth = np.minimum(dth, np.pi - dth)
    c, s_ = np.cos(TH)[:, None], np.sin(TH)[:, None]
    along = np.abs(c * ddx + s_ * ddy)
    perp = np.abs(-s_ * ddx + c * ddy)
    ratio = LEN[None, :] / LEN[:, None]
    ok = (dth <= np.deg2rad(angle)) & (perp >= apart_mm * px_mm) & (perp <= reach_mm * px_mm) \
        & (along <= 1.5 * np.maximum(LEN[None, :], LEN[:, None])) & (ratio >= 0.4) & (ratio <= 2.5)
    core = ok.sum(axis=1) >= mates
    core |= (ok & core[None, :]).sum(axis=1) >= 2         # the two strokes at each end of a row
    if not core.any():
        return sk, 0
    nearest = np.where(ok & core[None, :], perp, np.inf).min(axis=1)
    # a loose end = the stroke meets a junction at fewer than two places (counting end pixels fails
    # on the staircase a thinned slanting stroke is made of)
    code = cv2.filter2D(sk, cv2.CV_8U, _NB, borderType=cv2.BORDER_CONSTANT)
    junction = cv2.LUT(code, _LJ) & sk
    near = ((lab > 0) & (cv2.dilate(junction, np.ones((5, 5), np.uint8)) > 0)).astype(np.uint8)
    nt, tl, tstats, _ = cv2.connectedComponentsWithStats(near, connectivity=8)
    meets = np.zeros(n, np.int32)
    if nt > 1:
        ty, tx = np.nonzero(tl)
        owner = np.zeros(nt, np.int64)
        owner[tl[ty, tx]] = lab[ty, tx]
        meets = np.bincount(owner[1:], minlength=n).astype(np.int32)
    has_end = meets < 2
    go = core & (has_end[idx] | (nearest < narrow_px))
    drop = np.zeros(n, bool)
    drop[idx[go]] = True
    return sk & (1 - drop[lab].astype(np.uint8)), int(go.sum())


def _hatch_outline(removed: np.ndarray, solid: np.ndarray, px_mm: float, gap: float,
                   min_mm: float = 8.0) -> np.ndarray:
    """The strokes of a row of hatching that lay on the subject, merged into one area; its outline
    (thinned, 0/1) replaces them. Rows smaller than min_mm across, or off the subject, give nothing."""
    if not removed.any():
        return np.zeros_like(removed)
    k = _odd(gap)
    area = cv2.morphologyEx(cv2.dilate(removed, _U3), cv2.MORPH_CLOSE, _ell(k))
    area = cv2.morphologyEx(area, cv2.MORPH_OPEN, _ell(_odd(0.5 * k)))
    n, lab, stats, cen = cv2.connectedComponentsWithStats(area, connectivity=8)
    keep = np.zeros(n, bool)
    for i in range(1, n):
        w, h = stats[i, cv2.CC_STAT_WIDTH], stats[i, cv2.CC_STAT_HEIGHT]
        if min(w, h) < min_mm * px_mm:
            continue
        sel = lab[stats[i, 1]:stats[i, 1] + h, stats[i, 0]:stats[i, 0] + w] == i
        if float(solid[stats[i, 1]:stats[i, 1] + h, stats[i, 0]:stats[i, 0] + w][sel].mean()) >= 0.6:
            keep[i] = True
    if not keep.any():
        return np.zeros_like(removed)
    region = keep[lab].astype(np.uint8)
    ring = region & (1 - cv2.erode(region, _U3))
    return _thin(ring)


def _subject_from_strokes(ink: np.ndarray, thr: float) -> np.ndarray | None:
    """No subject model at hand: the biggest shape that the strokes close off, read from the soft
    ink map. Small gaps in the outline are bridged; the lower page edge closes a shape (a portrait
    is cut off there). -> mask 0..1 at the size of `ink`, or None when nothing convincing is found"""
    H, W = ink.shape
    s = 512.0 / max(H, W)
    small = cv2.resize(ink, (max(8, round(W * s)), max(8, round(H * s))), interpolation=cv2.INTER_AREA)
    b = (small >= 0.5 * thr).astype(np.uint8)
    by, bx = int(round(0.06 * b.shape[0])), int(round(0.06 * b.shape[1]))
    b[:by] = 0                                           # the mount of a scanned print closes nothing
    b[:, :bx] = 0
    b[:, b.shape[1] - bx:] = 0
    r = 3
    wall = cv2.dilate(b, _ell(2 * r + 1))
    pad = cv2.copyMakeBorder(wall, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
    pad[-1, :] = 1
    n, lab = cv2.connectedComponents(1 - pad, connectivity=4)
    if n <= 2:
        return None
    outside = np.zeros(n, bool)
    outside[np.unique(np.concatenate([lab[0], lab[:, 0], lab[:, -1]]))] = True
    outside[0] = True                                    # label 0 = the walls
    enclosed = (~outside[lab]).astype(np.uint8)[1:-1, 1:-1]
    if not enclosed.any():
        return None
    body = cv2.dilate(enclosed, _ell(2 * r + 1))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(body, connectivity=8)
    best, best_area = 0, 0
    for i in range(1, n):
        x, w_, a = stats[i, cv2.CC_STAT_LEFT], stats[i, cv2.CC_STAT_WIDTH], stats[i, cv2.CC_STAT_AREA]
        if x <= 1 and x + w_ >= body.shape[1] - 1:       # from edge to edge: the ground, not a subject
            continue
        if a > best_area:
            best, best_area = i, a
    if not best or not 0.05 * body.size < best_area < 0.75 * body.size:
        return None
    return cv2.resize((lab == best).astype(np.float32), (W, H), interpolation=cv2.INTER_LINEAR)


def _face_points(face, s: float) -> dict:
    """Eyes, nose and mouth of a detected face in compose pixels (YuNet marks; from the box when
    the marks make no sense)."""
    x, y, w, h, _sc, marks = face
    p = np.array(marks, np.float32).reshape(5, 2)
    d = float(np.hypot(*(p[1] - p[0])))
    side = max(w, h)
    inside = bool(((p[:, 0] > x - 0.2 * w) & (p[:, 0] < x + 1.2 * w) & (p[:, 1] > y - 0.2 * h)
                   & (p[:, 1] < y + 1.2 * h)).all())
    if not inside or not 0.2 * side <= d <= 0.8 * side or p[3:, 1].mean() <= p[:2, 1].mean():
        p = np.array([[x + 0.3 * w, y + 0.4 * h], [x + 0.7 * w, y + 0.4 * h], [x + 0.5 * w, y + 0.6 * h],
                      [x + 0.36 * w, y + 0.78 * h], [x + 0.64 * w, y + 0.78 * h]], np.float32)
        d = 0.4 * w
    p = p * s
    eyes, mouth = (p[0] + p[1]) / 2, (p[3] + p[4]) / 2
    down = mouth - eyes
    down = down / max(1e-6, float(np.hypot(*down)))
    return dict(re=p[0], le=p[1], nose=p[2], mr=p[3], ml=p[4], d=max(2.0, d * s), side=side * s,
                c=(eyes + mouth) / 2, eyes=eyes, mouth=mouth, down=down,
                right=np.array([down[1], -down[0]], np.float32))


def _arc(canvas: np.ndarray, a, b, sag_vec) -> None:
    """A gentle curve from a to b that sags by sag_vec in the middle, 1 px wide."""
    a, b = np.asarray(a, np.float32), np.asarray(b, np.float32)
    ctrl = (a + b) / 2 + 2.0 * np.asarray(sag_vec, np.float32)
    t = np.linspace(0.0, 1.0, 24, dtype=np.float32)[:, None]
    pts = (1 - t) ** 2 * a + 2 * t * (1 - t) * ctrl + t ** 2 * b
    cv2.polylines(canvas, [np.rint(pts).astype(np.int32)], False, 1, 1)


def _ellipse(shape, centre, rx: float, ry: float, down=None) -> np.ndarray:
    """Filled ellipse as 0/1 mask (ry along `down`, the direction from the eyes to the mouth)."""
    m = np.zeros(shape, np.uint8)
    ang = 0.0 if down is None else float(np.degrees(np.arctan2(down[1], down[0]))) - 90.0
    cv2.ellipse(m, (int(round(float(centre[0]))), int(round(float(centre[1])))),
                (max(1, int(round(rx))), max(1, int(round(ry)))), ang, 0, 360, 1, -1)
    return m


# ---------------------------------------------------------------- main
def to_coloring(im: Image.Image, *, line: str | float = "normal", detail: str = "normal",
                kind: str = "auto", pages_long: int = 1, out_long: int | None = None,
                dpi: float = 300.0, background: str = "simple", info: dict | None = None,
                on_step=None, **over) -> Image.Image:
    """Picture -> colouring page (PIL "L": 255 paper, 0 line, grey only on the 1 px line edge).

    line        "thin" | "normal" | "bold" or a pen width in paper mm              (선 굵기)
    detail      "simple" | "normal" | "detailed"                                   (단순하게 / 자세하게)
    kind        "auto" | "photo" | "drawing"
    pages_long  1 = one A4 page; k = mural whose long side is k sheets (the result is still ONE image)
    out_long    long side of the result in px (default 3508 for one page, min(3508*k, 8192) for a mural)
    background  "simple" (big shapes only) | "keep" | "drop" (subject only)
    info        dict that receives timings, counts and info["warnings"] (keys of MESSAGES_KO)
    on_step     on_step(name) is called when a stage starts: "faces", "lines", "subject",
                "clean", "draw" (for progress messages)
    over        expert overrides of the preset values
    """
    P = dict(PRESETS[detail if detail in PRESETS else "normal"])
    step = on_step or (lambda name: None)
    if isinstance(line, str) and line not in LINE_MM:
        line = "normal"
    P.update(dict(comp_long=2048, close_mm=0.25, gap_mm=1.5, blob_mm=3.0, spur_mm=0.8,
                  face_px=176, face_big_px=260, face_line=0.035, face_min_mm=6.0, face_full_mm=22.0,
                  face_max=12, face_marks=True, colour_edges=True,
                  colour_min_mm=10.0, colour_apart_mm=1.2, colour_apart_u=2.2, hatching=True, stroke_subject=True,
                  outline_bold=1.0, bg_pen=0.9, add_outline=True, drawing_close_mm=2.0, smooth_px=0.8, smooth_line_mm=0.3, busy_ink=0.10))
    k = max(1, int(pages_long))
    if k > 1:                                           # mural: faces may keep a little more
        P.update(face_px=200, face_big_px=320, face_max=24)
    P.update(over)
    line_mm = LINE_MM[line] if isinstance(line, str) else float(line)
    if k > 1 and isinstance(line, str):
        line_mm = line_mm * min(k ** 0.5, MURAL_PEN_MAX)    # paper mm on each sheet; keeps the whole readable
    line_pic = line_mm / k                              # pen width in picture mm
    if out_long is None:
        out_long = PAGE_LONG if k == 1 else min(PAGE_LONG * k, 8192)
    T: dict[str, float] = {}
    warn: list[str] = []
    t0 = time.perf_counter()

    rgb, alpha = _to_rgb_alpha(im)
    sh, sw = rgb.shape[:2]
    # the line model needs 8 px on the short side of every pass (the smallest pass is 256 px long)
    if min(sh, sw) < MIN_SIDE:
        raise UserError("사진이 너무 작아요. 더 큰 사진으로 해 주세요")
    if max(sh, sw) > MAX_ASPECT * min(sh, sw):
        raise UserError("사진이 너무 길쭉해요. 다른 사진으로 해 주세요")
    if max(sh, sw) < 600:
        warn.append("too_small")
    drawing = _looks_like_drawing(rgb) if kind == "auto" else (kind == "drawing")
    if not drawing and alpha is None:
        g = cv2.cvtColor(_resize_long(rgb, 256), cv2.COLOR_RGB2GRAY)
        if float(np.percentile(g, 90)) < 100:
            warn.append("too_dark")
    src = rgb if (drawing or alpha is not None) else _normalise_tone(rgb)

    comp_long = min(P["comp_long"], max(out_long, 1024))
    cs = comp_long / max(sw, sh)
    CW, CH = max(8, round(sw * cs)), max(8, round(sh * cs))
    os_ = out_long / max(sw, sh)
    OW, OH = max(1, round(sw * os_)), max(1, round(sh * os_))
    px_mm = comp_long / 297.0                           # compose px per picture mm (A4 long side)

    # ---- nothing to draw (one flat colour, fully transparent): an empty page, no stray frame line
    # judged on the full picture: a thin small drawing on a big white sheet is a few hundred pixels,
    # which a small copy or a percentile range would wash out
    flat = _resize_long(rgb, 256).reshape(-1, 3)
    lo_, hi_ = np.percentile(flat, [0.5, 99.5], axis=0)
    is_flat = float((hi_ - lo_).max()) < 6.0
    if is_flat:
        med = np.median(flat, axis=0).astype(np.int16)
        off = 0
        for r0 in range(0, rgb.shape[0], 512):          # in bands: a 12 MP picture as int16 is 72 MB
            band_ = np.abs(rgb[r0:r0 + 512].astype(np.int16) - med).max(axis=2) > 6
            if alpha is not None:
                band_ &= alpha[r0:r0 + 512] > 0
            off += int(np.count_nonzero(band_))
        is_flat = off <= 1e-5 * rgb.shape[0] * rgb.shape[1]
    if is_flat:
        out = Image.new("L", (OW, OH), 255)
        out.info["dpi"] = (dpi, dpi)
        warn = [w for w in warn if w != "too_dark"] + ["few_lines"]
        if info is not None:
            info.update(times={"total": round(time.perf_counter() - t0, 3)}, warnings=warn, drawing=bool(drawing),
                        faces_found=0, faces_redrawn=0, faces_plain=0, faces_too_small=0, subject=False,
                        subject_from_strokes=False, ink_share=0.0, line_density=0.0, dense_share=0.0, raw_ink=0.0,
                        bridged=0, out_wh=[OW, OH], n_ends_before=0, n_ends=0, n_cells_closed=0,
                        n_loose_dropped=0, n_sil_support=None, n_sil_used=False, n_hatch=0, n_colour=0,
                        n_face_drawn=0, line_mm_paper=round(line_mm, 2), pages_long=k, blank=True)
        return out

    # ---- faces
    step("faces")
    t = time.perf_counter()
    faces = []
    if not drawing:
        ds = min(1.0, 2400 / max(sw, sh))
        det = src if ds == 1.0 else cv2.resize(src, (round(sw * ds), round(sh * ds)), interpolation=cv2.INTER_AREA)
        faces = [(x / ds, y / ds, w / ds, h / ds, sc, tuple(v / ds for v in marks))
                 for (x, y, w, h, sc, marks) in _detect_faces(det)]
    mm_per_src = 297.0 / max(sw, sh)
    n_all = len(faces)
    # by the width of the face on the printed sheet: big faces are read again by the line model,
    # small ones become a plain face (outline, two eyes, a mouth), tiny ones stay an outline
    by_size = sorted(faces, key=lambda f: -f[2] * f[3])
    paper_mm = [max(f[2], f[3]) * mm_per_src * k for f in by_size]
    faces_ok = [f for f, mm in zip(by_size, paper_mm) if mm >= P["face_full_mm"]][:P["face_max"]]
    faces_min = [f for f, mm in zip(by_size, paper_mm) if mm >= P["face_min_mm"]][len(faces_ok):]
    n_tiny = n_all - len(faces_ok) - len(faces_min)
    T["detect"] = time.perf_counter() - t

    # ---- model: whole picture, and a coarse reading for the background
    step("lines")
    t = time.perf_counter()
    work = P["work"]
    small = _resize_long(src, work, 4)
    if not drawing and P["presmooth"] > 0:
        d = max(3, int(round(P["presmooth"] * 2)) | 1)
        for _ in range(2):
            small = cv2.bilateralFilter(small, d, 30, P["presmooth"] * 2)
    ink = _contour(small)
    up = CW / ink.shape[1]
    big = cv2.resize(ink, (CW, CH), interpolation=cv2.INTER_LANCZOS4 if up > 1 else cv2.INTER_AREA)
    if up > 1.5:
        big = cv2.GaussianBlur(big, (0, 0), 0.3 * up)
    big = np.clip(big, 0, 1)
    T["model"] = time.perf_counter() - t

    # ---- subject
    step("subject")
    t = time.perf_counter()
    subj = None          # soft 0..1 at compose size, 1 = subject
    from_strokes = False
    solid = None
    if background != "keep":
        if alpha is not None:
            m = cv2.resize(alpha, (CW, CH), interpolation=cv2.INTER_AREA)
        elif not drawing:
            m = _subject_mask(_resize_long(src, 1024))
            if m is not None:
                m = cv2.resize(m, (CW, CH), interpolation=cv2.INTER_LINEAR)
            elif P["stroke_subject"]:                    # no subject model: what the strokes enclose
                m = _subject_from_strokes(big, P["thr"])
                from_strokes = m is not None
        else:
            m = None
        if m is not None:
            frac = float((m > 0.5).mean())
            if 0.02 < frac < 0.85:
                sb = (m > 0.5).astype(np.uint8)
                kk = _ell(_odd(1.2 * px_mm))
                sb = cv2.morphologyEx(cv2.morphologyEx(sb, cv2.MORPH_OPEN, kk), cv2.MORPH_CLOSE, kk)
                n, lab, stats, _ = cv2.connectedComponentsWithStats(sb, connectivity=8)
                keep = stats[:, cv2.CC_STAT_AREA] >= 0.002 * sb.size
                keep[0] = False
                solid = keep[lab].astype(np.uint8)
                if solid.any():
                    grow = cv2.dilate(solid, _ell(_odd(3.0 * px_mm)))
                    subj = cv2.GaussianBlur(grow.astype(np.float32), (0, 0), 1.5 * px_mm)
                else:
                    solid = None
    T["subject"] = time.perf_counter() - t

    # ---- faces: canonical re-reading
    t = time.perf_counter()
    facew = np.zeros((CH, CW), np.float32)
    nf = 0
    if faces_ok:
        fink, fw, facew, nf = _face_layer(src, faces_ok, (CW, CH), P["face_px"], P["face_big_px"])
        big = big * (1 - fw) + fink * fw
        if subj is not None:
            subj = np.maximum(subj, fw)
    if subj is not None and faces:
        pb = np.zeros((CH, CW), np.uint8)
        for (x, y, w, h, _sc, _marks) in faces:
            cv2.ellipse(pb, (int((x + w / 2) * cs), int((y + 0.4 * h) * cs)),
                        (max(1, int(0.8 * w * cs)), max(1, int(0.95 * h * cs))), 0, 0, 360, 1, -1)     # head
            x0, x1 = int((x - 0.9 * w) * cs), int((x + 1.9 * w) * cs)
            y0, y1 = int((y + 1.1 * h) * cs), int((y + 7.5 * h) * cs)                               # body
            cv2.rectangle(pb, (max(0, x0), max(0, y0)), (min(CW - 1, x1), min(CH - 1, y1)), 1, -1)
        subj = np.maximum(subj, cv2.GaussianBlur(pb.astype(np.float32), (0, 0), 1.5 * px_mm))
    T["faces"] = time.perf_counter() - t

    # ---- background: big shapes only
    t = time.perf_counter()
    bgm = None
    raw_ink = float((big >= P["thr"]).mean())
    if subj is None and not drawing and background != "keep" and raw_ink > P["busy_ink"]:
        # no clear subject and lines everywhere (street, forest): the whole picture is "background"
        subj = np.zeros((CH, CW), np.float32)
        if faces_ok:
            subj = np.maximum(subj, fw)
        P["bg_min_line_mm"] = min(P["bg_min_line_mm"], 2.0 * P["min_line_mm"])
        P["bg_density"] = max(P["bg_density"], 0.35)
        P["bg_scale"] = max(P["bg_scale"], 0.5)
    if subj is not None and not (drawing and alpha is None):
        if background == "drop" or alpha is not None:
            big = big * subj
        else:
            cw_ = _resize_long(src, max(256, int(work * P["bg_scale"])), 4)
            cw_ = cv2.bilateralFilter(cw_, 7, 30, 6)
            coarse = cv2.resize(_contour(cw_), (CW, CH), interpolation=cv2.INTER_LINEAR)
            coarse = np.clip(cv2.GaussianBlur(coarse, (0, 0), 0.25 * CW / cw_.shape[1]), 0, 1)
            big = big * subj + np.minimum(coarse, np.maximum(big, 0.75 * coarse)) * (1 - subj)
        bgm = subj < 0.3
    T["model"] += time.perf_counter() - t

    # ---- binarise and clean
    step("clean")
    t = time.perf_counter()
    Z = dict(TIDY)
    Z.update({kk: over[kk] for kk in over if kk in TIDY})
    # The lines are found with the one-page pen whatever the print size: a mural shows the same
    # drawing as the single page, only its pen (pen_u) is finer on the picture.
    pen_u = max(2.0, line_pic * px_mm)                  # pen width in compose px
    u = max(pen_u, (LINE_MM[line] if isinstance(line, str) else line_mm) * px_mm)
    in_face = facew > 0
    # small faces: a plain face each (outline from the picture, two eyes and a mouth drawn in)
    minw = np.zeros((CH, CW), np.float32)
    min_inner = np.zeros((CH, CW), np.uint8)
    if solid is None and faces_min:
        # no subject (a street, a crowd far away): drawn faces would be doodles in the clutter
        n_tiny += len(faces_min)
        faces_min = []
    plain = [_face_points(f, cs) for f in faces_min]
    for g in plain:
        zone = _ellipse((CH, CW), g["c"], 0.75 * g["side"], 0.85 * g["side"], g["down"]) > 0
        minw[zone & ~in_face & (minw == 0)] = g["side"]
        min_inner |= _ellipse((CH, CW), g["c"], 0.9 * g["d"], 1.0 * g["d"], g["down"])
    min_inner &= 1 - in_face.astype(np.uint8)
    in_min = minw > 0
    any_face = in_face | in_min
    m = _hysteresis(big, P["hyst"], P["thr"])
    d_in = cv2.distanceTransform(m, cv2.DIST_L2, 5)
    ridge = d_in[(d_in > 0) & (d_in >= cv2.dilate(d_in, _U3))]
    cur_half = float(np.median(ridge)) if ridge.size else 1.0
    dots = np.zeros((CH, CW), np.uint8)
    close_px = max(P["close_mm"] * px_mm, Z["close_u"] * u)
    n_colour = 0
    n_hatch = 0
    n_stick = 0
    if drawing:
        close_px = max(close_px, P["drawing_close_mm"] * px_mm)
        rgb_c = cv2.resize(rgb, (CW, CH), interpolation=cv2.INTER_AREA if cs < 1 else cv2.INTER_CUBIC)
        a_c = None if alpha is None else cv2.resize(alpha, (CW, CH), interpolation=cv2.INTER_AREA)
        own, dots = _own_dark_lines(rgb_c, px_mm, a_c)
        m |= own
        if P["colour_edges"]:                           # flat colours side by side: their border is a line
            ce = _colour_edges(rgb, True, min(comp_long, 1024))
            ce = (cv2.resize(ce.astype(np.float32), (CW, CH), interpolation=cv2.INTER_LINEAR) > 0.5).astype(np.uint8)
            # the colour border around a solid dot (pupil, nose) is the dot itself: no ring, no stalk
            ce &= 1 - cv2.dilate(dots, _ell(_odd(3.0 * px_mm)))
            n_colour = int(ce.sum())
            m |= ce
        m &= 1 - cv2.dilate(dots, _ell(_odd(2.0 * px_mm)))   # the model's ring around a dot goes too
        if P["hatching"]:                               # before the strokes of a drawing are fused
            pre = _prune(_thin(m), 3)
            left, n_hatch = _drop_hatching(pre, px_mm, (1.0 + Z["cell_u"]) * u)
            if n_hatch:
                gone = cv2.dilate(pre & (1 - left), _ell(_odd(2.0 * cur_half + 1.0 * px_mm)))
                keep_ = cv2.dilate(left, _ell(_odd(2.0 * cur_half + 0.6 * px_mm)))
                m &= 1 - (gone & (1 - keep_))
    elif P["colour_edges"] and n_all < 6 and solid is not None:
        # photographs: only long, clean colour borders ON the subject, and only where the line model
        # drew nothing. A border that runs beside a model line is that line seen twice (a wheel rim,
        # the skin of an apple): it is not added, or the page gets double lines and sliver cells.
        es = _colour_edges(src, False, 640)
        inside = cv2.resize(cv2.erode(solid, _ell(_odd(1.5 * px_mm))), (es.shape[1], es.shape[0]),
                            interpolation=cv2.INTER_NEAREST)
        es &= inside
        f_e = es.shape[1] / CW
        ce = _drop_short(_prune(_thin(es), 4), P["colour_min_mm"] * px_mm * f_e)
        ce = (cv2.resize(ce.astype(np.float32), (CW, CH), interpolation=cv2.INTER_LINEAR) > 0.2).astype(np.uint8)
        ce = _thin(ce)
        ce &= 1 - any_face.astype(np.uint8)
        mt = _thin(m)
        beside = cv2.dilate(mt, _ell(_odd(2 * P["colour_apart_u"] * u)))
        # judged piece by piece (pieces about 3 pens long): a border may follow a model line for a while
        # and then go on alone where the model saw nothing (fruit lying side by side)
        step_ = max(8, int(round(3.0 * u)))
        grid = np.zeros((CH, CW), np.uint8)
        grid[::step_] = 1
        grid[:, ::step_] = 1
        n_, lab_, st_, _c = cv2.connectedComponentsWithStats(ce & (1 - grid), connectivity=8)
        if n_ > 1:
            near_share = np.bincount(lab_.ravel(), weights=beside.ravel().astype(np.float32), minlength=n_) \
                / np.maximum(st_[:, cv2.CC_STAT_AREA], 1)
            alone = near_share < 0.5
            alone[0] = False
            kept = alone[lab_].astype(np.uint8)
            ce = kept | (ce & grid & cv2.dilate(kept, _U3))
        ce &= 1 - cv2.dilate(m, _ell(_odd(2 * P["colour_apart_mm"] * px_mm)))   # what is left meets them
        ce = _drop_short(ce, P["colour_min_mm"] * px_mm)
        ce = cv2.dilate(ce, _U3)
        n_colour = int(ce.sum())
        m |= ce
    if P["blob_mm"] > 0:
        m = _hollow_blobs(m, max(P["blob_mm"] * px_mm, 5.0 * cur_half))
    kc = _odd(close_px)
    if kc >= 3:
        mc = cv2.morphologyEx(m, cv2.MORPH_CLOSE, _ell(kc))
        if nf:                                          # faces keep their small features apart
            kf = _odd(P["close_mm"] * px_mm)
            mf = cv2.morphologyEx(m, cv2.MORPH_CLOSE, _ell(kf)) if kf >= 3 else m
            mc = np.where(in_face, mf, mc)
        m = mc
    min_len = np.full((CH, CW), P["min_line_mm"] * px_mm, np.float32)
    if bgm is not None:
        min_len[bgm] = P["bg_min_line_mm"] * px_mm
    face_len = np.where(facew > 0, np.maximum(2.0, facew * 0.06), 0).astype(np.float32)
    m = _drop_short(m, min_len, in_face, face_len)
    m &= 1 - min_inner

    sk = _thin(m)
    spur = int(round(max(P["spur_mm"] * px_mm, Z["spur_u"] * u)))
    if nf:
        sk = _prune(sk, spur) | (_prune(sk, int(round(P["spur_mm"] * px_mm))) & in_face.astype(np.uint8))
    else:
        sk = _prune(sk, spur)
    if P["hatching"]:
        before_h = sk
        sk, more_hatch = _drop_hatching(sk, px_mm, (1.0 + Z["cell_u"]) * u, any_face if any_face.any() else None)
        n_hatch += more_hatch
        if more_hatch and solid is not None:
            # a row of pickets or vents on the subject becomes ONE shape: the outline around the row
            sk |= _hatch_outline(before_h & (1 - sk), solid, px_mm, 6.0 * u)
        if more_hatch:
            sk = _prune(sk, spur) | (sk & in_face.astype(np.uint8))
            sk = _drop_short(sk, min_len, in_face, face_len)
    dense_share = 0.0
    if not drawing:
        if P["max_density"] > 0 or bgm is not None:
            dens = np.full((CH, CW), P["max_density"] if P["max_density"] > 0 else 9.0, np.float32)
            if bgm is not None:
                dens[bgm] = P["bg_density"]
            sk, dense_share = _declutter(sk, px_mm, dens, protect=any_face if any_face.any() else None)
            sk = _drop_short(sk, min_len, in_face, face_len)
        # the frame of a scanned print - never a line of the subject or one that touches it
        keep_frame = None if solid is None else cv2.dilate(solid, _ell(_odd(6.0 * px_mm))) > 0
        sk = _drop_frame(sk, protect=keep_frame)

    # ---- subject outline: ONE closed line from the subject mask; model strokes along it give way
    outline = np.zeros((CH, CW), np.uint8)
    sil_support = None
    sil_used = False
    if solid is not None:
        sm = (cv2.GaussianBlur(solid.astype(np.float32), (0, 0), 1.2 * px_mm) > 0.5).astype(np.uint8)
        sil = sm - cv2.erode(sm, _U3)
        b = 3
        sil[:b] = 0
        sil[-b:] = 0
        sil[:, :b] = 0
        sil[:, -b:] = 0
        sil = _thin(sil)
        if sil.any():
            seen = cv2.dilate(sk, _ell(_odd(5.0 * px_mm)))
            sil_support = float((sil & seen).sum()) / float(sil.sum())
        n, lab, _len = _segments(sk)
        near_sil = cv2.dilate(sil, _ell(_odd(2 * Z["along_mm"] * px_mm)))
        along = np.zeros((CH, CW), np.uint8)
        if n > 1:
            tot = np.bincount(lab.ravel(), minlength=n).astype(np.float32)
            nr = np.bincount(lab.ravel(), weights=near_sil.ravel().astype(np.float32), minlength=n)
            isout = (nr / np.maximum(tot, 1)) >= 0.6
            isout[0] = False
            along = isout[lab].astype(np.uint8)
        if sil.any() and (alpha is not None or sil_support >= Z["sil_trust"]):
            sil_used = True
            sk &= 1 - (along & near_sil)        # only the part that runs along the outline
            sk &= 1 - cv2.dilate(sil, _ell(_odd(2 * Z["snap_mm"] * px_mm)))
            sk |= sil
            outline = sil
        elif P["add_outline"]:                           # mask not confirmed: only fill in, as before
            outline = along
            far = sil & (1 - cv2.dilate(sk, _ell(_odd(3.0 * px_mm))))
            far = _drop_short(_thin(far), 8.0 * px_mm)
            if far.any():
                sk |= far
                outline |= far
    sigma = Z["draw_smooth_u"] * u if drawing else max(P["smooth_line_mm"] * px_mm, Z["smooth_u"] * u)
    if any_face.any():                                  # faces: half the ironing, their lines are short
        fine = _smooth_skeleton(sk, 0.5 * sigma)
        sk = np.where(any_face, fine, _smooth_skeleton(sk, sigma)).astype(np.uint8)
    else:
        sk = _smooth_skeleton(sk, sigma)
    if not drawing:
        if sil_used:
            outline = sk & cv2.dilate(outline, np.ones((5, 5), np.uint8))

    # ---- pen width per centre-line pixel
    base = max(0.6, pen_u / 2.0)
    face_floor = min(base, max(0.6, Z["face_pen_min"] * base, Z["face_pen_mm"] / k * px_mm / 2.0))
    half = np.full((CH, CW), base, np.float32)
    if any_face.any():
        fh = np.clip(np.maximum(facew, minw) * Z["face_pen"] / 2.0, face_floor, base)
        half = np.where(any_face, fh, half)
    if bgm is not None:
        half = np.where(bgm & ~any_face, half * P["bg_pen"], half)
    cell_half = half * (u / pen_u)                      # what counts as "too narrow to colour": the one-page pen

    # ---- join loose ends, close cells nobody can colour, drop what stays loose
    near = np.full((CH, CW), Z["near_u"] * u, np.float32)
    reach = np.full((CH, CW), Z["reach_u"] * u, np.float32)
    L = P["loose"]
    marks = None
    if drawing:
        twig = np.full((CH, CW), Z["draw_twig_u"] * u, np.float32)
        open_ = np.full((CH, CW), Z["draw_open_u"] * u, np.float32)
        # a mouth, a whisker: set aside while the ends are joined and loose strokes dropped, then put
        # back as drawn (otherwise it is tied to the chin line or dropped as a loose crumb)
        marks = _inner_marks(sk, u)
        if marks is not None:
            sk = sk & (~marks).astype(np.uint8)
    else:
        twig = np.full((CH, CW), Z["twig_u"] * u * L, np.float32)
        open_ = np.full((CH, CW), Z["open_u"] * u * L, np.float32)
        if bgm is not None:
            twig[bgm] = Z["bg_twig_u"] * u * L
            open_[bgm] = Z["bg_open_u"] * u * L
    if nf:
        near = np.where(in_face, facew * Z["face_near"], near).astype(np.float32)
        reach = np.where(in_face, facew * Z["face_reach"], reach).astype(np.float32)
        twig = np.where(in_face, np.maximum(3.0, facew * Z["face_twig"]), twig).astype(np.float32)
        open_ = np.where(in_face, np.maximum(3.0, facew * Z["face_open"]), open_).astype(np.float32)
        # the mouth: a short free stroke that stays (not dropped as loose, not tied to the chin line)
        for g in (_face_points(f, cs) for f in faces_ok):
            w_len = float(np.hypot(*(g["ml"] - g["mr"])))
            lips = _ellipse((CH, CW), g["mouth"], 0.6 * w_len, 0.12 * g["d"], g["down"]) > 0
            near[lips] = np.minimum(near[lips], 0.04 * g["d"])
            reach[lips] = np.minimum(reach[lips], 0.04 * g["d"])
            twig[lips] = np.minimum(twig[lips], 0.25 * w_len)
            open_[lips] = np.minimum(open_[lips], 0.25 * w_len)
    if plain:
        near = np.where(in_min, minw * 0.06, near).astype(np.float32)
        reach = np.where(in_min, minw * 0.14, reach).astype(np.float32)
        twig = np.where(in_min, minw * 0.25, twig).astype(np.float32)
        open_ = np.where(in_min, minw * 0.40, open_).astype(np.float32)
    ends_before = int(_end_points(sk).sum())
    bridged = 0
    n_cells = 0
    n_loose = 0
    if P["gap_mm"] > 0:
        sk, bridged = _link_ends(sk, near, reach, Z["reach_cos"])
        eye_ok = None                                   # little round cells become pupils at the eyes only
        if nf:                                          # (elsewhere in the hair or the ear they would be blobs)
            eye_ok = np.zeros((CH, CW), np.uint8)
            for g in (_face_points(f, cs) for f in faces_ok):
                for e in (g["re"], g["le"]):
                    eye_ok |= _ellipse((CH, CW), e, 0.32 * g["d"], 0.22 * g["d"], g["down"])
            eye_ok = eye_ok > 0
        sk, cdots, n_cells = _collapse_narrow_cells(sk, cell_half, Z["draw_cell_u"] if drawing else Z["cell_u"],
                                                    eye_ok, facew * 0.16)
        dots |= cdots
        sk, n_loose = _drop_loose(sk, twig, open_)
        if nf:
            sk = _prune(sk, spur) | (sk & in_face.astype(np.uint8))
        else:
            sk = _prune(sk, spur)
        sk, more = _link_ends(sk, near, reach, Z["reach_cos"])
        bridged += more
        if more:
            sk, cdots, more_cells = _collapse_narrow_cells(sk, cell_half, Z["draw_cell_u"] if drawing else Z["cell_u"],
                                                           None, None)
            n_cells += more_cells
    if marks is not None:
        sk |= marks.astype(np.uint8)
    if bgm is not None and solid is not None and Z["bg_island_mm"] > 0:
        n, lab, stats, _ = cv2.connectedComponentsWithStats(sk, connectivity=8)
        if n > 1:
            ext = np.hypot(stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT])
            inside = np.zeros(n, bool)                  # touches the subject
            inside[np.unique(lab[(sk > 0) & ~bgm])] = True
            drop = ~inside & (ext < Z["bg_island_mm"] * px_mm)
            drop[0] = False
            sk &= 1 - drop[lab].astype(np.uint8)
    if bgm is not None and sil_used and Z["bg_stick_u"] > 0:
        # a background stroke (a tree trunk, a fence rail) that runs into the subject outline and ends
        # loose somewhere behind it is cut off there: it would look like part of the subject
        # (one hanging from the top edge counts as loose too: a wall stripe above a row of heads)
        band = cv2.dilate(outline, _ell(_odd(1.5 * u))) > 0
        rim = np.zeros((CH, CW), bool)
        rim[:3] = rim[-3:] = True
        rim[:, :3] = rim[:, -3:] = True
        open_top = sk.copy()
        open_top[:3] = 0                                  # the top edge does not close a stroke here
        closed = _closed_part(open_top)
        loose = (sk > 0) & ~closed & (solid == 0) & ~band
        n, lab, stats, _ = cv2.connectedComponentsWithStats(loose.astype(np.uint8), connectivity=8)
        if n > 1:
            touch = np.zeros(n, bool)
            touch[np.unique(lab[cv2.dilate(band.astype(np.uint8), _ell(5)) > 0])] = True
            ends = np.bincount(lab[_end_points(sk) & loose & ~rim], minlength=n)
            top = np.zeros(n, bool)
            top[np.unique(lab[:3])] = True
            drop = touch & ((ends >= 1) | top) & (stats[:, cv2.CC_STAT_AREA] < Z["bg_stick_u"] * u)
            drop[0] = False
            if drop.any():
                sk &= 1 - drop[lab].astype(np.uint8)
                n_stick = int(drop.sum())
    if bgm is not None and solid is not None and not drawing:
        # a long straight background line that runs out to the page edge (a floor line, a door frame,
        # a flag stripe) is not part of the subject: the piece behind the subject goes
        near_subj = cv2.dilate((solid > 0).astype(np.uint8), _ell(_odd(3.0 * u))) > 0
        bg_line = (sk > 0) & ~near_subj
        n, lab, stats, _ = cv2.connectedComponentsWithStats(bg_line.astype(np.uint8), connectivity=8)
        edge = np.zeros(n, bool)
        edge[np.unique(np.concatenate([lab[:3].ravel(), lab[-3:].ravel(), lab[:, :3].ravel(), lab[:, -3:].ravel()]))] = True
        edge[0] = False
        for i in np.nonzero(edge)[0]:
            area_i = float(stats[i, cv2.CC_STAT_AREA])
            if area_i < 4.0 * u:
                continue
            pts = np.column_stack(np.nonzero(lab == i)).astype(np.float32)
            c = pts.mean(axis=0)
            _w, vec = np.linalg.eigh(np.cov((pts - c).T))
            normal = vec[:, 0]                          # the direction across the line
            if float(np.abs((pts - c) @ normal).max()) <= max(0.5 * u, min(1.0 * u, 0.08 * area_i)):
                sk[lab == i] = 0
                n_stick += 1

    # ---- faces: eyes, nose and mouth are never lost
    n_drawn = 0
    eye_join = None
    if plain or (nf and P["face_marks"]):
        added = np.zeros((CH, CW), np.uint8)
        if plain:
            sk &= 1 - min_inner
            dots &= 1 - min_inner
        for g in plain:
            hf = float(np.clip(g["side"] * Z["face_pen"] / 2.0, face_floor, base))
            r_eye = max(1.25 * hf, 0.05 * g["side"])
            for e in (g["re"], g["le"]):
                cv2.circle(dots, (int(round(float(e[0]))), int(round(float(e[1])))), max(1, int(round(r_eye))), 1, -1)
            w_m = g["ml"] - g["mr"]
            _arc(added, g["mr"] + 0.08 * w_m, g["ml"] - 0.08 * w_m, 0.16 * float(np.hypot(*w_m)) * g["down"])
            n_drawn += 1
        if nf and P["face_marks"]:
            _n, cell_lab, _pad, cell_stats = _cells(sk)
            cell_lab = cell_lab[2:-2, 2:-2]
            for g in (_face_points(f, cs) for f in faces_ok):
                d = g["d"]
                hf = float(np.clip(g["side"] * Z["face_pen"] / 2.0, face_floor, base))
                for e in (g["re"], g["le"]):
                    r_dot = max(0.085 * d, 1.25 * hf)
                    ey = min(CH - 1, max(0, int(round(float(e[1])))))
                    ex = min(CW - 1, max(0, int(round(float(e[0])))))
                    # a closed eye shape around the eye centre (an almond or a ring, not a pocket of a
                    # few pixels the thinning left, not the whole forehead)
                    lab_c = int(cell_lab[ey, ex])
                    eye_cell = None
                    if lab_c > 0:
                        cx_, cy_, cw_, ch_, ca_ = cell_stats[lab_c]
                        if (0.15 * d) ** 2 <= ca_ <= (0.5 * d) ** 2 and max(cw_, ch_) <= 1.0 * d + 4:
                            eye_cell = cell_lab == lab_c
                    if eye_cell is not None:
                        if int((dots.astype(bool) & eye_cell).sum()) >= 0.6 * np.pi * r_dot * r_dot:
                            continue                    # outline and pupil are there
                        # pupil inside the outline: at the eye centre, small enough to leave a rim
                        inner = cv2.distanceTransform(eye_cell.astype(np.uint8), cv2.DIST_L2, 5)
                        r_in = float(inner[ey, ex])
                        if r_in < 0.5 * r_dot:          # eye point on the rim: the deepest spot of the cell
                            yy, xx = np.unravel_index(int(np.argmax(inner)), inner.shape)
                            ey, ex, r_in = int(yy), int(xx), float(inner[yy, xx])
                        r = max(1.0, min(r_dot, r_in - 1.2 * hf))
                        cv2.circle(dots, (ex, ey), int(round(r)), 1, -1)
                        n_drawn += 1
                        continue
                    in_zone = dots & _ellipse((CH, CW), e, 0.32 * d, 0.22 * d, g["down"])
                    if in_zone.any():
                        _nz, _lz, st_z, _cz = cv2.connectedComponentsWithStats(in_zone, connectivity=8)
                        st_z = st_z[1:]
                        round_ = (st_z[:, 4] >= 0.55 * st_z[:, 2] * st_z[:, 3]) \
                            & (np.maximum(st_z[:, 2], st_z[:, 3]) <= 1.7 * np.minimum(st_z[:, 2], st_z[:, 3]))
                        if (round_ & (st_z[:, 4] >= 0.6 * np.pi * r_dot * r_dot)).any():
                            continue                    # a solid dark eye (ONE dot of pupil size) is there
                    # no closed eye: the eye is drawn new - an almond around the eye centre with the
                    # pupil in it; the lid fragments of the model in that spot give way
                    zone = _ellipse((CH, CW), e, 0.40 * d, 0.21 * d, g["down"])
                    sk &= 1 - zone
                    dots &= 1 - zone
                    a_ = e - 0.30 * d * g["right"]
                    b_ = e + 0.30 * d * g["right"]
                    _arc(added, a_, b_, -0.17 * d * g["down"])
                    _arc(added, a_, b_, 0.11 * d * g["down"])
                    eye_ring = cv2.dilate(zone, _ell(_odd(0.12 * d))) & (1 - zone)
                    eye_join = eye_ring if eye_join is None else (eye_join | eye_ring)
                    pc = e - 0.03 * d * g["down"]
                    cv2.circle(dots, (int(round(float(pc[0]))), int(round(float(pc[1])))),
                               max(1, int(round(min(r_dot, 0.07 * d)))), 1, -1)
                    n_drawn += 1
                tip = g["nose"] + 0.04 * d * g["down"]
                if not sk[_ellipse((CH, CW), tip, 0.24 * d, 0.2 * d, g["down"]) > 0].any():
                    _arc(added, tip - 0.11 * d * g["right"], tip + 0.11 * d * g["right"], 0.07 * d * g["down"])
                    n_drawn += 1
                w_m = g["ml"] - g["mr"]
                w_len = float(np.hypot(*w_m))
                # a mouth = a stroke ACROSS the mouth spot (the chin line passing below does not count)
                lips = int(sk[_ellipse((CH, CW), g["mouth"], 0.5 * w_len, 0.12 * d, g["down"]) > 0].sum())
                if lips < 0.5 * w_len:
                    up = -0.05 * d * g["down"]
                    _arc(added, g["mr"] + 0.08 * w_m + up, g["ml"] - 0.08 * w_m + up, 0.09 * w_len * g["down"])
                    n_drawn += 1
        sk |= added
        if eye_join is not None:
            # the lid and brow strokes cut at a new eye meet its outline again
            reach_e = np.where(eye_join > 0, float(np.mean([_face_points(f, cs)["d"] for f in faces_ok])) * 0.14,
                               0).astype(np.float32)
            sk, _j = _link_ends(sk, reach_e, reach_e, Z["reach_cos"])
    ends_after = int(_end_points(sk).sum())
    T["clean"] = time.perf_counter() - t

    # ---- the distance field
    step("draw")
    t = time.perf_counter()
    half = np.where(outline > 0, half * P["outline_bold"], half)
    if sk.any():
        dist, labels = cv2.distanceTransformWithLabels(1 - sk, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
        lut = np.zeros(int(labels.max()) + 1, np.float32)
        lut[labels[sk > 0]] = half[sk > 0]
        signed = dist - lut[labels]
    else:
        signed = np.full((CH, CW), 99.0, np.float32)
    if dots.any():
        signed = np.minimum(signed, cv2.distanceTransform(1 - dots, cv2.DIST_L2, 5)
                            - cv2.distanceTransform(dots, cv2.DIST_L2, 5))
    u = pen_u
    soft = cv2.GaussianBlur(signed, (0, 0), max(P["smooth_px"], Z["edge_u"] * u))
    if any_face.any() or dots.any():                    # thin face lines and dots keep their shape
        fine = cv2.GaussianBlur(signed, (0, 0), P["smooth_px"])
        keep = cv2.GaussianBlur((any_face | (cv2.dilate(dots, _ell(_odd(u))) > 0)).astype(np.float32), (0, 0), u)
        soft = soft * (1 - keep) + fine * keep
    signed = soft
    zoom = OW / CW
    page = cv2.resize(signed, (OW, OH), interpolation=cv2.INTER_CUBIC)
    del signed                                          # in place from here: a mural page is 8192 px long
    page *= zoom
    page += 0.5
    np.clip(page, 0.0, 1.0, out=page)
    ink_share = float(np.count_nonzero(page < 0.5)) / page.size
    page *= 255.0
    page += 0.5
    out = Image.fromarray(page.astype(np.uint8), "L")
    del page
    out.info["dpi"] = (dpi, dpi)
    T["render"] = time.perf_counter() - t
    T["total"] = time.perf_counter() - t0

    line_len_mm = float(sk.sum()) / px_mm
    density = line_len_mm / (297.0 * 297.0 * min(sw, sh) / max(sw, sh))      # mm of line per mm^2
    if density < 0.012:
        warn.append("few_lines")
    if "few_lines" not in warn and not drawing and ((solid is None and raw_ink > 0.20) or density > 0.20):
        warn.append("too_busy")
    if n_tiny >= 3 and n_tiny > len(faces_ok) + len(faces_min):
        warn.append("tiny_faces")
    elif k == 1 and n_all >= 12:
        warn.append("many_people")
    if info is not None:
        info.update(times={kk: round(v, 3) for kk, v in T.items()}, warnings=warn, drawing=bool(drawing),
                    faces_found=n_all, faces_redrawn=nf, faces_plain=len(faces_min), faces_too_small=n_tiny,
                    subject=solid is not None and not from_strokes, subject_from_strokes=from_strokes, n_hatch=n_hatch,
                    n_colour=n_colour, n_face_drawn=n_drawn, n_stick=n_stick,
                    ink_share=round(ink_share, 4), line_density=round(density, 4),
                    dense_share=round(dense_share, 3), raw_ink=round(raw_ink, 4), bridged=bridged, out_wh=[OW, OH],
                    n_ends_before=ends_before, n_ends=ends_after, n_cells_closed=n_cells, n_loose_dropped=n_loose,
                    n_sil_support=None if sil_support is None else round(sil_support, 3), n_sil_used=sil_used,
                    line_mm_paper=round(line_mm, 2), pages_long=k)
    return out


# ---------------------------------------------------------------- the action
_STEP_TEXT = {"faces": "사진 살펴보는 중", "lines": "선 따는 중", "subject": "선 따는 중",
              "clean": "선 다듬는 중", "draw": "도안 그리는 중"}
_STEP_PCT = {"faces": 0, "lines": 18, "subject": 45, "clean": 62, "draw": 88}
# what a mural says about its drawing (the other warnings point to the mural itself)
MURAL_WARNINGS = ("too_small", "too_dark", "few_lines")


def _choice(options: dict, key: str, allowed) -> str:
    value = options.get(key)
    return value if isinstance(value, str) and value in allowed else "normal"


_RETRY_AFTER_S = 600        # a failed download is not tried again for this long
_subject_failed_at: float | None = None


def _ready_models(report) -> None:
    """Fetch the subject model on first use. Without it (no internet) the page is still drawn."""
    global _subject_failed_at
    if models.is_ready(SUBJECT_MODEL):
        return
    if _subject_failed_at is not None and time.monotonic() - _subject_failed_at < _RETRY_AFTER_S:
        return                          # do not wait through the retries again for every photo
    report(0, "처음이라 준비물 챙기는 중")     # a failing download reports nothing by itself
    try:
        models.ensure_model(SUBJECT_MODEL,
                            lambda pct: report(pct, f"처음이라 준비물 챙기는 중 ({pct}%)"))
        _subject_failed_at = None
    except UserError:
        _subject_failed_at = time.monotonic()
        print("[coloring] no subject model, drawing without it", file=sys.stderr)


def line_art(im: Image.Image, report=None, pages_long: int = 1, line: str = "normal",
             detail: str = "normal", info: dict | None = None) -> Image.Image:
    """Opened picture -> colouring page (PIL "L"). `report(pct, msg)` runs 0..100 inside this step."""
    report = report or (lambda pct, msg: None)
    _ready_models(lambda pct, msg: report(pct * 0.1, msg))
    try:
        return to_coloring(im, line=line, detail=detail, pages_long=pages_long, info=info,
                           on_step=lambda name: report(10 + 0.9 * _STEP_PCT[name], _STEP_TEXT[name]))
    except cv2.error as e:
        if "Insufficient memory" in str(e) or "allocate" in str(e):
            raise MemoryError from None
        raise


def warning_text(info: dict, only=None) -> str:
    """The sentences for info["warnings"], joined; "" when there is nothing to say."""
    codes = [c for c in info.get("warnings", ()) if only is None or c in only]
    return " ".join(MESSAGES_KO[c] for c in codes if c in MESSAGES_KO)


def coloring(src: str, options: dict, report) -> dict:
    """Per-file handler: write '{이름}_도안.png' (A4-sized line art) next to the source.

    options: line "thin" | "normal" | "bold", detail "simple" | "normal" | "detailed"
    """
    options = options if isinstance(options, dict) else {}
    report(3, "사진 여는 중")
    im = imageio.open_image(src)
    info: dict = {}
    page = line_art(im, lambda pct, msg: report(6 + pct * 0.84, msg),
                    line=_choice(options, "line", LINE_MM), detail=_choice(options, "detail", PRESETS),
                    info=info)
    report(92, "저장하는 중")
    buf = io.BytesIO()
    page.save(buf, "PNG", dpi=(300, 300), compress_level=6)
    data = buf.getvalue()
    dest = paths.write_bytes(paths.output_path(src, "_도안", ".png"), data)
    print(f"[coloring] {info.get('times')} faces={info.get('faces_found')} "
          f"warnings={info.get('warnings')}", file=sys.stderr)
    detail = f"A4 도안 {page.width}×{page.height}, {paths.human_size(len(data))}"
    notes = warning_text(info)
    if notes:
        detail += f". {notes}"
    return {"outputs": [str(dest)], "detail": detail}
