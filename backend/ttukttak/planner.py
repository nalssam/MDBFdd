"""`plan`: look at dropped files and decide what to do (PROTOCOL.md "plan 규칙").

Photos are no longer started on a guess: one photo becomes a question
("ask") the teacher answers by picking a character, several photos / PDFs
become one PDF right away. Classification (face / small graphic / other)
only supplies the `recommended` hint of that question.
Files let go on a character come with an `intent`: one of the photo jobs, or
"diet" (용량 줄이기) which takes documents as well.
"""

from __future__ import annotations

import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

from . import classify, config, imageio, paths, upscale
from .config import UserError, action_ref

# plan is answered while a run may be busy on all cores: a few threads are enough
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="plan")

PDF_CHOICES = ("pdf_to_images", "pdf_compress")
# what classification found -> the choice we point at ("recommended")
_RECOMMEND = {"face": "face_blur", "graphic": "upscale", "other": "cutout"}
# said next to 분이 when the pictures do not look like logos / drawings
UPSCALE_PHOTO_NOTE = "로고·그림에 좋아요. 사진은 그림처럼 바뀌어요"

# Results are written next to their source, so a folder that is dropped a second time holds
# what we made the first time. Those files are left out (and said so), or the same photos
# would be gathered twice and last time's PDFs merged. Only when a FOLDER is opened up, and
# only for a result whose source lies in the same folder: files picked by hand are never
# second-guessed, and a folder of nothing but results is taken as it is.
#   (suffix as a regular expression, extensions we write with it, kinds of file it is made from)
_GRID = r"협동화_\d+x\d+"                         # 사진_협동화_4x3.pdf, 사진_협동화_4x3_지도.png
_MADE = (
    ("모음", (".pdf",), ("image", "pdf")),
    ("묶음", (".pdf",), ("image",)),              # 묶음 / 합침: the names used up to 0.1
    ("합침", (".pdf",), ("image", "pdf")),
    ("압축", (".pdf",), ("pdf",)),
    ("압축", (".hwp", ".hwpx"), ("hwp",)),
    ("압축", tuple(sorted(config.JPG_EXTS)) + (".png",), ("image",)),
    ("압축", tuple(sorted(config.OOXML_EXTS)), ("office",)),
    ("누끼", (".png",), ("image",)),
    ("블러", (".jpg", ".png"), ("image",)),
    ("4배", (".png",), ("image",)),
    ("도안", (".png",), ("image",)),
    (_GRID, (".pdf",), ("image",)),
    (_GRID + "_지도", (".png",), ("image",)),
)
_MADE_SUFFIX = re.compile(r"_(모음|묶음|합침|압축|누끼|블러|4배|도안|" + _GRID + r"(?:_지도)?)$")
_COPY = re.compile(r" \(\d+\)$")
MADE_REASON = "전에 만든 결과라서 뺐어요"
BLURRED_REASON = "블러한 사진이 있어서 원본은 뺐어요"
MANY_REASON = "파일이 너무 많아서 앞의 2000개만 했어요"
NO_DIET_REASON = "이 파일은 용량을 줄일 수 없어요"
PHOTO_ONLY_REASON = "사진만 할 수 있어요"


