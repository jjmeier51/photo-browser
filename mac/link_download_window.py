#!/usr/bin/env python3
"""Photo Browser for Mac ▸ Download ▸ "Download from a Link…" — the window (the rest is link_download.py).

    python3 mac/link_download_window.py "/Volumes/SSD/Some Folder" [address …]

Paste any address — or several — and press **Look**: each is worked out (`link_download.what`) and every file
behind it listed with its original name, size and site, ticked. Untick what you don't want, choose whether to
**set a date** (only on files without one of their own, or on every file), and press **Download**: the files
come into the folder the window was opened on, under their own names, byte for byte.

The machinery is the SimpCity downloader's (`simpcity_downloader.SimpCityWindow`, whose methods this window
inherits without its thread-reading side): the same browser profile — so a check answered there, or a login,
counts here too — the same hidden download lanes, the hosts' APIs on worker threads (`filehosts.py`), a host's
own page read in a lane when it must be (gofile always; filester and fileditch; any host that answers with a
check), turbo's player, goonbox's own API (which also gives the picture's original name), pixhost's pages, a
plain request first and Chromium's own download when a server turns that away, and a locked pixeldrain file
shown to the person to press Download on. What's different: every kind of file is listed, nothing is
converted or enlarged, nothing is recorded in a SimpCity record, and files keep their names.

A page that is none of those is read in the window's browser (`link_download.ALL_FILES_JS`): the files it plays,
shows large or links to — and the host, turbo, goonbox and pixhost links on it, each listed in turn (one level:
other pages it links to aren't followed).
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from collections import deque
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from PySide6.QtCore import QDateTime, Qt, QTimer, QUrl, Signal  # noqa: E402
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDateTimeEdit,  # noqa: E402
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QSplitter, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings  # noqa: E402
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402

import filehosts as fh  # noqa: E402
import link_download as ld  # noqa: E402
import simpcity as sc  # noqa: E402
import simpcity_downloader as sd  # noqa: E402

LANES = 6                 # files fetched at once (was 4)
LOOKERS = 4               # links looked at side by side (was one at a time)
PER_HOST = 4              # downloads from one site at once — a host that limits is never asked six at a time
TRIES = 2                 # tries per file within a run: the second asks for its address afresh (bunkr's expire)
PROGRESS_EVERY = 0.5      # seconds between a row's progress updates
TITLE = "Download from a Link"
SAVE_TAGS_EVERY = 40      # files saved between tag writes (and once at the end)

COL_NAME, COL_SIZE, COL_SITE, COL_STATE = range(4)


def human(n: int) -> str:
    if not n:
        return ""
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:,.0f} {unit}" if unit == "bytes" else f"{n:,.1f} {unit}"
        n /= 1024
    return ""


class LinkWindow(sd.SimpCityWindow):
    """The downloader window for one folder. Inherits the SimpCity window's browser and download methods
    (`handle`, `_poll`, `_resolve`, `_host_url`, `_host_file`, `_download`, `_browser_download`, `_take`, …),
    not its set-up: `__init__` builds this window's own and sets what those methods use."""

    finished = Signal(str, list)       # (folder, files written) — Photo Browser for Mac refreshes + tags

    def __init__(self, folder: str, addresses: str = "", tags=None, parent=None) -> None:  # noqa: D401
        QMainWindow.__init__(self, parent)          # (not SimpCityWindow's: that builds the thread reader)
        self.folder = Path(folder)
        self.dest = self.folder
        self.tags = tags
        self.exiftool = sc.find_exiftool()
        self.exif = None
        self.running = False
        self.stopping = False
        self.pending: dict[str, object] = {}
        self.pending_urls: dict[str, str] = {}
        self.fail_hosts: dict[str, int] = {}
        self.fail_why: dict[str, str] = {}
        self.shown = self.direct_noted = 0
        self.dedup = sc.Dedup()
        self.gone_keys: set[str] = set()
        self.click_wait: dict[int, object] = {}
        self.person_wait: dict | None = None
        self.cookies: dict[str, dict[str, str]] = {}
        self.server_names: dict[str, str] = {}      # temp file name → the name the server gave the download
        self.bridge = sd._Bridge()
        self.bridge.done.connect(lambda cb, result: cb(result))
        self.tmp = Path(tempfile.mkdtemp(prefix="link-download-"))
        sc.LIVE_TEMP.add(str(self.tmp))
        QApplication.instance().aboutToQuit.connect(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.entries: list[ld.Entry] = []
        self.rows: dict[str, QTreeWidgetItem] = {}
        self.written: list[str] = []
        self.to_tag: dict[str, list[str]] = {}
        self.record = ld.Record(self.folder)
        self.mode = ""                               # "look" | "download" while running
        self.setWindowTitle(f"{TITLE} — {self.folder.name}")
        self.resize(1100, 900)

        prof = sd.profile()
        self.ua = prof.httpUserAgent()
        self.referer = prof._referer
        prof.downloadRequested.connect(self._download_requested)
        store = prof.cookieStore()
        store.cookieAdded.connect(self._cookie_added)
        store.loadAllCookies()

        self.view = QWebEngineView()
        self.view.setPage(QWebEnginePage(prof, self.view))
        self.lanes = [QWebEnginePage(prof, self) for _ in range(LANES)]
        for lane in self.lanes:
            lane.settings().setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)

        # -- the address
        self.address = QLineEdit(addresses)
        self.address.setPlaceholderText("Paste a link — bunkr, gofile, pixeldrain, cyberdrop, filester, fileditch, turbo, "
                                        "goonbox, pixhost, a file, or any page (several at once is fine)")
        self.address.returnPressed.connect(self.look)
        self.look_btn = QPushButton("Look")
        self.look_btn.setDefault(True)
        self.look_btn.setToolTip("Works out what the link is and lists every file behind it — nothing is downloaded yet")
        self.look_btn.clicked.connect(self.look)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop)
        top = QHBoxLayout()
        top.addWidget(QLabel("Link:"))
        top.addWidget(self.address, 1)
        top.addWidget(self.look_btn)
        top.addWidget(self.stop_btn)

        # -- what's there
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Name", "Size", "Site", ""])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setAlternatingRowColors(True)
        head = self.tree.header()
        head.setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Stretch)
        for col in (COL_SIZE, COL_SITE, COL_STATE):
            head.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemChanged.connect(lambda *_: self._update_count())
        self.tree.itemDoubleClicked.connect(self._open_row)
        all_btn = QPushButton("Select All")
        all_btn.clicked.connect(lambda: self._tick_all(True))
        none_btn = QPushButton("Select None")
        none_btn.clicked.connect(lambda: self._tick_all(False))
        self.count = QLabel("")
        picks = QHBoxLayout()
        picks.addWidget(all_btn)
        picks.addWidget(none_btn)
        picks.addWidget(self.count, 1)

        # -- the date, and the download
        import app_identity
        self.settings = app_identity.settings()
        self.set_date = QCheckBox("Set the date:")
        self.set_date.setToolTip("Written into each photo's EXIF or each video's QuickTime dates (with ExifTool), and "
                                 "used as the file's created and modified dates")
        self.when = QDateTimeEdit(QDateTime.currentDateTime())
        self.when.setCalendarPopup(True)
        self.when.setDisplayFormat("d MMM yyyy  h:mm AP")
        self.when.setEnabled(False)
        self.how = QComboBox()
        self.how.addItems(["only on files without a date of their own", "on every file (replaces their own date)"])
        self.how.setCurrentIndex(1 if str(self.settings.value("link_download/every", "false")) == "true" else 0)
        self.how.currentIndexChanged.connect(lambda i: self.settings.setValue("link_download/every", "true" if i == 1 else "false"))
        self.how.setEnabled(False)
        self.set_date.toggled.connect(self.when.setEnabled)
        self.set_date.toggled.connect(self.how.setEnabled)
        self.tag_site = QCheckBox("Tag with the site's name")
        self.tag_site.setChecked(str(self.settings.value("link_download/tag", "true")) != "false")
        self.tag_site.toggled.connect(lambda on: self.settings.setValue("link_download/tag", "true" if on else "false"))
        self.go_btn = QPushButton("Download")
        self.go_btn.setEnabled(False)
        self.go_btn.clicked.connect(self.download)
        dated = QHBoxLayout()
        dated.addWidget(self.set_date)
        dated.addWidget(self.when)
        dated.addWidget(self.how)
        dated.addStretch(1)
        dated.addWidget(self.tag_site)
        self.retry_btn = QPushButton("Try Failed Again")
        self.retry_btn.setToolTip("Downloads only the files that failed, once more")
        self.retry_btn.clicked.connect(self.retry_failed)
        self.retry_btn.setVisible(False)
        dated.addWidget(self.retry_btn)
        dated.addWidget(self.go_btn)

        self.status = QLabel(f"Downloads into “{self.folder.name}”, keeping each file's own name and everything inside it. "
                             "If a site asks whether you're human, answer it in the browser below — it carries on by itself.")
        self.status.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        self.bar.setFixedWidth(240)
        self.bar.setFormat("%v of %m")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        back = QPushButton("Back")
        back.clicked.connect(self.view.back)
        copy_log = QPushButton("Copy Log")
        copy_log.setToolTip("Copies everything the log says — paste it into a message when a link doesn't work")
        copy_log.clicked.connect(lambda: (QApplication.clipboard().setPlainText(self.log.toPlainText()),
                                          self._say("The log is copied.")))

        upper = QWidget()
        ul = QVBoxLayout(upper)
        ul.setContentsMargins(0, 0, 0, 0)
        ul.addLayout(top)
        ul.addWidget(self.tree, 1)
        ul.addLayout(picks)
        ul.addLayout(dated)
        progress = QHBoxLayout()
        progress.addWidget(self.status, 1)
        progress.addWidget(self.bar, 0, Qt.AlignmentFlag.AlignVCenter)
        ul.addLayout(progress)
        lower = QWidget()
        ll = QVBoxLayout(lower)
        ll.setContentsMargins(0, 0, 0, 0)
        browser_row = QHBoxLayout()
        browser_row.addWidget(QLabel("Browser (sites that check whether you're human are answered here):"), 1)
        browser_row.addWidget(back)
        browser_row.addWidget(copy_log)
        ll.addLayout(browser_row)
        ll.addWidget(self.view, 3)
        ll.addWidget(self.log, 1)
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(upper)
        split.addWidget(lower)
        split.setSizes([460, 440])
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.addWidget(split)
        self.setCentralWidget(box)
        self.view.setHtml("<html><body style='font:13px -apple-system;color:#888;padding:24px'>"
                          "Pages that need a browser open here.</body></html>")
        if not self.exiftool:
            self._log("ExifTool isn't installed, so a chosen date can only be given as the files' own dates on the "
                      "drive, not written inside them (install it with: brew install exiftool).")
        if not addresses:
            clip = (QApplication.clipboard().text() or "").strip()
            if clip.startswith("http") and len(clip) < 4000:
                self.address.setText(clip)
        elif addresses:
            QTimer.singleShot(300, self.look)

    # ------------------------------------------------------------------ the list
    def _add(self, e: ld.Entry) -> None:
        if e.key in self.rows:
            return
        self.entries.append(e)
        counts = getattr(self, "look_counts", None)
        if counts is not None:
            counts[e.found_on] = counts.get(e.found_on, 0) + 1
        row = QTreeWidgetItem([(f"{e.subdir}/" if e.subdir else "") + (e.name or e.item.link), human(e.size), e.source, ""])
        row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        row.setToolTip(COL_NAME, e.item.link if not e.found_on or e.found_on == e.item.link
                       else f"{e.item.link}\nfound on {e.found_on}")
        index = getattr(self, "here_index", None) or ld.FolderIndex(self.folder)
        here = self.folder / had if (had := self.record.have(e.key)) else \
            (index.find(e.subdir, e.name, e.size) if e.name and e.size else None)
        if here is not None:
            e.state, e.note = "here", f"already here as “{here.name}”"
            row.setText(COL_STATE, "Already here")
            row.setToolTip(COL_STATE, e.note)
        row.setCheckState(COL_NAME, Qt.CheckState.Unchecked if here is not None else Qt.CheckState.Checked)
        row.setData(COL_NAME, Qt.ItemDataRole.UserRole, e.key)
        self.tree.blockSignals(True)
        self.tree.addTopLevelItem(row)
        self.tree.blockSignals(False)
        self.rows[e.key] = row
        self._update_count()

    def _show(self, e: ld.Entry, state: str, tip: str = "") -> None:
        row = self.rows.get(e.key)
        if row is None:
            return
        self.tree.blockSignals(True)
        row.setText(COL_STATE, state)
        row.setToolTip(COL_STATE, tip or state)
        if e.name:
            row.setText(COL_NAME, (f"{e.subdir}/" if e.subdir else "") + e.name)
        if e.size:
            row.setText(COL_SIZE, human(e.size))
        self.tree.blockSignals(False)

    def _ticked(self) -> list[ld.Entry]:
        out = []
        for e in self.entries:
            row = self.rows.get(e.key)
            if row is not None and row.checkState(COL_NAME) == Qt.CheckState.Checked and e.state not in ("saved",):
                out.append(e)
        return out

    def _tick_all(self, on: bool) -> None:
        self.tree.blockSignals(True)
        for e in self.entries:
            if e.state != "saved" and not (on and e.state == "here"):     # (one already here: ticked by hand only)
                self.rows[e.key].setCheckState(COL_NAME, Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.tree.blockSignals(False)
        self._update_count()

    def _update_count(self) -> None:
        n = len(self._ticked())
        known = sum(e.size for e in self._ticked())
        self.count.setText(f"{len(self.entries):,} file{'s' if len(self.entries) != 1 else ''} found · {n:,} ticked"
                           + (f" ({human(known)} known)" if known else "") if self.entries else "")
        self.go_btn.setEnabled(n > 0 and not self.running)
        self.go_btn.setText(f"Download {n:,} File{'s' if n != 1 else ''}" if n else "Download")

    def _open_row(self, row: QTreeWidgetItem, _col: int) -> None:
        """A double-click shows the file's page (or the file) in the browser below."""
        key = row.data(COL_NAME, Qt.ItemDataRole.UserRole)
        e = next((x for x in self.entries if x.key == key), None)
        if e is not None and not self.running:
            self.view.load(QUrl((e.item.remote.page if e.item.remote and e.item.remote.page else "") or e.item.link))

    # ------------------------------------------------------------------ running
    def _begin(self, mode: str) -> None:
        self.running, self.stopping, self.mode = True, False, mode
        self.look_btn.setEnabled(False)
        self.go_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.address.setReadOnly(True)
        self._ask_cookies_again()

    def _end_run(self) -> None:
        self.running, self.mode = False, ""
        self.look_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.address.setReadOnly(False)
        self.bar.setVisible(False)
        self._update_count()

    def stop(self) -> None:
        if self.running:
            self.stopping = True
            self._say("Stopping after the files in hand…")

    def closeEvent(self, event) -> None:  # noqa: N802 — Qt override
        if self.running:
            if QMessageBox.question(self, TITLE, "A download is running. Stop it and close?") \
                    != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.stopping = True
        else:
            shutil.rmtree(self.tmp, ignore_errors=True)
        QMainWindow.closeEvent(self, event)

    def handle(self, req: tuple, cb) -> None:
        if req[0] == "allpage":
            self._all_page(req[1], req[2], req[3], cb, *req[4:])
        elif req[0] == "bunkrapi":
            self._bunkr_api(req[1], req[2], cb)
        elif req[0] == "goonbox":
            self._goonbox_named(req[1], req[2], cb)
        else:
            super().handle(req, cb)

    # ------------------------------------------------------------------ Look
    def look(self) -> None:
        if self.running:
            return
        addresses = ld.split_addresses(self.address.text())
        if not addresses:
            QMessageBox.information(self, TITLE, "Paste a link first — a bunkr, gofile, pixeldrain, cyberdrop, filester, "
                                    "fileditch, turbo, goonbox or pixhost link, a file's address, or any page.")
            return
        self.tree.clear()
        self.entries, self.rows = [], {}
        self._update_count()
        self._begin("look")
        self._log("Looking at " + (addresses[0] if len(addresses) == 1 else f"{len(addresses)} links") + "…")
        self.look_queue = deque((u, 0) for u in addresses)
        self.looked_urls: set[str] = set(addresses)
        self.look_counts: dict[str, int] = {}
        self.here_index = ld.FolderIndex(self.folder)
        self.lookers = min(LOOKERS, len(self.lanes))
        for lane in self.lanes[:self.lookers]:
            sd._Runner(self, self._looker(lane), self._looker_done).start()

    def _looker(self, page: QWebEnginePage):
        """One of the side-by-side lookers: takes links off the shared queue until it's empty. A page's own links
        go back on the queue (one level), so they're looked at side by side too."""
        while self.look_queue and not self.stopping:
            url, depth = self.look_queue.popleft()
            yield from self._look_one(page, url, depth)

    def _looker_done(self, error, _r) -> None:
        if error:
            self._log(f"A look stopped: {error}")
        self.lookers -= 1
        if self.lookers <= 0:
            self._looked(None, None)

    def _look_one(self, page: QWebEnginePage, url: str, depth: int):
        kind, detail = ld.what(url)
        self._say(f"Looking at {url[:120]}…")
        if kind == "bad":
            self._log(f"{url}: {detail}.")
            return
        if kind == "thread":
            self._log(f"{url}: that's a SimpCity thread — right-click a person's folder ▸ Download ▸ Download from "
                      "SimpCity… reads a whole thread.")
            return
        if kind == "media":
            mkind, ident, link = detail
            self._add(ld.entry_for_media(mkind, ident, link, url))
        elif kind == "gallery":
            gid, gurl = detail
            headers = self._pixhost_headers()
            res = yield ("thread", lambda: sc.pixhost_gallery_items(gid, {"url": gurl}, headers), f"{gurl} (its pictures)")
            items, why = res if isinstance(res, tuple) else ([], str(res))
            if why:
                self._log(f"{gurl}: couldn't read the gallery — {why}")
            for it in items:
                self._add(ld.Entry(it, source="pixhost", found_on=gurl))
        elif kind == "host":
            yield from self._look_host(page, detail, url)
        elif kind == "file":
            self._add(ld.entry_for_file(detail, url))
        elif kind == "page":
            if depth > 0:
                return
            shown = yield ("allpage", page, url, False)
            if not shown:
                self._log(f"{url}: the page didn't load (or kept asking whether you're human).")
                return
            if shown.get("gone"):
                self._log(f"{url}: the page says it's gone.")
                return
            files, links = ld.read_page(shown, None, url)
            for e in files:
                self._add(e)
            if links:
                self._log(f"{url}: {len(files):,} file(s) on the page, and {len(links):,} link(s) to look into.")
            elif not files:
                self._log(f"{url}: no files on the page, and no links to a file host, goonbox, turbo or pixhost.")
            for u in links:
                if u not in self.looked_urls:
                    self.looked_urls.add(u)
                    self.look_queue.append((u, depth + 1))
        found = self.look_counts.get(url, 0)
        if kind != "page":
            self._log(f"{url}: {found:,} file{'s' if found != 1 else ''}." if found else f"{url}: nothing to download found.")

    def _look_host(self, page: QWebEnginePage, lk: fh.Link, url: str):
        """A file-host link: its API on a worker thread, else its page in the browser (gofile always)."""
        res = yield ("thread", lambda: fh.expand(lk, self.ua, every=True), f"{lk.url} (listing its files)")
        if isinstance(res, list):
            for r in res:
                self._add(ld.entry_for_remote(r, url))
            return
        if isinstance(res, fh.Gone):
            self._log(f"{lk.url}: gone — {res}.")
            return
        if lk.kind == "file":
            # A single file whose API can't be had: its page is read when its turn to download comes.
            self._add(ld.entry_for_remote(fh.Remote(lk.host, fh.safe_id(lk.ident), page=lk.url, referer=lk.url), url))
            return
        if not isinstance(res, fh.NeedsBrowser):
            self._log(f"{lk.url}: {res} — reading its page instead.")
        else:
            self._log(f"{lk.url}: {res} — reading its page in the browser.")
        # A bunkr album's page lists every file (with its id and original name) only in its "advanced" view.
        address = lk.url + ("?advanced=1" if lk.host == "bunkr" else "")
        yield from self._look_folder(page, lk, address, url, "", 0)

    def _look_folder(self, page: QWebEnginePage, lk: fh.Link, address: str, url: str, subdir: str, depth: int):
        """A host's folder read in the browser — and, on gofile, the folders inside it, rebuilt under this one."""
        shown = yield ("allpage", page, address, True)
        if shown and fh.api_trouble(shown) == "rate":
            self._log(f"{lk.host} is limiting requests — waiting a minute, then trying once more.")
            yield ("sleep", 60)
            shown = yield ("allpage", page, address, True)
        said = " ".join(str(a.get("api") or "") for a in (shown or {}).get("api") or [])
        if "password" in said.lower():
            self._log(f"{address}: this {lk.host} folder has a password — that isn't something this window can enter.")
            return
        trouble = fh.api_trouble(shown)
        if trouble:
            self._log(f"{address}: {lk.host} turned its own site's request down ({trouble}) — open the link in the "
                      "browser below to see why.")
            return
        if not shown:
            self._log(f"{address}: its page didn't load (or kept asking whether you're human).")
            return
        if shown.get("gone"):
            self._log(f"{address}: the page says it's gone.")
            return
        files, _links = ld.read_page(shown, lk, url)
        for e in files:
            e.subdir = subdir
            self._add(e)
        if lk.host == "gofile" and not files and not shown.get("folders"):
            calls = [f"{a.get('status')} {a.get('api')}".strip() for a in shown.get("api") or []]
            self._log(f"{address}: gofile's page listed nothing" + (f" (its own requests answered: {', '.join(calls)})"
                                                                      if calls else " (it made no request for the folder's list)")
                      + " — open the link in the browser below to see what it shows.")
        for sub in shown.get("folders") or []:
            if self.stopping:
                break
            code = fh.safe_id(str(sub.get("code") or ""))
            if not code or depth >= 8 or len(self.entries) > 20000:
                continue
            name = ld.net_safe(str(sub.get("name") or code))
            inner = f"{subdir}/{name}" if subdir else name
            self._say(f"Looking in {inner}…")
            yield from self._look_folder(page, lk, f"https://gofile.io/d/{code}", url, inner, depth + 1)

    def _all_page(self, page: QWebEnginePage, url: str, strict: bool, cb, mark: str = "") -> None:
        """A page read for its files (`ALL_FILES_JS`) once its script has had time to list them. `strict`: only an
        answer from that very page counts (a host's folder); any other page may have moved on (a redirect).
        `mark`: an answer counts once its address holds this (a file's id — its page may be redirected)."""
        page.load(QUrl(url))
        t0 = time.monotonic()
        path = QUrl(url).path().rstrip("/")

        def accept(r: dict) -> bool:
            href = str(r.get("href") or "")
            if mark:
                if mark.lower() not in href.lower():
                    return False
            elif strict and QUrl(href).path().rstrip("/") != path:
                return False
            listed = bool(r.get("files") or r.get("gone")) or any(
                c.get("api") for c in r.get("api") or [])
            waited = time.monotonic() - t0
            return (listed and waited > 4) or (r.get("ready") == "complete" and waited > (10 if strict else 5))
        self._poll(page, ld.ALL_FILES_JS, accept, cb, 60, on_challenge=lambda: self._show_check(url))

    def _looked(self, error, _r) -> None:
        if error:
            self._log(f"Stopped looking: {error}")
        n = len(self.entries)
        here = sum(1 for e in self.entries if e.state == "here")
        self._end_run()
        self._say(f"{n:,} file{'s' if n != 1 else ''} found" + (f" ({here:,} already in this folder)" if here else "")
                  + (". Untick any you don't want, then press Download." if n > here else "."))
        if not n:
            self._say("Nothing to download was found there. The log below says why; a page that needs you to sign in "
                      "or answer a check can be opened in the browser below, then looked at again.")

    # ------------------------------------------------------------------ Download
    def download(self) -> None:
        if self.running:
            return
        todo = self._ticked()
        if not todo:
            return
        self.date_on = self.set_date.isChecked()
        self.date_when = self.when.dateTime().toPython() if self.date_on else None
        if isinstance(self.date_when, datetime) and self.date_when.tzinfo is not None:
            self.date_when = self.date_when.astimezone().replace(tzinfo=None)
        self.date_every = self.how.currentIndex() == 1
        if self.date_on and self.date_every and not self.exiftool:
            self._log("Without ExifTool the date can't be written inside the files — only their dates on the drive.")
        if self.exiftool and self.exif is None:
            self.exif = sc.ExifPool(self.exiftool, size=2)
        self._begin("download")
        for e in todo:
            e.state, e.note = "", ""
            self._show(e, "Waiting")
        self.queue = deque(todo)
        self.busy_hosts: dict[str, int] = {}
        self.by_key = {e.key: e for e in todo}
        self.second_pass = False
        self.retry_btn.setVisible(False)
        self.total, self.processed, self.saved, self.here, self.failed = len(todo), 0, 0, 0, 0
        self.bar.setRange(0, self.total)
        self.bar.setValue(0)
        self.bar.setVisible(True)
        self._say(f"Downloading {len(todo):,} file{'s' if len(todo) != 1 else ''} into “{self.folder.name}”…")
        self._start_lanes()

    def _start_lanes(self) -> None:
        self.active = 0
        for lane in self.lanes[:min(LANES, len(self.queue))]:
            self.active += 1
            sd._Runner(self, self._fetcher(lane), self._fetcher_done).start()

    def _next_entry(self) -> ld.Entry | None:
        """The next file whose site has fewer than `PER_HOST` downloads going (None: all waiting on busy sites)."""
        for i, e in enumerate(self.queue):
            if self.busy_hosts.get(e.source, 0) < PER_HOST:
                del self.queue[i]
                return e
        return None

    def _fetcher(self, page: QWebEnginePage):
        """Takes files off the queue — no more than `PER_HOST` from one site at once — and brings each in."""
        while self.queue and not self.stopping:
            e = self._next_entry()
            if e is None:
                yield ("sleep", 0.4)                     # every waiting file's site is busy: one will free up
                continue
            self.busy_hosts[e.source] = self.busy_hosts.get(e.source, 0) + 1
            try:
                yield from self._fetch_one(page, e)
            finally:
                self.busy_hosts[e.source] -= 1

    def _fetch_one(self, page: QWebEnginePage, e: ld.Entry):
        """One file: its address (the host's API, its page, turbo's player, goonbox's API) → the download (plain
        request, else the browser) → its name and date → into the folder. Tried `TRIES` times, the address asked for
        afresh each time (a bunkr address lasts minutes); not again when the server said it's gone, or sent
        something that isn't the file."""
        item, r = e.item, e.item.remote
        why, path, url, known = "", None, "", e.name
        for attempt in range(TRIES):
            if self.stopping:
                return
            if attempt:
                self._show(e, "Trying again…", why)
                yield ("sleep", 3)
            self._show(e, "Downloading…")
            url, known = "", e.name
            if r is not None and r.locked:
                path = yield ("person", item, len(self.queue))
            else:
                if r is not None:
                    url = yield from self._host_url(page, item)
                    known = known or r.name
                elif item.kind == "goonbox":
                    got = yield ("goonbox", page, item)
                    url, known = got if got else ("", known)
                else:
                    url = yield ("resolve", page, item)
                if not url:
                    why, path = "couldn't find the file behind the link", None
                    continue
                base = known or ld.name_in_url(url)
                ext = base.rsplit(".", 1)[-1].lower()[:5] if "." in base else "bin"
                path = yield ("download", page, url, item, ext or "bin")
            if isinstance(path, sc.Skip):
                # This window only turns away a web page where the file belongs (`_checker`) — mostly a refusal
                # page (403 / 429 / a check) that a fresh address or a later try gets past: tried again, not final.
                why, path = str(path) or "the server sent a web page, not the file", None
                continue
            if path:
                break
            if item.key in self.gone_keys:
                self._fail(e, "gone from its server (HTTP 404)")
                return
            why = "the download failed (the log says why)"
            if r is not None and r.locked:
                break                                    # (a locked file is the person's to start: not asked twice)
        if not path:
            self._fail(e, why or "the download failed")
            return
        server = self.server_names.pop(os.path.basename(path), "")
        name = ld.original_name(known or (r.name if r else ""), server, url, e, path)
        self._show(e, "Saving…")
        res = yield ("thread", lambda p=path, n=name, s=e.size, d=self.folder / e.subdir: ld.settle(
            p, d, n, s, self.date_when, self.date_every, self.exif), f"{name} (into the folder)")
        if isinstance(res, Exception):
            self._fail(e, f"couldn't put it in the folder: {res}")
            return
        outcome, dest, how = res
        e.name = name
        self.record.add(e.key, dest, e.found_on or e.item.link)
        if outcome == "here":
            e.state, e.note = "here", f"already here as “{os.path.basename(dest)}”"
            self.here += 1
            self._show(e, "Already here", e.note)
        else:
            e.state, e.saved_as = "saved", dest
            self.saved += 1
            self.written.append(dest)
            if self.tag_site.isChecked() and e.source:
                self.to_tag.setdefault(dest, []).append(e.source.lower())
            said = {"kept": "kept its own date", "set": "date set", "files": "file dates set",
                    "own": "its own date", "none": ""}.get(how, "")
            shown_name = os.path.basename(dest)
            self._show(e, "Saved" + (f" as “{shown_name}”" if shown_name != name else "") + (f" · {said}" if said else ""))
            if len(self.to_tag) >= SAVE_TAGS_EVERY:
                self._write_tags()
        self.processed += 1
        self.bar.setValue(min(self.total, self.processed))

    def retry_failed(self) -> None:
        """Ticks only the files that failed, and downloads them."""
        if self.running:
            return
        self.tree.blockSignals(True)
        for e in self.entries:
            row = self.rows.get(e.key)
            if row is not None and e.state != "saved":
                row.setCheckState(COL_NAME, Qt.CheckState.Checked if e.state == "failed" else Qt.CheckState.Unchecked)
        self.tree.blockSignals(False)
        self._update_count()
        self.download()

    def _fail(self, e: ld.Entry, why: str) -> None:
        e.state, e.note = "failed", why
        self.failed += 1
        self.processed += 1
        self.bar.setValue(min(self.total, self.processed))
        self._show(e, "Failed", why)
        self._log(f"{e.name or e.item.link}: {why}.")

    def _write_tags(self) -> None:
        try:
            self.record.save()
        except OSError as err:
            self._log(f"Couldn't save what was downloaded from where ({ld.RECORD}): {err}")
        if not self.to_tag or self.tags is None:
            self.to_tag = {}
            return
        try:
            self.tags.add_each(self.to_tag)
        except OSError as err:
            self._log(f"Couldn't tag the files: {err}")
        self.to_tag = {}

    def _fetcher_done(self, error, _r) -> None:
        if error:
            self._log(f"A download lane stopped: {error}")
        self.active -= 1
        if self.active > 0:
            return
        again = [e for e in self.entries if e.state == "failed" and e.key in self.by_key
                 and e.item.key not in self.gone_keys and not (e.item.remote and e.item.remote.locked)]
        if again and not self.second_pass and not self.stopping:
            # One more pass for the files that failed, after everything else: a busy server or a dropped connection
            # has usually passed by then.
            self.second_pass = True
            self._log(f"Trying the {len(again):,} file{'s' if len(again) != 1 else ''} that failed once more…")
            for e in again:
                e.state, e.note = "", ""
                self._show(e, "Waiting")
            self.failed -= len(again)
            self.processed -= len(again)
            self.bar.setValue(max(0, self.processed))
            self.queue = deque(again)
            self._start_lanes()
            return
        self._write_tags()
        for e in list(self.queue):                    # stopped: what wasn't started stays ticked for next time
            self._show(e, "")
        self.queue.clear()
        stopped = self.stopping
        self._end_run()
        self._say(("Stopped. " if stopped else "Done. ") + f"{self.saved:,} saved into “{self.folder.name}”"
                  + (f", {self.here:,} already here" if self.here else "")
                  + (f", {self.failed:,} failed (the list and the log say why)" if self.failed else "") + ".")
        self._log(self.status.text())
        self.retry_btn.setVisible(self.failed > 0)
        if self.written:
            self.finished.emit(str(self.folder), list(self.written))
            self.written = []

    # ------------------------------------------------------------------ inherited parts, adjusted
    def _host_url(self, page: QWebEnginePage, item: sc.Item):
        """A host's file's address: its API (bunkr's asked here, else from bunkr's own download page), else what
        its page holds — any kind of file, not only a video (SimpCity's rule)."""
        r = item.remote
        if r.host == "bunkr":
            return (yield from self._bunkr_url(page, item))
        res = yield ("thread", lambda: fh.direct_url(r, self.ua), f"{item.stem} (asking {item.kind} for the file)")
        if isinstance(res, str) and res:
            return res
        if isinstance(res, Exception) and not isinstance(res, fh.NeedsBrowser):
            self._log(f"{r.name or item.stem}: {item.kind} didn't give the file ({res})"
                      + (" — trying its page." if r.page else "."))
        if not r.page:
            return None
        got = yield ("hostfile", page, item)
        if not got:
            self._log(f"{r.name or item.stem}: nothing to download on {r.page}")
            return None
        url, name = got
        if name and not r.name:
            r.name = name
        if not r.referer:
            r.referer = r.page
        return url

    def _bunkr_url(self, page: QWebEnginePage, item: sc.Item):
        """bunkr: the file's numeric id (from the album's list, else its page's `data-file-id`) → bunkr's download
        API, asked here — and when that's turned away, asked by bunkr's own download page in the lane, as its
        Download button does — else whatever the file's page itself shows."""
        r = item.remote
        fid = str(r.extra.get("id") or "")
        shown = None
        if not fid and r.page:
            got = yield ("allpage", page, r.page, False, r.fid[:10])
            if got and got.get("gone"):
                self._log(f"{r.page}: bunkr says it's gone.")
                return None
            if got:
                fid = str(got.get("fileId") or "")
                if not r.name and (n := str(got.get("name") or "")) and "." in n:
                    r.name = n
                shown = ld.best_on_page(got)
        if fid.isdigit():
            r.extra.update({"id": fid, "hub": fh.BUNKR_HUB})
            r.referer = f"{fh.BUNKR_HUB}/file/{fid}"
            res = yield ("thread", lambda: fh.bunkr_file_url(fid, fh.BUNKR_HUB, self.ua), f"{item.stem} (asking bunkr)")
            if isinstance(res, str) and res:
                return res
            if self.direct_noted < 3:
                self.direct_noted += 1
                self._log(f"{r.name or item.stem}: bunkr's API turned a plain request away ({res}) — asking from its own "
                          "download page.")
            res = yield ("bunkrapi", page, fid)
            if isinstance(res, str) and res:
                return res
            self._log(f"{r.name or item.stem}: bunkr's download page didn't give the file either ({res}).")
        elif r.page and shown is None:
            self._log(f"{r.name or item.stem}: no file id on {r.page}.")
        if shown:
            url, name = shown
            if name and not r.name:
                r.name = name
            r.referer = r.referer or r.page
            return url
        return None

    def _bunkr_api(self, page: QWebEnginePage, fid: str, cb) -> None:
        """bunkr's download API asked by bunkr's own download page (`get.bunkrr.su/file/<id>`), which is where its
        Download button asks it from → the file's address, or why not (a string that isn't an address)."""
        hub = f"{fh.BUNKR_HUB}/file/{fid}"
        start = ("(() => { window.__pbBunkr = null; fetch(%s, {method: 'POST', headers: {'Content-Type': 'application/json'}, "
                 "body: JSON.stringify({id: %s})}).then((r) => r.text().then((t) => { window.__pbBunkr = {status: r.status, text: t}; }))"
                 ".catch((e) => { window.__pbBunkr = {status: 0, text: String(e)}; }); return {started: true}; })()"
                 % (json.dumps(fh.BUNKR_API), json.dumps(fid)))
        read = "(() => window.__pbBunkr ? {done: true, status: window.__pbBunkr.status, text: window.__pbBunkr.text} : {waiting: true})()"

        def answered(r) -> None:
            if not r:
                cb("no answer")
                return
            try:
                cb(fh.bunkr_answer(json.loads(str(r.get("text") or ""))))
            except ValueError:
                cb(f"HTTP {r.get('status')}, not its usual answer")
            except fh.HostError as err:
                cb(str(err))

        def ask(ready) -> None:
            if not ready:
                cb("its download page didn't load")
                return
            page.runJavaScript(sc.json_call(start), 0,
                               lambda _r: self._poll(page, read, lambda x: bool(x.get("done")), answered, 25, every=150))

        page.load(QUrl(hub))
        self._poll(page, ld.READY_JS,
                   lambda x: x.get("ready") == "complete" and "bunkr" in str(x.get("href") or ""),
                   ask, 30, on_challenge=lambda: self._show_check(hub))

    def _host_file(self, page: QWebEnginePage, item: sc.Item, cb) -> None:
        """The file a host's file page plays, links or shows (→ (address, name)) — any kind; when it shows none,
        its download button pressed (`CLICK_DOWNLOAD_JS`) and what that starts or shows taken."""
        r = item.remote
        page.load(QUrl(r.page))
        t0 = [time.monotonic()]
        state = {"clicked": False, "done": False}
        mark = r.fid.lower()[:8]

        def finish(got) -> None:
            if state["done"]:
                return
            state["done"] = True
            self.click_wait.pop(id(page), None)
            cb(got)

        def accept(x: dict) -> bool:
            if not state["clicked"] and mark not in str(x.get("href") or "").lower():
                return False
            return bool(ld.best_on_page(x)) or bool(x.get("gone")) or \
                (x.get("ready") == "complete" and time.monotonic() - t0[0] > (8 if not state["clicked"] else 15))

        def shown(x) -> None:
            if state["done"]:
                return
            best = ld.best_on_page(x or {})
            if best:
                finish((best[0], best[1] or ""))
            elif x and not x.get("gone") and not state["clicked"]:
                state["clicked"] = True
                t0[0] = time.monotonic()
                self.click_wait[id(page)] = lambda url, name: finish((url, name))
                page.runJavaScript(sc.json_call(fh.CLICK_DOWNLOAD_JS), 0,
                                   lambda raw: self._poll(page, ld.ALL_FILES_JS, accept, shown, 30)
                                   if sc.parse_result(raw).get("clicked") else finish(None))
            else:
                finish(None)
        self._poll(page, ld.ALL_FILES_JS, accept, shown, 45, on_challenge=lambda: self._show_check(r.page))

    def _download(self, page: QWebEnginePage, url: str, item: sc.Item, ext: str, cb) -> None:
        """SimpCity's `_download` (a plain request into the Mac's temp folder, Chromium's own download when that's
        turned away), with each row's progress shown — how much has come and how fast — so a file that has stalled
        is plain to see. The rest is the same: the same headers, cookies, busy-server waits and fallback."""
        name = f"{item.stem}-{int(time.time() * 1000)}.{ext}"
        host = QUrl(url).host()
        r = item.remote
        referer = sc.REFERER if host.endswith(sc.REFERER_HOSTS) else ((r.referer if r else "") or item.link)
        headers = {"User-Agent": self.ua, "Referer": referer,
                   "Accept": "image/avif,image/webp,image/*,video/*;q=0.9,*/*;q=0.8",
                   "Accept-Language": "en-US,en;q=0.9"}
        cookie = self._cookie_header(host)
        if r and r.headers.get("Cookie"):
            cookie = "; ".join(c for c in (cookie, r.headers["Cookie"]) if c)
        if r:
            headers.update({k: v for k, v in r.headers.items() if k != "Cookie"})
        if cookie:
            headers["Cookie"] = cookie
        check = self._checker(item)
        entry = self.by_key.get(item.key) if hasattr(self, "by_key") else None
        clock = {"last": 0.0, "start": time.monotonic()}

        def progress(have: int, total: int | None) -> None:          # on the worker thread
            now = time.monotonic()
            if entry is None or now - clock["last"] < PROGRESS_EVERY:
                return
            clock["last"] = now
            rate = have / max(0.5, now - clock["start"])
            text = (f"Downloading… {have * 100 // total}%" if total else f"Downloading… {human(have)}") \
                + (f" · {human(int(rate))}/s" if rate > 0 else "")
            self.bridge.done.emit(lambda _v, e=entry, t=text: self._show(e, t) if e.state == "" else None, None)

        def direct_done(result) -> None:
            if isinstance(result, sc.Skip):
                cb(result)
                return
            path, why = result if isinstance(result, tuple) else (None, str(result))
            if path:
                cb(path)
                return
            if self.direct_noted < 3:
                self.direct_noted += 1
                self._log(f"{item.stem}: a plain download didn't work ({why}) — trying the browser.")
            if entry is not None:
                self._show(entry, "Downloading in the browser…")
            self._browser_download(url, item, name, why, referer, check, cb)

        limit = 4 * 3600
        target = os.path.join(str(self.tmp), name)

        def fetch() -> tuple:
            import net_fetch
            stop = lambda: bool(self.stopping)                       # noqa: E731
            got: tuple = (None, "no answer")
            for wait in (*sc.BUSY_WAITS, None):
                got = sc.fetch(url, headers, target, limit=limit, check=check, busy=False, stop=stop,
                               progress=progress)
                if got[0] or wait is None or self.stopping or not sc.is_busy(got[1]):
                    return got
                try:
                    net_fetch.wait(wait, stop)
                except net_fetch.Stopped:
                    return None, "stopped"
            return got
        self.handle(("thread", fetch, f"{item.stem} (downloading {url[:90]})"), direct_done)

    def _checker(self, item: sc.Item):
        """Every kind of file is wanted here: only a web page where a file belongs is turned away (no video-only
        rule, no duplicate-video check)."""
        def check(_size, ctype: str) -> None:
            if (ctype or "").lower().startswith("text/html"):
                raise sc.NotVideo("the server sent a web page, not the file")
        return check

    def _take(self, req, file: str, finish, check) -> None:
        """Chromium's download, with the name the server gave it noted (`original_name` prefers it to the address)."""
        try:
            suggested = req.suggestedFileName() or ""
        except RuntimeError:
            suggested = ""
        if suggested:
            self.server_names[file] = suggested
        super()._take(req, file, finish, check)

    def _goonbox_named(self, page: QWebEnginePage, item: sc.Item, cb) -> None:
        """goonbox's own API (`/api/images/<id>`), asked from a goonbox page → (address, original file name); its
        page as it shows the picture when the API doesn't answer."""
        start, read = sc.goonbox_api_js(item.ident)

        def answered(r) -> None:
            if r and int(r.get("status") or 0) == 200 and r.get("url"):
                cb((r["url"], str(r.get("name") or "")))
            else:
                self._resolve_page(page, item, lambda url: cb((url, "") if url else None))

        def ask(ready=None) -> None:
            if ready is False:
                self._resolve_page(page, item, lambda url: cb((url, "") if url else None))
                return
            page.runJavaScript(start.strip(), 0,
                               lambda _r: self._poll(page, read, lambda r: "status" in r, answered, 25, every=80))

        if page.url().host().endswith("goonbox.cr"):
            ask()
            return
        page.load(QUrl(item.link))
        self._poll(page, sc.resolve_js("goonbox"),
                   lambda r: r.get("ready") == "complete" and "goonbox" in str(r.get("href") or ""),
                   lambda r: ask(bool(r)), 30, on_challenge=lambda: self._show_check(item.link))


def main() -> None:
    if len(sys.argv) < 2 or not os.path.isdir(sys.argv[1]):
        sys.exit('usage: link_download_window.py "<folder>" [address …]')
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv[:1])
    import shared_tags
    win = LinkWindow(sys.argv[1], " ".join(sys.argv[2:]), tags=shared_tags.default_store())
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
