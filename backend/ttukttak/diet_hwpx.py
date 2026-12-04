"""용량 줄이기 (diet) for HWPX directly in the zip - the fallback for a PC without 한글.

(With 한글 installed, its own picture reduction is the better tool: it also handles HWP,
OLE objects and odd pictures - see diet_hwp.py.)

An hp:pic stores its geometry in units of the bitmap's pixels:
    hp:imgDim  dimwidth/dimheight = pixels x 75           (HWPUNIT at 96 dpi)
    hp:imgClip left/right/top/bottom = the visible rectangle, same unit
    hp:sz      the size on the page (HWPUNIT, 7200 per inch)
so a smaller bitmap needs imgDim and imgClip scaled with it. That is what 한글's own
"그림 용량 줄이기" writes, and what MODE "patch" does here:
    * BinData JPEG / PNG that are only used by hp:pic elements are resampled to what the
      page size needs (220 -> 72 dpi ladder as for Office files), and every hp:pic that
      shows them gets imgDim / imgClip multiplied by the same factor;
    * pictures used anywhere else (cell / page background brushes in header.xml, where a
      tiled fill depends on the pixel size) are only re-encoded at the same pixel size;
    * the picture type never changes (no manifest edit), BMP / GIF / EMF / OLE are left alone;
    * every other entry is copied as it is, same order, same method (mimetype first, stored).
MODE "keep" re-encodes at the same pixel size only (no XML change at all).
"""

from __future__ import annotations

import os
import re
import sys
import zipfile

from . import config, diet_image, paths
from .config import AlreadySmall, UserError

LADDER = ((220, 85), (150, 80), (110, 72), (96, 65), (72, 55))
MIN_GAIN = 0.10
PX_UNIT = 75                # HWPUNIT per pixel in imgDim / imgClip
UNITS_PER_INCH = 7200.0

_PIC = re.compile(rb"<hp:pic\b.*?</hp:pic>", re.S)
_REF = re.compile(rb'binaryItemIDRef="([^"]+)"')
_SZ = re.compile(rb'<hp:sz\b[^>]*?\bwidth="(\d+)"[^>]*?\bheight="(\d+)"')
_CLIP = re.compile(rb'<hp:imgClip\b[^>]*?/>')
_DIM = re.compile(rb'<hp:imgDim\b[^>]*?/>')
_ITEM = re.compile(rb"<opf:item\b[^>]*?/>")


def _attr(tag: bytes, name: str) -> int | None:
    m = re.search(rb'\b' + name.encode() + rb'="(-?\d+)"', tag)
    return int(m.group(1)) if m else None


def _set_attrs(tag: bytes, values: dict[str, int]) -> bytes:
    for name, v in values.items():
        tag = re.sub(rb'(\b' + name.encode() + rb'=")-?\d+(")', lambda m: m.group(1) + str(v).encode() + m.group(2),
                     tag, count=1)
    return tag


