"""협동화 (cooperative colouring mural): one line drawing -> a PDF the teacher prints.

The picture is NOT cropped and NOT padded: it is cut into `cols` x `rows` equal pieces and
every piece is enlarged by the same factor until it fills an A4 sheet as far as its shape
allows. The sheet is turned (portrait / landscape) to suit the piece.

    page 1      지도: whole picture + cut lines + piece numbers + three lines of how-to
    page 2...   one piece per A4 (options.per_sheet 2 or 4: smaller pieces, several per sheet)
    + a PNG of the map (picture, cut lines, numbers) to paste into a 한글 document

Pieces are numbered 1..N in reading order (left to right, top to bottom). Each piece has a
thin border (= the cutting line), a readable label and a name line BELOW it in the paper
margin (cut away later), and a tiny grey number inside its bottom right corner that
survives the scissors and shows which way is up.

The line drawing is stored once per piece as a 1-bit CCITT G4 image at 300 dpi, made by
enlarging the grey drawing and thresholding it, so strokes stay sharp however much a piece
is enlarged; a whole 6x5 mural stays far below 10 MB. Soft pencil-like drawings (a lot of
grey) are kept as grey JPEG tiles instead.

Only what the runtime already has is used: Pillow, OpenCV, numpy, PyMuPDF. Text is set in
맑은 고딕 (C:\\Windows\\Fonts\\malgun.ttf, on every Korean Windows) and embedded as a subset.
"""

from __future__ import annotations

import io
import math
import os
import sys
from dataclasses import dataclass

import numpy as np
from PIL import Image

from . import config, paths
from .config import UserError

# (columns, rows) the teacher can pick, in the order they are offered
GRIDS = ((2, 2), (3, 3), (4, 3), (4, 4), (4, 5), (5, 4), (5, 5), (6, 5), (5, 6))
PER_SHEET = (1, 2, 4)
SIZE_LABELS = {1: "크게 (A4 한 장에 한 조각)", 2: "중간 (A4 한 장에 두 조각)", 4: "작게 (A4 한 장에 네 조각)"}

# --- layout numbers, all in mm --------------------------------------------
A4_SHORT, A4_LONG = 210.0, 297.0
MARGIN = 10.0          # left / right / top: no piece comes nearer to the paper edge
SAFE_BOTTOM = 6.0      # nothing at all is printed below this (printers keep 4-6 mm)
FOOT = 7.0             # strip under a piece: its label and the name line
GAP_X = 10.0           # between two pieces side by side (per_sheet 2 / 4)
GAP_Y = FOOT + 4.0     # between two pieces one above the other
BORDER_PT = 0.6        # the border of a piece = the cutting line
TICK_OFF, TICK_LEN, TICK_PT = 1.5, 3.0, 0.35      # corner ticks outside the border
LABEL_BASE = 4.8       # baseline of the label below the piece border
LABEL_INDENT = 3.0
MARK_INSET = 1.3       # the small number inside the piece: distance from the border
MARK_PT = 6.5
MARK_GREY = 0.45

MAP_MARGIN = 12.0
MAP_TITLE_H = 12.0     # title line above the picture
MAP_TEXT_H = 21.0      # three lines of how-to below it
MAP_GRID_PT = 0.8
MAP_HALO_PT = 2.4      # white line under each cut line so it shows on a busy drawing
MAP_HALO_SKIP_MM = 3.0 # ... left out where a line of the picture runs along the cut line this far

LINE_DPI = 300         # 1-bit tiles
GREY_DPI = 150         # grey tiles (soft drawings)
INK_LEVEL = 144        # darker than this = ink, after enlarging
INK_LEVEL_SMALL = 176  # ... after reducing (thin strokes turn grey, keep them)
MIN_LINE_MM = 0.4      # strokes thinner than this on paper are thickened
MAP_MIN_LINE_MM = 1.2  # ... and on the small map: the overview must stay readable
GREY_SHARE = 0.20      # more than this share of mid-grey pixels: not a line drawing
MAP_PNG_LONG = 2000    # long side of the map PNG, px

PT = 72.0 / 25.4       # mm -> PDF points


# --- geometry ---------------------------------------------------------------
@dataclass(frozen=True)
class Layout:
    cols: int
    rows: int
    per_sheet: int
    landscape: bool            # how the A4 sheets of the pieces are turned
    nx: int                    # pieces side by side on a sheet
    ny: int
    piece_w: float             # mm on paper
    piece_h: float
    fill: float                # share of its place on the sheet that a piece covers (0..1)
    slots: tuple               # top left corner (mm) of each piece on a sheet

    @property
    def page(self) -> tuple[float, float]:
        return (A4_LONG, A4_SHORT) if self.landscape else (A4_SHORT, A4_LONG)

    @property
    def pieces(self) -> int:
        return self.cols * self.rows

    @property
    def sheets(self) -> int:
        return math.ceil(self.pieces / self.per_sheet)

    @property
    def mural_mm(self) -> tuple[float, float]:
        return self.cols * self.piece_w, self.rows * self.piece_h

    @property
    def stretch(self) -> float:
        """long side / short side of one piece (1 = square)."""
        q = self.piece_w / self.piece_h
        return max(q, 1 / q)


