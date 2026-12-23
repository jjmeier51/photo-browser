"""Clip Video (right-click a video ▸ Clip Video… / Video menu / the viewer's ⋯; the engine is `video_clip.py`).

One window, laid out the way the job goes: **the video**, playing, with everything drawn on it — the crop box to
drag by its corners, sides or middle, the stickers to move, size and turn — **the strip** under it (a filmstrip of
the video: drag the two yellow ends to choose the stretch, click anywhere to look there; no limit to how long the
stretch is), and **the choices** beside it (shape, size, frame rate, sound, the stickers). Save Clip writes a new
video beside the original; the original is never touched.

The picture is the player's own frames painted here (`QVideoSink`), not a video widget — a widget's video can't be
drawn over, and a crop box and stickers have to be. Without Qt's player the frames come from ffmpeg, a still at a
time. Stickers are the photo editor's layers (`photo_text`, `sticker_window`): the same packs, sayings, logos, the
person's own, emoji, plain text and the Snapchat caption, placed as fractions of the *cropped* picture — what's
seen on the Stickers side is the clip as it will be. Play goes round the chosen stretch.

Keys: Space play / pause · I and O set the start and end where the video is · ← → a frame, with ⇧ a second ·
⌘Z / ⇧⌘Z · ⌫ takes the chosen sticker off.
"""
from __future__ import annotations

import copy
import os
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QProgressBar, QPushButton, QSizePolicy, QSlider,
                               QToolButton, QVBoxLayout, QWidget)

import batch_crop
import photo_text
import video_clip

ACCENT = QColor(255, 204, 0)                    # the strip's ends, as in the iPhone's trimmer
SHAPES = [("Freeform", None), ("Original", None), ("1:1", 1.0), ("4:5", 4 / 5), ("9:16", 9 / 16), ("16:9", 16 / 9),
          ("3:4", 3 / 4), ("4:3", 4 / 3), ("2:3", 2 / 3), ("3:2", 3 / 2)]
NEAR = 12.0                                     # px: how close counts as on a handle


def clock(seconds: float, fine: bool = True) -> str:
    """0:07.25, 12:03.00, 1:02:03.50 — a moment in the video."""
    total = int(round(max(0.0, float(seconds)) * 100))      # (in hundredths, so 7.996 is 0:08.00, not 0:07.00)
    whole, hundredths = divmod(total, 100)
    h, rest = divmod(whole, 3600)
    m, s = divmod(rest, 60)
    tail = f".{hundredths:02d}" if fine else ""
    return (f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}") + tail


def read_clock(text: str) -> float | None:
    """"1:02:03.5", "2:10", "75.25" → seconds; None for what isn't a time."""
    try:
        parts = [float(p) for p in text.strip().replace(",", ".").split(":")]
    except ValueError:
        return None
    if not parts or len(parts) > 3 or any(p < 0 for p in parts):
        return None
    seconds = 0.0
    for p in parts:
        seconds = seconds * 60 + p
    return seconds


def human(n: float) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{max(1, round(n / 1e6)):,} MB"


@dataclass
class ClipHooks:
    done: Callable[[str, str], None]            # (the video, the clip written) → tags carried, list refreshed, said
    name: str = ""


class _Bridge(QObject):
    thumb = Signal(int, int, object)            # generation, place in the strip, QImage
    still = Signal(int, object)                 # request, QImage (ffmpeg's frame, when there's no player)
    progress = Signal(float)
    finished = Signal(str, str)                 # the clip's path, or "" and why not


# ----------------------------------------------------------------------------- the picture

