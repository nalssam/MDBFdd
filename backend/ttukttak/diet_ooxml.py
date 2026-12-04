"""용량 줄이기 (diet) for PPTX / DOCX / XLSX (and their macro / show variants) without starting Office.

The file is a zip. Only the embedded pictures are touched:
  * every picture is looked up where it is USED (a:blip r:embed ...): the size it is shown
    at (a:ext / wp:extent, group scaling included) and its crop (a:srcRect, percentages).
    From that the pixels it needs at 220 / 150 / 110 / 96 / 72 dpi follow; a picture used
    in several places keeps what its largest use needs.
  * JPEG -> smaller JPEG; PNG / BMP / TIFF photo without transparency -> JPEG (the part is
    renamed, every .rels that points to it and [Content_Types].xml are updated);
    pictures with transparency and flat graphics stay PNG.
  * EMF / WMF / SVG / GIF / video / audio / OLE objects / fonts are left alone and counted.
  * every other part is copied as it is (same bytes after unzipping), in the same order,
    with the same compression method; the XML of slides / pages is never re-written.
Nothing else is "optimised": no XML minifying, no removal of unused layouts.
"""

from __future__ import annotations

import os
import posixpath
import re
import sys
import zipfile
from urllib.parse import unquote
from xml.etree import ElementTree as ET

from . import config, diet_image, paths
from .config import AlreadySmall, UserError

# (dpi the pictures are resampled to, JPEG quality). 220 = Office "인쇄용", 150 = "웹", 96 = "전자 메일"
LADDER = ((220, 85), (150, 80), (110, 72), (96, 65), (72, 55))
MIN_GAIN = 0.10
EMU_PER_INCH = 914400.0
_CFB_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