_ARRANGE = {1: ((1, 1),), 2: ((1, 2), (2, 1)), 4: ((2, 2), (1, 4), (4, 1))}


def plan_layout(width: float, height: float, cols: int, rows: int, per_sheet: int = 1) -> Layout:
    """Where the pieces of a width x height picture go on A4 (see the module text)."""
    if per_sheet not in _ARRANGE:
        per_sheet = 1
    q = (width / cols) / (height / rows)          # width / height of one piece
    best = None
    for landscape in (False, True):
        pw_page, ph_page = (A4_LONG, A4_SHORT) if landscape else (A4_SHORT, A4_LONG)
        for nx, ny in _ARRANGE[per_sheet]:
            room_w = (pw_page - 2 * MARGIN - (nx - 1) * GAP_X) / nx
            room_h = (ph_page - MARGIN - SAFE_BOTTOM - FOOT - (ny - 1) * GAP_Y) / ny
            if room_w <= 0 or room_h <= 0:
                continue
            w = min(room_w, room_h * q)
            if best is None or w > best[0] + 1e-6:
                best = (w, landscape, nx, ny, room_w, room_h, pw_page, ph_page)
    w, landscape, nx, ny, room_w, room_h, pw_page, ph_page = best
    h = w / q
    block_w = nx * w + (nx - 1) * GAP_X
    block_h = ny * h + (ny - 1) * GAP_Y
    x0 = (pw_page - block_w) / 2
    y0 = MARGIN + (ph_page - MARGIN - SAFE_BOTTOM - FOOT - block_h) / 2
    slots = tuple((x0 + i * (w + GAP_X), y0 + j * (h + GAP_Y)) for j in range(ny) for i in range(nx))
    return Layout(cols, rows, per_sheet, landscape, nx, ny, w, h, (w * h) / (room_w * room_h), slots)


def parse_grid(value) -> tuple[int, int]:
    """'4x3' / '4×3' / [4, 3] -> (columns, rows); UserError for anything not on offer."""
    try:
        if isinstance(value, str):
            a, b = value.lower().replace("×", "x").replace("*", "x").split("x")
            grid = (int(a), int(b))
        else:
            grid = (int(value[0]), int(value[1]))
    except Exception:
        raise UserError("조각 수를 알 수 없어요")
    if grid not in GRIDS:
        raise UserError("고를 수 없는 조각 수예요")
    return grid


# --- which grids suit this picture -----------------------------------------
GOOD_FILL = 0.80       # a piece covers at least this much of its sheet: "잘 맞아요"
LONG_STRETCH = 2.0     # long side more than twice the short side: "조각이 길쭉해요"
SMALL_FILL = 0.62      # below this a lot of paper stays empty: "조각이 작게 나와요"


def grid_choices(width: int, height: int, people: int | None = None, per_sheet: int = 1) -> dict:
    """What the chooser shows for a picture of width x height (pixels, upright).

    Returns {"choices": [...], "recommended": "5x4"}. Each choice:
      grid "5x4", cols, rows, pieces, label "5×4 · 20조각", fit 0..1,
      shape "good" | "ok" | "long", note (short Korean text or ""), warn (bool),
      piece_mm [w, h], mural_cm [w, h], landscape (bool)
    `people`: how many faces the photo shows, if known - the recommended grid is then the
    smallest well fitting one with at least that many pieces.
    """
    choices = []
    for cols, rows in GRIDS:
        lay = plan_layout(width, height, cols, rows, per_sheet)
        if lay.stretch > LONG_STRETCH:
            shape, note = "long", "조각이 길쭉해요"
        elif lay.fill >= GOOD_FILL:
            shape, note = "good", "종이에 꽉 차요"
        elif lay.fill < SMALL_FILL:
            shape, note = "ok", "조각이 작게 나와요"
        else:
            shape, note = "ok", ""
        mw, mh = lay.mural_mm
        choices.append({
            "grid": f"{cols}x{rows}", "cols": cols, "rows": rows, "pieces": cols * rows,
            "label": f"{cols}×{rows} · {cols * rows}조각", "fit": round(lay.fill, 3),
            "shape": shape, "note": note, "warn": shape == "long",
            "piece_mm": [round(lay.piece_w), round(lay.piece_h)],
            "mural_cm": [round(mw / 10), round(mh / 10)], "landscape": lay.landscape,
        })
    usable = [c for c in choices if c["shape"] != "long"] or choices
    good = [c for c in usable if c["shape"] == "good"] or usable
    if people and people >= 2:
        enough = [c for c in good if c["pieces"] >= people] or [c for c in usable if c["pieces"] >= people]
        if enough:
            pick = min(enough, key=lambda c: (c["pieces"], -c["fit"]))
        else:
            pick = max(usable, key=lambda c: (c["pieces"], c["fit"]))
    else:
        # nobody counted: the best fitting grid near a class of about 20
        pick = min(good, key=lambda c: (abs(c["pieces"] - 20), -c["fit"]))
    return {"choices": choices, "recommended": pick["grid"]}


