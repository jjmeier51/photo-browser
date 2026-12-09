"""Photo Browser for Mac's Reframe window — move the camera a little after the photo was taken (Apple's Reframe,
rebuilt on the Mac; the work is `reframe.py`, the plan `docs/reframe-plan.md`). Right-click a photo ▸ Edit ▸
Reframe…, or Photos ▸ Retouch ▸ Reframe….

- **Camera Angle** turns the camera up or down. A photo of someone taken from above, looking down, makes them
  look shorter — the head nearer the camera than the feet. **Level** turns the camera to level (an iPhone photo
  says how far it looked down — its motion sensor's reading in the maker note — else set it by eye): a standing
  person gets their true proportions back, and nothing is made up — the edges the turn opens are cropped off
  (**Crop the Edges**, on by default; off, they're filled in, and only a small turn fits the limit).
- **Drag the photo** and the point of view moves: left and right walk round the subject; **up and down raise or
  lower the camera** (drag up to lower it — the horizon comes down, the floor flattens) while it keeps its angle.
  **Scroll** (or pinch) to step closer or back. Arrow keys nudge (⇧ for bigger steps).
- While moving, what the camera never saw shows as a **checkerboard**; let go and, a moment later, it's filled in
  from the photo itself (the preview — the saved photo is filled again at full size). **Show Holes** (H) keeps
  the checkerboard; **Compare** (hold Space or the button) shows the original.
- **How far** fills as the made-up part grows; at `reframe.BUDGET` the move stops there — further would mean
  inventing too much of the picture.
- **Save as New** puts "name (reframed).ext" beside the photo: filled at full size (up to `reframe.SAVE_MOST`
  pixels), the original's format, metadata, dates and tags (batch_crop's saving), HDR gain map moved with the
  picture, tagged "reframed" (the Pane's `on_done`). The original is never changed. A 10- or 12-bit HDR HEIC is
  moved and filled at its own depth (`reframe.deep_picture`, `batch_crop.encode_deep_like`); an HDR photo whose
  gain map this Mac can't write back is saved in standard range only after asking.

The depth model (99 MB) is downloaded on first use, after asking. Every bit of work is on worker threads; the
window only draws.
"""
from __future__ import annotations

import os
import threading
from typing import Callable

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, QSettings, Qt, Signal
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton,
                               QSlider, QVBoxLayout, QWidget)

import batch_crop
import lama
import matte
import reframe as rf

DRAG = 480                     # px on the long side while dragging (fast)
PREVIEW = 900                  # px on the long side when still
SLIDE = 0.10                   # a drag across the whole picture slides the background this share of its width
STEP_Z = 0.02                  # one wheel notch steps this share of the way to the subject
MOST_Z = 0.35
NUDGE, NUDGE_BIG = 0.002, 0.01
SETTLE = 0.5                   # s still before the preview is filled in
DEPTH_KEY = "reframe/own_depth"
CROP_KEY = "reframe/crop"
TILT_MOST = 40.0               # degrees the camera can be turned up (or down) at most


