"""The Identify Players window (right-click a folder ▸ Identify Players…; the engine and its notes are `players.py`).

**Find** goes through the album: captions and dates, then the faces (the roster photos are fetched to this Mac the
first time, and the album's own captioned photos teach it more), then the numbers on the jerseys. On the left,
every player found with how many photos are Sure, Likely and To Check; choose one for her photos, most likely
first. A photo shows large with her face (or number) boxed and why she was found. The ones **To Check** need the
person's word — **Yes, it's her** (Y) or **No** (N). **Tag** then puts each player's tag — her first name, lower
case ("harper", "bergen"), or her whole name — on every photo of hers that's Sure, Likely or confirmed; one ⌘Z in
the main window takes all of it back. **Save Report…** writes every finding as a CSV.
"""

from __future__ import annotations

import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal  # noqa: E402
from PySide6.QtGui import QColor, QIcon, QImage, QKeySequence, QPainter, QPen, QPixmap, QShortcut  # noqa: E402
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QListView, QListWidget,  # noqa: E402
                               QListWidgetItem, QMainWindow, QMessageBox, QProgressBar, QPushButton, QSplitter,
                               QVBoxLayout, QWidget)

import app_identity  # noqa: E402
import jersey  # noqa: E402
import players  # noqa: E402

TILE = 150
MOST = 1500                 # tiles shown at once (the report and Tag still cover everything)
KEY = Qt.ItemDataRole.UserRole
BAND_COLOURS = {"sure": "#30D158", "likely": "#FFD60A", "check": "#FF9F0A"}
SHOWS = [("all", "Everything Found"), ("sure", "Sure"), ("likely", "Likely"), ("check", "To Check"),
         ("yes", "Confirmed"), ("no", "Turned Down")]
EVERYONE = "*"


@dataclass
class PlayersHooks:
    tag_many: Callable[[dict], int]                       # {tag: [paths]} → photos tagged (one undo step)
    view: Callable[[list[str], str], None] | None = None


class _Bridge(QObject):
    told = Signal(str, object)


