"""Photo Browser for Mac ▸ Restore and Upscale to PNG… — the window (photo_restore.py does the work).

Finds the small photos among what was selected (folders looked through on a worker thread; a photo that's
already large is counted and left out), offers the three choices — how much larger, the look, how much
cleaning — and **shows a piece of one photo both ways before anything is written** (plainly enlarged beside
restored; ‹ › go through the photos, a click on the small picture moves the piece). Then every photo is made
a new PNG beside its original, one at a time (the networks use every core), with a progress bar and Stop.

The first run downloads the two models (photo_restore.MODELS — about 82 MB, once, checksummed); the person is
told and asked first. Without them the plain way is offered instead.

The main window's `done(pairs, skipped, failed, seconds, plain)` carries each original's tags to its PNG and
adds "upscaled". Nothing here touches an original.
"""
from __future__ import annotations

import os
import threading
import time

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QMessageBox,
                               QProgressBar, QPushButton, QVBoxLayout, QWidget)

import photo_restore as pr

PIECE = 384                 # px a preview piece is shown at (each of the two)
THUMB = 150                 # px the small whole-photo picture's long side
SIZES = ((0, "Auto — the long side to about 2,800 px"), (2, "2×"), (3, "3×"), (4, "4×"))
STAGE = {"restore": (0.0, 0.62, "cleaning"), "enlarge": (0.62, 0.92, "enlarging"), "finish": (0.92, 0.95, "finishing"),
         "save": (0.95, 1.0, "saving")}


class _Bridge(QObject):
    call = Signal(object, object)      # (callback, value) from a worker thread → back on the GUI thread


def _pixmap(im) -> QPixmap:
    rgb = im.convert("RGB")
    data = rgb.tobytes()
    return QPixmap.fromImage(QImage(data, rgb.width, rgb.height, 3 * rgb.width, QImage.Format.Format_RGB888).copy())


