"""Prepare 2D assets from the original art.

  uv run --no-project --with pillow --with numpy python tools/prep_assets.py [--only sprites|logo] [--from <art>] [--master <dir>] [--out <dir>] [--colors]

--only sprites writes just the seven helpers, --only logo just the logo art.
--from <art> takes the helpers from another drawing (default: assets/characters-source.webp).
--master <dir> also saves each helper at twice the size (long side 1024), for later edits.
--out <dir> writes the helpers there instead of app/img (to look at them first).

Outputs (app/img/):
  pet.png          the floating widget art, cropped tight, 720 px wide
  pet-mask.json    row runs of opaque pixels, used to shape the window (click-through outside)
  icon.png/.ico    tray / window icon (white chalk with crown)
  spr-<id>.png     the seven helpers, cut out of the character sheet: trimmed, long side 512

The character sheet (assets/characters-source.webp) holds seven drawings in two rows, read
left to right:
  row 1   pili  (yellow, photo card and jar: 누끼 따기)     buni (blue, magnifier: 해상도 키우기)
          dangi (pink, blur band: 얼굴 블러)                mongi (white, papers and folder: PDF)
  row 2   rope  (yellow on a spring: 용량 줄이기)           pencil (pink with a brush: 컬러링 도안)
          grad  (all four around a painting: 협동화)
A sheet with a transparent background is cut as it is. On a white sheet the white around the
drawings is taken away first, by a flood fill from the outside, so white bodies and white paper
inside the black outline stay white.
"""
import json
import os
import sys

import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "assets", "source")
SHEET = os.path.join(ROOT, "assets", "characters-source.webp")
QR_SHEET = os.path.join(ROOT, "assets", "characters-qr.webp")
OUT = os.path.join(ROOT, "app", "img")

# the drawings of the sheet in reading order (row by row, left to right) -> actor id
ORDER = ["pili", "buni", "dangi", "mongi", "rope", "pencil", "grad"]
ROWS = [4, 3]
LONG_SIDE = 512
GAP = 24           # px of empty sheet that separates two drawings (inside a drawing, parts are closer)
EDGE = 1           # px of empty border kept around a trimmed drawing (none: the outline touches the edge)


def bbox_alpha(im, thr=8):
    a = np.asarray(im.split()[3])
    ys, xs = np.where(a > thr)
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


# ---------------------------------------------------------------------------------------
# a white sheet: take the white around the drawings away
# ---------------------------------------------------------------------------------------
def clear_white(rgba, near=236):
    """Flood fill from the border through near-white pixels; what is reached becomes clear.
    Pixels next to it (the soft edge of the black outline) get an alpha from how white they
    are, and their colour is taken off the white they were painted on (no light halo)."""
    rgb = rgba[..., :3].astype(np.float32)
    reach = grow_from_border(rgb.min(axis=2) >= near)
    edge = reach.copy()
    for _ in range(2):                  # the soft rim of the outline is about two pixels wide
        grown = edge.copy()
        grown[1:, :] |= edge[:-1, :]; grown[:-1, :] |= edge[1:, :]; grown[:, 1:] |= edge[:, :-1]; grown[:, :-1] |= edge[:, 1:]
        edge = grown
    edge &= ~reach
    out = rgba.astype(np.float32)
    a = np.clip((255.0 - rgb.min(axis=2)) / (255.0 - 40.0), 0, 1)        # how much ink is in the pixel
    a = np.where(edge, a, 1.0)
    a = np.where(reach, 0.0, a)
    safe = np.maximum(a, 1e-3)[..., None]
    out[..., :3] = np.where(edge[..., None], np.clip((rgb - 255.0 * (1 - safe)) / safe, 0, 255), rgb)
    out[..., 3] = a * 255.0 * (rgba[..., 3] / 255.0)
    return out.round().astype(np.uint8)


# ---------------------------------------------------------------------------------------
# find the seven drawings
# ---------------------------------------------------------------------------------------
def runs(filled, gap):
    """[start, end) of the stretches of True, joining stretches closer than `gap`."""
    idx = np.where(filled)[0]
    if not len(idx):
        return []
    out = [[int(idx[0]), int(idx[0]) + 1]]
    for i in idx[1:]:
        if i - out[-1][1] < gap:
            out[-1][1] = int(i) + 1
        else:
            out.append([int(i), int(i) + 1])
    return out


def drawings(alpha):
    """Boxes (x0, y0, x1, y1) of the drawings in reading order: the rows are bands of rows with
    ink, each row splits where whole columns are empty."""
    ink = alpha > 8
    boxes = []
    for y0, y1 in runs(ink.any(axis=1), GAP):
        band = ink[y0:y1]
        for x0, x1 in runs(band.any(axis=0), GAP):
            ys = np.where(band[:, x0:x1].any(axis=1))[0]
            boxes.append((x0, y0 + int(ys.min()), x1, y0 + int(ys.max()) + 1))
    return boxes


