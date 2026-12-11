"""The Nebraska Volleyball window (File ▸ Download ▸ Download Nebraska Volleyball Photos…; the engine and its notes are
`nebraska_volleyball.py`).

The list of galleries on the left — grouped by who published them, a tick beside each group — and one button:
**Download** goes through every gallery of the ticked groups, in date order, and puts each photo into the one
`Nebraska Volleyball` folder at its highest resolution, tagged "volleyball". Download Selected does the highlighted
galleries only; Try Failed Again the ones that couldn't be read or lost photos. What's already in the folder is
skipped (the folder's own record), so the button is safe to press again — after a stop, or next month.

**The browser on the right appears only when a site needs it**: a school site whose gallery is built by script, or
one that refuses a plain request. The page is loaded there the way a person would open it, scrolled to its end, and
read for what it shows and what it was sent; photos such a site won't hand to a plain request come by that
browser's own download. If the site shows a check ("verify you're human"), the person answers it there — the run
waits. Nothing is ever answered or skipped in code.
"""

from __future__ import annotations

import collections
import json
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal  # noqa: E402
from PySide6.QtGui import QBrush, QColor, QDesktopServices  # noqa: E402
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QFileDialog, QHBoxLayout, QLabel,  # noqa: E402
                               QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSplitter,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

import app_identity  # noqa: E402
import nebraska_volleyball as nv  # noqa: E402

try:                                       # the browser is only for the sites that need one
    from PySide6.QtWebEngineCore import QWebEngineDownloadRequest, QWebEnginePage, QWebEngineProfile, QWebEngineScript  # noqa: E402
    from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402
    import fanfix  # noqa: E402
    WEB = True
except ImportError:                        # pragma: no cover — a Mac without Qt WebEngine still gets the rest
    WEB = False

POLL_MS = 1200
SETTLE_POLLS = 3            # the page unchanged this many looks in a row = loaded
PAGE_S = 35                 # how long a page gets to finish
CHECK_S = 240               # … and how long the person gets to answer a site's check
DATA_S = 150
CHECK = re.compile(r"just a moment|verify (that )?you('re| are) (a )?human|pardon our interruption|are you a robot|"
                   r"checking your browser|unusual traffic|captcha|access denied|request unsuccessful", re.I)
PROBE_JS = ("JSON.stringify({h: document.documentElement ? document.documentElement.scrollHeight : 0, "
            "n: document.images.length, r: document.readyState, t: document.title, "
            "x: (document.body ? document.body.innerText : '').slice(0, 400)})")
SCROLL_JS = "document.documentElement && window.scrollTo(0, document.documentElement.scrollHeight)"

_PROFILE = None


def profile():
    """This window's own lasting browser profile (a check answered once stays answered), with the watching script
    put into every page before the page's own."""
    global _PROFILE
    if _PROFILE is None:
        _PROFILE = QWebEngineProfile("nebraska-volleyball", QApplication.instance())
        _PROFILE.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
        script = QWebEngineScript()
        script.setName("photobrowser-watch")
        script.setSourceCode(fanfix.HOOK_JS)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(False)
        _PROFILE.scripts().insert(script)
    return _PROFILE


class _Ask:
    """One thing the run wants of the browser; the run's thread waits on `done`."""

    def __init__(self, kind: str, url: str, referer: str = "") -> None:
        self.kind, self.url, self.referer = kind, url, referer
        self.done = threading.Event()
        self.result = None


class _Bridge(QObject):
    told = Signal(str, object)        # the run's news, on the window's thread
    ask = Signal(object)


