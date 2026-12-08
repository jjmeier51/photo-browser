"""The browse page — what the search shows before anything is typed (the idea Spotify's Search page uses;
docs/mac-ui-ideas-spotify-wallet.md, idea G).

Click into the search field with nothing in it (or ⌘F) and the listing is covered by big colourful tiles, each one
a search the app already understands — nothing new behind them:

- **Albums and highlights** — an **Albums** tile (the drive's top as icons: every folder, the albums) and the
  drive's highlight folders as their bubbles (`highlight_strip.HighlightStrip`, the same as above a folder);
- **Recent searches** as pills;
- **Media Types** — the nine of media_types.py (`is:selfie`, `is:slo-mo` …);
- **Years**, **Places** (the most-photographed, from the place index), **People** (named ones, only when the People
  store already exists — it costs nothing until used) and **Tags** (the most used).

Every tile searches the whole drive. Typing, Escape, ✕, or going anywhere puts the listing back. Everything slow
(places, people, the highlight folders) is read on a worker thread; the page shows at once and fills in.

Off with **View ▸ Browse Page When Searching** (`ENABLED_KEY`): the search field is then exactly as before.
"""
from __future__ import annotations

import colorsys
import os
import threading
import time
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QEasingCurve, QObject, QPointF, QPropertyAnimation, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractButton, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel,
                               QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

ENABLED_KEY = "view/browse_page"           # View ▸ Browse Page When Searching — on unless turned off
YEARS = 10                                 # this year and the nine before it
MOST_PLACES, MOST_PEOPLE, MOST_TAGS = 8, 10, 18

# Tile colours: deep, muted, told apart by lightness as well as hue; white text reads on each at 4.5:1 or more.
PALETTE = ["#A04F37", "#7E5A1F", "#68457D", "#2F5E8C", "#21685F", "#7D3E58", "#4A5568", "#3F6233", "#5C4B3B",
           "#8A4A2A", "#2C5D73", "#5B4E8C"]

MEDIA = [("selfie", "Selfies", "is:selfie"), ("live", "Live Photos", "is:live"),
         ("portrait", "Portraits", "is:portrait"), ("panorama", "Panoramas", "is:panorama"),
         ("slomo", "Slo-Mo", "is:slo-mo"), ("burst", "Bursts", "is:burst"),
         ("screenshot", "Screenshots", "is:screenshot"), ("screenrec", "Screen Recordings", "is:screen-recording"),
         ("raw", "RAW", "is:raw")]


def enabled(settings) -> bool:
    return str(settings.value(ENABLED_KEY, "true")) != "false"


@dataclass
class Hooks:
    search: Callable[[str], None]                    # run this search over the whole drive
    albums: Callable[[], None]                       # the album view: the drive's top, as icons
    open_folder: Callable[[str], None]
    drive: Callable[[], str]                         # the drive's top folder ("" when there isn't one)
    recent: Callable[[], list[str]]
    tags: Callable[[], list[tuple[str, int]]]        # (tag, files), most used first
    places: Callable[[str], list[tuple[str, int]]]   # (label, photos) on that drive, most first — slow: a thread
    people: Callable[[], list[str]]                  # named people, most photos first — slow: a thread
    highlights: Callable[[str], tuple[list, dict]]   # (highlights.Bubble list, {path: mtime}) — slow: a thread
    picture: Callable[[str, int, tuple], object]     # photo_browser.folder_picture (for the bubbles)
    theme: Callable[[], object]
    close: Callable[[], None]
    bubble_menu: Callable[[str, object], None] | None = None
    reduce_motion: Callable[[], bool] = lambda: False


def colour_for(word: str) -> str:
    """The same colour every time for the same word."""
    return PALETTE[sum(ord(c) * (i + 1) for i, c in enumerate(word.casefold())) % len(PALETTE)]


