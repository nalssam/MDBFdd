"""Installer helper: download a model once, printing a progress line every 10 %.

    python -X utf8 backend/tools/fetch_models.py [model ...]      (default: birefnet_lite)

Exit code 0 when every model is ready, 1 otherwise (the app then downloads on first use).
"""

from __future__ import annotations

import os
import sys

sys.pycache_prefix = os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "mdbf-ttukttak", "pycache")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ttukttak import models  # noqa: E402
from ttukttak.config import UserError  # noqa: E402


def main() -> int:
    keys = sys.argv[1:] or ["birefnet_lite"]
    for key in keys:
        if key not in models.MODELS:
            print(f"{key}: unknown model", flush=True)
            return 1
        if models.is_ready(key):
            print(f"     {key}: 이미 있습니다", flush=True)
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