class _Browser(nv.Browser):
    """The run's side of the window's browser: hand the request over, wait for the answer."""

    def __init__(self, bridge: _Bridge, stop) -> None:
        self.bridge, self.stop = bridge, stop

    def _wait(self, ask: _Ask, seconds: float):
        self.bridge.ask.emit(ask)
        end = time.monotonic() + seconds
        while not ask.done.wait(0.25):
            if self.stop() or time.monotonic() > end:
                return None
        return ask.result

    def page(self, url: str):
        got = self._wait(_Ask("page", url), CHECK_S + PAGE_S + 20)
        return got if got else ("", [], "the page didn't load in time")

    def data(self, url: str, referer: str):
        got = self._wait(_Ask("data", url, referer), DATA_S + 20)
        return got if got else (None, "the browser didn't get it in time")


class _Slot:
    """One of the window's browsers: a page of its own, one ask at a time (a gallery page to read, or a file to
    fetch by the browser's own download), with its own timer — so up to `nv.BROWSERS` galleries are read at once."""

    def __init__(self, win: "NebraskaVolleyballWindow") -> None:
        self.win = win
        self.view = QWebEngineView()
        self.view.setPage(QWebEnginePage(profile(), self.view))
        self.view.setMinimumHeight(160)
        self.cur: _Ask | None = None
        self.item = None
        self.t0 = 0.0
        self.seen, self.same, self.answers, self.checking = None, 0, [], False
        self.poll = QTimer(win)
        self.poll.setInterval(POLL_MS)
        self.poll.timeout.connect(self._poll)

    def take(self, ask: _Ask) -> None:
        if self.win.closed:
            self._answer(ask, None)
            return
        self.cur, self.item, self.t0 = ask, None, time.monotonic()
        if ask.kind == "page":
            self.seen, self.same, self.answers, self.checking = None, 0, [], False
            self.view.load(QUrl(ask.url))
        else:
            self.view.page().download(QUrl(ask.url), os.path.join(self.win.tmp, f"d{time.monotonic_ns()}"))
        self.poll.start()

    def _answer(self, ask: _Ask, result) -> None:
        ask.result = result
        ask.done.set()
        if ask is self.cur:
            self.cur = None
            self.poll.stop()
            self.win._dispatch()

    def _poll(self) -> None:
        ask = self.cur
        if ask is None:
            self.poll.stop()
            return
        if ask.kind == "data":
            if time.monotonic() - self.t0 > DATA_S:
                if self.item is not None:
                    self.item.cancel()
                self._answer(ask, (None, "the browser's download didn't finish"))
            return
        page = self.view.page()
        page.runJavaScript(fanfix.DRAIN_JS, 0, lambda r, a=ask: self._drained(a, r))
        page.runJavaScript(PROBE_JS, 0, lambda r, a=ask: self._probed(a, r))

    def _drained(self, ask: _Ask, raw) -> None:
        if ask is not self.cur or not raw:
            return
        try:
            self.answers += [a for a in json.loads(raw) if isinstance(a, dict)]
        except ValueError:
            pass

    def _probed(self, ask: _Ask, raw) -> None:
        if ask is not self.cur:
            return
        try:
            p = json.loads(raw) if raw else {}
        except ValueError:
            p = {}
        spent = time.monotonic() - self.t0
        was = self.checking
        self.checking = bool(CHECK.search(f"{p.get('t', '')} {p.get('x', '')}")) and int(p.get("n") or 0) < 8
        if self.checking or was:
            self.win._side_shown()
        if self.checking:
            if spent > CHECK_S:
                self._answer(ask, ("", [], "the site's browser check wasn't answered"))
            return
        now = (p.get("h"), p.get("n"), len(self.answers), p.get("r"))
        self.same = self.same + 1 if now == self.seen and p.get("r") == "complete" else 0
        self.seen = now
        self.view.page().runJavaScript(SCROLL_JS, 0, lambda _r: None)
        if (self.same >= SETTLE_POLLS and spent > 4) or spent > PAGE_S:
            self.view.page().runJavaScript("document.documentElement.outerHTML", 0,
                                           lambda html, a=ask: self._answer(a, (html or "", list(self.answers), ""))
                                           if a is self.cur else None)

    def download(self, item) -> None:
        ask = self.cur
        self.item = item
        path = os.path.join(self.win.tmp, f"d{time.monotonic_ns()}")
        item.setDownloadDirectory(os.path.dirname(path))
        item.setDownloadFileName(os.path.basename(path))
        item.isFinishedChanged.connect(lambda a=ask, i=item, p=path: self._downloaded(a, i, p))
        item.accept()

    def _downloaded(self, ask: _Ask, item, path: str) -> None:
        if not item.isFinished() or ask.done.is_set():
            return
        data, why = None, ""
        if item.state() == QWebEngineDownloadRequest.DownloadState.DownloadCompleted:
            try:
                with open(path, "rb") as f:
                    data = f.read()
            except OSError as e:
                why = str(e)
            if data is not None and CHECK.search(data[:2000].decode("utf-8", "replace")) and b"<html" in data[:4000].lower():
                data, why = None, "the site sent its check page instead"
        else:
            why = item.interruptReasonString() or "the browser's download failed"
        try:
            os.remove(path)
        except OSError:
            pass
        self._answer(ask, (data, why))