def _scan(z: zipfile.ZipFile) -> tuple[dict[str, dict], dict[str, bytes]]:
    """-> ({BinData path: {"id", "uses": [...], "elsewhere": bool}}, {xml name: bytes})"""
    names = set(z.namelist())
    id_to_path: dict[str, str] = {}
    if "Contents/content.hpf" in names:
        for m in _ITEM.finditer(z.read("Contents/content.hpf")):
            i = re.search(rb'\bid="([^"]+)"', m.group())
            h = re.search(rb'\bhref="([^"]+)"', m.group())
            if i and h and h.group(1).decode("utf-8", "replace") in names:
                id_to_path[i.group(1).decode()] = h.group(1).decode("utf-8", "replace")
    media = {path: {"id": i, "uses": [], "elsewhere": False} for i, path in id_to_path.items()
             if path.lower().startswith("bindata/")}
    xmls: dict[str, bytes] = {}
    for name in z.namelist():
        if not (name.lower().startswith("contents/") and name.lower().endswith(".xml")):
            continue
        data = z.read(name)
        if b"binaryItemIDRef" not in data:
            continue
        xmls[name] = data
        inside = 0
        for m in _PIC.finditer(data):
            pic = m.group()
            refs = _REF.findall(pic)
            inside += len(refs)
            sz, clip, dim = _SZ.search(pic), _CLIP.search(pic), _DIM.search(pic)
            for ref in refs:
                path = id_to_path.get(ref.decode())
                if path not in media:
                    continue
                if len(refs) != 1 or not (sz and clip and dim):
                    media[path]["elsewhere"] = True          # a shape we do not understand
                    continue
                dw, dh = _attr(dim.group(), "dimwidth"), _attr(dim.group(), "dimheight")
                cl, cr = _attr(clip.group(), "left"), _attr(clip.group(), "right")
                ct, cb = _attr(clip.group(), "top"), _attr(clip.group(), "bottom")
                if None in (dw, dh, cl, cr, ct, cb) or dw <= 0 or dh <= 0 or cr <= cl or cb <= ct:
                    media[path]["elsewhere"] = True
                    continue
                media[path]["uses"].append({
                    "inches": (int(sz.group(1)) / UNITS_PER_INCH, int(sz.group(2)) / UNITS_PER_INCH),
                    "visible": (min(1.0, (cr - cl) / dw), min(1.0, (cb - ct) / dh)), "dim": (dw, dh)})
        # references outside hp:pic (brushes ...): the pixel size of those must stay
        total = {}
        for ref in _REF.findall(data):
            total[ref] = total.get(ref, 0) + 1
        in_pics = {}
        for m in _PIC.finditer(data):
            for ref in _REF.findall(m.group()):
                in_pics[ref] = in_pics.get(ref, 0) + 1
        for ref, n in total.items():
            path = id_to_path.get(ref.decode())
            if path in media and n > in_pics.get(ref, 0):
                media[path]["elsewhere"] = True
    return media, xmls


def _need(entry: dict, dpi: int) -> tuple[float, float] | None:
    if entry["elsewhere"] or not entry["uses"]:
        return None
    return (max(u["inches"][0] * dpi / u["visible"][0] for u in entry["uses"]),
            max(u["inches"][1] * dpi / u["visible"][1] for u in entry["uses"]))


def _patch_xml(data: bytes, factors: dict[bytes, tuple[float, float, int, int]]) -> bytes:
    """Scale imgDim / imgClip of every hp:pic whose bitmap changed size.
    factors: binaryItemIDRef -> (fx, fy, new width px, new height px)"""
    def one(m):
        pic = m.group()
        refs = _REF.findall(pic)
        if len(refs) != 1 or refs[0] not in factors:
            return pic
        fx, fy, w, h = factors[refs[0]]
        clip, dim = _CLIP.search(pic), _DIM.search(pic)
        c = clip.group()
        new_clip = _set_attrs(c, {"left": round(_attr(c, "left") * fx), "right": round(_attr(c, "right") * fx),
                                  "top": round(_attr(c, "top") * fy), "bottom": round(_attr(c, "bottom") * fy)})
        new_dim = _set_attrs(dim.group(), {"dimwidth": w * PX_UNIT, "dimheight": h * PX_UNIT})
        return pic.replace(c, new_clip, 1).replace(dim.group(), new_dim, 1)

    return _PIC.sub(one, data)


