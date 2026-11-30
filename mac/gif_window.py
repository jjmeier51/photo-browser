"""Create GIF Cover — a few seconds of a video, chosen by eye, as the moving cover of the folder it's in.

Opened from the viewer's ⋯ (on the moment the video is at) or a right-click on a video. The window is one
looping preview and three things to choose:

- **Start** — a slider across the whole video (the arrow keys nudge it a tenth of a second; the buttons a second),
- **Length** — 3, 4 or 5 seconds,
- **the framing** — a cover is shown as a square (a tile) or a circle cut from that square (a highlight bubble),
  so the preview shows the whole frame with **the square the cover is cut from** lit and the rest dimmed. Zoom
  in and out (the slider, − / +, the scroll wheel or a pinch over the preview, the + and − keys) and drag the
  square to where the subject is.

Beside it, the same loop **as it will look**: **as a thumbnail** (the folder's tile) and — with the box ticked —
**as a highlight bubble** (the ring and the circle the strip above a folder's files draws). They're cut from the
frame that's playing, so zooming and dragging show there at once, without making anything again.

Whenever the start or the length changes, the preview is made again — a small, quick GIF of exactly that stretch
(`gif_cover.PREVIEW`, the whole frame), off the window's thread. **Set as Folder Cover** makes the real one
(`gif_cover.make_cover` with the framing — cut from the video's own pixels, so a zoomed cover is sharp) and hands
it to Photo Browser (`GifHooks.set_cover` → `folder_covers.set_gif`): it's the folder's cover on the iPhone too.
**Save GIF…** keeps the clip as a file beside the video instead (or as well) — the whole frame, not the square.

Nothing here touches the video.
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QBuffer, QByteArray, QEvent, QIODevice, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFontMetrics, QLinearGradient, QMovie, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QHBoxLayout, QLabel, QPushButton, QSlider, QToolButton,
                               QVBoxLayout, QWidget)

import app_identity
import gif_cover as G

STEPS = 10                      # slider steps a second
BOX = QSize(560, 340)           # the preview's room
TILE, BUBBLE = 116, 84          # the two "as it will look" previews: a tile's picture, a bubble at the drive's top
WARM = ["#FC991C", "#F2456B", "#8F3BD4"]      # a highlight's ring (highlight_strip.WARM)


@dataclass
class GifHooks:
    set_cover: Callable[[bytes], str]                    # the GIF → what to say (the folder's cover is set)
    save_gif: Callable[[bytes], str] | None = None       # the GIF kept as a file → what to say
    folder_name: str = ""


def clock(seconds: float) -> str:
    seconds = max(0.0, seconds)
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


class _Stage(QWidget):
    """The clip, whole, with the square the cover is cut from: drag the square, scroll (or pinch) to zoom."""

    def __init__(self, owner: "GifWindow") -> None:
        super().__init__(owner)
        self.owner = owner
        self.text = "Making the preview…"
        self.setFixedSize(BOX)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip("Drag the square to where the cover should look — scroll to zoom")
        self._grab: tuple[QPointF, float, float] | None = None

    def frame_rect(self) -> QRectF:
        """Where the frame is drawn: as large as fits, centred."""
        pm = self.owner.frame
        if pm is None or pm.isNull():
            return QRectF()
        size = QSize(pm.width(), pm.height()).scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        return QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                      size.width(), size.height())

    def square(self) -> QRectF:
        """The cover's square, in this widget."""
        fr = self.frame_rect()
        if fr.isEmpty():
            return QRectF()
        x, y, side = self.owner.framing.box(fr.width(), fr.height())
        return QRectF(fr.x() + x, fr.y() + y, side, side)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        whole = QPainterPath()
        whole.addRoundedRect(QRectF(self.rect()), 8, 8)
        p.setClipPath(whole)
        p.fillRect(self.rect(), QColor("#000"))
        pm = self.owner.frame
        if pm is None or pm.isNull():
            p.setPen(QColor("#C7C7CC"))
            p.drawText(self.rect().adjusted(16, 16, -16, -16),
                       Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.text)
            return
        fr = self.frame_rect()
        p.drawPixmap(fr, pm, QRectF(pm.rect()))
        sq = self.square()
        dim = QPainterPath()
        dim.addRect(fr)
        hole = QPainterPath()
        hole.addRect(sq)
        p.fillPath(dim.subtracted(hole), QColor(0, 0, 0, 150))
        p.setPen(QPen(QColor(255, 255, 255, 235), 1.6))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(sq)
        if self.owner.bubble_box.isChecked():              # the circle a bubble will cut from it
            p.setPen(QPen(QColor(255, 255, 255, 120), 1, Qt.PenStyle.DashLine))
            p.drawEllipse(sq)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.owner.frame is not None and self.isEnabled():
            f = self.owner.framing
            sq = self.square()
            pos = event.position()
            if not sq.contains(pos):                       # a click outside it: the square comes there
                fr = self.frame_rect()
                self.owner.set_framing(G.Framing((pos.x() - fr.x()) / fr.width(), (pos.y() - fr.y()) / fr.height(),
                                                 f.zoom))
                f = self.owner.framing
            self._grab = (pos, f.cx, f.cy)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._grab is None:
            return
        fr = self.frame_rect()
        if fr.isEmpty():
            return
        at, cx, cy = self._grab
        d = event.position() - at
        self.owner.set_framing(G.Framing(cx + d.x() / fr.width(), cy + d.y() / fr.height(), self.owner.framing.zoom))

    def mouseReleaseEvent(self, _event) -> None:  # noqa: N802
        self._grab = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def event(self, event) -> bool:  # noqa: A003
        # a trackpad pinch (macOS sends it as a native gesture: each event is how much more, or less)
        if event.type() == QEvent.Type.NativeGesture and self.isEnabled() and \
                event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
            self.owner.set_zoom(self.owner.framing.zoom * (1.0 + float(event.value())))
            return True
        return super().event(event)

    def wheelEvent(self, event) -> None:  # noqa: N802
        if not self.isEnabled():
            return
        steps = event.angleDelta().y() or event.pixelDelta().y()
        if steps:
            self.owner.set_zoom(self.owner.framing.zoom * (1.0015 ** steps))
        event.accept()