def plan_grids(width: int, height: int) -> list[dict]:
    """The `grids` of a mural group in a plan (PROTOCOL.md): the nine grids in the order they
    are offered, for an upright picture of width x height pixels. One of them is recommended."""
    found = grid_choices(width, height)
    return [{"key": c["grid"], "cols": c["cols"], "rows": c["rows"], "label": c["label"],
             "note": c["note"], "warn": c["warn"], "recommended": c["grid"] == found["recommended"]}
            for c in found["choices"]]


# --- the drawing --------------------------------------------------------------
def _grey_array(line_art: Image.Image) -> np.ndarray:
    """The drawing as uint8 grey on white (transparency becomes white)."""
    im = line_art
    if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.getchannel("A"))
        im = bg
    if im.mode != "L":
        im = im.convert("L")
    return np.ascontiguousarray(np.asarray(im, dtype=np.uint8))


def _is_soft(grey: np.ndarray) -> bool:
    """A lot of mid-grey: pencil shading or a photo, not black lines on white."""
    step = max(1, max(grey.shape) // 1200)
    small = grey[::step, ::step]
    mid = np.count_nonzero((small > 48) & (small < 208))
    return mid / small.size > GREY_SHARE


def stroke_width_px(grey: np.ndarray) -> float:
    """Typical width of the strokes in source pixels (0 when there is no ink)."""
    import cv2

    ink = (grey < INK_LEVEL).astype(np.uint8)
    if not ink.any():
        return 0.0
    dist = cv2.distanceTransform(ink, cv2.DIST_L2, 3)
    ridge = (dist >= cv2.dilate(dist, np.ones((3, 3), np.uint8)) - 1e-3) & (ink > 0)
    values = dist[ridge]
    if values.size == 0:
        return 0.0
    return float(np.median(values) * 2 - 0.5)


def _src_box(grey: np.ndarray, c: int, r: int, cols: int, rows: int):
    h, w = grey.shape
    return c * w / cols, r * h / rows, (c + 1) * w / cols, (r + 1) * h / rows


def _resample(grey: np.ndarray, box, tw: int, th: int) -> np.ndarray:
    """The source rectangle `box` (float pixels) as a tw x th grey image."""
    import cv2

    sx0, sy0, sx1, sy1 = box
    h, w = grey.shape
    ax, ay = (sx1 - sx0) / tw, (sy1 - sy0) / th          # source pixels per tile pixel
    if max(ax, ay) > 1.0:                                # reducing: average, do not skip
        x0, y0 = max(0, int(math.floor(sx0))), max(0, int(math.floor(sy0)))
        x1, y1 = min(w, int(math.ceil(sx1))), min(h, int(math.ceil(sy1)))
        return cv2.resize(grey[y0:y1, x0:x1], (tw, th), interpolation=cv2.INTER_AREA)
    pad = 4                                              # neighbours for the cubic kernel
    x0, y0 = max(0, int(math.floor(sx0)) - pad), max(0, int(math.floor(sy0)) - pad)
    x1, y1 = min(w, int(math.ceil(sx1)) + pad), min(h, int(math.ceil(sy1)) + pad)
    crop = grey[y0:y1, x0:x1]
    m = np.float32([[ax, 0, sx0 - x0 + 0.5 * ax - 0.5], [0, ay, sy0 - y0 + 0.5 * ay - 0.5]])
    tile = cv2.warpAffine(crop, m, (tw, th), flags=cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP,
                          borderMode=cv2.BORDER_REPLICATE)
    zoom = 1.0 / max(ax, ay)
    if zoom >= 1.5:                                      # rounds the stairs of a hard-edged drawing
        tile = cv2.GaussianBlur(tile, (0, 0), 0.5 * zoom)
    return tile


def _line_tile(grey: np.ndarray, box, tw: int, th: int, grow_px: float) -> np.ndarray:
    """1-bit tile, True = paper. `grow_px`: how much wider (tile px) every stroke becomes."""
    import cv2

    tile = _resample(grey, box, tw, th)
    reducing = (box[2] - box[0]) / tw > 1.0
    ink = (tile < (INK_LEVEL_SMALL if reducing else INK_LEVEL)).astype(np.uint8)
    k = int(round(grow_px))
    if k >= 1:
        ink = cv2.dilate(ink, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k + 1, k + 1)))
    return ink == 0