class _Canvas(QWidget):
    """The video's frame with the crop box (`mode` "crop") or, cropped, the stickers ("stickers") drawn on it."""

    def __init__(self, win: "ClipWindow") -> None:
        super().__init__()
        self.win = win
        self.frame: QImage | None = None
        self.mode = "crop"
        self.drag: dict | None = None
        self.setMinimumSize(480, 320)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)

    # -- geometry
    def shape(self) -> tuple[float, float]:
        """Width and height of what's shown: the whole picture, or the crop."""
        src = self.win.src
        if self.mode == "crop":
            return float(src.width), float(src.height)
        _x, _y, w, h = video_clip.crop_pixels(src, self.win.crop)
        return float(w), float(h)

    def target(self) -> QRectF:
        w, h = self.shape()
        if w <= 0 or h <= 0:
            return QRectF()
        size = QSize(int(w), int(h)).scaled(self.size() - QSize(24, 24), Qt.AspectRatioMode.KeepAspectRatio)
        return QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2, size.width(), size.height())

    def crop_rect(self) -> QRectF:
        t = self.target()
        x, y, w, h = self.win.crop
        return QRectF(t.x() + x * t.width(), t.y() + y * t.height(), w * t.width(), h * t.height())

    # -- painting
    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor(18, 18, 20))
        t = self.target()
        if self.frame is None or self.frame.isNull() or t.isEmpty():
            p.setPen(QColor(160, 160, 165))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.win.waiting_words)
            return
        fw, fh = self.frame.width(), self.frame.height()
        if self.mode == "crop":
            p.drawImage(t, self.frame, QRectF(0, 0, fw, fh))
            r = self.crop_rect()
            self._paint_layers(p, r, chosen=False)
            shade = QPainterPath()
            shade.addRect(t)
            shade.addRect(r)
            p.fillPath(shade, QColor(0, 0, 0, 150))
            p.setPen(QPen(QColor(255, 255, 255, 110), 1))
            for i in (1, 2):
                p.drawLine(QPointF(r.x() + r.width() * i / 3, r.y()), QPointF(r.x() + r.width() * i / 3, r.bottom()))
                p.drawLine(QPointF(r.x(), r.y() + r.height() * i / 3), QPointF(r.right(), r.y() + r.height() * i / 3))
            p.setPen(QPen(QColor(255, 255, 255), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(r)
            p.setBrush(QColor(255, 255, 255))
            for pt in (r.topLeft(), r.topRight(), r.bottomLeft(), r.bottomRight()):
                p.drawEllipse(pt, 5, 5)
            _x, _y, w, h = video_clip.crop_pixels(self.win.src, self.win.crop)
            p.drawText(QPointF(r.x() + 8, r.y() + 18), f"{w:,} × {h:,}")
        else:
            x, y, w, h = self.win.crop
            p.drawImage(t, self.frame, QRectF(x * fw, y * fh, w * fw, h * fh))
            self._paint_layers(p, t, chosen=True)

    def _paint_layers(self, p: QPainter, r: QRectF, chosen: bool) -> None:
        layers = self.win.layers
        if not layers:
            return
        p.save()
        p.setClipRect(r)
        p.translate(r.topLeft())
        for layer in layers:
            photo_text.paint(p, layer, r.width(), r.height())
        p.restore()
        layer = self.win.layer() if chosen else None
        if layer is not None:
            poly = photo_text.outline(layer, r.width(), r.height()).translated(r.topLeft())
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(0, 0, 0, 120), 3))
            p.drawPolygon(poly)
            p.setPen(QPen(QColor(255, 255, 255), 1.2, Qt.PenStyle.DashLine))
            p.drawPolygon(poly)
            if not layer.get("snap"):
                p.setPen(QPen(QColor(0, 0, 0, 160), 1))
                p.setBrush(QColor(10, 132, 255))
                p.drawEllipse(poly[2], 7, 7)

    # -- the pointer
    def _crop_hit(self, pos: QPointF) -> str:
        r = self.crop_rect()
        for name, pt in (("tl", r.topLeft()), ("tr", r.topRight()), ("bl", r.bottomLeft()), ("br", r.bottomRight())):
            if abs(pos.x() - pt.x()) <= NEAR and abs(pos.y() - pt.y()) <= NEAR:
                return name
        if self.win.ratio() is None:
            if abs(pos.y() - r.top()) <= NEAR and r.left() < pos.x() < r.right():
                return "top"
            if abs(pos.y() - r.bottom()) <= NEAR and r.left() < pos.x() < r.right():
                return "bottom"
            if abs(pos.x() - r.left()) <= NEAR and r.top() < pos.y() < r.bottom():
                return "left"
            if abs(pos.x() - r.right()) <= NEAR and r.top() < pos.y() < r.bottom():
                return "right"
        return "move" if r.contains(pos) else ""

    def _handle(self, layer: dict) -> QPointF:
        t = self.target()
        if layer.get("snap"):                   # a caption is never sized or turned
            return QPointF(-1e6, -1e6)
        return photo_text.outline(layer, t.width(), t.height())[2] + t.topLeft()

    def _layer_at(self, pos: QPointF) -> int:
        t = self.target()
        for i in range(len(self.win.layers) - 1, -1, -1):
            if photo_text.hit(self.win.layers[i], t.width(), t.height(), pos.x() - t.x(), pos.y() - t.y()):
                return i
        return -1

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() != Qt.MouseButton.LeftButton or self.win.running:
            return
        pos, t = e.position(), self.target()
        if t.isEmpty():
            return
        if self.mode == "crop":
            what = self._crop_hit(pos)
            if what:
                self.drag = {"kind": "crop", "what": what, "from": pos, "start": self.win.crop, "begun": False}
            return
        layer = self.win.layer()
        if layer is not None and (pos - self._handle(layer)).manhattanLength() < 16:
            cx, cy = layer["x"] * t.width() + t.x(), layer["y"] * t.height() + t.y()
            dist = max(4.0, ((pos.x() - cx) ** 2 + (pos.y() - cy) ** 2) ** 0.5)
            self.drag = {"kind": "size", "size": layer["size"], "angle": layer.get("angle", 0.0), "dist": dist, "begun": False,
                         "dir": photo_text.angle_to(layer, t.width(), t.height(), pos.x() - t.x(), pos.y() - t.y())}
            return
        i = self._layer_at(pos)
        if layer is not None and i != self.win.sel and photo_text.hit(
                layer, t.width(), t.height(), pos.x() - t.x(), pos.y() - t.y()):
            i = self.win.sel                    # the chosen one stays in hand, though another lies over it here
        self.win.choose(i)
        if i >= 0:
            layer = self.win.layers[i]
            u, v = (pos.x() - t.x()) / t.width(), (pos.y() - t.y()) / t.height()
            self.drag = {"kind": "move", "du": layer["x"] - u, "dv": layer["y"] - v, "begun": False}

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        pos, t = e.position(), self.target()
        d = self.drag
        if d is None:
            self._cursor(pos)
            return
        if t.isEmpty():
            return
        if not d["begun"]:
            d["begun"] = True
            self.win.begin()                    # one undo step for the whole drag
        if d["kind"] == "crop":
            du, dv = (pos.x() - d["from"].x()) / t.width(), (pos.y() - d["from"].y()) / t.height()
            what = d["what"]
            if what == "move":
                box = batch_crop.moved(d["start"], du, dv)
            elif what in ("top", "bottom", "left", "right"):
                box = batch_crop.side_moved(what, d["start"], du, dv)
            else:
                box = batch_crop.resized(what, d["start"], du, dv, self.win.ratio())
            self.win.set_crop(box, said=False)
            return
        layer = self.win.layer()
        if layer is None:
            return
        u, v = (pos.x() - t.x()) / t.width(), (pos.y() - t.y()) / t.height()
        if d["kind"] == "move" and layer.get("snap"):       # a caption slides up and down, nothing else
            layer["y"] = min(1.0, max(0.0, v + d["dv"]))
        elif d["kind"] == "move":
            layer["x"] = min(1.2, max(-0.2, u + d["du"]))
            layer["y"] = min(1.2, max(-0.2, v + d["dv"]))
        else:
            px, py = u * t.width(), v * t.height()
            dist = ((px - layer["x"] * t.width()) ** 2 + (py - layer["y"] * t.height()) ** 2) ** 0.5
            layer["size"] = min(0.8, max(0.01, d["size"] * dist / d["dist"]))
            turn = photo_text.angle_to(layer, t.width(), t.height(), px, py) - d["dir"]
            layer["angle"] = round(((d["angle"] + turn + 180) % 360) - 180, 1)
            if abs(layer["angle"]) < 2.0:
                layer["angle"] = 0.0
        self.win.layer_moved()
        self.update()

    def mouseReleaseEvent(self, _e) -> None:  # noqa: N802
        if self.drag is not None:
            self.drag = None
            self.win.summarise()

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802
        if self.mode == "stickers" and self._layer_at(e.position()) >= 0:
            self.win.edit_words()

    def _cursor(self, pos: QPointF) -> None:
        shape = Qt.CursorShape.ArrowCursor
        if self.mode == "crop":
            what = self._crop_hit(pos)
            shape = {"tl": Qt.CursorShape.SizeFDiagCursor, "br": Qt.CursorShape.SizeFDiagCursor,
                     "tr": Qt.CursorShape.SizeBDiagCursor, "bl": Qt.CursorShape.SizeBDiagCursor,
                     "top": Qt.CursorShape.SizeVerCursor, "bottom": Qt.CursorShape.SizeVerCursor,
                     "left": Qt.CursorShape.SizeHorCursor, "right": Qt.CursorShape.SizeHorCursor,
                     "move": Qt.CursorShape.SizeAllCursor}.get(what, shape)
        else:
            layer = self.win.layer()
            if layer is not None and (pos - self._handle(layer)).manhattanLength() < 16:
                shape = Qt.CursorShape.SizeFDiagCursor
            elif self._layer_at(pos) >= 0:
                shape = Qt.CursorShape.OpenHandCursor
        self.setCursor(shape)


# ----------------------------------------------------------------------------- the strip