class Tile(QAbstractButton):
    """A rounded, coloured tile: a title, a smaller line under it, a corner glyph. Lifts a little under the
    pointer; Tab-reachable, Space/Return press it."""

    def __init__(self, title: str, line: str, colour: str, w: int, h: int, glyph: str = "", round_: bool = False,
                 parent=None) -> None:
        super().__init__(parent)
        self.title, self.line, self.colour, self.glyph, self.round_ = title, line, QColor(colour), glyph, round_
        self.setFixedSize(w, h)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAccessibleName(f"{title} — {line}" if line else title)
        self.setToolTip(line if line.startswith(("is:", "year:", "place:", "tag:", "person:")) else "")
        self._hover = False

    def enterEvent(self, e) -> None:  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, e) -> None:  # noqa: N802
        self._hover = False
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        c = QColor(self.colour)
        if self._hover or self.hasFocus():
            c = c.lighter(118)
        if self.isDown():
            c = c.darker(110)
        path = QPainterPath()
        if self.round_:
            d = min(r.width(), r.height() - 22)
            circle = QRectF(r.center().x() - d / 2, r.top(), d, d)
            path.addEllipse(circle)
            p.fillPath(path, c)
            p.setPen(QColor("#FFFFFF"))
            f = QFont(self.font())
            f.setPointSizeF(max(14.0, d * 0.32))
            f.setWeight(QFont.Weight.Bold)
            p.setFont(f)
            p.drawText(circle, Qt.AlignmentFlag.AlignCenter, (self.title[:1] or "?").upper())
            f2 = QFont(self.font())
            f2.setPointSizeF(11)
            p.setFont(f2)
            p.setPen(QColor(self.palette().text().color()))
            label = QFontMetrics(f2).elidedText(self.title, Qt.TextElideMode.ElideRight, int(r.width()))
            p.drawText(QRectF(r.left(), circle.bottom() + 4, r.width(), 18), Qt.AlignmentFlag.AlignHCenter, label)
            if self.hasFocus():
                p.setPen(QPen(QColor("#FFFFFF"), 2))
                p.drawEllipse(circle.adjusted(-2, -2, 2, 2))
            p.end()
            return
        path.addRoundedRect(r, 12, 12)
        p.fillPath(path, c)
        if self.hasFocus():
            p.setPen(QPen(QColor("#FFFFFF"), 2))
            p.drawPath(path)
        pad = 12
        if self.glyph:
            _glyph(p, self.glyph, QRectF(r.right() - pad - 20, r.top() + pad, 20, 20))
        p.setPen(QColor("#FFFFFF"))
        f = QFont(self.font())
        f.setWeight(QFont.Weight.Bold)
        f.setPointSizeF(14 if r.height() >= 80 else 13)
        p.setFont(f)
        text_w = r.width() - 2 * pad - (24 if self.glyph else 0)
        title_rect = QRectF(r.left() + pad, r.top() + pad - 2, text_w, r.height() - 2 * pad)
        if r.height() >= 70:
            p.drawText(title_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                       self.title)
        else:
            p.drawText(QRectF(r.left() + pad, r.top(), text_w, r.height()),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       QFontMetrics(f).elidedText(self.title, Qt.TextElideMode.ElideRight, int(text_w)))
        if self.line and r.height() >= 70:
            f2 = QFont(self.font())
            f2.setPointSizeF(11)
            p.setFont(f2)
            c2 = QColor("#FFFFFF")
            c2.setAlphaF(0.88)
            p.setPen(c2)
            line = QFontMetrics(f2).elidedText(self.line, Qt.TextElideMode.ElideRight, int(r.width() - 2 * pad))
            p.drawText(QRectF(r.left() + pad, r.bottom() - pad - 16, r.width() - 2 * pad, 16),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, line)
        p.end()


