#!/usr/bin/env python3
"""Photo Browser for Mac ▸ "Download Instagram Profile…" / "Download Facebook Profile…" — the window (instagram.py and
facebook.py read the sites, social.py downloads).

    python3 mac/social_downloader.py instagram "/Volumes/SSD/Jane" [handle]
    python3 mac/social_downloader.py facebook "/Volumes/SSD/Jane" [profile link]

The window is a real Chromium (Qt WebEngine) with its own lasting profile: log in to Instagram or Facebook
there once (and answer "is this you?" there if it asks). A run then reads the site *from inside that
logged-in browser* — every API call or page is a `fetch()` from a hidden page on the site's own origin,
exactly what the site's own pages send — so it sees what the person sees, private profiles they follow
included. It never fills in a login or answers a check itself.

What the run finds goes straight to the downloads (six at a time, on worker threads — `social.settle`:
fetched, upscaled when asked, the post's date/place/caption written in, placed in the profile's folder
under the iPhone app's names). Each file is tagged "instagram" or "facebook" in the shared tag store (and
"upscaled" when it was), and the profile's shared record (`.instagram.json` / `.facebook.json`) gets the
post ids as they're done — so the iPhone app never downloads them again, and this window doesn't download
what the iPhone already has (its ids in the record, and the post ids in the folder's file names).

Qt calls back rather than blocking, so a run is a generator (instagram.run / facebook.run): it yields a
request — an API call or page, a pause, items for the downloads — and `_Runner` resumes it with the answer.
"""
from __future__ import annotations

import concurrent.futures
import itertools
import json
import os
import re
import shutil
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from PySide6.QtCore import QObject, QSettings, Qt, QTimer, QUrl, Signal  # noqa: E402
from PySide6.QtWidgets import (QApplication, QCheckBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow,  # noqa: E402
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout, QWidget)
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile  # noqa: E402
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402

import facebook as fb  # noqa: E402
import instagram as ig  # noqa: E402
import simpcity as sc  # noqa: E402
import social  # noqa: E402
import app_identity

LANES = 12                    # files downloaded at once (from the sites' photo/video servers — Meta's CDN, not the
                              # pages or the API, which are paced on their own; was 6, then 8 — the iPhone runs 16)
EXIF_SESSIONS = 4             # ExifTools writing dates/captions side by side (simpcity.ExifPool; was 3)
SETTLE_TICKS, SETTLE_MS = 3, 800    # a page opened (not scrolled) has drawn after this many quiet looks, this far
                                    # apart: 2.4 s (was 4 × 1 s) — the page is only watched here, nothing is asked
SAVE_EVERY = 300              # the record is saved (and the files tagged) after this many files…
SAVE_SECONDS = 90             # …or this long after the last save, whichever comes first (each save writes the whole
                              # drive's tag table and the record — every 25 files, that alone stalled long runs)
FRESH_EVERY = 400             # Facebook: the hidden page the reads come from is loaded afresh after this many reads
STALL = 3.0                   # seconds the window may be held up before the log says so (and what it was doing)
CALL_TIMEOUT = 75.0           # seconds an API call / page read may take in the browser
SMALL_PHOTO = 200 * 1024      # Facebook: photos under this are always upscaled 2×

KINDS = {
    "instagram": dict(module=ig, name="Instagram", home=ig.HOME, robots=ig.ROBOTS, login_cookie="sessionid",
                      page_cookie="ds_user_id",
                      domain="instagram.com", referer="https://www.instagram.com/", field="@handle or profile link",
                      login="https://www.instagram.com/accounts/login/"),
    "facebook": dict(module=fb, name="Facebook", home=fb.HOST, robots=fb.ROBOTS, login_cookie="c_user",
                     page_cookie="c_user",
                     domain="facebook.com", referer="https://www.facebook.com/", field="profile link",
                     login="https://www.facebook.com/login/"),
}

_PROFILE: QWebEngineProfile | None = None

# The page's links (and tabs) whose words or address match __FIND__ (a regular expression): [{text, href}].
LINKS_JS = r"""(function () {
  var re = new RegExp(__FIND__, 'i'), out = [], seen = {};
  var els = document.querySelectorAll('a[href], [role=tab], [role=menuitem]');
  for (var i = 0; i < els.length && out.length < 80; i++) {
    var e = els[i], a = e.closest('a[href]') || e.querySelector('a[href]') || e;
    var href = a.href || '', text = (e.innerText || e.getAttribute('aria-label') || '').trim().slice(0, 80);
    if (!href || seen[href] || !(re.test(text) || re.test(href))) continue;
    seen[href] = 1;
    out.push({text: text, href: String(href)});
  }
  return JSON.stringify(out);
})()"""
WATCH_HOST = r"(^|\.)instagram\.com$"     # the pages the watcher goes into (a regular expression on the host)…
WATCH_FB = r"(^|\.)facebook\.com$"         # …and Facebook's, only those the run opens itself (WATCH_MARK in the address:
WATCH_MARK = "pbwatch"                      # Facebook's own feed, left open for hours, would fill the watcher's box)


def profile() -> QWebEngineProfile:
    """One lasting browser profile for both sites: the logins survive restarts. Instagram's pages carry a small
    watcher put in before their own scripts (fanfix.HOOK_JS — a copy of each data answer the page receives, and
    of the data written into it), so a profile page opened in the window can be read for what it shows; so do the
    Facebook pages a run opens (`#pbwatch` on the address — the Subscriber Hub)."""
    global _PROFILE
    if _PROFILE is None:
        import fanfix
        from PySide6.QtWebEngineCore import QWebEngineScript
        _PROFILE = QWebEngineProfile("social", QApplication.instance())
        _PROFILE.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
        script = QWebEngineScript()
        script.setName("photobrowser-watch")
        script.setSourceCode(f"if (/{WATCH_HOST}/.test(location.hostname) || (/{WATCH_FB}/.test(location.hostname) "
                             f"&& location.hash.indexOf('{WATCH_MARK}') >= 0)) {{\n" + fanfix.HOOK_JS + "\n}")
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(False)
        _PROFILE.scripts().insert(script)
    return _PROFILE


class _Bridge(QObject):
    call = Signal(object, object)      # (callback, value) from a worker thread → back on the GUI thread


class _Later:
    """An answer still to be worked out — a page's JSON decoded — done on the run's own thread, not the window's."""

    def __init__(self, fn) -> None:
        self.fn = fn


