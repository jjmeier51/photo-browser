"""The folder header — a band across the top of a folder in the theme's own colours, the folder's cover on it (the
idea Spotify's album pages use; docs/mac-ui-ideas-spotify-wallet.md, idea A).

Compact on purpose: the cover small on the left, the folder's name, a line of counts, and **Play** (a slideshow
of the folder's photos and videos in order), **Shuffle** (the same, shuffled), Favorite and ⋯ (the folder's own
menu). The band is the chosen theme's accent laid lightly over its background (`band_colours` — as much accent
as still leaves the theme's text at 7:1), fading into the listing below, and Play is the theme's accent button.
(It first took its colour from the cover picture; that clashed with the themes — Dec 8.) The highlight bubbles stay where they are, right under it.

Off with **View ▸ Folder Header** (`ENABLED_KEY`), which hides it and nothing else: the app is as it was without
it. The header reads nothing from the drive on the window's thread — the counts come from a short scan of the
folder's own entries on a worker thread, the picture from the thumbnail cache (`Hooks.picture`).
"""
from __future__ import annotations

import colorsys
import os
import threading
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import (QEasingCurve, QObject, QPointF, QPropertyAnimation, QRectF, QSize, Qt, QTimer,
                            Signal)
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                               QVBoxLayout, QWidget)

ENABLED_KEY = "view/folder_header"          # View ▸ Folder Header — on unless turned off
COVER = 92                                  # the cover's side, in points
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".gif", ".tif", ".tiff", ".bmp", ".webp", ".avif",
             ".dng", ".cr2", ".cr3", ".nef", ".arw", ".raf", ".orf", ".rw2"}
VIDEO_EXT = {".mov", ".mp4", ".m4v", ".avi", ".mkv", ".webm", ".3gp", ".mts", ".m2ts", ".wmv"}


def enabled(settings) -> bool:
    return str(settings.value(ENABLED_KEY, "true")) != "false"


@dataclass
class Hooks:
    picture: Callable[[str], QPixmap | None]        # the folder's cover, or None while it's being made
    play: Callable[[str, bool], bool]                # (folder, shuffled) → whether there was anything to play
    favorite: Callable[[str], bool]                  # is it a Favorite
    set_favorite: Callable[[str, bool], None]
    menu: Callable[[str, object], None]              # (folder, global position): the folder's menu there
    theme: Callable[[], object]                      # photo_browser.THEME
    reduce_motion: Callable[[], bool] = lambda: False
    thumbs_ready: object | None = None               # a Qt signal: thumbnails arrived (the cover may be one)


# ----------------------------------------------------------------------------- colour

def _hls(c: QColor, light: float, sat_most: float) -> QColor:
    h, _l, s = colorsys.rgb_to_hls(c.redF(), c.greenF(), c.blueF())
    r, g, b = colorsys.hls_to_rgb(h, light, min(s, sat_most))
    return QColor.fromRgbF(r, g, b)


def _luminance(c: QColor) -> float:
    def lin(v: float) -> float:
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * lin(c.redF()) + 0.7152 * lin(c.greenF()) + 0.0722 * lin(c.blueF())


def contrast(a: QColor, b: QColor) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _mix(a: QColor, b: QColor, share: float) -> QColor:
    """`share` of `a` over `b`."""
    return QColor.fromRgbF(a.redF() * share + b.redF() * (1 - share), a.greenF() * share + b.greenF() * (1 - share),
                           a.blueF() * share + b.blueF() * (1 - share))


def _ground(theme) -> QColor:
    """The listing's own background (a theme's content colour; its window colour when that isn't a plain one)."""
    content = str(getattr(theme, "content", "") or "")
    return QColor(content if content.startswith("#") else getattr(theme, "window", "#1E1E1E"))