class PlayersWindow(QMainWindow):
    def __init__(self, folder: str, hooks: PlayersHooks, parent=None) -> None:
        super().__init__(parent)
        self.folder = folder
        self.hooks = hooks
        self.settings = app_identity.settings()
        self.roster = players.Roster()
        self.found: dict[tuple[str, str], players.Sighting] = {}
        self.small: dict[str, QImage] = {}
        self.asked: set[str] = set()
        self.decisions = jersey.Decisions()
        self._decided: dict[str, dict[str, bool]] = {}
        self.running = False
        self.stop_flag = threading.Event()
        self.pool = ThreadPoolExecutor(3, thread_name_prefix="players-tile")
        self.bridge = _Bridge()
        self.bridge.told.connect(self._told)
        self.dirty = False
        self.tick = QTimer(self)
        self.tick.setInterval(700)
        self.tick.timeout.connect(self._refresh)
        self.setWindowTitle(f"Identify Players — {os.path.basename(folder) or folder}")
        self.resize(1320, 840)
        self._build()
        for key, slot in (("Y", lambda: self.decide(True)), ("N", lambda: self.decide(False))):
            QShortcut(QKeySequence(key), self, activated=slot)
        self._update_buttons()

    # -- the window
    def _build(self) -> None:
        central = QWidget()
        outer = QVBoxLayout(central)
        row = QHBoxLayout()
        years = self.roster.years()
        row.addWidget(QLabel(f"<b>{self.roster.doc.get('team', 'Team')} volleyball</b> — rosters "
                             f"{years[0] if years else ''}–{years[-1] if years else ''}, "
                             f"{len(self.roster.everyone())} players"))
        row.addStretch(1)
        row.addWidget(QLabel("Tag with:"))
        self.style_box = QComboBox()
        self.style_box.addItem("First name — harper", "first")
        self.style_box.addItem("Whole name — Harper Murray", "full")
        self.style_box.setCurrentIndex(1 if self.settings.value("players/style", "first") == "full" else 0)
        self.style_box.currentIndexChanged.connect(lambda _i: self._update_buttons())
        row.addWidget(self.style_box)
        outer.addLayout(row)
        row = QHBoxLayout()
        self.faces_box = QCheckBox("Match faces")
        self.faces_box.setChecked(self.settings.value("players/faces", True, type=bool))
        self.faces_box.setToolTip("Each face against the players' roster photos and the faces the album itself vouches "
                                  "for (a caption that names her, her number on the jersey under the face, your own "
                                  "answers). Done on this Mac; nothing about a face leaves it (the first time, about "
                                  "39 MB of open face models are downloaded)")
        self.numbers_box = QCheckBox("Read jersey numbers")
        self.numbers_box.setChecked(self.settings.value("players/numbers", True, type=bool))
        self.numbers_box.setToolTip("A number read on a jersey is that season's player — the other team wears numbers "
                                    "too, so by itself it's only ever To Check")
        self.inside_box = QCheckBox("Folders inside too")
        self.inside_box.setChecked(self.settings.value("players/inside", True, type=bool))
        self.remember_box = QCheckBox("Remember faces between albums")
        self.remember_box.setChecked(self.settings.value("players/remember", True, type=bool))
        self.remember_box.setToolTip("What the captioned albums teach about each player's face is kept on this Mac and "
                                     "used for the next album — one without captions is matched far better for it")
        for b in (self.faces_box, self.numbers_box, self.inside_box, self.remember_box):
            row.addWidget(b)
        row.addStretch(1)
        self.forget_btn = QPushButton("Forget Learnt Faces…")
        self.forget_btn.setToolTip("Throw away the faces learnt from earlier albums (kept on this Mac only)")
        self.forget_btn.clicked.connect(self.forget_faces)
        row.addWidget(self.forget_btn)
        self.roster_btn = QPushButton("Update Rosters")
        self.roster_btn.setToolTip("Read this season's roster from the team's site again (new players, new numbers)")
        self.roster_btn.clicked.connect(self.update_rosters)
        self.find_btn = QPushButton("Find")
        self.find_btn.setDefault(True)
        self.find_btn.clicked.connect(self.find)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop)
        for b in (self.roster_btn, self.find_btn, self.stop_btn):
            row.addWidget(b)
        outer.addLayout(row)
        self.status = QLabel("Press Find to look through the album.")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.hide()
        outer.addWidget(self.bar)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.people = QListWidget()
        self.people.setMinimumWidth(250)
        self.people.currentItemChanged.connect(lambda _c, _p: self._fill_grid())
        split.addWidget(self.people)
        mid = QWidget()
        mv = QVBoxLayout(mid)
        mv.setContentsMargins(0, 0, 0, 0)
        show_row = QHBoxLayout()
        show_row.addWidget(QLabel("Show:"))
        self.show_box = QComboBox()
        for key, label in SHOWS:
            self.show_box.addItem(label, key)
        self.show_box.currentIndexChanged.connect(lambda _i: self._fill_grid())
        show_row.addWidget(self.show_box)
        self.shown_note = QLabel("")
        show_row.addWidget(self.shown_note)
        show_row.addStretch(1)
        mv.addLayout(show_row)
        self.grid = QListWidget()
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setIconSize(QSize(TILE, TILE))
        self.grid.setGridSize(QSize(TILE + 16, TILE + 44))
        self.grid.setUniformItemSizes(True)
        self.grid.setWordWrap(True)
        self.grid.currentItemChanged.connect(lambda cur, _prev: self._show_item(cur))
        self.grid.itemDoubleClicked.connect(lambda _it: self.open_viewer())
        mv.addWidget(self.grid, 1)
        split.addWidget(mid)
        right = QWidget()
        rv = QVBoxLayout(right)
        self.preview = QLabel("")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(380, 340)
        rv.addWidget(self.preview, 1)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        rv.addWidget(self.detail)
        brow = QHBoxLayout()
        self.yes_btn = QPushButton("Yes  (Y)")
        self.yes_btn.clicked.connect(lambda: self.decide(True))
        self.no_btn = QPushButton("No  (N)")
        self.no_btn.clicked.connect(lambda: self.decide(False))
        self.clear_btn = QPushButton("Clear My Answer")
        self.clear_btn.clicked.connect(lambda: self.decide(None))
        self.open_btn = QPushButton("Open in Viewer")
        self.open_btn.clicked.connect(self.open_viewer)
        for b in (self.yes_btn, self.no_btn, self.clear_btn):
            brow.addWidget(b)
        brow.addStretch(1)
        brow.addWidget(self.open_btn)
        rv.addLayout(brow)
        split.addWidget(right)
        for i, s in enumerate((2, 4, 3)):
            split.setStretchFactor(i, s)
        outer.addWidget(split, 1)

        row = QHBoxLayout()
        self.summary = QLabel("")
        row.addWidget(self.summary, 1)
        self.report_btn = QPushButton("Save Report…")
        self.report_btn.clicked.connect(self.save_report)
        self.tag_btn = QPushButton("Tag")
        self.tag_btn.clicked.connect(self.tag_all)
        row.addWidget(self.report_btn)
        row.addWidget(self.tag_btn)
        outer.addLayout(row)
        self.setCentralWidget(central)

    def tag_style(self) -> str:
        return str(self.style_box.currentData())

    # -- finding
    def _decision(self, path: str, slug: str) -> bool | None:
        if slug not in self._decided:
            self._decided[slug] = self.decisions.of(self.folder, f"player:{slug}")
        return self._decided[slug].get(path)

    def find(self) -> None:
        if self.running:
            return
        for key, value in (("players/faces", self.faces_box.isChecked()), ("players/numbers", self.numbers_box.isChecked()),
                           ("players/inside", self.inside_box.isChecked()), ("players/style", self.tag_style())):
            self.settings.setValue(key, value)
        self.found.clear()
        self._decided.clear()
        self.grid.clear()
        self.people.clear()
        self.preview.clear()
        self.detail.clear()
        self.running = True
        self.stop_flag.clear()
        self.bar.setRange(0, 0)
        self.bar.show()
        self.tick.start()
        self._update_buttons()
        opts = dict(inside=self.inside_box.isChecked(), use_faces=self.faces_box.isChecked(),
                    use_numbers=self.numbers_box.isChecked(), remember=self.remember_box.isChecked())
        self.settings.setValue("players/remember", self.remember_box.isChecked())

        def work() -> None:
            try:
                players.identify(self.folder, self.roster, decided=self._decision, tell=self._tell,
                                 stop=self.stop_flag.is_set, **opts)
                self._tell("end", "")
            except Exception as e:  # noqa: BLE001 — said in the window, not lost on a thread
                self._tell("end", f"{type(e).__name__}: {e}")

        threading.Thread(target=work, name="players", daemon=True).start()

    def stop(self) -> None:
        if self.running:
            self.stop_flag.set()
            self.status.setText("Stopping…")

    def forget_faces(self) -> None:
        n = players.Learnt.count()
        if not n:
            self.status.setText("No faces are kept from earlier albums.")
            return
        if QMessageBox.question(self, "Forget Learnt Faces", f"Throw away the {n:,} faces learnt from earlier albums?\n\n"
                                "The next Find starts again from the roster photos and what the album itself shows. "
                                "Tags already made stay.") == QMessageBox.StandardButton.Yes:
            players.Learnt.forget()
            self.status.setText("Forgotten. Press Find to start again from the roster photos.")

    def update_rosters(self) -> None:
        self.roster_btn.setEnabled(False)
        self.status.setText("Reading this season's roster from the team's site…")

        def work() -> None:
            year, rows, why = players.fetch_season(self.roster.doc, None, self.stop_flag.is_set)
            self._tell("roster", (year, rows, why))

        threading.Thread(target=work, name="players-roster", daemon=True).start()

    def _tell(self, what: str, value=None) -> None:
        try:
            self.bridge.told.emit(what, value)
        except RuntimeError:
            pass

    def _told(self, what: str, value) -> None:
        if what == "note":
            self.status.setText(value)
        elif what == "range":
            self.bar.setRange(0, max(1, int(value)))
            self.bar.setValue(0)
        elif what == "step":
            self.bar.setValue(int(value))
        elif what == "found":
            self.found[value.key] = value
            self.dirty = True
        elif what == "small":
            path, image = value
            self.small[path] = image
            for r in range(self.grid.count()):
                item = self.grid.item(r)
                if item.data(KEY)[0] == path:
                    item.setIcon(QIcon(self._tile(self.found[item.data(KEY)])))
        elif what == "preview":
            key, image = value
            item = self.grid.currentItem()
            if item is not None and item.data(KEY) == key:
                self._draw_preview(self.found[key], image)
        elif what == "roster":
            year, rows, why = value
            self.roster_btn.setEnabled(True)
            if rows:
                self.roster.keep_season(year, rows)
                self.status.setText(f"The {year} roster was read: {len(rows)} players. Press Find to use it.")
            else:
                self.status.setText(f"The roster couldn't be read from the site ({why}) — the one that came with the "
                                    "app is used.")
        elif what == "end":
            self.running = False
            self.bar.hide()
            self.tick.stop()
            self._refresh(force=True)
            n = len({k[0] for k in self.found})
            self.status.setText((f"Stopped early ({value}). " if value else "Stopped. " if self.stop_flag.is_set()
                                 else "Done. ") + f"Players found in {n:,} photos — {self._counts()}.")
            self._update_buttons()

    # -- the lists
    def _counts(self, slug: str = EVERYONE) -> str:
        bands = [s.band for s in self.found.values() if slug == EVERYONE or s.player.slug == slug]
        return f"{bands.count('sure'):,} sure · {bands.count('likely'):,} likely · {bands.count('check'):,} to check"

    def _refresh(self, force: bool = False) -> None:
        if not (self.dirty or force):
            return
        self.dirty = False
        chosen = self.chosen()
        by: dict[str, list[players.Sighting]] = {}
        for s in self.found.values():
            if s.band or s.decision is not None:
                by.setdefault(s.player.slug, []).append(s)
        order = sorted(by, key=lambda slug: (-sum(1 for s in by[slug] if s.band in ("sure", "likely")), slug))
        self.people.blockSignals(True)
        self.people.clear()
        every = QListWidgetItem(f"Everyone — {self._counts()}")
        every.setData(KEY, EVERYONE)
        self.people.addItem(every)
        for slug in order:
            p = by[slug][0].player
            item = QListWidgetItem(f"#{p.number}  {p.known_as}\n      {self._counts(slug)}")
            item.setData(KEY, slug)
            item.setToolTip(f"{p.name} — {p.position}\nTag: {p.tag(self.tag_style())}")
            self.people.addItem(item)
        rows = [r for r in range(self.people.count()) if self.people.item(r).data(KEY) == chosen]
        self.people.setCurrentRow(rows[0] if rows else (1 if self.people.count() > 1 else 0))
        self.people.blockSignals(False)
        self._fill_grid()
        self._update_buttons()

    def chosen(self) -> str:
        item = self.people.currentItem()
        return item.data(KEY) if item is not None else EVERYONE

    def _shown(self, s: players.Sighting) -> bool:
        key = self.show_box.currentData()
        if not s.band and s.decision is None:
            return False
        return (key == "all" or key == s.band and s.decision is None or key == "yes" and s.decision is True
                or key == "no" and s.decision is False)

    def _fill_grid(self) -> None:
        slug = self.chosen()
        current = self.grid.currentItem().data(KEY) if self.grid.currentItem() is not None else None
        rows = sorted((s for s in self.found.values() if (slug == EVERYONE or s.player.slug == slug) and self._shown(s)),
                      key=lambda s: (-s.score, s.path))
        self.shown_note.setText(f"the first {MOST:,} of {len(rows):,}" if len(rows) > MOST else f"{len(rows):,}")
        self.grid.blockSignals(True)
        self.grid.clear()
        pick = None
        for s in rows[:MOST]:
            item = QListWidgetItem()
            item.setData(KEY, s.key)
            item.setSizeHint(QSize(TILE + 16, TILE + 44))
            self._label(item, s)
            self.grid.addItem(item)
            if s.key == current:
                pick = item
            if s.path not in self.small and s.path not in self.asked:
                self.asked.add(s.path)
                self.pool.submit(self._make_small, s.path)
        self.grid.blockSignals(False)
        if pick is not None:
            self.grid.setCurrentItem(pick)
        elif self.grid.count() and not self.running:
            self.grid.setCurrentRow(0)
        else:
            self._show_item(self.grid.currentItem())

    def _label(self, item: QListWidgetItem, s: players.Sighting) -> None:
        mark = {True: "✓ ", False: "✗ ", None: ""}[s.decision]
        who = f"{s.player.known_as.split()[0]} · " if self.chosen() == EVERYONE else ""
        item.setText(f"{mark}{s.score:.0%} · {who}{os.path.basename(s.path)}")
        item.setToolTip(f"{s.player.known_as} (#{s.player.number}, {s.year})\n{s.path}\n{s.why()}")
        item.setIcon(QIcon(self._tile(s)))

    def _make_small(self, path: str) -> None:
        try:
            import faces
            im = faces.open_upright(path, 360)
            image = QImage(im.tobytes("raw", "RGB"), im.width, im.height, im.width * 3, QImage.Format.Format_RGB888).copy()
        except Exception:  # noqa: BLE001
            image = QImage()
        self._tell("small", (path, image))

    def _tile(self, s: players.Sighting) -> QPixmap:
        pm = QPixmap(TILE, TILE)
        pm.fill(QColor(0, 0, 0, 0))
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        image = self.small.get(s.path)
        if image is not None and not image.isNull():
            pic = QPixmap.fromImage(image).scaled(TILE, TILE, Qt.AspectRatioMode.KeepAspectRatio,
                                                  Qt.TransformationMode.SmoothTransformation)
            p.drawPixmap((TILE - pic.width()) // 2, (TILE - pic.height()) // 2, pic)
        colour = QColor({True: "#30D158", False: "#FF453A"}.get(s.decision, BAND_COLOURS.get(s.band, "#8E8E93")))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(colour)
        p.drawRoundedRect(4, 4, 46, 20, 10, 10)
        p.setPen(QColor("black"))
        p.drawText(4, 4, 46, 20, Qt.AlignmentFlag.AlignCenter, f"{s.score:.0%}")
        p.end()
        return pm

    # -- one photo
    def current(self) -> players.Sighting | None:
        item = self.grid.currentItem()
        return self.found.get(item.data(KEY)) if item is not None else None

    def _show_item(self, item: QListWidgetItem | None) -> None:
        s = self.found.get(item.data(KEY)) if item is not None else None
        self._update_buttons()
        if s is None:
            self.preview.clear()
            self.detail.clear()
            return
        self.preview.setText("Loading…")
        answer = {True: "You said yes.", False: "You said no.", None: ""}[s.decision]
        self.detail.setText(f"<b>{s.player.known_as}</b> #{s.player.number} ({s.year}) — {s.score:.0%} "
                            f"({s.band.title() or 'not likely'}). {answer}<br>{os.path.basename(s.path)}<br>"
                            f"{s.why() or 'Kept because of your answer.'}"
                            + (f"<br><i>{s.caption[:260]}</i>" if s.caption else ""))

        def load(key=s.key, path=s.path) -> None:
            try:
                import faces
                im = faces.open_upright(path, 1400)
                image = QImage(im.tobytes("raw", "RGB"), im.width, im.height, im.width * 3,
                               QImage.Format.Format_RGB888).copy()
            except Exception:  # noqa: BLE001
                image = QImage()
            self._tell("preview", (key, image))

        self.pool.submit(load)

    def _draw_preview(self, s: players.Sighting, image: QImage) -> None:
        if image.isNull():
            self.preview.setText("This photo couldn't be opened.")
            return
        pm = QPixmap.fromImage(image)
        box = s.box()
        if box:
            p = QPainter(pm)
            p.setPen(QPen(QColor("#FFD60A"), max(3, pm.width() // 250)))
            x, y, w, h = box
            p.drawRect(int(x * pm.width()), int(y * pm.height()), int(w * pm.width()), int(h * pm.height()))
            p.end()
        self.preview.setPixmap(pm.scaled(self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                         Qt.TransformationMode.SmoothTransformation))

    def decide(self, value: bool | None) -> None:
        s = self.current()
        if s is None:
            return
        s.decision = value
        self.decisions.put(self.folder, f"player:{s.player.slug}", s.path, value)
        self._decided.setdefault(s.player.slug, {})
        if value is None:
            self._decided[s.player.slug].pop(s.path, None)
        else:
            self._decided[s.player.slug][s.path] = value
        item = self.grid.currentItem()
        self._label(item, s)
        if value is not None and self.show_box.currentData() == "check":
            row = self.grid.row(item)
            self.grid.takeItem(row)
            if self.grid.count():
                self.grid.setCurrentRow(min(row, self.grid.count() - 1))
            else:
                self.status.setText("Everything here is checked.")
        self._show_item(self.grid.currentItem())
        self._refresh_counts()

    def _refresh_counts(self) -> None:
        for r in range(self.people.count()):
            item = self.people.item(r)
            slug = item.data(KEY)
            if slug == EVERYONE:
                item.setText(f"Everyone — {self._counts()}")
            else:
                first = item.text().split("\n")[0]
                item.setText(f"{first}\n      {self._counts(slug)}")
        self._update_buttons()

    def open_viewer(self) -> None:
        s = self.current()
        if s is not None and self.hooks.view is not None:
            shown = list(dict.fromkeys(self.grid.item(r).data(KEY)[0] for r in range(self.grid.count())))
            self.hooks.view(shown or [s.path], s.path)

    # -- the results
    def to_tag(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for s in self.found.values():
            if s.tagged:
                out.setdefault(s.player.tag(self.tag_style()), []).append(s.path)
        return out

    def _update_buttons(self) -> None:
        s = self.current()
        for b in (self.yes_btn, self.no_btn, self.open_btn):
            b.setEnabled(s is not None)
        self.yes_btn.setText(f"Yes, it's {s.player.known_as.split()[0]}  (Y)" if s is not None else "Yes  (Y)")
        self.clear_btn.setEnabled(s is not None and s.decision is not None)
        self.find_btn.setEnabled(not self.running)
        self.roster_btn.setEnabled(not self.running)
        self.forget_btn.setEnabled(not self.running)
        self.stop_btn.setEnabled(self.running)
        plan = self.to_tag()
        n = sum(len(v) for v in plan.values())
        self.tag_btn.setText(f"Tag {n:,} Photo{'' if n == 1 else 's'} of {len(plan)} Player{'' if len(plan) == 1 else 's'}")
        self.tag_btn.setEnabled(bool(plan) and not self.running)
        self.report_btn.setEnabled(bool(self.found))
        self.summary.setText(self._counts() if self.found else "")

    def tag_all(self) -> None:
        plan = self.to_tag()
        if not plan:
            return
        checking = sum(1 for s in self.found.values() if s.band == "check" and s.decision is None)
        n = sum(len(v) for v in plan.values())
        if checking:
            r = QMessageBox.question(self, self.windowTitle(),
                                     f"{checking:,} finding{'s are' if checking != 1 else ' is'} still to check — "
                                     "those aren't tagged unless you say yes to them.\n\n"
                                     f"Tag the {n:,} now ({', '.join(sorted(plan)[:8])}{'…' if len(plan) > 8 else ''})?")
            if r != QMessageBox.StandardButton.Yes:
                return
        done = self.hooks.tag_many(plan)
        self.status.setText(f"Tagged {done:,} photo{'' if done == 1 else 's'} with {len(plan)} players' names "
                            f"({n - done:,} had theirs already). ⌘Z in the main window takes it back.")

    def save_report(self) -> None:
        default = os.path.join(str(Path.home() / "Downloads"), f"Players in {os.path.basename(self.folder) or 'album'}.csv")
        dest, _ = QFileDialog.getSaveFileName(self, "Save Report", default, "CSV (*.csv)")
        if not dest:
            return
        try:
            players.write_report([s for s in self.found.values() if s.band or s.decision is not None], dest, self.tag_style())
        except OSError as e:
            QMessageBox.warning(self, self.windowTitle(), f"Couldn't save the report: {e}")
            return
        self.status.setText(f"Report saved: {dest}")

    def closeEvent(self, event) -> None:  # noqa: N802
        self.stop_flag.set()
        self.tick.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
        super().closeEvent(event)