def diet_hwpx_zip(src: str, options: dict, report, mode: str = "patch") -> dict:
    """Per-file handler (fallback path): '{이름}_압축.hwpx' next to the source.

    mode "patch": resample + adjust imgDim / imgClip;  "keep": same pixel size only;
    "bitmap_only" exists for the experiment that shows why the XML must follow (do not ship).
    """
    try:
        target = int(options.get("target_bytes") or config.TARGET)
    except (TypeError, ValueError):
        target = config.TARGET
    size0 = paths.file_size(src)
    report(3, "한글 문서 여는 중")
    diet_image.leave_small_document(size0)
    tmp = str(paths.temp_path(".hwpx", "diet"))
    try:
        try:
            z = zipfile.ZipFile(src)
        except zipfile.BadZipFile:
            raise UserError("한글 문서가 아니거나 손상된 파일이에요")
        except FileNotFoundError:
            raise UserError("파일을 찾을 수 없어요")
        with z:
            names = z.namelist()
            if "Contents/content.hpf" not in names:
                raise UserError("한글 문서가 아니거나 손상된 파일이에요")
            if "META-INF/manifest.xml" in names and b"encryption-data" in z.read("META-INF/manifest.xml"):
                raise UserError("암호가 걸린 문서예요. 암호를 풀고 다시 넣어 주세요")
            media, xmls = _scan(z)
            raster = {p: e for p, e in media.items()
                      if os.path.splitext(p)[1].lower() in (".jpg", ".jpeg", ".png")}
            if not raster:
                if size0 > target and any(e["uses"] or e["elsewhere"] for e in media.values()):
                    # pictures are there (BMP, GIF ...), but this path cannot make them smaller
                    raise UserError("이 문서의 그림(BMP 등)은 한글이 있어야 줄일 수 있어요")
                raise AlreadySmall("줄일 그림이 없는 문서예요")
            other = sum(i.compress_size for i in z.infolist() if i.filename not in raster) + 100 * len(names)
            originals = {p: z.read(p) for p in raster}
            under = size0 <= target
            ladder = LADDER[:1] if under else LADDER
            best = None
            for i, (dpi, quality) in enumerate(ladder):
                new: dict[str, tuple[bytes, dict]] = {}
                total = other
                for j, (path, entry) in enumerate(raster.items()):
                    report(8 + 80 * (i * len(raster) + j) // (len(ladder) * len(raster)),
                           f"그림 줄이는 중 ({j + 1}/{len(raster)})")
                    need = _need(entry, dpi) if mode != "keep" else None
                    res = diet_image.recompress_embedded(originals[path], need, quality, allow_jpeg=False,
                                                         keep_pixels=need is None)
                    is_png = path.lower().endswith(".png")
                    if res and (res[1] == "png") == is_png:
                        new[path] = (res[0], res[2])
                        total += len(res[0])
                    else:
                        total += len(originals[path])
                print(f"[hwpx] {dpi} dpi q{quality}: about {total} bytes, {len(new)}/{len(raster)} pictures smaller",
                      file=sys.stderr)
                if best is None or total < best[0]:
                    best = (total, new, dpi)
                if total <= (size0 * (1 - MIN_GAIN) if under else target):
                    break
            total, new, dpi = best
            if not new or total > size0 * (1 - MIN_GAIN):
                if under:
                    raise AlreadySmall(f"이미 작아서 그대로 뒀어요 ({paths.human_size(size0)})")
                raise UserError("그림을 줄여도 용량이 거의 그대로예요")
            factors = {}
            for path, (_data, info) in new.items():
                (w0, h0), (w, h) = info["px0"], info["px"]
                if (w, h) != (w0, h0):
                    factors[raster[path]["id"].encode()] = (w / w0, h / h0, w, h)
            report(90, "저장하는 중")
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as out:
                for info in z.infolist():
                    name = info.filename
                    if name in new:
                        data = new[name][0]
                    elif name in xmls and factors and mode == "patch":
                        data = _patch_xml(xmls[name], factors)
                    else:
                        data = z.read(info)
                    zi = zipfile.ZipInfo(name, date_time=info.date_time)
                    zi.compress_type = info.compress_type
                    zi.external_attr = info.external_attr
                    zi.create_system = info.create_system
                    out.writestr(zi, data)
        with zipfile.ZipFile(tmp) as check:
            if check.testzip() is not None or check.namelist() != names:
                raise UserError("줄인 문서가 올바르지 않아 버렸어요")
        size = paths.file_size(tmp)
        if size >= size0:
            raise AlreadySmall(f"이미 작아서 그대로 뒀어요 ({paths.human_size(size0)})")
        dest = paths.publish(tmp, paths.output_path(src, "_압축", ".hwpx"))
    finally:
        paths.remove_quiet(tmp)
    detail = f"{paths.human_size(size0)} → {paths.human_size(size)} (그림 {len(raster)}개 중 {len(new)}개 줄임)"
    if size > target:
        detail += f" (더는 못 줄였어요, 목표 {paths.human_size(target)})"
    print(f"[hwpx] {size0} -> {size} at {dpi} dpi, mode {mode}", file=sys.stderr)
    return {"outputs": [str(dest)], "detail": detail}