def _is_jpg(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in config.JPG_EXTS


def _mtime(path: str) -> float | None:
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


def _earlier_results(inside: list[str], prefer_blurred: bool = True, diet: bool = False) -> dict[str, str]:
    """{file: reason} for the files of an opened-up folder that are left out.

    A file we made from another file of the same folder is an earlier result:
      * by its name, where the name says so (건물_모음.pdf next to 건물.jpg, the _MADE table;
        통신문.pdf next to 통신문.hwp);
      * by our mark, where the result carries the plain name of its source: 사진.pdf next
        to 사진.jpg (PDF creator), 문서.jpg next to 문서.pdf or 사진.jpg next to 사진.heic
        (EXIF Software). Without the mark such a pair is two files of the teacher's own.
    One exception, for safety: where a photo and its blurred copy lie together and the
    files are about to be gathered or asked about (prefer_blurred), the BLURRED one is
    used and what it was made from is left out - a folder that was blurred and is then
    made into a PDF must not hand out the faces again.
    `diet` (용량 줄이기 was picked): a PDF that carries the plain name of its source is NOT
    left out - 통신문.pdf next to 통신문.hwp is the very file that is too big, and diet
    writes 통신문_압축.pdf, never 통신문.pdf.
    """
    by_stem: dict[tuple[str, str], list[str]] = {}
    for f in inside:
        folder, name = os.path.split(f)
        by_stem.setdefault((os.path.normcase(folder), os.path.splitext(name)[0].lower()), []).append(f)

    def siblings(folder: str, stems, me: str, kinds=None) -> list[str]:
        return [o for stem in stems for o in by_stem.get((os.path.normcase(folder), stem), ())
                if o != me and (kinds is None or config.kind_of(o) in kinds)]

    out: dict[str, str] = {}
    made_from: dict[str, list[str]] = {}        # same-name result -> what it was made from
    blurred: dict[str, list[str]] = {}          # picture -> its blurred copies
    for f in inside:
        folder, name = os.path.split(f)
        stem, ext = os.path.splitext(name.lower())
        base = _COPY.sub("", stem)              # "건물_모음 (2)" -> "건물_모음"
        m = _MADE_SUFFIX.search(base)
        sources = []
        if m:
            for suffix, exts, kinds in _MADE:   # 건물_모음.pdf next to 건물.jpg
                if ext in exts and re.fullmatch(suffix, m.group(1)):
                    sources = siblings(folder, {base[:m.start()]}, f, kinds)
                    if kinds == ("office",) or (kinds == ("hwp",) and ext == ".hwp"):
                        # diet keeps the extension of an Office file, and an .hwp result only
                        # comes from an .hwp (an .hwpx result can come from a zip-format file
                        # that is named .hwp: the diet_hwpx fallback)
                        sources = [o for o in sources if os.path.splitext(o)[1].lower() == ext]
                    break
        if sources:
            if m.group(1) == "블러" and prefer_blurred:
                for o in sources:
                    blurred.setdefault(o, []).append(f)
            else:
                out[f] = MADE_REASON
            continue
        same = {stem, base}
        if ext == ".pdf" and not diet:
            # 통신문.pdf next to 통신문.hwp; 사진.pdf that we made of 사진.jpg ("PDF로 만들기")
            pictures = siblings(folder, same, f, ("image",))
            if siblings(folder, same, f, ("hwp", "office")):
                out[f] = MADE_REASON
            elif pictures and _our_pdf(f):
                out[f] = MADE_REASON
                made_from[f] = pictures
        elif ext in config.JPG_EXTS:
            # 문서.jpg that we made of the one-page 문서.pdf, 사진.jpg of 사진.heic ("JPG로 바꾸기")
            froms = siblings(folder, same, f, ("pdf",)) + \
                [o for o in siblings(folder, same, f, ("image",)) if not _is_jpg(o)]
            if froms and imageio.made_by_us(f):
                out[f] = MADE_REASON
                made_from[f] = froms
            else:
                # 문서_01.jpg in "문서_이미지" next to 문서.pdf (PDF -> 이미지)
                parent, sub = os.path.split(folder)
                sub = _COPY.sub("", sub.lower())
                of = sub[:-len("_이미지")] if sub.endswith("_이미지") else None
                if of and re.fullmatch(re.escape(of) + r"_\d{2,}", stem) and siblings(parent, {of}, f, ("pdf",)):
                    out[f] = MADE_REASON
    # Blurred copies: first decide which copies stand in (and for what), then mark the rest.
    kept: set[str] = set()
    for picture, copies in blurred.items():
        # a picture that is a same-name result itself (사진.jpg of 사진.heic, 문서.jpg of 문서.pdf):
        # its blurred copy stands in for what that was made from
        stands_for = [picture] if picture not in out else made_from.get(picture, [])
        hide = [o for o in stands_for if out.get(o) in (None, BLURRED_REASON)]
        if hide:
            kept.add(max(copies, key=lambda c: _mtime(c) or 0.0))
            for o in hide:
                out[o] = BLURRED_REASON
    for copies in blurred.values():
        for c in copies:
            if c not in kept:
                out.setdefault(c, MADE_REASON)
    return out


def _our_pdf(path: str) -> bool:
    """Does this PDF carry our creator mark? (any trouble = no)"""
    try:
        import pymupdf

        pymupdf.TOOLS.mupdf_display_errors(False)
        with pymupdf.open(path) as doc:
            return (doc.metadata or {}).get("creator") == config.MADE_BY
    except Exception:
        return False


def _expand(given: list[str], prefer_blurred: bool = True, diet: bool = False) -> tuple[list[str], list[dict]]:
    """Dropped paths -> files (folders opened up); unusable entries go to skipped."""
    files: list[str] = []
    skipped: list[dict] = []
    seen: set[str] = set()
    left_out: list[dict] = []
    for p in given:
        if not isinstance(p, str) or not p:
            continue
        if os.path.isdir(p):
            inside = paths.expand_folder(p, paths.MAX_FOLDER_FILES + 1)
            if not inside:
                skipped.append({"file": p, "reason": "폴더가 비어 있어요", "folder": True})
            elif len(inside) > paths.MAX_FOLDER_FILES:        # one more than we take: it was cut
                inside = inside[:paths.MAX_FOLDER_FILES]
                skipped.append({"file": p, "reason": MANY_REASON, "folder": True})
            out = _earlier_results(inside, prefer_blurred, diet)
            left_out += [{"file": f, "reason": out[f]} for f in inside if f in out]
            candidates = [f for f in inside if f not in out]
        elif os.path.isfile(p):
            candidates = [p]
        else:
            skipped.append({"file": p, "reason": "파일을 찾을 수 없어요"})
            continue
        for f in candidates:
            key = os.path.normcase(os.path.abspath(f))
            if key not in seen:
                seen.add(key)
                files.append(f)
    # a file that was (also) picked by hand is used, so it is not reported as left out
    skipped += [k for k in left_out if os.path.normcase(os.path.abspath(k["file"])) not in seen]
    return files, skipped


def _probe(path: str):
    """Header-only look at a picture: (width, height) as it is seen (EXIF rotation
    applied), or a UserError.

    Every dropped image goes through this, so a file that is no picture at
    all is skipped even when nothing gets classified (intent given, merge,
    hint off). Well under a millisecond per file.
    """
    from PIL import Image

    imageio._ensure_heif(path)
    try:
        with Image.open(path) as im:
            w, h = im.size
            try:
                # PNG: getexif() decodes the whole picture unless the eXIf chunk was already read.
                # TIFF: Pillow reports the upright size by itself.
                exif = im.getexif() if (im.format != "PNG" or "exif" in im.info) else {}
                turned = im.format != "TIFF" and exif.get(0x0112) in (5, 6, 7, 8)
            except Exception:
                turned = False
            return (h, w) if turned else (w, h)
    except FileNotFoundError:
        return UserError("파일을 찾을 수 없어요")
    except PermissionError:
        return UserError("파일을 열 수 없어요. 다른 프로그램에서 쓰는 중일 수 있어요")
    except Exception:
        return UserError("이미지를 열 수 없어요")


def _classify(path: str):
    try:
        return classify.classify_cached(path)
    except UserError as e:
        return e
    except Exception as e:   # a broken picture must not break the whole plan
        print(f"[plan] classify failed for a {os.path.splitext(path)[1].lower()!r} file: "
              f"{type(e).__name__}", file=sys.stderr)
        return UserError("이미지를 열 수 없어요")


def _recommend(kinds: list[str]) -> str | None:
    """The choice most of the pictures call for; on a tie face > other > graphic."""
    if not kinds:
        return None
    return _RECOMMEND[max(("face", "other", "graphic"), key=kinds.count)]


def _photo_refs(names, sizes: list[tuple[int, int]]) -> list[dict]:
    """Choice objects for photo actions, fitted to these pictures.

    Only header sizes are used: upscale refuses large pictures, so it gets a
    `note` (and `disabled` when it could not take a single one of them).
    """
    n = len(sizes)
    too_big = sum(max(s) > upscale.MAX_INPUT_SIDE for s in sizes)
    refs = []
    for name in names:
        ref = action_ref(name)
        ref["label"] = config.label_for(name, n)
        if name == "upscale" and too_big:
            if too_big == n:
                ref["note"] = "이미 큰 사진이라 못 키워요"
                ref["disabled"] = True
            else:
                ref["note"] = f"큰 사진 {too_big}장은 못 키워요"
        refs.append(ref)
    return refs


def _document_problem(path: str, kind: str, diet: bool = False) -> str | None:
    """Reason why a document cannot be processed (password, damaged ...), or None.

    Only quick header checks - no 한글 / Office is started for this.
    `diet`: the file is about to be made smaller, not turned into a PDF.
    """
    try:
        if kind == "pdf":
            from . import pdf

            pdf.check(path)
        elif kind == "hwp":
            from . import hwp

            hwp._precheck(path)
        elif kind == "office" and diet:
            from . import diet_ooxml       # old binary formats are refused here, with a hint

            diet_ooxml._precheck(path, os.path.splitext(path)[1].lower())
        elif kind == "office":
            from . import office

            office._precheck(path, os.path.splitext(path)[1].lower())
    except UserError as e:
        return str(e)
    except Exception as e:
        print(f"[plan] check failed for a {os.path.splitext(path)[1].lower()!r} file: "
              f"{type(e).__name__}", file=sys.stderr)
    return None


def plan(given: list[str], intent: str | None = None, hint: bool = True,
         merge_many: bool = True) -> dict:
    """Groups of work for the dropped paths. Rules R1-R6 as in PROTOCOL.md.

    intent      what the teacher already picked (files were let go on a character):
                one of config.INTENTS; anything else is ignored
    hint        False: do not classify, the question comes without `recommended`
    merge_many  2+ photos / PDFs become one PDF at once (the app's setting)
    """
    if intent not in config.INTENTS:
        intent = None
    # a blurred copy stands in for its photo unless the teacher picked a photo job herself
    files, skipped = _expand(given, prefer_blurred=intent in (None, "images_to_pdf"), diet=intent == "diet")

    kind = {f: config.kind_of(f) for f in files}
    pictures = [f for f in files if kind[f] == "image"]
    size = dict(zip(pictures, _pool.map(_probe, pictures)))

    # why a file cannot be used; reported in drop order at the end
    problem: dict[str, str] = {}
    for f in files:
        if kind[f] is None:
            problem[f] = NO_DIET_REASON if intent == "diet" else "아직 못 하는 파일이에요"
        elif kind[f] == "image":
            if isinstance(size[f], Exception):
                problem[f] = str(size[f])
        elif intent in ("coloring", "mural"):
            problem[f] = PHOTO_ONLY_REASON
        else:
            why = _document_problem(f, kind[f], diet=intent == "diet")
            if why:
                problem[f] = why

    def usable(*kinds: str) -> list[str]:
        return [f for f in files if kind[f] in kinds and f not in problem]

    def refs(names, fs: list[str] = ()) -> list[dict]:
        return _photo_refs(names, [size[f] for f in fs]) if fs else [action_ref(n) for n in names]

    groups: list[dict] = []

    def group(action: str, fs: list[str], alternatives: list[dict], **more) -> None:
        groups.append({**action_ref(action), "label": config.label_for(action, len(fs)),
                       "files": fs, "alternatives": alternatives, **more})

    def done() -> dict:
        # work that starts by itself first (in drop order), questions last
        at = {f: i for i, f in enumerate(files)}
        groups.sort(key=lambda g: (g["action"] == "ask", at[g["files"][0]]))
        return {"ok": True, "groups": [_ordered(g) for g in groups],
                "skipped": skipped + [{"file": f, "reason": problem[f]} for f in files if f in problem]}

    def grids(fs: list[str]) -> list[dict]:
        """The nine mural grids, judged by the shape of the first photo."""
        from . import mural

        return mural.plan_grids(*size[fs[0]])

    imgs, pdfs = usable("image"), usable("pdf")
    others = [a for a in config.PHOTO_ALTS if a != intent]

    if intent == "diet":
        # R7, 용량 줄이기: every file goes to the action that makes its kind smaller
        small = usable("image", "office")
        if small:
            group("diet", small, refs(config.PHOTO_ALTS, small) if small == imgs else [])
        if pdfs:
            group("pdf_compress", pdfs, refs(("pdf_to_images",)))
        if usable("hwp"):
            group("hwp_slim", usable("hwp"), refs(("hwp_to_pdf",)))
        return done()
    if intent in ("coloring", "mural"):
        # R8: photos only; a mural still needs its grid (the app asks, then runs)
        if imgs:
            more = {"needs": "grid", "grids": grids(imgs)} if intent == "mural" else {}
            group(intent, imgs, refs(others, imgs), **more)
        return done()

    if intent == "images_to_pdf" and imgs and pdfs:
        # R1, 몽이 picked for photos and PDFs together: everything into one PDF
        group("pdf_merge", usable("image", "pdf"), [])
        imgs, pdfs = [], []
    elif intent and imgs:
        # R1: the teacher already chose, nothing to look at
        group(intent, imgs, refs(others, imgs))
        imgs = []
    elif not intent and merge_many and len(imgs) + len(pdfs) >= 2:
        # R2: several photos / PDFs -> one PDF right away, no question
        if not pdfs:
            group("images_to_pdf", imgs, refs(("cutout", "upscale", "face_blur"), imgs))
        elif not imgs:
            group("pdf_merge", pdfs, refs(PDF_CHOICES))
        else:
            group("pdf_merge", usable("image", "pdf"), [])
        imgs, pdfs = [], []

    if imgs:
        # R3: the teacher picks a character; we only say which one we would take
        recommended = None
        if hint:
            looked = dict(zip(imgs, _pool.map(_classify, imgs)))
            for f in imgs:
                if isinstance(looked[f], Exception):    # the header was fine, the picture is not
                    problem[f] = str(looked[f])
            imgs = [f for f in imgs if f not in problem]
            recommended = _recommend([looked[f].kind for f in imgs])
        if imgs:
            choices = refs(config.PHOTO_ACTIONS, imgs)
            if recommended != "upscale":
                # 분이's model redraws lines: fine for logos, a real photo comes out like a drawing
                for c in choices:
                    if c["action"] == "upscale" and "note" not in c:
                        c["note"] = UPSCALE_PHOTO_NOTE
            groups.append({"action": "ask", "kind": "image", "actor": "mongi", "files": imgs,
                           "question": f"사진 {len(imgs)}장으로 뭘 해드릴까요?",
                           "choices": choices,
                           "recommended": recommended,
                           # which of them 분이 cannot enlarge (the app keeps the question
                           # right when photos join or leave it)
                           "too_big": [f for f in imgs if max(size[f]) > upscale.MAX_INPUT_SIDE],
                           # for the "mural" choice: the grid is asked without a second plan
                           "grids": grids(imgs)})

    if len(pdfs) >= 2 and merge_many:
        # R4: several PDFs belong together, whatever their sizes
        # (a merged file that ends up big is shrunk by pdf_merge itself)
        group("pdf_merge", pdfs, refs(PDF_CHOICES))
    elif len(pdfs) >= 2:
        # R4, "gather at once" switched off: ask, and gathering is the first thing offered
        groups.append({"action": "ask", "kind": "pdf", "actor": "mongi", "files": pdfs,
                       "question": f"PDF {len(pdfs)}개로 뭘 해드릴까요?",
                       "choices": refs(("pdf_merge",) + PDF_CHOICES)})
    elif pdfs:
        if paths.file_size(pdfs[0]) > config.LIMIT:
            group("pdf_compress", pdfs, refs(("pdf_to_images",)))
        else:
            groups.append({"action": "ask", "kind": "pdf", "actor": "mongi", "files": pdfs,
                           "question": "PDF로 뭘 해드릴까요?", "choices": refs(PDF_CHOICES)})

    hwps = usable("hwp")
    if hwps:
        # R5: every 한글 file becomes its own PDF in one run; a big one can
        # additionally be slimmed on request
        big = any(paths.file_size(f) > config.LIMIT for f in hwps)
        group("hwp_to_pdf", hwps, refs(("hwp_slim",) if big else ()))

    office = usable("office")
    if office:
        group("office_to_pdf", office, [])                  # R6

    return done()


def _ordered(g: dict) -> dict:
    """Key order inside a group as in PROTOCOL.md."""
    keys = ("action", "kind", "actor", "label", "files", "question", "choices",
            "recommended", "too_big", "needs", "grids", "alternatives")
    return {k: g[k] for k in keys if k in g}


def alternatives_after(action: str, files: list[str], this_file: str | None) -> list[dict]:
    """`alternatives` of a result event: what else could be done with the same source(s).

    Static: nothing is opened or classified. The app runs a picked alternative
    on the `sources` of that result, so only actions that fit all of them are
    offered - none for a merge of photos and PDFs together.
    """
    merged = this_file is None
    sources = list(files) if merged else [this_file]
    kinds = {config.kind_of(f) for f in sources}
    if len(kinds) != 1:
        return []
    kind = kinds.pop()
    if kind == "image":
        if merged:
            names = [a for a in config.PHOTO_ALTS if a != "images_to_pdf"]
            if not any(_is_jpg(f) for f in sources):     # e.g. iPhone HEIC: a JPG is the usual wish
                names.append("to_jpg")
        else:
            names = list(config.PHOTO_ALTS)
            if not _is_jpg(this_file):
                names.append("to_jpg")
    elif kind == "pdf":
        names = list(PDF_CHOICES)
    elif kind == "hwp" and not merged:
        names = ["hwp_to_pdf"]
        if paths.file_size(this_file) > config.LIMIT:
            names.append("hwp_slim")
    else:
        names = []
    out = []
    for name in names:
        if name != action:
            out.append({**action_ref(name), "label": config.label_for(name, len(sources))})
    return out