class _Runner:
    """Drives one generator: each request it yields is carried out by `window.handle` (on the window's thread),
    which calls back with the answer; `on_end(error, returned)` runs when the generator finishes (or raises).

    The generator itself runs on a thread of its own: everything it does between requests — reading multi-MB
    pages with regular expressions, working out what's new — stays off the window's thread, so a run of hours
    never holds the window up, and the window's work (downloads finishing, saves) never holds the reading up.
    A request answered at once (a log line, items for the downloads) no longer nests a call inside a call either."""

    def __init__(self, window: "SocialWindow", gen, on_end) -> None:
        self.w, self.gen, self.on_end = window, gen, on_end
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"{window.kind}-run")
        self.ended = False
        self.doing = ""                                  # the last request, for the log when the window was held up

    def start(self) -> None:
        self.step(None)

    def step(self, value) -> None:
        if not self.ended:
            self.pool.submit(self._advance, value)

    def _advance(self, value) -> None:
        notes: list[str] = []                            # log lines need no answer: taken along with what follows
        try:
            if isinstance(value, _Later):
                value = value.fn()
            req = self.gen.send(value)
            while req[0] == "note" and len(notes) < 500:
                notes.append(req[1])
                req = self.gen.send(None)
        except StopIteration as stop:
            self.w.bridge.call.emit(lambda v: (self._notes(notes), self._end(None, v)), stop.value)
            return
        except Exception as e:  # noqa: BLE001 — a bug or a drive error must end the run, not hang it
            self.w.bridge.call.emit(lambda err: (self._notes(notes), self._end(err, None)), e)
            return
        self.w.bridge.call.emit(self._handle, (notes, req))

    def _notes(self, notes: list[str]) -> None:
        for line in notes:
            self.w._log(line)

    def _handle(self, job) -> None:
        notes, req = job
        self._notes(notes)
        if self.ended:
            return
        self.doing = str(req[0]) + (f" {req[1]}" if req[0] in ("page", "visit") else "")
        self.w.handle(req, self.step)

    def _end(self, error, value) -> None:
        if self.ended:
            return
        self.close()
        self.on_end(error, value)

    def close(self) -> None:
        self.ended = True
        self.pool.shutdown(wait=False)


