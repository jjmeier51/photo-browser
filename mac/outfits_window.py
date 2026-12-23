"""The Identify Outfits window (right-click the Taylor Swift folder ▸ Identify Outfits…; the engine and its notes
are `outfits.py`).

**Find** looks at every photo and video under the folder (the picture model is downloaded to this Mac the first
time — 345 MB) and lists what shows one of the tour bodysuits, most likely first. On the left, each outfit with how
many are Sure, Likely and To Check; choose one for its photos. A photo shows large with the body it was read from
boxed, and why. **The person's word decides**: **Yes** (Y) or **No** (N), for one photo or every one selected
(click, ⇧-click, ⌘-click, ⌘A); U takes an answer back. **Tag** puts the outfit's tags on every photo that is Sure or
confirmed (and, if ticked, the Likely ones not answered), and takes the outfit's own tag off any turned down; one ⌘Z
in the main window takes all of it back.

**Look at: Photos and Videos / Photos Only / Videos Only** (a video is four frames — several photos' worth — so
Photos Only is the quick way in). While it looks the status says how far it is, how fast, and about how long is
left; when it's done, how many a second and on what (the processor, or the Mac's graphics chip). A look that's
stopped, or run again, reads nothing it has read before (`outfits.Kept`).

**Leave Out…** (`outfits_leave.py`, `outfits.LeaveOut`, kept by folder on the Mac): subfolders a Find doesn't go
into, single videos, videos longer than so many minutes (a concert film is four frames of nothing in particular),
and videos dated outside a span of days. Also from a right-click on a result: Leave This Video / Its Folder Out
of Finds. What's left out comes off the list at once and is said in the status after a Find.

**What's tagged already isn't gone through again**: a file that carries an outfit's own tag ("Lover Bodysuit", …,
"Reputation Tour") is left out of a Find — not read at all — unless **Already tagged too** is ticked; the status
says how many were left out. Read from the real tags as Find starts (`outfits.settled`), so an Undo of the tagging
brings them back. One turned down for the outfit it's tagged as is not left out, and its tag comes off at the next
Tag whether or not that Find listed it (`to_untag` goes by the answers kept).

Every answer is also a lesson (`outfits.Learnt`): **Find** again and the confirmed photos count as references for
their outfit, the turned-down ones as "not it" — a second look is quick, the photos' features are kept. Answers
are kept by folder on the Mac (`jersey.Decisions`), so closing the window loses nothing.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from PySide6.QtCore import QObject, QSize, Qt, Signal  # noqa: E402
from PySide6.QtGui import QColor, QIcon, QImage, QKeySequence, QPainter, QPen, QPixmap, QShortcut  # noqa: E402
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QLabel, QListView,  # noqa: E402
                               QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QProgressBar, QPushButton,
                               QSplitter, QVBoxLayout, QWidget)

import app_identity  # noqa: E402
import jersey  # noqa: E402
import outfits  # noqa: E402

TILE = 150
MOST = 1500                 # tiles shown at once (Tag still covers everything)
PATH = Qt.ItemDataRole.UserRole
BAND_COLOURS = {"sure": "#30D158", "likely": "#FFD60A", "check": "#FF9F0A"}
KINDS = [("both", "Photos and Videos"), ("photos", "Photos Only"), ("videos", "Videos Only")]
SHOWS = [("all", "Everything Found"), ("sure", "Sure"), ("likely", "Likely"), ("check", "To Check"),
         ("yes", "Confirmed"), ("no", "Turned Down")]
ALL = "*"


@dataclass
class OutfitHooks:
    retag: Callable[[dict, dict], tuple[int, int]]            # ({tag: [paths]} put on, taken off) → (tagged, untagged), one undo
    carries: Callable[[str, str], bool] | None = None         # (file, tag) → it has that tag now
    view: Callable[[list[str], str], None] | None = None      # open in the viewer: (all, the one)
    taken: Callable[[str], float | None] | None = None        # a file's capture date
    tagged_under: Callable[[str], list] | None = None         # folder → [(file, its tags)] of everything tagged in it


class _Bridge(QObject):
    told = Signal(str, object)


def slot_of(key: str) -> str:
    """An outfit's name in the answers kept by folder (`jersey.Decisions`, beside the jersey numbers')."""
    return f"outfit:{key}"


class OutfitsWindow(QMainWindow):
    def __init__(self, folder: str, hooks: OutfitHooks, parent=None) -> None:
        super().__init__(parent)
        self.folder, self.hooks = folder, hooks
        self.settings = app_identity.settings()
        self.findings: dict[str, outfits.Finding] = {}
        self.answers: dict[str, bool] = {}                    # path → Yes / No (for the outfit found)
        self.items: dict[str, QListWidgetItem] = {}
        self.pictures: dict[str, QImage] = {}
        self.asked: set[str] = set()
        self.decisions = jersey.Decisions()
        self.learnt = outfits.Learnt()
        self._saved: dict[str, dict[str, bool]] = {k: self.decisions.of(folder, slot_of(k)) for k in outfits.KEYS}
        #                                                       outfit → {path: answer}, as kept by folder
        self.kept: outfits.Kept | None = None
        self.left_out = 0                                      # already tagged, so not looked at in the last Find
        self.leave = outfits.leave_out_of(folder)              # folders and videos the person passes over (kept)
        self.passed_over: dict[str, int] = {}                  # videos the last Find passed over: {"long": n, "date": n}
        self._began, self._began_at = 0.0, 0                   # when the look's first count came, and what it was
        self._speed = ""                                       # the engine's own last word on how fast it went
        self.running = False                                   # (MainWindow.busy_windows: Quit asks)
        self.stop_flag = threading.Event()
        self.pool = ThreadPoolExecutor(3, thread_name_prefix="outfit-pictures")
        self.bridge = _Bridge()
        self.bridge.told.connect(self._told)
        self.setWindowTitle(f"Identify Outfits — {os.path.basename(folder.rstrip(os.sep)) or folder}")
        self.resize(1260, 840)
        self._build()
        for key, fn in (("Y", lambda: self.decide(True)), ("N", lambda: self.decide(False)), ("U", lambda: self.decide(None))):
            QShortcut(QKeySequence(key), self, activated=fn)
        self._show_leave()
        self._refresh()

    # ------------------------------------------------------------------ the window
    def _build(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        v = QVBoxLayout(central)
        top = QHBoxLayout()
        self.find_btn = QPushButton("Find")
        self.find_btn.setDefault(True)
        self.find_btn.clicked.connect(self.find)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop)
        self.kinds_box = QComboBox()
        for key, text in KINDS:
            self.kinds_box.addItem(text, key)
        was = "both" if self.settings.value("outfits/videos", True, type=bool) else "photos"     # (the old tick box)
        at = self.kinds_box.findData(str(self.settings.value("outfits/kinds", was)))
        self.kinds_box.setCurrentIndex(max(0, at))
        self.kinds_box.setToolTip("What Find looks at. Four frames of each video are looked at, so a video takes\n"
                                  "several times as long as a photo — Photos Only first is the quick way in.")
        self.status = QLabel("Find looks at every photo and video in this folder for the Lover, Midnights and Reputation "
                             "bodysuits. Nothing is tagged until you say so.")
        self.status.setWordWrap(True)
        top.addWidget(self.find_btn)
        top.addWidget(self.stop_btn)
        self.tagged_box = QCheckBox("Already tagged too")
        self.tagged_box.setToolTip("A photo or video that already carries an outfit's tag is left out of a Find.\n"
                                   "Tick this to go through all of them again.")
        self.leave_btn = QPushButton("Leave Out…")
        self.leave_btn.clicked.connect(self.choose_leave_out)
        top.addWidget(self.kinds_box)
        top.addWidget(self.leave_btn)
        top.addWidget(self.tagged_box)
        top.addWidget(self.status, 1)
        v.addLayout(top)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setMaximumHeight(6)
        self.bar.setVisible(False)
        v.addWidget(self.bar)

        split = QSplitter()
        v.addWidget(split, 1)
        self.rows = QListWidget()
        self.rows.setMinimumWidth(250)
        self.rows.currentRowChanged.connect(lambda _r: self._fill_grid())
        split.addWidget(self.rows)

        mid = QWidget()
        mv = QVBoxLayout(mid)
        mv.setContentsMargins(0, 0, 0, 0)
        self.show_box = QComboBox()
        for key, text in SHOWS:
            self.show_box.addItem(text, key)
        self.show_box.currentIndexChanged.connect(lambda _i: self._fill_grid())
        mv.addWidget(self.show_box)
        self.grid = QListWidget()
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setIconSize(QSize(TILE, TILE))
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.grid.setSpacing(6)
        self.grid.currentItemChanged.connect(lambda item, _old: self._show_item(item))
        self.grid.itemSelectionChanged.connect(self._update_buttons)
        self.grid.itemDoubleClicked.connect(lambda _i: self.open_viewer())
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._grid_menu)
        mv.addWidget(self.grid, 1)
        split.addWidget(mid)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(360, 360)
        rv.addWidget(self.preview, 1)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.RichText)
        rv.addWidget(self.detail)
        answers = QHBoxLayout()
        self.yes_btn = QPushButton("Yes, That's It  (Y)")
        self.yes_btn.clicked.connect(lambda: self.decide(True))
        self.no_btn = QPushButton("No  (N)")
        self.no_btn.clicked.connect(lambda: self.decide(False))
        self.undo_btn = QPushButton("Take Back  (U)")
        self.undo_btn.clicked.connect(lambda: self.decide(None))
        for b in (self.yes_btn, self.no_btn, self.undo_btn):
            answers.addWidget(b)
        rv.addLayout(answers)
        split.addWidget(right)
        split.setSizes([260, 520, 480])

        bottom = QHBoxLayout()
        self.likely_box = QCheckBox("Tag the Likely ones I haven't answered too")
        self.likely_box.setChecked(self.settings.value("outfits/likely", False, type=bool))
        self.likely_box.toggled.connect(lambda _on: self._update_buttons())
        self.forget_btn = QPushButton("Forget What Was Learnt…")
        self.forget_btn.setToolTip("Your answers stop counting as references (the answers themselves are kept)")
        self.forget_btn.clicked.connect(self.forget)
        self.tag_one_btn = QPushButton("Tag")
        self.tag_one_btn.clicked.connect(lambda: self.tag(self.chosen()))
        self.tag_btn = QPushButton("Tag All")
        self.tag_btn.clicked.connect(lambda: self.tag(ALL))
        bottom.addWidget(self.likely_box)
        bottom.addStretch(1)
        bottom.addWidget(self.forget_btn)
        bottom.addWidget(self.tag_one_btn)
        bottom.addWidget(self.tag_btn)
        v.addLayout(bottom)

    # ------------------------------------------------------------------ looking
    def find(self) -> None:
        if self.running:
            return
        self.settings.setValue("outfits/kinds", self.kinds_box.currentData())
        self._began, self._speed = 0.0, ""
        self.running = True
        self.stop_flag.clear()
        self.findings.clear()
        self.items.clear()
        self.grid.clear()
        self.bar.setVisible(True)
        self.bar.setRange(0, 0)
        saved = {k: self.decisions.of(self.folder, slot_of(k)) for k in outfits.KEYS}
        self.answers = {}
        self._saved = saved
        self.left_out = 0
        self.passed_over = {}
        self._refresh()
        threading.Thread(target=self._work, args=(self.kinds_box.currentData(), self._settled(), self.leave), daemon=True,
                         name="outfits").start()

    def _settled(self) -> set[str] | None:
        """The files this Find leaves out: the ones that carry an outfit's tag already (read from the real tags,
        here on the window's thread) — None when "Already tagged too" is ticked."""
        if self.tagged_box.isChecked() or self.hooks.tagged_under is None:
            return None
        turned_down = {k: [p for p, yes in got.items() if yes is False] for k, got in self._saved.items()}
        return outfits.settled(self.hooks.tagged_under(self.folder), turned_down) or None

    def stop(self) -> None:
        self.stop_flag.set()
        self.status.setText("Stopping…")

    def _tell(self, what: str, value=None) -> None:
        self.bridge.told.emit(what, value)

    def _work(self, videos: str, settled: set[str] | None = None, leave: outfits.LeaveOut | None = None) -> None:
        try:
            if not outfits.installed() or not __import__("faces").installed():
                outfits.download(lambda t: self._tell("note", t), self.stop_flag.is_set)
            if self.kept is None:
                self.kept = outfits.Kept()
            refs = outfits.References(self.learnt)
            taken = self.hooks.taken or (lambda _p: None)
            batch: list = []

            def found(f) -> None:
                batch.append(f)
                if len(batch) >= 12:
                    self._tell("found", list(batch))
                    batch.clear()
            skip = (lambda p: outfits.same_file_key(p) in settled) if settled else None
            outfits.scan(self.folder, refs, self.kept, videos, taken=taken, found=found, stop=self.stop_flag.is_set,
                         progress=lambda d, t, n: self._tell("progress", (d, t, n)), note=lambda t: self._tell("note", t),
                         skip=skip, left_out=lambda n: self._tell("left_out", n),
                         leave=leave if leave is not None and leave.any() else None,
                         passed_over=lambda d: self._tell("passed_over", d))
            if batch:
                self._tell("found", list(batch))
            self._tell("done", None)
        except (outfits.Missing, OSError) as e:
            self._tell("done", str(e))
        except Exception as e:  # noqa: BLE001 — said; the window is never left "running"
            self._tell("done", f"{type(e).__name__}: {e}")
        finally:
            outfits.release()

    def _told(self, what: str, value) -> None:
        if what == "note":
            self.status.setText(str(value))
            if str(value).startswith("Looked at"):
                self._speed = str(value)                         # "Looked at 1,240 files in 96 s (12.9 a second, on …)."
        elif what == "progress":
            done, total, n = value
            self.bar.setRange(0, max(total, 1))
            self.bar.setValue(done)
            self.status.setText(f"Looked at {done:,} of {total:,} — {n:,} found so far…" + self._time_left(done, total))
        elif what == "left_out":
            self.left_out = int(value)
        elif what == "passed_over":
            self.passed_over = dict(value)
        elif what == "found":
            for f in value:
                self.findings[f.path] = f
                got = self._saved.get(f.outfit, {}).get(f.path)
                if got is not None:
                    self.answers[f.path] = got
            self._refresh()
        elif what == "picture":
            path, image = value
            self.pictures[path] = image
            item = self.items.get(path)
            if item is not None:
                item.setIcon(QIcon(self._tile(path)))
                if self.grid.currentItem() is item:
                    self._show_item(item)
        elif what == "done":
            self.running = False
            self.bar.setVisible(False)
            n = len(self.findings)
            if value:
                self.status.setText(f"The look stopped: {value}")
            else:
                bands = self._tally().get(ALL, {})
                self.status.setText(
                    (f"Found {n:,}: {bands.get('sure', 0):,} sure, {bands.get('likely', 0):,} likely, "
                     f"{bands.get('check', 0):,} to check. Say Yes or No to the ones it isn't sure of, then Tag."
                     if n else "Nothing new was found." if self.left_out else
                     "None of the bodysuits was found in this folder.")
                    + (f" {self.left_out:,} already tagged {'was' if self.left_out == 1 else 'were'} left out — tick "
                       "“Already tagged too” to go through them again." if self.left_out else "")
                    + self._left_out_words()
                    + (" (stopped early)" if self.stop_flag.is_set() else "")
                    + (f" {self._speed}" if self._speed else "")
                    + (f" {self.learnt.count():,} of your earlier answers counted as references." if self.learnt.count() else ""))
            self._refresh()

    def _left_out_words(self) -> str:
        """" Left out by your choice: 2 folders, 3 videos, 14 videos over 20 min." — "" when nothing was."""
        if not self.leave.any():
            return ""
        parts = []
        if self.leave.folders:
            parts.append(f"{len(self.leave.folders):,} folder{'' if len(self.leave.folders) == 1 else 's'}")
        if self.leave.videos:
            parts.append(f"{len(self.leave.videos):,} video{'' if len(self.leave.videos) == 1 else 's'}")
        if self.passed_over.get("long"):
            n = self.passed_over["long"]
            parts.append(f"{n:,} video{'' if n == 1 else 's'} over {self.leave.longer:g} min")
        if self.passed_over.get("date"):
            n = self.passed_over["date"]
            parts.append(f"{n:,} video{'' if n == 1 else 's'} by date")
        return f" Left out by your choice: {', '.join(parts)}." if parts else ""

    def _show_leave(self) -> None:
        said = self.leave.summary()
        self.leave_btn.setText("Leave Out… ✓" if said else "Leave Out…")
        self.leave_btn.setToolTip(("Left out of a Find: " + said + ".\n" if said else "")
                                  + "Subfolders and videos a Find passes over — single ones, long ones, or by date.")

    def choose_leave_out(self) -> None:
        if self.running:
            return
        import outfits_leave
        dialog = outfits_leave.LeaveOutDialog(self.folder, self.leave, self.hooks.taken, self)
        if dialog.exec() == dialog.DialogCode.Accepted:
            self._set_leave(dialog.rules())

    def _set_leave(self, rules: outfits.LeaveOut) -> None:
        """The choices kept, and what's now left out taken off the list (the next Find won't bring it back)."""
        self.leave = rules
        outfits.keep_leave_out(self.folder, rules)
        self._show_leave()
        gone = [p for p in self.findings if self._left_out_now(p)]
        for p in gone:
            self.findings.pop(p, None)
        if gone:
            self._refresh()
        self.status.setText(("Left out of the next Find: " + rules.summary() + "." if rules.any()
                             else "Nothing is left out: a Find looks at everything.")
                            + (f" {len(gone):,} taken off this list." if gone else ""))

    def _left_out_now(self, path: str) -> bool:
        """Is this file one the choices name outright — in a folder left out, or a video left out? (Length and
        date are the next Find's to work out.)"""
        rel = outfits.rel_key(path, self.folder)
        return rel in self.leave.videos or any(rel.startswith(f + "/") for f in self.leave.folders)

    def _grid_menu(self, pos) -> None:
        item = self.grid.itemAt(pos)
        f = self.findings.get(item.data(PATH)) if item is not None else None
        if f is None or self.running:
            return
        from PySide6.QtWidgets import QMenu
        chosen = [x.path for x in self.picked()] if item.isSelected() else [f.path]
        videos = [p for p in chosen if os.path.splitext(p)[1].lower() in outfits.VIDEO_EXTS]
        parent = outfits.rel_key(os.path.dirname(f.path), self.folder)
        menu = QMenu(self)
        one = menu.addAction(f"Leave {'This Video' if len(videos) == 1 else f'These {len(videos):,} Videos'} Out of Finds")
        one.setEnabled(bool(videos))
        its = menu.addAction(f"Leave Its Folder Out of Finds — “{os.path.basename(os.path.dirname(f.path))}”")
        its.setEnabled(parent not in (".", ""))
        menu.addSeparator()
        more = menu.addAction("Leave Out…")
        got = menu.exec(self.grid.viewport().mapToGlobal(pos))
        if got is one:
            self.leave_out_videos(videos)
        elif got is its:
            self.leave_out_folder(parent)
        elif got is more:
            self.choose_leave_out()

    def leave_out_videos(self, paths: list[str]) -> None:
        rules = outfits.LeaveOut(**{**self.leave.__dict__, "videos": sorted(
            set(self.leave.videos) | {outfits.rel_key(p, self.folder) for p in paths})})
        self._set_leave(rules)

    def leave_out_folder(self, rel: str) -> None:
        self._set_leave(outfits.LeaveOut(**{**self.leave.__dict__, "folders": sorted(set(self.leave.folders) | {rel})}))

    def _time_left(self, done: int, total: int) -> str:
        """" About 12 min left (9 a second)." — from how the look has gone so far; nothing in its first moments."""
        now = time.monotonic()
        if not self._began:
            self._began, self._began_at = now, done
            return ""
        took, went = now - self._began, done - self._began_at
        if took < 8 or went < 20 or done >= total:
            return ""
        rate = went / took
        left = (total - done) / rate
        say = f"{left / 3600:.1f} hours" if left >= 5400 else f"{max(1, round(left / 60)):,} min" if left >= 90 else "under 2 min"
        return f" About {say} left ({rate:.1f} a second)." if rate < 10 else f" About {say} left ({rate:.0f} a second)."

    # ------------------------------------------------------------------ the lists
    def _state(self, f: outfits.Finding) -> str:
        a = self.answers.get(f.path)
        return "yes" if a is True else "no" if a is False else f.band

    def _tally(self) -> dict:
        out: dict[str, dict[str, int]] = {ALL: {}}
        for f in self.findings.values():
            s = self._state(f)
            for key in (ALL, f.outfit):
                slot = out.setdefault(key, {})
                slot[s] = slot.get(s, 0) + 1
        return out

    def _refresh(self) -> None:
        tally = self._tally()
        current = self.chosen()
        self.rows.blockSignals(True)
        self.rows.clear()
        for key, name in [(ALL, "All Outfits")] + [(o.key, o.name) for o in outfits.OUTFITS]:
            t = tally.get(key, {})
            parts = [f"{t[s]:,} {word}" for s, word in (("sure", "sure"), ("likely", "likely"), ("check", "to check"),
                                                       ("yes", "confirmed"), ("no", "turned down")) if t.get(s)]
            item = QListWidgetItem(name + ("\n" + " · ".join(parts) if parts else "\nnone found" if self.findings else ""))
            item.setData(PATH, key)
            if key != ALL:
                item.setToolTip("Tags: " + ", ".join(outfits.BY_KEY[key].tags))
            self.rows.addItem(item)
            if key == current:
                self.rows.setCurrentItem(item)
        if self.rows.currentRow() < 0:
            self.rows.setCurrentRow(0)
        self.rows.blockSignals(False)
        self._fill_grid()

    def chosen(self) -> str:
        item = self.rows.currentItem() if hasattr(self, "rows") else None
        return item.data(PATH) if item is not None else ALL

    def _shown(self, f: outfits.Finding) -> bool:
        if self.chosen() not in (ALL, f.outfit):
            return False
        key = self.show_box.currentData()
        return key == "all" or key == self._state(f)

    def _fill_grid(self) -> None:
        keep = self.grid.currentItem().data(PATH) if self.grid.currentItem() is not None else None
        picked = {i.data(PATH) for i in self.grid.selectedItems()}
        self.grid.blockSignals(True)
        self.grid.clear()
        self.items.clear()
        shown = sorted((f for f in self.findings.values() if self._shown(f)), key=lambda f: -f.score)
        for f in shown[:MOST]:
            item = QListWidgetItem()
            item.setData(PATH, f.path)
            item.setSizeHint(QSize(TILE + 16, TILE + 40))
            self._label(item, f)
            self.grid.addItem(item)
            self.items[f.path] = item
            if f.path in picked:
                item.setSelected(True)
            if f.path == keep:
                self.grid.setCurrentItem(item)
            if f.path not in self.pictures and f.path not in self.asked:
                self.asked.add(f.path)
                self.pool.submit(self._make_picture, f.path)
        self.grid.blockSignals(False)
        if self.grid.currentItem() is None and self.grid.count():
            self.grid.setCurrentRow(0)
        self._show_item(self.grid.currentItem())

    def _label(self, item: QListWidgetItem, f: outfits.Finding) -> None:
        mark = {"yes": "✓ ", "no": "✗ "}.get(self._state(f), "")
        item.setText(f"{mark}{f.score:.0%} · {os.path.basename(f.path)}")
        item.setToolTip(f"{f.path}\n{outfits.BY_KEY[f.outfit].name}\n{f.why}")
        item.setIcon(QIcon(self._tile(f.path)))

    def _make_picture(self, path: str) -> None:
        try:
            if os.path.splitext(path)[1].lower() in outfits.VIDEO_EXTS:
                import frame_export
                import media_info
                im = frame_export.frame_image(path, (media_info.video_duration(path) or 0) / 2)
                if im is None:
                    raise OSError("no frame")
                im.thumbnail((1200, 1200))
            else:
                im = outfits.open_upright(path)
                im.thumbnail((1200, 1200))
            image = QImage(im.tobytes("raw", "RGB"), im.width, im.height, im.width * 3, QImage.Format.Format_RGB888).copy()
        except Exception:  # noqa: BLE001
            image = QImage()
        self._tell("picture", (path, image))

    def _tile(self, path: str) -> QPixmap:
        image = self.pictures.get(path)
        f = self.findings.get(path)
        pm = QPixmap(TILE, TILE)
        pm.fill(QColor(0, 0, 0, 0))
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if image is not None and not image.isNull():
            pic = QPixmap.fromImage(image).scaled(TILE, TILE, Qt.AspectRatioMode.KeepAspectRatio,
                                                  Qt.TransformationMode.SmoothTransformation)
            p.drawPixmap((TILE - pic.width()) // 2, (TILE - pic.height()) // 2, pic)
        if f is not None:
            state = self._state(f)
            colour = QColor({"yes": "#30D158", "no": "#FF453A"}.get(state, BAND_COLOURS.get(f.band, "#8E8E93")))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(colour)
            p.drawRoundedRect(4, 4, 46, 20, 10, 10)
            p.setPen(QColor("black"))
            p.drawText(4, 4, 46, 20, Qt.AlignmentFlag.AlignCenter, "✓" if state == "yes" else "✗" if state == "no" else f"{f.score:.0%}")
            if f.video:
                p.setBrush(QColor(0, 0, 0, 150))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(TILE - 30, 4, 26, 20, 6, 6)
                p.setPen(QColor("white"))
                p.drawText(TILE - 30, 4, 26, 20, Qt.AlignmentFlag.AlignCenter, "▶")
        p.end()
        return pm

    # ------------------------------------------------------------------ one photo
    def current(self) -> outfits.Finding | None:
        item = self.grid.currentItem()
        return self.findings.get(item.data(PATH)) if item is not None else None

    def _show_item(self, item: QListWidgetItem | None) -> None:
        f = self.findings.get(item.data(PATH)) if item is not None else None
        self._update_buttons()
        if f is None:
            self.preview.clear()
            self.detail.setText("")
            return
        image = self.pictures.get(f.path)
        if image is not None and not image.isNull():
            pm = QPixmap.fromImage(image)
            if f.box and not f.video:
                p = QPainter(pm)
                p.setPen(QPen(QColor("#FFD60A"), max(3, pm.width() // 250)))
                x0, y0, x1, y1 = f.box
                p.drawRect(int(x0 * pm.width()), int(y0 * pm.height()), int((x1 - x0) * pm.width()), int((y1 - y0) * pm.height()))
                p.end()
            self.preview.setPixmap(pm.scaled(self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation))
        else:
            self.preview.setText("Loading…")
        o = outfits.BY_KEY[f.outfit]
        state = self._state(f)
        answer = {"yes": "You said yes.", "no": "You said no."}.get(state, "")
        self.detail.setText(f"<b>{os.path.basename(f.path)}</b> — {o.name}, {f.score:.0%} ({f.band.title()}). {answer}"
                            f"<br>{f.why}<br>Tags it would get: {', '.join(o.tags)}")

    def picked(self) -> list[outfits.Finding]:
        got = [self.findings[i.data(PATH)] for i in self.grid.selectedItems() if i.data(PATH) in self.findings]
        cur = self.current()
        return got or ([cur] if cur is not None else [])

    def decide(self, value: bool | None) -> None:
        chosen = self.picked()
        if not chosen:
            return
        by_slot: dict[str, dict[str, bool | None]] = {}
        for f in chosen:
            if value is None:
                self.answers.pop(f.path, None)
            else:
                self.answers[f.path] = value
            by_slot.setdefault(slot_of(f.outfit), {})[f.path] = value
            feats = self.kept.get(f.path) if self.kept is not None else None
            self.learnt.put(f.path, f.outfit, value, feats or [])
            self._saved.setdefault(f.outfit, {})
            if value is None:
                self._saved[f.outfit].pop(f.path, None)
            else:
                self._saved[f.outfit][f.path] = value
        self.decisions.put_many(self.folder, by_slot)
        self.learnt.save()
        single = len(chosen) == 1
        row = self.grid.currentRow()
        for f in chosen:
            item = self.items.get(f.path)
            if item is not None:
                self._label(item, f)
        if single and value is not None and row + 1 < self.grid.count():
            self.grid.setCurrentRow(row + 1)                 # on to the next, as in Identify Players
            self.grid.clearSelection()
            self.grid.currentItem().setSelected(True)
        self._refresh_counts()

    def _refresh_counts(self) -> None:
        tally = self._tally()
        for i in range(self.rows.count()):
            item = self.rows.item(i)
            key = item.data(PATH)
            t = tally.get(key, {})
            name = "All Outfits" if key == ALL else outfits.BY_KEY[key].name
            parts = [f"{t[s]:,} {word}" for s, word in (("sure", "sure"), ("likely", "likely"), ("check", "to check"),
                                                       ("yes", "confirmed"), ("no", "turned down")) if t.get(s)]
            item.setText(name + ("\n" + " · ".join(parts) if parts else "\nnone found"))
        self._show_item(self.grid.currentItem())

    def open_viewer(self) -> None:
        f = self.current()
        if f is not None and self.hooks.view is not None:
            self.hooks.view([self.grid.item(i).data(PATH) for i in range(self.grid.count())], f.path)

    # ------------------------------------------------------------------ tagging
    def to_tag(self, key: str = ALL) -> dict[str, list[str]]:
        """{tag: [files]} — every file that is Sure or confirmed (and Likely, if ticked), never one turned down."""
        likely = self.likely_box.isChecked()
        out: dict[str, list[str]] = {}
        for f in self.findings.values():
            if key not in (ALL, f.outfit):
                continue
            state = self._state(f)
            if state in ("yes", "sure") or (likely and state == "likely"):
                for tag in outfits.BY_KEY[f.outfit].tags:
                    out.setdefault(tag, []).append(f.path)
        return out

    def to_untag(self, key: str = ALL) -> dict[str, list[str]]:
        """{tag: [files]} — the outfit's own tag off the files turned down that carry it (a tour's tag is left:
        the photo may well be from that tour). By the answers kept, not by what this Find listed: a photo turned
        down is learnt from and may not be found again, and its tag must still come off."""
        out: dict[str, list[str]] = {}
        carries = self.hooks.carries
        for k, got in self._saved.items():
            tags = outfits.BY_KEY[k].tags if k in outfits.BY_KEY else ()
            if key not in (ALL, k) or len(tags) < 2:
                continue
            for path, yes in got.items():
                if yes is False and (carries(path, tags[0]) if carries is not None else path in self.findings):
                    out.setdefault(tags[0], []).append(path)
        return out

    def _update_buttons(self) -> None:
        idle = not self.running
        self.find_btn.setEnabled(idle)
        self.find_btn.setText("Find Again" if self.findings and idle else "Find")
        self.stop_btn.setVisible(self.running)
        self.kinds_box.setEnabled(idle)
        self.leave_btn.setEnabled(idle)
        self.tagged_box.setEnabled(idle)
        n = len(self.picked())
        some = n > 0
        for b in (self.yes_btn, self.no_btn, self.undo_btn):
            b.setEnabled(some)
        self.yes_btn.setText(f"Yes, These {n:,}  (Y)" if n > 1 else "Yes, That's It  (Y)")
        self.no_btn.setText(f"No, None of These {n:,}  (N)" if n > 1 else "No  (N)")
        key = self.chosen()
        every = len({p for paths in self.to_tag(ALL).values() for p in paths})
        self.tag_btn.setText(f"Tag All {every:,}" if every else "Tag All")
        self.tag_btn.setEnabled(idle and bool(every or self.to_untag(ALL)))
        if key == ALL:
            self.tag_one_btn.setVisible(False)
        else:
            mine = len({p for paths in self.to_tag(key).values() for p in paths})
            self.tag_one_btn.setVisible(True)
            self.tag_one_btn.setText(f"Tag {mine:,} as {outfits.BY_KEY[key].name}" if mine else f"Tag {outfits.BY_KEY[key].name}")
            self.tag_one_btn.setEnabled(idle and bool(mine or self.to_untag(key)))
        self.forget_btn.setEnabled(idle and self.learnt.count() > 0)

    def tag(self, key: str) -> None:
        if self.running:
            return
        self.settings.setValue("outfits/likely", self.likely_box.isChecked())
        add, remove = self.to_tag(key), self.to_untag(key)
        if not add and not remove:
            return
        files = len({p for paths in add.values() for p in paths})
        tagged, untagged = self.hooks.retag(add, remove)
        self.status.setText((f"Tagged {files:,} photo{'s' if files != 1 else ''} and video{'s' if files != 1 else ''} "
                             f"({tagged:,} tags put on)" if tagged else
                             f"All {files:,} had their tags already" if files else "Nothing to tag")
                            + (f"; took a tag off {untagged:,} turned down" if untagged else "")
                            + ". Undo in the main window takes it back."
                            + (" The tagged ones are left out of the next Find." if tagged or files else ""))

    def forget(self) -> None:
        n = self.learnt.count()
        if QMessageBox.question(self, "Identify Outfits", f"Stop counting your {n:,} answers as references? The answers "
                                "themselves are kept; the next Find goes by the built-in references only.") \
                != QMessageBox.StandardButton.Yes:
            return
        self.learnt.forget()
        self._update_buttons()

    def closeEvent(self, e) -> None:  # noqa: N802
        self.stop_flag.set()
        self.pool.shutdown(wait=False, cancel_futures=True)
        if self.kept is not None:
            self.kept.flush()
        super().closeEvent(e)
