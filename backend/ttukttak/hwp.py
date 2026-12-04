"""한글 (HWP / HWPX) through COM: PDF conversion and size reduction.

One hidden Hwp.exe is started on first use and reused for the whole batch
(start-up costs ~4 s). It is closed when idle and on shutdown; if Quit()
leaves the process behind (it sometimes does) we terminate it - it is ours.

Making a document smaller (`hwp_slim`, diet_hwp.py) uses 한글's own "그림 용량
줄이기" (action PictureSaveAsAll with the SaveAsImage parameter set), so crop
rectangles and picture sizes stay consistent.
"""

from __future__ import annotations

import os
import sys
import time
import winreg
import zipfile

from . import comutil, paths
from .config import UserError

PROGID = "HWPFrame.HwpObject"
IDLE_QUIT_S = 90.0

# SetMessageBoxMode: answer message boxes automatically.
#   OK -> OK | OK/Cancel -> Cancel | Abort/Retry/Ignore -> Abort
#   Yes/No/Cancel -> No | Yes/No -> No | Retry/Cancel -> Cancel
MSGBOX_MODE = 0x00000001 | 0x00000020 | 0x00000100 | 0x00002000 | 0x00020000 | 0x00200000

OPEN_ARG = "forceopen:true;versionwarning:false;suspendpassword:true;lock:false"
# SaveAs in HWP/HWPX format binds the document to the new file and locks it
# until the document is closed - always close_document() before moving it.


def _security_modules() -> list[tuple[str, str]]:
    """(name, DLL path) of what is registered under HKCU\\Software\\HNC\\HwpAutomation\\Modules."""
    found: list[tuple[str, str]] = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\HNC\HwpAutomation\Modules") as key:
            i = 0
            while True:
                try:
                    name, data, _ = winreg.EnumValue(key, i)
                    found.append((name, str(data)))
                    i += 1
                except OSError:
                    break
    except OSError:
        pass
    return found


def _installed() -> bool:
    """Is 한글 registered for automation at all? (a registry look, nothing is started)"""
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, PROGID + r"\CLSID"))
        return True
    except OSError:
        return False


