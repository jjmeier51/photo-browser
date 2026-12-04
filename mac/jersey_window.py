"""The Find Jersey Number window (right-click a folder ▸ Find Jersey Number…; the engine and its notes are
`jersey.py`).

**Find** looks through the folder (and the folders inside it): every photo's caption first, then — with "Read the
numbers in the pictures too" — the pictures the captions didn't settle. Each photo found is a tile with its
confidence; **Show** narrows them to Sure, Likely or Check. Choosing a tile shows it large, with where the number was
read boxed and why it was found. **Check** photos need the person's word: **It's #27** (Y) or **Not #27** (N), and on
to the next. **Tag N Photos #27** then tags every photo that's Sure or Likely (unless turned down) and every one
confirmed — undoable with ⌘Z in the main window. **Save Report…** writes the findings as a CSV.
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

from PySide6.QtCore import QObject, QSize, Qt, Signal  # noqa: E402
from PySide6.QtGui import QColor, QIcon, QImage, QKeySequence, QPainter, QPen, QPixmap, QShortcut  # noqa: E402
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListView,  # noqa: E402
                               QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QProgressBar, QPushButton,
                               QSplitter, QVBoxLayout, QWidget)

import app_identity  # noqa: E402
import jersey  # noqa: E402

TILE = 150
PATH = Qt.ItemDataRole.UserRole
BAND_COLOURS = {"sure": "#30D158", "likely": "#FFD60A", "check": "#FF9F0A"}
SHOWS = [("all", "Everything Found"), ("sure", "Sure"), ("likely", "Likely"), ("check", "To Check"),
         ("yes", "Confirmed"), ("no", "Turned Down")]


@dataclass
class JerseyHooks:
    tag: Callable[[list[str], str], int]                 # (paths, tag) → how many were tagged (undoable)
    view: Callable[[list[str], str], None] | None = None  # open in the viewer: (all, the one)


class _Bridge(QObject):
    told = Signal(str, object)


class JerseyWindow(QMainWindow):
    def __init__(self, folder: str, hooks: JerseyHooks, parent=None) -> None:
        super().__init__(parent)
        self.folder = folder
        self.hooks = hooks
        self.settings = app_identity.settings()
        self.findings: dict[str, jersey.Finding] = {}
        self.items: dict[str, QListWidgetItem] = {}
        self.pictures: dict[str, QImage] = {}
        self.decisions = jersey.Decisions()
        self.running = False
        self.stop_flag = threading.Event()
        self.bridge = _Bridge()
        self.bridge.told.connect(self._told)
        self.setWindowTitle(f"Find Jersey Number — {os.path.basename(folder) or folder}")
        self.resize(1200, 820)
        self._build()
        self._keys()
        self._update_buttons()

    # -- the window
    def _build(self) -> None:
        central = QWidget()
        outer = QVBoxLayout(central)
        row = QHBoxLayout()
        row.addWidget(QLabel("Number #"))
        self.number = QLineEdit(str(self.settings.value("jersey/number", "27")))
        self.number.setMaxLength(3)
        self.number.setFixedWidth(50)
        self.number.textChanged.connect(lambda _t: self._update_buttons())
        row.addWidget(self.number)
        row.addSpacing(12)
        row.addWidget(QLabel("Also by name:"))
        self.names = QLineEdit(str(self.settings.value("jersey/names", "")))
        self.names.setPlaceholderText("Learnt from the captions — or type: Harper Murray, …")
        self.names.setToolTip("People known to wear the number. Captions that name them count as Likely. Names given "
                              "the number in the folder's captions (\"Harper Murray #27\") are added by themselves.")
        row.addWidget(self.names, 1)
        outer.addLayout(row)
        row = QHBoxLayout()
        self.pictures_box = QCheckBox("Read the numbers in the pictures too")
        self.pictures_box.setChecked(self.settings.value("jersey/pictures", True, type=bool))
        self.pictures_box.setToolTip("Slower: each photo the captions didn't settle is read for the number (on this "
                                     "Mac — the first time, about 15 MB of open text models are downloaded)")
        self.inside_box = QCheckBox("Folders inside too")
        self.inside_box.setChecked(self.settings.value("jersey/inside", True, type=bool))
        row.addWidget(self.pictures_box)
        row.addWidget(self.inside_box)
        row.addStretch(1)
        self.find_btn = QPushButton("Find")
        self.find_btn.setDefault(True)
        self.find_btn.clicked.connect(self.find)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop)
        row.addWidget(self.find_btn)
        row.addWidget(self.stop_btn)
        outer.addLayout(row)
        self.status = QLabel("Press Find to look through the folder.")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.hide()
        outer.addWidget(self.bar)

        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        show_row = QHBoxLayout()
        show_row.addWidget(QLabel("Show:"))
        self.show_box = QComboBox()
        for key, label in SHOWS:
            self.show_box.addItem(label, key)
        self.show_box.currentIndexChanged.connect(lambda _i: self._refilter())
        show_row.addWidget(self.show_box)
        show_row.addStretch(1)
        lv.addLayout(show_row)
        self.grid = QListWidget()
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setIconSize(QSize(TILE, TILE))
        self.grid.setGridSize(QSize(TILE + 16, TILE + 40))
        self.grid.setUniformItemSizes(True)
        self.grid.setWordWrap(True)
        self.grid.setSortingEnabled(False)
        self.grid.currentItemChanged.connect(lambda cur, _prev: self._show_item(cur))
        self.grid.itemDoubleClicked.connect(lambda _it: self.open_viewer())
        lv.addWidget(self.grid, 1)
        split.addWidget(left)

        right = QWidget()
        rv = QVBoxLayout(right)
        self.preview = QLabel("")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(420, 360)
        rv.addWidget(self.preview, 1)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        rv.addWidget(self.detail)
        brow = QHBoxLayout()
        self.yes_btn = QPushButton()
        self.yes_btn.clicked.connect(lambda: self.decide(True))
        self.no_btn = QPushButton()
        self.no_btn.clicked.connect(lambda: self.decide(False))
        self.undecide_btn = QPushButton("Clear My Answer")
        self.undecide_btn.clicked.connect(lambda: self.decide(None))
        self.open_btn = QPushButton("Open in Viewer")
        self.open_btn.clicked.connect(self.open_viewer)
        for b in (self.yes_btn, self.no_btn, self.undecide_btn):
            brow.addWidget(b)
        brow.addStretch(1)
        brow.addWidget(self.open_btn)
        rv.addLayout(brow)
        split.addWidget(right)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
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

    def _keys(self) -> None:
        for key, slot in (("Y", lambda: self.decide(True)), ("N", lambda: self.decide(False)),
                          ("Space", self.open_viewer)):
            QShortcut(QKeySequence(key), self, activated=slot)

    def num(self) -> str:
        return "".join(ch for ch in self.number.text() if ch.isdigit()) or "27"

    # -- finding
    def find(self) -> None:
        if self.running:
            return
        n = self.num()
        for key, value in (("jersey/number", n), ("jersey/names", self.names.text()),
                           ("jersey/pictures", self.pictures_box.isChecked()), ("jersey/inside", self.inside_box.isChecked())):
            self.settings.setValue(key, value)
        self.findings.clear()
        self.items.clear()
        self.pictures.clear()
        self.grid.clear()
        self.preview.clear()
        self.detail.clear()
        self.running = True
        self.stop_flag.clear()
        self.bar.setRange(0, 0)
        self.bar.show()
        self._update_buttons()
        names = [x.strip() for x in self.names.text().split(",") if x.strip()]
        args = (self.folder, n, names, self.pictures_box.isChecked(), self.inside_box.isChecked())
        threading.Thread(target=self._work, args=args, name="jersey", daemon=True).start()

    def stop(self) -> None:
        if self.running:
            self.stop_flag.set()
            self.status.setText("Stopping…")

    def _tell(self, what: str, value=None) -> None:
        try:
            self.bridge.told.emit(what, value)
        except RuntimeError:
            pass

    def _work(self, folder: str, n: str, names: list[str], pictures: bool, inside: bool) -> None:
        stop = self.stop_flag.is_set
        decided = self.decisions.of(folder, n)
        import refusals
        refuses = refusals.number_refuser(folder, n)       # photos taken out of this player's folder as "not her"

        def answer(p: str) -> bool | None:
            said = decided.get(p)
            return False if said is None and refuses is not None and refuses(p) else said
        photos = jersey.photos_under(folder, inside)
        self._tell("note", f"Reading the captions of {len(photos):,} photos…")
        self._tell("range", len(photos))
        captions: dict[str, str] = {}
        with ThreadPoolExecutor(4, thread_name_prefix="jersey-caption") as pool:
            for i, (p, c) in enumerate(zip(photos, pool.map(jersey.caption_of, photos)), 1):
                captions[p] = c
                if i % 50 == 0:
                    self._tell("step", i)
                if stop():
                    break
        learnt = list(names)
        for c in captions.values():
            for name in jersey.names_for(c, n):
                if name.casefold() not in {x.casefold() for x in learnt}:
                    learnt.append(name)
        if learnt != names:
            self._tell("names", learnt)
        found: dict[str, jersey.Finding] = {}
        for p in photos:
            ev = jersey.from_caption(captions.get(p, ""), n, learnt)
            if ev or p in decided:
                found[p] = jersey.Finding(p, ev, captions.get(p, ""), answer(p))
                self._tell("found", found[p])
        if pictures and not stop():
            todo = [p for p in photos if p not in found or found[p].score < jersey.SURE]
            readers = self._readers()
            if readers:
                self._tell("note", f"Reading the numbers in {len(todo):,} pictures…")
                self._tell("range", len(todo))

                def one(p: str):
                    if stop():
                        return p, []
                    ev = []
                    for which, reader, label in readers:
                        got = jersey.kept_readings(p, which)
                        if got is None:
                            try:
                                got = reader.read(p)
                            except Exception:  # noqa: BLE001 — a photo that can't be read is just not found
                                got = []
                            jersey.keep_readings(p, which, got)
                        ev += jersey.from_readings(got, n, label)
                    return p, ev

                with ThreadPoolExecutor(2, thread_name_prefix="jersey-read") as pool:
                    for i, (p, ev) in enumerate(pool.map(one, todo), 1):
                        self._tell("step", i)
                        if ev:
                            f = found.get(p) or jersey.Finding(p, [], captions.get(p, ""), answer(p))
                            f.evidence += ev
                            found[p] = f
                            self._tell("found", f)
                        if stop():
                            break
                try:
                    import facts_store
                    facts_store.default().flush()
                except Exception:  # noqa: BLE001
                    pass
        self._tell("end", (len(photos), stop()))

    def _readers(self) -> list:
        out = []
        try:
            v = jersey.vision()
        except Exception:  # noqa: BLE001
            v = None
        if v is not None:
            out.append(("vision", v, " (Apple)"))
        if not jersey.installed():
            try:
                jersey.download(lambda text: self._tell("note", text), self.stop_flag.is_set)
            except OSError as e:
                self._tell("problem", str(e))
        try:
            out.append(("ppocr", jersey.PictureReader(), ""))
        except jersey.Missing as e:
            if not out:
                self._tell("problem", f"The pictures can't be read here: {e}.")
        return out

    # -- news from the work
    def _told(self, what: str, value) -> None:
        if what == "note":
            self.status.setText(value)
        elif what == "range":
            self.bar.setRange(0, max(1, int(value)))
            self.bar.setValue(0)
        elif what == "step":
            self.bar.setValue(int(value))
        elif what == "names":
            self.names.setText(", ".join(value))
        elif what == "problem":
            self.status.setText(value)
        elif what == "found":
            self._add(value)
        elif what == "picture":
            path, image = value
            self.pictures[path] = image
            item = self.items.get(path)
            if item is not None:
                item.setIcon(QIcon(self._tile_pixmap(path)))
            if self.grid.currentItem() is item:
                self._show_item(item)
        elif what == "end":
            total, stopped = value
            self.running = False
            self.bar.hide()
            self.status.setText(("Stopped. " if stopped else "Done. ") + f"{total:,} photos looked through — "
                                + self._counts())
            self._update_buttons()

    def _counts(self) -> str:
        bands = [f.band for f in self.findings.values()]
        return (f"{bands.count('sure'):,} sure, {bands.count('likely'):,} likely, {bands.count('check'):,} to check")

    def _add(self, f: jersey.Finding) -> None:
        if not f.band and f.decision is None:
            return
        self.findings[f.path] = f
        item = self.items.get(f.path)
        if item is None:
            item = QListWidgetItem()
            item.setData(PATH, f.path)
            item.setSizeHint(QSize(TILE + 16, TILE + 40))
            self.items[f.path] = item
            self.grid.addItem(item)
            threading.Thread(target=self._make_picture, args=(f.path,), daemon=True).start()
        self._label(item, f)
        self._place(item, f)
        self._update_buttons()

    def _make_picture(self, path: str) -> None:
        try:
            import faces
            im = faces.open_upright(path, 1400)
            data = im.tobytes("raw", "RGB")
            image = QImage(data, im.width, im.height, im.width * 3, QImage.Format.Format_RGB888).copy()
        except Exception:  # noqa: BLE001
            image = QImage()
        self._tell("picture", (path, image))

    def _label(self, item: QListWidgetItem, f: jersey.Finding) -> None:
        mark = {True: "✓ ", False: "✗ ", None: ""}[f.decision]
        item.setText(f"{mark}{f.score:.0%} · {os.path.basename(f.path)}")
        item.setToolTip(f"{f.path}\n{f.why()}")
        if f.path in self.pictures:
            item.setIcon(QIcon(self._tile_pixmap(f.path)))

    def _place(self, item: QListWidgetItem, f: jersey.Finding) -> None:
        """Most likely first: the list is kept in order of confidence as findings come in."""
        row = self.grid.row(item)
        target = 0
        for r in range(self.grid.count()):
            other = self.grid.item(r)
            if other is item:
                continue
            g = self.findings.get(other.data(PATH))
            if g is not None and g.score >= f.score:
                target += 1
        if row != target:
            current = self.grid.currentItem()
            self.grid.takeItem(row)
            self.grid.insertItem(min(target, self.grid.count()), item)
            if current is not None:
                self.grid.setCurrentItem(current)
        item.setHidden(not self._shown(f))

    def _shown(self, f: jersey.Finding) -> bool:
        key = self.show_box.currentData()
        return (key == "all" or key == f.band and f.decision is None or key == "yes" and f.decision is True
                or key == "no" and f.decision is False)

    def _refilter(self) -> None:
        for path, item in self.items.items():
            item.setHidden(not self._shown(self.findings[path]))

    def _tile_pixmap(self, path: str) -> QPixmap:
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
            colour = QColor({True: "#30D158", False: "#FF453A"}.get(f.decision, BAND_COLOURS.get(f.band, "#8E8E93")))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(colour)
            p.drawRoundedRect(4, 4, 46, 20, 10, 10)
            p.setPen(QColor("black"))
            p.drawText(4, 4, 46, 20, Qt.AlignmentFlag.AlignCenter, f"{f.score:.0%}")
        p.end()
        return pm

    # -- one photo
    def current(self) -> jersey.Finding | None:
        item = self.grid.currentItem()
        return self.findings.get(item.data(PATH)) if item is not None else None

    def _show_item(self, item: QListWidgetItem | None) -> None:
        f = self.findings.get(item.data(PATH)) if item is not None else None
        self._update_buttons()
        if f is None:
            self.preview.clear()
            self.detail.clear()
            return
        image = self.pictures.get(f.path)
        if image is not None and not image.isNull():
            pm = QPixmap.fromImage(image)
            box = f.box()
            if box:
                p = QPainter(pm)
                p.setPen(QPen(QColor("#FFD60A"), max(3, pm.width() // 250)))
                x, y, w, h = box
                p.drawRect(int(x * pm.width()), int(y * pm.height()), int(w * pm.width()), int(h * pm.height()))
                p.end()
            self.preview.setPixmap(pm.scaled(self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation))
        else:
            self.preview.setText("Loading…")
        answer = {True: f"You said it's #{self.num()}.", False: f"You said it isn't #{self.num()}.", None: ""}[f.decision]
        self.detail.setText(f"<b>{os.path.basename(f.path)}</b> — {f.score:.0%} ({f.band.title() or 'not likely'}). "
                            f"{answer}<br>{f.why() or 'Kept because of your answer.'}"
                            + (f"<br><i>{f.caption[:300]}</i>" if f.caption else ""))

    def decide(self, value: bool | None) -> None:
        f = self.current()
        if f is None:
            return
        f.decision = value
        self.decisions.put(self.folder, self.num(), f.path, value)
        self._update_buttons()
        item = self.items[f.path]
        self._label(item, f)
        was_checking = self.show_box.currentData() == "check"
        item.setHidden(not self._shown(f))
        if value is not None and was_checking:              # on to the next one to check
            row = self.grid.row(item)
            for r in list(range(row + 1, self.grid.count())) + list(range(0, row)):
                if not self.grid.item(r).isHidden():
                    self.grid.setCurrentRow(r)
                    break
            else:
                self.status.setText(f"Everything's checked — {self.tag_btn.text().split(' #')[0].replace('Tag ', '')} "
                                    f"will be tagged #{self.num()} when you press Tag.")
        self._show_item(self.grid.currentItem())

    def open_viewer(self) -> None:
        f = self.current()
        if f is not None and self.hooks.view is not None:
            shown = [self.grid.item(r).data(PATH) for r in range(self.grid.count()) if not self.grid.item(r).isHidden()]
            self.hooks.view(shown or [f.path], f.path)

    # -- the results
    def to_tag(self) -> list[str]:
        return [p for p, f in self.findings.items() if f.tagged]

    def _update_buttons(self) -> None:
        f = self.current()
        n = self.num()
        self.yes_btn.setText(f"It's #{n}  (Y)")
        self.no_btn.setText(f"Not #{n}  (N)")
        for b in (self.yes_btn, self.no_btn, self.open_btn):
            b.setEnabled(f is not None)
        self.undecide_btn.setEnabled(f is not None and f.decision is not None)
        self.find_btn.setEnabled(not self.running)
        self.stop_btn.setEnabled(self.running)
        tagged = self.to_tag()
        checking = sum(1 for g in self.findings.values() if g.band == "check" and g.decision is None)
        self.tag_btn.setText(f"Tag {len(tagged):,} Photo{'' if len(tagged) == 1 else 's'} #{n}")
        self.tag_btn.setEnabled(bool(tagged) and not self.running)
        self.report_btn.setEnabled(bool(self.findings))
        self.summary.setText((self._counts() + (f" — {checking:,} still to check" if checking else "")) if self.findings
                             else "")

    def tag_all(self) -> None:
        paths = self.to_tag()
        if not paths:
            return
        checking = sum(1 for g in self.findings.values() if g.band == "check" and g.decision is None)
        if checking:
            r = QMessageBox.question(self, self.windowTitle(),
                                     f"{checking:,} photo{'s are' if checking != 1 else ' is'} still to check — "
                                     f"{'they' if checking != 1 else 'it'} won't be tagged unless you say "
                                     f"{'they are' if checking != 1 else 'it is'} #{self.num()}.\n\nTag the "
                                     f"{len(paths):,} now?")
            if r != QMessageBox.StandardButton.Yes:
                return
        n = self.hooks.tag(paths, self.num())
        self.status.setText(f"Tagged {n:,} photo{'' if n == 1 else 's'} #{self.num()} "
                            f"({len(paths) - n:,} had it already). ⌘Z in the main window takes it back.")

    def save_report(self) -> None:
        default = os.path.join(str(Path.home() / "Downloads"),
                               f"#{self.num()} in {os.path.basename(self.folder) or 'folder'}.csv")
        dest, _ = QFileDialog.getSaveFileName(self, "Save Report", default, "CSV (*.csv)")
        if not dest:
            return
        try:
            jersey.write_report(list(self.findings.values()), self.num(), dest)
        except OSError as e:
            QMessageBox.warning(self, self.windowTitle(), f"Couldn't save the report: {e}")
            return
        self.status.setText(f"Report saved: {dest}")

    def closeEvent(self, event) -> None:  # noqa: N802
        self.stop_flag.set()
        super().closeEvent(event)

