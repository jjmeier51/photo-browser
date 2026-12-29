"""Photo Browser for Mac's photo and video viewer — the iPhone app's viewer on the Mac: one item at a time on black,
the listing's order, a top and a bottom bar that a click hides or shows (the iPhone's tap), and an Info panel.

**The window fits the picture, as tall as the display.** It opens over Photo Browser for Mac's window (`box`), on its
display, the full height of that display (below the menu bar, above the Dock), and takes each item's shape at
that height — a portrait video or photo has no black bars beside it; only an item too wide for the display at
full height (a panorama) is as wide as the display instead. Moving to the next item re-fits it around the same
centre. Resizing the window by hand makes that the new size to fit within.
The bars sit above and below the picture, never over it (they used to be translucent overlays, which hid the
top and bottom of every photo — and Qt draws a video above any widget laid over it, so a video's controls were
never seen at all). A click still hides them (the iPhone's tap), and the window re-fits.

**Nothing but the picture** (`_Chrome`). The bars are the same black as the stage — no strips, no lines — and
what's on them is see-through: at rest the controls are dimmed, the one the mouse is over is at full strength,
and when the mouse has rested a few seconds **everything fades away** (the pointer too), leaving the picture alone
on black; moving the mouse brings the controls back. Nothing moves when they fade — the picture keeps its place —
and flipping through with ←/→ doesn't bring them back. They stay while the mouse is over a bar, a menu is open or
the scrubber is being dragged, and ⋯ ▸ Keep Controls Visible turns the fading off. The scrubber is a hairline
whose knob appears under the mouse; the resolution and HDR marks are plain small text. On a Mac the title bar
has no background of its own (`NoTitleBarBackgroundHint`), so it's black with the rest.

**HDR as QuickTime Player and Preview show it** (`viewer_surface`): Qt Multimedia decodes with FFmpeg and maps HDR
to standard range with its own shaders (an HDR video came out brighter and harsher than in QuickTime), and Qt
reads only an HDR photo's standard-range picture. So on a Mac, macOS draws the picture itself into a native view
(`_NativeStage`): videos through AVFoundation — QuickTime's own player — and HDR photos through Core Image (gain
map applied) and AppKit, in HDR on a display with the headroom. Qt still says where the picture goes (fit, zoom,
pan) and gets every click. Qt's player stays for what AVFoundation can't open (MKV, WebM, AVI…) or turns down,
and for everything while the Swift library is being built or can't be (no Xcode tools).

- **Photos** (`_ImageStage`): fitted to the window; the mouse wheel (toward you zooms in, away zooms out), pinch, ⌘-scroll, +/− or the zoom buttons, a double-click
  toggles fit / actual size at the point clicked, drag to pan. Read with Qt (its HEIC plug-in on the Mac) or,
  failing that, Pillow (pillow-heif), off the main thread, the neighbours read ahead so ←/→ is instant. An HDR
  photo shows Qt's picture first, then macOS's HDR one in its place (`_NativeStage`, the same zoom and pan).
- **Videos** (`_VideoStage`): AVFoundation on the Mac (Qt Multimedia otherwise) — play/pause, a scrubber you
  click or drag anywhere along (the video pauses while you drag; hovering shows the time there), looping like the
  iPhone's, ±15 s (J/L, or a click on ⏪ / ⏩ — held, they rewind and fast-forward), a frame step (, and .), a
  Slo-Mo button (¼×, \\) and speeds ⅛×–8× ([ / ]) — slow motion (½×, ¼×, ⅛×, as the iPhone's Slo-Mo), mute and a volume slider (remembered; squared to
  sound even, `loudness`),
  **zoom** (the same buttons and keys, the mouse wheel, pinch, double-click; under Qt's player, zoomed in, the video is drawn by
  a `QGraphicsVideoItem` that can be scaled and dragged — fitted, by the faster `QVideoWidget`), and **Save
  Frame** (the camera — a standard-range PNG in a "Screenshots" folder beside the video,
  `frame_export.save_frame`) and **Export All Frames…**. With neither player it shows the video's picture and
  offers Open With… (QuickTime Player).
- **Top right**: the resolution, quietly — 4K, 1080p, 720p, 8K… for a video (the iPhone app's long-side rule),
  megapixels for a photo — and HDR when it is (`media_info`: an HLG/PQ/Dolby Vision track; a gain map or HLG/PQ
  photo). Beside it, ♡ (Favorite) and ✦ (To AI) — the iPhone app's labels, which Photo Browser for Mac shares with it.
- **Moving around**: ←/→ (or a two-finger swipe when not zoomed), Esc or ↓ closes, I (or ↑) the Info panel,
  F full screen, S a slideshow (3 s a photo; a video plays out first), ⇧⌘F / ⇧⌘A Favorite / To AI, ⌘⌫ Move to
  Trash; the ⋯ menu has the rest.
- **Info panel**: name, when it was taken or recorded (`media_info`), size and dimensions, length, camera,
  place (with a link to Maps), caption, folder, tags (and Edit Tags…).

The viewer doesn't touch files itself: Photo Browser for Mac hands it what to do for the trash, tags, labels, revealing a
file and exporting frames (`hooks`), so it works the same from a folder, a search or a collection.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Callable

from PySide6.QtCore import (QEvent, QObject, QPoint, QPointF, QPropertyAnimation, QRect, QRectF, QSize, QSizeF, Qt,
                            QTimer, QUrl, Signal)
from PySide6.QtGui import (QAction, QColor, QCursor, QDesktopServices, QFont, QFontMetrics, QIcon, QImage, QImageReader,
                           QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QShortcut)
from PySide6.QtWidgets import (QApplication, QFrame, QGraphicsOpacityEffect, QGraphicsPixmapItem, QGraphicsScene,
                               QGraphicsView, QHBoxLayout,
                               QLabel, QMenu, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSlider, QStackedLayout,
                               QStackedWidget, QStyle, QStyleOptionSlider, QToolButton, QToolTip, QVBoxLayout,
                               QWidget)

import media_info
import viewer_surface
import app_identity

IS_MAC = sys.platform == "darwin"
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".gif", ".tif", ".tiff", ".bmp", ".avif",
              ".dng", ".cr2", ".cr3", ".nef", ".arw", ".raf", ".orf", ".rw2"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm", ".3gp", ".mts", ".m2ts", ".ts", ".wmv", ".flv"}
SLIDE_SECONDS = 3.0
HDR_HOLD_MS = 900             # how long an HDR photo may take to appear before its standard-range picture stands in
CHROME_BG = "#000000"                    # the bars are the stage's own black: no strip above or below the picture
REST, FULL = 0.62, 1.0                   # how strong the controls are: at rest, and under the mouse
IDLE_SECONDS = 2.6                       # the mouse still this long: the controls fade away


def is_media(path: str) -> bool:
    ext = os.path.splitext(path)[1].lower()
    return ext in IMAGE_EXTS or ext in VIDEO_EXTS


def is_video(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in VIDEO_EXTS


def human(n: float) -> str:
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return f"{n:,.0f} {unit}" if unit == "bytes" else f"{n:,.1f} {unit}"
        n /= 1000
    return f"{n:.1f} TB"


@dataclass
class Hooks:
    """What the viewer asks of Photo Browser for Mac (each may be None: the button is left out)."""
    trash: Callable[[list[str]], bool] | None = None          # → True when moved to the Trash
    tags_of: Callable[[str], list[str]] | None = None
    edit_tags: Callable[[str], None] | None = None
    reveal: Callable[[str], None] | None = None               # show the file in its pane
    export_frames: Callable[[str], None] | None = None
    save_frame: Callable[..., str | None] | None = None   # (video, seconds, standard_range) → saved file
    labels_of: Callable[[str], list[str]] | None = None       # "favorite", "ai" — the iPhone app's labels
    remove_objects: Callable[[str], None] | None = None       # the photo → Remove Objects (remove_window.py)
    reframe: Callable[[str], None] | None = None              # the photo → Reframe (reframe_window.py)
    set_label: Callable[[str, str, bool], None] | None = None  # (path, label, on)
    set_to_delete: Callable[[str, bool], None] | None = None   # (path, on): the "to-delete" tag (TO_DELETE_TAG)
    set_tag: Callable[[str, str, bool], None] | None = None   # (path, tag, on): a QUICK_TAGS key's tag
    age_of: Callable[[str, float | None], str] | None = None   # (path, when taken) → "27 · born …" (folder birthdays)
    age: Callable[[str], int | None] | None = None            # the Age shown beside the resolution (None: no birthday)
    set_cover: Callable[[str, float | None], str] | None = None   # (path, a video's seconds) → what to say
    gif_cover: Callable[[str, float], None] | None = None     # (video, the moment it's at) → the Create GIF window
    clip_video: Callable[[str, float], None] | None = None    # (video, the moment it's at) → the Clip Video window
    video_cover: Callable[[str, float | None], str] | None = None   # (video, seconds — None: remove) → what to say
    has_video_cover: Callable[[str], bool] | None = None      # whether a cover was chosen for the video
    edit_photo: Callable[[str], None] | None = None           # the photo → the photo editor
    edit_with_ai: Callable[[str], None] | None = None         # the photo → Edit with AI (ai_window.py)
    shown: Callable[[str], None] | None = None                # the viewer moved to this file (the pane's highlight follows)
    live_motion: Callable[[str], str] | None = None           # a photo → its Live Photo's movie ("" — it isn't one)
    review: "Review | None" = None                            # results not saved yet: Save / Discard in the bar
    triage: "Triage | None" = None                            # Clean Up: Delete / Keep / Favorite under the picture
    extra: dict = field(default_factory=dict)


@dataclass
class Triage:
    """Clean Up (cleanup.py, cleanup_window.py): the items are gone through one at a time and each gets an answer
    — "delete", "keep" or "favorite". The viewer then has a bar under the picture with the three answers (and
    their keys), Back, Undo and how far along it is; whoever opened it keeps the answers and does the rest."""
    state: Callable[[str], str]               # the item's answer: "" (none yet), "delete", "keep", "favorite"
    decide: Callable[[str, str], None]        # (path, answer)
    undo: Callable[[], str]                   # the last answer taken back → its item ("" — nothing to undo)
    counts: Callable[[], dict]                # {"total", "decided", "left", "delete", "keep", "favorite"}
    done: Callable[[], None]                  # Done, the window's close, or the last item answered
    menu: Callable[[QMenu], None] | None = None   # the bar's ⋯: options, filled each time it opens
    title: str = "Clean Up"
    # a fourth answer, when the folder is one person's (refusals.py): (answer, button, tip, said) — key N.
    # ("not", "Not Harper", "This isn't her — …", "marked as not Harper")
    extra: tuple[str, str, str, str] | None = None


@dataclass
class Review:
    """Pictures looked at before they're kept — Edit / Create with AI's results, opened full size from their
    window. The viewer then has **Save** and **Discard** in its bar (⌘S / ⌘D); the window that owns the results
    does the work and remembers the answer."""
    state: Callable[[str], str]               # "keep" (not decided), "discard", "saved" — "" when it isn't one of them
    save: Callable[[str], str]                # save it now → what to say ("" = it couldn't be)
    discard: Callable[[str, bool], None]      # (path, True): leave it out · (path, False): keep it after all


# ----------------------------------------------------------------------------- reading photos

def read_image(path: str, max_side: int = 0) -> QImage:
    """The photo upright (EXIF orientation applied): Qt first, then Pillow (HEIC, odd TIFFs). `max_side`
    > 0 scales a very large one down while reading."""
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    if max_side and reader.size().isValid():
        sz = reader.size()
        longest = max(sz.width(), sz.height())
        if longest > max_side:
            reader.setScaledSize(sz.scaled(max_side, max_side, Qt.AspectRatioMode.KeepAspectRatio))
    img = reader.read()
    if not img.isNull():
        return img
    try:
        import batch_crop
        src = batch_crop.open_upright(path)
        im = src.image.convert("RGBA")
        if max_side and max(im.size) > max_side:
            im.thumbnail((max_side, max_side))
        data = im.tobytes()
        return QImage(data, im.width, im.height, im.width * 4, QImage.Format.Format_RGBA8888).copy()
    except Exception:  # noqa: BLE001 — a file nothing can read shows as such
        return QImage()


class _Loaded(QObject):
    done = Signal(str, QImage)


class _ImageLoader:
    """Photos read on worker threads, kept for a while (the current one and its neighbours)."""

    KEEP = 8

    def __init__(self) -> None:
        self.signals = _Loaded()
        self.cache: OrderedDict[str, QImage] = OrderedDict()
        self.pending: set[str] = set()
        self.signals.done.connect(self._store, Qt.ConnectionType.QueuedConnection)

    def get(self, path: str) -> QImage | None:
        if path in self.cache:
            self.cache.move_to_end(path)
            return self.cache[path]
        self.request(path)
        return None

    def request(self, path: str) -> None:
        if path in self.cache or path in self.pending:
            return
        self.pending.add(path)
        threading.Thread(target=lambda: self.signals.done.emit(path, read_image(path, 12000)), daemon=True).start()

    def _store(self, path: str, img: QImage) -> None:
        self.pending.discard(path)
        self.cache[path] = img
        while len(self.cache) > self.KEEP:
            self.cache.popitem(last=False)


# ----------------------------------------------------------------------------- the photo stage

class _ImageStage(QGraphicsView):
    """A photo, fitted; zoom by the mouse wheel (about the pointer, out no further than the fit), pinch, ⌘-scroll,
    +/− or double-click; pan by dragging (or a two-finger scroll when zoomed). A two-finger swipe
    sideways while fitted asks for the next or previous item (`swiped`); a click `tapped`."""
    swiped = Signal(int)
    tapped = Signal()
    zoom_changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.item = QGraphicsPixmapItem()
        self.item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.scene().addItem(self.item)
        self.setBackgroundBrush(QColor("black"))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.fitted = True
        self._swipe = 0.0
        self._swipe_at = 0.0
        self._press: QPoint | None = None
        self._tap = QTimer(self)
        self._tap.setSingleShot(True)
        self._tap.setInterval(_double_click_ms())
        self._tap.timeout.connect(self.tapped.emit)
        self.message = ""

    def show_image(self, img: QImage | None, message: str = "") -> None:
        self.message = message
        self.item.setPixmap(QPixmap.fromImage(img) if img is not None and not img.isNull() else QPixmap())
        self.scene().setSceneRect(QRectF(self.item.pixmap().rect()))
        self.fit()
        self.viewport().update()

    def _fit_scale(self) -> float:
        pm = self.item.pixmap()
        r = self.viewport().rect()
        scale = min(r.width() / max(pm.width(), 1), r.height() / max(pm.height(), 1))
        # Filled to the window, which has the photo's shape — a small photo is enlarged rather than left
        # in a black frame (only a tiny one is held back).
        return min(scale, 8.0 if max(pm.width(), pm.height()) >= 200 else 3.0)

    def fit(self) -> None:
        self.resetTransform()
        pm = self.item.pixmap()
        if not pm.isNull():
            scale = self._fit_scale()
            self.scale(scale, scale)
            self.centerOn(self.item)
        self.fitted = True
        self.zoom_changed.emit()

    def scale_now(self) -> float:
        return self.transform().m11()

    def zoom(self, factor: float, at: QPoint | None = None) -> None:
        if self.item.pixmap().isNull():
            return
        current = self.transform().m11()
        target = max(0.05, min(current * factor, 16.0))
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse if at is not None
                                     else QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.scale(target / current, target / current)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.fitted = False
        self.zoom_changed.emit()

    def actual_size(self, at: QPoint) -> None:
        scene_pt = self.mapToScene(at)
        self.resetTransform()
        self.centerOn(scene_pt)
        self.fitted = False
        self.zoom_changed.emit()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.fitted:
            self.fit()

    def drawForeground(self, painter: QPainter, rect: QRectF) -> None:  # noqa: N802
        if self.message and self.item.pixmap().isNull():
            painter.save()
            painter.resetTransform()
            painter.setPen(QColor(200, 200, 205))
            painter.drawText(self.viewport().rect(), Qt.AlignmentFlag.AlignCenter, self.message)
            painter.restore()

    def wheel_zoom(self, factor: float, at: QPoint) -> None:
        """The wheel's zoom, about the pointer: in as far as zoom goes, out no further than the fit."""
        if self.item.pixmap().isNull():
            return
        if factor < 1 and (self.fitted or self.scale_now() * factor <= self._fit_scale() * 1.001):
            if not self.fitted:
                self.fit()
            return
        self.zoom(factor, at)

    def wheelEvent(self, event) -> None:  # noqa: N802
        if wheel_zooms(event):
            self.wheel_zoom(wheel_factor(event), event.position().toPoint())
            event.accept()
            return
        dx, dy = event.pixelDelta().x() or event.angleDelta().x() / 4, event.pixelDelta().y() or event.angleDelta().y() / 4
        if self.fitted and abs(dx) > abs(dy):
            now = time.monotonic()
            if now - self._swipe_at > 0.6:             # a new swipe: count afresh
                self._swipe = 0.0
            self._swipe += dx
            if abs(self._swipe) > 120 and now - self._swipe_at > 0.6:
                self._swipe_at = now
                self.swiped.emit(-1 if self._swipe > 0 else 1)
                self._swipe = 0.0
            return
        if not self.fitted:
            super().wheelEvent(event)

    def event(self, event) -> bool:
        if event.type() == event.Type.NativeGesture:
            kind = event.gestureType()
            if kind == Qt.NativeGestureType.ZoomNativeGesture:
                self.zoom(1.0 + event.value(), event.position().toPoint())
                return True
            if kind == Qt.NativeGestureType.SmartZoomNativeGesture:
                self.fit() if not self.fitted else self.actual_size(event.position().toPoint())
                return True
        return super().event(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._press = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        super().mouseReleaseEvent(event)
        if self._press is not None and (event.position().toPoint() - self._press).manhattanLength() < 4:
            self._tap.start()                           # a click — unless a double-click follows
        self._press = None

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self._tap.stop()
        if self.fitted:
            self.actual_size(event.position().toPoint())
        else:
            self.fit()


SPEEDS = (("⅛× (Slo-Mo)", 0.125), ("¼× (Slo-Mo)", 0.25), ("½×", 0.5), ("1×", 1.0), ("1.5×", 1.5), ("2×", 2.0),
          ("4×", 4.0), ("8×", 8.0))
SLOMO_RATE = 0.25            # the Slo-Mo button: the iPhone's 4× slower
SCAN_HOLD_MS = 350           # a press held this long on ⏪ / ⏩ scans instead of jumping 15 s
SCAN_RATE = 4.0              # fast-forward while ⏩ is held
SCAN_BACK = 0.6              # rewind while ⏪ is held: this many seconds back…
SCAN_TICK = 120              # …every this many ms (≈ 5× backwards)
WHEEL_STEP = 1.0015                          # zoom per eighth of a degree: one wheel notch (120) ≈ 1.2×


def wheel_zooms(event) -> bool:
    """Whether a scroll zooms: a mouse's scroll wheel does (its events come without a scroll phase), and so does
    ⌘- or Ctrl-scroll. A trackpad's or Magic Mouse's two-finger scroll (phased) keeps swiping to the next item
    and panning a zoomed picture — pinching zooms there."""
    if event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier):
        return True
    return event.phase() == Qt.ScrollPhase.NoScrollPhase and not event.angleDelta().isNull()


