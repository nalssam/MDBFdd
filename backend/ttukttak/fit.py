"""The 10MB rule for PDFs nobody asked to compress.

A merge (pdf_merge, images_to_pdf) or a converted 한글 file (hwp_to_pdf) that
comes out "big" (over LIMIT) is brought down to the target with the same
rounds as pdf_compress, so the result can still be mailed. Shrinking is an
extra: when it fails the PDF is handed out as it is - the work that produced
it is never lost because of this step.
"""

from __future__ import annotations

import os
import sys

from . import config, paths


def squeeze_in_place(path: str, target: int, progress=None) -> dict:
    """pdf.compress_file() back onto the same (temp) file; returns its info dict.

    Raises what compress_file raises (UserError when nothing could be gained).
    """
    from . import pdf

    squeezed = str(paths.temp_path(".pdf", "fit"))
    try:
        info = pdf.compress_file(path, squeezed, target, progress)
        os.replace(squeezed, path)
        return info
    finally:
        paths.remove_quiet(squeezed)


def fit_file(path: str, options: dict, progress=None) -> str:
    """Shrink the finished PDF at `path` (a temp file of ours) when it is big.

    Nothing happens up to LIMIT, or when options.compress is false. Returns
    the size text for `detail`:
        "152KB"                                           left alone
        "33.8MB → 1.8MB (10MB 넘어서 줄였어요)"
        "33.8MB → 12.1MB (더는 못 줄였어요, 목표 9.5MB)"
        "33.8MB (10MB가 넘지만 더 줄일 수 없었어요)"       shrinking failed
    Never raises.
    """
    before = paths.file_size(path)
    try:
        target = int(options.get("target_bytes") or config.TARGET)
    except (TypeError, ValueError):
        target = config.TARGET
    if before <= max(config.LIMIT, target) or options.get("compress") is False:
        return paths.human_size(before)
    try:
        info = squeeze_in_place(path, target, progress)
    except Exception as e:
        print(f"[fit] big result left as it is: {e!r}", file=sys.stderr)
        return f"{paths.human_size(before)} (10MB가 넘지만 더 줄일 수 없었어요)"
    note = ("10MB 넘어서 줄였어요" if info["reached"]
            else f"더는 못 줄였어요, 목표 {paths.human_size(target)}")
    return f"{paths.human_size(before)} → {paths.human_size(info['size'])} ({note})"


def fit_merged(data: bytes, options: dict, report) -> tuple[bytes, str]:
    """Merged PDF bytes -> (bytes to publish, size text for `detail`); see fit_file()."""
    plain = paths.human_size(len(data))
    if len(data) <= config.LIMIT or options.get("compress") is False:
        return data, plain
    tmp = str(paths.temp_path(".pdf", "merge"))
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        text = fit_file(tmp, options,
                        lambda i, n: report(70 + 25 * i // n, "10MB가 넘어서 용량 줄이는 중"))
        with open(tmp, "rb") as f:
            return f.read(), text
    except Exception as e:    # e.g. no room for the scratch copy: publish what we have
        print(f"[fit] merged file left as it is: {e!r}", file=sys.stderr)
        return data, f"{plain} (10MB가 넘지만 더 줄일 수 없었어요)"
    finally:
        paths.remove_quiet(tmp)