def grow_from_border(mask):
    """The part of `mask` that can be reached from the picture's border through `mask`."""
    reach = np.zeros_like(mask)
    reach[0, :] = mask[0, :]; reach[-1, :] = mask[-1, :]; reach[:, 0] = mask[:, 0]; reach[:, -1] = mask[:, -1]
    while True:
        grown = reach.copy()
        grown[1:, :] |= reach[:-1, :]; grown[:-1, :] |= reach[1:, :]
        grown[:, 1:] |= reach[:, :-1]; grown[:, :-1] |= reach[:, 1:]
        grown &= mask
        if (grown == reach).all():
            return reach
        reach = grown


def fill_glass(rgba, min_px=400, min_alpha=100):
    """A see-through part closed in by the outline (the glass of 분이's magnifier) is laid on
    white paper, so it reads as glass on a dark desktop too. Only big, half-filled patches:
    the small clear gaps between an arm and the body stay clear."""
    a = rgba[..., 3]
    loose = a < 250
    closed = loose & ~grow_from_border(loose)
    seen = np.zeros_like(closed)
    out = rgba.astype(np.float32)
    h, w = closed.shape
    for y0, x0 in zip(*np.where(closed)):
        if seen[y0, x0]:
            continue
        part, todo = [], [(y0, x0)]
        seen[y0, x0] = True
        while todo:
            y, x = todo.pop()
            part.append((y, x))
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= ny < h and 0 <= nx < w and closed[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    todo.append((ny, nx))
        ys, xs = np.array(part).T
        if len(part) < min_px or a[ys, xs].mean() < min_alpha:
            continue
        k = out[ys, xs, 3:4] / 255.0
        out[ys, xs, :3] = out[ys, xs, :3] * k + 255.0 * (1 - k)
        out[ys, xs, 3] = 255.0
        print(f"   glass at {int(xs.min())},{int(ys.min())}: {len(part)} px laid on white")
    return out.round().astype(np.uint8)


def resize_rgba(im, size):
    """Resample with premultiplied alpha, so clear pixels lend no colour to the edge."""
    return im.convert("RGBa").resize(size, Image.LANCZOS).convert("RGBA")


def characters(src, master=None, out=OUT):
    sheet = Image.open(src).convert("RGBA")
    rgba = np.asarray(sheet)
    if rgba[..., 3].min() == 255:
        print("sheet has no transparency: clearing the white around the drawings")
        rgba = clear_white(rgba)
    else:
        print("sheet is transparent already")
    boxes = drawings(rgba[..., 3])
    per_row = []
    for b in boxes:
        if per_row and abs(per_row[-1][-1][1] - b[1]) < 120:
            per_row[-1].append(b)
        else:
            per_row.append([b])
    if [len(r) for r in per_row] != ROWS:
        sys.exit(f"expected rows of {ROWS} drawings, found {[len(r) for r in per_row]}: {boxes}")
    sheet = Image.fromarray(rgba, "RGBA")
    info = {}
    os.makedirs(out, exist_ok=True)
    for name, (x0, y0, x1, y1) in zip(ORDER, boxes):
        box = (max(0, x0 - EDGE), max(0, y0 - EDGE), min(sheet.width, x1 + EDGE), min(sheet.height, y1 + EDGE))
        print(f"{name:7s} box {box}")
        crop = Image.fromarray(fill_glass(np.asarray(sheet.crop(box))), "RGBA")
        for long_side, folder in ((LONG_SIDE, out), (2 * LONG_SIDE, master)):
            if not folder:
                continue
            s = long_side / max(crop.size)
            size = (max(1, round(crop.width * s)), max(1, round(crop.height * s)))
            os.makedirs(folder, exist_ok=True)
            resize_rgba(crop, size).save(os.path.join(folder, f"spr-{name}.png"), optimize=True)
        s = LONG_SIDE / max(crop.size)
        info[name] = {"box": box, "sheet_px": [crop.width, crop.height], "png": [round(crop.width * s), round(crop.height * s)]}
        print(f"   -> spr-{name}.png {info[name]['png']}")
    # (the sizes in app/characters/sprites.js come from here: png w/h, and sheet_px for the
    #  height on the stage, so the helpers keep the sizes they have to each other on the sheet)
    print(json.dumps({k: {"png": v["png"], "sheet_px": v["sheet_px"]} for k, v in info.items()}))
    return info


def logo():
    logo = Image.open(os.path.join(SRC, "logo-main.png")).convert("RGBA")
    x0, y0, x1, y1 = bbox_alpha(logo)
    pad = 12
    box = (max(0, x0 - pad), max(0, y0 - pad), min(logo.width, x1 + pad), min(logo.height, y1 + pad))
    crop = logo.crop(box)
    print("logo bbox", (x0, y0, x1, y1), "crop size", crop.size)

    W = 720
    H = round(crop.height * W / crop.width)
    pet = crop.resize((W, H), Image.LANCZOS)
    pet.save(os.path.join(OUT, "pet.png"), optimize=True)
    print("pet.png", pet.size)

    # Window shape: one solid blob (each row filled from its leftmost to rightmost painted pixel,
    # padded a little) so the whole logo, including the gaps inside the wreath, catches drops
    # while the corners outside it stay click-through.
    G = 180
    small = pet.resize((G, round(H * G / W)), Image.BOX)
    a = np.asarray(small.split()[3]) > 10
    gh = a.shape[0]
    PAD, VR = 3, 3
    rows = []
    for y in range(gh):
        band = a[max(0, y - VR):min(gh, y + VR + 1)].any(axis=0)
        xs = np.where(band)[0]
        if len(xs) == 0:
            continue
        x0, x1 = max(0, int(xs.min()) - PAD), min(G, int(xs.max()) + 1 + PAD)
        rows.append([x0, y, x1 - x0])
    with open(os.path.join(OUT, "pet-mask.json"), "w") as f:
        json.dump({"grid_w": G, "grid_h": int(gh), "runs": rows}, f)
    print("mask rows", len(rows), "grid", G, gh)

    # Icon: the chalk with its crown (centre of the logo), on transparent square.
    cw, ch = crop.size
    ic = crop.crop((round(cw * 0.26), 0, round(cw * 0.74), round(ch * 0.86)))
    side = max(ic.size)
    sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    sq.paste(ic, ((side - ic.width) // 2, (side - ic.height) // 2))
    sq.resize((256, 256), Image.LANCZOS).save(os.path.join(OUT, "icon.png"))
    sq.resize((256, 256), Image.LANCZOS).save(os.path.join(OUT, "icon.ico"), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (256, 256)])


def colors(path):
    """Dominant opaque colours of a drawing (to pick the helpers' accent colours)."""
    im = Image.open(path).convert("RGBA")
    arr = np.asarray(im).reshape(-1, 4)
    arr = arr[arr[:, 3] > 250][:, :3]
    q = (arr // 8) * 8 + 4
    vals, counts = np.unique(q, axis=0, return_counts=True)
    print(os.path.basename(path))
    for i in np.argsort(-counts)[:10]:
        r, g, b = vals[i]
        print("   #%02x%02x%02x  %5.1f%%" % (r, g, b, 100 * counts[i] / len(arr)))


def single(name, src, master=None, out=OUT):
    """One drawing alone on its own sheet (transparent or white): trimmed and saved like the others."""
    sheet = Image.open(src).convert("RGBA")
    rgba = np.asarray(sheet)
    if rgba[..., 3].min() == 255:
        rgba = clear_white(rgba)
    x0, y0, x1, y1 = Image.fromarray(rgba[..., 3]).point(lambda v: 255 if v > 8 else 0).getbbox()
    sheet = Image.fromarray(rgba, "RGBA")
    box = (max(0, x0 - EDGE), max(0, y0 - EDGE), min(sheet.width, x1 + EDGE), min(sheet.height, y1 + EDGE))
    crop = Image.fromarray(fill_glass(np.asarray(sheet.crop(box))), "RGBA")
    for long_side, folder in ((LONG_SIDE, out), (2 * LONG_SIDE, master)):
        if not folder:
            continue
        s = long_side / max(crop.size)
        os.makedirs(folder, exist_ok=True)
        resize_rgba(crop, (max(1, round(crop.width * s)), max(1, round(crop.height * s)))).save(os.path.join(folder, f"spr-{name}.png"), optimize=True)
    s = LONG_SIDE / max(crop.size)
    print(f"{name:7s} box {box} sheet_px {list(crop.size)} -> spr-{name}.png {[round(crop.width * s), round(crop.height * s)]}")


def main():
    args = sys.argv[1:]
    opt = lambda key: args[args.index(key) + 1] if key in args[:-1] else ""
    only, src, master, out = opt("--only"), opt("--from") or SHEET, opt("--master") or None, opt("--out") or OUT
    if only not in ("", "sprites", "logo"):
        sys.exit("--only sprites | logo")
    if only != "sprites":
        logo()
    if only != "logo":
        characters(src, master, out)
        # 분이 holding up a QR code: the helper of the QR maker, drawn on a sheet of its own
        if os.path.exists(QR_SHEET):
            single("qr", QR_SHEET, master, out)
    if "--colors" in args:
        for name in ORDER:
            colors(os.path.join(out, f"spr-{name}.png"))


main()
