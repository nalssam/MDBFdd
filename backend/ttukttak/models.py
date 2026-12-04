"""Model files: where they live, how to download them, cached ONNX sessions.

Small models ship inside backend/models. Big ones are downloaded on first use
into %LOCALAPPDATA%\\mdbf-ttukttak\\models with a .part temp file, HTTP range
resume and checksum verification.
"""

from __future__ import annotations

import hashlib
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import config
from .config import UserError


@dataclass(frozen=True)
class ModelFile:
    filename: str
    bundled: bool            # True: backend/models, False: downloaded to LOCALAPPDATA
    url: str
    size: int
    sha256: str


MODELS: dict[str, ModelFile] = {
    # Background removal. BiRefNet general, swin-tiny backbone (MIT), ONNX hosted by rembg.
    "birefnet_lite": ModelFile(
        filename="birefnet-general-lite.onnx",
        bundled=False,
        url="https://github.com/danielgatis/rembg/releases/download/v0.0.0/"
            "BiRefNet-general-bb_swin_v1_tiny-epoch_232.onnx",
        size=224005088,
        sha256="5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333",
    ),
    # Faster / lighter alternative (IS-Net general use, Apache-2.0), ONNX hosted by rembg.
    "isnet": ModelFile(
        filename="isnet-general-use.onnx",
        bundled=False,
        url="https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx",
        size=178648008,
        sha256="60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a",
    ),
    # Face detection, YuNet (MIT) from opencv_zoo.
    "yunet": ModelFile(
        filename="face_detection_yunet_2023mar.onnx",
        bundled=True,
        url="https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
            "face_detection_yunet_2023mar.onnx",
        size=232589,
        sha256="8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    ),
    # 4x upscaler, exported by tools/export_realesrgan_onnx.py from the official .pth (BSD-3).
    "realesrgan_anime": ModelFile(
        filename="realesrgan_x4plus_anime_6b.onnx",
        bundled=True,
        url="",   # no official ONNX; see tools/export_realesrgan_onnx.py
        size=17939945,
        sha256="1dd9037b4ee75a1d9aa62f323198fee1180bcdb58b8ba246c822573cabf6fa9a",
    ),
    # Line drawings for colouring pages: informative-drawings "contour style" generator
    # (MIT, Caroline Chan), our own ONNX export of contour_style/netG_A_latest.pth.
    "informative_contour": ModelFile(
        filename="informative_contour.onnx",
        bundled=True,
        url="",   # no official ONNX: ships in backend/models with its licence text
        size=17217739,
        sha256="9cceb2ac55c0cd04d951418e02eb6189bb531e0a2ba2a036cb3702591c761410",
    ),
}

ProgressFn = Callable[[int], None]   # percent 0..100 of the download


def model_path(key: str) -> Path:
    m = MODELS[key]
    return (config.SMALL_MODEL_DIR if m.bundled else config.big_model_dir()) / m.filename


def is_ready(key: str) -> bool:
    m = MODELS[key]
    p = model_path(key)
    if not p.is_file():
        return False
    # Downloaded files must be complete; a model exported locally (no URL) may
    # legitimately differ by a few bytes from the size recorded above.
    return not m.url or m.size == 0 or p.stat().st_size == m.size


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


_download_lock = threading.Lock()


def ensure_model(key: str, progress: ProgressFn | None = None) -> Path:
    """Return the local path of a model, downloading it first if needed."""
    if is_ready(key):
        return model_path(key)
    m = MODELS[key]
    if not m.url:
        raise UserError("필요한 모델 파일이 없어요. 프로그램을 다시 설치해 주세요")
    with _download_lock:
        if is_ready(key):
            return model_path(key)
        _download(m, model_path(key), progress)
    return model_path(key)


def _download(m: ModelFile, dest: Path, progress: ProgressFn | None) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    last_error: Exception | None = None

    for attempt in range(4):
        have = part.stat().st_size if part.exists() else 0
        if m.size and have > m.size:          # garbage from another version
            part.unlink()
            have = 0
        if not (m.size and have == m.size):
            try:
                _fetch(m, part, have, progress)
            except (urllib.error.URLError, OSError, TimeoutError) as e:
                last_error = e
                print(f"[models] download attempt {attempt + 1} failed: {e!r}", file=sys.stderr)
                time.sleep(1.5 * (attempt + 1))
                continue
        # complete: verify before it becomes visible under the real name
        if m.size and part.stat().st_size != m.size:
            last_error = OSError("size mismatch")
            part.unlink()
            continue
        if m.sha256 and _sha256(part) != m.sha256:
            last_error = OSError("checksum mismatch")
            print("[models] checksum mismatch, downloading again", file=sys.stderr)
            part.unlink()
            continue
        os.replace(part, dest)
        if progress:
            progress(100)
        return

    print(f"[models] giving up: {last_error!r}", file=sys.stderr)
    raise UserError("준비물을 내려받지 못했어요. 인터넷 연결을 확인해 주세요")


def _fetch(m: ModelFile, part: Path, have: int, progress: ProgressFn | None) -> None:
    headers = {"User-Agent": "mdbf-ttukttak"}
    if have:
        headers["Range"] = f"bytes={have}-"
    req = urllib.request.Request(m.url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        resumed = have and resp.status == 206
        if have and not resumed:              # server ignored the range: start over
            have = 0
        total = m.size or (have + int(resp.headers.get("Content-Length") or 0))
        last_pct = -1
        with open(part, "ab" if resumed else "wb") as f:
            while True:
                chunk = resp.read(1 << 18)
                if not chunk:
                    break
                f.write(chunk)
                have += len(chunk)
                if progress and total:
                    pct = min(99, have * 100 // total)
                    if pct != last_pct:
                        last_pct = pct
                        progress(pct)


# --- ONNX Runtime sessions --------------------------------------------------
_sessions: dict[str, object] = {}
_last_used: dict[str, float] = {}
_session_lock = threading.Lock()


def get_session(key: str, progress: ProgressFn | None = None):
    """Cached CPU InferenceSession for a model (created on first use)."""
    with _session_lock:
        sess = _sessions.get(key)
        if sess is None:
            path = ensure_model(key, progress)
            import onnxruntime as ort

            opts = ort.SessionOptions()
            opts.log_severity_level = 3
            # Hand memory back between runs: these models are used in bursts.
            opts.enable_cpu_mem_arena = False
            t0 = time.time()
            sess = ort.InferenceSession(str(path), sess_options=opts,
                                        providers=["CPUExecutionProvider"])
            print(f"[models] loaded {key} in {time.time() - t0:.1f}s", file=sys.stderr)
            _sessions[key] = sess
        _last_used[key] = time.time()
        return sess


def release_idle(max_idle_s: float = 300.0) -> None:
    """Free sessions that were not used for a while (the big one holds ~1 GB)."""
    now = time.time()
    with _session_lock:
        for key in [k for k, t in _last_used.items() if now - t > max_idle_s]:
            _sessions.pop(key, None)
            _last_used.pop(key, None)
            print(f"[models] released {key}", file=sys.stderr)
