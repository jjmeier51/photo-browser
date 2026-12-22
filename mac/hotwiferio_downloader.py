"""Download from HotWifeRio… — the videos and photo sets of your own hotwiferio.com membership, into a folder,
and the blog's photos (§7.4n, Dec 22: on a blog page the list is its photos — pick any, across its entries — each
downloaded at its largest into `<folder>/Blog/` with its own entry's words as its caption and the entry's date as its
capture date).
(`hotwiferio.py` reads the pages, picks the files and writes the metadata; this is the window.)

**A browser you sign in to, and a list beside it.** The left side is the site. Its members' area asks for a
username and password in the old-fashioned box (HTTP Basic) — the app puts that box up itself (Qt's browser
doesn't), and **Remember on this Mac** keeps the login in the Keychain so the box is answered for you next time.
The right side lists the updates the page shows:

- **Download This Update** — on an update's own page: that one.
- **Download Selected** — the ones picked in the list (double-click one to open it).
- **Download All** — every update the listing shows, its further pages ("See More", Next) followed. Updates
  already taken whole are skipped.

**What's taken** (Videos / Photos boxes): the update's **best video** — every version the page offers is ranked by
its words and address (4K over 1080p over 720p…, then the size it states, then MP4 first; trailers last) and only
the best is downloaded; a video in parts at that quality comes down in all its parts. And its **photos**: the best
**zip** (high-res over low-res), downloaded, **unpacked into the update's folder and the zip deleted** — or, with no
zip, every full-size photo its gallery pages link. The update's other pages (videos page, photos page) are found and
read too.

**Metadata** — like the iPhone's browser, and more: every file gets the update's **post date** (a photo's own EXIF
date is kept; one without gets the post date; created + modified dates follow), its **caption** (the description,
else the title — written where both apps read one, over anything the file carried) and title, and its **tags**
(the site's, plus "hotwiferio") as Photo Browser tags and as keywords inside the file.

**Where**: `<folder>/<Title>/`, the video named like the folder, the photos under their own names.
Nothing is overwritten. The record is the folder's `.hotwiferio.json`.

**How**: pages are read one at a time (no faster than one a second) in a second page of the same browser. Files come
down with the login you gave the box — **only ever sent to hotwiferio.com, over https** — resumable and checked for
length, three at a time, into a temporary folder on the Mac and then onto the drive; a file the site won't give that
way is downloaded by the browser itself instead.

**The members' pages have never been seen here.** If an update reads as empty or picks the wrong file, **Save Page
Report…** writes what the page held (its links and words — nothing of your account): that's what's needed to fit it.
"""
from __future__ import annotations

import base64
import json
import re
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from PySide6.QtCore import QFile, QObject, QSize, Qt, QTimer, QUrl, Signal  # noqa: E402
from PySide6.QtGui import QIcon, QPixmap  # noqa: E402
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QDialog, QDialogButtonBox,  # noqa: E402
                               QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QSplitter, QVBoxLayout, QWidget)
from PySide6.QtWebEngineCore import (QWebEngineDownloadRequest, QWebEnginePage, QWebEngineProfile,  # noqa: E402
                                     QWebEngineScript)
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402

import app_identity  # noqa: E402
import fanfix_downloader as fx  # noqa: E402 — its browser-download job (`_Job`, `_download_finished`) is reused
import hotwiferio as H  # noqa: E402
import net_fetch  # noqa: E402
import simpcity as sc  # noqa: E402
import social  # noqa: E402
import wearehairy as W  # noqa: E402 — `unpack` (a zip's photos and videos, safely), `looks_whole`, `kind_of_file`

LANES = 3                     # files downloaded at once
PAGE_GAP = 1.0                # seconds between pages read, from each read's start
SETTLE_MS = 700               # after a page says it's loaded, before it's read
READ_S = 45                   # a page that hasn't loaded and been read in this long is given up
WATCH_MS = 2500               # how often the page in the browser is read again
PICK_MS = 500                 # how often the page's own photo picks are read (`_poll_picks`)
LOAD_PATIENCE = 4.0           # a page still loading after this long is read anyway (`_still_loading`)
AUTO_LOGINS = 2               # the remembered login is given to one address this many times in AUTO_WINDOW s
AUTO_WINDOW = 15.0
KEY = Qt.ItemDataRole.UserRole
# Pages are read in a script world of their own (QWebEngineScript.ApplicationWorld): the same page, but none of the
# page's own scripts — a site's old libraries that change JSON, arrays or elements can't spoil what's read.
WORLD = 1
KEYCHAIN = app_identity.keychain_services("HotWifeRio")[0]
UNNOTED_COVERS_FROM = 1797886800.0   # Dec 21 2026 21:00 UTC: the version that set covers without noting them in the
                                     # record (a cover of a recorded folder set since then is taken to be its)


def _here_dated(folder: Path, name: str, before: set[str]) -> bool:
    """Whether the folder (or the record) already holds `name` as an earlier version named it — "<date> <name>"."""
    want = name.casefold()
    dated = re.compile(r"^\d{4}-\d{2}-\d{2} ")
    if any(dated.sub("", n).casefold() == want for n in before):
        return True
    try:
        return any(dated.match(n) and dated.sub("", n).casefold() == want for n in os.listdir(folder))
    except OSError:
        return False


def _same_bytes(a: str, b: str) -> bool:
    import hashlib

    def digest(p: str) -> str:
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    return digest(a) == digest(b)


def _measure(path: str) -> tuple[int, int, str]:
    """(width, height, format) of a downloaded picture — (0, 0, "") when it isn't one."""
    try:
        import batch_crop  # noqa: F401 — registers HEIC with Pillow, when it can
    except ImportError:
        pass
    try:
        from PIL import Image
        with Image.open(path) as im:
            return im.size[0], im.size[1], im.format or ""
    except Exception:  # noqa: BLE001
        return 0, 0, ""


def _cover_stamp(covers, folder: str) -> float:
    """When the folder's chosen cover was set (the cover store's own stamp), 0 when it has none."""
    import folder_covers
    folder = os.path.abspath(folder)
    with covers._lock:
        base = covers._base(folder)
        entry = covers._local().get(folder) if base is None else \
            covers._read(base, fresh=True).get(folder_covers._rel(base, folder))
    return float(entry[1]) if entry and entry[0] else 0.0

_PROFILE: QWebEngineProfile | None = None
_WAITING: list = []           # the browser download asked for and not yet begun — one at a time (GUI thread only)


def _on_download(req: QWebEngineDownloadRequest) -> None:
    """Chromium is about to download something. Ours are asked for one at a time, so the one that's waiting is
    this one. Anything else (a link the person clicked) is left to Chromium."""
    if not _WAITING:
        return
    job = _WAITING.pop(0)
    job.request, job.started, job.moved = req, True, time.monotonic()
    req.setDownloadDirectory(job.folder)
    req.setDownloadFileName(job.name)
    req.receivedBytesChanged.connect(lambda: setattr(job, "moved", time.monotonic()))
    req.isFinishedChanged.connect(lambda: fx._download_finished(job))
    req.accept()


def profile() -> QWebEngineProfile:
    """The site's own lasting browser profile (its cookies survive restarts; a Basic login lasts the session)."""
    global _PROFILE
    if _PROFILE is None:
        _PROFILE = QWebEngineProfile("hotwiferio", QApplication.instance())
        _PROFILE.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
        script = QWebEngineScript()                       # a page that switched its own scrolling off gets it back
        script.setName("photobrowser-scroll")
        script.setSourceCode(H.SCROLL_FIX_JS)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
        script.setWorldId(QWebEngineScript.ScriptWorldId.ApplicationWorld)
        script.setRunsOnSubFrames(True)
        _PROFILE.scripts().insert(script)
        _PROFILE.setHttpCacheMaximumSize(128 * 1024 * 1024)
        _PROFILE.downloadRequested.connect(_on_download)
    return _PROFILE


# ----------------------------------------------------------------------------- the login, kept in the Keychain