def wheel_factor(event) -> float:
    """Wheel toward you (down) zooms in, away from you (up) zooms out — the way the person asked for it (Nov 9;
    it was the other way round)."""
    steps = event.angleDelta().y() or event.angleDelta().x()     # ⇧-scroll turns a wheel's notches sideways
    return WHEEL_STEP ** -steps


def _double_click_ms() -> int:
    from PySide6.QtWidgets import QApplication
    return QApplication.doubleClickInterval() if QApplication.instance() else 300


# ----------------------------------------------------------------------------- icons

def _heart(r: QRectF) -> QPainterPath:
    x, y, w, h = r.x(), r.y(), r.width(), r.height()
    path = QPainterPath()
    path.moveTo(x + w * 0.5, y + h)
    path.cubicTo(x + w * 0.08, y + h * 0.66, x - w * 0.02, y + h * 0.32, x + w * 0.2, y + h * 0.1)
    path.cubicTo(x + w * 0.34, y - h * 0.02, x + w * 0.48, y + h * 0.06, x + w * 0.5, y + h * 0.2)
    path.cubicTo(x + w * 0.52, y + h * 0.06, x + w * 0.66, y - h * 0.02, x + w * 0.8, y + h * 0.1)
    path.cubicTo(x + w * 1.02, y + h * 0.32, x + w * 0.92, y + h * 0.66, x + w * 0.5, y + h)
    path.closeSubpath()
    return path


def _star(c: QPointF, r: float) -> QPainterPath:
    path = QPainterPath()
    k = r * 0.22
    path.moveTo(c.x(), c.y() - r)
    path.quadTo(c.x() + k, c.y() - k, c.x() + r, c.y())
    path.quadTo(c.x() + k, c.y() + k, c.x(), c.y() + r)
    path.quadTo(c.x() - k, c.y() + k, c.x() - r, c.y())
    path.quadTo(c.x() - k, c.y() - k, c.x(), c.y() - r)
    path.closeSubpath()
    return path