def _halo_runs(paper: np.ndarray, pos: float, vertical: bool, px_mm: float) -> list[tuple[float, float]]:
    """Where the white halo of one cut line of the map goes: (from, to) in tile px along the line.
    A stretch where a line of the picture runs along the cut line gets no halo - the halo would
    chop that line into dashes."""
    half = max(1, int(round(MAP_HALO_PT / PT * px_mm / 2)))
    n = paper.shape[0] if vertical else paper.shape[1]
    c = int(round(pos))
    lo, hi = max(0, c - half), c + half + 1
    strip = (~paper[:, lo:hi]) if vertical else (~paper[lo:hi, :])
    if strip.size == 0:
        return [(0.0, float(n))]
    along = strip.mean(axis=1 if vertical else 0) >= 0.3      # ink under the halo at this position
    need = max(3, int(round(MAP_HALO_SKIP_MM * px_mm)))
    runs, start, i = [], 0, 0
    while i < n:
        if along[i]:
            j = i
            while j < n and along[j]:
                j += 1
            if j - i >= need:
                if i > start:
                    runs.append((float(start), float(i)))
                start = j
            i = j
        else:
            i += 1
    if start < n:
        runs.append((float(start), float(n)))
    return runs


def _g4(paper: np.ndarray) -> bytes | None:
    """CCITT Group 4 data of a bool image (True = paper), or None when Pillow cannot."""
    try:
        from PIL import TiffImagePlugin

        im = Image.fromarray(paper)
        w, h = im.size
        buf = io.BytesIO()
        # one strip: a PDF image is a single G4 stream
        im.save(buf, "TIFF", compression="group4", strip_size=(w + 7) // 8 * h + 1024)
        buf.seek(0)
        with Image.open(buf) as tif:
            offsets = tif.tag_v2[TiffImagePlugin.STRIPOFFSETS]
            counts = tif.tag_v2[TiffImagePlugin.STRIPBYTECOUNTS]
            if len(offsets) != 1 or tif.tag_v2.get(TiffImagePlugin.PHOTOMETRIC_INTERPRETATION, 1) != 1:
                return None
        return buf.getvalue()[offsets[0]:offsets[0] + counts[0]]
    except Exception as e:
        print(f"[mural] no G4, using flate: {type(e).__name__}", file=sys.stderr)
        return None


def _add_bitmap(doc, paper: np.ndarray) -> int:
    """Store a 1-bit image in the PDF; returns its xref (use page.insert_image(xref=...))."""
    h, w = paper.shape
    xref = doc.get_new_xref()
    doc.update_object(xref, "<</Type/XObject/Subtype/Image>>")
    data = _g4(paper)
    if data is not None:
        doc.update_stream(xref, data, new=True, compress=False)
        keys = (("Filter", "/CCITTFaxDecode"),
                ("DecodeParms", f"<</K -1/Columns {w}/Rows {h}/BlackIs1 true>>"))
    else:
        doc.update_stream(xref, np.packbits(paper, axis=1).tobytes(), new=True, compress=True)
        keys = ()
    # after the stream: update_stream() rewrites the dictionary
    for key, value in (("Width", str(w)), ("Height", str(h)), ("BitsPerComponent", "1"),
                       ("ColorSpace", "/DeviceGray")) + keys:
        doc.xref_set_key(xref, key, value)
    return xref


def _px(mm: float, dpi: int) -> int:
    return max(8, int(round(mm / 25.4 * dpi)))


# --- fonts -------------------------------------------------------------------
def _fonts():
    """(regular, bold) pymupdf.Font: 맑은 고딕, else 굴림, else the built-in CJK font."""
    import pymupdf

    folder = os.path.join(os.environ.get("WINDIR") or r"C:\Windows", "Fonts")

    def load(*names):
        for name in names:
            try:
                return pymupdf.Font(fontfile=os.path.join(folder, name))
            except Exception:
                continue
        return None

    regular = load("malgun.ttf", "gulim.ttc") or pymupdf.Font("korea")
    bold = load("malgunbd.ttf") or regular
    return regular, bold


class _Pen:
    """Text and thin lines on one page, positions in mm."""

    def __init__(self, page, regular, bold):
        import pymupdf

        self._pm = pymupdf
        self.page = page
        self.regular, self.bold = regular, bold
        self._writers: dict = {}
        self._shape = page.new_shape()

    def width(self, text: str, size: float, bold: bool = False) -> float:
        return (self.bold if bold else self.regular).text_length(text, fontsize=size) / PT

    def text(self, x: float, y: float, text: str, size: float, bold: bool = False,
             grey: float = 0.0, align: str = "left") -> float:
        """Write at baseline (x, y); returns the width in mm."""
        font = self.bold if bold else self.regular
        w = font.text_length(text, fontsize=size) / PT
        if align == "right":
            x -= w
        elif align == "center":
            x -= w / 2
        tw = self._writers.get(grey)
        if tw is None:
            tw = self._writers[grey] = self._pm.TextWriter(self.page.rect, color=(grey, grey, grey))
        tw.append((x * PT, y * PT), text, font=font, fontsize=size)
        return w

    def line(self, x0, y0, x1, y1, width_pt: float, grey: float = 0.0) -> None:
        self._shape.draw_line((x0 * PT, y0 * PT), (x1 * PT, y1 * PT))
        self._shape.finish(color=(grey, grey, grey), width=width_pt, closePath=False)

    def rect(self, x0, y0, x1, y1, width_pt: float | None, grey: float = 0.0, fill=None) -> None:
        self._shape.draw_rect(self._pm.Rect(x0 * PT, y0 * PT, x1 * PT, y1 * PT))
        self._shape.finish(color=(grey, grey, grey) if width_pt else None, width=width_pt or 0,
                           fill=fill)

    def circle(self, x, y, r, width_pt: float, grey: float = 0.0, fill=(1, 1, 1)) -> None:
        self._shape.draw_circle((x * PT, y * PT), r * PT)
        self._shape.finish(color=(grey, grey, grey), width=width_pt, fill=fill)

    def flush_shapes(self) -> None:
        self._shape.commit()
        self._shape = self.page.new_shape()

    def done(self) -> None:
        self._shape.commit()
        for tw in self._writers.values():
            tw.write_text(self.page)


# --- pages -------------------------------------------------------------------
def _piece_no(c: int, r: int, cols: int) -> int:
    return r * cols + c + 1


def _draw_piece(pen: _Pen, x: float, y: float, lay: Layout, c: int, r: int, options: dict) -> None:
    """Border, corner ticks, label strip and inner number of one piece whose image is in place."""
    w, h = lay.piece_w, lay.piece_h
    n = _piece_no(c, r, lay.cols)
    pen.rect(x, y, x + w, y + h, BORDER_PT)
    for cx, sx in ((x, -1), (x + w, 1)):
        for cy, sy in ((y, -1), (y + h, 1)):
            pen.line(cx + sx * TICK_OFF, cy, cx + sx * (TICK_OFF + TICK_LEN), cy, TICK_PT)
            pen.line(cx, cy + sy * TICK_OFF, cx, cy + sy * (TICK_OFF + TICK_LEN), TICK_PT)
    if options.get("inner_mark", True):
        text = str(n)
        tw = pen.width(text, MARK_PT, bold=True)
        bx, by = x + w - MARK_INSET, y + h - MARK_INSET
        pen.rect(bx - tw - 1.0, by - 2.6, bx + 0.3, by + 0.5, None, fill=(1, 1, 1))
        pen.flush_shapes()
        pen.text(bx - 0.3, by - 0.2, text, MARK_PT, bold=True, grey=MARK_GREY, align="right")
    base = y + h + LABEL_BASE
    used = pen.text(x + LABEL_INDENT, base, f"{n}번 조각", 10, bold=True)
    left_end = x + LABEL_INDENT + used
    right = x + w - LABEL_INDENT
    name_w = 0.0
    if options.get("name_line", True) and w >= 62:
        rule = 34.0 if w >= 110 else 20.0
        pen.line(right - rule, base + 0.6, right, base + 0.6, 0.5, grey=0.35)
        name_w = rule + 1.5 + pen.text(right - rule - 1.5, base, "이름", 8.5, grey=0.2, align="right")
    hint = f"{r + 1}째 줄 {c + 1}째 칸 · 테두리 선을 따라 잘라요"
    short = f"{r + 1}째 줄 {c + 1}째 칸"
    room = right - name_w - left_end - 6
    for text in (hint, short):
        if pen.width(text, 7.5) <= room:
            pen.text(left_end + 3, base, text, 7.5, grey=0.4)
            break


def _piece_pages(doc, grey, lay: Layout, fonts, options: dict, soft: bool, grow_mm: float,
                 jpeg_quality: int, grey_dpi: int, tick) -> list[int]:
    """Append the sheets with the pieces. Returns the numbers of nearly empty pieces."""
    import pymupdf

    pw, ph = lay.page
    dpi = grey_dpi if soft else LINE_DPI
    tw, th = _px(lay.piece_w, dpi), _px(lay.piece_h, dpi)
    grow_px = grow_mm / 25.4 * dpi
    empty: list[int] = []
    order = [(c, r) for r in range(lay.rows) for c in range(lay.cols)]
    page = pen = None
    for i, (c, r) in enumerate(order):
        slot = i % lay.per_sheet
        if slot == 0:
            if pen is not None:
                pen.done()
            page = doc.new_page(width=pw * PT, height=ph * PT)
            pen = _Pen(page, *fonts)
        x, y = lay.slots[slot]
        rect = pymupdf.Rect(x * PT, y * PT, (x + lay.piece_w) * PT, (y + lay.piece_h) * PT)
        box = _src_box(grey, c, r, lay.cols, lay.rows)
        if soft:
            tile = _resample(grey, box, tw, th)
            buf = io.BytesIO()
            Image.fromarray(tile).save(buf, "JPEG", quality=jpeg_quality, optimize=True)
            page.insert_image(rect, stream=buf.getvalue())
            ink_share = float(np.count_nonzero(tile < 200)) / tile.size
        else:
            paper = _line_tile(grey, box, tw, th, grow_px)
            page.insert_image(rect, xref=_add_bitmap(doc, paper))
            ink_share = 1.0 - float(np.count_nonzero(paper)) / paper.size
        if ink_share < 0.004:
            empty.append(_piece_no(c, r, lay.cols))
        _draw_piece(pen, x, y, lay, c, r, options)
        tick(i + 1, len(order))
    if pen is not None:
        pen.done()
    return empty


def _map_box(page_w: float, page_h: float, aspect: float) -> tuple[float, float, float, float]:
    """Rectangle (mm) of the picture on a map page of this size."""
    room_w = page_w - 2 * MAP_MARGIN
    room_h = page_h - 2 * MAP_MARGIN - MAP_TITLE_H - MAP_TEXT_H
    w = min(room_w, room_h * aspect)
    h = w / aspect
    x0 = (page_w - w) / 2
    y0 = MAP_MARGIN + MAP_TITLE_H + (room_h - h) / 2
    return x0, y0, x0 + w, y0 + h


def _how_to(lay: Layout) -> list[str]:
    mw, mh = lay.mural_mm
    n = lay.pieces
    if lay.per_sheet == 1:
        first = f"① 2쪽부터 조각이 한 장에 하나씩 {n}장 있어요. 모두 같은 프린터에서 「실제 크기」로 인쇄해요."
    else:
        first = (f"① 2쪽부터 조각이 한 장에 {lay.per_sheet}개씩, 모두 {n}개 있어요. "
                 "모두 같은 프린터에서 「실제 크기」로 인쇄해요.")
    return [
        first,
        "② 번호대로 나눠 주고 색칠해요. 다 칠하면 테두리 선을 따라 잘라요. 조각 안 오른쪽 아래 작은 숫자가 번호예요.",
        f"③ 이 지도를 보며 번호 순서대로 붙여요. 다 붙이면 가로 약 {round(mw / 10)}cm, 세로 약 {round(mh / 10)}cm예요.",
    ]


def _map_page(doc, grey, lay: Layout, fonts, soft: bool, jpeg_quality: int, stroke_px: float = 0.0):
    """Page 1. Returns (page, picture rectangle in mm). stroke_px: stroke width of the drawing
    in its own pixels (0 = unknown); the map thickens strokes that would print as hairlines."""
    import pymupdf

    h, w = grey.shape
    aspect = w / h
    sizes = [(A4_SHORT, A4_LONG), (A4_LONG, A4_SHORT)]
    boxes = [_map_box(pw, ph, aspect) for pw, ph in sizes]
    pick = max((0, 1), key=lambda i: (boxes[i][2] - boxes[i][0]) * (boxes[i][3] - boxes[i][1]))
    (pw, ph), (x0, y0, x1, y1) = sizes[pick], boxes[pick]
    page = doc.new_page(width=pw * PT, height=ph * PT)
    pen = _Pen(page, *fonts)
    rect = pymupdf.Rect(x0 * PT, y0 * PT, x1 * PT, y1 * PT)
    paper = None
    if soft:
        small = _resample(grey, (0, 0, w, h), _px(x1 - x0, GREY_DPI), _px(y1 - y0, GREY_DPI))
        buf = io.BytesIO()
        Image.fromarray(small).save(buf, "JPEG", quality=jpeg_quality, optimize=True)
        page.insert_image(rect, stream=buf.getvalue())
    else:
        on_map = stroke_px * (x1 - x0) / w              # stroke width on the map, mm
        grow = (MAP_MIN_LINE_MM - on_map) / 25.4 * LINE_DPI if 0 < on_map < MAP_MIN_LINE_MM else 0
        paper = _line_tile(grey, (0, 0, w, h), _px(x1 - x0, LINE_DPI), _px(y1 - y0, LINE_DPI), grow)
        page.insert_image(rect, xref=_add_bitmap(doc, paper))
    cw, ch = (x1 - x0) / lay.cols, (y1 - y0) / lay.rows
    k_mm = LINE_DPI / 25.4                               # tile px per mm
    for i in range(1, lay.cols):                         # white halo first, the cut lines on top
        runs = [(0.0, (y1 - y0) * k_mm)] if paper is None else _halo_runs(paper, i * cw * k_mm, True, k_mm)
        for a, b in runs:
            pen.line(x0 + i * cw, y0 + a / k_mm, x0 + i * cw, min(y1, y0 + b / k_mm), MAP_HALO_PT, grey=1.0)
    for j in range(1, lay.rows):
        runs = [(0.0, (x1 - x0) * k_mm)] if paper is None else _halo_runs(paper, j * ch * k_mm, False, k_mm)
        for a, b in runs:
            pen.line(x0 + a / k_mm, y0 + j * ch, min(x1, x0 + b / k_mm), y0 + j * ch, MAP_HALO_PT, grey=1.0)
    for i in range(1, lay.cols):
        pen.line(x0 + i * cw, y0, x0 + i * cw, y1, MAP_GRID_PT, grey=0.0)
    for j in range(1, lay.rows):
        pen.line(x0, y0 + j * ch, x1, y0 + j * ch, MAP_GRID_PT, grey=0.0)
    pen.rect(x0, y0, x1, y1, 1.1)
    rad = min(4.2, max(2.3, 0.13 * min(cw, ch)))
    size = rad * PT * (1.05 if lay.pieces < 10 else 0.95)
    for r in range(lay.rows):
        for c in range(lay.cols):
            cx, cy = x0 + c * cw + rad + 1.0, y0 + r * ch + rad + 1.0
            pen.circle(cx, cy, rad, 0.6)
    pen.flush_shapes()
    for r in range(lay.rows):
        for c in range(lay.cols):
            cx, cy = x0 + c * cw + rad + 1.0, y0 + r * ch + rad + 1.0
            pen.text(cx, cy + size / PT * 0.36, str(_piece_no(c, r, lay.cols)), size, bold=True,
                     align="center")
    top = MAP_MARGIN + 7.0
    pen.text(MAP_MARGIN, top, "협동화 지도", 18, bold=True)
    pen.text(pw - MAP_MARGIN, top, f"가로 {lay.cols}칸 × 세로 {lay.rows}줄 = {lay.pieces}조각", 11,
             align="right")
    ty = ph - MAP_MARGIN - MAP_TEXT_H + 7.5
    for i, text in enumerate(_how_to(lay)):
        size_pt = 9.5
        while pen.width(text, size_pt) > pw - 2 * MAP_MARGIN and size_pt > 6.5:
            size_pt -= 0.25
        pen.text(MAP_MARGIN, ty + i * 5.6, text, size_pt)
    pen.done()
    return page, (x0, y0, x1, y1)


def _map_png(page, box) -> bytes:
    """The picture part of the map as a small grey PNG."""
    import pymupdf

    x0, y0, x1, y1 = box
    pad = 1.0
    clip = pymupdf.Rect((x0 - pad) * PT, (y0 - pad) * PT, (x1 + pad) * PT, (y1 + pad) * PT)
    zoom = MAP_PNG_LONG / max(clip.width, clip.height)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip, colorspace=pymupdf.csGRAY,
                          alpha=False)
    im = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    im = im.quantize(16, dither=Image.Dither.NONE)        # 16 greys: a third of the bytes
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return buf.getvalue()


