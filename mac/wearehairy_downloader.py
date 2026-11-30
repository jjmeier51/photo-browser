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

**Written without the site to try it on.** If a page lists nothing, or a set reads as empty, **Save Page
Report…** writes what the page was seen to hold — that file is what's needed to put it right.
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

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal  # noqa: E402
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFileDialog, QHBoxLayout, QLabel, QLineEdit,  # noqa: E402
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
        self.reader = QWebEnginePage(profile(), self)     # sets' pages are read here, out of sight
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
        self.view.loadFinished.connect(lambda _ok: QTimer.singleShot(SETTLE_MS, self.read_page))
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

    def _page_read(self, raw) -> None:
        if self.closed:
            return
        try:
            page = json.loads(raw) if raw else None
        except ValueError:
            page = None
        self.last_page = page
        if not page or not W.on_site(page.get("url") or ""):
            self.refs, self.here, self.listing_next = [], None, ""
            self._fill()
            return
        slug, name, refs = W.read_listing(page)
        sp = W.read_set(page, name)
        parts = [s for s in QUrl(page["url"]).path().split("/") if s]
        deep = bool(slug) and len(parts) > 2               # under the model's own page: a set's (or movie's) page
        self.here = sp if (sp.kind and (deep or not refs)) else None
        if self.running:
            self._buttons()
            return                                         # (the list stays as it was while a run goes through it)
        self.refs = refs
        self.listing_next = page.get("next") or ""
        self.model = name or self.model
        self._fill()

    def record(self, model: str) -> W.Record:
        key = str(W.model_folder(self.folder, model))
        if key not in self.records:
            self.records[key] = W.Record(key)
        return self.records[key]

    def _fill(self) -> None:
        self.list.clear()
        rec = self.record(self.model) if self.model else None
        have = 0
        for ref in self.refs:
            done = rec is not None and rec.done(ref.key)
            have += done
            kind = {"movie": "Movie", "photos": "Photos"}.get(ref.kind, "Set")
            bits = [kind] + ([W.utc(ref.posted)] if ref.posted else []) + (["✓ here"] if done else [])
            it = QListWidgetItem(f"{ref.title}\n{' · '.join(bits)}")
            it.setData(KEY, ref.key)
            it.setData(KEY + 1, ref.url)
            it.setToolTip(ref.url)
            self.list.addItem(it)
        if self.refs:
            self.headline.setText(f"{self.model or 'This page'} — {len(self.refs):,} set"
                                  f"{'s' if len(self.refs) != 1 else ''} listed" +
                                  (f", {have:,} already here" if have else ""))
        elif self.here is not None:
            self.headline.setText(self.here.title or "This set")
        else:
            self.headline.setText("Sign in to WeAreHairy in the browser, then open a model's page.")
        if self.model:
            self.where.setText(f"Into: {W.model_folder(self.folder, self.model)}")
        self._buttons()

    def _buttons(self) -> None:
        idle = not self.running
        picked = len(self.list.selectedItems())
        self.sel_btn.setText(f"Download {picked:,} Selected" if picked else "Download Selected")
        self.sel_btn.setEnabled(idle and picked > 0)
        self.all_btn.setEnabled(idle and bool(self.refs))
        sp = self.here
        self.page_btn.setEnabled(idle and sp is not None)
        self.page_btn.setText("Download This Movie" if sp is not None and sp.kind == "movie"
                              else "Download This Photo Set")
        self.stop_btn.setVisible(self.running)
        self.bar.setVisible(self.running)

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
                           "this": vars(self.here) if self.here is not None else None}}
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
        self._start(list(self.refs), self.model, follow=self.listing_next)

    def download_selected(self) -> None:
        keys = {it.data(KEY) for it in self.list.selectedItems()}
        self._start([r for r in self.refs if r.key in keys], self.model, again=True)

    def download_this(self) -> None:
        sp = self.here
        if sp is None:
            return
        model = sp.model or self.model or "WeAreHairy"
        self._start([W.SetRef(sp.url, sp.title, sp.kind, "", sp.posted)], model, again=True)

    def _start(self, refs: list[W.SetRef], model: str, follow: str = "", again: bool = False) -> None:
        """`again`: these were asked for by name (Selected, This Set) — a set taken before is gone through again
        and whatever of it isn't in its folder is fetched. Download All skips the sets it has taken."""
        if self.running or not refs:
            return
        self.running, self.stopping = True, False
        self.bar.setRange(0, 0)
        self._buttons()
        self._say("Starting…")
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
            while follow and not (self.stopping or self.closed) and pages < W.MOST_PAGES:
                pages += 1
                emit(self._say, f"Listing {model}'s sets — page {pages + 1}…")
                page = self._read(follow)
                if not page:
                    break
                _slug, _name, more = W.read_listing(page)
                fresh = [r for r in more if r.key not in seen]
                if not fresh:
                    break
                seen.update(r.key for r in fresh)
                refs.extend(fresh)
                nxt = page.get("next") or ""
                follow = nxt if nxt and W.bare(nxt) != W.bare(follow) else ""
            rec = self.record(model)
            emit(lambda n: (self.bar.setRange(0, n), self.bar.setValue(0)), len(refs))
            for i, ref in enumerate(refs):
                if self.stopping or self.closed:
                    break
                if rec.done(ref.key) and not again:
                    totals["skipped"] += 1
                else:
                    emit(self._say, f"{i + 1:,} of {len(refs):,} — {ref.title}")
                    self._take(ref, model, rec, tool, totals, again)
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
        self.records.pop(str(W.model_folder(self.folder, model)), None)     # (read again: it was just written)
        if not self.closed:
            self._fill()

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