class HwpSession:
    def __init__(self) -> None:
        self.hwp = None
        self.pid: int | None = None
        self.last_used = 0.0
        self.failed_modules: tuple | None = None    # the module list that could not be registered ...
        self.failed_at = 0.0                        # ... and when

    # --- life cycle --------------------------------------------------------
    def ensure(self):
        """Start 한글 if it is not running (or died)."""
        if self.hwp is not None and comutil.alive(self.pid):
            return self.hwp
        self._drop()
        # Look before starting: without a usable security module every file of a batch would
        # start a hidden 한글 (seconds each) only to give up again. A failed registration is
        # remembered for a minute and only while nothing about the modules changed, so a
        # batch fails fast, and a PC that was put right (or a passing hiccup) works again.
        if not _installed():
            raise UserError("한글(한컴오피스)을 실행할 수 없어요. 설치되어 있는지 확인해 주세요")
        modules = _security_modules()
        signature = tuple((name, dll, os.path.isfile(dll)) for name, dll in modules)
        if not modules or (signature == self.failed_modules and time.time() - self.failed_at < 60):
            raise UserError("한글 자동화 보안 모듈이 등록되어 있지 않아 한글 문서를 처리할 수 없어요")
        comutil.ensure_com()
        import win32com.client

        before = comutil.pids_named("Hwp.exe")
        try:
            hwp = win32com.client.DispatchEx(PROGID)
        except Exception as e:
            print(f"[hwp] cannot start: {e!r}", file=sys.stderr)
            raise UserError("한글(한컴오피스)을 실행할 수 없어요. 설치되어 있는지 확인해 주세요")
        pid = None
        try:
            pid = comutil.pid_of_window(hwp.XHwpWindows.Item(0).WindowHandle)
        except Exception:
            pass
        if pid is None:   # fall back to "the Hwp.exe that appeared just now"
            new = comutil.pids_named("Hwp.exe") - before
            pid = next(iter(new)) if len(new) == 1 else None
        self.hwp, self.pid = hwp, pid
        comutil.adopt(pid)

        registered = False
        for name, _dll in modules:
            try:
                registered = bool(hwp.RegisterModule("FilePathCheckDLL", name)) or registered
            except Exception:
                pass
        if not registered:
            # Without the module 한글 stops at a permission pop-up for every file
            # it reads or writes; a hidden instance cannot work that way.
            print(f"[hwp] no FilePathCheck module could be registered (found: {[n for n, _ in modules]})",
                  file=sys.stderr)
            self.failed_modules, self.failed_at = signature, time.time()
            self.quit()
            raise UserError("한글 자동화 보안 모듈이 등록되어 있지 않아 한글 문서를 처리할 수 없어요")
        try:
            hwp.SetMessageBoxMode(MSGBOX_MODE)
        except Exception:
            pass
        try:
            hwp.XHwpWindows.Item(0).Visible = False
        except Exception:
            pass
        self.last_used = time.time()
        print(f"[hwp] started (pid {pid}, version {self._version()})", file=sys.stderr)
        return hwp

    def _version(self) -> str:
        try:
            return str(self.hwp.Version)
        except Exception:
            return "?"

    def _drop(self) -> None:
        """Forget a dead instance and make sure its process is really gone."""
        if self.pid and comutil.alive(self.pid):
            comutil.kill_pid(self.pid, "(resetting 한글)")
        if self.pid:
            comutil.forget(self.pid)
        self.hwp, self.pid = None, None

    def quit(self) -> None:
        if self.hwp is None:
            return
        hwp, pid = self.hwp, self.pid
        self.hwp = None
        try:
            with comutil.guard(pid, 15):
                # Only ever one document, and it is ours: discard and leave.
                hwp.Clear(1)
                hwp.Quit()
        except Exception as e:
            print(f"[hwp] quit: {e!r}", file=sys.stderr)
        del hwp
        if not comutil.wait_gone(pid, 4.0):
            comutil.kill_pid(pid, "(still there after Quit)")
        comutil.forget(pid)
        self.pid = None
        print("[hwp] closed", file=sys.stderr)

    def quit_if_idle(self) -> None:
        if self.hwp is not None and time.time() - self.last_used > IDLE_QUIT_S:
            self.quit()

    # --- guarded operations ---------------------------------------------
    def _call(self, what: str, timeout: float, fn, dismiss_after: float | None = None):
        """Run one COM step; a hang or crash becomes a UserError and resets 한글."""
        self.ensure()
        watch = None
        try:
            with comutil.guard(self.pid, timeout, dismiss_after) as watch:
                result = fn(self.hwp)
        except UserError:
            raise
        except Exception as e:
            print(f"[hwp] {what} failed: {e!r}", file=sys.stderr)
            dead = not comutil.alive(self.pid) or (watch is not None and watch.timed_out)
            self._drop()                 # start from a fresh 한글 for the next file
            if dead:
                raise UserError("한글이 응답하지 않아 이 파일은 건너뛰었어요")
            raise UserError("한글에서 처리하지 못했어요")
        self.last_used = time.time()
        if watch.timed_out:
            self._drop()
            raise UserError("한글이 응답하지 않아 이 파일은 건너뛰었어요")
        if watch.asked_for_password():
            raise UserError("암호가 걸린 문서예요. 암호를 풀고 다시 넣어 주세요")
        return result

    def open(self, path: str) -> None:
        # Name the format explicitly. With "" 한글 guesses, and a damaged file is
        # then happily imported as plain text - pages of garbage instead of an error.
        fmt = _OPEN_FORMAT.get(_sniff(path), "")
        size_mb = paths.file_size(path) / 1e6
        ok = self._call("open", 90 + 3 * size_mb,
                        lambda h: (h.Clear(1), h.Open(path, fmt, OPEN_ARG))[1], dismiss_after=4.0)
        if not ok:
            raise UserError(_why_not_opened(path))

    def page_count(self) -> int:
        return int(self._call("pagecount", 120, lambda h: h.PageCount))

    def save_as(self, path: str, fmt: str, timeout: float = 600) -> None:
        paths.remove_quiet(path)
        ok = self._call(f"save {fmt}", timeout, lambda h: h.SaveAs(path, fmt, ""))
        if not ok or paths.file_size(path) == 0:
            paths.remove_quiet(path)
            raise UserError("저장하지 못했어요")

    def reduce_pictures(self, dpi: int) -> bool:
        """한글's "그림 용량 줄이기 > 모든 그림에 적용" at the given resolution."""
        def run(h):
            pset = h.HParameterSet.HSaveAsImage
            h.HAction.GetDefault("PictureSaveAsAll", pset.HSet)
            pset.ResizeImage = 1       # resample to the size the picture has on the page
            pset.DelCutting = 1        # drop cropped-away areas
            pset.SaveDpiX = dpi
            pset.SaveDpiY = dpi
            return h.HAction.Execute("PictureSaveAsAll", pset.HSet)

        return bool(self._call("reduce pictures", 600, run))

    def close_document(self) -> None:
        if self.hwp is None:
            return
        try:
            self._call("close", 30, lambda h: h.Clear(1))
        except UserError:
            pass


_session = HwpSession()


def session() -> HwpSession:
    return _session


def shutdown() -> None:
    _session.quit()


