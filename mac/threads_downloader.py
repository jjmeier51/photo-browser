#!/usr/bin/env python3
"""Photo Browser for Mac ▸ Download ▸ "Download Threads Profile…" — the window (threads.py reads the profile,
social.py downloads).

    python3 mac/threads_downloader.py "/Volumes/SSD/Jane Doe" [handle]

Type a profile's name (or paste its link), press Open, and **sign in to Threads in the page on the left** — Threads
shows only a profile's first few posts to someone who isn't signed in. Then press Download: the window goes
through the profile's tabs — Media, Threads, Replies (and Reposts, if ticked) — scrolling each the way a person
would, and every photo and video the profile posted comes down as the page loads it, at the largest size Threads
has, into `<folder>/Threads/<handle>` with the post's date and words and the "threads" tag.

The page on the left is a real browser with its own lasting profile (the sign-in survives restarts). Nothing is
asked of Threads but what that page asks itself as it's scrolled; a check or a sign-in, when Threads wants one, is
answered there by the person and the download goes on by itself after. A later run stops a tab once it reaches
posts already downloaded (the folder's `.threads.json`), so it only costs what's new.

Pictures are fetched with plain requests that say what they are; if the picture server turns those away, the same
address is downloaded by the window's own browser instead.
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from collections import deque
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal  # noqa: E402
from PySide6.QtWidgets import (QApplication, QCheckBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow,  # noqa: E402
                               QPlainTextEdit, QProgressBar, QPushButton, QSplitter, QVBoxLayout, QWidget)
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript  # noqa: E402
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402

import app_identity  # noqa: E402
import fanfix  # noqa: E402
import fanfix_downloader as fx  # noqa: E402 — its browser-download jobs (`_Job`, `_on_download`) are reused as they are
import simpcity as sc  # noqa: E402
import social  # noqa: E402
import threads  # noqa: E402

LANES = 4                     # photos and videos downloaded at once (the picture server's files, not Threads' pages)
TICK_MS = 1500                # how often what the page loaded is read, and the page moved on one step
WARM_TICKS = 2                # a page just opened is left to settle this long before it's scrolled
IDLE_TICKS = 8                # scrolled this many times with nothing new and no taller: the end of the tab
SAVE_S = 60                   # the record and the tags are brought up to date this often during a run
KEPT_BYTES = 30_000_000       # how much of what the page loaded is kept for Save Page Report

_PROFILE: QWebEngineProfile | None = None


def profile() -> QWebEngineProfile:
    """Threads' own lasting browser profile (a sign-in survives restarts), with the watching script put into every
    page before the page's own, and its downloads handed to their jobs."""
    global _PROFILE
    if _PROFILE is None:
        _PROFILE = QWebEngineProfile("threads", QApplication.instance())
        _PROFILE.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
        script = QWebEngineScript()
        script.setName("photobrowser-watch")
        script.setSourceCode(fanfix.HOOK_JS)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(False)
        _PROFILE.scripts().insert(script)
        _PROFILE.downloadRequested.connect(fx._on_download)
    return _PROFILE


class _Bridge(QObject):
    call = Signal(object, object)             # (function, argument) — run on the window's thread


class _Walk:
    """One run through a profile's tabs."""

    def __init__(self, first: bool, thorough: bool) -> None:
        self.first = first                    # the profile has never been gone through to its end
        self.thorough = thorough              # every tab to its very end, whatever it shows (asked for)
        self.looking = True                   # the profile's main page is open to find its tabs; nothing scrolled yet
        self.queue: list[str] = []            # tabs still to go through
        self.addresses: dict[str, str] = {}   # tab → its address
        self.tab: str | None = None
        self.ticks = 0                        # since the tab was opened
        self.idle = 0
        self.height = 0
        self.box = None                       # how tall the part of the page that scrolls was, the last step
        self.away = 0                         # ticks the page has been somewhere else
        self.reloads = 0
        self.guessed: set[str] = set()        # tabs whose address was made up (the page showed no link to them)
        self.fresh = False                    # something new was read since the last tick
        self.ended_whole = False              # some tab was read to its very end and had posts
        self.complete = True                  # no tab was cut short by a stop, a wall or a page that wouldn't open
        self.waiting = ""                     # what the page is asking the person ("" = nothing)
        self.reading_done = False
        self.opened = 0                       # tabs opened so far
        self.wall = False                     # the page asked to sign in where a tab ended