class NebraskaVolleyballWindow(QMainWindow):
    finished = Signal(str, list)              # (the folder, the files written) after each run

    def __init__(self, folder: str, tags=None, parent=None, coll: nv.Collection = nv.NEBRASKA) -> None:
        super().__init__(parent)
        self.coll = coll
        self.folder = folder
        self.tags = tags
        self.running = self.stopping = self.closed = False
        self.settings = app_identity.settings()
        self.galleries, self.list_doc = nv.load_list(coll=coll)
        self.rows: dict[str, QTreeWidgetItem] = {}
        self.group_rows: dict[str, QTreeWidgetItem] = {}
        self.results: dict[str, nv.Outcome] = {}
        self.written: list[str] = []
        self.todo = self.done = 0
        self.thread: threading.Thread | None = None
        self.bridge = _Bridge()
        self.bridge.told.connect(self._told)
        self.bridge.ask.connect(self._asked)
        self.asks: collections.deque[_Ask] = collections.deque()
        self.reading: set[str] = set()                    # galleries being read now (up to nv.GALLERIES at once)
        self.tmp = tempfile.mkdtemp(prefix=f"photo-browser-{coll.key}-")
        self.setWindowTitle(f"{coll.title} Photos")
        self.resize(1180, 800)
        self._build()
        self._fill()
        self._sum_up()

    # -- the window

    def _build(self) -> None:
        central = QWidget()
        outer = QVBoxLayout(central)
        top = QHBoxLayout()
        self.where = QLabel()
        self.where.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        change = QPushButton("Change…")
        change.setToolTip("Choose another folder to download into")
        change.clicked.connect(self.change_folder)
        top.addWidget(self.where, 1)
        top.addWidget(change)
        outer.addLayout(top)

        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Gallery", "Date", "From", "Photos", ""])
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.itemChanged.connect(self._ticked)
        self.tree.itemSelectionChanged.connect(self._buttons)
        self.tree.itemDoubleClicked.connect(lambda item, _c: self.open_page(item))
        self.split.addWidget(self.tree)
        self.side = QWidget()
        side = QVBoxLayout(self.side)
        side.setContentsMargins(0, 0, 0, 0)
        self.side_note = QLabel("A site is read in a browser. If it shows a check, answer it here — the download waits.")
        self.side_note.setWordWrap(True)
        side.addWidget(self.side_note)
        self.slots: list[_Slot] = []
        if WEB:
            stack = QSplitter(Qt.Orientation.Vertical)
            for _ in range(nv.BROWSERS):
                slot = _Slot(self)
                stack.addWidget(slot.view)
                slot.view.hide()
                self.slots.append(slot)
            profile().downloadRequested.connect(self._download_asked)
            side.addWidget(stack, 1)
        self.side.hide()
        self.split.addWidget(self.side)
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 2)
        outer.addWidget(self.split, 1)

        opts = QHBoxLayout()
        self.newer_box = QCheckBox("Look for galleries newer than the list")
        self.newer_box.setToolTip(f"Asks {self.coll.feed_name or 'the site'} for galleries published since the list "
                                  f"was made ({self.list_doc.get('read', '')})")
        self.newer_box.setChecked(self.settings.value(f"{self.coll.key}/newer", True, type=bool))
        self.newer_box.setVisible(bool(self.coll.feed_group and self.list_doc.get("feeds")))
        self.again_box = QCheckBox("Check finished galleries again")
        self.again_box.setToolTip("Go through galleries already read to the end, in case photos were added")
        self.dead_box = QCheckBox("Try links the list calls dead")
        self.dead_box.toggled.connect(lambda _on: self._sum_up())
        self.without_box = QCheckBox("Also games she didn't play")
        self.without_box.setToolTip("Galleries of games the list says she sat out (injured) — left out unless ticked")
        self.without_box.toggled.connect(lambda _on: self._sum_up())
        self.without_box.setVisible(any(g.status == "without" for g in self.galleries))
        for b in (self.newer_box, self.again_box, self.dead_box, self.without_box):
            opts.addWidget(b)
        opts.addStretch(1)
        outer.addLayout(opts)

        self.status = QLabel()
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.hide()
        outer.addWidget(self.bar)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(4000)
        self.log.setPlaceholderText("What couldn't be read or downloaded is listed here.")
        self.log.setFixedHeight(110)
        outer.addWidget(self.log)

        row = QHBoxLayout()
        self.go_btn = QPushButton("Download")
        self.go_btn.setDefault(True)
        self.go_btn.clicked.connect(self.download_all)
        self.sel_btn = QPushButton("Download Selected")
        self.sel_btn.clicked.connect(self.download_selected)
        self.retry_btn = QPushButton("Try Failed Again")
        self.retry_btn.clicked.connect(self.retry_failed)
        self.page_btn = QPushButton("Open Gallery Page")
        self.page_btn.setToolTip("Open the highlighted gallery in your browser")
        self.page_btn.clicked.connect(lambda: self.open_page(self.tree.currentItem()))
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop)
        for b in (self.go_btn, self.sel_btn, self.retry_btn):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.page_btn)
        row.addWidget(self.stop_btn)
        outer.addLayout(row)
        self.setCentralWidget(central)

    def _fill(self) -> None:
        self.tree.blockSignals(True)
        on = self.settings.value(f"{self.coll.key}/groups", "") or ",".join(k for k, _ in self.coll.groups)
        on = set(str(on).split(","))
        for key, name in self.coll.groups:
            top = QTreeWidgetItem([name])
            top.setFlags(top.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            top.setCheckState(0, Qt.CheckState.Checked if key in on else Qt.CheckState.Unchecked)
            top.setData(0, Qt.ItemDataRole.UserRole, key)
            self.tree.addTopLevelItem(top)
            self.group_rows[key] = top
        for g in self.galleries:
            self._add_row(g)
        for key, top in self.group_rows.items():
            top.setText(3, str(top.childCount()))
            top.setExpanded(key == self.coll.open_group)
        self.tree.blockSignals(False)
        for c, w in enumerate((430, 90, 130, 60)):
            self.tree.setColumnWidth(c, w)
        self._show_folder()

    def _add_row(self, g: nv.Gallery) -> QTreeWidgetItem:
        item = QTreeWidgetItem([g.event or g.url, g.date or "—", g.outlet, str(g.count) if g.count else "",
                                {"dead": "the list calls this link dead", "new": "newer than the list",
                                 "without": "she didn't play", "seen": "not checked — the site turns away a plain look",
                                 }.get(g.status, "")])
        item.setData(0, Qt.ItemDataRole.UserRole, g.url)
        item.setToolTip(0, g.url)
        self.group_rows[g.group].addChild(item)
        self.rows[g.url] = item
        return item

    def _show_folder(self) -> None:
        there = os.path.isdir(self.folder)
        self.where.setText(f"Into <b>{self.folder}</b>" + ("" if there else " — made by the first download"))

    def change_folder(self) -> None:
        if self.running:
            return
        start = self.folder if os.path.isdir(self.folder) else os.path.dirname(self.folder)
        picked = QFileDialog.getExistingDirectory(self, f"Download {self.coll.title} photos into", start)
        if not picked:
            return
        name = self.coll.folder
        self.folder = picked if os.path.basename(picked) == name else os.path.join(picked, name)
        self.settings.setValue(f"{self.coll.key}/folder", self.folder)
        self._show_folder()

    # -- what's chosen

    def options(self) -> nv.Options:
        groups = {k for k, top in self.group_rows.items() if top.checkState(0) == Qt.CheckState.Checked}
        return nv.Options(groups=groups, dead=self.dead_box.isChecked(), again=self.again_box.isChecked(),
                          without=self.without_box.isChecked())

    def _ticked(self, item: QTreeWidgetItem, _column: int) -> None:
        if item.parent() is None:
            self.settings.setValue(f"{self.coll.key}/groups", ",".join(sorted(self.options().groups)))
            self._sum_up()

    def _sum_up(self) -> None:
        if self.running:
            return
        chosen = nv.chosen(self.galleries, self.options())
        said = [g.count for g in chosen if g.count]
        text = f"{len(chosen):,} galleries in the ticked groups"
        if said:
            text += f" — the {len(said):,} that say how many hold {sum(said):,} photos"
        self.status.setText(text + ". Photos already in the folder are skipped.")
        self._buttons()

    def _buttons(self) -> None:
        picked = [i for i in self.tree.selectedItems() if i.parent() is not None]
        failed = self._failed()
        self.go_btn.setEnabled(not self.running)
        self.sel_btn.setEnabled(not self.running and bool(picked))
        self.retry_btn.setEnabled(not self.running and bool(failed))
        self.retry_btn.setText(f"Try {len(failed)} Failed Again" if failed else "Try Failed Again")
        self.page_btn.setEnabled(bool(picked))
        self.stop_btn.setEnabled(self.running and not self.stopping)

    def _failed(self) -> list[nv.Gallery]:
        return [g for g in self.galleries if g.url in self.results and (self.results[g.url].why or self.results[g.url].failed)]

    def open_page(self, item: QTreeWidgetItem | None) -> None:
        url = item.data(0, Qt.ItemDataRole.UserRole) if item is not None and item.parent() is not None else None
        if url:
            QDesktopServices.openUrl(QUrl(url))

    # -- running

    def download_all(self) -> None:
        opts = self.options()
        if not opts.groups:
            self.status.setText("Tick at least one group of galleries first.")
            return
        self._start(nv.chosen(self.galleries, opts), opts, newer=self.newer_box.isVisible() and self.newer_box.isChecked()
                    and self.coll.feed_group in opts.groups)

    def download_selected(self) -> None:
        urls = [i.data(0, Qt.ItemDataRole.UserRole) for i in self.tree.selectedItems() if i.parent() is not None]
        opts = self.options()
        opts.again = True                               # asked for by name: gone through again
        self._start([g for g in self.galleries if g.url in urls], opts, newer=False)

    def retry_failed(self) -> None:
        opts = self.options()
        opts.again = True
        self._start(self._failed(), opts, newer=False)

    def _start(self, galleries: list[nv.Gallery], opts: nv.Options, newer: bool) -> None:
        if self.running or (not galleries and not newer):
            return
        try:
            import simpcity as sc
            sc.make_folder(self.folder)
        except OSError as e:
            QMessageBox.warning(self, self.windowTitle(), f"Couldn't make “{self.folder}”: {e}")
            return
        self.settings.setValue(f"{self.coll.key}/folder", self.folder)
        self.settings.setValue(f"{self.coll.key}/newer", self.newer_box.isChecked())
        self._show_folder()
        self.running, self.stopping = True, False
        self.written = []
        self.todo, self.done = len(galleries), 0
        self.bar.setRange(0, max(1, self.todo))
        self.bar.setValue(0)
        self.bar.show()
        for g in galleries:
            self._mark(g.url, "Waiting")
        self._buttons()
        stop = lambda: self.stopping or self.closed  # noqa: E731
        tell = lambda what, **facts: self.bridge.told.emit(what, facts)  # noqa: E731
        browser = _Browser(self.bridge, stop) if WEB else None

        def work() -> None:
            todo = list(galleries)
            if newer:
                tell("note", text=f"Asking {self.coll.feed_name} for galleries newer than the list…")
                fresh, why = nv.newer(self.list_doc, self.galleries, stop)
                tell("newer", galleries=fresh, why=why)
                todo += fresh
            run = nv.Run(self.folder, opts, browser, tell, stop, self.list_doc, coll=self.coll)
            if not run.tool:
                tell("note", text="ExifTool isn't installed: photos keep what they carry, but a missing date or "
                                  "caption can't be written into the file (file dates are still set).")
            run.run(todo)
            tell("end")

        self.thread = threading.Thread(target=work, name=f"{self.coll.key}-galleries", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        if self.running:
            self.stopping = True
            self.status.setText("Stopping after the photos now on their way…")
            self._buttons()

    def _mark(self, url: str, text: str, bad: bool = False) -> None:
        item = self.rows.get(url)
        if item is None:
            return
        item.setText(4, text)
        item.setForeground(4, QBrush(QColor("#c0392b")) if bad else QBrush())

    def _told(self, what: str, f: dict) -> None:
        if self.closed:
            return
        g: nv.Gallery | None = f.get("g")
        if what == "note":
            self.status.setText(f["text"])
            self.log.appendPlainText(f["text"])
        elif what == "newer":
            fresh = f["galleries"]
            for n in fresh:
                self.galleries.append(n)
                self._add_row(n)
                self._mark(n.url, "Waiting")
            self.todo += len(fresh)
            self.bar.setRange(0, max(1, self.todo))
            if fresh:
                self.log.appendPlainText(f"{len(fresh)} galleries newer than the list were found and added.")
            elif f["why"]:
                self.log.appendPlainText(f"Couldn't ask for newer galleries: {f['why']}")
        elif what == "gallery" and g:
            self._mark(g.url, "Reading…")
            self.reading.add(g.url)
            self._say_reading(g)
            item = self.rows.get(g.url)
            if item is not None:
                self.tree.scrollToItem(item)
        elif what == "progress" and g:
            self._mark(g.url, f"{f['done']} of {f['total']}")
        elif what == "saved" and g:
            self.written += f["paths"]
            if self.tags is not None:
                try:
                    self.tags.add(f["paths"], [self.coll.tag])
                except OSError as e:
                    self.log.appendPlainText(f"Couldn't save the “{self.coll.tag}” tag: {e}")
        elif what == "finished" and g:
            self._finished(g, f["outcome"])
        elif what == "end":
            self._end()

    def _say_reading(self, g: nv.Gallery | None = None) -> None:
        now = [x for x in self.galleries if x.url in self.reading]
        if not now:
            return
        g = g if g is not None and g.url in self.reading else now[-1]
        more = f" and {len(now) - 1} more" if len(now) > 1 else ""
        self.status.setText(f"{self.done:,} of {self.todo:,} done — reading {g.date} {g.event} ({g.outlet}){more}")

    def _finished(self, g: nv.Gallery, out: nv.Outcome) -> None:
        self.reading.discard(g.url)
        self._say_reading()
        self.results[g.url] = out
        self.done += 1
        self.bar.setValue(self.done)
        name = f"{g.date} {g.event} — {g.outlet}".strip()
        if out.why:
            self._mark(g.url, f"Couldn't be read: {out.why}", bad=True)
            self.log.appendPlainText(f"{name}: couldn't be read — {out.why}\n    {g.url}")
            return
        if out.how == "read before":
            self._mark(g.url, f"Here already ({out.had})" if out.had else "Here already")
            return
        bits = [f"{len(out.new)} new"] if out.new else []
        if out.had:
            bits.append(f"{out.had} here already")
        if out.small:
            bits.append(f"{out.small} thumbnails left out")
        if out.failed:
            bits.append(f"{len(out.failed)} failed")
            self.log.appendPlainText(f"{name}: " + "; ".join(out.failed[:6]) + (" …" if len(out.failed) > 6 else ""))
        self._mark(g.url, ", ".join(bits) or "Nothing new", bad=bool(out.failed))
        item = self.rows.get(g.url)
        if item is not None and out.total:
            item.setText(3, str(out.total))

    def _end(self) -> None:
        self.running = self.stopping = False
        self.reading.clear()
        self.bar.hide()
        self.side.hide()
        failed = self._failed()
        new = len(self.written)
        text = (f"{new:,} new photo{'' if new == 1 else 's'} in “{os.path.basename(self.folder)}”, tagged “{self.coll.tag}”."
                if new else "Nothing new — every photo found is already in the folder.")
        if failed:
            text += f" {len(failed)} galler{'y' if len(failed) == 1 else 'ies'} couldn't be read or lost photos — see below, or Try Failed Again."
        self.status.setText(text)
        self._buttons()
        self.finished.emit(self.folder, list(self.written))

    # -- the browsers, for the run (up to BROWSERS at once — one per gallery being read)

    def _asked(self, ask: _Ask) -> None:
        self.asks.append(ask)
        self._dispatch()

    def _dispatch(self) -> None:
        for slot in self.slots:
            if not self.asks:
                break
            if slot.cur is None:
                slot.take(self.asks.popleft())
        self._side_shown()

    def _side_shown(self) -> None:
        busy = [sl for sl in self.slots if sl.cur is not None and sl.cur.kind == "page"]
        for sl in self.slots:
            sl.view.setVisible(sl in busy)
        checking = [sl for sl in busy if sl.checking]
        if checking:
            left = max(0, int(CHECK_S - (time.monotonic() - checking[0].t0)))
            self.side_note.setText(f"A site is asking to check the browser — answer it in the panel{'s' if len(checking) > 1 else ''} "
                                   f"below; the download waits ({left} s).")
        else:
            n = len(busy)
            self.side_note.setText(f"Reading {n} galler{'y' if n == 1 else 'ies'} in the browser. If a site shows a "
                                   "check, answer it here — the download waits.")
        self.side.setVisible(bool(busy))

    def _download_asked(self, item) -> None:
        """The profile's downloads: each goes to the slot whose page asked for it, else the one waiting for one."""
        page = item.page() if hasattr(item, "page") else None
        slot = next((sl for sl in self.slots if page is not None and sl.view.page() is page), None) or \
            next((sl for sl in self.slots if sl.cur is not None and sl.cur.kind == "data" and sl.item is None), None)
        if slot is None or slot.cur is None or slot.cur.kind != "data" or slot.item is not None:
            item.cancel()                              # nothing here asked for it
            return
        slot.download(item)

    def closeEvent(self, event) -> None:  # noqa: N802 — Qt override
        if self.running and not self.stopping:
            r = QMessageBox.question(self, self.windowTitle(), "Stop the download and close?\n\nWhat's in the folder "
                                     "stays; the rest comes the next time you press Download.")
            if r != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self.closed = self.stopping = True
        for slot in self.slots:
            slot.poll.stop()
            if slot.cur is not None:
                slot.cur.done.set()
            slot.cur = None
        for ask in self.asks:
            ask.done.set()
        self.asks.clear()
        if self.written:
            self.finished.emit(self.folder, list(self.written))
        super().closeEvent(event)
