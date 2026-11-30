"""Download from WeAreHairy… — a model's photo sets and movies, from your own membership, into a folder.
(`wearehairy.py` reads the pages and says where files go; this is the window.)

**A browser you sign in to, and a list beside it.** The left side is the site, in a browser of its own that
keeps your sign-in between launches. Sign in there as you would anywhere — the app never sees or stores the
password — and go to a model's page (or paste her address, or just her name, in the field at the top). The right
side then lists the photo sets and movies that page shows:

- **Download All** — every set and movie of the model: the listing's further pages are followed, then each set
  is opened (in a second, unseen page of the same browser), read, and taken.
- **Download Selected** — the ones picked in the list (double-click one to open it in the browser). Asking
  for a set by name goes through it again even if it was taken before, and fetches whatever isn't in its folder;
  Download All skips the sets it has already taken (deleted files aren't brought back by it).
- **Download This Photo Set / This Movie** — when the browser is *on* a set's or a movie's own page: that one.

**What's taken**: photos at the largest size the set offers — its **Super Hi-Res** zip when there is one (one
download, unpacked into the set's folder), else the Super Hi-Res version of the page, else the pictures the page
links — and a movie's best file. Every file comes down **through the browser's own download** (so it is the
file your membership is served, with your session), three at a time, pages read one at a time and no faster
than one every 1.5 s. What the site only streams is counted and left.

**Where**: `<folder>/<Model>/<Set Title>/…` and `<folder>/<Model>/Movies/<Title>.mp4`, tagged "wearehairy"; a
file's own EXIF date is kept, one without gets the set's posting date. Sets already taken are skipped (the
model's `.wearehairy.json`). Nothing is overwritten.

**The list is the page.** It is cleared the moment the browser leaves a page and filled from the page it
arrives at — a model's page lists her sets and movies, a set's own page lists that one set, any other page the
sets it shows — and it is read again every few seconds, so a page that changes under you (another page of
results, a filter) is followed. Nothing is carried over from the page before.

**Downloads press the site's own buttons** (since Nov 30 2026, when its layout was learned from its public
pages): a photo set's **Super Hi-Res** zip button, a movie's largest "… Download" link — pressed in the unseen
reader page, and the download the site then starts is taken (`_click_fetch`). The site makes a set's zip when
asked, so the wait for it to start is long (`ZIP_START_S`). Signed out, those buttons lead to Join, and that is
what's said.

**Signed-in pages have still never been seen here.** If a set reads as empty or a button does nothing, **Save
Page Report…** writes what the page was seen to hold — that file is what's needed to put it right.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from PySide6.QtCore import QEvent, QObject, QPointF, Qt, QTimer, QUrl, Signal  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,  # noqa: E402
                               QListWidget, QListWidgetItem, QMainWindow, QPlainTextEdit, QProgressBar, QPushButton,
                               QSplitter, QVBoxLayout, QWidget)
from PySide6.QtWebEngineCore import QWebEngineDownloadRequest, QWebEnginePage, QWebEngineProfile  # noqa: E402
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402

import app_identity  # noqa: E402
import fanfix_downloader as fx  # noqa: E402 — its browser-download job (`_Job`, `_download_finished`) is reused
import simpcity as sc  # noqa: E402
import social  # noqa: E402
import wearehairy as W  # noqa: E402

LANES = 3                     # files downloaded at once
PAGE_GAP = 1.5                # seconds between pages read, from each read's start
SETTLE_MS = 900               # after a page says it's loaded, before it's read (lazy pictures, late scripts)
READ_S = 45                   # a page that hasn't loaded and been read in this long is given up
WATCH_MS = 2500               # how often the page in the browser is read again (it may change without loading)
ZIP_START_S = 600             # the site builds a set's zip when asked: how long its download may take to start
READER_ZOOM = 0.3             # the working page, shown small: a 1,300-point-wide page in a 390-point strip
MOVIE_START_S = 90
KEY = Qt.ItemDataRole.UserRole

_PROFILE: QWebEngineProfile | None = None
_WAITING: list = []           # the download asked for and not yet begun — one at a time (GUI thread only)


def _on_download(req: QWebEngineDownloadRequest) -> None:
    """Chromium is about to download something. Ours are asked for one at a time, so the one that's waiting is
    this one — whatever address the site sent the request on to. Anything else is left alone."""
    if not _WAITING:
        return
    job = _WAITING.pop(0)
    job.suggested = req.downloadFileName()
    job.request, job.started, job.moved = req, True, time.monotonic()
    req.setDownloadDirectory(job.folder)
    req.setDownloadFileName(job.name)
    req.receivedBytesChanged.connect(lambda: setattr(job, "moved", time.monotonic()))
    req.isFinishedChanged.connect(lambda: fx._download_finished(job))
    req.accept()


def profile() -> QWebEngineProfile:
    """The site's own lasting browser profile: a sign-in survives restarts; its downloads go to their jobs."""
    global _PROFILE
    if _PROFILE is None:
        _PROFILE = QWebEngineProfile("wearehairy", QApplication.instance())
        _PROFILE.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
        _PROFILE.downloadRequested.connect(_on_download)
    return _PROFILE


class _Bridge(QObject):
    call = Signal(object, object)             # (function, argument) — run on the window's thread


class _Reader(QWebEnginePage):
    """The unseen page sets are read and their buttons pressed in. A button that opens its file in a new window
    opens it here instead (there is no other window to open), and a page's alert or "are you sure?" is passed
    over rather than put up as a box nobody can see."""

    said = Signal(str)                                    # what a page's alert or question said

    def createWindow(self, _kind):  # noqa: N802
        return self

    def javaScriptAlert(self, _origin, message) -> None:  # noqa: N802
        self.said.emit(str(message)[:300])

    def javaScriptConfirm(self, _origin, message) -> bool:  # noqa: N802
        self.said.emit(str(message)[:300])
        return True