def _stops(css: str) -> tuple[tuple[float, float], list[tuple[float, QColor]]] | None:
    """A theme's `qlineargradient(x1:0, y1:0, x2:…, y2:…, stop:…)` as ((dx, dy), [(where, colour)]); None for a
    plain colour."""
    import re
    m = re.search(r"x1:\s*([\d.]+),\s*y1:\s*([\d.]+),\s*x2:\s*([\d.]+),\s*y2:\s*([\d.]+)", css or "")
    stops = [(float(a), QColor(b)) for a, b in re.findall(r"stop:\s*([\d.]+)\s+(#[0-9A-Fa-f]{6})", css or "")]
    if not m or len(stops) < 2:
        return None
    x1, y1, x2, y2 = (float(v) for v in m.groups())
    return (x2 - x1, y2 - y1), stops


def _at(stops: list[tuple[float, QColor]], t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    for (a, ca), (b, cb) in zip(stops, stops[1:]):
        if a <= t <= b:
            return _mix(cb, ca, (t - a) / (b - a) if b > a else 0.0)
    return QColor(stops[-1][1] if t > stops[-1][0] else stops[0][1])


def listing_top(theme, width: float) -> QLinearGradient | QColor:
    """What the listing's background is along its top edge — what the band fades into, so there's no seam: a plain
    colour, or (a gradient theme) the gradient's colours across that edge, left to right."""
    found = _stops(str(getattr(theme, "content_css", "") or ""))
    if found is None:
        return _ground(theme)
    (dx, dy), stops = found
    length = dx * dx + dy * dy or 1.0
    left, right = 0.0, dx / length                        # where the top edge's ends fall along the gradient
    grad = QLinearGradient(0, 0, width, 0)
    for i in range(9):
        f = i / 8
        grad.setColorAt(f, _at(stops, left + (right - left) * f))
    return grad


def band_colours(theme) -> tuple[QColor, QColor, QColor]:
    """(the band's top colour, the Play button's colour, the text on the Play button) — all the theme's own: the
    band is its accent laid over its background, as much of it as still leaves the theme's text at 7:1 (less when
    the accent is light), fading into that background below; Play is the accent with the theme's on-accent text,
    as every accent button in the window is."""
    text, ground, accent = QColor(theme.text), _ground(theme), QColor(theme.accent)
    band = ground
    for share in (0.34, 0.28, 0.22, 0.16, 0.10, 0.05):
        candidate = _mix(accent, ground, share)
        if contrast(candidate, text) >= 7.0:
            band = candidate
            break
    return band, accent, QColor(getattr(theme, "on_accent", "#FFFFFF"))


# ----------------------------------------------------------------------------- icons

def _icon(kind: str, colour: QColor, size: int = 32) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 24.0
    pen = QPen(colour, 2.0 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    path = QPainterPath()
    if kind == "play":
        path.moveTo(8 * s, 5 * s)
        path.lineTo(19 * s, 12 * s)
        path.lineTo(8 * s, 19 * s)
        path.closeSubpath()
        p.fillPath(path, colour)
    elif kind == "shuffle":
        p.setPen(pen)
        for a, b in (((4, 20), (21, 3)), ((15, 15), (21, 21)), ((4, 4), (9, 9))):
            p.drawLine(QPointF(a[0] * s, a[1] * s), QPointF(b[0] * s, b[1] * s))
        for pts in (((16, 3), (21, 3), (21, 8)), ((21, 16), (21, 21), (16, 21))):
            q = QPainterPath()
            q.moveTo(pts[0][0] * s, pts[0][1] * s)
            for x, y in pts[1:]:
                q.lineTo(x * s, y * s)
            p.drawPath(q)
    elif kind in ("heart", "heart-filled"):
        path.moveTo(12 * s, 20 * s)
        path.cubicTo(5 * s, 15.5 * s, 3 * s, 12 * s, 4 * s, 8.5 * s)
        path.cubicTo(5 * s, 5 * s, 10 * s, 4 * s, 12 * s, 7.5 * s)
        path.cubicTo(14 * s, 4 * s, 19 * s, 5 * s, 20 * s, 8.5 * s)
        path.cubicTo(21 * s, 12 * s, 19 * s, 15.5 * s, 12 * s, 20 * s)
        if kind == "heart-filled":
            p.fillPath(path, QColor("#FF375F"))
        else:
            p.setPen(pen)
            p.drawPath(path)
    elif kind == "more":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(colour)
        for x in (5, 12, 19):
            p.drawEllipse(QPointF(x * s, 12 * s), 1.9 * s, 1.9 * s)
    p.end()
    return QIcon(pm)


# ----------------------------------------------------------------------------- the header

class _Counted(QObject):
    done = Signal(str, object)                       # (folder, (photos, videos, folders, bytes))


def count_here(folder: str) -> tuple[int, int, int, int]:
    """The folder's own photos, videos and folders, and its files' bytes (not what's inside its folders)."""
    photos = videos = folders = size = 0
    try:
        with os.scandir(folder) as it:
            for e in it:
                if e.name.startswith("."):
                    continue
                try:
                    if e.is_dir(follow_symlinks=False):
                        folders += 1
                        continue
                    ext = os.path.splitext(e.name)[1].lower()
                    if ext in PHOTO_EXT:
                        photos += 1
                    elif ext in VIDEO_EXT:
                        videos += 1
                    else:
                        continue
                    size += e.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
    except OSError:
        pass
    return photos, videos, folders, size


def summary(photos: int, videos: int, folders: int, size: int) -> str:
    def n(k: int, one: str, many: str) -> str:
        return f"{k:,} {one if k == 1 else many}"
    parts = [n(photos, "photo", "photos")] if photos or not (videos or folders) else []
    if videos:
        parts.append(n(videos, "video", "videos"))
    if folders:
        parts.append(n(folders, "folder", "folders"))
    if size:
        value = float(size)
        for unit in ("bytes", "KB", "MB", "GB", "TB"):
            if value < 1024 or unit == "TB":
                parts.append(f"{value:,.0f} {unit}" if unit in ("bytes", "KB") else f"{value:,.1f} {unit}")
                break
            value /= 1024
    return " · ".join(parts)


class FolderHeader(QWidget):
    """The band. `show_folder(path)` for a folder (None hides it); repaints itself when the cover arrives."""

    def __init__(self, hooks: Hooks, parent=None) -> None:
        super().__init__(parent)
        self.hooks = hooks
        self.setObjectName("FolderHeader")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.folder = ""
        self.pm: QPixmap | None = None
        self.band = QColor("#333333")
        self.play_colour = QColor("#FFFFFF")
        self.on_play = QColor("#111111")
        self.counts: tuple | None = None
        self._counted = _Counted()
        self._counted.done.connect(self._got_counts, Qt.ConnectionType.QueuedConnection)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(COVER + 36)

        row = QHBoxLayout(self)
        row.setContentsMargins(20, 18, 20, 18)
        row.setSpacing(18)
        row.addSpacing(COVER + 22)                    # the cover is painted there (a spacer takes no spacing)
        col = QVBoxLayout()
        col.setSpacing(4)
        col.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel("")
        self.title.setObjectName("FolderHeaderTitle")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.line = QLabel("")
        self.line.setObjectName("FolderHeaderLine")
        self.line.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.setContentsMargins(0, 6, 0, 0)
        self.play_btn = QPushButton(" Play")
        self.play_btn.setObjectName("FolderHeaderPlay")
        self.play_btn.setToolTip("A slideshow of this folder's photos and videos, in the order shown")
        self.play_btn.clicked.connect(lambda: self._play(False))
        self.shuffle_btn = QPushButton(" Shuffle")
        self.shuffle_btn.setObjectName("FolderHeaderShuffle")
        self.shuffle_btn.setToolTip("The same slideshow, in a shuffled order")
        self.shuffle_btn.clicked.connect(lambda: self._play(True))
        self.fav_btn = QPushButton()
        self.fav_btn.setObjectName("FolderHeaderRound")
        self.fav_btn.setAccessibleName("Favorite")
        self.fav_btn.clicked.connect(self._toggle_favorite)
        self.more_btn = QPushButton()
        self.more_btn.setObjectName("FolderHeaderRound")
        self.more_btn.setAccessibleName("More")
        self.more_btn.setToolTip("This folder's tools")
        self.more_btn.clicked.connect(lambda: self.hooks.menu(
            self.folder, self.more_btn.mapToGlobal(self.more_btn.rect().bottomLeft())))
        for b in (self.fav_btn, self.more_btn):
            b.setFixedSize(30, 30)
        for b in (self.play_btn, self.shuffle_btn, self.fav_btn, self.more_btn):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setAutoDefault(False)
            b.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            buttons.addWidget(b)
        buttons.addStretch(1)
        col.addStretch(1)
        col.addWidget(self.title)
        col.addWidget(self.line)
        col.addLayout(buttons)
        col.addStretch(1)
        row.addLayout(col, 1)

        self._fade = QGraphicsOpacityEffect(self)
        self._fade.setOpacity(1.0)
        self.setGraphicsEffect(self._fade)
        self._anim = QPropertyAnimation(self._fade, b"opacity", self)
        self._anim.setDuration(220)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._again = QTimer(self)                    # the cover thumbnail may still be on its way
        self._again.setSingleShot(True)
        self._again.setInterval(150)
        self._again.timeout.connect(self._picture)
        if hooks.thumbs_ready is not None:
            hooks.thumbs_ready.connect(lambda *_: self._again.start() if self.pm is None and self.folder else None)
        self.restyle()

    # -- what's shown
    def show_folder(self, folder: str | None) -> None:
        if not folder:
            self.folder = ""
            self.hide()
            return
        changed = folder != self.folder
        self.folder = folder
        name = os.path.basename(folder.rstrip(os.sep)) or folder
        self.title.setText(name)
        self.title.setToolTip(folder)
        if changed:
            self.pm = None
            self.counts = None
            self.line.setText(" ")
            threading.Thread(target=lambda f=folder: self._counted.done.emit(f, count_here(f)),
                             daemon=True, name="folder-header").start()
        self._picture()
        self._favorite_shown()
        if not self.isVisible():
            self.show()
        if changed and not self.hooks.reduce_motion():
            self._anim.stop()
            self._fade.setOpacity(0.0)
            self._anim.setStartValue(0.0)
            self._anim.setEndValue(1.0)
            self._anim.start()
        else:
            self._fade.setOpacity(1.0)

    def _got_counts(self, folder: str, counts) -> None:
        if folder != self.folder:
            return
        self.counts = counts
        self.line.setText(summary(*counts))
        media = counts[0] + counts[1]
        for b in (self.play_btn, self.shuffle_btn):
            b.setEnabled(media > 0)
        self.play_btn.setToolTip("A slideshow of this folder's photos and videos, in the order shown" if media
                                 else "Nothing to play here — the photos are in the folders inside")

    def _picture(self) -> None:
        if not self.folder:
            return
        try:
            pm = self.hooks.picture(self.folder)
        except Exception:  # noqa: BLE001 — no picture: the theme's colour
            pm = None
        self.pm = pm
        self._colour()

    def _colour(self) -> None:
        theme = self.hooks.theme()
        self.band, self.play_colour, self.on_play = band_colours(theme)
        self.restyle()
        self.update()

    def _favorite_shown(self) -> None:
        fav = bool(self.folder) and self.hooks.favorite(self.folder)
        self.fav_btn.setIcon(_icon("heart-filled" if fav else "heart", QColor(self.hooks.theme().text)))
        self.fav_btn.setToolTip("Take this folder out of Favorites" if fav else "Add this folder to Favorites")

    def _toggle_favorite(self) -> None:
        if self.folder:
            self.hooks.set_favorite(self.folder, not self.hooks.favorite(self.folder))
            self._favorite_shown()

    def _play(self, shuffled: bool) -> None:
        if self.folder and not self.hooks.play(self.folder, shuffled):
            self.play_btn.setToolTip("Nothing to play here — the photos are in the folders inside")

    # -- look
    def restyle(self) -> None:
        theme = self.hooks.theme()
        text = theme.text
        families = theme.font_families() if hasattr(theme, "font_families") else []
        family = f"font-family: '{families[0]}';" if families else ""
        play, on_play = self.play_colour.name(), self.on_play.name()
        hover = QColor(self.play_colour).lighter(110).name()
        line_colour = QColor(text)
        line_colour.setAlphaF(0.82)
        self.setStyleSheet(f"""
            QLabel#FolderHeaderTitle {{ color: {text}; font-size: 30px; font-weight: 800; {family} }}
            QLabel#FolderHeaderLine {{ color: {line_colour.name(QColor.NameFormat.HexArgb)}; font-size: 12px; }}
            QPushButton#FolderHeaderPlay {{ background: {play}; color: {on_play}; border: none; border-radius: 15px;
                padding: 0 16px 0 12px; min-height: 30px; font-weight: 700; font-size: 13px; }}
            QPushButton#FolderHeaderPlay:hover {{ background: {hover}; }}
            QPushButton#FolderHeaderPlay:disabled {{ background: rgba(128,128,128,0.35); color: {text}; }}
            QPushButton#FolderHeaderShuffle {{ background: transparent; color: {text};
                border: 1px solid {line_colour.name(QColor.NameFormat.HexArgb)}; border-radius: 15px;
                padding: 0 14px 0 10px; min-height: 30px; font-weight: 600; font-size: 13px; }}
            QPushButton#FolderHeaderShuffle:hover {{ background: rgba(128,128,128,0.18); }}
            QPushButton#FolderHeaderShuffle:disabled {{ color: rgba(128,128,128,0.8); border-color: rgba(128,128,128,0.4); }}
            QPushButton#FolderHeaderRound {{ background: transparent; border: none; border-radius: 15px; padding: 0; }}
            QPushButton#FolderHeaderRound:hover {{ background: rgba(128,128,128,0.22); }}
        """)
        self.play_btn.setIcon(_icon("play", self.on_play))
        self.shuffle_btn.setIcon(_icon("shuffle", QColor(text)))
        self.more_btn.setIcon(_icon("more", QColor(text)))
        for b in (self.play_btn, self.shuffle_btn, self.fav_btn, self.more_btn):
            b.setIconSize(QSize(16, 16))
        if self.folder:
            self._favorite_shown()

    def paintEvent(self, _e) -> None:  # noqa: N802
        theme = self.hooks.theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = QRectF(self.rect())
        base = listing_top(theme, r.width())             # the listing's own top edge underneath…
        p.fillRect(r, base)
        tint = QLinearGradient(r.topLeft(), r.bottomLeft())   # …and the theme's accent tint over it, fading out
        solid, clear = QColor(self.band), QColor(self.band)
        clear.setAlphaF(0.0)
        tint.setColorAt(0.0, solid)
        tint.setColorAt(0.55, solid)
        tint.setColorAt(1.0, clear)
        p.fillRect(r, tint)
        box = QRectF(20, (self.height() - COVER) / 2, COVER, COVER)
        shadow = QPainterPath()
        shadow.addRoundedRect(box.adjusted(-1, 3, 1, 6), 9, 9)
        p.fillPath(shadow, QColor(0, 0, 0, 70 if getattr(theme, "dark", True) else 28))
        clip = QPainterPath()
        clip.addRoundedRect(box, 8, 8)
        p.save()
        p.setClipPath(clip)
        if self.pm is not None and not self.pm.isNull():
            pm = self.pm
            scale = max(box.width() / pm.width(), box.height() / pm.height())
            w, h = pm.width() * scale, pm.height() * scale
            p.drawPixmap(QRectF(box.center().x() - w / 2, box.center().y() - h / 2, w, h), pm, QRectF(pm.rect()))
        else:
            p.fillRect(box, _hls(self.band, 0.4 if getattr(theme, "dark", True) else 0.75, 0.5))
            p.setPen(QPen(QColor(theme.text), 1.6))
            f = QFont(self.font())
            f.setPointSizeF(28)
            p.setFont(f)
            initial = (os.path.basename(self.folder.rstrip(os.sep)) or "?")[:1].upper()
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, initial)
        p.restore()
        p.end()
