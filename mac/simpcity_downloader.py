#!/usr/bin/env python3
"""Photo Browser for Mac ▸ "Download from SimpCity…" — the window (the rest is simpcity.py).

    python3 mac/simpcity_downloader.py "/Volumes/SSD/Helen Owen" [thread-url]

Opens a browser window on the thread. Both sites check that a real browser is asking (DDoS-Guard on
simpcity.cr, Cloudflare on goonbox.cr), and SimpCity shows links only to members — so the window is a
real Chromium (Qt WebEngine) with its own persistent profile: log in to SimpCity there once, and if a
site asks "are you human?", answer it there; the download carries on by itself.

A run reads every page of the thread (or, for a thread read before, from the last page it reached),
collects each goonbox.cr image and turbo.cr video with the date of the post it came from, skips what the
shared record (`<person>/simpcity/.simpcity.json`, also used by the iPhone app) says is done, then
resolves each one to its full-size file (goonbox's own API, `simpcity.GOONBOX_API_START_JS`; for turbo
the file its player loads) and downloads it — a plain request first, else Chromium itself — six at a
time, each in its own hidden page. A download lands in the Mac's temp folder, gets its date (its own
capture date if it has one, else the post's — see `simpcity.apply_date`), then moves into
`<person>/simpcity` as `<id>.<ext>` and is tagged "simpcity" in the shared tag store. The record is
saved as it goes, so a stopped run resumes where it was.

With "Download videos and zips" on, the posts' pixeldrain / gofile / cyberdrop / bunkr / filester / fileditch
links are listed first (`filehosts.py` — their APIs on worker threads, a lane's page for the hosts that
need a browser), and their videos join the downloads as `<host>-<id>.<ext>`. A video posted on several
hosts is downloaded once (`simpcity.Dedup`: the hosts' sizes up front, the server's size as a download
starts, the SHA-256 once it's in); the other copies are recorded as the same video. A **zip** on a host
(pixeldrain, cyberdrop, bunkr — the ones that say a file's name up front) is downloaded like a video and
unpacked in its lane the moment it's in (`_keep_zip`, `simpcity.unpack`): every photo and video inside —
and inside a zip within it — goes into the folder as `<host>-<id>-<its path in the zip>.<ext>`, through the
same photo rules, WebM → MP4 and date rule, a video already downloaded from another link dropped; then
the zip is deleted and recorded (`files`) so it's never fetched again. Links listed before zips were taken
(`LINK_RULES`) that held nothing are listed once more. Off, turbo and the hosts are left for a later run.

Each page read also notes its posts' reaction scores into the record (`simpcity.reactions`). "Get Reaction
Scores" (`scores_only`, Photo Browser for Mac's right-click on a SimpCity folder) reads every page of each thread the
record knows for those alone — nothing is downloaded — so files downloaded earlier get scores too, and
scores read long ago are brought up to date; a read stopped short carries on from its page next time.

Qt calls back rather than blocking, so each run is a generator: it yields a request ("read this page",
"resolve this link", "download this", "do this on a thread") and `_Runner` resumes it with the answer.
"""
from __future__ import annotations

import os
import random
import shutil
import sys
import tempfile
import threading
import time
from collections import deque
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from PySide6.QtCore import QDateTime, QObject, QSettings, Qt, QTimer, QUrl, Signal  # noqa: E402
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QCompleter, QHBoxLayout, QLabel, QLineEdit,  # noqa: E402
                               QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSpinBox,
                               QVBoxLayout, QWidget)
from PySide6.QtWebEngineCore import (QWebEngineDownloadRequest, QWebEnginePage, QWebEngineProfile,  # noqa: E402
                                     QWebEngineScript, QWebEngineSettings, QWebEngineUrlRequestInterceptor)
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402

import filehosts as fh  # noqa: E402
import simpcity as sc  # noqa: E402
import simpcity_threads  # noqa: E402

LANES = 8                 # files being resolved at once (each lane's hidden page); the downloads themselves are
                          # started by the scheduler, per site (simpcity.SiteGates — Dec 21)
SAVE_EVERY = 300          # the record is saved and the new files tagged after this many files…
SAVE_SECONDS = 60         # …or this long after the last save (each save writes the record and the drive's tag table)
KINDS = {"all": "Photos, videos and zips", "photos": "Photos only", "videos": "Videos only"}
SMALL_LOGGED = 12         # files left out for their size that are listed one by one; the rest are counted
EXIF_SESSIONS = 3         # ExifTools writing dates side by side (simpcity.ExifPool)
SCORE_SAVE = 20           # Get Reaction Scores: the record is saved every this many pages
HOME = "https://simpcity.cr/"
LOGIN = "https://simpcity.cr/login/"

_PROFILE: QWebEngineProfile | None = None


