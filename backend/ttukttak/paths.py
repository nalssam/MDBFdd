"""Output naming, folder expansion and other path helpers.

Rules (PROTOCOL.md): results go next to the source; if that folder cannot be
written, into Downloads\\몽당분필 뚝딱. Sources are never overwritten: an
existing name gets " (2)", " (3)" ... appended.
"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import uuid
from pathlib import Path

from . import config


# --- small helpers --------------------------------------------------------
def natural_key(path: str | os.PathLike):
    """Sort key so that '2.jpg' < '10.jpg' (by file name, case-insensitive)."""
    return _natural(os.path.basename(str(path)).lower())


def _natural(text: str) -> list:
    # The split puts the digit runs at the odd positions. Decide by position, not by
    # str.isdigit(): that is also true for "①" or "²", which int() cannot read.
    return [int(t) if i % 2 else t for i, t in enumerate(re.split(r"(\d+)", text))]


def natural_path_key(path: str | os.PathLike):
    """Like natural_key, but files of one folder stay together (folder first, then name)."""
    folder, name = os.path.split(os.path.abspath(str(path)))
    # folder by folder (not the folder path as one string): a parent always comes before
    # what is below it, and "1반 추가" does not slip in between "1반" and "1반\\세부"
    return ([_natural(part) for part in folder.lower().split(os.sep)], _natural(name.lower()))


def human_size(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}MB"
    if n >= 1_000:
        return f"{round(n / 1_000)}KB"
    return f"{n}B"


def file_size(path: str | os.PathLike) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


# --- output locations -----------------------------------------------------
def _is_writable_dir(folder: Path) -> bool:
    """Really try to create a file: os.access() lies on Windows / network drives."""
    probe = folder / f".ttukttak-{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(probe, "wb"):
            pass
        os.remove(probe)
        return True
    except OSError:
        return False


_writable_cache: dict[str, bool] = {}


def output_dir_for(source: str | os.PathLike) -> Path:
    """Folder of the source, or the Downloads fallback when it is read-only."""
    folder = Path(os.path.abspath(str(source))).parent
    key = str(folder).lower()
    ok = _writable_cache.get(key)
    if ok is None:
        ok = _writable_cache[key] = _is_writable_dir(folder)
    if ok:
        return folder
    fallback = config.fallback_output_dir()
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def _unique(folder: Path, stem: str, ext: str) -> Path:
    """'stem.ext', or 'stem (2).ext' ... - the first name that is free."""
    n = 1
    while True:
        name = f"{stem}{ext}" if n == 1 else f"{stem} ({n}){ext}"
        cand = folder / name
        if not cand.exists():
            return cand
        n += 1


def output_path(source: str | os.PathLike, suffix: str, ext: str) -> Path:
    """Free output path '{source stem}{suffix}{ext}' in the right folder.

    >>> output_path(r"C:\\a\\사진.jpg", "_누끼", ".png")  ->  C:\\a\\사진_누끼.png
    """
    stem = Path(str(source)).stem
    return _unique(output_dir_for(source), stem + suffix, ext)


def output_folder(source: str | os.PathLike, suffix: str) -> Path:
    """Create and return a fresh folder '{source stem}{suffix}' for multi-file results."""
    stem = Path(str(source)).stem
    folder = _unique(output_dir_for(source), stem + suffix, "")
    folder.mkdir(parents=True, exist_ok=False)
    return folder


def temp_path(ext: str, prefix: str = "t") -> Path:
    """ASCII-only temp file path on the local disk (the file is not created)."""
    return config.temp_dir() / f"{prefix}-{uuid.uuid4().hex[:12]}{ext}"


def publish(tmp: str | os.PathLike, final: str | os.PathLike) -> Path:
    """Move a finished temp file to its final place (works across drives)."""
    final = Path(final)
    shutil.move(str(tmp), str(final))
    return final


def write_bytes(final: str | os.PathLike, data: bytes) -> Path:
    """Write via a sibling temp name so a crash never leaves a half file."""
    final = Path(final)
    part = final.with_name(final.name + ".part")
    try:
        with open(part, "wb") as f:
            f.write(data)
        os.replace(part, final)
    except BaseException:
        remove_quiet(part)                  # no half file left next to the source (disk full ...)
        raise
    return final


def remove_quiet(*paths) -> None:
    for p in paths:
        if not p:
            continue
        try:
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            else:
                os.remove(p)
        except OSError:
            pass


def clean_temp_dir(max_age_s: float = 3600) -> None:
    """Drop leftovers of earlier (crashed or killed) runs. Called at worker start."""
    import time

    try:
        now = time.time()
        for entry in os.scandir(config.temp_dir()):
            try:
                if now - entry.stat().st_mtime > max_age_s:
                    remove_quiet(entry.path)
            except OSError:
                pass
    except OSError:
        pass


# --- folder expansion for plan -------------------------------------------
_FILE_ATTRIBUTE_HIDDEN = 0x2
_FILE_ATTRIBUTE_SYSTEM = 0x4
_SKIP_NAMES = {"thumbs.db", "desktop.ini", ".ds_store"}
_SKIP_EXTS = {".tmp", ".temp", ".part", ".crdownload", ".partial", ".lnk", ".bak", ".asv"}


def is_hidden_or_temp(path: str | os.PathLike) -> bool:
    name = os.path.basename(str(path))
    low = name.lower()
    if low in _SKIP_NAMES or low.startswith((".", "~$", "~")):
        return True
    if os.path.splitext(low)[1] in _SKIP_EXTS:
        return True
    try:
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
    except (AttributeError, OSError):
        return False
    if attrs == -1 or attrs == 0xFFFFFFFF:
        return False
    return bool(attrs & (_FILE_ATTRIBUTE_HIDDEN | _FILE_ATTRIBUTE_SYSTEM))


MAX_FOLDER_FILES = 2000


def expand_folder(folder: str, max_files: int = MAX_FOLDER_FILES, max_depth: int = 6) -> list[str]:
    """All visible files below a folder, natural-sorted, sub-folders included."""
    found: list[str] = []

    def walk(d: str, depth: int) -> None:
        try:
            entries = sorted(os.scandir(d), key=lambda e: natural_key(e.name))
        except OSError:
            return
        subdirs = []
        for e in entries:
            if len(found) >= max_files:
                return
            if is_hidden_or_temp(e.path):
                continue
            try:
                if e.is_dir():
                    subdirs.append(e.path)
                elif e.is_file():
                    found.append(e.path)
            except OSError:
                continue
        if depth < max_depth:
            for s in subdirs:
                walk(s, depth + 1)

    walk(folder, 0)
    return found