def _security(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(["security", *args], input=stdin, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None


def saved_login() -> tuple[str, str] | None:
    """The login kept by Remember on this Mac — None when there isn't one (or not on a Mac)."""
    if sys.platform != "darwin":
        return None
    r = _security("find-generic-password", "-s", KEYCHAIN, "-a", "login", "-w")
    if r is None or r.returncode != 0:
        return None
    try:
        d = json.loads(r.stdout.strip())
        return (str(d["u"]), str(d["p"])) if d.get("u") else None
    except (ValueError, KeyError, TypeError):
        return None


def save_login(user: str, password: str) -> bool:
    """Into the Keychain. The secret goes in as hex on `security`'s own input — never on a command line, where
    any program on the Mac could read it."""
    if sys.platform != "darwin":
        return False
    hexed = json.dumps({"u": user, "p": password}).encode("utf-8").hex()
    r = _security("-i", stdin=f'add-generic-password -U -s "{KEYCHAIN}" -a login -X {hexed}\n')
    return r is not None and r.returncode == 0 and saved_login() == (user, password)


def forget_login() -> None:
    if sys.platform == "darwin":
        _security("delete-generic-password", "-s", KEYCHAIN, "-a", "login")


class LoginBox(QDialog):
    """The username-and-password box a Basic sign-in asks for (Qt's browser has none of its own)."""

    def __init__(self, host: str, realm: str, user: str = "", failed: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Sign In")
        v = QVBoxLayout(self)
        said = f"“{host}” asks for a username and password" + (f" (“{realm}”)." if realm else ".")
        if failed:
            said = "That username and password weren't accepted. " + said
        lab = QLabel(said)
        lab.setWordWrap(True)
        v.addWidget(lab)
        form = QFormLayout()
        self.user = QLineEdit(user)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Username:", self.user)
        form.addRow("Password:", self.password)
        v.addLayout(form)
        self.remember = QCheckBox("Remember on this Mac (in the Keychain)")
        self.remember.setChecked(saved_login() is not None or not failed)
        v.addWidget(self.remember)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Sign In")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)
        (self.password if user else self.user).setFocus()


class _Page(QWebEnginePage):
    """A page of the site's profile whose sign-in boxes the window answers. A link that opens a new window opens
    here instead; the reader page passes over alerts and questions instead of putting them up unseen."""

    said = Signal(str)

    def __init__(self, prof, parent, owner, quiet: bool = False) -> None:
        super().__init__(prof, parent)
        self.quiet = quiet
        self.authenticationRequired.connect(owner._auth)

    def createWindow(self, _kind):  # noqa: N802
        return self

    def javaScriptAlert(self, origin, message) -> None:  # noqa: N802
        if self.quiet:
            self.said.emit(str(message)[:300])
        else:
            super().javaScriptAlert(origin, message)

    def javaScriptConfirm(self, origin, message) -> bool:  # noqa: N802
        if self.quiet:
            self.said.emit(str(message)[:300])
            return True
        return super().javaScriptConfirm(origin, message)


class _Bridge(QObject):
    call = Signal(object, object)             # (function, argument) — run on the window's thread


class _Ask:
    """A page to be read by the unseen reader (asked from a worker thread, answered on the window's)."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.data: dict | None = None
        self.done = threading.Event()


class HotWifeRioWindow(QMainWindow):
    finished = Signal(str, list)              # (the folder, the files written) after each update
    covered = Signal(str)                     # a folder given the site's picture as its cover
    SECURE = True                             # the site's own addresses are fetched over https (only a test says not)

    def __init__(self, folder: str, start: str = "", tags=None, parent=None, trash=None) -> None:
        super().__init__(parent)
        self.folder = folder
        self.tags = tags
        self.trash = trash                    # (paths, line) → the ones moved to the Trash, with Undo (the pane's)
        self.extras: list[tuple[str, str]] = []   # (key, file) — pictures an earlier version took that aren't the post's
        self.running = False                  # (MainWindow.busy_windows: Quit asks)
        self.stopping = False
        self.closed = False
        self.loading = False
        self.updates: list[H.Update] = []     # what the page in the browser lists
        self.blog: list[H.BlogPhoto] = []     # …or, on a blog page, its photos (each with its own entry's words)
        self._thumbs: dict[str, QIcon] = {}   # a blog photo's little picture, by its address, once fetched
        self._thumbs_asked: set[str] = set()
        self._thumb_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="hotwiferio-thumbs")
        self.here: H.Update | None = None     # the page in the browser, when it's an update's own
        self.listing_next = ""
        self.last_page: dict | None = None
        self.last_failed: dict | None = None
        self._shown: tuple = ()
        self.record = H.Record(folder)
        self.creds: tuple[str, str] | None = saved_login()
        self._auto: dict[str, tuple[float, int]] = {}   # address → (when the remembered login was last given, how often)
        self._box_open = False
        self._asking: _Ask | None = None
        self._read_lock = threading.Lock()
        self._start_gate = threading.Lock()
        self._exif_lock = threading.Lock()
        self._record_lock = threading.Lock()
        self._last_read = 0.0
        self._tmp = tempfile.mkdtemp(prefix="hotwiferio-")
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._drop_tmp)
        self.bridge = _Bridge()
        self.bridge.call.connect(lambda fn, arg: fn(arg))
        self.setWindowTitle("Download from HotWifeRio")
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
        self.fwd_btn = QPushButton("›")
        self.fwd_btn.setFixedWidth(34)
        self.fwd_btn.setToolTip("Forward")
        self.reload_btn = QPushButton("↻")
        self.reload_btn.setFixedWidth(34)
        self.reload_btn.setToolTip("Reload")
        self.address = QLineEdit()
        self.address.setPlaceholderText(H.START)
        self.address.setClearButtonEnabled(True)
        self.address.returnPressed.connect(self.open_address)
        self.home_btn = QPushButton("Members")
        self.home_btn.setToolTip("The members' area — signing in, if you aren't")
        self.home_btn.clicked.connect(lambda: self.view.load(QUrl(H.START)))
        self.login_btn = QPushButton("Login…")
        self.login_btn.setToolTip("The username and password kept on this Mac")
        self.login_btn.clicked.connect(self.edit_login)
        for w in (self.back_btn, self.fwd_btn, self.reload_btn):
            top.addWidget(w)
        top.addWidget(self.address, 1)
        top.addWidget(self.home_btn)
        top.addWidget(self.login_btn)
        v.addLayout(top)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.view = QWebEngineView()
        self.view.setPage(_Page(profile(), self.view, self))
        self.reader = _Page(profile(), self, self, quiet=True)      # updates' pages are read here, out of sight
        self.reader.said.connect(lambda text: self._log(f"  The site said: “{text}”"))
        self.reader.loadFinished.connect(self._reader_loaded)
        split.addWidget(self.view)
        side = QWidget()
        sv = QVBoxLayout(side)
        sv.setContentsMargins(8, 0, 0, 0)
        sv.setSpacing(6)
        self.headline = QLabel("Sign in to the members' area in the browser.")
        self.headline.setWordWrap(True)
        self.headline.setObjectName("SheetTitle")
        sv.addWidget(self.headline)
        self.where = QLabel(f"Into: {folder}")
        self.where.setObjectName("SheetSub")
        self.where.setWordWrap(True)
        sv.addWidget(self.where)
        self.page_btn = QPushButton("Download This Update")
        self.page_btn.setToolTip("The update the browser is showing — its best video and its photos")
        self.page_btn.clicked.connect(self.download_this)
        sv.addWidget(self.page_btn)
        frow = QHBoxLayout()
        self.videos_box = QCheckBox("Videos")
        self.photos_box = QCheckBox("Photos")
        for box, tip in ((self.videos_box, "The best video of each update (its parts, if it comes in parts)"),
                         (self.photos_box, "Each update's photos — its best zip, unpacked (the zip deleted), else "
                                           "its gallery's full-size photos")):
            box.setChecked(True)
            box.setToolTip(tip)
            box.toggled.connect(lambda _on: self._buttons())
            frow.addWidget(box)
        frow.addStretch(1)
        sv.addLayout(frow)
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setWordWrap(True)
        self.list.setToolTip("The updates this page lists — double-click one to open it")
        self.list.itemDoubleClicked.connect(lambda it: self.view.load(QUrl(it.data(KEY + 1))))
        self.list.itemSelectionChanged.connect(self._buttons)
        self.list.itemSelectionChanged.connect(self._list_picked)
        sv.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.sel_btn = QPushButton("Download Selected")
        self.sel_btn.clicked.connect(self.download_selected)
        self.all_btn = QPushButton("Download All")
        self.all_btn.setObjectName("Primary")
        self.all_btn.setToolTip("Every update this listing shows — its further pages too. Updates already taken "
                                "whole are skipped.")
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
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop)
        prow.addWidget(self.bar, 1)
        prow.addWidget(self.stop_btn)
        sv.addLayout(prow)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(1000)
        self.log.setFixedHeight(170)
        sv.addWidget(self.log)
        lrow = QHBoxLayout()
        self.report_btn = QPushButton("Save Page Report…")
        self.report_btn.setToolTip("What this page was seen to hold, as a file — for when an update reads as "
                                   "empty or the wrong file is picked")
        self.report_btn.clicked.connect(self.save_report)
        self.folder_btn = QPushButton("Show Folder")
        self.folder_btn.clicked.connect(self._show_folder)
        self.undate_btn = QPushButton("Remove Dates from Names…")
        self.undate_btn.setToolTip("Folders an earlier version named “<date> <Title>” (and their videos) renamed to the "
                                   "title alone — tags, labels and covers kept; you see every change first")
        self.undate_btn.clicked.connect(self.undate_names)
        lrow.addWidget(self.report_btn)
        lrow.addStretch(1)
        self.extras_btn = QPushButton("Remove Extra Photos…")
        self.extras_btn.setToolTip("Pictures an earlier version downloaded from these posts that aren't the posts' "
                                   "own photos (a picture linking to another page) — listed before they go to the Trash")
        self.extras_btn.clicked.connect(self.remove_extras)
        self.extras_btn.setVisible(False)
        lrow.addWidget(self.extras_btn)
        lrow.addWidget(self.undate_btn)
        lrow.addWidget(self.folder_btn)
        sv.addLayout(lrow)
        split.addWidget(side)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)
        split.setSizes([900, 420])
        v.addWidget(split, 1)

        self.back_btn.clicked.connect(self.view.back)
        self.fwd_btn.clicked.connect(self.view.forward)
        self.reload_btn.clicked.connect(self.view.reload)
        self.view.urlChanged.connect(lambda url: self.address.setText(url.toString()))
        self.view.loadStarted.connect(self._leaving)
        self.view.loadFinished.connect(self._arrived)
        self.watch = QTimer(self)
        self.watch.setInterval(WATCH_MS)
        self.watch.timeout.connect(lambda: None if (self._still_loading() or self.running) else self.read_page())
        self.watch.start()
        # the blog's photos picked in the page itself (H.PICK_JS) — read twice a second while a blog page is shown
        self.picker = QTimer(self)
        self.picker.setInterval(PICK_MS)
        self.picker.timeout.connect(self._poll_picks)
        self.picker.start()
        self._pick_seen = (None, 0, 0)                # (page, rev, go) last taken from the page
        self._buttons()
        self.view.load(QUrl(start if H.is_site(start) else H.START))

    # ------------------------------------------------------------------ saying things
    def _log(self, line: str) -> None:
        self.log.appendPlainText(line)

    def _say(self, line: str) -> None:
        self.progress.setText(line)

    def _show_folder(self) -> None:
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.folder))

    # ------------------------------------------------------------------ signing in
    def _auth(self, url: QUrl, auth) -> None:
        """A Basic sign-in asked for (either page). The remembered login is given straight away, for every address
        that asks — a page's pictures and scripts may each ask once. Only **the same address asking again** right
        after being given it means the login wasn't accepted: then the box is shown. (Counting all the asks put the
        box up over a busy page — and the page waited behind it, so the blog was never read.)"""
        host = url.host()
        now = time.monotonic()
        where = url.toString().split("#", 1)[0]
        self._auto = {k: v for k, v in self._auto.items() if now - v[0] < AUTO_WINDOW}
        _when, times = self._auto.get(where, (0.0, 0))
        failed = times >= AUTO_LOGINS
        if self.creds and H.is_site(where) and (not failed or self._box_open):
            self._auto[where] = (now, times + 1)
            auth.setUser(self.creds[0])
            auth.setPassword(self.creds[1])
            return
        if self._box_open:
            return                                        # (one box at a time; this ask waits for the next load)
        box = LoginBox(host, auth.realm(), self.creds[0] if self.creds else "", failed=failed, parent=self)
        self._box_open = True
        try:
            answered = box.exec() == QDialog.DialogCode.Accepted
        finally:
            self._box_open = False
        # the browser gets its keyboard and scrolling back once the box has gone (a box shown from inside the
        # browser's own sign-in request can otherwise leave it without them)
        QTimer.singleShot(0, lambda: (self.activateWindow(), self.view.setFocus()))
        if not answered or not box.user.text().strip():
            return                                        # (left unanswered: the request is cancelled)
        user, password = box.user.text().strip(), box.password.text()
        auth.setUser(user)
        auth.setPassword(password)
        self._auto = {}
        if H.is_site(url.toString()):
            self.creds = (user, password)
            if box.remember.isChecked():
                if not save_login(user, password):
                    self._log("The login couldn't be kept in the Keychain — you'll be asked again next time.")
            else:
                forget_login()

    def edit_login(self) -> None:
        box = LoginBox(H.SITE, "", self.creds[0] if self.creds else "", parent=self)
        box.setWindowTitle("HotWifeRio Login")
        forget = box.findChild(QDialogButtonBox).addButton("Forget", QDialogButtonBox.ButtonRole.DestructiveRole)
        forget.clicked.connect(lambda: (forget_login(), setattr(self, "creds", None), box.reject(),
                                        self._say("The login was forgotten on this Mac.")))
        if box.exec() == QDialog.DialogCode.Accepted and box.user.text().strip():
            self.creds = (box.user.text().strip(), box.password.text())
            self._auto = {}
            if box.remember.isChecked():
                save_login(*self.creds)
            self._say("Login set — open the members' area.")

    # ------------------------------------------------------------------ the page in the browser
    def open_address(self) -> None:
        text = self.address.text().strip()
        if not text:
            return
        if "://" not in text:
            text = "https://" + (text if "." in text.split("/", 1)[0] else H.SITE + "/" + text.lstrip("/"))
        self.view.load(QUrl(text))

    def read_page(self) -> None:
        if not self.closed:
            self.view.page().runJavaScript(H.HARVEST_JS, WORLD, self._page_read)

    def _leaving(self) -> None:
        self.loading = True
        self._load_started = time.monotonic()
        if self.running:
            return
        self.updates, self.here, self.listing_next, self.blog = [], None, "", []
        self._fill(force=True)
        self.headline.setText("Reading the page…")

    def _arrived(self, _ok: bool) -> None:
        self.loading = False
        QTimer.singleShot(SETTLE_MS, self.read_page)

    def _still_loading(self) -> bool:
        """Loading, and not for long: a page whose advert, tracker or video never finishes is read after
        LOAD_PATIENCE seconds all the same — it never says it has finished, and waiting for that left the list empty."""
        return self.loading and time.monotonic() - getattr(self, "_load_started", 0.0) < LOAD_PATIENCE

    def _page_read(self, raw) -> None:
        if self.closed or self._still_loading():
            return
        try:
            page = json.loads(raw) if raw else None
        except ValueError:
            page = None
        if not isinstance(page, dict):
            page = None
        if page is not None and H.bare(page.get("url") or "") != H.bare(self.view.url().toString()):
            return                                         # (an answer about a page already left)
        self.last_page = page
        self._unread = page is None and H.is_site(self.view.url().toString())
        if page is not None and page.get("errors") and page.get("url") != getattr(self, "_errors_said", ""):
            self._errors_said = page.get("url")
            self._log("Part of this page couldn't be read (" + "; ".join(map(str, page["errors"]))[:300] +
                      ") — Save Page Report… shows what was seen")
        if self.running:
            return
        if not page or not H.is_site(page.get("url") or ""):
            self.updates, self.here, self.listing_next, self.blog = [], None, "", []
            self._fill()
            return
        try:
            self._understand(page)
        except Exception as e:  # noqa: BLE001 — a page read wrongly is said, never left half-shown
            self.updates, self.here, self.listing_next, self.blog = [], None, "", []
            self._fill()
            self._log(f"This page couldn't be made sense of ({type(e).__name__}: {e}) — Save Page Report… shows "
                      "what it held")

    def _understand(self, page: dict) -> None:
        self.blog = H.read_blog(page)
        blog = self.record.data.get("blog") or {}
        extras = []
        for key in sorted(H.not_blog(page)) if self.blog else []:
            name = str((blog.get(key) or {}).get("file") or "")
            if name and (Path(self.folder) / H.BLOG_FOLDER / name).is_file():
                extras.append((key, name))
        self.extras = extras
        if self.blog:                                      # a blog page: its photos are the list
            self.updates, self.here, self.listing_next = [], None, ""
            self._fill()
            return
        listed, nxt = H.read_listing(page)
        self.record.note_thumbs(listed)                    # (the listing's pictures, for the covers later)
        self.here = H.own_update(page)
        if self.here is not None:
            listed = [self.here] + [u for u in listed if u.key != self.here.key]
        self.updates, self.listing_next = listed, nxt
        self._fill()

    def _fill(self, force: bool = False) -> None:
        if self.blog:
            self._fill_blog(force)
            return
        if self.list.iconSize().width() > 40:
            self.list.setIconSize(QSize(16, 16))
        rows = []
        for u in self.updates:
            done = self.record.done(u)
            rows.append((u.key, u.url, u.line() + ("\n✓ here" if done else "") + (
                "\n(this page)" if self.here is not None and u.key == self.here.key else ""), done))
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
                it.setSelected(key in picked)
            self.list.blockSignals(False)
        url = self.view.url().toString()
        have = sum(1 for r in rows if r[3])
        if self.here is not None:
            self.headline.setText(self.here.line())
        elif rows:
            self.headline.setText(f"{len(rows):,} update{'s' if len(rows) != 1 else ''} on this page" +
                                  (f", {have:,} already here" if have else ""))
        elif self._still_loading():
            self.headline.setText("Reading the page…")
        elif H.is_site(url) and not H.members(url):
            self.headline.setText("This is the public tour. Press Members to sign in to the members' area.")
        elif H.members(url) and getattr(self, "_unread", False):
            self.headline.setText("This page couldn't be read — reload it, or Save Page Report… to show what's on it.")
        elif H.members(url) and self.last_page is not None:
            self.headline.setText("No updates or blog photos on this page. Open the updates or the blog.")
        else:
            self.headline.setText("Sign in to the members' area in the browser.")
        self._buttons()

    # ------------------------------------------------------------------ the blog
    def _fill_blog(self, force: bool = False) -> None:
        """A blog page: every photo on it, with its little picture, its entry's date and the start of its words —
        pick any (⌘-click, ⇧-click, ⌘A), from any of the page's entries."""
        rows = []
        for p in self.blog:
            have = self.record.blog_file(p.key)
            done = bool(have) and (Path(self.folder) / H.BLOG_FOLDER / have).exists()
            words = p.caption[:90] + ("…" if len(p.caption) > 90 else "")
            rows.append((p.key, p.url or p.thumb, f"{self._day(p.date) or 'No date'} · {have or p.name}"
                         + ("  ✓ here" if done else "") + (f"\n{words}" if words else ""), done, p.thumb))
        shown = tuple(rows)
        if force or shown != self._shown:
            self._shown = shown
            picked = {it.data(KEY) for it in self.list.selectedItems()}
            self.list.blockSignals(True)
            self.list.clear()
            self.list.setIconSize(QSize(64, 64))
            for key, url, text, _done, thumb in rows:
                it = QListWidgetItem(text)
                it.setData(KEY, key)
                it.setData(KEY + 1, url)
                it.setData(KEY + 2, thumb)
                it.setToolTip(next((p.caption for p in self.blog if p.key == key), "")[:600] or url)
                if thumb in self._thumbs:
                    it.setIcon(self._thumbs[thumb])
                self.list.addItem(it)
                it.setSelected(key in picked)
            self.list.blockSignals(False)
            for _k, _u, _t, _d, thumb in rows:
                self._ask_thumb(thumb)
        have = sum(1 for r in rows if r[3])
        entries = len({p.entry for p in self.blog})
        self.headline.setText(f"Blog — {len(rows):,} photo{'s' if len(rows) != 1 else ''} in {entries:,} "
                              f"entr{'ies' if entries != 1 else 'y'}" + (f", {have:,} already here" if have else ""))
        self._buttons()

    # ------------------------------------------------------------------ picking in the page (Dec 22)
    def _page_keys(self) -> dict[str, str]:
        """The page's name for each photo (the address it reads it by) → the list's key."""
        return {(p.url or p.thumb): p.key for p in self.blog}

    def _poll_picks(self) -> None:
        if self.closed or not self.blog or self._still_loading():
            return
        names = self._page_keys()
        here = [name for name, key in names.items()
                if (have := self.record.blog_file(key)) and (Path(self.folder) / H.BLOG_FOLDER / have).exists()]
        arg = {"here": here, "want": list(names)}
        self.view.page().runJavaScript(H.PICK_JS.replace("%s", json.dumps(arg)), WORLD, self._picks_in)

    def _picks_in(self, raw) -> None:
        try:
            got = json.loads(raw) if raw else None
        except ValueError:
            got = None
        if self.closed or not isinstance(got, dict) or not self.blog:
            return
        page, rev, go = got.get("url") or "", int(got.get("rev") or 0), int(got.get("go") or 0)
        seen_page, seen_rev, seen_go = self._pick_seen
        self._pick_seen = (page, rev, go)
        if page != seen_page:
            self._push_picks()                            # (a page come to: it shows what the list has picked)
            return
        if rev != seen_rev:                               # picked or unpicked in the page → the list follows
            names = self._page_keys()
            keys = {names[n] for n in got.get("picked") or [] if n in names}
            self.list.blockSignals(True)
            for i in range(self.list.count()):
                it = self.list.item(i)
                it.setSelected(it.data(KEY) in keys)
            self.list.blockSignals(False)
            self._buttons()
            first = next((self.list.item(i) for i in range(self.list.count()) if self.list.item(i).isSelected()), None)
            if first is not None:
                self.list.scrollToItem(first)
        if go != seen_go and not self.running:
            self.download_selected()                      # the page's own Download

    def _list_picked(self) -> None:
        if self.blog:
            self._push_picks()

    def _push_picks(self) -> None:
        keys = {it.data(KEY) for it in self.list.selectedItems()}
        names = [n for n, k in self._page_keys().items() if k in keys]
        self.view.page().runJavaScript("window.__pbBlog && window.__pbBlog.set(%s)" % json.dumps(names), WORLD)

    def _ask_thumb(self, url: str) -> None:
        if not url or url in self._thumbs or url in self._thumbs_asked or not self.creds:
            return
        self._thumbs_asked.add(url)
        referer = self.view.url().toString()

        def fetch(u=url) -> None:
            data, _ctype, _why = net_fetch.fetch_bytes(u, self._headers(u, referer), max_bytes=2 << 20)
            if data:
                self.bridge.call.emit(self._thumb_in, (u, data))
        self._thumb_pool.submit(fetch)

    def _thumb_in(self, got) -> None:
        url, data = got
        pix = QPixmap()
        if self.closed or not pix.loadFromData(data):
            return
        icon = QIcon(pix.scaled(128, 128, Qt.AspectRatioMode.KeepAspectRatio,
                                Qt.TransformationMode.SmoothTransformation))
        self._thumbs[url] = icon
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(KEY + 2) == url:
                it.setIcon(icon)

    # ------------------------------------------------------------------ dates out of earlier names (Dec 22)
    def _undate_plan(self) -> tuple[list, list[tuple[str, str]], list[str]]:
        """(the renames, (record key, new folder) for the record, what can't be renamed and why) — every update
        folder of the record named "<date> <Title>" by an earlier version, and the files in it named the same way."""
        dated = re.compile(r"^\d{4}-\d{2}-\d{2} (.+)$")
        import rename_tools
        plan, moves, skipped = [], [], []
        taken: set[str] = set()
        for key, e in (self.record.data.get("updates") or {}).items():
            old = e.get("folder") or ""
            m = dated.match(os.path.basename(old.rstrip(os.sep))) if old else None
            if not m or not os.path.isdir(old):
                continue
            new = os.path.join(os.path.dirname(old.rstrip(os.sep)), m.group(1))
            if os.path.lexists(new) or new.casefold() in taken:
                skipped.append(f"{os.path.basename(old)} — “{m.group(1)}” is already taken")
                continue
            taken.add(new.casefold())
            try:
                names = sorted(os.listdir(old))
            except OSError:
                names = []
            for name in names:                             # its files named "<date> <Title>…" first (inside the
                fm = dated.match(name)                     # folder as it is now), then the folder itself
                if fm and fm.group(1).casefold().startswith(m.group(1).casefold()) and fm.group(1) not in names:
                    plan.append(rename_tools.Rename(os.path.join(old, name), os.path.join(old, fm.group(1)), False))
            plan.append(rename_tools.Rename(old, new, True))
            moves.append((key, new))
        return plan, moves, skipped

    def undate_names(self) -> None:
        if self.running:
            return
        self.record = H.Record(self.folder)
        plan, moves, skipped = self._undate_plan()
        if not plan:
            self._say("No folder names with a date in front." + (" (" + "; ".join(skipped[:3]) + ")" if skipped else ""))
            self._buttons()
            return
        folders = [r for r in plan if r.is_dir]
        lines = [f"{os.path.basename(r.old)}  →  {os.path.basename(r.new)}" for r in folders[:12]]
        more = len(folders) - len(lines)
        box = QMessageBox(self)
        box.setWindowTitle("Remove Dates from Names")
        box.setText(f"Rename {len(folders):,} folder{'s' if len(folders) != 1 else ''} (and {len(plan) - len(folders):,} "
                    "video" + ("s" if len(plan) - len(folders) != 1 else "") + " inside named the same way) to the title "
                    "alone?")
        box.setInformativeText("\n".join(lines) + (f"\n… and {more:,} more" if more > 0 else "") +
                               ("\n\nLeft as they are: " + "; ".join(skipped[:5]) if skipped else "") +
                               "\n\nTags, Favorites, covers and birthdays go with them, and the iPhone hears of it.")
        box.setStandardButtons(QMessageBox.StandardButton.Cancel)
        go = box.addButton("Rename", QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        if box.clickedButton() is not go:
            return
        import rename_tools
        self.running = True
        self._buttons()
        self._say(f"Renaming {len(folders):,} folder{'s' if len(folders) != 1 else ''}…")

        def work() -> None:
            emit = self.bridge.call.emit
            try:
                result = rename_tools.apply(plan, tags=self.tags)
                done = {r.old for r in result.done}
                with self._record_lock:
                    updates = self.record.data.get("updates") or {}
                    for key, new in moves:
                        e = updates.get(key) or {}
                        old = e.get("folder") or ""
                        if old in done:
                            e["folder"] = new
                            e["files"] = [re.sub(r"^\d{4}-\d{2}-\d{2} ", "", n) for n in e.get("files") or []]
                    try:
                        self.record.save()
                    except OSError as err:
                        emit(self._log, f"  The record couldn't be saved: {err}")
                renamed = sum(1 for r in result.done if r.is_dir)
                emit(self._log, f"✓ {renamed:,} folder{'s' if renamed != 1 else ''} renamed without the date" +
                     (f"; {len(result.failed):,} couldn't be: " + "; ".join(f"{os.path.basename(r.old)} ({why})"
                                                                         for r, why in result.failed[:5])
                      if result.failed else ""))
                emit(lambda _x: (self.finished.emit(self.folder, [r.new for r in result.done if not r.is_dir]),
                                 self.covered.emit(self.folder)), None)
            except Exception as err:  # noqa: BLE001 — said; the window is never left "running"
                emit(self._log, f"The renaming stopped: {err}")
            finally:
                emit(self._undated, None)

        threading.Thread(target=work, daemon=True, name="hotwiferio-undate").start()

    def _undated(self, _x) -> None:
        self.running = False
        self._say("Done — folders named by their titles.")
        self._fill(force=True)

    def remove_extras(self) -> None:
        """The pictures an earlier version downloaded from this page's posts that aren't the posts' own photos — each
        named, with why — to the Trash once the person agrees (with Undo), and out of the record."""
        if self.running or not self.extras:
            return
        files = [str(Path(self.folder) / H.BLOG_FOLDER / name) for _k, name in self.extras]
        box = QMessageBox(self)
        box.setWindowTitle("Remove Extra Photos")
        box.setText(f"Move {len(files):,} picture{'s' if len(files) != 1 else ''} in “Blog” to the Trash?")
        box.setInformativeText(
            "An earlier version took these from this page's posts, but they aren't the posts' own photos: each is a "
            "picture that links to another page (an advert or another site's banner), not to a photo. The posts' own "
            "photos link straight to the full picture.\n\n" + "\n".join(os.path.basename(f) for f in files[:15]) +
            (f"\n… and {len(files) - 15:,} more" if len(files) > 15 else "") +
            "\n\nThey can be put back with Undo in the main window, or from the Trash.")
        box.setStandardButtons(QMessageBox.StandardButton.Cancel)
        go = box.addButton("Move to Trash", QMessageBox.ButtonRole.DestructiveRole)
        box.exec()
        if box.clickedButton() is not go:
            return
        line = f"{len(files):,} extra blog picture{'s' if len(files) != 1 else ''} moved to the Trash"
        if self.trash is not None:
            went = set(self.trash(files, line))
        else:
            went = {f for f in files if QFile.moveToTrash(f)}
        with self._record_lock:
            blog = self.record.data.get("blog") or {}
            for (key, _name), f in zip(self.extras, files):
                if f in went:
                    blog.pop(key, None)
            try:
                self.record.save()
            except OSError as err:
                self._log(f"  The record couldn't be saved: {err}")
        self._log(f"✓ {len(went):,} of {len(files):,} extra picture{'s' if len(files) != 1 else ''} moved to the Trash")
        self.extras = [(k, n) for (k, n), f in zip(self.extras, files) if f not in went]
        self._buttons()

    def _buttons(self) -> None:
        idle = not self.running
        if hasattr(self, "extras_btn"):
            n = len(self.extras)
            self.extras_btn.setVisible(bool(n))
            self.extras_btn.setText(f"Remove {n:,} Extra Photo{'s' if n != 1 else ''}…")
            self.extras_btn.setEnabled(idle)
        if hasattr(self, "undate_btn"):
            self.undate_btn.setVisible(any(
                re.match(r"^\d{4}-\d{2}-\d{2} ", os.path.basename((e.get("folder") or "").rstrip(os.sep)))
                for e in (self.record.data.get("updates") or {}).values()))
            self.undate_btn.setEnabled(idle)
        picked = len(self.list.selectedItems())
        if self.blog:
            self.sel_btn.setText(f"Download {picked:,} Selected Photo{'s' if picked != 1 else ''}" if picked
                                 else "Download Selected Photos")
            self.sel_btn.setEnabled(idle and picked > 0)
            self.all_btn.setText(f"Download All {len(self.blog):,}")
            self.all_btn.setEnabled(idle)
            for w in (self.page_btn, self.videos_box, self.photos_box):   # (an update's things: not a blog's)
                w.setVisible(False)
            self.stop_btn.setVisible(self.running)
            self.bar.setVisible(self.running)
            self.login_btn.setEnabled(idle)
            return
        for w in (self.page_btn, self.videos_box, self.photos_box):
            w.setVisible(True)
        self.all_btn.setText("Download All")
        some = self.videos_box.isChecked() or self.photos_box.isChecked()
        self.sel_btn.setText(f"Download {picked:,} Selected" if picked else "Download Selected")
        self.sel_btn.setEnabled(idle and some and picked > 0)
        self.all_btn.setEnabled(idle and some and bool(self.updates))
        self.page_btn.setEnabled(idle and some and self.here is not None)
        self.stop_btn.setVisible(self.running)
        self.bar.setVisible(self.running)
        for w in (self.videos_box, self.photos_box, self.login_btn):
            w.setEnabled(idle)

    def save_report(self) -> None:
        page = self.last_page
        if not page:
            self._say("There's no page to report yet.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save Page Report", str(Path.home() / "Desktop" /
                                                                             "hotwiferio-page-report.json"),
                                              "JSON (*.json)")
        if not path:
            return
        doc = {"app": app_identity.APP_NAME, "page": H.report(page), "failed_update_page": H.report(self.last_failed)}
        try:
            Path(path).write_text(json.dumps(doc, indent=1, default=str), encoding="utf-8")
            self._say(f"Saved {os.path.basename(path)} — this page's links and words (nothing of your account).")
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
        if not ok:
            self._give_up_read(ask)
            return
        QTimer.singleShot(SETTLE_MS, lambda: self._reader_harvest(ask))

    def _reader_harvest(self, ask: _Ask) -> None:
        if self._asking is ask and not self.closed:
            self.reader.runJavaScript(H.HARVEST_JS, WORLD, lambda raw: self._reader_got(ask, raw))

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
        """A page's facts (worker threads): one at a time, no faster than one every PAGE_GAP seconds."""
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

    # ------------------------------------------------------------------ fetching a file
    def _headers(self, url: str, referer: str) -> dict[str, str]:
        """What goes with a request: who's asking, the page it came from, and — **only to the site itself, only
        over https** — the login."""
        h = dict(H.HEAD)
        if referer and H.is_site(referer):
            h["Referer"] = referer
        if self.creds and H.is_site(url) and url.lower().startswith("https://"):
            token = base64.b64encode(f"{self.creds[0]}:{self.creds[1]}".encode("utf-8")).decode("ascii")
            h["Authorization"] = "Basic " + token
        return h

    def _get(self, url: str, folder: str, name: str, referer: str, note=None) -> tuple[str | None, str]:
        """`url` into `folder` under `name` → (path, "") or (None, why). Directly (resumable, checked), and by the
        browser's own download when the site won't give it that way."""
        if self.closed or self.stopping:
            return None, "stopped"
        if self.SECURE and url.lower().startswith("http://") and H.is_site(url):
            url = "https://" + url[7:]                       # (the login never goes in the clear)
        path = os.path.join(folder, name)
        last = [0.0]

        def progress(have: int, total: int | None) -> None:
            if note is not None and time.monotonic() - last[0] > 0.5:
                last[0] = time.monotonic()
                note(have, total)

        got, why = net_fetch.fetch_to_file(url, self._headers(url, referer), path, limit=900, attempts=3,
                                           stop=lambda: self.closed or self.stopping, progress=progress)
        if got:
            return got, ""
        if why == "stopped" or self.closed or self.stopping:
            return None, "stopped"
        if why.startswith(("HTTP 401", "HTTP 403")) or "page" in why:
            got2, why2 = self._fetch_browser(url, folder, name)
            if got2:
                return got2, ""
            return None, f"{why}; by the browser: {why2}"
        return None, why

    def _begin_download(self, job) -> None:
        if self.closed:
            job.why = "the window was closed"
            job.done.set()
            return
        _WAITING.append(job)
        self.reader.download(QUrl(job.url), job.name)

    def _cancel_download(self, job) -> None:
        if job in _WAITING:
            _WAITING.remove(job)
        if job.request is not None and not job.request.isFinished():
            job.request.cancel()
        job.why = job.why or "stopped"
        job.done.set()

    def _fetch_browser(self, url: str, folder: str, name: str) -> tuple[str | None, str]:
        """By the browser's own download (its sign-in, its cookies) → (path, "") or (None, why)."""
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
    def download_this(self) -> None:
        if self.here is not None:
            self._start([self.here], follow="", again=True)

    def download_selected(self) -> None:
        keys = {it.data(KEY) for it in self.list.selectedItems()}
        if self.blog:
            self._start_blog([p for p in self.blog if p.key in keys])
            return
        self._start([u for u in self.updates if u.key in keys], follow="", again=True)

    def download_all(self) -> None:
        if self.blog:
            self._start_blog(list(self.blog))
            return
        listed = [u for u in self.updates if self.here is None or u.key != self.here.key]
        self._start(listed, follow=self.listing_next)

    def _start(self, updates: list[H.Update], follow: str, again: bool = False) -> None:
        if self.running or not (updates or follow):
            return
        if not self.creds:
            self._say("Sign in first — the members' area asks for your username and password (or use Login…).")
            return
        tool_path = sc.find_exiftool()
        if not tool_path:
            self._log("ExifTool isn't installed (brew install exiftool): files get their post date as their file "
                      "dates, and tags in Photo Browser, but nothing is written inside them.")
        self.running, self.stopping = True, False
        seen = dict(self.record.data.get("thumbs") or {})
        self.record = H.Record(self.folder)
        self.record.data.setdefault("thumbs", {}).update(seen)   # (pictures met in listings since it was read)
        for where in dict.fromkeys(self.record.shared):
            self._log(f"The earlier version put several updates into one folder: {os.path.basename(where)}. Each is now "
                      "downloaded into its own folder (nothing there is deleted) — afterwards, that folder's videos "
                      "named for other updates can go to the Trash.")
        self._buttons()
        want = (self.videos_box.isChecked(), self.photos_box.isChecked())
        threading.Thread(target=self._run, args=(list(updates), follow, tool_path, again, want), daemon=True,
                         name="hotwiferio").start()

    def stop(self) -> None:
        self.stopping = True
        self._say("Stopping…")

    def _start_blog(self, photos: list[H.BlogPhoto]) -> None:
        if self.running or not photos:
            return
        if not self.creds:
            self._say("Sign in first — the members' area asks for your username and password (or use Login…).")
            return
        tool_path = sc.find_exiftool()
        if not tool_path:
            self._log("ExifTool isn't installed (brew install exiftool): the photos get the blog's date as their file "
                      "dates and their tags in Photo Browser, but no caption or date inside them.")
        self.running, self.stopping = True, False
        seen = dict(self.record.data.get("thumbs") or {})
        self.record = H.Record(self.folder)
        self.record.data.setdefault("thumbs", {}).update(seen)
        self._buttons()
        referer = self.view.url().toString()
        threading.Thread(target=self._run_blog, args=(photos, referer, tool_path), daemon=True,
                         name="hotwiferio-blog").start()

    def _run_blog(self, photos: list[H.BlogPhoto], referer: str, tool_path) -> None:
        """The chosen blog photos, three at a time: each at its largest, given its own entry's date (as its capture
        date) and words (as its caption), into `<folder>/Blog/` under its own name, tagged "hotwiferio" + "blog"."""
        emit = self.bridge.call.emit
        tool = sc.ExifSession(tool_path) if tool_path else None
        totals = {"updates": 0, "files": 0, "skipped": 0, "failed": 0, "bytes": 0, "blog": True}
        folder = Path(self.folder) / H.BLOG_FOLDER
        work = tempfile.mkdtemp(prefix="blog-", dir=self._tmp)
        lock = threading.Lock()
        placed: list[str] = []
        emit(lambda n: (self.bar.setRange(0, max(1, n)), self.bar.setValue(0)), len(photos))
        done = {"n": 0}

        def one(p: H.BlogPhoto) -> None:
            if self.stopping or self.closed:
                return
            kept = self.record.blog_file(p.key)
            if kept and (folder / kept).exists():
                with lock:
                    totals["skipped"] += 1
                return
            best, best_px, best_src, whys = None, 0, "", []
            for i, src in enumerate(p.sources()):
                if self.stopping or self.closed:
                    return
                if best is not None and src == p.thumb:
                    break                                   # (the shown picture is only a last resort)
                got, why = self._get(src, work, f"{abs(hash(p.key))}-{i}{os.path.splitext(p.name)[1] or '.jpg'}",
                                     referer)
                if not got:
                    whys.append(why)
                    continue
                w, h, _ext = _measure(got)
                if not w:
                    whys.append("what came down wasn't a picture")
                    continue
                if w * h > best_px:
                    best, best_px, best_src = got, w * h, src
            if best is None:
                with lock:
                    totals["failed"] += 1
                emit(self._log, f"✗ {p.name}: couldn't be downloaded ({'; '.join(whys[:2]) or 'no address'})")
                return
            if best_src == p.thumb and p.thumb not in (p.url, H.unthumbed(p.thumb)):
                emit(self._log, f"  {p.name}: only the small picture could be had")
            # named after the file it came from (a broken link's name isn't the photo's)
            name = H.file_name(H.unthumbed(best_src) or best_src, p.name) if best_src != p.url else p.name
            if (folder / name).exists():                    # another photo's name (not this one's, checked above)
                stem, ext = os.path.splitext(name)
                n = 2
                while (folder / f"{stem} {n}{ext}").exists():
                    n += 1
                name = f"{stem} {n}{ext}"
            u = H.Update(url=referer, title="", date=p.date, caption=p.caption)
            with self._exif_lock:
                H.write_date(best, p.date, tool)
                try:
                    H.describe(best, u, tool)
                except Exception:  # noqa: BLE001 — a caption that couldn't be written doesn't lose the photo
                    pass
            size = os.path.getsize(best)
            dest = social.place(best, folder, name)
            if dest:
                with lock:
                    placed.append(dest)
                    totals["files"] += 1
                    totals["bytes"] += size
                    with self._record_lock:
                        self.record.note_blog(p, name, best_src)

        try:
            with ThreadPoolExecutor(max_workers=LANES) as pool:
                futures = [pool.submit(one, p) for p in photos]
                for f in futures:
                    try:
                        f.result()
                    except Exception as e:  # noqa: BLE001 — one photo's trouble doesn't lose the others
                        totals["failed"] += 1
                        emit(self._log, f"✗ {type(e).__name__}: {e}")
                    done["n"] += 1
                    emit(self.bar.setValue, done["n"])
                    emit(self._say, f"Blog photos — {done['n']:,} of {len(photos):,}")
            with self._record_lock:
                try:
                    self.record.save()
                except OSError as e:
                    emit(self._log, f"  The record couldn't be saved: {e}")
        finally:
            shutil.rmtree(work, ignore_errors=True)
            if tool is not None:
                tool.close()
            if placed:
                emit(self._placed, (str(folder), placed, ["hotwiferio", H.BLOG_TAG]))
                emit(self._log, f"✓ {len(placed):,} blog photo{'s' if len(placed) != 1 else ''} into "
                                f"“{H.BLOG_FOLDER}”, each with its entry's date and words")
            emit(self._finished, totals)

    # ------------------------------------------------------------------ the run (a worker thread)
    def _run(self, updates: list[H.Update], follow: str, tool_path, again: bool, want: tuple[bool, bool]) -> None:
        emit = self.bridge.call.emit
        tool = sc.ExifSession(tool_path) if tool_path else None
        totals = {"updates": 0, "files": 0, "skipped": 0, "failed": 0, "bytes": 0}
        try:
            seen = {u.key for u in updates}
            pages = 0
            nxt = follow
            while nxt and not (self.stopping or self.closed) and pages < H.MOST_PAGES:
                pages += 1
                page = self._read(nxt)
                if not page:
                    emit(self._log, f"A listing page couldn't be read: {nxt}")
                    break
                more, nxt2 = H.read_listing(page)
                self.record.note_thumbs(more)
                fresh = [u for u in more if u.key not in seen]
                seen.update(u.key for u in fresh)
                updates.extend(fresh)
                emit(self._say, f"Listing updates — {len(updates):,} so far (page {pages + 1:,})…")
                if not fresh:
                    break                                   # a page with nothing new: the end
                nxt = nxt2
            emit(lambda n: (self.bar.setRange(0, max(1, n)), self.bar.setValue(0)), len(updates))
            for i, u in enumerate(updates):
                if self.stopping or self.closed:
                    break
                if self.record.done(u) and not again:
                    totals["skipped"] += 1
                    where = self.record.folder_of(u)          # (taken before this cover was: given it now)
                    if where and u.thumb:
                        self._cover(Path(where), u)
                else:
                    emit(self._say, f"{i + 1:,} of {len(updates):,} — {u.title or u.key}")
                    self._take(u, tool, totals, again, want)
                emit(self.bar.setValue, i + 1)
        except Exception as e:  # noqa: BLE001 — whatever went wrong is said; the window is never left "running"
            emit(self._log, f"The run stopped: {e or type(e).__name__}")
        finally:
            if tool is not None:
                tool.close()
            try:
                self._say_leftovers()
            except OSError:
                pass
            emit(self._finished, totals)

    def _say_leftovers(self) -> None:
        """For a folder the earlier version shared between updates: the files in it that are now also in their own
        update's folder (same name and size) — named in the log, so they can go to the Trash. Nothing is removed."""
        emit = self.bridge.call.emit
        for where in dict.fromkeys(self.record.shared):
            if not os.path.isdir(where):
                continue
            others = [e.get("folder") for e in self.record.data["updates"].values()
                      if e.get("folder") and os.path.abspath(e["folder"]) != os.path.abspath(where)]
            spare = []
            for name in sorted(os.listdir(where)):
                here = os.path.join(where, name)
                if not os.path.isfile(here):
                    continue
                undated = re.sub(r"^\d{4}-\d{2}-\d{2} ", "", name)     # (earlier versions put the date in front)
                for other in others:
                    there = os.path.join(other, name)
                    if not os.path.isfile(there):
                        there = os.path.join(other, undated)
                    if not os.path.isfile(there):
                        continue
                    a, b = os.path.getsize(here), os.path.getsize(there)
                    # a file named for that update ("<Title>.mp4") differs only by the metadata written into it; a
                    # name every set uses ("001.jpg") counts only when the bytes are the same
                    named = undated.casefold().startswith(os.path.basename(other).casefold()) or \
                        name.casefold().startswith(os.path.basename(other).casefold())
                    if (named and abs(a - b) <= max(65536, 0.02 * max(a, b))) or (a == b and _same_bytes(here, there)):
                        spare.append(name)
                        break
            if spare:
                emit(self._log, f"In “{os.path.basename(where)}”, {len(spare)} file{'s are' if len(spare) != 1 else ' is'} "
                                f"now also in {'their' if len(spare) != 1 else 'its'} own update's folder and can go to "
                                "the Trash: " + ", ".join(spare[:12]) + ("…" if len(spare) > 12 else ""))

    def _finished(self, t: dict) -> None:
        self.running = False
        bits = [f"{t['files']:,} blog photo{'s' if t['files'] != 1 else ''}" if t.get("blog") else
                f"{t['files']:,} file{'s' if t['files'] != 1 else ''} from {t['updates']:,} "
                f"update{'s' if t['updates'] != 1 else ''}"]
        if t["bytes"]:
            bits.append(f"{t['bytes'] / 1e9:,.1f} GB" if t["bytes"] >= 1e9 else
                        f"{t['bytes'] / 1e6:,.1f} MB" if t["bytes"] >= 1e5 else f"{t['bytes'] / 1e3:,.0f} KB")
        if t["skipped"]:
            bits.append(f"{t['skipped']:,} already here")
        if t["failed"]:
            bits.append(f"{t['failed']:,} with something that couldn't be downloaded (see below)")
        self._say(("Stopped — " if self.stopping else "Done — ") + ", ".join(bits) + ".")
        self.stopping = False
        sc.empty_dir(self._tmp)                             # (nothing of a run is left on the Mac)
        if not self.closed:
            self._fill(force=True)
            self.read_page()

    @staticmethod
    def _day(ts: float) -> str:
        from datetime import datetime
        return datetime.fromtimestamp(ts).strftime("%b %-d, %Y") if ts else ""

    def _settle(self, path: str, u: H.Update, tool) -> bool:
        """A downloaded file given the update's metadata (before it goes onto the drive): its post date, unless it
        has a date of its own, then the caption, title and keywords. Whether the file now carries the caption."""
        with self._exif_lock:
            try:
                sc.apply_date(path, u.date, tool)
            except Exception:  # noqa: BLE001 — metadata that couldn't be written doesn't lose the file
                pass
            return self._described(path, u, tool)

    @staticmethod
    def _described(path: str, u: H.Update, tool) -> bool:
        try:
            H.describe(path, u, tool)
            return H.says(path, u, tool)
        except Exception:  # noqa: BLE001
            return False

    def _take(self, u: H.Update, tool, totals: dict, again: bool, want: tuple[bool, bool]) -> None:
        """One update: its page (and its other pages) read, its best video and its photos downloaded, given their
        metadata and put into its folder."""
        emit = self.bridge.call.emit
        page = self._read(u.url)
        if not page:
            if not (self.stopping or self.closed):
                totals["failed"] += 1
                emit(self._log, f"✗ {u.title or u.url}: its page couldn't be read")
            return
        if H.looks_signed_out(page) and not H.members(page.get("url") or ""):
            emit(self._log, f"✗ {u.title or u.url}: the page is the public tour — sign in to the members' area")
            totals["failed"] += 1
            return
        own = H.own_update(page) or u
        # what the listing said of it fills what its own page doesn't
        own.title = own.title or u.title
        own.date = own.date or u.date
        own.caption = own.caption if len(own.caption) >= len(u.caption) else u.caption
        own.tags = own.tags or u.tags
        own.setid = own.setid or u.setid
        own.url = u.url if u.url else own.url
        videos, zips, photos = H.candidates(page)
        for extra in H.related(page, own):
            if self.stopping or self.closed:
                return
            p2 = self._read(extra)
            if not p2:
                continue
            v2, z2, ph2 = H.candidates(p2)
            videos += v2
            zips += z2
            other = H.own_update(p2) or H.Update("")      # (its videos or photos page may say more of it)
            own.tags = own.tags or other.tags
            own.date = own.date or other.date
            if len(other.caption) > len(own.caption):
                own.caption = other.caption
            gallery = [p2]
            n = 0
            while ph2 and not z2 and (nxt := H.gallery_next(gallery[-1])) and n < H.MOST_PHOTO_PAGES \
                    and not (self.stopping or self.closed):
                n += 1
                p3 = self._read(nxt)
                if not p3:
                    break
                gallery.append(p3)
                ph2 += H.candidates(p3)[2]
            photos += [x for x in ph2 if x not in photos]
        want_video, want_photos = want
        best_videos = H.best(videos) if want_video else []
        best_zips = H.best(zips) if want_photos else []
        loose = photos if want_photos and not best_zips else []
        if not (best_videos or best_zips or loose):
            self.last_failed = page
            totals["failed"] += 1
            emit(self._log, f"✗ {own.title or own.url}: nothing to download was found on its page — are you signed "
                            "in? (Save Page Report… shows what the page held)")
            return
        # the picture the site's listings show for it: one met in a listing, else this tile's, else its page's
        own.thumb = self.record.thumb_seen(own) or self.record.thumb_seen(u) or \
            (u.thumb if u.from_tile else "") or own.thumb or u.thumb
        emit(self._log, f"• {own.title or own.key} — read: date {self._day(own.date) or 'none found'}; caption "
                        + (f"“{own.caption[:70]}{'…' if len(own.caption) > 70 else ''}”" if own.caption
                           else "none found (the title is used)")
                        + (f"; tags {', '.join(own.tags)}" if own.tags else "; no tags")
                        + ("" if own.thumb else "; no picture for the cover"))
        # an update already here stays in its folder (an earlier version may have named it differently) — a
        # different name would mean downloading it all again
        was = self.record.folder_of(own) or self.record.folder_of(u)
        if was and own.title and H.clean(own.title, "").casefold() not in os.path.basename(was).casefold():
            was = ""                                      # (a folder named for another update is never this one's)
        folder = Path(was) if was and os.path.isdir(was) else self._new_folder(own)
        kept = self.record.files(own)
        said = {"n": 0}                                    # files that carry the caption now
        if self.record.done(own) and kept and all((folder / n).exists() for n in kept):
            totals["skipped"] += 1                          # (asked for again, and every file is still there:
            for n in kept:                                  # its words and tags put on again, as they are now)
                if self.stopping or self.closed:
                    break
                with self._exif_lock:
                    said["n"] += self._described(str(folder / n), own, tool)
            covered = self._cover(folder, own)
            emit(self._log, f"✓ {own.title or own.key}: already here, every file — the caption is in {said['n']:,} of "
                            f"{len(kept):,}" + (", cover set" if covered else ""))
            emit(self._placed, (str(folder), [str(folder / n) for n in kept], ["hotwiferio", *own.tags]))
            return
        before = set() if again else set(kept)
        work = tempfile.mkdtemp(prefix="update-", dir=self._tmp)
        placed: list[str] = []
        failed: list[str] = []
        lock = threading.Lock()
        sizes = {"bytes": 0}

        def put(f: str, name: str) -> None:
            if name in before or (folder / name).exists():
                return
            if self._settle(f, own, tool):
                with lock:
                    said["n"] += 1
            try:
                size = os.path.getsize(f)
            except OSError:
                size = 0
            dest = social.place(f, folder, name)
            if dest:
                with lock:
                    placed.append(dest)
                    sizes["bytes"] += size

        def one_video(i: int, c: H.Cand) -> None:
            ext = c.ext if c.ext in H.VIDEO_EXT else ".mp4"
            stem = own.folder_name() + (f" - Part {i + 1}" if len(best_videos) > 1 else "")
            name = H.clean(stem, "Video", 180) + ext
            if name in before or (folder / name).exists() or _here_dated(folder, name, before):
                return                                     # (also under the dated name an earlier version gave it)
            emit(self._say, f"{own.title} — video{f' {i + 1}' if len(best_videos) > 1 else ''}: "
                            f"{H.clean(c.label, '', 60) or H.file_name(c.url, '')}…")

            def note(have: int, total: int | None, title=own.title) -> None:
                emit(self._say, f"{title} — video {have / 1e6:,.0f} MB" + (f" of {total / 1e6:,.0f} MB" if total else ""))

            got, why = self._get(c.url, work, name, own.url, note)
            if not got:
                failed.append(f"video ({why})")
                return
            if W.kind_of_file(got) not in ("video", ""):
                failed.append("video (what came down wasn't a video)")
                return
            put(got, name)

        def one_zip(i: int, c: H.Cand) -> None:
            emit(self._say, f"{own.title} — photos zip{f' {i + 1}' if len(best_zips) > 1 else ''}…")
            got, why = self._get(c.url, work, f"photos-{i + 1}.zip", own.url,
                                 lambda have, total: emit(self._say, f"{own.title} — zip {have / 1e6:,.0f} MB" +
                                                          (f" of {total / 1e6:,.0f} MB" if total else "")))
            if not got:
                failed.append(f"zip ({why})")
                return
            inner = os.path.join(work, f"unpacked-{i + 1}")
            os.makedirs(inner, exist_ok=True)
            try:
                kind = W.kind_of_file(got)
                if kind in ("image", "video"):                # (a "zip" link that was one file)
                    single = os.path.join(inner, H.file_name(c.url, f"photo-{i + 1}.jpg"))
                    os.replace(got, single)
                    files = [single]
                else:
                    files = W.unpack(got, inner)
            except (OSError, ValueError, W.zipfile.BadZipFile) as e:
                failed.append(f"zip (couldn't be opened: {e})")
                return
            finally:
                try:
                    if os.path.exists(got):
                        os.remove(got)                        # the zip is deleted once it's unpacked
                except OSError:
                    pass
            for f in sorted(files, key=lambda p: H._natural(os.path.basename(p))):
                if self.stopping or self.closed:
                    return
                put(f, os.path.basename(f))

        def one_photo(url: str) -> None:
            name = H.file_name(url, "")
            if not name or name in before or (folder / name).exists():
                return
            got, why = self._get(url, work, name, own.url)
            if not got:
                failed.append(f"{name} ({why})")
                return
            put(got, name)

        try:
            with ThreadPoolExecutor(max_workers=LANES) as pool:
                jobs = [pool.submit(one_video, i, c) for i, c in enumerate(best_videos)]
                jobs += [pool.submit(one_zip, i, c) for i, c in enumerate(best_zips)]
                jobs += [pool.submit(one_photo, x) for x in loose]
                for j in jobs:
                    try:
                        j.result()
                    except Exception as e:  # noqa: BLE001 — one file's trouble doesn't lose the others
                        failed.append(f"{type(e).__name__}: {e}")
        finally:
            shutil.rmtree(work, ignore_errors=True)
        stopped = self.stopping or self.closed
        complete = not failed and not stopped
        with self._record_lock:
            self.record.note(own, str(folder), [os.path.basename(p) for p in placed], complete, failed)
            try:
                self.record.save()
            except OSError as e:
                emit(self._log, f"  The record couldn't be saved: {e}")
        totals["updates"] += 1 if placed else 0
        totals["files"] += len(placed)
        totals["bytes"] += sizes["bytes"]
        if failed and not stopped:
            totals["failed"] += 1
        what = []
        if best_videos:
            what.append("best video: " + (H.clean(best_videos[0].label, "", 50) or H.file_name(best_videos[0].url, "?")))
        if best_zips:
            what.append(f"{len(best_zips)} zip{'s' if len(best_zips) != 1 else ''}")
        elif loose:
            what.append(f"{len(loose):,} photo link{'s' if len(loose) != 1 else ''}")
        emit(self._log, ("✓ " if not failed else "• ") + f"{own.title or own.key}: {len(placed):,} file"
                        f"{'s' if len(placed) != 1 else ''}" + (f" ({'; '.join(what)})" if what else "") +
                        ("" if placed or failed else " — already here") +
                        (f"; the caption is in {said['n']:,}" if placed else ""))
        if placed and not said["n"]:
            emit(self._log, "    the caption couldn't be written into the files" +
                 (" — ExifTool isn't installed (brew install exiftool)" if tool is None else ""))
        for f in failed[:6]:
            emit(self._log, f"    couldn't download {f}")
        if placed or folder.is_dir():
            if self._cover(folder, own):
                emit(self._log, "    cover: the site's picture")
        if placed:
            emit(self._placed, (str(folder), placed, ["hotwiferio", *own.tags]))

    def _new_folder(self, u: H.Update) -> Path:
        """The update's own new folder — its title, with " 2", " 3"… when another update already has that name."""
        base = Path(self.folder) / u.folder_name()
        mine = self.record.key_of(u)
        taken = {os.path.abspath(e.get("folder") or ""): k for k, e in self.record.data["updates"].items()}
        folder, n = base, 2
        while os.path.abspath(folder) in taken and taken[os.path.abspath(folder)] != mine:
            folder, n = base.with_name(f"{base.name} {n}"), n + 1
        return folder

    def _cover(self, folder: Path, u: H.Update) -> bool:
        """The site's own picture of the update made its folder's cover (both apps) — unless the folder already has
        one someone chose. A worker thread."""
        if not u.thumb or not folder.is_dir() or self.closed:
            return False
        import folder_covers
        covers = folder_covers.default()
        entry = self.record.entry(u)
        try:
            if covers.chosen(str(folder)):
                # someone's choice stays; a cover this downloader set is replaced when the picture should differ
                stamp = _cover_stamp(covers, str(folder))
                ours = (entry.get("cover_at") and abs(stamp - float(entry["cover_at"])) < 5) or \
                    (not entry.get("cover_at") and entry and stamp >= UNNOTED_COVERS_FROM)
                if not ours or entry.get("cover") == u.thumb:
                    return False
        except Exception:  # noqa: BLE001 — a cover store that can't be read: try to set it anyway
            pass
        tmp = tempfile.mkdtemp(prefix="cover-", dir=self._tmp)
        try:
            ext = H.ext_of(u.thumb)
            got, why = self._get(u.thumb, tmp, "cover" + (ext if ext in H.IMAGE_EXT else ".jpg"), u.url)
            if not got:
                self.bridge.call.emit(self._log, f"    the cover picture couldn't be downloaded ({why})")
                return False
            from PIL import Image, ImageOps
            with Image.open(got) as im:
                im.load()
                pic = ImageOps.exif_transpose(im)
            covers.set(str(folder), pic)
            with self._record_lock:
                self.record.note_cover(u, u.thumb, _cover_stamp(covers, str(folder)))
                try:
                    self.record.save()
                except OSError:
                    pass
        except Exception as e:  # noqa: BLE001 — a cover that can't be made doesn't stop anything
            self.bridge.call.emit(self._log, f"    the cover couldn't be set ({e or type(e).__name__})")
            return False
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self.bridge.call.emit(self.covered.emit, str(folder))
        return True

    def _placed(self, got) -> None:
        folder, files, tags = got
        if self.tags is not None:
            try:
                self.tags.add(files, list(dict.fromkeys(t for t in tags if t)))
            except OSError as e:
                self._log(f"  The files couldn't be tagged: {e}")
        self.finished.emit(folder, files)

    # ------------------------------------------------------------------ closing
    def _drop_tmp(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    def closeEvent(self, event) -> None:  # noqa: N802 — Qt override
        self.closed = True
        self._thumb_pool.shutdown(wait=False, cancel_futures=True)
        self.stopping = True
        for job in list(_WAITING):
            if getattr(job, "owner", None) is self:
                self._cancel_download(job)
        if self._asking is not None:
            self._asking.done.set()
        if not self.running:
            self._drop_tmp()
        super().closeEvent(event)


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser(description="Download from HotWifeRio (your own membership)")
    ap.add_argument("folder")
    ap.add_argument("--start", default="")
    args = ap.parse_args()
    app = QApplication(sys.argv)
    win = HotWifeRioWindow(args.folder, start=args.start)
    win.show()
    app.exec()


if __name__ == "__main__":
    main()