def qimage_rgb(arr: np.ndarray) -> QImage:
    a = np.ascontiguousarray(arr)
    h, w = a.shape[:2]
    return QImage(a.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()


def _sized(rgb: np.ndarray, side: int) -> np.ndarray:
    from PIL import Image
    h, w = rgb.shape[:2]
    s = min(1.0, side / max(h, w))
    if s >= 1.0:
        return rgb
    return np.asarray(Image.fromarray(rgb).resize((max(1, round(w * s)), max(1, round(h * s))), Image.LANCZOS))


class _Signals(QObject):
    loaded = Signal(object, str)          # dict, or None + why ("model" when the model is needed)
    status = Signal(str)
    rendered = Signal(object)             # (gen, view, Rendered, limited, quick)
    previewed = Signal(object)            # (gen, view, filled rgb)
    progress = Signal(float)
    saved = Signal(str, str)              # path written ("" when it failed), why


class _Canvas(QWidget):
    """The picture, fitted; reports drags (in fractions of the picture's size), wheel steps and pinches."""
    dragged = Signal(float, float, bool)  # dx, dy as shares of the picture's width/height; done
    stepped = Signal(float)               # + towards the subject

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.pm: QPixmap | None = None
        self.glow = 0.0
        self._from: QPointF | None = None
        self.setMinimumSize(480, 360)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def show_rgb(self, rgb: np.ndarray) -> None:
        self.pm = QPixmap.fromImage(qimage_rgb(rgb))
        self.update()

    def _rect(self) -> QRectF:
        if self.pm is None or self.pm.isNull():
            return QRectF()
        pw, ph = self.pm.width(), self.pm.height()
        s = min(self.width() / pw, self.height() / ph)
        w, h = pw * s, ph * s
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(28, 28, 30))
        if self.pm is not None:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            r = self._rect()
            p.drawPixmap(r, self.pm, QRectF(self.pm.rect()))
            if self.glow > 0:                                   # the move's limit, shown at the picture's edge
                c = QColor(255, 159, 10, int(200 * self.glow))
                pen = p.pen()
                pen.setColor(c)
                pen.setWidthF(4)
                p.setPen(pen)
                p.drawRect(r.adjusted(2, 2, -2, -2))

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton:
            self._from = e.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def _delta(self, e) -> tuple[float, float]:
        r = self._rect()
        d = e.position() - self._from
        return d.x() / max(r.width(), 1), d.y() / max(r.height(), 1)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if self._from is not None:
            self.dragged.emit(*self._delta(e), False)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if self._from is not None and e.button() == Qt.MouseButton.LeftButton:
            self.dragged.emit(*self._delta(e), True)
            self._from = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)

    def wheelEvent(self, e) -> None:  # noqa: N802
        steps = e.angleDelta().y() / 120.0 or e.pixelDelta().y() / 40.0
        if steps:
            self.stepped.emit(steps)

    def event(self, e) -> bool:
        if e.type() == e.Type.NativeGesture and e.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
            self.stepped.emit(e.value() * 10)
            return True
        return super().event(e)