class _Spot(QLabel):
    """The whole photo, small, with the previewed piece outlined; a click moves the piece there."""
    picked = Signal(float, float)       # where, as fractions of the photo

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(THUMB, THUMB)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setToolTip("Click to look at another part of the photo")
        self.picture: QPixmap | None = None
        self.box: tuple[float, float, float, float] | None = None      # the piece, as fractions

    def set_photo(self, pix: QPixmap | None, box) -> None:
        self.picture, self.box = pix, box
        self.update()

    def _area(self) -> QRect:
        if self.picture is None:
            return QRect()
        w, h = self.picture.width(), self.picture.height()
        return QRect((self.width() - w) // 2, (self.height() - h) // 2, w, h)

    def paintEvent(self, _event) -> None:  # noqa: N802
        if self.picture is None:
            return
        p = QPainter(self)
        area = self._area()
        p.drawPixmap(area.topLeft(), self.picture)
        if self.box:
            x0, y0, x1, y1 = self.box
            r = QRect(area.x() + int(x0 * area.width()), area.y() + int(y0 * area.height()),
                      max(4, int((x1 - x0) * area.width())), max(4, int((y1 - y0) * area.height())))
            p.setPen(QPen(QColor(0, 0, 0, 160), 3))
            p.drawRect(r)
            p.setPen(QPen(QColor(255, 255, 255), 1))
            p.drawRect(r)
        p.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        area = self._area()
        if area.isEmpty():
            return
        pos: QPoint = event.position().toPoint()
        fx = min(1.0, max(0.0, (pos.x() - area.x()) / area.width()))
        fy = min(1.0, max(0.0, (pos.y() - area.y()) / area.height()))
        self.picked.emit(fx, fy)


class RestoreDialog(QDialog):
    def __init__(self, parent, paths: list[str], settings, done) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        # (`on_done`, never `done`: that's QDialog's own method, which closing the window calls)
        self.paths, self.settings, self.on_done = paths, settings, done
        self.bridge = _Bridge()
        self.bridge.call.connect(lambda cb, value: cb(value))
        self.found: dict[bool, tuple[list[str], int]] = {}          # subfolders too? → (small photos, large ones left out)
        self.running = self.stopping = False
        self.closed = False
        self.at = 0                                                  # which photo the preview shows
        self.where: dict[str, tuple[float, float]] = {}             # a photo's piece, where the person put it
        self.asked = 0                                               # the latest preview asked for (older answers are dropped)
        folders = [p for p in paths if os.path.isdir(p)]
        self.setWindowTitle("Restore and Upscale to PNG")
        self.setMinimumWidth(2 * PIECE + THUMB + 80)

        self.head = QLabel("Looking for small photos…")
        self.head.setWordWrap(True)
        self.deep = QCheckBox("Include subfolders")
        self.deep.setVisible(bool(folders))
        self.deep.setChecked(bool(folders) and self._get("recursive", "false") == "true")
        self.deep.toggled.connect(lambda on: (self._set("recursive", "true" if on else "false"), self._listed()))

        self.size_box = QComboBox()
        for value, text in SIZES:
            self.size_box.addItem(text, value)
        self.size_box.setCurrentIndex(max(0, self.size_box.findData(int(self._get("factor", "0") or 0))))
        self.look = QComboBox()
        for lk in pr.LOOKS:
            self.look.addItem(f"{lk.name} — {lk.about}", lk.key)
        self.look.setCurrentIndex(max(0, self.look.findData(self._get("look", pr.DEFAULT_LOOK))))
        self.clean = QComboBox()
        for key, name, about in pr.CLEANING:
            self.clean.addItem(f"{name} — {about}", key)
        self.clean.setCurrentIndex(max(0, self.clean.findData(self._get("clean", pr.DEFAULT_CLEANING))))
        self.texture = QComboBox()
        for key, name, about, _amount in pr.TEXTURES:
            self.texture.addItem(f"{name} — {about}", key)
        self.texture.setCurrentIndex(max(0, self.texture.findData(self._get("texture", pr.DEFAULT_TEXTURE))))
        for box, key in ((self.size_box, "factor"), (self.look, "look"), (self.clean, "clean"),
                         (self.texture, "texture")):
            box.currentIndexChanged.connect(lambda _i, box=box, key=key: (self._set(key, str(box.currentData())),
                                                                         self._preview()))
        form = QFormLayout()
        form.addRow("Size", self.size_box)
        form.addRow("Look", self.look)
        form.addRow("Clean-up", self.clean)
        form.addRow("Texture", self.texture)

        self.spot = _Spot()
        self.spot.picked.connect(self._moved)
        self.before, self.after = QLabel(), QLabel()
        for lab in (self.before, self.after):
            lab.setFixedSize(PIECE, PIECE)
            lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lab.setStyleSheet("background: rgba(128,128,128,40)")
        self.before_text, self.after_text = QLabel("Plainly enlarged"), QLabel("Restored and upscaled")
        self.which = QLabel("")
        self.which.setWordWrap(True)
        self.prev, self.next = QPushButton("‹"), QPushButton("›")
        for b, step in ((self.prev, -1), (self.next, 1)):
            b.setFixedWidth(34)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _c=False, step=step: self._step(step))
        side = QVBoxLayout()
        side.addWidget(self.spot)
        arrows = QHBoxLayout()
        arrows.addWidget(self.prev)
        arrows.addWidget(self.next)
        arrows.addStretch(1)
        side.addLayout(arrows)
        side.addWidget(self.which)
        side.addStretch(1)
        pieces = QHBoxLayout()
        for lab, text in ((self.before, self.before_text), (self.after, self.after_text)):
            col = QVBoxLayout()
            col.addWidget(lab)
            text.setStyleSheet("color: gray")
            col.addWidget(text)
            pieces.addLayout(col)
        self.preview_row = QWidget()
        row = QHBoxLayout(self.preview_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addLayout(side)
        row.addLayout(pieces)

        how = QLabel("Each photo becomes a new PNG beside it — “name (upscaled).png” — with its EXIF (date, place, "
                     "camera), colour profile, XMP, created and modified dates and tags; the original is not "
                     "touched. Nothing is sharpened and no face is redrawn: the photo is cleaned of compression "
                     "damage and enlarged, only detail that agrees with the photo is kept, and the fine texture "
                     "an enlargement lacks is put back as grain — as much as real photos of this size have.")
        how.setWordWrap(True)
        how.setStyleSheet("color: gray")
        self.models = QLabel("")
        self.models.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.go = QPushButton("Restore")
        self.go.setDefault(True)
        self.go.setEnabled(False)
        self.go.clicked.connect(self.start)
        self.cancel = QPushButton("Cancel")
        self.cancel.setAutoDefault(False)
        self.cancel.clicked.connect(self._cancel)

        lay = QVBoxLayout(self)
        lay.addWidget(self.head)
        lay.addWidget(self.deep)
        lay.addLayout(form)
        lay.addWidget(self.preview_row)
        lay.addWidget(how)
        lay.addWidget(self.models)
        lay.addWidget(self.bar)
        lay.addWidget(self.status)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.cancel)
        buttons.addWidget(self.go)
        lay.addLayout(buttons)
        self._models_label()
        threading.Thread(target=self._count, daemon=True, name="restore-count").start()

    # -- settings
    def _get(self, key: str, default: str) -> str:
        return default if self.settings is None else str(self.settings.value(f"restore/{key}", default))

    def _set(self, key: str, value: str) -> None:
        if self.settings is not None:
            self.settings.setValue(f"restore/{key}", value)

    def choice(self) -> tuple[int, str, str, str]:
        return (int(self.size_box.currentData() or 0), str(self.look.currentData()), str(self.clean.currentData()),
                str(self.texture.currentData()))

    # -- which photos
    def _count(self) -> None:
        def split(found: list[str]) -> tuple[list[str], int]:
            small = [p for p in found if pr.small_enough(p)]
            return small, len(found) - len(small)
        self.bridge.call.emit(self._counted, (False, split(pr.photos_in(self.paths, recursive=False))))
        if any(os.path.isdir(p) for p in self.paths):
            self.bridge.call.emit(self._counted, (True, split(pr.photos_in(self.paths, recursive=True))))

    def _counted(self, value) -> None:
        deep, found = value
        self.found[deep] = found
        self._listed()

    def photos(self) -> list[str]:
        return self.found.get(self.deep.isChecked() and self.deep.isVisible(), ([], 0))[0]

    def _listed(self) -> None:
        if self.running or self.closed:
            return
        here = self.found.get(False)
        if here is None:
            return
        deep = self.found.get(True)
        shown = self.found.get(self.deep.isChecked() and self.deep.isVisible(), here)
        n, large = len(shown[0]), shown[1]
        text = f"{n:,} small photo{'s' if n != 1 else ''} to restore"
        if large:
            text += f" · {large:,} already large (over {pr.MAX_SOURCE_PIXELS / 1e6:.0f} MP), left out"
        if any(os.path.isdir(p) for p in self.paths) and not self.deep.isChecked():
            text += (" · looking in subfolders…" if deep is None else
                     f" · {len(deep[0]) - len(here[0]):,} more in subfolders" if len(deep[0]) > len(here[0]) else "")
        self.head.setText(text + ".")
        self.go.setEnabled(n > 0)
        self.go.setText("Restore" if n <= 1 else f"Restore {n:,} Photos")
        self.at = min(self.at, max(0, n - 1))
        for b in (self.prev, self.next):
            b.setVisible(n > 1)
        if n:
            self._preview()
        else:
            self.status.setText("Nothing here is small enough to need this.")

    # -- tall enough for what it holds
    def _fit(self) -> None:
        """The dialog kept at least as tall as its contents need at this width. Qt sizes a dialog from its
        layout's *minimum*, which counts a word-wrapped note as one line; on a short screen (a new dialog gets
        at most two thirds of it) the notes then took their lines out of the preview, captions over pictures."""
        need = self.layout().totalHeightForWidth(self.width())
        if need > 0 and need != self.minimumHeight():
            self.setMinimumHeight(need)

    def event(self, e) -> bool:
        handled = super().event(e)
        if e.type() in (QEvent.Type.LayoutRequest, QEvent.Type.Show, QEvent.Type.Resize) and self.layout():
            self._fit()
        return handled

    # -- the models
    def _models_label(self) -> None:
        if not pr.runtime_ok():
            self.models.setText("onnxruntime isn't installed (run mac/run.sh once), so the plain way is used: cleaned "
                                "and enlarged, without the networks' detail.")
        elif not pr.installed():
            self.models.setText(f"The first run downloads its two models — {pr.download_size() / 1e6:.0f} MB, once, "
                                "from huggingface.co, each checked before it's kept. They run on this Mac; no photo "
                                "is sent anywhere. Until then the preview shows the plain way.")
        else:
            self.models.setText("")
        self.models.setVisible(bool(self.models.text()))

    # -- the preview
    def _step(self, by: int) -> None:
        n = len(self.photos())
        if n:
            self.at = (self.at + by) % n
            self._preview()

    def _moved(self, fx: float, fy: float) -> None:
        photos = self.photos()
        if photos and not self.running:
            self.where[photos[self.at]] = (fx, fy)
            self._preview()

    def _preview(self) -> None:
        photos = self.photos()
        if not photos or self.running or self.closed:
            return
        path = photos[self.at]
        factor, look_key, clean, texture = self.choice()
        self.asked += 1
        asked = self.asked
        self.which.setText(f"{self.at + 1:,} of {len(photos):,}\n{os.path.basename(path)}")
        self.after_text.setText("Working…")
        spot = self.where.get(path)

        def work() -> None:
            try:
                value = pr.preview_at(path, factor, look_key, clean, pr.nets(), spot, PIECE, texture=texture)
            except pr.RestoreError as e:
                value = str(e)
            except Exception as e:  # noqa: BLE001 — a preview is a courtesy; the run reports its own failures
                value = f"couldn't be previewed ({e})"
            self.bridge.call.emit(self._previewed, (asked, value))
        threading.Thread(target=work, daemon=True, name="restore-preview").start()

    def _previewed(self, value) -> None:
        asked, got = value
        if asked != self.asked or self.closed or self.running:
            return
        if isinstance(got, str):
            self.after.clear()
            self.before.clear()
            self.after_text.setText(got[:1].upper() + got[1:])
            return
        scale = self.devicePixelRatioF()
        for lab, im in ((self.before, got.before), (self.after, got.after)):
            pix = _pixmap(im)
            if pix.width() != PIECE or pix.height() != PIECE:
                pix = pix.scaled(int(PIECE * scale), int(PIECE * scale), Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
                pix.setDevicePixelRatio(scale)
            lab.setPixmap(pix)
        small = _pixmap(got.whole)
        self.spot.set_photo(small, got.box)
        pl = got.plan
        self.before_text.setText(f"Plainly enlarged {pl.factor}×")
        self.after_text.setText(f"Restored and upscaled — {pl.width:,} × {pl.height:,}"
                                + ("" if got.how == "networks" else " (the plain way: no models yet)"))

    # -- the run
    def start(self) -> None:
        photos = list(self.photos())
        if not photos or self.running:
            return
        if pr.runtime_ok() and not pr.installed():
            ask = QMessageBox(self)
            ask.setWindowTitle("Restore and Upscale to PNG")
            ask.setText(f"Download the two models first ({pr.download_size() / 1e6:.0f} MB, once)?")
            ask.setInformativeText("A photo restorer (SCUNet) and an enlarging network (Real-ESRGAN general), from "
                                   "huggingface.co, each checked against its checksum. They run on this Mac — no "
                                   "photo leaves it. Without them the photos are done the plain way.")
            get = ask.addButton("Download", QMessageBox.ButtonRole.AcceptRole)
            plain = ask.addButton("Use the Plain Way", QMessageBox.ButtonRole.DestructiveRole)
            ask.addButton(QMessageBox.StandardButton.Cancel)
            ask.exec()
            if ask.clickedButton() is get:
                fetch = True
            elif ask.clickedButton() is plain:
                fetch = False
            else:
                return
        else:
            fetch = False
        self.running, self.stopping = True, False
        self.asked += 1
        factor, look_key, clean, texture = self.choice()
        for w in (self.go, self.deep, self.size_box, self.look, self.clean, self.texture, self.prev, self.next):
            w.setEnabled(False)
        self.cancel.setText("Stop")
        self.bar.setVisible(True)
        self.bar.setRange(0, len(photos) * 100)
        self.bar.setValue(0)
        started = time.monotonic()

        def work() -> None:
            made, skipped, failed = [], [], []
            plain_way = 0
            if fetch:
                try:
                    pr.download(lambda t: self.bridge.call.emit(self._say, t), lambda: self.stopping)
                except OSError as e:
                    self.bridge.call.emit(self._say, str(e))
                    self.bridge.call.emit(self._finished, (made, skipped, failed, 0.0, 0, str(e)))
                    return
            net = pr.nets()
            for i, path in enumerate(photos):
                if self.stopping:
                    break
                try:
                    m = pr.restore_file(path, factor, look_key, net, clean=clean, texture=texture,
                                        progress=lambda stage, done, i=i, path=path: self.bridge.call.emit(
                                            self._progress, (i, len(photos), path, stage, done)),
                                        stop=lambda: self.stopping)
                    made.append((path, m.path))
                    plain_way += m.how != "networks"
                except pr.Stopped:
                    break
                except pr.Skipped as e:
                    skipped.append((path, str(e)))
                except (pr.RestoreError, OSError) as e:
                    failed.append((path, str(e)))
                except Exception as e:  # noqa: BLE001 — one photo's surprise mustn't end the run
                    failed.append((path, str(e)))
            self.bridge.call.emit(self._finished, (made, skipped, failed, time.monotonic() - started, plain_way, ""))
        threading.Thread(target=work, daemon=True, name="restore-run").start()

    def _say(self, text: str) -> None:
        self.status.setText(text)

    def _progress(self, value) -> None:
        i, n, path, stage, done = value
        lo, hi, word = STAGE.get(stage, (0.0, 1.0, stage))
        self.bar.setValue(int((i + lo + (hi - lo) * max(0.0, min(1.0, done))) * 100))
        self.status.setText(f"{i + 1:,} of {n:,} — {word} {os.path.basename(path)}")

    def _finished(self, value) -> None:
        made, skipped, failed, secs, plain_way, problem = value
        self.running = False
        self.bar.setVisible(False)
        self.cancel.setText("Close")
        self._models_label()
        if made or skipped or failed:
            self.on_done(made, skipped, failed, secs, plain_way)
        if problem:
            self.status.setText(problem)
            for w in (self.go, self.deep, self.size_box, self.look, self.clean, self.texture, self.prev, self.next):
                w.setEnabled(True)
            return
        n = len(made)
        text = f"Made {n:,} PNG{'s' if n != 1 else ''}"
        if plain_way:
            text += f" ({plain_way:,} the plain way)"
        if skipped:
            text += f"; {len(skipped):,} already large, left out"
        if failed:
            text += f"; {len(failed):,} couldn't be ({failed[0][1]})"
        if self.stopping:
            text += " — stopped"
        self.status.setText(text + ".")

    def _cancel(self) -> None:
        if self.running:
            self.stopping = True
            self.status.setText("Stopping…")
        else:
            self.close()

    def reject(self) -> None:
        if self.running:
            self._cancel()
            return
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.running:
            self._cancel()
            event.ignore()
            return
        self.closed = True
        super().closeEvent(event)
