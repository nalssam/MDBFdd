"""Installer helper: get a model ready once, printing a progress line every 10 %.

    python -X utf8 backend/tools/fetch_models.py [model ...]               (default: birefnet_lite)
    python -X utf8 backend/tools/fetch_models.py --from <folder> [model ...]

Without --from the model is downloaded. With --from (the "offline" package: <package>/offline/models)
the file is taken from that folder and nothing is ever downloaded; it is copied to where the
backend looks for it only when its size and sha256 are the ones registered in ttukttak/models.py.

Exit code 0 when every model is ready, 1 otherwise (the app then downloads on first use).
"""

from __future__ import annotations

import os
import shutil
import sys

sys.pycache_prefix = os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "mdbf-ttukttak", "pycache")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ttukttak import models  # noqa: E402
from ttukttak.config import UserError  # noqa: E402


def take_from(key: str, folder: str) -> bool:
    """Copy a model out of the offline package, checked. No network."""
    m = models.MODELS[key]
    src = os.path.join(folder, m.filename)
    if not os.path.isfile(src):
        print(f"     {key}: 오프라인 설치 파일에 {m.filename} 이(가) 없습니다", flush=True)
        return False
    if m.size and os.path.getsize(src) != m.size:
        print(f"     {key}: {m.filename} 의 크기가 맞지 않습니다", flush=True)
        return False
    dest = models.model_path(key)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    shutil.copyfile(src, part)
    if m.sha256 and models._sha256(part) != m.sha256:
        part.unlink()
        print(f"     {key}: {m.filename} 의 검증값이 맞지 않습니다", flush=True)
        return False
    os.replace(part, dest)
    print(f"     {key}: 옮겨 두었습니다 ({m.size / 1e6:.0f}MB)", flush=True)
    return True


def main() -> int:
    args = sys.argv[1:]
    source = None
    if "--from" in args:
        i = args.index("--from")
        if i + 1 >= len(args):
            print("--from needs a folder", flush=True)
            return 1
        source = args[i + 1]
        del args[i:i + 2]
    keys = args or ["birefnet_lite"]
    for key in keys:
        if key not in models.MODELS:
            print(f"{key}: unknown model", flush=True)
            return 1
        if models.is_ready(key):
            print(f"     {key}: 이미 있습니다", flush=True)
            continue
        if source is not None:
            if not take_from(key, source):
                return 1
            continue
        size_mb = models.MODELS[key].size / 1e6
        shown = [-10]

        def progress(pct: int) -> None:
            if pct >= shown[0] + 10 or pct == 100:
                shown[0] = pct
                print(f"     {pct:3d}%  / {size_mb:.0f}MB", flush=True)

        try:
            models.ensure_model(key, progress)
        except UserError as e:
            print(f"     {key}: {e}", flush=True)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