class _Look(QWidget):
    """The loop as the cover will look: "tile" (the folder's thumbnail) or "bubble" (a highlight's circle)."""

    def __init__(self, owner: "GifWindow", kind: str, caption: str) -> None:
        super().__init__(owner)
        self.owner, self.kind, self.caption = owner, kind, caption
        self.setFixedSize(TILE + 24, (TILE if kind == "tile" else BUBBLE) + 62)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        text, grey = self.palette().windowText().color(), self.palette().placeholderText().color()
        fm = QFontMetrics(self.font())
        p.setPen(grey)
        p.drawText(QRectF(0, 0, self.width(), fm.height() + 2), Qt.AlignmentFlag.AlignHCenter, self.caption)
        top = fm.height() + 10
        d = TILE if self.kind == "tile" else BUBBLE
        outer = QRectF((self.width() - d) / 2, top, d, d)
        inner, clip = outer, QPainterPath()
        if self.kind == "tile":
            clip.addRoundedRect(outer, 9, 9)
        else:
            g = QLinearGradient(outer.topLeft(), outer.bottomRight())
            for i, c in enumerate(WARM):
                g.setColorAt(i / (len(WARM) - 1), QColor(c))
            p.setPen(QPen(QBrush(g), 2.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(outer.adjusted(1.5, 1.5, -1.5, -1.5))
            inner = outer.adjusted(5, 5, -5, -5)
            clip.addEllipse(inner)
        p.save()
        p.setClipPath(clip)
        p.fillRect(inner, QColor(127, 127, 127, 60))
        pm = self.owner.frame
        if pm is not None and not pm.isNull():
            x, y, side = self.owner.framing.box(pm.width(), pm.height())
            p.drawPixmap(inner, pm, QRectF(x, y, side, side))
        p.restore()
        p.setPen(text)
        name = fm.elidedText(self.owner.folder_name, Qt.TextElideMode.ElideMiddle, self.width() - 6)
        p.drawText(QRectF(0, outer.bottom() + 6, self.width(), fm.height() + 2), Qt.AlignmentFlag.AlignHCenter, name)


class GifWindow(QWidget):
    """The Create GIF Cover window for `video` (`duration` seconds long), opening on `start`."""
    _previewed = Signal(int, object, str)                # (which request, the GIF's bytes or None, why not)
    _made = Signal(str, object, str)                     # ("cover" | "save", bytes or None, why not)
    finished = Signal(str)

    def __init__(self, video: str, duration: float, hooks: GifHooks, start: float = 0.0, parent=None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.video, self.duration, self.hooks = video, max(0.0, float(duration or 0)), hooks
        self.folder_name = hooks.folder_name or os.path.basename(os.path.dirname(video))
        self.running = False                              # (MainWindow.busy_windows: Quit asks while a GIF is made)
        self.framing = G.Framing()                        # the square the cover is cut from
        self.frame: QPixmap | None = None                 # the frame the preview is on
        self._request = 0
        self._stop: threading.Event | None = None
        self._movie: QMovie | None = None
        self._buffer: QBuffer | None = None
        self.setWindowTitle("GIF Cover")
        settings = app_identity.settings()

        v = QVBoxLayout(self)
        v.setContentsMargins(20, 16, 20, 14)
        v.setSpacing(10)
        title = QLabel(f"GIF Cover — {os.path.basename(video)}")
        title.setObjectName("SheetTitle")
        v.addWidget(title)
        sub = QLabel(f"A few seconds of the video as the moving cover of “{self.folder_name}” — here and on the "
                     "iPhone. The lit square is what the cover shows: drag it, and zoom in on what matters.")
        sub.setObjectName("SheetSub")
        sub.setWordWrap(True)
        v.addWidget(sub)

        self.bubble_box = QCheckBox("Show it as a highlight bubble too")
        self.bubble_box.setToolTip("How the cover looks in the round bubble of a highlight folder")
        self.bubble_box.setChecked(str(settings.value("gif/bubble_preview", "true")) != "false")
        mid = QHBoxLayout()
        mid.setSpacing(16)
        self.stage = _Stage(self)
        mid.addWidget(self.stage, 0, Qt.AlignmentFlag.AlignTop)
        side = QVBoxLayout()
        side.setSpacing(8)
        self.tile_look = _Look(self, "tile", "As a thumbnail")
        self.bubble_look = _Look(self, "bubble", "As a highlight bubble")
        side.addWidget(self.tile_look, 0, Qt.AlignmentFlag.AlignHCenter)
        side.addWidget(self.bubble_look, 0, Qt.AlignmentFlag.AlignHCenter)
        side.addStretch(1)
        mid.addLayout(side)
        v.addLayout(mid)
        self.bubble_look.setVisible(self.bubble_box.isChecked())
        self.bubble_box.toggled.connect(self._bubble_toggled)

        zrow = QHBoxLayout()
        zrow.setSpacing(6)
        zrow.addWidget(QLabel("Zoom"))
        self.zoom_out = self._step("−", lambda: self.set_zoom(self.framing.zoom / 1.15), "Zoom out (−)")
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(100, int(G.MOST_ZOOM * 100))
        self.zoom_slider.setFixedWidth(200)
        self.zoom_slider.setToolTip("How close the cover looks — or scroll over the preview")
        self.zoom_slider.valueChanged.connect(lambda val: self.set_zoom(val / 100, from_slider=True))
        self.zoom_in = self._step("+", lambda: self.set_zoom(self.framing.zoom * 1.15), "Zoom in (+)")
        self.zoom_label = QLabel("1.0×")
        self.zoom_label.setMinimumWidth(38)
        self.reset_btn = QToolButton()
        self.reset_btn.setText("Reset")
        self.reset_btn.setObjectName("Scope")
        self.reset_btn.setToolTip("The whole height of the frame, centred")
        self.reset_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.reset_btn.clicked.connect(lambda: self.set_framing(G.Framing()))
        for w in (self.zoom_out, self.zoom_slider, self.zoom_in, self.zoom_label, self.reset_btn):
            zrow.addWidget(w)
        zrow.addStretch(1)
        zrow.addWidget(self.bubble_box)
        v.addLayout(zrow)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.back1 = self._nudge("−1 s", -1.0)
        self.back01 = self._nudge("−0.1", -0.1)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setSingleStep(1)
        self.slider.setPageStep(STEPS)
        self.slider.setToolTip("Where the GIF starts — drag, or ← → for a tenth of a second")
        self.fwd01 = self._nudge("+0.1", 0.1)
        self.fwd1 = self._nudge("+1 s", 1.0)
        for w in (self.back1, self.back01):
            row.addWidget(w)
        row.addWidget(self.slider, 1)
        for w in (self.fwd01, self.fwd1):
            row.addWidget(w)
        v.addLayout(row)

        row2 = QHBoxLayout()
        self.span = QLabel()
        row2.addWidget(self.span)
        row2.addStretch(1)
        row2.addWidget(QLabel("Length"))
        self.lengths = QButtonGroup(self)
        self.lengths.setExclusive(True)
        for secs in (3, 4, 5):
            b = QToolButton()
            b.setText(f"{secs} s")
            b.setCheckable(True)
            b.setChecked(secs == 4)
            b.setProperty("secs", secs)
            b.setObjectName("Scope")
            self.lengths.addButton(b, secs)
            row2.addWidget(b)
        v.addLayout(row2)

        self.status = QLabel("")
        self.status.setObjectName("SheetSub")
        self.status.setWordWrap(True)
        v.addWidget(self.status)

        buttons = QHBoxLayout()
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self.close)
        buttons.addWidget(self.cancel)
        buttons.addStretch(1)
        self.save_btn = QPushButton("Save GIF…")
        self.save_btn.setToolTip("Keep this clip — the whole frame — as a GIF beside the video")
        self.save_btn.clicked.connect(lambda: self._make("save"))
        self.save_btn.setVisible(hooks.save_gif is not None)
        buttons.addWidget(self.save_btn)
        self.set_btn = QPushButton("Set as Folder Cover")
        self.set_btn.setObjectName("Primary")
        self.set_btn.setDefault(True)
        self.set_btn.clicked.connect(lambda: self._make("cover"))
        buttons.addWidget(self.set_btn)
        v.addLayout(buttons)
        for b in (self.cancel, self.save_btn):
            b.setAutoDefault(False)
        self._controls = (self.set_btn, self.save_btn, self.slider, self.back1, self.back01, self.fwd01, self.fwd1,
                          self.stage, self.zoom_slider, self.zoom_in, self.zoom_out, self.reset_btn)

        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(320)
        self._soon.timeout.connect(self._preview)
        self._previewed.connect(self._show_preview)
        self._made.connect(self._finished)
        self.lengths.idClicked.connect(lambda _id: self._changed())
        self.slider.valueChanged.connect(lambda _v: self._changed())
        if not G.available():
            self.stage.text = "Making a GIF needs ffmpeg — brew install ffmpeg"
            for w in self._controls:
                w.setEnabled(False)
        self._set_range()
        self.slider.setValue(int(round(G.clamp(start, self.length(), self.duration)[0] * STEPS)))
        self._changed()

    # -- the controls
    def _nudge(self, text: str, by: float) -> QToolButton:
        return self._step(text, lambda: self.slider.setValue(self.slider.value() + int(round(by * STEPS))))

    def _step(self, text: str, slot, tip: str = "") -> QToolButton:
        b = QToolButton()
        b.setText(text)
        b.setObjectName("Scope")
        b.setAutoRepeat(True)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if tip:
            b.setToolTip(tip)
        b.clicked.connect(slot)
        return b

    def length(self) -> float:
        want = float(self.lengths.checkedId() if self.lengths.checkedId() > 0 else 4)
        return G.clamp(0, want, self.duration)[1]

    def start(self) -> float:
        return G.clamp(self.slider.value() / STEPS, self.length(), self.duration)[0]

    def _set_range(self) -> None:
        last = max(0.0, self.duration - self.length()) if self.duration else 0.0
        self.slider.blockSignals(True)
        self.slider.setRange(0, int(last * STEPS))
        self.slider.blockSignals(False)

    def _changed(self) -> None:
        self._set_range()
        s, n = self.start(), self.length()
        self.span.setText(f"{clock(s)} → {clock(s + n)}" + (f"   of {clock(self.duration)}" if self.duration else ""))
        if G.available():
            self._soon.start()

    # -- the framing: which square of the frame the cover shows
    def set_framing(self, framing: G.Framing) -> None:
        """The square moved or zoomed — kept inside the frame — and everything that shows it drawn again."""
        pm = self.frame
        w, h = (pm.width(), pm.height()) if pm is not None and not pm.isNull() else (0, 0)
        self.framing = framing.clamped(w, h)
        self.zoom_slider.blockSignals(True)
        self.zoom_slider.setValue(int(round(self.framing.zoom * 100)))
        self.zoom_slider.blockSignals(False)
        self.zoom_label.setText(f"{self.framing.zoom:.1f}×")
        self._redraw()

    def set_zoom(self, zoom: float, from_slider: bool = False) -> None:
        if from_slider and abs(zoom - self.framing.zoom) < 0.005:
            return
        self.set_framing(G.Framing(self.framing.cx, self.framing.cy, zoom))

    def _bubble_toggled(self, on: bool) -> None:
        app_identity.settings().setValue("gif/bubble_preview", "true" if on else "false")
        self.bubble_look.setVisible(on)
        self._redraw()

    def _redraw(self) -> None:
        for w in (self.stage, self.tile_look, self.bubble_look):
            w.update()

    # -- the preview
    def _preview(self) -> None:
        if self.running:
            return
        if self._stop is not None:
            self._stop.set()                              # the one being made is for a moment already left
        self._request += 1
        req, stop = self._request, threading.Event()
        self._stop = stop
        video, s, n = self.video, self.start(), self.length()
        if self._movie is None:
            self.stage.text = "Making the preview…"
            self.stage.update()

        def work() -> None:
            try:
                data, why = G.make(video, s, n, G.PREVIEW, stop), ""
            except G.GifError as e:
                data, why = None, str(e)
            except Exception as e:  # noqa: BLE001 — said in the window
                data, why = None, str(e)
            try:
                self._previewed.emit(req, data, why)
            except RuntimeError:                          # the window closed meanwhile
                pass
        threading.Thread(target=work, name="gif-preview", daemon=True).start()

    def _show_preview(self, req: int, data, why: str) -> None:
        if req != self._request:
            return                                        # an older moment's
        if data is None:
            if why != "stopped":
                self._drop_movie()
                self.stage.text = f"The preview couldn't be made.\n{why}"
                self._redraw()
            return
        self._play(data)

    def _play(self, data: bytes) -> None:
        self._drop_movie(keep_frame=True)                 # (the last frame stays up until the new loop's first)
        buf = QBuffer(self)
        buf.setData(QByteArray(data))
        buf.open(QIODevice.OpenModeFlag.ReadOnly)
        movie = QMovie(buf, QByteArray(b"gif"), self)
        self._buffer, self._movie = buf, movie
        movie.frameChanged.connect(self._frame_changed)
        movie.start()

    def _frame_changed(self, _n: int) -> None:
        if self._movie is None:
            return
        pm = self._movie.currentPixmap()
        if pm.isNull():
            return
        first = self.frame is None
        self.frame = pm
        if first:
            self.set_framing(self.framing)                # (now that the frame's shape is known)
        else:
            self._redraw()

    def _drop_movie(self, keep_frame: bool = False) -> None:
        if self._movie is not None:
            self._movie.stop()
            self._movie.deleteLater()
            self._movie = None
        if self._buffer is not None:
            self._buffer.close()
            self._buffer.deleteLater()
            self._buffer = None
        if not keep_frame:
            self.frame = None

    # -- making the real one
    def _make(self, what: str) -> None:
        if self.running or not G.available():
            return
        self.running = True
        if self._stop is not None:
            self._stop.set()
        self._request += 1                                # (a preview still coming is no longer wanted)
        stop = threading.Event()
        self._stop = stop
        for w in (*self._controls, *self.lengths.buttons()):
            w.setEnabled(False)
        self.status.setText("Making the GIF…")
        video, s, n = self.video, self.start(), self.length()
        framing = self.framing if what == "cover" else None      # a kept clip is the whole frame

        def work() -> None:
            try:
                data, why = G.make_cover(video, s, n, stop, None, framing), ""
            except G.GifError as e:
                data, why = None, str(e)
            except Exception as e:  # noqa: BLE001
                data, why = None, str(e)
            try:
                self._made.emit(what, data, why)
            except RuntimeError:
                pass
        threading.Thread(target=work, name="gif-make", daemon=True).start()

    def _finished(self, what: str, data, why: str) -> None:
        self.running = False
        said = ""
        if data is not None:
            try:
                said = self.hooks.set_cover(data) if what == "cover" else self.hooks.save_gif(data)
            except Exception as e:  # noqa: BLE001 — a drive that can't be written, said here
                why = str(e)
                data = None
        if data is None:
            if why != "stopped":
                self.status.setText(f"The GIF couldn't be made: {why}")
            for w in (*self._controls, *self.lengths.buttons()):
                w.setEnabled(True)
            return
        self.finished.emit(said)
        self.close()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and self.slider.isEnabled():
            self.slider.setValue(self.slider.value() + (1 if key == Qt.Key.Key_Right else -1))
            return
        if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_Minus) and self.stage.isEnabled():
            self.set_zoom(self.framing.zoom * (1 / 1.15 if key == Qt.Key.Key_Minus else 1.15))
            return
        if key == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._request += 1
        if self._stop is not None:
            self._stop.set()
        self._soon.stop()
        self._drop_movie()
        super().closeEvent(event)