def _glyph(p: QPainter, kind: str, box: QRectF) -> None:
    p.save()
    p.setPen(QPen(QColor(255, 255, 255, 235), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                  Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    x, y, w = box.x(), box.y(), box.width()
    if kind == "albums":
        s = w * 0.42
        for dx in (0, w - s):
            for dy in (0, w - s):
                p.drawRoundedRect(QRectF(x + dx, y + dy, s, s), 2.5, 2.5)
    elif kind == "chevron":
        p.drawLine(QPointF(x + w * 0.35, y + w * 0.2), QPointF(x + w * 0.7, y + w * 0.5))
        p.drawLine(QPointF(x + w * 0.7, y + w * 0.5), QPointF(x + w * 0.35, y + w * 0.8))
    p.restore()


class Pill(QPushButton):
    def __init__(self, text: str, theme, parent=None) -> None:
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setObjectName("BrowsePill")


class _Got(QObject):
    places = Signal(object)
    people = Signal(object)
    highlights = Signal(object, object)


class BrowsePage(QScrollArea):
    """The page. `open_for()` fills it in for the drive being looked at and shows it; the pane lays it over the
    listing (`Pane._place_browse`)."""

    def __init__(self, hooks: Hooks, parent=None) -> None:
        super().__init__(parent)
        self.hooks = hooks
        self.setObjectName("BrowsePage")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body = QWidget(objectName="BrowseBody")
        self.setWidget(self.body)
        self.col = QVBoxLayout(self.body)
        self.col.setContentsMargins(28, 18, 28, 28)
        self.col.setSpacing(22)
        self._got = _Got()
        self._got.places.connect(self._fill_places)
        self._got.people.connect(self._fill_people)
        self._got.highlights.connect(self._fill_highlights)
        self.drive = ""
        self._asked = 0.0

        top = QHBoxLayout()
        self.heading = QLabel("Browse", objectName="BrowseHeading")
        close = QPushButton("✕", objectName="BrowseClose")
        close.setToolTip("Back to the folder (Esc)")
        close.setAccessibleName("Close")
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.setFixedSize(30, 30)
        close.clicked.connect(hooks.close)
        top.addWidget(self.heading)
        top.addStretch(1)
        top.addWidget(close)
        self.col.addLayout(top)

        # albums and highlights
        self.albums_box, albums = self._section("Albums and highlights")
        row = QHBoxLayout()
        row.setSpacing(16)
        self.albums_tile = Tile("Albums", "Every folder on the drive", "#0A84FF", 232, 96, "albums")
        self.albums_tile.clicked.connect(hooks.albums)
        row.addWidget(self.albums_tile, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        import highlight_strip
        self.strip = highlight_strip.HighlightStrip(hooks.picture, hooks.theme)
        self.strip.opened.connect(hooks.open_folder)
        if hooks.bubble_menu is not None:
            self.strip.menu_wanted.connect(hooks.bubble_menu)
        self.strip.hide()
        self.no_highlights = QLabel("Highlight folders show here — make one from a folder's right-click menu.",
                                    objectName="SheetSub")
        self.no_highlights.setWordWrap(True)
        self.no_highlights.hide()
        row.addWidget(self.strip, 1)
        row.addWidget(self.no_highlights, 1, Qt.AlignmentFlag.AlignVCenter)
        albums.addLayout(row)

        self.recent_box, self.recent_lay = self._section("Recent searches", flow=True)
        self.media_box, media = self._section("Media Types", flow=True)
        for i, (_key, name, query) in enumerate(MEDIA):
            t = Tile(name, query, PALETTE[i % len(PALETTE)], 176, 88)
            t.clicked.connect(lambda _=False, q=query: hooks.search(q))
            media.addWidget(t)

        pair = QHBoxLayout()
        pair.setSpacing(28)
        self.years_box, self.years_lay = self._section("Years", flow=True, parent_layout=pair)
        self.places_box, self.places_lay = self._section("Places", flow=True, parent_layout=pair)
        self.col.addLayout(pair)
        pair2 = QHBoxLayout()
        pair2.setSpacing(28)
        self.people_box, self.people_lay = self._section("People", flow=True, parent_layout=pair2)
        self.tags_box, self.tags_lay = self._section("Tags", flow=True, parent_layout=pair2)
        self.col.addLayout(pair2)
        self.col.addStretch(1)

        self._fade = QGraphicsOpacityEffect(self)
        self._fade.setOpacity(1.0)
        self.setGraphicsEffect(self._fade)
        self._anim = QPropertyAnimation(self._fade, b"opacity", self)
        self._anim.setDuration(180)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.restyle()

    def _section(self, title: str, flow: bool = False, parent_layout=None):
        """A titled section: (its widget, the layout its tiles go in — a flowing one when `flow`)."""
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addWidget(QLabel(title, objectName="BrowseSection"))
        inner = lay
        if flow:
            from duplicates_window import FlowLayout
            holder = QWidget()
            inner = FlowLayout(holder, spacing=10)
            inner.setContentsMargins(0, 0, 0, 0)
            lay.addWidget(holder)
        box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        if parent_layout is not None:
            parent_layout.addWidget(box, 1, Qt.AlignmentFlag.AlignTop)
        else:
            self.col.addWidget(box)
        return box, inner

    @staticmethod
    def _clear(lay) -> None:
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget() if it is not None else None
            if w is not None:
                w.deleteLater()

    # -- filling in
    def open_for(self, drive: str) -> None:
        """Fills the page in for `drive` (quick parts at once, slow parts on a thread) and fades it in."""
        self.drive = drive
        hooks = self.hooks
        self.heading.setText(f"Browse “{os.path.basename(drive.rstrip(os.sep)) or drive}”" if drive else "Browse")
        self.albums_tile.setEnabled(bool(drive))
        recent = hooks.recent()[:10]
        self._clear(self.recent_lay)
        for text in recent:
            b = Pill(text, hooks.theme())
            b.clicked.connect(lambda _=False, q=text: hooks.search(q))
            self.recent_lay.addWidget(b)
        self.recent_box.setVisible(bool(recent))
        self._clear(self.years_lay)
        this_year = time.localtime().tm_year
        for y in range(this_year, this_year - YEARS, -1):
            t = Tile(str(y), "", colour_for(str(y)), 92, 48)
            t.clicked.connect(lambda _=False, q=f"year:{y}": hooks.search(q))
            self.years_lay.addWidget(t)
        self._clear(self.tags_lay)
        try:
            tags = hooks.tags()[:MOST_TAGS]
        except Exception:  # noqa: BLE001 — no tags to show
            tags = []
        for name, n in tags:
            b = Pill(f"#{name}  {n:,}", hooks.theme())
            b.setStyleSheet(f"QPushButton {{ background: {colour_for(name)}; color: #FFFFFF; border: none; }}"
                            f"QPushButton:hover {{ background: {QColor(colour_for(name)).lighter(118).name()}; }}")
            q = f'tag:"{name}"' if " " in name else f"tag:{name}"
            b.clicked.connect(lambda _=False, q=q: hooks.search(q))
            self.tags_lay.addWidget(b)
        self.tags_box.setVisible(bool(tags))
        self.people_box.setVisible(False)
        self.places_box.setVisible(False)
        self.strip.hide()
        self.no_highlights.hide()
        asked = self._asked = time.monotonic()
        if drive:
            got = self._got

            def work() -> None:
                for name, fn, sig in (("highlights", lambda: hooks.highlights(drive), None),
                                      ("places", lambda: hooks.places(drive), got.places),
                                      ("people", hooks.people, got.people)):
                    try:
                        value = fn()
                    except Exception:  # noqa: BLE001 — that section stays hidden
                        value = None
                    try:
                        if name == "highlights":
                            bubbles, mtimes = value if value else ([], {})
                            got.highlights.emit((asked, bubbles), mtimes)
                        else:
                            sig.emit((asked, value or []))
                    except RuntimeError:                    # the window closed meanwhile
                        return
            threading.Thread(target=work, daemon=True, name="browse-page").start()
        if not self.hooks.reduce_motion():
            self._anim.stop()
            self._fade.setOpacity(0.0)
            self._anim.setStartValue(0.0)
            self._anim.setEndValue(1.0)
            self._anim.start()
        self.verticalScrollBar().setValue(0)

    def _fill_highlights(self, got, mtimes) -> None:
        asked, bubbles = got
        if asked != self._asked:
            return
        if bubbles:
            self.strip.set_listing(bubbles, False, mtimes or {}, top=True)
            self.strip.show()
            self.no_highlights.hide()
        else:
            self.strip.hide()
            self.no_highlights.setVisible(bool(self.drive))

    def _fill_places(self, got) -> None:
        asked, places = got
        if asked != self._asked:
            return
        self._clear(self.places_lay)
        for label, n in places[:MOST_PLACES]:
            first = label.split(",")[0].strip()
            t = Tile(label, f"{n:,} photo{'s' if n != 1 else ''}", colour_for(label), 172, 72)
            q = f'place:"{first}"' if " " in first else f"place:{first}"
            t.clicked.connect(lambda _=False, q=q: self.hooks.search(q))
            self.places_lay.addWidget(t)
        self.places_box.setVisible(bool(places))

    def _fill_people(self, got) -> None:
        asked, names = got
        if asked != self._asked:
            return
        self._clear(self.people_lay)
        for name in names[:MOST_PEOPLE]:
            t = Tile(name, "", colour_for(name), 76, 98, round_=True)
            q = f'person:"{name}"' if " " in name else f"person:{name}"
            t.clicked.connect(lambda _=False, q=q: self.hooks.search(q))
            self.people_lay.addWidget(t)
        self.people_box.setVisible(bool(names))

    # -- look
    def restyle(self) -> None:
        t = self.hooks.theme()
        bg = t.content if str(getattr(t, "content", "")).startswith("#") else t.window
        self.setStyleSheet(f"""
            QScrollArea#BrowsePage, QWidget#BrowseBody {{ background: {bg}; }}
            QLabel#BrowseHeading {{ color: {t.text}; font-size: 24px; font-weight: 800; }}
            QLabel#BrowseSection {{ color: {t.text}; font-size: 15px; font-weight: 700; }}
            QPushButton#BrowseClose {{ background: {t.select_bg}; color: {t.text}; border: none; border-radius: 15px;
                font-size: 13px; padding: 0; }}
            QPushButton#BrowseClose:hover {{ background: {t.hover}; }}
            QPushButton#BrowsePill {{ background: {t.button}; color: {t.text}; border: 1px solid {t.button_border};
                border-radius: 15px; padding: 0 14px; min-height: 30px; font-size: 13px; }}
            QPushButton#BrowsePill:hover {{ border-color: {t.accent}; }}
        """)
        self.strip.refresh()