class SocialWindow(QMainWindow):
    """The downloader for one kind ("instagram" / "facebook") from one folder (the one right-clicked)."""

    finished = Signal(str, list)       # (the profile's folder, files written) — Photo Browser for Mac refreshes + tags

    def __init__(self, kind: str, folder: str, start: str = "", tags=None, parent=None) -> None:
        super().__init__(parent)
        self.kind = kind
        self.k = KINDS[kind]
        self.mod = self.k["module"]
        self.person = Path(folder)
        self.tags = tags
        self.running = self.stopping = False
        self.cookies: dict[str, dict[str, str]] = {}
        self.calls = itertools.count(1)
        self.bridge = _Bridge()
        self.bridge.call.connect(self._on_window)
        self.settings = app_identity.settings()
        self.exiftool = sc.find_exiftool()
        self.setWindowTitle(f"{self.k['name']} — {self.person.name}")
        self.resize(1100, 860)

        prof = profile()
        self.ua = prof.httpUserAgent() or social.UA
        store = prof.cookieStore()
        store.cookieAdded.connect(self._cookie_added)
        store.loadAllCookies()
        self.store = store
        self.page_login = False                         # the site's own page says it's logged in (see logged_in)
        self.view = QWebEngineView()
        self.view.setPage(QWebEnginePage(prof, self.view))
        self.api = QWebEnginePage(prof, self)          # hidden: the reads are made from it
        self.api_ready = False

        rec = self.mod.record(self.person)
        prefill = start or (rec.get("handle") if kind == "instagram" else rec.get("profile_url")) or \
            str(self.settings.value(f"{kind}/last/{self.person}", "") or "")
        self.field = QLineEdit(prefill)
        self.field.setPlaceholderText(self.k["field"])
        self.go_btn = QPushButton("Get New Posts" if rec.exists else "Download")
        self.go_btn.setDefault(True)
        self.go_btn.clicked.connect(self.start)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop)

        def option(text: str, key: str, default: bool, tip: str) -> QCheckBox:
            box = QCheckBox(text)
            box.setToolTip(tip)
            box.setChecked(str(self.settings.value(f"{kind}/{key}", "true" if default else "false")) == "true")
            box.toggled.connect(lambda on: self.settings.setValue(f"{kind}/{key}", "true" if on else "false"))
            return box
        self.tagged = option("Tagged posts", "tagged", True, "Photos and videos the profile is tagged in")
        self.stories = option("Stories and highlights", "stories", True, "Current stories into “Stories”, each "
                              "highlight into its own folder")
        self.stories_only = option("Stories only", "stories_only", False,
                                   "Just the current stories and highlights — no posts, reels or tagged posts. Quick, "
                                   "for keeping up with stories (they're gone after a day); the posts come on a run "
                                   "with this off, which still finds every one not downloaded yet.")
        self.stories.setVisible(kind == "instagram")
        self.stories_only.setVisible(kind == "instagram")
        self.tagged.setVisible(kind == "instagram")     # Facebook: every tagged photo, always
        # Stories only takes the stories whatever the other boxes say: they stand aside while it's ticked.
        self.stories_only.toggled.connect(lambda on: self._stories_only_shown())
        self.full = QCheckBox("Check every photo again")
        self.full.setToolTip("Read every uploaded and tagged photo, even where an earlier run already got to the "
                             "end — finds an old photo tagged since. Slower.")
        self.full.setVisible(kind == "facebook")
        self.excl = option("Exclusive content", "exclusive", True,
                           "Look for subscriber-only content first (the creator's Subscriber Hub), tagged "
                           "“exclusive”. Untick it for profiles that have none: the download then goes straight "
                           "to the photos and videos. (A profile found to have none isn't looked through for it "
                           "again for two weeks either way.)")
        self.excl.setVisible(kind == "facebook")
        self.only_excl = option("Only exclusive", "exclusive_only", False,
                                "Only the subscriber-only content (the Subscriber Hub) — quick. A full download takes "
                                "it too, first, tagged “exclusive” all the same.")
        self.only_excl.setVisible(kind == "facebook")
        self.only_excl.toggled.connect(lambda on: self.full.setEnabled(not on and not self.running))
        self.full.setEnabled(not self.only_excl.isChecked())
        # "Only exclusive" means nothing without the exclusive content: unticking that unticks this
        self.excl.toggled.connect(lambda on: (self.only_excl.setEnabled(on and not self.running),
                                              self.only_excl.setChecked(False) if not on else None))
        self.only_excl.setEnabled(self.excl.isChecked())
        if not self.excl.isChecked():
            self.only_excl.setChecked(False)
        self.photos_2x = option("Upscale photos 2×", "photos2x", False,
                                "Each photo twice the size, in place" +
                                (" (photos under 200 KB always are)" if kind == "facebook" else ""))
        self.ai = option("with Real-ESRGAN (AI)", "ai", False, "Slower, and sharper than Lanczos — needs Upscayl "
                         "(see AI Upscale)")
        self.videos_1080 = option("Upscale videos to 1080p", "video1080", False, "Videos below 1080p made 1080p")
        self.engine = None
        try:
            import ai_upscale
            self.engine = ai_upscale.find_engine(self.settings.value("upscale/engine") or None)
        except Exception:  # noqa: BLE001 — no engine just means no AI option
            self.engine = None
        self.ai.setVisible(self.engine is not None)
        self.ai.setEnabled(self._ai_usable())
        self.photos_2x.toggled.connect(lambda _on: self.ai.setEnabled(self._ai_usable()))
        login = QPushButton(f"Log In to {self.k['name']}")
        login.clicked.connect(lambda: self.view.load(QUrl(self.k["login"])))

        top = QHBoxLayout()
        top.addWidget(QLabel("Profile:"))
        top.addWidget(self.field, 1)
        top.addWidget(self.go_btn)
        top.addWidget(self.stop_btn)
        row2 = QHBoxLayout()
        for w in (self.tagged, self.stories, self.stories_only, self.excl, self.only_excl, self.full, self.photos_2x,
                  self.ai, self.videos_1080):
            row2.addWidget(w)
        self._stories_only_shown()
        row2.addStretch(1)
        row2.addWidget(login)
        self.status = QLabel(f"Log in to {self.k['name']} below if you haven't. Downloads go into a folder for the "
                             f"profile inside “{self.person.name}” (or into this folder, when it is the profile's), "
                             f"tagged “{self.mod.TAG}”.")
        self.status.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        self.bar.setFixedWidth(240)
        self.bar.setFormat("%v of %m")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(170)
        self.log.setMaximumBlockCount(5000)
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.addLayout(top)
        lay.addLayout(row2)
        progress = QHBoxLayout()
        progress.addWidget(self.status, 1)
        progress.addWidget(self.bar, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addLayout(progress)
        lay.addWidget(self.view, 1)
        lay.addWidget(self.log)
        self.setCentralWidget(box)
        self.view.load(QUrl(self.k["home"]))
        self.api.loadFinished.connect(self._api_loaded)
        self.api.load(QUrl(self.k["robots"]))
        if not self.exiftool:
            self._log("ExifTool isn't installed, so the post's date only goes on the file's dates, and no caption or "
                      "place goes into the files (install it with: brew install exiftool).")

    # ------------------------------------------------------------------ small helpers
    def _log(self, line: str) -> None:
        if line == getattr(self, "_last_line", None):
            return                                   # the same line twice in a row (a problem, then the summary)
        self._last_line = line
        stamped = time.strftime("%H:%M:%S ") + line
        self.log.appendPlainText(stamped)
        self._log_file(stamped)

    def _log_file(self, line: str) -> None:
        """The log kept on this Mac as well (~/Library/Logs/<app>/<site>-downloads.log, the last ~5 MB), so a long
        run's story is there after the window has closed — or after a hang. Written a couple of times a second."""
        pending = getattr(self, "_file_lines", None)
        if pending is None:
            pending = self._file_lines = []
            self._file_timer = QTimer(self)
            self._file_timer.setSingleShot(True)
            self._file_timer.timeout.connect(self._flush_log)
        pending.append(time.strftime("%Y-%m-%d ") + line)
        if not self._file_timer.isActive():
            self._file_timer.start(500)

    def _flush_log(self) -> None:
        lines, self._file_lines = getattr(self, "_file_lines", None) or [], []
        if not lines:
            return
        try:
            folder = app_identity.logs()
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"{self.kind}-downloads.log"
            if path.exists() and path.stat().st_size > 5_000_000:
                path.replace(path.with_suffix(".old.log"))
            with open(path, "a", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
        except OSError:
            pass

    def _on_window(self, cb, value) -> None:
        """Everything the run and the downloads hand the window comes through here — timed: a step of the window's
        own that takes over a second is named in the log (the heartbeat only knows the window was held up)."""
        began = time.monotonic()
        cb(value)
        took = time.monotonic() - began
        if took > 1.0 and self.running:
            runner = getattr(self, "runner", None)
            what = {"_settled": "a finished download", "_handle": f"the run's request ({runner.doing[:80]})"
                    if runner is not None else "the run's request", "_log": "the log"}.get(
                getattr(cb, "__name__", ""), getattr(cb, "__name__", "") or "a step")
            self._log(f"   (the window's own work took {took:.1f} s: {what})")

    def _beat(self) -> None:
        """Every half second while a run is on: if the window was held up (the timer came late), the log says for
        how long and what the run was doing — the trail to follow should it ever stop answering again."""
        now = time.monotonic()
        late = now - getattr(self, "_beat_at", now) - 0.5
        self._beat_at = now
        if late > STALL and self.running:
            runner = getattr(self, "runner", None)
            self._log(f"   (the window was held up for {late:.1f} s"
                      + (f" — while: {runner.doing[:120]}" if runner is not None and runner.doing else "") + ")")

    def _say(self, line: str) -> None:
        self.status.setText(line)

    def _api_loaded(self, ok: bool) -> None:
        """The hidden page is ready once it's on the site itself — reads made from anywhere else are ones the
        browser refuses. A load that failed (the network) is tried again a few times."""
        self.api_ready = bool(ok) and self.api.url().host() == QUrl(self.k["robots"]).host()
        if self.api_ready:
            # The saved logins: asked for again now the browser is up — asked for before any page had loaded,
            # the store may not have read them yet, and a login made in an earlier session goes unseen.
            self.store.loadAllCookies()
            self._check_page_login()
        if not self.api_ready:
            self._api_tries = getattr(self, "_api_tries", 0) + 1
            if self._api_tries <= 5:
                QTimer.singleShot(3000, lambda: self.api.load(QUrl(self.k["robots"])))
            elif self._api_tries == 6:
                self._log(f"Couldn't open {self.k['robots']} — check the Mac's internet connection, then press "
                          "Download again.")

    def _cookie_added(self, cookie) -> None:
        domain = cookie.domain().lstrip(".")
        self.cookies.setdefault(domain, {})[cookie.name().data().decode("latin-1")] = \
            cookie.value().data().decode("latin-1")

    def cookie_header(self) -> str:
        pairs: dict[str, str] = {}
        for domain, jar in self.cookies.items():
            if domain == self.k["domain"] or domain.endswith("." + self.k["domain"]):
                pairs.update(jar)
        return "; ".join(f"{k}={v}" for k, v in pairs.items())

    def logged_in(self) -> bool:
        """A login cookie the cookie store reported — or the site's page itself showing one (`page_login`),
        for when the store didn't report a login saved in an earlier session."""
        return self.page_login or any(jar.get(self.k["login_cookie"]) for d, jar in self.cookies.items()
                                      if d == self.k["domain"] or d.endswith("." + self.k["domain"]))

    def _check_page_login(self) -> None:
        """Asks the hidden page (and the visible one, when it's on the site) whether the site's login cookie
        is there: Facebook's `c_user` and Instagram's `ds_user_id` are readable by the page."""
        name = self.k["page_cookie"]
        js = f"(document.cookie || '').split(/;\\s*/).some(c => c.startsWith('{name}=') && c.length > {len(name) + 1})"

        def got(v) -> None:
            if v is True:
                self.page_login = True
        if self.api_ready:
            self.api.runJavaScript(js, 0, got)
        if self.view.page().url().host().endswith(self.k["domain"]):
            self.view.page().runJavaScript(js, 0, got)

    # ------------------------------------------------------------------ run / stop
    def start(self) -> None:
        if self.running:
            return
        text = self.field.text().strip()
        if self.kind == "instagram":
            text = ig.clean_handle(text)
        elif text:
            text = fb.start_url(text)                   # shown as it's read: https://www.facebook.com/…
        if not text:
            QMessageBox.information(self, self.k["name"], f"Type the {self.k['field']} to download.")
            return
        self.field.setText(text)
        self.settings.setValue(f"{self.kind}/last/{self.person}", text)
        self.running, self.stopping = True, False
        self.started = time.monotonic()
        fbk = self.kind == "facebook"
        self.opts = social.Options(photos_2x=self.photos_2x.isChecked(),
                                   ai=self.ai.isChecked() and self.engine is not None and self._ai_usable(),
                                   videos_1080=self.videos_1080.isChecked(), tagged=self.tagged.isChecked() or fbk,
                                   stories=self.stories.isChecked(), upscale_under=SMALL_PHOTO if fbk else 0,
                                   stories_only=not fbk and self.stories_only.isChecked(),
                                   full=fbk and self.full.isChecked() and not self.only_excl.isChecked(),
                                   exclusive_only=fbk and self.only_excl.isChecked() and self.excl.isChecked(),
                                   exclusive=fbk and self.excl.isChecked())
        for w in (self.go_btn, self.tagged, self.stories, self.stories_only, self.excl, self.only_excl, self.full,
                  self.photos_2x, self.ai, self.videos_1080, self.field):
            w.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.bar.setVisible(True)
        self.bar.setRange(0, 0)
        self.queued = self.settled_n = self.failed = self.present = 0
        self.small_n = self.undated = 0
        self.photos = self.videos = 0
        self.written: list[str] = []
        self.to_tag: list[str] = []
        self.to_upscale_tag: list[str] = []
        self.to_exclusive_tag: list[str] = []
        self.exclusive_n = 0                               # subscriber-only files downloaded this run
        self.retagged: set[str] = set()                    # earlier downloads tagged "exclusive" this run
        self.retag_pending: dict[str, list[str]] = {}       # …waiting for the next save
        self.done_keys: set[str] = set()
        self.failed_keys: set[str] = set()
        self.key_left: dict[str, int] = {}            # a post's files still downloading (a carousel has several)
        self.futures: list[concurrent.futures.Future] = []
        self._saved_counts = (0, 0)
        self.dest: Path | None = None
        self.record: social.Record | None = None
        self.info: dict = {}
        self.crawl_done = False
        self.exif = sc.ExifPool(self.exiftool, EXIF_SESSIONS) if self.exiftool else None
        self.heavy = threading.Lock()
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=LANES, thread_name_prefix=f"{self.kind}-dl")
        if self.opts.videos_1080 or self.kind == "instagram":
            import video_tools
            threading.Thread(target=lambda: (video_tools.available(), self.bridge.call.emit(self._video_note, None)),
                             daemon=True).start()
        if self.kind == "instagram":
            self.dest = ig.destination(self.person, text)
            self.record = ig.record(self.dest)
            already = self.record.downloaded | ig.ids_on_disk(self.dest)
            since = float(self.record.get("last_updated") or 0)
            self._log(f"@{text} → “{self._shown(self.dest)}” — {len(already)} post(s) already here")
            # the account's number, when the folder's record or the iPhone's backup has it: no lookup is made then
            gen = ig.run(text, self.dest, already, self.opts, since, ig.known_user_id(self.dest, text, self.record))
        else:
            gen = fb.run(text, self.person, self._fb_already, self.opts)
        self._say(f"Reading {self.k['name']}…")
        self.fb_reads = 0
        self.last_save = time.monotonic()
        self._beat_at = time.monotonic()
        self.beat = QTimer(self)
        self.beat.timeout.connect(self._beat)
        self.beat.start(500)
        if fbk:
            self._park()

        def go() -> None:
            self.runner = _Runner(self, gen, self._crawled)
            self.runner.start()
        self._when_ready(go)

    def _park(self) -> None:
        """Facebook: while a run reads, the window's browser shows a blank page — its own feed (autoplaying videos,
        live updates) left open for hours grows by gigabytes. The run opens its pages there when it needs to."""
        self.view.setHtml("<html><body style='font:15px -apple-system,sans-serif;color:#888;padding:40px'>"
                          "Downloading — the pages the run opens (the Subscriber Hub) show here.</body></html>")

    def _stories_only_shown(self) -> None:
        """Instagram's Stories only: Tagged posts and Stories and highlights stand aside (it takes the stories, and
        only them), and the button says what a run gets."""
        if self.kind != "instagram":
            return
        only = self.stories_only.isChecked()
        idle = not getattr(self, "running", False)
        self.tagged.setEnabled(idle and not only)
        self.stories.setEnabled(idle and not only)
        if idle:
            self.go_btn.setText("Get New Stories" if only else
                                ("Get New Posts" if self.mod.record(self.person).exists else "Download"))

    def _ai_usable(self) -> bool:
        """Real-ESRGAN applies when photos are upscaled: all of them (the box), or — on Facebook — always the
        small ones."""
        return self.kind == "facebook" or self.photos_2x.isChecked()

    def _walked(self, outcome) -> dict:
        """The record's `walked` after this run (facebook.py notes): a set walked to its end with every one
        of its photos in is marked; one cut short, or with a photo that didn't download, is cleared — the
        next run reads that whole set again. A run that never got going clears both."""
        old = self.record.get("walked") if self.record is not None else None
        walked = dict(old) if isinstance(old, dict) else {}
        if outcome is None:
            return {}
        for name, (finished, keys) in (getattr(outcome, "sets", None) or {}).items():
            if finished and keys <= self.done_keys:
                walked[name] = int(time.time())
            else:
                walked.pop(name, None)
        return walked

    def _album_ends(self, outcome) -> dict:
        """The record's `albums` after this run (facebook.py notes): each album walked to its end with all its
        new photos in is remembered by its first and last photo; any other is forgotten (read whole next time)."""
        return fb.album_ends(self.record.get("albums") if self.record is not None else None,
                             getattr(outcome, "albums", None), self.done_keys)

    def _video_note(self, _v) -> None:
        import video_tools
        if video_tools.note:
            self._log(video_tools.note)

    def _fb_already(self, folder: Path) -> set[str]:
        """Asked by the run (on its own thread): the ids done in the profile's folder."""
        self.dest = folder
        self.record = fb.record(folder)
        ids = self.record.downloaded | fb.ids_on_disk(folder)
        self.bridge.call.emit(self._log, f"→ “{self._shown(folder)}” — {len(ids)} photo(s)/video(s) already here")
        return ids

    def _shown(self, p: Path) -> str:
        try:
            return str(p.relative_to(self.person.parent))
        except ValueError:
            return str(p)

    def _when_ready(self, go) -> None:
        """Once the hidden page is on the site and there's a login (else the person is asked for one)."""
        waited = [0.0]
        asked = [False]

        def tick() -> None:
            if self.stopping:
                self._finish("Stopped.")
                return
            if self.api_ready and self.logged_in():
                if asked[0]:
                    self._log("Logged in — starting.")
                go()
                return
            if int(waited[0] * 2) % 6 == 0:             # every 3 s: the store and the page asked again
                self.store.loadAllCookies()
                self._check_page_login()
            if waited[0] == 30:
                self._log(f"Still waiting — the hidden {self.k['name']} page is "
                          f"{'ready' if self.api_ready else 'not loaded yet'}, and "
                          f"{'a login was seen' if self.logged_in() else 'no login has been seen yet'}.")
            if not asked[0] and waited[0] >= 3:
                asked[0] = True
                self.view.load(QUrl(self.k["login"]))
                self._say(f"Log in to {self.k['name']} in the window below — the download starts by itself once you have.")
                self._log(f"Waiting for a login to {self.k['name']}…")
            if waited[0] > 900:
                self._finish(f"No {self.k['name']} login after 15 minutes — press Download again once you've logged in.")
                return
            waited[0] += 0.5
            QTimer.singleShot(500, tick)
        tick()

    def stop(self) -> None:
        if self.running:
            self.stopping = True
            for f in getattr(self, "futures", []):
                f.cancel()                                 # not started yet: left for the next run
            self._say("Stopping after the files in hand…")

    def closeEvent(self, event) -> None:  # noqa: N802 — Qt override
        if self.running:
            if QMessageBox.question(self, self.k["name"], "A download is running. Stop it and close?") \
                    != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.stopping = True
        super().closeEvent(event)

    # ------------------------------------------------------------------ requests from the run
    def handle(self, req: tuple, cb) -> None:
        kind = req[0]
        if self.stopping and kind in ("api", "page", "emit"):
            self.crawl_done = True                     # Stop: no more reading; what's downloading finishes
            self._after_crawl()
            return
        if kind == "api":
            self._api(req[1], req[2], req[3], req[4] if len(req) > 4 else self.k["referer"], cb)
        elif kind == "visit":
            self._visit(req[1], bool(req[2]), cb, req[3] if len(req) > 3 else "", req[4] if len(req) > 4 else "",
                        int(req[5]) if len(req) > 5 else 6, req[6] if len(req) > 6 else None)
        elif kind == "page":
            self.fb_reads = getattr(self, "fb_reads", 0) + 1
            if self.fb_reads % FRESH_EVERY == 0:
                self._fresh_api(lambda: self._page(req[1], cb))
            else:
                self._page(req[1], cb)
        elif kind == "sleep":
            QTimer.singleShot(int(max(0.0, float(req[1])) * 1000), lambda: cb(None))
        elif kind == "note":
            self._log(req[1])
            cb(None)
        elif kind == "emit":
            for item in req[1]:
                self._queue(item)
            cb(None)
        elif kind == "profile":
            self._profile(req[1])
            cb(None)
        elif kind == "tag":                               # files already here, to be tagged (e.g. "exclusive")
            self._tag_existing(list(req[1]), list(req[2]))
            cb(None)
        else:
            raise ValueError(kind)

    def _page(self, url: str, cb) -> None:
        """A Facebook page read from the hidden page; its JSON is decoded on the run's thread (`_Later`)."""
        start, result = fb.page_js(f"p{next(self.calls)}", url)

        def decoded(raw):
            try:
                r = json.loads(raw) if isinstance(raw, str) else {}
            except ValueError:
                r = {}
            r = r if isinstance(r, dict) else {}
            return int(r.get("status") or 0), r.get("body") or "", r.get("url") or url
        self._call(start, result, lambda raw: cb(_Later(lambda: decoded(raw))), raw=True)

    def _fresh_api(self, then) -> None:
        """The hidden page loaded afresh (what thousands of reads left behind in it goes), then `then()`."""
        self.api_ready = False
        self._api_tries = 0
        waited = [0]

        def tick() -> None:
            waited[0] += 1
            if self.api_ready or waited[0] > 60:      # (not ready after 30 s: the reads say so themselves)
                then()
                return
            QTimer.singleShot(500, tick)
        self.api.load(QUrl(self.k["robots"]))
        QTimer.singleShot(500, tick)

    # ------------------------------------------------------------------ asking Instagram (the iPhone's route)
    def _api(self, url: str, form: str | None, app_id: str, referer: str, cb) -> None:
        """One call, the way the iPhone app's `InstagramService.apiData` makes it: straight from here with the
        login's cookies and the headers Instagram's own site sends (`_direct`); only when Instagram refuses that
        (400/401/403, a login page — `ig.is_refusal`) is it asked again from the logged-in page. The page takes
        over for the rest of the run only once it brings back real data (a 2xx JSON answer) — a 404 or a 429 from
        it proves nothing, and once switching on a search's 400 sent every feed to a page Instagram then told to
        log in. If the page is refused later, the call goes straight back to the direct route. Pages themselves
        (no app id) are read in the page."""
        def in_page(done) -> None:
            start, result = ig.api_js(f"c{next(self.calls)}", url, form, app_id, referer)
            self._call(start, result, lambda r: done((int(r.get("status") or 0), r.get("body") or "")),
                       page=self.api_page())

        def good(answer) -> bool:
            """Data, not just "not refused": a 404 or a 429 from the page proves nothing about its route."""
            status, text = answer
            return 200 <= status < 300 and not ig.is_refusal(status, text)

        if not app_id:
            in_page(cb)
            return
        if getattr(self, "via_browser", False):
            def sticky_done(answer) -> None:
                if not ig.is_refusal(*answer):
                    cb(answer)
                    return
                self.via_browser = False                     # the page is refused now: back to asking directly
                self._log("   the logged-in page was refused — asking directly again")
                self._direct(url, form, app_id, referer, cb)
            in_page(sticky_done)
            return

        def direct_done(answer) -> None:
            if not ig.is_refusal(*answer):
                cb(answer)
                return

            def page_done(again) -> None:
                if good(again) and not getattr(self, "via_browser", False):
                    self.via_browser = True
                    self._log("   Instagram refused Photo Browser for Mac's own requests — asking from the logged-in page "
                              "from now on")
                cb(again if good(again) or not answer[0] else answer)
            in_page(page_done)
        self._direct(url, form, app_id, referer, direct_done)

    def _cookie(self, name: str) -> str:
        for domain, jar in self.cookies.items():
            if (domain == self.k["domain"] or domain.endswith("." + self.k["domain"])) and jar.get(name):
                return jar[name]
        return ""

    def _direct(self, url: str, form: str | None, app_id: str, referer: str, done) -> None:
        """The request on a worker thread with the iPhone's `apiRequest` headers — the login's cookies (the
        browser's own, HttpOnly session included), its CSRF token, this browser's User-Agent (the one the login
        was made with), the profile page as Referer, the same-origin Sec-Fetch trio. Answers (status, text) on the
        GUI thread."""
        import urllib.error
        import urllib.request
        headers = {
            "Accept": "*/*", "X-IG-App-ID": app_id, "X-ASBD-ID": ig.ASBD_ID, "X-IG-WWW-Claim": "0",
            "X-Requested-With": "XMLHttpRequest", "X-CSRFToken": self._cookie("csrftoken"),
            "Cookie": self.cookie_header(), "User-Agent": self.ua, "Referer": referer,
            "Sec-Fetch-Dest": "empty", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Site": "same-origin",
            "Accept-Language": "en-US,en;q=0.9",
        }
        if form is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"

        def work() -> None:
            try:
                req = urllib.request.Request(url, data=form.encode() if form is not None else None, headers=headers,
                                             method="POST" if form is not None else "GET")
                with urllib.request.urlopen(req, timeout=30, context=sc.ssl_context()) as r:
                    answer = (r.status, r.read(40_000_000).decode("utf-8", "replace"))
            except urllib.error.HTTPError as e:
                try:
                    body = e.read(2_000_000).decode("utf-8", "replace")
                except OSError:
                    body = ""
                answer = (e.code, body)
            except Exception as e:  # noqa: BLE001 — no connection, a timeout: an unanswered call
                answer = (0, str(e))
            self.bridge.call.emit(done, answer)
        threading.Thread(target=work, daemon=True, name="instagram-api").start()

    def api_page(self) -> QWebEnginePage:
        """Where Instagram's API is asked from: the profile page the window opened (`_visit`) while it's still on
        Instagram — a real page, with the session state Instagram's own scripts set up (a bare page's reads were
        all answered 404, Nov 9) — else the hidden page."""
        page = self.view.page()
        if getattr(self, "visited", False) and page.url().host().endswith(self.k["domain"]):
            return page
        return self.api

    def _visit(self, url: str, scroll: bool, done, press: str = "", find: str = "", patience: int = 6,
               stop=None) -> None:
        """Opens `url` in the window's browser, as the person would, and hands back what the page loaded to draw
        it — its own data answers and its HTML — after it has settled, or (`scroll`) after it's been scrolled to
        its end, so it loads every post: {"answers": [...], "html": ..., "url": ..., "status": 200/404}. `press`: a
        button whose words match it (a regular expression) is pressed once the page is up — the desktop site's
        "View story" in front of someone's stories — as the person would. `find`: the links on the page whose words
        or address match it (a regular expression) come back too, as "links": [{text, href}] — a profile's tabs.
        `patience`: scroll steps in a row with nothing new (the page no taller, no new answers) before it counts as
        the end. `stop`: called with each scroll step's new answers (their text); True ends the scrolling there —
        the page has shown enough (Instagram: posts already downloaded). It must be quick: it runs here.
        A Facebook page is opened with the watcher's mark (`WATCH_MARK`) and the browser is blank again after."""
        import fanfix
        page = self.view.page()
        fbk = self.kind == "facebook"
        if fbk and WATCH_MARK not in url:
            url = url.split("#", 1)[0] + "#" + WATCH_MARK
        answers: list[str] = []
        state = {"idle": 0, "ticks": 0, "height": None, "began": time.monotonic(), "done": False, "seen": 0}
        limit = 15 * 60 if scroll else 25

        def finish() -> None:
            if state["done"]:
                return
            state["done"] = True

            links: list = []

            def got_html(html) -> None:
                html = html if isinstance(html, str) else ""
                title = re.search(r"<title[^>]*>([^<]*)</title>", html, re.I)
                self.visited = True
                where = page.url().toString().split("#" + WATCH_MARK, 1)[0]
                if fbk and self.running:
                    self._park()
                done({"answers": answers, "html": html, "url": where, "links": links,
                      "status": 404 if title and "page not found" in title.group(1).lower() else 200})

            def got_links(raw) -> None:
                try:
                    got = json.loads(raw) if isinstance(raw, str) else []
                except ValueError:
                    got = []
                links.extend(x for x in got if isinstance(x, dict)) if isinstance(got, list) else None
                page.runJavaScript("document.documentElement.outerHTML", 0, got_html)
            if find:
                page.runJavaScript(LINKS_JS.replace("__FIND__", json.dumps(find)), 0, got_links)
            else:
                page.runJavaScript("document.documentElement.outerHTML", 0, got_html)

        def drained(raw) -> None:
            if state["done"]:
                return
            try:
                got = json.loads(raw) if isinstance(raw, str) else []
            except ValueError:
                got = []
            for a in got if isinstance(got, list) else []:
                if isinstance(a, dict) and isinstance(a.get("t"), str):
                    answers.append(a["t"])
            if got:                                          # more waiting: take it before doing anything else
                page.runJavaScript(fanfix.DRAIN_JS, 0, drained)
                return
            state["ticks"] += 1
            if self.stopping or time.monotonic() - state["began"] > limit:
                finish()
                return
            if not scroll:
                state["idle"] += 1
                if state["idle"] >= SETTLE_TICKS:            # ~2.4 s with nothing new: the page has drawn
                    finish()
                    return
                QTimer.singleShot(SETTLE_MS, tick)
                return
            page.runJavaScript(fanfix.scroll_js(1), 0, scrolled)

        def scrolled(raw) -> None:
            try:
                st = json.loads(raw) if isinstance(raw, str) else {}
            except ValueError:
                st = {}
            grew = st.get("height") != state["height"] or bool(st.get("moved")) or len(answers) > state["seen"]
            fresh = answers[state["seen"]:]
            state["seen"] = len(answers)
            if stop is not None and fresh:
                try:
                    enough = bool(stop(fresh))
                except Exception:  # noqa: BLE001 — a check that fails just doesn't end the scrolling early
                    enough = False
                if enough:
                    self._log("   the page has reached posts that are already here — no need to scroll further")
                    finish()
                    return
            state["height"] = st.get("height")
            state["idle"] = 0 if grew else state["idle"] + 1
            if state["idle"] >= patience:                    # the end of the page: nothing more loads
                finish()
                return
            self._say(f"Reading the page… {len(answers)} answer(s) so far")
            QTimer.singleShot(1300, tick)

        def tick() -> None:
            if not state["done"]:
                page.runJavaScript(fanfix.DRAIN_JS, 0, drained)

        def loaded(_ok: bool) -> None:
            try:
                page.loadFinished.disconnect(loaded)
            except (RuntimeError, TypeError):
                pass
            if press:
                js = ("(function(){var re=new RegExp(%s,'i');var b=[].slice.call(document.querySelectorAll("
                      "'button,[role=button],div[role=button],[role=tab]')).find(function(e){"
                      "return re.test(e.innerText||e.getAttribute('aria-label')||'');});"
                      "if(b){b.click();return true;}return false;})()") % json.dumps(press)
                QTimer.singleShot(2000, lambda: page.runJavaScript(js, 0, lambda _r: QTimer.singleShot(2000, tick)))
                return
            QTimer.singleShot(1500, tick)

        self._log(f"   opening {url.split('#' + WATCH_MARK, 1)[0]}")
        page.loadFinished.connect(loaded)
        page.load(QUrl(url))

    def _call(self, start_js: str, result_js: str, done, page: QWebEnginePage | None = None, raw: bool = False) -> None:
        """Runs `start_js` (a fetch) on the page (the hidden one by default) and polls `result_js` until it
        answers. `raw`: the answer's JSON text is handed on as it is, to be decoded elsewhere."""
        began = time.monotonic()
        page = page or self.api

        def poll() -> None:
            page.runJavaScript(result_js, 0, got)

        def got(answer) -> None:
            if answer:
                if raw:
                    done(answer)
                    return
                try:
                    r = json.loads(answer) if isinstance(answer, str) else {}
                except ValueError:
                    r = {}
                done(r if isinstance(r, dict) else {})
                return
            if time.monotonic() - began > CALL_TIMEOUT:
                done(json.dumps({"status": 0, "body": "no answer"}) if raw else {"status": 0, "body": "no answer"})
                return
            # asked again soon: checking the page is local and cheap, and every moment between an answer
            # arriving and the next step was dead time on every one of thousands of reads
            QTimer.singleShot(40 if time.monotonic() - began < 5 else 150, poll)

        page.runJavaScript(start_js, 0, lambda _ok: QTimer.singleShot(20, poll))

    def _profile(self, value) -> None:
        if self.kind == "instagram":
            p: ig.Profile = value
            name = p.full_name or (str(self.record.get("full_name") or "") if self.record is not None else "")
            info = dict(handle=p.handle, full_name=name)
            if p.user_id:                               # never an empty number over one the record has
                info["user_id"] = p.user_id
            again = bool(self.info)                     # told again once its posts said more (a name, its number)
            self.private = p.private
            if info == self.info:
                return
            self.info = info
            if p.posts:
                self._log(f"@{p.handle} — {p.full_name or 'no name'}, {p.posts} posts"
                          + (" (private)" if p.private else ""))
            elif not again or p.user_id:                # only the number is known (the record's, or the page's)
                self._log(f"@{p.handle}" + (f" — {name}" if name else "")
                          + (f" (account {p.user_id})" if p.user_id else ""))
        else:
            p, folder = value
            self.info = dict(profile_name=p.name, profile_id=p.id, profile_url=p.url)
            self.private = True
            self._log(f"{p.name} (id {p.id})")
        self.setWindowTitle(f"{self.k['name']} — {self.info.get('handle') or self.info.get('profile_name')}")

    # ------------------------------------------------------------------ downloads
    def _tries(self, url: str = "") -> list[dict[str, str]]:
        """The headers to try for a file: logged out, then — only when the file is on the site's own host —
        with the session. The session's cookies never go to another host (a CDN's files are signed addresses
        and a browser wouldn't send them there either)."""
        anon = social.headers(self.k["referer"], ua=self.ua)
        host = (urlsplit(url).hostname or "").lower()
        own = host == self.k["domain"] or host.endswith("." + self.k["domain"])
        cookie = self.cookie_header() if own else ""
        return [anon, social.headers(self.k["referer"], cookie, self.ua)] if cookie else [anon]

    def _queue(self, item: social.Item) -> None:
        self.queued += 1
        self.key_left[item.key] = self.key_left.get(item.key, 0) + 1
        self.bar.setRange(0, self.queued)
        fut = self.pool.submit(social.settle, item, self._tries(item.url), self.opts, self.exif, self.engine, self.heavy)
        self.futures.append(fut)
        fut.add_done_callback(lambda f: self.bridge.call.emit(self._settled, f))

    def _settled(self, fut) -> None:
        s: social.Settled | None = None
        if not fut.cancelled():                        # a cancelled one is left for the next run (Stop)
            try:
                s = fut.result()
            except Exception as e:  # noqa: BLE001
                self.failed += 1
                self._log(f"   FAILED: {type(e).__name__}: {e}")
        if s is not None:
            self.key_left[s.item.key] = self.key_left.get(s.item.key, 1) - 1
            if s.path:
                if s.present:
                    self.present += 1
                else:
                    self.written.append(s.path)
                    if s.item.video:
                        self.videos += 1
                    else:
                        self.photos += 1
                    if s.upscaled:
                        self.to_upscale_tag.append(s.path)
                    if s.item.exclusive:
                        self.exclusive_n += 1
                    if s.small:
                        self.small_n += 1
                    if not s.item.date:
                        self.undated += 1
                self.to_tag.append(s.path)
                if s.item.exclusive:
                    self.to_exclusive_tag.append(s.path)
                self.done_keys.add(s.item.key)
            else:
                self.failed += 1
                self.failed_keys.add(s.item.key)
                self._log(f"   couldn't download {s.item.filename}: {s.why}")
        self.settled_n += 1
        self.bar.setValue(self.settled_n)
        self._say(f"Downloaded {len(self.written)} of {self.queued} found" +
                  (f" · {self.failed} failed" if self.failed else "") +
                  ("" if self.crawl_done else " · still looking…"))
        if len(self.to_tag) >= SAVE_EVERY or (self.to_tag and time.monotonic() - self.last_save >= SAVE_SECONDS):
            self._save()
        if self.crawl_done and self.settled_n >= self.queued:
            self._finish()

    def _save(self) -> None:
        began = time.monotonic()
        try:
            self._save_now()
        finally:
            took = time.monotonic() - began
            if took > 1.0:
                self._log(f"   (saving the tags and the record took {took:.1f} s)")

    def _save_now(self) -> None:
        """The record and the tags, so far."""
        self.last_save = time.monotonic()
        if self.tags is not None and (self.to_tag or self.retag_pending):
            wanted: dict[str, list[str]] = {p: list(t) for p, t in self.retag_pending.items()}
            for p in self.to_tag:
                wanted.setdefault(p, []).append(self.mod.TAG)
            for p in self.to_upscale_tag:
                wanted.setdefault(p, []).append(social.UPSCALED_TAG)
            for p in self.to_exclusive_tag:
                wanted.setdefault(p, []).append(social.EXCLUSIVE_TAG)
            try:
                self.tags.add_each(wanted)                 # one write of the tag table, however many tags
            except OSError as e:
                self._log(f"Couldn't save the tags: {e}")
        self.to_tag, self.to_upscale_tag, self.to_exclusive_tag = [], [], []
        self.retag_pending = {}
        if self.record is not None and (self.done_keys or self.info):
            # A post is done once every file of it is in (a carousel's last item may still be downloading).
            done = {k for k in self.done_keys if self.key_left.get(k, 0) <= 0} - self.failed_keys
            try:
                self.record.save(done, self.photos - self._saved_counts[0],
                                 self.videos - self._saved_counts[1],
                                 stamp=not getattr(getattr(self, "opts", None), "stories_only", False), **self.info)
                self._saved_counts = (self.photos, self.videos)
            except OSError as e:
                self._log(f"Couldn't save the record: {e}")

    def _tag_existing(self, paths: list[str], tags: list[str]) -> None:
        """Files downloaded on an earlier run that turn out to be subscriber-only: tagged with the next save
        (`_save`). Each used to be a write of the drive's whole tag table on the window's thread, there and then —
        a run meeting hundreds of earlier downloads stalled the window seconds at a time (Nov 17)."""
        fresh = [p for p in paths if p not in self.retagged and os.path.isfile(p)]
        if not fresh or self.tags is None:
            return
        for p in fresh:
            self.retag_pending.setdefault(p, [])
            self.retag_pending[p] += [t for t in tags if t not in self.retag_pending[p]]
        self.retagged.update(fresh)
        if time.monotonic() - self.last_save >= SAVE_SECONDS:
            self._save()

    def _crawled(self, error, outcome) -> None:
        self.crawl_done = True
        if error is not None:
            self._log(f"Stopped: {type(error).__name__}: {error}")
            import traceback                            # where it happened, for the log kept on this Mac
            for line in "".join(traceback.format_exception(type(error), error, error.__traceback__)).splitlines():
                self._log_file("    " + line)
            self._log(f"   (the details are in {app_identity.logs() / (self.kind + '-downloads.log')})")
        self.outcome = outcome
        if outcome is not None and outcome.problem:
            self._log(outcome.problem)
        self._after_crawl()

    def _after_crawl(self) -> None:
        if self.settled_n >= self.queued:
            self._finish()
        else:
            self._say(f"Found everything — {self.queued - self.settled_n} file(s) still downloading…")

    def _finish(self, problem: str = "") -> None:
        if not self.running:
            return
        self.running = False
        if getattr(self, "runner", None) is not None:
            self.runner.close()
        if getattr(self, "beat", None) is not None:
            self.beat.stop()
        if getattr(self, "pool", None):
            self.pool.shutdown(wait=False, cancel_futures=True)
        outcome = getattr(self, "outcome", None)
        if self.kind == "facebook" and self.record is not None:
            self.info["walked"] = self._walked(outcome)
            self.info["albums"] = self._album_ends(outcome)
            if getattr(outcome, "hub", ""):              # subscriber-only content: there, or looked for and not
                self.info["hub"] = {"state": outcome.hub, "at": int(time.time())}
        self._save()
        if self.exif is not None:
            self.exif.close()
        name = self.info.get("handle") and f"@{self.info['handle']}" or self.info.get("profile_name") or self.field.text()
        if problem:
            line = problem
        elif outcome is not None and outcome.profile is None:
            line = outcome.problem or f"Couldn’t open {name}."
        elif not self.written:
            line = (outcome.problem if outcome is not None and outcome.problem else f"{name}: nothing new.")
        else:
            line = f"{name}: downloaded {self.photos} photo{'s' if self.photos != 1 else ''} and {self.videos} " \
                   f"video{'s' if self.videos != 1 else ''}" + (f" · {self.failed} couldn't be" if self.failed else "") + "."
            if self.exclusive_n:
                line += f" {self.exclusive_n} of them subscriber-only (tagged “{social.EXCLUSIVE_TAG}”)."
            if self.small_n:
                line += f" {self.small_n} small photo{'s' if self.small_n != 1 else ''} (under 200 KB) upscaled 2×."
            if self.undated:
                line += (f" {self.undated} had no upload date on {self.k['name']}'s page — "
                         f"{'they keep' if self.undated != 1 else 'it keeps'} the download date.")
        reads = getattr(outcome, "reads", 0) if outcome is not None else 0
        if reads and getattr(self, "started", 0):
            mins = (time.monotonic() - self.started) / 60
            self._log(f"   {reads:,} Facebook pages read in {mins:.0f} min" if mins >= 1 else
                      f"   {reads:,} Facebook pages read")
        if self.retagged:
            line += f" {len(self.retagged)} earlier download{'s' if len(self.retagged) != 1 else ''} tagged " \
                    f"“{social.EXCLUSIVE_TAG}” (subscriber-only)."
        self._log(line)
        self._flush_log()
        self._say(line)
        for w in (self.go_btn, self.tagged, self.stories, self.stories_only, self.excl, self.photos_2x, self.videos_1080,
                  self.field):
            w.setEnabled(True)
        self._stories_only_shown()
        self.only_excl.setEnabled(self.excl.isChecked())
        self.full.setEnabled(not self.only_excl.isChecked())
        if self.kind == "facebook":
            self.view.load(QUrl(self.k["home"]))         # the browser back for the person (it was blank for the run)
        self.ai.setEnabled(self._ai_usable())
        self.stop_btn.setEnabled(False)
        self.bar.setVisible(False)
        if self.record is not None and self.record.exists:
            self.go_btn.setText("Get New Stories" if self.kind == "instagram" and self.stories_only.isChecked()
                                else "Get New Posts")
        self.finished.emit(str(self.dest or self.person), list(self.written))


def main() -> None:
    if len(sys.argv) < 3 or sys.argv[1] not in KINDS:
        sys.exit("usage: social_downloader.py instagram|facebook <folder> [handle or link]")
    app = QApplication(sys.argv[:1])
    win = SocialWindow(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "")
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
