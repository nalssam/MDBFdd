"""Build the downloadable package:  dist/몽당분필뚝딱-<version>.zip

    python tools/make_release.py            (any Python 3.9+; no extra packages)
    python tools/make_release.py --check    (stage and verify only: versions, bundled models, must-have files; no zip)

Automatic updates (README, "자동 업데이트"): when app/update.json has a feed address, the build also
writes the feed next to the zip (tools/make_feed.js, run with Node.js):
    dist/latest.json  dist/latest.json.sig  dist/mdbf-ttukttak-<version>.zip     <- upload these three
    python tools/make_release.py --notes "새 기능 한 줄"   [--key E:\\release-key.pem] [--min-from 0.3.0] [--page https://...]  [--no-feed]
The private key is read from --key (or MDBF_RELEASE_KEY, or %USERPROFILE%\\.mdbf-ttukttak\\release-key.pem);
make_feed.js asks for its passphrase in the console.
--check fails when a feed address is set while the public key is still the placeholder.

Python libraries: the installer (and so every automatic update) installs exactly what
backend/requirements.lock pins, each file checked against its sha256 (uv --require-hashes). The lock
is made from backend/requirements.txt with
    python tools/make_release.py --lock     (needs the internet; uses uv from PATH or the installed app)
and remembers the sha256 of the requirements.txt it was made from: the build and --check stop when
the lock is missing, has an unpinned or hashless line, or requirements.txt changed since.

Offline package (for PCs whose network blocks downloads; README, "오프라인 설치 파일"):
    python tools/make_release.py --offline [--offline-cache <folder>] [--no-feed]
also writes  dist/몽당분필뚝딱-<version>-오프라인.zip  (+ .sha256, and the same file under the plain
ASCII name  mdbf-ttukttak-<version>-offline.zip  + .sha256) = the normal package plus a folder
    offline/  electron-v<..>-win32-x64.zip  uv-<..>-x86_64-pc-windows-msvc.zip
              wheels/*.whl   (for every library in requirements.lock the one file for Python 3.13 on
                              64-bit Windows, its sha256 one of those the lock lists)
              models/*.onnx  (the models the installer would download: ttukttak/models.py, bundled=False)
              models/*.LICENSE.txt  licenses/uv.LICENSE-*.txt   (licence texts of what is redistributed here)
(The Python zip is not repeated there: it is in bundled/ of every package, see below.)
Everything is downloaded once into the cache folder (default %TEMP%\\mdbf-ttukttak-build\\offline-cache;
or MDBF_OFFLINE_CACHE) from the addresses and with the sha256 that installer/install.ps1, the lock and
models.py pin; a file whose sha256 differs is refused. install.ps1 uses the offline folder instead of
the internet when it is there, and checks every file again. Needs the internet, not the release key.

The zip holds one folder:
    몽당분필뚝딱-<version>/
        설치.bat  install.ps1  제거.bat  uninstall.ps1  읽어보세요.txt  LICENSE*.  THIRD-PARTY-NOTICES.md
        program/                the app itself, as source (app, the character sheet, backend, tools, docs,
                                installer, setup.ps1)
        bundled/                python-<..>-embed-amd64.zip (11 MB, from python.org, sha256 as pinned in
                                install.ps1): the installer uses it instead of downloading, so a new install
                                and the automatic update do not depend on www.python.org. Downloaded once
                                into the cache folder (see above); so the build needs the internet the
                                first time, --check never does.

Text files of the installer are re-encoded on the way in, because Windows tools are picky:
    .ps1  UTF-8 with BOM + CRLF   (Windows PowerShell 5.1 reads BOM-less files as ANSI)
    .bat  UTF-8 without BOM + CRLF (the file switches the console to UTF-8 itself)
    .txt  UTF-8 with BOM + CRLF   (old Notepad)
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["version"]
NAME = f"몽당분필뚝딱-{VERSION}"
DIST = ROOT / "dist"
STAGE = DIST / "_stage" / NAME

# what goes into program/ (paths relative to the project root)
# (installer, setup.ps1 and the .bat travel along as source, so that the README holds and this
#  script can be run from program/ too; the ready-to-run installer is the re-encoded copy at the top)
# (assets/characters-source.webp: the drawing app/img/spr-*.png are cut from, by tools/prep_assets.py)
PROGRAM = ["app", "assets/characters-source.webp", "assets/characters-qr.webp", "backend", "tools", "docs", "installer", "setup.ps1", "뚝딱 실행.bat",
           "package.json", "README.md", "LICENSE.md", "LICENSE-AGPL-3.0.txt", "THIRD-PARTY-NOTICES.md"]
# what goes next to 설치.bat
TOP = ["LICENSE.md", "LICENSE-AGPL-3.0.txt", "THIRD-PARTY-NOTICES.md"]
SKIP_DIRS = {"__pycache__", ".git", "node_modules"}
SKIP_SUFFIXES = {".pyc", ".pyo", ".part"}
# screenshots of the 0.1 screens that no text refers to any more (they show the old bubble and old jobs),
# and the 3D-versus-drawing comparison of 0.3.0 (the 3D helpers are gone since 0.3.1)
SKIP_NAMES = {"real-flow.jpg", "real-outputs.jpg", "characters-3d-vs-2d.png"}


def wanted(path: Path) -> bool:
    return not (set(path.parts) & SKIP_DIRS) and path.suffix.lower() not in SKIP_SUFFIXES and path.name not in SKIP_NAMES


def copy_tree(src: Path, dst: Path) -> int:
    n = 0
    if src.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        return 1
    for f in sorted(src.rglob("*")):
        if f.is_file() and wanted(f.relative_to(src)):
            target = dst / f.relative_to(src)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, target)
            n += 1
    return n


def remove_tree(folder: Path) -> None:
    """rmtree that waits a little: on a synced drive a folder can stay "not empty" for a moment."""
    for attempt in range(8):
        try:
            shutil.rmtree(folder)
            return
        except FileNotFoundError:
            return
        except OSError:
            if attempt == 7:
                raise
            time.sleep(0.5)


def installer_text(src: Path, dst: Path) -> None:
    text = src.read_text(encoding="utf-8-sig")
    text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    encoding = "utf-8" if src.suffix.lower() == ".bat" else "utf-8-sig"
    dst.write_bytes(text.encode(encoding))


def option(name: str) -> str | None:
    args = sys.argv[1:]
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else None


def update_config() -> tuple[dict | None, str | None]:
    """app/update.json, checked: (config, problem)."""
    try:
        config = json.loads((ROOT / "app" / "update.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, f"app/update.json cannot be read: {e}"
    feed = str(config.get("feed") or "").strip()
    key = str(config.get("publicKey") or "").strip()
    placeholder = not key or key.upper().startswith("PLACEHOLDER")
    if feed and not feed.startswith("https://"):
        return None, f"app/update.json: the feed address must start with https:// (now {feed!r})"
    if feed and placeholder:
        return None, ("app/update.json has a feed address but the public key is still the placeholder: "
                      "the installed copies would never update. Run: node tools/release_key.js")
    return config, None


REQUIREMENTS = ROOT / "backend" / "requirements.txt"
LOCK = ROOT / "backend" / "requirements.lock"
LOCK_COMMAND = "python tools/make_release.py --lock"


def requirements_digest() -> str:
    """sha256 of requirements.txt, line endings ignored (a synced drive or git may change them)."""
    text = REQUIREMENTS.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def norm_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def lock_problem() -> str | None:
    """None when backend/requirements.lock pins everything with hashes and fits requirements.txt."""
    if not LOCK.is_file():
        return f"backend/requirements.lock is missing. Make it with: {LOCK_COMMAND}"
    text = LOCK.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    said = re.search(r"^# requirements\.txt sha256: ([0-9a-f]{64})$", text, re.M)
    if not said or said.group(1) != requirements_digest():
        return f"backend/requirements.lock is older than backend/requirements.txt (or was edited). Make it again with: {LOCK_COMMAND}"
    # one requirement per block: "name==version \ --hash=sha256:... \ ..."
    blocks = re.split(r"\n(?=[^\s#])", "\n".join(l for l in text.split("\n") if not l.lstrip().startswith("#")).strip())
    pinned = {}
    for block in blocks:
        if not block.strip():
            continue
        m = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s\\;]+)", block)
        if not m:
            return f"backend/requirements.lock has a line that is not pinned with ==: {block.splitlines()[0][:60]!r}"
        if not re.search(r"--hash=sha256:[0-9a-f]{64}", block):
            return f"backend/requirements.lock: {m.group(1)} has no sha256 hash"
        pinned[norm_name(m.group(1))] = m.group(2)
    for line in REQUIREMENTS.read_text(encoding="utf-8-sig").splitlines():
        m = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", line.split("#", 1)[0])
        if m and norm_name(m.group(1)) not in pinned:
            return f"backend/requirements.lock does not pin {m.group(1)}. Make it again with: {LOCK_COMMAND}"
    return None


def uv_command() -> str | None:
    uv = shutil.which("uv")
    if uv:
        return uv
    installed = Path(os.environ.get("LOCALAPPDATA", "")) / "mdbf-ttukttak" / "tools" / "uv" / "uv.exe"
    return str(installed) if installed.is_file() else None


def make_lock() -> int:
    """backend/requirements.lock: every library (and what it pulls in) pinned, with the sha256 of
    every file PyPI has for that version, for Python 3.13 on 64-bit Windows, wheels only."""
    uv = uv_command()
    if not uv:
        print("uv not found (install it: winget install astral-sh.uv, or install the app once)")
        return 1
    extra = ["--offline"] if "--offline" in sys.argv[1:] else []
    if option("--constraint"):
        extra += ["--constraint", option("--constraint")]
    raw = Path(tempfile.mkdtemp(prefix="mdbf-lock-")) / "lock.txt"
    cmd =[uv, "pip", "compile", "--no-config", "--quiet", "--generate-hashes", "--no-header", "--no-annotate",
           "--python-version", "3.13", "--python-platform", "x86_64-pc-windows-msvc", "--only-binary", ":all:",
           *extra, "-o", str(raw), "requirements.txt"]
    r = subprocess.run(cmd, cwd=ROOT / "backend")
    if r.returncode != 0 or not raw.is_file():
        print(f"uv pip compile failed ({r.returncode})")
        return 1
    body = raw.read_text(encoding="utf-8").replace("\r\n", "\n").strip() + "\n"
    shutil.rmtree(raw.parent, ignore_errors=True)
    head =(f"# Made by: {LOCK_COMMAND}   (do not edit by hand)\n"
            f"# Python 3.13, 64-bit Windows, wheels only. The installer installs exactly this, each file checked by its hash.\n"
            f"# requirements.txt sha256: {requirements_digest()}\n")
    LOCK.write_bytes((head + body).encode("utf-8"))
    problem = lock_problem()
    if problem:
        print(problem)
        return 1
    print(f"{LOCK.relative_to(ROOT)}: {body.count('==')} libraries pinned with hashes")
    return 0


# ---- the offline package ----------------------------------------------------------------------
OFFLINE_NAME = f"{NAME}-오프라인"
OFFLINE_ALIAS = f"mdbf-ttukttak-{VERSION}-offline"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def installer_pins() -> dict[str, dict[str, str]]:
    """What installer/install.ps1 downloads by itself: {ELECTRON|UV|PYTHON: {version, url, sha256, file}}."""
    text = (ROOT / "installer" / "install.ps1").read_text(encoding="utf-8-sig")
    values = dict(re.findall(r"^\$([A-Z][A-Z0-9_]*) = ['\"]([^'\"]*)['\"]", text, re.M))

    def expand(value: str) -> str:
        return re.sub(r"\$([A-Z][A-Z0-9_]*)", lambda m: values[m.group(1)], value)

    pins = {}
    for key in ("ELECTRON", "UV", "PYTHON"):
        try:
            pins[key] = {part.lower(): expand(values[f"{key}_{part}"]) for part in ("VERSION", "URL", "SHA256", "FILE")}
        except KeyError as e:
            raise SystemExit(f"installer/install.ps1: ${e.args[0]} not found (needed for the offline package)")
        if not re.fullmatch(r"[0-9a-f]{64}", pins[key]["sha256"]) or not pins[key]["url"].startswith("https://"):
            raise SystemExit(f"installer/install.ps1: ${key}_URL / ${key}_SHA256 do not look right")
    return pins


def lock_entries() -> list[tuple[str, str, set[str]]]:
    """backend/requirements.lock as [(name, version, {sha256, ...})]."""
    text = LOCK.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    blocks = re.split(r"\n(?=[^\s#])", "\n".join(l for l in text.split("\n") if not l.lstrip().startswith("#")).strip())
    entries = []
    for block in blocks:
        m = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s\\;]+)", block)
        if m:
            entries.append((m.group(1), m.group(2), set(re.findall(r"--hash=sha256:([0-9a-f]{64})", block))))
    return entries


def wheel_rank(filename: str) -> int:
    """How well a wheel fits CPython 3.13 on 64-bit Windows: 0 = not at all, higher = better."""
    if not filename.endswith(".whl"):
        return 0
    parts = filename[:-4].split("-")
    if len(parts) < 5:
        return 0
    pythons, abis, platforms = parts[-3].split("."), parts[-2].split("."), parts[-1].split(".")
    if "win_amd64" in platforms:
        if "cp313" in pythons and "cp313" in abis:
            return 4
        if "abi3" in abis and any(re.fullmatch(r"cp3(\d+)", p) and int(p[3:]) <= 13 for p in pythons):
            return 3
        if "none" in abis and any(p in ("py3", "py2.py3", "cp313") for p in pythons):
            return 2
        return 0
    if "any" in platforms and "none" in abis and any(p in ("py3", "py2", "cp313") for p in pythons):
        return 1
    return 0


def fetch(url: str, dest: Path, sha256: str, label: str) -> None:
    """Download into the cache unless the file with this sha256 is already there. Refuses any other content."""
    import urllib.request
    if dest.is_file() and sha256_file(dest) == sha256:
        print(f"  have      {label}")
        return
    print(f"  download  {label}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "mdbf-ttukttak-build"})
            with urllib.request.urlopen(req, timeout=60) as resp, open(part, "wb") as f:
                shutil.copyfileobj(resp, f, 1 << 20)
            break
        except OSError as e:
            last = e
            time.sleep(2 * (attempt + 1))
    else:
        raise SystemExit(f"could not download {url}: {last!r}")
    got = sha256_file(part)
    if got != sha256:
        part.unlink()
        raise SystemExit(f"{label}: sha256 is {got}, expected {sha256} (refused)")
    os.replace(part, dest)


def cache_folder() -> Path:
    return Path(option("--offline-cache") or os.environ.get("MDBF_OFFLINE_CACHE")
                or Path(tempfile.gettempdir()) / "mdbf-ttukttak-build" / "offline-cache")


# what travels in every package, next to install.ps1, in the folder "bundled": the Python zip (11 MB).
# install.ps1 takes a file from there (sha256 checked) instead of downloading it, so neither a new
# install nor the automatic update from 0.3.1 needs www.python.org to be reachable.
BUNDLED = ("PYTHON",)


def bundled_files(cache: Path) -> list[tuple[str, Path]]:
    """[(file name inside bundled/, file in the cache)], downloaded with the pinned sha256 if not there yet."""
    out = []
    pins = installer_pins()
    for key in BUNDLED:
        pin = pins[key]
        dest = cache / pin["file"]
        fetch(pin["url"], dest, pin["sha256"], pin["file"])
        out.append((pin["file"], dest))
    return out


# licence texts that go along with what the offline package redistributes and that are not inside
# those files themselves (the Electron and Python zips and the wheels carry their own):
# (path inside offline/, file in the project)
OFFLINE_LICENSES = [
    ("models/BiRefNet.LICENSE.txt", "backend/models/BiRefNet.LICENSE.txt"),
    ("models/IS-Net.LICENSE.txt", "backend/models/IS-Net.LICENSE.txt"),
    ("licenses/uv.LICENSE-APACHE.txt", "installer/licenses/uv.LICENSE-APACHE.txt"),
    ("licenses/uv.LICENSE-MIT.txt", "installer/licenses/uv.LICENSE-MIT.txt"),
]


def offline_files(cache: Path) -> list[tuple[str, Path]]:
    """Everything the installer would download, fetched into the cache and checked:
    [(path inside offline/, file in the cache)]. (What is in bundled/ already is not repeated.)"""
    out = []
    for key, pin in installer_pins().items():
        if key in BUNDLED:
            continue
        dest = cache / pin["file"]
        fetch(pin["url"], dest, pin["sha256"], pin["file"])
        out.append((pin["file"], dest))
    # the libraries: for each pinned version, the one file PyPI has for Python 3.13 on 64-bit Windows
    import urllib.request
    for name, version, hashes in lock_entries():
        api = f"https://pypi.org/pypi/{name}/{version}/json"
        meta_file = cache / "pypi" / f"{norm_name(name)}-{version}.json"
        if meta_file.is_file():
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        else:
            req = urllib.request.Request(api, headers={"User-Agent": "mdbf-ttukttak-build", "Accept": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    meta = json.loads(resp.read().decode("utf-8"))
            except OSError as e:
                raise SystemExit(f"could not ask PyPI about {name}=={version}: {e!r}")
            meta_file.parent.mkdir(parents=True, exist_ok=True)
            meta_file.write_text(json.dumps({"urls": meta.get("urls", [])}), encoding="utf-8")
        fits = [(wheel_rank(u["filename"]), u) for u in meta.get("urls", [])
                if u.get("digests", {}).get("sha256") in hashes]
        fits = sorted((f for f in fits if f[0] > 0), key=lambda f: -f[0])
        if not fits:
            raise SystemExit(f"{name}=={version}: PyPI has no wheel for Python 3.13 / win_amd64 with a sha256 the lock lists")
        chosen = fits[0][1]
        dest = cache / "wheels" / chosen["filename"]
        fetch(chosen["url"], dest, chosen["digests"]["sha256"], chosen["filename"])
        out.append((f"wheels/{chosen['filename']}", dest))
    # the models the installer fetches (the others ship in backend/models)
    registry = (ROOT / "backend" / "ttukttak" / "models.py").read_text(encoding="utf-8")
    for block in re.findall(r"ModelFile\((.*?)\n    \)", registry, re.S):
        if "bundled=False" not in block:
            continue
        filename = re.search(r'filename="([^"]+)"', block).group(1)
        url = "".join(re.findall(r'"([^"]*)"', re.search(r"url=((?:\s*\"[^\"]*\")+)", block).group(1)))
        size = int(re.search(r"size=(\d+)", block).group(1))
        sha = re.search(r'sha256="([0-9a-f]{64})"', block).group(1)
        dest = cache / "models" / filename
        fetch(url, dest, sha, f"{filename} ({size / 1e6:.0f} MB)")
        if dest.stat().st_size != size:
            raise SystemExit(f"{filename}: {dest.stat().st_size} bytes, models.py says {size}")
        out.append((f"models/{filename}", dest))
    if sum(1 for rel, _ in out if rel.startswith("models/")) < 2:
        raise SystemExit("backend/ttukttak/models.py: expected at least two models to download (birefnet_lite, isnet)")
    for rel, src in OFFLINE_LICENSES:
        if not (ROOT / src).is_file():
            raise SystemExit(f"{src} is missing (the licence text that goes with what offline/ redistributes)")
        out.append((rel, ROOT / src))
    return out


def make_offline() -> int:
    """dist/몽당분필뚝딱-<version>-오프라인.zip from the staged package (still there) + the offline folder."""
    cache = cache_folder()
    print(f"offline package: cache {cache}")
    extra = offline_files(cache)
    out = DIST / f"{OFFLINE_NAME}.zip"
    if out.exists():
        out.unlink()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in sorted(STAGE.rglob("*")):
            if f.is_file():
                z.write(f, f"{OFFLINE_NAME}/{f.relative_to(STAGE).as_posix()}")
        # already compressed (or hardly compressible): stored as they are
        for rel, f in extra:
            z.write(f, f"{OFFLINE_NAME}/offline/{rel}", compress_type=zipfile.ZIP_STORED)
    digest = sha256_file(out)
    (DIST / f"{OFFLINE_NAME}.zip.sha256").write_text(f"{digest}  {OFFLINE_NAME}.zip\n", encoding="utf-8")
    # the same file under a plain ASCII name (some hosts rename files with Korean names)
    alias = DIST / f"{OFFLINE_ALIAS}.zip"
    shutil.copyfile(out, alias)
    (DIST / f"{OFFLINE_ALIAS}.zip.sha256").write_text(f"{digest}  {OFFLINE_ALIAS}.zip\n", encoding="utf-8")
    print(f"{out}")
    print(f"  = {alias.name}")
    print(f"  {len(extra)} files in offline/ ({sum(f.stat().st_size for _, f in extra) / 1e6:.1f} MB), zip {out.stat().st_size / 1e6:.1f} MB")
    print(f"  sha256 {digest}")
    return 0


def node_command() -> tuple[list[str], dict] | None:
    """Node.js. (Not the installed Electron as Node: it gets no console, so it could not ask for the
    key's passphrase.)"""
    node = shutil.which("node")
    return ([node], dict(os.environ)) if node else None


def make_feed(zip_path: Path) -> int:
    found = node_command()
    if not found:
        print("make_feed: Node.js not found. Install Node.js LTS from nodejs.org (it asks for the key's passphrase in this window).")
        return 1
    cmd, env = found
    cmd = cmd + [str(ROOT / "tools" / "make_feed.js"), "--project", str(ROOT), "--zip", str(zip_path), "--out", str(DIST),
                 "--notes", option("--notes") or ""]
    for name in ("--min-from", "--page", "--key"):
        if option(name):
            cmd += [name, option(name)]
    if "--allow-plain-key" in sys.argv[1:]:
        cmd.append("--allow-plain-key")
    # stdin stays this console: make_feed.js asks for the key's passphrase there
    return subprocess.run(cmd, env=env).returncode


def main() -> int:
    if "--lock" in sys.argv[1:]:
        return make_lock()
    config, problem = update_config()
    if problem:
        print(problem)
        return 1
    problem = lock_problem()
    if problem:
        print("STOP: " + problem)
        print("  (without it the installer, and every automatic update, would refuse to install the Python libraries)")
        return 1
    if not (ROOT / "LICENSE-AGPL-3.0.txt").is_file():
        print("LICENSE-AGPL-3.0.txt is missing (https://www.gnu.org/licenses/agpl-3.0.txt)")
        return 1
    # the installer must name the same version as package.json
    declared = re.search(r"\$APP_VERSION = '([^']+)'", (ROOT / "installer" / "install.ps1").read_text(encoding="utf-8-sig"))
    if not declared or declared.group(1) != VERSION:
        print(f"installer/install.ps1 says {declared and declared.group(1)!r}, package.json says {VERSION!r}")
        return 1

    # ... and so must the engine (it says its version in the "ready" line)
    engine = re.search(r'^VERSION = "([^"]+)"', (ROOT / "backend" / "ttukttak" / "__init__.py").read_text(encoding="utf-8"), re.M)
    if not engine or engine.group(1) != VERSION:
        print(f"backend/ttukttak/__init__.py says {engine and engine.group(1)!r}, package.json says {VERSION!r}")
        return 1
    # ... and the protocol description's "ready" line
    protocol = re.search(r'"event":"ready","version":"([^"]+)"', (ROOT / "backend" / "PROTOCOL.md").read_text(encoding="utf-8"))
    if not protocol or protocol.group(1) != VERSION:
        print(f"backend/PROTOCOL.md (the \"ready\" line) says {protocol and protocol.group(1)!r}, package.json says {VERSION!r}")
        return 1
    # a model that ships in the package must be the file models.py expects (size as registered there)
    registry = (ROOT / "backend" / "ttukttak" / "models.py").read_text(encoding="utf-8")
    for filename, size in re.findall(r'filename="([^"]+)",\s*bundled=True,.*?size=(\d+)', registry, re.S):
        model = ROOT / "backend" / "models" / filename
        if not model.is_file() or model.stat().st_size != int(size):
            print(f"backend/models/{filename}: missing or not {size} bytes")
            return 1

    if STAGE.parent.exists():
        remove_tree(STAGE.parent)
    STAGE.mkdir(parents=True)

    files = 0
    for rel in PROGRAM:
        files += copy_tree(ROOT / rel, STAGE / "program" / rel)
    for rel in TOP:
        files += copy_tree(ROOT / rel, STAGE / rel)
    for f in sorted((ROOT / "installer").iterdir()):
        if f.is_file() and f.suffix.lower() in (".ps1", ".bat", ".txt"):
            installer_text(f, STAGE / f.name)
            files += 1
            # the copy inside program/installer too: with its BOM Windows PowerShell 5.1 can read it
            # (the project's own files have none; without it 5.1 takes the Korean text for ANSI)
            installer_text(f, STAGE / "program" / "installer" / f.name)
    # the Python zip travels along (bundled/): not for --check, which must work without the internet
    if "--check" not in sys.argv[1:]:
        for name, src in bundled_files(cache_folder()):
            (STAGE / "bundled").mkdir(exist_ok=True)
            shutil.copyfile(src, STAGE / "bundled" / name)
            files += 1

    for must in ["설치.bat", "install.ps1", "제거.bat", "uninstall.ps1", "읽어보세요.txt",
                 "LICENSE.md", "LICENSE-AGPL-3.0.txt", "THIRD-PARTY-NOTICES.md",
                 "program/package.json", "program/app/main.js", "program/app/backend.js", "program/backend/worker.py",
                 "program/app/chooser.html", "program/app/chooser.css", "program/app/chooser.js",
                 "program/app/stage.html", "program/app/stage.js",
                 # the seven helpers: pictures cut out of the character sheet (0.3.1)
                 "program/app/characters/sprites.js", "program/assets/characters-source.webp",
                 "program/app/img/spr-mongi.png", "program/app/img/spr-dangi.png", "program/app/img/spr-buni.png",
                 "program/app/img/spr-pili.png", "program/app/img/spr-rope.png", "program/app/img/spr-pencil.png",
                 "program/app/img/spr-grad.png", "program/app/img/spr-qr.png", "program/assets/characters-qr.webp", "program/tools/prep_assets.py",
                 "program/backend/ttukttak/fit.py",
                 # 용량 줄이기, 컬러링 도안, 협동화 (0.3.0)
                 "program/backend/ttukttak/diet_image.py", "program/backend/ttukttak/diet_ooxml.py",
                 "program/backend/ttukttak/diet_pdf.py", "program/backend/ttukttak/diet_hwp.py",
                 "program/backend/ttukttak/diet_hwpx.py", "program/backend/ttukttak/coloring.py",
                 "program/backend/ttukttak/mural.py",
                 "program/backend/tools/fetch_models.py",
                 "program/backend/requirements.txt", "program/backend/requirements.lock",
                 "program/backend/models/realesrgan_x4plus_anime_6b.onnx",
                 "program/backend/models/face_detection_yunet_2023mar.onnx",
                 "program/backend/models/informative_contour.onnx",
                 "program/backend/models/informative-drawings.LICENSE.txt",
                 "program/backend/models/Real-ESRGAN.LICENSE.txt",
                 "program/backend/models/YuNet.LICENSE.txt",
                 "program/app/img/icon.ico",
                 # automatic updates (0.3.1)
                 "program/app/updater.js", "program/app/update.json", "program/app/update-apply.ps1",
                 "program/tools/release_key.js", "program/tools/make_feed.js", "program/tools/keyfile.js",
                 # what the README's build and dev sections need
                 "program/tools/make_release.py", "program/installer/install.ps1", "program/installer/uninstall.ps1",
                 "program/setup.ps1", "program/뚝딱 실행.bat"]:
        if not (STAGE / must).is_file():
            print(f"missing in package: {must}")
            return 1
    # nothing a test run leaves behind may travel along
    stray = [f for f in STAGE.rglob("*") if f.is_file() and (f.suffix.lower() in SKIP_SUFFIXES or f.name.endswith((".log", ".tmp")))]
    if stray:
        print("should not be in the package: " + ", ".join(str(f.relative_to(STAGE)) for f in stray[:10]))
        return 1
    # ... and never a key
    secret = [f for f in STAGE.rglob("*") if f.is_file() and (f.suffix.lower() in {".pem", ".key", ".p8"} or "release-key" in f.name.lower())]
    if secret:
        print("A KEY FILE would go into the package (remove it from the project): " + ", ".join(str(f.relative_to(STAGE)) for f in secret))
        remove_tree(STAGE.parent)
        return 1
    # the update settings that travel along are the ones checked above
    shipped = json.loads((STAGE / "program" / "app" / "update.json").read_text(encoding="utf-8"))
    if shipped.get("feed") != config.get("feed") or shipped.get("publicKey") != config.get("publicKey"):
        print("program/app/update.json differs from app/update.json")
        return 1

    if "--check" in sys.argv[1:]:
        # everything above without writing the zip
        size = sum(f.stat().st_size for f in STAGE.rglob("*") if f.is_file())
        remove_tree(STAGE.parent)
        print(f"check passed: {NAME}, {files} files, {size / 1e6:.1f} MB before zipping (no zip written)")
        print(f"  automatic updates: {'feed ' + config['feed'] if config.get('feed') else 'off (no feed address in app/update.json)'}")
        return 0

    out = DIST / f"{NAME}.zip"
    if out.exists():
        out.unlink()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in sorted(STAGE.parent.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(STAGE.parent).as_posix())
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    (DIST / f"{NAME}.zip.sha256").write_text(f"{digest}  {NAME}.zip\n", encoding="utf-8")

    print(f"{out}")
    print(f"  {files} files, {out.stat().st_size / 1e6:.1f} MB")
    print(f"  sha256 {digest}")
    # the offline package: the same staged files + everything the installer would download
    try:
        if "--offline" in sys.argv[1:] and make_offline() != 0:
            return 1
    finally:
        remove_tree(STAGE.parent)
    if config.get("feed") and "--no-feed" not in sys.argv[1:]:
        return make_feed(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