RASTER_EXTS = {".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".bmp", ".dib", ".tif", ".tiff"}
LEFT_ALONE = {".emf": "벡터 그림", ".wmf": "벡터 그림", ".svg": "벡터 그림", ".gif": "GIF",
              ".mp4": "동영상", ".m4v": "동영상", ".mov": "동영상", ".wmv": "동영상", ".avi": "동영상",
              ".mpg": "동영상", ".mpeg": "동영상", ".mkv": "동영상",
              ".mp3": "소리", ".wav": "소리", ".m4a": "소리", ".wma": "소리", ".aac": "소리"}
OLD_BINARY = {".ppt": ".pptx", ".pps": ".ppsx", ".doc": ".docx", ".xls": ".xlsx"}
_APP_NAME = {".ppt": "파워포인트", ".pps": "파워포인트", ".doc": "워드", ".xls": "엑셀"}

_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_REL_TAG = re.compile(rb"<(?:\w+:)?Relationship\b[^>]*>")
_ATTR = re.compile(rb"""([\w:]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _xml_unescape(s: str) -> str:
    return (s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
            .replace("&apos;", "'").replace("&amp;", "&"))


def _rels_source(rels_name: str) -> str:
    """'ppt/slides/_rels/slide1.xml.rels' -> 'ppt/slides/slide1.xml'"""
    folder, base = posixpath.split(rels_name)
    return posixpath.join(posixpath.dirname(folder), base[:-5])


def _resolve(source_part: str, target: str) -> str:
    target = unquote(_xml_unescape(target))
    if target.startswith("/"):
        return posixpath.normpath(target[1:])
    return posixpath.normpath(posixpath.join(posixpath.dirname(source_part), target))


def _relationships(rels_bytes: bytes) -> list[dict]:
    out = []
    for m in _REL_TAG.finditer(rels_bytes):
        attrs = {x.group(1).decode(): (x.group(2) if x.group(2) is not None else x.group(3))
                 .decode("utf-8", "replace") for x in _ATTR.finditer(m.group())}
        attrs["_span"] = m.span()
        out.append(attrs)
    return out


# --- where and how big is every picture shown ---------------------------------------
def _num(el, name: str) -> float:
    try:
        return float(el.get(name) or 0)
    except ValueError:
        return 0.0


def _own_extent(el) -> tuple[float, float] | None:
    """(cx, cy) in EMU that this element states for itself, if any."""
    for child in el:
        name = _local(child.tag)
        if name in ("extent", "ext") and child.get("cx"):          # wp:extent, xdr:ext
            cx, cy = _num(child, "cx"), _num(child, "cy")
            if cx > 0 and cy > 0:
                return cx, cy
        if name == "spPr":
            for x in child:
                if _local(x.tag) == "xfrm":
                    for e in x:
                        if _local(e.tag) == "ext":
                            cx, cy = _num(e, "cx"), _num(e, "cy")
                            if cx > 0 and cy > 0:
                                return cx, cy
    return None


def _group_scale(el) -> tuple[float, float]:
    """Scale a group applies to its children (ext / chExt), (1, 1) for anything else."""
    if _local(el.tag) != "grpSp":
        return 1.0, 1.0
    for child in el:
        if _local(child.tag) == "grpSpPr":
            for x in child:
                if _local(x.tag) == "xfrm":
                    ext = ch = None
                    for e in x:
                        if _local(e.tag) == "ext":
                            ext = (_num(e, "cx"), _num(e, "cy"))
                        elif _local(e.tag) == "chExt":
                            ch = (_num(e, "cx"), _num(e, "cy"))
                    if ext and ch and ch[0] > 0 and ch[1] > 0:
                        return ext[0] / ch[0], ext[1] / ch[1]
    return 1.0, 1.0


def _uses_in_part(xml: bytes, rid_to_media: dict[str, str]) -> list[dict]:
    """Every reference to a picture in one XML part: {"media", "inches": (w, h) | None,
    "visible": (fx, fy), "exact_colours": bool, "tiled": bool (absent = False)}."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return [{"media": m, "inches": None, "visible": (1.0, 1.0), "exact_colours": False}
                for m in set(rid_to_media.values())]
    parent = {c: p for p in root.iter() for c in p}
    uses = []
    for el in root.iter():
        rid = None
        for key in (f"{{{_R_NS}}}embed", f"{{{_R_NS}}}id", f"{{{_R_NS}}}pict", f"{{{_R_NS}}}href"):
            v = el.get(key)
            if v and v in rid_to_media:
                rid = v
                break
        if rid is None:
            continue
        use = {"media": rid_to_media[rid], "inches": None, "visible": (1.0, 1.0),
               "exact_colours": any(_local(c.tag) == "clrChange" for c in el),
               # drawn at the bitmap's own size, so the pixel size must stay: an xlsx sheet
               # background, a VML tile / pattern fill, a blipFill with a:tile (below)
               "tiled": _local(el.tag) == "picture"
                        or (_local(el.tag) == "fill" and (el.get("type") or "").lower() in ("tile", "pattern"))}
        holder = parent.get(el)
        if holder is not None:
            for sib in holder:
                if _local(sib.tag) == "tile":
                    use["tiled"] = True
                elif _local(sib.tag) == "srcRect":
                    l, t = max(0.0, _num(sib, "l")), max(0.0, _num(sib, "t"))
                    r, b = max(0.0, _num(sib, "r")), max(0.0, _num(sib, "b"))
                    use["visible"] = (max(0.02, 1 - (l + r) / 100000.0), max(0.02, 1 - (t + b) / 100000.0))
        size = None
        sx = sy = 1.0
        anc = holder
        while anc is not None:
            if size is None:
                size = _own_extent(anc)
            else:
                gx, gy = _group_scale(anc)
                sx, sy = sx * gx, sy * gy
            anc = parent.get(anc)
        if size:
            use["inches"] = (size[0] * sx / EMU_PER_INCH, size[1] * sy / EMU_PER_INCH)
        uses.append(use)
    return uses


def _page_inches(z: zipfile.ZipFile, names: set[str]) -> tuple[float, float]:
    """Slide / page size: the most a picture of unknown size can need."""
    try:
        if "ppt/presentation.xml" in names:
            m = re.search(rb'<p:sldSz\b[^>]*\bcx="(\d+)"[^>]*\bcy="(\d+)"', z.read("ppt/presentation.xml"))
            if m:
                return int(m.group(1)) / EMU_PER_INCH, int(m.group(2)) / EMU_PER_INCH
        if "word/document.xml" in names:
            m = re.search(rb'<w:pgSz\b[^>]*\bw:w="(\d+)"[^>]*\bw:h="(\d+)"', z.read("word/document.xml"))
            if m:
                return int(m.group(1)) / 1440.0, int(m.group(2)) / 1440.0
            return 8.27, 11.69
    except Exception:
        pass
    return 13.33, 7.5


class _Plan:
    """What the scan of one document found."""

    def __init__(self) -> None:
        self.media: dict[str, dict] = {}       # part name -> {"uses": [...], "lossless": bool}
        self.left: dict[str, int] = {}         # kind of thing left alone -> count
        self.page = (13.33, 7.5)
        self.rels: dict[str, bytes] = {}       # rels part -> bytes


def _scan(z: zipfile.ZipFile) -> _Plan:
    plan = _Plan()
    names = set(z.namelist())
    plan.page = _page_inches(z, names)
    for name in z.namelist():
        ext = posixpath.splitext(name)[1].lower()
        folder = posixpath.basename(posixpath.dirname(name)).lower()
        if folder == "media" or ext in LEFT_ALONE:
            if ext in RASTER_EXTS:
                plan.media.setdefault(name, {"uses": [], "lossless": False})
            elif ext in LEFT_ALONE:
                plan.left[LEFT_ALONE[ext]] = plan.left.get(LEFT_ALONE[ext], 0) + 1
        elif folder == "embeddings":
            plan.left["넣은 파일"] = plan.left.get("넣은 파일", 0) + 1
    for name in z.namelist():
        if not name.endswith(".rels"):
            continue
        data = z.read(name)
        plan.rels[name] = data
        source = _rels_source(name)
        rid_to_media = {}
        for rel in _relationships(data):
            if rel.get("TargetMode", "").lower() == "external" or not rel.get("Target"):
                continue
            part = _resolve(source, rel["Target"])
            if part in names and posixpath.splitext(part)[1].lower() in RASTER_EXTS \
                    and rel.get("Type", "").endswith("/image"):
                plan.media.setdefault(part, {"uses": [], "lossless": False})
                rid_to_media[rel.get("Id", "")] = part
        if rid_to_media and source in names:
            if source.lower().endswith((".xml", ".vml")):
                found = _uses_in_part(z.read(source), rid_to_media)
            else:
                found = []
            seen = {u["media"] for u in found}
            for part in set(rid_to_media.values()) - seen:      # referenced, but we did not see how
                found.append({"media": part, "inches": None, "visible": (1.0, 1.0), "exact_colours": False})
            for u in found:
                plan.media[u["media"]]["uses"].append(u)
                if u["exact_colours"]:
                    plan.media[u["media"]]["lossless"] = True
                if u.get("tiled"):
                    plan.media[u["media"]]["keep_pixels"] = True
    return plan


def _need_px(entry: dict, page: tuple[float, float], dpi: int) -> tuple[float, float]:
    need_w = need_h = 0.0
    for u in entry["uses"] or [{"inches": None, "visible": (1.0, 1.0)}]:
        w_in, h_in = u["inches"] or page
        need_w = max(need_w, w_in * dpi / u["visible"][0])
        need_h = max(need_h, h_in * dpi / u["visible"][1])
    return need_w, need_h


# --- writing -----------------------------------------------------------------------
def _unique_name(old: str, new_ext: str, taken: set[str]) -> str:
    stem = posixpath.splitext(old)[0]
    cand, n = stem + new_ext, 1
    while cand in taken:
        n += 1
        cand = f"{stem}_{n}{new_ext}"
    taken.add(cand)
    return cand


def _patch_rels(rels_name: str, data: bytes, renames: dict[str, str]) -> bytes:
    source = _rels_source(rels_name)
    out, pos = [], 0
    for rel in _relationships(data):
        if rel.get("TargetMode", "").lower() == "external" or not rel.get("Target"):
            continue
        new_part = renames.get(_resolve(source, rel["Target"]))
        if not new_part:
            continue
        start, end = rel["_span"]
        tag = data[start:end]
        old_ext = posixpath.splitext(rel["Target"])[1]
        new_target = rel["Target"][:len(rel["Target"]) - len(old_ext)] + posixpath.splitext(new_part)[1]
        if posixpath.basename(_resolve(source, new_target)) != posixpath.basename(new_part):
            new_target = posixpath.join(posixpath.dirname(rel["Target"]), posixpath.basename(new_part))
        tag = re.sub(rb"""(\bTarget\s*=\s*)("[^"]*"|'[^']*')""",
                     lambda m: m.group(1) + b'"' + new_target.encode("utf-8") + b'"', tag, count=1)
        out.append(data[pos:start] + tag)
        pos = end
    out.append(data[pos:])
    return b"".join(out)


def _patch_content_types(data: bytes, renames: dict[str, str]) -> bytes:
    kinds = {".jpg": b"image/jpeg", ".png": b"image/png"}
    for old, new in renames.items():
        ext = posixpath.splitext(new)[1].lower()
        # an Override for the old part follows it to the new name
        pat = re.compile(rb'<Override\b[^>]*\bPartName="/' + re.escape(old.encode("utf-8")) + rb'"[^>]*/>')
        data = pat.sub(b'<Override PartName="/' + new.encode("utf-8") + b'" ContentType="' + kinds[ext] + b'"/>',
                       data)
        if not re.search(rb'<Default\b[^>]*\bExtension="' + ext[1:].encode() + rb'"', data, flags=re.I):
            m = re.search(rb"<Types\b[^>]*>", data)
            if not m:
                raise UserError("문서 구조를 읽지 못했어요")
            add = b'<Default Extension="' + ext[1:].encode() + b'" ContentType="' + kinds[ext] + b'"/>'
            data = data[:m.end()] + add + data[m.end():]
    return data


def _write(z: zipfile.ZipFile, dst: str, new_media: dict[str, tuple[bytes, str]], plan: _Plan) -> None:
    taken = set(z.namelist())
    renames: dict[str, str] = {}
    for part, (_data, kind) in new_media.items():
        ext = posixpath.splitext(part)[1].lower()
        is_jpeg_name = ext in (".jpg", ".jpeg", ".jpe", ".jfif")
        if kind == "jpeg" and not is_jpeg_name:
            renames[part] = _unique_name(part, ".jpg", taken)
        elif kind == "png" and ext != ".png":
            renames[part] = _unique_name(part, ".png", taken)
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as out:
        for info in z.infolist():
            name = info.filename
            if name in new_media:
                data = new_media[name][0]
                name = renames.get(name, name)
            elif name in plan.rels and renames:
                data = _patch_rels(name, plan.rels[name], renames)
            elif name == "[Content_Types].xml" and renames:
                data = _patch_content_types(z.read(info), renames)
            else:
                data = z.read(info)
            zi = zipfile.ZipInfo(name, date_time=info.date_time)
            zi.compress_type = info.compress_type
            zi.external_attr = info.external_attr
            zi.create_system = info.create_system
            if info.flag_bits & 0x800:
                zi.flag_bits |= 0x800
            out.writestr(zi, data)


def _self_check(dst: str) -> None:
    """The result must be a sound package: zip intact, every internal relationship target there."""
    with zipfile.ZipFile(dst) as z:
        if z.testzip() is not None:
            raise UserError("줄인 문서가 올바르지 않아 버렸어요")
        names = set(z.namelist())
        ct = z.read("[Content_Types].xml")
        defaults = {m.group(1).decode().lower() for m in re.finditer(rb'<Default\b[^>]*\bExtension="([^"]+)"', ct)}
        overrides = {unquote(m.group(1).decode()) for m in re.finditer(rb'<Override\b[^>]*\bPartName="/([^"]+)"', ct)}
        for name in names:
            if name.endswith("/") or name == "[Content_Types].xml":
                continue
            if name.rsplit(".", 1)[-1].lower() not in defaults and name not in overrides:
                raise UserError("줄인 문서가 올바르지 않아 버렸어요")
        for name in names:
            if name.endswith(".rels"):
                source = _rels_source(name)
                for rel in _relationships(z.read(name)):
                    if rel.get("TargetMode", "").lower() == "external" or not rel.get("Target"):
                        continue
                    if rel.get("Type", "").endswith("/image") and _resolve(source, rel["Target"]) not in names:
                        raise UserError("줄인 문서가 올바르지 않아 버렸어요")


def _precheck(src: str, ext: str) -> None:
    if ext in OLD_BINARY:
        raise UserError(f"옛 형식({ext}) 문서는 줄일 수 없어요. {_APP_NAME[ext]}에서 "
                        f"{OLD_BINARY[ext]}로 저장한 뒤 다시 넣어 주세요")
    try:
        with open(src, "rb") as f:
            head = f.read(8)
    except FileNotFoundError:
        raise UserError("파일을 찾을 수 없어요")
    except OSError:
        raise UserError("파일을 열 수 없어요. 다른 프로그램에서 쓰는 중일 수 있어요")
    if not head:
        raise UserError("빈 파일이에요")
    if head == _CFB_MAGIC:
        raise UserError("암호가 걸린 문서예요. 암호를 풀고 다시 넣어 주세요")
    if not head.startswith(b"PK"):
        raise UserError("오피스 문서가 아니거나 손상된 파일이에요")


def diet_ooxml(src: str, options: dict, report) -> dict:
    """Per-file handler: '{이름}_압축.pptx|docx|xlsx' next to the source."""
    try:
        target = int(options.get("target_bytes") or config.TARGET)
    except (TypeError, ValueError):
        target = config.TARGET
    ext = os.path.splitext(src)[1].lower()
    size0 = paths.file_size(src)
    report(3, "문서 여는 중")
    _precheck(src, ext)
    diet_image.leave_small_document(size0)
    tmp = str(paths.temp_path(ext, "diet"))
    try:
        try:
            z = zipfile.ZipFile(src)
        except zipfile.BadZipFile:
            raise UserError("오피스 문서가 아니거나 손상된 파일이에요")
        with z:
            names = set(z.namelist())
            if "[Content_Types].xml" not in names:
                raise UserError("오피스 문서가 아니거나 손상된 파일이에요")
            if any(n.startswith("_xmlsignatures/") for n in names):
                raise UserError("전자 서명이 들어 있는 문서라 줄이지 않았어요")
            plan = _scan(z)
            if not plan.media:
                raise AlreadySmall("줄일 그림이 없는 문서예요" + _left_text(plan, " (", ")"))
            other = sum(i.compress_size + 30 + 46 + 2 * len(i.filename.encode("utf-8"))
                        for i in z.infolist() if i.filename not in plan.media) + 22
            originals = {name: z.read(name) for name in plan.media}
            under = size0 <= target
            ladder = LADDER[:1] if under else LADDER
            best: tuple[int, dict, int] | None = None
            for i, (dpi, quality) in enumerate(ladder):
                new_media: dict[str, tuple[bytes, str]] = {}
                total = other
                for j, (name, entry) in enumerate(plan.media.items()):
                    report(8 + 80 * (i * len(plan.media) + j) // (len(ladder) * len(plan.media)),
                           f"그림 줄이는 중 ({j + 1}/{len(plan.media)})")
                    res = diet_image.recompress_embedded(
                        originals[name], _need_px(entry, plan.page, dpi), quality,
                        allow_jpeg=True, lossless_only=entry["lossless"],
                        keep_pixels=entry.get("keep_pixels", False))
                    if res:
                        new_media[name] = (res[0], res[1])
                        total += len(res[0]) + 76 + 2 * len(name)
                    else:
                        total += z.getinfo(name).compress_size + 76 + 2 * len(name)
                print(f"[ooxml] {dpi} dpi q{quality}: about {total} bytes, "
                      f"{len(new_media)}/{len(plan.media)} pictures smaller", file=sys.stderr)
                if best is None or total < best[0]:
                    best = (total, new_media, dpi)
                if total <= (size0 * (1 - MIN_GAIN) if under else target):
                    break
            total, new_media, dpi = best
            if not new_media or total > size0 * (1 - MIN_GAIN):
                if under:
                    raise AlreadySmall(f"이미 작아서 그대로 뒀어요 ({paths.human_size(size0)})")
                raise UserError("그림을 줄여도 용량이 거의 그대로예요" + _left_text(plan, " (", " 때문일 수 있어요)"))
            report(90, "저장하는 중")
            _write(z, tmp, new_media, plan)
        _self_check(tmp)
        size = paths.file_size(tmp)
        if size >= size0:
            raise AlreadySmall(f"이미 작아서 그대로 뒀어요 ({paths.human_size(size0)})")
        dest = paths.publish(tmp, paths.output_path(src, "_압축", ext))
    finally:
        paths.remove_quiet(tmp)
    detail = (f"{paths.human_size(size0)} → {paths.human_size(size)} "
              f"(그림 {len(plan.media)}개 중 {len(new_media)}개 줄임)")
    detail += _left_text(plan, ", ", "는 그대로")
    if size > target:
        detail += f" (더는 못 줄였어요, 목표 {paths.human_size(target)})"
    print(f"[ooxml] {size0} -> {size} at {dpi} dpi", file=sys.stderr)
    return {"outputs": [str(dest)], "detail": detail}


def _left_text(plan: _Plan, before: str, after: str) -> str:
    if not plan.left:
        return ""
    return before + "·".join(f"{k} {n}개" for k, n in plan.left.items()) + after