class _Strip(QWidget):
    """The video as a filmstrip: two yellow ends to drag (the stretch), a white line where the video is, a click
    anywhere to look there. `view` is the part of the video the strip covers — all of it, or around the stretch."""

    seek = Signal(float)
    start_moved = Signal(float)
    end_moved = Signal(float)
    grabbed = Signal()

    def __init__(self, win: "ClipWindow") -> None:
        super().__init__()
        self.win = win
        self.view = (0.0, max(0.1, win.src.duration))
        self.thumbs: dict[int, QImage] = {}
        self.count = 0
        self.drag = ""
        self.setFixedHeight(64)
        self.setMouseTracking(True)

    def x_of(self, t: float) -> float:
        a, b = self.view
        return 12 + (t - a) / max(1e-6, b - a) * (self.width() - 24)

    def t_of(self, x: float) -> float:
        a, b = self.view
        return min(b, max(a, a + (x - 12) / max(1.0, self.width() - 24) * (b - a)))

    def places(self) -> int:
        return max(4, min(40, (self.width() - 24) // 72))

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        body = QRectF(12, 6, self.width() - 24, self.height() - 12)
        clip = QPainterPath()
        clip.addRoundedRect(body, 6, 6)
        p.save()
        p.setClipPath(clip)
        p.fillRect(body, QColor(40, 40, 44))
        n = max(1, self.count)
        w = body.width() / n
        for i, im in self.thumbs.items():
            if im is None or im.isNull() or i >= n:
                continue
            cell = QRectF(body.x() + i * w, body.y(), w + 1, body.height())
            scaled = QSize(im.width(), im.height()).scaled(cell.size().toSize(), Qt.AspectRatioMode.KeepAspectRatioByExpanding)
            sx, sy = (scaled.width() - cell.width()) / 2, (scaled.height() - cell.height()) / 2
            k = im.width() / max(1, scaled.width())
            p.drawImage(cell, im, QRectF(sx * k, sy * k, cell.width() * k, cell.height() * k))
        a, b = self.x_of(self.win.start), self.x_of(self.win.end)
        p.fillRect(QRectF(body.x(), body.y(), max(0.0, a - body.x()), body.height()), QColor(0, 0, 0, 150))
        p.fillRect(QRectF(b, body.y(), max(0.0, body.right() - b), body.height()), QColor(0, 0, 0, 150))
        p.restore()
        p.setPen(QPen(ACCENT, 3))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(a, body.y(), max(2.0, b - a), body.height()), 5, 5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ACCENT)
        for x in (a, b):
            p.drawRoundedRect(QRectF(x - 6, body.y() - 3, 12, body.height() + 6), 4, 4)
        p.setBrush(QColor(60, 50, 0))
        for x in (a, b):
            p.drawRoundedRect(QRectF(x - 1, body.center().y() - 9, 2, 18), 1, 1)
        at = self.x_of(self.win.position)
        if body.left() - 1 <= at <= body.right() + 1:
            p.setPen(QPen(QColor(0, 0, 0, 160), 4))
            p.drawLine(QPointF(at, 2), QPointF(at, self.height() - 2))
            p.setPen(QPen(QColor(255, 255, 255), 2))
            p.drawLine(QPointF(at, 2), QPointF(at, self.height() - 2))

    def _hit(self, x: float) -> str:
        a, b = self.x_of(self.win.start), self.x_of(self.win.end)
        near_a, near_b = abs(x - a) <= NEAR, abs(x - b) <= NEAR
        if near_a and near_b:
            return "start" if x < (a + b) / 2 else "end"
        return "start" if near_a else "end" if near_b else "seek"

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() != Qt.MouseButton.LeftButton or self.win.running:
            return
        self.drag = self._hit(e.position().x())
        if self.drag != "seek":
            self.grabbed.emit()
        self._moved(e.position().x())

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if self.drag:
            self._moved(e.position().x())
        else:
            self.setCursor(Qt.CursorShape.SizeHorCursor if self._hit(e.position().x()) != "seek"
                           else Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, _e) -> None:  # noqa: N802
        self.drag = ""

    def _moved(self, x: float) -> None:
        t = self.t_of(x)
        if self.drag == "start":
            self.start_moved.emit(t)
        elif self.drag == "end":
            self.end_moved.emit(t)
        else:
            self.seek.emit(t)


# ----------------------------------------------------------------------------- the window

class ClipWindow(QWidget):
    def __init__(self, video: str, hooks: ClipHooks, start: float = 0.0, parent=None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.video, self.hooks = video, hooks
        self.src = video_clip.read(video)               # (raises ClipError: the caller says why)
        self.start, self.end = 0.0, self.src.duration
        self.position = min(max(0.0, start), self.src.duration)
        self.crop: tuple[float, float, float, float] = video_clip.FULL
        self.shape_name = "Freeform"
        self.layers: list[dict] = []
        self.sel = -1
        self.undo: list[dict] = []
        self.redo: list[dict] = []
        self.running = False                            # (MainWindow.busy_windows: Quit asks)
        self.stopping = False
        self.waiting_words = "Opening the video…"
        self.bridge = _Bridge()
        self.bridge.thumb.connect(self._thumb_in)
        self.bridge.still.connect(self._still_in)
        self.bridge.progress.connect(self._progress)
        self.bridge.finished.connect(self._finished)
        self._thumb_gen = 0
        self._still_ask = 0
        self._want_ms: int | None = None
        self._syncing = False
        self._closed = threading.Event()
        self.player = None
        self.audio = None
        self.sink = None
        self.setWindowTitle(f"Clip Video — {os.path.basename(video)}")
        self.resize(1220, 780)
        self._build()
        self._keys()
        self._open_player()
        self._seek_timer = QTimer(self)
        self._seek_timer.setInterval(40)
        self._seek_timer.timeout.connect(self._do_seek)
        self._strip_timer = QTimer(self)
        self._strip_timer.setSingleShot(True)
        self._strip_timer.setInterval(250)
        self._strip_timer.timeout.connect(self._make_thumbs)
        self._strip_timer.start()
        self.summarise()
        self.seek(self.position)

    # ------------------------------------------------------------------ building
    def _build(self) -> None:
        root = QHBoxLayout(self)
        left = QVBoxLayout()
        root.addLayout(left, 1)

        sides = QHBoxLayout()
        self.side_group = QButtonGroup(self)
        for i, (key, text, tip) in enumerate((("crop", "Trim and Crop", "Choose the stretch on the strip and drag the box on the video"),
                                              ("stickers", "Stickers", "The clip as it will be — put stickers, words and captions on it"))):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.setCheckable(True)
            b.setObjectName("Scope")
            b.setChecked(i == 0)
            b.clicked.connect(lambda _on=False, k=key: self.set_side(k))
            self.side_group.addButton(b, i)
            sides.addWidget(b)
        sides.addStretch(1)
        self.hint = QLabel()
        self.hint.setObjectName("SheetSub")
        sides.addWidget(self.hint)
        left.addLayout(sides)

        self.canvas = _Canvas(self)
        left.addWidget(self.canvas, 1)

        bar = QHBoxLayout()
        self.play_btn = QPushButton("Play")
        self.play_btn.setToolTip("Play the chosen stretch, round and round (Space)")
        self.play_btn.clicked.connect(self.toggle)
        self.back_btn = QToolButton()
        self.back_btn.setText("◀")
        self.back_btn.setToolTip("Back a frame (←; with ⇧ a second)")
        self.back_btn.setAutoRepeat(True)
        self.back_btn.clicked.connect(lambda: self.step(-1))
        self.fwd_btn = QToolButton()
        self.fwd_btn.setText("▶")
        self.fwd_btn.setToolTip("On a frame (→; with ⇧ a second)")
        self.fwd_btn.setAutoRepeat(True)
        self.fwd_btn.clicked.connect(lambda: self.step(1))
        self.time_label = QLabel()
        self.time_label.setMinimumWidth(150)
        self.mute_box = QCheckBox("Mute")
        self.mute_box.setToolTip("The preview's sound only — the clip's own sound is the Sound tick on the right")
        self.mute_box.toggled.connect(self._mute)
        self.zoom_box = QCheckBox("Zoom the strip to the stretch")
        self.zoom_box.setToolTip("The strip shows the chosen stretch and a little each side — for setting its ends finely in a long video")
        self.zoom_box.toggled.connect(lambda _on: self._set_view())
        for w in (self.play_btn, self.back_btn, self.fwd_btn, self.time_label):
            bar.addWidget(w)
        bar.addStretch(1)
        bar.addWidget(self.zoom_box)
        bar.addWidget(self.mute_box)
        left.addLayout(bar)

        self.strip = _Strip(self)
        self.strip.seek.connect(lambda t: self.seek(t, pause=True))
        self.strip.grabbed.connect(self.begin)
        self.strip.start_moved.connect(lambda t: self.set_start(t, look=True))
        self.strip.end_moved.connect(lambda t: self.set_end(t, look=True))
        left.addWidget(self.strip)

        ends = QHBoxLayout()
        self.start_edit, self.end_edit = QLineEdit(), QLineEdit()
        for edit, slot in ((self.start_edit, self._start_typed), (self.end_edit, self._end_typed)):
            edit.setFixedWidth(96)
            edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
            edit.setToolTip("A time, as 1:02.50 or in seconds")
            edit.editingFinished.connect(slot)
        start_here = QPushButton("Start Here")
        start_here.setToolTip("The stretch starts where the video is now (I)")
        start_here.clicked.connect(self.start_here)
        end_here = QPushButton("End Here")
        end_here.setToolTip("The stretch ends where the video is now (O)")
        end_here.clicked.connect(self.end_here)
        whole = QPushButton("Whole Video")
        whole.clicked.connect(self.whole_video)
        self.length_label = QLabel()
        ends.addWidget(QLabel("Start"))
        ends.addWidget(self.start_edit)
        ends.addWidget(start_here)
        ends.addSpacing(14)
        ends.addWidget(QLabel("End"))
        ends.addWidget(self.end_edit)
        ends.addWidget(end_here)
        ends.addSpacing(14)
        ends.addWidget(self.length_label)
        ends.addStretch(1)
        ends.addWidget(whole)
        left.addLayout(ends)

        side = QVBoxLayout()
        panel = QWidget()
        panel.setFixedWidth(330)
        panel.setLayout(side)
        root.addWidget(panel)

        def heading(text: str) -> QLabel:
            lab = QLabel(text)
            lab.setObjectName("SheetTitle")
            return lab

        def line() -> QFrame:
            f = QFrame()
            f.setFrameShape(QFrame.Shape.HLine)
            f.setStyleSheet("color: rgba(128,128,128,90);")
            return f

        side.addWidget(heading("Crop"))
        row = QHBoxLayout()
        self.shape_box = QComboBox()
        for name, _r in SHAPES:
            self.shape_box.addItem(name)
        self.shape_box.setToolTip("Freeform: drag any corner or side. A shape: the box keeps it.")
        self.shape_box.currentTextChanged.connect(self.set_shape)
        whole_pic = QPushButton("Whole Picture")
        whole_pic.clicked.connect(self.whole_picture)
        row.addWidget(QLabel("Shape"))
        row.addWidget(self.shape_box, 1)
        row.addWidget(whole_pic)
        side.addLayout(row)
        side.addWidget(line())

        side.addWidget(heading("The Clip"))
        row = QHBoxLayout()
        self.size_box = QComboBox()
        for value, name in video_clip.SIZES:
            self.size_box.addItem(name, value)
        self.size_box.setToolTip("The clip's shorter side. Larger than the video is allowed — it's enlarged.")
        self.size_box.currentIndexChanged.connect(lambda _i: self.summarise())
        row.addWidget(QLabel("Size"))
        row.addWidget(self.size_box, 1)
        side.addLayout(row)
        row = QHBoxLayout()
        self.rate_box = QComboBox()
        for value, name in video_clip.RATES:
            self.rate_box.addItem(name if value else f"Same as the Video ({self.src.fps:g} fps)", value)
        self.rate_box.currentIndexChanged.connect(lambda _i: self.summarise())
        row.addWidget(QLabel("Frame rate"))
        row.addWidget(self.rate_box, 1)
        side.addLayout(row)
        self.sound_box = QCheckBox("Sound" if self.src.sound else "Sound (the video has none)")
        self.sound_box.setChecked(self.src.sound)
        self.sound_box.setEnabled(self.src.sound)
        self.sound_box.toggled.connect(lambda _on: self.summarise())
        side.addWidget(self.sound_box)
        self.hdr_box = QCheckBox("Keep HDR")
        self.hdr_box.setChecked(True)
        self.hdr_box.setVisible(bool(self.src.hdr))
        self.hdr_box.toggled.connect(lambda _on: self.summarise())
        side.addWidget(self.hdr_box)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setObjectName("SheetSub")
        side.addWidget(self.summary)
        side.addWidget(line())

        side.addWidget(heading("Stickers"))
        row = QHBoxLayout()
        add = QPushButton("Sticker…")
        add.setToolTip("The photo editor's stickers: the packs, sayings, logos and your own")
        add.clicked.connect(self.pick_sticker)
        make = QPushButton("Make…")
        make.setToolTip("Words made into a sticker of your own")
        make.clicked.connect(self.make_sticker)
        self.emoji_btn = QToolButton()
        self.emoji_btn.setText("😀 ▾")
        self.emoji_btn.setToolTip("An emoji as a sticker")
        self.emoji_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.emoji_btn.setMenu(self._emoji_menu())
        row.addWidget(add)
        row.addWidget(make)
        row.addWidget(self.emoji_btn)
        side.addLayout(row)
        row = QHBoxLayout()
        words = QPushButton("Text")
        words.clicked.connect(self.add_text)
        caption = QPushButton("Snapchat Caption")
        caption.clicked.connect(self.add_caption)
        row.addWidget(words)
        row.addWidget(caption)
        side.addLayout(row)
        self.list = QListWidget()
        self.list.setMaximumHeight(120)
        self.list.currentRowChanged.connect(self._row_chosen)
        side.addWidget(self.list)
        self.words_edit = QLineEdit()
        self.words_edit.setPlaceholderText("Its words")
        self.words_edit.textEdited.connect(self._words_typed)
        side.addWidget(self.words_edit)
        self.sliders: dict[str, QSlider] = {}
        for key, name, lo, hi in (("size", "Size", 1, 80), ("angle", "Turn", -180, 180), ("opacity", "Opacity", 5, 100)):
            row = QHBoxLayout()
            lab = QLabel(name)
            lab.setFixedWidth(58)
            s = QSlider(Qt.Orientation.Horizontal)
            s.setRange(lo, hi)
            s.sliderPressed.connect(self.begin)
            s.valueChanged.connect(lambda v, k=key: self._slid(k, v))
            self.sliders[key] = s
            row.addWidget(lab)
            row.addWidget(s, 1)
            side.addLayout(row)
        self.effects_box = QCheckBox("Hearts, stars and sparkles round it")
        self.effects_box.toggled.connect(self._effects)
        side.addWidget(self.effects_box)
        row = QHBoxLayout()
        self.layer_btns = []
        for text, tip, slot in (("Front", "On top of the others", lambda: self.restack(True)),
                                ("Back", "Under the others", lambda: self.restack(False)),
                                ("Copy", "Another the same", self.duplicate), ("Remove", "Take it off (⌫)", self.remove)):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            self.layer_btns.append(b)
            row.addWidget(b)
        side.addLayout(row)
        side.addStretch(1)

        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setVisible(False)
        side.addWidget(self.bar)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setObjectName("SheetSub")
        side.addWidget(self.status)
        row = QHBoxLayout()
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self._cancel)
        self.save_btn = QPushButton("Save Clip")
        self.save_btn.setObjectName("Primary")
        self.save_btn.setToolTip("A new video beside the original — the original isn't touched")
        self.save_btn.clicked.connect(self.save)
        row.addWidget(self.cancel_btn)
        row.addStretch(1)
        row.addWidget(self.save_btn)
        side.addLayout(row)
        self._sync_layers()

    def _emoji_menu(self) -> QMenu:
        menu = QMenu(self)
        row: QMenu | None = None
        for i, emoji in enumerate(photo_text.STICKERS):
            if i % 10 == 0:
                row = menu.addMenu(" ".join(photo_text.STICKERS[i:i + 10]))
            row.addAction(emoji, lambda e=emoji: self.add_emoji(e))
        return menu

    def _keys(self) -> None:
        def key(seq, slot) -> None:
            QShortcut(QKeySequence(seq), self, activated=slot)
        key(Qt.Key.Key_Space, self.toggle)
        key("I", self.start_here)
        key("O", self.end_here)
        key(Qt.Key.Key_Left, lambda: self.step(-1))
        key(Qt.Key.Key_Right, lambda: self.step(1))
        key("Shift+Left", lambda: self.nudge(-1.0))
        key("Shift+Right", lambda: self.nudge(1.0))
        # ⌘Z is also the main window's Undo, and on a Mac the menu bar is asked first: the window in front has to
        # claim the key (a ShortcutOverride accepted — `event`), or it would undo something in the window behind.
        self._cmd_keys = {QKeySequence("Ctrl+Z").toString(): self.undo_step,
                          QKeySequence("Ctrl+Shift+Z").toString(): self.redo_step}
        self._cmd_last = ("", 0.0)
        key(Qt.Key.Key_Backspace, self._delete_key)
        key(Qt.Key.Key_Delete, self._delete_key)
        key(Qt.Key.Key_Escape, self._cancel)

    def event(self, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.ShortcutOverride and getattr(self, "_cmd_keys", None):
            try:
                seq = QKeySequence(event.keyCombination()).toString()
            except (AttributeError, TypeError):
                seq = ""
            slot = self._cmd_keys.get(seq)
            if slot is not None:
                event.accept()
                now = time.monotonic()
                again = self._cmd_last[0] == seq and now - self._cmd_last[1] < 0.1     # (one press can ask twice)
                if not event.isAutoRepeat() and not again:
                    self._cmd_last = (seq, now)
                    QTimer.singleShot(0, slot)
                return True
        return super().event(event)

    # ------------------------------------------------------------------ the player
    def _open_player(self) -> None:
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
        except ImportError:
            self.waiting_words = "Reading the video…"
            return
        self.player, self.audio, self.sink = QMediaPlayer(self), QAudioOutput(self), QVideoSink(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoSink(self.sink)
        self.sink.videoFrameChanged.connect(self._frame_in)
        self.player.positionChanged.connect(self._position_in)
        self.player.playbackStateChanged.connect(lambda _s: self._show_playing())
        self.player.errorOccurred.connect(lambda _e, _s: self._player_failed())
        self.player.setSource(QUrl.fromLocalFile(self.video))
        self.player.pause()

    def _player_failed(self) -> None:
        """Qt's player couldn't open it: stills from ffmpeg instead (no playing, everything else as before)."""
        if self.player is None:
            return
        self.player.stop()
        self.player = None
        self.play_btn.setEnabled(False)
        self.play_btn.setToolTip("This video can't be played here — the picture shown is a still of where the video is")
        self._ask_still()

    def _frame_in(self, frame) -> None:
        if not frame.isValid():
            return
        image = frame.toImage()
        if image.isNull():
            return
        self.canvas.frame = image
        self.canvas.update()

    def _position_in(self, ms: int) -> None:
        if self.player is None or self._want_ms is not None:
            return
        self.position = ms / 1000.0
        if self.playing() and (self.position >= self.end - 0.02 or self.position < self.start - 0.25):
            self.player.setPosition(int(self.start * 1000))     # round the stretch
            self.position = self.start
        self._show_time()

    def playing(self) -> bool:
        if self.player is None:
            return False
        from PySide6.QtMultimedia import QMediaPlayer
        return self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def toggle(self) -> None:
        if self.player is None or self.running:
            return
        if self.playing():
            self.player.pause()
            return
        if not (self.start <= self.position < self.end - 0.05):
            self.player.setPosition(int(self.start * 1000))
        self.player.play()

    def _show_playing(self) -> None:
        self.play_btn.setText("Pause" if self.playing() else "Play")

    def _mute(self, on: bool) -> None:
        if self.audio is not None:
            self.audio.setMuted(on)

    def seek(self, t: float, pause: bool = False) -> None:
        """Look at a moment (many asks in a row — a drag — become the last one)."""
        self.position = min(max(0.0, t), max(0.0, self.src.duration))
        if self.player is not None:
            if pause and self.playing():
                self.player.pause()
            self._want_ms = int(self.position * 1000)
            if not self._seek_timer.isActive():
                self._do_seek()
                self._seek_timer.start()
        else:
            self._ask_still()
        self._show_time()

    def _do_seek(self) -> None:
        if self._want_ms is None or self.player is None:
            self._seek_timer.stop()
            return
        ms, self._want_ms = self._want_ms, None
        self.player.setPosition(ms)

    def step(self, frames: int) -> None:
        self.seek(self.position + frames / max(1.0, self.src.fps), pause=True)

    def nudge(self, seconds: float) -> None:
        self.seek(self.position + seconds, pause=True)

    def _ask_still(self) -> None:
        """Without a player: the frame where the video is, from ffmpeg, off this thread; a later ask wins."""
        self._still_ask += 1
        ask, at = self._still_ask, self.position

        def work() -> None:
            try:
                import frame_export
                im = frame_export.frame_image(self.video, at, longest=1600)
                if im is None or self._closed.is_set():
                    return
                data = im.convert("RGB").tobytes()
                q = QImage(data, im.width, im.height, im.width * 3, QImage.Format.Format_RGB888).copy()
                self.bridge.still.emit(ask, q)
            except Exception:  # noqa: BLE001 — no picture this time
                pass
        threading.Thread(target=work, daemon=True, name="clip-still").start()

    def _still_in(self, ask: int, image) -> None:
        if ask == self._still_ask:
            self.canvas.frame = image
            self.canvas.update()

    # ------------------------------------------------------------------ the strip
    def _set_view(self) -> None:
        if self.zoom_box.isChecked():
            pad = max(1.0, (self.end - self.start) * 0.15)
            self.strip.view = (max(0.0, self.start - pad), min(self.src.duration, self.end + pad))
        else:
            self.strip.view = (0.0, max(0.1, self.src.duration))
        self.strip.update()
        self._strip_timer.start()

    def _make_thumbs(self) -> None:
        self._thumb_gen += 1
        gen, n = self._thumb_gen, self.strip.places()
        a, b = self.strip.view
        self.strip.count = n
        self.strip.thumbs = {}
        self.strip.update()

        def work() -> None:
            import frame_export
            near = (b - a) / n > 4.0                    # far apart: the next key frame will do, and is quick
            for i in range(n):
                if gen != self._thumb_gen or self._closed.is_set():
                    return
                try:
                    im = frame_export.frame_image(self.video, a + (i + 0.5) * (b - a) / n, longest=160, near=near)
                    if im is None:
                        continue
                    data = im.convert("RGB").tobytes()
                    q = QImage(data, im.width, im.height, im.width * 3, QImage.Format.Format_RGB888).copy()
                    self.bridge.thumb.emit(gen, i, q)
                except Exception:  # noqa: BLE001 — a gap in the strip, nothing more
                    continue
        threading.Thread(target=work, daemon=True, name="clip-strip").start()

    def _thumb_in(self, gen: int, i: int, image) -> None:
        if gen == self._thumb_gen:
            self.strip.thumbs[i] = image
            self.strip.update()

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        if hasattr(self, "strip") and self.strip.places() != self.strip.count:
            self._strip_timer.start()

    # ------------------------------------------------------------------ the stretch
    def set_start(self, t: float, look: bool = False) -> None:
        self.start = min(max(0.0, t), self.end - video_clip.MIN_LENGTH)
        if look:
            self.seek(self.start, pause=True)
        self._stretch_changed()

    def set_end(self, t: float, look: bool = False) -> None:
        self.end = max(min(self.src.duration, t), self.start + video_clip.MIN_LENGTH)
        if look:                                # the last frame *in* the clip (the frame at the end itself is left out)
            self.seek(max(self.start, self.end - 1.0 / max(1.0, self.src.fps)), pause=True)
        self._stretch_changed()

    def _stretch_changed(self) -> None:
        if self.zoom_box.isChecked() and not self.strip.drag:
            self._set_view()
        self.strip.update()
        self.summarise()

    def start_here(self) -> None:
        if self.running:
            return
        self.begin()
        if self.position >= self.end - video_clip.MIN_LENGTH:       # past the end: the end goes to the video's
            self.end = self.src.duration
        self.set_start(self.position)

    def end_here(self) -> None:
        if self.running:
            return
        self.begin()
        if self.position <= self.start + video_clip.MIN_LENGTH:
            self.start = 0.0
        self.set_end(self.position)

    def whole_video(self) -> None:
        self.begin()
        self.start, self.end = 0.0, self.src.duration
        self._stretch_changed()

    def _start_typed(self) -> None:
        t = read_clock(self.start_edit.text())
        if t is not None and abs(t - self.start) > 0.004:
            self.begin()
            self.set_start(t, look=True)
        self.summarise()

    def _end_typed(self) -> None:
        t = read_clock(self.end_edit.text())
        if t is not None and abs(t - self.end) > 0.004:
            self.begin()
            self.set_end(t, look=True)
        self.summarise()

    # ------------------------------------------------------------------ the crop
    def ratio(self) -> float | None:
        """The box's kept shape as `batch_crop` wants it (width ÷ height in fractions), None when it's free."""
        return batch_crop.box_constraint(self.shape_name, dict(SHAPES).get(self.shape_name),
                                         float(self.src.width), float(self.src.height))

    def set_shape(self, name: str) -> None:
        if name == self.shape_name or self._syncing:
            return
        self.begin()
        self.shape_name = name
        if name == "Original":
            self.crop = video_clip.FULL
        elif name != "Freeform":
            self.crop = batch_crop.centered_box(dict(SHAPES)[name], float(self.src.width), float(self.src.height))
        self.canvas.update()
        self.summarise()

    def set_crop(self, box, said: bool = True) -> None:
        self.crop = video_clip.clamp_crop(box)
        self.canvas.update()
        if said:
            self.summarise()

    def whole_picture(self) -> None:
        self.begin()
        self.crop = video_clip.FULL
        self._syncing = True
        self.shape_name = "Freeform"
        self.shape_box.setCurrentText("Freeform")
        self._syncing = False
        self.canvas.update()
        self.summarise()

    def set_side(self, key: str) -> None:
        self.canvas.mode = key
        self.side_group.button(0 if key == "crop" else 1).setChecked(True)
        self.canvas.update()
        self.summarise()

    # ------------------------------------------------------------------ stickers
    def layer(self) -> dict | None:
        return self.layers[self.sel] if 0 <= self.sel < len(self.layers) else None

    def choose(self, i: int) -> None:
        self.sel = i if 0 <= i < len(self.layers) else -1
        self._sync_layers()
        self.canvas.update()

    def _placed(self, layer: dict) -> None:
        self.layers.append(layer)
        self.sel = len(self.layers) - 1
        self.set_side("stickers")
        self._sync_layers()

    def pick_sticker(self) -> None:
        import sticker_window
        dlg = sticker_window.StickerPicker(self, self.add_sticker, self.make_sticker)
        dlg.add_btn.setText("Add to Video")
        dlg.exec()

    def make_sticker(self) -> None:
        import sticker_window
        dlg = sticker_window.StickerMaker(self, self.add_sticker)
        dlg.add_btn.setText("Add to Video")
        dlg.exec()

    def add_sticker(self, key: str, effects: bool = True, title: str = "") -> None:
        import sticker_pack
        found = sticker_pack.find(key)
        if found is None:
            return
        self.begin()
        n = len(self.layers)
        effects = bool(effects or not found["effects"])
        size = 0.17 if found["wide"] else 0.09          # (× PICTURE_SPAN = about half / a quarter of the short side)
        if not effects:
            size *= found["ratio"]
        self._placed(photo_text.new_layer(text=title or found["title"], x=0.32 + 0.12 * (n % 4),
                                          y=0.3 + 0.14 * ((n // 4 + n) % 4), sticker=key, effects=effects,
                                          size=min(0.8, max(0.01, float(size)))))

    def add_emoji(self, emoji: str) -> None:
        self.begin()
        n = len(self.layers)
        layer = photo_text.new_layer(text=emoji, x=0.3 + 0.1 * (n % 5), y=0.3 + 0.1 * (n % 4))
        layer.update(size=0.16, bold=False)
        self._placed(layer)

    def add_text(self) -> None:
        self.begin()
        self._placed(photo_text.new_layer(text="Text", y=0.3 + 0.1 * (len(self.layers) % 4)))
        self.edit_words()

    def add_caption(self) -> None:
        self.begin()
        self._placed(photo_text.caption_layer("Caption", y=0.82))
        self.edit_words()

    def edit_words(self) -> None:
        layer = self.layer()
        if layer is not None and not layer.get("sticker"):
            self.words_edit.setFocus()
            self.words_edit.selectAll()

    def _words_typed(self, text: str) -> None:
        layer = self.layer()
        if layer is None or layer.get("sticker"):
            return
        layer["text"] = text
        item = self.list.item(self.sel)
        if item is not None:
            item.setText(self._title(layer))
        self.canvas.update()

    def _slid(self, key: str, value: int) -> None:
        layer = self.layer()
        if layer is None or self._syncing:
            return
        if key == "size":
            layer["size"] = value / 100.0
        elif key == "angle":
            layer["angle"] = float(value)
        else:
            layer["opacity"] = int(value)
        self.canvas.update()

    def _effects(self, on: bool) -> None:
        layer = self.layer()
        if layer is None or self._syncing or not layer.get("sticker") or bool(layer.get("effects", True)) == on:
            return
        import sticker_pack
        found = sticker_pack.find(str(layer["sticker"]))
        if found is None or not found["effects"]:
            return
        self.begin()
        ratio = max(0.05, float(found["ratio"]))
        layer["effects"] = on
        layer["size"] = min(0.8, max(0.01, layer["size"] / ratio if on else layer["size"] * ratio))
        self._sync_layers()
        self.canvas.update()

    def restack(self, front: bool) -> None:
        layer = self.layer()
        if layer is None or len(self.layers) < 2:
            return
        self.begin()
        self.layers.pop(self.sel)
        if front:
            self.layers.append(layer)
        else:
            self.layers.insert(0, layer)
        self.sel = len(self.layers) - 1 if front else 0
        self._sync_layers()
        self.canvas.update()

    def duplicate(self) -> None:
        layer = self.layer()
        if layer is None:
            return
        self.begin()
        twin = copy.deepcopy(layer)
        if not twin.get("snap"):
            twin["x"] = min(1.0, twin["x"] + 0.06)
        twin["y"] = min(1.0, twin["y"] + 0.06)
        self.layers.append(twin)
        self.sel = len(self.layers) - 1
        self._sync_layers()
        self.canvas.update()

    def remove(self) -> None:
        if self.layer() is None:
            return
        self.begin()
        self.layers.pop(self.sel)
        self.sel = min(self.sel, len(self.layers) - 1)
        self._sync_layers()
        self.canvas.update()
        self.summarise()

    def _delete_key(self) -> None:
        if self.canvas.mode == "stickers" and not self.words_edit.hasFocus() \
                and not self.start_edit.hasFocus() and not self.end_edit.hasFocus():
            self.remove()

    def layer_moved(self) -> None:
        """A drag on the picture changed the chosen layer: the sliders follow."""
        layer = self.layer()
        if layer is None:
            return
        self._syncing = True
        self.sliders["size"].setValue(int(round(layer["size"] * 100)))
        self.sliders["angle"].setValue(int(round(layer.get("angle", 0.0))))
        self._syncing = False

    @staticmethod
    def _title(layer: dict) -> str:
        if layer.get("snap"):
            return "Caption — " + (layer.get("text") or "…")
        if layer.get("sticker"):
            return "Sticker — " + (layer.get("text") or "")
        return layer.get("text") or "Text"

    def _row_chosen(self, row: int) -> None:
        if not self._syncing and row != self.sel:
            self.choose(row)
            if row >= 0:
                self.set_side("stickers")

    def _sync_layers(self) -> None:
        """The list and the controls under it shown as the layers are."""
        self._syncing = True
        self.list.clear()
        for layer in self.layers:
            self.list.addItem(QListWidgetItem(self._title(layer)))
        self.list.setCurrentRow(self.sel)
        self.list.setVisible(bool(self.layers))
        layer = self.layer()
        has = layer is not None
        words = has and not layer.get("sticker")
        self.words_edit.setVisible(bool(words))
        if words and not self.words_edit.hasFocus():
            self.words_edit.setText(layer.get("text") or "")
        for key, s in self.sliders.items():
            s.setEnabled(has and not (layer.get("snap") and key != "opacity"))
        if has:
            self.sliders["size"].setValue(int(round(layer["size"] * 100)))
            self.sliders["angle"].setValue(int(round(layer.get("angle", 0.0))))
            self.sliders["opacity"].setValue(int(layer.get("opacity", 100)))
        can_fx = False
        if has and layer.get("sticker"):
            import sticker_pack
            found = sticker_pack.find(str(layer["sticker"]))
            can_fx = bool(found and found["effects"])
        self.effects_box.setVisible(can_fx)
        if can_fx:
            self.effects_box.setChecked(bool(layer.get("effects", True)))
        for b in self.layer_btns:
            b.setEnabled(has)
        self._syncing = False
        self.summarise()

    # ------------------------------------------------------------------ undo
    def _state(self) -> dict:
        return {"start": self.start, "end": self.end, "crop": self.crop, "shape": self.shape_name,
                "layers": copy.deepcopy(self.layers), "sel": self.sel}

    def begin(self) -> None:
        """Before a change: what there was, kept for ⌘Z."""
        if self.running:
            return
        self.undo.append(self._state())
        del self.undo[:-60]
        self.redo.clear()

    def _restore(self, s: dict) -> None:
        self.start, self.end, self.crop, self.shape_name = s["start"], s["end"], s["crop"], s["shape"]
        self.layers, self.sel = copy.deepcopy(s["layers"]), s["sel"]
        self._syncing = True
        self.shape_box.setCurrentText(self.shape_name)
        self._syncing = False
        self._sync_layers()
        self._stretch_changed()
        self.canvas.update()

    def undo_step(self) -> None:
        if self.undo and not self.running:
            self.redo.append(self._state())
            self._restore(self.undo.pop())

    def redo_step(self) -> None:
        if self.redo and not self.running:
            self.undo.append(self._state())
            self._restore(self.redo.pop())

    # ------------------------------------------------------------------ what it comes to
    def plan(self) -> video_clip.Plan:
        return video_clip.checked(self.src, video_clip.Plan(
            start=self.start, end=self.end, crop=self.crop, size=int(self.size_box.currentData() or 0),
            fps=float(self.rate_box.currentData() or 0), sound=self.sound_box.isChecked(),
            keep_hdr=self.hdr_box.isChecked()))

    def _show_time(self) -> None:
        self.time_label.setText(f"{clock(self.position)}  /  {clock(self.src.duration)}")
        self.strip.update()

    def summarise(self) -> None:
        if not hasattr(self, "summary"):
            return
        plan = self.plan()
        if not self.start_edit.hasFocus():
            self.start_edit.setText(clock(self.start))
        if not self.end_edit.hasFocus():
            self.end_edit.setText(clock(self.end))
        length = plan.length
        self.length_label.setText(f"Length {clock(length)}" if length >= 60 else f"Length {length:.2f} s")
        w, h = video_clip.out_size(self.src, plan)
        stickers = bool(self.layers)
        hdr = video_clip.keeps_hdr(self.src, plan, stickers)
        bits = [f"{w:,} × {h:,}", f"{video_clip.out_fps(self.src, plan):g} fps",
                f"about {human(video_clip.estimate(self.src, plan, stickers))} at most"]
        note = ""
        if self.src.hdr:
            self.hdr_box.setEnabled(not stickers)
            note = (" HDR is kept." if hdr else " Stickers are standard range, so the clip is too." if stickers
                    else " Standard range.")
        self.summary.setText(" · ".join(bits) + "." + note)
        self.hint.setText("Drag the box's corners, sides or middle · drag the yellow ends on the strip"
                          if self.canvas.mode == "crop" else
                          "Drag a sticker to move it · the blue dot sizes and turns it" if self.layers else
                          "The clip as it will be — add a sticker, words or a caption on the right")
        self._show_time()

    # ------------------------------------------------------------------ saving
    def overlay(self, plan: video_clip.Plan, folder: str) -> str | None:
        """The stickers as one transparent picture the clip's own size (drawn here, on the window's thread)."""
        if not self.layers:
            return None
        w, h = video_clip.out_size(self.src, plan)
        image = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        photo_text.paint_all(image, self.layers)
        path = os.path.join(folder, "stickers.png")
        if not image.save(path, "PNG"):
            raise video_clip.ClipError("the stickers couldn't be drawn")
        return path

    def save(self) -> None:
        if self.running:
            return
        plan = self.plan()
        folder = os.path.dirname(self.video)
        try:
            need = video_clip.estimate(self.src, plan, bool(self.layers))
            free = shutil.disk_usage(folder).free
        except OSError:
            need, free = 0, 1 << 62
        if need and free < need * 1.15 + 1024 ** 3:
            ask = QMessageBox(QMessageBox.Icon.Warning, "Clip Video",
                              f"The clip may need up to {human(need)}, and the drive has {human(free)} free.",
                              QMessageBox.StandardButton.Cancel, self)
            go = ask.addButton("Save Anyway", QMessageBox.ButtonRole.AcceptRole)
            ask.exec()
            if ask.clickedButton() is not go:
                return
        if self.player is not None and self.playing():
            self.player.pause()
        self._work_dir = tempfile.mkdtemp(prefix="photo-browser-clip-")
        try:
            overlay = self.overlay(plan, self._work_dir)
        except video_clip.ClipError as e:
            QMessageBox.warning(self, "Clip Video", str(e))
            shutil.rmtree(self._work_dir, ignore_errors=True)
            return
        self.running, self.stopping = True, False
        self.bar.setValue(0)
        self.bar.setVisible(True)
        self.save_btn.setEnabled(False)
        self.cancel_btn.setText("Stop")
        self.status.setText("Making the clip…")
        self._began = time.monotonic()
        src = self.src

        def work() -> None:
            awake = None
            try:
                import clone_drive
                awake = clone_drive.keep_awake()        # a Mac that sleeps mid-way pauses it
            except Exception:  # noqa: BLE001 — not a Mac: nothing to keep awake
                pass
            try:
                out = video_clip.export(src, plan, overlay, progress=self.bridge.progress.emit, stop=lambda: self.stopping)
                self.bridge.finished.emit(out, "")
            except video_clip.Stopped:
                self.bridge.finished.emit("", "stopped")
            except Exception as e:  # noqa: BLE001 — said in the window; it's never left "running"
                self.bridge.finished.emit("", str(e) or type(e).__name__)
            finally:
                if awake is not None:
                    try:
                        awake.terminate()
                    except OSError:
                        pass
        threading.Thread(target=work, daemon=True, name="clip-video").start()

    def _progress(self, f: float) -> None:
        self.bar.setValue(int(f * 1000))
        took = time.monotonic() - self._began
        if f > 0.05 and took > 4:
            left = took / f * (1 - f)
            self.status.setText(f"Making the clip… about {max(1, round(left / 60)):,} min left" if left >= 90
                                else f"Making the clip… about {max(1, round(left)):,} s left")

    def _finished(self, out: str, why: str) -> None:
        self.running = False
        shutil.rmtree(getattr(self, "_work_dir", ""), ignore_errors=True)
        self.bar.setVisible(False)
        self.save_btn.setEnabled(True)
        self.cancel_btn.setText("Cancel")
        self.cancel_btn.setEnabled(True)
        if out:
            self.status.setText("")
            self.hooks.done(self.video, out)
            self.close()
        elif why == "stopped":
            self.status.setText("Stopped — nothing was saved.")
        else:
            self.status.setText("")
            QMessageBox.warning(self, "Clip Video", f"The clip couldn't be made: {why}")

    def _cancel(self) -> None:
        if self.running:
            self.stopping = True
            self.cancel_btn.setEnabled(False)
            self.status.setText("Stopping…")
        else:
            self.close()

    def closeEvent(self, e) -> None:  # noqa: N802
        if self.running:
            self._cancel()
            e.ignore()
            return
        self._closed.set()
        self._thumb_gen += 1
        if self.player is not None:
            self.player.stop()
            self.player.setVideoSink(None)
        super().closeEvent(e)