def icon(name: str, color: str = "#F2F2F7", size: int = 18) -> QIcon:
    """The viewer's line icons, drawn so they match on every Mac (no emoji fallbacks)."""
    dpr = 3
    pm = QPixmap(size * dpr, size * dpr)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(dpr)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    c = QColor(color)
    p.setPen(QPen(c, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    s = float(size)
    if name == "close":
        p.drawLine(QPointF(s * 0.28, s * 0.28), QPointF(s * 0.72, s * 0.72))
        p.drawLine(QPointF(s * 0.72, s * 0.28), QPointF(s * 0.28, s * 0.72))
    elif name in ("heart", "heart.fill"):
        if name == "heart.fill":
            p.setBrush(c)
        p.drawPath(_heart(QRectF(s * 0.14, s * 0.2, s * 0.72, s * 0.64)))
    elif name in ("bin", "bin.fill"):                         # To Delete: a bin with its lid
        if name == "bin.fill":
            p.setBrush(c)
        body = QPainterPath()
        body.moveTo(s * 0.27, s * 0.32)
        body.lineTo(s * 0.33, s * 0.84)
        body.lineTo(s * 0.67, s * 0.84)
        body.lineTo(s * 0.73, s * 0.32)
        body.closeSubpath()
        p.drawPath(body)
        p.drawLine(QPointF(s * 0.18, s * 0.26), QPointF(s * 0.82, s * 0.26))
        p.drawLine(QPointF(s * 0.41, s * 0.26), QPointF(s * 0.44, s * 0.16))
        p.drawLine(QPointF(s * 0.44, s * 0.16), QPointF(s * 0.56, s * 0.16))
        p.drawLine(QPointF(s * 0.56, s * 0.16), QPointF(s * 0.59, s * 0.26))
        if name == "bin":
            for x in (0.43, 0.57):
                p.drawLine(QPointF(s * x, s * 0.42), QPointF(s * x, s * 0.74))
    elif name == "sparkles":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawPath(_star(QPointF(s * 0.42, s * 0.58), s * 0.32))
        p.drawPath(_star(QPointF(s * 0.76, s * 0.24), s * 0.16))
    elif name == "camera":
        p.drawRoundedRect(QRectF(s * 0.12, s * 0.3, s * 0.76, s * 0.5), 2.5, 2.5)
        p.drawLine(QPointF(s * 0.36, s * 0.3), QPointF(s * 0.42, s * 0.2))
        p.drawLine(QPointF(s * 0.42, s * 0.2), QPointF(s * 0.58, s * 0.2))
        p.drawLine(QPointF(s * 0.58, s * 0.2), QPointF(s * 0.64, s * 0.3))
        p.drawEllipse(QPointF(s * 0.5, s * 0.55), s * 0.14, s * 0.14)
    elif name == "frames":                                    # a strip of film
        p.drawRoundedRect(QRectF(s * 0.16, s * 0.18, s * 0.68, s * 0.64), 2, 2)
        p.drawLine(QPointF(s * 0.32, s * 0.18), QPointF(s * 0.32, s * 0.82))
        p.drawLine(QPointF(s * 0.68, s * 0.18), QPointF(s * 0.68, s * 0.82))
    elif name == "info":
        p.drawEllipse(QPointF(s * 0.5, s * 0.5), s * 0.36, s * 0.36)
        p.drawLine(QPointF(s * 0.5, s * 0.46), QPointF(s * 0.5, s * 0.68))
        p.setBrush(c)
        p.drawEllipse(QPointF(s * 0.5, s * 0.33), s * 0.03, s * 0.03)
    elif name == "more":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        for x in (0.26, 0.5, 0.74):
            p.drawEllipse(QPointF(s * x, s * 0.5), s * 0.07, s * 0.07)
    elif name == "play":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        path = QPainterPath()
        path.moveTo(s * 0.3, s * 0.2)
        path.lineTo(s * 0.8, s * 0.5)
        path.lineTo(s * 0.3, s * 0.8)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "pause":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawRoundedRect(QRectF(s * 0.26, s * 0.2, s * 0.16, s * 0.6), 1.5, 1.5)
        p.drawRoundedRect(QRectF(s * 0.58, s * 0.2, s * 0.16, s * 0.6), 1.5, 1.5)
    elif name in ("speaker", "speaker.off"):
        path = QPainterPath()
        path.moveTo(s * 0.14, s * 0.4)
        path.lineTo(s * 0.3, s * 0.4)
        path.lineTo(s * 0.5, s * 0.22)
        path.lineTo(s * 0.5, s * 0.78)
        path.lineTo(s * 0.3, s * 0.6)
        path.lineTo(s * 0.14, s * 0.6)
        path.closeSubpath()
        p.drawPath(path)
        if name == "speaker":
            p.drawArc(QRectF(s * 0.46, s * 0.3, s * 0.28, s * 0.4), -50 * 16, 100 * 16)
            p.drawArc(QRectF(s * 0.46, s * 0.18, s * 0.42, s * 0.64), -50 * 16, 100 * 16)
        else:
            p.drawLine(QPointF(s * 0.62, s * 0.38), QPointF(s * 0.86, s * 0.62))
            p.drawLine(QPointF(s * 0.86, s * 0.38), QPointF(s * 0.62, s * 0.62))
    elif name in ("frame.back", "frame.fwd"):                # one frame: a bar and an arrowhead against it
        fwd = name == "frame.fwd"
        bar_x = s * (0.70 if fwd else 0.30)
        p.drawLine(QPointF(bar_x, s * 0.26), QPointF(bar_x, s * 0.74))
        tri = QPainterPath()
        if fwd:
            tri.moveTo(s * 0.26, s * 0.26)
            tri.lineTo(s * 0.58, s * 0.5)
            tri.lineTo(s * 0.26, s * 0.74)
        else:
            tri.moveTo(s * 0.74, s * 0.26)
            tri.lineTo(s * 0.42, s * 0.5)
            tri.lineTo(s * 0.74, s * 0.74)
        tri.closeSubpath()
        p.setBrush(c)
        p.drawPath(tri)
    elif name in ("rewind", "ffwd"):                          # two arrowheads, pointing back or on
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        for x in (0.12, 0.47):
            tri = QPainterPath()
            if name == "ffwd":
                tri.moveTo(s * x, s * 0.26)
                tri.lineTo(s * (x + 0.4), s * 0.5)
                tri.lineTo(s * x, s * 0.74)
            else:
                tri.moveTo(s * (x + 0.4), s * 0.26)
                tri.lineTo(s * x, s * 0.5)
                tri.lineTo(s * (x + 0.4), s * 0.74)
            tri.closeSubpath()
            p.drawPath(tri)
    elif name == "slomo":                                     # the iPhone's Slo-Mo mark: a ring of dashes
        import math
        for k in range(12):
            a = k * math.pi / 6
            r0, r1 = s * (0.26 if k % 3 else 0.2), s * 0.36
            p.drawLine(QPointF(s * 0.5 + r0 * math.cos(a), s * 0.5 + r0 * math.sin(a)),
                       QPointF(s * 0.5 + r1 * math.cos(a), s * 0.5 + r1 * math.sin(a)))
    elif name in ("prev", "next"):
        x0, x1 = (s * 0.62, s * 0.36) if name == "prev" else (s * 0.38, s * 0.64)
        p.drawPolyline([QPointF(x0, s * 0.2), QPointF(x1, s * 0.5), QPointF(x0, s * 0.8)])
    elif name in ("minus", "plus"):
        p.drawLine(QPointF(s * 0.24, s * 0.5), QPointF(s * 0.76, s * 0.5))
        if name == "plus":
            p.drawLine(QPointF(s * 0.5, s * 0.24), QPointF(s * 0.5, s * 0.76))
    elif name == "check":
        p.setPen(QPen(c, 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolyline([QPointF(s * 0.22, s * 0.54), QPointF(s * 0.42, s * 0.74), QPointF(s * 0.8, s * 0.28)])
    elif name == "undo":                                      # an arrow curling back
        arc = QPainterPath()
        arc.moveTo(s * 0.3, s * 0.4)
        arc.cubicTo(s * 0.62, s * 0.26, s * 0.86, s * 0.5, s * 0.66, s * 0.76)
        p.drawPath(arc)
        p.drawPolyline([QPointF(s * 0.44, s * 0.22), QPointF(s * 0.28, s * 0.4), QPointF(s * 0.48, s * 0.52)])
    p.end()
    return QIcon(pm)


# ----------------------------------------------------------------------------- the scrubber

class _JumpSlider(QSlider):
    """A slider where a click anywhere along it puts the handle there — and the drag carries on from that spot.
    (A plain QSlider only pages a step towards the click.) `sliderMoved` is sent for the jump too."""

    def _value_at(self, x: float) -> int:
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        groove = self.style().subControlRect(QStyle.ComplexControl.CC_Slider, opt,
                                             QStyle.SubControl.SC_SliderGroove, self)
        handle = self.style().subControlRect(QStyle.ComplexControl.CC_Slider, opt,
                                             QStyle.SubControl.SC_SliderHandle, self)
        span = max(1, groove.width() - handle.width())
        return QStyle.sliderValueFromPosition(self.minimum(), self.maximum(),
                                              int(x - groove.x() - handle.width() / 2), span)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.maximum() > self.minimum():
            opt = QStyleOptionSlider()
            self.initStyleOption(opt)
            handle = self.style().subControlRect(QStyle.ComplexControl.CC_Slider, opt,
                                                 QStyle.SubControl.SC_SliderHandle, self)
            if not handle.contains(event.position().toPoint()):
                v = self._value_at(event.position().x())
                self.setValue(v)
                self.sliderMoved.emit(v)
        super().mousePressEvent(event)          # the handle is under the pointer now: the press starts a drag


class _Scrubber(_JumpSlider):
    """The video's timeline: a click anywhere along it jumps there, then drags on; hovering shows the time
    under the pointer."""

    def __init__(self) -> None:
        super().__init__(Qt.Orientation.Horizontal)
        self.setObjectName("Scrubber")
        self.setMouseTracking(True)
        self.setRange(0, 0)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        super().mouseMoveEvent(event)
        if self.maximum() > 0:
            ms = self._value_at(event.position().x())
            QToolTip.showText(event.globalPosition().toPoint(), media_info.clock(ms / 1000), self)


# ----------------------------------------------------------------------------- the stage macOS draws

MAX_HDR_PIXELS = 24_000_000      # an HDR photo is held as 16-bit floats (8 bytes a pixel): bigger is shown smaller


class _NativeStage(QWidget):
    """Where macOS draws the picture itself (`viewer_surface`): a video by AVFoundation — QuickTime Player's own
    player, so HDR looks as it does there — or an HDR photo in HDR. The widget has its own native view for the
    surface to live in; Qt keeps where the picture goes (`picture_rect`: fitted, zoomed about a point, dragged —
    as `_ImageStage` does for photos) and gets every click, which the surface lets through. `tapped`, `swiped`
    and `zoom_changed` as `_ImageStage`; `picture_done(ok)` once a photo has been read, or couldn't be."""
    tapped = Signal()
    swiped = Signal(int)
    zoom_changed = Signal()
    picture_done = Signal(bool)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)   # only this widget goes native
        self.setAutoFillBackground(True)
        pal = self.palette()
        pal.setColor(self.backgroundRole(), QColor("black"))
        self.setPalette(pal)
        self.surface: viewer_surface.Surface | None = None
        self.path = ""
        self.content = QSize()            # the picture's size in pixels, upright
        self.fitted = True
        self._scale = 1.0                 # points per pixel of the picture
        self._origin = QPointF()          # the picture's top left in this widget
        self._press: QPointF | None = None
        self._origin_at_press = QPointF()
        self._swipe = 0.0
        self._swipe_at = 0.0
        self._tap = QTimer(self)
        self._tap.setSingleShot(True)
        self._tap.setInterval(_double_click_ms())
        self._tap.timeout.connect(self.tapped.emit)
        self._watch = QTimer(self)        # a photo being read
        self._watch.setInterval(40)
        self._watch.timeout.connect(self._check_picture)

    def attach(self) -> bool:
        """The surface, made the first time it's wanted (False while the library is being built, or without it)."""
        if self.surface is not None:
            return True
        lib = viewer_surface.library()
        if lib is None:
            return False
        try:
            self.surface = viewer_surface.Surface(lib, int(self.winId()))
        except (OSError, TypeError, ValueError):
            return False
        self.surface.layout()
        self.apply_hdr()
        self._apply()
        return True

    def release(self) -> None:
        self._watch.stop()
        if self.surface is not None:
            self.surface.destroy()
            self.surface = None

    # -- what's shown
    def show_video(self, path: str, size: QSize) -> bool:
        if not self.attach():
            return False
        self._watch.stop()
        self.path, self.content = path, QSize(size)
        self.surface.open_video(path)
        self.fit()
        return True

    def show_picture(self, path: str, size: QSize) -> bool:
        """Starts reading an HDR photo; `picture_done` says when it's there to be shown."""
        if not self.attach():
            return False
        self.path, self.content = path, QSize(size)
        self.surface.open_image(path, MAX_HDR_PIXELS)
        self.fit()
        self._watch.start()
        return True

    def clear(self) -> None:
        self._watch.stop()
        self.path, self.content = "", QSize()
        if self.surface is not None:
            self.surface.clear()

    def adopt_size(self) -> None:
        """The picture's size from macOS, when the file's header didn't give one."""
        if self.content.isEmpty() and self.surface is not None:
            w, h = self.surface.content_size()
            if w >= 1 and h >= 1:
                self.content = QSize(round(w), round(h))
                self.fit()

    def _check_picture(self) -> None:
        state = self.surface.state() if self.surface is not None else viewer_surface.FAILED
        if state == viewer_surface.LOADING:
            return
        self._watch.stop()
        if state == viewer_surface.READY:
            self.adopt_size()
        self.picture_done.emit(state == viewer_surface.READY)

    def apply_hdr(self) -> None:
        """Settings ▸ HDR on this view (standard range, toned down, full HDR)."""
        if self.surface is not None:
            self.surface.set_dynamic_range(viewer_surface.hdr_mode())

    # -- where the picture goes
    def _fit_scale(self) -> float:
        w, h = self.content.width(), self.content.height()
        if w <= 0 or h <= 0 or self.width() <= 0 or self.height() <= 0:
            return 1.0
        return min(self.width() / w, self.height() / h)

    def picture_rect(self) -> QRectF:
        """Where the picture is drawn: centred along a side it doesn't fill, never pulled in from an edge it
        overflows (so a drag can't lose it)."""
        if self.content.isEmpty():
            return QRectF(0, 0, self.width(), self.height())
        w, h = self.content.width() * self._scale, self.content.height() * self._scale
        x = (self.width() - w) / 2 if w <= self.width() else min(0.0, max(self.width() - w, self._origin.x()))
        y = (self.height() - h) / 2 if h <= self.height() else min(0.0, max(self.height() - h, self._origin.y()))
        self._origin = QPointF(x, y)
        return QRectF(x, y, w, h)

    def _apply(self) -> None:
        r = self.picture_rect()
        if self.surface is not None:
            self.surface.set_rect(r.x(), r.y(), r.width(), r.height())
        if self.fitted:
            self.unsetCursor()
        elif self._press is None:
            self.setCursor(Qt.CursorShape.OpenHandCursor)

    def scale_now(self) -> float:
        return self._scale

    def fit(self) -> None:
        self._scale = self._fit_scale()
        self._origin = QPointF()
        self.fitted = True
        self._apply()
        self.zoom_changed.emit()

    def _zoom_to(self, target: float, at: QPointF | QPoint | None) -> None:
        p = QPointF(at) if at is not None else QPointF(self.width() / 2, self.height() / 2)
        k = target / max(self._scale, 1e-9)
        self._origin = p - (p - self._origin) * k
        self._scale = target
        self.fitted = False
        self._apply()
        self.zoom_changed.emit()

    def zoom(self, factor: float, at: QPointF | QPoint | None = None) -> None:
        """In or out about `at` (the middle when None); back out past the fit, it fits."""
        if self.content.isEmpty():
            return
        target = min(self._scale * factor, 16.0)
        if target <= self._fit_scale() * 1.001:
            if not self.fitted:
                self.fit()
            return
        self._zoom_to(target, at)

    def actual_size(self, at: QPointF | QPoint | None = None) -> None:
        """100 %: one pixel of the picture to one point."""
        if self.content.isEmpty():
            return
        if abs(self._fit_scale() - 1.0) < 1e-3:
            self.fit()
        else:
            self._zoom_to(1.0, at)

    # -- Qt's events (the surface passes them all through)
    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.surface is not None:
            self.surface.layout()
        if self.fitted:
            self.fit()
        else:
            old = event.oldSize()
            if old.isValid():
                self._origin += QPointF((self.width() - old.width()) / 2, (self.height() - old.height()) / 2)
            self._apply()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self.surface is not None:
            self.surface.layout()
            self._apply()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position()
            self._origin_at_press = QPointF(self._origin)
            if not self.fitted:
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
        event.accept()                    # not on to the video stage, which would count it as a tap too

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._press is not None and not self.fitted:
            self._origin = self._origin_at_press + (event.position() - self._press)
            self._apply()
        event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._press is not None and (event.position() - self._press).manhattanLength() < 4:
            self._tap.start()             # a click — unless a double-click follows
        self._press = None
        self._apply()
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self._tap.stop()
        if self.fitted:
            self.actual_size(event.position())
        else:
            self.fit()
        event.accept()

    def wheelEvent(self, event) -> None:  # noqa: N802
        event.accept()
        if wheel_zooms(event):                        # zoom() stops at the fit going out
            self.zoom(wheel_factor(event), event.position())
            return
        dx = event.pixelDelta().x() or event.angleDelta().x() / 4
        dy = event.pixelDelta().y() or event.angleDelta().y() / 4
        if not self.fitted:
            self._origin += QPointF(dx, dy)           # scrolling pans a zoomed picture
            self._apply()
            return
        if abs(dx) > abs(dy):
            now = time.monotonic()
            if now - self._swipe_at > 0.6:            # a new swipe: count afresh
                self._swipe = 0.0
            self._swipe += dx
            if abs(self._swipe) > 120 and now - self._swipe_at > 0.6:
                self._swipe_at = now
                self.swiped.emit(-1 if self._swipe > 0 else 1)
                self._swipe = 0.0

    def event(self, event) -> bool:
        if event.type() == event.Type.NativeGesture:
            kind = event.gestureType()
            if kind == Qt.NativeGestureType.ZoomNativeGesture:
                self.zoom(1.0 + event.value(), event.position())
                return True
            if kind == Qt.NativeGestureType.SmartZoomNativeGesture:
                self.fit() if not self.fitted else self.actual_size(event.position())
                return True
        return super().event(event)


# ----------------------------------------------------------------------------- the video stage

def saved_volume() -> float:
    """The viewer's volume, 0…1, as last set (full at first)."""
    from PySide6.QtCore import QSettings
    try:
        return max(0.0, min(1.0, float(app_identity.settings().value("viewer/volume", 1.0))))
    except (TypeError, ValueError):
        return 1.0


def remember_volume(volume: float) -> None:
    from PySide6.QtCore import QSettings
    app_identity.settings().setValue("viewer/volume", round(volume, 3))


def loudness(volume: float) -> float:
    """The slider's 0…1 to the players' gain. Both take a straight amplitude, which makes the top half of a
    linear slider sound all the same; squared, each part of the slider changes the sound about evenly."""
    return max(0.0, min(1.0, volume)) ** 2


def multimedia():
    """Qt Multimedia's classes, or None when this PySide6 hasn't got them."""
    try:
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        from PySide6.QtMultimediaWidgets import QVideoWidget
        return QMediaPlayer, QAudioOutput, QVideoWidget
    except ImportError:
        return None


# What AVFoundation can't open: Qt's player (FFmpeg) plays these. Anything else it turns down falls back too.
QT_ONLY = {".mkv", ".webm", ".avi", ".wmv", ".flv"}


def apply_hdr_setting() -> None:
    """Settings ▸ HDR changed: every open viewer's photo and video views follow at once."""
    app = QApplication.instance()
    if app is None:
        return
    for w in app.allWidgets():
        if isinstance(w, _NativeStage):
            w.apply_hdr()


class _HDRBadge(QLabel):
    """The HDR badge: its tooltip is asked for when shown (`tip`), so it says how the item is being drawn now."""

    def __init__(self, text: str, tip) -> None:
        super().__init__(text)
        self._tip = tip

    def event(self, e) -> bool:  # noqa: D401 — Qt override
        if e.type() == QEvent.Type.ToolTip:
            try:
                self.setToolTip(self._tip())
            except Exception:  # noqa: BLE001 — a tooltip is a nicety
                self.setToolTip("High dynamic range")
        return super().event(e)


class _VideoStage(QWidget):
    """A video. On a Mac macOS plays it (`_NativeStage`: AVFoundation, as QuickTime Player — HDR shown as HDR);
    what AVFoundation can't open (MKV, WebM, AVI…), or everything while the native surface isn't there, Qt
    Multimedia plays — fitted, into a `QVideoWidget` (the fast path); zoomed in, into a `QGraphicsVideoItem` in a
    view that can be scaled and dragged like a photo, and back to the widget when fitted again. Without either:
    the video's picture and QuickTime Player."""
    tapped = Signal()
    swiped = Signal(int)
    ended = Signal()
    position_changed = Signal(int, int)        # ms, duration ms
    playing_changed = Signal(bool)
    zoom_changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAutoFillBackground(True)
        pal = self.palette()
        pal.setColor(self.backgroundRole(), QColor("black"))
        self.setPalette(pal)
        self.pages = QStackedLayout(self)
        self.pages.setContentsMargins(0, 0, 0, 0)
        mm = multimedia()
        self.path = ""
        self.backend = ""                      # "native", "qt", or "" (nothing playing)
        self._loop = True
        self._muted = False
        self._volume = saved_volume()
        self._autoplay = True
        self._length_ms = 0
        self._poster_image: QImage | None = None
        self._reported: tuple | None = None    # what the native player last told the bars
        self.fps = 30.0
        self._qt_fitted = True
        self.size_shown = QSize()
        self.player = self.audio = self.video = None
        self.zoom_view: QGraphicsView | None = None
        self.zoom_item = None
        self._fit_scale = 1.0
        self.poster = QLabel()
        self.poster.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.poster.setStyleSheet("color: #C8C8CD; background: black;")
        if mm is not None:
            QMediaPlayer, QAudioOutput, QVideoWidget = mm
            self.video = QVideoWidget(self)
            self.video.setStyleSheet("background: black;")
            self.player = QMediaPlayer(self)
            self.audio = QAudioOutput(self)
            self.audio.setVolume(loudness(self._volume))
            self.player.setAudioOutput(self.audio)
            self.player.setVideoOutput(self.video)
            # Only while Qt is the one playing: a late "stopped" from the last video mustn't reach the bars
            # while macOS plays this one.
            self.player.positionChanged.connect(
                lambda ms: self.position_changed.emit(ms, self.player.duration()) if self.backend == "qt" else None)
            self.player.durationChanged.connect(
                lambda d: self.position_changed.emit(self.player.position(), d) if self.backend == "qt" else None)
            self.player.playbackStateChanged.connect(
                lambda st: self.playing_changed.emit(st == QMediaPlayer.PlaybackState.PlayingState)
                if self.backend == "qt" else None)
            self.player.mediaStatusChanged.connect(self._status)
            self.pages.addWidget(self.video)
        self.pages.addWidget(self.poster)
        self.native = _NativeStage() if viewer_surface.wanted() else None
        if self.native is not None:
            self.native.tapped.connect(self.tapped)
            self.native.swiped.connect(self.swiped)
            self.native.zoom_changed.connect(self.zoom_changed)
            self.pages.addWidget(self.native)
        self._ticker = QTimer(self)            # the native player's progress, for the bars
        self._ticker.setInterval(50)
        self._ticker.timeout.connect(self._tick)

    @property
    def available(self) -> bool:
        return self.player is not None or self.native is not None

    @property
    def loop(self) -> bool:
        return self._loop

    @loop.setter
    def loop(self, on: bool) -> None:
        self._loop = bool(on)
        if self.native is not None and self.native.surface is not None:
            self.native.surface.set_loop(self._loop)

    @property
    def fitted(self) -> bool:
        return self.native.fitted if self.backend == "native" else self._qt_fitted

    def _surface(self) -> viewer_surface.Surface | None:
        return self.native.surface if self.backend == "native" and self.native is not None else None

    def show_video(self, path: str, poster: QImage | None = None, autoplay: bool = True) -> None:
        self.stop()
        self.path = path
        info = media_info.video_info(path)
        self.size_shown = QSize(int(info.get("width") or 0), int(info.get("height") or 0))
        self.fps = float(info.get("fps") or 30.0)
        self._length_ms = int((info.get("duration") or 0) * 1000)
        self._poster_image, self._autoplay = poster, autoplay
        native = self.native
        if native is not None and os.path.splitext(path)[1].lower() not in QT_ONLY \
                and native.show_video(path, self.size_shown):
            self.backend = "native"
            s = native.surface
            s.set_loop(self._loop)
            s.set_muted(self._muted)
            s.set_volume(loudness(self._volume))
            s.set_rate(1.0)
            if autoplay:
                s.play()
            self.pages.setCurrentWidget(native)
            self._reported = None
            self.position_changed.emit(0, self._length_ms)
            self._ticker.start()
            return
        self._show_with_qt()

    def _show_with_qt(self) -> None:
        self._qt_fit()
        if self.player is None:
            self.backend = ""
            poster = self._poster_image
            if poster is not None and not poster.isNull():
                self.poster.setText("")
                self.poster.setPixmap(QPixmap.fromImage(poster).scaled(
                    self.size() * 0.98, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            else:
                self.poster.setPixmap(QPixmap())
                self.poster.setText("This Mac's Qt can't play videos here — use Open With… to play it in QuickTime Player.")
            self.pages.setCurrentWidget(self.poster)
            self.position_changed.emit(0, self._length_ms)
            return
        self.backend = "qt"
        self.pages.setCurrentWidget(self.video)
        self.player.setSource(QUrl.fromLocalFile(self.path))
        self.player.setPlaybackRate(1.0)
        if self._autoplay:
            self.player.play()

    def _tick(self) -> None:
        """The native player's progress to the bars; a video macOS turned down goes to Qt's player."""
        s = self._surface()
        if s is None:
            self._ticker.stop()
            return
        state = s.state()
        if state == viewer_surface.FAILED:
            self._ticker.stop()
            self.native.clear()
            self._show_with_qt()
            return
        if state == viewer_surface.READY:
            self.native.adopt_size()
        length = int(s.duration() * 1000) or self._length_ms
        playing = s.is_playing()
        now = (int(s.position() * 1000), length, playing)
        if now != self._reported:
            if self._reported is None or now[:2] != self._reported[:2]:
                self.position_changed.emit(now[0], length)
            if self._reported is None or playing != self._reported[2]:
                self.playing_changed.emit(playing)
            self._reported = now
        if s.take_ended():
            self.ended.emit()

    def stop(self) -> None:
        self._ticker.stop()
        if self.native is not None:
            self.native.clear()
        if self.player is not None:
            self._qt_fit()
            self.player.stop()
            self.player.setSource(QUrl())
        self.backend = ""

    def release(self) -> None:
        """The window is closing: the native player goes too."""
        self.stop()
        if self.native is not None:
            self.native.release()

    def toggle(self) -> None:
        if self.is_playing():
            self.pause()
        else:
            self.play()

    def play(self) -> None:
        s = self._surface()
        if s is not None:
            s.play()
        elif self.backend == "qt":
            self.player.play()

    def pause(self) -> None:
        s = self._surface()
        if s is not None:
            s.pause()
        elif self.backend == "qt":
            self.player.pause()

    def is_playing(self) -> bool:
        s = self._surface()
        if s is not None:
            return s.is_playing()
        if self.backend != "qt":
            return False
        from PySide6.QtMultimedia import QMediaPlayer
        return self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def duration_ms(self) -> int:
        s = self._surface()
        if s is not None:
            return int(s.duration() * 1000) or self._length_ms
        return self.player.duration() if self.backend == "qt" else self._length_ms

    def seek(self, ms: int) -> None:
        length = self.duration_ms()
        ms = max(0, min(int(ms), length or int(ms)))
        s = self._surface()
        if s is not None:
            s.seek(ms / 1000)
        elif self.backend == "qt":
            self.player.setPosition(ms)

    def skip(self, seconds: float) -> None:
        self.seek(int(self.position_s() * 1000) + int(seconds * 1000))

    def step(self, frames: int) -> None:
        """One frame back or on (paused first — the iPhone's frame step)."""
        s = self._surface()
        if s is not None:
            s.step(frames)
        elif self.backend == "qt":
            self.player.pause()
            fps = max(self.fps, 1.0)                        # by frame number, aimed at the middle of the frame:
            frame = int(round(self.player.position() / 1000.0 * fps)) + frames      # adding 33 ms each time drifts
            self.seek(int(max(0.0, (frame + 0.5) / fps * 1000.0)))

    def set_rate(self, rate: float) -> None:
        s = self._surface()
        if s is not None:
            s.set_rate(rate)
        elif self.player is not None:
            self.player.setPlaybackRate(rate)

    def set_muted(self, muted: bool) -> None:
        self._muted = muted
        if self.native is not None and self.native.surface is not None:
            self.native.surface.set_muted(muted)
        if self.audio is not None:
            self.audio.setMuted(muted)

    def set_volume(self, volume: float) -> None:
        """0…1 as the slider shows it; the players get `loudness` of it."""
        self._volume = max(0.0, min(1.0, volume))
        gain = loudness(self._volume)
        if self.native is not None and self.native.surface is not None:
            self.native.surface.set_volume(gain)
        if self.audio is not None:
            self.audio.setVolume(gain)

    def position_s(self) -> float:
        s = self._surface()
        if s is not None:
            return s.position()
        return (self.player.position() / 1000) if self.backend == "qt" else 0.0

    # -- zoom
    def _zoomer(self) -> bool:
        """The zoomable view, made the first time it's wanted (False when this Qt can't draw video into one)."""
        if self.zoom_view is not None:
            return True
        if self.player is None:
            return False
        try:
            from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
        except ImportError:
            return False
        view = QGraphicsView()
        view.setScene(QGraphicsScene(view))
        view.setBackgroundBrush(QColor("black"))
        view.setFrameShape(QFrame.Shape.NoFrame)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        view.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        item = QGraphicsVideoItem()
        view.scene().addItem(item)
        view.viewport().installEventFilter(self)      # its wheel zooms too, rather than scrolling the view
        self.zoom_view, self.zoom_item = view, item
        self.pages.addWidget(view)
        return True

    def scale_now(self) -> float:
        if self.backend == "native":
            return self.native.scale_now()
        if self._qt_fitted or self.zoom_view is None:
            return self._fit_scale
        return self.zoom_view.transform().m11()

    def zoom(self, factor: float, at: QPoint | None = None) -> None:
        if self.backend == "native":
            self.native.zoom(factor, at)
            return
        if self.backend != "qt":
            return
        if self._qt_fitted:
            if factor <= 1.0 or not self._zoomer():
                return
            w, h = self.size_shown.width(), self.size_shown.height()
            if w <= 0 or h <= 0:
                w, h = max(self.width(), 1), max(self.height(), 1)
            self.zoom_item.setSize(QSizeF(w, h))
            self.zoom_view.scene().setSceneRect(QRectF(0, 0, w, h))
            self._fit_scale = min(self.width() / w, self.height() / h)
            self.player.setVideoOutput(self.zoom_item)
            self.pages.setCurrentWidget(self.zoom_view)
            self.zoom_view.resetTransform()
            target = self._fit_scale * factor
            self.zoom_view.scale(target, target)
            self.zoom_view.centerOn(self.zoom_item)
            self._qt_fitted = False
        else:
            current = self.zoom_view.transform().m11()
            target = max(0.05, min(current * factor, 16.0))
            if target <= self._fit_scale * 1.001:
                self.fit()
                return
            self.zoom_view.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse if at is not None
                                                   else QGraphicsView.ViewportAnchor.AnchorViewCenter)
            self.zoom_view.scale(target / current, target / current)
        self.zoom_changed.emit()

    def actual_size(self, at: QPoint | None = None) -> None:
        """100 %: one pixel of the video to one point."""
        if self.backend == "native":
            self.native.actual_size(at)
            return
        if self.backend != "qt":
            return
        if self._qt_fitted:
            self.zoom(max(1.01, 1.0 / max(self._fit_scale_for_size(), 1e-6)), at)
        if not self._qt_fitted:
            current = self.zoom_view.transform().m11()
            self.zoom_view.scale(1.0 / current, 1.0 / current)
            self.zoom_changed.emit()

    def _fit_scale_for_size(self) -> float:
        w, h = self.size_shown.width(), self.size_shown.height()
        if w <= 0 or h <= 0:
            return 1.0
        return min(self.width() / w, self.height() / h)

    def fit(self) -> None:
        if self.backend == "native":
            self.native.fit()
        else:
            self._qt_fit()

    def _qt_fit(self) -> None:
        if not self._qt_fitted and self.player is not None and self.video is not None:
            self.player.setVideoOutput(self.video)
            self.pages.setCurrentWidget(self.video)
        self._qt_fitted = True
        self._fit_scale = self._fit_scale_for_size()
        self.zoom_changed.emit()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._qt_fitted:
            self._fit_scale = self._fit_scale_for_size()

    def _status(self, status) -> None:
        if self.backend != "qt":
            return
        from PySide6.QtMultimedia import QMediaPlayer
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            if self.loop:
                self.player.setPosition(0)
                self.player.play()
            else:
                self.ended.emit()
        elif status == QMediaPlayer.MediaStatus.LoadedMedia:
            try:
                from PySide6.QtMultimedia import QMediaMetaData
                rate = self.player.metaData().value(QMediaMetaData.Key.VideoFrameRate)
                if rate:
                    self.fps = float(rate)
            except Exception:  # noqa: BLE001 — a frame rate is a nicety
                pass

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self.tapped.emit()                     # Qt's video, or the picture (the native stage takes its own)
        super().mouseReleaseEvent(event)

    def _wheel(self, event) -> bool:
        """The mouse wheel zooms Qt's video too (the native stage handles its own)."""
        if self.backend != "qt" or not wheel_zooms(event):
            return False
        self.zoom(wheel_factor(event), event.position().toPoint())
        event.accept()
        return True

    def wheelEvent(self, event) -> None:  # noqa: N802
        if not self._wheel(event):
            super().wheelEvent(event)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if self.zoom_view is not None and obj is self.zoom_view.viewport() and event.type() == QEvent.Type.Wheel:
            if self._wheel(event):
                return True
        return super().eventFilter(obj, event)


# ----------------------------------------------------------------------------- the window

def _bar_button(text: str, tip: str, slot, glyph: str = "") -> QToolButton:
    b = QToolButton()
    if glyph:
        b.setIcon(icon(glyph))
        b.setIconSize(QSize(18, 18))
    else:
        b.setText(text)
    b.setToolTip(tip)
    b.setObjectName("ViewerButton")
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setFocusPolicy(Qt.FocusPolicy.NoFocus)          # the keys belong to the viewer, not a button
    if slot is not None:
        b.clicked.connect(slot)
    return b


VIEWER_STYLE = f"""
#ViewerTop, #ViewerBottom {{ background: {CHROME_BG}; border: none; }}
#ViewerTop QLabel, #ViewerBottom QLabel {{ color: #F2F2F7; background: transparent; }}
#ViewerTitle {{ font-size: 13px; font-weight: 600; }}
#ViewerCount {{ color: #A1A1A6; font-size: 11px; }}
#ViewerBottom QLabel#ViewerTime {{ color: #C7C7CC; font-size: 11px; }}
QLabel#ViewerRes {{ color: #A1A1A6; font-size: 11px; font-weight: 600; padding: 1px 3px; }}
QLabel#ViewerAge {{ color: #A1A1A6; font-size: 11px; font-weight: 600; padding: 1px 3px; }}
QLabel#ViewerHDR {{ color: #E8C46A; font-size: 11px; font-weight: 700; padding: 1px 3px; }}
QToolButton#ViewerLive {{ color: #F2F2F7; background: rgba(255,255,255,0.10); border: 1px solid rgba(255,255,255,0.35);
                          border-radius: 9px; padding: 1px 8px; font-size: 11px; font-weight: 700; }}
QToolButton#ViewerLive:hover, QToolButton#ViewerLive:checked {{ background: rgba(255,214,10,0.30);
                                                                 border-color: #FFD60A; color: #FFD60A; }}
#TriageBar {{ background: #0B0B0C; border: none; border-top: 1px solid #1F1F22; }}
#TriageBar QLabel {{ color: #C7C7CC; background: transparent; font-size: 12px; }}
QProgressBar#TriProgress {{ background: #1C1C1E; border: none; max-height: 3px; min-height: 3px; }}
QProgressBar#TriProgress::chunk {{ background: #0A84FF; }}
QToolButton#TriAnswer {{ color: #F2F2F7; background: rgba(255,255,255,0.07); border: 1px solid rgba(255,255,255,0.16);
                         border-radius: 10px; padding: 8px 16px; font-size: 13px; font-weight: 600; min-width: 112px; }}
QToolButton#TriAnswer:hover {{ background: rgba(255,255,255,0.15); }}
QToolButton#TriAnswer[answer="delete"]:hover {{ border-color: #FF453A; }}
QToolButton#TriAnswer[answer="keep"]:hover {{ border-color: #30D158; }}
QToolButton#TriAnswer[answer="favorite"]:hover {{ border-color: #FF375F; }}
QToolButton#TriAnswer[answer="delete"]:checked {{ background: #FF453A; border-color: #FF453A; color: white; }}
QToolButton#TriAnswer[answer="keep"]:checked {{ background: #30D158; border-color: #30D158; color: white; }}
QToolButton#TriAnswer[answer="favorite"]:checked {{ background: #FF375F; border-color: #FF375F; color: white; }}
QToolButton#TriSmall {{ color: #E5E5EA; background: transparent; border: 1px solid rgba(255,255,255,0.16);
                        border-radius: 8px; padding: 5px 11px; font-size: 12px; }}
QToolButton#TriSmall:hover {{ background: rgba(255,255,255,0.13); }}
QToolButton#TriSmall:disabled {{ color: #5A5A5E; border-color: rgba(255,255,255,0.07); }}
QToolButton#TriSmall::menu-indicator {{ image: none; width: 0; }}
QToolButton#TriDone {{ color: white; background: #0A84FF; border: none; border-radius: 8px; padding: 6px 14px;
                       font-size: 12px; font-weight: 600; }}
QToolButton#TriDone:hover {{ background: #3D9BFF; }}
QToolButton#ViewerSave {{ color: white; background: #0A84FF; border: none; border-radius: 7px;
                          padding: 4px 12px; font-size: 12px; font-weight: 600; }}
QToolButton#ViewerSave:hover {{ background: #3D9BFF; }}
QToolButton#ViewerSave:disabled {{ color: #C7C7CC; background: rgba(255,255,255,0.12); }}
QToolButton#ViewerDiscard {{ color: #FF6961; background: transparent; border: 1px solid rgba(255,105,97,0.65);
                             border-radius: 7px; padding: 3px 11px; font-size: 12px; font-weight: 600; }}
QToolButton#ViewerDiscard:hover {{ background: rgba(255,69,58,0.22); }}
QToolButton#ViewerDiscard:checked {{ color: #F2F2F7; background: rgba(255,69,58,0.55); border-color: transparent; }}
QToolButton#ViewerButton {{ color: #F2F2F7; background: transparent; border: none; border-radius: 7px;
                            padding: 4px 7px; font-size: 13px; }}
QToolButton#ViewerButton:hover {{ background: rgba(255,255,255,0.14); }}
QToolButton#ViewerButton:checked {{ background: rgba(255,255,255,0.16); }}
QToolButton#ViewerButton:disabled {{ color: #636366; }}
QToolButton#ViewerButton::menu-indicator {{ image: none; width: 0; }}
QToolButton#ZoomLabel {{ color: #C7C7CC; background: transparent; border: none; border-radius: 6px;
                         padding: 3px 6px; font-size: 12px; min-width: 38px; }}
QToolButton#ZoomLabel:hover {{ background: rgba(255,255,255,0.14); }}
#ViewerInfo {{ background: #0C0C0D; border: none; border-left: 1px solid rgba(255,255,255,0.07); }}
#ViewerInfo QLabel {{ color: #EBEBF0; background: transparent; }}
#InfoHead {{ color: #8E8E93; font-size: 11px; font-weight: 600; letter-spacing: 0.5px; }}
#InfoValue {{ font-size: 13px; }}
#InfoTag {{ background: rgba(255,255,255,0.10); border-radius: 9px; padding: 2px 9px; font-size: 12px; }}
#ViewerInfo QPushButton {{ color: #F2F2F7; background: rgba(255,255,255,0.09); border: none; border-radius: 7px;
                          padding: 5px 12px; font-size: 13px; }}
#ViewerInfo QPushButton:hover {{ background: rgba(255,255,255,0.16); }}
QSlider#Scrubber {{ min-height: 16px; }}
QSlider#Scrubber::groove:horizontal {{ height: 3px; background: rgba(255,255,255,0.22); border-radius: 1px; }}
QSlider#Scrubber::sub-page:horizontal {{ background: rgba(255,255,255,0.92); border-radius: 1px; }}
QSlider#Scrubber::handle:horizontal {{ background: transparent; width: 11px; height: 11px; margin: -4px 0;
                                       border-radius: 5px; }}
QSlider#Scrubber::handle:horizontal:hover, QSlider#Scrubber::handle:horizontal:pressed {{ background: #FFFFFF; }}
QSlider#Volume {{ min-height: 20px; }}
QSlider#Volume::groove:horizontal {{ height: 3px; background: rgba(255,255,255,0.22); border-radius: 1px; }}
QSlider#Volume::sub-page:horizontal {{ background: rgba(255,255,255,0.85); border-radius: 1px; }}
QSlider#Volume::handle:horizontal {{ background: #FFFFFF; width: 9px; height: 9px; margin: -3px 0; border-radius: 4px; }}
#ViewerToast {{ background: rgba(30,30,32,0.72); color: #F2F2F7; border-radius: 10px; padding: 6px 14px; }}
QMenu {{ background: rgba(28,28,30,0.96); color: #F2F2F7; border: 1px solid rgba(255,255,255,0.10);
         border-radius: 8px; padding: 4px; }}
QMenu::item {{ padding: 4px 18px; border-radius: 4px; }}
QMenu::item:selected {{ background: rgba(255,255,255,0.16); }}
QMenu::item:disabled {{ color: #6C6C70; }}
QMenu::separator {{ height: 1px; background: rgba(255,255,255,0.10); margin: 4px 6px; }}
"""


class _Chrome(QObject):
    """The controls' strength (module notes): each bar wears an opacity that follows the mouse — full under it,
    dimmed while it's elsewhere on the window, gone once it has rested. The mouse is *asked* where it is a few
    times a second rather than listened for: on a Mac the picture is drawn in a view of macOS's own, which
    doesn't pass hovering on."""

    def __init__(self, viewer: "MediaViewer", bars: list[QWidget]) -> None:
        super().__init__(viewer)
        self.viewer = viewer
        self.bars = bars
        self.keep = str(app_identity.settings().value("viewer/keep_controls", "false")) == "true"
        self.effects: dict[QWidget, QGraphicsOpacityEffect] = {}
        self.anims: dict[QWidget, QPropertyAnimation] = {}
        self.targets: dict[QWidget, float] = {}
        for bar in bars:
            fx = QGraphicsOpacityEffect(bar)
            fx.setOpacity(FULL)
            bar.setGraphicsEffect(fx)
            anim = QPropertyAnimation(fx, b"opacity", self)
            self.effects[bar], self.anims[bar], self.targets[bar] = fx, anim, FULL
        self.last_pos: QPoint | None = None
        self.moved_at = time.monotonic()
        self.held_until = 0.0                          # a note is showing: the bars stay for it
        self.hidden = False
        self.timer = QTimer(self)
        self.timer.setInterval(200)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    def set_keep(self, on: bool) -> None:
        self.keep = bool(on)
        app_identity.settings().setValue("viewer/keep_controls", "true" if on else "false")
        self.wake()

    def wake(self, seconds: float = 0.0) -> None:
        """The controls come back now (and stay at least `seconds`)."""
        self.moved_at = time.monotonic()
        if seconds:
            self.held_until = max(self.held_until, self.moved_at + seconds)
        self.tick()

    def _busy(self) -> bool:
        """Something's being done with the controls: they don't fade from under it."""
        v = self.viewer
        return (QApplication.activePopupWidget() is not None or v.scrub.isSliderDown() or v.volume.isSliderDown()
                or bool(QApplication.mouseButtons() & Qt.MouseButton.LeftButton))

    def tick(self, pos: QPoint | None = None, now: float | None = None) -> None:
        v = self.viewer
        now = time.monotonic() if now is None else now
        pos = QCursor.pos() if pos is None else pos
        inside = v.isVisible() and v.frameGeometry().contains(pos)
        if pos != self.last_pos:
            if self.last_pos is not None and inside:
                self.moved_at = now
            self.last_pos = QPoint(pos)
        over = {bar: bar.isVisible() and QRect(bar.mapToGlobal(QPoint(0, 0)), bar.size()).contains(pos)
                for bar in self.bars}
        resting = now - self.moved_at > IDLE_SECONDS and now > self.held_until
        gone = (resting and not self.keep and not any(over.values()) and not self._busy()
                and v.isActiveWindow() and inside)
        for bar in self.bars:
            self._to(bar, 0.0 if gone else FULL if (over[bar] or now <= self.held_until) else REST)
        if gone != self.hidden:
            self.hidden = gone
            # the pointer goes with the controls while it's over the picture, and comes back with them
            if gone:
                v.stack.setCursor(Qt.CursorShape.BlankCursor)
            else:
                v.stack.unsetCursor()

    def _to(self, bar: QWidget, target: float) -> None:
        if self.targets[bar] == target:
            return
        self.targets[bar] = target
        fx, anim = self.effects[bar], self.anims[bar]
        anim.stop()
        anim.setStartValue(fx.opacity())
        anim.setEndValue(target)
        anim.setDuration(650 if target == 0.0 else 140)     # away slowly, back at once
        anim.start()

    def strength(self, bar: QWidget) -> float:
        return self.targets[bar]


FAVORITE_RED = "#FF375F"
TO_DELETE_TAG = "to-delete"           # "To Delete": a tag, so it reaches the iPhone app through the drive's shared tags
# One key, one tag: pressed on the photo or video on show, the tag goes on (pressed again, off). In Clean Up, H keeps
# its own meaning there (Favorite) — the others work in Clean Up too.
QUICK_TAGS = {"A": "andi", "B": "bergen", "H": "harper"}
TO_DELETE_RED = "#FF453A"


def available_geometry(widget: QWidget) -> QRect | None:
    """The usable part of the screen the window is on — below the menu bar, above the Dock (the bound it's
    fitted and kept within)."""
    screen = widget.screen() or QApplication.primaryScreen()
    return screen.availableGeometry() if screen is not None else None


AI_PURPLE = "#BF5AF2"
INFO_WIDTH = 300
TITLE_BAR = 28 if IS_MAC else 32          # the title bar's height until the window is up and can say


class MediaViewer(QWidget):
    """One window: the items of a listing, one at a time (module notes). `box`: Photo Browser for Mac's window — the
    viewer opens over it, on its display, as tall as that display."""
    closed = Signal()
    removed = Signal(list)                 # paths moved to the Trash from here
    _frame_saved = Signal(str, str)        # a saved frame's file ("" when it failed) and a note, from a worker thread
    _hdr_read = Signal(str, bool)          # a photo's HDR check, from a worker thread

    def __init__(self, paths: list[str], start: int = 0, hooks: Hooks | None = None, poster=None, parent=None,
                 box: QRect | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.paths = [p for p in paths if is_media(p)] or list(paths)
        first = paths[start] if 0 <= start < len(paths) else None
        self.index = self.paths.index(first) if first in self.paths else 0
        self.hooks = hooks or Hooks()
        self.poster = poster                       # path → QImage | None (the thumbnail), for a video's picture
        self.loader = _ImageLoader()
        self.loader.signals.done.connect(self._image_ready)
        self.chrome = True
        self.slideshow = False
        # The size each item is fitted within: None — the whole display (its full height) — until the window is
        # resized by hand (`resizeEvent`), then that size.
        self.box: QSize | None = None
        self.anchor = box.center() if box is not None and box.isValid() else None
        screen = QApplication.screenAt(self.anchor) if self.anchor is not None else None
        if screen is not None and hasattr(self, "setScreen"):
            self.setScreen(screen)                 # Photo Browser for Mac's display, not just the main one
        self._shown_once = False
        # Until then a resize is the system's (placing the window, leaving full screen), not a hand resize.
        self._settling = time.monotonic() + 1.5
        viewer_surface.prepare()
        self.fit_window = True
        self._fit_target: QSize | None = None
        self._hdr_cache: dict[str, bool] = {}
        self._hdr_asked: set[str] = set()                  # photos whose HDR check is under way
        self._hdr_failed: set[str] = set()                 # HDR photos macOS couldn't show: Qt's picture it is
        self._held = ""                                    # the photo on show that's waiting for its HDR picture
        self._hold = QTimer(self)                          # …for no longer than HDR_HOLD_MS
        self._hold.setSingleShot(True)
        self._hold.timeout.connect(self._hold_over)
        self._was_playing = False
        self.setWindowTitle("Viewer")
        self.setStyleSheet(VIEWER_STYLE)
        # The title bar without a background of its own: black with the rest of the window, as QuickTime's is.
        # (Qt 6.9+, a request the system may ignore; PHOTO_BROWSER_VIEWER_TITLEBAR=plain keeps the usual one.)
        hint = getattr(Qt.WindowType, "NoTitleBarBackgroundHint", None)
        if IS_MAC and hint is not None and app_identity.env("VIEWER_TITLEBAR") != "plain":
            self.setWindowFlag(hint, True)
        self.setMinimumSize(380, 260)
        pal = self.palette()
        pal.setColor(self.backgroundRole(), QColor("black"))
        self.setPalette(pal)
        self.setAutoFillBackground(True)

        self.stack = QStackedWidget(self)
        self.image = _ImageStage()
        self.video = _VideoStage()
        self.stack.addWidget(self.image)
        self.stack.addWidget(self.video)
        # An HDR photo is shown by macOS, in HDR (`_show_hdr`): Qt's picture stands in until it's read.
        self.hdr = _NativeStage() if viewer_surface.wanted() else None
        if self.hdr is not None:
            self.stack.addWidget(self.hdr)
            self.hdr.swiped.connect(self._nav)
            self.hdr.tapped.connect(self.toggle_chrome)
            self.hdr.zoom_changed.connect(self._zoom_label)
            self.hdr.picture_done.connect(self._hdr_shown)
        self.image.swiped.connect(self._nav)
        self.video.swiped.connect(self._nav)
        self.image.tapped.connect(self.toggle_chrome)
        self.video.tapped.connect(self.toggle_chrome)
        self.video.ended.connect(self._video_ended)
        # A Live Photo (live_photo.py): the photo on show has a movie. It plays while the photo is pressed and
        # held (as on the iPhone), while the pointer rests on LIVE (as in Photos on the Mac), or once through on
        # a click of LIVE / Space. The mouse is polled, not listened for — the stage changes under it (photo →
        # movie → photo), and macOS's own views take the events.
        self._live = ""                # the movie of the photo on show ("" — it isn't a Live Photo)
        self._live_on = ""             # playing it: "hold", "hover" or "once"
        self._live_back = None         # the stage to go back to
        self._live_down: tuple[float, QPoint] | None = None
        self._live_hover: float | None = None
        self._live_hovered = False     # played for this visit of the pointer: not again until it leaves
        self._no_tap_until = 0.0
        self._live_poll = QTimer(self)
        self._live_poll.setInterval(60)
        self._live_poll.timeout.connect(self._live_tick)
        self.video.position_changed.connect(self._position)
        self.video.playing_changed.connect(self._playing)
        self.image.zoom_changed.connect(self._zoom_label)
        self.video.zoom_changed.connect(self._zoom_label)

        self.info = self._info_panel()
        self.info.setVisible(False)
        self.top = self._top_bar()
        self.bottom = self._bottom_bar()
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.triage_bar = self._triage_bar() if self.hooks.triage is not None else None
        self._triage_closing = False
        column.addWidget(self.top)
        column.addWidget(self.stack, 1)
        if self.triage_bar is not None:
            column.addWidget(self.triage_bar)              # (never faded or hidden: it's what the window is for)
        column.addWidget(self.bottom)
        body = QHBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addLayout(column, 1)
        body.addWidget(self.info)

        self.toast = QLabel(self)
        self.toast.setObjectName("ViewerToast")
        self.toast.setVisible(False)
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._end_note)
        self._slide = QTimer(self)
        self._slide.setSingleShot(True)
        self._slide.timeout.connect(self._slide_next)
        self._frame_saved.connect(lambda out, note: self.say(
            (f"Saved “{os.path.basename(out)}” in “{os.path.basename(os.path.dirname(out))}”" +
             (f" — {note}." if note else ".")) if out else "Couldn't save the frame."))
        self._hdr_read.connect(self._hdr_ready)
        self.fade = _Chrome(self, [self.top, self.bottom])     # the controls dim, and fade when the mouse rests
        self.keep_act.setChecked(self.fade.keep)
        self._shortcuts()
        self.resize(self._room(available_geometry(self), TITLE_BAR))   # until the first item says its shape
        self.show_current()

    # ------------------------------------------------------------------ bars
    def _top_bar(self) -> QWidget:
        bar = QFrame(self)
        bar.setObjectName("ViewerTop")
        h = QHBoxLayout(bar)
        h.setContentsMargins(8, 3, 10, 2)
        h.setSpacing(2)
        h.addWidget(_bar_button("", "Close (Esc)", self.close, "close"))
        titles = QVBoxLayout()
        titles.setSpacing(0)
        self.title = QLabel()
        self.title.setObjectName("ViewerTitle")
        self.count = QLabel()
        self.count.setObjectName("ViewerCount")
        for lbl in (self.title, self.count):
            lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)   # long names give way
            lbl.setMinimumWidth(30)
        titles.addWidget(self.title)
        titles.addWidget(self.count)
        h.addSpacing(4)
        h.addLayout(titles, 1)
        # Results being looked through before they're kept (hooks.review): Save and Discard, in place of the labels
        self.save_btn = _bar_button("Save", "Save this one now (⌘S)", self.review_save)
        self.save_btn.setObjectName("ViewerSave")
        self.discard_btn = _bar_button("Discard", "Leave this one out — it won't be saved (⌘D)", self.review_discard)
        self.discard_btn.setObjectName("ViewerDiscard")
        self.discard_btn.setCheckable(True)
        for b in (self.discard_btn, self.save_btn):
            b.setVisible(False)
            h.addWidget(b)
            h.addSpacing(5)
        self.fav_btn = _bar_button("", "Favorite (⇧⌘F) — the iPhone app's Favorites", lambda: self.toggle_label("favorite"),
                                   "heart")
        self.del_btn = _bar_button("", "To Delete (D) — tags it “to-delete”, to go through later",
                                   self.toggle_to_delete, "bin")
        self.ai_btn = _bar_button("", "To AI (⇧⌘A) — the iPhone app's To AI", lambda: self.toggle_label("ai"), "sparkles")
        for b in (self.fav_btn, self.ai_btn):
            b.setCheckable(True)
            b.setVisible(self.hooks.labels_of is not None and self.hooks.set_label is not None)
        self.del_btn.setCheckable(True)
        self.del_btn.setVisible(self.hooks.tags_of is not None and self.hooks.set_to_delete is not None)
        self.frame_btn = _bar_button("", "Save Frame — into a “Screenshots” folder beside the video: an HDR video's "
                                     "frame as an HDR HEIC, any other as a PNG. ⌥-click for a standard-range PNG",
                                     lambda: self.save_frame(), "camera")       # (clicked's own argument isn't the choice)
        self.frames_btn = _bar_button("", "Export All Frames — every frame (or every other, every fourth) into a folder "
                                      "beside the video", self.export_frames, "frames")
        self.info_btn = _bar_button("", "Info (I)", self.toggle_info, "info")
        self.info_btn.setCheckable(True)
        self.more_btn = _bar_button("", "More", None, "more")
        self.more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more_btn.setMenu(self._more_menu())
        for b in (self.fav_btn, self.del_btn, self.ai_btn, self.frame_btn, self.info_btn, self.more_btn):
            h.addWidget(b)
        self.frames_btn.setVisible(False)              # Export All Frames is in ⋯ (the bar stays narrow)
        h.addSpacing(6)
        self.live_btn = QToolButton()
        self.live_btn.setObjectName("ViewerLive")
        self.live_btn.setText("◉ LIVE")
        self.live_btn.setCheckable(True)
        self.live_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.live_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.live_btn.setToolTip("A Live Photo — rest the pointer here, or press and hold the photo, to play it "
                                 "(Space plays it once)")
        self.live_btn.clicked.connect(self.play_live)
        self.live_btn.setVisible(False)
        h.addWidget(self.live_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        h.addSpacing(3)
        self.age_badge = QLabel()                              # "Age 27", just left of the resolution — only for a
        self.age_badge.setObjectName("ViewerAge")              # file under a folder that has a birthday
        self.age_badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.age_badge.setVisible(False)
        h.addWidget(self.age_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        h.addSpacing(3)
        self.res_badge = QLabel()
        self.res_badge.setObjectName("ViewerRes")
        self.hdr_badge = _HDRBadge("HDR", self._hdr_tip)
        self.hdr_badge.setObjectName("ViewerHDR")
        for b in (self.res_badge, self.hdr_badge):
            b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        h.addWidget(self.res_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        h.addSpacing(3)
        h.addWidget(self.hdr_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        return bar

    def _more_menu(self) -> QMenu:
        menu = QMenu(self)
        self.slide_act = menu.addAction("Slideshow", self.toggle_slideshow)
        self.slide_act.setCheckable(True)
        self.slide_act.setShortcutVisibleInContextMenu(True)
        menu.addAction("Full Screen", self.toggle_full)
        self.keep_act = menu.addAction("Keep Controls Visible", lambda: self.fade.set_keep(self.keep_act.isChecked()))
        self.keep_act.setCheckable(True)
        self.keep_act.setToolTip("Off: the controls fade away when the mouse rests, and come back when it moves")
        menu.setToolTipsVisible(True)
        menu.addSeparator()
        self.remove_act = menu.addAction("Remove Objects…", self.remove_objects)
        self.remove_act.setToolTip("Draw round anything in the photo and it's gone")
        self.remove_act.setVisible(self.hooks.remove_objects is not None)
        self.reframe_act = menu.addAction("Reframe…", self.reframe)
        self.reframe_act.setToolTip("Move the point of view a little, as if you'd stood to one side")
        self.reframe_act.setVisible(self.hooks.reframe is not None)
        self.frames_act = menu.addAction("Export All Frames…", self.export_frames)
        self.frames_act.setToolTip("Every frame (or every other, every fourth) into a folder beside the video")
        self.loop_act = menu.addAction("Loop", self._toggle_loop)
        self.loop_act.setCheckable(True)
        self.loop_act.setChecked(True)
        self.loop_act.setToolTip("Play it over and over (as the iPhone does)")
        self.cover_act = menu.addAction("Use as Album Cover", self.use_as_cover)
        self.cover_act.setToolTip("This photo — or the frame the video is on — as the cover of the folder it's in "
                                  "(on the iPhone too)")
        self.cover_act.setVisible(self.hooks.set_cover is not None)
        self.vcover_act = menu.addAction("Use as Video Cover", self.use_as_video_cover)
        self.vcover_act.setToolTip("The frame the video is on as the picture its tile shows — the video's own "
                                   "cover, not the folder's (on the iPhone too)")
        self.vcover_act.setVisible(False)
        self.vcover_off_act = menu.addAction("Remove Video Cover", lambda: self.use_as_video_cover(remove=True))
        self.vcover_off_act.setVisible(False)
        menu.aboutToShow.connect(self._video_cover_title)
        self.clip_act = menu.addAction("Clip Video…", self.clip_this_video)
        self.clip_act.setToolTip("A stretch of this video as a new one beside it — cropped, sized, with stickers")
        self.clip_act.setVisible(False)
        self.gif_act = menu.addAction("Create GIF Cover…", self.create_gif_cover)
        self.gif_act.setToolTip("A few seconds from here as the moving cover of the folder the video is in")
        self.gif_act.setVisible(False)
        self.edit_act = menu.addAction("Edit Photo…", lambda: self.hooks.edit_photo(self.current))
        self.edit_act.setVisible(self.hooks.edit_photo is not None)
        self.ai_act = menu.addAction("Edit with AI…", self.edit_with_ai)
        self.ai_act.setVisible(self.hooks.edit_with_ai is not None)
        self.tags_act = menu.addAction("Tags…", self.edit_tags)
        self.reveal_act = menu.addAction("Show in Folder", self.reveal)
        menu.addAction("Open With Default App", self.open_external)
        menu.addSeparator()
        self.trash_act = menu.addAction("Move to Trash", self.trash)
        self.tags_act.setVisible(self.hooks.edit_tags is not None)
        self.reveal_act.setVisible(self.hooks.reveal is not None)
        self.trash_act.setVisible(self.hooks.trash is not None)
        return menu

    def _bottom_bar(self) -> QWidget:
        """Two rows for a video — the scrubber across the whole width (easy to hit with the mouse, and the bar
        stays narrow enough for a portrait video), then the buttons — and just the buttons for a photo."""
        bar = QFrame(self)
        bar.setObjectName("ViewerBottom")
        col = QVBoxLayout(bar)
        col.setContentsMargins(10, 2, 10, 4)
        col.setSpacing(0)
        # the timeline: the time, the scrubber, the length
        self.video_row = QWidget()
        vr = QHBoxLayout(self.video_row)
        vr.setContentsMargins(0, 0, 0, 0)
        vr.setSpacing(8)
        self.time_now = QLabel("0:00")
        self.time_now.setObjectName("ViewerTime")
        self.scrub = _Scrubber()
        self.scrub.sliderMoved.connect(lambda ms: self.video.seek(ms))
        self.scrub.sliderPressed.connect(self._scrub_start)
        self.scrub.sliderReleased.connect(self._scrub_end)
        self.time_all = QLabel("0:00")
        self.time_all.setObjectName("ViewerTime")
        vr.addWidget(self.time_now)
        vr.addWidget(self.scrub, 1)
        vr.addWidget(self.time_all)
        col.addWidget(self.video_row)
        # the buttons: previous / next, play-pause, mute, speed, and zoom (photos and videos alike)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        self.prev_btn = _bar_button("", "Previous (←)", lambda: self._nav(-1), "prev")
        self.next_btn = _bar_button("", "Next (→)", lambda: self._nav(1), "next")
        row.addWidget(self.prev_btn)
        row.addWidget(self.next_btn)
        row.addStretch(1)
        # One frame back / on, as the iPhone's corner double-taps: the video pauses, and holding a button keeps
        # stepping. The time then reads to the millisecond, with the frame's number.
        self.frame_back_btn = _bar_button("", "Back One Frame (,  or ⇧←) — hold to keep going", lambda: self.step_frame(-1),
                                          "frame.back")
        self.frame_fwd_btn = _bar_button("", "Forward One Frame (.  or ⇧→) — hold to keep going", lambda: self.step_frame(1),
                                         "frame.fwd")
        for b in (self.frame_back_btn, self.frame_fwd_btn):
            b.setAutoRepeat(True)
            b.setAutoRepeatDelay(350)
            b.setAutoRepeatInterval(90)
        self.play_btn = _bar_button("", "Play (Space)", lambda: self.video.toggle(), "play")
        self.mute_btn = _bar_button("", "Mute (M)", self._toggle_mute, "speaker")
        self.mute_btn.setCheckable(True)
        self.volume = _JumpSlider(Qt.Orientation.Horizontal)      # a click anywhere along it sets that volume
        self.volume.setObjectName("Volume")
        self.volume.setCursor(Qt.CursorShape.PointingHandCursor)
        self.volume.setRange(0, 100)
        self.volume.setValue(round(self.video._volume * 100))
        self.volume.setFixedWidth(96)
        self.volume.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.volume.setToolTip("Volume")
        self.volume.valueChanged.connect(self._volume_moved)
        if self.volume.value() == 0:
            self.mute_btn.setIcon(icon("speaker.off"))
        # Rewind / Fast Forward (Dec 14): a click jumps 15 s, as the iPhone's double-taps; held, they scan — forward
        # by playing at `SCAN_RATE`, back by stepping `SCAN_BACK` s every `SCAN_TICK` ms (both players can do that;
        # not every video plays backwards). Let go and it carries on as it was.
        self.rewind_btn = _bar_button("", "Back 15 Seconds (J) — hold to rewind", None, "rewind")
        self.ffwd_btn = _bar_button("", "Forward 15 Seconds (L) — hold to fast-forward", None, "ffwd")
        self.rewind_btn.pressed.connect(lambda: self._scan_pressed(-1))
        self.rewind_btn.released.connect(lambda: self._scan_released(-1))
        self.ffwd_btn.pressed.connect(lambda: self._scan_pressed(1))
        self.ffwd_btn.released.connect(lambda: self._scan_released(1))
        self._rate = 1.0
        self._scanning = False
        self._scan_dir = 0
        self._scan_was_playing = False
        self._scan_hold = QTimer(self)
        self._scan_hold.setSingleShot(True)
        self._scan_hold.setInterval(SCAN_HOLD_MS)
        self._scan_hold.timeout.connect(self._scan_begin)
        self._scan_tick = QTimer(self)
        self._scan_tick.setInterval(SCAN_TICK)
        self._scan_tick.timeout.connect(lambda: self.video.skip(-SCAN_BACK))
        # Slo-Mo, as the iPhone's: one press for ¼×, again for normal speed (\\); the speed menu has the rest.
        self.slomo_btn = _bar_button("", "Slo-Mo — ¼ speed (\\)", self.toggle_slomo, "slomo")
        self.slomo_btn.setCheckable(True)
        self.speed_btn = _bar_button("1×", "Speed ([ slower, ] faster)", None)
        menu = QMenu(self.speed_btn)
        for label, rate in SPEEDS:
            menu.addAction(label, lambda r=rate: self.set_speed(r))
        self.speed_btn.setMenu(menu)
        self.speed_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.play_controls = [self.frame_back_btn, self.rewind_btn, self.play_btn, self.ffwd_btn, self.frame_fwd_btn,
                              self.slomo_btn, self.mute_btn, self.volume, self.speed_btn]
        for b in self.play_controls:
            row.addWidget(b)
        row.addStretch(1)
        self.zoom_out_btn = _bar_button("", "Zoom Out (−)", lambda: self.zoom(0.8), "minus")
        self.zoom_label = QToolButton()
        self.zoom_label.setObjectName("ZoomLabel")
        self.zoom_label.setText("Fit")
        self.zoom_label.setToolTip("Fit / Actual Size (0)")
        self.zoom_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.zoom_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.zoom_label.clicked.connect(self.toggle_actual)
        self.zoom_in_btn = _bar_button("", "Zoom In (+)", lambda: self.zoom(1.25), "plus")
        row.addWidget(self.zoom_out_btn)
        row.addWidget(self.zoom_label)
        row.addWidget(self.zoom_in_btn)
        col.addLayout(row)
        return bar

    def _info_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("ViewerInfo")
        panel.setFixedWidth(INFO_WIDTH)
        outer = QVBoxLayout(panel)
        outer.setContentsMargins(0, 10, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("background: transparent;")
        self.info_body = QWidget()
        self.info_lay = QVBoxLayout(self.info_body)
        self.info_lay.setContentsMargins(18, 8, 18, 18)
        self.info_lay.setSpacing(4)
        scroll.setWidget(self.info_body)
        outer.addWidget(scroll)
        return panel

    def _shortcuts(self) -> None:
        self._cmd_keys: dict[str, Callable] = {}
        self._cmd_last: tuple = ("", 0.0)
        for keys, slot in (("Left", lambda: self._nav(-1)), ("Right", lambda: self._nav(1)), ("Escape", self._escape),
                           ("Down", self.close), ("Up", self.toggle_info), ("I", self.toggle_info),
                           ("F", self._key_f), ("S", self.toggle_slideshow), ("Space", self._space),
                           ("J", lambda: self.video.skip(-15)), ("L", lambda: self.video.skip(15)),
                           ("[", lambda: self.step_speed(-1)), ("]", lambda: self.step_speed(1)),
                           ("\\", self.toggle_slomo),
                           (",", lambda: self.step_frame(-1)), (".", lambda: self.step_frame(1)),
                           ("Shift+Left", lambda: self.step_frame(-1)), ("Shift+Right", lambda: self.step_frame(1)),
                           ("M", lambda: self.mute_btn.click()), ("Ctrl+Backspace", self.trash),
                           ("Ctrl+T", self.edit_tags), ("+", lambda: self.zoom(1.25)),
                           ("=", lambda: self.zoom(1.25)), ("-", lambda: self.zoom(0.8)),
                           ("0", self.fit_current), ("Ctrl+Shift+F", lambda: self.toggle_label("favorite")),
                           ("Ctrl+Shift+A", lambda: self.toggle_label("ai")), ("Ctrl+Shift+X", self.toggle_to_delete),
                           ("Ctrl+S", self.review_save), ("Ctrl+D", self._cmd_d),
                           # Clean Up (hooks.triage) — nothing happens on these in an ordinary viewer
                           ("Backspace", lambda: self.triage_answer("delete")), ("Delete", lambda: self.triage_answer("delete")),
                           ("X", lambda: self.triage_answer("delete")), ("1", lambda: self.triage_answer("delete")),
                           ("K", lambda: self.triage_answer("keep")), ("2", lambda: self.triage_answer("keep")),
                           ("H", self._key_h), ("3", lambda: self.triage_answer("favorite")),
                           ("A", lambda: self.toggle_tag(QUICK_TAGS["A"])),
                           ("B", lambda: self.toggle_tag(QUICK_TAGS["B"])),
                           ("Ctrl+Z", self.triage_undo), ("N", self._key_n),
                           ("D", self._cmd_d)):                  # To Delete (the bin beside ♡) — a key of its own
            sc = QShortcut(QKeySequence(keys), self)
            sc.activated.connect(slot)
            if "Ctrl+" in keys:
                self._cmd_keys[QKeySequence(keys).toString()] = slot
        # The ⌘ keys above are also the main window's menu commands (⌘D Duplicate, ⌘Z Undo, ⌘⌫ Move to Trash,
        # ⌘T Tags…) — and on a Mac the menu bar is asked first: with the viewer in front, ⌘D *duplicated the file*
        # in the window behind and never reached the viewer. Qt only keeps a key from the menu when the window in
        # front claims it (a ShortcutOverride accepted — it reaches the window from whatever has the keyboard in
        # it), so the viewer claims its own and acts on them itself (`event`).

    def event(self, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.ShortcutOverride and self._cmd_keys:
            try:
                seq = QKeySequence(event.keyCombination()).toString()
            except (AttributeError, TypeError):
                seq = ""
            slot = self._cmd_keys.get(seq)
            if slot is not None:
                event.accept()                                # ours: not the menu bar's, not another shortcut's
                now = time.monotonic()
                # One press can ask twice (the menu bar, then the key itself), and a held key repeats: once each.
                again = self._cmd_last[0] == seq and now - self._cmd_last[1] < 0.1
                if not event.isAutoRepeat() and not again:
                    self._cmd_last = (seq, now)
                    QTimer.singleShot(0, slot)
                return True
        return super().event(event)

    # ------------------------------------------------------------------ showing an item
    @property
    def current(self) -> str:
        return self.paths[self.index] if self.paths else ""

    @property
    def stage(self):
        if is_video(self.current):
            return self.video
        if self.hdr is not None and self.stack.currentWidget() is self.hdr:
            return self.hdr
        return self.image

    def show_current(self) -> None:
        self._slide.stop()
        self._live_stop()
        if not self.paths:
            self.close()
            return
        path = self.current
        self.title.setText(os.path.basename(path))
        self.title.setToolTip(path)
        if not self._toast_timer.isActive():
            self.count.setText(f"{self.index + 1:,} of {len(self.paths):,}")
        self.setWindowTitle(os.path.basename(path))
        self.prev_btn.setEnabled(self.index > 0)
        self.next_btn.setEnabled(self.index < len(self.paths) - 1)
        video = is_video(path)
        self.video_row.setVisible(video)
        for b in self.play_controls:
            b.setVisible(video)
        self.frame_btn.setVisible(video and self.hooks.save_frame is not None)
        self.frames_act.setVisible(video and self.hooks.export_frames is not None)
        self.frame_btn.setEnabled(video)
        self.loop_act.setVisible(video)
        self.gif_act.setVisible(video and self.hooks.gif_cover is not None)
        self.clip_act.setVisible(video and self.hooks.clip_video is not None)
        self.vcover_act.setVisible(video and self.hooks.video_cover is not None)
        self.vcover_off_act.setVisible(False)              # (looked up when the menu opens: `_video_cover_title`)
        self.edit_act.setVisible(not video and self.hooks.edit_photo is not None)
        self.ai_act.setVisible(not video and self.hooks.edit_with_ai is not None)
        if self.hooks.shown is not None:                    # the pane's highlight follows the file on show
            try:
                self.hooks.shown(path)
            except Exception:  # noqa: BLE001 — a pane that has moved on is no reason to stop showing
                pass
        self._exact_time = False
        self._live = "" if video else self._motion_of(path)
        self._live_down, self._live_hover, self._live_hovered = None, None, False
        self.live_btn.setVisible(bool(self._live))
        self.live_btn.setChecked(False)
        if self._live:
            self._live_poll.start()
        else:
            self._live_poll.stop()
        self.remove_act.setVisible(not video and self.hooks.remove_objects is not None)
        self.reframe_act.setVisible(not video and self.hooks.reframe is not None)
        self._show_labels()
        self._show_badges(path)
        self._fit_to(path)
        if self.hdr is not None:
            self.hdr.clear()
        if video:
            self.stack.setCurrentWidget(self.video)
            poster = self.poster(path) if self.poster else None
            self._scan_hold.stop()
            self._scan_tick.stop()
            self._scanning, self._rate = False, 1.0
            self._speed_shown(1.0)                       # (the players start each video at 1×)
            self.video.show_video(path, poster)
            self.video.loop = self.loop_act.isChecked() and not self.slideshow
            self.speed_btn.setText("1×")                        # each video starts at normal speed
        else:
            self.video.stop()
            self.stack.setCurrentWidget(self.image)
            img = self.loader.get(path)
            hdr = self._hdr_cache.get(path) if self.hdr is not None else False
            self._hold.stop()
            self._held = ""
            if hdr is None or (hdr and path not in self._hdr_failed):
                # An HDR photo is shown once, in HDR. Qt's standard-range picture used to stand in until macOS
                # had read the HDR one — a dimmer, differently coloured version flashing up first, which read
                # as the wrong picture (Nov 20). Now nothing stands in: the photo appears when it's ready
                # (typically a fraction of a second), and only a slow read falls back to the stand-in.
                # (Not known yet whether it's HDR: the answer is a millisecond's read away — `_hdr_ready`.)
                self._held = path
                self.image.show_image(None, "")
                self._hold.start(HDR_HOLD_MS)
                if hdr:
                    self._show_hdr(path)
            elif img is None:
                self.image.show_image(None, "")
            else:
                self.image.show_image(img, "" if not img.isNull() else "This photo can't be shown.")
                if self.slideshow:
                    self._slide.start(int(SLIDE_SECONDS * 1000))
        for d in (1, -1, 2):                                    # read ahead
            j = self.index + d
            if 0 <= j < len(self.paths) and not is_video(self.paths[j]):
                self.loader.request(self.paths[j])
                self._check_hdr(self.paths[j])                  # …and whether it's HDR, so stepping never waits
        if self.info.isVisible():
            self.fill_info()
        self._zoom_label()
        self._place_toast()

    def _image_ready(self, path: str, img: QImage) -> None:
        if path == self.current and not is_video(path):
            if self._held == path:                             # an HDR photo (or maybe one): not the stand-in
                return
            if self.hdr is not None and self.stack.currentWidget() is self.hdr:
                return                                          # the HDR picture is already on show
            self.image.show_image(img, "" if not img.isNull() else "This photo can't be shown.")
            if self.slideshow:
                self._slide.start(int(SLIDE_SECONDS * 1000))

    def go(self, step: int) -> None:
        j = self.index + step
        if 0 <= j < len(self.paths):
            self.index = j
            self.show_current()
        elif self.slideshow:
            self.toggle_slideshow()

    def _space(self) -> None:
        if is_video(self.current):
            self.video.toggle()
        elif self._live:
            self.play_live()
        else:
            self._nav(1)

    def _nav(self, step: int) -> None:
        """← / → (keys, swipes, the bar's arrows). In Clean Up, → is "keep this and go on" for an item with no
        answer yet, and ← goes back to the one before, to look again or change its answer."""
        if self.hooks.triage is None:
            self.go(step)
        elif step > 0:
            self.triage_forward()
        else:
            self.triage_back()

    def _key_n(self) -> None:
        """N in Clean Up of a person's folder: "not her" (the bar's fourth answer). Nothing anywhere else."""
        t = self.hooks.triage
        if t is not None and t.extra is not None:
            self.triage_answer(t.extra[0])

    def _key_f(self) -> None:
        if self.hooks.triage is not None:
            self.triage_answer("favorite")                # (Full Screen is in ⋯ and the window's green button)
        else:
            self.toggle_full()

    # ------------------------------------------------------------------ Live Photos
    def _motion_of(self, path: str) -> str:
        if self.hooks.live_motion is None:
            return ""
        try:
            movie = self.hooks.live_motion(path) or ""
        except Exception:  # noqa: BLE001 — a pair that can't be read is just a photo
            return ""
        return movie if movie and os.path.isfile(movie) else ""

    def play_live(self) -> None:
        """LIVE clicked (or Space): the Live Photo's movie once through — or, while it's playing, back to the photo."""
        if self._live_on:
            self._live_stop()
        elif self._live:
            self._live_start("once")

    def _live_start(self, how: str) -> None:
        if self._live_on or not self._live or is_video(self.current):
            return
        self._live_on = how
        self._live_back = self.stack.currentWidget()
        self.live_btn.setChecked(True)
        if self.slideshow:
            self._slide.stop()
        self.stack.setCurrentWidget(self.video)
        self.video.show_video(self._live, None)
        self.video.loop = how == "hold"                    # held: over and over, as on the iPhone

    def _live_stop(self) -> None:
        if not self._live_on:
            return
        held, self._live_on = self._live_on == "hold", ""
        self.live_btn.setChecked(False)
        self.video.stop()
        self.video.loop = self.loop_act.isChecked() and not self.slideshow
        back = self._live_back if self._live_back is not None else self.image
        self._live_back = None
        if self.paths and not is_video(self.current):
            self.stack.setCurrentWidget(back)
            if self.slideshow:
                self._slide.start(int(SLIDE_SECONDS * 1000))
        if held:
            self._no_tap_until = time.monotonic() + 0.45   # the release that ends a hold isn't a click on the photo

    def _video_ended(self) -> None:
        if self._live_on:
            self._live_stop()
        elif self.slideshow:
            self.go(1)

    def _live_tick(self) -> None:
        """Watches the pointer while a Live Photo is on show: held on the photo → plays (until let go); resting on
        LIVE → plays once (again when it has left and come back)."""
        if not self._live or not self.isVisible():
            return
        now, pos = time.monotonic(), QCursor.pos()
        down = bool(QApplication.mouseButtons() & Qt.MouseButton.LeftButton)
        mine = QApplication.activeWindow() is self and QApplication.activePopupWidget() is None
        on_badge = mine and self.live_btn.isVisible() and self.live_btn.rect().contains(self.live_btn.mapFromGlobal(pos))
        on_photo = mine and self.stack.rect().contains(self.stack.mapFromGlobal(pos))
        if self._live_on == "hold":
            if not down:
                self._live_stop()
            return
        if self._live_on == "hover":
            if not on_badge:
                self._live_stop()
            return
        if not on_badge:
            self._live_hover, self._live_hovered = None, False
        elif not down and not self._live_on and not self._live_hovered:
            if self._live_hover is None:
                self._live_hover = now
            elif now - self._live_hover >= 0.3:
                self._live_hovered = True
                self._live_start("hover")
        if self._live_on:
            return
        if not down:
            self._live_down = None
        elif self._live_down is None:
            # (only a press that began on the photo, at its fitted size — a zoomed photo is being dragged about)
            self._live_down = (now, pos) if on_photo and getattr(self.stage, "fitted", True) else (float("inf"), pos)
        elif (pos - self._live_down[1]).manhattanLength() > 6:
            self._live_down = (float("inf"), pos)             # it moved: a swipe or a drag, not a hold
        elif now - self._live_down[0] >= 0.32:
            self._live_start("hold")

    def _escape(self) -> None:
        if self.isFullScreen():
            self.toggle_full()
        else:
            self.close()

    # ------------------------------------------------------------------ the window's shape
    def media_size(self, path: str) -> QSize:
        """The item's size as it's shown (turned upright) — read from its header, cheaply."""
        if is_video(path):
            info = media_info.video_info(path)
            return QSize(int(info.get("width") or 0), int(info.get("height") or 0))
        reader = QImageReader(path)
        size = reader.size()
        if size.isValid() and not size.isEmpty():
            try:
                from PySide6.QtGui import QImageIOHandler
                if reader.transformation() & QImageIOHandler.Transformation.TransformationRotate90:
                    size = size.transposed()
            except Exception:  # noqa: BLE001 — an orientation we can't read: as stored
                pass
            return size
        info = media_info.image_info(path)
        return QSize(int(info.get("width") or 0), int(info.get("height") or 0))

    def _chrome_height(self) -> int:
        bars = (self.top.sizeHint().height() + self.bottom.sizeHint().height()) if self.chrome else 0
        return bars + (self.triage_bar.sizeHint().height() if self.triage_bar is not None else 0)

    def _title_height(self) -> int:
        """The title bar's height: the window's own once it's up, else the usual one."""
        extra = self.frameGeometry().height() - self.geometry().height()
        return extra if self.isVisible() and extra > 0 else TITLE_BAR

    def _room(self, avail: QRect | None, title: int) -> QSize:
        """The most the window's inside may take: the whole display it's on — its full height, below the menu bar
        and above the Dock, less the title bar — or, once resized by hand, that size (kept on the display)."""
        if avail is None:
            return QSize(self.box) if self.box is not None else QSize(1180, 820)
        whole = QSize(avail.width(), max(200, avail.height() - title))
        return whole if self.box is None else QSize(self.box).boundedTo(whole)

    def _fit_to(self, path: str, first: bool = False) -> None:
        """The window takes the item's shape within `_room` — as tall as the display, unless the item is too
        wide for that (the picture fills it: no bars beside it) — keeping its centre, or, the first time, opening
        over Photo Browser for Mac's window."""
        if not self.fit_window or self.isFullScreen() or self.isMaximized():
            return
        ms = self.media_size(path)
        if ms.isEmpty():
            return
        info_w = INFO_WIDTH if self.info.isVisible() else 0
        chrome_h = self._chrome_height()
        avail = available_geometry(self)
        title = self._title_height()
        room = self._room(avail, title)
        room_w, room_h = max(room.width() - info_w, 200), max(room.height() - chrome_h, 150)
        scale = min(room_w / ms.width(), room_h / ms.height())
        w, h = max(1, round(ms.width() * scale)), max(1, round(ms.height() * scale))
        min_w = max(self.minimumWidth(), self.bottom.minimumSizeHint().width() if self.chrome else 0,
                    self.top.minimumSizeHint().width() if self.chrome else 0,
                    self.triage_bar.minimumSizeHint().width() if self.triage_bar is not None else 0)
        target = QSize(max(w + info_w, min_w), max(h + chrome_h, self.minimumHeight()))
        if target == self.size() and self.isVisible() and not first:
            return
        center = self.anchor if (first or not self.isVisible()) and self.anchor is not None else \
            self.frameGeometry().center()
        self._fit_target = QSize(target)
        self.resize(target)
        if center is not None:
            # Placed by its outside (title bar and all), which isn't known until the window is up: worked out.
            side = max(0, self.frameGeometry().width() - self.geometry().width()) if self.isVisible() else 0
            geo = QRect(QPoint(0, 0), QSize(target.width() + side, target.height() + title))
            geo.moveCenter(center)
            if avail is not None:
                geo.moveLeft(max(avail.left(), min(geo.left(), avail.right() - geo.width() + 1)))
                geo.moveTop(max(avail.top(), min(geo.top(), avail.bottom() - geo.height() + 1)))
            self.move(geo.topLeft())

    def refit(self) -> None:
        if self.paths:
            self._fit_to(self.current)

    # ------------------------------------------------------------------ zoom
    def zoom(self, factor: float) -> None:
        self.stage.zoom(factor)

    def fit_current(self) -> None:
        self.stage.fit()

    def toggle_actual(self) -> None:
        """Fit ⇄ actual size (one pixel to one point)."""
        stage = self.stage
        if stage.fitted:
            if stage is self.image:
                stage.actual_size(stage.viewport().rect().center())
            else:
                stage.actual_size()
        else:
            stage.fit()

    def _zoom_label(self) -> None:
        if not hasattr(self, "zoom_label"):
            return
        stage = self.stage
        if stage.fitted:
            self.zoom_label.setText("Fit")
        else:
            self.zoom_label.setText(f"{round(stage.scale_now() * 100)}%")
        available = stage is not self.video or self.video.available
        for b in (self.zoom_out_btn, self.zoom_label, self.zoom_in_btn):
            b.setEnabled(available)

    # ------------------------------------------------------------------ video controls
    # -- speed, Slo-Mo, rewind / fast forward
    def set_speed(self, rate: float) -> None:
        """The playing speed (a video's own; a new video starts at 1×): the menu, [ ], Slo-Mo."""
        if not (self.paths and is_video(self.current)):
            return
        self._rate = rate
        self.video.set_rate(rate)
        self._speed_shown(rate)

    def _speed_shown(self, rate: float) -> None:
        label = next((t.split()[0] for t, r in SPEEDS if abs(r - rate) < 1e-6), f"{rate:g}×")
        self.speed_btn.setText(label)
        self.slomo_btn.setChecked(rate < 1.0)

    def step_speed(self, direction: int) -> None:
        """One speed slower ([) or faster (]) along `SPEEDS`."""
        rates = sorted(r for _t, r in SPEEDS)
        here = min(range(len(rates)), key=lambda i: abs(rates[i] - self._rate))
        self.set_speed(rates[max(0, min(len(rates) - 1, here + direction))])

    def toggle_slomo(self) -> None:
        self.set_speed(1.0 if self._rate < 1.0 else SLOMO_RATE)
        if self._rate < 1.0 and not self.video.is_playing():
            self.video.play()

    def _scan_pressed(self, direction: int) -> None:
        if not (self.paths and is_video(self.current)):
            return
        self._scan_dir, self._scanning = direction, False
        self._scan_hold.start()

    def _scan_released(self, direction: int) -> None:
        self._scan_hold.stop()
        if self._scanning:
            self._scan_end()
        elif self.paths and is_video(self.current):
            self.video.skip(15 * direction)              # a click: the iPhone's 15 s

    def _scan_begin(self) -> None:
        self._scanning = True
        self._scan_was_playing = self.video.is_playing()
        if self._scan_dir > 0:
            self.video.set_rate(SCAN_RATE)
            self.video.play()
            self.speed_btn.setText(f"{SCAN_RATE:g}×")
        else:
            self.video.pause()
            self._scan_tick.start()
            self.speed_btn.setText("◀◀")

    def _scan_end(self) -> None:
        self._scanning = False
        self._scan_tick.stop()
        self.video.set_rate(self._rate)
        if self._scan_was_playing:
            self.video.play()
        else:
            self.video.pause()
        self._speed_shown(self._rate)

    def step_frame(self, frames: int) -> None:
        """One frame back or on (the video pauses). From then until it plays again the time is exact."""
        if not is_video(self.current):
            return
        self._exact_time = True
        self.fade.wake(2.5)                             # the time is what's being read: the controls stay a moment
        self.video.step(frames)
        QTimer.singleShot(60, self._show_exact)

    def _show_exact(self) -> None:
        if getattr(self, "_exact_time", False) and self.paths and is_video(self.current):
            s = max(0.0, self.video.position_s())
            fps = max(self.video.fps, 1.0)
            ms = int(s * 1000 + 1e-6)                       # (the clock rounds to the nearest second: 1.6 s isn't "0:02.600")
            self.time_now.setText(f"{media_info.clock(ms // 1000)}.{ms % 1000:03d}")
            self.time_now.setToolTip(f"Frame {int(round(s * fps)) + 1:,} at {fps:g} frames a second")

    def _position(self, ms: int, duration: int) -> None:
        if not self.scrub.isSliderDown():
            self.scrub.setRange(0, max(0, duration))
            self.scrub.setValue(ms)
        if getattr(self, "_exact_time", False) and not self.video.is_playing():
            self._show_exact()
            self.time_all.setText(media_info.clock(duration / 1000) if duration else "")
            return
        self._exact_time = False
        self.time_now.setToolTip("")
        self.time_now.setText(media_info.clock(ms / 1000))
        self.time_all.setText(media_info.clock(duration / 1000) if duration else "")

    def _playing(self, on: bool) -> None:
        self.play_btn.setIcon(icon("pause" if on else "play"))
        self.play_btn.setToolTip("Pause (Space)" if on else "Play (Space)")

    def _scrub_start(self) -> None:
        self._was_playing = self.video.is_playing()
        self.video.pause()                                   # still while dragging, as the iPhone's
        self.video.seek(self.scrub.value())

    def _scrub_end(self) -> None:
        self.video.seek(self.scrub.value())
        if self._was_playing:
            self.video.play()

    def _toggle_loop(self) -> None:
        self.video.loop = self.loop_act.isChecked()

    def _toggle_mute(self) -> None:
        on = self.mute_btn.isChecked()
        self.video.set_muted(on)
        self.mute_btn.setIcon(icon("speaker.off" if on or self.volume.value() == 0 else "speaker"))

    def _volume_moved(self, value: int) -> None:
        """The volume slider: the player follows, it's remembered for the next video and the next launch, and
        turning it up takes the mute off (as the Mac's own volume does)."""
        self.video.set_volume(value / 100)
        remember_volume(value / 100)
        if value > 0 and self.mute_btn.isChecked():
            self.mute_btn.setChecked(False)
            self.video.set_muted(False)
        self.mute_btn.setIcon(icon("speaker.off" if self.mute_btn.isChecked() or value == 0 else "speaker"))
        self.volume.setToolTip(f"Volume {value}%")

    # ------------------------------------------------------------------ resolution, HDR, labels
    def _show_badges(self, path: str) -> None:
        size = self.media_size(path)
        if is_video(path):
            info = media_info.video_info(path)
            res = media_info.res_label(size.width(), size.height())
            self.res_badge.setToolTip(f"{size.width():,} × {size.height():,}" if not size.isEmpty() else "")
            hdr = bool(info.get("hdr"))
        else:
            mp = size.width() * size.height() / 1e6
            res = (f"{mp:.0f} MP" if mp >= 9.5 else f"{mp:.1f} MP") if mp >= 0.95 else \
                (f"{size.width()}×{size.height()}" if not size.isEmpty() else "")
            self.res_badge.setToolTip(f"{size.width():,} × {size.height():,}" if not size.isEmpty() else "")
            hdr = self._hdr_cache.get(path)
            if hdr is None:
                hdr = False
                self._check_hdr(path)
        self.res_badge.setText(res)
        self.res_badge.setVisible(bool(res))
        self.hdr_badge.setVisible(hdr)
        age = None
        if self.hooks.age is not None:
            try:
                age = self.hooks.age(path)
            except Exception:  # noqa: BLE001 — an Age is a nicety
                age = None
        self.age_badge.setText(f"Age {age}" if age is not None else "")
        self.age_badge.setToolTip(f"{age} when this was taken — from the birthday set on its folder"
                                  if age is not None else "")
        self.age_badge.setVisible(age is not None)

    def _hdr_tip(self) -> str:
        """How the HDR item in front is actually being drawn — the badge's tooltip, worked out when it's asked for
        (Dec 12: "HDR videos appear a tad dark" — so the person can see which player draws it, and whether the
        screen is giving HDR headroom right now)."""
        path = self.current if self.paths else ""
        if not path:
            return "High dynamic range"
        if is_video(path):
            backend = getattr(self.video, "backend", "")
            surface = self.video.native.surface if backend == "native" and self.video.native is not None else None
            if backend == "qt":
                return ("High dynamic range — shown by Qt's player in standard range, so it looks flatter than in "
                        "QuickTime Player. macOS's own player draws it once Xcode's command-line tools are installed "
                        "(xcode-select --install); the viewer builds it by itself.")
        else:
            surface = self.hdr.surface if self.hdr is not None and self.stack.currentWidget() is self.hdr else None
            if surface is None:
                return "High dynamic range — shown in standard range here."
        room = surface.headroom() if surface is not None else None
        if room is None:
            return "High dynamic range — shown by macOS."
        mode = viewer_surface.hdr_mode()
        if mode == 0:
            return ("High dynamic range — shown in standard range, as chosen in Settings ▸ HDR.")
        if room > 1.05:
            how = "toned down (Settings ▸ HDR)" if mode == 1 else "in full HDR, as QuickTime Player and Preview show it"
            return (f"High dynamic range — shown by macOS {how}. This screen is giving up to {room:.1f}× headroom right "
                    f"now (highlights up to {room:.1f}× brighter than white).")
        return ("High dynamic range — shown by macOS, but this screen has no HDR headroom right now, so it's "
                "tone-mapped to standard range and looks flatter. (A display without HDR, Low Power Mode, or — on "
                "some Macs — brightness turned all the way up leaves none.)")

    def _check_hdr(self, path: str) -> None:
        """Whether the photo is HDR, read on a worker thread (the file's first megabyte) → `_hdr_ready`."""
        if path in self._hdr_cache or path in self._hdr_asked or is_video(path):
            return
        self._hdr_asked.add(path)
        sig = self._hdr_read

        def check() -> None:
            found = media_info.image_hdr(path)
            try:
                sig.emit(path, found)
            except RuntimeError:                         # the viewer was closed meanwhile
                pass
        threading.Thread(target=check, daemon=True).start()

    def _hdr_ready(self, path: str, hdr: bool) -> None:
        self._hdr_cache[path] = hdr
        self._hdr_asked.discard(path)
        if len(self._hdr_cache) > 4000:                    # a long session through a big folder
            for old in list(self._hdr_cache)[:2000]:
                self._hdr_cache.pop(old, None)
        if self.paths and path == self.current:
            self.hdr_badge.setVisible(hdr)
            if is_video(path):
                return
            if hdr and self.hdr is not None and path not in self._hdr_failed:
                self._show_hdr(path)
            elif self._held == path:                       # an ordinary photo after all: shown at once
                self._release_hold()

    def _release_hold(self) -> None:
        """The photo on show isn't waiting for an HDR picture (any more): Qt's picture is shown — now if it's
        read, else the moment it is (`_image_ready`)."""
        path, self._held = self._held, ""
        self._hold.stop()
        if not path or not self.paths or path != self.current or is_video(path):
            return
        if self.hdr is not None and self.stack.currentWidget() is self.hdr:
            return
        img = self.loader.get(path)
        if img is not None:
            self.image.show_image(img, "" if not img.isNull() else "This photo can't be shown.")
            if self.slideshow:
                self._slide.start(int(SLIDE_SECONDS * 1000))

    def _hold_over(self) -> None:
        """The HDR picture is taking long (a slow drive, a huge photo): the standard one stands in after all —
        the HDR one still takes its place when it's there."""
        self._release_hold()

    def _show_hdr(self, path: str) -> None:
        """An HDR photo, in HDR: macOS reads it (its gain map, or its HLG / PQ curve) while Qt's standard-range
        picture stands in; `_hdr_shown` swaps it in when it's ready."""
        if self.hdr is not None and self.hdr.path != path:
            if not self.hdr.show_picture(path, self.media_size(path)) and self._held == path:
                self._release_hold()                       # macOS's surface isn't there (yet): Qt's picture, now

    def _hdr_shown(self, ok: bool) -> None:
        if self.hdr is None or not self.paths or self.hdr.path != self.current:
            return
        path = self.current
        if not ok:                                         # macOS couldn't read it in HDR: Qt's picture it is
            self._hdr_failed.add(path)
            if self._held == path:
                self._release_hold()
            return
        waiting = self._held == path
        self._held = ""
        self._hold.stop()
        if self.stack.currentWidget() is self.image and self.image.fitted:   # not if it's been zoomed meanwhile
            self.stack.setCurrentWidget(self.hdr)
            self._zoom_label()
            if waiting and self.slideshow:                 # (its time on screen starts now)
                self._slide.start(int(SLIDE_SECONDS * 1000))

    # -- results not saved yet (hooks.review): Save / Discard
    def _review_state(self, path: str | None = None) -> str:
        r = self.hooks.review
        if r is None or not self.paths:
            return ""
        try:
            return r.state(self.current if path is None else path) or ""
        except Exception:  # noqa: BLE001 — the window the results belong to has closed
            return ""

    def _show_review(self) -> None:
        state = self._review_state()
        on = bool(state)
        self.save_btn.setVisible(on)
        self.discard_btn.setVisible(on and state != "saved")
        if not on:
            return
        self.save_btn.setEnabled(state != "saved")
        self.save_btn.setText("Saved ✓" if state == "saved" else "Save")
        self.save_btn.setToolTip("Saved" if state == "saved" else "Save this one now (⌘S)")
        self.discard_btn.setChecked(state == "discard")
        self.discard_btn.setText("Discarded" if state == "discard" else "Discard")
        self.discard_btn.setToolTip("It won't be saved — click to keep it after all (⌘D)" if state == "discard" else
                                    "Leave this one out — it won't be saved (⌘D)")
        for b in (self.fav_btn, self.del_btn, self.ai_btn):       # labels are for files that are kept
            b.setVisible(False)
        name = os.path.basename(self.current)
        self.title.setText(name + {"discard": "  —  won't be saved", "saved": "  —  saved"}.get(state, ""))

    def _review_next(self) -> None:
        """On to the next result nobody has decided about (after this one, then from the start)."""
        n = len(self.paths)
        for step in range(1, n):
            j = (self.index + step) % n
            if self._review_state(self.paths[j]) == "keep":
                self.index = j
                self.show_current()
                return
        self._show_review()

    def review_save(self) -> None:
        """⌘S / Save: this result saved now, by the window it came from."""
        state = self._review_state()
        if state in ("", "saved"):
            return
        try:
            said = self.hooks.review.save(self.current)
        except Exception as e:  # noqa: BLE001 — said, never a crash
            said = ""
            self.say(f"Couldn't save it: {e}")
        if said:
            self._review_next()
            self.say(said)
        else:
            self._show_review()

    def review_discard(self) -> None:
        """⌘D / Discard: this result left out (again: kept after all). Nothing is deleted — it just isn't saved."""
        state = self._review_state()
        if state in ("", "saved"):
            self._show_review()
            return
        leave = state != "discard"
        try:
            self.hooks.review.discard(self.current, leave)
        except Exception:  # noqa: BLE001
            self._show_review()
            return
        if leave:
            self._review_next()
            self.say("Discarded — it won't be saved.")
        else:
            self._show_review()
            self.say("Kept — it will be saved.")

    def _show_labels(self) -> None:
        self._show_review()
        if self._review_state():
            return
        self._show_to_delete()
        self._show_triage()
        if self.hooks.labels_of is None:
            return
        have = self.hooks.labels_of(self.current) if self.paths else []
        fav, ai = "favorite" in have, "ai" in have
        self.fav_btn.setChecked(fav)
        self.fav_btn.setIcon(icon("heart.fill" if fav else "heart", FAVORITE_RED if fav else "#F2F2F7"))
        self.fav_btn.setToolTip("Unfavorite (⇧⌘F)" if fav else "Favorite (⇧⌘F) — the iPhone app's Favorites")
        self.ai_btn.setChecked(ai)
        self.ai_btn.setIcon(icon("sparkles", AI_PURPLE if ai else "#F2F2F7"))
        self.ai_btn.setToolTip("Remove To AI (⇧⌘A)" if ai else "To AI (⇧⌘A) — the iPhone app's To AI")

    def _marked_to_delete(self) -> bool:
        if self.hooks.tags_of is None or not self.paths:
            return False
        return any(t.casefold() == TO_DELETE_TAG for t in self.hooks.tags_of(self.current))

    def _show_to_delete(self) -> None:
        on = self._marked_to_delete()
        self.del_btn.setChecked(on)
        self.del_btn.setIcon(icon("bin.fill" if on else "bin", TO_DELETE_RED if on else "#F2F2F7"))
        self.del_btn.setToolTip("Not To Delete (D) — takes the “to-delete” tag off" if on else
                                "To Delete (D) — tags it “to-delete”, to go through later")

    def _cmd_d(self) -> None:
        """D (and ⌘D): the "to-delete" tag on the photo or video on show (again: off) — the bin beside ♡. On results that
        aren't files yet (Edit / Create with AI's, with Save and Discard in the bar) it's Discard instead: there is
        nothing to tag. In Clean Up it's that screen's Delete."""
        if self.hooks.triage is not None:
            self.triage_answer("delete")
        elif self._review_state():
            self.review_discard()
        else:
            self.toggle_to_delete()

    # -- Clean Up (hooks.triage): an answer for every item
    def _triage_bar(self) -> QWidget:
        """Under the picture: how far along, then Back and Undo, the three answers with their keys, the count,
        options and Done. It's the one bar that never fades — the window is about these buttons."""
        bar = QFrame(self)
        bar.setObjectName("TriageBar")
        col = QVBoxLayout(bar)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self.tri_progress = QProgressBar()
        self.tri_progress.setObjectName("TriProgress")
        self.tri_progress.setTextVisible(False)
        col.addWidget(self.tri_progress)
        row = QHBoxLayout()
        row.setContentsMargins(12, 9, 12, 9)
        row.setSpacing(8)

        def small(text: str, tip: str, slot, glyph: str = "") -> QToolButton:
            b = QToolButton()
            b.setObjectName("TriSmall")
            b.setText(text)
            if glyph:
                b.setIcon(icon(glyph, "#E5E5EA", 14))
                b.setIconSize(QSize(14, 14))
                b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            if slot is not None:
                b.clicked.connect(slot)
            return b

        self.tri_back = small("Back", "The one before — to look again, or change its answer (←)", self.triage_back, "prev")
        self.tri_undo = small("Undo", "Take back the last answer (⌘Z)", self.triage_undo, "undo")
        row.addWidget(self.tri_back)
        row.addWidget(self.tri_undo)
        row.addStretch(1)
        self.tri_btns: dict[str, QToolButton] = {}
        answers = [("delete", "Delete", "⌫", "bin", TO_DELETE_RED,
                    "Mark it for the Trash — nothing is deleted until you finish and say so (⌫, X or 1)"),
                   ("keep", "Keep", "→", "check", "#30D158", "Keep it, and on to the next (→, K or 2)"),
                   ("favorite", "Favorite", "F", "heart.fill", FAVORITE_RED,
                    "Keep it and make it a Favorite — on the iPhone too (F, H or 3)")]
        extra = self.hooks.triage.extra
        if extra is not None:                                  # a person's folder: "this isn't her"
            answers.insert(1, (extra[0], extra[1], "N", "bin", "#FF9F0A", extra[2]))
        for what, text, key, glyph, color, tip in answers:
            b = QToolButton()
            b.setObjectName("TriAnswer")
            b.setProperty("answer", what)
            b.setText(f"{text}   {key}")
            b.setIcon(icon(glyph, color, 16))
            b.setIconSize(QSize(16, 16))
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, w=what: self.triage_answer(w))
            self.tri_btns[what] = b
            row.addWidget(b)
        row.addStretch(1)
        self.tri_count = QLabel()
        self.tri_count.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        row.addWidget(self.tri_count)
        self.tri_more = small("", "Options", None, "more")
        self.tri_more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.tri_more)
        menu.setToolTipsVisible(True)
        menu.aboutToShow.connect(lambda m=menu: (m.clear(), self.hooks.triage.menu(m)) if self.hooks.triage.menu else None)
        self.tri_more.setMenu(menu)
        self.tri_more.setVisible(self.hooks.triage.menu is not None)
        row.addWidget(self.tri_more)
        self.tri_done = small("Done", "Finish: see what's marked, and move it to the Trash — or carry on later", self.triage_done)
        self.tri_done.setObjectName("TriDone")
        row.addWidget(self.tri_done)
        col.addLayout(row)
        return bar

    def _triage_state(self, path: str | None = None) -> str:
        t = self.hooks.triage
        if t is None or not self.paths:
            return ""
        try:
            return t.state(self.current if path is None else path) or ""
        except Exception:  # noqa: BLE001 — whoever kept the answers has gone
            return ""

    def _show_triage(self) -> None:
        if self.triage_bar is None:
            return
        state = self._triage_state()
        for what, b in self.tri_btns.items():
            b.setChecked(what == state)
        try:
            n = self.hooks.triage.counts()
            can_undo = bool(n.get("can_undo", True))
        except Exception:  # noqa: BLE001
            n, can_undo = {}, False
        total, decided = int(n.get("total", len(self.paths)) or 0), int(n.get("decided", 0) or 0)
        self.tri_progress.setRange(0, max(1, total))
        self.tri_progress.setValue(decided)
        marked = int(n.get("delete", 0) or 0)
        extra = self.hooks.triage.extra
        refused = int(n.get(extra[0], 0) or 0) if extra is not None else 0
        self.tri_count.setText(f"{decided:,} of {total:,}" + (f"  ·  {marked:,} to delete" if marked else "")
                               + (f"  ·  {refused:,} {extra[1][:1].lower() + extra[1][1:]}" if refused else ""))
        self.tri_count.setToolTip(f"{int(n.get('keep', 0) or 0):,} kept · {int(n.get('favorite', 0) or 0):,} favorites · "
                                  f"{marked:,} marked for the Trash · {int(n.get('left', 0) or 0):,} still to look at")
        self.tri_back.setEnabled(self.index > 0)
        self.tri_undo.setEnabled(can_undo)
        for b in (self.fav_btn, self.del_btn):                    # the bar's Favorite and Delete are the ones here
            b.setVisible(False)
        said = {"delete": "marked for the Trash", "keep": "kept", "favorite": "kept as a Favorite",
                **({extra[0]: extra[3]} if extra is not None else {})}.get(state)
        self.title.setText(os.path.basename(self.current) + (f"  —  {said}" if said else ""))

    def triage_answer(self, what: str) -> None:
        """Delete / Keep / Favorite for the item on show (the same again leaves it as it is), then on to the next
        one without an answer — or, when that was the last, the finish."""
        t = self.hooks.triage
        if t is None or not self.paths:
            return
        path = self.current
        try:
            t.decide(path, what)
        except Exception as e:  # noqa: BLE001 — said, never a crash
            self.say(f"Couldn't do that: {e}")
            return
        said = {"delete": "Marked for the Trash — nothing is deleted until you finish.", "keep": "Kept.",
                "favorite": "Kept as a Favorite.",
                **({t.extra[0]: t.extra[3][:1].upper() + t.extra[3][1:] + " — nothing happens until you finish."}
                   if t.extra is not None else {})}[what]
        self._triage_advance(said)

    def _triage_advance(self, said: str = "") -> None:
        n = len(self.paths)
        for step in range(1, n + 1):
            j = (self.index + step) % n
            if not self._triage_state(self.paths[j]):
                self.index = j
                self.show_current()
                if said:
                    self.say(said)
                return
        self._show_triage()                                   # every one has an answer: the finish
        if said:
            self.say(said)
        QTimer.singleShot(0, self.triage_done)

    def triage_forward(self) -> None:
        """→: an item with no answer is kept; one that has an answer (after going back) is just passed."""
        if not self._triage_state():
            self.triage_answer("keep")
        elif self.index < len(self.paths) - 1:
            self.index += 1
            self.show_current()
        else:
            self._triage_advance()

    def triage_back(self) -> None:
        if self.hooks.triage is not None and self.index > 0:
            self.index -= 1
            self.show_current()

    def triage_undo(self) -> None:
        """⌘Z: the last answer taken back, and that item on show again."""
        t = self.hooks.triage
        if t is None:
            return
        try:
            path = t.undo()
        except Exception:  # noqa: BLE001
            path = ""
        if path and path in self.paths:
            self.index = self.paths.index(path)
            self.show_current()
            self.say("Taken back — choose again.")
        else:
            self._show_triage()

    def triage_done(self) -> None:
        t = self.hooks.triage
        if t is not None:
            if is_video(self.current):
                self.video.pause()
            t.done()

    def end_triage(self) -> None:
        """Whoever runs the Clean Up is finished with this window: it closes without asking them again."""
        self._triage_closing = True
        self.close()

    def toggle_to_delete(self) -> None:
        """⌘D (⇧⌘X too) / the bin beside ♡: the "to-delete" tag on (or off) — nothing is deleted."""
        if self.hooks.set_to_delete is None or self.hooks.tags_of is None or not self.paths:
            return
        on = not self._marked_to_delete()
        self.hooks.set_to_delete(self.current, on)
        self._show_to_delete()
        self.say("Marked To Delete — tagged “to-delete”." if on else "No longer To Delete.")

    def _key_h(self) -> None:
        """H: Clean Up's Favorite there; anywhere else the "harper" tag (QUICK_TAGS)."""
        if self.hooks.triage is not None:
            self.triage_answer("favorite")
        else:
            self.toggle_tag(QUICK_TAGS["H"])

    def toggle_tag(self, tag: str) -> None:
        """A / B / H (QUICK_TAGS): `tag` on the photo or video on show — pressed again, off. Shared with the iPhone
        through the drive's tags; ⌘Z in the main window takes it back."""
        if self.hooks.set_tag is None or self.hooks.tags_of is None or not self.paths:
            return
        on = not any(t.casefold() == tag.casefold() for t in self.hooks.tags_of(self.current))
        self.hooks.set_tag(self.current, tag, on)
        self.say(f"Tagged “{tag}”." if on else f"“{tag}” taken off.")
        if self.info.isVisible():
            self.fill_info()                                   # its Tags line

    def toggle_label(self, label: str) -> None:
        if self.hooks.labels_of is None or self.hooks.set_label is None or not self.paths:
            return
        on = label not in self.hooks.labels_of(self.current)
        self.hooks.set_label(self.current, label, on)
        self._show_labels()
        self.say(("Favorited." if on else "Unfavorited.") if label == "favorite" else
                 ("Added to To AI." if on else "Removed from To AI."))

    # ------------------------------------------------------------------ chrome, info, slideshow
    def clip_this_video(self) -> None:
        """⋯ ▸ Clip Video…: the editor opens on the moment the video is at (and the video rests)."""
        if self.hooks.clip_video is None or not self.paths or not is_video(self.current):
            return
        at = self.video.position_s()
        self.video.pause()
        self.hooks.clip_video(self.current, at)

    def create_gif_cover(self) -> None:
        """⋯ ▸ Create GIF Cover…: the window opens on the moment the video is at (and the video rests)."""
        if self.hooks.gif_cover is None or not self.paths or not is_video(self.current):
            return
        at = self.video.position_s()
        self.video.pause()
        self.hooks.gif_cover(self.current, at)

    def _video_cover_title(self) -> None:
        on = False
        if self.paths and is_video(self.current) and self.hooks.video_cover and self.hooks.has_video_cover:
            try:
                on = bool(self.hooks.has_video_cover(self.current))
            except Exception:  # noqa: BLE001 — the entry is a nicety
                on = False
        self.vcover_off_act.setVisible(on)

    def use_as_video_cover(self, remove: bool = False) -> None:
        """⋯ ▸ Use as Video Cover: the frame on screen becomes what this video's tile shows (item_covers.py)."""
        if self.hooks.video_cover is None or not self.paths or not is_video(self.current):
            return
        self.say(self.hooks.video_cover(self.current, None if remove else self.video.position_s()))

    def use_as_cover(self) -> None:
        if self.hooks.set_cover is None or not self.paths:
            return
        path = self.current
        seconds = self.video.position_s() if is_video(path) else None
        self.say(self.hooks.set_cover(path, seconds))

    def toggle_chrome(self) -> None:
        if time.monotonic() < self._no_tap_until:          # (letting go of a held Live Photo)
            return
        self.chrome = not self.chrome
        self.top.setVisible(self.chrome)
        self.bottom.setVisible(self.chrome)
        if self.chrome:
            self.fade.wake()
        QTimer.singleShot(0, self.refit)

    def toggle_info(self) -> None:
        on = not self.info.isVisible()
        self.info.setVisible(on)
        self.info_btn.setChecked(on)
        if on:
            self.fill_info()
        QTimer.singleShot(0, self.refit)

    def toggle_full(self) -> None:
        if self.isFullScreen():
            self._settling = time.monotonic() + 1.0   # coming back from full screen isn't a resize by hand
            self.showNormal()
            QTimer.singleShot(150, self.refit)
        else:
            self.showFullScreen()

    def toggle_slideshow(self) -> None:
        self.slideshow = not self.slideshow
        self.slide_act.setChecked(self.slideshow)
        self.video.loop = self.loop_act.isChecked() and not self.slideshow
        if self.slideshow:
            if self.chrome:
                self.toggle_chrome()
            if not is_video(self.current):
                self._slide.start(int(SLIDE_SECONDS * 1000))
        else:
            self._slide.stop()
            if not self.chrome:
                self.toggle_chrome()

    def _slide_next(self) -> None:
        if self.slideshow:
            if self.index >= len(self.paths) - 1:
                self.toggle_slideshow()
            else:
                self.go(1)

    def say(self, text: str) -> None:
        """A passing note, in the line under the name (in place of "3 of 12") for a few seconds — never over the
        picture (where the Mac would hide it under a video) or the buttons."""
        self.toast.setText(text)
        self.count.setText(text)
        self.count.setStyleSheet("color: #F2F2F7; font-weight: 600;")
        self.count.setToolTip(text)
        self._toast_timer.start(3500)
        self.fade.wake(3.5)                         # the line it's written on is there to be read

    def _end_note(self) -> None:
        self.count.setStyleSheet("")
        self.count.setToolTip("")
        if self.paths:
            self.count.setText(f"{self.index + 1:,} of {len(self.paths):,}")

    def _place_toast(self) -> None:
        pass

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._fit_target is not None and event.size() == self._fit_target:
            self._fit_target = None                 # our own fit
        elif self.isVisible() and not self.isFullScreen() and not self.isMaximized() \
                and time.monotonic() > self._settling:
            self.box = QSize(event.size())          # resized by hand: fit within this from now on
        self._place_toast()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._place_toast()
        if not self._shown_once:                    # now the title bar's real height is known: fit again
            self._shown_once = True
            self._settling = time.monotonic() + 0.5
            QTimer.singleShot(80, self.refit)

    def fill_info(self) -> None:
        lay = self.info_lay
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget()
            if w is not None:                        # off the panel now, not when the event loop gets to it
                w.hide()
                w.setParent(None)
                w.deleteLater()
        path = self.current
        try:
            st = os.stat(path)
        except OSError:
            st = None
        video = is_video(path)
        meta = media_info.video_info(path) if video else media_info.image_info(path)

        def row(head: str, value: str, link: str = "") -> None:
            if not value:
                return
            h = QLabel(head.upper())
            h.setObjectName("InfoHead")
            v = QLabel(f'<a href="{link}" style="color:#0A84FF;text-decoration:none">{value}</a>' if link else value)
            v.setObjectName("InfoValue")
            v.setWordWrap(True)
            v.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
            if link:
                v.linkActivated.connect(lambda url: QDesktopServices.openUrl(QUrl(url)))
            lay.addWidget(h)
            lay.addWidget(v)
            lay.addSpacing(8)

        row("Name", os.path.basename(path))
        when = meta.get("taken") or meta.get("created")
        if when:
            row("Recorded" if video else "Taken", time.strftime("%A, %B %d, %Y at %H:%M", time.localtime(when)))
        if self.hooks.age_of is not None:
            row("Age", self.hooks.age_of(path, meta.get("taken") or (st.st_mtime if st else None)))
        elif st:
            row("Modified", time.strftime("%B %d, %Y at %H:%M", time.localtime(st.st_mtime)))
        dims = f"{meta['width']:,} × {meta['height']:,}" if meta.get("width") else ""
        mp = f" · {meta['width'] * meta['height'] / 1e6:.1f} MP" if meta.get("width") and not video else ""
        row("Size", " · ".join(x for x in (dims + mp, human(st.st_size) if st else "") if x))
        if video and meta.get("duration"):
            row("Length", media_info.clock(meta["duration"]))
        row("Camera", meta.get("camera", ""))
        if meta.get("place"):
            lat, lng = meta["place"]
            row("Place", f"{lat:.5f}, {lng:.5f}", f"https://maps.apple.com/?ll={lat},{lng}&q=Photo")
            try:                                   # its street, neighbourhood, landmark — when they were read
                import streets                     # (streets.py: Tools ▸ Read Locations and Street Names…)
                spot = streets.shared().at(float(lat), float(lng)) if streets.in_use() else None
            except Exception:  # noqa: BLE001 — a nicety
                spot = None
            if spot is not None and not spot.empty():
                row("Street", spot.line())
        if meta.get("caption", "") != meta.get("ai_prompt", ""):
            row("Caption", meta.get("caption", ""))
        if video and meta.get("title") and meta.get("title") != meta.get("caption"):
            row("Title", meta["title"])
        # What Edit / Create with AI wrote into the file (either app): the model and the prompt it was made from
        row("AI Model", meta.get("ai_model", "") or ("AI-generated" if meta.get("ai") and not meta.get("ai_prompt") else ""))
        row("AI Prompt", meta.get("ai_prompt", ""))
        try:                                         # a TikTok download's like count (the iPhone's Info shows it too)
            import tiktok
            likes = tiktok.likes_of(path)
        except Exception:  # noqa: BLE001
            likes = None
        if likes is not None:
            row("Likes", f"{likes:,}")
        row("Folder", os.path.dirname(path))
        if self.hooks.labels_of is not None:
            have = self.hooks.labels_of(path)
            row("Labels", ", ".join(n for k, n in (("favorite", "Favorite"), ("ai", "To AI")) if k in have))
        tags = self.hooks.tags_of(path) if self.hooks.tags_of else []
        if self.hooks.tags_of is not None:
            h = QLabel("TAGS")
            h.setObjectName("InfoHead")
            lay.addWidget(h)
            box = QWidget()
            flow = QHBoxLayout(box)
            flow.setContentsMargins(0, 2, 0, 2)
            flow.setSpacing(5)
            for t in tags[:12]:
                chip = QLabel(t)
                chip.setObjectName("InfoTag")
                flow.addWidget(chip)
            if not tags:
                none = QLabel("None")
                none.setObjectName("InfoValue")
                flow.addWidget(none)
            flow.addStretch(1)
            lay.addWidget(box)
            if self.hooks.edit_tags is not None:
                b = QPushButton("Edit Tags…")
                b.clicked.connect(self.edit_tags)
                lay.addWidget(b, 0, Qt.AlignmentFlag.AlignLeft)
        lay.addStretch(1)

    # ------------------------------------------------------------------ actions
    def trash(self) -> None:
        if self.hooks.trash is None or not self.paths:
            return
        path = self.current
        if is_video(path):
            self.video.stop()
        if self.hooks.trash([path]):
            self.removed.emit([path])
            del self.paths[self.index]
            if not self.paths:
                self.close()
                return
            self.index = min(self.index, len(self.paths) - 1)
            self.show_current()
            self.say("Moved to the Trash.")

    def edit_tags(self) -> None:
        if self.hooks.edit_tags is not None and self.paths:
            self.hooks.edit_tags(self.current)
            if self.info.isVisible():
                self.fill_info()

    def reveal(self) -> None:
        if self.hooks.reveal is not None and self.paths:
            path = self.current
            self.close()
            self.hooks.reveal(path)

    def open_external(self) -> None:
        if self.paths:
            if is_video(self.current):
                self.video.stop()
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.current))

    def save_frame(self, standard_range: bool | None = None) -> None:
        """Save Frame: an HDR video's frame as an HDR HEIC; ⌥-click (or `standard_range`) for a standard-range PNG —
        the iPhone's tap and press-and-hold screenshots."""
        if self.hooks.save_frame is None or not is_video(self.current):
            return
        if standard_range is None:
            standard_range = bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.AltModifier)
        path, at = self.current, self.video.position_s()
        self.say("Saving the frame…")

        sig = self._frame_saved
        noted = self.hooks.extra.get("frame_note")         # e.g. "made with ffmpeg …" (frame_export.engine_note)

        def work() -> None:
            try:
                out = self.hooks.save_frame(path, at, standard_range)
            except TypeError:                            # a hook that takes no choice (an older caller)
                out = self.hooks.save_frame(path, at)
            note = ""
            if out and noted is not None:
                try:
                    note = noted() or ""
                except Exception:  # noqa: BLE001 — a note is a nicety
                    note = ""
            try:
                sig.emit(out or "", note)
            except RuntimeError:                         # the viewer was closed meanwhile
                pass
        threading.Thread(target=work, daemon=True).start()

    def reload(self, path: str) -> None:
        """The file was rewritten (Remove Objects, Replace Original): read it afresh."""
        self.loader.cache.pop(path, None)
        self._hdr_cache.pop(path, None)
        if self.paths and path == self.current:
            self.show_current()

    def edit_with_ai(self) -> None:
        """⋯ ▸ Edit with AI…: the photo on show, in the Edit with AI form (the slideshow stops for it)."""
        if self.hooks.edit_with_ai is None or not self.paths or is_video(self.current):
            return
        if self.slideshow:
            self.toggle_slideshow()
        self.hooks.edit_with_ai(self.current)

    def remove_objects(self) -> None:
        if self.hooks.remove_objects is not None and self.paths and not is_video(self.current):
            self.hooks.remove_objects(self.current)

    def reframe(self) -> None:
        if self.hooks.reframe is not None and self.paths and not is_video(self.current):
            self.hooks.reframe(self.current)

    def export_frames(self) -> None:
        if self.hooks.export_frames is not None and is_video(self.current):
            if self.video.is_playing():
                self.video.toggle()
            self.hooks.export_frames(self.current)

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.hooks.triage is not None and not self._triage_closing:
            # Closing a Clean Up is its Done: what's marked is shown (and can go to the Trash) before the window
            # does — `end_triage` is how whoever runs it lets the window go.
            event.ignore()
            QTimer.singleShot(0, self.triage_done)
            return
        self._slide.stop()
        self.fade.timer.stop()
        self.video.release()
        if self.hdr is not None:
            self.hdr.release()
        self.closed.emit()
        super().closeEvent(event)