class _Referer(QWebEngineUrlRequestInterceptor):
    """Gives the image servers' requests goonbox's Referer (they refuse requests without one — see
    `simpcity.REFERER`), and a file-host download the site it came from (`by_url`, set just before it
    starts); Chromium's own downloads otherwise send none. **Only the site's origin** (`https://bunkr.cr/`),
    never the page's full address: Chromium cancels a cross-site request whose Referer says more than its
    referrer policy allows (net::ERR_BLOCKED_BY_CLIENT — a download then fails "blocked due to local
    policy"), which had every browser download of a file-host or turbo video fail. Called on Chromium's
    network thread — a plain dict lookup is all it does."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.by_url: dict[str, str] = {}

    def interceptRequest(self, info) -> None:  # noqa: N802 — Qt override
        url = info.requestUrl()
        ref = self.by_url.get(url.toString())
        if ref:
            info.setHttpHeader(b"Referer", ref.encode())
        elif url.host().endswith(sc.REFERER_HOSTS):
            info.setHttpHeader(b"Referer", sc.REFERER.encode())


def profile() -> QWebEngineProfile:
    """One persistent browser profile: the SimpCity login and the sites' "you're human" cookies
    survive restarts. Parented to the app so it outlives every page."""
    global _PROFILE
    if _PROFILE is None:
        _PROFILE = QWebEngineProfile("simpcity", QApplication.instance())
        _PROFILE.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
        # The pages' own cache kept small: the hidden pages open turbo's and the hosts' video pages, and Chromium's
        # automatic size grows with the free space (Dec 21). The login and cookies are elsewhere — kept.
        _PROFILE.setHttpCacheMaximumSize(256 * 1024 * 1024)
        _PROFILE._referer = _Referer(_PROFILE)       # kept alive with the profile
        _PROFILE.setUrlRequestInterceptor(_PROFILE._referer)
        # gofile's folder listings, as its own site fetches them (see `filehosts.CAPTURE_JS`).
        capture = QWebEngineScript()
        capture.setName("photobrowser-capture")
        capture.setSourceCode(fh.CAPTURE_JS)
        capture.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        capture.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        capture.setRunsOnSubFrames(False)
        _PROFILE.scripts().insert(capture)
    return _PROFILE


class _Bridge(QObject):
    done = Signal(object, object)      # (callback, result) from a worker thread → back on the GUI thread


def showing(href: str, url: str, before: str) -> bool:
    """Whether a page read is of the page asked for: the same thread (by its number — the address's name part or
    domain may have changed), or somewhere the browser has gone *from* where it was (a login page it was sent to).
    The view still holds the page before for a moment after a load is asked for; on a new folder that's SimpCity's
    home page, which reads as "page 1, finished, no posts" — and the run said "Nothing new in the thread"."""
    want = sc.thread_id(sc.thread_base(url) or "")
    got = sc.thread_id(sc.thread_base(href) or "")
    if want and got:
        return want == got
    return bool(href) and href.split("#", 1)[0] != before.split("#", 1)[0]


class _Runner:
    """Drives one generator: each request it yields is carried out by `window.handle`, which calls back
    with the answer; `on_end(error, returned)` runs when the generator finishes (or raises)."""

    def __init__(self, window: "SimpCityWindow", gen, on_end) -> None:
        self.w, self.gen, self.on_end = window, gen, on_end

    def start(self) -> None:
        self.step(None)

    def step(self, value) -> None:
        try:
            req = self.gen.send(value)
        except StopIteration as stop:
            self.on_end(None, stop.value)
            return
        except Exception as e:  # noqa: BLE001 — a bug or a drive error must end the run, not hang it
            self.on_end(e, None)
            return
        self.w.handle(req, self.step)


class SimpCityWindow(QMainWindow):
    """The downloader window for one person folder."""

    finished = Signal(str, list)       # (simpcity folder, files written) — Photo Browser for Mac refreshes + tags

    def __init__(self, person: str, thread: str | None = None, tags=None, parent=None, scores_only: bool = False) -> None:
        super().__init__(parent)
        self.person = Path(person)
        self.scores_only = scores_only               # "Get Reaction Scores": read the threads again for them alone
        self.dest = self.person / sc.FOLDER
        self.tags = tags
        self.exiftool = sc.find_exiftool()
        self.exif: sc.ExifSession | None = None
        self.running = False
        self.stopping = False
        self.pending: dict[str, object] = {}        # browser download file name → callbacks
        self.pending_urls: dict[str, str] = {}      # browser download address → its file name
        self.fail_hosts: dict[str, int] = {}        # server → failed downloads this run
        self.fail_why: dict[str, str] = {}          # server → the last reason
        self.shown = self.direct_noted = 0          # resolved addresses / direct failures logged so far
        self.exif_noted = False
        self.dedup = sc.Dedup()
        self.click_wait: dict[int, object] = {}     # lane page (id) → takes a download its button started
        self.person_wait: dict | None = None
        self.cookies: dict[str, dict[str, str]] = {}
        self.bridge = _Bridge()
        self.bridge.done.connect(lambda cb, result: cb(result))
        self.ready: list = []
        self.gates = sc.SiteGates()
        self.direct_why: dict[str, str] = {}
        self.resolving = self.keeping = 0
        self._pump_timer = QTimer(self)
        self._pump_timer.setSingleShot(True)
        self._pump_timer.timeout.connect(self._pump)
        self.tmp = Path(tempfile.mkdtemp(prefix="simpcity-"))
        sc.LIVE_TEMP.add(str(self.tmp))                 # (never swept while this window has it)
        QApplication.instance().aboutToQuit.connect(self._drop_tmp)
        self.setWindowTitle(f"SimpCity — {self.person.name}" + (" — Reaction Scores and Tags" if scores_only else ""))
        self.resize(1180, 900)

        prof = profile()
        self.ua = prof.httpUserAgent()               # read here: Qt objects can't be asked from a worker thread
        self.referer = prof._referer
        prof.downloadRequested.connect(self._download_requested)
        store = prof.cookieStore()
        store.cookieAdded.connect(self._cookie_added)
        store.loadAllCookies()

        self.view = QWebEngineView()
        self.view.setPage(QWebEnginePage(prof, self.view))
        # The download lanes: their own hidden pages, so a check shown in the window never swaps a page
        # under one. turbo's player loads its video only once it plays (muted), so autoplay is allowed.
        self.lanes = [QWebEnginePage(prof, self) for _ in range(LANES)]
        for lane in self.lanes:
            lane.settings().setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)

        rec = sc.Record.load(self.dest) if self.dest.is_dir() else None
        # The shared list of threads (simpcity_threads.py — on the drive for the iPhone, and on this Mac): what this
        # folder's record knows joins it, and a thread the iPhone was given for the folder is offered here.
        self.thread_list = simpcity_threads.default()
        listed, shared_tags, known = "", None, []
        try:
            if rec and rec.threads:
                self.thread_list.note_record(str(self.person), rec.threads)
            known = [r.url for r in self.thread_list.for_folder(str(self.person))]
            listed = self.thread_list.last(str(self.person))
            shared_tags = self.thread_list.tags(str(self.person))
        except Exception:  # noqa: BLE001 — the list is a convenience: the window opens without it
            pass
        self.address = QLineEdit(thread or (rec.last_thread() if rec else "") or listed or "")
        self.address.setPlaceholderText("https://simpcity.cr/threads/…")
        if len(known) > 1:                           # a folder with several threads: each is offered as it's typed
            completer = QCompleter(known, self.address)
            completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
            completer.setFilterMode(Qt.MatchFlag.MatchContains)
            self.address.setCompleter(completer)
        self.go_btn = QPushButton("Get Reaction Scores" if scores_only else "Get New" if rec and rec.threads else "Download")
        self.go_btn.setDefault(True)
        self.go_btn.clicked.connect(self.start)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop)
        self.full = QCheckBox("Read every page again")
        self.full.setToolTip("Normally a thread read before is picked up from the last page it reached.")
        self.settings = QSettings("Photo Browser", "SimpCity")
        self.kinds = QComboBox()
        self.kinds.addItems(list(KINDS.values()))
        self.kinds.setToolTip("Everything: goonbox and pixhost photos, turbo.cr videos, and the videos and zips the posts "
                              "link on pixeldrain, gofile, cyberdrop, bunkr, filester and fileditch.\n"
                              "Photos only: the videos and zips are kept for a later run.\n"
                              "Videos only: the photos, pixhost galleries and zips (they hold photos too) are kept for "
                              "a later run.")
        chosen = str(self.settings.value("kinds", "") or "")
        if chosen not in KINDS:                      # (before Dec 19: a "Download videos and zips" tick)
            chosen = "all" if str(self.settings.value("videos", "true")).lower() != "false" else "photos"
        self.kinds.setCurrentIndex(list(KINDS).index(chosen))
        self.kinds.currentIndexChanged.connect(lambda i: self.settings.setValue("kinds", list(KINDS)[i]))
        self.min_mb = QSpinBox()
        self.min_mb.setRange(0, 100_000)
        self.min_mb.setSingleStep(10)
        self.min_mb.setSuffix(" MB")
        self.min_mb.setSpecialValueText("Any size")
        self.min_mb.setToolTip("Nothing smaller than this is downloaded — photos, videos, and the files inside zips. "
                               "What's left out is noted, so a later run with a lower size gets it; one already known to "
                               "be smaller isn't fetched again. With a large size, choose Videos only too, so each photo "
                               "isn't looked at just to find it's too small.")
        try:
            self.min_mb.setValue(int(self.settings.value("min_mb", 0) or 0))
        except (TypeError, ValueError):
            pass
        self.min_mb.valueChanged.connect(lambda v: self.settings.setValue("min_mb", int(v)))
        self.tag_edit = QLineEdit(shared_tags if shared_tags is not None
                                  else str(self.settings.value(self._tags_key(), "") or ""))
        self.tag_edit.setPlaceholderText("Tags to put on by the posts' words — e.g. beach, gym, red dress")
        self.tag_edit.setToolTip("Each tag is also the word (or words) looked for, separated by commas. A download "
                                 "gets the tag when its post says the word — in a post with several links, near "
                                 "that link (the text just before it, its own words, a caption after the last one). "
                                 "Remembered for this folder.")
        self.tag_edit.textChanged.connect(lambda t: self.settings.setValue(self._tags_key(), t))
        self.tag_edit.editingFinished.connect(self._share_tags)      # (the iPhone's Tags line for this folder too)
        login = QPushButton("Log In to SimpCity")
        login.clicked.connect(lambda: self.view.load(QUrl(LOGIN)))
        back = QPushButton("Back")
        back.clicked.connect(self.view.back)

        top = QHBoxLayout()
        top.addWidget(QLabel("Thread:"))
        top.addWidget(self.address, 1)
        top.addWidget(self.go_btn)
        top.addWidget(self.stop_btn)
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("Download:"))
        row2.addWidget(self.kinds)
        row2.addSpacing(12)
        row2.addWidget(QLabel("Smallest file:"))
        row2.addWidget(self.min_mb)
        row2.addSpacing(12)
        row2.addWidget(self.full)
        row2.addStretch(1)
        row2.addWidget(back)
        row2.addWidget(login)
        row3 = QHBoxLayout()
        row3.addWidget(QLabel("Tags:"))
        row3.addWidget(self.tag_edit, 1)
        self.get_tags_btn = QPushButton("Get Tags")
        self.get_tags_btn.setToolTip("Reads every page of the thread above (or, with none, every thread this folder was "
                                     "downloaded from) for these words, and tags the files already downloaded whose "
                                     "posts say them. Nothing is downloaded; the reaction scores are read again too.")
        self.get_tags_btn.clicked.connect(self.get_tags)
        row3.addWidget(self.get_tags_btn)
        self.status = QLabel(f"Saves into “{self.person.name}/{sc.FOLDER}”. Log in to SimpCity below if you haven't; "
                             "if a site asks whether you're human, answer it below — the download carries on by itself.")
        self.status.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        self.bar.setFixedWidth(260)
        self.bar.setFormat("%v of %m")
        self.bar.setTextVisible(True)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(170)
        self.log.setMaximumBlockCount(5000)

        box = QWidget()
        lay = QVBoxLayout(box)
        lay.addLayout(top)
        lay.addLayout(row2)
        lay.addLayout(row3)
        progress = QHBoxLayout()                     # status and bar side by side: neither can squeeze the other
        progress.addWidget(self.status, 1)
        progress.addWidget(self.bar, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addLayout(progress)
        lay.addWidget(self.view, 1)
        lay.addWidget(self.log)
        self.setCentralWidget(box)
        self.view.load(QUrl(sc.thread_base(self.address.text()) or HOME))
        if scores_only:
            self.address.setReadOnly(True)
            self.full.setVisible(False)
            for w in (self.kinds, self.min_mb, self.get_tags_btn):     # (Start does Get Tags here)
                w.setVisible(False)
            n = len(rec.threads) if rec else 0
            self.address.setText(", ".join(sorted(rec.threads)) if rec else "")
            self.status.setText(f"Reads every page of the {n} thread{'s' if n != 1 else ''} “{self.person.name}/{sc.FOLDER}” "
                                "was downloaded from, for each post's reactions — and, with tags typed below, puts them "
                                "on the files already downloaded whose posts say them. Nothing is downloaded. Log in "
                                "to SimpCity below if you haven't, then press Start.")
            self.go_btn.setText("Start")
        if not self.exiftool:
            self._log("ExifTool isn't installed, so a file without its own date only gets the post's date as its "
                      "file date (install it with: brew install exiftool).")

    # ------------------------------------------------------------------ small helpers
    def _log(self, line: str) -> None:
        self.log.appendPlainText(time.strftime("%H:%M:%S ") + line)

    def _say(self, line: str) -> None:
        self.status.setText(line)

    def _ask_cookies_again(self) -> None:
        """The saved cookies (gofile's guest account, the sites' "you're human" passes) asked for again as a
        run starts: asked only as the window opened, before any page had loaded, the store may not have read
        them yet — and a plain download then goes without them (gofile answered with its page)."""
        profile().cookieStore().loadAllCookies()

    def _cookie_added(self, cookie) -> None:
        domain = cookie.domain().lstrip(".")
        self.cookies.setdefault(domain, {})[cookie.name().data().decode("latin-1")] = cookie.value().data().decode("latin-1")

    def _cookie_header(self, host: str) -> str:
        pairs: dict[str, str] = {}
        for domain, jar in self.cookies.items():
            if host == domain or host.endswith("." + domain):
                pairs.update(jar)
        return "; ".join(f"{k}={v}" for k, v in pairs.items())

    # ------------------------------------------------------------------ run / stop
    def _tags_key(self) -> str:
        return f"autotags/{self.person}"

    def _share_tags(self) -> None:
        """The Tags line into the shared list, so the iPhone's downloader offers the same words for this folder."""
        try:
            self.thread_list.set_tags(str(self.person), self.tag_edit.text())
        except Exception:  # noqa: BLE001 — kept in this Mac's settings all the same
            pass

    def _list_thread(self, base: str, title: str = "", pages: int = 0, read: bool = False) -> None:
        """This folder's thread into the shared list (simpcity_threads.py): the address when a run starts, its
        title and the last page read once the pages are in."""
        try:
            self.thread_list.note(str(self.person), base, title, pages, read=read)
        except Exception:  # noqa: BLE001 — the download doesn't depend on the list
            pass

    def start(self) -> None:
        if self.running:
            return
        self.tag_list = sc.tag_words(self.tag_edit.text())
        self.extra_tags: dict[str, list[str]] = {}       # saved file → the tags its post's words gave
        self.auto_tagged = 0
        if self.scores_only:
            self._start_scores()
            return
        base = sc.thread_base(self.address.text())
        if not base:
            QMessageBox.information(self, "SimpCity", "Paste a SimpCity thread address, like\n"
                                    "https://simpcity.cr/threads/helen-owen-ig-helenowen.64622/")
            return
        self.address.setText(base)
        self._list_thread(base)
        self._share_tags()
        self._ask_cookies_again()
        self.running, self.stopping = True, False
        kind = list(KINDS)[self.kinds.currentIndex()]
        self.want_videos = kind != "photos"
        self.want_photos = kind != "videos"
        self.min_bytes = int(self.min_mb.value()) * sc.MB
        self.present: sc.FolderVideos | None = None     # the videos already in the person's folder
        self.go_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.kinds.setEnabled(False)
        self.min_mb.setEnabled(False)
        self.tag_edit.setEnabled(False)
        self.get_tags_btn.setEnabled(False)
        if self.tag_list:
            self._log("Tags by the posts' words: " + ", ".join(self.tag_list))
        self.bar.setVisible(True)
        self.bar.setRange(0, 0)
        self.written: list[str] = []
        self.untagged: list[str] = []
        self.last_save = time.monotonic()
        self.upscaled: list[str] = []          # tagged "upscaled" too, like the app's own upscales
        self.renamed: list[tuple[str, str]] = []
        self.failed = self.processed = 0
        self.kept = self.post_dated = 0
        self.fixed = self.converted = self.enlarged = 0
        self.webm = sc.can_convert_webm()            # WebM → MP4 (it takes ffmpeg)
        self.webm_done, self.webm_failed = 0, []
        self.fail_hosts, self.fail_why = {}, {}
        self.gone_keys: set[str] = set()                # failed with a 404 from their server: recorded gone
        self.gone = 0
        self.shown = self.direct_noted = 0
        self.exif_noted = False
        self.dedup = sc.Dedup()
        self.click_wait = {}
        self.queue: deque = deque()
        self.ready: list[tuple[sc.Item, str, str]] = []  # resolved, waiting for their site to have room
        self.gates = sc.SiteGates()
        self.direct_why: dict[str, str] = {}              # why a plain download of a file failed (busy or not)
        self.resolving = self.keeping = 0
        self.from_hosts = self.same = self.not_video = self.zips = 0
        self.small = self.in_folder = self.zips_later = 0
        self.links_failed: list[str] = []
        self.stand_ins: dict[str, list[sc.Item]] = {}   # mirror key → the copies that failed before it was tried
        self.person_queue: list[sc.Item] = []           # locked pixeldrain videos: a person fetches them
        self.person_left = 0                            # … and how many of them were left for next time
        self.person_wait: dict | None = None            # the one the window waits on
        self.gofile_stopped = ""                        # why gofile is left alone for the rest of the run
        self.exif = sc.ExifPool(self.exiftool, EXIF_SESSIONS) if self.exiftool else None
        _Runner(self, self._crawl(base, self.full.isChecked()), self._crawled).start()

    # -- Get Reaction Scores

    def _resume_key(self, base: str) -> str:
        return "scores/" + str(self.dest).replace("/", "|") + "|" + sc.thread_id(base)

    def get_tags(self) -> None:
        """Get Tags: the thread read from page 1 for the Tags line's words, and the files already downloaded from it
        tagged by them (`_score_crawl` → `simpcity.downloaded_tags`) — nothing downloaded. The pages are read at the
        usual pace (`_pages`)."""
        if self.running:
            return
        self.tag_list = sc.tag_words(self.tag_edit.text())
        if not self.tag_list:
            QMessageBox.information(self, "Get Tags", "Type the tags to look for in the Tags line first — e.g. beach, "
                                    "gym, red dress. Each is also the word looked for in the posts.")
            return
        base = sc.thread_base(self.address.text())
        rec = sc.Record.load(self.dest) if self.dest.is_dir() else None
        bases = [base] if base else (sorted(rec.threads) if rec else [])
        if not bases:
            QMessageBox.information(self, "Get Tags", "Paste the thread's address above — or download from one first.")
            return
        if base and rec is not None and base not in rec.threads:
            self._log("Nothing in this folder's record came from that thread yet — its pages are read, but there may "
                      "be no downloaded files to tag.")
        if base:
            self.address.setText(base)
        self._ask_cookies_again()
        self.extra_tags, self.auto_tagged = {}, 0
        self.running, self.stopping = True, False
        for w in (self.go_btn, self.get_tags_btn, self.tag_edit, self.kinds, self.min_mb):
            w.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.bar.setVisible(True)
        self.bar.setRange(0, 0)
        self._log(f"Get Tags: reading {'the thread' if len(bases) == 1 else f'{len(bases)} threads'} for "
                  + ", ".join(self.tag_list) + " — nothing will be downloaded.")
        _Runner(self, self._score_crawl(bases), self._tags_done).start()

    def _tags_done(self, error, result) -> None:
        self.running = False
        for w in (self.go_btn, self.get_tags_btn, self.tag_edit, self.kinds, self.min_mb):
            w.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.bar.setVisible(False)
        if error:
            msg = f"Get Tags stopped: {error}"
        else:
            _read, _have, _wanted, problems = result
            found, tagged = getattr(self, "retro_found", 0), getattr(self, "retro_tagged", 0)
            msg = (f"Get Tags: {found:,} downloaded file{'s' if found != 1 else ''} had a post with those words — "
                   f"{tagged:,} got a tag {'they' if tagged != 1 else 'it'} didn't have. Nothing was downloaded."
                   if found else "Get Tags: no downloaded file's post had those words. Nothing was downloaded.")
            if self.stopping:
                msg += " (Stopped part way — only the pages read so far were looked at.)"
            if problems:
                msg += " Stopped short — " + "; ".join(problems) + "."
        self._say(msg)
        self._log(msg)
        self.finished.emit(str(self.dest), [])

    def _start_scores(self) -> None:
        rec = sc.Record.load(self.dest) if self.dest.is_dir() else None
        bases = sorted(rec.threads) if rec else []
        if not bases:
            QMessageBox.information(self, "SimpCity", f"Nothing in “{self.person.name}/{sc.FOLDER}” was downloaded from a "
                                    "SimpCity thread here or on the iPhone, so there are no scores to get.")
            return
        self.running, self.stopping = True, False
        self.go_btn.setEnabled(False)
        self.tag_edit.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.bar.setVisible(True)
        self.bar.setRange(0, 0)
        _Runner(self, self._score_crawl(bases), self._scored).start()

    def _score_crawl(self, bases: list[str]):
        """Every page of each thread the folder's record knows, read only for the posts' reaction scores
        (`simpcity.reactions`) — nothing is downloaded. The record is saved every `SCORE_SAVE` pages, so a
        stop keeps what was read; a thread stopped short carries on from that page next time."""
        self.record = sc.Record.load(self.dest)
        wanted = self.record.posts()
        scored: dict[str, int] = {}
        items: dict[str, sc.Item] = {}
        links: dict[str, fh.Link] = {}
        gals: dict[str, dict] = {}
        if self.tag_list:
            self._log("Looking for these words beside the downloads' links: " + ", ".join(self.tag_list))
        problems: list[str] = []
        for i, base in enumerate(bases):
            if self.stopping:
                break
            # (tags are looked for on every page — a stopped scores run's place is only for the scores alone)
            first = 1 if self.tag_list else max(1, int(self.settings.value(self._resume_key(base), 1) or 1))
            if first > 1:
                self._log(f"Carrying on from page {first} of {base}.")
            fresh: dict[str, int] = {}
            pages = [0]

            def on_page(_n: int, page: dict, fresh=fresh, pages=pages) -> None:
                if self.tag_list:
                    sc.collect(page.get("posts") or [], items, links)
                    sc.galleries(page.get("posts") or [], gals)
                got = sc.reactions(page.get("posts") or [])
                fresh.update(got)
                self.record.note_reactions(got)
                pages[0] += 1
                if pages[0] % SCORE_SAVE == 0:
                    self._save_scores()

            label = f"thread {i + 1} of {len(bases)}: " if len(bases) > 1 else ""
            read_to, last, title, short, n = yield from self._pages(
                base, first, on_page,
                lambda fresh=fresh, label=label: f"{label}{len(fresh):,} posts' reactions read so far.")
            scored.update(fresh)
            done = n > last and not self.stopping and not short
            if done:
                self.settings.remove(self._resume_key(base))
            elif read_to >= first:
                self.settings.setValue(self._resume_key(base), read_to)
            if short:
                problems.append(f"{title or base}: {short}")
            self._log(f"“{title or base}”: pages {first}–{max(read_to, first - 1)}"
                      + ("" if done else " (not to the end — the next run carries on there)")
                      + f", {len(fresh):,} posts' reactions.")
        self._save_scores()
        have = sum(1 for p in wanted if p in self.record.reactions)
        self.retro_tagged = self.retro_found = 0
        if self.tag_list and (items or links or gals):
            # (on a worker thread: each file is looked for on the drive)
            found = yield ("thread", lambda: sc.downloaded_tags(self.record, self.dest, items, links, gals,
                                                                 self.tag_list), "the files to tag")
            if isinstance(found, Exception):
                problems.append(f"couldn't work out the tags ({found})")
            elif found and self.tags is None:
                self._log(f"{len(found):,} file(s) would be tagged, but there's no tag store here (run from Photo "
                          "Browser for Mac).")
            elif found:
                self.retro_found = len(found)
                try:
                    self.retro_tagged = self.tags.add_each(found)
                except OSError as e:
                    problems.append(f"couldn't tag the files ({e})")
                counts: dict[str, int] = {}
                for got in found.values():
                    for t in got:
                        counts[t] = counts.get(t, 0) + 1
                self._log("Tags by the posts' words: " + ", ".join(f"{t} ×{n:,}" for t, n in counts.items())
                          + f" — {self.retro_tagged:,} file(s) got a tag they didn't have.")
        return len(scored), have, len(wanted), problems

    def _save_scores(self) -> None:
        try:
            self.record.save()
        except OSError as e:
            self._log(f"Couldn't save the download record: {e}")
        sc.forget_scores(self.dest)

    def _scored(self, error, result) -> None:
        self.running = False
        self.tag_edit.setEnabled(True)
        self.go_btn.setText("Start Again")
        self.go_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.bar.setVisible(False)
        if error:
            msg = f"Getting the reaction scores stopped: {error}"
        else:
            read, have, wanted, problems = result
            if read == 0 and not problems:
                msg = ("No reactions were read — stopped before the first page." if self.stopping else
                       "The pages showed no reactions to read (SimpCity may have changed how it shows them).")
            else:
                msg = (f"Read the reactions of {read:,} post{'s' if read != 1 else ''}; {have:,} of the {wanted:,} posts "
                       f"the downloads came from now have a score. In Photo Browser for Mac, sort “{sc.FOLDER}” by Reaction Score.")
                if self.tag_list:
                    msg += (f" {self.retro_tagged:,} downloaded file{'s' if self.retro_tagged != 1 else ''} got tags from "
                            "the words in their posts." if self.retro_tagged else
                            " No downloaded file's post had those words (or every one had its tags already).")
            if problems:
                msg += " Stopped short — " + "; ".join(problems) + " (press Start Again to carry on)."
        self._say(msg)
        self._log(msg)
        self.finished.emit(str(self.dest), [])

    def stop(self) -> None:
        if self.running:
            self.stopping = True
            self._say("Stopping after the files in hand…")

    def closeEvent(self, event) -> None:  # noqa: N802 — Qt override
        if self.running:
            if QMessageBox.question(self, "SimpCity", "A download is running. Stop it and close?") \
                    != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.stopping = True                       # (`_end` deletes the temporary folder when the run stops)
        else:
            self._drop_tmp()
        super().closeEvent(event)

    # ------------------------------------------------------------------ the run
    def _pages(self, base: str, first: int, on_page, progress):
        """Reads the thread's pages from `first` to its end — `simpcity.PAGE_GAP` apart, waiting out
        SimpCity's "too many requests" (`LIMIT_WAITS`), asking for a login when the first page shows no
        links to a visitor — handing each to `on_page(n, page)`. Returns (last page read, the thread's last
        page, its title, why it stopped short or "", the page it stopped at)."""
        n, last, title = first, first, ""
        read_to = first - 1                                # the last page read
        asked_login = False
        gap, limits, short = sc.PAGE_GAP, 0, ""
        began, clean = 0.0, 0                              # when the last read started; reads since a limit
        while n <= last and not self.stopping:
            if n > first or limits:
                # not back to back (SimpCity limits that): `gap` from the last read's *start*, so the page's own
                # load time counts towards it
                wait = gap + random.uniform(0, gap / 2) - (time.monotonic() - began)
                if wait > 0:
                    yield ("sleep", wait)
                if self.stopping:
                    break
            began = time.monotonic()
            self._say(f"Reading page {n}{f' of {last}' if last > n else ''}… {progress()}")
            page = yield ("read", sc.page_url(base, n), n)
            if page and page.get("limited"):
                limits += 1
                if limits > len(sc.LIMIT_WAITS):
                    short = f"SimpCity kept saying too many requests at page {n}"
                    break
                wait = sc.LIMIT_WAITS[limits - 1]
                gap, clean = min(gap * 2, sc.MAX_GAP), 0
                self._log(f"SimpCity is limiting how fast pages are read (page {n}) — waiting {wait} s, then reading a page "
                          f"every {gap:.0f} s or so.")
                self._say(f"SimpCity says too many requests — waiting {wait} s before page {n} (pages read so far: "
                          f"{max(read_to, 0):,})…")
                yield ("sleep", wait)
                continue
            if not page:
                short = f"page {n} couldn't be read: {sc.describe_page(self.last_page)}"
                break
            limits = 0
            clean += 1
            if clean >= sc.EASE_AFTER and gap > sc.PAGE_GAP:  # a limit long behind: back towards the usual pace
                gap, clean = max(sc.PAGE_GAP, gap * 0.75), 0
            found = sum(1 for p in page.get("posts") or [] for u in p.get("urls") or [] if sc.is_link(str(u)))
            if n == first and not found and not page.get("loggedIn") and not asked_login:
                asked_login = True
                yield ("login",)
                continue                                   # read the page again, logged in
            on_page(n, page)
            last = max(last, int(page.get("last") or 1))
            title = title or str(page.get("title") or "")
            read_to = n
            n += 1
        return read_to, last, title, short, n

    def _crawl(self, base: str, full: bool):
        """Reads the thread's pages (`_pages`), then works out what's left to download. A read cut short (the
        waits ran out, a page that won't load, Stop) keeps what it found; the next run carries on from there.
        The posts' reaction scores are noted on the way (`simpcity.reactions`)."""
        sc.make_folder(self.dest)
        self.record = sc.Record.load(self.dest)
        if self.record.state == "restored":
            self._log("The record in this folder was damaged (a save cut short?) — the copy kept before its last "
                     "save was used; the damaged file is beside it as “.simpcity.json.damaged”.")
        elif self.record.state == "corrupt":
            self._log("The record in this folder can't be read and there's no earlier copy — files already here are "
                     "still skipped by name, but posts deleted since may be offered again.")
        first = 1 if full else self.record.start_page(base, self.want_videos)
        from_start = first == 1 or self.record.full_read(base, self.want_videos)   # a read from page 1, or carrying one on
        had_hosts = int(self.record.threads.get(base, {}).get("hosts") or 0) >= sc.HOSTS_READ
        items: dict[str, sc.Item] = {}
        links: dict[str, fh.Link] = {}
        scores: dict[str, int] = {}
        gals: dict[str, dict] = {}

        def on_page(_n: int, page: dict) -> None:
            posts = page.get("posts") or []
            sc.collect(posts, items, links)
            sc.galleries(posts, gals)
            scores.update(sc.reactions(posts))

        read_to, last, title, short, n = yield from self._pages(
            base, first, on_page, lambda: f"{len(items) + len(links):,} files and links found so far.")
        self.record.note_reactions(scores)
        if read_to < first:
            raise RuntimeError(f"Couldn't read the thread — {short or 'stopped'}. "
                               + ("Wait a few minutes, then press Get New." if "too many" in short else
                                  "Check the address and that you're logged in, then try again."))
        to_end = n > last and not self.stopping and not short
        if short:
            self._log(f"Stopped reading at page {n} ({short}). Downloading what pages {first}–{read_to} hold; "
                      f"the next run carries on from page {read_to}.")
        # A read from page 1 that got to the end: every file-host link in the thread is in the record now —
        # done, still to do, or kept for later. One cut short carries on from where it stopped (`resume`).
        self.record.note_thread(base, title, read_to, hosts=to_end and (from_start or had_hosts),
                                resume=read_to if from_start and not to_end else 0)
        self._list_thread(base, title, read_to, read=True)
        # pixhost galleries: their images join the thread's (dated by the post that linked the gallery).
        to_list_g = self.record.galleries_todo(gals)
        if to_list_g and not self.want_photos:
            for gid, g in to_list_g:                   # noted (never listed), so a run with photos on lists them
                self.record.note_gallery(gid, g, None, "kept for a run with photos on (Videos only)")
            to_list_g = []
        if to_list_g:
            self._log(f"Listing {len(to_list_g):,} pixhost galler{'ies' if len(to_list_g) != 1 else 'y'}…")
        headers = self._pixhost_headers()
        for gid, g in to_list_g:
            if self.stopping:
                break
            got = yield ("thread", lambda gid=gid, g=g: sc.pixhost_gallery_items(gid, g, headers), f"pixhost gallery {gid}")
            found, why = got if isinstance(got, tuple) else ([], str(got))
            for it in found:
                have = items.get(it.key)
                if have is None:
                    items[it.key] = it
                elif "/images/" in it.link and "/images/" not in have.link:
                    have.link = it.link
            self.record.note_gallery(gid, g, [it.key for it in found], why)
            if why:
                self._log(f"pixhost gallery {g['url']}: couldn't list it ({why}) — tried again next time.")
            yield ("sleep", 0.5)
        fixes = self.record.fixes(items, self.dest, webm=self.webm)
        self.record.redate(items, read_all=from_start and to_end)
        left, adopted = sc.todo(items, self.record, self.dest, self.want_videos, self.want_photos, self.min_bytes)
        to_list = self.record.links_todo(links, self.want_videos, again=full)
        self.dedup.seed(self.record, self.dest)
        if self.want_videos:
            # The videos already in the person's folder, any subfolder — the record's own are `Dedup`'s.
            known = {str(self.dest / str(v.get("file"))) for v in self.record.items.values() if v.get("file")}
            known |= {str(self.dest / f) for v in self.record.items.values() for f in (v.get("files") or [])}
            person, stop = self.person, (lambda: bool(self.stopping))
            self.present = yield ("thread", lambda: sc.FolderVideos.scan(person, known, stop),
                                  f"the videos already in “{self.person.name}”")
            if isinstance(self.present, Exception):
                self._log(f"Couldn't look through the folder's videos ({self.present}) — only the record is checked.")
                self.present = None
        self.record.save()
        if adopted:
            self._log(f"{adopted:,} file(s) were already in the folder — counted as done.")
        self._log(f"“{title}”: {len(items):,} files and {len(links):,} file-host links in pages {first}–{read_to}; "
                  f"{len(left):,} to download" + (f", {len(to_list):,} links to list." if to_list else "."))
        if not self.want_videos:
            later = sum(1 for v in self.record.failed.values() if v.get("skipped") and not v.get("small")) + \
                sum(1 for v in self.record.links.values() if v.get("skipped"))
            if later:
                self._log(f"Photos only: {later:,} video(s)/link(s) are kept for a run with videos on.")
        if not self.want_photos:
            later = sum(1 for k, v in self.record.failed.items()
                        if v.get("skipped") and not v.get("small") and k.partition(":")[0] in sc.IMAGE_KINDS)
            gals_later = sum(1 for g in self.record.galleries.values() if "files" not in g)
            if later or gals_later:
                self._log(f"Videos only: {later:,} photo(s)" + (f" and {gals_later:,} pixhost galler{'ies' if gals_later != 1 else 'y'}"
                          if gals_later else "") + " kept for a run with photos on.")
        if self.min_bytes:
            known_small = sum(1 for v in self.record.failed.values()
                              if v.get("small") and int(v["small"]) < self.min_bytes)
            self._log(f"Smallest file: {sc.megabytes(self.min_bytes)}"
                      + (f" — {known_small:,} file(s) already known to be smaller are left out." if known_small else "."))
        if self.present is not None and len(self.present):
            self._log(f"{len(self.present):,} other video(s) in “{self.person.name}” — a download that's one of them "
                      "(same size, or same length and nearly the same size) isn't saved again.")
        if fixes:
            webms = sum(1 for _it, name in fixes if name.lower().endswith(".webm"))
            self._log(f"Bringing {len(fixes):,} earlier download(s) up to date (dates, WebP → JPEG, small photos 2×"
                      + (f", {webms:,} WebM → MP4" if webms else "") + ").")
        if not self.webm and any(str(e.get("file") or "").lower().endswith(".webm") for e in self.record.items.values()):
            self._log("WebM videos stay WebM — install ffmpeg (brew install ffmpeg) to have them made into MP4s, "
                      "which the iPhone and Photos play.")
        return left, fixes, to_list

    def _crawled(self, error, result) -> None:
        if error:
            self._end(str(error))
            return
        left, fixes, to_list = result
        if to_list and not self.stopping:
            self._list_links(left, fixes, to_list)
            return
        self._start_downloads(left, fixes)

    # -- file-host links: what's in them, before any download

    def _list_links(self, left: list[sc.Item], fixes, to_list: list[fh.Link]) -> None:
        hosts: dict[str, int] = {}
        for lk in to_list:
            hosts[lk.host] = hosts.get(lk.host, 0) + 1
        self._log("Listing the videos and zips in " + ", ".join(f"{h} ×{c}" for h, c in sorted(hosts.items(), key=lambda kv: -kv[1])) + "…")
        # gofile gets one lane of its own — one folder at a time, a pause between them — so its site never
        # sees a burst from here (it rate-limits, and bans).
        self.link_queue = deque(lk for lk in to_list if lk.host != "gofile")
        gofile = deque(lk for lk in to_list if lk.host == "gofile")
        self.gofile_stopped = ""
        self.links_total, self.links_done = len(to_list), 0
        self.listed: list[tuple[fh.Link, list[fh.Remote]]] = []
        self.bar.setRange(0, self.links_total)
        self.bar.setValue(0)
        self.active = 0

        def lister_done(error, _r) -> None:
            if error:
                self._log(f"Stopped listing links: {error}")
            self.active -= 1
            if self.active <= 0:
                self._listed(left, fixes)
        lanes = list(self.lanes)
        if gofile:
            self.active += 1
            _Runner(self, self._lister(lanes.pop(0), gofile, one_by_one=True), lister_done).start()
        for lane in lanes[:min(len(lanes), len(self.link_queue))]:
            self.active += 1
            _Runner(self, self._lister(lane, self.link_queue), lister_done).start()

    def _lister(self, page: QWebEnginePage, queue: deque, one_by_one: bool = False):
        """Takes links off `queue`: the host's API on a worker thread, else (a check page, no API, a
        failure) the link's page in this lane — a folder's page lists its files' pages. `one_by_one`
        (gofile): a pause after each folder, and a rate limit stops it for the run."""
        while queue and not self.stopping:
            lk = queue.popleft()
            if one_by_one and self.gofile_stopped:
                self.links_failed.append(lk.host)
                self.record.note_link(lk, [], why=self.gofile_stopped)
                self.links_done += 1
                continue
            self._say(f"Listing the videos in {self.links_total:,} file-host link{'s' if self.links_total != 1 else ''} — "
                      f"{self.links_done:,} done…")
            res = yield ("thread", lambda lk=lk: fh.expand(lk, self.ua), f"{lk.url} (listing its videos and zips)")
            remotes: list[fh.Remote] = res if isinstance(res, list) else []
            gone = isinstance(res, fh.Gone)
            why = "" if isinstance(res, list) else str(res)
            if isinstance(res, fh.NeedsBrowser) and lk.kind == "file":
                # One file behind a check page: its page is read when its turn comes.
                remotes, why = [fh.Remote(lk.host, fh.safe_id(lk.ident), page=lk.url, referer=lk.url)], ""
            if not isinstance(res, list) and not gone and lk.kind == "folder":
                if not isinstance(res, fh.NeedsBrowser):
                    self._log(f"{lk.url}: {why} — reading its page instead.")
                shown = yield ("hostpage", page, lk.url)
                if shown is None and not self.stopping:
                    yield ("sleep", 10)                    # a page that didn't load: once more, after a pause
                    shown = yield ("hostpage", page, lk.url)
                trouble = fh.api_trouble(shown)
                if trouble == "rate" and one_by_one and not self.stopping:
                    self._log(f"{lk.host} is limiting requests — waiting a minute, then trying once more.")
                    yield ("sleep", 60)
                    shown = yield ("hostpage", page, lk.url)
                    trouble = fh.api_trouble(shown)
                if trouble and one_by_one:
                    self.gofile_stopped = ("gofile is limiting requests — the rest are tried next run" if trouble == "rate"
                                           else f"gofile turned down its own site's request ({trouble}) — the rest are "
                                                "tried next run; open gofile.io in the window to see why")
                    self._log(self.gofile_stopped + ".")
                    shown = None
                    why = self.gofile_stopped
                if shown and not shown.get("gone"):
                    remotes = fh.from_page(lk, shown)
                    # A page that listed files, none of them videos, is done; one that listed nothing
                    # (still building, or a layout the script doesn't know) is tried again next run.
                    why = "" if remotes or shown.get("files") or shown.get("pages") else (why or "its page listed nothing")
                elif shown:
                    gone, why = True, "the page says it's gone"
                else:
                    why = f"{why}; its page didn't load" if why else "its page didn't load"
            if gone:
                self._log(f"{lk.url}: gone — {why or 'not found'}.")
            elif why:
                self.links_failed.append(lk.host)
                self._log(f"{lk.url}: couldn't list its videos — {why}")
            elif not remotes:
                self._log(f"{lk.url}: " + ("not a video (a photo or another kind of file) — left alone."
                                           if lk.kind == "file" else "no videos in it."))
            self.record.note_link(lk, [r.key for r in remotes], why="" if gone else why, gone=gone)
            if remotes:
                self.listed.append((lk, remotes))
            self.links_done += 1
            self.bar.setValue(min(self.links_total, self.links_done))
            if one_by_one and queue and not self.stopping:
                yield ("sleep", 2)

    def _listed(self, left: list[sc.Item], fixes) -> None:
        plan = sc.host_items(self.listed, self.record, self.dest, self.dedup, photos=self.want_photos,
                             min_bytes=self.min_bytes, present=self.present)
        host, adopted, same = plan.left, plan.adopted, plan.same
        self.same += same
        self.small += plan.small
        self.in_folder += plan.present
        self.zips_later += plan.later
        found = sum(len(r) for _lk, r in self.listed)
        zips = sum(1 for _lk, rs in self.listed for r in rs if r.archive)
        self._log(f"{found - zips:,} video(s)" + (f" and {zips:,} zip(s)" if zips else "")
                  + f" in the links; {len(host):,} to download"
                  + (f", {same:,} the same as one downloaded before" if same else "")
                  + (f", {adopted:,} already in the folder" if adopted else "")
                  + (f", {plan.present:,} already in the person's folder (same size)" if plan.present else "")
                  + (f", {plan.small:,} under {sc.megabytes(self.min_bytes)}" if plan.small else "")
                  + (f", {plan.later:,} zip(s) kept for a run with photos on" if plan.later else "") + ".")
        try:
            self.record.save()
        except OSError as e:
            self._log(f"Couldn't save the download record: {e}")
        self._start_downloads(sorted(left + host, key=lambda i: (i.posted or 0, i.key)), fixes)   # (a stop keeps them)

    # -- downloads

    def _start_downloads(self, left: list[sc.Item], fixes) -> None:
        if (not left and not fixes) or self.stopping:
            for item in left:                       # stopped before downloading: kept for the next run
                if not self.record.has(item.key):
                    self.record.note_failed(item)
            self._finish()
            return
        self.queue = deque(left)
        self.total = len(left) + len(fixes)
        self.bar.setRange(0, self.total)
        self.bar.setValue(0)
        self._say(f"Downloading {len(left):,} file{'s' if len(left) != 1 else ''}"
                  + (f" and bringing {len(fixes):,} earlier one{'s' if len(fixes) != 1 else ''} up to date…" if fixes else "…"))
        self.active = 0
        if fixes:
            self.active += 1
            _Runner(self, self._fixer(fixes), self._lane_done).start()
        for lane in self.lanes[:min(LANES, len(left))]:
            self.active += 1
            _Runner(self, self._lane(lane), self._lane_done).start()

    def _fixer(self, fixes: list[tuple[sc.Item, str]]):
        """Earlier downloads brought up to the current rules, on a worker thread one at a time (alongside
        the new downloads): the date their post really has, WebP → JPEG, small photos 2×."""
        for item, name in fixes:
            if self.stopping:
                break
            r = yield ("thread", lambda it=item, n=name: sc.fix_file(self.dest, it, n, self.exif, self.tmp, webm=self.webm),
                       f"bringing {name} up to date")
            if isinstance(r, Exception):
                self._log(f"{name}: couldn't bring it up to date — {r}")
            else:
                new_name, outcome, upscaled = r
                if new_name != name:
                    self.renamed.append((str(self.dest / name), str(self.dest / new_name)))
                    if new_name.lower().endswith(".mp4") and name.lower().endswith(".webm"):
                        self.webm_done += 1
                    else:
                        self.converted += 1
                elif name.lower().endswith(".webm") and self.webm:
                    self.webm_failed.append(item.key)
                if upscaled:
                    self.upscaled.append(str(self.dest / new_name))
                    self.enlarged += 1
                if outcome == "post":
                    self.fixed += 1
                self.record.refile(item, new_name, upscaled=upscaled)
                if self.webm and new_name.lower().endswith(".webm"):
                    self.record.items[item.key]["mp4"] = "failed"      # not tried again every run
            self.processed += 1
            self.bar.setValue(min(self.total, self.processed))

    def _lane(self, page: QWebEnginePage):
        """Resolves files — the full-size address behind each link, in this lane's hidden page or a host's API —
        and hands each to the download scheduler (`_enqueue`), then goes straight on to the next: a lane no
        longer waits out a download (Dec 21). It only runs ahead of the downloads so far: a site's resolved files
        waiting to start are kept to its number at once + 2 (`_ready_room`) — resolved addresses on some hosts
        don't last, and a site already at its limit gains nothing from more. A locked pixeldrain video (its
        hotlink captcha) is set aside for the person (`_person`)."""
        while not self.stopping:
            item = self._next_to_resolve()
            if item is None:
                if self.queue or self.ready or self.gates.active() or self.keeping or self.resolving:
                    yield ("sleep", 0.3)               # downloads still going (a failure may queue its twin)
                    continue
                break
            if item.remote and item.remote.locked:
                self.person_queue.append(item)
                continue
            self.resolving += 1
            try:
                if item.remote:
                    url = yield from self._host_url(page, item)
                else:
                    url = yield ("resolve", page, item)
                    if not url:
                        self._log(f"{item.link}: couldn't find the full-size file.")
            finally:
                self.resolving -= 1
            if url and self.shown < 3:                 # what the first files resolve to, for the log
                self.shown += 1
                self._log(f"{item.stem} → {url[:140]}")
            if not url:
                self._lost(item)
                self._count_done()
                continue
            ext = sc.extension(url, item.kind, item.remote.name if item.remote else "")
            if item.remote:
                self._log(f"↓ {item.stem}" + (f" “{item.remote.name}”" if item.remote.name else "")
                          + (f", {item.remote.size / 1048576:,.0f} MB" if item.remote.size else "") + f" from {item.kind}…")
            self._enqueue(item, url, ext)
        while self.gates.active() or self.keeping:           # (stopped: the downloads under way end first)
            yield ("sleep", 0.3)

    # -- the downloads: per site, as fast as each site allows (simpcity.SiteGates)

    def _ready_room(self, kind: str) -> bool:
        waiting = sum(1 for job in self.ready if job[0].kind == kind)
        return waiting < self.gates.limit(kind) + 2 and len(self.ready) < 3 * sc.ALL_AT_ONCE

    def _next_to_resolve(self) -> sc.Item | None:
        """The oldest queued file whose site has room for one more resolved and waiting."""
        for i, item in enumerate(self.queue):
            if self._ready_room(item.kind):
                del self.queue[i]
                return item
        return None

    def _enqueue(self, item: sc.Item, url: str, ext: str) -> None:
        self.ready.append((item, url, ext))
        self._pump()

    def _pump(self) -> None:
        """Starts every waiting download whose site has room now (the oldest first, so sites take turns);
        comes back when the next one's gap or pause is over."""
        for note in self.gates.take_notes():
            self._log(note)
        if self.stopping:
            return
        now = time.monotonic()
        soonest = None
        i = 0
        while i < len(self.ready):
            item, url, ext = self.ready[i]
            wait = self.gates.wait(item.kind, now)
            if wait == 0:
                del self.ready[i]
                self.gates.started(item.kind, now)
                self._start_job(item, url, ext, now)
                continue
            if wait != float("inf"):
                soonest = wait if soonest is None else min(soonest, wait)
            i += 1
        if soonest is not None:
            self._pump_timer.start(int(soonest * 1000) + 15)
        self._say_progress()

    def _start_job(self, item: sc.Item, url: str, ext: str, began: float) -> None:
        def done(path) -> None:
            why = self.direct_why.pop(item.key, "")
            nbytes = 0
            if isinstance(path, str) and path:
                try:
                    nbytes = os.path.getsize(path)
                except OSError:
                    pass
            busy = not path and sc.is_busy(why)
            self.gates.finished(item.kind, ok=bool(path), busy=busy, nbytes=nbytes, took=time.monotonic() - began)
            self.keeping += 1

            def kept(error, _r) -> None:
                self.keeping -= 1
                if error:
                    self._log(f"{item.stem}: {error}")
                self._count_done()
                self._pump()
            _Runner(self, self._keep(item, path), kept).start()
            self._pump()
        self._download(None, url, item, ext, done)

    def _count_done(self) -> None:
        self.processed += 1
        self.bar.setValue(min(self.total, self.processed))
        self._say_progress()

    def _say_progress(self) -> None:
        now = time.monotonic()
        if now - getattr(self, "_said_at", 0.0) < 0.4:
            return
        self._said_at = now
        sites = self.gates.summary()
        self._say(f"Downloading — {len(self.written):,} saved, {self.failed:,} failed, "
                  f"{len(self.queue) + len(self.ready):,} waiting" + (f" · now: {sites}" if sites else "") + ".")

    def _keep(self, item: sc.Item, path):
        """A download's outcome: a file to date and put in the folder, a copy of a video already in (or
        not a video at all), or nothing (failed). A zip is unpacked right away (`_keep_zip`)."""
        if isinstance(path, sc.Skip):
            self._skipped(item, path)
            return
        if not path:
            self._lost(item)
            return
        if item.archive:
            yield from self._keep_zip(item, path)
            return
        done = yield ("thread", lambda p=path, it=item: self._settle(p, it),
                      f"{item.stem} (dating it and saving it into the folder)")
        if self.exif and self.exif.note and not self.exif_noted:
            self.exif_noted = True
            self._log(self.exif.note)
        if isinstance(done, sc.Skip):
            self._skipped(item, done)
        elif isinstance(done, Exception):
            self._log(f"{item.link}: couldn't save it into the folder — {done}")
            self._lost(item)
        else:
            final, upscaled, outcome, size, sha = done
            self._log(f"✓ {final.name} — {sc.human_size(final)}"
                      + {"kept": ", its own date", "post": ", the post's date"}.get(outcome, "")
                      + (", upscaled 2×" if upscaled else ""))
            self.record.add(item, final.name, upscaled=upscaled, size=size, sha256=sha)
            if item.remote:
                self.from_hosts += 1
            stood_in = self.stand_ins.pop(item.key, [])
            self.failed -= len(stood_in)          # a copy that failed first is done: it's this
            near = list(item.near)
            for twin in self.dedup.settle(item.key, ok=True) + stood_in:
                self.record.add_same(twin, item.key)
                self.same += 1
                near += twin.near                 # the same video posted elsewhere: its words count too
            self._tag_by_words(str(final), near)
            self.written.append(str(final))
            self.untagged.append(str(final))
            if upscaled:
                self.upscaled.append(str(final))
            if self.present is not None and sc.is_video(final.name):
                self.present.add(final)
            if len(self.untagged) >= SAVE_EVERY or time.monotonic() - getattr(self, "last_save", 0.0) >= SAVE_SECONDS:
                self._save_and_tag()

    def _person(self):
        """The locked pixeldrain videos no other host had: each opens in the window, the person presses
        Download and answers pixeldrain's captcha, and the download it starts is taken (`_ask_person`).
        One nobody starts within a few minutes ends the step — the rest are tried next run."""
        items = [it for it in self.person_queue if not self.record.has(it.key)]
        self.person_queue = []
        if items:
            self._log(f"{len(items):,} pixeldrain video(s) are locked behind pixeldrain's captcha (marked as hotlinked) and no "
                      "other host has them: each opens in the window — press Download there and answer the captcha.")
        for n, item in enumerate(items):
            if self.stopping:
                break
            r = item.remote
            other = self.dedup.peek(r.size) or self.dedup.peek_hash(r.sha256)
            if self.record.has(item.key) or (other and self.record.has(other)):
                if other and not self.record.has(item.key):
                    self.record.add_same(item, other)
                    self.same += 1
                continue
            path = yield ("person", item, len(items) - n - 1)
            if path is None and not self.stopping:          # nobody pressed Download: the rest wait too
                self._log(f"No download started for {item.stem} — leaving the locked pixeldrain videos for next time.")
                for rest in items[n:]:
                    if not self.record.has(rest.key):
                        self.record.note_failed(rest)
                        self.person_left += 1
                break
            yield from self._keep(item, path)
            self.processed += 1
            self.bar.setValue(min(self.total, self.processed))

    def _host_url(self, page: QWebEnginePage, item: sc.Item):
        """A file-host video's address: from its host's API just before the download (cyberdrop's and
        bunkr's don't last), else what its page plays or links — pressing its download button if it
        shows nothing until then."""
        r = item.remote
        res = yield ("thread", lambda: fh.direct_url(r, self.ua), f"{item.stem} (asking {item.kind} for the file)")
        if isinstance(res, str) and res:
            return res
        if isinstance(res, Exception) and not isinstance(res, fh.NeedsBrowser):
            self._log(f"{item.stem}: {item.kind} didn't give the file ({res})" + (" — trying its page." if r.page else "."))
        if not r.page:
            return None
        got = yield ("hostfile", page, item)
        if not got:
            self._log(f"{item.stem}: couldn't find the video on {r.page}")
            return None
        url, name = got
        if name and not r.name:
            r.name = name
        if not r.referer:
            r.referer = r.page
        return url

    def _lost(self, item: sc.Item) -> None:
        """A file that didn't download: tried again next run — unless its server said it's gone (HTTP 404),
        then it's recorded as such — and the copies of a video that waited on it are tried now instead."""
        if item.key in self.gone_keys:
            self.gone += 1
            self.record.add_skipped(item, "gone from its server (HTTP 404)")
        else:
            self.failed += 1
            self.record.note_failed(item)
        if item.video:
            twins = self.dedup.settle(item.key, ok=False)
            if twins:
                self._log(f"{item.stem}: trying the same video on {', '.join(sorted({t.kind for t in twins}))} instead.")
                for t in twins:
                    self.stand_ins.setdefault(t.key, []).append(item)
                self.queue.extendleft(reversed(twins))
                self.total += len(twins)
                self.bar.setRange(0, self.total)

    def _skipped(self, item: sc.Item, why: sc.Skip) -> None:
        """A download not kept: a video already downloaded (or on its way) — recorded as that one — one
        already in the person's folder, one under the smallest size (noted for later), or a file-host link
        that isn't a video."""
        if isinstance(why, sc.TooSmall):
            self.small += 1
            self.record.note_small(item, why.size)
            for twin in self.dedup.settle(item.key, ok=False):     # the same file: just as small
                self.record.note_small(twin, why.size)
                self.small += 1
            if self.small <= SMALL_LOGGED:
                self._log(f"– {item.stem}: {why} — under {sc.megabytes(self.min_bytes)}, left out"
                          + (" (no more of these are listed)." if self.small == SMALL_LOGGED else "."))
            return
        if isinstance(why, sc.InFolder):
            self.in_folder += 1
            self.record.add_present(item, why.rel, why.how)
            for twin in self.dedup.settle(item.key, ok=True):
                self.record.add_same(twin, item.key)
                self.same += 1
            self._log(f"= {item.stem} is already in the folder as {why.rel} ({why.how}) — not saved again.")
            return
        if isinstance(why, sc.Duplicate):
            if self.record.has(why.other):
                self.record.add_same(item, why.other)
                self.same += 1
                self._log(f"= {item.stem} is the same video as {self.record.file_of(why.other) or why.other} — not saved twice.")
            elif not self.dedup.wait(why.other, item):
                self.queue.appendleft(item)                # the one it matched failed meanwhile: try it
                self.total += 1
                self.bar.setRange(0, self.total)
        else:
            self.not_video += 1
            self.record.add_skipped(item, str(why))
            self._log(f"{item.stem}: not a video ({why}) — left alone.")

    def _keep_zip(self, item: sc.Item, path: str):
        """A zip in: its photos and videos taken out and each put in the folder as any download is (the
        photo rules, WebM → MP4, the date rule, a video already downloaded from another host dropped), named
        `<host>-<id>-<its path in the zip>`; then the zip is deleted and recorded as done."""
        name = item.remote.name if item.remote and item.remote.name else os.path.basename(path)
        self._log(f"📦 {item.stem} “{name}” — {sc.human_size(path)} in; taking out its photos and videos…")
        done = yield ("thread", lambda p=path, it=item: self._settle_zip(p, it),
                      f"{item.stem} (taking the photos and videos out of the zip)")
        if isinstance(done, Exception):
            self._log(f"{item.link}: couldn't unpack the zip — {done}")
            self._lost(item)
            return
        saved, upscaled, notes, same, size = done
        for line in notes[:8]:
            self._log(f"   {line}")
        if len(notes) > 8:
            self._log(f"   …and {len(notes) - 8} more")
        if not saved and not same:
            if self.min_bytes and any("left out" in n for n in notes):
                self._log(f"{item.link}: nothing in the zip was {sc.megabytes(self.min_bytes)} or more.")
                self.record.add_skipped(item, f"nothing in it of {sc.megabytes(self.min_bytes)} or more")
                return
            self._log(f"{item.link}: the zip held no photos or videos.")
            self.record.add_skipped(item, "a zip with no photos or videos")
            return
        photos = sum(1 for f in saved if not sc.is_video(f.name))
        self._log(f"✓ {name}: {photos:,} photo{'s' if photos != 1 else ''} and {len(saved) - photos:,} "
                  f"video{'s' if len(saved) - photos != 1 else ''} saved"
                  + (f", {same:,} already downloaded from another link" if same else "")
                  + (f", {len(upscaled):,} upscaled 2×" if upscaled else ""))
        self.record.add_archive(item, [f.name for f in saved], [f.name for f in upscaled], size)
        if item.remote:
            self.from_hosts += 1
        self.zips += 1
        for f in saved:
            self.written.append(str(f))
            self.untagged.append(str(f))
            self._tag_by_words(str(f), item.near)
        self.upscaled += [str(f) for f in upscaled]

    def _tag_by_words(self, path: str, near: list[str]) -> None:
        """The tags the words beside a download give (`simpcity.tags_in`), put on with the next save."""
        got = sc.tags_in(near, getattr(self, "tag_list", []))
        if got:
            self.extra_tags[path] = got
            self.auto_tagged += 1

    def _settle_zip(self, path: str, item: sc.Item):
        """On a worker thread: the zip unpacked into a work folder and each photo/video settled like a
        download of its own. Returns (saved files, upscaled ones, notes, how many were videos already
        downloaded elsewhere, the zip's size)."""
        work = tempfile.mkdtemp(prefix="zip-", dir=str(self.tmp))
        try:
            size = os.path.getsize(path)
            members, notes = sc.unpack(path, work, item.stem)
            try:
                os.remove(path)                            # the zip itself isn't kept
            except OSError:
                pass
            saved, upscaled, same = [], [], 0
            small = 0
            for m in members:
                if self.stopping:
                    notes.append("stopped part way — the rest of the zip comes next run")
                    break
                try:
                    if self.min_bytes and os.path.getsize(m.path) < self.min_bytes:
                        small += 1
                        os.remove(m.path)
                        continue
                    if sc.is_video(m.path):
                        sha = sc.file_sha256(m.path)
                        other = self.dedup.match_hash(f"{item.key}/{m.name}", sha)
                        hit = None if other or self.present is None else \
                            self.present.same(m.path, os.path.getsize(m.path))
                        if other or hit:
                            same += 1
                            if hit:
                                notes.append(f"{m.name}: already in the folder as {hit[0]} ({hit[1]})")
                            os.remove(m.path)
                            continue
                    p, up = sc.prepare_image(m.path)
                    if self.webm:
                        p, how = sc.prepare_video(p)
                        if how in ("converted", "renamed"):
                            self.webm_done += 1
                    if self.min_bytes and not up and os.path.getsize(p) < self.min_bytes:
                        small += 1                 # (its MP4 came out under the minimum)
                        os.remove(p)
                        continue
                    outcome = sc.apply_date(p, item.posted, self.exif)
                    if outcome == "kept":
                        self.kept += 1
                    elif outcome == "post":
                        self.post_dated += 1
                    final = sc.place(p, self.dest, f"{m.stem}{os.path.splitext(p)[1].lower()}")
                    saved.append(final)
                    if up:
                        upscaled.append(final)
                except OSError as e:
                    notes.append(f"{m.name}: couldn't be saved ({e})")
            if small:
                notes.append(f"{small:,} file{'s' if small != 1 else ''} under {sc.megabytes(self.min_bytes)} left out")
            if self.present is not None:
                for f in saved:
                    if sc.is_video(f.name):
                        self.present.add(f)
            if self.stopping and len(saved) < len(members):
                raise OSError("stopped while unpacking")       # not recorded: the whole zip comes again
            return saved, upscaled, notes, same, size
        except OSError as e:
            return e
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _settle(self, path: str, item: sc.Item):
        """On a worker thread: for a video, its size and SHA-256 as downloaded (the same video from
        another host is dropped here — before a WebM is converted, so it's the host's file that's
        compared); WebP → JPEG and the small-photo upscale, WebM → MP4, the date rule, then into the drive
        folder. Returns (where it landed, upscaled, date outcome, size, sha256)."""
        try:
            size, sha = 0, ""
            if self.min_bytes and (got := os.path.getsize(path)) < self.min_bytes:
                os.remove(path)
                return sc.TooSmall(got)
            if item.video or sc.is_video(path):
                size = os.path.getsize(path)
                sha = sc.file_sha256(path)
                other = self.dedup.match_hash(item.key, sha)
                if other:
                    os.remove(path)
                    return sc.Duplicate(other)
                hit = self.present.same(path, size) if self.present is not None else None
                if hit:
                    os.remove(path)
                    return sc.InFolder(*hit)
                self.dedup.note_size(item.key, size)
            path, upscaled = sc.prepare_image(path)
            how = ""
            if self.webm:
                path, how = sc.prepare_video(path)
                if how in ("converted", "renamed"):
                    self.webm_done += 1
                elif how == "failed":
                    self.webm_failed.append(item.key)
            if self.min_bytes and not upscaled and (got := os.path.getsize(path)) < self.min_bytes:
                # (a WebM above the minimum can come out of its conversion to MP4 below it — what's saved counts)
                os.remove(path)
                return sc.TooSmall(got, "as an MP4" if how == "converted" else "")
            outcome = sc.apply_date(path, item.posted, self.exif)
            if outcome == "kept":
                self.kept += 1
            elif outcome == "post":
                self.post_dated += 1
            final = sc.place(path, self.dest, f"{item.stem}{os.path.splitext(path)[1].lower()}")
            return final, upscaled, outcome, size, sha
        except OSError as e:
            return e

    def _save_and_tag(self) -> None:
        """The record and the new files' tags — every `SAVE_SECONDS` / `SAVE_EVERY` files and at the end (on the GUI
        thread: the record is only ever touched here). One tag write for both tags (`TagStore.add_each`): every
        20 files, two whole-table writes had the window stop again and again on a big drive."""
        self.last_save = time.monotonic()
        try:
            self.record.save()
        except OSError as e:
            self._log(f"Couldn't save the download record: {e}")
        if self.tags is None:
            return
        try:
            if self.renamed:                       # a converted file takes its tags to its new name
                self.tags.carry(self.renamed)
                self.tags.forget([old for old, _new in self.renamed])
                self.renamed = []
            if self.untagged or self.upscaled:
                wanted: dict[str, list[str]] = {p: [sc.TAG] for p in self.untagged}
                for p in self.upscaled:
                    wanted.setdefault(p, []).append(sc.UPSCALED_TAG)
                for p in self.untagged:
                    wanted[p] += self.extra_tags.pop(p, [])
                self.tags.add_each(wanted)
                self.untagged, self.upscaled = [], []
        except OSError as e:
            self._log(f"Couldn't tag the files: {e}")

    def _lane_done(self, error, _returned) -> None:
        if error:
            self._log(f"Stopped a download lane: {error}")
        self.active -= 1
        if self.active > 0:
            return
        if self.person_queue and not self.stopping:
            def person_done(err, _r) -> None:
                if err:
                    self._log(f"Stopped the pixeldrain step: {err}")
                self._finish()
            _Runner(self, self._person(), person_done).start()
            return
        self._finish()

    def _finish(self) -> None:
        """The run's end: what a stop left in the queue (and copies still waiting on another) is kept for
        the next run, each file-host link is marked done if everything in it is, then the record and tags."""
        for item in list(self.queue) + [job[0] for job in self.ready] + self.person_queue + self.dedup.left_waiting():
            if not self.record.has(item.key):
                self.record.note_failed(item)
        self.queue.clear()
        self.ready = []
        self.person_queue = []
        self.record.settle_links()
        self._save_and_tag()
        self._end()

    def _drop_tmp(self) -> None:
        """The window's temporary folder, gone (closed, or the app quitting)."""
        shutil.rmtree(self.tmp, ignore_errors=True)
        sc.LIVE_TEMP.discard(str(self.tmp))

    def _end(self, problem: str | None = None) -> None:
        self.running = False
        # What's left in the temporary folder is only pieces of downloads that didn't finish (a finished one is moved
        # to the drive): a run's end — or a stop — empties it. A window closed during the run goes with it.
        freed = sc.empty_dir(self.tmp)
        if freed >= 50 * sc.MB:
            self._log(f"Cleared {sc.megabytes(freed)} of unfinished downloads from the Mac's temporary folder.")
        if not self.isVisible():
            self._drop_tmp()
        try:
            profile().clearHttpCache()                  # (the pages' cache: nothing worth keeping between runs)
        except RuntimeError:
            pass
        if self.exif:
            self.exif.close()
        self.go_btn.setEnabled(True)
        self.go_btn.setText("Get New")
        self.stop_btn.setEnabled(False)
        self.bar.setVisible(False)
        n = len(getattr(self, "written", []))
        self.kinds.setEnabled(True)
        self.min_mb.setEnabled(True)
        self.tag_edit.setEnabled(True)
        self.get_tags_btn.setEnabled(True)
        if problem:
            msg = problem
        elif n == 0 and not self.failed and not getattr(self, "person_left", 0):
            msg = "Nothing new in the thread."
        else:
            msg = f"Saved {n:,} file{'s' if n != 1 else ''} into “{self.person.name}/{sc.FOLDER}”"
            if self.failed:
                msg += f"; {self.failed:,} failed (they'll be tried again next time)"
                if self.fail_hosts:
                    msg += " — " + ", ".join(f"{h} ×{n} ({self.fail_why.get(h, '')})"
                                             for h, n in sorted(self.fail_hosts.items(), key=lambda kv: -kv[1])[:3])
            msg += "."
            if n:
                msg += f" {self.kept:,} kept their own date; {self.post_dated:,} got the post's date."
        if not problem and getattr(self, "gone", 0):
            msg += (f" {self.gone:,} file{'s were' if self.gone != 1 else ' was'} gone from {'their' if self.gone != 1 else 'its'} "
                    "server (HTTP 404) — not tried again.")
        if not problem and self.person_left:
            msg += (f" {self.person_left:,} locked pixeldrain video{'s wait' if self.person_left != 1 else ' waits'} for you to "
                    "press Download on pixeldrain — run Get New again when you're at the Mac.")
        if not problem and getattr(self, "auto_tagged", 0):
            msg += (f" {self.auto_tagged:,} download{'s' if self.auto_tagged != 1 else ''} tagged by "
                    "the words in their posts.")
        if not problem and (getattr(self, "small", 0) or getattr(self, "in_folder", 0) or getattr(self, "zips_later", 0)):
            if self.in_folder:
                msg += (f" {self.in_folder:,} video{'s were' if self.in_folder != 1 else ' was'} already in the folder "
                        "(same size, or same length and nearly the same size) — not saved again.")
            if self.small:
                msg += (f" {self.small:,} file{'s' if self.small != 1 else ''} under {sc.megabytes(self.min_bytes)} "
                        "left out (kept for a run with a lower size).")
            if self.zips_later:
                msg += f" {self.zips_later:,} zip{'s' if self.zips_later != 1 else ''} kept for a run with photos on."
        if not problem and (self.from_hosts or self.same or self.not_video or self.links_failed):
            parts = []
            videos = self.from_hosts - self.zips
            if videos:
                parts.append(f"{videos:,} video{'s' if videos != 1 else ''} came from file hosts")
            if self.zips:
                parts.append(f"{self.zips:,} zip{'s' if self.zips != 1 else ''} unpacked into the folder")
            if self.same:
                parts.append(f"{self.same:,} were the same video on another host or link (downloaded once)")
            if self.not_video:
                parts.append(f"{self.not_video:,} host link(s) weren't videos")
            if self.links_failed:
                parts.append(f"{len(self.links_failed):,} link(s) couldn't be listed ("
                             + ", ".join(sorted(set(self.links_failed))) + " — tried again next time)")
            msg += " " + "; ".join(parts)[:1].upper() + "; ".join(parts)[1:] + "."
        if not problem and (getattr(self, "webm_done", 0) or getattr(self, "webm_failed", [])):
            msg += f" {self.webm_done:,} WebM video{'s' if self.webm_done != 1 else ''} made into MP4."
            if self.webm_failed:
                msg += f" {len(self.webm_failed):,} WebM couldn't be converted (kept as WebM)."
        if not problem and (self.fixed or self.converted or self.enlarged):
            msg += (f" Earlier downloads: {self.fixed:,} got their post's real date, {self.converted:,} WebP → JPEG, "
                    f"{self.enlarged:,} small photos upscaled 2×.")
        self._say(msg)
        self._log(msg)
        sc.forget_scores(self.dest)
        self.finished.emit(str(self.dest), list(getattr(self, "written", [])))

    # ------------------------------------------------------------------ carrying out requests
    def handle(self, req: tuple, cb) -> None:
        kind = req[0]
        if kind == "read":
            self._read(req[1], req[2], cb)
        elif kind == "login":
            self._ask_login(cb)
        elif kind == "resolve":
            self._resolve(req[1], req[2], cb)
        elif kind == "download":
            self._download(*req[1:], cb=cb)
        elif kind == "hostpage":
            self._host_page(req[1], req[2], cb)
        elif kind == "hostfile":
            self._host_file(req[1], req[2], cb)
        elif kind == "person":
            self._ask_person(req[1], req[2], cb)
        elif kind == "sleep":
            until = time.monotonic() + float(req[1])

            def tick(cb=cb) -> None:
                left = until - time.monotonic()
                if self.stopping or left <= 0:
                    cb(None)
                else:
                    QTimer.singleShot(int(min(500, left * 1000)) + 1, tick)
            QTimer.singleShot(int(min(500, max(0.0, until - time.monotonic()) * 1000)) + 1, tick)
        elif kind == "thread":
            fn = req[1]
            label = req[2] if len(req) > 2 else ""
            state = {"done": False}
            if label:
                # A step that takes this long is worth a line — a stuck one used to leave the log silent.
                QTimer.singleShot(60000, lambda: None if state["done"] else self._log(f"still working on {label}…"))
            def answered(result, cb=cb) -> None:
                state["done"] = True
                cb(result)

            def work() -> None:
                try:
                    result = fn()
                except Exception as e:  # noqa: BLE001
                    result = e
                self.bridge.done.emit(answered, result)
            threading.Thread(target=work, daemon=True).start()
        else:
            raise ValueError(kind)

    def _poll(self, page: QWebEnginePage, js: str, accept, cb, timeout: float, on_challenge=None,
              every: int = 250) -> None:
        """Runs `js` on `page` every `every` ms until `accept(result)` is true (→ cb(result)) or `timeout`
        seconds pass (→ cb(None)). While the page shows a "you're human?" check the clock waits (up to
        15 minutes): the person is answering it."""
        started = time.monotonic()
        deadline = [started + timeout]
        challenged = [False]
        script = sc.json_call(js)

        def tick() -> None:
            page.runJavaScript(script, 0, got)

        def got(raw) -> None:
            result = sc.parse_result(raw)
            now = time.monotonic()
            if result.get("challenge"):
                if not challenged[0]:
                    challenged[0] = True
                    if on_challenge:
                        on_challenge()
                deadline[0] = max(deadline[0], min(now + 20, started + 900))
            elif accept(result):
                cb(result)
                return
            if now > deadline[0] or (self.stopping and now - started > 5):
                cb(None)
                return
            QTimer.singleShot(every if not challenged[0] else 1000, tick)

        QTimer.singleShot(min(every, 150), tick)

    def _read(self, url: str, n: int, cb) -> None:
        """Page `n` of the thread in the visible view, read once it's that page and its posts are there
        (until then the view can still hold the page before). SimpCity's tracking scripts can keep a
        page from ever finishing loading, so one still loading after a while is read as it stands."""
        before = self.view.url().toString()
        self.view.load(QUrl(url))
        self.last_page: dict = {}
        t0 = time.monotonic()

        def accept(r: dict) -> bool:
            self.last_page = r
            if r.get("limited"):
                return True                                # "too many requests": the crawl waits it out
            if r.get("error") or int(r.get("page") or 1) != n:
                return False
            if not showing(str(r.get("href") or ""), url, before):
                return False                               # (still the page it was on — SimpCity's home on a new folder)
            return bool(r.get("posts")) or r.get("ready") == "complete" or \
                (r.get("ready") == "interactive" and time.monotonic() - t0 > 12)

        def checking() -> None:
            self.last_page = {"challenge": True}
            self._say("SimpCity is checking that a person is asking — answer it in the window below; the download "
                      "carries on by itself.")

        self._poll(self.view.page(), sc.POSTS_JS, accept, cb, 90, on_challenge=checking)

    def _ask_login(self, cb) -> None:
        """No links on the first page and not logged in: SimpCity shows links to members only."""
        self.view.load(QUrl(LOGIN))
        self._say("SimpCity shows its links only to members. Log in below — the download starts again by itself.")
        self._log("Waiting for you to log in to SimpCity…")

        saw_login = [False]

        def check() -> None:
            self.view.page().runJavaScript(sc.LOGGED_IN_JS.strip(), 0, answer)

        def answer(v) -> None:
            if v == "login-page":
                saw_login[0] = True
            if self.stopping:
                cb(None)
            elif v == "yes" or (v == "left-login" and saw_login[0]):
                self._log("Logged in.")
                cb(None)
            else:
                QTimer.singleShot(1500, check)

        QTimer.singleShot(1500, check)

    def _pixhost_headers(self) -> dict[str, str]:
        return {"User-Agent": self.ua, "Referer": sc.PIXHOST_REFERER, "Accept-Language": "en-US,en;q=0.9"}

    def _resolve(self, page: QWebEnginePage, item: sc.Item, cb) -> None:
        """The full-size file behind a goonbox/turbo link, worked out in this lane's hidden page:
        goonbox's own API first (`original_url`), else what the page shows once its script has built it.
        A pixhost image needs no browser: its address from its thumbnail, else its show page
        (`simpcity.pixhost_resolve`, on a worker thread)."""
        if item.kind == "pixhost":
            headers = self._pixhost_headers()

            def work() -> None:
                url, why = sc.pixhost_resolve(item.link, headers)
                if not url:
                    self.bridge.done.emit(lambda _v: (self._log(f"pixhost {item.ident}: {why}"), cb(None)), None)
                else:
                    self.bridge.done.emit(cb, url)
            threading.Thread(target=work, daemon=True).start()
            return
        if item.kind == "goonbox":
            self._goonbox_api(page, item, lambda url: cb(url) if url else self._resolve_page(page, item, cb))
        else:
            self._resolve_page(page, item, cb)

    def _show_check(self, url: str) -> None:
        """A check a hidden page can't pass, shown in the window for the person (the cookie it leaves
        lets every lane through)."""
        self.view.load(QUrl(url))
        self._say(f"{QUrl(url).host()} is checking that a person is asking — answer it in the window below; "
                  "the download carries on by itself.")

    def _goonbox_api(self, page: QWebEnginePage, item: sc.Item, cb) -> None:
        """`/api/images/<id>` asked from a goonbox page — the lane stays on goonbox, so after the first
        file each one is a single quick request."""
        start, read = sc.goonbox_api_js(item.ident)

        def answered(r) -> None:
            ok = r and int(r.get("status") or 0) == 200 and r.get("url")
            cb(r["url"] if ok else None)

        def ask(_ready=None) -> None:
            if _ready is False:
                cb(None)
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

    def _resolve_page(self, page: QWebEnginePage, item: sc.Item, cb) -> None:
        """What the goonbox/turbo page shows (its video, download link, or full-size picture)."""
        page.load(QUrl(item.link))
        t0 = time.monotonic()

        def mine(r) -> bool:
            """Only an answer from this file's own page counts (not the page before it)."""
            return item.ident in str(r.get("href") or "")

        def done(r) -> None:
            if r is None and not self.stopping:
                page.load(QUrl(item.link))            # one fresh try (a cleared check, a slow page)
                self._poll(page, sc.resolve_js(item.kind),
                           lambda x: mine(x) and (bool(x.get("url")) or bool(x.get("gone"))),
                           lambda x: cb((x or {}).get("url") or None), 30)
                return
            cb((r or {}).get("url") or None)

        self._poll(page, sc.resolve_js(item.kind),
                   lambda r: mine(r) and (bool(r.get("url")) or bool(r.get("gone")) or
                                          (r.get("ready") == "complete" and time.monotonic() - t0 > 12)), done, 45,
                   on_challenge=lambda: self._show_check(item.link))

    # -- file-host pages

    def _host_page(self, page: QWebEnginePage, url: str, cb) -> None:
        """A file host's folder page, read once its script has listed the files (`filehosts.HOST_PAGE_JS`):
        → its answer, or None when it never loaded."""
        page.load(QUrl(url))
        t0 = time.monotonic()
        path = QUrl(url).path().rstrip("/")

        def accept(r: dict) -> bool:
            if QUrl(str(r.get("href") or "")).path().rstrip("/") != path:
                return False                               # still the page before (another folder, maybe)
            listed = bool(r.get("files") or r.get("pages") or r.get("gone"))
            return (listed and time.monotonic() - t0 > 3) or (r.get("ready") == "complete" and time.monotonic() - t0 > 12)
        self._poll(page, fh.HOST_PAGE_JS, accept, cb, 60, on_challenge=lambda: self._show_check(url))

    def _host_file(self, page: QWebEnginePage, item: sc.Item, cb) -> None:
        """The video a file's page plays or links (→ (address, name)) — and when it shows none, its
        download button pressed: the page then plays it, links it, or starts a download, whose address
        is taken (`_download_requested`) and fetched like any other."""
        r = item.remote
        page.load(QUrl(r.page))
        t0 = [time.monotonic()]
        state = {"clicked": False, "done": False}

        def finish(got) -> None:
            if state["done"]:
                return
            state["done"] = True
            self.click_wait.pop(id(page), None)
            cb(got)

        def accept(x: dict) -> bool:
            # Only this file's own page counts (the lane can still show the file before it, on the same
            # host); once its button is pressed, wherever it went.
            if not state["clicked"] and r.fid.lower()[:8] not in str(x.get("href") or "").lower():
                return False
            return bool(x.get("files")) or bool(x.get("gone")) or \
                (x.get("ready") == "complete" and time.monotonic() - t0[0] > (8 if not state["clicked"] else 15))

        def shown(x) -> None:
            if state["done"]:
                return
            best = fh.best_file(x or {})
            if best:
                finish((best[0], best[1] or str((x or {}).get("name") or "")))
            elif x and not x.get("gone") and not state["clicked"]:
                state["clicked"] = True
                t0[0] = time.monotonic()
                self.click_wait[id(page)] = lambda url, name: finish((url, name or str(x.get("name") or "")))
                page.runJavaScript(sc.json_call(fh.CLICK_DOWNLOAD_JS), 0,
                                   lambda raw: self._poll(page, fh.HOST_PAGE_JS, accept, shown, 30)
                                   if sc.parse_result(raw).get("clicked") else finish(None))
            else:
                finish(None)
        self._poll(page, fh.HOST_PAGE_JS, accept, shown, 45, on_challenge=lambda: self._show_check(r.page))

    def _download(self, page: QWebEnginePage, url: str, item: sc.Item, ext: str, cb) -> None:
        """Into the Mac's temp folder: fetched directly first — the image server answers plain requests,
        and this is quick — then, if that's refused, by Chromium itself. A failure is logged with why
        and where (`_failed`), so a host that won't serve is visible. A video's size is checked as it
        starts (`simpcity.Dedup`): one already downloaded, or on its way from another host, is dropped
        there (→ `simpcity.Duplicate`), and a file-host link that answers with a photo or an archive is
        no video (→ `simpcity.NotVideo`)."""
        name = f"{item.stem}-{int(time.time() * 1000)}.{ext}"
        host = QUrl(url).host()
        r = item.remote
        # Qt objects belong to this (GUI) thread: everything the worker needs is read here.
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

        def direct_done(result) -> None:
            if isinstance(result, sc.Skip):
                cb(result)
                return
            path, why = result if isinstance(result, tuple) else (None, str(result))
            if path:
                cb(path)
                return
            self.direct_why[item.key] = why or ""
            if self.direct_noted < 3:
                self.direct_noted += 1
                self._log(f"{item.stem}: a plain download didn't work ({why}) — trying the browser.")
            self._browser_download(url, item, name, why, referer, check, cb)

        limit = 4 * 3600 if item.video else 600
        target = os.path.join(str(self.tmp), name)
        gates = self.gates

        def fetch() -> tuple:
            # A busy server (turbo's CDN answers 503 under load) is asked again after a pause, before the
            # browser is tried.
            import net_fetch
            stop = lambda: bool(self.stopping)                       # noqa: E731
            for wait in (*sc.BUSY_WAITS, None):
                # (busy=False: a busy server's waits are the tuned ones here; cut-off transfers and resets are
                # still resumed and retried inside)
                got = sc.fetch(url, headers, target, limit=limit, check=check, busy=False, stop=stop)
                if not got[0] and sc.is_busy(got[1]):
                    gates.busy(item.kind)                 # its site halves its downloads at once, now
                if got[0] or wait is None or self.stopping or not sc.is_busy(got[1]):
                    return got
                try:
                    net_fetch.wait(wait, stop)                       # Stop ends the wait, not 40 s later
                except net_fetch.Stopped:
                    return None, "stopped"
            return got
        self.handle(("thread", fetch, f"{item.stem} (downloading {url[:90]})"), direct_done)

    def _checker(self, item: sc.Item):
        """What a download's first answer is checked against (on a worker thread, or here for Chromium's)."""
        dedup = self.dedup

        def check(size: int | None, ctype: str) -> None:
            ctype = (ctype or "").lower()
            if item.archive:
                if ctype.startswith(("image/", "audio/", "text/", "video/")):
                    raise sc.NotVideo(f"the host sent {ctype}, not a zip")
                return
            if item.remote and (ctype.startswith(("image/", "audio/", "text/")) or ctype in (
                    "application/zip", "application/x-zip-compressed", "application/x-rar-compressed",
                    "application/vnd.rar", "application/x-7z-compressed", "application/pdf")):
                raise sc.NotVideo(f"the host sent {ctype}")
            if self.min_bytes and size and size < self.min_bytes:
                raise sc.TooSmall(size)
            if item.video:
                rel = self.present.exact(size) if self.present is not None else None
                if rel:
                    raise sc.InFolder(rel, "the same size")
                other = dedup.claim(item.key, size)
                if other:
                    raise sc.Duplicate(other)
        return check

    def _browser_download(self, url: str, item: sc.Item, name: str, direct_why: str, referer: str, check, cb) -> None:
        """Chromium fetches it (for a server that turns plain requests away), started from the window's
        page and matched back by its address as well as its name. It's given up when it never starts, or
        when it stops moving for two minutes (a photo: two minutes in all)."""
        state = {"started": False, "done": False, "req": None, "got": -1}
        video = item.video or sc.is_video(name)

        def finish(path, why: str = "") -> None:
            if state["done"]:
                return
            state["done"] = True
            if not path and state["req"] is not None:
                try:
                    state["req"].cancel()
                except RuntimeError:
                    pass
            self.pending.pop(name, None)
            self.pending_urls.pop(url, None)
            self.referer.by_url.pop(url, None)
            if isinstance(path, sc.Skip):
                cb(path)
                return
            if not path:
                self._failed(item, url, f"{direct_why}; in the browser: {why or 'failed'}")
                if sc.is_gone(direct_why):
                    self.gone_keys.add(item.key)       # the server says it isn't there: not tried every run
            cb(path)

        def requested(req) -> None:
            state["started"] = True
            state["req"] = req

        self.pending[name] = (finish, requested, check)
        self.pending_urls[url] = name
        if referer:
            self.referer.by_url[url] = sc.referer_origin(referer)
        if item.remote and item.remote.cookies:
            self._set_cookies(url, item.remote.cookies)
        self.view.page().download(QUrl(url), name)

        def watchdog() -> None:
            if not state["started"]:
                finish(None, "it never started")

        def moving() -> None:
            if state["done"]:
                return
            req = state["req"]
            got = req.receivedBytes() if req is not None else 0
            if not video or got <= state["got"]:
                finish(None, "it stopped" if video else "it took too long")
                return
            state["got"] = got
            QTimer.singleShot(120000, moving)
        QTimer.singleShot(20000, watchdog)
        QTimer.singleShot(120000, moving)

    def _set_cookies(self, url: str, cookies: dict[str, str]) -> None:
        """A host's cookies (gofile's guest account) into the browser, for its own download."""
        try:
            from PySide6.QtNetwork import QNetworkCookie
        except ImportError:
            return
        host = QUrl(url).host()
        domain = "." + ".".join(host.split(".")[-2:])
        store = profile().cookieStore()
        for k, v in cookies.items():
            c = QNetworkCookie(k.encode(), v.encode())
            c.setDomain(domain)
            c.setPath("/")
            c.setExpirationDate(QDateTime.currentDateTime().addDays(1))
            store.setCookie(c, QUrl(f"https://{host}/"))

    def _failed(self, item: sc.Item, url: str, why: str) -> None:
        host = QUrl(url).host() or "?"
        self.fail_hosts[host] = self.fail_hosts.get(host, 0) + 1
        self.fail_why[host] = why
        if self.fail_hosts[host] <= 3:                 # the first few per server; the summary counts the rest
            self._log(f"{item.stem}: couldn't download {url[:120]} — {why}")

    def _ask_person(self, item: sc.Item, left: int, cb) -> None:
        """A locked pixeldrain video's page in the window, for the person to press Download and answer
        pixeldrain's captcha; the download that starts there is taken (`_download_requested`) — accepted
        as it is, since the address it carries works once. → the file, a `simpcity.Skip`, or None when
        nobody started one within four minutes (or Stop)."""
        r = item.remote
        ext = sc.extension(r.url, item.kind, r.name)
        name = f"{item.stem}-{int(time.time() * 1000)}.{ext}"
        state = {"done": False, "req": None, "got": -1}

        def finish(path, why: str = "") -> None:
            if state["done"]:
                return
            state["done"] = True
            self.person_wait = None
            if not path and state["req"] is not None:
                try:
                    state["req"].cancel()
                except RuntimeError:
                    pass
            if why:
                self._log(f"{item.stem}: {why}")
            # None: nobody started a download; False: one started and failed.
            cb(path or (False if state["req"] is not None else None))

        clock = {"since": time.monotonic()}          # when it was asked for, or last moved

        def started(req) -> None:
            state["req"] = req
            clock["since"] = time.monotonic()
            self._log(f"↓ {item.stem} “{r.name or item.stem}” — the download you started on pixeldrain…")

        self.person_wait = {"item": item, "name": name, "finish": finish, "started": started}
        self.view.load(QUrl(r.page))
        self._say(f"pixeldrain locks “{r.name or item.stem}” behind a captcha (it's marked as hotlinked, and no other "
                  f"host has it): press Download in the window below and answer the captcha"
                  + (f" — {left:,} more after this." if left else ".") + " Stop leaves them for next time.")

        def watch() -> None:
            if state["done"]:
                return
            if self.stopping:
                finish(None)
                return
            req, now = state["req"], time.monotonic()
            if req is None:
                if now - clock["since"] > 240:
                    finish(None)
                    return
            else:
                got = req.receivedBytes()
                if got > state["got"]:
                    state["got"], clock["since"] = got, now
                elif now - clock["since"] > 120:
                    finish(None, "the download stopped moving")
                    return
            QTimer.singleShot(1000, watch)
        QTimer.singleShot(1000, watch)

    def _download_requested(self, req: QWebEngineDownloadRequest) -> None:
        page = req.page() if hasattr(req, "page") else None
        take = self.click_wait.pop(id(page), None) if page is not None else None
        if take is not None:
            # A file page's download button started this: its address is what the lane wanted.
            url, file = req.url().toString(), req.suggestedFileName() or req.downloadFileName()
            req.cancel()
            take(url, file)
            return
        person = self.person_wait
        if person is not None and "pixeldrain" in req.url().host() and (page is None or page is self.view.page()):
            # The person pressed Download on the locked pixeldrain video in the window.
            person["started"](req)
            self._take(req, person["name"], person["finish"], self._checker(person["item"]))
            return
        name = self.pending_urls.get(req.url().toString())
        entry = self.pending.get(req.downloadFileName()) or self.pending.get(req.suggestedFileName()) \
            or (self.pending.get(name) if name else None)
        if entry is None:
            return                                   # someone's own download in the window — leave it alone
        finish, requested, check = entry
        requested(req)
        self._take(req, name or req.suggestedFileName() or req.downloadFileName(), finish, check)

    def _take(self, req: QWebEngineDownloadRequest, file: str, finish, check) -> None:
        """Chromium's download into the Mac's temp folder as `file` — after `check` has seen its size and
        type — reporting the file (or why not) to `finish` once it ends."""
        if check is not None:
            try:
                total = req.totalBytes()
                check(total if total and total > 0 else None, req.mimeType() or "")
            except sc.Skip as skip:
                finish(skip)
                return
        req.setDownloadDirectory(str(self.tmp))
        req.setDownloadFileName(file)
        path = os.path.join(str(self.tmp), req.downloadFileName())

        def changed(*_args) -> None:
            # An interrupted download can stay "resumable" and never count as finished (a 403 did): an
            # interruption or cancel ends it here too.
            states = QWebEngineDownloadRequest.DownloadState
            stopped = req.state() in (states.DownloadInterrupted, states.DownloadCancelled)
            if not req.isFinished() and not stopped:
                return
            ok = req.state() == states.DownloadCompleted
            html = (req.mimeType() or "").startswith("text/")
            if ok and not html and os.path.exists(path) and os.path.getsize(path) > 0:
                finish(path)
                return
            if ok:
                try:
                    os.remove(path)
                except OSError:
                    pass
            finish(None, "it sent a page, not the file" if html else (req.interruptReasonString() or "interrupted"))

        req.isFinishedChanged.connect(changed)
        req.stateChanged.connect(changed)
        req.accept()


def main() -> None:
    if len(sys.argv) < 2 or not os.path.isdir(sys.argv[1]):
        sys.exit('usage: simpcity_downloader.py "<person folder>" [thread-url]')
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv[:1])
    import shared_tags
    win = SimpCityWindow(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None, tags=shared_tags.default_store())
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
