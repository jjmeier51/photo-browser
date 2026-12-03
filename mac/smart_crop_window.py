"""The Crop Out Screenshot Bars window (right-click photos or a folder ▸ Crop Out Screenshot Bars…; the finding
is `smart_crop.py`).

It looks at every photo given — and into folders — and lists the ones with black bars round the picture, each
drawn with the part that would be kept lit and the rest dimmed. A photo chosen is shown large, before and after.
Ticked ones are cropped: every one the finder is sure of starts ticked; one it isn't (black on one side only, a
sliver) is listed under **Check First**, unticked, with why — and so is an iPhone **HDR** photo when this Mac can't
write its HDR back (ticking it is the person's word to crop it in standard range; otherwise HDR is kept or the
photo is left alone, never quietly flattened). **Trim rounded corners** takes a story's picture in
past its rounded corners so no black is left there. **Replace** writes over the screenshot (⌘Z in the main window
brings the originals back — one step for the whole batch); **Save as new** leaves it and writes "name (cropped)"
beside it. Nothing is written until **Crop** is pressed.

Only small pictures are kept while a folder is gone through (a JPEG of each screenshot, a few KB), and tiles are
made for the first `MOST` shown — a folder of screenshots can be thousands.
"""

from __future__ import annotations

import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from PySide6.QtCore import QBuffer, QObject, QSize, Qt, Signal  # noqa: E402
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap  # noqa: E402
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem,  # noqa: E402
                               QMainWindow, QMessageBox, QProgressBar, QPushButton, QRadioButton, QSplitter,
                               QVBoxLayout, QWidget)

import batch_crop  # noqa: E402
import smart_crop  # noqa: E402

TILE = 170
MOST = 1500
KEY = Qt.ItemDataRole.UserRole
SHOWS = [("crop", "To Crop"), ("check", "Check First"), ("none", "Nothing to Crop"), ("all", "Everything")]


class _Bridge(QObject):
    told = Signal(str, object)


