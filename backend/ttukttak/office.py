"""PowerPoint / Word / Excel -> PDF through COM.

Rules we keep:
  * Word and Excel: always a separate, hidden instance of our own (DispatchEx).
  * PowerPoint is single-instance: if the user already has it open we work
    inside it without a window and never quit it; we only quit a PowerPoint
    that we started ourselves and that holds no other presentation.
  * We only close documents we opened, and only kill processes we started.
  * Instances are closed at the end of every `run` request (after_run), so a
    hidden Office never lingers where a double-clicked file could land in it.
"""

from __future__ import annotations

import os
import shutil
import sys
import zipfile

from . import comutil, config, paths
from .config import UserError

_CFB_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_DUMMY_PASSWORD = "\x7fnot-the-password"   # makes Office fail instead of asking


class _App:
    progid = ""
    exe = ""
    label = ""

    def __init__(self) -> None:
        self.app = None
        self.pid: int | None = None      # only set when the process is ours
        self.ours = False

    def ensure(self):
        if self.app is not None and (not self.ours or comutil.alive(self.pid)):
            return self.app
        self.app, self.pid, self.ours = None, None, False
        comutil.ensure_com()
        import win32com.client

        before = comutil.pids_named(self.exe)
        try:
            app = win32com.client.DispatchEx(self.progid)
        except Exception as e:
            print(f"[office] cannot start {self.progid}: {e!r}", file=sys.stderr)
            raise UserError(f"{self.label}을(를) 실행할 수 없어요. 설치되어 있는지 확인해 주세요")
        new = comutil.pids_named(self.exe) - before
        self.app = app
        if len(new) == 1:
            self.pid = next(iter(new))
            self.ours = True
            # Not tied to our lifetime by force: Office may take in a document the
            # user double-clicks, and that must survive us. The pid file lets the
            # next start remove it only if it is still hidden.
            comutil.adopt(self.pid, tie_to_worker=False)
        self.setup(app)
        print(f"[office] {self.label} ready (ours={self.ours}, pid={self.pid})", file=sys.stderr)
        return app

    def setup(self, app) -> None:
        pass

    def open(self, src: str):
        raise NotImplementedError

    def export(self, doc, dst: str) -> None:
        raise NotImplementedError

    def close(self, doc) -> None:
        raise NotImplementedError

    def run(self, src: str, dst: str, timeout: float) -> None:
        self.ensure()
        pid = self.pid if self.ours else None
        watches: list[comutil.Watch] = []
        try:
            # Opening may pop up a prompt (password, repair ...). In an instance
            # that is ours and hidden, such windows are closed after a few seconds.
            with comutil.guard(pid, 120 + timeout / 4,
                               dismiss_after=3.0 if self.ours else None) as w:
                watches.append(w)
                doc = self.open(src)
            try:
                # No pop-up closing here: a progress window must be left alone.
                with comutil.guard(pid, timeout) as w:
                    watches.append(w)
                    self.export(doc, dst)
            finally:
                try:
                    with comutil.guard(pid, 30):
                        self.close(doc)
                except Exception:
                    pass
        except UserError:
            raise
        except Exception as e:
            print(f"[office] {self.label} failed: {e!r}", file=sys.stderr)
            if not self.ours or not comutil.alive(self.pid):
                self.app = None          # gone (or not ours to judge): connect afresh next time
            if any(w.timed_out for w in watches):
                raise UserError(f"{self.label}이(가) 응답하지 않아 이 파일은 건너뛰었어요")
            if any(w.asked_for_password() for w in watches):
                raise UserError("암호가 걸린 문서예요. 암호를 풀고 다시 넣어 주세요")
            raise UserError(_explain(e))

    def quit(self) -> None:
        self.finish_quit(self.begin_quit())

    def begin_quit(self) -> int | None:
        """Ask the application to quit. Returns the pid to wait for (ours only)."""
        app, pid, ours = self.app, self.pid, self.ours
        self.app, self.pid, self.ours = None, None, False
        if app is None:
            return None
        quit_sent = False
        try:
            if ours and self.can_quit(app):
                with comutil.guard(pid, 15):
                    app.Quit()
                quit_sent = True
            elif ours:
                # Somebody opened a document in "our" instance meanwhile (a double
                # click can land there). Hand the window over instead of closing it.
                print(f"[office] {self.label} holds other documents - left open", file=sys.stderr)
                try:
                    app.Visible = True
                except Exception:
                    pass
        except Exception as e:
            print(f"[office] quit {self.label}: {e!r}", file=sys.stderr)
            quit_sent = ours
        del app
        if ours and not quit_sent:
            comutil.forget(pid)          # handed over to the user: no longer ours
        return pid if quit_sent else None

    def finish_quit(self, pid: int | None) -> None:
        """Wait until a process we asked to quit is gone; end it if it lingers."""
        if not pid:
            return
        if not comutil.wait_gone(pid, 6.0):
            comutil.kill_pid(pid, f"({self.label} still there after Quit)")
        comutil.forget(pid)

    def can_quit(self, app) -> bool:
        return True


class _Word(_App):
    progid, exe, label = "Word.Application", "WINWORD.EXE", "워드"

    def setup(self, app) -> None:
        app.Visible = False
        app.DisplayAlerts = 0                     # wdAlertsNone
        try:
            app.AutomationSecurity = 3            # msoAutomationSecurityForceDisable (no macros)
        except Exception:
            pass

    def open(self, src: str):
        return self.app.Documents.Open(FileName=src, ConfirmConversions=False, ReadOnly=True,
                                       AddToRecentFiles=False, PasswordDocument=_DUMMY_PASSWORD,
                                       Revert=False, Visible=False, NoEncodingDialog=True)

    def export(self, doc, dst: str) -> None:
        doc.ExportAsFixedFormat(OutputFileName=dst, ExportFormat=17,           # wdExportFormatPDF
                                OpenAfterExport=False, OptimizeFor=0,          # for print
                                CreateBookmarks=1, BitmapMissingFonts=True)

    def close(self, doc) -> None:
        doc.Close(SaveChanges=0)

    def can_quit(self, app) -> bool:
        return app.Documents.Count == 0