class _Ask:
    """A page to be read by the unseen reader (asked from a worker thread, answered on the window's)."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.data: dict | None = None
        self.done = threading.Event()


class WeAreHairyWindow(QMainWindow):
    finished = Signal(str, list)              # (the model's folder, the files written) after each set

    def __init__(self, folder: str, start: str = "", tags=None, parent=None) -> None:
        super().__init__(parent)
        self.folder = folder
        self.tags = tags
        self.running = False                  # (MainWindow.busy_windows: Quit asks)
        self.stopping = False
        self.closed = False
        self.refs: list[W.SetRef] = []        # the sets the page in the browser lists
        self.loading = False
        self.page_kind = ""                   # "model" · "set" · "" — what the page in the browser is
        self._shown: tuple = ()               # what the list is showing (so it's rebuilt only on a change)
        self.model = ""                       # the model's name, as her folder is called
        self.listing_next = ""
        self.here: W.SetPage | None = None    # the page in the browser, when it's a set's own
        self.last_page: dict | None = None
        self.records: dict[str, W.Record] = {}
        self._asking: _Ask | None = None
        self._read_lock = threading.Lock()
        self._start_gate = threading.Lock()
        self._last_read = 0.0
        self._exif_lock = threading.Lock()
        self.bridge = _Bridge()
        self.bridge.call.connect(lambda fn, arg: fn(arg))
        self.setWindowTitle("Download from WeAreHairy")
        self.resize(1320, 860)

        central = QWidget()
        self.setCentralWidget(central)
        v = QVBoxLayout(central)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(6)
        top = QHBoxLayout()
        self.back_btn = QPushButton("‹")
        self.back_btn.setFixedWidth(34)
        self.back_btn.setToolTip("Back")
        self.reload_btn = QPushButton("↻")
        self.reload_btn.setFixedWidth(34)
        self.reload_btn.setToolTip("Reload")
        self.address = QLineEdit()
        self.address.setPlaceholderText(f"A model's address or name — {W.START}models/mia-sanders")
        self.address.setClearButtonEnabled(True)
        self.address.returnPressed.connect(self.open_address)
        self.open_btn = QPushButton("Open")
        self.open_btn.clicked.connect(self.open_address)
        for w in (self.back_btn, self.reload_btn):
            top.addWidget(w)
        top.addWidget(self.address, 1)
        top.addWidget(self.open_btn)
        v.addLayout(top)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.view = QWebEngineView()
        self.view.setPage(QWebEnginePage(profile(), self.view))
        self.reader = _Reader(profile(), self)             # sets' pages are read here, and their buttons pressed
        # …in a view of its own, shown small while a run is on. A page nobody can see is treated by the browser
        # as a background tab — its timers slowed, its animation frames never run — and a press made by script
        # isn't a person's press; a site's own "build my zip" button may depend on both. Shown, and pressed
        # with a real click, the working page behaves exactly as the one on the left would.
        self.reader_view = QWebEngineView()
        self.reader_view.setPage(self.reader)
        self.reader_view.setZoomFactor(READER_ZOOM)
        self.reader_view.setFixedHeight(190)
        self.reader_view.setToolTip("The page being worked on — the set whose download button is being pressed")
        self.reader_view.hide()
        self.reader.said.connect(lambda text: self._log(f"  The site said: “{text}”"))
        self.reader.loadFinished.connect(self._reader_loaded)
        split.addWidget(self.view)
        side = QWidget()
        sv = QVBoxLayout(side)
        sv.setContentsMargins(8, 0, 0, 0)
        sv.setSpacing(6)
        self.headline = QLabel("Sign in to WeAreHairy in the browser, then open a model's page.")
        self.headline.setWordWrap(True)
        self.headline.setObjectName("SheetTitle")
        sv.addWidget(self.headline)
        self.where = QLabel(f"Into: {folder}")
        self.where.setObjectName("SheetSub")
        self.where.setWordWrap(True)
        sv.addWidget(self.where)
        self.page_btn = QPushButton("Download This Photo Set")
        self.page_btn.setToolTip("The photo set or movie the browser is showing")
        self.page_btn.clicked.connect(self.download_this)
        self.page_btn.setEnabled(False)
        sv.addWidget(self.page_btn)
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setWordWrap(True)
        self.list.setToolTip("The photo sets and movies this page lists — double-click one to open it")
        self.list.itemDoubleClicked.connect(lambda it: self.view.load(QUrl(it.data(KEY + 1))))
        self.list.itemSelectionChanged.connect(self._buttons)
        frow = QHBoxLayout()
        self.photos_box = QCheckBox("Photo sets")
        self.movies_box = QCheckBox("Movies")
        for box in (self.photos_box, self.movies_box):
            box.setChecked(True)
            box.setToolTip("What the list shows — and what Download All takes")
            frow.addWidget(box)
        frow.addStretch(1)
        sv.addLayout(frow)
        sv.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.sel_btn = QPushButton("Download Selected")
        self.sel_btn.clicked.connect(self.download_selected)
        self.all_btn = QPushButton("Download All")
        self.all_btn.setObjectName("Primary")
        self.all_btn.setToolTip("Every photo set and movie of this model — the listing's further pages too")
        self.all_btn.clicked.connect(self.download_all)
        row.addWidget(self.sel_btn)
        row.addWidget(self.all_btn)
        sv.addLayout(row)
        self.progress = QLabel("")
        self.progress.setObjectName("SheetSub")
        self.progress.setWordWrap(True)
        sv.addWidget(self.progress)
        prow = QHBoxLayout()
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop)
        self.stop_btn.setVisible(False)
        prow.addWidget(self.bar, 1)
        prow.addWidget(self.stop_btn)
        sv.addLayout(prow)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(800)
        self.log.setFixedHeight(150)
        sv.addWidget(self.reader_view)
        sv.addWidget(self.log)
        lrow = QHBoxLayout()
        self.report_btn = QPushButton("Save Page Report…")
        self.report_btn.setToolTip("What this page was seen to hold, as a file — for when a page lists nothing "
                                   "or a set reads as empty")
        self.report_btn.clicked.connect(self.save_report)
        self.folder_btn = QPushButton("Show Folder")
        self.folder_btn.clicked.connect(self._show_folder)
        lrow.addWidget(self.report_btn)
        lrow.addStretch(1)
        lrow.addWidget(self.folder_btn)
        sv.addLayout(lrow)
        split.addWidget(side)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)
        split.setSizes([900, 400])
        v.addWidget(split, 1)

        self.back_btn.clicked.connect(self.view.back)
        self.reload_btn.clicked.connect(self.view.reload)
        self.view.urlChanged.connect(lambda url: self.address.setText(url.toString()))
        self.view.loadStarted.connect(self._leaving)
        self.view.loadFinished.connect(self._arrived)
        for box in (self.photos_box, self.movies_box):
            box.toggled.connect(lambda _on: self._fill(force=True))
        self.watch = QTimer(self)                          # the page may change without loading (more results,
        self.watch.setInterval(WATCH_MS)                   # a filter): it's read again, and the list follows
        self.watch.timeout.connect(lambda: None if (self.loading or self.running) else self.read_page())
        self.watch.start()
        self._buttons()
        self.view.load(QUrl(W.model_address(start) or W.START))

    # ------------------------------------------------------------------ saying things
    def _log(self, line: str) -> None:
        self.log.appendPlainText(line)

    def _say(self, line: str) -> None:
        self.progress.setText(line)

    def _show_folder(self) -> None:
        target = str(W.model_folder(self.folder, self.model)) if self.model else self.folder
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(target if os.path.isdir(target) else self.folder))

    # ------------------------------------------------------------------ the page in the browser
    def open_address(self) -> None:
        text = self.address.text().strip()
        url = W.model_address(text)
        if not url:
            self._say("That isn't a WeAreHairy address — paste a model's page, or type her name.")
            return
        self.view.load(QUrl(url))

    def read_page(self) -> None:
        """What the page in the browser holds: the sets it lists, and — on a set's own page — that set."""
        if self.closed:
            return
        self.view.page().runJavaScript(W.HARVEST_JS, 0, self._page_read)

    def _leaving(self) -> None:
        """The browser is leaving the page: what was listed from it is gone at once — the list is never a mix of
        the last page and this one."""
        self.loading = True
        if self.running:
            return
        self.refs, self.here, self.listing_next, self.page_kind = [], None, "", ""
        self._fill(force=True)
        self.headline.setText("Reading the page…")

    def _arrived(self, _ok: bool) -> None:
        self.loading = False
        QTimer.singleShot(SETTLE_MS, self.read_page)

    def _page_read(self, raw) -> None:
        if self.closed or self.loading:
            return
        try:
            page = json.loads(raw) if raw else None
        except ValueError:
            page = None
        if page is not None and page.get("url") != self.view.url().toString() and \
                W.bare(page.get("url") or "") != W.bare(self.view.url().toString()):
            return                                         # (an answer about a page already left)
        self.last_page = page
        if self.running:
            return                                         # (the list stays as it was while a run goes through it)
        if not page or not W.on_site(page.get("url") or ""):
            self.refs, self.here, self.listing_next, self.page_kind = [], None, "", ""
            self._fill()
            return
        self.page_kind = W.where(page["url"])[0]
        slug, name, refs = W.read_listing(page)
        sp = W.read_set(page, name)
        self.here = sp if sp.kind and (self.page_kind == "set" or not refs) else None
        if self.here is not None and self.page_kind == "set":
            # a set's own page: the list is that one set (its "More from…" tiles are other sets, not this page's)
            refs = [W.SetRef(sp.url, sp.title, sp.kind, "", sp.posted, model=sp.model)]
            name = sp.model or name
        self.refs = refs
        self.listing_next = page.get("next") or ""
        self.model = name or (refs[0].model if refs else "")
        self._fill()

    def record(self, model: str) -> W.Record:
        key = str(W.model_folder(self.folder, model))
        if key not in self.records:
            self.records[key] = W.Record(key)
        return self.records[key]

    def shown_refs(self) -> list[W.SetRef]:
        """The page's sets that the Photo sets / Movies boxes let through."""
        return [r for r in self.refs if (r.kind != "movie" and self.photos_box.isChecked())
                or (r.kind == "movie" and self.movies_box.isChecked())]

    def _model_of(self, ref: W.SetRef) -> str:
        return ref.model or self.model or "WeAreHairy"

    def _fill(self, force: bool = False) -> None:
        """The list made to say what the page holds — rebuilt only when that has changed, so a selection isn't
        lost to the next look at an unchanged page."""
        refs = self.shown_refs()
        rows = []
        for ref in refs:
            done = self.record(self._model_of(ref)).done(ref.key)
            kind = {"movie": "Movie", "photos": "Photo set"}.get(ref.kind, "Set")
            bits = [kind] + ([ref.count] if ref.count else []) + ([W.utc(ref.posted)] if ref.posted else []) + \
                ([ref.model] if self.page_kind not in ("model", "set") and ref.model else []) + \
                (["✓ here"] if done else [])
            rows.append((ref.key, ref.url, f"{ref.title}\n{' · '.join(bits)}", done))
        shown = tuple(rows)
        if force or shown != self._shown:
            self._shown = shown
            picked = {it.data(KEY) for it in self.list.selectedItems()}
            self.list.blockSignals(True)
            self.list.clear()
            for key, url, text, _done in rows:
                it = QListWidgetItem(text)
                it.setData(KEY, key)
                it.setData(KEY + 1, url)
                it.setToolTip(url)
                self.list.addItem(it)
                if key in picked or (self.page_kind == "set" and len(rows) == 1):
                    it.setSelected(True)
            self.list.blockSignals(False)
        have = sum(1 for r in rows if r[3])
        photos = sum(1 for r in refs if r.kind != "movie")
        if self.page_kind == "set" and self.here is not None:
            self.headline.setText(f"{self.here.title} — {self.here.model}")
        elif refs or self.refs:
            what = f"{photos:,} photo set{'s' if photos != 1 else ''}, {len(refs) - photos:,} movie" \
                   f"{'s' if len(refs) - photos != 1 else ''}"
            who = self.model if self.page_kind == "model" else "On this page"
            self.headline.setText(f"{who} — {what}" + (f", {have:,} already here" if have else ""))
        elif self.loading:
            self.headline.setText("Reading the page…")
        else:
            self.headline.setText("Sign in to WeAreHairy in the browser, then open a model's page.")
        if self.model and self.page_kind in ("model", "set"):
            self.where.setText(f"Into: {W.model_folder(self.folder, self.model)}")
        else:
            self.where.setText(f"Into: {self.folder}")
        self._buttons()

    def _buttons(self) -> None:
        idle = not self.running
        picked = len(self.list.selectedItems())
        self.sel_btn.setText(f"Download {picked:,} Selected" if picked else "Download Selected")
        self.sel_btn.setEnabled(idle and picked > 0)
        self.all_btn.setEnabled(idle and bool(self.shown_refs()))
        sp = self.here
        self.page_btn.setEnabled(idle and sp is not None)
        self.page_btn.setText("Download This Movie" if sp is not None and sp.kind == "movie"
                              else "Download This Photo Set")
        self.stop_btn.setVisible(self.running)
        self.bar.setVisible(self.running)
        self.reader_view.setVisible(self.running)

    def save_report(self) -> None:
        if not self.last_page:
            self._say("There's no page to report yet.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save Page Report", str(Path.home() / "Desktop" /
                                                                             "wearehairy-page-report.json"),
                                              "JSON (*.json)")
        if not path:
            return
        doc = {"app": app_identity.APP_NAME, "page": self.last_page,
               "read_as": {"model": self.model, "sets": [vars(r) for r in self.refs],
                           "this": vars(self.here) if self.here is not None else None},
               # the last set whose page gave nothing to download — whatever page the browser is on now
               "failed_set_page": getattr(self, "last_failed", None)}
        try:
            Path(path).write_text(json.dumps(doc, indent=1, default=str), encoding="utf-8")
            self._say(f"Saved {os.path.basename(path)} — it holds this page's links and pictures' addresses "
                      "(nothing of your account).")
        except OSError as e:
            self._say(f"Couldn't save the report: {e}")

    # ------------------------------------------------------------------ reading a page out of sight
    def _begin_read(self, ask: _Ask) -> None:
        if self.closed:
            ask.done.set()
            return
        self._asking = ask
        self.reader.load(QUrl(ask.url))

    def _reader_loaded(self, ok: bool) -> None:
        ask = self._asking
        if ask is None:
            return
        if not ok:                                         # not a page (a file's address, a dead link): the reader
            self._give_up_read(ask)                        # is still on the page before it — which isn't the answer
            return
        QTimer.singleShot(SETTLE_MS, lambda: self._reader_harvest(ask))

    def _reader_harvest(self, ask: _Ask) -> None:
        if self._asking is ask and not self.closed:
            self.reader.runJavaScript(W.HARVEST_JS, 0, lambda raw: self._reader_got(ask, raw))

    def _reader_got(self, ask: _Ask, raw) -> None:
        if self._asking is ask:
            self._asking = None
        try:
            ask.data = json.loads(raw) if raw else None
        except ValueError:
            ask.data = None
        ask.done.set()

    def _reharvest(self) -> dict | None:
        """The page the reader is on, read again without loading it again (a worker thread)."""
        ask = _Ask("")
        self.bridge.call.emit(lambda a: self.reader.runJavaScript(
            W.HARVEST_JS, 0, lambda raw: self._reader_got(a, raw)), ask)
        end = time.monotonic() + 15
        while not ask.done.wait(0.25):
            if self.closed or self.stopping or time.monotonic() > end:
                return None
        return ask.data

    def _keep_failed(self, page: dict) -> None:
        """A set's page that gave nothing to press: kept — for Save Page Report…, and written beside the app's
        logs straight away, so the report of the page that failed doesn't depend on finding that page again."""
        self.last_failed = page
        try:
            where = Path(app_identity.logs())
            where.mkdir(parents=True, exist_ok=True)
            path = where / "wearehairy-failed-page.json"
            path.write_text(json.dumps({"app": app_identity.APP_NAME, "failed_set_page": page}, indent=1,
                                       default=str), encoding="utf-8")
            self.failed_report = str(path)
            self._log(f"  (what that page held was saved: {path})")
        except OSError:
            self.failed_report = ""

    def _give_up_read(self, ask: _Ask) -> None:
        if self._asking is ask:
            self._asking = None
        ask.done.set()

    def _read(self, url: str) -> dict | None:
        """A page's facts (worker threads). One at a time, and no faster than one every PAGE_GAP seconds."""
        with self._read_lock:
            wait = self._last_read + PAGE_GAP - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            if self.closed or self.stopping:
                return None
            self._last_read = time.monotonic()
            ask = _Ask(url)
            self.bridge.call.emit(self._begin_read, ask)
            end = time.monotonic() + READ_S
            while not ask.done.wait(0.25):
                if self.closed or self.stopping or time.monotonic() > end:
                    self.bridge.call.emit(self._give_up_read, ask)
                    return None
            return ask.data

    # ------------------------------------------------------------------ fetching a file through the browser
    def _begin_download(self, job) -> None:
        if self.closed:
            job.why = "the window was closed"
            job.done.set()
            return
        _WAITING.append(job)
        self.view.page().download(QUrl(job.url), job.name)

    def _cancel_download(self, job) -> None:
        if job in _WAITING:
            _WAITING.remove(job)
        if job.request is not None and not job.request.isFinished():
            job.request.cancel()
        job.why = job.why or "stopped"
        job.done.set()

    def _fetch(self, url: str, folder: str, name: str) -> tuple[str | None, str]:
        """`url` into `folder` under `name`, by the browser's own download → (path, "") or (None, why)."""
        if self.closed or self.stopping:
            return None, "stopped"
        job = fx._Job(url, folder, name, owner=self)
        with self._start_gate:                             # one download is *begun* at a time (see _on_download)
            self.bridge.call.emit(self._begin_download, job)
            asked = time.monotonic()
            while not job.started and not job.done.is_set():
                if self.closed or self.stopping or time.monotonic() - asked > fx.NO_START_S:
                    self.bridge.call.emit(self._cancel_download, job)
                    job.done.wait(10)
                    return None, "stopped" if (self.closed or self.stopping) else "the browser didn't download it"
                time.sleep(0.05)
        while not job.done.wait(0.5):
            if self.closed or self.stopping or time.monotonic() - job.moved > fx.STALL_S:
                self.bridge.call.emit(self._cancel_download, job)
                job.done.wait(10)
                return None, "stopped" if (self.closed or self.stopping) else "the download stalled"
        if not job.path:
            return None, job.why or "it couldn't be downloaded"
        wrong = W.looks_whole(job.path)
        if wrong:
            try:
                os.remove(job.path)
            except OSError:
                pass
            return None, wrong
        return job.path, ""

    # ------------------------------------------------------------------ the three buttons
    def download_all(self) -> None:
        """Everything listed. On a model's page that means all of hers: the listing's further pages are
        followed. On any other page it's what that page shows, and no further."""
        listing = self.view.url().toString() if self.page_kind == "model" else ""
        self._start(self.shown_refs(), self.model, follow=listing)

    def download_selected(self) -> None:
        keys = {it.data(KEY) for it in self.list.selectedItems()}
        self._start([r for r in self.shown_refs() if r.key in keys], self.model, again=True)

    def download_this(self) -> None:
        sp = self.here
        if sp is None:
            return
        model = sp.model or self.model or "WeAreHairy"
        self._start([W.SetRef(sp.url, sp.title, sp.kind, "", sp.posted, model=model)], model, again=True)

    def _start(self, refs: list[W.SetRef], model: str, follow: str = "", again: bool = False) -> None:
        """`again`: these were asked for by name (Selected, This Set) — a set taken before is gone through again
        and whatever of it isn't in its folder is fetched. Download All skips the sets it has taken."""
        if self.running or not refs:
            return
        refs = list(refs)
        self.running, self.stopping = True, False
        self.bar.setRange(0, 0)
        self.log.clear()                                   # (each run's own account, not every run's)
        self._buttons()
        self._say("Starting…")
        want = (self.photos_box.isChecked(), self.movies_box.isChecked())
        self._wanted = lambda r: (r.kind != "movie" and want[0]) or (r.kind == "movie" and want[1])
        tool_path = sc.find_exiftool()
        if not tool_path:
            self._log("ExifTool isn't installed (brew install exiftool): photos without a date of their own get "
                      "the posting date as their file date only, not written inside.")
        threading.Thread(target=self._run, args=(refs, model or "WeAreHairy", follow, tool_path, again),
                         name="wearehairy", daemon=True).start()

    def stop(self) -> None:
        self.stopping = True
        self._say("Stopping — what's been downloaded is kept.")

    # ------------------------------------------------------------------ a run (its own thread)
    def _run(self, refs: list[W.SetRef], model: str, follow: str, tool_path, again: bool = False) -> None:
        emit = self.bridge.call.emit
        tool = sc.ExifSession(tool_path) if tool_path else None
        totals = {"sets": 0, "files": 0, "skipped": 0, "failed": 0, "streams": 0}
        try:
            seen = {r.key for r in refs}
            pages = 0
            page = self._read(follow) if follow else None   # the model's listing, from its first page
            while page and not (self.stopping or self.closed) and pages < W.MOST_PAGES:
                pages += 1
                _slug, _name, more = W.read_listing(page)
                fresh = [r for r in more if r.key not in seen and self._wanted(r)]
                if pages > 1 and not fresh:
                    break                                   # a page with nothing new: the end
                seen.update(r.key for r in fresh)
                refs.extend(fresh)
                nxt = page.get("next") or ""
                emit(self._say, f"Listing {model}'s sets — {len(refs):,} so far…")
                if nxt and W.bare(nxt) != W.bare(page.get("url") or ""):
                    page = self._read(nxt)
                elif page.get("pager"):
                    page = self._press_next()                # a pager that isn't links: its own Next, pressed
                else:
                    break
            emit(lambda n: (self.bar.setRange(0, n), self.bar.setValue(0)), len(refs))
            for i, ref in enumerate(refs):
                if self.stopping or self.closed:
                    break
                whose = ref.model or model
                rec = self.record(whose)
                if rec.done(ref.key) and not again:
                    totals["skipped"] += 1
                else:
                    emit(self._say, f"{i + 1:,} of {len(refs):,} — {ref.title}")
                    self._take(ref, whose, rec, tool, totals, again)
                emit(self.bar.setValue, i + 1)
        except Exception as e:  # noqa: BLE001 — whatever went wrong is said; the window is never left "running"
            emit(self._log, f"The run stopped: {e or type(e).__name__}")
        finally:
            if tool is not None:
                tool.close()
            emit(self._finished, (model, totals))

    def _finished(self, got) -> None:
        model, t = got
        self.running = False
        bits = [f"{t['files']:,} file{'s' if t['files'] != 1 else ''} from {t['sets']:,} set{'s' if t['sets'] != 1 else ''}"]
        if t["skipped"]:
            bits.append(f"{t['skipped']:,} already here")
        if t["failed"]:
            bits.append(f"{t['failed']:,} couldn't be downloaded (see below)")
        if t["streams"]:
            bits.append(f"{t['streams']:,} only streamed by the site — left")
        self._say(("Stopped — " if self.stopping else "Done — ") + ", ".join(bits) + ".")
        self.stopping = False
        self.records.clear()                               # (read again: they were just written)
        if not self.closed:
            self._fill(force=True)
            self.read_page()                                # (and the page as it is now, not as it was at the start)

    def _dated(self, path: str, posted: float, tool) -> None:
        with self._exif_lock:
            try:
                sc.apply_date(path, posted, tool)          # its own date kept; else the posting date
            except Exception:  # noqa: BLE001 — a date that couldn't be written doesn't lose the file
                pass

    def _take(self, ref: W.SetRef, model: str, rec: W.Record, tool, totals: dict, again: bool = False) -> None:
        """One set or movie: read its page (and its Super Hi-Res version, and its further pages), download, file."""
        emit = self.bridge.call.emit
        page = self._read(ref.url)
        if not page:
            if not (self.stopping or self.closed):
                totals["failed"] += 1
                emit(self._log, f"✗ {ref.title}: its page couldn't be read")
            return
        sp = W.read_set(page, model)
        tries = 0
        while sp.site and not (sp.zip_buttons or sp.movie_buttons or sp.photos or sp.videos) and tries < 3 \
                and not (self.stopping or self.closed):
            tries += 1                                     # a page that draws its buttons after it has loaded:
            time.sleep(1.5)                                # looked at again, a few times, before giving up on it
            again_page = self._reharvest()
            if again_page:
                page, sp = again_page, W.read_set(again_page, model)
        if sp.site:
            if not (sp.zip_buttons or sp.movie_buttons or sp.photos or sp.videos):
                emit(self._keep_failed, page)              # what that page held, kept for a report
            self._take_site(ref, model, rec, tool, totals, again, sp)
            return
        title = sp.title or ref.title or "Untitled"
        posted = sp.posted or ref.posted
        size_words = ""
        words, size_url, size_rank = W.best_size(sp.sizes)
        if size_url and size_rank >= 4 and W.bare(size_url) != W.bare(ref.url):
            bigger = self._read(size_url)                  # the set again, at its largest size
            if bigger:
                big = W.read_set(bigger, model)
                if big.photos or big.zips:
                    sp.photos, sp.next = big.photos, big.next
                    sp.zips = big.zips or sp.zips
                    sp.videos = sp.videos or big.videos
                    size_words = words
        totals["streams"] += sp.streams
        zwords, zip_url, zip_rank = W.best_size(sp.zips)
        # The zip is taken when it's the largest thing on offer: named Super Hi-Res, or at least as large as the
        # page that was read (a "Medium" zip beside a Super Hi-Res page is left for the page's photos).
        use_zip = bool(zip_url) and (zip_rank >= 5 or zip_rank >= size_rank)
        if not use_zip:
            seen_pages, nxt = {W.bare(sp.url)}, sp.next
            while nxt and W.bare(nxt) not in seen_pages and len(seen_pages) < W.MOST_PAGES and \
                    not (self.stopping or self.closed):
                seen_pages.add(W.bare(nxt))
                more = self._read(nxt)
                if not more:
                    break
                mp = W.read_set(more, model)
                fresh = [p for p in mp.photos if p not in sp.photos]
                if not fresh:
                    break
                sp.photos.extend(fresh)
                nxt = mp.next
        if not (sp.photos or sp.zips or sp.videos):
            totals["failed"] += 1
            emit(self._log, f"✗ {title}: nothing to download was found on its page" +
                 (" (the site only streams it)" if sp.streams else " — are you signed in? (Save Page Report… shows "
                                                                   "what the page held)"))
            return
        movie = sp.kind == "movie"
        tmp = tempfile.mkdtemp(prefix="wearehairy-")
        placed: list[str] = []
        failed: list[str] = []
        lock = threading.Lock()
        try:
            folder = W.set_folder(self.folder, model, title)
            before = set() if again else set(rec.files(ref.key))     # (names taken before — even if deleted since)
            if not movie:
                if use_zip:
                    emit(self._say, f"{title} — downloading its {zwords.strip().split('  ')[0][:40] or 'zip'}…")
                    got, why = self._fetch(zip_url, tmp, "set.zip")
                    if got:
                        inner = os.path.join(tmp, "unpacked")
                        os.makedirs(inner, exist_ok=True)
                        what = W.kind_of_file(got)
                        try:
                            if what in ("image", "video"):  # a "download" link that was one file, not a zip
                                ext = {"image": ".jpg", "video": ".mp4"}[what]
                                single = os.path.join(inner, W.file_name(zip_url, W.clean(title) + ext))
                                os.replace(got, single)
                                files = [single]
                            else:
                                files = W.unpack(got, inner)
                        except (OSError, ValueError, W.zipfile.BadZipFile) as e:
                            files, why = [], f"the zip couldn't be opened ({e})"
                        for f in files:
                            name = os.path.basename(f)
                            if name in before or (folder / name).exists():
                                continue
                            self._dated(f, posted, tool)
                            dest = social.place(f, folder, name)
                            if dest:
                                placed.append(str(dest))
                        if files:
                            size_words = size_words or zwords
                        else:
                            use_zip = False                 # an empty or broken zip: the pictures one by one
                            emit(self._log, f"  {title}: {why or 'the zip held no pictures'} — taking the photos singly")
                    else:
                        use_zip = False
                        emit(self._log, f"  {title}: the zip didn't come ({why}) — taking the photos singly")
                if not use_zip:
                    names: dict[str, str] = {}
                    used: set[str] = set()
                    for n, url in enumerate(sp.photos, 1):
                        name = W.file_name(url, f"{n:03d}{W.ext_of(url) or '.jpg'}")
                        if name.lower() in used:
                            stem, e = os.path.splitext(name)
                            name = f"{stem} {n}{e}"
                        used.add(name.lower())
                        names[url] = name
                    todo = [u for u in sp.photos if names[u] not in before and not (folder / names[u]).exists()]
                    done = [0]

                    def one(url: str) -> None:
                        if self.stopping or self.closed:
                            return
                        name = names[url]
                        got, why = self._fetch(url, tmp, name)
                        if got:
                            self._dated(got, posted, tool)
                            dest = social.place(got, folder, name)
                            with lock:
                                if dest:
                                    placed.append(str(dest))
                        elif why != "stopped":
                            with lock:
                                failed.append(f"{name}: {why}")
                        with lock:
                            done[0] += 1
                            d = done[0]
                        emit(self._say, f"{title} — {d:,} of {len(todo):,} photos")
                    with ThreadPoolExecutor(max_workers=LANES) as pool:
                        list(pool.map(one, todo))
            vwords, video_url = W.best_video(sp.videos)
            if video_url:
                ext = W.ext_of(video_url) or ".mp4"
                dest = W.movie_path(self.folder, model, title, ext) if movie else folder / (W.clean(title) + ext)
                if dest.name not in before and not dest.exists():
                    emit(self._say, f"{title} — downloading the movie…")
                    got, why = self._fetch(video_url, tmp, "movie" + ext)
                    if got:
                        self._dated(got, posted, tool)
                        put = social.place(got, dest.parent, dest.name)
                        if put:
                            placed.append(str(put))
                    elif why != "stopped":
                        failed.append(f"{dest.name}: {why}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        stopped = self.stopping or self.closed
        complete = not failed and not stopped
        names = [os.path.basename(p) for p in placed]
        try:
            if placed or complete:
                rec.note(ref.key, title, sp.kind, posted, names, complete,
                         folder=MOVIES_OR(folder, movie, self.folder, model), size=size_words.strip()[:40])
        except OSError as e:
            emit(self._log, f"  {title}: the record couldn't be saved ({e})")
        totals["files"] += len(placed)
        totals["failed"] += len(failed)
        totals["sets"] += 1 if placed else 0
        line = f"{'✓' if complete else '…'} {title}: {len(placed):,} file{'s' if len(placed) != 1 else ''}"
        if size_words.strip():
            line += f" ({size_words.strip()[:30]})"
        if failed:
            line += f"; {len(failed):,} failed — {failed[0]}"
        emit(self._log, line)
        if placed:
            emit(self._placed, (str(W.model_folder(self.folder, model)), placed))

    # ------------------------------------------------------------------ the site's own layout: its buttons, pressed
    def _press_next(self) -> dict | None:
        """The listing in the reader turned to its next page by its own pager, and read (a worker thread)."""
        ask = _Ask("")
        self.bridge.call.emit(self._begin_next, ask)
        end = time.monotonic() + READ_S
        while not ask.done.wait(0.25):
            if self.closed or self.stopping or time.monotonic() > end:
                return None
        return ask.data

    def _begin_next(self, ask: _Ask) -> None:
        def pressed(said) -> None:
            if said != "clicked" or self.closed:
                ask.done.set()
                return
            QTimer.singleShot(SETTLE_MS + 1200, lambda: self.reader.runJavaScript(
                W.HARVEST_JS, 0, lambda raw: self._reader_got(ask, raw)))
        self.reader.runJavaScript(W.NEXT_JS, 0, pressed)

    def _begin_click(self, got) -> None:
        job, n = got
        if self.closed:
            job.why = "the window was closed"
            job.done.set()
            return
        _WAITING.append(job)
        job.seen = {}

        def scripted(_=None) -> None:                       # the fallback: the button's own click(), by script
            def pressed(said) -> None:
                if said != "clicked" and not job.started:
                    job.why = "its button wasn't on the page any more"
                    self._cancel_download(job)
            self.reader.runJavaScript(W.click_js(n), 0, pressed)

        def check(_=None) -> None:
            if job.started or job.done.is_set() or self.closed:
                return

            def heard(raw) -> None:
                try:
                    got = json.loads(raw) if raw else {}
                except ValueError:
                    got = {}
                if not got.get("clicked") and not job.started and not job.done.is_set():
                    scripted()                               # (the real click didn't land on it)
            self.reader.runJavaScript(W.READY_JS, 0, heard)

        def spotted(raw) -> None:
            if job.started or job.done.is_set() or self.closed:
                return
            try:
                spot = json.loads(raw) if raw else None
            except ValueError:
                spot = None
            target = self.reader_view.focusProxy() or self.reader_view
            if not spot or not self.reader_view.isVisible() or not (0 <= spot["x"] <= spot["vw"] and 0 <= spot["y"] <= spot["vh"]):
                scripted()
                return
            zoom = self.reader_view.zoomFactor() or 1.0
            at = QPointF(spot["x"] * zoom, spot["y"] * zoom)
            where = QPointF(target.mapToGlobal(at.toPoint()))
            for kind, held in ((QEvent.Type.MouseMove, Qt.MouseButton.NoButton),
                               (QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton),
                               (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
                button = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else Qt.MouseButton.LeftButton
                QApplication.sendEvent(target, QMouseEvent(kind, at, where, button, held,
                                                           Qt.KeyboardModifier.NoModifier))
            QTimer.singleShot(900, check)

        def watching(_=None) -> None:
            QTimer.singleShot(350, lambda: self.reader.runJavaScript(W.spot_js(n), 0, spotted))
        self.reader.runJavaScript(W.WATCH_JS, 0, watching)

    def _look_for_file(self, job) -> None:
        """A button was pressed and no download has begun: has the page put up a link to the finished file — or
        been sent to the Join page?"""
        if job.started or job.done.is_set() or self.closed:
            return

        def seen(raw) -> None:
            if job.started or job.done.is_set():
                return
            try:
                got = json.loads(raw) if raw else {}
            except ValueError:
                got = {}
            job.seen = got
            at = QUrl(got.get("at") or "").path().rstrip("/").lower()
            file = got.get("file") or W.file_named(got)    # a link the page put up, or a file its answer named
            if at.endswith(("/join", "/login", "/signup")):
                job.why = "the site sent the download to its Join page — sign in in the browser first"
                self._cancel_download(job)
            elif file and file not in getattr(job, "tried", ()):
                job.tried = (*getattr(job, "tried", ()), file)
                self.reader.download(QUrl(file), job.name)
        self.reader.runJavaScript(W.READY_JS, 0, seen)

    def _click_fetch(self, n: int, folder: str, name: str, start_s: float,
                     waiting: str = "") -> tuple[str | None, str, str]:
        """The reader page's button `n` pressed, and the download the site then starts taken into `folder` →
        (path, "", the name the site gave it) or (None, why, ""). `waiting`: what to say while it's awaited."""
        if self.closed or self.stopping:
            return None, "stopped", ""
        job = fx._Job(f"button:{n}", folder, name, owner=self)
        with self._start_gate:
            self.bridge.call.emit(self._begin_click, (job, n))
            asked = looked = told = time.monotonic()
            while not job.started and not job.done.is_set():
                now = time.monotonic()
                if self.closed or self.stopping or now - asked > start_s:
                    self.bridge.call.emit(self._cancel_download, job)
                    job.done.wait(10)
                    if self.closed or self.stopping:
                        return None, "stopped", ""
                    seen = getattr(job, "seen", {}) or {}
                    page = self._reharvest() or {}          # the page as it stands, with what happened on it
                    page["after_press"] = {**seen, "net": [
                        {**hit, "url": (hit.get("url") or "").split("?", 1)[0]} for hit in seen.get("net") or []]}
                    self.bridge.call.emit(self._keep_failed, page)
                    said = W.what_happened(seen)
                    return None, "the site didn't start a download after its button was pressed" + \
                        (f" ({said})" if said else ""), ""
                if now - looked > 4:
                    looked = now
                    self.bridge.call.emit(self._look_for_file, job)
                if waiting and now - told > 5:
                    told = now
                    self.bridge.call.emit(self._say, f"{waiting} — {int(now - asked)} s (the site builds it when "
                                                     "asked; this can take a few minutes)")
                time.sleep(0.1)
        while not job.done.wait(0.5):
            if self.closed or self.stopping or time.monotonic() - job.moved > fx.STALL_S:
                self.bridge.call.emit(self._cancel_download, job)
                job.done.wait(10)
                return None, "stopped" if (self.closed or self.stopping) else "the download stalled", ""
        if not job.path:
            return None, job.why or "it couldn't be downloaded", ""
        wrong = W.looks_whole(job.path)
        if wrong:
            try:
                os.remove(job.path)
            except OSError:
                pass
            return None, wrong, ""
        return job.path, "", getattr(job, "suggested", "") or ""

    def _take_site(self, ref: W.SetRef, model: str, rec: W.Record, tool, totals: dict, again: bool,
                   sp: W.SetPage) -> None:
        """A set or movie whose page was read by the site's own layout: the page is in the reader — its largest
        zip button (Super Hi-Res) or movie download is pressed there, and what comes down is filed."""
        emit = self.bridge.call.emit
        title = sp.title or ref.title or "Untitled"
        posted = sp.posted or ref.posted
        movie = (sp.kind or ref.kind) == "movie"
        totals["streams"] += sp.streams
        if sp.locked:
            totals["failed"] += 1
            emit(self._log, f"✗ {title}: its download buttons lead to the Join page — sign in to WeAreHairy in the "
                            "browser on the left, then try again")
            return
        tmp = tempfile.mkdtemp(prefix="wearehairy-")
        placed: list[str] = []
        why, size_words = "", ""
        try:
            before = set() if again else set(rec.files(ref.key))
            if movie:
                words, n = W.best_button(sp.movie_buttons, movie=True)
                got, said = None, ""
                if n is not None:
                    emit(self._say, f"{title} — downloading the movie ({words.strip()[:40]})…")
                    got, why, said = self._click_fetch(n, tmp, "movie.part", MOVIE_START_S)
                    size_words = words
                elif sp.videos:
                    vwords, url = W.best_video(sp.videos)
                    emit(self._say, f"{title} — downloading the movie…")
                    got, why = self._fetch(url, tmp, "movie.part")
                    said, size_words = W.file_name(url, ""), vwords
                else:
                    why = "no download link was found on its page" + (" (the site only streams it)" if sp.streams else "")
                if got:
                    ext = os.path.splitext(said)[1].lower()
                    ext = ext if ext in W.VIDEO_EXT else ".mp4"
                    dest = W.movie_path(self.folder, model, title, ext)
                    if dest.name in before or dest.exists():
                        why = ""                            # (it's here already)
                    else:
                        self._dated(got, posted, tool)
                        put = social.place(got, dest.parent, dest.name)
                        if put:
                            placed.append(str(put))
            else:
                folder = W.set_folder(self.folder, model, title)
                words, n = W.best_button(sp.zip_buttons)
                files: list[str] = []
                if n is not None:
                    size_words = words
                    emit(self._say, f"{title} — asking the site for its {words.strip()[:40]} zip…")
                    got, why, _said = self._click_fetch(n, tmp, "set.zip", ZIP_START_S,
                                                        waiting=f"{title} — waiting for its {' '.join(words.split())[:30]} zip")
                    if got:
                        inner = os.path.join(tmp, "unpacked")
                        os.makedirs(inner, exist_ok=True)
                        try:
                            if W.kind_of_file(got) == "zip":
                                files = W.unpack(got, inner)
                                why = "" if files else "the zip held no pictures"
                            else:
                                why = "what the site sent wasn't a zip"
                        except (OSError, ValueError, W.zipfile.BadZipFile) as e:
                            why = f"the zip couldn't be opened ({e})"
                elif sp.photos:                             # no zip buttons, but a gallery that links its pictures
                    for i, url in enumerate(sp.photos, 1):
                        if self.stopping or self.closed:
                            break
                        got, w = self._fetch(url, tmp, W.file_name(url, f"{i:03d}.jpg"))
                        if got:
                            files.append(got)
                        else:
                            why = w
                else:
                    why = ("no size buttons were found on its page — press Save Page Report… now (from any page) "
                           "and send that file: it includes this set's page")
                for f in files:
                    name = os.path.basename(f)
                    if name in before or (folder / name).exists():
                        continue
                    self._dated(f, posted, tool)
                    dest = social.place(f, folder, name)
                    if dest:
                        placed.append(str(dest))
                if files:
                    why = ""
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        stopped = self.stopping or self.closed
        complete = not why and not stopped
        try:
            if placed or complete:
                rec.note(ref.key, title, "movie" if movie else "photos", posted,
                         [os.path.basename(p) for p in placed], complete,
                         folder=MOVIES_OR(W.set_folder(self.folder, model, title), movie, self.folder, model),
                         size=size_words.strip()[:40])
        except OSError as e:
            emit(self._log, f"  {title}: the record couldn't be saved ({e})")
        totals["files"] += len(placed)
        totals["sets"] += 1 if placed else 0
        if why and why != "stopped":
            totals["failed"] += 1
            emit(self._log, f"✗ {title}: {why}")
        elif not stopped:
            size = " ".join(size_words.split())[:34]
            emit(self._log, f"✓ {title}: {len(placed):,} file{'s' if len(placed) != 1 else ''}" +
                 (f" ({size})" if size else "") + ("" if placed else " — already here"))
        if placed:
            emit(self._placed, (str(W.model_folder(self.folder, model)), placed))

    def _placed(self, got) -> None:
        folder, files = got
        if self.tags is not None:
            try:
                self.tags.add(files, [W.TAG])
            except OSError as e:
                self._log(f"  The files couldn't be tagged: {e}")
        self.finished.emit(folder, files)

    def closeEvent(self, event) -> None:  # noqa: N802 — Qt override
        self.closed = True
        self.stopping = True
        for job in list(_WAITING):
            if getattr(job, "owner", None) is self:
                self._cancel_download(job)
        if self._asking is not None:
            self._asking.done.set()
        super().closeEvent(event)


def MOVIES_OR(folder: Path, movie: bool, root: str, model: str) -> str:  # noqa: N802
    """The set's folder, as the record keeps it: relative to the model's folder."""
    base = W.model_folder(root, model)
    return W.MOVIES if movie else os.path.relpath(folder, base)


def main() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    folder = sys.argv[1] if len(sys.argv) > 1 else str(Path.home() / "Downloads")
    win = WeAreHairyWindow(folder, sys.argv[2] if len(sys.argv) > 2 else "")
    win.show()
    app.exec()


if __name__ == "__main__":
    main()