# --- building ----------------------------------------------------------------
def _build(grey: np.ndarray, lay: Layout, options: dict, soft: bool, grow_mm: float,
           jpeg_quality: int, grey_dpi: int, report, stroke_px: float = 0.0) -> tuple[bytes, bytes | None, list[int]]:
    import pymupdf

    fonts = _fonts()
    doc = pymupdf.open()
    try:
        page, box = _map_page(doc, grey, lay, fonts, soft, jpeg_quality, stroke_px)
        report(12, "지도 그리는 중")
        empty = _piece_pages(
            doc, grey, lay, fonts, options, soft, grow_mm, jpeg_quality, grey_dpi,
            lambda i, n: report(12 + 76 * i // n, f"조각 만드는 중 ({i}/{n})"))
        report(90, "저장하는 중")
        try:
            doc.subset_fonts()          # 맑은 고딕 is 13 MB as a whole; a subset is ~60 KB
        except Exception as e:
            print(f"[mural] fonts not subset: {type(e).__name__}", file=sys.stderr)
        try:
            doc.set_metadata({"creator": config.MADE_BY,
                              "title": f"협동화 {lay.cols}×{lay.rows}"})
        except Exception:
            pass
        png = _map_png(doc[0], box) if options.get("png", True) else None
        data = doc.tobytes(garbage=3, deflate=True, use_objstms=1)
    finally:
        doc.close()
    return data, png, empty


def _free_pair(src: str, suffix: str) -> tuple:
    """Free '{stem}{suffix}.pdf' and '{stem}{suffix}_지도.png' that share their number."""
    pdf = paths.output_path(src, suffix, ".pdf")
    n = 1
    while True:
        tail = "" if n == 1 else f" ({n})"
        stem = f"{os.path.splitext(os.path.basename(str(src)))[0]}{suffix}"
        pdf = pdf.with_name(f"{stem}{tail}.pdf")
        png = pdf.with_name(f"{stem}_지도{tail}.png")
        if not pdf.exists() and not png.exists():
            return pdf, png
        n += 1


def _make(src_path, cols: int, rows: int, line_art: Image.Image, options: dict | None, report):
    options = options if isinstance(options, dict) else {}
    report = report or (lambda pct, msg: None)
    cols, rows = parse_grid((cols, rows))
    try:
        per_sheet = int(options.get("per_sheet") or 1)
    except (TypeError, ValueError):
        per_sheet = 1
    if per_sheet not in PER_SHEET:
        per_sheet = 1
    report(3, "조각 나누는 중")
    grey = _grey_array(line_art)
    h, w = grey.shape
    if w < cols * 8 or h < rows * 8:
        raise UserError("그림이 너무 작아요")
    lay = plan_layout(w, h, cols, rows, per_sheet)
    ink = options.get("ink") or "auto"
    soft = ink == "gray" or (ink == "auto" and _is_soft(grey))
    grow_mm = 0.0
    stroke_px = 0.0
    if not soft:
        try:
            floor_mm = float(options.get("min_line_mm", MIN_LINE_MM))
        except (TypeError, ValueError):
            floor_mm = MIN_LINE_MM
        stroke_px = stroke_width_px(grey)
        stroke_mm = stroke_px * lay.piece_w / (w / cols)
        if 0 < stroke_mm < floor_mm:
            grow_mm = floor_mm - stroke_mm
    try:
        target = int(options.get("target_bytes") or config.TARGET)
    except (TypeError, ValueError):
        target = config.TARGET
    rounds = ((85, GREY_DPI), (72, GREY_DPI), (62, 120), (50, 100)) if soft else ((0, 0),)
    for quality, grey_dpi in rounds:
        data, png, empty = _build(grey, lay, options, soft, grow_mm, quality, grey_dpi, report, stroke_px)
        if len(data) <= target:
            break
    report(96, "저장하는 중")
    pdf_path, png_path = _free_pair(str(src_path), f"_협동화_{cols}x{rows}")
    outputs = [str(paths.write_bytes(pdf_path, data))]
    if png is not None:
        outputs.append(str(paths.write_bytes(png_path, png)))
    info = {"layout": lay, "bytes": len(data), "png_bytes": len(png) if png else 0, "empty": empty,
            "soft": soft, "grow_mm": grow_mm, "pages": 1 + lay.sheets, "stroke_px": stroke_px}
    return outputs, info


def make_mural(src_path, cols: int, rows: int, line_art: Image.Image, options: dict | None = None,
               report=None) -> list[str]:
    """Write '{name}_협동화_{cols}x{rows}.pdf' (+ '..._지도.png') next to src_path.

    line_art: the colouring page of the picture (black lines on white, upright, any size).
    options:  per_sheet 1 | 2 | 4 (pieces per A4, default 1), inner_mark (True), name_line (True),
              png (True), ink "auto" | "line" | "gray", min_line_mm (0.4), target_bytes
    report:   report(pct, msg) progress callback
    Returns the paths written, the PDF first.
    """
    return _make(src_path, cols, rows, line_art, options, report)[0]


def detail_text(info: dict) -> str:
    """The short text for the result card, e.g. '4×3 · 12조각, 13쪽, 1.1MB, 다 붙이면 111×77cm'."""
    lay: Layout = info["layout"]
    mw, mh = lay.mural_mm
    text = (f"{lay.cols}×{lay.rows} · {lay.pieces}조각, {info['pages']}쪽, "
            f"{paths.human_size(info['bytes'])}, 다 붙이면 {round(mw / 10)}×{round(mh / 10)}cm")
    if info["empty"]:
        text += f" (거의 빈 조각 {len(info['empty'])}개)"
    return text


def mural(src: str, options: dict, report) -> dict:
    """Per-file handler: photo -> colouring page -> mural.

    options: cols, rows (required; one of GRIDS; `grid: "4x3"` is read as well),
             per_sheet 1 | 2 | 4, and what make_mural() takes.
    The line drawing is made for the mural: the more sheets along the long side, the larger
    the image and the bolder the pen on each sheet (coloring.to_coloring, pages_long).
    """
    from . import coloring, imageio

    options = dict(options) if isinstance(options, dict) else {}
    # small pieces (2 or 4 on a sheet, many sheets) keep a pen children can follow: the map's floor
    options.setdefault("min_line_mm", MAP_MIN_LINE_MM)
    cols, rows = parse_grid(options.get("grid") or (options.get("cols"), options.get("rows")))
    report(2, "사진 여는 중")
    im = imageio.open_image(src)
    drawn: dict = {}
    line_art = coloring.line_art(im, lambda pct, msg: report(3 + pct * 0.57, msg),
                                 pages_long=max(cols, rows), info=drawn)
    outputs, info = _make(src, cols, rows, line_art, options,
                          lambda pct, msg: report(60 + pct * 0.4, msg))
    detail = detail_text(info)
    notes = coloring.warning_text(drawn, coloring.MURAL_WARNINGS)
    if notes:
        detail += f". {notes}"
    return {"outputs": outputs, "detail": detail}
