"""Manual test CLI around the same functions the worker uses.

    python -X utf8 backend\\cli.py plan [--intent <action>] [--no-hint] [--no-merge-many] <file-or-folder> ...
    python -X utf8 backend\\cli.py run <action> <file> ... [--opt key=value ...]
    python -X utf8 backend\\cli.py actions

plan options (the request fields of the same name, see PROTOCOL.md):
    --intent X        what was already picked: cutout | upscale | face_blur | images_to_pdf |
                      diet | coloring | mural
    --no-hint         do not classify photos (no "recommended")
    --no-merge-many   do not merge 2+ photos / PDFs right away

Events are printed as JSON lines, exactly as the worker would send them
(without "id"). Logs go to stderr.
"""

from __future__ import annotations

import json
import os
import sys

sys.pycache_prefix = os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "mdbf-ttukttak", "pycache")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _print(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _parse_value(text: str):
    try:
        return json.loads(text)
    except ValueError:
        return text


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]

    if cmd == "actions":
        from ttukttak import config

        for name, (actor, label) in config.ACTIONS.items():
            print(f"{name:14s} {actor:6s} {label}")
        return 0

    if cmd == "plan":
        intent, hint, merge_many, given = None, True, True, []
        it = iter(rest)
        for arg in it:
            if arg == "--intent":
                intent = next(it, None)
            elif arg == "--no-hint":
                hint = False
            elif arg == "--no-merge-many":
                merge_many = False
            else:
                given.append(os.path.abspath(arg))
        from ttukttak import planner

        _print(planner.plan(given, intent=intent, hint=hint, merge_many=merge_many))
        return 0

    if cmd == "run":
        if not rest:
            print("usage: cli.py run <action> <file> ... [--opt key=value]", file=sys.stderr)
            return 2
        action, files, options = rest[0], [], {}
        it = iter(rest[1:])
        for arg in it:
            if arg == "--opt":
                key, _, value = next(it, "").partition("=")
                options[key] = _parse_value(value)
            else:
                files.append(os.path.abspath(arg))
        from ttukttak import actions

        try:
            summary = actions.run(action, files, options, _print)
        finally:
            actions.shutdown()
        _print(summary)
        sys.stdout.flush()
        # COM servers can keep the interpreter from exiting cleanly; we are done anyway.
        os._exit(0 if summary.get("ok") and not summary.get("errors") else 1)

    print(f"unknown command: {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