class SmartCropWindow(QMainWindow):
    """`on_done(results, as_new, failed)`: results = [(screenshot, the cropped file)]."""

    def __init__(self, paths: list[str], settings, on_done: Callable[[list[tuple[str, str]], bool, int], None],
                 parent=None) -> None:
        super().__init__(parent)
        self.paths = list(paths)
        self.settings = settings
        self.on_done = on_done
        self.order: list[str] = []
        self.found: dict[str, tuple[smart_crop.Found, smart_crop.Found]] = {}     # with corners trimmed, without
        self.small: dict[str, bytes] = {}                  # a little JPEG of each screenshot that has bars
        self.ticked: dict[str, bool] = {}
        self.problems: dict[str, str] = {}
        self.hdr: dict[str, str] = {}                      # "gain" (an iPhone HDR photo) · "deep" (10-bit) · ""
        self.hdr_kept = True                               # this Mac can write a gain map back (known once looked)
        self.running = False
        self.scanning = False
        self.stop_flag = threading.Event()
        self.pool = ThreadPoolExecutor(3, thread_name_prefix="smart-crop")
        self.bridge = _Bridge()
        self.bridge.told.connect(self._told)
        name = os.path.basename(paths[0].rstrip(os.sep)) if len(paths) == 1 else f"{len(paths):,} items"
        self.setWindowTitle(f"Crop Out Screenshot Bars — {name}")
        self.resize(1240, 800)
        self._build()
        self._update()
        self.scan()

    # -- the window
    def _build(self) -> None:
        central = QWidget()
        outer = QVBoxLayout(central)
        self.status = QLabel("Looking for black bars…")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        outer.addWidget(self.bar)
        row = QHBoxLayout()
        row.addWidget(QLabel("Show:"))
        self.show_box = QComboBox()
        for key, label in SHOWS:
            self.show_box.addItem(label, key)
        self.show_box.currentIndexChanged.connect(lambda _i: self._fill())
        row.addWidget(self.show_box)
        self.shown_note = QLabel("")
        row.addWidget(self.shown_note)
        row.addStretch(1)
        self.corners_box = QCheckBox("Trim rounded corners")
        self.corners_box.setChecked(self.settings.value("smartcrop/corners", True, type=bool))
        self.corners_box.setToolTip("A story's picture has rounded corners with black in them — crop just inside, so "
                                    "none is left. Off: the whole rectangle, black corners and all")
        self.corners_box.toggled.connect(self._corners_changed)
        row.addWidget(self.corners_box)
        self.all_btn = QPushButton("Tick All Shown")
        self.all_btn.clicked.connect(lambda: self._tick_shown(True))
        self.none_btn = QPushButton("Untick All Shown")
        self.none_btn.clicked.connect(lambda: self._tick_shown(False))
        row.addWidget(self.all_btn)
        row.addWidget(self.none_btn)
        outer.addLayout(row)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.grid = QListWidget()
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setIconSize(QSize(TILE, TILE))
        self.grid.setGridSize(QSize(TILE + 18, TILE + 48))
        self.grid.setUniformItemSizes(True)
        self.grid.setWordWrap(True)
        self.grid.currentItemChanged.connect(lambda cur, _prev: self._show_item(cur))
        self.grid.itemChanged.connect(self._item_changed)
        split.addWidget(self.grid)
        right = QWidget()
        rv = QVBoxLayout(right)
        self.preview = QLabel("")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(420, 380)
        rv.addWidget(self.preview, 1)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        rv.addWidget(self.detail)
        split.addWidget(right)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        outer.addWidget(split, 1)

        row = QHBoxLayout()
        self.replace_btn = QRadioButton("Replace the screenshots")
        self.replace_btn.setToolTip("Each screenshot becomes its cropped picture. ⌘Z in the main window brings the "
                                    "originals back")
        self.new_btn = QRadioButton("Save as new photos")
        self.new_btn.setToolTip("The screenshots stay; “name (cropped)” is written beside each, with its tags")
        (self.new_btn if self.settings.value("smartcrop/as_new", False, type=bool) else self.replace_btn).setChecked(True)
        row.addWidget(self.replace_btn)
        row.addWidget(self.new_btn)
        row.addStretch(1)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop_flag.set)
        self.crop_btn = QPushButton("Crop")
        self.crop_btn.setDefault(True)
        self.crop_btn.clicked.connect(self.crop)
        row.addWidget(self.stop_btn)
        row.addWidget(self.crop_btn)
        outer.addLayout(row)
        self.setCentralWidget(central)

    def of(self, path: str) -> smart_crop.Found | None:
        both = self.found.get(path)
        return both[0 if self.corners_box.isChecked() else 1] if both else None

    # -- looking
    def scan(self) -> None:
        self.scanning = True
        self.stop_flag.clear()
        self.bar.setRange(0, 0)

        gains: list[str] = []                              # (this thread's own note: the window hears later)

        def one(path: str) -> None:
            if self.stop_flag.is_set():
                return
            try:
                src = batch_crop.open_upright(path)
                image, lossy = src.image, src.fmt not in ("PNG", "TIFF", "BMP")
                both = (smart_crop.find(image, True, lossy), smart_crop.find(image, False, lossy))
                hdr = smart_crop.hdr_of(path) if both[1].trimmed else ""
                if hdr == "gain":
                    gains.append(path)
                small = b""
                if both[1].trimmed:
                    pic = image.convert("RGB")
                    pic.thumbnail((2 * TILE, 2 * TILE))
                    q = QImage(pic.tobytes("raw", "RGB"), pic.width, pic.height, pic.width * 3, QImage.Format.Format_RGB888)
                    buf = QBuffer()
                    buf.open(QBuffer.OpenModeFlag.WriteOnly)
                    q.save(buf, "JPG", 82)
                    small = bytes(buf.data())
                self._tell("found", (path, both, small, hdr))
            except batch_crop.CropError as e:
                self._tell("problem", (path, str(e)))
            except Exception as e:  # noqa: BLE001 — one bad photo never stops the rest
                self._tell("problem", (path, f"{type(e).__name__}: {e}"))

        def work() -> None:
            photos = smart_crop.photos_under(self.paths)
            self._tell("range", photos)
            list(self.pool.map(one, photos))
            kept = True
            if gains:
                self._tell("note", "Checking whether this Mac can keep HDR through a crop…")
                kept = smart_crop.can_keep_hdr()
            self._tell("scanned", kept)

        threading.Thread(target=work, name="smart-crop-scan", daemon=True).start()

    def _tell(self, what: str, value=None) -> None:
        try:
            self.bridge.told.emit(what, value)
        except RuntimeError:
            pass

    def _told(self, what: str, value) -> None:
        if what == "range":
            self.order = list(value)
            self.bar.setRange(0, max(1, len(self.order)))
            self.bar.setValue(0)
        elif what == "found":
            path, both, small, hdr = value
            self.found[path] = both
            self.hdr[path] = hdr
            if small:
                self.small[path] = small
            self.ticked[path] = both[0].sure and both[1].sure
            self._step()
        elif what == "note":
            self.status.setText(value)
        elif what == "problem":
            path, why = value
            self.problems[path] = why
            self._step()
        elif what == "scanned":
            self.hdr_kept = bool(value)
            if not self.hdr_kept:                          # their HDR would be lost: not without the person's word
                for path, hdr in self.hdr.items():
                    if hdr == "gain":
                        self.ticked[path] = False
            self.scanning = False
            self.bar.hide()
            self._fill()
            self._say()
        elif what == "preview":
            path, image = value
            item = self.grid.currentItem()
            if item is not None and item.data(KEY) == path:
                self._draw_preview(path, image)
        elif what == "cropped":
            i, path, result, err = value
            if err:
                self._failed.append((path, err))
            else:
                self._done.append((path, result))
            self.bar.setValue(i + 1)
            self.status.setText(f"Cropping {min(i + 2, self._total):,} of {self._total:,}…")
        elif what == "finished":
            self._finished()

    def _step(self) -> None:
        n = len(self.found) + len(self.problems)
        self.bar.setValue(n)
        if n % 40 == 0 or n == len(self.order):
            self.status.setText(f"Looked at {n:,} of {len(self.order):,} photos — {self._count('crop') + self._count('check'):,} "
                                "with black bars so far…")
            if n % 200 == 0:
                self._fill()

    def _hdr_lost(self, path: str) -> bool:
        """An iPhone HDR photo on a Mac that can't write its gain map back: cropping it would leave it standard range."""
        return self.hdr.get(path) == "gain" and not self.hdr_kept

    def _why(self, path: str) -> str:
        f = self.of(path)
        if self._hdr_lost(path):
            import gainmap
            return ("HDR photo — this Mac can't keep its HDR through a crop" + (f" ({gainmap.problem})" if gainmap.problem else "")
                    + "; ticked, it's cropped in standard range (the colours stay, the extra brightness goes)")
        return f.note if f is not None else ""

    def _kind(self, path: str) -> str:
        f = self.of(path)
        if f is None or not f.trimmed:
            return "none"
        return "crop" if f.sure and not self._hdr_lost(path) else "check"

    def _count(self, kind: str) -> int:
        return sum(1 for p in self.found if self._kind(p) == kind)

    def _say(self) -> None:
        crop, check, none = self._count("crop"), self._count("check"), self._count("none")
        bits = [f"{crop:,} screenshot{'' if crop == 1 else 's'} with black bars"]
        if check:
            bits.append(f"{check:,} to check first (not ticked)")
        hdr = sum(1 for p in self.found if self.hdr.get(p) and self._kind(p) != "none")
        if hdr:
            bits.append(f"{hdr:,} HDR ({'their HDR is kept' if self.hdr_kept or not any(self._hdr_lost(p) for p in self.found) else 'HDR can’t be kept on this Mac — under Check First'})")
        bits.append(f"{none:,} with nothing to crop")
        if self.problems:
            bits.append(f"{len(self.problems):,} couldn't be read")
        self.status.setText(("Stopped. " if self.stop_flag.is_set() else "") + "Found " + ", ".join(bits)
                            + ". The lit part of each is what's kept; untick any that look wrong.")
        self._update()

    # -- the list
    def _shown(self) -> list[str]:
        key = self.show_box.currentData()
        return [p for p in self.order if p in self.found and (key == "all" or self._kind(p) == key)]

    def _fill(self) -> None:
        current = self.grid.currentItem().data(KEY) if self.grid.currentItem() is not None else None
        rows = self._shown()
        self.shown_note.setText(f"the first {MOST:,} of {len(rows):,}" if len(rows) > MOST else f"{len(rows):,}")
        self.grid.blockSignals(True)
        self.grid.clear()
        pick = None
        for path in rows[:MOST]:
            item = QListWidgetItem()
            item.setData(KEY, path)
            item.setSizeHint(QSize(TILE + 18, TILE + 48))
            self._dress(item)
            self.grid.addItem(item)
            if path == current:
                pick = item
        self.grid.blockSignals(False)
        if pick is not None:
            self.grid.setCurrentItem(pick)
        elif self.grid.count():
            self.grid.setCurrentRow(0)
        else:
            self._show_item(None)
        self._update()

    def _dress(self, item: QListWidgetItem) -> None:
        path = item.data(KEY)
        f = self.of(path)
        name = os.path.basename(path)
        if f is not None and f.trimmed:
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if self.ticked.get(path) else Qt.CheckState.Unchecked)
            item.setText(f"{name}\n→ {f.pixels[0]:,} × {f.pixels[1]:,}" + (" · HDR" if self.hdr.get(path) else ""))
            why = self._why(path)
            item.setToolTip(f"{path}\n{f.size[0]:,} × {f.size[1]:,} → {f.pixels[0]:,} × {f.pixels[1]:,}"
                            + (f"\n{why}" if why else ""))
            item.setIcon(QIcon(self._tile(path, f)))
        else:
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
            item.setText(f"{name}\n{f.note if f is not None else ''}")
            item.setToolTip(path)

    def _tile(self, path: str, f: smart_crop.Found) -> QPixmap:
        pm = QPixmap(TILE, TILE)
        pm.fill(QColor(0, 0, 0, 0))
        image = QImage.fromData(self.small.get(path, b""))
        if image.isNull():
            return pm
        pic = QPixmap.fromImage(image).scaled(TILE, TILE, Qt.AspectRatioMode.KeepAspectRatio,
                                              Qt.TransformationMode.SmoothTransformation)
        p = QPainter(pm)
        ox, oy = (TILE - pic.width()) // 2, (TILE - pic.height()) // 2
        p.drawPixmap(ox, oy, _marked(pic, f.rect))
        p.end()
        return pm

    def _item_changed(self, item: QListWidgetItem) -> None:
        path = item.data(KEY)
        if path in self.found and item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
            self.ticked[path] = item.checkState() == Qt.CheckState.Checked
            self._update()

    def _tick_shown(self, on: bool) -> None:
        self.grid.blockSignals(True)
        for path in self._shown():                         # all of them, past the ones the grid has tiles for
            f = self.of(path)
            if f is not None and f.trimmed:
                self.ticked[path] = on
        for r in range(self.grid.count()):
            item = self.grid.item(r)
            if item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                item.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.grid.blockSignals(False)
        self._update()

    def _corners_changed(self, on: bool) -> None:
        self.settings.setValue("smartcrop/corners", on)
        self._fill()

    # -- one photo
    def _show_item(self, item: QListWidgetItem | None) -> None:
        path = item.data(KEY) if item is not None else None
        f = self.of(path) if path else None
        if f is None:
            self.preview.clear()
            self.detail.clear()
            return
        self.preview.setText("Loading…")
        if f.trimmed:
            x, y, w, h = f.rect
            cut = [f"{round(v * side):,} px off the {name}" for v, side, name in
                   ((y, f.size[1], "top"), (1 - y - h, f.size[1], "bottom"), (x, f.size[0], "left"),
                    (1 - x - w, f.size[0], "right")) if v > batch_crop.EDGE]
            text = (f"<b>{os.path.basename(path)}</b><br>{f.size[0]:,} × {f.size[1]:,} → <b>{f.pixels[0]:,} × "
                    f"{f.pixels[1]:,}</b> — {', '.join(cut)}" + (" · rounded corners trimmed" if f.rounded else "")
                    + {"gain": " · HDR photo", "deep": " · 10-bit HDR"}.get(self.hdr.get(path, ""), "")
                    + (f"<br><span style='color:#FF9F0A'>{self._why(path)}</span>" if self._why(path) else ""))
        else:
            text = f"<b>{os.path.basename(path)}</b><br>{f.size[0]:,} × {f.size[1]:,} — {f.note or 'nothing to crop'}"
        self.detail.setText(text)

        def load(path=path) -> None:
            try:
                im = batch_crop.open_upright(path).image.convert("RGB")
                im.thumbnail((1500, 1500))
                image = QImage(im.tobytes("raw", "RGB"), im.width, im.height, im.width * 3,
                               QImage.Format.Format_RGB888).copy()
            except Exception:  # noqa: BLE001
                image = QImage()
            self._tell("preview", (path, image))

        self.pool.submit(load)

    def _draw_preview(self, path: str, image: QImage) -> None:
        f = self.of(path)
        if image.isNull() or f is None:
            self.preview.setText("This photo couldn't be opened.")
            return
        before = QPixmap.fromImage(image)
        w, h = max(200, self.preview.width()), max(200, self.preview.height())
        if not f.trimmed:
            self.preview.setPixmap(before.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatio,
                                                 Qt.TransformationMode.SmoothTransformation))
            return
        x, y, cw, ch = f.rect
        after = before.copy(round(x * before.width()), round(y * before.height()),
                            max(1, round(cw * before.width())), max(1, round(ch * before.height())))
        half = (w - 24) // 2
        a = _marked(before.scaled(half, h - 22, Qt.AspectRatioMode.KeepAspectRatio,
                                  Qt.TransformationMode.SmoothTransformation), f.rect)
        b = after.scaled(half, h - 22, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        pm = QPixmap(w, h)
        pm.fill(QColor(0, 0, 0, 0))
        p = QPainter(pm)
        p.setPen(self.palette().color(self.foregroundRole()))
        for pic, left, label in ((a, 0, "The screenshot"), (b, half + 24, "Cropped")):
            p.drawText(left, 0, half, 18, Qt.AlignmentFlag.AlignCenter, label)
            p.drawPixmap(left + (half - pic.width()) // 2, 22 + (h - 22 - pic.height()) // 2, pic)
        p.end()
        self.preview.setPixmap(pm)

    # -- cropping
    def to_crop(self) -> list[str]:
        return [p for p in self.order if self.ticked.get(p) and self.of(p) is not None and self.of(p).trimmed]

    def _update(self) -> None:
        n = len(self.to_crop())
        self.crop_btn.setText(f"Crop {n:,} Screenshot{'' if n == 1 else 's'}")
        self.crop_btn.setEnabled(bool(n) and not self.running and not self.scanning)
        self.stop_btn.setEnabled(self.running or self.scanning)
        for b in (self.all_btn, self.none_btn, self.corners_box, self.replace_btn, self.new_btn):
            b.setEnabled(not self.running)

    def crop(self) -> None:
        todo = [(p, self.of(p), not self._hdr_lost(p)) for p in self.to_crop()]   # (ticked though its HDR can't be
                                                                                    # kept: the person's word)
        if not todo or self.running:
            return
        as_new = self.new_btn.isChecked()
        self.settings.setValue("smartcrop/as_new", as_new)
        self.running = True
        self.stop_flag.clear()
        self._done: list[tuple[str, str]] = []
        self._failed: list[tuple[str, str]] = []
        self._as_new, self._total = as_new, len(todo)
        self.bar.setRange(0, len(todo))
        self.bar.setValue(0)
        self.bar.show()
        self.status.setText(f"Cropping 1 of {len(todo):,}…")
        self._update()

        def work() -> None:
            for i, (path, found, keep_hdr) in enumerate(todo):
                if self.stop_flag.is_set():
                    break
                result, err = "", ""
                try:
                    result = smart_crop.crop(path, found, replace=not as_new, keep_hdr=keep_hdr)
                except (batch_crop.CropError, OSError) as e:
                    err = str(e)
                except Exception as e:  # noqa: BLE001 — one bad photo never stops the rest
                    err = f"{type(e).__name__}: {e}"
                self._tell("cropped", (i, path, result, err))
            self._tell("finished", None)

        threading.Thread(target=__import__("edit_undo").batched(work), name="smart-crop", daemon=True).start()

    def _finished(self) -> None:
        self.running = False
        self.bar.hide()
        done, failed = list(self._done), list(self._failed)
        for path, _result in done:                         # cropped: no longer a screenshot with bars
            self.ticked[path] = False
            if not self._as_new:
                self.found.pop(path, None)
                self.small.pop(path, None)
                if path in self.order:
                    self.order.remove(path)
        self.on_done(done, self._as_new, len(failed))
        n = len(done)
        self.status.setText(f"Cropped {n:,} screenshot{'' if n == 1 else 's'}"
                            + (" — saved beside the originals" if self._as_new and n else "")
                            + (f"; {len(failed):,} couldn't be" if failed else "")
                            + ("." if self._as_new or not n else ". ⌘Z in the main window brings the originals back."))
        if failed:
            lines = "\n".join(f"• {os.path.basename(p)} — {why}" for p, why in failed[:12])
            more = f"\n…and {len(failed) - 12} more" if len(failed) > 12 else ""
            QMessageBox.warning(self, "Some Screenshots Weren't Cropped",
                                f"Cropped {n:,} of {self._total:,}. These were left as they were:\n\n{lines}{more}")
        self._fill()

    def closeEvent(self, event) -> None:  # noqa: N802
        self.stop_flag.set()
        self.pool.shutdown(wait=False, cancel_futures=True)
        super().closeEvent(event)


def _marked(pic: QPixmap, rect: batch_crop.Rect) -> QPixmap:
    """The screenshot with what's kept lit, the rest dimmed, and the crop outlined."""
    out = QPixmap(pic)
    p = QPainter(out)
    x, y, w, h = (round(rect[0] * pic.width()), round(rect[1] * pic.height()),
                  round(rect[2] * pic.width()), round(rect[3] * pic.height()))
    dim = QColor(20, 20, 24, 170)
    for box in ((0, 0, pic.width(), y), (0, y + h, pic.width(), pic.height() - y - h),
                (0, y, x, h), (x + w, y, pic.width() - x - w, h)):
        if box[2] > 0 and box[3] > 0:
            p.fillRect(*box, dim)
    p.setPen(QPen(QColor("#FFD60A"), 2))
    p.drawRect(x, y, max(1, w - 1), max(1, h - 1))
    p.end()
    return out