class _Excel(_App):
    progid, exe, label = "Excel.Application", "EXCEL.EXE", "엑셀"

    def setup(self, app) -> None:
        app.Visible = False
        app.DisplayAlerts = False
        app.AskToUpdateLinks = False
        app.EnableEvents = False
        try:
            app.AutomationSecurity = 3
        except Exception:
            pass

    def open(self, src: str):
        return self.app.Workbooks.Open(Filename=src, UpdateLinks=0, ReadOnly=True,
                                       Password=_DUMMY_PASSWORD, IgnoreReadOnlyRecommended=True,
                                       AddToMru=False)

    def export(self, wb, dst: str) -> None:
        wb.ExportAsFixedFormat(Type=0, Filename=dst, Quality=0,                # xlTypePDF, standard
                               IncludeDocProperties=True, IgnorePrintAreas=False,
                               OpenAfterPublish=False)

    def close(self, wb) -> None:
        wb.Close(SaveChanges=False)

    def can_quit(self, app) -> bool:
        return app.Workbooks.Count == 0


class _PowerPoint(_App):
    progid, exe, label = "PowerPoint.Application", "POWERPNT.EXE", "파워포인트"

    def setup(self, app) -> None:
        try:
            app.DisplayAlerts = 1                 # ppAlertsNone
            app.AutomationSecurity = 3
        except Exception:
            pass

    def open(self, src: str):
        return self.app.Presentations.Open(FileName=src, ReadOnly=-1, Untitled=0, WithWindow=0)

    def export(self, pres, dst: str) -> None:
        pres.SaveAs(dst, 32)                      # ppSaveAsPDF

    def close(self, pres) -> None:
        pres.Close()

    def can_quit(self, app) -> bool:
        return app.Presentations.Count == 0


_apps: dict[str, _App] = {"word": _Word(), "excel": _Excel(), "ppt": _PowerPoint()}


def _which(ext: str) -> _App:
    if ext in config.DOC_EXTS:
        return _apps["word"]
    if ext in config.XLS_EXTS:
        return _apps["excel"]
    return _apps["ppt"]


def _explain(e: BaseException) -> str:
    text = repr(e)
    low = text.lower()
    if "password" in low or "암호" in text:
        return "암호가 걸린 문서예요. 암호를 풀고 다시 넣어 주세요"
    return "문서를 열 수 없거나 PDF로 바꾸지 못했어요"


def _precheck(src: str, ext: str) -> None:
    try:
        with open(src, "rb") as f:
            head = f.read(8)
    except FileNotFoundError:
        raise UserError("파일을 찾을 수 없어요")
    except OSError:
        raise UserError("파일을 열 수 없어요. 다른 프로그램에서 쓰는 중일 수 있어요")
    if not head:
        raise UserError("빈 파일이에요")
    modern = ext.endswith("x") or ext == ".xlsm"
    if modern:
        if head == _CFB_MAGIC:
            # An OOXML file wrapped in an OLE container is an encrypted package.
            raise UserError("암호가 걸린 문서예요. 암호를 풀고 다시 넣어 주세요")
        if not head.startswith(b"PK"):
            raise UserError("오피스 문서가 아니거나 손상된 파일이에요")
        try:
            with zipfile.ZipFile(src) as z:
                if "[Content_Types].xml" not in z.namelist():
                    raise UserError("오피스 문서가 아니거나 손상된 파일이에요")
        except zipfile.BadZipFile:
            raise UserError("오피스 문서가 아니거나 손상된 파일이에요")
    elif head != _CFB_MAGIC and not head.startswith((b"PK", b"{\\rt", b"<")):
        raise UserError("오피스 문서가 아니거나 손상된 파일이에요")


def office_to_pdf(src: str, options: dict, report) -> dict:
    ext = os.path.splitext(src)[1].lower()
    report(5, "문서 여는 중")
    _precheck(src, ext)
    app = _which(ext)
    staged = str(paths.temp_path(ext, "src"))    # a copy: no lock on, no change to, the original
    tmp = str(paths.temp_path(".pdf", "office"))
    try:
        try:
            shutil.copyfile(src, staged)
        except OSError:
            raise UserError("파일을 읽을 수 없어요. 다른 프로그램에서 쓰는 중일 수 있어요")
        report(30, "PDF로 바꾸는 중")
        app.run(staged, tmp, timeout=240 + paths.file_size(src) / 1e6 * 4)
        if paths.file_size(tmp) == 0:
            raise UserError("PDF로 바꾸지 못했어요")
        report(92, "저장하는 중")
        dest = paths.publish(tmp, paths.output_path(src, "", ".pdf"))
    finally:
        paths.remove_quiet(tmp, staged)
    return {"outputs": [str(dest)], "detail": paths.human_size(paths.file_size(dest))}


def after_run() -> None:
    """Called when a `run` request is finished: close the Office instances we started."""
    # Ask all of them first, then wait: they shut down side by side (~2.5 s each).
    pending = [(app, app.begin_quit()) for app in _apps.values()]
    for app, pid in pending:
        app.finish_quit(pid)


def shutdown() -> None:
    after_run()