def idle_tick() -> None:
    _session.quit_if_idle()


# --- file sanity checks ------------------------------------------------------
_CFB_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
# what _sniff() found -> format name for Open(); "" lets 한글 decide (old formats)
_OPEN_FORMAT = {"cfb": "HWP", "zip": "HWPX", "hwp3": "", "xml": ""}


def _sniff(path: str) -> str:
    """'cfb' (HWP 5), 'zip' (HWPX), 'hwp3', 'xml' (HWPML) or '' for anything else."""
    try:
        with open(path, "rb") as f:
            head = f.read(64)
    except PermissionError:
        raise UserError("파일을 열 수 없어요. 다른 프로그램에서 쓰는 중일 수 있어요")
    except OSError:
        raise UserError("파일을 찾을 수 없어요")
    if not head:
        raise UserError("빈 파일이에요")
    if head.startswith(_CFB_MAGIC):
        return "cfb"
    if head.startswith(b"PK\x03\x04"):
        return "zip"
    if head.startswith(b"HWP Document File V"):
        return "hwp3"
    if head.lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"<"):
        return "xml"
    return ""


def _is_password_protected(path: str) -> bool:
    try:
        kind = _sniff(path)
        if kind == "cfb":
            # The FileHeader stream (signature, version, flags) sits in the first
            # few hundred KB of files written by 한글; 32 MB is a generous window.
            with open(path, "rb") as f:
                data = f.read(32 << 20)
            i = data.find(b"HWP Document File")
            if i >= 0 and i + 40 <= len(data):
                flags = int.from_bytes(data[i + 36:i + 40], "little")
                return bool(flags & 0x2)
        elif kind == "zip":
            with zipfile.ZipFile(path) as z:
                if "META-INF/manifest.xml" in z.namelist():
                    return b"encryption-data" in z.read("META-INF/manifest.xml")
    except (UserError, OSError, zipfile.BadZipFile):
        pass
    return False


def _why_not_opened(path: str) -> str:
    if _is_password_protected(path):
        return "암호가 걸린 문서예요. 암호를 풀고 다시 넣어 주세요"
    return "문서를 열 수 없어요. 파일이 손상되었을 수 있어요"


def _precheck(path: str) -> None:
    kind = _sniff(path)
    if not kind:
        raise UserError("한글 문서가 아니거나 손상된 파일이에요")
    if kind == "zip":
        try:
            with zipfile.ZipFile(path) as z:
                names = set(z.namelist())
                if "Contents/content.hpf" not in names and "mimetype" not in names:
                    raise UserError("한글 문서가 아니거나 손상된 파일이에요")
        except zipfile.BadZipFile:
            raise UserError("문서를 열 수 없어요. 파일이 손상되었을 수 있어요")
    if _is_password_protected(path):
        raise UserError("암호가 걸린 문서예요. 암호를 풀고 다시 넣어 주세요")


# --- actions -----------------------------------------------------------------
def _stage(src: str) -> tuple[str, bool]:
    """Copy the source into our temp folder and return (path to open, is_copy).

    한글 then never touches the original: no lock on it, no trouble with
    folders its security module refuses, odd characters or long paths.
    If the copy fails (file locked by another program) we open the original
    read-only instead.
    """
    import shutil

    ext = os.path.splitext(src)[1].lower()
    staged = str(paths.temp_path(ext, "src"))
    try:
        shutil.copyfile(src, staged)
        return staged, True
    except FileNotFoundError:
        raise UserError("파일을 찾을 수 없어요")
    except OSError as e:
        print(f"[hwp] could not stage a copy ({e!r}), opening in place", file=sys.stderr)
        paths.remove_quiet(staged)
        return src, False


def hwp_to_pdf(src: str, options: dict, report) -> dict:
    from . import fit

    report(5, "한글 문서 여는 중")
    _precheck(src)
    s = session()
    staged, is_copy = _stage(src)
    tmp = str(paths.temp_path(".pdf", "hwp"))
    try:
        s.open(staged)
        report(40, "PDF로 바꾸는 중")
        s.save_as(tmp, "PDF")
        s.close_document()
        # A document full of photos gives a PDF too big to mail: squeeze that one.
        # Small PDFs are not touched; a failure here keeps the PDF.
        size_text = fit.fit_file(
            tmp, options, lambda i, n: report(60 + 30 * i // n, "10MB가 넘어서 용량 줄이는 중"))
        report(92, "저장하는 중")
        dest = paths.publish(tmp, paths.output_path(src, "", ".pdf"))
    finally:
        s.close_document()
        paths.remove_quiet(tmp, staged if is_copy else None)
    return {"outputs": [str(dest)], "detail": size_text}
