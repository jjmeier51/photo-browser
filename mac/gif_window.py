"""Create GIF Cover — a few seconds of a video, chosen by eye, as the moving cover of the folder it's in.

Opened from the viewer's ⋯ (on the moment the video is at) or a right-click on a video. The window is one
looping preview and two controls:

- **Start** — a slider across the whole video (the arrow keys nudge it a tenth of a second; the buttons a second),
- **Length** — 3, 4 or 5 seconds.

Whenever either changes, the preview is made again — a small, quick GIF of exactly that stretch
(`gif_cover.PREVIEW`), off the window's thread — so what loops in the window *is* the cover, just coarser.
**Set as Folder Cover** makes the real one (`gif_cover.make_cover`) and hands it to Photo Browser
(`GifHooks.set_cover` → `folder_covers.set_gif`): it's the folder's cover on the iPhone too. **Save GIF…** keeps
the clip as a file beside the video instead (or as well).

Nothing here touches the video.
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QMovie
from PySide6.QtWidgets import (QButtonGroup, QHBoxLayout, QLabel, QPushButton, QSlider, QToolButton, QVBoxLayout,
                               QWidget)

import gif_cover as G

STEPS = 10                      # slider steps a second
BOX = QSize(560, 340)           # the preview's room


@dataclass
class GifHooks:
    set_cover: Callable[[bytes], str]                    # the GIF → what to say (the folder's cover is set)
    save_gif: Callable[[bytes], str] | None = None       # the GIF kept as a file → what to say
    folder_name: str = ""


def clock(seconds: float) -> str:
    seconds = max(0.0, seconds)
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


class GifWindow(QWidget):
    """The Create GIF Cover window for `video` (`duration` seconds long), opening on `start`."""
    _previewed = Signal(int, object, str)                # (which request, the GIF's bytes or None, why not)
    _made = Signal(str, object, str)                     # ("cover" | "save", bytes or None, why not)
    finished = Signal(str)

    def __init__(self, video: str, duration: float, hooks: GifHooks, start: float = 0.0, parent=None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.video, self.duration, self.hooks = video, max(0.0, float(duration or 0)), hooks
        self.running = False                              # (MainWindow.busy_windows: Quit asks while a GIF is made)
        self._request = 0
        self._stop: threading.Event | None = None
        self._movie: QMovie | None = None
        self._buffer: QBuffer | None = None
        self.setWindowTitle("GIF Cover")
        self.setMinimumWidth(BOX.width() + 40)

        v = QVBoxLayout(self)
        v.setContentsMargins(20, 16, 20, 14)
        v.setSpacing(10)
        title = QLabel(f"GIF Cover — {os.path.basename(video)}")
        title.setObjectName("SheetTitle")
        v.addWidget(title)
        where = hooks.folder_name or os.path.basename(os.path.dirname(video))
        sub = QLabel(f"A few seconds of the video as the moving cover of “{where}” — here and on the iPhone.")
        sub.setObjectName("SheetSub")
        sub.setWordWrap(True)
        v.addWidget(sub)

        self.preview = QLabel("Making the preview…")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setFixedSize(BOX)
        self.preview.setStyleSheet("background: #000; color: #C7C7CC; border-radius: 8px;")
        v.addWidget(self.preview, 0, Qt.AlignmentFlag.AlignHCenter)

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
        self.save_btn.setToolTip("Keep this clip as a GIF beside the video")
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

        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(320)
        self._soon.timeout.connect(self._preview)
        self._previewed.connect(self._show_preview)
        self._made.connect(self._finished)
        self.lengths.idClicked.connect(lambda _id: self._changed())
        self.slider.valueChanged.connect(lambda _v: self._changed())
        if not G.available():
            self.preview.setText("Making a GIF needs ffmpeg — brew install ffmpeg")
            for w in (self.set_btn, self.save_btn, self.slider):
                w.setEnabled(False)
        self._set_range()
        self.slider.setValue(int(round(G.clamp(start, self.length(), self.duration)[0] * STEPS)))
        self._changed()

    # -- the controls
    def _nudge(self, text: str, by: float) -> QToolButton:
        b = QToolButton()
        b.setText(text)
        b.setObjectName("Scope")
        b.setAutoRepeat(True)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.clicked.connect(lambda: self.slider.setValue(self.slider.value() + int(round(by * STEPS))))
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
            self.preview.setText("Making the preview…")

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
                self.preview.setText(f"The preview couldn't be made.\n{why}")
            return
        self._play(data)

    def _play(self, data: bytes) -> None:
        self._drop_movie()
        buf = QBuffer(self)
        buf.setData(QByteArray(data))
        buf.open(QIODevice.OpenModeFlag.ReadOnly)
        movie = QMovie(buf, QByteArray(b"gif"), self)
        w, h, _n, _s = G.info(data)
        if w and h:
            movie.setScaledSize(QSize(w, h).scaled(BOX, Qt.AspectRatioMode.KeepAspectRatio))
        self._buffer, self._movie = buf, movie
        self.preview.setMovie(movie)
        movie.start()

    def _drop_movie(self) -> None:
        if self._movie is not None:
            self._movie.stop()
            self.preview.setMovie(None)
            self._movie.deleteLater()
            self._movie = None
        if self._buffer is not None:
            self._buffer.close()
            self._buffer.deleteLater()
            self._buffer = None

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
        for w in (self.set_btn, self.save_btn, self.slider, self.back1, self.back01, self.fwd01, self.fwd1,
                  *self.lengths.buttons()):
            w.setEnabled(False)
        self.status.setText("Making the GIF…")
        video, s, n = self.video, self.start(), self.length()

        def progress(done: int, of: int) -> None:
            pass

        def work() -> None:
            try:
                data, why = G.make_cover(video, s, n, stop, progress), ""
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
            for w in (self.set_btn, self.save_btn, self.slider, self.back1, self.back01, self.fwd01, self.fwd1,
                      *self.lengths.buttons()):
                w.setEnabled(True)
            return
        self.finished.emit(said)
        self.close()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right) and self.slider.isEnabled():
            self.slider.setValue(self.slider.value() + (1 if event.key() == Qt.Key.Key_Right else -1))
            return
        if event.key() == Qt.Key.Key_Escape:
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
