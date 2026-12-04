"""Constants shared by every module: size limits, file kinds, action table."""

from __future__ import annotations

import os
from pathlib import Path

# --- size rules (PROTOCOL.md "공통 규칙") ---------------------------------
LIMIT = 10_000_000   # bigger than this is "big"
TARGET = 9_500_000   # when shrinking, aim at or below this

# --- locations ------------------------------------------------------------
BACKEND_DIR = Path(__file__).resolve().parent.parent
SMALL_MODEL_DIR = BACKEND_DIR / "models"

APP_NAME = "몽당분필 뚝딱"
# Written into results whose name alone does not say they are ours (사진.pdf made from
# 사진.jpg, 문서.jpg made from 문서.pdf): PDF "creator", EXIF "Software". ASCII on purpose.
MADE_BY = "mdbf-ttukttak"


def local_app_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "mdbf-ttukttak"


def big_model_dir() -> Path:
    return local_app_dir() / "models"


def temp_dir() -> Path:
    """Scratch space on the local disk (never on the user's document drive).

    Must be below %TEMP%: 한글 automation refuses to read or write anywhere
    else under AppData (verified with 한글 2020).
    """
    import tempfile

    d = Path(tempfile.gettempdir()) / "mdbf-ttukttak"
    d.mkdir(parents=True, exist_ok=True)
    return d


def fallback_output_dir() -> Path:
    home = os.environ.get("USERPROFILE") or str(Path.home())
    return Path(home) / "Downloads" / APP_NAME


# --- small persistent settings (per PC) ------------------------------------
_settings_cache: dict | None = None


def load_settings() -> dict:
    global _settings_cache
    if _settings_cache is None:
        import json

        try:
            with open(local_app_dir() / "settings.json", encoding="utf-8") as f:
                _settings_cache = json.load(f)
        except (OSError, ValueError):
            _settings_cache = {}
    return _settings_cache


def save_settings(**changes) -> None:
    global _settings_cache
    import json

    settings = dict(load_settings())
    settings.update(changes)
    try:
        local_app_dir().mkdir(parents=True, exist_ok=True)
        with open(local_app_dir() / "settings.json", "w", encoding="utf-8") as f:
            json.dump(settings, f, ensure_ascii=False, indent=1)
    except OSError:
        pass
    _settings_cache = settings


# --- file kinds -----------------------------------------------------------
JPG_EXTS = {".jpg", ".jpeg", ".jfif", ".jpe"}
IMAGE_EXTS = JPG_EXTS | {
    ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".heic", ".heif", ".avif",
}
HWP_EXTS = {".hwp", ".hwpx"}
PDF_EXTS = {".pdf"}
PPT_EXTS = {".ppt", ".pptx", ".pps", ".ppsx"}
DOC_EXTS = {".doc", ".docx"}
XLS_EXTS = {".xls", ".xlsx", ".xlsm"}
OFFICE_EXTS = PPT_EXTS | DOC_EXTS | XLS_EXTS
# Office files that are a zip of parts (the ones `diet` can shrink without starting Office);
# the old binary formats are refused with a hint to save them in the new format first
OOXML_EXTS = {".pptx", ".ppsx", ".docx", ".xlsx", ".xlsm"}
OLD_OFFICE_EXTS = OFFICE_EXTS - OOXML_EXTS


def kind_of(path: str | os.PathLike) -> str | None:
    """'image' | 'hwp' | 'pdf' | 'office' | None, by extension only."""
    ext = os.path.splitext(str(path))[1].lower()
    if ext in IMAGE_EXTS:
        return "image"
    if ext in HWP_EXTS:
        return "hwp"
    if ext in PDF_EXTS:
        return "pdf"
    if ext in OFFICE_EXTS:
        return "office"
    return None


# --- actions --------------------------------------------------------------
# action -> (actor, label shown on buttons / results)
# The one place where labels live (PROTOCOL.md and the app's tables mirror it).
ACTIONS: dict[str, tuple[str, str]] = {
    "cutout": ("pili", "누끼 따기"),
    "face_blur": ("dangi", "얼굴 블러"),
    "upscale": ("buni", "해상도 키우기"),
    "to_jpg": ("mongi", "JPG로 바꾸기"),
    "images_to_pdf": ("mongi", "PDF로 모으기"),
    "hwp_to_pdf": ("mongi", "PDF로 바꾸기"),
    "office_to_pdf": ("mongi", "PDF로 바꾸기"),
    "pdf_compress": ("rope", "용량 줄이기"),
    "hwp_slim": ("rope", "용량 줄이기"),
    "pdf_merge": ("mongi", "PDF로 모으기"),
    "pdf_to_images": ("mongi", "이미지로 바꾸기"),
    "diet": ("rope", "용량 줄이기"),
    "coloring": ("pencil", "컬러링 도안"),
    "mural": ("grad", "협동화"),
}

# actions that turn many files into one result (file: null in events)
MERGE_ACTIONS = {"pdf_merge", "images_to_pdf"}

# What the teacher can pick for a photo, in the order the spirits are shown
# (필이, 분이, 당이, 몽이, then the sprites 필이 with the rope, 몽이 with the pencil, 몽이 in the
# gown). Also the only values `plan` accepts as "intent".
PHOTO_ACTIONS = ("cutout", "upscale", "face_blur", "images_to_pdf", "diet", "coloring", "mural")
INTENTS = PHOTO_ACTIONS
# The "다른 걸로" offers after a photo job stay the four of 0.2
PHOTO_ALTS = ("cutout", "upscale", "face_blur", "images_to_pdf")
# "PDF로 모으기" reads wrong for a single picture
ONE_IMAGE_PDF_LABEL = "PDF로 만들기"


def action_ref(action: str) -> dict:
    """{"action", "label", "actor"} as used in alternatives / choices."""
    actor, label = ACTIONS[action]
    return {"action": action, "label": label, "actor": actor}


def label_for(action: str, count: int) -> str:
    """The label of an action when it is offered for / applied to `count` files."""
    if action == "images_to_pdf" and count == 1:
        return ONE_IMAGE_PDF_LABEL
    return ACTIONS[action][1]


def diet_action(path: str | os.PathLike) -> str | None:
    """The action that makes this file smaller ("용량 줄이기"), or None when there is none.

    Old binary Office files map to `diet` as well: it refuses them with the hint to save
    them as .pptx / .docx / .xlsx first.
    """
    return {"image": "diet", "office": "diet", "pdf": "pdf_compress",
            "hwp": "hwp_slim"}.get(kind_of(path))


class UserError(Exception):
    """An expected failure. The message is short Korean text shown to the teacher."""


class AlreadySmall(UserError):
    """Nothing worth doing: the file is small already. Not a failure - `run` reports it as
    a result without outputs (`unchanged: true`), the app shows it as a note."""
