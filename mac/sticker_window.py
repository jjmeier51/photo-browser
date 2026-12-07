"""The photo editor's sticker picker and sticker maker (Photo Browser for Mac).

**StickerPicker** — every sticker there is, to put on the photo: the iPhone editor's packs (Christmas, Cheeky,
Sayings, Logos) and My Stickers. A search field looks through all of them at once, whichever part is open
(sticker_pack.search). Effects — the hearts, stars and sparkles round a saying or a wordmark — can be turned off:
the words alone are shown and placed. Tiles are made a few at a time, so the window opens at once.

**StickerMaker** — a sticker of one's own from free text: the words, a font, one of the styles the sayings come in,
colours, an effect or none; the preview is the sticker itself, drawn by the code that draws the sayings. Saved,
it is one of My Stickers from then on.

Neither changes the photo: each hands what was picked to the editor (`on_pick(key, effects, title)`).
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout)

import sticker_pack

TILE = QSize(168, 96)
PARTS = [("christmas", "Christmas"), ("cheeky", "Cheeky"), ("saying", "Sayings"), ("logo", "Logos"), ("mine", "My Stickers")]


def _qimage(im) -> QImage:
    data = im.tobytes("raw", "RGBA")
    return QImage(data, im.width, im.height, im.width * 4, QImage.Format.Format_RGBA8888).copy()


_tiles: dict[tuple[str, bool], QPixmap] = {}       # tiles already made: opening the picker again costs nothing
_last = {"part": 0, "effects": True}               # where the picker was left, for the next time it opens


def _tile(sticker: dict, effects: bool) -> QPixmap:
    """A sticker on a tile — on a pale card, since many are dark lettering on nothing."""
    made = _tiles.get((sticker["key"], effects))
    if made is not None:
        return made
    out = QPixmap(TILE)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(222, 223, 228) if sticker["kind"] == "logo" else QColor(70, 84, 100))
    p.drawRoundedRect(0, 0, TILE.width(), TILE.height(), 10, 10)
    im = sticker_pack.pil(sticker["key"], effects, 192)
    if im is not None:
        im.thumbnail((2 * (TILE.width() - 16), 2 * (TILE.height() - 12)))
        q = _qimage(im)
        w, h = q.width() / 2, q.height() / 2
        p.drawImage(QRectF((TILE.width() - w) / 2, (TILE.height() - h) / 2, w, h), q)
    p.end()
    _tiles[(sticker["key"], effects)] = out
    return out


class StickerPicker(QDialog):
    def __init__(self, parent, on_pick: Callable[[str, bool, str], None], on_make: Callable[[], None] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Stickers")
        self.resize(780, 620)
        self.on_pick, self.on_make = on_pick, on_make
        self.shown: list[dict] = []
        self.waiting: list[int] = []
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.part = QComboBox()
        for key, name in PARTS:
            self.part.addItem(name, key)
        self.part.currentIndexChanged.connect(self.fill)
        top.addWidget(self.part)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Search all stickers")
        self.find.setClearButtonEnabled(True)
        self.find.textChanged.connect(self.fill)
        top.addWidget(self.find, 1)
        self.effects = QCheckBox("Effects (hearts, stars, sparkles)")
        self.effects.setChecked(True)
        self.effects.toggled.connect(self.fill)
        top.addWidget(self.effects)
        lay.addLayout(top)
        self.count = QLabel("")
        lay.addWidget(self.count)
        self.grid = QListWidget()
        self.grid.setViewMode(QListWidget.ViewMode.IconMode)
        self.grid.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.grid.setMovement(QListWidget.Movement.Static)
        self.grid.setIconSize(TILE)
        self.grid.setGridSize(QSize(TILE.width() + 14, TILE.height() + 34))
        self.grid.setWordWrap(True)
        self.grid.setUniformItemSizes(True)
        self.grid.itemDoubleClicked.connect(lambda _item: self.add())
        self.grid.currentRowChanged.connect(lambda _row: self._buttons())
        lay.addWidget(self.grid, 1)
        row = QHBoxLayout()
        if on_make is not None:
            make = QPushButton("Make a Sticker…")
            make.setAutoDefault(False)
            make.clicked.connect(self._make)
            row.addWidget(make)
        self.remove = QPushButton("Delete from My Stickers")
        self.remove.setAutoDefault(False)
        self.remove.clicked.connect(self._remove)
        row.addWidget(self.remove)
        row.addStretch(1)
        shut = QPushButton("Close")
        shut.setAutoDefault(False)
        shut.clicked.connect(self.reject)
        row.addWidget(shut)
        self.add_btn = QPushButton("Add to Photo")
        self.add_btn.setDefault(True)
        self.add_btn.clicked.connect(self.add)
        row.addWidget(self.add_btn)
        lay.addLayout(row)
        self.timer = QTimer(self)
        self.timer.setInterval(0)
        self.timer.timeout.connect(self._more_tiles)
        self.part.blockSignals(True)
        self.part.setCurrentIndex(min(_last["part"], self.part.count() - 1))
        self.part.blockSignals(False)
        self.effects.blockSignals(True)
        self.effects.setChecked(bool(_last["effects"]))
        self.effects.blockSignals(False)
        self.fill()
        self.find.setFocus()

    def _listed(self) -> list[dict]:
        asked = self.find.text().strip()
        if asked:
            return sticker_pack.search(asked)
        part = self.part.currentData()
        if part == "mine":
            return sticker_pack.my_stickers()
        if part in ("saying", "logo"):
            return [s for s in sticker_pack.packs() if s["kind"] == part]
        return [s for s in sticker_pack.packs() if s["pack"] == part and s["kind"] == "drawing"]

    def fill(self, *_args) -> None:
        self.timer.stop()
        self.grid.clear()
        effects = self.effects.isChecked()
        _last["part"], _last["effects"] = self.part.currentIndex(), effects
        self.shown = self._listed()
        if not effects:                              # a wordmark's six ways are one picture without effects
            seen, kept = set(), []
            for s in self.shown:
                same = s["title"].rsplit(" with ", 1)[0] if s["kind"] == "logo" and s["effects"] else s["key"]
                if same not in seen:
                    seen.add(same)
                    kept.append(s)
            self.shown = kept
        for s in self.shown:
            item = QListWidgetItem(s["title"])
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            item.setSizeHint(QSize(TILE.width() + 12, TILE.height() + 32))
            self.grid.addItem(item)
        self.waiting = list(range(len(self.shown)))
        asked = self.find.text().strip()
        self.part.setEnabled(not asked)
        if asked:
            self.count.setText("No stickers found." if not self.shown else
                               ("1 sticker" if len(self.shown) == 1 else f"{len(self.shown)} stickers") + " in every pack")
        elif not self.shown and self.part.currentData() == "mine":
            self.count.setText("None yet — Make a Sticker… turns your own words into one.")
        else:
            self.count.setText("1 sticker" if len(self.shown) == 1 else f"{len(self.shown)} stickers")
        self._buttons()
        if self.waiting:
            self.timer.start()

    def _more_tiles(self) -> None:
        # A few at a time, so the window answers between them — and the ones on screen before the rest.
        effects = self.effects.isChecked()
        import time
        until = time.monotonic() + 0.012
        while time.monotonic() < until:
            if not self.waiting:
                self.timer.stop()
                return
            first = self.grid.indexAt(self.grid.viewport().rect().topLeft()).row()
            at = next((n for n, i in enumerate(self.waiting) if first <= i < first + 40), 0) if first >= 0 else 0
            i = self.waiting.pop(at)
            item = self.grid.item(i)
            if item is not None and i < len(self.shown):
                item.setIcon(QIcon(_tile(self.shown[i], effects)))

    def _picked(self) -> dict | None:
        i = self.grid.currentRow()
        return self.shown[i] if 0 <= i < len(self.shown) else None

    def _buttons(self) -> None:
        s = self._picked()
        self.add_btn.setEnabled(s is not None)
        self.remove.setVisible(s is not None and s["kind"] == "mine")

    def add(self) -> None:
        s = self._picked()
        if s is not None:
            self.on_pick(s["key"], self.effects.isChecked() or not s["effects"], s["title"])
            self.accept()

    def _make(self) -> None:
        self.accept()
        if self.on_make is not None:
            self.on_make()

    def _remove(self) -> None:
        s = self._picked()
        if s is None or s["kind"] != "mine":
            return
        if QMessageBox.question(self, "Delete Sticker", f"Delete “{s['title']}” from My Stickers?\n\n"
                                "Photos already saved with it keep it.") != QMessageBox.StandardButton.Yes:
            return
        sticker_pack.delete_mine(s["key"][len(sticker_pack.MINE):])
        self.fill()


class _Colour(QPushButton):
    """A button that is a colour: a click asks for another."""

    def __init__(self, colour: str, changed: Callable[[], None]) -> None:
        super().__init__()
        self.setFixedSize(46, 24)
        self.setAutoDefault(False)
        self.changed = changed
        self.colour = colour
        self._show()
        self.clicked.connect(self._ask)

    def _show(self) -> None:
        self.setStyleSheet(f"background: {self.colour}; border: 1px solid rgba(127,127,127,0.6); border-radius: 5px;")

    def _ask(self) -> None:
        got = QColorDialog.getColor(QColor(self.colour), self, "Colour")
        if got.isValid():
            self.colour = got.name().upper()
            self._show()
            self.changed()


class StickerMaker(QDialog):
    """Words → a sticker. `on_pick(key, effects, title)` gets it when it is to go on the photo."""

    SWATCHES = ["#E91E63", "#FF6FA8", "#D62839", "#FF9E6D", "#F2C14E", "#1F8A4C", "#19B5C8", "#2F80ED", "#B56BE0", "#1C1C1E"]

    def __init__(self, parent, on_pick: Callable[[str, bool, str], None] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Make a Sticker")
        self.resize(620, 620)
        self.on_pick = on_pick
        lay = QVBoxLayout(self)
        self.words = QPlainTextEdit()
        self.words.setPlaceholderText("What it says — a new line makes a second line")
        self.words.setMaximumHeight(70)
        self.words.textChanged.connect(self._later)
        lay.addWidget(self.words)
        row = QHBoxLayout()
        self.font_box = QComboBox()
        for stem, name in sticker_pack.fonts():
            self.font_box.addItem(name, stem)
        self.font_box.setCurrentIndex(max(0, self.font_box.findData("Pacifico-Regular")))
        self.font_box.currentIndexChanged.connect(self._later)
        row.addWidget(QLabel("Font"))
        row.addWidget(self.font_box, 1)
        self.style_box = QComboBox()
        for key, name in sticker_pack.STYLES:
            self.style_box.addItem(name, key)
        self.style_box.currentIndexChanged.connect(self._later)
        row.addWidget(QLabel("Style"))
        row.addWidget(self.style_box, 1)
        lay.addLayout(row)
        row = QHBoxLayout()
        self.colour = _Colour("#E91E63", self._later)
        self.colour2 = _Colour("#FF6FA8", self._later)
        row.addWidget(QLabel("Colour"))
        row.addWidget(self.colour)
        self.colour2_label = QLabel("Second colour")
        row.addWidget(self.colour2_label)
        row.addWidget(self.colour2)
        row.addStretch(1)
        lay.addLayout(row)
        row = QHBoxLayout()
        self.effect_box = QComboBox()
        for key, name in sticker_pack.EFFECTS:
            self.effect_box.addItem(name, key)
        self.effect_box.setCurrentIndex(1)
        self.effect_box.currentIndexChanged.connect(self._later)
        row.addWidget(QLabel("Effects"))
        row.addWidget(self.effect_box)
        self.effect_colour = _Colour("#E91E63", self._later)
        self.effect_label = QLabel("in")
        row.addWidget(self.effect_label)
        row.addWidget(self.effect_colour)
        row.addStretch(1)
        lay.addLayout(row)
        self.preview = QLabel("Type some words.")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumHeight(300)
        self.preview.setStyleSheet("background: rgb(70,84,100); border-radius: 10px; color: rgba(255,255,255,0.7);")
        lay.addWidget(self.preview, 1)
        row = QHBoxLayout()
        shut = QPushButton("Cancel")
        shut.setAutoDefault(False)
        shut.clicked.connect(self.reject)
        row.addWidget(shut)
        row.addStretch(1)
        self.keep_btn = QPushButton("Save to My Stickers")
        self.keep_btn.setAutoDefault(False)
        self.keep_btn.clicked.connect(lambda: self._save(False))
        row.addWidget(self.keep_btn)
        self.add_btn = QPushButton("Add to Photo")
        self.add_btn.setDefault(True)
        self.add_btn.setVisible(on_pick is not None)
        self.add_btn.clicked.connect(lambda: self._save(True))
        row.addWidget(self.add_btn)
        lay.addLayout(row)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(220)
        self.timer.timeout.connect(self._draw)
        self._draw()

    def _recipe(self) -> dict:
        return sticker_pack.recipe(self.words.toPlainText(), self.font_box.currentData() or "", self.style_box.currentData(),
                                   self.colour.colour, self.colour2.colour, self.effect_box.currentData(),
                                   self.effect_colour.colour)

    def _later(self, *_args) -> None:
        self.timer.start()

    def _draw(self) -> None:
        r = self._recipe()
        two = r["style"] in ("candy", "badge", "script")
        self.colour2_label.setVisible(two)
        self.colour2.setVisible(two)
        self.effect_label.setVisible(bool(r["effect"]))
        self.effect_colour.setVisible(bool(r["effect"]))
        ok = bool(r["text"]) and bool(r["font"])
        self.keep_btn.setEnabled(ok)
        self.add_btn.setEnabled(ok)
        im = sticker_pack.render(r, 720) if ok else None
        if im is None:
            self.preview.setPixmap(QPixmap())
            self.preview.setText("Type some words." if not r["text"] else "This font isn't here.")
            return
        im.thumbnail((2 * max(200, self.preview.width() - 24), 2 * max(200, self.preview.height() - 24)))
        pix = QPixmap.fromImage(_qimage(im))
        pix.setDevicePixelRatio(2.0)
        self.preview.setPixmap(pix)

    def _save(self, onto_photo: bool) -> None:
        kept = sticker_pack.save_mine(self._recipe())
        if kept is None:
            QMessageBox.warning(self, "Make a Sticker", "That sticker couldn't be made.")
            return
        if onto_photo and self.on_pick is not None:
            self.on_pick(sticker_pack.MINE + kept["id"], True, kept["text"].replace("\n", " "))
        self.accept()