class ThreadsWindow(QMainWindow):
    finished = Signal(str, list)              # (the profile's folder, the files written) after each run

    def __init__(self, folder: str, start: str = "", tags=None, parent=None) -> None:
        super().__init__(parent)
        self.person = Path(folder)
        self.tags = tags
        self.running = self.stopping = self.closed = False
        self.settings = app_identity.settings()
        self.exiftool = sc.find_exiftool()
        self.bridge = _Bridge()
        self.bridge.call.connect(lambda fn, value: fn(value), Qt.ConnectionType.QueuedConnection)
        self.handle = ""
        self.dest = self.person
        self.record: social.Record | None = None
        self.reader: threads.Reader | None = None
        self.walk: _Walk | None = None
        self.state: dict = {}
        self.kept: deque = deque()                        # (address, kind, text) of what the page loaded, for the report
        self.kept_bytes = 0
        self.parsing = 0
        self.outstanding = 0
        self.left: dict[str, list[int]] = {}              # post → [files still to come, files that failed]
        self.written: list[str] = []
        self.upscaled: list[str] = []
        self.failed: list[tuple[str, str]] = []
        self.unsaved: set[str] = set()
        self._tagged: set[str] = set()
        self.counts = {"photos": 0, "videos": 0, "present": 0, "known": 0}
        self.last_save = 0.0
        self.by_browser = False
        self.exif = None
        self.opts = social.Options()
        self.want = (True, True)
        self.tmp = tempfile.mkdtemp(prefix="photo-browser-threads-")
        self.reads = concurrent.futures.ThreadPoolExecutor(1, thread_name_prefix="threads-read")
        self.pool: concurrent.futures.ThreadPoolExecutor | None = None
        self.heavy = threading.Lock()
        self.tries = [dict(threads.HEAD)]
        self.setWindowTitle(f"Threads — {self.person.name}")
        self.resize(1280, 860)

        self.view = QWebEngineView()
        self.view.setPage(QWebEnginePage(profile(), self.view))
        self.view.urlChanged.connect(self._url_changed)

        self.field = QLineEdit()
        self.field.setPlaceholderText("A profile's name (@jane), or its link")
        self.field.returnPressed.connect(self.open_profile)
        open_btn = QPushButton("Open")
        open_btn.setToolTip("Opens the profile in the page below — sign in to Threads there first, if it asks")
        open_btn.clicked.connect(self.open_profile)
        self.go = QPushButton("Download")
        self.go.setObjectName("Primary")
        self.go.setDefault(True)
        self.go.clicked.connect(self.start)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop)
        self.stop_btn.setEnabled(False)
        top = QHBoxLayout()
        top.addWidget(QLabel("Profile"))
        top.addWidget(self.field, 1)
        top.addWidget(open_btn)
        top.addWidget(self.stop_btn)
        top.addWidget(self.go)

        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        big = self.summary.font()
        big.setPointSizeF(big.pointSizeF() * 1.25)
        self.summary.setFont(big)
        self.hint = QLabel("Sign in to Threads in the page on the left — it shows only a profile's first few posts to "
                           "someone who isn't signed in. Then press Download: every photo and video the profile "
                           "posted is downloaded as the page is gone through.")
        self.hint.setWordWrap(True)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(4000)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(8, 0, 0, 0)
        rl.addWidget(self.summary)
        rl.addWidget(self.hint)
        rl.addWidget(self.log, 1)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self.view)
        split.addWidget(right)
        split.setStretchFactor(0, 6)
        split.setStretchFactor(1, 4)
        split.setSizes([760, 520])

        self.photos_box = self._box("Photos", "threads/photos", True, "Download the profile's photos")
        self.videos_box = self._box("Videos", "threads/videos", True, "Download the profile's videos")
        self.reposts_box = self._box("Reposts too", "threads/reposts", False,
                                     "Other people's posts the profile passed on — into a “Reposts” folder inside "
                                     "the profile's, each under its own poster's name")
        self.whole_box = self._box("Go through the whole profile again", "threads/whole", False,
                                   "A run normally stops a tab once it reaches posts already downloaded. Ticked: every "
                                   "tab is gone through to its end, for anything missed.")
        self.up_box = self._box("Upscale photos 2×", "threads/upscale", False,
                                "Each photo is enlarged as it arrives — Real-ESRGAN when an upscaler is installed (the "
                                "one AI Upscale uses), else a plain enlargement. Upscaled photos get the “upscaled” tag.")
        self.engine = self._find_engine()
        report_btn = QPushButton("Save Page Report…")
        report_btn.setToolTip("Writes down the layout of what the page has loaded — names and kinds of values, never "
                              "the values — to this Mac's logs folder. For when a profile comes up empty.")
        report_btn.clicked.connect(self.save_report)
        opts = QHBoxLayout()
        for w in (self.photos_box, self.videos_box, self.reposts_box, self.whole_box, self.up_box):
            opts.addWidget(w)
            opts.addSpacing(10)
        opts.addStretch(1)
        opts.addWidget(report_btn)

        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setFixedWidth(220)
        self.bar.hide()
        prog = QHBoxLayout()
        prog.addWidget(self.status, 1)
        prog.addWidget(self.bar)

        box = QWidget()
        lay = QVBoxLayout(box)
        lay.addLayout(top)
        lay.addWidget(split, 1)
        lay.addLayout(opts)
        lay.addLayout(prog)
        self.setCentralWidget(box)

        self.timer = QTimer(self)
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self._tick)
        self.timer.start()
        known = threads.clean_handle(start) or threads.handle_of_folder(self.person)
        if known:
            self.field.setText("@" + known)
            self.open_profile()
        else:
            self.view.load(QUrl(threads.SITE))
            self._say("Type a profile's name above and press Open.")
        if not self.exiftool:
            self._log("ExifTool isn't installed, so a post's date only goes on the file's dates and its words don't go "
                      "into the files (install it with: brew install exiftool).")

    # ------------------------------------------------------------------ small helpers
    def _box(self, text: str, key: str, default: bool, tip: str) -> QCheckBox:
        box = QCheckBox(text)
        box.setToolTip(tip)
        box.setChecked(str(self.settings.value(key, "true" if default else "false")) == "true")
        box.toggled.connect(lambda on, key=key: self.settings.setValue(key, "true" if on else "false"))
        return box

    def _log(self, line: str) -> None:
        self.log.appendPlainText(time.strftime("%H:%M:%S ") + line)

    def _say(self, line: str) -> None:
        self.status.setText(line)

    def _find_engine(self):
        try:
            import ai_upscale
            return ai_upscale.find_engine(self.settings.value("upscale/engine") or None)
        except Exception:  # noqa: BLE001 — no upscaler: the plain enlargement
            return None

    def _on_site(self) -> bool:
        return threads.on_site(self.view.url().host())

    def _summary(self) -> None:
        if not self.handle:
            self.summary.setText("")
            return
        r, c = self.reader, self.counts
        found = len(r.posts) if r else 0
        lines = [f"@{self.handle}"]
        if c["known"]:
            lines.append(f"{c['known']:,} post(s) downloaded before")
        if self.running or found or c["photos"] or c["videos"]:
            lines.append(f"{found:,} new post(s) with photos or videos found")
            got = f"{c['photos']:,} photo(s) and {c['videos']:,} video(s) downloaded"
            if self.outstanding:
                got += f" · {self.outstanding:,} to come"
            lines.append(got)
            if self.failed:
                lines.append(f"{len(self.failed):,} couldn't be had")
        self.summary.setText("\n".join(lines))

    # ------------------------------------------------------------------ the profile
    def open_profile(self) -> None:
        if self.running:
            return
        handle = threads.clean_handle(self.field.text())
        if not handle:
            self._say("That isn't a profile's name or link — a name looks like “@jane”, a link like threads.com/@jane.")
            return
        self._set_profile(handle)
        self.view.load(QUrl(threads.profile_url(handle)))

    def _url_changed(self, url: QUrl) -> None:
        if self.running or not self._on_site():
            return
        text = url.toString()
        handle = threads.clean_handle(text) if "/@" in text else ""
        if handle and handle.lower() != self.handle.lower():
            self._set_profile(handle)                         # the person went to another profile in the page

    def _set_profile(self, handle: str) -> None:
        self.handle = handle
        self.field.setText("@" + handle)
        self.dest = threads.destination(self.person, handle)
        try:
            self.record = threads.record(self.dest)
        except OSError:
            self.record = None
        self.reader = None
        self.counts = {"photos": 0, "videos": 0, "present": 0,
                       "known": len(self.record.downloaded) if self.record is not None else 0}
        self.failed = []
        self.setWindowTitle(f"Threads — @{handle}")
        self._say(f"@{handle} — sign in to Threads in the page if it asks, then press Download.")
        self._summary()

    # ------------------------------------------------------------------ a run
    def start(self) -> None:
        if self.running:
            return
        handle = threads.clean_handle(self.field.text())
        if not handle:
            self._say("Type a profile's name first — like “@jane”.")
            return
        if handle.lower() != self.handle.lower():
            self._set_profile(handle)
        self.want = (self.photos_box.isChecked(), self.videos_box.isChecked())
        if not any(self.want):
            self._say("Tick Photos or Videos (or both) first.")
            return
        try:
            sc.make_folder(self.dest)
            self.record = threads.record(self.dest)
        except OSError as e:
            self._say(f"Couldn't make the folder “{self.dest}”: {e.strerror or e}")
            return
        done = set(self.record.downloaded)
        first = not self.record.get("walked")
        self.reader = threads.Reader(handle, done, self.reposts_box.isChecked(), str(self.record.get("user_id") or ""))
        self.reader.begin_tab()
        self.walk = _Walk(first, self.whole_box.isChecked())
        self.running, self.stopping = True, False
        self.written, self.upscaled, self.failed = [], [], []
        self.unsaved, self.left = set(), {}
        self.counts = {"photos": 0, "videos": 0, "present": 0, "known": len(done)}
        self.outstanding = 0
        self.last_save = time.monotonic()
        up = self.up_box.isChecked()
        if up:
            import upscale_methods
            self.opts = social.Options(photos_2x=True, ai=self.engine is not None,
                                       method=upscale_methods.default(self.engine), factor=2,
                                       texture=upscale_methods.TEXTURE)
        else:
            self.opts = social.Options()
        self.pool = concurrent.futures.ThreadPoolExecutor(LANES, thread_name_prefix="threads")
        self.exif = sc.ExifSession(self.exiftool) if self.exiftool else None
        self.go.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.bar.setRange(0, 0)
        self.bar.show()
        self._log(f"@{handle} → {self.dest}" + ("" if first or self.walk.thorough else " — stopping each tab at posts already here"))
        self._say(f"Opening @{handle}'s profile…")
        self.view.load(QUrl(threads.profile_url(handle)))
        self._summary()

    def stop(self) -> None:
        if not self.running or self.stopping:
            return
        self.stopping = True
        self.stop_btn.setEnabled(False)
        if self.walk is not None:
            self.walk.complete = False
            self.walk.queue = []
            self.walk.reading_done = True
        self._say("Stopping — the files in hand are finished first…")
        if self.pool is not None:
            self.pool.shutdown(wait=False, cancel_futures=True)
        self._maybe_finish()

    # ------------------------------------------------------------------ reading the page, every tick
    def _tick(self) -> None:
        if self.closed:
            return
        if not self.running:
            if self._on_site():
                self.view.page().runJavaScript(threads.STATE_JS, 0, self._idle_state)
            return
        if time.monotonic() - self.last_save >= SAVE_S:
            self._save()
        if self.walk is None or self.walk.reading_done:
            self._maybe_finish()
            return
        if not self._on_site():                 # (signing in by Instagram takes the page there for a while)
            self._wait("The page has left Threads — if it's a sign-in, finish it there; the download goes on once "
                       "the page is back on Threads.")
            self.walk.away = 0
            return
        self.view.page().runJavaScript(fanfix.DRAIN_JS, 0, self._drained)

    def _idle_state(self, raw) -> None:
        try:
            state = json.loads(raw) if isinstance(raw, str) else {}
        except ValueError:
            state = {}
        if isinstance(state, dict):
            self.state = state

    def _drained(self, raw) -> None:
        if self.closed or self.walk is None:
            return
        try:
            answers = json.loads(raw) if isinstance(raw, str) else []
        except ValueError:
            answers = []
        texts: list[str] = []
        for a in answers if isinstance(answers, list) else []:
            if isinstance(a, dict) and isinstance(a.get("t"), str):
                texts.append(a["t"])
                self._keep(str(a.get("u") or ""), str(a.get("k") or ""), a["t"])
        if texts and not self.walk.reading_done:
            self.parsing += 1
            # read as the tab the page is really on — and, when it's somewhere else (the home feed after a sign-in),
            # by the strictest rule: only posts that name the profile as their poster
            here = threads.tab_of(self.view.url().toString(), self.handle)
            tab = here if here is not None else threads.REPLIES
            fut = self.reads.submit(self._read, self.reader, texts, tab, self.dest, self.handle, self.want)
            fut.add_done_callback(lambda f: self.bridge.call.emit(self._read_done, f))
        if isinstance(answers, list) and len(answers) >= 60:      # more waiting: taken before going on
            self.view.page().runJavaScript(fanfix.DRAIN_JS, 0, self._drained)
            return
        self.view.page().runJavaScript(threads.STATE_JS, 0, self._state)

    def _keep(self, url: str, kind: str, text: str) -> None:
        text = text[:3_000_000]
        self.kept.append((url, kind, text))
        self.kept_bytes += len(text)
        while self.kept_bytes > KEPT_BYTES and len(self.kept) > 1:
            self.kept_bytes -= len(self.kept.popleft()[2])

    @staticmethod
    def _read(reader, texts, tab, dest, handle, want):
        """(the reading thread) The posts these answers add, each with its downloads and which are still to fetch."""
        out = []
        before = len(reader.every)
        for text in texts:
            for post in reader.read_text(text, tab):
                items = threads.items_for(post, dest, handle, *want)
                todo = [i for i in items if not os.path.lexists(i.folder / i.filename)]
                out.append((post, items, todo))
        return out, len(reader.every) > before

    def _read_done(self, fut) -> None:
        self.parsing = max(0, self.parsing - 1)
        if self.closed:
            return
        try:
            found, grew = fut.result()
        except Exception as e:  # noqa: BLE001 — an answer that can't be read isn't the end of the profile
            self._log(f"An answer from the page couldn't be read ({type(e).__name__}).")
            found, grew = [], False
        if self.walk is not None and grew:        # posts not met before (anyone's, words-only too): the page is still giving
            self.walk.fresh = True
        for post, items, todo in found:
            if not items or self.stopping or self.pool is None:
                continue
            if not todo:                                       # every file of it is here already: done
                self.unsaved.add(post.key)
                self.counts["present"] += len(items)
                continue
            self.counts["present"] += len(items) - len(todo)
            self.left[post.key] = [len(todo), 0]
            for item in todo:
                self.outstanding += 1
                try:
                    f = self.pool.submit(social.settle, item, self.tries, self.opts, self.exif,
                                         self.engine if self.opts.photos_2x else None, self.heavy, self._fetch)
                except RuntimeError:                           # the pool was shut (Stop) as this arrived
                    self.outstanding -= 1
                    continue
                f.add_done_callback(lambda f, item=item: self.bridge.call.emit(self._settled, (f, item)))
        self._summary()
        self._maybe_finish()

    def _state(self, raw) -> None:
        walk = self.walk
        if self.closed or walk is None or walk.reading_done:
            return
        try:
            state = json.loads(raw) if isinstance(raw, str) else {}
        except ValueError:
            state = {}
        if not isinstance(state, dict):
            state = {}
        self.state = state
        url, title = str(state.get("url") or ""), str(state.get("title") or "").lower()
        path = QUrl(url).path().lower()
        if title.startswith("just a moment") or "/checkpoint" in path or "/challenge" in path:
            self._wait("Threads is asking something in the page on the left — answer it there; the download goes on "
                       "by itself after.")
            return
        if path.startswith(("/login", "/accounts/login")):
            self._wait("Sign in to Threads in the page on the left — the download goes on by itself after.")
            return
        want = threads.MAIN if walk.looking else walk.tab
        if threads.tab_of(url, self.handle) != want:
            self._off_page(url)
            return
        if walk.waiting:
            self._log("Back on the profile — going on.")
            walk.waiting = ""
        walk.away = 0
        walk.ticks += 1
        settled = state.get("ready") == "complete" and walk.ticks > WARM_TICKS and not self.parsing
        if walk.looking:
            if settled:
                self._tabs_found(state)
            return
        height = int(state.get("height") or 0)
        walk.idle = 0 if (walk.fresh or height != walk.height) else walk.idle + 1
        walk.fresh, walk.height = False, height
        r = self.reader
        name = threads.TAB_NAMES.get(walk.tab, walk.tab.title())
        # A tab may stop at posts already known — unless everything was asked for, or the profile has never been
        # gone through and no tab has been read to its end yet (then "known" would only mean "met a moment ago").
        may_stop = not walk.thorough and (not walk.first or walk.ended_whole)
        if r.enough and may_stop and not self.parsing:
            self._end_tab(f"{name}: reached posts already downloaded — {r.tab_posts:,} post(s) with photos or videos looked at.")
            return
        if walk.idle >= IDLE_TICKS and not self.parsing:
            if state.get("login"):                 # signed out: what the page gave may not be all there is
                walk.complete = False
                if not walk.wall:
                    walk.wall = True
                    self._log("The page is asking to sign in. Threads shows only a profile's first posts to someone who "
                              "isn't signed in — sign in in the page on the left and press Download again for the rest.")
            elif r.tab_posts:
                walk.ended_whole = True
            self._end_tab(f"{name}: the end — {r.tab_posts:,} post(s) with photos or videos.")
            return
        if walk.ticks > WARM_TICKS:
            self.view.page().runJavaScript(fanfix.SCROLL_JS, 0, self._scrolled)
        self._say(f"Going through @{self.handle}'s {name} tab… {len(r.posts):,} new post(s) found so far.")

    def _scrolled(self, raw) -> None:
        """One step down the page: whether it moved, or the part that scrolls grew — either means it isn't the end."""
        walk = self.walk
        if walk is None or self.closed:
            return
        try:
            st = json.loads(raw) if isinstance(raw, str) else {}
        except ValueError:
            st = {}
        if isinstance(st, dict):
            if st.get("moved") or (walk.box is not None and st.get("height") != walk.box):
                walk.fresh = True
            walk.box = st.get("height")

    def _wait(self, line: str) -> None:
        if self.walk is not None and self.walk.waiting != line:
            self.walk.waiting = line
            self._log(line)
        self._say(line)

    def _off_page(self, url: str) -> None:
        """The page isn't on the tab being read (it went somewhere after a sign-in, or the person clicked away):
        the tab is opened again — a few times; then it's left."""
        walk = self.walk
        walk.away += 1
        if walk.away < 2:
            return
        walk.away = 0
        tab = threads.MAIN if walk.looking else walk.tab
        if tab in walk.guessed:
            self._log(f"The profile has no {threads.TAB_NAMES.get(tab, tab)} tab at the usual address — left out.")
            self._next_tab()
            return
        if walk.reloads >= 3:
            walk.complete = False
            self._log(f"The {threads.TAB_NAMES.get(tab, tab)} tab wouldn't stay open — left out this time.")
            if walk.looking:
                walk.looking = False
            self._next_tab()
            return
        walk.reloads += 1
        self.view.load(QUrl(walk.addresses.get(tab) or threads.profile_url(self.handle, tab)))

    def _tabs_found(self, state: dict) -> None:
        """The profile's main page is open and settled: which tabs it has, and the order they're gone through —
        Media first (only posts with pictures: the fewest pages), then the main tab and Replies, each stopping once
        it shows nothing but posts already met."""
        walk = self.walk
        walk.looking = False
        shown = threads.tabs_shown(state.get("tabs"), self.handle)
        walk.addresses = dict(shown)
        if not shown:
            self._log("The page shows no tab links — trying the usual addresses for Media and Replies.")
            shown = {threads.MEDIA: "", threads.REPLIES: ""}
            walk.guessed = {threads.MEDIA, threads.REPLIES, threads.REPOSTED}
        order = [t for t in (threads.MEDIA, threads.MAIN, threads.REPLIES) if t == threads.MAIN or t in shown]
        if self.reader.reposts and (threads.REPOSTED in shown or not walk.addresses):
            order.append(threads.REPOSTED)
        walk.queue = order
        if state.get("login") and not int(state.get("shown") or 0) and not self.reader.posts:
            self._log("The page is asking to sign in and shows no posts — sign in to Threads in the page on the left "
                      "if nothing comes.")
        self._next_tab()

    def _end_tab(self, line: str) -> None:
        self._log(line)
        self._next_tab()

    def _next_tab(self) -> None:
        walk = self.walk
        if not walk.queue or self.stopping:
            walk.reading_done = True
            walk.tab = None
            self._say("Finishing the downloads…" if self.outstanding else "Finishing…")
            self._maybe_finish()
            return
        here = threads.tab_of(self.view.url().toString(), self.handle)
        walk.tab = walk.queue.pop(0)
        walk.ticks = walk.idle = walk.height = walk.away = walk.reloads = 0
        walk.fresh, walk.box = False, None
        if walk.tab == threads.MAIN and here == threads.MAIN and not walk.opened:
            walk.ticks = WARM_TICKS            # the main page is already open, unscrolled: its tab began when it was opened
        else:
            self.reader.begin_tab()
            self.view.load(QUrl(walk.addresses.get(walk.tab) or threads.profile_url(self.handle, walk.tab)))
        walk.opened += 1

    # ------------------------------------------------------------------ fetching (worker threads)
    def _fetch(self, item: social.Item, tmp: str, tries) -> tuple[str | None, str]:
        """One file into `tmp`: a plain request (a video's two halves put together when it has them); the window's
        browser when the picture server turns that away."""
        if self.stopping or self.closed:
            return None, "stopped"
        why = ""
        if not self.by_browser:
            got, why = social.download(item, tmp, tries)
            if got or "404" in why or "410" in why or self.closed or self.stopping:
                return got, why
        url = item.fallback or item.url if item.audio else item.url     # (a half of a video is no use by itself)
        if item.audio and not item.fallback:
            return None, why or "it couldn't be downloaded"
        got, said = self._browser_fetch(url, tmp, item.filename)
        if got and os.path.getsize(got) >= social.MIN_BYTES:
            if not self.by_browser:
                self.by_browser = True
                self.bridge.call.emit(self._log, "The picture server turned plain requests away — downloading through "
                                                 "the page's browser instead.")
            return got, ""
        return None, why or said or "it couldn't be downloaded"

    def _browser_fetch(self, url: str, folder: str, name: str) -> tuple[str | None, str]:
        if self.closed:
            return None, "the window was closed"
        job = fx._Job(url, folder, name, owner=self)
        self.bridge.call.emit(self._begin_download, job)
        while not job.done.wait(0.5):
            idle = time.monotonic() - job.moved
            if self.closed or self.stopping or idle > (fx.STALL_S if job.started else fx.NO_START_S):
                self.bridge.call.emit(self._cancel_download, job)
                job.done.wait(10)
                return None, "stopped" if (self.closed or self.stopping) else "the browser didn't download it"
        return (job.path or None), job.why

    def _begin_download(self, job) -> None:
        if self.closed:
            job.why = "the window was closed"
            job.done.set()
            return
        fx._JOBS.setdefault(fx._key(QUrl(job.url)), []).append(job)
        self.view.page().download(QUrl(job.url), job.name)

    def _cancel_download(self, job) -> None:
        for key, jobs in list(fx._JOBS.items()):
            if job in jobs:
                jobs.remove(job)
                if not jobs:
                    fx._JOBS.pop(key, None)
        if job.request is not None and not job.request.isFinished():
            job.request.cancel()
        job.why = job.why or "stopped"
        job.done.set()

    # ------------------------------------------------------------------ each file as it lands
    def _settled(self, got) -> None:
        fut, item = got
        self.outstanding = max(0, self.outstanding - 1)
        if self.closed:
            return
        try:
            s = fut.result()
        except concurrent.futures.CancelledError:
            s = None
        except Exception as e:  # noqa: BLE001 — one file that throws is one that failed
            s = social.Settled(item, why=f"{type(e).__name__}: {e}")
        left = self.left.get(item.key)
        ok = s is not None and bool(s.path)
        if ok and not s.present:
            self.written.append(s.path)
            self.counts["videos" if item.video else "photos"] += 1
            if s.upscaled:
                self.upscaled.append(s.path)
        elif ok:
            self.counts["present"] += 1
        elif s is not None and not self.stopping:
            self.failed.append((item.filename, s.why or "it couldn't be downloaded"))
            self._log(f"Couldn't get {item.filename}: {s.why or 'no reason given'}")
        if left is not None:
            left[0] -= 1
            if not ok:
                left[1] += 1
            if left[0] <= 0:
                if not left[1]:
                    self.unsaved.add(item.key)                # every file of the post is in: the post is done
                self.left.pop(item.key, None)
        self._summary()
        self._maybe_finish()

    def _save(self) -> None:
        """The record brought up to date, and what's new tagged."""
        self.last_save = time.monotonic()
        done, self.unsaved = self.unsaved, set()
        if done and self.handle:
            try:
                if self.record is None:
                    self.record = threads.record(self.dest)
                self.record.save(done, handle=self.handle, user_id=self.reader.user_id if self.reader else "")
            except OSError as e:
                self.unsaved |= done
                self._log(f"Couldn't save the folder's record: {e.strerror or e}")
        if self.tags is not None:
            fresh = [p for p in self.written if p not in self._tagged]
            try:
                if fresh:
                    self.tags.add(fresh, [threads.TAG])
                    up = [p for p in fresh if p in set(self.upscaled)]
                    if up:
                        self.tags.add(up, [social.UPSCALED_TAG])
                self._tagged.update(fresh)
            except OSError as e:
                self._log(f"Couldn't save the tags: {e.strerror or e}")

    def _maybe_finish(self) -> None:
        if self.running and self.walk is not None and self.walk.reading_done and not self.parsing and not self.outstanding:
            self._finish()

    def _finish(self) -> None:
        walk, self.walk = self.walk, None
        self._save()
        # gone through to the end, with nothing left to try again (a file that's gone — a 404 — isn't that)
        again = [why for _name, why in self.failed if "404" not in why and "410" not in why]
        whole = bool(walk and walk.complete and not self.stopping and not again)
        if whole and self.record is not None and self.handle:
            try:                                               # the profile has been gone through: later runs stop early
                self.record.save(set(), handle=self.handle, walked=time.time(),
                                 photos=self.counts["photos"], videos=self.counts["videos"])
            except OSError:
                pass
        elif self.record is not None and (self.counts["photos"] or self.counts["videos"]):
            try:
                self.record.save(set(), photos=self.counts["photos"], videos=self.counts["videos"])
            except OSError:
                pass
        pool, self.pool = self.pool, None
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
        self._close_exif()
        self.running = False
        self.bar.hide()
        self.stop_btn.setEnabled(False)
        self.go.setEnabled(True)
        c = self.counts
        n = c["photos"] + c["videos"]
        if n:
            said = f"Downloaded {c['photos']:,} photo(s) and {c['videos']:,} video(s) into “{self.dest.name}”"
        elif self.reader is not None and not self.reader.met and not self.reader.done:
            said = ("No posts were found on the profile — if the page on the left asks to sign in, or the profile is "
                    "private, that's why (Save Page Report… notes what the page loaded)")
        else:
            said = "Nothing new was downloaded"
        if self.upscaled:
            said += f" ({len(self.upscaled):,} upscaled 2×)"
        if c["present"]:
            said += f"; {c['present']:,} were already there"
        if self.failed:
            said += f"; {len(self.failed):,} couldn't be had (see the list)"
        if self.stopping:
            said += " — stopped"
        self._say(said + ".")
        self._log(said + f". Folder: {self.dest}")
        self.stopping = False
        self._summary()
        self.finished.emit(str(self.dest), list(self.written))

    def _close_exif(self) -> None:
        exif, self.exif = self.exif, None
        if exif is not None:
            try:
                exif.close()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------ the report
    def save_report(self) -> None:
        def got(raw) -> None:
            try:
                state = json.loads(raw) if isinstance(raw, str) else {}
            except ValueError:
                state = {}
            path = threads.report(list(self.kept), state if isinstance(state, dict) else self.state, self.handle, self.reader)
            if path:
                self._log(f"Page report saved: {path} — the layout of what the page loaded (names and kinds of values, "
                          "none of the values). It stays on this Mac.")
                self._say("Page report saved to the logs folder (its place is in the list).")
            else:
                self._say("The page report couldn't be written to the logs folder.")
        self.view.page().runJavaScript(threads.STATE_JS, 0, got)

    def closeEvent(self, event) -> None:  # noqa: N802 — Qt override
        self.closed = self.stopping = True
        self.timer.stop()
        for jobs in list(fx._JOBS.values()):
            for job in list(jobs):
                if job.owner is self:
                    self._cancel_download(job)
        for pool in (self.pool, self.reads):
            if pool is not None:
                pool.shutdown(wait=False, cancel_futures=True)
        if self.running:
            try:
                self._save()
            except Exception:  # noqa: BLE001
                pass
            self.running = False
            self.finished.emit(str(self.dest), list(self.written))
        self._close_exif()
        shutil.rmtree(self.tmp, ignore_errors=True)
        super().closeEvent(event)


def main() -> None:
    if len(sys.argv) < 2:
        print(__doc__)
        raise SystemExit(2)
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(app_identity.APP_NAME)
    win = ThreadsWindow(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "")
    win.show()
    raise SystemExit(app.exec())


if __name__ == "__main__":
    main()