class _Worker(threading.Thread):
    """Renders the latest view asked for (older asks are dropped), keeps a move within the budget, and fills a
    still view's preview after `SETTLE` seconds — given up as soon as something new is asked."""

    def __init__(self, sig: _Signals) -> None:
        super().__init__(daemon=True)
        self.sig = sig
        self.cond = threading.Condition()
        self.want: tuple | None = None      # (gen, view, base, quick)
        self.stop = False
        self.crop = True
        self.quick_scene: rf.Scene | None = None
        self.scene: rf.Scene | None = None

    def ask(self, gen: int, view: rf.View, base: rf.View, quick: bool) -> None:
        with self.cond:
            self.want = (gen, view, base, quick)
            self.cond.notify()

    def end(self) -> None:
        with self.cond:
            self.stop = True
            self.cond.notify()

    def _asked(self) -> bool:
        return self.stop or self.want is not None

    def _within(self, scene: rf.Scene, view: rf.View, base: rf.View) -> tuple[rf.View, rf.Rendered, bool]:
        crop = self.crop
        r = rf.render(scene, view, crop=crop)
        if r.share <= rf.BUDGET:
            return view, r, False
        lo, hi = base, view
        best = (base, rf.render(scene, base, crop=crop))
        for _ in range(4):                                   # as near the asked move as the budget allows
            mid = rf.View((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, (lo.z + hi.z) / 2, (lo.tilt + hi.tilt) / 2)
            m = rf.render(scene, mid, crop=crop)
            if m.share <= rf.BUDGET:
                lo, best = mid, (mid, m)
            else:
                hi = mid
        return best[0], best[1], True

    def run(self) -> None:
        while True:
            with self.cond:
                while not self._asked():
                    self.cond.wait()
                if self.stop:
                    return
                gen, view, base, quick = self.want
                self.want = None
            scene = self.quick_scene if quick else self.scene
            if scene is None:
                continue
            try:
                got, r, limited = self._within(scene, view, base)
            except Exception as e:  # noqa: BLE001 — shown, never a crash
                self.sig.status.emit(f"Couldn't draw that view: {e}")
                continue
            self.sig.rendered.emit((gen, got, r, limited, quick))
            if quick or not got.moved:
                continue
            with self.cond:
                self.cond.wait(SETTLE)
                if self._asked():
                    continue
            self.sig.status.emit("Filling in what the camera never saw…")
            try:
                filled = rf.fill(r, scene.pivot, cancelled=self._asked)
            except Exception as e:  # noqa: BLE001
                self.sig.status.emit(f"Couldn't fill the preview: {e}")
                continue
            if not self._asked():
                self.sig.previewed.emit((gen, got, filled))


class ReframeWindow(QDialog):
    """`on_done(written)` runs on the UI thread after a save, with the new photo's path."""

    def __init__(self, parent: QWidget | None, path: str, settings: QSettings,
                 on_done: Callable[[str], None]) -> None:
        super().__init__(parent)
        self.path, self.settings, self.on_done = path, settings, on_done
        self.src = None
        self.full: np.ndarray | None = None
        self.alpha: np.ndarray | None = None
        self.z_small: np.ndarray | None = None
        self.own: np.ndarray | None = None
        self.f = 0.0
        self.pivot = 1.0
        self.view = rf.View()
        self.drag_from = rf.View()
        self.gen = 0
        self.last: rf.Rendered | None = None
        self.filled: np.ndarray | None = None
        self.original_rgb: np.ndarray | None = None
        self.comparing = False
        self._dragging = False
        self._setting_tilt = False
        self.running = False                 # the depth being worked out, or the model downloading
        self.saving = False
        self._stop = threading.Event()
        self._sig = _Signals()
        self._sig.loaded.connect(self._loaded)
        self._sig.status.connect(self._status)
        self._sig.rendered.connect(self._rendered)
        self._sig.previewed.connect(self._previewed)
        self._sig.progress.connect(lambda f: self.bar.setValue(int(f * 100)))
        self._sig.saved.connect(self._saved)
        self.worker = _Worker(self._sig)
        self.worker.start()

        self.setWindowTitle(f"Reframe — {os.path.basename(path)}")
        self.resize(1120, 860)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)

        top = QHBoxLayout()
        self.hint = QLabel("Drag to move the point of view — up lowers the camera · scroll to step closer or back",
                           objectName="SheetSub")
        top.addWidget(self.hint, 1)
        self.own_box = QCheckBox("Use the photo's own depth")
        self.own_box.setToolTip("This photo carries a depth map of its own (an iPhone Portrait photo) — use it "
                                "instead of the estimated one")
        self.own_box.hide()
        self.own_box.toggled.connect(self._depth_changed)
        top.addWidget(self.own_box)
        self.holes_box = QCheckBox("Show Holes")
        self.holes_box.setToolTip("Show what the camera never saw as a checkerboard, instead of the filled preview (H)")
        self.holes_box.toggled.connect(lambda _on: self._show())
        top.addWidget(self.holes_box)
        self.compare_btn = QPushButton("Compare")
        self.compare_btn.setAutoDefault(False)
        self.compare_btn.setToolTip("Press and hold to see the original (or hold Space)")
        self.compare_btn.pressed.connect(lambda: self._compare(True))
        self.compare_btn.released.connect(lambda: self._compare(False))
        top.addWidget(self.compare_btn)
        self.reset_btn = QPushButton("Reset")
        self.reset_btn.setAutoDefault(False)
        self.reset_btn.setToolTip("Back to the photo as it was taken (⌘0)")
        self.reset_btn.clicked.connect(self.reset)
        top.addWidget(self.reset_btn)
        lay.addLayout(top)

        angle = QHBoxLayout()
        angle.addWidget(QLabel("Camera Angle"))
        self.tilt = QSlider(Qt.Orientation.Horizontal)
        self.tilt.setRange(int(-TILT_MOST * 2), int(TILT_MOST * 2))       # half degrees
        self.tilt.setFixedWidth(260)
        self.tilt.setToolTip("Turn the camera up (right) or down (left). A photo taken looking down at someone is level "
                             "when it's turned up as far as it looked down")
        self.tilt.valueChanged.connect(self._tilted)
        angle.addWidget(self.tilt)
        self.tilt_label = QLabel("As taken")
        self.tilt_label.setMinimumWidth(150)
        angle.addWidget(self.tilt_label)
        self.level_btn = QPushButton("Level")
        self.level_btn.setAutoDefault(False)
        self.level_btn.setToolTip("Turn the camera to level — a standing person's true proportions (L)")
        self.level_btn.clicked.connect(self.level)
        angle.addWidget(self.level_btn)
        self.sensor = QLabel("", objectName="SheetSub")
        angle.addWidget(self.sensor, 1)
        self.crop_box = QCheckBox("Crop the Edges")
        self.crop_box.setToolTip("Crop off what the new camera sees past the photo's edges, rather than make it up")
        self.crop_box.setChecked(str(self.settings.value(CROP_KEY, "true")) == "true")
        self.crop_box.toggled.connect(self._crop_changed)
        angle.addWidget(self.crop_box)
        lay.addLayout(angle)
        self.worker.crop = self.crop_box.isChecked()
        self.looked: float | None = None
        self.hdr = ""                       # "": not HDR; else what kind, and whether it can be kept here

        self.canvas = _Canvas()
        self.canvas.dragged.connect(self._dragged)
        self.canvas.stepped.connect(self._stepped)
        lay.addWidget(self.canvas, 1)

        bottom = QHBoxLayout()
        bottom.addWidget(QLabel("How far"))
        self.meter = QProgressBar()
        self.meter.setRange(0, 100)
        self.meter.setFixedWidth(160)
        self.meter.setTextVisible(False)
        self.meter.setToolTip("How much of the picture has to be made up — the move stops when it's full")
        bottom.addWidget(self.meter)
        self.note = QLabel("Reading the photo…", objectName="SheetSub")
        bottom.addWidget(self.note, 1)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setFixedWidth(200)
        self.bar.setTextVisible(False)
        self.bar.hide()
        bottom.addWidget(self.bar)
        self.close_btn = QPushButton("Cancel")
        self.close_btn.setAutoDefault(False)
        self.close_btn.clicked.connect(self.close)
        self.save_btn = QPushButton("Save as New", objectName="Primary")
        self.save_btn.setAutoDefault(False)
        self.save_btn.setToolTip("Beside the photo, as “… (reframed)” — the original is left as it is")
        self.save_btn.clicked.connect(self.save)
        bottom.addWidget(self.close_btn)
        bottom.addWidget(self.save_btn)
        lay.addLayout(bottom)

        for keys, slot in (("Left", lambda: self._nudge(1, 0, False)), ("Right", lambda: self._nudge(-1, 0, False)),
                           ("Up", lambda: self._nudge(0, 1, False)), ("Down", lambda: self._nudge(0, -1, False)),
                           ("Shift+Left", lambda: self._nudge(1, 0, True)), ("Shift+Right", lambda: self._nudge(-1, 0, True)),
                           ("Shift+Up", lambda: self._nudge(0, 1, True)), ("Shift+Down", lambda: self._nudge(0, -1, True)),
                           ("H", self.holes_box.toggle), ("Ctrl+0", self.reset), ("Ctrl+S", self.save),
                           ("L", self.level),
                           ("Escape", self.close)):
            QShortcut(QKeySequence(keys), self).activated.connect(slot)
        self._refresh()
        self._load()

    # ------------------------------------------------------------------ loading
    def _load(self, fetch: bool = False) -> None:
        sig, path, stop = self._sig, self.path, self._stop
        self.running = True
        self._refresh()

        def work() -> None:
            try:
                if fetch:
                    rf.download(lambda t: sig.status.emit(t), stop.is_set)
                    matte.download(lambda t: sig.status.emit(t), stop.is_set)
                    lama.download(lambda t: sig.status.emit(t), stop.is_set)
                src = batch_crop.open_upright(path)
                full = np.asarray(src.image.convert("RGB")).copy()
                h, w = full.shape[:2]
                if h * w > rf.SAVE_MOST:
                    full = _sized(full, int(max(h, w) * (rf.SAVE_MOST / (h * w)) ** 0.5))
                own = rf.own_depth(path, (w, h))
                import gainmap
                kind = gainmap.sniff(path)
                hdr = ("deep" if batch_crop.deep_bits(path) else
                       ("kept" if gainmap.can_keep(path) else "lost") if kind else "")
                if not rf.runtime_ok():
                    sig.loaded.emit(None, "Reframe needs onnxruntime. Quit Photo Browser for Mac and open "
                                          "“Photo Browser for Mac.command” again — it installs it.")
                    return
                if not rf.installed() or not matte.installed() or not lama.installed():
                    sig.loaded.emit(None, "model")
                    return
                sig.status.emit("Working out how far away everything is…")
                inv = rf.estimate(full)
                sig.status.emit("Cutting out the subject…")
                try:
                    alpha = matte.matte(full)
                finally:
                    matte.release()
                sig.loaded.emit({"src": src, "full": full, "inv": inv, "own": own, "hdr": hdr, "alpha": alpha,
                                 "looked": rf.looked_down(src.exif),
                                 "f": rf.focal_px(src.exif, max(h, w)), "long": max(h, w)}, "")
            except Exception as e:  # noqa: BLE001 — shown, never a crash
                sig.loaded.emit(None, str(e))
        threading.Thread(target=work, daemon=True).start()

    def _loaded(self, got, why: str) -> None:
        self.running = False
        if got is None:
            if why == "model" and not self._stop.is_set():
                mb = (rf.download_size() + matte.download_size() + lama.download_size()) / 1e6
                ask = QMessageBox.question(
                    self, "Reframe", f"Reframe needs three models ({mb:.0f} MB in all): Depth Anything V2 Small "
                    "(Apache-2.0), which works out how far away everything is; BiRefNet (MIT), which cuts out the "
                    "subject, hair included, so it moves without leaving a trace; and LaMa (Apache-2.0), which fills "
                    "in what the camera never saw. Downloaded once from Hugging Face and checked before they're kept. "
                    "Your photos never leave this Mac.\n\nDownload them now?")
                if ask == QMessageBox.StandardButton.Yes:
                    self._load(fetch=True)
                    return
                self.reject()
                return
            if why and not self._stop.is_set():
                QMessageBox.warning(self, "Reframe", f"Couldn't reframe “{os.path.basename(self.path)}”: {why}")
            self.reject()
            return
        self.src, self.full = got["src"], got["full"]
        self.inv, self.own, self.f_full, self.full_long = got["inv"], got["own"], got["f"], got["long"]
        self.alpha = got["alpha"]
        self.looked, self.hdr = got["looked"], got["hdr"]
        if self.looked is not None:
            way = "down" if self.looked >= 0 else "up"
            self.sensor.setText(f"Taken looking {way} {abs(self.looked):.0f}° (the iPhone's motion sensor)")
        else:
            self.sensor.setText("No motion sensor reading — level it by eye")
        if self.own is not None:
            self.own_box.blockSignals(True)
            self.own_box.setChecked(str(self.settings.value(DEPTH_KEY, "false")) == "true")
            self.own_box.blockSignals(False)
            self.own_box.show()
        self._build_scenes()
        self.original_rgb = _sized(self.full, PREVIEW)
        self.canvas.show_rgb(self.original_rgb)
        self._status("")
        self._refresh()

    def _build_scenes(self) -> None:
        inv = self.own if (self.own is not None and self.own_box.isChecked()) else self.inv
        self.z_small = rf.distances(inv)
        self.pivot = rf.pivot_of(self.z_small)
        # in two layers — the subject, cut out, over the background with it taken out (`reframe.Layered`)
        self.worker.quick_scene = rf.Layered.of(_sized(self.full, DRAG), self.z_small, self.f_full, self.full_long,
                                                self.pivot, self.alpha)
        self.worker.scene = rf.Layered.of(_sized(self.full, PREVIEW), self.z_small, self.f_full, self.full_long,
                                          self.pivot, self.alpha)

    def _depth_changed(self, on: bool) -> None:
        self.settings.setValue(DEPTH_KEY, "true" if on else "false")
        if self.full is None:
            return
        self._build_scenes()
        self._ask(self.view, self.view, False)

    # ------------------------------------------------------------------ moving
    @property
    def ready(self) -> bool:
        return self.full is not None and not self.saving

    def _ask(self, view: rf.View, base: rf.View, quick: bool) -> None:
        self.gen += 1
        self.filled = None
        self.worker.ask(self.gen, view, base, quick)

    def _dragged(self, dx: float, dy: float, done: bool) -> None:
        if not self.ready:
            return
        if not self._dragging:
            self._dragging = True
            self.drag_from = self.view
        v = self.drag_from
        want = rf.View(v.x - dx * SLIDE, v.y - dy * SLIDE * self._tall(), v.z, v.tilt)
        self._ask(want, self.view, not done)
        if done:
            self._dragging = False

    def _tall(self) -> float:
        h, w = self.full.shape[:2]
        return h / w                          # a share of the height, as a share of the width

    def _stepped(self, steps: float) -> None:
        if not self.ready:
            return
        v = self.view
        z = max(-MOST_Z, min(MOST_Z, v.z + steps * STEP_Z))
        self._ask(rf.View(v.x, v.y, z, v.tilt), v, False)

    def _nudge(self, sx: int, sy: int, big: bool) -> None:
        if not self.ready:
            return
        d = NUDGE_BIG if big else NUDGE
        v = self.view
        self._ask(rf.View(v.x + sx * d, v.y + sy * d, v.z, v.tilt), v, False)

    def reset(self) -> None:
        if not self.ready:
            return
        self._ask(rf.View(), rf.View(), False)

    def _tilted(self, value: int) -> None:
        t = value / 2.0
        self.tilt_label.setText("As taken" if abs(t) < 0.01 else f"Turned {'up' if t > 0 else 'down'} {abs(t):.1f}°"
                                + (" — level" if self.looked is not None and abs(t - self.looked) < 0.3 else ""))
        if not self.ready or self._setting_tilt:
            return
        v = self.view
        if abs(v.tilt - t) > 0.01:
            self._ask(rf.View(v.x, v.y, v.z, t), v, self.tilt.isSliderDown())

    def level(self) -> None:
        """The camera turned to level — by the iPhone's own reading; without one, nothing to go by."""
        if not self.ready or self.looked is None:
            return
        t = max(-TILT_MOST, min(TILT_MOST, self.looked))
        v = self.view
        self._ask(rf.View(v.x, v.y, v.z, t), v, False)

    def _crop_changed(self, on: bool) -> None:
        self.settings.setValue(CROP_KEY, "true" if on else "false")
        self.worker.crop = on
        if self.ready:
            self._ask(self.view, self.view if on else rf.View(), False)   # filling the edges may not fit the limit

    def _rendered(self, got) -> None:
        gen, view, r, limited, quick = got
        self.view, self.last = view, r
        self._setting_tilt = True
        self.tilt.setValue(int(round(view.tilt * 2)))
        self._setting_tilt = False
        self.meter.setValue(min(100, int(r.share / rf.BUDGET * 100)))
        self.canvas.glow = 1.0 if limited else 0.0
        if limited:
            self._status("That's as far as it goes — further would mean making up too much of the picture.")
        else:
            self._status("")
        self._show()
        self._refresh()

    def _previewed(self, got) -> None:
        gen, view, filled = got
        if gen != self.gen or view != self.view:
            return
        self.filled = filled
        self._status("Preview filled in — Save as New does it again at full size.")
        self._show()

    def _show(self) -> None:
        if self.comparing and self.original_rgb is not None:
            self.canvas.show_rgb(self.original_rgb)
            return
        r = self.last
        if r is None:
            return
        if self.filled is not None and not self.holes_box.isChecked():
            self.canvas.show_rgb(r.shown(False, self.filled))
        else:
            self.canvas.show_rgb(r.shown(True))

    def _compare(self, on: bool) -> None:
        self.comparing = on
        self._show()

    def keyPressEvent(self, e) -> None:  # noqa: N802
        if e.key() == Qt.Key.Key_Space and not e.isAutoRepeat():
            self._compare(True)
            return
        super().keyPressEvent(e)

    def keyReleaseEvent(self, e) -> None:  # noqa: N802
        if e.key() == Qt.Key.Key_Space and not e.isAutoRepeat():
            self._compare(False)
            return
        super().keyReleaseEvent(e)

    def _status(self, text: str) -> None:
        if text or self.last is None or not self.view.moved:
            self.note.setText(text or "Drag to move the point of view, or turn the camera.")
            return
        made = f"{self.last.share * 100:.1f}% of the picture to be made up"
        box, (h, w) = self.last.box, self.last.hole.shape
        if box is not None and box != (0, 0, w, h):
            made += f" · {((box[2] - box[0]) * (box[3] - box[1])) / (w * h) * 100:.0f}% of it kept"
        self.note.setText(made + ".")

    def _refresh(self) -> None:
        busy = self.running or self.saving or self.full is None
        self.save_btn.setEnabled(not busy and self.view.moved)
        for b in (self.reset_btn, self.compare_btn, self.holes_box, self.own_box, self.tilt, self.crop_box):
            b.setEnabled(not busy)
        self.level_btn.setEnabled(not busy and self.looked is not None)
        self.close_btn.setText("Stop" if self.saving else "Cancel")

    # ------------------------------------------------------------------ saving
    def save(self) -> None:
        if not self.ready or not self.view.moved:
            return
        if self.hdr == "lost":
            import gainmap
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("Reframe")
            box.setText("This is an HDR photo, and its HDR can't be written on this Mac.")
            box.setInformativeText((gainmap.problem + " " if gainmap.problem else "") + "Save the reframed photo in "
                                   "standard range? The original keeps its HDR either way.")
            ok = box.addButton("Save in Standard Range", QMessageBox.ButtonRole.AcceptRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.exec()
            if box.clickedButton() is not ok:
                return
        self.saving = True
        self._stop.clear()
        self.bar.setValue(0)
        self.bar.show()
        self._status("Moving the camera at full size…")
        self._refresh()
        src, path, sig, stop = self.src, self.path, self._sig, self._stop
        full, z_small, f, long_, pivot, view = self.full, self.z_small, self.f_full, self.full_long, self.pivot, self.view
        crop, deep_hdr = self.crop_box.isChecked(), self.hdr == "deep"
        alpha = self.alpha

        def work() -> None:
            try:
                from PIL import Image
                picture = full
                deep = rf.deep_picture(path) if deep_hdr else None
                if deep is not None:                      # a 10/12-bit HDR photo: moved and filled at its own depth
                    picture = deep[0]
                    if picture.shape[:2] != full.shape[:2]:
                        picture = rf._sized_f(picture, full.shape[1], full.shape[0], Image.LANCZOS)
                scene = rf.Layered.of(picture, z_small, f, long_, pivot, alpha)
                r = rf.render(scene, view, crop=crop)
                del scene, picture
                sig.status.emit("Filling in what the camera never saw…")
                out = r.cropped(rf.fill(r, pivot, lambda p: sig.progress.emit(p), stop.is_set))
                if stop.is_set():
                    sig.saved.emit("", "stopped")
                    return
                sig.status.emit("Saving…")
                if deep is not None:
                    data = batch_crop.encode_deep_like(path, np.clip(np.rint(out), 0, 65535).astype(np.uint16), deep[1])
                else:
                    h, w = r.hole.shape
                    x0, y0, x1, y1 = r.box or (0, 0, w, h)
                    frac = (x0 / w, y0 / h, (x1 - x0) / w, (y1 - y0) / h)
                    data = batch_crop.encode_like(src, Image.fromarray(out, "RGB"),
                                                  gain=rf.gain_through(z_small, f, long_, pivot, view, frac))
                sig.saved.emit(batch_crop.write_beside(path, data, rf.NEW_LABEL), "")
            except Exception as e:  # noqa: BLE001 — shown, never a crash
                sig.saved.emit("", str(e))
        threading.Thread(target=work, daemon=True).start()

    def _saved(self, out: str, why: str) -> None:
        self.saving = False
        self.bar.hide()
        if not out:
            if why != "stopped":
                QMessageBox.warning(self, "Reframe", f"Couldn't save it: {why}")
            self._status("Stopped." if why == "stopped" else "")
            self._refresh()
            return
        self.on_done(out)
        self._finish()
        self.accept()

    # ------------------------------------------------------------------ closing
    def _finish(self) -> None:
        self._stop.set()
        self.worker.end()

    def reject(self) -> None:
        if self.saving:
            self._stop.set()
            self._status("Stopping…")
            return
        if self.view.moved and self.full is not None:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle("Reframe")
            box.setText("Keep the new point of view?")
            box.setInformativeText("Save it as a new photo beside the original — the original is left as it is.")
            keep = box.addButton("Save as New", QMessageBox.ButtonRole.AcceptRole)
            drop = box.addButton("Don't Save", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.setDefaultButton(keep)
            box.exec()
            if box.clickedButton() is keep:
                self.save()
                return
            if box.clickedButton() is not drop:
                return
        self._finish()
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.saving or (self.view.moved and self.full is not None):
            event.ignore()
            self.reject()
            return
        self._finish()
        super().closeEvent(event)
