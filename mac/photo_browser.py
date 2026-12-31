#!/usr/bin/env python3
"""Photo Browser for Mac — a Finder-style window for moving photos and videos onto the exFAT SSD safely.

Two Finder panes side by side — "From" (your Mac) and "To" (the SSD) — with a Finder sidebar
(Favorites, Locations with eject buttons), icon view with photo/video thumbnails or list view,
back/forward, a path bar, a Sort menu (name, kind, date modified / created / added, size), a search
field, and sliders for the thumbnail size and the space between tiles. Search looks through the
current folder or the whole Mac (Spotlight when it can, walking the folders otherwise) for names,
extensions or kinds and shows the results in the same icon or list view, where they can be opened,
revealed in their folder ("Show in Photo Browser") or moved to the SSD. "All Videos" in the sidebar
is the same thing for every video in your home folder. Select files or folders on the left and press
Move / Copy, or drag them anywhere onto the right pane (or onto a folder in it). Drops from the
real Finder work too.

Every transfer goes through `safe_transfer.Transfer` (one file at a time into a hidden staging
folder, flushed to the disk, verified by re-reading, only then put in place; no `._` files;
iOS-safe names; never overwrites; originals go to the Trash only after their copies verified)
and is confirmed first in a sheet that lists exactly what will happen. The Mac is kept awake while
it runs, and "Eject" flushes and unmounts the SSD properly.

Tags are the Photo Browser app's own (see shared_tags.py): select files or folders and press ⌘T (or
right-click ▸ Tags, or drop them on a tag in the sidebar). A folder gets the tag itself, and you're asked
whether the files inside it get it too. Tags on a
drive are saved on the drive, where the iPhone app syncs with them; a tag added in the app shows up
here. The sidebar's Tags list opens every file carrying a tag; tags go along when files are moved or
copied.

Crop: select photos, right-click ▸ Crop… — one crop, drawn on the first, goes on all of them in place
and each is tagged "cropped" (crop_window.py / batch_crop.py, the iPhone app's Crop screen on the Mac).
AI Upscale 2×: right-click ▸ AI Upscale 2×… — Real-ESRGAN on this Mac (Upscayl's engine), in place, tagged
"upscaled" (ai_upscale.py / upscale_window.py).

Run:  double-click "Photo Browser for Mac.command" next to this file, or
      mac/.venv/bin/python mac/photo_browser.py [--from FOLDER] [--to FOLDER]
      — or build it into /Applications with "sh mac/build_app.sh" (see mac/README.md).
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import threading

import hdr_videos
import hidden_items
import glass
import time
import unicodedata
import zlib
from collections import OrderedDict, deque
from pathlib import Path
from dataclasses import dataclass
from typing import Callable, NamedTuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

try:
    from PySide6.QtCore import (QDateTime, QDir, QFileInfo, QFileSystemWatcher, QItemSelection, QItemSelectionModel,
                                QLocale, QMimeData, QModelIndex, QObject, QPersistentModelIndex, QPoint, QPointF, QRect,
                                QRectF, QRunnable, QSettings, QSize, QSortFilterProxyModel, QStringListModel, Qt,
                                QThreadPool, QTimer, QUrl, Signal)
    from PySide6.QtGui import (QAction, QActionGroup, QColor, QCursor, QDesktopServices, QFont, QFontMetrics, QIcon,
                               QImage, QImageReader, QKeySequence, QLinearGradient, QMouseEvent, QMovie, QPainter,
                               QPainterPath, QPalette,
                               QPen, QPixmap, QShortcut, QStandardItem, QStandardItemModel)
    from PySide6.QtWidgets import (QFileDialog, QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog,
                                   QCompleter, QFileIconProvider, QFileSystemModel, QFrame, QHBoxLayout,
                                   QHeaderView, QInputDialog, QLabel, QLayout, QLineEdit, QListView, QMainWindow,
                                   QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QRubberBand,
                                   QScrollArea, QSizePolicy,
                                   QSlider, QSplitter, QStackedWidget, QStyle, QStyledItemDelegate,
                                   QStyleOptionViewItem, QToolButton, QTreeView, QTreeWidget,
                                   QTreeWidgetItem, QVBoxLayout, QWidget)
except ModuleNotFoundError:
    venv_python = HERE / ".venv" / "bin" / "python"
    if venv_python.exists() and Path(sys.executable).resolve() != venv_python.resolve():
        os.execv(str(venv_python), [str(venv_python), *sys.argv])
    sys.exit("Photo Browser for Mac needs PySide6. Double-click “Photo Browser for Mac.command” (it sets everything up), or run:\n"
             "  python3 -m venv mac/.venv && mac/.venv/bin/pip install -r mac/requirements.txt")

import airdrop_to_iphone as airdrop
import batch_crop
import geo_names
import search_query
import themes
import ui_extras
import thumb_color
import thumb_cache_window
import live_photo
import capcut
import media_info
import media_types
import streets
import metadata_edit
import places
import safe_transfer as engine
import shared_tags
import spare_folders
import webp_convert
from safe_copy_to_ssd import human, safe_name
import app_identity

try:
    from PIL import Image, ImageOps
    try:
        import pillow_heif  # type: ignore
        pillow_heif.register_heif_opener()
    except Exception:  # noqa: BLE001 - optional
        pass
    PIL_OK = True
except Exception:  # noqa: BLE001 - optional
    PIL_OK = False

IS_MAC = sys.platform == "darwin"
VOLUMES = Path(os.environ.get("PHOTO_BROWSER_VOLUMES", "/Volumes"))
LAUNCH_DRIVE = "Extreme SSD"      # the library's drive: when it's plugged in, the app opens on it


def launch_drive(settings=None) -> str:
    """The folder the app opens on: the top of the "Extreme SSD" drive when it's plugged in ("" when it isn't, or
    Go ▸ Drives ▸ Open on Extreme SSD at Launch is off). macOS names a second disk of the same name "Extreme SSD 1",
    so that's taken too — the plain name first."""
    settings = settings or app_identity.settings()
    if str(settings.value("launch/drive", "true")) != "true":
        return ""
    name = str(settings.value("launch/driveName", "") or LAUNCH_DRIVE)
    try:
        found = sorted(p for p in VOLUMES.iterdir()
                       if p.name == name or re.fullmatch(re.escape(name) + r" \d+", p.name))
    except OSError:
        return ""
    found = [p for p in found if p.is_dir()]
    found.sort(key=lambda p: (p.name != name, p.name))
    return str(found[0]) if found else ""
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".gif", ".tif", ".tiff", ".bmp", ".webp", ".avif",
             ".dng", ".cr2", ".cr3", ".nef", ".arw", ".raf", ".orf", ".rw2"}
VIDEO_EXT = {".mov", ".mp4", ".m4v", ".avi", ".mkv", ".webm", ".3gp", ".mts", ".m2ts", ".wmv"}
RAW_EXT = {".dng", ".cr2", ".cr3", ".nef", ".arw", ".raf", ".orf", ".rw2"}


# ============================================================================ theme


class Theme:
    """The window's colours: Finder's light and dark looks, or — with a `look` (themes.py: the iPhone app's
    themes, or a custom one) — colours worked out from its background and accent. Read by the painted parts
    (tiles, glyphs) and turned into one stylesheet for the widgets."""

    def __init__(self, dark: bool, look: "themes.Look | None" = None) -> None:
        self.look = look
        self.on_accent = "#FFFFFF"                     # text and marks drawn on the accent colour
        self.accent_text = ""                          # the accent where it is itself text (kept readable)
        self.content_css = ""                          # the file views' background, when it's a gradient
        self.wallpaper = ""                            # a pattern over it (wallpapers.py), "" = none
        if look is not None:
            self.dark = not look.light
            for name, value in themes.derive(look).items():
                setattr(self, name, value)
            return
        self.dark = dark
        if dark:
            self.window, self.content, self.header = "#1E1E1E", "#1E1E1E", "#2B2B2D"
            self.sidebar, self.panel = "#27272A", "#262628"
            self.border, self.hairline = "#3A3A3C", "rgba(255,255,255,0.07)"
            self.text, self.secondary, self.tertiary = "#EBEBF0", "#98989F", "#6C6C70"
            self.accent, self.accent_pill = "#0A84FF", "#0A6CDB"
            self.select_bg, self.select_inactive = "rgba(255,255,255,0.11)", "#4A4A4E"
            self.zebra, self.hover = "#242426", "rgba(255,255,255,0.06)"
            self.button, self.button_border = "#3A3A3D", "rgba(255,255,255,0.10)"
            self.green, self.orange, self.red = "#32D74B", "#FF9F0A", "#FF453A"
        else:
            self.window, self.content, self.header = "#FFFFFF", "#FFFFFF", "#F6F6F6"
            self.sidebar, self.panel = "#EEEEF1", "#FAFAFA"
            self.border, self.hairline = "#DADADC", "rgba(0,0,0,0.07)"
            self.text, self.secondary, self.tertiary = "#1D1D1F", "#6E6E73", "#8E8E93"
            self.accent, self.accent_pill = "#007AFF", "#0064E1"
            self.select_bg, self.select_inactive = "rgba(0,0,0,0.075)", "#D4D4D8"
            self.zebra, self.hover = "#F4F5F5", "rgba(0,0,0,0.045)"
            self.button, self.button_border = "#FFFFFF", "rgba(0,0,0,0.14)"
            self.green, self.orange, self.red = "#28A745", "#E8890C", "#E5372B"

    def palette(self) -> QPalette:
        p = QPalette()
        for role, c in ((QPalette.ColorRole.Window, self.window), (QPalette.ColorRole.Base, self.content),
                        (QPalette.ColorRole.AlternateBase, self.zebra), (QPalette.ColorRole.Text, self.text),
                        (QPalette.ColorRole.WindowText, self.text), (QPalette.ColorRole.ButtonText, self.text),
                        (QPalette.ColorRole.Button, self.button), (QPalette.ColorRole.Highlight, self.accent_pill),
                        (QPalette.ColorRole.HighlightedText, self.on_accent), (QPalette.ColorRole.ToolTipBase, self.panel),
                        (QPalette.ColorRole.ToolTipText, self.text), (QPalette.ColorRole.PlaceholderText, self.tertiary)):
            p.setColor(role, qc(c))
        for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
            p.setColor(QPalette.ColorGroup.Disabled, role, qc(self.tertiary))     # what can't be used looks it
        return p

    def font_families(self) -> list[str]:
        """The theme's typeface as font families to try (none: the system's own)."""
        return themes.TYPEFACES[self.look.typeface][1] if self.look is not None else []

    def stylesheet(self) -> str:
        t = self
        return f"""
        QMainWindow, QDialog {{ background: {t.window}; }}
        QWidget {{ color: {t.text}; }}
        QToolTip {{ background: {t.panel}; color: {t.text}; border: 1px solid {t.border}; padding: 4px 6px; }}
        #Sidebar {{ background: {t.sidebar}; border: none; border-right: 1px solid {t.border}; }}
        QTreeWidget#SidebarTree {{ background: transparent; border: none; outline: 0; padding: 0 8px; }}
        QTreeWidget#SidebarTree::item, QTreeWidget#SidebarTree::item:selected,
        QTreeWidget#SidebarTree::item:hover {{ background: transparent; border: none; }}
        #PaneHeader {{ background: {t.header}; border-bottom: 1px solid {t.border}; }}
        #PaneTitle {{ font-size: 14px; font-weight: 600; }}
        #RoleChip {{ font-size: 10px; font-weight: 700; letter-spacing: 0.6px; padding: 2px 7px;
                     border-radius: 8px; color: {t.secondary}; border: 1px solid {t.button_border}; }}
        #RoleChip[active="true"] {{ color: {t.on_accent}; background: {t.accent}; border-color: {t.accent}; }}
        #PathBar, #StatusBar {{ background: {t.header}; border-top: 1px solid {t.border}; }}
        #StatusBar QLabel, #PathBar QLabel {{ color: {t.secondary}; font-size: 11px; }}
        #FsChip {{ font-size: 10px; font-weight: 600; color: {t.secondary}; border: 1px solid {t.button_border};
                   border-radius: 7px; padding: 1px 6px; }}
        QToolButton#Crumb {{ border: none; padding: 3px 5px; border-radius: 4px; color: {t.secondary}; font-size: 11px; }}
        QToolButton#Crumb:hover {{ background: {t.hover}; color: {t.text}; }}
        QToolButton#Nav, QToolButton#Seg {{ border: none; border-radius: 6px; padding: 5px; }}
        QToolButton#Nav:focus, QToolButton#Seg:focus, QToolButton#Crumb:focus, QToolButton#Scope:focus {{
            border: 1px solid {t.accent}; }}
        QToolButton#Nav:focus, QToolButton#Seg:focus {{ padding: 4px; }}
        QToolButton#Crumb:focus {{ padding: 2px 4px; }}
        QToolButton#Nav:hover, QToolButton#Seg:hover {{ background: {t.hover}; }}
        QToolButton#Seg:checked {{ background: {t.select_bg}; }}
        QToolButton#Nav:disabled {{ background: transparent; }}
        QLineEdit#Search {{ background: {t.content}; border: 1px solid {t.button_border}; border-radius: 7px;
                            padding: 2px 6px; font-size: 12px; }}
        QLineEdit#Search:focus {{ border-color: {t.accent}; }}
        #ScopeBar {{ background: {t.header}; border-bottom: 1px solid {t.border}; }}
        #ScopeBar QLabel {{ color: {t.secondary}; font-size: 11px; }}
        QToolButton#Scope {{ border: 1px solid transparent; border-radius: 9px; padding: 1px 9px; font-size: 11px;
                             color: {t.text}; }}
        QToolButton#Scope:hover {{ background: {t.hover}; }}
        QToolButton#Scope:checked {{ background: {t.accent_pill}; color: {t.on_accent}; }}
        #ScopeBar QComboBox {{ font-size: 11px; padding: 1px 6px; min-height: 18px; }}
        #ChipBar {{ background: {t.header}; border-bottom: 1px solid {t.border}; }}
        #ChipBar QLabel {{ color: {t.secondary}; font-size: 11px; }}
        QToolButton#Chip {{ border: none; border-radius: 10px; padding: 2px 10px; font-size: 11px;
                            background: {t.accent_pill}; color: {t.on_accent}; }}
        QToolButton#Chip:hover {{ background: {t.accent}; }}
        QToolButton#Nav[history="true"]::menu-indicator {{ image: none; }}
        QListView, QTreeView {{ background: {t.content_css or t.content}; border: none; outline: 0; }}
        QAbstractItemView[dropActive="true"] {{ border: 2px solid {t.accent}; border-radius: 4px; }}
        QTreeView::item {{ height: 24px; border: none; }}
        QTreeView::item:selected {{ background: {t.accent_pill}; color: {t.on_accent}; }}
        QTreeView::item:selected:!active {{ background: {t.select_inactive}; color: {t.text}; }}
        QHeaderView::section {{ background: {t.content}; color: {t.secondary}; border: none;
                                border-bottom: 1px solid {t.border}; border-right: 1px solid {t.hairline};
                                padding: 4px 8px; font-size: 11px; }}
        QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
        QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
        QScrollBar::handle {{ background: {"rgba(255,255,255,0.28)" if t.dark else "rgba(0,0,0,0.28)"};
                              border-radius: 3px; min-height: 30px; min-width: 30px; }}
        QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
        QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
        QSlider::groove:horizontal {{ height: 3px; background: {t.border}; border-radius: 1px; }}
        QSlider::sub-page:horizontal {{ background: {t.secondary}; border-radius: 1px; }}
        QSlider::handle:horizontal {{ background: {"#D0D0D4" if t.dark else "#FFFFFF"}; border: 1px solid {t.button_border};
                                      width: 12px; height: 12px; margin: -5px 0; border-radius: 6px; }}
        #ActionBar {{ background: {t.header}; border-top: 1px solid {t.border}; }}
        #ActionBar QLabel#Summary {{ color: {t.secondary}; }}
        QPushButton {{ background: {t.button}; border: 1px solid {t.button_border}; border-radius: 6px;
                       padding: 5px 14px; min-height: 18px; }}
        QPushButton:hover {{ background: {t.hover}; }}
        QPushButton:focus {{ border: 2px solid {t.accent}; padding: 4px 13px; }}
        QPushButton:default {{ background: {t.accent}; color: {t.on_accent}; border: 1px solid {t.accent};
                               font-weight: 600; }}
        QPushButton:default:hover {{ background: {t.accent_pill}; }}
        QPushButton:default:focus {{ border: 2px solid {t.text}; }}
        QPushButton:disabled, QPushButton:default:disabled {{ color: {t.tertiary}; background: {t.button};
                                                              border: 1px solid {t.button_border}; font-weight: 400; }}
        QPushButton#Primary {{ background: {t.accent}; color: {t.on_accent}; border: 1px solid {t.accent}; font-weight: 600; }}
        QPushButton#Primary:hover {{ background: {t.accent_pill}; }}
        QPushButton#Primary:disabled {{ background: {t.select_inactive}; border-color: {t.select_inactive};
                                        color: {"#8E8E93" if t.dark else "#FFFFFF"}; }}
        QPushButton#Danger {{ color: {t.red}; }}
        QPushButton#SegLeft, QPushButton#SegRight {{ padding: 4px 18px; }}
        QPushButton#SegLeft {{ border-top-right-radius: 0; border-bottom-right-radius: 0; }}
        QPushButton#SegRight {{ border-top-left-radius: 0; border-bottom-left-radius: 0; border-left: none; }}
        QPushButton#SegLeft:checked, QPushButton#SegRight:checked {{ background: {t.accent}; color: {t.on_accent};
                                                                     border-color: {t.accent}; }}
        #TransferPanel {{ background: {t.panel}; border-top: 1px solid {t.border}; }}
        #TransferTitle {{ font-weight: 600; }}
        #TransferDetail {{ color: {t.secondary}; font-size: 11px; }}
        QProgressBar {{ background: {t.border}; border: none; border-radius: 3px; max-height: 6px; min-height: 6px; }}
        QProgressBar::chunk {{ background: {t.accent}; border-radius: 3px; }}
        QPlainTextEdit {{ background: {t.content}; border: 1px solid {t.border}; border-radius: 6px;
                          font-family: Menlo, "SF Mono", monospace; font-size: 11px; color: {t.secondary}; }}
        #SheetTitle {{ font-size: 15px; font-weight: 700; }}
        #SheetSub {{ color: {t.secondary}; }}
        #SheetRow {{ background: {t.panel}; border: 1px solid {t.border}; border-radius: 8px; }}
        QCheckBox, QRadioButton {{ spacing: 6px; }}
        QCheckBox::indicator, QRadioButton::indicator {{ width: 14px; height: 14px; background: {t.content};
                                                         border: 1px solid {t.secondary}; }}
        QCheckBox::indicator {{ border-radius: 4px; }}
        QRadioButton::indicator {{ border-radius: 8px; }}
        QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {t.accent}; }}
        QCheckBox::indicator:checked, QCheckBox::indicator:indeterminate, QRadioButton::indicator:checked {{
            background: {t.accent}; border-color: {t.accent}; }}
        QCheckBox::indicator:checked {{ image: url("{ui_mark("check", t.on_accent)}"); }}
        QCheckBox::indicator:indeterminate {{ image: url("{ui_mark("dash", t.on_accent)}"); }}
        QRadioButton::indicator:checked {{ image: url("{ui_mark("dot", t.on_accent)}"); }}
        QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{ border-color: {t.tertiary}; }}
        QCheckBox:focus, QRadioButton:focus {{ color: {t.accent_text or t.accent}; }}
        QCheckBox:disabled, QRadioButton:disabled, QLabel:disabled {{ color: {t.tertiary}; }}
        QMenu {{ background: {t.panel}; border: 1px solid {t.border}; border-radius: 8px; padding: 4px; }}
        QMenu::item {{ padding: 4px 18px; border-radius: 4px; }}
        QMenu::item:selected {{ background: {t.accent}; color: {t.on_accent}; }}
        QMenu::item:disabled {{ color: {t.tertiary}; background: transparent; }}
        QMenuBar::item:disabled {{ color: {t.tertiary}; }}
        QMenu::separator {{ height: 1px; background: {t.border}; margin: 4px 6px; }}
        QToolButton#TagChip {{ border: 1px solid {t.button_border}; border-radius: 11px; padding: 3px 10px 3px 7px;
                               background: {t.button}; font-size: 12px; }}
        QToolButton#TagChip:hover {{ background: {t.hover}; }}
        QToolButton#TagChip[state="on"] {{ background: {t.accent}; border-color: {t.accent}; color: {t.on_accent}; }}
        QToolButton#TagChip[state="part"] {{ border: 1px solid {t.accent}; color: {t.accent_text or t.accent}; }}
        QLineEdit#TagField {{ background: {t.content}; border: 1px solid {t.button_border}; border-radius: 7px;
                              padding: 5px 8px; font-size: 13px; }}
        QLineEdit#TagField:focus {{ border-color: {t.accent}; }}
        #TagHint {{ color: {t.secondary}; font-size: 11px; }}
        QScrollArea#TagScroll, QWidget#TagBox {{ background: transparent; border: none; }}
        """


THEME = Theme(False)


_UI_MARKS: dict[tuple[str, str], str] = {}


def ui_mark(kind: str, color: str) -> str:
    """A tick, dash or dot in `color` as a small picture on disk — what a stylesheet needs to draw inside a
    ticked checkbox or radio button (it can colour the box, not draw the mark). Made once per colour."""
    key = (kind, color)
    if key in _UI_MARKS:
        return _UI_MARKS[key]
    folder = Path(tempfile.gettempdir()) / "PhotoBrowserUI"
    path = folder / f"{kind}-{color.lstrip('#')}.png"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        size, dpr = 14, 3
        pm = QPixmap(size * dpr, size * dpr)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(dpr, dpr)
        pen = QPen(QColor(color), 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        if kind == "check":
            p.drawPolyline([QPointF(3.4, 7.4), QPointF(6.0, 10.0), QPointF(10.8, 4.4)])
        elif kind == "dash":
            p.drawLine(QPointF(3.8, 7.0), QPointF(10.2, 7.0))
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(color))
            p.drawEllipse(QPointF(7.0, 7.0), 2.6, 2.6)
        p.end()
        pm.save(str(path))
    except OSError:
        pass
    _UI_MARKS[key] = path.as_posix()
    return _UI_MARKS[key]


def qc(css: str) -> QColor:
    """QColor from a theme colour, including the CSS `rgba(r,g,b,a)` form QColor can't parse."""
    m = re.match(r"rgba\((\d+),\s*(\d+),\s*(\d+),\s*([\d.]+)\)", css)
    if m:
        r, g, b, a = m.groups()
        return QColor(int(r), int(g), int(b), round(float(a) * 255))
    return QColor(css)


def glyph(name: str, color: str | None = None, size: int = 16) -> QIcon:
    """Small crisp line icons drawn with QPainter, so they match on every Mac and in both themes."""
    dpr = 3
    pm = QPixmap(size * dpr, size * dpr)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(dpr)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    c = QColor(color or THEME.text)
    pen = QPen(c, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    s = float(size)
    if name in ("back", "forward"):
        x0, x1 = (s * 0.62, s * 0.38) if name == "back" else (s * 0.38, s * 0.62)
        p.drawPolyline([QPoint(int(x0), int(s * 0.22)), QPoint(int(x1), int(s * 0.5)), QPoint(int(x0), int(s * 0.78))])
    elif name == "grid":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        for gx in (0.15, 0.55):
            for gy in (0.15, 0.55):
                p.drawRoundedRect(QRectF(s * gx, s * gy, s * 0.3, s * 0.3), 1.5, 1.5)
    elif name == "photos":                                 # the iPhone's grid: nine squares a hair apart
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        for gx in (0.12, 0.40, 0.68):
            for gy in (0.12, 0.40, 0.68):
                p.drawRect(QRectF(s * gx, s * gy, s * 0.24, s * 0.24))
    elif name in ("heart", "heart.fill"):                  # Favorites
        if name == "heart.fill":
            p.setBrush(c)
        p.drawPath(heart_path(QRectF(s * 0.12, s * 0.16, s * 0.76, s * 0.7)))
    elif name == "sparkles":                               # To AI — the iPhone's sparkles
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawPath(star_path(QPointF(s * 0.42, s * 0.56), s * 0.34))
        p.drawPath(star_path(QPointF(s * 0.78, s * 0.24), s * 0.17))
    elif name == "swap":                                   # the two sides trade places: ⇄
        for y, (a, b) in ((0.36, (0.2, 0.8)), (0.66, (0.8, 0.2))):
            p.drawLine(QPointF(s * a, s * y), QPointF(s * b, s * y))
            back = 0.16 if b > a else -0.16
            p.drawLine(QPointF(s * b, s * y), QPointF(s * (b - back), s * (y - 0.13)))
            p.drawLine(QPointF(s * b, s * y), QPointF(s * (b - back), s * (y + 0.13)))
    elif name == "split":                                  # two panes side by side
        p.drawRoundedRect(QRectF(s * 0.12, s * 0.2, s * 0.76, s * 0.6), 2, 2)
        p.drawLine(QPoint(int(s * 0.5), int(s * 0.22)), QPoint(int(s * 0.5), int(s * 0.78)))
    elif name == "list":
        for i, gy in enumerate((0.25, 0.5, 0.75)):
            p.drawPoint(QPoint(int(s * 0.18), int(s * gy)))
            p.drawLine(QPoint(int(s * 0.34), int(s * gy)), QPoint(int(s * 0.85), int(s * gy)))
    elif name == "eject":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        path = QPainterPath()
        path.moveTo(s * 0.5, s * 0.18)
        path.lineTo(s * 0.82, s * 0.56)
        path.lineTo(s * 0.18, s * 0.56)
        path.closeSubpath()
        p.drawPath(path)
        p.drawRoundedRect(QRectF(s * 0.18, s * 0.68, s * 0.64, s * 0.12), 1, 1)
    elif name == "plus":
        p.drawLine(QPoint(int(s * 0.5), int(s * 0.2)), QPoint(int(s * 0.5), int(s * 0.8)))
        p.drawLine(QPoint(int(s * 0.2), int(s * 0.5)), QPoint(int(s * 0.8), int(s * 0.5)))
    elif name == "pause":
        p.drawLine(QPoint(int(s * 0.38), int(s * 0.25)), QPoint(int(s * 0.38), int(s * 0.75)))
        p.drawLine(QPoint(int(s * 0.62), int(s * 0.25)), QPoint(int(s * 0.62), int(s * 0.75)))
    elif name == "play":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        path = QPainterPath()
        path.moveTo(s * 0.32, s * 0.22)
        path.lineTo(s * 0.78, s * 0.5)
        path.lineTo(s * 0.32, s * 0.78)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "stop":
        p.drawEllipse(QRectF(s * 0.1, s * 0.1, s * 0.8, s * 0.8))
        p.drawLine(QPoint(int(s * 0.36), int(s * 0.36)), QPoint(int(s * 0.64), int(s * 0.64)))
        p.drawLine(QPoint(int(s * 0.64), int(s * 0.36)), QPoint(int(s * 0.36), int(s * 0.64)))
    elif name in ("ok", "info", "warn", "error"):
        col = QColor({"ok": THEME.green, "info": THEME.accent, "warn": THEME.orange, "error": THEME.red}[name])
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        if name == "warn":
            path = QPainterPath()
            path.moveTo(s * 0.5, s * 0.08)
            path.lineTo(s * 0.95, s * 0.88)
            path.lineTo(s * 0.05, s * 0.88)
            path.closeSubpath()
            p.drawPath(path)
        else:
            p.drawEllipse(QRectF(s * 0.06, s * 0.06, s * 0.88, s * 0.88))
        p.setPen(QPen(QColor("white"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        if name == "ok":
            p.drawPolyline([QPoint(int(s * 0.3), int(s * 0.52)), QPoint(int(s * 0.45), int(s * 0.66)),
                            QPoint(int(s * 0.7), int(s * 0.36))])
        elif name == "info":
            p.drawLine(QPoint(int(s * 0.5), int(s * 0.46)), QPoint(int(s * 0.5), int(s * 0.7)))
            p.drawPoint(QPoint(int(s * 0.5), int(s * 0.3)))
        elif name == "warn":
            p.drawLine(QPoint(int(s * 0.5), int(s * 0.38)), QPoint(int(s * 0.5), int(s * 0.6)))
            p.drawPoint(QPoint(int(s * 0.5), int(s * 0.74)))
        else:
            p.drawLine(QPoint(int(s * 0.36), int(s * 0.36)), QPoint(int(s * 0.64), int(s * 0.64)))
            p.drawLine(QPoint(int(s * 0.64), int(s * 0.36)), QPoint(int(s * 0.36), int(s * 0.64)))
    elif name == "size":                                   # a small and a large square: icon size
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawRoundedRect(QRectF(s * 0.08, s * 0.58, s * 0.28, s * 0.28), 1.5, 1.5)
        p.drawRoundedRect(QRectF(s * 0.44, s * 0.14, s * 0.48, s * 0.72), 2, 2)
    elif name == "spacing":                                # two squares and the gap between them
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawRoundedRect(QRectF(s * 0.08, s * 0.28, s * 0.3, s * 0.44), 1.5, 1.5)
        p.drawRoundedRect(QRectF(s * 0.62, s * 0.28, s * 0.3, s * 0.44), 1.5, 1.5)
        p.setPen(QPen(c, 1.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawLine(QPoint(int(s * 0.42), int(s * 0.5)), QPoint(int(s * 0.58), int(s * 0.5)))
    elif name == "sort":                                   # three lines, shortest at the bottom
        for gy, w in ((0.25, 0.7), (0.5, 0.5), (0.75, 0.3)):
            p.drawLine(QPoint(int(s * 0.15), int(s * gy)), QPoint(int(s * (0.15 + w)), int(s * gy)))
    elif name == "search":                                 # a magnifier
        p.drawEllipse(QRectF(s * 0.12, s * 0.12, s * 0.52, s * 0.52))
        p.drawLine(QPoint(int(s * 0.58), int(s * 0.58)), QPoint(int(s * 0.88), int(s * 0.88)))
    elif name == "film":
        p.setPen(QPen(c, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawRoundedRect(QRectF(s * 0.1, s * 0.2, s * 0.8, s * 0.6), 2, 2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        for gy in (0.28, 0.46, 0.64):                      # the strip's sprocket holes
            p.drawRect(QRectF(s * 0.16, s * gy, s * 0.09, s * 0.09))
            p.drawRect(QRectF(s * 0.75, s * gy, s * 0.09, s * 0.09))
        path = QPainterPath()
        path.moveTo(s * 0.42, s * 0.36)
        path.lineTo(s * 0.62, s * 0.5)
        path.lineTo(s * 0.42, s * 0.64)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "funnel":                                 # a filter
        path = QPainterPath()
        path.moveTo(s * 0.12, s * 0.18)
        path.lineTo(s * 0.88, s * 0.18)
        path.lineTo(s * 0.58, s * 0.52)
        path.lineTo(s * 0.58, s * 0.82)
        path.lineTo(s * 0.42, s * 0.74)
        path.lineTo(s * 0.42, s * 0.52)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "trash":                                  # a bin with its lid
        p.drawLine(QPoint(int(s * 0.14), int(s * 0.26)), QPoint(int(s * 0.86), int(s * 0.26)))
        p.drawLine(QPoint(int(s * 0.38), int(s * 0.26)), QPoint(int(s * 0.38), int(s * 0.16)))
        p.drawLine(QPoint(int(s * 0.38), int(s * 0.16)), QPoint(int(s * 0.62), int(s * 0.16)))
        p.drawLine(QPoint(int(s * 0.62), int(s * 0.16)), QPoint(int(s * 0.62), int(s * 0.26)))
        p.drawPolyline([QPoint(int(s * 0.22), int(s * 0.26)), QPoint(int(s * 0.28), int(s * 0.86)),
                        QPoint(int(s * 0.72), int(s * 0.86)), QPoint(int(s * 0.78), int(s * 0.26))])
        p.drawLine(QPoint(int(s * 0.42), int(s * 0.4)), QPoint(int(s * 0.44), int(s * 0.72)))
        p.drawLine(QPoint(int(s * 0.58), int(s * 0.4)), QPoint(int(s * 0.56), int(s * 0.72)))
    elif name == "pin":                                    # a map pin: a drop with a hole
        path = QPainterPath()
        path.moveTo(s * 0.5, s * 0.9)
        path.cubicTo(s * 0.18, s * 0.56, s * 0.2, s * 0.14, s * 0.5, s * 0.14)
        path.cubicTo(s * 0.8, s * 0.14, s * 0.82, s * 0.56, s * 0.5, s * 0.9)
        p.drawPath(path)
        p.drawEllipse(QPointF(s * 0.5, s * 0.4), s * 0.1, s * 0.1)
    elif name == "eye":                                    # an eye, struck through: hidden from the app
        path = QPainterPath()
        path.moveTo(s * 0.1, s * 0.5)
        path.quadTo(s * 0.5, s * 0.1, s * 0.9, s * 0.5)
        path.quadTo(s * 0.5, s * 0.9, s * 0.1, s * 0.5)
        p.drawPath(path)
        p.drawEllipse(QPointF(s * 0.5, s * 0.5), s * 0.12, s * 0.12)
        p.drawLine(QPointF(s * 0.18, s * 0.82), QPointF(s * 0.82, s * 0.18))
    elif name == "person":                                 # head and shoulders
        p.drawEllipse(QPointF(s * 0.5, s * 0.34), s * 0.17, s * 0.17)
        path = QPainterPath()
        path.moveTo(s * 0.17, s * 0.86)
        path.cubicTo(s * 0.2, s * 0.56, s * 0.8, s * 0.56, s * 0.83, s * 0.86)
        p.drawPath(path)
    elif name == "tag":                                    # a luggage tag, pointing left, with its hole
        path = QPainterPath()
        path.moveTo(s * 0.08, s * 0.5)
        path.lineTo(s * 0.36, s * 0.2)
        path.lineTo(s * 0.88, s * 0.2)
        path.lineTo(s * 0.88, s * 0.8)
        path.lineTo(s * 0.36, s * 0.8)
        path.closeSubpath()
        p.drawPath(path)
        p.drawEllipse(QRectF(s * 0.33, s * 0.43, s * 0.14, s * 0.14))
    elif name == "arrow":
        p.setPen(QPen(c, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawLine(QPoint(int(s * 0.15), int(s * 0.5)), QPoint(int(s * 0.82), int(s * 0.5)))
        p.drawPolyline([QPoint(int(s * 0.58), int(s * 0.26)), QPoint(int(s * 0.84), int(s * 0.5)),
                        QPoint(int(s * 0.58), int(s * 0.74))])
    p.end()
    return QIcon(pm)


# ============================================================================ helpers


def mounts() -> dict[str, str]:
    """mount point → filesystem type (exfat, apfs, msdos…)."""
    out: dict[str, str] = {}
    try:
        if IS_MAC:
            text = subprocess.run(["mount"], capture_output=True, text=True, timeout=5).stdout
            for line in text.splitlines():
                m = re.match(r"^.+? on (.+) \(([^,)]+)", line)
                if m:
                    out[m.group(1)] = m.group(2)
        else:
            with open("/proc/mounts", encoding="utf-8") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 3:
                        out[parts[1].replace("\\040", " ")] = parts[2]
    except Exception:  # noqa: BLE001
        pass
    return out


FS_NAMES = {"exfat": "exFAT", "msdos": "FAT32", "vfat": "FAT32", "apfs": "APFS", "hfs": "Mac OS Extended",
            "ntfs": "NTFS", "tmpfs": "tmpfs", "ext4": "ext4", "smbfs": "SMB"}


def volume_name(path: Path) -> str:
    root = engine.volume_root(path)
    if str(root) == "/":
        return boot_volume_name()
    return root.name


def boot_volume_name() -> str:
    try:
        for name in os.listdir(VOLUMES):
            if os.path.realpath(VOLUMES / name) == "/":
                return name
    except OSError:
        pass
    return "Macintosh HD" if IS_MAC else "Computer"


RECENT_FOLDERS = 15


def recent_folders() -> list[str]:
    """The folders opened lately, latest first (Go ▸ Recent Folders) — the ones that are still there."""
    kept = app_identity.settings().value("recent/folders") or []
    if isinstance(kept, str):
        kept = [kept]
    return [p for p in kept if isinstance(p, str) and os.path.isdir(p)]


def note_recent_folder(path: str) -> None:
    s = app_identity.settings()
    kept = s.value("recent/folders") or []
    if isinstance(kept, str):
        kept = [kept]
    kept = [path] + [p for p in kept if isinstance(p, str) and p != path]
    s.setValue("recent/folders", kept[:RECENT_FOLDERS])


def clear_recent_folders() -> None:
    app_identity.settings().setValue("recent/folders", [])


def recent_folder_names(paths: list[str]) -> list[str]:
    """What to call each in a menu: its name — with the folder it's in when two share a name."""
    names = [os.path.basename(p.rstrip(os.sep)) or p for p in paths]
    return [n if names.count(n) == 1 else f"{n} — {os.path.basename(os.path.dirname(p.rstrip(os.sep))) or os.sep}"
            for n, p in zip(names, paths)]


def external_volumes() -> list[Path]:
    out = []
    try:
        for name in sorted(os.listdir(VOLUMES), key=str.lower):
            p = VOLUMES / name
            if name.startswith(".") or os.path.realpath(p) == "/" or not p.is_dir():
                continue
            if name.startswith("com.apple.") or name == "Recovery":
                continue
            out.append(p)
    except OSError:
        pass
    return out


def is_external(path: Path) -> bool:
    root = engine.volume_root(path)
    return str(root) != "/" and str(root).startswith(str(VOLUMES) + os.sep)


NAME_SCALE = 0.95       # a Photo Grid folder's name, against the tiles' other words (the owner: "5 % smaller")
NAME_LINES = 3          # …wrapped onto at most this many lines


def wrapped(fm: QFontMetrics, text: str, width: int, most: int = 3) -> list[str]:
    """`text` broken into lines no wider than `width` — between words where it can, inside a word too long for a
    line — at most `most` lines, the last one ending in "…" when the rest still doesn't fit."""
    if fm.horizontalAdvance(text) <= width:
        return [text]
    lines: list[str] = []
    rest = text
    while rest and len(lines) < most - 1:
        if fm.horizontalAdvance(rest) <= width:
            break
        lo, hi = 1, len(rest)
        while lo < hi:                                  # the most of `rest` that fits
            mid = (lo + hi + 1) // 2
            if fm.horizontalAdvance(rest[:mid]) <= width:
                lo = mid
            else:
                hi = mid - 1
        cut = lo
        for i in range(lo, max(lo // 3, 1), -1):        # back to a natural break, if there's one near
            if rest[i - 1] in " _-.,/":
                cut = i
                break
        lines.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    if rest:
        lines.append(fm.elidedText(rest, Qt.TextElideMode.ElideRight, width))
    return lines


def two_lines(fm: QFontMetrics, text: str, width: int) -> list[str]:
    """Finder-style name: up to two lines, broken at a natural spot, the rest elided in the middle."""
    if fm.horizontalAdvance(text) <= width:
        return [text]
    lo, hi = 1, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if fm.horizontalAdvance(text[:mid]) <= width:
            lo = mid
        else:
            hi = mid - 1
    cut = lo
    for i in range(lo, max(lo // 2, 1), -1):
        if text[i - 1] in " _-.":
            cut = i
            break
    first, rest = text[:cut], text[cut:]
    return [first.rstrip(), fm.elidedText(rest, Qt.TextElideMode.ElideMiddle, width)]


def kind_of(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    return "image" if ext in IMAGE_EXT else "video" if ext in VIDEO_EXT else "other"


# ============================================================================ tags


TAG_COLORS = ["#FF453A", "#FF9F0A", "#FFCC00", "#32D74B", "#0A84FF", "#BF5AF2", "#FF6482", "#64D2FF", "#AC8E68"]
_TAG_DOTS: dict[str, QIcon] = {}


def tag_color(name: str) -> str:
    """A tag's colour — the same every time for the same tag (any case), like Finder's."""
    return TAG_COLORS[zlib.crc32(shared_tags.fold(name).encode("utf-8")) % len(TAG_COLORS)]


def tag_dot(name: str, size: int = 12) -> QIcon:
    color = tag_color(name)
    key = f"{color}/{size}"
    if key not in _TAG_DOTS:
        dpr = 3
        pm = QPixmap(size * dpr, size * dpr)
        pm.fill(Qt.GlobalColor.transparent)
        pm.setDevicePixelRatio(dpr)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        p.drawEllipse(QRectF(size * 0.12, size * 0.12, size * 0.76, size * 0.76))
        p.end()
        _TAG_DOTS[key] = QIcon(pm)
    return _TAG_DOTS[key]


class _TagEvents(QObject):
    changed = Signal()              # a tag was added or removed somewhere: views repaint, the sidebar recounts
    scores = Signal()               # SimpCity reaction scores were written: a view sorted by them re-sorts


_TAGS: shared_tags.TagStore | None = None
_TAG_EVENTS: _TagEvents | None = None


def tagged_by_hand(paths, tags) -> None:
    """The person put these tags on these items themselves. If a photo among them was remembered as *not* the
    person a tag names (refusals.py), that is taken back: the later word wins. Costs nothing unless something is
    remembered for one of the tags."""
    try:
        import refusals
        want = {refusals.fold(t) for t in tags}
        by_store: dict[str, tuple] = {}
        for p in paths:
            st = refusals.store_for(p)
            by_store.setdefault(str(st.file), (st, []))[1].append(p)
        for st, mine in by_store.values():
            whos = [who for who, theirs in st.tags_refused().items() if want & set(theirs)]
            if not whos:
                continue
            keys = [k for k in (refusals.picture_key(p) for p in mine if os.path.isfile(p)) if k]
            for who in whos:
                st.allow(who, keys)
    except Exception:  # noqa: BLE001 — remembering less never fails a tag
        pass


def tag_store() -> shared_tags.TagStore:
    """The tags on this Mac and every connected drive (one store for the whole app)."""
    global _TAGS
    if _TAGS is None:
        _TAGS = shared_tags.TagStore(is_drive=lambda p: is_external(Path(p)), volumes=external_volumes)
    return _TAGS


def tag_events() -> _TagEvents:
    global _TAG_EVENTS
    if _TAG_EVENTS is None:
        _TAG_EVENTS = _TagEvents()
    return _TAG_EVENTS


def tags_changed() -> None:
    tag_events().changed.emit()


_SIMPCITY_WINDOWS: list = []
_VIEWERS: list = []                   # open viewers and frame exports (kept alive while shown)


def simpcity_scores_folder(folder: str) -> str | None:
    """The SimpCity download folder a right-click on `folder` gets reaction scores for: the folder itself
    when it holds a SimpCity record, or its "simpcity" folder when that does — else None (no menu line)."""
    for cand in (folder, os.path.join(folder, "simpcity")):
        if os.path.isfile(os.path.join(cand, ".simpcity.json")):
            return cand
    return None


def open_simpcity(folder: str, parent: QWidget | None = None, scores_only: bool = False,
                  thread: str | None = None) -> None:
    """Right-click a person's folder ▸ "Download from SimpCity…": the downloader window
    (simpcity_downloader.py). From inside the person's "simpcity" folder, the person is the folder above.
    `scores_only`: ▸ "Get Reaction Scores and Tags…" — the same window reading the folder's threads again for the
    posts' reaction scores alone. `thread`: the address to open with (from SimpCity Threads…)."""
    try:
        import simpcity_downloader
    except ModuleNotFoundError:
        QMessageBox.information(parent, "SimpCity", "The SimpCity downloader needs Qt WebEngine (part of PySide6).\n"
                                "Run mac/run.sh once to set it up, then try again.")
        return
    import simpcity
    person = os.path.dirname(folder) if os.path.basename(folder).lower() == simpcity.FOLDER else folder
    win = simpcity_downloader.SimpCityWindow(person, thread=thread, tags=tag_store(), scores_only=scores_only)
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    win.finished.connect(lambda _folder, files: files and tags_changed())
    win.finished.connect(lambda folder, _files: (simpcity.forget_scores(folder), tag_events().scores.emit()))
    win.destroyed.connect(lambda _=None, w=win: _SIMPCITY_WINDOWS.remove(w) if w in _SIMPCITY_WINDOWS else None)
    _SIMPCITY_WINDOWS.append(win)
    win.show()


_LINK_WINDOWS: list = []


def open_link_download(folder: str, parent: QWidget | None = None) -> None:
    """Download ▸ "Download from a Link…": any link — bunkr, gofile, pixeldrain, cyberdrop, filester, fileditch,
    turbo, goonbox, pixhost, a file, any page — looked at, its files listed and the ticked ones downloaded into
    `folder` under their own names, byte for byte, optionally dated (link_download_window.py)."""
    if not folder or not os.path.isdir(folder):
        return
    try:
        import link_download_window
    except ModuleNotFoundError:
        QMessageBox.information(parent, "Download from a Link", "The downloader needs Qt WebEngine (part of PySide6).\n"
                                "Run mac/run.sh once to set it up, then try again.")
        return
    win = link_download_window.LinkWindow(folder, tags=tag_store())
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    win.finished.connect(lambda _folder, files: files and tags_changed())
    win.destroyed.connect(lambda _=None, w=win: _LINK_WINDOWS.remove(w) if w in _LINK_WINDOWS else None)
    _LINK_WINDOWS.append(win)
    win.show()


_SOCIAL_WINDOWS: list = []
_PASSES_WINDOWS: list = []
_FANFIX_WINDOWS: list = []


def passes_label(folder: str) -> str:
    """Menu label for the Passes downloader entry on a folder."""
    try:
        import passes_downloader
        return passes_downloader.passes_label(folder)
    except ModuleNotFoundError:
        return "Download Passes…"


def open_passes(folder: str, parent=None) -> None:
    """Right-click a folder ▸ "Download Passes…": the downloader window."""
    try:
        import passes_downloader
    except ModuleNotFoundError:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.information(parent, "Passes",
                                "The downloader needs Qt WebEngine (part of PySide6).\n"
                                "Run mac/run.sh once to set it up, then try again.")
        return
    win = passes_downloader.PassesWindow(folder, tags=tag_store())
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    win.finished.connect(lambda _folder, files: files and tags_changed())
    win.destroyed.connect(
        lambda _=None, w=win: _PASSES_WINDOWS.remove(w) if w in _PASSES_WINDOWS else None)
    _PASSES_WINDOWS.append(win)
    win.show()


def fanfix_label(folder: str) -> str:
    """Menu label for the Fanfix downloader on a folder: "Get New Fanfix Posts" when it's a creator's already."""
    return "Get New Fanfix Posts" if os.path.isfile(os.path.join(folder, ".fanfix.json")) else "Download from Fanfix…"


def open_fanfix(folder: str, parent=None) -> None:
    """Right-click a folder ▸ "Download from Fanfix…": the downloader window (fanfix_downloader.py) — the person's
    own purchased content from creators on Fanfix, into a folder for each creator."""
    try:
        import fanfix_downloader
    except ModuleNotFoundError:
        QMessageBox.information(parent, "Fanfix", "The downloader needs Qt WebEngine (part of PySide6).\n"
                                "Run mac/run.sh once to set it up, then try again.")
        return
    win = fanfix_downloader.FanfixWindow(folder, tags=tag_store())
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    win.finished.connect(lambda _folder, files: files and tags_changed())
    win.destroyed.connect(lambda _=None, w=win: _FANFIX_WINDOWS.remove(w) if w in _FANFIX_WINDOWS else None)
    _FANFIX_WINDOWS.append(win)
    win.show()


def social_label(folder: str, kind: str) -> str:
    """The menu line: "Get New Instagram Posts" on a folder that's already a profile's, else "Download …"."""
    name = "Instagram" if kind == "instagram" else "Facebook"
    record = os.path.join(folder, ".instagram.json" if kind == "instagram" else ".facebook.json")
    return f"Get New {name} Posts" if os.path.isfile(record) else f"Download {name} Profile…"


def open_social(kind: str, folder: str, parent: QWidget | None = None) -> None:
    """Right-click a folder ▸ "Download Instagram Profile…" / "Download Facebook Profile…": the downloader
    window (social_downloader.py). The profile gets its own folder inside this one — or this folder, when
    it already is that profile's (then the menu says "Get New … Posts")."""
    try:
        import social_downloader
    except ModuleNotFoundError:
        QMessageBox.information(parent, "Instagram" if kind == "instagram" else "Facebook",
                                "The downloader needs Qt WebEngine (part of PySide6).\n"
                                "Run mac/run.sh once to set it up, then try again.")
        return
    win = social_downloader.SocialWindow(kind, folder, tags=tag_store())
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    win.finished.connect(lambda _folder, files: files and tags_changed())
    win.destroyed.connect(lambda _=None, w=win: _SOCIAL_WINDOWS.remove(w) if w in _SOCIAL_WINDOWS else None)
    _SOCIAL_WINDOWS.append(win)
    win.show()


_TIKTOK_WINDOWS: list = []
_DEPOP_WINDOWS: list = []
_CLEANUPS: list = []                 # Clean Ups under way (cleanup_window.CleanupRun)


def app_windows() -> list[QWidget]:
    """Every window of Photo Browser for Mac that's on screen (not minimized): the main one, viewers, the AI and
    downloader windows, dialogs — not menus, tooltips or other pop-ups."""
    out = []
    for w in QApplication.topLevelWidgets():
        try:
            if not (w.isWindow() and w.isVisible()) or w.isMinimized():
                continue
            kind = w.windowType()
        except RuntimeError:                              # deleted under us
            continue
        if kind in (Qt.WindowType.Popup, Qt.WindowType.ToolTip, Qt.WindowType.SplashScreen, Qt.WindowType.Desktop):
            continue
        out.append(w)
    return out


_RAISED_AT = 0.0


def raise_all_windows() -> int:
    """Brings every Photo Browser for Mac window in front of other apps' windows, the one in use last so it stays on top
    and keeps the keyboard. Returns how many came forward."""
    global _RAISED_AT
    _RAISED_AT = time.monotonic()
    wins = app_windows()
    active = QApplication.activeWindow()
    main = [w for w in wins if isinstance(w, MainWindow)]
    order = main + [w for w in wins if w not in main and w is not active]
    if active in wins and active not in order:
        order.append(active)
    elif active in main and len(order) > 1:               # the main window was in use: it goes on top
        order.remove(active)
        order.append(active)
    for w in order:
        try:
            w.raise_()
        except RuntimeError:
            pass
    if order:
        try:
            order[-1].activateWindow()
        except RuntimeError:
            pass
    return len(order)


def _pointer_on_a_window() -> bool:
    """Whether the pointer is over one of our windows, away from the screen's edge — i.e. Photo Browser for Mac was just
    brought forward by a click *on a window* (then only that window should come forward, as on any Mac app),
    not by its Dock icon or ⌘-Tab."""
    pos = QCursor.pos()
    screen = QApplication.screenAt(pos)
    if screen is not None:
        if not screen.availableGeometry().adjusted(6, 6, -6, -6).contains(pos):
            return False                                  # on the Dock or the menu bar, or at an edge (a hidden Dock)
    return any(w.frameGeometry().contains(pos) for w in app_windows())


_APP_STATE = None                 # the application state last reported (Qt.ApplicationState)


def on_app_state(state) -> None:
    """The app's state changed — or was reported again. Two different things arrive here as "active":

    - **The app was already in front and "active" comes again.** Qt sends that only for a *reopen* — a click on
      the Dock icon (or the app opened again from Finder) — never for a click on a window. That is exactly when
      a viewer, Edit with AI or a downloader can still be behind another app's windows (a click on one window
      brings only that one forward), and macOS itself does nothing more for an app that's already active. So:
      every window comes forward. No guessing from where the pointer is — with a hidden or magnified Dock its
      icons sit over our own windows, which is how this used to be mistaken for a click on a window.
    - **The app became active from behind.** A Dock click or ⌘-Tab (macOS brings the windows itself; we make
      sure), or a click on one of our windows — then only that window should come forward, so it's left alone
      when the pointer is on one of them."""
    global _APP_STATE
    was, _APP_STATE = _APP_STATE, state
    if state != Qt.ApplicationState.ApplicationActive:
        return
    if time.monotonic() - _RAISED_AT < 0.4 or QApplication.activePopupWidget() is not None:
        return
    if was == Qt.ApplicationState.ApplicationActive:      # a reopen: the Dock icon, clicked with the app in front
        QTimer.singleShot(0, raise_all_windows)
        return
    QTimer.singleShot(0, lambda: None if _pointer_on_a_window() else raise_all_windows())


def open_clone(start: str = "", parent: QWidget | None = None) -> None:
    """File ▸ Clone Drive to a New SSD…: the whole library copied to a new drive, every file checked, dates,
    attributes and the apps' hidden records kept, and the two drives compared afterwards (clone_window.py)."""
    import clone_window
    root = str(engine.volume_root(Path(start))) if start and os.path.exists(start) else ""
    if root in ("/", ""):
        root = ""
    win = clone_window.CloneWindow(parent, external_volumes, root)
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    win.setModal(False)
    win.show()


def tiktok_label(folder: str) -> str:
    """The menu line: "Get New TikTok Videos" on a TikTok profile's folder (or a folder holding one)."""
    try:
        import tiktok
        return tiktok.menu_label(folder)
    except Exception:  # noqa: BLE001 — a folder that can't be read still gets its menu
        return "Download TikTok Profile…"


def open_tiktok(folder: str, parent: QWidget | None = None) -> None:
    """Right-click a folder ▸ Download ▸ "Download TikTok Profile…" / "Get New TikTok Videos": the downloader
    window (tiktok_downloader.py) — the iPhone app's TikTok downloader, into the same `@handle` folder and
    file names, with every video's like count read again on each run."""
    import tiktok
    import tiktok_downloader
    win = tiktok_downloader.TikTokWindow(folder, tags=tag_store())
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    win.finished.connect(lambda dest, files: (tiktok.forget_likes(dest), files and tags_changed(),
                                              tag_events().scores.emit()))
    win.destroyed.connect(lambda _=None, w=win: _TIKTOK_WINDOWS.remove(w) if w in _TIKTOK_WINDOWS else None)
    _TIKTOK_WINDOWS.append(win)
    win.show()


def depop_label(folder: str) -> str:
    """The menu line: "Get More from <shop> on Depop…" on a folder a shop's photos were downloaded into."""
    try:
        import depop
        shop = depop.shop_of_folder(folder)
        return f"Get More from {shop} on Depop…" if shop else "Download from Depop…"
    except Exception:  # noqa: BLE001 — a folder that can't be read still gets its menu
        return "Download from Depop…"


def open_depop(folder: str, parent: QWidget | None = None) -> None:
    """Right-click a folder ▸ Download ▸ "Download from Depop…": a Depop shop in a browser, every photo of its
    listings to pick from, and the ones picked downloaded at their largest — upscaled 2× too, if asked
    (depop_downloader.py)."""
    try:
        import depop_downloader
    except ImportError as e:
        QMessageBox.information(parent, "Download from Depop", f"This needs Qt WebEngine, which isn't installed here ({e}). "
                                f"Quit {app_identity.APP_NAME} and open “{app_identity.APP_NAME}.command” again — it "
                                "installs it.")
        return
    win = depop_downloader.DepopWindow(folder, tags=tag_store())
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    win.finished.connect(lambda _dest, files: files and tags_changed())
    win.destroyed.connect(lambda _=None, w=win: _DEPOP_WINDOWS.remove(w) if w in _DEPOP_WINDOWS else None)
    _DEPOP_WINDOWS.append(win)
    win.show()


_THREADS_WINDOWS: list = []


def threads_label(folder: str) -> str:
    """The menu line: "Get New Threads Posts from @handle…" on a folder a profile was downloaded into."""
    try:
        import threads
        handle = threads.handle_of_folder(folder)
        return f"Get New Threads Posts from @{handle}…" if handle else "Download Threads Profile…"
    except Exception:  # noqa: BLE001 — a folder that can't be read still gets its menu
        return "Download Threads Profile…"


def open_threads(folder: str, parent: QWidget | None = None) -> None:
    """Right-click a folder ▸ Download ▸ "Download Threads Profile…": a Threads profile in a browser the person signs
    in to, its tabs gone through and every photo and video it posted downloaded (threads_downloader.py)."""
    try:
        import threads_downloader
    except ImportError as e:
        QMessageBox.information(parent, "Download Threads Profile", f"This needs Qt WebEngine, which isn't installed here ({e}). "
                                f"Quit {app_identity.APP_NAME} and open “{app_identity.APP_NAME}.command” again — it "
                                "installs it.")
        return
    win = threads_downloader.ThreadsWindow(folder, tags=tag_store())
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    win.finished.connect(lambda _dest, files: files and tags_changed())
    win.destroyed.connect(lambda _=None, w=win: _THREADS_WINDOWS.remove(w) if w in _THREADS_WINDOWS else None)
    _THREADS_WINDOWS.append(win)
    win.show()


_WEAREHAIRY_WINDOWS: list = []


def open_wearehairy(folder: str, parent: QWidget | None = None) -> None:
    """Right-click a folder ▸ Download ▸ "Download from WeAreHairy…": the site in a browser you sign in to, a
    model's photo sets and movies listed beside it, and the ones asked for downloaded into this folder —
    `<Model>/<Set Title>/…`, at the largest size offered (wearehairy_downloader.py)."""
    try:
        import wearehairy_downloader
    except ImportError as e:
        QMessageBox.information(parent, "Download from WeAreHairy", f"This needs Qt WebEngine, which isn't installed here ({e}). "
                                f"Quit {app_identity.APP_NAME} and open “{app_identity.APP_NAME}.command” again — it "
                                "installs it.")
        return
    for w in _WEAREHAIRY_WINDOWS:
        if w.folder == folder:
            w.raise_()
            w.activateWindow()
            return
    win = wearehairy_downloader.WeAreHairyWindow(folder, tags=tag_store())
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    win.finished.connect(lambda _dest, files: files and tags_changed())
    win.destroyed.connect(lambda _=None, w=win: _WEAREHAIRY_WINDOWS.remove(w) if w in _WEAREHAIRY_WINDOWS else None)
    _WEAREHAIRY_WINDOWS.append(win)
    win.show()


_HOTWIFERIO_WINDOWS: list = []


def open_hotwiferio(folder: str, parent: QWidget | None = None) -> None:
    """Right-click a folder ▸ Download ▸ "Download from HotWifeRio…": the site in a browser (its members' area's
    username-and-password box answered by the app, the login kept in the Keychain if asked), the updates the page
    lists beside it, and the ones asked for downloaded into this folder — the best video, the photo zips unpacked,
    with post date, caption and tags (hotwiferio_downloader.py)."""
    try:
        import hotwiferio_downloader
    except ImportError as e:
        QMessageBox.information(parent, "Download from HotWifeRio", f"This needs Qt WebEngine, which isn't installed here ({e}). "
                                f"Quit {app_identity.APP_NAME} and open “{app_identity.APP_NAME}.command” again — it "
                                "installs it.")
        return
    for w in _HOTWIFERIO_WINDOWS:
        if w.folder == folder:
            w.raise_()
            w.activateWindow()
            return
    def trash(paths: list[str], line: str) -> list[str]:
        """Blog pictures an earlier version took that weren't the post's (`HotWifeRioWindow.remove_extras`, agreed
        to there): to the Trash through the pane, so they come back with Undo."""
        pane = getattr(parent, "active_pane", None)        # (a property of the main window)
        if pane is not None:
            return pane._trash_now(paths, line=line)
        return [p for p in paths if MainWindow.trash_to(Path(p)) is not None]
    win = hotwiferio_downloader.HotWifeRioWindow(folder, tags=tag_store(), trash=trash)
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    win.finished.connect(lambda _dest, files: files and tags_changed())
    win.covered.connect(lambda _folder: covers_changed())
    win.destroyed.connect(lambda _=None, w=win: _HOTWIFERIO_WINDOWS.remove(w) if w in _HOTWIFERIO_WINDOWS else None)
    _HOTWIFERIO_WINDOWS.append(win)
    win.show()


_GALLERY_WINDOWS: dict[str, list] = {}           # a gallery collection's key → its window (one at a time)


def open_nebraska_volleyball(near: str | None = None, parent: QWidget | None = None) -> None:
    """Download ▸ "Download Nebraska Volleyball Photos…": every gallery on the list that ships with the app
    (nebraska_volleyball_galleries.json — Nebraska Athletics' own, opponents', the university archive, media
    albums) gone through, and each photo put at its highest resolution into the one `Nebraska Volleyball` folder —
    at the top of the drive `near` is on — tagged "volleyball" (nebraska_volleyball_window.py)."""
    import nebraska_volleyball as nv
    open_gallery_collection(nv.NEBRASKA, near, parent)


def open_caitlin_clark(near: str | None = None, parent: QWidget | None = None) -> None:
    """Download ▸ "Download Caitlin Clark Photos…": the same engine and window over caitlin_clark_galleries.json —
    only galleries whose captions name her and whose photos of her measure 1920 px or more: Iowa Athletics' from her
    four seasons, Hawk Central's and SI's, the Indiana Fever's (2024 on), Team USA's and off-the-court events — into
    `Caitlin Clark` at the top of the drive, tagged "caitlin clark"."""
    import nebraska_volleyball as nv
    open_gallery_collection(nv.CLARK, near, parent)


def open_gallery_collection(coll, near: str | None, parent: QWidget | None) -> None:
    try:
        _open_gallery_collection(coll, near, parent)
    except Exception as e:  # noqa: BLE001 — a menu command that fails must say so, not do nothing
        QMessageBox.warning(parent, f"{coll.title} Photos", f"The window couldn't be opened: {type(e).__name__}: {e}")


def _open_gallery_collection(coll, near: str | None, parent: QWidget | None) -> None:
    import nebraska_volleyball as nv
    import nebraska_volleyball_window
    windows = _GALLERY_WINDOWS.setdefault(coll.key, [])
    for w in windows:
        w.raise_()
        w.activateWindow()
        return
    settings = app_identity.settings()
    folder = nv.home(near, str(settings.value(f"{coll.key}/folder") or ""), name=coll.folder)
    if not folder:
        QMessageBox.information(parent, f"{coll.title} Photos",
                                "Open the drive (or a folder) the photos should go to first — they're kept in "
                                f"“{coll.folder}” at the top of it.")
        return
    win = nebraska_volleyball_window.NebraskaVolleyballWindow(folder, tags=tag_store(), coll=coll)
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    win.finished.connect(lambda _dest, files: files and (tags_changed(), sizer().clear()))
    win.destroyed.connect(lambda _=None, w=win: windows.remove(w) if w in windows else None)
    windows.append(win)
    win.show()


_GDRIVE_WINDOWS: list = []


def open_gdrive(folder: str, parent: QWidget | None = None) -> None:
    """Right-click a folder ▸ Download ▸ "Download from Google Drive…": files and whole folders picked in the
    person's Drive (or pasted as links), downloaded into `folder` byte for byte with Drive's dates on them
    (gdrive_window.py; gdrive.py). The sign-in is Google's own, in the Mac's browser."""
    import gdrive_window
    win = gdrive_window.DriveWindow(folder)
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

    def arrived(dest: str, files: list) -> None:
        pane = getattr(parent, "active_pane", None)
        if files and pane is not None:
            n = len(files)
            pane.note(f"{n} file{'s' if n != 1 else ''} from Google Drive in “{os.path.basename(dest.rstrip(os.sep))}”.",
                      "Show", lambda: pane.go(dest))
    win.finished.connect(arrived)
    win.destroyed.connect(lambda _=None, w=win: _GDRIVE_WINDOWS.remove(w) if w in _GDRIVE_WINDOWS else None)
    _GDRIVE_WINDOWS.append(win)
    win.show()


def heart_path(r: QRectF) -> QPainterPath:
    """A heart filling `r`."""
    x, y, w, h = r.x(), r.y(), r.width(), r.height()
    path = QPainterPath()
    path.moveTo(x + w * 0.5, y + h)
    path.cubicTo(x + w * 0.08, y + h * 0.66, x - w * 0.02, y + h * 0.32, x + w * 0.2, y + h * 0.1)
    path.cubicTo(x + w * 0.34, y - h * 0.02, x + w * 0.48, y + h * 0.06, x + w * 0.5, y + h * 0.2)
    path.cubicTo(x + w * 0.52, y + h * 0.06, x + w * 0.66, y - h * 0.02, x + w * 0.8, y + h * 0.1)
    path.cubicTo(x + w * 1.02, y + h * 0.32, x + w * 0.92, y + h * 0.66, x + w * 0.5, y + h)
    path.closeSubpath()
    return path


def star_path(c: QPointF, r: float) -> QPainterPath:
    """A four-pointed sparkle centred on `c`."""
    path = QPainterPath()
    k = r * 0.22
    path.moveTo(c.x(), c.y() - r)
    path.quadTo(c.x() + k, c.y() - k, c.x() + r, c.y())
    path.quadTo(c.x() + k, c.y() + k, c.x(), c.y() + r)
    path.quadTo(c.x() - k, c.y() + k, c.x() - r, c.y())
    path.quadTo(c.x() - k, c.y() - k, c.x(), c.y() - r)
    path.closeSubpath()
    return path


def labels_of(path: str) -> list[str]:
    """The item's Favorites / To AI labels (the iPhone app's, shared through the drive's tag file)."""
    return tag_store().labels(path, fresh=False)


TO_DELETE_TAG = "to-delete"          # "To Delete" (beside Favorite) is this tag — nothing is deleted by it (= media_viewer's)
TO_DELETE_RED = "#FF453A"


LIVE: "live_photo.Index | None" = None           # which photos are Live Photos, a folder at a time (live_photo.py)


def live_index() -> "live_photo.Index":
    global LIVE
    if LIVE is None:
        try:
            import facts_store
            LIVE = live_photo.Index(facts_store.default())
        except Exception:  # noqa: BLE001 — nothing kept between launches, then
            LIVE = live_photo.Index()
    return LIVE


def live_motion_of(path: str) -> str:
    """The photo's Live Photo movie ("" — it isn't one): from what's known of its folder, else read now (two
    small reads: the photo's Exif and the movie's index)."""
    ix = live_index()
    movie = ix.motion(path)
    if movie or ix.known(os.path.dirname(path)):
        return movie
    return live_photo.motion_for(path)


def with_live_movies(paths: list[str]) -> list[str]:
    """`paths`, and — for each Live Photo among them — its movie: it isn't listed, and goes where its photo goes
    (to the Trash, to another folder or drive)."""
    out, have = list(paths), set(paths)
    for p in paths:
        movie = live_motion_of(p) if live_photo.is_image(p) else ""
        if movie and movie not in have and os.path.isfile(movie):
            out.append(movie)
            have.add(movie)
    return out


def marks_of(path: str) -> list[str]:
    """What a tile shows in its corner: the labels, "live" for a Live Photo, and "to-delete" when the item
    carries that tag."""
    out = list(labels_of(path))
    if LIVE is not None and LIVE.motion(path):
        out.append("live")
    if any(t.casefold() == TO_DELETE_TAG for t in tag_store().tags(path, fresh=False)):
        out.append(TO_DELETE_TAG)
    return out


AI_PURPLE = "#AF52DE"


def draw_labels(p: QPainter, labels: list[str], rect: QRectF, corner: str = "top-right", nudge: float = 0) -> None:
    """A favorite's white heart and a To AI item's sparkles on its tile — in `corner` of `rect`, `nudge` pixels
    in from that side (past a video's length)."""
    if not labels:
        return
    d = max(13.0, min(20.0, rect.width() / 7))
    gap = 3.0
    marks = [x for x in ("live", "favorite", TO_DELETE_TAG, "ai") if x in labels]
    total = len(marks) * d + (len(marks) - 1) * gap
    right = corner.endswith("right")
    x = rect.right() - 5 - total - nudge if right else rect.x() + 5 + nudge
    y = rect.y() + 5 if corner.startswith("top") else rect.bottom() - 5 - d
    p.save()
    for mark in marks:
        box = QRectF(x, y, d, d)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 120))
        p.drawEllipse(box)
        if mark == "live":                                 # a Live Photo: the ring and dot
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor("white"), max(1.2, d * 0.09)))
            p.drawEllipse(box.center(), d * 0.3, d * 0.3)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("white"))
            p.drawEllipse(box.center(), d * 0.12, d * 0.12)
        elif mark == "favorite":
            p.setBrush(QColor("white"))
            p.drawPath(heart_path(box.adjusted(d * 0.22, d * 0.26, -d * 0.22, -d * 0.22)))
        elif mark == TO_DELETE_TAG:                        # a red disc with a white bin
            p.setBrush(QColor(TO_DELETE_RED))
            p.drawEllipse(box)
            p.setBrush(QColor("white"))
            p.drawRect(QRectF(box.x() + d * 0.33, box.y() + d * 0.38, d * 0.34, d * 0.36))
            p.drawRect(QRectF(box.x() + d * 0.26, box.y() + d * 0.27, d * 0.48, d * 0.08))
        else:
            p.setBrush(QColor(AI_PURPLE).lighter(150))
            p.drawPath(star_path(QPointF(box.center().x() - d * 0.05, box.center().y() + d * 0.05), d * 0.3))
            p.drawPath(star_path(QPointF(box.center().x() + d * 0.2, box.center().y() - d * 0.2), d * 0.13))
        x += d + gap
    p.restore()


def has_tag(path: str, tag: str) -> bool:
    f = shared_tags.fold(tag)
    return any(shared_tags.fold(t) == f for t in tag_store().tags(path, fresh=False))


def tag_counts(files: list[str]) -> dict[str, tuple[str, int]]:
    """fold(tag) → (the tag as first written, how many of `files` carry it) — one pass over the files."""
    out: dict[str, tuple[str, int]] = {}
    for f in files:
        for t in tag_store().tags(f, fresh=False):
            k = shared_tags.fold(t)
            name, n = out.get(k, (t, 0))
            out[k] = (name, n + 1)
    return out


class _Expanded(QObject):
    done = Signal(object, int)      # the files, how many folders they came from


_EXPANDING: set[_Expanded] = set()


def expand_files(paths: list[str], then) -> None:
    """The files a selection tags: its files as they are, and for each folder everything inside it
    (hidden items, app bundles and gallery sidecars left out). Folders are walked on a thread; `then(files,
    folder_count)` is called on the UI thread either way."""
    folders = [p for p in paths if os.path.isdir(p)]
    files = [p for p in paths if p not in folders and shared_tags.taggable(p)]
    if not folders:
        then(files, 0)
        return
    sig = _Expanded()
    _EXPANDING.add(sig)

    def finish(out: list, n: int) -> None:
        _EXPANDING.discard(sig)
        then(out, n)

    sig.done.connect(finish, Qt.ConnectionType.QueuedConnection)

    def work() -> None:
        out = list(files)
        for folder in folders:
            for dirpath, dirnames, filenames in os.walk(folder):
                dirnames[:] = sorted(d for d in dirnames
                                     if not d.startswith(".") and os.path.splitext(d)[1].lower() not in _BUNDLE_EXT)
                out.extend(os.path.join(dirpath, n) for n in sorted(filenames, key=natural_key)
                           if shared_tags.taggable(n))
        sig.done.emit(out, len(folders))

    threading.Thread(target=work, name="tag-expand", daemon=True).start()


class _Carried(QObject):
    done = Signal(object)           # what the folder's files carry (shared_tags.TagStore.read_folder)


_CARRYING: set[_Carried] = set()
_CARRIED_AT: dict[str, float] = {}
TRANSFERRING = False                # a move or copy is running: folders are re-checked once it's done


def check_carried(folder: str) -> None:
    """A folder was opened: files moved or copied into it by Finder (or the Files app, cp, AirDrop…)
    bring their tags in the file itself, and tags changed in Finder show up — read on a thread, squared
    with the tables here (see shared_tags.py, "Tags that travel with the file"). Not while a transfer
    runs — its folders change by the second, and the transfer carries its own files' tags at the end."""
    if TRANSFERRING:
        return
    now = time.monotonic()
    if now - _CARRIED_AT.get(folder, 0.0) < 3:
        return
    _CARRIED_AT[folder] = now
    store = tag_store()
    sig = _Carried()
    _CARRYING.add(sig)

    def finish(found: list) -> None:
        _CARRYING.discard(sig)
        if found and store.apply_carried(found):
            tags_changed()

    sig.done.connect(finish, Qt.ConnectionType.QueuedConnection)

    def work() -> None:
        try:
            with os.scandir(folder) as it:
                files = [e.path for e in it if e.is_file(follow_symlinks=False) or e.is_dir(follow_symlinks=False)]
        except OSError:
            files = []
        sig.done.emit(store.read_folder(files))

    threading.Thread(target=work, name="tags-carried", daemon=True).start()


def describe_items(items: list[str], inside: int = 0) -> str:
    """“Kelsey” · 3 folders and 12 files · “Kelsey” and the 1,284 files inside."""
    folders = sum(1 for p in items if os.path.isdir(p))
    files = len(items) - folders
    if len(items) == 1:
        text = f"“{os.path.basename(items[0].rstrip(os.sep))}”"
    else:
        parts = ([f"{folders:,} folder{'s' if folders != 1 else ''}"] if folders else []) + \
                ([f"{files:,} file{'s' if files != 1 else ''}"] if files else [])
        text = " and ".join(parts)
    if inside:
        text += f" and the {inside:,} file{'s' if inside != 1 else ''} inside"
    return text


def ask_inside(parent: QWidget | None, folders: list[str], inside: int, question: str, title: str) -> bool | None:
    """Folders are being tagged: do the files inside them go too? True (folder and files), False (the
    folder only) or None (cancelled)."""
    one = len(folders) == 1
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(title)
    box.setText(question)
    box.setInformativeText(f"{'It holds' if one else 'They hold'} {inside:,} file{'s' if inside != 1 else ''} "
                           "(in subfolders too).")
    both = box.addButton("Folder and Files Inside" if one else "Folders and Files Inside",
                         QMessageBox.ButtonRole.YesRole)
    only = box.addButton("Folder Only" if one else "Folders Only", QMessageBox.ButtonRole.NoRole)
    box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(both)
    box.exec()
    clicked = box.clickedButton()
    return True if clicked is both else False if clicked is only else None


# ============================================================================ thumbnails


THUMB_PX = 512          # one master thumbnail per file; icons of every size are drawn from it
WARM = -1               # a thumbnail made ahead for the disk cache (Thumbnails.warm): never skipped, never urgent
_QL_BATCH = 4           # files per qlmanage run: few, so results come in as they're made, not all at the end


_THUMB_DIR: Path | None = None


def thumb_cache_dir() -> Path:
    """Where thumbnails persist between launches: Application Support on a Mac (app_identity.thumb_cache — not
    Caches, which macOS empties when space runs low), kept to a size by `prune_thumbs`.
    PHOTO_BROWSER_THUMB_CACHE overrides it (tests)."""
    global _THUMB_DIR
    if _THUMB_DIR is None:
        env = os.environ.get("PHOTO_BROWSER_THUMB_CACHE")
        if env:
            _THUMB_DIR = Path(env)
        elif IS_MAC:
            _THUMB_DIR = app_identity.thumb_cache()
        else:
            _THUMB_DIR = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "PhotoBrowser" / "MacThumbs"
    return _THUMB_DIR


THUMBS_MOST_GB = 20.0          # the thumbnail folder's size limit (setting thumbs/limit_gb); ~40 KB a thumbnail
_TOUCH_AFTER = 14 * 86400      # a thumbnail used is marked as used (its modified time) at most this often


def prune_thumbs(limit_bytes: int, folder: Path | None = None) -> tuple[int, int]:
    """The thumbnail folder brought back under `limit_bytes` (to 85 % of it): the least recently used go first —
    a thumbnail's modified time is when it was made, or last used (`_ThumbJob` marks it, at most every couple of
    weeks). Returns (thumbnails removed, bytes freed). Leftover `.part` files go too."""
    folder = folder or thumb_cache_dir()
    files: list[tuple[float, int, str]] = []
    total = 0
    try:
        subs = list(os.scandir(folder))
    except OSError:
        return 0, 0
    for sub in subs:
        if not sub.is_dir(follow_symlinks=False):
            continue
        try:
            with os.scandir(sub.path) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if e.name.endswith(".part") and time.time() - st.st_mtime > 3600:
                        try:
                            os.remove(e.path)
                        except OSError:
                            pass
                        continue
                    files.append((st.st_mtime, st.st_size, e.path))
                    total += st.st_size
        except OSError:
            continue
    if total <= limit_bytes:
        return 0, 0
    files.sort()
    target = int(limit_bytes * 0.85)
    removed = freed = 0
    for _mtime, size, path in files:
        if total - freed <= target:
            break
        try:
            os.remove(path)
            removed += 1
            freed += size
        except OSError:
            pass
    return removed, freed


def prune_thumbs_later(settings=None) -> None:
    """Once a day, a minute after launch, on a thread of its own: the thumbnail folder kept to its size."""
    settings = settings or app_identity.settings()
    try:
        last = float(settings.value("thumbs/pruned", 0) or 0)
        limit_gb = float(settings.value("thumbs/limit_gb", THUMBS_MOST_GB) or THUMBS_MOST_GB)
    except (TypeError, ValueError):
        last, limit_gb = 0.0, THUMBS_MOST_GB
    if time.time() - last < 86400:
        return
    settings.setValue("thumbs/pruned", time.time())

    def work() -> None:
        time.sleep(60)
        prune_thumbs(int(limit_gb * 1024 ** 3))
    threading.Thread(target=work, daemon=True, name="prune-thumbs").start()


SIMPCITY_CACHE_MOST = 512 * 1024 * 1024     # the SimpCity browser's page cache bigger than this is emptied at launch


def clear_download_leftovers_later(win) -> None:
    """At launch, on a thread of its own: what the **SimpCity downloader** left on the Mac — its temporary folders
    (unfinished downloads; simpcity.sweep_temp) and its browser's page cache when over `SIMPCITY_CACHE_MOST` (the
    pages, pictures and video pieces the hidden pages loaded; nothing of it is open at launch). Its login and cookies
    are in Application Support and kept; the thumbnails, the downloaders' records and every other downloader's
    browser are never touched. Says how much it freed."""
    import simpcity
    cache = app_identity.web_cache() / "QtWebEngine" / "simpcity"

    def work() -> None:
        _removed, freed = simpcity.sweep_temp()
        if cache.is_dir() and not cache.is_symlink():
            size = simpcity._tree_size_and_age(str(cache))[0]
            if size > SIMPCITY_CACHE_MOST:
                shutil.rmtree(cache, ignore_errors=True)
                if not cache.exists():
                    freed += size
        if freed >= 100 * 1024 * 1024:
            line = f"Freed {human(freed)} the SimpCity downloader had left on this Mac (unfinished downloads, page cache)."
            QTimer.singleShot(0, lambda: win.active_pane.note(line) if win is not None else None)
        # The list of threads (simpcity_threads.py) is not a leftover and is never swept: here it is only brought
        # into step — what the iPhone added on a drive that's plugged in reaches the Mac's copy, and the other way.
        try:
            import simpcity_threads
            for volume in external_volumes():
                base = simpcity_threads.drive_base(str(volume))
                if base and (simpcity_threads.Threads.drive_file(base).is_file() or simpcity_threads.default().known_drives()):
                    simpcity_threads.default().sync(base)
        except Exception:  # noqa: BLE001 — a convenience: the list is merged again whenever it's looked at
            pass
    threading.Thread(target=work, daemon=True, name="simpcity-leftovers").start()


# Photos whose tiles were made before their colours were handled (thumb_color.py — HDR and Display P3 came out
# washed): the HEIF family, AVIF and JPEG XL. Their key carries a version, so each is made again, once.
_RECOLOURED = (".heic", ".heif", ".hif", ".heics", ".avif", ".jxl")


def thumb_key(path: str, mtime: float) -> str:
    if path[-6:].lower().endswith(_RECOLOURED):
        return f"{path}|{int(mtime)}|c2"
    return f"{path}|{int(mtime)}"


# A video's own cover (item_covers.py): the picture its tile shows instead of a frame.
VIDEO_ART: "_Facts | None" = None        # (video, modified) → "e" when the file holds artwork, "" when it doesn't
VIDEO_SIDES: "_Facts | None" = None      # (folder, modified) → {video name: [the picture beside it, its modified]}
_FOLDER_STAMPS: dict[str, tuple[float, int | None]] = {}
_ITEM_COVERS = None


def video_cover_facts() -> "tuple[_Facts, _Facts]":
    """Made on the window's thread, at start (`MainWindow`) — until then no video is looked into for a cover."""
    global VIDEO_ART, VIDEO_SIDES
    if VIDEO_ART is None:
        VIDEO_ART = _Facts(_read_video_art, workers=2, kind="video-art")
        VIDEO_SIDES = _Facts(_read_video_sides, workers=2, kind="video-sides")
    return VIDEO_ART, VIDEO_SIDES


def _read_video_art(key) -> str:
    import item_covers
    return "e" if item_covers.embedded(key[0]) else ""


def _read_video_sides(key) -> dict:
    import item_covers
    out = {}
    for video, picture in item_covers.sidecars_in(key[0]).items():
        try:
            out[video] = [picture, os.stat(os.path.join(key[0], picture)).st_mtime]
        except OSError:
            continue
    return out


def _folder_stamp(folder: str) -> int | None:
    """A folder's modified time, looked at again every few seconds at most (asked for every video tile painted)."""
    now = time.monotonic()
    hit = _FOLDER_STAMPS.get(folder)
    if hit is not None and now - hit[0] < 3.0:
        return hit[1]
    try:
        stamp = int(os.stat(folder).st_mtime)
    except OSError:
        stamp = None
    if len(_FOLDER_STAMPS) > 4000:
        _FOLDER_STAMPS.clear()
    _FOLDER_STAMPS[folder] = (now, stamp)
    return stamp


def item_cover_store():
    global _ITEM_COVERS
    if _ITEM_COVERS is None:
        import item_covers
        _ITEM_COVERS = item_covers.default()
    return _ITEM_COVERS


def shown_as(path: str, mtime: float) -> tuple[str, str, str]:
    """(the thumbnail's cache key, the file its picture is made from, how) for the file at `path`.

    Nearly always (`thumb_key(path, mtime)`, the file itself, ""). A file with a cover of its own
    (item_covers.py, in this order) shows that instead: one chosen for it — here or on the iPhone — ("cover": the
    cover picture, cached as that picture); for a video, a picture beside it named as its cover ("side"),
    artwork inside the file ("art"), and for a video that came back from CapCut its first frame ("first") —
    the last two cached under the video's own key with a suffix, so a video found to have one is made again once.
    Nothing is read here: what isn't known yet is asked for off the window's thread, and the tile is painted
    again when it's in."""
    video = False
    try:
        ext = os.path.splitext(path)[1].lower()
        video = ext in VIDEO_EXT
        if video or ext in IMAGE_EXT:
            got = item_cover_store().cover(path)
            if got:
                return thumb_key(got[0], got[1]), got[0], "cover"
    except Exception:  # noqa: BLE001 — a store that can't be read: the file shows itself
        pass
    if video and VIDEO_ART is not None and VIDEO_SIDES is not None:
        folder, name = os.path.split(path)
        stamp = _folder_stamp(folder)
        if stamp is not None:
            beside = VIDEO_SIDES.get((folder, stamp))
            hit = beside.get(name) if beside else None
            if hit:
                side = os.path.join(folder, hit[0])
                return thumb_key(side, hit[1]), side, "side"
        if ext in (".mp4", ".mov", ".m4v") and VIDEO_ART.get((path, int(mtime))) == "e":
            return thumb_key(path, mtime) + "|art", path, "art"
        try:
            if any(t.casefold() == capcut.TAG for t in tag_store().tags(path, fresh=False)):
                return thumb_key(path, mtime) + "|first", path, "first"
        except Exception:  # noqa: BLE001
            pass
    return thumb_key(path, mtime), path, ""


def thumb_file(key: str) -> Path:
    h = hashlib.sha1(key.encode("utf-8", "surrogateescape")).hexdigest()
    return thumb_cache_dir() / h[:2] / (h + ".jpg")


def _mark_used(f: Path) -> None:
    """A thumbnail just used is kept ahead of ones not used for a while when the folder is trimmed (`prune_thumbs`)
    — its modified time moved to now, at most every `_TOUCH_AFTER`."""
    try:
        if time.time() - f.stat().st_mtime > _TOUCH_AFTER:
            os.utime(f, None)
    except OSError:
        pass


def _save_thumb(img: QImage, f: Path) -> None:
    """Into the disk cache as a JPEG (transparency flattened onto dark grey), written whole then renamed."""
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        if img.hasAlphaChannel():
            flat = QImage(img.size(), QImage.Format.Format_RGB32)
            flat.fill(QColor(44, 44, 46))
            painter = QPainter(flat)
            painter.drawImage(0, 0, img)
            painter.end()
            img = flat
        tmp = f.with_name(f.name + ".part")
        if img.save(str(tmp), "JPG", 88):
            os.replace(tmp, f)
    except OSError:
        pass


class _ThumbSignals(QObject):
    done = Signal(str, QImage)
    skipped = Signal(str)        # a prefetch from a listing that's gone — forget it was asked for


class _QuickLookRunner:
    """Thumbnails qlmanage makes (videos, and images Qt/PIL can't read): one qlmanage run per batch
    of files on its own thread, so a folder of videos costs a few process launches rather than one
    per file. Each result goes to the disk cache and comes back through `done`."""

    def __init__(self, signals: _ThumbSignals) -> None:
        self.signals = signals
        self._queue: list[tuple[str, str]] = []
        self._lock = threading.Lock()
        self._wake = threading.Event()
        threading.Thread(target=self._run, name="quicklook-thumbs", daemon=True).start()

    def enqueue(self, key: str, path: str) -> None:
        with self._lock:
            self._queue.append((key, path))
        self._wake.set()

    def _run(self) -> None:
        while True:
            self._wake.wait()
            with self._lock:
                if not self._queue:
                    self._wake.clear()
                    continue
                batch, self._queue = self._queue[:_QL_BATCH], self._queue[_QL_BATCH:]
            self._render(batch)

    def _render(self, batch: list[tuple[str, str]]) -> None:
        # qlmanage names each output "<file name>.png", so a batch holds one file of each name;
        # the rest wait for the next run.
        by_name: dict[str, tuple[str, str]] = {}
        later: list[tuple[str, str]] = []
        for key, path in batch:
            name = os.path.basename(path)
            if name in by_name:
                later.append((key, path))
            else:
                by_name[name] = (key, path)
        if later:
            with self._lock:
                self._queue = later + self._queue
            self._wake.set()
        with tempfile.TemporaryDirectory() as td:
            try:
                subprocess.run(["qlmanage", "-t", "-s", str(THUMB_PX), "-o", td, *(p for _k, p in by_name.values())],
                               capture_output=True, timeout=180)
            except (OSError, subprocess.SubprocessError):
                pass
            for name, (key, _path) in by_name.items():
                out = os.path.join(td, name + ".png")
                img = QImage(out) if os.path.exists(out) else QImage()
                if not img.isNull():
                    _save_thumb(img, thumb_file(key))
                self.signals.done.emit(key, img)


def thumb_helper_source() -> Path | None:
    """thumb_helper.swift: next to this file, or inside Photo Browser for Mac.app's Resources when frozen."""
    candidates = [HERE / "thumb_helper.swift"]
    if getattr(sys, "frozen", False):
        contents = Path(sys.executable).resolve().parent.parent
        candidates += [contents / "Resources" / "thumb_helper.swift",
                       Path(getattr(sys, "_MEIPASS", HERE)) / "thumb_helper.swift"]
    return next((c for c in candidates if c.is_file()), None)


def build_thumb_helper() -> list[str] | None:
    """The command that runs the thumbnail helper, building it (once, into ~/Library/Caches/PhotoBrowser)
    when it's missing or older than its source (a build that fails keeps the older one). None without
    Xcode's tools — Quick Look does it all then.
    PHOTO_BROWSER_THUMB_HELPER names a stand-in command (tests)."""
    env = os.environ.get("PHOTO_BROWSER_THUMB_HELPER")
    if env:
        return env.split("\x1f") if "\x1f" in env else [env]
    src = thumb_helper_source()
    if not IS_MAC or src is None:
        return None
    out = Path.home() / "Library" / "Caches" / "PhotoBrowser" / "thumb_helper"
    if out.is_file() and out.stat().st_mtime >= src.stat().st_mtime:
        return [str(out)]
    # Don't call swiftc when the Command Line Tools aren't installed: the stub would pop an installer.
    if subprocess.run(["xcode-select", "-p"], capture_output=True).returncode != 0:
        return [str(out)] if out.is_file() else None
    out.parent.mkdir(parents=True, exist_ok=True)
    # Built beside the one in use and swapped in only when it compiled: a source this Mac's Swift won't take
    # leaves the helper that was working (video thumbnails) rather than none.
    new = out.with_name(out.name + ".new")
    built = False
    try:
        r = subprocess.run(["xcrun", "swiftc", "-O", "-swift-version", "5", "-o", str(new), str(src)],
                           capture_output=True, text=True, timeout=600)
        if r.returncode == 0 and new.is_file():
            os.replace(new, out)
            built = True
    except (OSError, subprocess.SubprocessError):
        pass
    if not built:
        try:
            new.unlink()
        except OSError:
            pass
    return [str(out)] if out.is_file() else None


class _FrameRunner:
    """Video frames, and previews of images Qt and Pillow can't read (RAW mostly), from
    thumb_helper.swift: AVFoundation/ImageIO in one long-running helper process, a few at a time
    (IN_FLIGHT), each shown the moment it's made. The tiles on screen go first, the newest of them
    first (where the user is looking now); prefetches follow, and those for a listing that's been left
    are dropped. A prefetch waits a moment (HOLD) first, so the first paint of a listing gets its tiles
    in ahead of a prefetch that arrived before it. Anything the helper can't do, or takes too long over,
    goes on to Quick Look — and everything does when the helper can't be built (no Xcode tools). When
    the helper dies, what it had in hand is tried again one at a time ("suspects"), so only the file
    that brought it down goes without."""
    IN_FLIGHT = 4
    HOLD = 0.2                  # seconds a prefetch waits, for the visible tiles of a fresh listing
    TIMEOUT = 30.0              # seconds before a file that's stuck is handed to Quick Look
    RESTARTS = 10               # helper deaths before giving up on it for this run

    def __init__(self, signals: _ThumbSignals, ql: "_QuickLookRunner | None", owner: "Thumbnails") -> None:
        self.signals, self.ql, self.owner = signals, ql, owner
        self._now: list[tuple[str, str]] = []                      # on screen; taken from the end
        self._later: deque[tuple[str, str, int, float]] = deque() # prefetches (+ gen, queued at), oldest first
        self._urgent: set[str] = set()                             # keys wanted on screen
        self._suspects: list[tuple[str, str]] = []                 # in flight when a helper died: alone next
        self._suspected: set[str] = set()
        self._busy: dict[str, tuple[str, str, float, subprocess.Popen]] = {}   # id → key, path, started, helper
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._cmd: list[str] | None = None
        self._ready = False                      # built (or found) — until then Quick Look stands in
        self._deaths = 0
        self._dead = False
        self._ids = 0
        threading.Thread(target=self._build, name="thumb-helper-build", daemon=True).start()
        threading.Thread(target=self._run, name="thumb-helper", daemon=True).start()

    def _build(self) -> None:
        cmd = build_thumb_helper()                 # seconds the first time (swiftc), instant after
        with self._lock:
            self._cmd, self._dead, self._ready = cmd, cmd is None, True
        self._wake.set()

    def enqueue(self, key: str, path: str, gen: int | None) -> None:
        with self._lock:
            if gen is None or key in self._urgent:
                self._now.append((key, path))
            else:
                self._later.append((key, path, gen, time.monotonic()))
        self._wake.set()

    def promote(self, key: str) -> None:
        """A tile asked for again (it's on screen): if its prefetch is still waiting, it moves to the
        front; if it hasn't reached the queue yet, it'll go to the front when it does."""
        with self._lock:
            if key in self._urgent:
                return
            self._urgent.add(key)
            for item in self._later:
                if item[0] == key:
                    self._later.remove(item)
                    self._now.append((key, item[1]))
                    break
        self._wake.set()

    def _next(self) -> tuple[str, str] | float | None:
        """Under the lock: what to send next — suspects alone, then on-screen (newest first), then
        prefetches still wanted. A number means: nothing yet, look again in that many seconds."""
        if self._suspects:
            return self._suspects.pop(0) if not self._busy else None
        if self._now:
            return self._now.pop()
        while self._later:
            key, path, gen, at = self._later[0]
            if gen != WARM and gen != self.owner.generation:
                self._later.popleft()
                self.signals.skipped.emit(key)                     # a listing that's been left
                continue
            wait = at + self.HOLD - time.monotonic()
            if wait > 0:
                return wait
            self._later.popleft()
            return key, path
        return None

    def _fallback(self, key: str, path: str) -> None:
        if self.ql is not None:
            self.ql.enqueue(key, path)
        else:
            self.signals.done.emit(key, QImage())

    def _run(self) -> None:
        pause = 1.0
        while True:
            self._wake.wait(timeout=pause)
            self._wake.clear()
            self._expire()
            pause = 1.0
            while True:
                with self._lock:
                    helper = self._ready and not self._dead
                    alone = any(job[0] in self._suspected for job in self._busy.values())
                    if helper and (len(self._busy) >= self.IN_FLIGHT or alone):
                        break
                    item = self._next()
                    if item is None:
                        break
                    if isinstance(item, float):
                        pause = min(pause, item)
                        break
                if not helper or not self._send(self._cmd, *item):
                    self._fallback(*item)

    def _send(self, cmd: list[str] | None, key: str, path: str) -> bool:
        if cmd is None:
            return False
        if self._proc is None or self._proc.poll() is not None:
            try:
                self._proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                              stderr=subprocess.DEVNULL, text=True, bufsize=1)
            except OSError:
                self._dead = True
                return False
            threading.Thread(target=self._read, args=(self._proc,), name="thumb-helper-out", daemon=True).start()
        self._ids += 1
        rid = str(self._ids)
        with self._lock:
            self._busy[rid] = (key, path, time.monotonic(), self._proc)
        line = json.dumps({"id": rid, "path": path, "out": str(thumb_file(key)), "px": THUMB_PX,
                           "video": kind_of(path) == "video"}, ensure_ascii=False)
        try:
            self._proc.stdin.write(line + "\n")
            self._proc.stdin.flush()
        except (OSError, ValueError):
            with self._lock:
                self._busy.pop(rid, None)
            return False
        return True

    def _read(self, proc: subprocess.Popen) -> None:
        for line in proc.stdout:
            try:
                answer = json.loads(line)
            except ValueError:
                continue
            with self._lock:
                job = self._busy.pop(str(answer.get("id")), None)
            if job is None:
                continue                                           # timed out and handed on already
            key, path = job[0], job[1]
            with self._lock:
                self._urgent.discard(key)
                self._suspected.discard(key)
            img = QImage(str(thumb_file(key))) if answer.get("ok") else QImage()
            if img.isNull():
                self._fallback(key, path)
            else:
                self.signals.done.emit(key, img)
            self._wake.set()
        # The helper ended (crashed, or was killed). What it had in hand is tried again, each alone, with
        # a new one; a file that takes it down on its own goes on to Quick Look.
        with self._lock:
            mine = [(rid, job) for rid, job in self._busy.items() if job[3] is proc]
            for rid, _job in mine:
                del self._busy[rid]
            self._deaths += 1
            if self._deaths >= self.RESTARTS:
                self._dead = True
            give_up = []
            for _rid, job in mine:
                if job[0] in self._suspected or self._dead:
                    self._suspected.discard(job[0])
                    give_up.append(job)
                else:
                    self._suspected.add(job[0])
                    self._suspects.append((job[0], job[1]))
        for job in give_up:
            self._fallback(job[0], job[1])
        self._wake.set()

    def _expire(self) -> None:
        now = time.monotonic()
        with self._lock:
            stuck = [(rid, job) for rid, job in self._busy.items() if now - job[2] > self.TIMEOUT]
            for rid, job in stuck:
                del self._busy[rid]
                self._suspected.discard(job[0])
        for _rid, job in stuck:
            self._fallback(job[0], job[1])


class _ThumbJob(QRunnable):
    """One thumbnail: the disk cache first, else rendered from the file (PIL, then Qt), else handed
    to Quick Look's batch runner. A prefetch job from a listing the user has left is skipped."""

    def __init__(self, key: str, path: str, signals: _ThumbSignals, ql: "_QuickLookRunner | None",
                 owner: "Thumbnails", gen: int | None, frames: "_FrameRunner | None" = None, how: str = "") -> None:
        super().__init__()
        self.key, self.path, self.signals, self.ql, self.owner, self.gen = key, path, signals, ql, owner, gen
        self.frames = frames
        self.how = how                  # `shown_as`: "art" / "first" — a video shown by its own cover
        self.setAutoDelete(True)

    def run(self) -> None:
        if self.gen is not None and self.gen != WARM and self.gen != self.owner.generation:
            self.signals.skipped.emit(self.key)
            return
        img = QImage()
        try:
            f = thumb_file(self.key)
            if f.is_file():
                img = QImage(str(f))
                if not img.isNull():
                    _mark_used(f)
            if img.isNull():
                img = self._load()
                if img.isNull() and kind_of(self.path) in ("image", "video"):
                    if self.frames is not None:
                        self.frames.enqueue(self.key, self.path, self.gen)   # the helper answers later
                        return
                    if self.ql is not None:
                        self.ql.enqueue(self.key, self.path)                  # Quick Look answers later
                        return
                if not img.isNull():
                    _save_thumb(img, f)
        except Exception:  # noqa: BLE001 — a bad file just keeps its icon
            img = QImage()
        self.signals.done.emit(self.key, img)

    @staticmethod
    def _of(im, path: str | None = None) -> QImage:
        """A Pillow picture as a thumbnail: upright, at THUMB_PX, in the screen's colours."""
        im.draft("RGB", (THUMB_PX * 2, THUMB_PX * 2))
        im = ImageOps.exif_transpose(im)
        im.thumbnail((THUMB_PX, THUMB_PX))
        if path is not None:
            # In the screen's colours: an HDR photo (PQ / HLG) brought to standard range, a wide-colour
            # one out of Display P3 — as they came they made flat, washed-out tiles (thumb_color.py).
            im = thumb_color.standard(im, path)
        im = im.convert("RGBA")
        data = im.tobytes("raw", "RGBA")
        return QImage(data, im.width, im.height, im.width * 4, QImage.Format.Format_RGBA8888).copy()

    def _own_cover(self) -> QImage:
        """A video's picture when it isn't a frame from a moment in (`shown_as`): the artwork inside the file,
        or — a video back from CapCut — its very first frame. Null when that can't be had: the usual frame then."""
        if not PIL_OK:
            return QImage()
        try:
            if self.how == "art":
                import io
                import item_covers
                data = item_covers.embedded(self.path)
                if data:
                    with Image.open(io.BytesIO(data)) as im:
                        return self._of(im)
            elif self.how == "first":
                import frame_export
                im = frame_export.frame_image(self.path, 0.0)
                if im is not None:
                    return self._of(im)
        except Exception:  # noqa: BLE001
            pass
        return QImage()

    def _load(self) -> QImage:
        if self.how in ("art", "first"):
            img = self._own_cover()
            if not img.isNull():
                return img
        kind = kind_of(self.path)
        ext = os.path.splitext(self.path)[1].lower()
        if kind != "image" or ext in RAW_EXT:
            return QImage()
        if PIL_OK:
            try:
                with Image.open(self.path) as im:
                    return self._of(im, self.path)
            except Exception:  # noqa: BLE001
                pass
        reader = QImageReader(self.path)
        reader.setAutoTransform(True)
        size = reader.size()
        if size.isValid():
            reader.setScaledSize(size.scaled(THUMB_PX, THUMB_PX, Qt.AspectRatioMode.KeepAspectRatio))
        return reader.read()


class Thumbnails(QObject):
    """Async thumbnail cache: memory (LRU, byte budget) over a disk cache that persists between
    launches. One master thumbnail (THUMB_PX) per file serves every icon size — the delegate scales
    it — so changing the thumbnail size redraws at once instead of re-rendering everything. `get`
    returns the pixmap, or None and requests it (visible tiles first); `prefetch` queues the rest of
    a listing behind them, so scrolling finds its thumbnails ready; `new_listing` drops a left
    listing's prefetch.

    **A thumbnail fades in** (`opacity`): the moment one arrives is kept, and for `FADE` seconds the tiles draw
    it partly see-through while `fading` asks the views to repaint — Photos' soft arrival instead of a pop.
    Off when macOS's Reduce Motion is on (`reduce_motion`). `failed` tells a file that has no thumbnail from one
    still coming, so the tile can draw a quiet placeholder for the second and the file's icon for the first."""
    ready = Signal()
    fading = Signal()           # a thumbnail is fading in: repaint the tiles (only the views — nothing else)
    FADE = 0.18                 # seconds

    def __init__(self) -> None:
        super().__init__()
        self._cache: OrderedDict[str, QPixmap | None] = OrderedDict()
        self._bytes = 0                                    # what the cached pixmaps hold, roughly
        self._pending: set[str] = set()
        self.generation = 0
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max(4, min(8, os.cpu_count() or 4)))
        self._warm_pool = QThreadPool(self)            # thumbnails made ahead (warm): two at a time, beside the
        self._warm_pool.setMaxThreadCount(2)           # export that's making the files, never in the way of the views
        self._warm: set[str] = set()                   # keys being made ahead…
        self._warm_jobs: dict[str, _ThumbJob] = {}     # …their jobs, while waiting (a tile's ask moves one up)
        self._wanted: set[str] = set()                 # …that a tile on screen has asked for meanwhile
        self.warmed = 0                                # thumbnails made ahead this session (tried: made or not)
        self.warm_failed = 0                           # …of those, the ones that couldn't be made
        self._signals = _ThumbSignals()
        self._signals.done.connect(self._done, Qt.ConnectionType.QueuedConnection)
        self._signals.skipped.connect(self._pending.discard, Qt.ConnectionType.QueuedConnection)
        self._ql = _QuickLookRunner(self._signals) if IS_MAC and shutil.which("qlmanage") else None
        self._frames = _FrameRunner(self._signals, self._ql, self) \
            if IS_MAC or os.environ.get("PHOTO_BROWSER_THUMB_HELPER") else None
        self._tick = QTimer(self)
        self._tick.setSingleShot(True)
        self._tick.setInterval(60)
        self._tick.timeout.connect(self.ready.emit)
        self._arrived: dict[str, float] = {}          # key → when it came (for the fade), while it's fading
        self._fade = QTimer(self)
        self._fade.setInterval(16)
        self._fade.timeout.connect(self._fade_step)
        self.motion = not reduce_motion()

    def opacity(self, path: str, mtime: float) -> float:
        """How far a thumbnail has faded in: 1 once it's settled (and always, with Reduce Motion on)."""
        if not self._arrived:
            return 1.0
        at = self._arrived.get(shown_as(path, mtime)[0])
        if at is None:
            return 1.0
        t = (time.monotonic() - at) / self.FADE
        return 1.0 if t >= 1 else max(0.0, t * (2 - t))          # eases out

    def failed(self, path: str, mtime: float) -> bool:
        """The file was tried and has no thumbnail (a damaged file, an odd format) — not one still coming."""
        key = shown_as(path, mtime)[0]
        return key in self._cache and self._cache[key] is None

    def _fade_step(self) -> None:
        now = time.monotonic()
        for k in [k for k, at in self._arrived.items() if now - at > self.FADE]:
            del self._arrived[k]
        self.fading.emit()
        if not self._arrived:
            self._fade.stop()

    def get(self, path: str, mtime: float, px: int = 0) -> QPixmap | None:
        key, source, how = shown_as(path, mtime)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        self._request(key, source, gen=None, priority=1, how=how)
        return None

    def prefetch(self, items: list[tuple[str, float]]) -> None:
        for path, mtime in items:
            key, source, how = shown_as(path, mtime)
            if key not in self._cache:
                self._request(key, source, gen=self.generation, priority=0, how=how)

    def new_listing(self) -> None:
        """The pane moved on: prefetches still queued for the old listing are skipped as they come up."""
        self.generation += 1

    def warm(self, paths: list[str]) -> int:
        """Thumbnails made ahead, into the disk cache, for files that will be looked at soon — Export All Frames
        hands over each frame as it's written, so the folder opens with every thumbnail ready. Low priority, two at
        a time; one already on disk or under way is left. Kept in memory only if a tile asks for it meanwhile.
        Returns how many were queued."""
        queued = 0
        for path in paths:
            try:
                key, source, how = shown_as(path, os.stat(path).st_mtime)
            except OSError:
                continue
            if key in self._cache or key in self._pending or thumb_file(key).is_file():
                continue
            self._pending.add(key)
            self._warm.add(key)
            job = _ThumbJob(key, source, self._signals, self._ql, self, WARM, self._frames, how)
            job.setAutoDelete(False)                   # kept so a tile's ask can take it back (tryTake)
            self._warm_jobs[key] = job
            self._warm_pool.start(job, 0)
            queued += 1
        return queued

    def warm_left(self) -> int:
        """Thumbnails being made ahead that aren't ready yet."""
        return len(self._warm)

    def warm_lanes(self) -> int:
        return self._warm_pool.maxThreadCount()

    def set_warm_lanes(self, n: int) -> None:
        """How many thumbnails are made ahead at once — two beside an export; Cache All Thumbnails widens it
        while it runs (thumb_cache_window.py) and gives it back."""
        self._warm_pool.setMaxThreadCount(max(1, int(n)))

    def cancel_warm(self, everything: bool = False) -> int:
        """Thumbnails queued ahead that haven't been started are dropped (Cache All Thumbnails ▸ Stop). With
        `everything`, the ones under way are let go of too — for ones nothing is coming back for (a helper
        that died); one that does come back after all is simply kept. Returns how many were dropped."""
        dropped = 0
        for key, job in list(self._warm_jobs.items()):
            if self._warm_pool.tryTake(job) or everything:
                self._warm.discard(key)
                self._warm_jobs.pop(key, None)
                self._wanted.discard(key)
                self._pending.discard(key)
                dropped += 1
        return dropped

    def _request(self, key: str, path: str, gen: int | None, priority: int, how: str = "") -> None:
        if key in self._pending:
            if key in self._warm:
                self._wanted.add(key)                  # a tile is waiting for one being made ahead: it's kept…
                job = self._warm_jobs.get(key)
                if gen is None and job is not None and self._warm_pool.tryTake(job):
                    self._pool.start(job, priority)    # …and, not started yet, it's made now with the views' own
            if gen is None and self._frames is not None:
                self._frames.promote(key)                  # on screen now: ahead of the prefetches
            return
        self._pending.add(key)
        self._pool.start(_ThumbJob(key, path, self._signals, self._ql, self, gen, self._frames, how), priority)

    def _done(self, key: str, img: QImage) -> None:
        self._pending.discard(key)
        if key in self._warm:
            self._warm.discard(key)
            self._warm_jobs.pop(key, None)
            self.warmed += 1
            if img.isNull():
                self.warm_failed += 1
            if key not in self._wanted:                # made for the disk only: memory keeps what's on screen
                return
            self._wanted.discard(key)
        pm = None if img.isNull() else QPixmap.fromImage(img)
        self._cache[key] = pm
        self._bytes += self._size(pm)
        if pm is not None and self.motion and len(self._arrived) < 400:
            self._arrived[key] = time.monotonic()
            if not self._fade.isActive():
                self._fade.start()
        while self._cache and (len(self._cache) > 3000 or self._bytes > 600 * 1024 * 1024):
            _k, old = self._cache.popitem(last=False)
            self._bytes -= self._size(old)
        self._tick.start()

    def forget(self, paths: list[str]) -> None:
        """Files rewritten in place keeping their modified date (a crop): their thumbnails, in memory and
        on disk, go, so they're made again from the new pixels."""
        for path in paths:
            try:
                plain = thumb_key(path, os.stat(path).st_mtime)
            except OSError:
                continue
            for key in (plain, plain + "|art", plain + "|first"):     # (a video's own-cover tiles: `shown_as`)
                self._bytes -= self._size(self._cache.pop(key, None))
                try:
                    thumb_file(key).unlink()
                except OSError:
                    pass
        self._tick.start()

    @staticmethod
    def _size(pm: QPixmap | None) -> int:
        return pm.width() * pm.height() * 4 if pm is not None else 0


THUMBS: Thumbnails | None = None


def reduce_motion() -> bool:
    """macOS's Accessibility ▸ Display ▸ Reduce Motion (read once: animations here are small and few).
    `PHOTO_BROWSER_REDUCE_MOTION=1` forces it — and anywhere else, it's off."""
    if os.environ.get("PHOTO_BROWSER_REDUCE_MOTION"):
        return os.environ["PHOTO_BROWSER_REDUCE_MOTION"] not in ("", "0")
    if not IS_MAC:
        return False
    try:
        out = subprocess.run(["defaults", "read", "com.apple.universalaccess", "reduceMotion"],
                             capture_output=True, text=True, timeout=2).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return False
    return out == "1"


def draw_placeholder(p: QPainter, rect: QRect, radius: float = 6.0) -> None:
    """Where a thumbnail is still coming: a quiet square in the tile's place, so the grid keeps its shape and
    nothing jumps when the picture arrives (instead of a generic file icon that then turns into a photo)."""
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 255, 255, 16) if THEME.dark else QColor(0, 0, 0, 13))
    p.drawRoundedRect(QRectF(rect), radius, radius)
    p.restore()


# ============================================================================ views


class GridDelegate(QStyledItemDelegate):
    """Finder icon view: thumbnail or icon on a rounded backdrop when selected, two-line name with
    a blue pill when selected. Notes where each tile's picture and name were drawn (`bodies`, relative to
    the tile): only they are the item — the rest of the tile is background, where a drag draws a
    selection box (BoxSelect)."""

    def __init__(self, pane: "Pane") -> None:
        super().__init__(pane)
        self.pane = pane
        self.bodies: dict[str, tuple[QRect, QRect]] = {}

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return self.pane.cell_size()

    def paint(self, p: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        model: QFileSystemModel = self.pane.model
        path = model.filePath(index)
        is_dir = model.isDir(index)
        r = option.rect
        s = self.pane.picture_px()
        tight = self.pane.tight()
        pad, inset = self.pane.tile_pad(), self.pane.tile_inset()
        icon_rect = QRect(r.x() + (r.width() - s) // 2, r.y() + pad, s, s)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        focused = self.pane.view_has_focus()
        p.save()
        p.setClipRect(r)                                   # tight grids: never paint over the neighbours
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if selected:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(THEME.select_bg))
            p.drawRoundedRect(QRectF(icon_rect.adjusted(-inset, -inset, inset, inset)), 7, 7)
        elif option.state & QStyle.StateFlag.State_MouseOver and not tight and self.pane.drop_target != path:
            p.setPen(Qt.PenStyle.NoPen)                    # the pointer's tile, quietly (Finder / Photos hover)
            p.setBrush(QColor(255, 255, 255, 14) if THEME.dark else QColor(0, 0, 0, 10))
            p.drawRoundedRect(QRectF(icon_rect.adjusted(-inset, -inset, inset, inset)), 7, 7)
        if self.pane.drop_target == path:
            p.setPen(QPen(QColor(THEME.accent), 2))
            p.setBrush(QColor(THEME.accent).lighter(170) if not THEME.dark else QColor(10, 132, 255, 50))
            p.drawRoundedRect(QRectF(icon_rect.adjusted(-inset, -inset, inset, inset)), 7, 7)
        thumb = cover = None
        mtime = model.lastModified(index).toSecsSinceEpoch()
        media = not is_dir and kind_of(path) != "other"
        if is_dir:
            if self.pane.folder_covers:
                cover = folder_picture(path, mtime, _tile_of(option))
        elif media and THUMBS is not None:
            thumb = THUMBS.get(path, mtime, s)
        if cover is not None:
            shown = self._draw_cover(p, cover, icon_rect, model.fileIcon(index), tight)
        elif thumb is not None:
            fade = THUMBS.opacity(path, mtime)
            if fade < 1:
                draw_placeholder(p, icon_rect)
                p.setOpacity(fade)
            shown = self._draw_thumb(p, thumb, icon_rect, kind_of(path) == "video", fill=tight)
            p.setOpacity(1.0)
        elif media and THUMBS is not None and not THUMBS.failed(path, mtime):
            shown = icon_rect                              # still coming: its place, kept
            draw_placeholder(p, shown, 2 if tight else 6)
        else:
            shown = icon_rect.adjusted(2, 2, -2, -2)
            model.fileIcon(index).paint(p, shown)
        tags = tag_store().tags(path, fresh=False)
        if tags:
            self._draw_tags(p, tags, shown, option.font, not is_dir and kind_of(path) == "video" and thumb is not None)
        draw_labels(p, marks_of(path), QRectF(shown), "top-right")
        if not is_dir and self.pane.current_sort()[0] == "reactions":
            score = reaction_score(path)
            if score is not None:
                self._draw_score(p, score, shown, option.font)
        # name
        fm = QFontMetrics(option.font)
        width = r.width() - 2 * inset
        lines = two_lines(fm, model.shown_name(index), width)
        lh = fm.height()
        top = icon_rect.bottom() + 6
        if selected:
            w = max(fm.horizontalAdvance(line) for line in lines) + 10
            pill = QRectF(r.x() + (r.width() - w) / 2, top - 1, w, lh * len(lines) + 2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(THEME.accent_pill if focused else THEME.select_inactive))
            p.drawRoundedRect(pill, 5, 5)
        p.setPen(QColor(THEME.on_accent) if (selected and focused) else QColor(THEME.text))
        for i, line in enumerate(lines):
            p.drawText(QRect(r.x() + inset, top + i * lh, width, lh), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, line)
        p.restore()
        w = max(fm.horizontalAdvance(line) for line in lines) + 10
        name = QRect(r.x() + (r.width() - w) // 2, top - 1, w, lh * len(lines) + 2)
        if len(self.bodies) > 20000:
            self.bodies.clear()
        self.bodies[path] = (shown.translated(-r.topLeft()), name.translated(-r.topLeft()))

    @staticmethod
    def _draw_tags(p: QPainter, tags: list[str], rect: QRect, font: QFont, video: bool) -> None:
        """The file's tags on its tile, bottom left: a dark pill with a coloured dot per tag (up to three,
        overlapping like Finder's) and, when the tile is big enough, the first tag's name and "+N"."""
        f = QFont(font)
        f.setPointSizeF(max(7.0, f.pointSizeF() - 2.5))
        f.setWeight(QFont.Weight.DemiBold)
        fm = QFontMetrics(f)
        h = fm.height() + 4
        d = max(6, h - 8)
        dots = tags[:3]
        step = max(3, int(d * 0.6))
        dots_w = d + (len(dots) - 1) * step
        avail = rect.width() - 8 - (26 if video else 0) - dots_w - 15
        text = tags[0] + (f" +{len(tags) - 1}" if len(tags) > 1 else "")
        label = fm.elidedText(text, Qt.TextElideMode.ElideRight, avail) if rect.width() >= 64 and avail > 24 else ""
        if label == "…":
            label = ""
        w = 6 + dots_w + (5 + fm.horizontalAdvance(label) if label else 0) + 6
        x0, y0 = rect.x() + 4, rect.bottom() - h - 3
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 170))
        p.drawRoundedRect(QRectF(x0, y0, w, h), h / 2, h / 2)
        for i in reversed(range(len(dots))):
            p.setPen(QPen(QColor(0, 0, 0, 170), 1))
            p.setBrush(QColor(tag_color(dots[i])))
            p.drawEllipse(QRectF(x0 + 6 + i * step, y0 + (h - d) / 2, d, d))
        if label:
            p.setFont(f)
            p.setPen(QColor("white"))
            p.drawText(QRectF(x0 + 6 + dots_w + 5, y0, fm.horizontalAdvance(label) + 2, h),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
        p.restore()

    @staticmethod
    def _draw_score(p: QPainter, score: int, rect: QRect, font: QFont) -> None:
        """A SimpCity download's reaction score, top left of its tile (while sorting by it)."""
        f = QFont(font)
        f.setPointSizeF(max(7.0, f.pointSizeF() - 2.5))
        f.setWeight(QFont.Weight.Bold)
        fm = QFontMetrics(f)
        text = f"\u2665 {compact_count(score)}"
        h = fm.height() + 4
        w = fm.horizontalAdvance(text) + 10
        r = QRectF(rect.x() + 4, rect.y() + 4, min(w, max(rect.width() - 8, 0)), h)
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 170))
        p.drawRoundedRect(r, h / 2, h / 2)
        p.setFont(f)
        p.setPen(QColor("white"))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
        p.restore()

    @staticmethod
    def _draw_cover(p: QPainter, pm: QPixmap, rect: QRect, icon: QIcon, tight: bool) -> QRect:
        """A folder's picture: filling a rounded square, the folder's own icon small in a corner — still a
        folder at a glance, as the iPhone's folder tiles are."""
        target = rect if tight else rect.adjusted(3, 3, -3, -3)
        radius = 2.5 if tight else min(10.0, target.width() * 0.09)
        if not tight:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 40))
            p.drawRoundedRect(QRectF(target.adjusted(-1, 0, 1, 2)), radius, radius)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(target), radius, radius)
        p.save()
        p.setClipPath(clip)
        PhotoDelegate.draw_cover(p, pm, target)
        p.restore()
        p.setPen(QPen(QColor(255, 255, 255, 60 if THEME.dark else 200), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(target).adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
        d = max(16, min(34, target.width() // 4))
        badge = QRect(target.x() + 4, target.bottom() - d - 2, d, d)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 90))
        p.drawRoundedRect(QRectF(badge.adjusted(-2, -1, 2, 1)), 5, 5)
        icon.paint(p, badge)
        return target

    @staticmethod
    def _draw_thumb(p: QPainter, pm: QPixmap, rect: QRect, video: bool, fill: bool = False) -> QRect:
        if fill:                                           # tight tiles: the picture fills its square (cropped)
            target = rect
        else:
            size = pm.size().scaled(rect.size() - QSize(6, 6), Qt.AspectRatioMode.KeepAspectRatio)
            target = QRect(rect.x() + (rect.width() - size.width()) // 2,
                           rect.y() + (rect.height() - size.height()) // 2, size.width(), size.height())
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 40))
            p.drawRoundedRect(QRectF(target.adjusted(-1, 0, 1, 2)), 3, 3)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(target), 2.5, 2.5)
        p.save()
        p.setClipPath(clip)
        if fill:
            PhotoDelegate.draw_cover(p, pm, target)
        else:
            p.drawPixmap(target, pm)
        p.restore()
        p.setPen(QPen(QColor(255, 255, 255, 60 if THEME.dark else 200), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(target).adjusted(0.5, 0.5, -0.5, -0.5), 2.5, 2.5)
        if video:
            d = max(14, min(22, target.width() // 4))
            badge = QRectF(target.right() - d - 4, target.bottom() - d - 4, d, d)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 140))
            p.drawEllipse(badge)
            tri = QPainterPath()
            tri.moveTo(badge.left() + d * 0.38, badge.top() + d * 0.28)
            tri.lineTo(badge.left() + d * 0.74, badge.top() + d * 0.5)
            tri.lineTo(badge.left() + d * 0.38, badge.top() + d * 0.72)
            tri.closeSubpath()
            p.setBrush(QColor("white"))
            p.drawPath(tri)
        return target


class _Facts(QObject):
    """Small facts read off the main thread: a video's length (`media_info`) and a folder's cover (the first photo
    or video in it, by name). `get` answers from what's known — None while it's being read, which starts the read —
    and `ready` asks the views to repaint once a batch is in. **Kept between launches** (`kind`: facts_store.py —
    every key carries a modified time), so a folder isn't scanned again, nor a video asked its length, every time
    the app opens; what's found is written every few seconds and at quit."""
    ready = Signal()
    _got = Signal()

    def __init__(self, read, workers: int = 4, kind: str = "", lookup_off_thread: bool = False) -> None:
        super().__init__()
        from concurrent.futures import ThreadPoolExecutor
        import facts_store
        self._read = read
        self._kind = kind
        # A fact asked for a whole listing at once (a resolution filter over 20,000 files) is looked up in the
        # store by the workers too — a lookup per file on the window's thread would hold it for a moment.
        self._lookup_off = lookup_off_thread
        self._store = facts_store.default() if kind else None
        if self._store is not None:
            self._flusher = QTimer(self)
            self._flusher.setInterval(5000)
            self._flusher.timeout.connect(self._store.flush)
            self._flusher.start()
            import atexit
            atexit.register(self._store.flush)
        self._known: dict = {}
        self._asked: set = set()
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="facts")
        self._tick = QTimer(self)
        self._tick.setSingleShot(True)
        self._tick.setInterval(120)
        self._tick.timeout.connect(self.ready.emit)
        self._got.connect(self._tick.start, Qt.ConnectionType.QueuedConnection)

    def get(self, key):
        with self._lock:
            if key in self._known:
                return self._known[key]
            if key in self._asked:
                return None
            self._asked.add(key)
        if not self._lookup_off:                          # found on an earlier launch: there on the first paint
            found, kept = self._kept(key)
            if found:
                with self._lock:
                    self._known[key] = kept
                return kept
        self._pool.submit(self._work, key)
        return None

    def _kept(self, key) -> tuple[bool, object]:
        """(whether the store holds a still-good value for `key`, the value)."""
        if self._store is None:
            return False, None
        import facts_store
        kept = self._store.get(self._kind, key)
        if not facts_store.FactsStore.known(kept):
            return False, None
        if isinstance(kept, list):
            kept = tuple(kept)
        return (True, kept) if facts_store.valid(self._kind, kept) else (False, None)

    def left(self) -> int:
        """How many asked-for facts are still being read."""
        with self._lock:
            return max(0, len(self._asked) - len(self._known))

    def _work(self, key) -> None:
        if self._lookup_off:
            try:
                found, kept = self._kept(key)
            except Exception:  # noqa: BLE001 — a store that can't answer: read the file
                found, kept = False, None
            if found:
                with self._lock:
                    self._known[key] = kept
                self._got.emit()
                return
        try:
            value = self._read(key)
        except Exception:  # noqa: BLE001 — a fact that can't be read is just not shown
            value = None
        with self._lock:
            self._known[key] = value
        if self._store is not None and value is not None:   # nothing found isn't kept: it may have been a slow
            self._store.put(self._kind, key, value)          # drive or a moment's error, so it's asked again next time
        self._got.emit()


def _read_duration(key) -> float | None:
    return media_info.video_duration(key[0])


def _read_cover(key) -> tuple[str, float] | None:
    """The first photo or video in a folder (by name, hidden files left out) — in its subfolders when it holds
    only folders — with its modified time."""
    import folder_covers
    path = folder_covers.first_media(key[0], kind_of, natural_key)
    if path is None:
        return None
    try:
        return path, os.stat(path).st_mtime
    except OSError:
        return None


class CoverMovies(QObject):
    """Folder covers that are animated GIFs (gif_cover.py), playing on the tiles that are on screen.

    A tile asks for `frame(file, viewport, rect)` each time it's painted and gets the frame the GIF is on; when
    the GIF moves to its next frame, just the rectangles that showed it are painted again. A GIF nobody has asked
    for in a couple of seconds is stopped and let go, and at most `MOST` play at once (the rest show their still
    thumbnail) — a folder of a hundred GIF covers mustn't cost a hundred decoders."""
    MOST = 14
    SIDE = 420                               # frames are decoded no larger than this a side
    IDLE = 2.5

    def __init__(self) -> None:
        super().__init__()
        self.movies: dict[str, QMovie] = {}
        self.seen: dict[str, float] = {}
        self.where: dict[str, dict[int, tuple]] = {}       # file → {id(viewport): (viewport, rect, when)}
        self.on = str(app_identity.settings().value("covers/animate", "true")) != "false"
        self._sweep = QTimer(self)
        self._sweep.setInterval(1500)
        self._sweep.timeout.connect(self.sweep)

    def set_on(self, on: bool) -> None:
        self.on = bool(on)
        app_identity.settings().setValue("covers/animate", "true" if on else "false")
        if not on:
            for file in list(self.movies):
                self._drop(file)
        covers_changed()

    def frame(self, file: str, viewport, rect: QRect) -> QPixmap | None:
        """The frame `file` is on, for the tile at `rect` of `viewport` — None when it isn't playing (too many
        are, animation is off, or it isn't a GIF Qt can play): the tile then shows the still."""
        if not self.on or viewport is None:
            return None
        now = time.monotonic()
        movie = self.movies.get(file)
        if movie is None:
            if len(self.movies) >= self.MOST:
                return None
            movie = QMovie(file)
            if not movie.isValid() or movie.frameCount() == 1:
                movie.deleteLater()
                return None
            size = QImageReader(file).size()
            if size.isValid() and max(size.width(), size.height()) > self.SIDE:
                movie.setScaledSize(size.scaled(self.SIDE, self.SIDE, Qt.AspectRatioMode.KeepAspectRatio))
            movie.frameChanged.connect(lambda _n, f=file: self._moved(f))
            self.movies[file] = movie
            movie.start()
            if not self._sweep.isActive():
                self._sweep.start()
        self.seen[file] = now
        self.where.setdefault(file, {})[id(viewport)] = (viewport, QRect(rect), now)
        pm = movie.currentPixmap()
        return pm if not pm.isNull() else None

    def _moved(self, file: str) -> None:
        now = time.monotonic()
        for key, (viewport, rect, when) in list(self.where.get(file, {}).items()):
            if now - when > self.IDLE:
                self.where[file].pop(key, None)            # that tile has scrolled away (or its view has gone)
                continue
            try:
                viewport.update(rect)
            except RuntimeError:
                self.where[file].pop(key, None)

    def sweep(self) -> None:
        now = time.monotonic()
        for file in [f for f, at in self.seen.items() if now - at > self.IDLE]:
            self._drop(file)
        if not self.movies:
            self._sweep.stop()

    def _drop(self, file: str) -> None:
        movie = self.movies.pop(file, None)
        self.seen.pop(file, None)
        self.where.pop(file, None)
        if movie is not None:
            movie.stop()
            movie.deleteLater()

    def forget(self) -> None:
        """Covers changed: whatever is playing is started afresh the next time it's painted."""
        for file in list(self.movies):
            self._drop(file)


COVER_MOVIES: CoverMovies | None = None


def _tile_of(option) -> tuple | None:
    """(the viewport a delegate is painting on, the tile's rectangle) — where an animated cover plays."""
    view = getattr(option, "widget", None)
    try:
        return (view.viewport(), option.rect) if view is not None else None
    except (AttributeError, RuntimeError):
        return None


def cover_movies() -> CoverMovies:
    global COVER_MOVIES
    if COVER_MOVIES is None:
        COVER_MOVIES = CoverMovies()
    return COVER_MOVIES


def folder_picture(path: str, mtime: int, tile: tuple | None = None) -> QPixmap | None:
    """What a folder shows instead of a plain folder icon: the cover chosen for it — here or in the iPhone app
    (folder_covers.py) — else the first photo or video in it. None while it's being made, or when the folder
    holds no pictures. `mtime`: the folder's own, so a folder that gains a first photo gets its picture.
    `tile` — (the view's viewport, the tile's rectangle): a cover that's an animated GIF plays there
    (`CoverMovies`); without it, or when it can't play, its first frame is the picture."""
    if THUMBS is None:
        return None
    import folder_covers
    cover = folder_covers.default().cover(path)
    if cover is None:
        cover = facts()[1].get((path, mtime))
    if not cover:
        return None
    if tile is not None and cover[0].lower().endswith(".gif"):
        moving = cover_movies().frame(cover[0], tile[0], tile[1])
        if moving is not None:
            return moving
    return THUMBS.get(cover[0], cover[1])


def covers_changed() -> None:
    """A folder's cover was set or removed: every pane shows it."""
    if COVER_MOVIES is not None:
        COVER_MOVIES.forget()
    for w in QApplication.topLevelWidgets():
        for pane in w.findChildren(Pane):
            pane.grid.viewport().update()
            pane.list.viewport().update()
            pane.bubbles.refresh()


def _read_spec(key) -> tuple[int, int, bool] | None:
    return media_info.spec(key[0], kind_of(key[0]))


def taken_of(path: str, mtime: float | None = None) -> float | None:
    """When the photo or video was taken (Unix time): the date inside it — EXIF, or the movie's own — else the
    file's modified date, as the viewer's Info ▸ Age reckons it. Read once and kept between launches (facts
    "taken", by path + modified time). Safe on worker threads — an Age is worked out for a whole folder at once."""
    try:
        if mtime is None:
            mtime = os.stat(path).st_mtime
    except OSError:
        return None
    key = (path, int(mtime))
    try:
        import facts_store
        store = facts_store.default()
        kept = store.get("taken", key)
        if facts_store.FactsStore.known(kept) and isinstance(kept, (int, float)):
            return float(kept) or float(mtime)
    except Exception:  # noqa: BLE001 — no store: read the file
        store = None
    kind = kind_of(path)
    try:
        when = media_info.image_info(path).get("taken") if kind == "image" else \
            media_info.video_info(path).get("created") if kind == "video" else None
    except Exception:  # noqa: BLE001 — a file that can't be read has only its file date
        when = None
    if store is not None:
        store.put("taken", key, float(when) if when else 0)        # (0: looked, and it says nothing itself)
    return float(when) if when else float(mtime)


def age_of_file(path: str, mtime: float | None = None) -> int | None:
    """The Age of a photo or video — whole years from the birthday set on a folder above it to when it was taken;
    None without a birthday there (the file isn't read then), or from before it."""
    try:
        import birthdays
        found = birthdays.default().for_file(path)
        if found is None:
            return None
        taken = taken_of(path, mtime)
        return birthdays.years_between(found[0], taken) if taken else None
    except Exception:  # noqa: BLE001 — an Age is a nicety
        return None


class AgePass(QObject):
    """The ages of every photo and video under a folder that has a birthday above it (the iPhone's `agedMedia`),
    counted on worker threads: `progress` ({age: how many}, files looked at) as it goes, `finished` at the end."""
    progress = Signal(object, int)         # (object: a dict keyed by numbers doesn't survive as a Qt map)
    finished = Signal(object, int)
    CAP = 250_000

    def __init__(self, folder: str) -> None:
        super().__init__()
        self.folder = folder
        self.stop = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, name="ages", daemon=True).start()

    def _run(self) -> None:
        from concurrent.futures import ThreadPoolExecutor
        counts: dict[int, int] = {}
        looked = 0
        said = time.monotonic()
        try:
            with ThreadPoolExecutor(max_workers=4, thread_name_prefix="age") as pool:
                for directory, dirs, files in os.walk(self.folder):
                    if self.stop.is_set() or looked >= self.CAP:
                        break
                    dirs[:] = [d for d in dirs if not d.startswith(".")]
                    media = [os.path.join(directory, f) for f in files if not f.startswith(".")
                             and kind_of(f) != "other"]
                    if not media:
                        continue
                    for age in pool.map(age_of_file, media):
                        looked += 1
                        if age is not None:
                            counts[age] = counts.get(age, 0) + 1
                    if time.monotonic() - said > 0.4:
                        said = time.monotonic()
                        self._emit(self.progress, counts, looked)
        except Exception:  # noqa: BLE001 — a folder that can't be walked just has no ages
            pass
        try:
            import facts_store
            facts_store.default().flush()
        except Exception:  # noqa: BLE001
            pass
        self._emit(self.finished, counts, looked)

    @staticmethod
    def _emit(signal, counts: dict, looked: int) -> None:
        try:
            signal.emit(dict(counts), looked)
        except RuntimeError:                         # the pane closed meanwhile
            pass


def year_of_file(path: str, mtime: float | None = None) -> int | None:
    """The year a photo or video was taken — the date inside it, else its file date (`taken_of`; the iPhone's
    `year(of:)`); any other file's, by its date. None when the file can't be read at all."""
    when = taken_of(path, mtime)
    if not when:
        return None
    try:
        return datetime.datetime.fromtimestamp(when).year
    except (OverflowError, OSError, ValueError):
        return None


def _nfc(path: str) -> str:
    return path if path.isascii() else unicodedata.normalize("NFC", path)


class YearPass(QObject):
    """Filter ▸ Year's count, on worker threads: the year of every file under a folder — the folder's own files
    first, then each folder inside it, whole. `progress` / `finished` carry ({year: how many, subfolders
    included}, {path: a file's year, or the set of years a folder inside holds}, files looked at); a folder's set
    is sent once its whole tree has been looked at, so until then it stays in the listing (as on the iPhone)."""
    progress = Signal(object, object, int)
    finished = Signal(object, object, int)
    CAP = 250_000

    def __init__(self, folder: str) -> None:
        super().__init__()
        self.folder = folder
        self.stop = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, name="years", daemon=True).start()

    def _run(self) -> None:
        from concurrent.futures import ThreadPoolExecutor
        counts: dict[int, int] = {}
        delta: dict[str, object] = {}
        looked = 0
        said = time.monotonic()

        def note(paths: list[str], pool) -> set[int]:
            nonlocal looked
            got = set()
            for path, year in zip(paths, pool.map(year_of_file, paths)):
                looked += 1
                if year is not None:
                    counts[year] = counts.get(year, 0) + 1
                    got.add(year)
                    delta[_nfc(path)] = year          # (every file: a search's results under here are filtered too)
            return got

        try:
            with ThreadPoolExecutor(max_workers=4, thread_name_prefix="year") as pool:
                entries = sorted(os.scandir(self.folder), key=lambda e: e.name.lower())
                files = [e.path for e in entries if not e.name.startswith(".") and e.is_file()]
                note(files, pool)
                self._emit(self.progress, counts, delta, looked)
                delta = {}
                for sub in (e.path for e in entries if not e.name.startswith(".") and e.is_dir(follow_symlinks=False)):
                    years: set[int] = set()
                    for directory, dirs, names in os.walk(sub):
                        if self.stop.is_set() or looked >= self.CAP:
                            break
                        dirs[:] = [d for d in dirs if not d.startswith(".")]
                        years |= note([os.path.join(directory, f) for f in names if not f.startswith(".")], pool)
                        if time.monotonic() - said > 0.4:
                            said = time.monotonic()
                            self._emit(self.progress, counts, delta, looked)
                            delta = {}
                    if self.stop.is_set() or looked >= self.CAP:
                        break
                    delta[_nfc(sub)] = frozenset(years)
        except Exception:  # noqa: BLE001 — a folder that can't be walked just has no years
            pass
        try:
            import facts_store
            facts_store.default().flush()
        except Exception:  # noqa: BLE001
            pass
        self._emit(self.finished, counts, delta, looked)

    @staticmethod
    def _emit(signal, counts: dict, delta: dict, looked: int) -> None:
        try:
            signal.emit(dict(counts), dict(delta), looked)
        except RuntimeError:                         # the pane closed meanwhile
            pass


def year_ranges(text: str) -> list[tuple[int, int]] | None:
    """`year:` in a search → inclusive (from, to) ranges: "2024", "2020-2023", "2019,2021", ">=2020", "<2015".
    None when it isn't one."""
    out = []
    for part in text.replace(" ", "").split(","):
        m = re.fullmatch(r"(\d{4})(?:-|–|\.\.)(\d{4})", part)
        if m:
            lo, hi = int(m.group(1)), int(m.group(2))
            out.append((min(lo, hi), max(lo, hi)))
            continue
        m = re.fullmatch(r"(>=|<=|>|<)?(\d{4})", part)
        if not m:
            return None
        op, n = m.group(1) or "", int(m.group(2))
        out.append({"": (n, n), ">=": (n, 9999), ">": (n + 1, 9999), "<=": (0, n), "<": (0, n - 1)}[op])
    return out or None


def age_ranges(text: str) -> list[tuple[int, int]] | None:
    """`age:` in a search → inclusive (from, to) ranges: "27", "20-25", "18,21", ">=30", "<10". None when it
    isn't one."""
    out = []
    for part in text.replace(" ", "").split(","):
        m = re.fullmatch(r"(\d{1,3})(?:-|–|\.\.)(\d{1,3})", part)
        if m:
            lo, hi = int(m.group(1)), int(m.group(2))
            out.append((min(lo, hi), max(lo, hi)))
            continue
        m = re.fullmatch(r"(>=|<=|>|<|=)?(\d{1,3})\+?", part)
        if not m:
            return None
        op, n = m.group(1) or ("=" if not part.endswith("+") else ">="), int(m.group(2))
        out.append({"=": (n, n), ">=": (n, 999), ">": (n + 1, 999), "<=": (0, n), "<": (0, n - 1)}[op])
    return out or None


DURATIONS: _Facts | None = None
COVERS: _Facts | None = None
SPECS: _Facts | None = None


def specs() -> _Facts:
    """(path, modified) → (long side, pixels, HDR) of a photo or video — what the resolution and HDR filters go
    by (`res_passes`). Read off the window's thread and kept between launches, like the video lengths; made on
    first use, so it costs nothing until a filter is chosen."""
    global SPECS
    if SPECS is None:
        SPECS = _Facts(_read_spec, kind="spec", lookup_off_thread=True)
    return SPECS


MEDIA_KINDS: _Facts | None = None


def media_kinds() -> _Facts:
    """(path, modified) → the media types a photo or video is ("selfie", "live", "slomo" … — media_types.py),
    what Filter ▸ Media Type goes by. Read off the window's thread and kept between launches, like `specs`;
    made on first use, so it costs nothing until a media type is chosen."""
    global MEDIA_KINDS
    if MEDIA_KINDS is None:
        MEDIA_KINDS = _Facts(_read_media_kinds, kind="media-types", lookup_off_thread=True)
    return MEDIA_KINDS


def _read_media_kinds(key) -> tuple[str, ...] | None:
    return media_types.read(key[0], kind_of(key[0]))


def media_kinds_now(path: str) -> tuple[str, ...]:
    """A file's media types, read here and now if they never were (a search's thread — never the window's)."""
    kind = kind_of(path)
    if kind == "other":
        return ()
    try:
        key = (path, int(os.stat(path).st_mtime))
    except OSError:
        return ()
    store = None
    try:
        import facts_store
        store = facts_store.default()
        kept = store.get("media-types", key)
        if facts_store.FactsStore.known(kept) and isinstance(kept, (list, tuple)):
            return tuple(kept)
    except Exception:  # noqa: BLE001 — no store: read the file
        store = None
    found = media_types.read(path, kind)
    if found is not None and store is not None:
        store.put("media-types", key, list(found))
    return found or ()


def facts() -> tuple[_Facts, _Facts]:
    global DURATIONS, COVERS
    if DURATIONS is None:
        DURATIONS, COVERS = _Facts(_read_duration, kind="duration"), _Facts(_read_cover, workers=2, kind="cover")
    return DURATIONS, COVERS


class PhotoDelegate(QStyledItemDelegate):
    """The Photos view — the iPhone app's grid: square tiles a hair apart, each picture cropped to fill its
    square; a video's length bottom left and its play badge bottom right; tags top right (the reaction score
    top left while sorting by it); a folder shows the first photo or video in it, its name across the bottom.
    A selected tile is lightened and carries the iPhone's blue check. `bodies` as GridDelegate's (the tile).
    The space between tiles is the pane's (`photo_gap`, the spacing slider: 0–12, 2 as on the iPhone)."""

    def __init__(self, pane: "Pane") -> None:
        super().__init__(pane)
        self.pane = pane
        self.bodies: dict[str, tuple[QRect, QRect]] = {}

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return self.pane.cell_size()

    @staticmethod
    def draw_cover(p: QPainter, pm: QPixmap, rect: QRect) -> None:
        """`pm` scaled to fill `rect`, its middle kept (the iPhone's aspect-fill)."""
        scale = max(rect.width() / max(pm.width(), 1), rect.height() / max(pm.height(), 1))
        sw, sh = rect.width() / scale, rect.height() / scale
        p.drawPixmap(QRectF(rect), pm, QRectF((pm.width() - sw) / 2, (pm.height() - sh) / 2, sw, sh))

    def paint(self, p: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        model = self.pane.model
        path = model.filePath(index)
        is_dir = model.isDir(index)
        kind = "folder" if is_dir else kind_of(path)
        gap = self.pane.photo_gap
        r = option.rect.adjusted(0, 0, -gap, -gap)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        durations, _covers = facts()
        p.save()
        p.setClipRect(option.rect)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.fillRect(r, QColor("#2C2C2E") if THEME.dark else QColor("#E5E5EA"))
        pic = None
        if THUMBS is not None:
            if is_dir:
                if self.pane.folder_covers:
                    pic = folder_picture(path, model.lastModified(index).toSecsSinceEpoch(), _tile_of(option))
            elif kind != "other":
                pic = THUMBS.get(path, model.lastModified(index).toSecsSinceEpoch())
        mtime = model.lastModified(index).toSecsSinceEpoch()
        if pic is not None:
            fade = THUMBS.opacity(path, mtime) if not is_dir and THUMBS is not None else 1.0
            p.setOpacity(fade)
            self.draw_cover(p, pic, r)
            p.setOpacity(1.0)
        elif not is_dir and kind != "other" and THUMBS is not None and not THUMBS.failed(path, mtime):
            pass                                           # still coming: the tile's grey is its placeholder
        else:
            side = int(min(r.width(), r.height()) * (0.42 if is_dir or kind == "other" else 0.3))
            model.fileIcon(index).paint(p, QRect(r.center().x() - side // 2, r.center().y() - side // 2 - (8 if is_dir
                                                 or kind == "other" else 0), side, side))
        small = QFont(option.font)
        small.setPointSizeF(max(8.0, small.pointSizeF() - 1.5))
        small.setWeight(QFont.Weight.DemiBold)
        fm = QFontMetrics(small)
        if is_dir or (kind == "other" and pic is None):
            # A folder's (album's) name: centred, wrapped onto as many as three lines, 5 % smaller than the tiles'
            # other words (Dec 14 — it was one left-aligned line, cut short in the middle).
            name_font = QFont(small)
            name_font.setPointSizeF(max(7.5, small.pointSizeF() * NAME_SCALE))
            nfm = QFontMetrics(name_font)
            plain, suffix = model.fileName(index), model.size_suffix(index)        # (Sort ▸ Show Size)
            room, line = r.width() - 12, nfm.height()
            lines = wrapped(nfm, plain, room, NAME_LINES)
            if suffix:
                lines.append(nfm.elidedText(suffix.strip(), Qt.TextElideMode.ElideRight, room))
            band = line * len(lines) + 14
            grad = QLinearGradient(0, r.bottom() - band, 0, r.bottom())
            grad.setColorAt(0, QColor(0, 0, 0, 0))
            grad.setColorAt(1, QColor(0, 0, 0, 170 if pic is not None else 0))
            p.fillRect(QRect(r.x(), r.bottom() - band, r.width(), band + 1), grad)
            p.setFont(name_font)
            p.setPen(QColor("white") if pic is not None else QColor(THEME.text))
            top = r.bottom() - 5 - line * len(lines)
            for i, text in enumerate(lines):
                p.drawText(QRect(r.x() + 6, top + i * line, room, line),
                           Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, text)
        if kind == "video":
            length = durations.get((path, model.lastModified(index).toSecsSinceEpoch()))
            if length:
                text = media_info.clock(length)
                p.setFont(small)
                tw = fm.horizontalAdvance(text) + 10
                pill = QRectF(r.x() + 5, r.bottom() - fm.height() - 8, tw, fm.height() + 3)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(0, 0, 0, 130))
                p.drawRoundedRect(pill, pill.height() / 2, pill.height() / 2)
                p.setPen(QColor("white"))
                p.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)
            if not selected:
                d = max(14, min(22, r.width() // 6))
                badge = QRectF(r.right() - d - 5, r.bottom() - d - 5, d, d)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(0, 0, 0, 120))
                p.drawEllipse(badge)
                tri = QPainterPath()
                tri.moveTo(badge.left() + d * 0.38, badge.top() + d * 0.28)
                tri.lineTo(badge.left() + d * 0.74, badge.top() + d * 0.5)
                tri.lineTo(badge.left() + d * 0.38, badge.top() + d * 0.72)
                tri.closeSubpath()
                p.setBrush(QColor("white"))
                p.drawPath(tri)
        labels = marks_of(path)
        if labels:                                     # bottom left, past a video's length (a folder's name: top)
            nudge = 0.0
            if kind == "video":
                length = durations.get((path, model.lastModified(index).toSecsSinceEpoch()))
                if length:
                    nudge = fm.horizontalAdvance(media_info.clock(length)) + 14
            draw_labels(p, labels, QRectF(r), "top-left" if is_dir else "bottom-left", nudge)
        tags = tag_store().tags(path, fresh=False)
        if tags:
            d = max(7, min(11, r.width() // 14))
            x = r.right() - 6 - d
            for t in reversed(tags[:3]):
                p.setPen(QPen(QColor(0, 0, 0, 150), 1))
                p.setBrush(QColor(tag_color(t)))
                p.drawEllipse(QRectF(x, r.y() + 6, d, d))
                x -= d * 0.6
        if not is_dir and self.pane.current_sort()[0] == "reactions":
            score = reaction_score(path)
            if score is not None:
                GridDelegate._draw_score(p, score, r, option.font)
        if self.pane.drop_target == path:
            p.setPen(QPen(QColor(THEME.accent), 3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(QRectF(r).adjusted(1.5, 1.5, -1.5, -1.5))
        if selected:
            p.fillRect(r, QColor(255, 255, 255, 70 if not THEME.dark else 55))
            d = max(16, min(24, r.width() // 6))
            ring = QRectF(r.right() - d - 5, r.bottom() - d - 5, d, d)
            p.setPen(QPen(QColor("white"), 1.6))
            p.setBrush(QColor(THEME.accent))
            p.drawEllipse(ring)
            p.setPen(QPen(QColor(THEME.on_accent), max(1.6, d / 10), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                          Qt.PenJoinStyle.RoundJoin))
            p.drawPolyline([QPointF(ring.left() + d * 0.28, ring.top() + d * 0.52),
                            QPointF(ring.left() + d * 0.44, ring.top() + d * 0.68),
                            QPointF(ring.left() + d * 0.74, ring.top() + d * 0.34)])
        p.restore()
        if len(self.bodies) > 20000:
            self.bodies.clear()
        self.bodies[path] = (r.translated(-option.rect.topLeft()), QRect())


class ListDelegate(QStyledItemDelegate):
    def __init__(self, pane: "Pane") -> None:
        super().__init__(pane)
        self.pane = pane

    def paint(self, p: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        if self.pane.drop_target and self.pane.model.filePath(index.siblingAtColumn(0)) == self.pane.drop_target:
            p.save()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(THEME.accent))
            p.drawRect(option.rect)
            p.restore()
            option.palette.setColor(QPalette.ColorRole.Text, QColor(THEME.on_accent))
        tags = []
        score = None
        if index.column() == 0:
            path = self.pane.model.filePath(index)
            tags = tag_store().tags(path, fresh=False)
            if self.pane.current_sort()[0] == "reactions" and not self.pane.model.isDir(index):
                score = reaction_score(path)
        if not tags and score is None:
            super().paint(p, option, index)
            return
        self._paint_with_tags(p, option, index, tags, score)

    def _paint_with_tags(self, p: QPainter, option: QStyleOptionViewItem, index: QModelIndex, tags: list[str],
                         score: int | None = None) -> None:
        """The name column with the file's tags as small chips at its right end (as many as fit in half
        the column, then "+N") — and, while sorting by it, its reaction score first; the name is elided
        before them."""
        f = QFont(option.font)
        f.setPointSizeF(max(7.0, f.pointSizeF() - 1.5))
        fm = QFontMetrics(f)
        room = option.rect.width() // 2
        chips: list[tuple[str, int, str | None]] = []
        total = 0
        if score is not None:
            text = f"\u2665 {compact_count(score)}"
            chips.append((text, fm.horizontalAdvance(text) + 12, None))
            total += chips[-1][1] + 4
        for i, t in enumerate(tags):
            w = fm.horizontalAdvance(t) + 22
            if total + w > room and chips:
                more = f"+{len(tags) - i}"
                chips.append((more, fm.horizontalAdvance(more) + 12, None))
                total += chips[-1][1] + 4
                break
            chips.append((t, w, t))
            total += w + 4
        full = QStyleOptionViewItem(option)
        self.initStyleOption(full, index)
        full.text = ""
        full.icon = QIcon()
        style = option.widget.style() if option.widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, full, p, option.widget)   # the row behind the chips
        name = QStyleOptionViewItem(option)
        name.rect = option.rect.adjusted(0, 0, -(total + 6), 0)
        super().paint(p, name, index)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        h = fm.height() + 4
        x = option.rect.right() - total - 2
        y = option.rect.center().y() - h / 2 + 1
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(f)
        for text, w, tag in chips:
            r = QRectF(x, y, w, h)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 50) if selected else qc(THEME.select_bg))
            p.drawRoundedRect(r, h / 2, h / 2)
            tx = x + 6
            if tag is not None:
                d = h - 9
                p.setBrush(QColor(tag_color(tag)))
                p.drawEllipse(QRectF(x + 6, y + (h - d) / 2, d, d))
                tx = x + 6 + d + 4
            p.setPen(QColor(THEME.on_accent) if selected else QColor(THEME.text))
            p.drawText(QRectF(tx, y, w - (tx - x), h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
            x += w + 4
        p.restore()


class DropMixin:
    """Accept file drops: onto a folder under the cursor, else into the pane's own folder."""

    pane: "Pane"

    def _target(self, event) -> str:
        idx = self.indexAt(event.position().toPoint())  # type: ignore[attr-defined]
        if idx.isValid() and self.pane.model.isDir(idx):
            path = self.pane.model.filePath(idx.siblingAtColumn(0))
            dragged = {u.toLocalFile() for u in event.mimeData().urls()}
            if path not in dragged:
                return path
        return self.pane.location

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls() and not self.pane.is_virtual:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            self.pane.set_drop_highlight(True)
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if not event.mimeData().hasUrls() or self.pane.is_virtual:
            event.ignore()
            return
        super().dragMoveEvent(event)  # type: ignore[misc]   # keeps auto-scroll
        target = self._target(event)
        self.pane.set_drop_target(None if target == self.pane.location else target)
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self.pane.set_drop_target(None)
        self.pane.set_drop_highlight(False)
        event.accept()

    def dropEvent(self, event) -> None:  # noqa: N802
        if self.pane.is_virtual:
            event.ignore()
            return
        target = self._target(event)
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        self.pane.set_drop_target(None)
        self.pane.set_drop_highlight(False)
        event.setDropAction(Qt.DropAction.CopyAction)     # never let the source view "remove" anything
        event.accept()
        if paths and not all(os.path.dirname(p) == target for p in paths):
            QTimer.singleShot(0, lambda: self.pane.dropped.emit(paths, target))


class BoxSelect:
    """Finder's selection box. A drag that starts on the background draws a box and selects what it
    touches (⇧ adds to the selection, ⌘ toggles) — and the background is everywhere but an item's picture
    or name: the space around a thumbnail and beside its name, the other columns of a list row, the empty
    space past the last item. Without it a box could only be started in the sliver of space at the right
    edge, since every tile reaches its neighbours. A plain click in a tile's blank space still picks that
    tile, and a drag from a picture or a name drags the files, as before. The box scrolls the view when
    it's dragged past the top or bottom. Each view says where an item's body is (`on_body`) and what part
    of it a box has to touch (`box_rect`)."""

    pane: "Pane"

    def paintEvent(self, event) -> None:  # noqa: N802 — Qt override
        """The theme's wallpaper (wallpapers.py) under the files — fixed to the view, not scrolling with it, painted
        over the background before the view draws its items."""
        if THEME.wallpaper:
            import wallpapers
            vp = self.viewport()                      # type: ignore[attr-defined]
            painter = QPainter(vp)
            wallpapers.paint(painter, QRectF(vp.rect()), THEME.wallpaper)
            painter.end()
        super().paintEvent(event)                     # type: ignore[misc]

    def _box_init(self) -> None:
        self._band = QRubberBand(QRubberBand.Shape.Rectangle, self.viewport())   # type: ignore[attr-defined]
        self._box_origin: QPoint | None = None        # where the press was, in content coordinates
        self._box_active = False
        self._box_click: QMouseEvent | None = None     # a press in a tile's blank space: a click if no box comes
        self._box_base = QItemSelection()
        self._box_mods = Qt.KeyboardModifier.NoModifier
        self._box_items: list[tuple[QPersistentModelIndex, QRect]] = []
        self._box_rows: list[int] = []
        self._box_last = QPoint()
        self._box_scroll = QTimer(self)                                       # type: ignore[arg-type]
        self._box_scroll.setInterval(30)
        self._box_scroll.timeout.connect(self._box_autoscroll)

    def on_body(self, idx: QModelIndex, pos: QPoint) -> bool:
        raise NotImplementedError

    def box_rect(self, idx: QModelIndex) -> QRect:
        raise NotImplementedError

    def _offset(self) -> QPoint:
        return QPoint(self.horizontalOffset(), self.verticalOffset())      # type: ignore[attr-defined]

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            idx = self.indexAt(pos)                                         # type: ignore[attr-defined]
            if not idx.isValid() or not self.on_body(idx, pos):
                self._box_origin = pos + self._offset()
                self._box_active = False
                self._box_mods = event.modifiers()
                self._box_click = QMouseEvent(event.type(), event.position(), event.globalPosition(),
                                              event.button(), event.buttons(), event.modifiers()) \
                    if idx.isValid() else None
                sm = self.selectionModel()                                  # type: ignore[attr-defined]
                self._box_base = QItemSelection(sm.selection())
                if not idx.isValid() and not self._box_mods & (Qt.KeyboardModifier.ShiftModifier
                                                               | Qt.KeyboardModifier.ControlModifier):
                    sm.clearSelection()                                     # a click on the background
                event.accept()
                return
        super().mousePressEvent(event)                                      # type: ignore[misc]

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._box_origin is None:
            super().mouseMoveEvent(event)                                   # type: ignore[misc]
            return
        self._box_last = event.position().toPoint()
        if not self._box_active:
            if (self._box_last + self._offset() - self._box_origin).manhattanLength() \
                    < QApplication.startDragDistance():
                return
            self._box_start()
        self._box_update()
        vp = self.viewport().rect()                                         # type: ignore[attr-defined]
        outside = self._box_last.y() < vp.top() + 2 or self._box_last.y() > vp.bottom() - 2
        if outside and not self._box_scroll.isActive():
            self._box_scroll.start()
        elif not outside:
            self._box_scroll.stop()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._box_origin is None:
            super().mouseReleaseEvent(event)                                # type: ignore[misc]
            return
        active, click = self._box_active, self._box_click
        self._box_end()
        if not active and click is not None:                                # a click in a tile's blank space
            super().mousePressEvent(click)                                  # type: ignore[misc]
            super().mouseReleaseEvent(event)                                # type: ignore[misc]

    def _box_start(self) -> None:
        self._box_active = True
        self._box_click = None
        self._box_cache()

    def _box_cache(self) -> None:
        """Every item's box target, in content coordinates — made once per box, not per mouse move."""
        model, root, off = self.model(), self.rootIndex(), self._offset()   # type: ignore[attr-defined]
        self._box_items = []
        for row in range(model.rowCount(root)):
            idx = model.index(row, 0, root)
            self._box_items.append((QPersistentModelIndex(idx), self.box_rect(idx).translated(off)))

    def _box_update(self) -> None:
        off = self._offset()
        box = QRect(self._box_origin, self._box_last + off).normalized()
        self._band.setGeometry(box.translated(-off))
        self._band.show()
        if len(self._box_items) != self.model().rowCount(self.rootIndex()):   # type: ignore[attr-defined]
            self._box_cache()                                               # files came or went meanwhile
        rows = [i for i, (_p, r) in enumerate(self._box_items) if r.intersects(box)]
        if rows == self._box_rows:
            return
        self._box_rows = rows
        hits = QItemSelection()
        start = prev = None
        for i in rows + [None]:                                             # runs of rows → one range each
            if i is not None and prev is not None and i == prev + 1:
                prev = i
                continue
            if start is not None:
                a, b = QModelIndex(self._box_items[start][0]), QModelIndex(self._box_items[prev][0])
                if a.isValid() and b.isValid():                         # whole rows, as the selection holds them
                    hits.select(a, b.siblingAtColumn(b.model().columnCount(b.parent()) - 1))
            start = prev = i
        sm = self.selectionModel()                                          # type: ignore[attr-defined]
        flags = QItemSelectionModel.SelectionFlag
        if self._box_mods & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier):
            merged = QItemSelection(self._box_base)
            merged.merge(hits, flags.Select if self._box_mods & Qt.KeyboardModifier.ShiftModifier else flags.Toggle)
            sm.select(merged, flags.ClearAndSelect | flags.Rows)
        else:
            sm.select(hits, flags.ClearAndSelect | flags.Rows)

    def _box_autoscroll(self) -> None:
        if not self._box_active:
            self._box_scroll.stop()
            return
        pos = self.viewport().mapFromGlobal(QCursor.pos())                  # type: ignore[attr-defined]
        vp = self.viewport().rect()                                         # type: ignore[attr-defined]
        dy = pos.y() - vp.bottom() if pos.y() > vp.bottom() else pos.y() - vp.top() if pos.y() < vp.top() else 0
        if not dy:
            self._box_scroll.stop()
            return
        bar = self.verticalScrollBar()                                      # type: ignore[attr-defined]
        per_pixel = self.verticalScrollMode() == QAbstractItemView.ScrollMode.ScrollPerPixel   # type: ignore[attr-defined]
        step = max(2, min(abs(dy), 60)) if per_pixel else 1
        bar.setValue(bar.value() + (step if dy > 0 else -step))
        self._box_last = pos
        self._box_update()

    def _box_end(self) -> None:
        self._box_scroll.stop()
        self._band.hide()
        self._box_origin = None
        self._box_active = False
        self._box_click = None
        self._box_items = []
        self._box_rows = []


class GridView(BoxSelect, DropMixin, QListView):
    def __init__(self, pane: "Pane") -> None:
        super().__init__(pane)
        self.pane = pane
        self._box_init()
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setWrapping(True)
        self.setUniformItemSizes(True)
        self.setSpacing(0)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setSelectionRectVisible(True)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.setMouseTracking(True)
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover)     # the delegate draws the pointer's tile
        self._pinch = 0.0                                             # a trackpad pinch's scale, not yet a step

    def _column(self, idx: QModelIndex) -> QRect:
        """A tile's picture-and-name column: the thumbnail's square and the two lines under it."""
        r = self.visualRect(idx)
        s, pad = self.pane.picture_px(), self.pane.tile_pad()
        return QRect(r.x() + (r.width() - s) // 2, r.y() + pad, s, r.height() - 2 * pad)

    def on_body(self, idx: QModelIndex, pos: QPoint) -> bool:
        if self.pane.photos:
            # The Photos view: tiles touch, so a drag from an unselected tile selects across tiles (the
            # iPhone's drag-to-select); a drag from a selected one drags the files.
            return self.selectionModel().isSelected(idx)
        r = self.visualRect(idx)
        drawn = self.itemDelegate().bodies.get(self.pane.model.filePath(idx))
        if drawn is None:                                    # not painted yet: its column
            return self._column(idx).contains(pos)
        rel = pos - r.topLeft()
        picture, name = drawn
        return picture.adjusted(-2, -2, 2, 2).contains(rel) or name.contains(rel)

    def box_rect(self, idx: QModelIndex) -> QRect:
        return self.visualRect(idx) if self.pane.photos else self._column(idx)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if getattr(self.pane, "photos", False) or (hasattr(self.pane, "gap") and self.pane.tight()):
            self.pane._relayout()                     # whole columns across the width, as on the iPhone


class ListView(BoxSelect, DropMixin, QTreeView):
    def __init__(self, pane: "Pane") -> None:
        super().__init__(pane)
        self.pane = pane
        self._box_init()
        self.setRootIsDecorated(False)
        self.setItemsExpandable(False)
        self.setUniformRowHeights(True)
        self.setAlternatingRowColors(True)
        self.setSortingEnabled(False)              # the pane sorts (its header click → Pane._header_sort)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.setIconSize(QSize(18, 18))
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

    def on_body(self, idx: QModelIndex, pos: QPoint) -> bool:
        """A row's icon and name are the item; its other columns and the space after the name are not."""
        if idx.column() != 0:
            return False
        r = self.visualRect(idx)
        name = self.pane.model.shown_name(idx)
        return pos.x() <= r.x() + self.iconSize().width() + 16 + QFontMetrics(self.font()).horizontalAdvance(name)

    def box_rect(self, idx: QModelIndex) -> QRect:
        """A box takes every row it reaches, wherever across the row it is."""
        r = self.visualRect(idx)
        return QRect(-(1 << 24), r.y(), 1 << 25, r.height())


# ============================================================================ search & collections


VIDEOS = app_identity.URL + "videos"               # the "All Videos" collection
SEARCH = app_identity.URL + "search/"               # + a number: one search's results (see Pane.searches)
EMPTY = app_identity.URL + "empty"                 # the "Empty Folders" collection (see empty_roots)
TAG = app_identity.URL + "tag/"                    # + a tag: every file carrying it (see TagScanner)
LABEL = app_identity.URL + "label/"                # + "favorite" / "ai": the iPhone app's Favorites and To AI
_R_PATH, _R_MTIME, _R_SIZE, _R_ISDIR = 258, 259, 260, 261    # roles on a results row (256/257: the sidebar's)
KIND_EXT = {
    "image": IMAGE_EXT, "video": VIDEO_EXT, "raw": set(media_types.RAW_EXTS), "pdf": {".pdf"},
    "audio": {".mp3", ".m4a", ".aac", ".wav", ".flac", ".aiff", ".aif", ".ogg", ".opus"},
    "document": {".txt", ".rtf", ".md", ".doc", ".docx", ".pages", ".numbers", ".key", ".xls", ".xlsx",
                 ".ppt", ".pptx", ".csv"},
    "archive": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".dmg", ".iso"},
}
KIND_LABELS = [("", "Any kind"), ("image", "Images"), ("video", "Videos"), ("raw", "RAW photos"), ("pdf", "PDFs"),
               ("audio", "Audio"), ("document", "Documents"), ("archive", "Archives")]
KIND_NAMES = {".mov": "QuickTime movie", ".mp4": "MPEG-4 movie", ".m4v": "MPEG-4 movie", ".avi": "AVI movie",
              ".mkv": "Matroska video", ".webm": "WebM video", ".3gp": "3GPP movie", ".mts": "AVCHD video",
              ".m2ts": "AVCHD video", ".wmv": "Windows Media video", ".jpg": "JPEG image", ".jpeg": "JPEG image",
              ".png": "PNG image", ".heic": "HEIC image", ".heif": "HEIF image", ".gif": "GIF image",
              ".tif": "TIFF image", ".tiff": "TIFF image", ".webp": "WebP image", ".avif": "AVIF image",
              ".bmp": "Bitmap image", ".dng": "DNG raw image", ".cr2": "Canon raw image", ".cr3": "Canon raw image",
              ".nef": "Nikon raw image", ".arw": "Sony raw image", ".raf": "Fujifilm raw image",
              ".orf": "Olympus raw image", ".rw2": "Panasonic raw image", ".pdf": "PDF document",
              ".zip": "ZIP archive", ".mp3": "MP3 audio", ".m4a": "AAC audio", ".wav": "WAV audio"}
_SKIP_TOP = {"Library"}                           # directly under the home folder: caches, Mail, app data…
_SKIP_ANYWHERE = {"node_modules"}
_BUNDLE_EXT = {".app", ".photoslibrary", ".imovielibrary", ".fcpbundle", ".fcpcache", ".tvlibrary",
               ".musiclibrary", ".bundle", ".framework", ".xcarchive", ".playground", ".pkg", ".lrlibrary"}
SORT_KEYS = [("name", "Name"), ("kind", "Kind"), ("modified", "Date Modified"), ("created", "Date Created"),
             ("added", "Date Added"), ("size", "Size"), ("length", "Video Length"), ("reactions", "Reactions / Likes")]
DATE_KEYS = {"modified", "created", "added"}
HIGH_FIRST = DATE_KEYS | {"reactions"}            # keys the menu sorts highest / newest first


def reaction_score(path: str) -> int | None:
    """A SimpCity download's reaction score (from its folder's `.simpcity.json` — simpcity.folder_scores), or a
    TikTok video's like count (its folder's `.tiktok.json`, else what the iPhone app's backup noted —
    tiktok.likes_of); None for anything else."""
    try:
        import simpcity
        score = simpcity.score_of(path)
    except ImportError:
        score = None
    if score is None:
        try:
            import tiktok
            score = tiktok.likes_of(path)
        except Exception:  # noqa: BLE001
            score = None
    return score


def compact_count(n: int) -> str:
    """1234 → "1.2K", 1500000 → "1.5M" (a tile has little room)."""
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"
    if n >= 10_000:
        return f"{n // 1000}K"
    if n >= 1000:
        return f"{n / 1000:.1f}".rstrip("0").rstrip(".") + "K"
    return str(n)
_COLUMN_KEY = {0: "name", 1: "size", 2: "kind", 3: "modified"}      # the list view's columns
_KEY_COLUMN = {v: k for k, v in _COLUMN_KEY.items()}
SIZE_FILTERS = [("", "Any size"), ("empty", "Empty (0 KB)"), ("<1m", "Under 1 MB"), (">=1m", "1 MB or more"),
                (">=10m", "10 MB or more"), (">=100m", "100 MB or more"), (">=1g", "1 GB or more")]
# The iPhone app's Type and Format filters (`TypeFilter`, `FormatFilter` in Models.swift): what they offer and,
# for Format, the extensions each matches. Either one shows files only, as on the iPhone.
TYPE_FILTERS = [("", "All"), ("photo", "Photos"), ("video", "Videos"), ("screenshot", "Screenshots")]
FORMAT_FILTERS = [
    ("", "All", frozenset()),
    ("jpeg", "JPEG", frozenset({".jpg", ".jpeg", ".jpe"})),
    ("png", "PNG", frozenset({".png"})),
    ("heif", "HEIF", frozenset({".heic", ".heif", ".hif", ".heics"})),
    ("raw", "RAW", frozenset({".dng", ".raw", ".cr2", ".cr3", ".nef", ".arw", ".raf", ".rw2", ".orf", ".srw", ".pef",
                              ".sr2", ".3fr", ".erf", ".nrw"})),
    ("gif", "GIF", frozenset({".gif"})),
    ("mov", "MOV", frozenset({".mov", ".qt"})),
    ("mp4", "MP4", frozenset({".mp4", ".m4v"})),
    ("avi", "AVI", frozenset({".avi"})),
]
# The iPhone's resolution filters (`VideoRes`, `ImageRes`): a video by its long side — 4K is 3840 and up, 1080p
# 1920 and up, 720p 1280 and up, Low-Res the rest (`media_info.video_res`) — and a photo by its pixels, 2MP+ or
# Low-Res. 12MP+ and 48MP+ are this app's own, for telling full-size camera photos from saved copies.
# Items — files and folders alike — by what's been put on them: the Favorite label, or any tag at all.
LABEL_FILTERS = [("", "Everything"), ("favorite", "Favorites"), ("tagged", "Tagged"), ("untagged", "Not Tagged")]
# Folders by whether they're a Favorite (the heart, shared with the iPhone): files are never touched by it.
FOLDER_FAV_FILTERS = [("", "All"), ("show", "Show Favorites"), ("hide", "Hide Favorites")]
VIDEO_RES_FILTERS = [("", "All"), ("4k", "4K"), ("1080p", "1080p"), ("720p", "720p"), ("low", "Low-Res")]
IMAGE_RES_FILTERS = [("", "All"), ("48mp", "48MP+"), ("12mp", "12MP+"), ("2mp", "2MP+"), ("low", "Low-Res")]
# The Photos app's Media Types, each told from what the camera wrote into the file (media_types.py — the
# iPhone's `MediaTypes.swift` goes by the same rules).
MEDIA_TYPE_FILTERS = [("", "All")] + media_types.TYPES
MEDIA_TYPE_TIPS = {
    "selfie": "Photos and videos taken with the front camera",
    "live": "Live Photos — a photo with its few seconds of video beside it",
    "portrait": "Photos taken in Portrait mode",
    "panorama": "Panoramas — a camera's sweep, at least twice as long as it is high",
    "slomo": "Videos recorded at 120 frames a second or more",
    "burst": "Photos that were part of a burst",
    "screenshot": "Screenshots of an iPhone, iPad or Mac screen",
    "screenrec": "Recordings of an iPhone, iPad or Mac screen",
    "raw": "RAW photos (DNG, ProRAW and cameras' own)",
}
IMAGE_RES_FLOOR = {"48mp": 48_000_000, "12mp": 12_000_000, "2mp": media_info.LOW_RES_PIXELS}


def res_passes(kind: str, spec: tuple | None, video_res: str, image_res: str, hdr_only: bool) -> bool:
    """Whether a file gets through the resolution / HDR filters — the iPhone's `passesAdvanced`: only photos and
    videos whose size has been read; HDR narrows whatever else is chosen; a video resolution and a photo
    resolution chosen together show both kinds (each by its own), one alone shows only its kind."""
    if spec is None or kind not in ("image", "video"):
        return False
    long_side, pixels, hdr = spec
    if hdr_only and not hdr:
        return False
    if not (video_res or image_res):
        return True
    if kind == "video":
        return media_info.video_res(long_side) == video_res if video_res else not image_res
    if not image_res:
        return not video_res
    if image_res == "low":
        return pixels < media_info.LOW_RES_PIXELS
    return pixels >= IMAGE_RES_FLOOR[image_res]


PLACES_CAP = 30000                     # more files than this in one listing → "open a subfolder" (the iPhone's is 8,000:
                                       # naming is instant here — the table ships with the app)


def place_filter_name(value: str) -> str:
    """A Location filter's value as words: a label is itself; "@cc:FR" is France; "@region:US.NY" is New York."""
    if not value.startswith("@"):
        return value
    kind, _, key = value[1:].partition(":")
    try:
        if kind == "bins":                           # spots picked on the map: named after the first, "and around"
            spots = [b for b in key.split(";") if b]
            label = places.shared().bin_label(spots[0]) if spots else ""
            return (f"{label} and around" if len(spots) > 1 else label) if label else "the spot on the map"
        if kind == "cc":
            return geo_names.country_name(key) or key
        t = geo_names.table()
        return t.region_names[t.regions.index(key)] or key
    except Exception:  # noqa: BLE001 — no table: the code
        return key


def type_of(path: str) -> str:
    """"photo", "video", "screenshot" or "" — the iPhone's `TypeFilter` (a screenshot is a PNG, or a photo with
    "screenshot" in its name)."""
    kind = kind_of(path)
    if kind == "video":
        return "video"
    if kind == "image":
        name = os.path.basename(path)
        return "screenshot" if name.lower().endswith(".png") or "screenshot" in name.lower() else "photo"
    return ""


_UNITS = {"b": 1, "k": 1024, "kb": 1024, "m": 1024 ** 2, "mb": 1024 ** 2, "g": 1024 ** 3, "gb": 1024 ** 3,
          "t": 1024 ** 4, "tb": 1024 ** 4}


def parse_size(text: str) -> int | None:
    """"100mb", "1.5 GB", "0", "empty" → bytes; None when it isn't a size."""
    t = text.strip().lower().replace(" ", "")
    if t in ("0", "empty", "zero"):
        return 0
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([kmgt]?b?)", t)
    if not m:
        return None
    return int(float(m.group(1)) * _UNITS.get(m.group(2) or "b", 1))


def size_bounds(spec: str) -> tuple[int | None, int | None] | None:
    """A size spec ("empty", "<1m", ">=10m", ">100mb", "<=2gb") → (min, max) in bytes, inclusive;
    None when it means any size."""
    t = spec.strip().lower().replace(" ", "")
    if not t:
        return None
    if t in ("empty", "0", "zero"):
        return (0, 0)
    m = re.fullmatch(r"(>=|<=|>|<|=)?(.+)", t)
    op, n = (m.group(1) or "="), parse_size(m.group(2)) if m else None
    if n is None:
        return None
    if op == ">":
        return (n + 1, None)
    if op == ">=":
        return (n, None)
    if op == "<":
        return (None, max(n - 1, 0))
    if op == "<=":
        return (None, n)
    return (n, n)


def size_label(bounds: tuple[int | None, int | None] | None) -> str:
    if bounds is None:
        return ""
    lo, hi = bounds
    if lo == 0 and hi == 0:
        return "empty"
    if lo is not None and hi is None:
        return f"{human(lo)} or more"
    if lo is None and hi is not None:
        return f"under {human(hi + 1)}"
    return f"{human(lo or 0)}–{human(hi or 0)}"


def mac_roots() -> list[Path]:
    """What "This Mac" means to a search and to All Videos: the home folder, where files live (the
    system, apps and ~/Library hold nothing you'd move to the SSD). PHOTO_BROWSER_SEARCH_ROOTS=a:b
    overrides it (tests)."""
    env = os.environ.get("PHOTO_BROWSER_SEARCH_ROOTS")
    return [Path(p) for p in env.split(":") if p] if env else [Path.home()]


def empty_roots() -> list[Path]:
    """Where the sidebar looks for empty folders: Documents, Pictures, Movies and Downloads — the
    places downloads and exports pile up and leave husks behind. PHOTO_BROWSER_EMPTY_ROOTS=a:b
    overrides it (tests)."""
    env = os.environ.get("PHOTO_BROWSER_EMPTY_ROOTS")
    if env:
        return [Path(p) for p in env.split(":") if p]
    home = Path.home()
    return [home / n for n in ("Documents", "Pictures", "Movies", "Downloads") if (home / n).is_dir()]


def kind_name(path: str, is_dir: bool) -> str:
    if is_dir:
        return "Folder"
    ext = os.path.splitext(path)[1].lower()
    return KIND_NAMES.get(ext, f"{ext[1:].upper()} file" if ext else "File")


def natural_key(name: str) -> list:
    """Finder's order: IMG_2 before IMG_10, case ignored."""
    return [int(t) if i % 2 else t.lower() for i, t in enumerate(re.split(r"(\d+)", name))]


_libc = None


def added_time(path: str) -> float | None:
    """When the file arrived in its folder (Finder's "Date Added"), which macOS keeps per file
    (ATTR_CMN_ADDEDTIME); None where it isn't kept — other systems, exFAT drives."""
    global _libc
    if not IS_MAC:
        return None
    try:
        import ctypes
        import ctypes.util
        if _libc is None:
            _libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)

        class AttrList(ctypes.Structure):
            _fields_ = [("bitmapcount", ctypes.c_ushort), ("reserved", ctypes.c_uint16),
                        ("commonattr", ctypes.c_uint32), ("volattr", ctypes.c_uint32), ("dirattr", ctypes.c_uint32),
                        ("fileattr", ctypes.c_uint32), ("forkattr", ctypes.c_uint32)]

        attrs = AttrList(5, 0, 0x10000000, 0, 0, 0, 0)           # ATTR_BIT_MAP_COUNT, ATTR_CMN_ADDEDTIME
        buf = ctypes.create_string_buffer(20)                     # u_int32 length + struct timespec
        if _libc.getattrlist(path.encode("utf-8"), ctypes.byref(attrs), buf, 20, 1) != 0:   # FSOPT_NOFOLLOW
            return None
        length, sec, nsec = struct.unpack("<Iqq", buf.raw)
        return sec + nsec / 1e9 if length >= 20 and sec > 0 else None
    except Exception:  # noqa: BLE001 — any trouble just means "not known"
        return None


def file_times(path: str) -> tuple[float, float]:
    """(created, added): when the file was made, and when it came into this folder. Where a system
    or drive doesn't keep one, the other stands in (then the modification date)."""
    try:
        st = os.stat(path)
    except OSError:
        return (0.0, 0.0)
    created = getattr(st, "st_birthtime", None) or st.st_mtime
    added = added_time(path)
    return (created, added or created)


# The search's street-level keys (streets.py) and the kind of name each asks for.
STREET_KEYS = {"street": "street", "road": "street", "address": "street", "addr": "street",
               "area": "area", "neighborhood": "area", "neighbourhood": "area", "district": "area",
               "landmark": "sight", "poi": "sight", "sight": "sight", "venue": "sight",
               "zip": "zip", "zipcode": "zip", "postcode": "zip", "postal": "zip"}
STREET_KINDS = {"street", "area", "sight", "zip"}


class Query:
    """What a search looks for (the field's language is described in search_query.py): words and "phrases"
    that must all be in the name or among the file's tags, -words that mustn't, tags (tag:beach, #beach),
    labels (is:favorite, is:ai, is:tagged, is:untagged), a folder it's inside (in:seligman), a modified date
    (date:2020-06, before:2021, after:2020), extensions (".heic", "*.mov", "ext:mp4,mov"), a kind
    ("kind:video", or the Kind menu) and a size ("size:>100mb", "size:<1gb", "size:0"). All of it must match.
    Names are matched without regard to case, accents or separators ("img 1003" finds IMG_1003.jpg)."""

    def __init__(self, text: str = "", kind: str = "") -> None:
        self.text = text.strip()
        self.words: list[str] = []                             # folded: each in the name, or a tag
        self.without: list[str] = []                           # folded: none of these
        self.tags: list[tuple[str, bool]] = []                 # (tag, "starts with" rather than "is")
        self.without_tags: list[tuple[str, bool]] = []
        self.states: list[tuple[str, bool]] = []               # ("favorite" | "ai" | "tagged", wanted)
        self.inside: list[str] = []                            # folded: in the name of a folder it's in
        self.dates: tuple[float | None, float | None] | None = None      # modified: [from, before)
        self.exts: set[str] = set()
        self.not_exts: set[str] = set()                         # "-ext:mov", "-kind:video"
        self.not_inside: list[str] = []                        # "-in:trash"
        self.unclear: list[str] = []                           # terms that couldn't be read ("date:someday")
        self.size: tuple[int | None, int | None] | None = None   # (min, max) bytes, files only
        self.menu_kind = kind if kind in KIND_EXT else ""      # the Kind menu's choice, as such
        self.kind = self.menu_kind                              # …which "kind:" in the text overrides
        self._tag_words: set[str] | None = None                # of `words`/`without`: those some tag contains
        self.where: list[tuple[str, str, bool]] = []           # ("place" | "city" | "state" | "country", folded, not)
        self.near: list[tuple[float, float, float]] = []       # (lat, lng, km): taken within km of there
        self.not_near: list[tuple[float, float, float]] = []   # -near: … and not within km of there
        self.located: bool | None = None                       # is:located / -is:located
        self.media: list[tuple[str, bool]] = []                # is:selfie / -is:screenshot … (media_types.py)
        self.ages: list[tuple[int, int]] = []                  # age:27 / age:20-25 — by the folder's birthday
        self.not_ages: list[tuple[int, int]] = []
        self.years: list[tuple[int, int]] = []                 # year:2024 / year:2020-2023 — when it was taken
        self.not_years: list[tuple[int, int]] = []
        self.who: list[tuple[str, bool]] = []                  # (a person's name, folded; not)
        self._place_words: set[str] | None = None              # of `words`: those some place's name contains
        self._street_words: set[str] | None = None             # …and those some street's, landmark's… (streets.py)
        self._people_paths: dict[str, set[str]] | None = None  # word or name → the photos that person is in
        for key, value, neg in search_query.tokens(self.text):
            low = value.lower()
            if key in STREET_KEYS:                             # street: area: landmark: zip: (streets.py)
                self.where.append((STREET_KEYS[key], geo_names.fold(low), neg))
            elif key in ("place", "city", "state", "country", "location", "loc", "where"):
                kind = "place" if key in ("location", "loc", "where") else key
                if kind == "country":
                    low = (geo_names.country_code(low) or low).lower() if geo_names.available() else low
                self.where.append((kind, geo_names.fold(low), neg))
            elif key == "near":
                name, _, far = value.partition("~")
                km = 25.0
                try:
                    km = float(far.lower().replace("km", "").strip()) if far.strip() else 25.0
                except ValueError:
                    pass
                # A country or a state isn't a point to be near: near:france is "in France".
                wide = geo_names.wide_place(name) if geo_names.available() else None
                hits = geo_names.find(name, prefix=False) if geo_names.available() and wide is None else []
                if wide is not None:
                    self.where.append((wide[0], wide[1], neg))
                elif hits:
                    (self.not_near if neg else self.near).append((hits[0][0], hits[0][1], km))
                else:
                    self.where.append(("place", geo_names.fold(name), neg))   # no town called that: as a place's name
            elif not key and low.startswith("~") and (self.near or self.not_near):      # near:"new york city" ~80km
                try:
                    last = self.near if self.near else self.not_near
                    la, lo, _km = last[-1]
                    last[-1] = (la, lo, float(low[1:].replace("km", "").strip()))
                except ValueError:
                    pass
            elif key in ("person", "people", "who", "face"):
                self.who.append((search_query.fold(value), neg))
            elif key == "is" and low in ("located", "geotagged", "placed"):
                self.located = not neg
            elif key in ("is", "media", "mediatype") and media_types.word(low):
                self.media.append((media_types.word(low), not neg))
            elif key == "has" and low in ("location", "place", "gps"):
                self.located = not neg
            elif key in ("age", "aged"):
                spans = age_ranges(low)
                if spans is None:
                    self.unclear.append(f"{key}:{value}")
                else:
                    (self.not_ages if neg else self.ages).extend(spans)
            elif key in ("year", "taken"):
                spans = year_ranges(low)
                if spans is None:
                    self.unclear.append(f"{key}:{value}")
                else:
                    (self.not_years if neg else self.years).extend(spans)
            elif key == "kind":
                if low in KIND_EXT and neg:
                    self.not_exts |= set(KIND_EXT[low])
                elif low in KIND_EXT:
                    self.kind = low
                else:
                    self.unclear.append(f"{key}:{value}")
            elif key == "size":
                self.size = size_bounds(low)
                if self.size is None:
                    self.unclear.append(f"{key}:{value}")
            elif key == "ext":
                found = {"." + e.strip(". ") for e in low.split(",") if e.strip(". ")}
                if neg:
                    self.not_exts |= found
                else:
                    self.exts |= found
            elif key == "tag":
                starts = low.endswith("*")
                name = search_query.fold(shared_tags.normalized(low.rstrip("*")))
                if name:
                    (self.without_tags if neg else self.tags).append((name, starts))
            elif key == "is":
                state = {"favorite": "favorite", "favourite": "favorite", "fav": "favorite", "favorites": "favorite",
                         "ai": "ai", "toai": "ai", "tagged": "tagged", "untagged": "untagged"}.get(low)
                if state == "untagged":
                    state, neg = "tagged", not neg
                if state:
                    self.states.append((state, not neg))
            elif key == "in":
                (self.not_inside if neg else self.inside).append(search_query.fold(value))
            elif key in ("date", "before", "after", "modified"):
                span = search_query.date_range(low)
                if span is None:
                    self.unclear.append(f"{key}:{value}")                   # said, rather than silently widening the search
                if span is not None:
                    lo, hi = self.dates or (None, None)
                    if key == "before":
                        hi = span[0] if hi is None else min(hi, span[0])
                    elif key == "after":
                        lo = span[1] if lo is None else max(lo, span[1])
                    else:
                        lo, hi = span
                    self.dates = (lo, hi)
            elif key:                                          # "word:word" that isn't one of ours: as written
                (self.without if neg else self.words).append(search_query.fold(f"{key}:{value}"))
            elif low.startswith("#") and len(low) > 1 and shared_tags.normalized(low[1:]):
                (self.without_tags if neg else self.tags).append(
                    (search_query.fold(shared_tags.normalized(low[1:])), False))
            elif not neg and low.startswith("*.") and len(low) > 2:
                self.exts.add(low[1:])
            elif not neg and low.startswith(".") and len(low) > 1 and "." not in low[1:] and " " not in low:
                self.exts.add(low)
            else:
                (self.without if neg else self.words).append(search_query.fold(value))

    def empty(self) -> bool:
        return not (self.words or self.without or self.tags or self.without_tags or self.states or self.inside
                    or self.dates or self.exts or self.kind or self.size or self.where or self.near or self.not_near or self.who
                    or self.not_exts or self.not_inside or self.located is not None or self.ages or self.not_ages
                    or self.years or self.not_years or self.media)

    def _matches_media(self, path: str) -> bool:
        """The `is:selfie` / `is:slo-mo` … part, for a file: its media types, read if they never were. RAW is
        told by the extension alone (`media_types.RAW_EXTS`), so a search for RAW photos opens no file."""
        rest = []
        for kind, wanted in self.media:
            if kind != "raw":
                rest.append((kind, wanted))
            elif (os.path.splitext(path)[1].lower() in media_types.RAW_EXTS) != wanted:
                return False
        if not rest:
            return True
        # What can be said without opening the file is: a video is never a screenshot (nor a photo a slo-mo),
        # and a photo called "Screenshot…" is one — `media_types.photo_types`' own first rule.
        is_a = kind_of(path)
        if is_a == "other":                          # (neither a photo nor a video: none of them)
            return not any(wanted for _kind, wanted in rest)
        never = media_types.ONLY_PHOTOS if is_a == "video" else media_types.ONLY_VIDEOS if is_a == "image" else set()
        if any(wanted and kind in never for kind, wanted in rest):
            return False
        rest = [(kind, wanted) for kind, wanted in rest if kind not in never]
        if rest == [("screenshot", True)] and is_a == "image" and media_types.named_screenshot(path):
            return True
        if not rest:
            return True
        found = media_kinds_now(path)
        return all((kind in found) == wanted for kind, wanted in rest)

    def _matches_year(self, path: str) -> bool:
        """The `year:` part, for a file: the year it was taken (the date inside it, else its file date)."""
        year = year_of_file(path)
        if year is None:
            return not self.years
        inside = lambda spans: any(lo <= year <= hi for lo, hi in spans)               # noqa: E731
        return (not self.years or inside(self.years)) and not inside(self.not_years)

    def _matches_age(self, path: str) -> bool:
        """The `age:` part, for a file: its Age by the birthday on a folder above it (its date read if it never
        was). A file with no Age matches no `age:` — and every `-age:`."""
        age = age_of_file(path) if kind_of(path) != "other" else None
        if age is None:
            return not self.ages
        inside = lambda spans: any(lo <= age <= hi for lo, hi in spans)                 # noqa: E731
        return (not self.ages or inside(self.ages)) and not inside(self.not_ages)

    def by_place(self) -> bool:
        """Whether where a photo was taken has to be known (its GPS read) to answer."""
        return bool(self.where or self.near or self.not_near or self.located is not None)

    def _words_in_places(self) -> set[str]:
        """The plain words that some known place's name contains — "paris" finds the photos taken there as well
        as the files called that. Only places already read count: a plain search never reads a photo's GPS."""
        if self._place_words is None:
            self._place_words = set()
            if self.words:
                try:
                    lookup = places.shared()
                    known = {lookup.text(b) for _p, b in lookup.everything([str(v) for v in external_volumes()])}
                    self._place_words = {w for w in self.words if len(w) >= 3 and any(w in t for t in known)}
                except Exception:  # noqa: BLE001 — no index: names only
                    pass
        return self._place_words

    def _words_in_streets(self) -> set[str]:
        """The plain words that some street, neighbourhood, landmark or postcode already read contains —
        "rivoli" finds the photos taken on the Rue de Rivoli. Only names already read count (Read Street Names):
        a search never asks the geocoder anything, and a plain one never reads a photo's GPS."""
        if self._street_words is None:
            self._street_words = set()
            if self.words and streets.in_use():
                try:
                    known = streets.shared().known_texts()
                    self._street_words = {w for w in self.words if len(w) >= 3 and any(w in t for t in known)}
                except Exception:  # noqa: BLE001 — no street names: the rest of the search is as it was
                    pass
        return self._street_words

    def by_street(self) -> bool:
        """Whether the search asks for a street, a neighbourhood, a landmark or a postcode by name."""
        return any(kind in STREET_KINDS for kind, _v, _n in self.where)

    def _people(self) -> dict[str, set[str]]:
        """Each `person:` name — and each plain word that is part of someone's name — with the photos they're
        in. Worked out once for the search."""
        if self._people_paths is None:
            self._people_paths = {}
            wanted = {n for n, _neg in self.who} | set(self.words)
            if wanted:
                try:
                    import people
                    if not (people.folder() / "people.sqlite3").is_file():
                        return self._people_paths            # People was never used: nothing to look in
                    store = people.shared()
                    named = [(search_query.fold(p.name), p.id) for p in store.people(hidden=True) if p.name]
                    for w in wanted:
                        ids = [pid for name, pid in named if w and w in name]
                        if ids or any(w == n for n, _neg in self.who):
                            self._people_paths[w] = {path for pid in ids for path in store.photos_of(pid)}
                except Exception:  # noqa: BLE001 — no People yet
                    pass
        return self._people_paths

    def _matches_place(self, path: str) -> bool:
        """The `place:` / `near:` / `country:` / `is:located` part, for a file (its GPS is read if it never was)."""
        if os.path.splitext(path)[1].lower() not in places.MEDIA_EXTS:
            return self.located is False and not self.where and not self.near and not self.not_near
        try:
            st = os.stat(path)
        except OSError:
            return False
        lookup = places.shared()
        b = lookup.bin_now(path, int(st.st_mtime), st.st_size)
        if self.located is not None and bool(b) != self.located:
            return False
        if not (self.where or self.near or self.not_near):
            return True
        if not b:
            return all(neg for _k, _v, neg in self.where) and not self.near
        if self.near or self.not_near:
            centre = geo_names.bin_centre(b)
            within = lambda spots: centre is not None and any(                       # noqa: E731
                geo_names.distance_km(centre[0], centre[1], la, lo) <= km for la, lo, km in spots)
            if (self.near and not within(self.near)) or (self.not_near and within(self.not_near)):
                return False
        if self.where:
            text = lookup.text(b, os.path.dirname(path))
            cc, country, region_key, region = lookup.where(b)
            # The street it was taken on, when that was read (streets.py): asked for by name its GPS is read
            # here if it never was; for a plain `place:` only what's known already is looked up.
            spot = None
            if streets.in_use() or self.by_street():
                kept = streets.shared()
                where = kept.spot_now(path, int(st.st_mtime), st.st_size) if self.by_street() else \
                    kept.spot(path, int(st.st_mtime), st.st_size)
                spot = kept.named(where) if where else None
            for kind, value, neg in self.where:
                if kind in STREET_KINDS:
                    parts = () if spot is None else {"street": (spot.street,), "area": (spot.area,),
                                                     "sight": spot.landmarks(), "zip": (spot.postcode,)}[kind]
                    folded = [geo_names.fold(x) for x in parts if x]
                    hit = any(f.replace(" ", "").startswith(value.replace(" ", "")) for f in folded) if kind == "zip" \
                        else any(value in f for f in folded)
                elif kind == "place" and spot is not None and value in spot.text():
                    hit = True
                elif kind == "country":
                    hit = value == cc.lower() or value == geo_names.fold(country)
                elif kind == "state":
                    hit = value in (geo_names.fold(region), region_key.partition(".")[2].lower())
                elif kind == "city":
                    hit = geo_names.fold(lookup.bin_label(b) or "").split(",")[0].strip() == value or \
                        value in text.split(", ")
                else:
                    hit = value in text
                if hit == neg:
                    return False
        return True

    def wants_folders(self) -> bool:
        """A search by name finds folders too; one by extension, kind, size or date is about files."""
        return bool(self.words or self.tags or self.states) and not (self.exts or self.kind or self.size or self.dates
                                                                     or self.ages or self.years or self.media)

    def needs_tags(self) -> bool:
        """Whether a file's tags or labels have to be looked at (they live in the drive's tag file, by path)."""
        return bool(self.tags or self.without_tags or self.states or self._words_in_tags()
                    or self.by_place() or self.who or self._words_in_places() or self._words_in_streets()
                    or self.ages or self.not_ages
                    or self.years or self.not_years or self.media
                    or any(w in self._people() for w in self.words))      # (…or where it was taken, or who's in it)

    def _words_in_tags(self) -> set[str]:
        """The plain words that some tag in use contains — only those can match a file by its tags, so a
        search for a word no tag has never looks at the tags at all."""
        if self._tag_words is None:
            try:
                known = [search_query.fold(name) for name, _n in tag_store().counts()]
            except Exception:  # noqa: BLE001 — no tag store: names only
                known = []
            self._tag_words = {w for w in self.words + self.without if any(w in t for t in known)}
        return self._tag_words

    def spotlight_ok(self) -> bool:
        """Whether Spotlight can narrow this search (it knows names, extensions and sizes — not the app's tags,
        places or people, and a search with none of the first would have it list every file on the Mac)."""
        return bool(self.words or self.exts or self.kind or self.size) and not self._words_in_tags() \
            and not self._words_in_places() and not self._words_in_streets() \
            and not any(w in self._people() for w in self.words)

    def matches_size(self, size: int) -> bool:
        if self.size is None:
            return True
        lo, hi = self.size
        return (lo is None or size >= lo) and (hi is None or size <= hi)

    def matches_date(self, mtime: float) -> bool:
        if self.dates is None:
            return True
        lo, hi = self.dates
        return (lo is None or mtime >= lo) and (hi is None or mtime < hi)

    def matches(self, name: str, path: str | None = None, parents: str = "") -> bool:
        """Whether an item called `name` is wanted. `path` (its full path) lets its tags and labels count;
        `parents` is the folders it's in below where the search started ("Trip/Seligman"), for `in:`."""
        ext = os.path.splitext(name)[1].lower()
        if self.exts and ext not in self.exts:
            return False
        if self.kind and ext not in KIND_EXT[self.kind]:
            return False
        if ext in self.not_exts:
            return False
        if self.inside or self.not_inside:
            where = search_query.forms(parents)
            if not all(search_query.has(w, where) for w in self.inside):
                return False
            if any(search_query.has(w, where) for w in self.not_inside):
                return False
        named = search_query.forms(name) if (self.words or self.without) else ("", "", "")
        missing = [w for w in self.words if not search_query.has(w, named)]
        if any(search_query.has(w, named) for w in self.without):
            return False
        if self.years or self.not_years:                   # (a year is a file's: a folder isn't found by one)
            if path is None or os.path.isdir(path):
                if self.years:
                    return False
            elif not self._matches_year(path):
                return False
        if self.ages or self.not_ages:                     # (an Age is a photo's or a video's: never a folder's)
            if path is None or os.path.isdir(path):
                if self.ages:
                    return False
            elif not self._matches_age(path):
                return False
        if self.media:                                     # (a media type is a photo's or a video's)
            if path is None or os.path.isdir(path):
                if any(wanted for _k, wanted in self.media):
                    return False
            elif not self._matches_media(path):
                return False
        if path is not None and (self.by_place() or self.who):
            if self.by_place() and not self._matches_place(path):
                return False
            for who, neg in self.who:
                if (path in self._people().get(who, ())) == neg:
                    return False
        elif self.by_place() or any(not neg for _w, neg in self.who):
            return False                                   # (a folder, or no path: places and people are files')
        if missing and path is not None:
            # a word that isn't in the name may be where it was taken, or who's in it
            left = []
            for w in missing:
                if w in self._people() and path in self._people()[w]:
                    continue
                if w in self._words_in_places():
                    try:
                        st = os.stat(path)
                        b = places.shared().bin(path, int(st.st_mtime), st.st_size)
                    except OSError:
                        b = None
                    if b and w in places.shared().text(b, os.path.dirname(path)):
                        continue
                if w in self._words_in_streets():
                    try:
                        st = os.stat(path)
                        where = streets.shared().spot(path, int(st.st_mtime), st.st_size)
                    except OSError:
                        where = None
                    if where and w in streets.shared().text(where):
                        continue
                left.append(w)
            missing = left
        look = path is not None and (self.tags or self.without_tags or self.states
                                     or (missing and all(w in self._words_in_tags() for w in missing))
                                     or any(w in self._words_in_tags() for w in self.without))
        if not look:
            return not missing and not self.tags and not any(want for _s, want in self.states)
        store = tag_store()
        tags = [search_query.fold(t) for t in store.tags(path, fresh=False)]
        if any(not any(w in t for t in tags) for w in missing):
            return False
        if any(any(w in t for t in tags) for w in self.without):
            return False

        def carries(tag: str, starts: bool) -> bool:
            return any(t.startswith(tag) if starts else t == tag for t in tags)
        if not all(carries(t, s) for t, s in self.tags) or any(carries(t, s) for t, s in self.without_tags):
            return False
        if self.states:
            labels = store.labels(path, fresh=False)
            for state, want in self.states:
                if (bool(tags) if state == "tagged" else state in labels) != want:
                    return False
        return True

    def label(self) -> str:
        bits = [self.text] if self.text else []
        if self.kind and f"kind:{self.kind}" not in self.text.lower():
            bits.append(dict(KIND_LABELS)[self.kind])
        if self.size and "size:" not in self.text.lower():
            bits.append(size_label(self.size))
        if self.unclear:
            bits.append("couldn't read " + ", ".join(f"“{u}”" for u in self.unclear[:3]))
        return " · ".join(bits)

    def spotlight(self) -> str:
        """The same search as a Spotlight (mdfind) query; what comes back is checked with `matches` too."""
        def quote(s: str) -> str:
            return s.replace("\\", "\\\\").replace('"', '\\"').replace("*", "\\*").replace("?", "\\?")
        parts = [f'kMDItemFSName == "*{quote(w)}*"cd' for w in self.words if " " not in w]
        exts = self.exts & KIND_EXT[self.kind] if (self.exts and self.kind) else self.exts or (KIND_EXT[self.kind] if self.kind else set())
        if exts:
            parts.append("(" + " || ".join(f'kMDItemFSName == "*{e}"c' for e in sorted(exts)) + ")")
        if self.size:
            lo, hi = self.size
            if lo is not None:
                parts.append(f"kMDItemFSSize >= {lo}")
            if hi is not None:
                parts.append(f"kMDItemFSSize <= {hi}")
        return " && ".join(parts) or 'kMDItemFSName == "*"'


class SearchRun:
    """One search as it was run — so back/forward brings up the same one, from the same folder."""

    def __init__(self, query: Query, folder: str, scope: str, roots: list[Path], spotlight: bool, where: str,
                 named: str = "", done: Callable[[int, int], None] | None = None) -> None:
        self.query, self.folder, self.scope, self.roots, self.spotlight, self.where = \
            query, folder, scope, roots, spotlight, where
        self.named = named          # a command's own name for it ("RAW Photos"), shown in place of the search's words
        self.done = done            # told (how many, their bytes) once, when the looking is over

    def title(self) -> str:
        return f"{self.named} — {self.where}" if self.named else f"“{self.query.label()}” — {self.where}"


class _HDRSignals(QObject):
    done = Signal(bool)           # the HDR Videos scan finished (True) or was stopped


class _ScanSignals(QObject):
    found = Signal(list)          # a batch of (path, size, mtime, is_dir)
    done = Signal(bool)           # True when it got to the end, False when cancelled


class FileScanner:
    """Finds the files under `roots` that `query` matches, on a background thread, streaming them
    in batches. Walks the folders itself — skipping hidden items, ~/Library (caches, Mail, app
    data), node_modules, app and library bundles (Photos, iMovie, Final Cut…), symlinks and
    anything mounted inside the tree, and a folder it may not read (macOS asks for
    Desktop/Documents/Downloads access the first time) — or, for the whole Mac, asks Spotlight
    (mdfind), which answers at once, and walks only if Spotlight has nothing."""

    def __init__(self, roots: list[Path], query: Query, folders: bool, spotlight: bool = False) -> None:
        self.roots = roots
        self.query = query
        self.folders = folders
        self.spotlight = spotlight
        self.signals = _ScanSignals()
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None

    def start(self) -> None:
        threading.Thread(target=self._run, name="file-scan", daemon=True).start()

    def cancel(self) -> None:
        self._stop.set()
        if self._proc is not None:
            try:
                self._proc.terminate()
            except OSError:
                pass

    def _run(self) -> None:
        found = self._spotlight() if self.spotlight else 0
        if not found and not self._stop.is_set():
            self._walk()
        if getattr(getattr(self, "query", None), "by_place", lambda: False)():
            places.shared().save()                       # the locations it read, kept for next time
            if streets.in_use():
                streets.shared().save()
        self.signals.done.emit(not self._stop.is_set())

    @staticmethod
    def _skip_dir(name: str, top: bool) -> bool:
        return (top and name in _SKIP_TOP) or name in _SKIP_ANYWHERE \
            or os.path.splitext(name)[1].lower() in _BUNDLE_EXT

    def _folders(self, root: str):
        """Every folder under `root` as (folder, is it the root, [folder names], [file names]) — from the names
        kept by the last search of it (search_query.NAMES) when they're fresh, else read from the drive and
        kept for the next one."""
        kept = search_query.NAMES.get(root)
        if kept is not None:
            yield from kept
            return
        try:
            stack: list[tuple[str, int, bool]] = [(root, os.stat(root).st_dev, True)]   # folder, its volume, the root?
        except OSError:
            return
        listing: list[tuple[str, bool, list[str], list[str]]] = []
        entries = 0
        stamp = search_query.NAMES.stamp()                     # (names that change while this reads aren't kept)
        while stack:
            if self._stop.is_set():
                return                                         # half a tree isn't kept
            folder, dev, top = stack.pop()
            dirs: list[str] = []
            files: list[str] = []
            try:
                with os.scandir(folder) as it:
                    for e in it:
                        name = e.name
                        if name.startswith("."):
                            continue
                        try:
                            if e.is_dir(follow_symlinks=False):
                                if self._skip_dir(name, top):
                                    continue
                                if e.stat(follow_symlinks=False).st_dev != dev:    # another volume mounted here
                                    continue
                                dirs.append(name)
                            elif e.is_file(follow_symlinks=False):
                                files.append(name)
                        except OSError:
                            continue
            except OSError:
                continue
            record = (folder, top, dirs, files)
            entries += len(dirs) + len(files)
            if entries <= search_query.NAMES.LIMIT:
                listing.append(record)
            else:
                listing = []
            stack += [(os.path.join(folder, d), dev, False) for d in dirs]
            yield record
        search_query.NAMES.put(root, listing, entries, stamp)

    def _walk(self) -> int:
        batch: list[tuple[str, int, float, bool]] = []
        flushed = time.monotonic()
        total = 0
        q = self.query
        tagged = q.needs_tags()
        for root in (str(r) for r in self.roots):
            cut = len(root.rstrip("/")) + 1
            for folder, _top, dirs, files in self._folders(root):
                if self._stop.is_set():
                    break
                parents = folder[cut:]
                if self.folders:
                    for name in dirs:
                        path = os.path.join(folder, name)
                        if q.matches(name, path if tagged else None, parents):
                            try:
                                batch.append((path, 0, os.stat(path).st_mtime, True))
                            except OSError:
                                pass
                for name in files:
                    path = os.path.join(folder, name)
                    if not q.matches(name, path if tagged else None, parents):
                        continue
                    try:
                        st = os.stat(path, follow_symlinks=False)
                    except OSError:
                        continue
                    if q.matches_size(st.st_size) and q.matches_date(st.st_mtime):
                        batch.append((path, st.st_size, st.st_mtime, False))
                if batch and (len(batch) >= 250 or time.monotonic() - flushed > 0.4):
                    total += len(batch)
                    self.signals.found.emit(batch)
                    batch, flushed = [], time.monotonic()
        if batch and not self._stop.is_set():
            total += len(batch)
            self.signals.found.emit(batch)
        return total

    def _skip_path(self, path: str, root: str) -> bool:
        parts = path[len(root):].strip("/").split("/")
        return any(p.startswith(".") or p in _SKIP_ANYWHERE or os.path.splitext(p)[1].lower() in _BUNDLE_EXT
                   for p in parts) or (parts and parts[0] in _SKIP_TOP)

    def _spotlight(self) -> int:
        exe = os.environ.get("PHOTO_BROWSER_MDFIND") or shutil.which("mdfind")
        if not exe:
            return 0
        batch: list[tuple[str, int, float, bool]] = []
        flushed = time.monotonic()
        total = 0
        for root in self.roots:
            try:
                self._proc = subprocess.Popen([exe, "-onlyin", str(root), self.query.spotlight()],
                                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            except OSError:
                return total
            assert self._proc.stdout is not None
            for line in self._proc.stdout:
                if self._stop.is_set():
                    break
                path = line.rstrip("\n")
                if not path or self._skip_path(path, str(root)):
                    continue
                name = os.path.basename(path)
                if not self.query.matches(name, path, os.path.dirname(path)[len(str(root).rstrip("/")) + 1:]):
                    continue
                try:
                    st = os.lstat(path)
                except OSError:
                    continue
                if stat.S_ISLNK(st.st_mode):
                    continue
                is_dir = stat.S_ISDIR(st.st_mode)
                if is_dir and not self.folders:
                    continue
                if not is_dir and not (self.query.matches_size(st.st_size) and self.query.matches_date(st.st_mtime)):
                    continue
                batch.append((path, 0 if is_dir else st.st_size, st.st_mtime, is_dir))
                if len(batch) >= 250 or time.monotonic() - flushed > 0.4:
                    total += len(batch)
                    self.signals.found.emit(batch)
                    batch, flushed = [], time.monotonic()
            self._proc.wait()
            self._proc = None
        if batch and not self._stop.is_set():
            total += len(batch)
            self.signals.found.emit(batch)
        return total


def dir_size(folder: str, stop: threading.Event | None = None) -> int:
    """Bytes of every file under `folder` — dot items skipped, symlinks not followed, nothing on a
    volume mounted inside it. What Finder's "Calculate all sizes" shows, minus the .DS_Store noise."""
    total = 0
    try:
        dev = os.stat(folder).st_dev
    except OSError:
        return 0
    stack = [folder]
    while stack and not (stop is not None and stop.is_set()):
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    if e.name.startswith("."):
                        continue
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if e.stat(follow_symlinks=False).st_dev == dev:
                                stack.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


class FolderSizer(QObject):
    """Recursive folder sizes on a background thread, cached for the session. A pane asks for the
    folders it shows (`request`); each size comes back through `ready` and goes into the list's Size
    column, the size sort, the size filter and the status line. The cache is dropped after a
    transfer or a delete (`clear`), since sizes up the tree changed."""

    ready = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.sizes: dict[str, int] = {}
        self._queue: list[str] = []
        self._lock = threading.Lock()
        self._wake = threading.Event()
        threading.Thread(target=self._run, name="folder-sizes", daemon=True).start()

    def get(self, path: str) -> int | None:
        return self.sizes.get(path)

    def request(self, paths: list[str]) -> None:
        with self._lock:
            queued = set(self._queue)
            wanted = [p for p in paths if p not in self.sizes and p not in queued]
            self._queue = wanted + self._queue              # what's on screen now goes first
        if wanted:
            self._wake.set()

    def clear(self) -> None:
        with self._lock:
            self.sizes.clear()
            self._queue.clear()

    def _run(self) -> None:
        while True:
            self._wake.wait()
            with self._lock:
                if not self._queue:
                    self._wake.clear()
                    continue
                path = self._queue.pop(0)
            size = dir_size(path)
            self.sizes[path] = size
            self.ready.emit(path)


_SIZER: FolderSizer | None = None


def sizer() -> FolderSizer:
    """The one folder-size worker (made on first use, from the GUI thread)."""
    global _SIZER
    if _SIZER is None:
        _SIZER = FolderSizer()
    return _SIZER


def folder_size(path: str) -> int | None:
    return _SIZER.sizes.get(path) if _SIZER is not None else None


class EmptyFolderScanner:
    """Finds the empty folders under `roots` — every folder whose files add up to 0 bytes (dot items
    ignored), reported at its topmost level: a folder holding only empty folders is listed once, as
    itself. The same signals as FileScanner, so a pane shows the result like a search."""

    def __init__(self, roots: list[Path]) -> None:
        self.roots = roots
        self.signals = _ScanSignals()
        self._stop = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, name="empty-scan", daemon=True).start()

    def cancel(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        batch: list[tuple[str, int, float, bool]] = []
        for root in self.roots:
            try:
                dev = os.stat(root).st_dev
            except OSError:
                continue
            for path, mtime in self._walk(str(root), dev, top=True)[1]:
                batch.append((path, 0, mtime, True))
                if len(batch) >= 100:
                    self.signals.found.emit(batch)
                    batch = []
        if batch and not self._stop.is_set():
            self.signals.found.emit(batch)
        if getattr(getattr(self, "query", None), "by_place", lambda: False)():
            places.shared().save()                       # the locations it read, kept for next time
            if streets.in_use():
                streets.shared().save()
        self.signals.done.emit(not self._stop.is_set())

    def _walk(self, folder: str, dev: int, top: bool) -> tuple[int, list[tuple[str, float]]]:
        """(bytes under `folder`, the topmost empty folders under it)."""
        if self._stop.is_set():
            return 1, []
        total = 0
        empties: list[tuple[str, float]] = []
        try:
            with os.scandir(folder) as it:
                entries = list(it)
        except OSError:
            return 1, []                                     # unreadable: not something to call empty
        for e in entries:
            if e.name.startswith("."):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    if FileScanner._skip_dir(e.name, top):
                        total += 1                            # a bundle counts as content
                        continue
                    st = e.stat(follow_symlinks=False)
                    if st.st_dev != dev:
                        total += 1
                        continue
                    sub, below = self._walk(e.path, dev, False)
                    total += sub
                    if sub == 0:
                        empties.append((e.path, st.st_mtime))  # this folder, not what's inside it
                    else:
                        empties.extend(below)
                elif e.is_file(follow_symlinks=False):
                    total += e.stat(follow_symlinks=False).st_size
                else:
                    total += 1                                # a symlink or device is content
            except OSError:
                continue
        return total, empties


class TagScanner:
    """The files carrying one tag — on this Mac and the connected drives — each checked to still be
    there (a file moved or deleted outside Photo Browser for Mac keeps its entry until it's tagged again). The same
    signals as FileScanner, so a pane shows them like a search."""

    def __init__(self, tag: str) -> None:
        self.tag = tag
        self.signals = _ScanSignals()
        self._stop = threading.Event()

    def start(self) -> None:
        paths = tag_store().files_with(self.tag)            # read here, on the UI thread, with the tables
        threading.Thread(target=self._run, args=(paths,), name="tag-scan", daemon=True).start()

    def cancel(self) -> None:
        self._stop.set()

    def _run(self, paths: list[str]) -> None:
        batch: list[tuple[str, int, float, bool]] = []
        for path in paths:
            if self._stop.is_set():
                break
            try:
                st = os.stat(path)
            except OSError:
                try:                                         # the drive may spell the name decomposed
                    path = unicodedata.normalize("NFD", path)
                    st = os.stat(path)
                except OSError:
                    continue
            is_dir = stat.S_ISDIR(st.st_mode)
            batch.append((path, 0 if is_dir else st.st_size, st.st_mtime, is_dir))
            if len(batch) >= 200:
                self.signals.found.emit(batch)
                batch = []
        if batch and not self._stop.is_set():
            self.signals.found.emit(batch)
        if getattr(getattr(self, "query", None), "by_place", lambda: False)():
            places.shared().save()                       # the locations it read, kept for next time
            if streets.in_use():
                streets.shared().save()
        self.signals.done.emit(not self._stop.is_set())


class ListScanner(TagScanner):
    """The files a collection names (a place's photos, a person's) — each checked to still be there, like a
    tag's. `paths` is asked for on the UI thread, when the scan starts."""

    def __init__(self, paths) -> None:
        super().__init__("")
        self._paths_fn = paths

    def start(self) -> None:
        def work() -> None:
            try:
                paths = list(self._paths_fn())            # (a place's or a person's photos: worked out here, not
            except Exception:  # noqa: BLE001              #  on the window's thread — it can take a moment)
                paths = []
            self._run(paths)
        threading.Thread(target=work, name="list-scan", daemon=True).start()


@dataclass
class Collection:
    """A kind of made-up place whose files come from a list — "photo-browser://place/Paris, France",
    "photo-browser://person/12" — so a pane shows it like a tag's files. Registered by the feature that owns it
    (`COLLECTIONS[prefix] = Collection(...)`); every callable takes what follows the prefix."""
    title: Callable[[str], str]
    paths: Callable[[str], list]
    icon: str = "tag"
    tip: Callable[[str], str] = lambda _arg: ""
    status: Callable[[str, int], str] = lambda _arg, n: f"{n:,} item{'s' if n != 1 else ''}"
    empty: Callable[[str], tuple] = lambda _arg: ("Nothing Here", "")


COLLECTIONS: dict[str, Collection] = {}


def app_hidden_changed() -> None:
    """Items were hidden or shown again: every pane filters its listing again (and a Hidden Items listing is read
    again)."""
    app = QApplication.instance()
    for w in (app.topLevelWidgets() if app else []):
        if isinstance(w, MainWindow):
            for pane in (w.src, w.dst):
                pane.model.invalidateFilter()
                if pane.location.startswith(HIDDEN):
                    pane.refresh()


def collection_of(location: str) -> "tuple[Collection, str] | None":
    for prefix, c in COLLECTIONS.items():
        if location.startswith(prefix):
            return c, location[len(prefix):]
    return None


PLACE = app_identity.URL + "place/"                # + a place: "Paris, France", "@cc:FR" (a country), "@region:US.NY"
PERSON = app_identity.URL + "person/"              # + a person's id (people.py)


def _place_bins(arg: str) -> tuple[list[str], set[str]]:
    roots = [str(v) for v in external_volumes()]
    lookup = places.shared()
    summary = lookup.summary(roots)
    if arg.startswith("@bins:"):                   # a circle clicked on the Places map: just those spots
        return roots, {b for b in arg[6:].split(";") if b}
    if arg.startswith("@"):
        kind, _, value = arg[1:].partition(":")
        found = [p for p in summary if (p["cc"] if kind == "cc" else p["region_key"]) == value]
    else:
        found = [p for p in summary if p["label"] == arg]
    return roots, {b for p in found for b in p["bins"]}


def _place_paths(arg: str) -> list[str]:
    roots, bins = _place_bins(arg)
    return places.shared().files_at(roots, bins)


COLLECTIONS[PLACE] = Collection(
    title=place_filter_name, paths=_place_paths, icon="pin",
    tip=lambda arg: f"Every photo and video taken in {place_filter_name(arg)} — on this Mac and the connected drives",
    status=lambda arg, n: f"{n:,} item{'s' if n != 1 else ''} taken in {place_filter_name(arg)}",
    empty=lambda arg: ("No Photos From Here", "Nothing with this location is on the drives connected now. "
                                              "Go ▸ Places… ▸ Read Locations reads the photos not read yet."))


def _people_drives() -> None:
    """Tells the People store where each connected drive is (people.Store.note_drive): a drive that comes back
    under another name is the same photos."""
    def follow(store) -> None:
        for vol in external_volumes():
            try:
                table = tag_store().table_for(str(vol / "x"))
                table.refresh()
                if table.id and table.base is not None:
                    store.note_drive(table.id, str(table.base))
            except OSError:
                pass
    _people_do(follow)


def _people_do(what) -> None:
    """Something for the People store to follow (a rename, a trip to the Trash) — only when there is one: the
    feature costs nothing until it's used."""
    try:
        import people
        if (people.folder() / "people.sqlite3").is_file():
            what(people.shared())
    except Exception:  # noqa: BLE001 — People following along never fails the thing it follows
        pass


def _person(arg: str):
    import people
    try:
        return people.shared().person(int(arg))
    except (ValueError, Exception):  # noqa: BLE001 — no such person (forgotten since): nobody
        return None


def _person_name(arg: str) -> str:
    p = _person(arg)
    return p.label if p is not None else "Someone"


def _person_paths(arg: str) -> list[str]:
    import people
    try:
        return people.shared().photos_of(int(arg))
    except ValueError:
        return []


HDR = app_identity.URL + "hdr/"                     # + "" (every HDR video) or a folder's path (hdr_videos.py)


def _hdr_title(arg: str) -> str:
    return f"HDR Videos in {os.path.basename(arg.rstrip(os.sep)) or arg}" if arg else "All HDR Videos"


COLLECTIONS[HDR] = Collection(
    title=_hdr_title, paths=lambda arg: hdr_videos.paths(arg), icon="film",
    tip=lambda arg: (f"The HDR videos in {arg}" if arg else "Every HDR video on the connected drives, by folder"),
    status=lambda arg, n: f"{n:,} HDR video{'s' if n != 1 else ''}" + (f" in {os.path.basename(arg)}" if arg else ""),
    empty=lambda arg: ("No HDR Videos Here", "None of the videos here is HDR — or the drive they're on isn't "
                                             "connected now. Right-click HDR Videos in the sidebar to look again."))

HIDDEN = app_identity.URL + "hidden/"               # every item hidden from the app (hidden_items.py)

COLLECTIONS[HIDDEN] = Collection(
    title=lambda _arg: "Hidden Items",
    paths=lambda _arg: hidden_items.all_hidden([str(v) for v in external_volumes()]), icon="eye",
    tip=lambda _arg: ("Files and folders hidden from Photo Browser — still on the drive. Select some and "
                      "right-click ▸ Show in Photo Browser to have them listed again"),
    status=lambda _arg, n: f"{n:,} hidden item{'s' if n != 1 else ''}",
    empty=lambda _arg: ("Nothing Hidden", "Items hidden from Photo Browser (right-click ▸ Hide from Photo Browser, "
                                          "or Hide in Find Duplicates) are listed here, to show again."))

COLLECTIONS[PERSON] = Collection(
    title=_person_name, paths=_person_paths, icon="person",
    tip=lambda arg: f"Every photo {_person_name(arg)} is in — right-click one for “This Is Not {_person_name(arg)}”",
    status=lambda arg, n: f"{n:,} photo{'s' if n != 1 else ''} of {_person_name(arg)}",
    empty=lambda arg: ("No Photos of Them Here", "Their photos aren't on the drives connected now — or the "
                                                 "group was taken apart."))


class LabelScanner(TagScanner):
    """The items with one label (Favorites or To AI) — like a tag's, from the same tables."""

    def start(self) -> None:
        paths = tag_store().files_labelled(self.tag)
        threading.Thread(target=self._run, args=(paths,), name="label-scan", daemon=True).start()


class ResultsModel(QStandardItemModel):
    """A search's results (or All Videos): a row per file the scanner found, in QFileSystemModel's
    four columns (Name, Size, Kind, Date Modified) and answering its `filePath` / `isDir` /
    `fileIcon` / `fileName` / `size` / `lastModified`, so the pane's views, delegates and
    drag-and-drop treat it like any folder listing. Rows drag as file URLs; nothing can be dropped
    on it."""

    def __init__(self, parent: QObject, icons: QFileIconProvider) -> None:
        super().__init__(0, 4, parent)
        self.setHorizontalHeaderLabels(["Name", "Size", "Kind", "Date Modified"])
        self._icons = icons
        self._icon_cache: dict[str, QIcon] = {}
        self._paths: set[str] = set()

    # -- what the pane expects of QFileSystemModel
    def iconProvider(self) -> QFileIconProvider:  # noqa: N802
        return self._icons

    def filePath(self, index: QModelIndex) -> str:  # noqa: N802
        return (self.data(index.siblingAtColumn(0), _R_PATH) or "") if index.isValid() else ""

    def isDir(self, index: QModelIndex) -> bool:  # noqa: N802
        return bool(self.data(index.siblingAtColumn(0), _R_ISDIR)) if index.isValid() else False

    def fileName(self, index: QModelIndex) -> str:  # noqa: N802
        return os.path.basename(self.filePath(index))

    def fileIcon(self, index: QModelIndex) -> QIcon:  # noqa: N802
        return self._icon_for(self.filePath(index), self.isDir(index))

    def size(self, index: QModelIndex) -> int:
        return int(self.data(index.siblingAtColumn(0), _R_SIZE) or 0) if index.isValid() else 0

    def lastModified(self, index: QModelIndex) -> QDateTime:  # noqa: N802
        mtime = self.data(index.siblingAtColumn(0), _R_MTIME) if index.isValid() else None
        return QDateTime.fromSecsSinceEpoch(int(mtime or 0))

    def index_for(self, path: str) -> QModelIndex:
        for r in range(self.rowCount()):
            if self.item(r).data(_R_PATH) == path:
                return self.index(r, 0)
        return QModelIndex()

    def _icon_for(self, path: str, is_dir: bool) -> QIcon:
        ext = "/" if is_dir else os.path.splitext(path)[1].lower()   # one native icon per kind — per file is slow
        icon = self._icon_cache.get(ext)
        if icon is None:
            icon = self._icon_cache[ext] = self._icons.icon(QFileInfo(path))
        return icon

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DecorationRole and index.column() == 0:
            return self._icon_for(self.filePath(index), self.isDir(index))
        return super().data(index, role)

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        f = super().flags(index) & ~Qt.ItemFlag.ItemIsEditable & ~Qt.ItemFlag.ItemIsDropEnabled
        return (f | Qt.ItemFlag.ItemIsDragEnabled) if index.isValid() else f

    def supportedDragActions(self) -> Qt.DropAction:  # noqa: N802
        return Qt.DropAction.CopyAction

    def supportedDropActions(self) -> Qt.DropAction:  # noqa: N802
        return Qt.DropAction.IgnoreAction

    def mimeTypes(self) -> list[str]:  # noqa: N802
        return ["text/uri-list"]

    def mimeData(self, indexes) -> QMimeData:  # noqa: N802
        md = QMimeData()
        seen: set[str] = set()
        urls = []
        for idx in indexes:
            path = self.filePath(idx)
            if path and path not in seen:
                seen.add(path)
                urls.append(QUrl.fromLocalFile(path))
        md.setUrls(urls)
        return md

    # -- filling
    def clear_all(self) -> None:
        self.removeRows(0, self.rowCount())
        self._paths.clear()

    def add(self, found: list[tuple[str, int, float, bool]]) -> None:
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        for path, size, mtime, is_dir in found:
            if path in self._paths:
                continue
            self._paths.add(path)
            name = os.path.basename(path)
            n = QStandardItem(name)
            n.setData(path, _R_PATH)
            n.setData(float(mtime), _R_MTIME)
            n.setData(int(size), _R_SIZE)
            n.setData(bool(is_dir), _R_ISDIR)
            n.setToolTip(path)
            s = QStandardItem("--" if is_dir else human(size))
            s.setTextAlignment(right)
            k = QStandardItem(kind_name(path, is_dir))
            when = QDateTime.fromSecsSinceEpoch(int(mtime))
            d = QStandardItem(QLocale.system().toString(when, QLocale.FormatType.ShortFormat))
            self.appendRow([n, s, k, d])

    def remove_missing(self) -> int:
        """Drop the rows whose file is gone (moved to the SSD, deleted); how many."""
        return self.remove_where(lambda path: not os.path.lexists(path))

    def remove_where(self, gone_if) -> int:
        """Drop the rows whose path `gone_if` says no longer belong; how many."""
        gone = [r for r in range(self.rowCount()) if gone_if(self.item(r).data(_R_PATH))]
        for r in reversed(gone):
            self._paths.discard(self.item(r).data(_R_PATH))
            self.removeRow(r)
        return len(gone)


class PlacePass(QObject):
    """One Location pass (`places.Places.locate`) on a worker thread for a listing's photos and videos: their GPS,
    then names for the places that have none. `progress` lines and `finished` come back to the pane's thread."""
    progress = Signal(str)
    finished = Signal()

    def __init__(self, files: list[tuple[str, int, int]], location: str) -> None:
        super().__init__()
        self.files, self.location = files, location
        self.stop = threading.Event()

    def start(self) -> None:
        def work() -> None:
            try:
                places.shared().locate(self.files, self._say, self.stop)
            except Exception as e:  # noqa: BLE001 — a damaged file or index mustn't take the pane down
                places.shared().problem = f"places couldn't be read — {e}"
            try:
                self.finished.emit()
            except RuntimeError:                     # the pane closed meanwhile
                pass
        threading.Thread(target=work, name="places", daemon=True).start()

    def _say(self, text: str) -> None:
        try:
            self.progress.emit(text)
        except RuntimeError:
            pass


class PaneModel(QSortFilterProxyModel):
    """What a pane's views show: the folder listing (QFileSystemModel) or a results list, sorted the
    way the Sort menu says — by the dates QFileSystemModel has no column for too (created, added)
    — with folders first and names in natural order (IMG_2 before IMG_10). Passes through the
    file-model calls the delegates and drag-and-drop make (`filePath`, `isDir`, …)."""

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self.key = "name"
        self._is_fs = True
        self._keys: dict[int, tuple] = {}            # node (fs) or row (results) → sort key, for `key`
        self.show_sizes = True                       # folder sizes in the Size column (and the size sort)
        self.size_filter: tuple[int | None, int | None] | None = None
        self.type_filter = ""                        # "photo" / "video" / "screenshot" (TYPE_FILTERS)
        self.format_exts: frozenset[str] = frozenset()
        self.place: str | None = None                # a Location label ("" = no location), None = any
        self.label_of: Callable[[str, int, int], str | None] | None = None   # (path, mtime, size) → label
        self.labelled = ""                           # "favorite" / "tagged" / "untagged": only those items (LABEL_FILTERS)
        self.tag_hits: set[str] | None = None        # the sidebar's tag filter: paths (NFC) that pass, None = off
        self.year: int | None = None                 # Filter ▸ Year: files taken that year, folders holding any
        self.years: dict[str, object] = {}           # path (NFC) → a file's year / a folder's frozenset (YearPass)
        self.folder_favs = ""                        # "show": only favorite folders; "hide": none of them (files stay)
        self.name_sizes = False                      # "Ireland (2.1 GB)": a folder's size after its name
        self.video_res = ""                          # VIDEO_RES_FILTERS / IMAGE_RES_FILTERS keys, and HDR only
        self.image_res = ""
        self.hdr_only = False
        self.spec_of: Callable[[str, int], tuple | None] | None = None       # (path, mtime) → (long, pixels, hdr)
        self.media_type = ""                         # a media_types.TYPES key: only the photos / videos that are one
        self.media_of: Callable[[str, int], tuple | None] | None = None      # (path, mtime) → its media types
        self.root_path = ""                          # the folder listed — only its own rows are filtered
        self.videos_first = False                    # this folder's "Videos at the Top" (folder_options.py)
        self.hide_motion = True                      # a Live Photo's movie isn't listed beside its photo
        self.bubbled: frozenset[str] = frozenset()   # folders shown as highlight bubbles above: not listed too (NFC)
        self.show_app_hidden = False                 # View ▸ Show Hidden Items: items hidden from the app listed too
        self.listing_hidden = False                  # the Hidden Items collection itself: they're what it lists
        self.setDynamicSortFilter(True)
        # Sizes come in one folder at a time: the order (by size) and the size filter catch up a few
        # times a second, not once per folder — a full re-sort per folder was quadratic in a big listing.
        self._resort = QTimer(self)
        self._resort.setSingleShot(True)
        self._resort.setInterval(200)
        self._resort.timeout.connect(self.invalidate)
        self.lengths_waiting = False                 # sorting by Video Length with some lengths still being read

    def set_size_filter(self, bounds: tuple[int | None, int | None] | None) -> None:
        self.size_filter = bounds
        self.invalidateFilter()

    def set_kind_filters(self, type_filter: str, format_exts: frozenset[str], place: str | None) -> None:
        self.type_filter, self.format_exts, self.place = type_filter, format_exts, place
        self.invalidateFilter()

    def set_year(self, year: int | None) -> None:
        if year != self.year:
            self.year = year
            self.invalidateFilter()

    def add_years(self, found: dict, fresh: bool = False) -> None:
        """What YearPass learnt of the listing (`fresh`: of another folder — what was known goes)."""
        if fresh:
            self.years = {}
        self.years.update(found)
        if self.year is not None and (found or fresh):
            self.invalidateFilter()

    def set_folder_favs(self, mode: str) -> None:
        if mode != self.folder_favs:
            self.folder_favs = mode
            self.invalidateFilter()

    def set_bubbled(self, paths) -> None:
        """The folders the highlight strip is showing — left out of the listing, as on the iPhone (a highlight
        album is in the highlights, not also among the albums below)."""
        paths = frozenset(paths)
        if paths != self.bubbled:
            self.bubbled = paths
            self.invalidateFilter()

    def set_labelled(self, which: str) -> None:
        if which != self.labelled:
            self.labelled = which
            self.invalidateFilter()

    def set_tag_hits(self, hits: set[str] | None) -> None:
        """The items the sidebar's chosen tags let through (`Pane._apply_tag_filter`): the files carrying them and
        the folders holding such files; None lets everything through."""
        if hits != self.tag_hits:
            self.tag_hits = hits
            self.invalidateFilter()

    def set_name_sizes(self, on: bool) -> None:
        self.name_sizes = bool(on)
        if self._is_fs and self.root_path:           # every name in the listing is drawn again
            parent = self.mapFromSource(self.sourceModel().index(self.root_path))
            rows = self.rowCount(parent)
            if rows:
                self.dataChanged.emit(self.index(0, 0, parent), self.index(rows - 1, 0, parent),
                                      [Qt.ItemDataRole.DisplayRole])

    def shown_name(self, index: QModelIndex) -> str:
        """The item's name as the views draw it: a folder's with its size after it — "Ireland (2.1 GB)" — when
        Show Size is on and the size has been added up (till then, just the name)."""
        return self.fileName(index) + self.size_suffix(index)

    def size_suffix(self, index: QModelIndex) -> str:
        """" (2.1 GB)" for a folder under Show Size, once its size is known — else ""."""
        if self.name_sizes and self._is_fs and self.isDir(index):
            size = folder_size(self.filePath(index))
            if size is not None:
                return f" ({human(size)})"
        return ""

    def set_res_filters(self, video_res: str, image_res: str, hdr_only: bool) -> None:
        if (video_res, image_res, hdr_only) != (self.video_res, self.image_res, self.hdr_only):
            self.video_res, self.image_res, self.hdr_only = video_res, image_res, hdr_only
            self.invalidateFilter()

    def by_spec(self) -> bool:
        return bool(self.video_res or self.image_res or self.hdr_only)

    def set_media_type(self, key: str) -> None:
        if key != self.media_type:
            self.media_type = key
            self.invalidateFilter()

    def filtering(self) -> bool:
        return bool(self.size_filter is not None or self.type_filter or self.format_exts or self.place is not None
                    or self.by_spec() or self.folder_favs or self.labelled or self.year is not None
                    or self.media_type or self.tag_hits is not None)

    def filterAcceptsRow(self, row: int, parent: QModelIndex) -> bool:  # noqa: N802
        if self.hide_motion and LIVE is not None and LIVE.any():
            model = self.sourceModel()
            if LIVE.is_motion(model.filePath(model.index(row, 0, parent))):
                return False                         # the Live Photo is its photo's tile (View ▸ Show Live Photo Videos)
        if self.bubbled and self._is_fs:
            model = self.sourceModel()
            path = model.filePath(model.index(row, 0, parent))
            if (path if path.isascii() else unicodedata.normalize("NFC", path)) in self.bubbled:
                return False                         # it's a bubble above the files
        if not self.show_app_hidden and not self.listing_hidden:
            model = self.sourceModel()
            path = model.filePath(model.index(row, 0, parent))
            if path and hidden_items.is_hidden(path):
                return False                         # hidden from the app (hidden_items.py) — kept on the drive
        if not self.filtering():
            return True
        src = self.sourceModel()
        if self._is_fs and (not parent.isValid() or src.filePath(parent) != self.root_path):
            return True                              # never the listed folder's own ancestors
        idx = src.index(row, 0, parent)
        is_dir = src.isDir(idx)
        if self.tag_hits is not None:                # the sidebar's tags: carried, or held somewhere inside
            path = src.filePath(idx)
            if (path if path.isascii() else unicodedata.normalize("NFC", path)) not in self.tag_hits:
                return False
        if self.labelled:                            # files and folders alike: favorited / carrying a tag / carrying none
            path = src.filePath(idx)
            if self.labelled == "favorite":
                if "favorite" not in labels_of(path):
                    return False
            elif bool(tag_store().tags(path, fresh=False)) != (self.labelled == "tagged"):
                return False
        if self.folder_favs and is_dir:              # folders only: the files beside them are left as they are
            fav = "favorite" in labels_of(src.filePath(idx))
            if fav != (self.folder_favs == "show"):
                return False
        if self.type_filter or self.format_exts:     # files only, as on the iPhone
            if is_dir:
                return False
            path = src.filePath(idx)
            if self.format_exts and os.path.splitext(path)[1].lower() not in self.format_exts:
                return False
            if self.type_filter and type_of(path) != self.type_filter:
                return False
        if self.by_spec():                           # photos and videos whose size is known, as on the iPhone
            if is_dir or self.spec_of is None:
                return False
            path = src.filePath(idx)
            kind = kind_of(path)
            if kind == "other":
                return False
            spec = self.spec_of(path, src.lastModified(idx).toSecsSinceEpoch())
            if not res_passes(kind, spec, self.video_res, self.image_res, self.hdr_only):
                return False                         # (not read yet: it appears when it has been — `Pane._specs_in`)
        if self.media_type:                          # photos and videos that are one — files only, like Type
            if is_dir or self.media_of is None:
                return False
            path = src.filePath(idx)
            if kind_of(path) == "other":
                return False
            kinds = self.media_of(path, src.lastModified(idx).toSecsSinceEpoch())
            if not kinds or self.media_type not in kinds:
                return False                         # (not read yet: it appears when it has been — `Pane._media_in`)
        if self.place is not None and not is_dir:    # folders stay: their places aren't all read
            path, mtime, size = src.filePath(idx), src.lastModified(idx).toSecsSinceEpoch(), src.size(idx)
            if self.place.startswith("@"):             # a whole country ("@cc:FR") or region ("@region:US.NY")
                kind, _, value = self.place[1:].partition(":")
                b = places.shared().bin(path, mtime, size)
                if kind == "bins":
                    if not b or b not in value.split(";"):
                        return False
                else:
                    cc, _country, region_key, _region = places.shared().where(b) if b else ("", "", "", "")
                    if (cc if kind == "cc" else region_key) != value:
                        return False
            elif self.label_of is None or self.label_of(path, mtime, size) != self.place:
                return False
        if self.year is not None:                    # the iPhone's Year: files of that year, folders holding any
            got = self.years.get(_nfc(src.filePath(idx)))
            if is_dir:
                if isinstance(got, frozenset) and self.year not in got:
                    return False                     # (a folder not looked through yet stays, as on the iPhone)
            else:
                if not isinstance(got, int):         # not read yet: its file date — corrected as YearPass reads it
                    got = src.lastModified(idx).date().year()
                if got != self.year:
                    return False
        if self.size_filter is None:
            return True
        lo, hi = self.size_filter
        if is_dir:
            size = folder_size(src.filePath(idx))
            if size is None:                         # not calculated yet: shown, except by "Empty" until known
                return not (lo == 0 and hi == 0)
        else:
            size = src.size(idx)
        return (lo is None or size >= lo) and (hi is None or size <= hi)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if self._is_fs and self.show_sizes and index.isValid() and self.isDir(index):
            if index.column() == 1:
                if role == Qt.ItemDataRole.DisplayRole:
                    size = folder_size(self.filePath(index))
                    return "—" if size is None else human(size)
                if role == Qt.ItemDataRole.TextAlignmentRole:
                    return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            elif index.column() == 0 and role == Qt.ItemDataRole.DisplayRole and self.name_sizes:
                return self.shown_name(index)              # (the list view's Name column; the tiles ask themselves)
            elif index.column() == 0 and role == Qt.ItemDataRole.ToolTipRole:
                size = folder_size(self.filePath(index))
                return self.filePath(index) + ("" if size is None else f"\n{human(size)}")
        if self._is_fs and index.isValid():
            if index.column() == 1 and role == Qt.ItemDataRole.DisplayRole and not self.isDir(index):
                # the size as the status line and every tool say it ("2.1 MB"), not the file model's "2.05 MiB"
                return human(self.sourceModel().size(self.mapToSource(index)))
            if index.column() == 0 and role == Qt.ItemDataRole.ToolTipRole:
                return self._tip(self.filePath(index), self.isDir(index),
                                 None if self.isDir(index) else self.sourceModel().size(self.mapToSource(index)))
            if index.column() == 2 and role == Qt.ItemDataRole.DisplayRole and LIVE is not None \
                    and LIVE.motion(self.filePath(index)):
                return "Live Photo"                        # (the list has no tile to carry the LIVE mark)
        return super().data(index, role)

    def headerData(self, section: int, orientation, role: int = Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if self._is_fs and orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole \
                and section == 2:
            return "Kind"                                  # the file model's "Type": everywhere else it's Kind
        return super().headerData(section, orientation, role)

    @staticmethod
    def _tip(path: str, is_dir: bool, size: int | None) -> str:
        """What hovering over an item says: its whole name (tiles cut long ones short), then what it is, how
        big, when it was changed, and its tags."""
        lines = [os.path.basename(path.rstrip("/")) or path]
        facts = [kind_name(path, is_dir)]
        if size is not None:
            facts.append(human(size))
        try:
            facts.append(time.strftime("%b %-d, %Y at %-I:%M %p", time.localtime(os.path.getmtime(path))))
        except (OSError, ValueError):
            pass
        lines.append(" · ".join(facts))
        try:
            tags = tag_store().tags(path, fresh=False)
            if tags:
                lines.append(", ".join("#" + t for t in tags[:8]) + (f" +{len(tags) - 8}" if len(tags) > 8 else ""))
        except Exception:  # noqa: BLE001 — a tooltip never fails the view
            pass
        return "\n".join(lines)

    def size_known(self, path: str) -> None:
        """A folder's size came in: its row shows it; the order and the filter follow when they
        depend on sizes."""
        if not self._is_fs:
            return
        src_idx = self.sourceModel().index(path)
        if not src_idx.isValid():
            return
        self._keys.pop(src_idx.internalId(), None)
        if (self.key == "size" or self.size_filter is not None) and not self._resort.isActive():
            self._resort.start()
        idx = self.mapFromSource(src_idx)
        if idx.isValid():
            cell = idx.siblingAtColumn(1)
            self.dataChanged.emit(idx if self.name_sizes else cell, cell, [Qt.ItemDataRole.DisplayRole])

    def set_source(self, model: "QFileSystemModel | ResultsModel") -> None:
        self._is_fs = isinstance(model, QFileSystemModel)
        self._keys.clear()
        self.setSourceModel(model)

    def set_sort(self, key: str, order: Qt.SortOrder) -> None:
        self.key = key
        self._keys.clear()
        self.sort(-1)                                  # a new key with the same column is still a new order
        self.sort(_KEY_COLUMN.get(key, 0), order)

    def set_videos_first(self, on: bool) -> None:
        """Videos before the other files (folders still first), whatever the sort — which then orders the
        videos among themselves and the rest among themselves."""
        if on == self.videos_first:
            return
        self.videos_first = on
        self._keys.clear()
        order = self.sortOrder()
        self.sort(-1)
        self.sort(_KEY_COLUMN.get(self.key, 0), order)

    def forget_keys(self) -> None:
        self._keys.clear()

    def lengths_in(self) -> None:
        """Videos' lengths were read (facts()[0].ready): under Video Length the order is made again with them."""
        if self.key == "length" and self.lengths_waiting and not self._resort.isActive():
            self.lengths_waiting = False
            self._keys.clear()
            self._resort.start()

    # -- QFileSystemModel's face
    def filePath(self, index: QModelIndex) -> str:  # noqa: N802
        return self.sourceModel().filePath(self.mapToSource(index)) if index.isValid() else ""

    def isDir(self, index: QModelIndex) -> bool:  # noqa: N802
        return self.sourceModel().isDir(self.mapToSource(index)) if index.isValid() else False

    def fileIcon(self, index: QModelIndex) -> QIcon:  # noqa: N802
        return self.sourceModel().fileIcon(self.mapToSource(index))

    def fileName(self, index: QModelIndex) -> str:  # noqa: N802
        return self.sourceModel().fileName(self.mapToSource(index))

    def lastModified(self, index: QModelIndex) -> QDateTime:  # noqa: N802
        return self.sourceModel().lastModified(self.mapToSource(index))

    def iconProvider(self) -> QFileIconProvider:  # noqa: N802
        return self.sourceModel().iconProvider()

    def index_for(self, path: str) -> QModelIndex:
        src = self.sourceModel()
        return self.mapFromSource(src.index(path) if self._is_fs else src.index_for(path))

    # -- order
    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:  # noqa: N802
        kl, kr = self._sort_key(left), self._sort_key(right)
        if kl[0] != kr[0]:                             # folders stay first whichever way the order runs
            less = kl[0] < kr[0]
            return less if self.sortOrder() == Qt.SortOrder.AscendingOrder else not less
        return kl[1:] < kr[1:]

    def _sort_key(self, idx: QModelIndex) -> tuple:
        cid = idx.internalId() if self._is_fs else idx.row()
        k = self._keys.get(cid)
        if k is None:
            k = self._keys[cid] = self._make_key(idx)
        return k

    def _make_key(self, idx: QModelIndex) -> tuple:
        src = self.sourceModel()
        is_dir = src.isDir(idx)
        name = src.fileName(idx)
        group, nat = (0 if is_dir else 1), natural_key(name)
        if self.videos_first and not is_dir:           # folders, then videos, then everything else
            group = 1 if os.path.splitext(name)[1].lower() in VIDEO_EXT else 2
        key = self.key
        if key == "kind":
            return (group, "" if is_dir else os.path.splitext(name)[1].lower(), nat)
        if key == "size":
            return (group, (folder_size(src.filePath(idx)) or 0) if is_dir else src.size(idx), nat)
        if key == "modified":
            return (group, src.lastModified(idx).toMSecsSinceEpoch(), nat)
        if key in ("created", "added"):
            created, added = file_times(src.filePath(idx))
            return (group, added if key == "added" else created, nat)
        if key == "length":                            # videos first, by how long they run; then the rest by name
            if is_dir:
                return (group, 0, nat)
            path = src.filePath(idx)
            if os.path.splitext(path)[1].lower() not in VIDEO_EXT:
                return (2, 0, nat)
            seconds = facts()[0].get((path, src.lastModified(idx).toSecsSinceEpoch()))
            if seconds is None:
                self.lengths_waiting = True            # (read in the background: the order catches up — `lengths_in`)
            return (1, seconds if seconds is not None else -1.0, nat)
        if key == "reactions":                         # no score: below every score (last, highest first)
            score = None if is_dir else reaction_score(src.filePath(idx))
            return (group, -1 if score is None else score, nat)
        return (group, nat)


# ============================================================================ pane


class Selection(NamedTuple):
    """What's selected in a pane, read from the listing in one pass (no disk access)."""
    paths: list[str]
    files: int
    file_bytes: int                  # the files' sizes, as the listing has them
    folders: list[str]


class FolderViews:
    """How each place was last shown — as icons or as a list, and sorted how — so Back, Forward or
    opening it again (after a relaunch too) shows it that way again, as Finder does: a folder of folders
    left as a list by name is still a list by name after a look inside one of them as icons. A place
    never shown before takes the view on screen. Shared by both panes; the most recent LIMIT places are
    kept in the settings (a search's results only for the session)."""

    LIMIT = 1000

    def __init__(self, settings: QSettings) -> None:
        self.settings = settings
        self.views: OrderedDict[str, tuple[str, str, str]] = OrderedDict()
        try:
            raw = json.loads(str(settings.value("views", "") or "{}"))
        except ValueError:
            raw = {}
        for loc, v in (raw.items() if isinstance(raw, dict) else ()):
            loc = app_identity.current_url(loc)         # kept from before the app's rename
            if isinstance(v, list) and len(v) == 3 and v[0] in ("grid", "list", "photos") and v[1] in dict(SORT_KEYS) \
                    and v[2] in ("asc", "desc"):
                self.views[loc] = (v[0], v[1], v[2])

    def get(self, loc: str) -> tuple[str, str, Qt.SortOrder] | None:
        v = self.views.get(loc)
        if v is None:
            return None
        return v[0], v[1], Qt.SortOrder.DescendingOrder if v[2] == "desc" else Qt.SortOrder.AscendingOrder

    def put(self, loc: str, mode: str, key: str, order: Qt.SortOrder) -> None:
        v = (mode, key, "desc" if order == Qt.SortOrder.DescendingOrder else "asc")
        if self.views.get(loc) == v and next(reversed(self.views)) == loc:
            return
        self.views.pop(loc, None)
        self.views[loc] = v
        while len(self.views) > self.LIMIT:
            self.views.popitem(last=False)
        self._save()

    def _save(self) -> None:
        self.settings.setValue("views", json.dumps({k: list(x) for k, x in self.views.items()
                                                    if not k.startswith(SEARCH)}))

    def set_all(self, mode: str) -> int:
        """Every remembered place is shown as `mode` (its sorting kept). Returns how many changed."""
        changed = 0
        for loc, v in list(self.views.items()):
            if v[0] != mode:
                self.views[loc] = (mode, v[1], v[2])
                changed += 1
        if changed:
            self._save()
        return changed


class Pane(QWidget):
    """One Finder window's worth: header (back/forward, title, sort, search, view toggle), the
    views, path bar and status bar. Besides folders it shows two kinds of collection in the same
    views: All Videos, and a search's results (`searches` remembers each run so back/forward can
    bring it up again)."""

    dropped = Signal(list, str)          # paths, target folder
    activated = Signal(object)           # this pane got focus/clicked
    location_changed = Signal(str)
    _where_ready = Signal(object)        # the places and streets the search can suggest, gathered off this thread
    selection_changed = Signal()
    tag_filter_changed = Signal()        # the sidebar's tags chosen for this pane changed (MainWindow redraws them)
    airdrop_note = Signal(str)           # lines from the AirDrop thread → the status line
    _bubbles_found = Signal(str, object, object)   # (folder, highlights.Listing, {path: mtime}) from its reading thread
    _live_found = Signal(str, bool)                # (folder, anything new) — its Live Photos were read (live_photo.Index)
    _live_done = Signal(object, str)               # (live_photo.Made or None, why not) — Make Live Photo finished

    def __init__(self, role: str, settings: QSettings, views: FolderViews | None = None) -> None:
        super().__init__()
        self.role = role                 # "From" | "To"
        self.settings = settings
        self.views = views or FolderViews(settings)     # each place's own list/icons and sort
        self._volume = ""                # the location's volume (a folder's)
        self._free = ("", 0.0, 0)        # (volume, when, bytes): its free space, read now and then
        self.location = ""
        self.folder = ""                 # the last real folder: where a search starts, and returns to
        self.history: list[str] = []
        self.future: list[str] = []
        # Where each folder was scrolled to when it was left, so that coming back to it — Back, Forward, or up
        # from a folder inside it — shows the same place and not its top (`_restore_scroll`).
        self._scroll_at: dict[str, int] = {}
        self._scroll_want: tuple[str, int] | None = None
        self._scroll_tries = 0
        self._scroll_held = 0
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setInterval(50)
        self._scroll_timer.timeout.connect(self._restore_scroll)
        self._acting_on: list[str] = []                    # a bubble's menu is up: "the selection" is its folder
        self._bubbled_before: dict[str, frozenset] = {}    # folder → the folders that were its bubbles last time
        self.drop_target: str | None = None
        self.icon_px = int(settings.value(f"{role}/icon", 84))
        self.gap = int(settings.value(f"{role}/gap", 34))      # room around each tile; 2 packs them edge to edge
        self.photo_gap = max(0, min(12, int(settings.value(f"{role}/photoGap", 2))))   # the Photos view's, in pixels
        self.folder_covers = str(settings.value("folderCovers/show", "true")).lower() != "false"
        import folder_covers
        import item_covers
        folder_covers.default(settings)
        item_covers.default(settings)
        self.active = False
        self.searches: dict[str, SearchRun] = {}               # location → what was searched, and where
        self._search_n = 0
        self._where: tuple[list, list, list] = ([], [], [])   # (places, streets, landmarks), each (name, files)
        self._where_at = 0.0
        self._where_loading = False
        self._where_ready.connect(self._where_in)
        self._pending_reveal: str | None = None
        self._note_at = 0.0              # when a transient note (AirDrop, Trash) took the status line
        self.folder_sort = (str(settings.value(f"{role}/sort", "name")), self._order(settings.value(f"{role}/order", "asc")))
        if self.folder_sort[0] not in dict(SORT_KEYS):
            self.folder_sort = ("name", Qt.SortOrder.AscendingOrder)
        self.results_sort = ("modified", Qt.SortOrder.DescendingOrder)   # newest first, like All Videos

        self.fs = QFileSystemModel(self)
        self._icons = QFileIconProvider()          # native Finder icons on macOS; kept alive with the pane
        self.fs.setIconProvider(self._icons)
        self.fs.setReadOnly(True)
        self.fs.setFilter(QDir.Filter.AllDirs | QDir.Filter.Files | QDir.Filter.NoDotAndDotDot)
        # The status line is refreshed a moment after rows come or go, never from inside the model's
        # own signal: asking the model for anything mid-insertion, with the sorting proxy still
        # catching up, is a crash.
        self._status_soon = QTimer(self)
        self._status_soon.setSingleShot(True)
        self._status_soon.setInterval(80)
        self._status_soon.timeout.connect(self.update_status)
        self.fs.directoryLoaded.connect(lambda _p: (self._status_soon.start(), self._try_reveal()))
        self.fs.rowsInserted.connect(lambda *_: self._status_soon.start())
        self.fs.rowsRemoved.connect(lambda *_: self._status_soon.start())
        # Results (searches, All Videos): the same views over a model the scanner fills in batches.
        self.results = ResultsModel(self, self._icons)
        self.results.rowsInserted.connect(lambda *_: self._status_soon.start())
        self.results.rowsRemoved.connect(lambda *_: self._status_soon.start())
        self.model = PaneModel(self)               # what the views show: fs or results, in the chosen order
        self.model.set_source(self.fs)
        facts()[0].ready.connect(self.model.lengths_in, Qt.ConnectionType.QueuedConnection)
        self.model.show_sizes = settings.value(f"{role}/sizes", "true") == "true"
        self.model.name_sizes = self.model.show_sizes and settings.value(f"{role}/name_sizes", "false") == "true"
        self.size_filter_key = ""
        self.folder_fav_key = ""                    # "show" / "hide": favorite folders only, or none of them
        self._age_run: AgePass | None = None        # the Age menu's count of a folder's ages, while it runs
        self._age_counts: dict[int, int] = {}
        self._age_looked = 0
        self._ages_for = ""                         # the folder `_age_counts` is of
        self._ages_at = 0.0
        self.label_filter_key = ""                  # "favorite" / "tagged" / "untagged": only those items
        # The sidebar's Tags, chosen for this folder (§6ce): what carries them — all of them, or any with Match Any —
        # and the folders holding such files. Kept going down into the folders inside; going anywhere else clears it.
        self.tag_filter: list[str] = []
        self.tag_any = False
        self._tag_home = ""                         # the folder the first tag was chosen in
        self.location_changed.connect(self._tag_filter_follow)
        self.year_filter: int | None = None         # Filter ▸ Year (stays as you move from folder to folder)
        self._year_run: YearPass | None = None      # the count of a folder's years, while it runs
        self._year_counts: dict[int, int] = {}
        self._year_looked = 0
        self._years_for = ""                        # the folder `_year_counts` (and the model's years) are of
        self._years_at = 0.0
        self.location_changed.connect(self._years_follow)
        # The iPhone's Type, Format and Location filters (`_filter_menu`). Type, Format and size stay as you move
        # from folder to folder; a Location is the listing's own, so it's cleared when you leave.
        self.type_filter_key = ""
        self.format_filter_key = ""
        self.place_filter: str | None = None
        self.model.label_of = lambda path, mtime, size: places.shared().label(path, mtime, size)
        # The iPhone's resolution and HDR filters. They go by each file's size in pixels, read in the background
        # the first time (`specs`) — the listing fills in as they come (`_specs_in`).
        self.video_res_key = ""
        self.image_res_key = ""
        self.hdr_only = False
        self.media_type_key = ""                    # Filter ▸ Media Type (media_types.TYPES), read like the specs
        self._media_wired = False
        self._specs_wired = False
        self._spec_soon = QTimer(self)
        self._spec_soon.setSingleShot(True)
        self._spec_soon.setInterval(300)
        self._spec_soon.timeout.connect(self._specs_caught_up)
        self._place_run: PlacePass | None = None
        self._place_note = ""                       # "Reading locations… 50 of 500", or why places can't be named
        self._places_done: tuple[str, int] | None = None   # (listing, files) the last finished pass covered
        self._places_at = 0.0
        self.scanner: FileScanner | EmptyFolderScanner | TagScanner | None = None
        # Folder sizes arrive from the worker thread; the listing asks for its folders' as it loads.
        sizer().ready.connect(self._size_ready, Qt.ConnectionType.QueuedConnection)
        # A folder files are pouring into is re-listed (directoryLoaded) many times a second: its sizes and
        # thumbnails are asked for at most a few times a second — once a second while a transfer runs —
        # not on every one.
        self._listing_soon = QTimer(self)
        self._listing_soon.setSingleShot(True)
        self._listing_soon.timeout.connect(lambda: (self._request_sizes(), self._prefetch_thumbs()))
        self.fs.directoryLoaded.connect(lambda _p: None if self._listing_soon.isActive()
                                        else self._listing_soon.start(1000 if TRANSFERRING else 150))
        self.fs.directoryLoaded.connect(lambda p: check_carried(p) if p == self.location else None)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # header
        header = QWidget(objectName="PaneHeader")
        h = QHBoxLayout(header)
        h.setContentsMargins(10, 8, 10, 8)
        h.setSpacing(4)
        self.back_btn = self._tool("back", "Back (⌘[)", self.go_back, "Nav")
        self.fwd_btn = self._tool("forward", "Forward (⌘])", self.go_forward, "Nav")
        for b, back in ((self.back_btn, True), (self.fwd_btn, False)):      # press and hold (or right-click):
            b.setProperty("history", True)                                   # (no menu arrow on these two)
            b.setMenu(self._history_menu(back))                              # where Back / Forward would go, to
            b.setPopupMode(QToolButton.ToolButtonPopupMode.DelayedPopup)     # jump several steps at once
            b.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            b.customContextMenuRequested.connect(lambda pos, b=b: b.menu().popup(b.mapToGlobal(pos)))
        self.back_btn.setToolTip("Back (⌘[) — press and hold for where you've been")
        self.fwd_btn.setToolTip("Forward (⌘]) — press and hold for the list")
        h.addWidget(self._glass_group(self.back_btn, self.fwd_btn))
        # Back to the browse page, from anywhere it led (a tile's search, Albums, a highlight) — browse_page.py
        self.browse_back_btn = QToolButton(objectName="Scope")
        self.browse_back_btn.setText("‹ Browse")
        self.browse_back_btn.setToolTip("Back to the browse page (Back does the same)")
        self.browse_back_btn.setAutoRaise(True)
        self.browse_back_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.browse_back_btn.clicked.connect(lambda: self.back_to_browse())
        self.browse_back_btn.hide()
        h.addWidget(self.browse_back_btn)
        self._from_browse: dict[str, str] = {}             # a place the browse page led to → where it was opened
        h.addSpacing(6)
        self.chip = QLabel(role.upper(), objectName="RoleChip")
        h.addWidget(self.chip)
        h.addSpacing(4)
        self.title = QLabel(objectName="PaneTitle")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.title.setMinimumWidth(70)                     # the folder's name never squeezed away to nothing
        h.addWidget(self.title, 1)
        self.search = QLineEdit(objectName="Search")
        self.search.setPlaceholderText("Search")
        self.search.setAccessibleName("Search")
        self.search.setToolTip(
            "Words in the name or tags — press Return (⌘F from anywhere). Then the results follow as you type.\n"
            "“route 66” together · -blurry not this · tag:beach or #beach · is:favorite · is:ai · is:untagged\n"
            "in:seligman inside such a folder · date:2020-06 · before:2021 · after:2020 · date:week\n"
            "Where it was taken: paris · place:\"lake tahoe\" · near:tahoe · country:france · is:located\n"
            "…and, once street names are read (Tools menu): \"abbey road\" · street:rivoli · landmark:louvre · zip:75001\n"
            ".heic · *.mov · kind:video · size:>100mb\n"
            "Case, accents and separators don't matter: img 1003 finds IMG_1003.jpg")
        self._recent = QStringListModel(self._recent_searches(), self)
        completer = QCompleter(self._recent, self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.search.setCompleter(completer)
        self._live = QTimer(self)                          # the results follow the typing, a moment behind
        self._live.setSingleShot(True)
        self._live.setInterval(280)
        self._live.timeout.connect(self._live_search)
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(90)                    # gives way in a narrow pane (Split View) before the
        self.search.setMaximumWidth(190)                   # tools beside it are covered
        self.search.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.search.returnPressed.connect(self.run_search)
        self.search.textChanged.connect(self._search_text_changed)
        self.search.installEventFilter(self)
        h.addWidget(self.search)
        h.addSpacing(2)
        self.filter_btn = self._tool("funnel", "Filter — favorites, tagged, type, format, resolution, HDR, age, "
                                     "location, size", None, "Nav")
        self.filter_btn.setMenu(self._filter_menu())
        self.filter_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.sort_btn = self._tool("sort", "Sort by", None, "Nav")
        self.sort_btn.setMenu(self._sort_menu())
        self.sort_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.new_folder_btn = self._tool("plus", "New Folder (⇧⌘N)", self.new_folder, "Nav")
        self.tags_btn = self._tool("tag", "Tags (⌘T) — for the selected files, or everything inside the selected "
                                   "folders. They show up in Photo Browser on the iPhone.", self.edit_tags, "Nav")
        h.addWidget(self._glass_group(self.filter_btn, self.sort_btn, self.new_folder_btn, self.tags_btn))
        h.addSpacing(6)
        self.grid_btn = self._tool("grid", "as Icons (⌘1)", lambda: self.set_mode("grid"), "Seg")
        self.list_btn = self._tool("list", "as List (⌘2)", lambda: self.set_mode("list"), "Seg")
        self.photos_btn = self._tool("photos", "as Photo Grid (⌘3) — the iPhone's grid: square pictures edge to "
                                     "edge at any size, video lengths; double-click opens the viewer",
                                     lambda: self.set_mode("photos"), "Seg")
        for b in (self.grid_btn, self.list_btn, self.photos_btn):
            b.setCheckable(True)
        group = QButtonGroup(self)
        group.setExclusive(True)
        group.addButton(self.grid_btn)
        group.addButton(self.list_btn)
        group.addButton(self.photos_btn)
        h.addWidget(self._glass_group(self.grid_btn, self.list_btn, self.photos_btn))
        h.addSpacing(6)
        self.split_btn = self._tool("split", "Split View (⌘\\) — a second pane beside this one, to move or copy "
                                    "files into (the SSD, say)", None, "Seg")
        self.split_btn.setCheckable(True)
        self.swap_btn = self._tool("swap", "Swap Sides (⇧⌘\\) — what's on the left goes to the right, and what's "
                                   "on the right to the left", None, "Seg")
        self.swap_btn.setVisible(False)                    # only means something in Split View
        h.addWidget(self._glass_group(self.swap_btn, self.split_btn))
        root.addWidget(header)
        self._pane_header = header

        # the folder header — the folder's cover, its name and counts, Play and Shuffle, on a band coloured from
        # the cover (folder_header.py; View ▸ Folder Header turns it off)
        import folder_header
        self.folder_header = folder_header.FolderHeader(folder_header.Hooks(
            picture=self._header_picture, play=self._header_play, favorite=lambda f: "favorite" in labels_of(f),
            set_favorite=lambda f, on: self.set_label([f], "favorite", on), menu=self._header_menu,
            theme=lambda: THEME, reduce_motion=reduce_motion,
            thumbs_ready=THUMBS.ready if THUMBS is not None else None))
        self.folder_header.hide()
        root.addWidget(self.folder_header)
        self.location_changed.connect(lambda _p: self._update_folder_header())

        # scope bar — Finder's "Search: This Mac | “Downloads”", shown while a search is up
        self.scopebar = QWidget(objectName="ScopeBar")
        sb = QHBoxLayout(self.scopebar)
        sb.setContentsMargins(10, 4, 10, 4)
        sb.setSpacing(6)
        sb.addWidget(QLabel("Search:"))
        self.scope_volume = QToolButton(objectName="Scope")
        self.scope_folder = QToolButton(objectName="Scope")
        for b in (self.scope_volume, self.scope_folder):
            b.setCheckable(True)
            b.setAutoRaise(True)
            b.clicked.connect(self._scope_clicked)
            sb.addWidget(b)
        scopes = QButtonGroup(self)
        scopes.setExclusive(True)
        scopes.addButton(self.scope_volume)
        scopes.addButton(self.scope_folder)
        (self.scope_volume if settings.value(f"{role}/scope", "folder") == "volume" else self.scope_folder).setChecked(True)
        sb.addStretch(1)
        self.add_filter_btn = QToolButton(objectName="Scope")
        self.add_filter_btn.setText("Add Filter")
        self.add_filter_btn.setToolTip("Narrow the search: a tag, Favorites, a date, a folder, a word to leave out")
        self.add_filter_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.add_filter_btn.setAutoRaise(True)
        filter_menu = QMenu(self.add_filter_btn)
        filter_menu.aboutToShow.connect(lambda m=filter_menu: self._fill_search_filters(m))
        self.add_filter_btn.setMenu(filter_menu)
        sb.addWidget(self.add_filter_btn)
        sb.addWidget(QLabel("Kind:"))
        self.kind_box = QComboBox()
        for key, label in KIND_LABELS:
            self.kind_box.addItem(label, key)
        self.kind_box.currentIndexChanged.connect(lambda _i: self.run_search(if_active=True))
        sb.addWidget(self.kind_box)
        self.scopebar.hide()
        root.addWidget(self.scopebar)

        # the filters in force, each one a chip that takes itself off (the funnel's menu says the same, but only
        # when it's opened — a listing that's missing things should say why where it can be seen)
        self.chipbar = QWidget(objectName="ChipBar")
        self.chip_row = QHBoxLayout(self.chipbar)
        self.chip_row.setContentsMargins(10, 4, 10, 4)
        self.chip_row.setSpacing(6)
        self._chips_shown: tuple = ()
        self.chipbar.hide()
        root.addWidget(self.chipbar)

        # views
        self.photos = False                            # the Photos view (the iPhone's grid) in the grid's place
        self.grid = GridView(self)
        self.grid_delegate = GridDelegate(self)
        self.photo_delegate = PhotoDelegate(self)
        self.grid.setItemDelegate(self.grid_delegate)
        self.list = ListView(self)
        self.list.setItemDelegate(ListDelegate(self))
        self.grid.setModel(self.model)
        self.list.setModel(self.model)
        self.list.setSelectionModel(self.grid.selectionModel())
        # Told once per burst, not per change: when a move takes selected originals away one by one,
        # each removal changes the selection, and re-reading a selection of thousands that often froze
        # the window.
        self._sel_soon = QTimer(self)
        self._sel_soon.setSingleShot(True)
        self._sel_soon.setInterval(60)
        self._sel_soon.timeout.connect(self.selection_changed.emit)
        self.grid.selectionModel().selectionChanged.connect(
            lambda *_: None if self._sel_soon.isActive() else self._sel_soon.start())
        hdr = self.list.header()
        hdr.setSectionsClickable(True)
        hdr.setSortIndicatorShown(True)
        hdr.sortIndicatorChanged.connect(self._header_sort)
        self._layout_header()
        # The folder's highlights — the iPhone app's bubbles — above its files (highlights.py, highlight_strip.py).
        import highlight_strip
        self.bubbles = highlight_strip.HighlightStrip(folder_picture, lambda: THEME)
        self.bubbles.opened.connect(self.go)
        self.bubbles.menu_wanted.connect(self._bubble_menu)
        self.bubbles.files_toggled.connect(self._review_files)
        self.bubbles.hide()
        self._bubbles_found.connect(self._show_bubbles, Qt.ConnectionType.QueuedConnection)
        self._bubbles_soon = QTimer(self)                  # the folder changed: its bubbles are read again, once
        self._bubbles_soon.setSingleShot(True)
        self._bubbles_soon.setInterval(600)
        self._bubbles_soon.timeout.connect(self._load_bubbles)
        self.fs.directoryLoaded.connect(lambda p: self._bubbles_soon.start() if p == self.location else None)

        def listing_changed(parent, *_rest) -> None:       # a folder made, renamed or trashed here: it may be
            if self.fs.filePath(parent) == self.location:   # (or have been) a bubble — which isn't listed, so the
                self._bubbles_soon.start()                  # strip is the only place the change can show
        self.fs.rowsInserted.connect(listing_changed)
        self.fs.rowsRemoved.connect(listing_changed)
        self._live_found.connect(self._live_looked, Qt.ConnectionType.QueuedConnection)
        self._live_done.connect(self._live_finished, Qt.ConnectionType.QueuedConnection)
        self._live_soon = QTimer(self)                     # the folder's Live Photos, read once it has listed
        self._live_soon.setSingleShot(True)
        self._live_soon.setInterval(300)
        self._live_soon.timeout.connect(self._load_live)
        self.fs.directoryLoaded.connect(lambda p: self._live_soon.start() if p == self.location else None)
        self.review_files = False                          # a Reviews folder's ordinary listing shown too
        root.addWidget(self.bubbles)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.grid)
        self.stack.addWidget(self.list)
        root.addWidget(self.stack, 1)
        # the browse page — tiles for searches, laid over the listing while the empty search field has focus
        # (browse_page.py; View ▸ Browse Page When Searching turns it off)
        import browse_page
        self.browse = browse_page.BrowsePage(browse_page.Hooks(
            search=self._browse_search, albums=self._browse_albums,
            open_folder=lambda p: self._from_browse_to(lambda: self.go(p)), drive=self._browse_drive,
            recent=self._recent_searches, tags=lambda: tag_store().counts(), places=self._browse_places,
            people=self._browse_people, highlights=self._browse_highlights, picture=folder_picture,
            theme=lambda: THEME, close=lambda: (self.hide_browse(), self.view().setFocus()),
            bubble_menu=self._bubble_menu, reduce_motion=reduce_motion), self)
        self.browse.hide()
        self.location_changed.connect(lambda _p: self.hide_browse())
        self.location_changed.connect(lambda _p: self._browse_back_shown())
        self.empty_note = ui_extras.EmptyNote(self.stack)   # "This Folder Is Empty", "No Results"…
        self.toast = ui_extras.Toast(self.stack)            # what just happened, with Undo / Show
        self.toast.restyle(THEME)
        self._loaded_dir = ""                               # the folder whose listing has arrived
        self.fs.directoryLoaded.connect(self._dir_loaded)
        for v in (self.grid, self.list):
            v.doubleClicked.connect(self.open_index)
            v.customContextMenuRequested.connect(lambda pos, v=v: self.context_menu(v, pos))
            v.installEventFilter(self)
            v.viewport().installEventFilter(self)

        # path bar
        self.pathbar = QWidget(objectName="PathBar")
        self.path_layout = QHBoxLayout(self.pathbar)
        self.path_layout.setContentsMargins(8, 3, 8, 3)
        self.path_layout.setSpacing(1)
        root.addWidget(self.pathbar)

        # status bar
        status = QWidget(objectName="StatusBar")
        sl = QHBoxLayout(status)
        sl.setContentsMargins(10, 3, 10, 3)
        sl.setSpacing(8)
        self.status = QLabel()
        self.airdrop_note.connect(self._airdrop_noted)
        self.fs_chip = QLabel(objectName="FsChip")
        # Finder's View Options, inline: how big the tiles are, and how much room is around them.
        self.gap_icon = QLabel()
        self.gap_slider = QSlider(Qt.Orientation.Horizontal)
        self.gap_slider.setRange(2, 48)
        self.gap_slider.setValue(self.gap)
        self.gap_slider.setFixedWidth(64)
        self.gap_slider.setToolTip("Space between items — all the way left for a tight grid")
        self.gap_slider.setAccessibleName("Spacing")
        self.gap_slider.valueChanged.connect(self.set_gap)
        self.size_icon = QLabel()
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(48, 320)
        self.slider.setValue(self.icon_px)
        self.slider.setFixedWidth(90)
        self.slider.setToolTip("Thumbnail size — ⌘+ and ⌘−, pinch on the trackpad, or ⌘ + scroll")
        self.slider.setAccessibleName("Thumbnail size")
        self.slider.valueChanged.connect(self.set_icon_size)
        self.view_controls = [self.gap_icon, self.gap_slider, self.size_icon, self.slider]
        sl.addStretch(1)
        sl.addWidget(self.status)
        sl.addWidget(self.fs_chip)
        sl.addStretch(1)
        sl.addWidget(self.gap_icon)
        sl.addWidget(self.gap_slider)
        sl.addSpacing(6)
        sl.addWidget(self.size_icon)
        sl.addWidget(self.slider)
        self._slider_icons()
        root.addWidget(status)

        self._shortcuts()
        self.set_icon_size(self.icon_px)
        self.set_mode(settings.value(f"{role}/mode", "grid"))
        self._apply_sort(*self.folder_sort)

    # -- building blocks
    @staticmethod
    def _order(value) -> Qt.SortOrder:
        return Qt.SortOrder.DescendingOrder if str(value) == "desc" else Qt.SortOrder.AscendingOrder

    def _layout_header(self) -> None:
        hdr = self.list.header()
        if hdr.visualIndex(3) != 1:
            hdr.moveSection(hdr.visualIndex(3), 1)          # Name, Date Modified, Size, Kind — Finder's order
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setStretchLastSection(False)
        hdr.setMinimumSectionSize(60)                      # the Name column never squeezed away in a narrow pane
        if getattr(self, "_columns_set", False):
            return                                         # widths dragged by hand (or remembered) are kept
        self._columns_set = True
        hdr.resizeSection(1, 90)
        hdr.resizeSection(2, 120)
        hdr.resizeSection(3, 150)

    def _glass_group(self, *buttons: QToolButton) -> QFrame:
        """Related tool buttons in one capsule — Liquid Glass's grouping (glass.py); with the look off the frame
        draws nothing and they sit side by side as before. A button hidden in the group keeps the capsule its
        neighbours' size."""
        box = QFrame(objectName="GlassGroup")
        lay = QHBoxLayout(box)
        lay.setContentsMargins(2, 1, 2, 1)
        lay.setSpacing(1)
        for b in buttons:
            lay.addWidget(b)
        return box

    def _tool(self, icon: str, tip: str, slot, name: str) -> QToolButton:
        b = QToolButton(objectName=name)
        b.setIcon(glyph(icon, THEME.secondary if name == "Nav" else THEME.text, 16))
        b.setIconSize(QSize(16, 16))
        b.setToolTip(tip)
        b.setAccessibleName(re.split(r" \(| — ", tip)[0])       # an icon alone says nothing to VoiceOver
        b.setAutoRaise(True)
        # Not a Tab stop: Tab goes from the search field to the files (each of these is a menu command with a
        # key of its own), and a click doesn't take the keyboard away from the list.
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.setMinimumSize(28, 28)
        if slot is not None:
            b.clicked.connect(slot)
        b.setProperty("glyph", icon)
        return b

    def _sort_menu(self) -> QMenu:
        menu = QMenu(self)
        keys = QActionGroup(menu)
        keys.setExclusive(True)
        self.sort_actions: dict[str, QAction] = {}
        for key, label in SORT_KEYS:
            a = menu.addAction(label)
            a.setCheckable(True)
            keys.addAction(a)
            a.triggered.connect(lambda _=False, k=key: self.choose_sort(k))
            self.sort_actions[key] = a
        menu.addSeparator()
        orders = QActionGroup(menu)
        orders.setExclusive(True)
        self.asc_action = menu.addAction("Ascending")
        self.desc_action = menu.addAction("Descending")
        for a, order in ((self.asc_action, Qt.SortOrder.AscendingOrder), (self.desc_action, Qt.SortOrder.DescendingOrder)):
            a.setCheckable(True)
            orders.addAction(a)
            a.triggered.connect(lambda _=False, o=order: self.set_sort(self.current_sort()[0], o))
        menu.addSeparator()
        self.videos_first_action = menu.addAction("Videos at the Top")
        self.videos_first_action.setCheckable(True)
        self.videos_first_action.setToolTip("In this folder: the videos first (after the folders), then the photos "
                                            "and other files. Remembered for this folder — and shown the same way "
                                            "by Photo Browser on the iPhone")
        self.videos_first_action.triggered.connect(self.set_videos_first)
        self.name_sizes_action = menu.addAction("Show Size")
        self.name_sizes_action.setCheckable(True)
        self.name_sizes_action.setChecked(self.model.name_sizes)
        self.name_sizes_action.setToolTip("Each folder's size right after its name — Ireland (2.1 GB) — in every "
                                          "view. Sizes are added up in the background and appear as they're known")
        self.name_sizes_action.triggered.connect(self.set_name_sizes)
        menu.setToolTipsVisible(True)
        menu.addSeparator()
        self.sizes_action = menu.addAction("Calculate Folder Sizes")
        self.sizes_action.setCheckable(True)
        self.sizes_action.setChecked(self.model.show_sizes)
        self.sizes_action.setToolTip("Add up what each folder holds (in the background) — shown in the Size column, "
                                     "used by the size sort and the size filter")
        self.sizes_action.toggled.connect(self.set_show_sizes)
        return menu

    def _filter_menu(self) -> QMenu:
        """The funnel: the iPhone app's Type, Format, resolution, HDR and Location filters, and the size filter —
        each a submenu whose title says what it's set to. Like the iPhone's, a Type, a Format, a resolution or HDR
        shows files only; a Location keeps the folders (their places aren't all read). They apply to the listing,
        or to a search's or collection's results."""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        self.label_menu, self.label_actions = self._choice_menu(menu, LABEL_FILTERS, self.set_label_filter)
        self.label_menu.setToolTipsVisible(True)
        for key, tip in (("favorite", "Only what you've favorited here — files and folders"),
                         ("tagged", "Only what carries a tag here — files and folders"),
                         ("untagged", "Only what carries no tag here")):
            self.label_actions[key].setToolTip(tip)
        self.label_menu.addSeparator()
        self.deep_fav_act = self.label_menu.addAction("Favorites in Subfolders Too", lambda: self.search_here("is:favorite"))
        self.deep_fav_act.setToolTip("Every favorite in this folder and in the folders inside it, as a list")
        self.deep_tag_act = self.label_menu.addAction("Tagged Items in Subfolders Too", lambda: self.search_here("is:tagged"))
        self.deep_tag_act.setToolTip("Everything carrying a tag in this folder and in the folders inside it, as a list")
        self.label_menu.aboutToShow.connect(self._label_menu_opened)
        self.folder_fav_menu, self.folder_fav_actions = self._choice_menu(menu, FOLDER_FAV_FILTERS,
                                                                          self.set_folder_favs)
        self.folder_fav_menu.setToolTipsVisible(True)
        self.folder_fav_actions["show"].setToolTip("Of the folders, only your Favorites — files are left as they are")
        self.folder_fav_actions["hide"].setToolTip("Every folder except your Favorites — files are left as they are")
        self.type_menu, self.type_actions = self._choice_menu(menu, TYPE_FILTERS, self.set_type_filter)
        self.format_menu, self.format_actions = self._choice_menu(
            menu, [(k, label) for k, label, _exts in FORMAT_FILTERS], self.set_format_filter)
        self.year_menu = menu.addMenu("Year: All")
        self.year_menu.setToolTipsVisible(True)
        self.year_menu.aboutToShow.connect(self._year_menu_opened)
        self.video_res_menu, self.video_res_actions = self._choice_menu(menu, VIDEO_RES_FILTERS, self.set_video_res)
        self.image_res_menu, self.image_res_actions = self._choice_menu(menu, IMAGE_RES_FILTERS, self.set_image_res)
        for key, tip in (("4k", "Videos 3840 pixels or more on their long side"),
                         ("1080p", "Videos from 1920 up to 4K on their long side"),
                         ("720p", "Videos from 1280 up to 1080p on their long side"),
                         ("low", "Videos under 1280 pixels on their long side")):
            self.video_res_actions[key].setToolTip(tip)
        for key, tip in (("48mp", "Photos of 48 megapixels or more"), ("12mp", "Photos of 12 megapixels or more"),
                         ("2mp", "Photos of 2 megapixels or more"), ("low", "Photos under 2 megapixels")):
            self.image_res_actions[key].setToolTip(tip)
        self.hdr_action = menu.addAction("HDR Only")
        self.hdr_action.setCheckable(True)
        self.hdr_action.setToolTip("Only HDR photos and videos — within the resolutions chosen, when any are")
        self.hdr_action.triggered.connect(self.set_hdr_only)
        self.media_type_menu, self.media_type_actions = self._choice_menu(menu, MEDIA_TYPE_FILTERS,
                                                                          self.set_media_type)
        self.media_type_menu.setToolTipsVisible(True)
        for key, tip in MEDIA_TYPE_TIPS.items():
            self.media_type_actions[key].setToolTip(tip)
        self.media_type_menu.addSeparator()
        self.deep_media_act = self.media_type_menu.addAction("… in Subfolders Too", self._media_type_deep)
        self.deep_media_act.setToolTip("Every one in this folder and in the folders inside it, as a list")
        self.media_type_menu.aboutToShow.connect(lambda: self.deep_media_act.setEnabled(
            bool(self.media_type_key) and not self.is_virtual and bool(self.location)
            and os.path.isdir(self.location)))
        self.age_menu = menu.addMenu("Age: All")
        self.age_menu.setToolTipsVisible(True)
        self.age_menu.aboutToShow.connect(self._age_menu_opened)
        menu.aboutToShow.connect(lambda: self.age_menu.setTitle(f"Age: {self.age_shown() or 'All'}"))
        self.place_menu = menu.addMenu("Location")
        self.place_menu.setToolTipsVisible(True)
        self.place_menu.aboutToShow.connect(self._place_menu_opened)
        self.size_menu = self._size_menu()
        menu.addMenu(self.size_menu)
        menu.addSeparator()
        self.clear_filters_act = menu.addAction("Show Everything", self.clear_filters)
        self._filters_changed(apply=False)
        return menu

    def _choice_menu(self, parent: QMenu, choices: list[tuple[str, str]], slot) -> tuple[QMenu, dict[str, QAction]]:
        menu = parent.addMenu("")
        group = QActionGroup(menu)
        group.setExclusive(True)
        actions: dict[str, QAction] = {}
        for key, label in choices:
            a = menu.addAction(label)
            a.setCheckable(True)
            a.setChecked(key == "")
            group.addAction(a)
            a.triggered.connect(lambda _=False, k=key: slot(k))
            actions[key] = a
            if key == "":
                menu.addSeparator()
        return menu, actions

    def _size_menu(self) -> QMenu:
        """The size filter: what the listing (or the results) shows, by size. Folders count by what
        they hold, once calculated."""
        menu = QMenu("Size", self)
        group = QActionGroup(menu)
        group.setExclusive(True)
        self.size_actions: dict[str, QAction] = {}
        for key, label in SIZE_FILTERS:
            a = menu.addAction(label)
            a.setCheckable(True)
            a.setChecked(key == "")
            group.addAction(a)
            a.triggered.connect(lambda _=False, k=key: self.set_size_filter(k))
            self.size_actions[key] = a
            if key == "":
                menu.addSeparator()
        return menu

    def set_size_filter(self, key: str) -> None:
        self.size_filter_key = key if key in dict(SIZE_FILTERS) else ""
        self.model.set_size_filter(size_bounds(self.size_filter_key))
        self.size_actions[self.size_filter_key].setChecked(True)
        self._filters_changed(apply=False)
        if self.size_filter_key:
            self._request_sizes()
        self._status_soon.start()

    # -- the iPhone's Type, Format and Location filters
    def set_type_filter(self, key: str) -> None:
        self.type_filter_key = key if key in dict(TYPE_FILTERS) else ""
        self._filters_changed()

    def set_format_filter(self, key: str) -> None:
        self.format_filter_key = key if key in {k for k, _l, _e in FORMAT_FILTERS} else ""
        self._filters_changed()

    def set_place_filter(self, label: str | None) -> None:
        self.place_filter = label
        self._filters_changed()

    # -- the iPhone's Age filter: photos and videos by how old the folder's person was when they were taken
    def _age_context(self) -> tuple[str, str]:
        """(the folder ages are counted under, why there are none to offer — "" when there may be)."""
        folder = self.folder if self.is_virtual else self.location
        if not folder or not os.path.isdir(folder):
            return "", "Open a folder to filter by age"
        try:
            import birthdays
            store = birthdays.default(self.settings)
            here = os.path.abspath(folder)
            if store.for_file(os.path.join(here, "x")) is None and not any(
                    f == here or f.startswith(here.rstrip(os.sep) + os.sep) for f, _d in store.every([here])):
                return folder, "No birthday set here — right-click a folder ▸ Set Birthday…"
        except Exception:  # noqa: BLE001
            return folder, "Ages can't be worked out here"
        return folder, ""

    def age_shown(self) -> str:
        """The `age:` this page is a search for ("27", "20–25"), or "" — it's how an Age filter shows."""
        run = self.searches.get(self.location) if self.is_virtual else None
        if run is None or not run.query.ages:
            return ""
        return ", ".join(str(lo) if lo == hi else f"{lo}+" if hi >= 999 else f"{lo}–{hi}" for lo, hi in run.query.ages)

    def _age_menu_opened(self) -> None:
        """Opening Age is what counts the ages (as on the iPhone): every photo and video under the folder that
        has a birthday above it, in the background — the menu fills in as they come."""
        folder, why = self._age_context()
        stale = self._ages_for != folder or time.monotonic() - self._ages_at > 20    # (a birthday may have changed)
        if folder and not why and self._age_run is None and stale:
            run = AgePass(folder)
            run.progress.connect(lambda counts, n, r=run: self._ages_in(r, counts, n, False))
            run.finished.connect(lambda counts, n, r=run: self._ages_in(r, counts, n, True))
            self._age_run, self._age_counts, self._age_looked = run, {}, 0
            run.start()
        self._fill_age_menu()

    def _ages_in(self, run: "AgePass", counts: dict, looked: int, done: bool) -> None:
        if self._age_run is not run:
            return
        self._age_counts, self._age_looked = counts, looked
        if done:
            self._age_run, self._ages_for, self._ages_at = None, run.folder, time.monotonic()
        if self.age_menu.isVisible():
            self._fill_age_menu()

    def _fill_age_menu(self) -> None:
        menu = self.age_menu
        menu.clear()
        folder, why = self._age_context()
        shown = self.age_shown()
        every = menu.addAction("All Ages", lambda: self.set_age_filter(None))
        every.setCheckable(True)
        every.setChecked(not shown)
        menu.addSeparator()
        counts = self._age_counts if self._ages_for == folder or self._age_run is not None else {}
        note = why or (f"Calculating ages… {self._age_looked:,} looked at" if self._age_run is not None else
                       "" if counts else "No photo or video here has an age")
        if note:
            menu.addAction(note).setEnabled(False)
        for age in sorted(counts):
            a = menu.addAction(f"Age {age}  ({counts[age]:,})", lambda n=age: self.set_age_filter(n))
            a.setCheckable(True)
            a.setChecked(shown == str(age))
            a.setToolTip(f"Every photo and video in “{os.path.basename(folder) or folder}” and the folders inside "
                         f"it taken at {age}")

    def set_age_filter(self, age: int | None) -> None:
        """Filter ▸ Age: every photo and video under this folder taken at that age — the folders inside it too,
        as on the iPhone — as a list (the search `age:N`, here). All Ages goes back to the folder."""
        folder = self.folder if self.is_virtual else self.location
        if age is None:
            if self.age_shown() and folder:
                self.search.clear()
                self.go(folder)
            return
        if self.is_virtual and folder and os.path.isdir(folder):
            self.go(folder, record=False)
        self.search_here(f"age:{int(age)}")

    # -- the iPhone's Year filter: what was taken in a year (the date inside the file, else its file date)
    def _years_folder(self) -> str:
        folder = self.folder if self.is_virtual else self.location
        return folder if folder and os.path.isdir(folder) else ""

    def _count_years(self) -> None:
        """Start (or start again) the count of this folder's years — when the Year menu opens or a year is set,
        and when a year is set and another folder is opened."""
        folder = self._years_folder()
        if not folder:
            return
        if self._year_run is not None:
            if self._year_run.folder == folder:
                return
            self._year_run.stop.set()
        elif self._years_for == folder and time.monotonic() - self._years_at < 20:
            return
        run = YearPass(folder)
        run.progress.connect(lambda c, d, n, r=run: self._years_in(r, c, d, n, False))
        run.finished.connect(lambda c, d, n, r=run: self._years_in(r, c, d, n, True))
        fresh = self._years_for != folder
        self._year_run, self._year_counts, self._year_looked = run, {}, 0
        self._years_for = folder
        if fresh:
            self.model.add_years({}, fresh=True)
        run.start()

    def _years_in(self, run: "YearPass", counts: dict, found: dict, looked: int, done: bool) -> None:
        if self._year_run is not run:
            return
        self._year_counts, self._year_looked = counts, looked
        self.model.add_years(found)
        if done:
            self._year_run, self._years_at = None, time.monotonic()
        if self.year_menu.isVisible():
            self._fill_year_menu()
        if self.year_filter is not None:
            self._status_soon.start()

    def _year_menu_opened(self) -> None:
        self._count_years()
        self._fill_year_menu()

    def _fill_year_menu(self) -> None:
        menu = self.year_menu
        menu.clear()
        folder = self._years_folder()
        every = menu.addAction("All Years", lambda: self.set_year_filter(None))
        every.setCheckable(True)
        every.setChecked(self.year_filter is None)
        menu.addSeparator()
        counts = self._year_counts if self._years_for == folder else {}
        note = ("Open a folder to filter by year" if not folder else
                f"Counting years… {self._year_looked:,} looked at" if self._year_run is not None else
                "" if counts else "Nothing here has a date")
        if note:
            menu.addAction(note).setEnabled(False)
        years = sorted(set(counts) | ({self.year_filter} if self.year_filter is not None else set()), reverse=True)
        for year in years:
            n = counts.get(year)
            a = menu.addAction(f"{year}  ({n:,})" if n else str(year), lambda y=year: self.set_year_filter(y))
            a.setCheckable(True)
            a.setChecked(self.year_filter == year)
            a.setToolTip(f"What was taken in {year} — here, and the folders holding anything from then "
                         f"({n or 0:,} in “{os.path.basename(folder) or folder}” and the folders inside it)")
        if self.year_filter is not None and not self.is_virtual:
            menu.addSeparator()
            deep = menu.addAction(f"All of {self.year_filter} in Subfolders Too",
                                  lambda y=self.year_filter: self.search_here(f"year:{y}"))
            deep.setToolTip(f"Every file taken in {self.year_filter} in this folder and the folders inside it, as one "
                            "list")

    def set_year_filter(self, year: int | None) -> None:
        """Filter ▸ Year (the iPhone's): files taken that year — the date inside them, else their file date — and
        the folders holding anything from it; a folder still being looked through stays until it's known."""
        self.year_filter = int(year) if year is not None else None
        if self.year_filter is not None:
            self._count_years()
        self._filters_changed()

    def _years_follow(self, _path: str = "") -> None:
        """Another folder opened with a year set: its years are counted (the filter stays, as Type does)."""
        if self.year_filter is not None:
            self._count_years()

    def set_label_filter(self, key: str) -> None:
        """Filter ▸ Show: Favorites, Tagged or Not Tagged — only those items of the listing (or of a search's
        results), files and folders alike. What's in the folders inside isn't looked at: that's "… in Subfolders
        Too" (`search_here`)."""
        self.label_filter_key = key if key in dict(LABEL_FILTERS) else ""
        self._filters_changed()

    def _label_menu_opened(self) -> None:
        real = not self.is_virtual and bool(self.location) and os.path.isdir(self.location)
        for a in (self.deep_fav_act, self.deep_tag_act):
            a.setEnabled(real)

    # What Find RAW Photos / Find Screenshots look for: the search, the page's name, one of them, several.
    FINDS = {"raw": ("is:raw", "RAW Photos", "RAW photo", "RAW photos"),
             "screenshot": ("is:screenshot", "Screenshots", "screenshot", "screenshots")}

    def find_media(self, folders, kind: str) -> None:
        """Find RAW Photos / Find Screenshots: every one in `folders` (a folder, or several) and the folders
        inside them, as a page of results — with what they come to said when the looking is over. Back returns.

        RAW is told by the extension (`media_types.RAW_EXTS`: no file is opened). A screenshot is told as the
        Media Type filter tells it (`media_types.photo_types`): the "Screenshot" note an iPhone writes into its
        own, a name that says so, a camera-less PNG the size of a screen, macOS's own screen-capture mark — so a
        photo is opened the first time (its answer is kept: the next Find is only the walk), a video never."""
        folders = [folders] if isinstance(folders, str) else list(folders or [])
        folders = [f for f in folders if f and os.path.isdir(f)]
        if not folders or kind not in self.FINDS:
            return
        text, title, one, many = self.FINDS[kind]
        name = lambda f: os.path.basename(f.rstrip(os.sep)) or volume_name(Path(f))       # noqa: E731
        if len(folders) == 1:
            where, base = f"“{name(folders[0])}” and the folders inside it", folders[0]
        else:
            where = f"{len(folders)} folders and the folders inside them"
            try:
                base = os.path.commonpath(folders)
            except ValueError:
                base = folders[0]

        def done(n: int, size: int) -> None:
            if n:
                self.note(f"{n:,} {one if n == 1 else many} in {where} — {human(size)} in all.")
            else:
                self.note(f"No {many} in {where}.")

        run = SearchRun(Query(text), base, "folder", [Path(f) for f in folders], False, where, named=title, done=done)
        self._search_n += 1
        loc = f"{SEARCH}{self._search_n}"
        self.searches[loc] = run
        self._show_results(loc, record=True)

    def find_raw(self, folders) -> None:
        self.find_media(folders, "raw")

    def find_screenshots(self, folders) -> None:
        self.find_media(folders, "screenshot")

    def search_here(self, text: str) -> None:
        """A search of this folder and everything inside it for `text` ("is:favorite", "is:tagged") — the results
        page, with Back to return."""
        if self.is_virtual or not self.location:
            return
        self.scope_folder.setChecked(True)
        self.search.setText(text)
        self.run_search()

    def set_folder_favs(self, key: str) -> None:
        """Filter ▸ Folders: Show Favorites (of the folders, only the favorited ones) or Hide Favorites (every
        folder but those). Folders only — the files in the listing aren't touched."""
        self.folder_fav_key = key if key in dict(FOLDER_FAV_FILTERS) else ""
        self._filters_changed()

    # -- the iPhone's resolution and HDR filters
    def set_video_res(self, key: str) -> None:
        self.video_res_key = key if key in dict(VIDEO_RES_FILTERS) else ""
        self._filters_changed()

    def set_image_res(self, key: str) -> None:
        self.image_res_key = key if key in dict(IMAGE_RES_FILTERS) else ""
        self._filters_changed()

    def set_hdr_only(self, on: bool) -> None:
        self.hdr_only = bool(on)
        self._filters_changed()

    def res_filtering(self) -> bool:
        return bool(self.video_res_key or self.image_res_key or self.hdr_only)

    # -- the Photos app's media types (media_types.py)
    def set_media_type(self, key: str) -> None:
        """Filter ▸ Media Type: only the Selfies, Live Photos, Portraits, Panoramas, Slo-Mo videos, Bursts,
        Screenshots, Screen Recordings or RAW photos of the listing — each told from what the camera wrote in
        the file, read in the background the first time and kept."""
        self.media_type_key = key if key in media_types.NAMES else ""
        self._filters_changed()

    def _media_type_deep(self) -> None:
        if self.media_type_key:
            word = media_types.NAMES[self.media_type_key].lower().replace(" ", "-")
            self.search_here(f"is:{word}")

    def _media_of(self, path: str, mtime: int) -> tuple | None:
        return media_kinds().get((path, mtime))

    def _media_in(self) -> None:
        """Some files' media types were read: the listing catches up, as it does for sizes."""
        if self.media_type_key and not self._spec_soon.isActive():
            self._spec_soon.start()

    def _spec_of(self, path: str, mtime: int) -> tuple | None:
        return specs().get((path, mtime))

    def _specs_in(self) -> None:
        """Some files' sizes were read: the listing catches up a few times a second, not once per batch."""
        if self.res_filtering() and not self._spec_soon.isActive():
            self._spec_soon.start()

    def _specs_caught_up(self) -> None:
        if self.res_filtering() or self.media_type_key:
            self.model.invalidateFilter()
            self._status_soon.start()

    def specs_left(self) -> int:
        """How many files' sizes are still being read for the resolution / HDR filter (0 when none is on)."""
        left = specs().left() if self.res_filtering() and SPECS is not None else 0
        return left + (media_kinds().left() if self.media_type_key and MEDIA_KINDS is not None else 0)

    def filter_note(self) -> str:
        """`filter_summary`, and that more may still turn up while sizes are being read."""
        left = self.specs_left()
        return self.filter_summary() + (f"; reading {left:,} more…" if left else "")

    # ------------------------------------------------------------------ the sidebar's tags (§6ce)
    def tags_here(self) -> bool:
        """Whether this pane shows a real folder — where the sidebar lists the tags inside it as filters."""
        return not self.is_virtual and bool(self.location) and os.path.isdir(self.location)

    def toggle_tag_filter(self, name: str) -> None:
        """A tag in the sidebar clicked: on (narrowing the listing to what carries it — with others, all of them) or,
        clicked again, off."""
        f = shared_tags.fold(name)
        have = [t for t in self.tag_filter if shared_tags.fold(t) != f]
        if len(have) == len(self.tag_filter):
            have.append(name)
        self.set_tag_filter(have)

    def set_tag_filter(self, names: list[str], any_: bool | None = None) -> None:
        if not self.tags_here():
            names = []
        if names and not self.tag_filter:
            self._tag_home = self.location
        self.tag_filter = list(dict.fromkeys(names))
        if any_ is not None:
            self.tag_any = any_
        self._apply_tag_filter()
        self._filters_changed(apply=False)
        self.tag_filter_changed.emit()

    def _tag_filter_follow(self, loc: str) -> None:
        """Going into a folder inside keeps the chosen tags (the listing narrowed the same way); going anywhere
        else lets them go."""
        if not self.tag_filter:
            return
        home = self._tag_home.rstrip(os.sep) + os.sep
        if self.tags_here() and (loc == self._tag_home or loc.startswith(home)):
            self._apply_tag_filter()
        else:
            self.tag_filter = []
            self._apply_tag_filter()
        self.tag_filter_changed.emit()

    def _apply_tag_filter(self) -> None:
        """The listing's items that pass: each file under this folder carrying the chosen tags (all, or any), and
        every folder between it and here. Read from the tag file alone (`TagStore.under`)."""
        if not self.tag_filter or not self.tags_here():
            self.model.set_tag_hits(None)
            self._update_chips()
            return
        want = {shared_tags.fold(t) for t in self.tag_filter}
        root = unicodedata.normalize("NFC", os.path.abspath(self.location)).rstrip(os.sep)
        hits: set[str] = set()
        try:
            rows = tag_store().under(self.location)
        except OSError:
            rows = []
        for path, tags in rows:
            have = {shared_tags.fold(t) for t in tags}
            if not (want & have if self.tag_any else want <= have):
                continue
            p = unicodedata.normalize("NFC", path)
            hits.add(p)
            d = os.path.dirname(p)
            while len(d) > len(root) and d.startswith(root + os.sep):
                hits.add(d)
                d = os.path.dirname(d)
        self.model.set_tag_hits(hits)
        self._update_chips()

    def _tag_chip(self) -> str:
        joiner = " or " if self.tag_any else " + "
        return joiner.join(f"#{t}" for t in self.tag_filter)

    def clear_filters(self) -> None:
        if self.tag_filter:
            self.set_tag_filter([])
        self.type_filter_key = self.format_filter_key = ""
        self.video_res_key = self.image_res_key = ""
        self.hdr_only = False
        self.media_type_key = ""
        self.folder_fav_key = ""
        self.label_filter_key = ""
        self.place_filter = None
        self.year_filter = None
        if self.size_filter_key:
            self.set_size_filter("")
        self._filters_changed()

    def any_filter(self) -> bool:
        return bool(self.tag_filter or self.type_filter_key or self.format_filter_key or self.place_filter is not None
                    or self.size_filter_key or self.res_filtering() or self.folder_fav_key or self.label_filter_key
                    or self.year_filter is not None or self.media_type_key)

    def active_filters(self) -> list[tuple[str, Callable[[], None]]]:
        """Every filter in force as (what it's called on its chip, how to take it off), in the funnel's order."""
        out: list[tuple[str, Callable[[], None]]] = []
        if self.tag_filter:
            out.append((self._tag_chip(), lambda: self.set_tag_filter([])))
        if self.label_filter_key:
            out.append((dict(LABEL_FILTERS)[self.label_filter_key], lambda: self.set_label_filter("")))
        if self.folder_fav_key:
            out.append(("Favorite folders only" if self.folder_fav_key == "show" else "Favorite folders hidden",
                        lambda: self.set_folder_favs("")))
        if self.type_filter_key:
            out.append((dict(TYPE_FILTERS)[self.type_filter_key], lambda: self.set_type_filter("")))
        if self.format_filter_key:
            out.append((next(label for k, label, _e in FORMAT_FILTERS if k == self.format_filter_key),
                        lambda: self.set_format_filter("")))
        if self.year_filter is not None:
            out.append((str(self.year_filter), lambda: self.set_year_filter(None)))
        if self.video_res_key:
            out.append((dict(VIDEO_RES_FILTERS)[self.video_res_key] + " videos", lambda: self.set_video_res("")))
        if self.image_res_key:
            out.append((dict(IMAGE_RES_FILTERS)[self.image_res_key] + " photos", lambda: self.set_image_res("")))
        if self.hdr_only:
            out.append(("HDR", lambda: self.set_hdr_only(False)))
        if self.media_type_key:
            out.append((media_types.NAMES[self.media_type_key], lambda: self.set_media_type("")))
        age = self.age_shown()
        if age:
            out.append((f"Age {age}", lambda: self.set_age_filter(None)))
        if self.place_filter is not None:
            out.append((place_filter_name(self.place_filter) if self.place_filter else "No Location",
                        lambda: self.set_place_filter(None)))
        if self.size_filter_key:
            out.append((dict(SIZE_FILTERS)[self.size_filter_key], lambda: self.set_size_filter("")))
        return out

    def _update_chips(self) -> None:
        """The chip bar brought in line with the filters (rebuilt only when they've changed)."""
        if not hasattr(self, "chipbar"):
            return
        filters = self.active_filters()
        shown = tuple(text for text, _off in filters)
        if shown == self._chips_shown:
            return
        self._chips_shown = shown
        while self.chip_row.count():
            item = self.chip_row.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        if not filters:
            self.chipbar.hide()
            return
        self.chip_row.addWidget(QLabel("Showing only:"))
        for text, off in filters:
            chip = QToolButton(objectName="Chip")
            chip.setText(f"{text}  ✕")
            chip.setToolTip(f"Stop filtering by “{text}”")
            chip.setAccessibleName(f"Remove filter: {text}")
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            chip.clicked.connect(lambda _=False, off=off: QTimer.singleShot(0, off))   # (the chip is deleted by it)
            self.chip_row.addWidget(chip)
        self.chip_row.addStretch(1)
        if len(filters) > 1 or self.age_shown():
            every = QToolButton(objectName="Scope")
            every.setText("Clear All")
            every.setToolTip("Show everything again")
            every.setAutoRaise(True)
            every.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            every.clicked.connect(lambda: QTimer.singleShot(0, self.clear_all_filters))
            self.chip_row.addWidget(every)
        self.chipbar.show()

    def clear_all_filters(self) -> None:
        """Every chip off: the listing filters, and an Age search back to its folder."""
        aged = bool(self.age_shown())
        self.clear_filters()
        if aged:
            self.set_age_filter(None)

    # -- where Back and Forward lead, and where you've been lately
    def place_name(self, key: str) -> str:
        """What a place in the history is called in a menu: a folder's name, "#tag", a search's words."""
        if key in (VIDEOS, EMPTY):
            return "All Videos" if key == VIDEOS else "Empty Folders"
        if key.startswith(LABEL):
            label = key[len(LABEL):]
            return shared_tags.LABEL_NAMES.get(label, label)
        if key.startswith(TAG):
            return f"#{key[len(TAG):]}"
        if key.startswith(SEARCH):
            run = self.searches.get(key)
            return f"“{run.query.label()}” — {run.where}" if run is not None else "Search"
        found = collection_of(key)
        if found:
            c, arg = found
            return c.title(arg)
        if os.path.ismount(key):
            return volume_name(Path(key)) or key
        return os.path.basename(key.rstrip(os.sep)) or key

    def _history_menu(self, back: bool) -> QMenu:
        menu = QMenu(self)
        menu.setToolTipsVisible(True)

        def fill() -> None:
            menu.clear()
            stack = self.history if back else self.future
            for n, key in enumerate(reversed(stack[-15:]), start=1):       # the nearest step first
                a = menu.addAction(self.place_name(key))
                if os.path.isabs(key):
                    a.setToolTip(key)
                a.triggered.connect(lambda _=False, n=n: self.go_steps(-n if back else n))
            if not stack:
                menu.addAction("Nowhere to go back to" if back else "Nowhere to go forward to").setEnabled(False)
        menu.aboutToShow.connect(fill)
        return menu

    def go_steps(self, n: int) -> None:
        """Back (`n` < 0) or forward that many places at once — the ones passed over stay in the history."""
        here, there = (self.future, self.history) if n < 0 else (self.history, self.future)
        steps = min(abs(n), len(there))
        if not steps:
            return
        here.append(self.location)
        for _ in range(steps - 1):
            here.append(there.pop())
        self.go(there.pop(), record=False)

    def filter_summary(self) -> str:
        """What the filters let through, for the status line ("photos · HEIF · Hauppauge, NY")."""
        parts = []
        if self.tag_filter:
            parts.append(self._tag_chip())
        if self.label_filter_key:
            parts.append({"favorite": "favorites", "tagged": "tagged", "untagged": "not tagged"}[self.label_filter_key])
        if self.folder_fav_key:
            parts.append("favorite folders only" if self.folder_fav_key == "show" else "favorite folders hidden")
        if self.type_filter_key:
            parts.append(dict(TYPE_FILTERS)[self.type_filter_key].lower())
        if self.format_filter_key:
            parts.append(next(label for k, label, _e in FORMAT_FILTERS if k == self.format_filter_key))
        if self.year_filter is not None:
            parts.append(f"taken in {self.year_filter}")
        if self.video_res_key:
            parts.append(dict(VIDEO_RES_FILTERS)[self.video_res_key] + " videos")
        if self.image_res_key:
            parts.append(dict(IMAGE_RES_FILTERS)[self.image_res_key] + " photos")
        if self.hdr_only:
            parts.append("HDR")
        if self.media_type_key:
            parts.append(media_types.NAMES[self.media_type_key])
        if self.place_filter is not None:
            parts.append(place_filter_name(self.place_filter) if self.place_filter else "no location")
        if self.size_filter_key:
            parts.append(dict(SIZE_FILTERS)[self.size_filter_key].lower())
        return " · ".join(parts)

    def _filters_changed(self, apply: bool = True) -> None:
        if apply:
            exts = next(e for k, _l, e in FORMAT_FILTERS if k == self.format_filter_key)
            self.model.set_kind_filters(self.type_filter_key, exts, self.place_filter)
            if self.res_filtering() and not self._specs_wired:
                self._specs_wired = True
                self.model.spec_of = self._spec_of
                specs().ready.connect(self._specs_in, Qt.ConnectionType.QueuedConnection)
            self.model.set_res_filters(self.video_res_key, self.image_res_key, self.hdr_only)
            if self.media_type_key and not self._media_wired:
                self._media_wired = True
                self.model.media_of = self._media_of
                media_kinds().ready.connect(self._media_in, Qt.ConnectionType.QueuedConnection)
            self.model.set_media_type(self.media_type_key)
            self.model.set_folder_favs(self.folder_fav_key)
            self.model.set_labelled(self.label_filter_key)
            self.model.set_year(self.year_filter)
        if not hasattr(self, "type_menu"):
            return
        self.folder_fav_actions[self.folder_fav_key].setChecked(True)
        self.folder_fav_menu.setTitle(f"Folders: {dict(FOLDER_FAV_FILTERS)[self.folder_fav_key]}")
        self.label_actions[self.label_filter_key].setChecked(True)
        self.label_menu.setTitle(f"Show: {dict(LABEL_FILTERS)[self.label_filter_key]}")
        self.type_actions[self.type_filter_key].setChecked(True)
        self.format_actions[self.format_filter_key].setChecked(True)
        self.video_res_actions[self.video_res_key].setChecked(True)
        self.image_res_actions[self.image_res_key].setChecked(True)
        self.hdr_action.setChecked(self.hdr_only)
        self.media_type_actions[self.media_type_key].setChecked(True)
        self.media_type_menu.setTitle(f"Media Type: {dict(MEDIA_TYPE_FILTERS)[self.media_type_key]}")
        self.video_res_menu.setTitle(f"Video Resolution: {dict(VIDEO_RES_FILTERS)[self.video_res_key]}")
        self.image_res_menu.setTitle(f"Photo Resolution: {dict(IMAGE_RES_FILTERS)[self.image_res_key]}")
        self.type_menu.setTitle(f"Type: {dict(TYPE_FILTERS)[self.type_filter_key]}")
        self.format_menu.setTitle("Format: " + next(label for k, label, _e in FORMAT_FILTERS
                                                    if k == self.format_filter_key))
        place = "All" if self.place_filter is None else (place_filter_name(self.place_filter) or "No Location")
        self.place_menu.setTitle(f"Location: {place}")
        self.age_menu.setTitle(f"Age: {self.age_shown() or 'All'}")
        self.year_menu.setTitle(f"Year: {self.year_filter if self.year_filter is not None else 'All'}")
        self.size_menu.setTitle(f"Size: {dict(SIZE_FILTERS)[self.size_filter_key]}")
        on = self.any_filter()
        self.clear_filters_act.setEnabled(on)
        self.filter_btn.setToolTip(f"Showing: {self.filter_summary()} — click to change" if on else
                                   "Filter — favorites, tagged, type, format, year, resolution, HDR, age, location, size")
        self.filter_btn.setIcon(glyph("funnel", THEME.accent if on else THEME.secondary, 16))
        self._update_chips()
        self._status_soon.start()

    def _listing_media(self) -> list[tuple[str, int, int]]:
        """(path, modified, size) of the photos and videos listed here (the folder's own, or the results)."""
        src = self.model.sourceModel()
        if self.is_virtual:
            rows = [self.results.index(r, 0) for r in range(self.results.rowCount())]
        else:
            root = self.fs.index(self.location)
            rows = [self.fs.index(r, 0, root) for r in range(self.fs.rowCount(root))]
        out = []
        for idx in rows:
            if src.isDir(idx):
                continue
            path = src.filePath(idx)
            if os.path.splitext(path)[1].lower() in places.MEDIA_EXTS:
                out.append((path, src.lastModified(idx).toSecsSinceEpoch(), src.size(idx)))
        return out

    def _place_menu_opened(self) -> None:
        """Opening Location is what reads the places (as on the iPhone): the files' GPS, then names for the
        places that have none yet — in the background, the menu filling in as they come."""
        files = self._listing_media()
        if 0 < len(files) <= PLACES_CAP and self._place_run is None:
            here = (self.location, len(files))
            unknown = any(places.shared().label(*f) is None for f in files)
            if self._places_done != here or (unknown and time.monotonic() - self._places_at > 30):
                self._start_places(files)
        self._fill_place_menu(files)

    def _start_places(self, files: list[tuple[str, int, int]]) -> None:
        run = PlacePass(files, self.location)
        run.progress.connect(self._places_progress)
        run.finished.connect(lambda r=run: self._places_finished(r))
        self._place_run = run
        self._place_note = "Reading locations…"
        run.start()

    def _places_progress(self, text: str) -> None:
        self._place_note = text
        if self.place_menu.isVisible():
            self._fill_place_menu(self._listing_media())

    def _places_finished(self, run: "PlacePass") -> None:
        if self._place_run is run:
            self._place_run = None
        self._place_note = places.shared().problem
        if run.location == self.location:
            self._places_done = (run.location, len(run.files))
            self._places_at = time.monotonic()
            if self.place_filter is not None:
                self.model.invalidateFilter()
            if self.place_menu.isVisible():
                self._fill_place_menu(self._listing_media())
            self._status_soon.start()

    def _fill_place_menu(self, files: list[tuple[str, int, int]]) -> None:
        """All Locations, what's happening (reading, naming, too many here), then each place with how many
        files here are from it, most first — No Location last."""
        menu = self.place_menu
        menu.clear()
        group = QActionGroup(menu)
        group.setExclusive(True)

        def choice(text: str, value: str | None) -> None:
            a = menu.addAction(text)
            a.setCheckable(True)
            a.setChecked(self.place_filter == value)
            group.addAction(a)
            a.triggered.connect(lambda _=False, v=value: self.set_place_filter(v))

        choice("All Locations", None)
        menu.addSeparator()
        counts: dict[str, int] = {}
        if len(files) > PLACES_CAP:
            note = "Too many items here — open a subfolder"
        else:
            lookup = places.shared()
            for f in files:
                label = lookup.label(*f)
                if label is not None:
                    counts[label] = counts.get(label, 0) + 1
            note = self._place_note if self._place_run is not None else (
                self._place_note or ("" if counts else "No photos or videos here" if not files else
                                     "No locations here"))
        if note:
            info = menu.addAction(note)
            info.setEnabled(False)
        named = sorted(((k, v) for k, v in counts.items() if k), key=lambda kv: (-kv[1], kv[0].lower()))
        if self.place_filter and not self.place_filter.startswith("@") and self.place_filter not in counts:
            named.insert(0, (self.place_filter, 0))      # the one chosen, even when nothing here is from there now
        # Where each place is: country ▸ region ▸ city, when the photos here are from more than one country (or,
        # in one country, more than one region). A country or a region can be chosen whole.
        tree: dict[str, dict] = {}
        if len(files) <= PLACES_CAP:
            for f in files:
                label = lookup.label(*f)
                b = lookup.bin(*f)
                if not label or not b:
                    continue
                cc, country, region_key, region = lookup.where(b)
                c = tree.setdefault(cc, {"name": country or "Elsewhere", "count": 0, "regions": {}})
                c["count"] += 1
                r = c["regions"].setdefault(region_key, {"name": region or country or "Elsewhere", "count": 0, "cities": {}})
                r["count"] += 1
                r["cities"][label] = r["cities"].get(label, 0) + 1

        def cities(into: QMenu, found: dict[str, int]) -> None:
            for label, n in sorted(found.items(), key=lambda kv: (-kv[1], kv[0].lower())):
                a = into.addAction(f"{label} ({n:,})")
                a.setCheckable(True)
                a.setChecked(self.place_filter == label)
                group.addAction(a)
                a.triggered.connect(lambda _=False, v=label: self.set_place_filter(v))

        def whole(into: QMenu, text: str, value: str) -> None:
            a = into.addAction(text)
            a.setCheckable(True)
            a.setChecked(self.place_filter == value)
            group.addAction(a)
            a.triggered.connect(lambda _=False, v=value: self.set_place_filter(v))
            into.addSeparator()

        def regions(into: QMenu, country: dict) -> None:
            if len(country["regions"]) < 2:
                for r in country["regions"].values():
                    cities(into, r["cities"])
                return
            for key, r in sorted(country["regions"].items(), key=lambda kv: (-kv[1]["count"], kv[1]["name"].lower())):
                sub = into.addMenu(f"{r['name']} ({r['count']:,})")
                whole(sub, f"All of {r['name']} ({r['count']:,})", f"@region:{key}")
                cities(sub, r["cities"])

        if len(tree) > 1:
            for cc, c in sorted(tree.items(), key=lambda kv: (-kv[1]["count"], kv[1]["name"].lower())):
                sub = menu.addMenu(f"{c['name']} ({c['count']:,})")
                if cc:
                    whole(sub, f"All of {c['name']} ({c['count']:,})", f"@cc:{cc}")
                regions(sub, c)
        elif len(tree) == 1 and len(next(iter(tree.values()))["regions"]) > 1:
            regions(menu, next(iter(tree.values())))
        else:
            for label, n in named:
                choice(f"{label} ({n:,})", label)
        if "" in counts or self.place_filter == "":
            choice(f"No Location ({counts.get('', 0):,})", "")

    def _leave_places(self) -> None:
        """Leaving the listing: its Location goes (the next one has its own places), and so does its pass."""
        if self._place_run is not None:
            self._place_run.stop.set()
            self._place_run = None
        self._place_note = ""
        if self.place_filter is not None:
            self.place_filter = None
            self._filters_changed()

    def set_name_sizes(self, on: bool) -> None:
        """Sort ▸ Show Size: each folder's size after its name ("Ireland (2.1 GB)"), in the icons, the Photo Grid
        and the list. It needs the sizes, so it turns Calculate Folder Sizes on with it."""
        on = bool(on)
        self.settings.setValue(f"{self.role}/name_sizes", "true" if on else "false")
        if on and not self.model.show_sizes:
            self.sizes_action.setChecked(True)             # (→ set_show_sizes: asks for this listing's sizes)
        self.model.set_name_sizes(on)
        if hasattr(self, "name_sizes_action"):
            self.name_sizes_action.setChecked(on)
        if on:
            self._request_sizes()
        self.grid.viewport().update()
        self.list.viewport().update()

    def set_show_sizes(self, on: bool) -> None:
        if not on and self.model.name_sizes:               # no sizes to show after the names, then
            self.set_name_sizes(False)
        self.model.show_sizes = on
        if hasattr(self, "sizes_action") and self.sizes_action.isChecked() != on:      # (set from the menu bar)
            self.sizes_action.blockSignals(True)
            self.sizes_action.setChecked(on)
            self.sizes_action.blockSignals(False)
        self.settings.setValue(f"{self.role}/sizes", "true" if on else "false")
        self.model.forget_keys()
        self.model.invalidate()
        if on:
            self._request_sizes()
        self._status_soon.start()

    def _request_sizes(self) -> None:
        """Ask for the sizes of the folders in this listing (what's on screen is queued first)."""
        if self.is_virtual or not self.location or not (self.model.show_sizes or self.size_filter_key):
            return
        root = self.fs.index(self.location)
        paths = []
        for r in range(self.fs.rowCount(root)):
            idx = self.fs.index(r, 0, root)
            if self.fs.isDir(idx):
                paths.append(self.fs.filePath(idx))
        if paths:
            sizer().request(paths)

    def _prefetch_thumbs(self) -> None:
        """Queue the listing's photo and video thumbnails behind the visible ones, so scrolling finds
        them ready (the first 2000; a bigger folder renders the rest as it scrolls)."""
        if THUMBS is None or self.is_virtual or not self.location:
            return
        root = self.fs.index(self.location)
        items: list[tuple[str, float]] = []
        for r in range(min(self.fs.rowCount(root), 2000)):
            idx = self.fs.index(r, 0, root)
            if not self.fs.isDir(idx):
                path = self.fs.filePath(idx)
                if kind_of(path) != "other":
                    items.append((path, self.fs.lastModified(idx).toSecsSinceEpoch()))
        THUMBS.prefetch(items)

    def _size_ready(self, path: str) -> None:
        if not self.is_virtual and os.path.dirname(path.rstrip(os.sep)) == self.location:
            self.model.size_known(path)
            self._status_soon.start()

    # -- the browse page (browse_page.py)
    def browse_on(self) -> bool:
        import browse_page
        return browse_page.enabled(self.settings)

    def set_browse_on(self, on: bool) -> None:
        """View ▸ Browse Page When Searching (off: the search field is exactly as it was)."""
        import browse_page
        self.settings.setValue(browse_page.ENABLED_KEY, "true" if on else "false")
        if not on:
            self.hide_browse()

    def show_browse(self, force: bool = False) -> None:
        """The browse page over the listing. `force`: Go ▸ Browse, even with the switch off."""
        if not (force or self.browse_on()) or self.browse.isVisible():
            return
        self._place_browse()
        self.browse.restyle()
        self.browse.open_for(self._browse_drive())
        self.browse.show()
        self.browse.raise_()

    def hide_browse(self) -> None:
        if "browse" in self.__dict__ and self.browse.isVisible():
            self.browse.hide()

    def _place_browse(self) -> None:
        top = self._pane_header.geometry().bottom() + 1
        bottom = self.pathbar.geometry().top() if self.pathbar.isVisible() else self.height()
        self.browse.setGeometry(0, top, self.width(), max(0, bottom - top))

    def _browse_drive(self) -> str:
        root = self.merge_root() or (engine.volume_root(Path(self.folder)) if self.folder else "")
        root = str(root)
        return root if root and root != "/" and os.path.isdir(root) else ""

    def _from_browse_to(self, step) -> None:
        """Leave the browse page by `step`, remembering where it was opened — so Back and ‹ Browse come back to it."""
        came = self.location
        self.hide_browse()
        step()
        if came:
            self._from_browse = {self.location: came}     # only the latest: an older one would linger on revisits
            self.browse_back_btn.setVisible(True)

    def _browse_back_shown(self) -> None:
        """‹ Browse is shown only on the place the browse page last led to — gone once that place is left."""
        if self.location not in self._from_browse:
            self._from_browse = {}
        self.browse_back_btn.setVisible(bool(self._from_browse))

    def back_to_browse(self) -> None:
        """‹ Browse / Back from a place the browse page led to: the place it was opened from, with the page over it."""
        origin = self._from_browse.get(self.location)
        if origin is None:
            return
        if origin == self.location:
            pass                                     # (Albums from the drive's top: the page over the same place)
        elif self.history and self.history[-1] == origin:
            self.future.append(self.location)
            self.go(self.history.pop(), record=False)
        else:
            self.go(origin)
        self._from_browse = {}
        self.browse_back_btn.hide()
        self.show_browse(force=True)

    def _browse_search(self, text: str) -> None:
        """A tile: that search over the whole drive."""
        def run() -> None:
            self.scope_volume.setChecked(True)
            self.search.setText(text)
            self.run_search()
        self._from_browse_to(run)

    def _browse_albums(self) -> None:
        """The Albums tile: the drive's top as icons — every folder, the albums."""
        drive = self._browse_drive()
        if not drive:
            self.hide_browse()
            return

        def albums() -> None:
            self.go(drive)
            self.set_mode("grid")
        self._from_browse_to(albums)

    def _browse_places(self, drive: str) -> list[tuple[str, int]]:
        found = places.shared().summary([drive])
        return [(p["label"], int(p["count"])) for p in found if p.get("label") and p["label"] != places.UNNAMED]

    def _browse_people(self) -> list[str]:
        import people
        if not (people.folder() / "people.sqlite3").is_file():    # never made: the feature costs nothing unused
            return []
        named = [p for p in people.shared().people() if p.name and not p.hidden]
        named.sort(key=lambda p: (-int(p.photos or 0), p.name.casefold()))
        return [p.name for p in named]

    def _browse_highlights(self, drive: str):
        import highlights
        listing = highlights.default(self.settings).listing(drive)
        mtimes = {}
        for b in listing.bubbles:
            try:
                mtimes[b.path] = int(os.stat(b.path).st_mtime)
            except OSError:
                pass
        return list(listing.bubbles), mtimes

    # -- the folder header (folder_header.py)
    def header_on(self) -> bool:
        import folder_header
        return folder_header.enabled(self.settings)

    def set_folder_header(self, on: bool) -> None:
        """View ▸ Folder Header — for every window (off puts the app back as it was without it)."""
        import folder_header
        self.settings.setValue(folder_header.ENABLED_KEY, "true" if on else "false")
        self._update_folder_header()
        for w in QApplication.topLevelWidgets():
            for pane in (getattr(w, "src", None), getattr(w, "dst", None)):
                if isinstance(pane, Pane):
                    pane._update_folder_header()

    def _update_folder_header(self) -> None:
        real = (not self.is_virtual and bool(self.location) and os.path.isdir(self.location))
        self.folder_header.show_folder(self.location if real and self.header_on() else None)

    def _header_picture(self, folder: str) -> QPixmap | None:
        try:
            return folder_picture(folder, int(os.stat(folder).st_mtime))
        except OSError:
            return None

    def _header_play(self, folder: str, shuffled: bool) -> bool:
        """Play / Shuffle: the viewer on the folder's photos and videos, as a slideshow."""
        if folder != self.location:
            return False
        items = [p for p in self.listing_paths() if kind_of(p) != "other"]
        if not items:
            return False
        if shuffled:
            import random
            items = list(items)
            random.shuffle(items)
        viewer = self.view_media(items[0], among=items)
        if viewer is not None and not getattr(viewer, "slideshow", False):
            viewer.toggle_slideshow()
        return True

    def _header_menu(self, folder: str, where) -> None:
        """The header's ⋯: what a right-click on the folder's empty space offers."""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        self._here_menu(menu)
        menu.exec(where)

    def _here_menu(self, menu: QMenu) -> None:
        menu.addAction("New Folder", self.new_folder).setShortcut(QKeySequence("Ctrl+Shift+N"))
        if os.path.isdir(self.location):
            menu.addSeparator()
            menu.addAction("Edit Metadata of Everything Here…", lambda: self.edit_metadata([self.location]))
            menu.addAction("Convert WebP Photos Here to JPEG…", lambda: self.convert_webp([self.location]))
            self._folder_tools(menu, self.location, here=True)

    def restyle(self) -> None:
        self.browse.restyle()
        self.folder_header.restyle()
        self.folder_header.update()
        for b in (self.back_btn, self.fwd_btn, self.sort_btn, self.new_folder_btn, self.tags_btn, self.grid_btn,
                  self.list_btn, self.photos_btn, self.split_btn, self.swap_btn):
            b.setIcon(glyph(b.property("glyph"), THEME.secondary if b.objectName() == "Nav" else THEME.text, 16))
        self.filter_btn.setIcon(glyph("funnel", THEME.accent if self.any_filter() else THEME.secondary, 16))
        self._slider_icons()
        self.update_pathbar()
        self.grid.viewport().update()
        self.toast.restyle(THEME)
        self.empty_note.hide()
        self._update_empty()

    def resizeEvent(self, event) -> None:  # noqa: N802
        """A narrow pane (Split View on a small window) keeps its name and search field: New Folder and Tags —
        both in the menus and the right-click menu — step aside first."""
        super().resizeEvent(event)
        if "browse" in self.__dict__ and self.browse.isVisible():
            self._place_browse()
        w = self.width()
        for buttons, at_least in (((self.new_folder_btn, self.tags_btn), 560),
                                  ((self.grid_btn, self.list_btn, self.photos_btn), 480)):   # ⌘1 ⌘2 ⌘3, View menu
            for b in buttons:
                if b.isVisibleTo(self) != (w >= at_least):
                    b.setVisible(w >= at_least)

    def _slider_icons(self) -> None:
        dpr = self.devicePixelRatioF() or 1.0
        for label, name in ((self.gap_icon, "spacing"), (self.size_icon, "size")):
            label.setPixmap(glyph(name, THEME.tertiary, 14).pixmap(QSize(14, 14), dpr))
            label.setToolTip("Thumbnail size" if name == "size" else "Space between items")

    def _shortcuts(self) -> None:
        ctx = Qt.ShortcutContext.WidgetWithChildrenShortcut
        # Return and Space belong to the list you're in; every other key is a menu bar command (menubar.py) —
        # bound once there, as two live shortcuts for one key make Qt fire neither.
        for keys, slot in (("Return", self.open_selected), ("Space", self.quick_look)):
            sc = QShortcut(QKeySequence(keys), self)
            sc.setContext(ctx)
            sc.activated.connect(slot)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.search:
            if event.type() == event.Type.ShortcutOverride and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                event.accept()                       # Return is the field's (run the search), not the pane's Open shortcut
                return True
            if event.type() == event.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                self.search.clear()                  # and, if a search is up, back to the folder
                self.hide_browse()
                self.view().setFocus()
                return True
            if event.type() == event.Type.FocusIn:
                self._load_where()                   # the places and streets it can suggest (off this thread)
            if event.type() == event.Type.FocusIn and not self.search.text().strip() and not self.is_search \
                    and event.reason() in (Qt.FocusReason.MouseFocusReason, Qt.FocusReason.TabFocusReason,
                                           Qt.FocusReason.BacktabFocusReason, Qt.FocusReason.ShortcutFocusReason):
                self.show_browse()                   # the browse page, while nothing is typed — when the person
                                                     # went to the field (not when a window opening put focus there)
        if event.type() == event.Type.MouseButtonPress and event.button() in (Qt.MouseButton.BackButton,
                                                                              Qt.MouseButton.ForwardButton):
            (self.go_back if event.button() == Qt.MouseButton.BackButton else self.go_forward)()   # a mouse's side buttons
            return True
        if event.type() in (event.Type.NativeGesture, event.Type.Wheel) and "grid" in self.__dict__ \
                and obj is self.grid.viewport() and self.zoom_gesture(event):
            return True
        if event.type() in (event.Type.FocusIn, event.Type.MouseButtonPress):
            self.activated.emit(self)
        return False

    PINCH_STEP = 0.06          # how much pinching makes one step of the size slider (Photos' feel)

    def zoom_gesture(self, event) -> bool:
        """Thumbnail size by hand, as in Photos and Finder: pinch on a trackpad, or ⌘ + scroll (a mouse wheel's
        notch, or a trackpad's scroll, is a step). Both move the size slider — so they're remembered and the
        status bar follows — and keep the tile under the pointer roughly where it was."""
        t = event.type()
        if t == event.Type.NativeGesture:
            if event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
                self.grid._pinch += event.value()
                steps = int(self.grid._pinch / self.PINCH_STEP)
                if steps:
                    self.grid._pinch -= steps * self.PINCH_STEP
                    self.resize_thumbnails(steps * 12, event.position().toPoint())
                return True
            if event.gestureType() in (Qt.NativeGestureType.BeginNativeGesture, Qt.NativeGestureType.EndNativeGesture):
                self.grid._pinch = 0.0
            return False
        if t == event.Type.Wheel and event.modifiers() & Qt.KeyboardModifier.ControlModifier:   # ⌘ on a Mac
            dy = event.angleDelta().y() or event.pixelDelta().y()
            if dy:
                self.resize_thumbnails((12 if dy > 0 else -12) * max(1, min(3, abs(dy) // 120 or 1)),
                                       event.position().toPoint())
            return True
        return False

    def resize_thumbnails(self, by: int, at: QPoint | None = None) -> None:
        """The size slider moved by `by`, the tile under `at` (a point in the grid) kept in view."""
        if self.stack.currentIndex() != 0:
            return
        under = self.grid.indexAt(at) if at is not None else QModelIndex()
        value = max(self.slider.minimum(), min(self.slider.maximum(), self.slider.value() + by))
        if value == self.slider.value():
            return
        self.slider.setValue(value)
        if under.isValid():
            self.grid.scrollTo(under, QAbstractItemView.ScrollHint.EnsureVisible)

    def view(self) -> QAbstractItemView:
        return self.grid if self.stack.currentIndex() == 0 else self.list

    def view_has_focus(self) -> bool:
        return self.active

    def set_active(self, active: bool) -> None:
        self.active = active
        self.chip.setProperty("active", "true" if active else "false")
        self.chip.style().unpolish(self.chip)
        self.chip.style().polish(self.chip)
        self.grid.viewport().update()

    @property
    def is_virtual(self) -> bool:
        """A collection (All Videos, search results, a tag's files) rather than a folder."""
        return self.location.startswith(app_identity.URL)

    @property
    def is_search(self) -> bool:
        return self.location.startswith(SEARCH)

    def index_for(self, path: str) -> QModelIndex:
        return self.model.index_for(path)

    # Tile geometry, all from `gap`: the room around a tile. At the default (34) it's Finder's icon
    # view; at 2 the thumbnails sit edge to edge, Photos-style, and a row holds as many as fit.
    def tile_pad(self) -> int:
        """Above the thumbnail and below the name."""
        return max(2, self.gap // 4)

    def tile_inset(self) -> int:
        """How far the selection backdrop reaches past the thumbnail, and the name's side margin."""
        return max(1, min(5, self.gap // 4))

    TIGHT_GAP = 8          # icon view: at this spacing or less it's a true grid (see `tight`)

    def tight(self) -> bool:
        """Icon view with the spacing slider at its low end: a true grid with names — every picture cropped to
        fill its square, the squares `gap` apart and reaching both edges of the view at any size."""
        return not self.photos and self.gap <= self.TIGHT_GAP

    def _columns(self, want: int) -> int:
        """The width of one of the whole columns that fill the view, each about `want` wide — so the tiles
        reach both edges, as on the iPhone. (The grid keeps its scroll bar's strip in these two looks —
        `_relayout` — since a list view otherwise lays out a scroll bar's width short of the edge, which left
        a blank column on the right.)"""
        w = max(1, self.grid.viewport().width())
        cols = max(1, round(w / max(want, 40)))
        return max(40, w // cols)

    def tile_px(self) -> int:
        """How big a tile's picture is asked to be: the window's size slider, times Settings ▸ Tile size."""
        import ui_sizes
        return max(24, round(self.icon_px * ui_sizes.tiles()))

    def picture_px(self) -> int:
        """The side of the square a tile's picture is drawn in."""
        tile = self.tile_px()
        if self.photos:
            return self._columns(tile) - self.photo_gap
        if self.tight():
            return self._columns(tile + self.gap) - self.gap
        return tile

    def cell_size(self) -> QSize:
        tile = self.tile_px()
        if self.photos:
            side = self._columns(tile)                     # the size slider picks about how wide a tile is
            return QSize(side, side)
        lh = QFontMetrics(self.grid.font()).height()
        if self.tight():
            side = self._columns(tile + self.gap)
            return QSize(side, self.tile_pad() * 2 + (side - self.gap) + 6 + lh * 2)
        return QSize(max(tile + self.gap, 56), self.tile_pad() * 2 + tile + 6 + lh * 2)

    def _relayout(self) -> None:
        policy = Qt.ScrollBarPolicy.ScrollBarAlwaysOn if self.photos or self.tight() \
            else Qt.ScrollBarPolicy.ScrollBarAsNeeded
        if self.grid.verticalScrollBarPolicy() != policy:
            self.grid.setVerticalScrollBarPolicy(policy)
        self.grid.setGridSize(self.cell_size())
        self.grid.setIconSize(QSize(self.picture_px(), self.picture_px()))
        self.grid.doItemsLayout()

    def set_icon_size(self, px: int) -> None:
        self.icon_px = px
        self.settings.setValue(f"{self.role}/icon", px)
        self._relayout()

    def set_gap(self, px: int) -> None:
        """The spacing slider: the room around an icon-view tile, or the pixels between the Photos view's squares."""
        if self.photos:
            self.photo_gap = max(0, min(12, px))
            self.settings.setValue(f"{self.role}/photoGap", self.photo_gap)
        else:
            self.gap = px
            self.settings.setValue(f"{self.role}/gap", px)
        self._relayout()
        self.grid.viewport().update()

    def _gap_slider_for_mode(self) -> None:
        self.gap_slider.blockSignals(True)
        if self.photos:
            self.gap_slider.setRange(0, 12)
            self.gap_slider.setValue(self.photo_gap)
            self.gap_slider.setToolTip("Space between the squares (2 is the iPhone's)")
        else:
            self.gap_slider.setRange(2, 48)
            self.gap_slider.setValue(self.gap)
            self.gap_slider.setToolTip("Space between thumbnails — all the way left for a true grid: "
                                       "every picture fills its square, edge to edge")
        self.gap_slider.blockSignals(False)

    def set_folder_covers(self, on: bool) -> None:
        """Folders show a picture (their cover, else their first photo) — or plain folder icons."""
        self.settings.setValue("folderCovers/show", "true" if on else "false")
        for w in QApplication.topLevelWidgets():
            for pane in w.findChildren(Pane):
                pane.folder_covers = on
                pane.grid.viewport().update()

    def set_tight(self, on: bool) -> None:
        """Icon view as a true grid (the spacing slider's low end) — or back to the spacing it had."""
        if self.photos or self.stack.currentIndex() == 1:
            self.set_mode("grid")
        if on == self.tight():
            return
        if on:
            self.settings.setValue(f"{self.role}/looseGap", self.gap)
            self.gap_slider.setValue(2)
        else:
            self.gap_slider.setValue(max(self.TIGHT_GAP + 1, int(self.settings.value(f"{self.role}/looseGap", 34))))

    # -- folder covers (folder_covers.py — shared with the iPhone app)
    def cover_picture(self, path: str):
        """`path` as a Pillow picture for a cover: a photo itself; a video's thumbnail (once it's been made)."""
        import folder_covers
        if kind_of(path) == "image" and os.path.splitext(path)[1].lower() not in RAW_EXT:
            return folder_covers.picture_of(path)
        key, source, how = shown_as(path, os.stat(path).st_mtime)
        if how in ("cover", "side"):                       # a video with a cover of its own: that picture
            try:
                return folder_covers.picture_of(source)
            except Exception:  # noqa: BLE001 — one that can't be read: the tile's picture, below
                pass
        f = thumb_file(key)
        if not f.is_file():
            return None
        with Image.open(f) as im:
            return im.convert("RGB")

    def set_cover(self, folder: str, picture_path: str) -> None:
        import folder_covers
        try:
            import gif_cover
            if gif_cover.is_animated(picture_path):        # a GIF chosen as the cover stays one: it moves
                with open(picture_path, "rb") as f:
                    data = gif_cover.shrink(f.read())
                folder_covers.default(self.settings).set_gif(folder, data)
                covers_changed()
                self.note(f"That GIF is the moving cover of “{os.path.basename(folder) or folder}” now.")
                return
        except Exception:  # noqa: BLE001 — not a GIF that can be kept: its first frame, as any picture
            pass
        try:
            picture = self.cover_picture(picture_path) if PIL_OK else None
            if picture is None:
                QMessageBox.information(self, "Folder Cover", "That one's thumbnail isn't ready yet — try again in a "
                                        "moment, or choose a photo.")
                return
            folder_covers.default(self.settings).set(folder, picture)
        except Exception as e:  # noqa: BLE001 — a picture that can't be read, a drive that can't be written
            QMessageBox.warning(self, "Folder Cover", f"The cover couldn't be set.\n\n{e}")
            return
        covers_changed()
        self.note(f"That's the cover of “{os.path.basename(folder) or folder}” now.")

    def cover_from_viewer(self, path: str, seconds: float | None) -> str:
        """The viewer's ⋯ ▸ Use as Album Cover: the photo — or the very frame a video is showing — as the cover
        of the folder it's in. Returns what to say."""
        import folder_covers
        folder = os.path.dirname(path)
        name = os.path.basename(folder) or folder
        try:
            picture = None
            if seconds is not None:
                import frame_export
                picture = frame_export.frame_image(path, seconds)       # the frame on screen, not the thumbnail
            if picture is None:
                picture = self.cover_picture(path) if PIL_OK else None
            if picture is None:
                return "The cover couldn't be made from this one."
            folder_covers.default(self.settings).set(folder, picture)
        except Exception as e:  # noqa: BLE001
            return f"The cover couldn't be set: {e}"
        covers_changed()
        return f"That's the cover of “{name}” now."

    # -- a video's own cover (item_covers.py): what its tile shows, apart from the folder's cover
    def has_video_cover(self, video: str) -> bool:
        """Whether a cover was chosen for it (here or on the iPhone) — not one found beside or inside the file."""
        import item_covers
        try:
            return item_covers.default(self.settings).cover(video) is not None
        except OSError:
            return False

    def _video_cover_set(self, video: str, change, done: str, title: str, quiet: bool = False) -> str:
        """Runs `change` (which sets or removes `video`'s cover) and makes it one undo step. Returns what to say
        — said here too unless `quiet` (the viewer says it itself)."""
        import item_covers
        store = item_covers.default(self.settings)
        try:
            before = store.entry(video)
            change(store)
        except Exception as e:  # noqa: BLE001 — a picture that can't be read, a drive that can't be written
            line = f"The video's cover couldn't be changed: {e}"
            if not quiet:
                self.note(line)
            return line
        covers_changed()

        def undo() -> str:
            store.put_back(video, before)
            covers_changed()
            return f"“{os.path.basename(video)}” shows what it did before."
        win = self.window()
        if quiet:
            if isinstance(win, MainWindow):
                win.undo.push(title, undo)
        else:
            self._undoable(title, undo, done)
        return done

    def video_cover_from_viewer(self, path: str, seconds: float | None) -> str:
        """The viewer's ⋯ ▸ Use as Video Cover: the frame the video is on becomes the picture its tile shows —
        here and on the iPhone. `seconds` None: the chosen cover is removed instead. Returns what to say."""
        if seconds is None:
            return self._video_cover_set(path, lambda store: store.clear(path),
                                         "This video shows a frame of itself again.", "Remove Video Cover", quiet=True)
        import frame_export
        picture = frame_export.frame_image(path, seconds)
        if picture is None:
            return "That frame couldn't be read."
        return self._video_cover_set(path, lambda store: store.set(path, picture),
                                     "That frame is this video's cover now.", "Video Cover", quiet=True)

    def set_video_cover(self, video: str, picture_path: str) -> None:
        """A picture (a photo on the drive, or any picture file) as `video`'s cover."""
        import folder_covers
        name = os.path.basename(video)
        self._video_cover_set(video, lambda store: store.set(video, folder_covers.picture_of(picture_path)),
                              f"“{os.path.basename(picture_path)}” is the cover of “{name}” now.", "Video Cover")

    def choose_video_cover(self, video: str) -> None:
        exts = " ".join(f"*{e}" for e in sorted(IMAGE_EXT - RAW_EXT))
        path, _ = QFileDialog.getOpenFileName(self, f"Cover for “{os.path.basename(video)}”", os.path.dirname(video),
                                              f"Pictures ({exts})")
        if path:
            self.set_video_cover(video, path)

    def video_cover_first_frame(self, video: str) -> None:
        import frame_export
        picture = frame_export.frame_image(video, 0.0)
        if picture is None:
            self.note("The video's first frame couldn't be read.")
            return
        self._video_cover_set(video, lambda store: store.set(video, picture),
                              f"“{os.path.basename(video)}” shows its first frame now.", "Video Cover")

    def remove_video_cover(self, video: str) -> None:
        self._video_cover_set(video, lambda store: store.clear(video),
                              f"“{os.path.basename(video)}” shows a frame of itself again.", "Remove Video Cover")

    @staticmethod
    def cover_pair(paths: list[str]) -> tuple[str, str] | None:
        """(video, photo) when exactly one of each is selected — the photo can be made the video's cover."""
        if len(paths) != 2 or any(os.path.isdir(p) for p in paths):
            return None
        kinds = {kind_of(p): p for p in paths}
        if set(kinds) != {"video", "image"} or os.path.splitext(kinds["image"])[1].lower() in RAW_EXT:
            return None
        return kinds["video"], kinds["image"]

    def clip_video(self, video: str, at: float = 0.0) -> None:
        """Clip Video… (clip_window.py): a stretch of the video as a new video beside it — cropped as drawn, at a
        chosen size and frame rate, with stickers on it. The original isn't touched; the clip gets its tags and
        "clipped". `at`: where to open (the viewer's moment)."""
        import clip_window
        import video_clip
        for w in _VIEWERS:
            if isinstance(w, clip_window.ClipWindow) and w.video == video:
                w.raise_()
                w.activateWindow()
                return

        def done(source: str, written: str) -> None:
            try:
                tag_store().carry([(source, written)])                  # the video's tags go with its clip…
                tag_store().add([written], [video_clip.TAG])            # …and "clipped"
            except OSError as e:
                QMessageBox.warning(self.window(), "Clip Video", f"Couldn't save the tags: {e}")
            tags_changed()
            media_info.forget([written])
            self.refresh()
            self.note(f"Saved “{os.path.basename(written)}” beside the video.", "Show", lambda: self.reveal(written))

        try:
            win = clip_window.ClipWindow(video, clip_window.ClipHooks(done, os.path.basename(video)), at, self.window())
        except video_clip.ClipError as e:
            QMessageBox.warning(self.window(), "Clip Video", f"That video can't be clipped: {e}")
            return
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        _VIEWERS.append(win)
        win.destroyed.connect(lambda _=None, w=win: _VIEWERS.remove(w) if w in _VIEWERS else None)
        win.show()
        win.raise_()

    def gif_cover(self, video: str, at: float = 0.0) -> None:
        """Create GIF Cover… (gif_window.py): a few seconds of the video, chosen in a looping preview, as the
        moving cover of the folder it's in — here and on the iPhone. `at`: where to open (the viewer's moment)."""
        import folder_covers
        import gif_window
        folder = os.path.dirname(video)
        name = os.path.basename(folder) or folder
        duration = media_info.video_duration(video) or 0.0
        if not duration:
            try:
                import video_tools
                duration = float(video_tools.probe(video).get("duration") or 0)
            except Exception:  # noqa: BLE001
                duration = 0.0

        def set_cover(data: bytes) -> str:
            folder_covers.default(self.settings).set_gif(folder, data)
            covers_changed()
            return f"That clip is the moving cover of “{name}” now."

        def save_gif(data: bytes) -> str:
            import simpcity
            stem = os.path.splitext(os.path.basename(video))[0]
            dest, n = Path(folder) / f"{stem}.gif", 2
            while os.path.lexists(dest):
                dest, n = Path(folder) / f"{stem} {n}.gif", n + 1
            simpcity.write_file(dest, data)
            try:
                tag_store().carry([(video, str(dest))])       # the clip's tags go with it
                tags_changed()
            except OSError:
                pass
            self.refresh_results()
            return f"Saved “{dest.name}” beside the video."

        win = gif_window.GifWindow(video, duration, gif_window.GifHooks(set_cover, save_gif, name), at, self.window())
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        win.finished.connect(lambda said: said and self.note(said))
        _VIEWERS.append(win)
        win.destroyed.connect(lambda _=None, w=win: _VIEWERS.remove(w) if w in _VIEWERS else None)
        win.show()
        win.raise_()
        win.activateWindow()

    def choose_cover(self, folder: str) -> None:
        exts = " ".join(f"*{e}" for e in sorted((IMAGE_EXT - RAW_EXT) | VIDEO_EXT))
        path, _ = QFileDialog.getOpenFileName(self, f"Cover for “{os.path.basename(folder)}”", folder,
                                              f"Photos and videos ({exts})")
        if path:
            self.set_cover(folder, path)

    def remove_cover(self, folder: str) -> None:
        import folder_covers
        try:
            folder_covers.default(self.settings).clear(folder)
        except OSError as e:
            QMessageBox.warning(self, "Folder Cover", f"The cover couldn't be removed.\n\n{e}")
            return
        covers_changed()

    def _cover_menu(self, menu: QMenu, paths: list[str]) -> None:
        import folder_covers
        if len(paths) > 1:                                 # several folders: all of them into highlights at once
            pair = self.cover_pair(paths)
            if pair:
                a = menu.addAction("Use Photo as the Video's Cover", lambda: self.set_video_cover(*pair))
                a.setToolTip(f"“{os.path.basename(pair[1])}” as what “{os.path.basename(pair[0])}” shows — here and "
                             "on the iPhone")
            if all(os.path.isdir(p) for p in paths):
                plain, albums = self.highlightable(paths, True), self.highlightable(paths, False)
                if plain:
                    a = menu.addAction("Turn into Album Highlight" if len(plain) == 1 else
                                       f"Turn {len(plain)} Folders into Album Highlights",
                                       lambda: self.set_highlights(paths, True))
                    a.setToolTip("Each shown as a bubble above its folder's files — here and on the iPhone")
                if albums:
                    menu.addAction("Remove from Highlights" if len(albums) == 1 else
                                   f"Remove {len(albums)} from Highlights", lambda: self.set_highlights(paths, False))
            return
        if len(paths) != 1:
            return
        path = paths[0]
        if os.path.isdir(path):
            import birthdays
            a = menu.addAction("Folder Info…", lambda: self.folder_info(path))
            a.setToolTip("Its Instagram, TikTok, Facebook, SimpCity and LinkedIn links, and a note — filled in "
                         "from the downloads where they're known")
            born = birthdays.default(self.settings).own(path)
            menu.addAction(f"Birthday: {time.strftime('%-d %b %Y', time.localtime(born))}…" if born else "Set Birthday…",
                           lambda: self.set_birthday(path))
            self._highlight_menu(menu, path)
            menu.addAction("Choose Cover…", lambda: self.choose_cover(path))
            if folder_covers.default(self.settings).cover(path) is not None:
                menu.addAction("Remove Cover", lambda: self.remove_cover(path))
        elif kind_of(path) != "other":
            folder = os.path.dirname(path)
            a = menu.addAction("Use as Album Cover", lambda: self.set_cover(folder, path))
            a.setToolTip(f"The cover of “{os.path.basename(folder) or folder}” — here and on the iPhone")
            if kind_of(path) == "video":
                sub = menu.addMenu("Video Cover")
                sub.setToolTipsVisible(True)
                a = sub.addAction("Choose Picture…", lambda: self.choose_video_cover(path))
                a.setToolTip("A picture as what this video shows — its own cover, not the folder's. For a frame of "
                             "the video: open it, pause there, ⋯ ▸ Use as Video Cover")
                sub.addAction("Use First Frame", lambda: self.video_cover_first_frame(path))
                if self.has_video_cover(path):
                    sub.addAction("Remove Video Cover", lambda: self.remove_video_cover(path))

    def use_view_everywhere(self) -> int:
        """Every folder shown before is shown this way from now on (icons, list or Photos) — and so is every
        folder not yet seen, which takes the view on screen anyway. Returns how many folders changed."""
        return self.views.set_all(self.mode())

    def mode(self) -> str:
        if self.stack.currentIndex() == 1:
            return "list"
        return "photos" if self.photos else "grid"

    def set_mode(self, mode: str) -> None:
        mode = mode if mode in ("grid", "list", "photos") else "grid"
        self.photos = mode == "photos"
        self.grid.setItemDelegate(self.photo_delegate if self.photos else self.grid_delegate)
        self.stack.setCurrentIndex(1 if mode == "list" else 0)
        self.grid_btn.setChecked(mode == "grid")
        self.list_btn.setChecked(mode == "list")
        self.photos_btn.setChecked(mode == "photos")
        for w in self.view_controls:
            w.setVisible(mode != "list")
        self._gap_slider_for_mode()
        self._relayout()
        self.settings.setValue(f"{self.role}/mode", mode)
        self._remember_view()

    def _remember_view(self) -> None:
        """This place is shown this way: keep it for when it's shown again (FolderViews)."""
        if self.location:
            self.views.put(self.location, self.mode(), *self.current_sort())

    def _restore_view(self) -> None:
        """Arrived somewhere shown before: back to the way it was shown then."""
        saved = self.views.get(self.location)
        if saved is None:
            return
        mode, key, order = saved
        if mode != self.mode():
            self.set_mode(mode)
        if (key, order) != self.current_sort():
            self.set_sort(key, order)

    # -- sorting
    def current_sort(self) -> tuple[str, Qt.SortOrder]:
        return self.results_sort if self.is_virtual else self.folder_sort

    def choose_sort(self, key: str) -> None:
        """From the menu: a date reads newest first, reaction scores highest first, everything else A to Z /
        smallest first."""
        self.set_sort(key, Qt.SortOrder.DescendingOrder if key in HIGH_FIRST else Qt.SortOrder.AscendingOrder)

    def set_sort(self, key: str, order: Qt.SortOrder) -> None:
        if self.is_virtual:
            self.results_sort = (key, order)
        else:
            self.folder_sort = (key, order)
            self.settings.setValue(f"{self.role}/sort", key)
            self.settings.setValue(f"{self.role}/order", "desc" if order == Qt.SortOrder.DescendingOrder else "asc")
        self._apply_sort(key, order)
        self._remember_view()

    def _apply_sort(self, key: str, order: Qt.SortOrder) -> None:
        self.model.set_sort(key, order)
        self.sort_actions[key].setChecked(True)
        (self.desc_action if order == Qt.SortOrder.DescendingOrder else self.asc_action).setChecked(True)
        hdr = self.list.header()
        hdr.blockSignals(True)
        if key in _KEY_COLUMN:
            hdr.setSortIndicator(_KEY_COLUMN[key], order)
            hdr.setSortIndicatorShown(True)
        else:
            hdr.setSortIndicatorShown(False)             # no column for created / added
        hdr.blockSignals(False)
        self.sort_btn.setToolTip(f"Sort by {dict(SORT_KEYS)[key]} — click to change")

    # -- videos at the top (folder_options.py — the folder's own choice, shared with the iPhone app)
    def _apply_videos_first(self) -> None:
        """Arrived somewhere: this folder's choice (results lists have none)."""
        import folder_options
        real = not self.is_virtual and os.path.isdir(self.location)
        on = real and folder_options.default(self.settings).videos_first(self.location)
        self.model.set_videos_first(bool(on))
        self.videos_first_action.setEnabled(real)
        self.videos_first_action.setChecked(bool(on))

    def set_videos_first(self, on: bool) -> None:
        """Sort menu ▸ Videos at the Top: for this folder, remembered (on the drive, where the iPhone app reads
        it too; in Photo Browser for Mac's settings for a folder that isn't on such a drive)."""
        import folder_options
        if self.is_virtual or not os.path.isdir(self.location):
            return
        try:
            folder_options.default(self.settings).set_videos_first(self.location, bool(on))
        except OSError as e:
            QMessageBox.warning(self.window(), "Videos at the Top", f"Couldn't remember that for this folder: {e}")
        self.model.set_videos_first(bool(on))
        self.videos_first_action.setChecked(bool(on))
        win = self.window()                              # the other pane, if it shows the same folder
        for other in (getattr(win, "src", None), getattr(win, "dst", None)):
            if other is not None and other is not self and other.location == self.location:
                other._apply_videos_first()

    def _header_sort(self, column: int, order: Qt.SortOrder) -> None:
        if column in _COLUMN_KEY:
            self.set_sort(_COLUMN_KEY[column], order)

    # -- navigation
    def go(self, path: str, record: bool = True) -> None:
        listing_hidden = path.startswith(HIDDEN)
        if listing_hidden != self.model.listing_hidden:
            self.model.listing_hidden = listing_hidden
            self.model.invalidateFilter()
        if path in (VIDEOS, EMPTY) or path.startswith(TAG) or path.startswith(LABEL) or collection_of(path):
            self._show_results(path, record)
            return
        if path.startswith(SEARCH):
            if path in self.searches:
                self._show_results(path, record)
            return
        path = os.path.abspath(path)
        if not os.path.isdir(path):
            return
        leaving = "" if self.is_virtual else self.location
        if leaving and leaving != path:
            self._scroll_at.pop(leaving, None)                  # (put back as the newest)
            self._scroll_at[leaving] = self.view().verticalScrollBar().value()
            while len(self._scroll_at) > 500:
                self._scroll_at.pop(next(iter(self._scroll_at)))
        if self.location and self.location != path:
            self._remember_view()
            self._leave_places()
        if record and self.location and self.location != path:
            self.history.append(self.location)
            self.future.clear()
        if self.is_virtual:                                # back from a collection
            self._stop_scan()
            self.model.set_source(self.fs)
            self._layout_header()
            self._apply_sort(*self.folder_sort)
            self.new_folder_btn.setEnabled(True)
            self.scopebar.hide()
            self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(False)
        self.location = self.folder = path
        self.model.root_path = path
        self._restore_view()
        self._apply_videos_first()
        self.review_files = False
        self._hide_bubbles()                               # (the new folder's are read off this thread)
        if self.bubbles_on() and not self.bubbles_in_list():
            # …but the folders that were bubbles here last time are left out of the listing from the start, so
            # the grid doesn't lay itself out with them and then again without.
            self.model.set_bubbled(self._bubbled_before.get(path, frozenset()))
        self._load_bubbles()
        if THUMBS is not None:
            THUMBS.new_listing()
        idx = self.model.mapFromSource(self.fs.setRootPath(path))
        self.grid.setRootIndex(idx)
        self.list.setRootIndex(idx)
        self.grid.clearSelection()
        self.grid.scrollToTop()
        self.list.scrollToTop()
        # Coming back — by Back / Forward, or up from a folder inside this one — returns to where it was
        # scrolled; arriving any other way starts at the top. (Not when a file is about to be revealed.)
        self._scroll_timer.stop()
        self._scroll_want = None
        back = not record or (bool(leaving) and leaving.startswith(path.rstrip(os.sep) + os.sep))
        was = self._scroll_at.get(path, 0)
        if back and was > 0 and not self._pending_reveal:
            self._scroll_want = (path, was)
            self._scroll_tries = self._scroll_held = 0
            self._scroll_timer.start()
        name = os.path.basename(path.rstrip(os.sep))
        self._volume = str(engine.volume_root(Path(path)))
        if self._volume == path:
            name = volume_name(Path(path))
        self.title.setText(name or path)
        self.title.setToolTip(path)
        self.back_btn.setEnabled(bool(self.history))
        self.fwd_btn.setEnabled(bool(self.future))
        if record:
            note_recent_folder(path)                       # Go ▸ Recent Folders
        self.update_pathbar()
        self.update_status()
        self._update_scopes()
        self.settings.setValue(f"{self.role}/location", path)
        self.location_changed.emit(path)
        self._try_reveal()

    def _restore_scroll(self) -> None:
        """Puts a folder come back to where it was scrolled. Its listing arrives and is laid out over a moment
        (longer on a big folder), so this waits until the view is long enough, sets the place, and holds it for
        a few more beats while the layout settles — then lets go. A listing that never gets that long (files
        were removed meanwhile) gets as near as it can."""
        want = self._scroll_want
        if want is None or want[0] != self.location or self.is_virtual:
            self._scroll_timer.stop()
            self._scroll_want = None
            return
        bar = self.view().verticalScrollBar()
        self._scroll_tries += 1
        gave_up = self._scroll_tries >= 60                       # three seconds
        target = min(want[1], bar.maximum())
        if self._scroll_held and bar.value() not in (0, target):   # the person has scrolled since: theirs now
            self._scroll_timer.stop()
            self._scroll_want = None
            return
        if bar.maximum() >= want[1] or gave_up:
            if bar.value() != target:
                bar.setValue(target)
            self._scroll_held += 1
        if gave_up or self._scroll_held >= 6:
            self._scroll_timer.stop()
            self._scroll_want = None

    def go_back(self) -> None:
        if self.location in self._from_browse and self.history \
                and self.history[-1] == self._from_browse[self.location]:
            self.back_to_browse()                    # Back from where the browse page led: the page again
            return
        if self.history:
            self.future.append(self.location)
            self.go(self.history.pop(), record=False)

    def go_forward(self) -> None:
        if self.future:
            self.history.append(self.location)
            self.go(self.future.pop(), record=False)

    def refresh(self) -> None:
        """View ▸ Refresh (⌘R): the folder read again — or the search, the tag, the collection run again."""
        if not self.location:
            return
        if self.is_virtual:
            self.go(self.location, record=False)
            return
        search_query.NAMES.forget()
        root = self.fs.rootPath()
        self.fs.setRootPath("")                            # QFileSystemModel re-reads a folder it's pointed at afresh
        self.fs.setRootPath(root)
        self.update_status()
        self.note("Refreshed.")

    def go_to_folder(self) -> None:
        """Go ▸ Go to Folder… (⇧⌘G): a path typed or pasted — "~" and a file's path (its folder) both work."""
        start = self.location if not self.is_virtual else str(Path.home())
        text, ok = QInputDialog.getText(self.window(), "Go to Folder", "Go to the folder:", text=start)
        if not ok or not text.strip():
            return
        path = os.path.abspath(os.path.expanduser(text.strip().strip("'\"")))
        if os.path.isdir(path):
            self.go(path)
        elif os.path.exists(path):
            self.go(os.path.dirname(path))
            QTimer.singleShot(300, lambda: self.reveal(path))
        else:
            self.note(f"There's no folder at “{text.strip()}”.")

    def set_hidden(self, on: bool) -> None:
        """Dot files and folders shown or not (View ▸ Show Hidden Files)."""
        flags = QDir.Filter.AllDirs | QDir.Filter.Files | QDir.Filter.NoDotAndDotDot
        self.fs.setFilter(flags | QDir.Filter.Hidden if on else flags)

    def go_up(self) -> None:
        if self.is_virtual:
            return
        parent = os.path.dirname(self.location.rstrip(os.sep))
        if parent and parent != self.location:
            self.go(parent)

    def reveal(self, path: str) -> None:
        """Show `path` in its folder, selected — "Show in Photo Browser" from a search or All Videos."""
        self._pending_reveal = path
        self.go(os.path.dirname(path.rstrip(os.sep)) or "/")

    def _try_reveal(self) -> None:
        path = self._pending_reveal
        if not path or self.is_virtual or os.path.dirname(path.rstrip(os.sep)) != self.location:
            return
        idx = self.index_for(path)
        if not idx.isValid():
            return
        self._pending_reveal = None
        sel = self.grid.selectionModel()
        sel.setCurrentIndex(idx, sel.SelectionFlag.ClearAndSelect | sel.SelectionFlag.Rows)
        self.view().scrollTo(idx)

    # -- collections: All Videos, search results
    def _show_results(self, loc: str, record: bool) -> None:
        if self.location == loc:
            self._rescan()                                   # opening it again looks afresh
            return
        if self.location:
            self._remember_view()
            self._leave_places()
        if record and self.location:
            self.history.append(self.location)
            self.future.clear()
        self.location = loc
        self._hide_bubbles()
        self._stop_scan()
        self.results.clear_all()
        if self.model.sourceModel() is not self.results:
            self.model.set_source(self.results)
            self._layout_header()
        self.grid.setRootIndex(QModelIndex())
        self.list.setRootIndex(QModelIndex())
        self._apply_sort(*self.results_sort)
        self._restore_view()
        self._apply_videos_first()
        self.grid.clearSelection()
        self.grid.scrollToTop()
        self.list.scrollToTop()
        self.new_folder_btn.setEnabled(False)
        if loc in (VIDEOS, EMPTY):
            self.title.setText("All Videos" if loc == VIDEOS else "Empty Folders")
            self.title.setToolTip("Every video in your home folder" if loc == VIDEOS else
                                  "Folders in Documents, Pictures, Movies and Downloads with nothing in them (0 KB) — "
                                  "select some and press ⌘⌫ to move them to the Trash")
            self.scopebar.hide()
        elif loc.startswith(LABEL):
            label = loc[len(LABEL):]
            self.title.setText(shared_tags.LABEL_NAMES.get(label, label))
            self.title.setToolTip("Your favorites on this Mac and the connected drives — the same as the iPhone "
                                  "app's (⇧⌘F favorites or unfavorites the selection)" if label == "favorite" else
                                  "Everything marked To AI on this Mac and the connected drives — the same as the "
                                  "iPhone app's (⇧⌘A adds or removes the selection)")
            self.scopebar.hide()
        elif collection_of(loc):
            c, arg = collection_of(loc)
            self.title.setText(c.title(arg))
            self.title.setToolTip(c.tip(arg))
            self.scopebar.hide()
        elif loc.startswith(TAG):
            tag = loc[len(TAG):]
            self.title.setText(f"#{tag}")
            self.title.setToolTip(f"Every file tagged “{tag}” on this Mac and the connected drives — ⌘T changes "
                                  "the selected files' tags")
            self.scopebar.hide()
        else:
            run = self.searches[loc]
            self.folder = run.folder                           # where it was started — and returns to
            self.title.setText(run.title())
            self.title.setToolTip(f"Searching for {run.query.label()} in {run.where}")
            self.search.blockSignals(True)
            self.search.setText(run.query.text)
            self.search.blockSignals(False)
            self.kind_box.blockSignals(True)
            self.kind_box.setCurrentIndex(max(0, self.kind_box.findData(run.query.menu_kind)))
            self.kind_box.blockSignals(False)
            (self.scope_volume if run.scope == "volume" else self.scope_folder).setChecked(True)
            self._update_scopes()
            self.scopebar.show()
        self.back_btn.setEnabled(bool(self.history))
        self.fwd_btn.setEnabled(bool(self.future))
        self.update_pathbar()
        self.location_changed.emit(loc)
        self._rescan(keep_names=True)                    # names read a moment ago are still good (they expire)

    def _rescan(self, keep_names: bool = False) -> None:
        """Looks again. Unless `keep_names` (the same place searched for something else), afresh from the
        drive — the names kept from the last search are let go."""
        self._stop_scan()
        if not keep_names:
            search_query.NAMES.forget()
        self.results.clear_all()
        self.model.forget_keys()
        if self.location == VIDEOS:
            scanner = FileScanner(mac_roots(), Query(kind="video"), folders=False)
        elif self.location == EMPTY:
            scanner = EmptyFolderScanner(empty_roots())
        elif self.location.startswith(TAG):
            scanner = TagScanner(self.location[len(TAG):])
        elif self.location.startswith(LABEL):
            scanner = LabelScanner(self.location[len(LABEL):])
        elif collection_of(self.location):
            c, arg = collection_of(self.location)
            scanner = ListScanner(lambda c=c, arg=arg: c.paths(arg))
        else:
            run = self.searches[self.location]
            scanner = FileScanner(run.roots, run.query, folders=run.query.wants_folders(), spotlight=run.spotlight)
        self.scanner = scanner
        queued = Qt.ConnectionType.QueuedConnection
        scanner.signals.found.connect(lambda batch, s=scanner: self._found(s, batch), queued)
        scanner.signals.done.connect(lambda _ok, s=scanner: self._scan_done(s), queued)
        scanner.start()
        self.update_status()

    def _stop_scan(self) -> None:
        if self.scanner is not None:
            self.scanner.cancel()
            self.scanner = None

    def _found(self, scanner: FileScanner, batch: list) -> None:
        if scanner is self.scanner:                          # not a batch from a scan that was cancelled
            self.results.add(batch)

    def _scan_done(self, scanner: FileScanner) -> None:
        if scanner is self.scanner:
            self.scanner = None
            self.update_status()
            run = self.searches.get(self.location)
            if run is not None and run.done is not None:        # a command's search: what it came to, said once
                say, run.done = run.done, None
                n = self.results.rowCount()
                say(n, sum(self.results.size(self.results.index(i, 0)) for i in range(n)))

    def refresh_results(self) -> None:
        """After a transfer: drop the results that are no longer there."""
        search_query.NAMES.forget()                        # files came or went: the next search reads the drive
        if self.is_virtual and self.results.remove_missing():
            self.model.forget_keys()
            self.update_status()

    # -- search
    def _scope_roots(self) -> tuple[list[Path], bool]:
        """Where the chosen scope looks, and whether Spotlight can answer for it (the whole Mac)."""
        base = Path(self.folder or Path.home())
        vol = engine.volume_root(base)
        if self.scope_volume.isChecked():
            if str(vol) == "/":
                return mac_roots(), "PHOTO_BROWSER_SEARCH_ROOTS" not in os.environ
            return [vol], False
        return [base], False

    def _scope_names(self) -> tuple[str, str]:
        base = Path(self.folder or Path.home())
        vol = engine.volume_root(base)
        volume = "This Mac" if str(vol) == "/" else volume_name(base)
        folder = base.name or volume_name(base)
        return volume, folder

    def _update_scopes(self) -> None:
        volume, folder = self._scope_names()
        self.scope_volume.setText(volume)
        self.scope_volume.setToolTip("Your home folder — everything that is yours" if volume == "This Mac"
                                     else f"The whole of “{volume}”")
        self.scope_folder.setText(f"“{folder}”")
        self.scope_folder.setToolTip("This folder and everything inside it")
        base = Path(self.folder or Path.home())
        same = str(engine.volume_root(base)) != "/" and engine.volume_root(base) == base   # at a drive's top: one scope
        self.scope_folder.setVisible(not same)
        if same:
            self.scope_volume.setChecked(True)

    def _scope_clicked(self) -> None:
        self.settings.setValue(f"{self.role}/scope", "volume" if self.scope_volume.isChecked() else "folder")
        self.run_search(if_active=True)

    def run_search(self, if_active: bool = False, live: bool = False) -> None:
        """Search for what the field says, in the chosen scope, and show the results here. "tag:beach" (or
        "#beach") alone opens the files tagged beach instead — on this Mac and every connected drive.
        `live`: the field changed while a search is up — the same results page is searched again in place
        (no new step for Back), and the field keeps its cursor."""
        text = self.search.text().strip()
        m = re.match(r"^(?:tag:\s*|#)([^\s\"*]+|\"[^\"]+\")$", text, re.IGNORECASE)
        if m and not if_active and not live and shared_tags.normalized(m.group(1).strip('"')):
            self.go(TAG + shared_tags.normalized(m.group(1).strip('"')))
            return
        query = Query(self.search.text(), self.kind_box.currentData() or "")
        if query.empty():
            if self.is_search and not live:
                self.go(self.folder)
            return
        if if_active and not self.is_search and not self.search.text().strip():
            return
        volume, folder = self._scope_names()
        scope = "volume" if self.scope_volume.isChecked() else "folder"
        roots, spotlight = self._scope_roots()
        run = SearchRun(query, self.folder, scope, roots, spotlight and query.spotlight_ok(),
                        volume if scope == "volume" else f"“{folder}”")
        if not live:
            self._note_search(text)
        if self.is_search and (live or if_active):
            self.searches[self.location] = run             # the page on screen, searched again
            self.title.setText(run.title())
            self.title.setToolTip(f"Searching for {run.query.label()} in {run.where}")
            self._rescan(keep_names=True)
            return
        self._search_n += 1
        loc = f"{SEARCH}{self._search_n}"
        self.searches[loc] = run
        self._show_results(loc, record=True)

    def _search_text_changed(self, text: str) -> None:
        if text.strip():
            self.hide_browse()                       # typing: the listing (and the results) take over
        if not text.strip():
            self._live.stop()
            if self.is_search:
                if self.location in self._from_browse and self.search.hasFocus():
                    self.back_to_browse()            # the field cleared on a tile's results: the tiles again
                    return
                self.go(self.folder)
        elif self.is_search:
            self._live.start()

    def _live_search(self) -> None:
        """The field changed while results are up. Searched again at once when the names are in hand
        (search_query.NAMES — the first search kept them), so the results follow the typing; a search that
        would have to read the drive again waits for Return."""
        if not self.is_search or not self.search.text().strip():
            return
        roots, spotlight = self._scope_roots()
        if search_query.NAMES.fresh([str(r) for r in roots]):
            self.run_search(live=True)

    def _recent_searches(self) -> list[str]:
        try:
            raw = json.loads(str(self.settings.value("search/recent", "") or "[]"))
        except ValueError:
            raw = []
        return [str(x) for x in raw if isinstance(x, str)][:15] if isinstance(raw, list) else []

    def _note_search(self, text: str) -> None:
        recent = [text] + [t for t in self._recent_searches() if t.lower() != text.lower()]
        self.settings.setValue("search/recent", json.dumps(recent[:15]))
        self._fill_suggestions()

    # -- where: the places and streets the search knows, offered as it's typed
    WHERE_AGE = 90.0                     # seconds the gathered names are good for

    def _load_where(self, force: bool = False) -> None:
        """Gathers the places with photos and — when street names were read — the streets and landmarks, off
        the window's thread (the drive's place index may be large). They become the search field's suggestions
        and the Place / Street menus of the search's filters."""
        if self._where_loading or (not force and self._where_at and time.monotonic() - self._where_at < self.WHERE_AGE):
            return
        self._where_loading = True
        roots = [str(v) for v in external_volumes()]
        ready = self._where_ready

        def work() -> None:
            found: list = []
            lanes: list = []
            sights: list = []
            try:
                found = [(p["label"], int(p["count"])) for p in places.shared().summary(roots)
                         if p.get("label") and p["label"] != places.UNNAMED]
            except Exception:  # noqa: BLE001 — no index: no place suggestions
                pass
            try:
                if streets.in_use():
                    lanes, sights = streets.shared().counts()
            except Exception:  # noqa: BLE001
                pass
            try:
                ready.emit((found, lanes, sights))
            except RuntimeError:                     # the pane went meanwhile
                pass
        threading.Thread(target=work, daemon=True, name="search-where").start()

    def _where_in(self, found) -> None:
        self._where_loading = False
        self._where_at = time.monotonic()
        self._where = found
        self._fill_suggestions()

    @staticmethod
    def where_term(key: str, name: str) -> str:
        """`place:"Paris, France"` — a suggestion as the search writes it."""
        name = name.replace('"', "'")
        return f'{key}:"{name}"' if any(c in name for c in " ,") else f"{key}:{name}"

    def _fill_suggestions(self) -> None:
        """What the search field offers as it's typed: the recent searches, then the places, streets and
        landmarks whose names have what was typed in them — chosen, they search by `place:` / `street:` /
        `landmark:`."""
        found, lanes, sights = self._where
        offered = self._recent_searches()
        offered += [self.where_term("place", name) for name, _n in found[:200]]
        offered += [self.where_term("street", name) for name, _n in lanes[:400]]
        offered += [self.where_term("landmark", name) for name, _n in sights[:200]]
        seen: set[str] = set()
        self._recent.setStringList([t for t in offered if not (t.lower() in seen or seen.add(t.lower()))])

    def read_streets(self, folder: str | None = None) -> None:
        """Read Locations and Street Names… (streets_window.py): where every photo and video in `folder` and
        the folders inside it was taken, read from the files and kept on the Mac — and, if asked, each spot's
        street, neighbourhood, landmarks and postcode from Apple's geocoder — so the search finds photos by
        them. Without a folder it's the one on show."""
        import streets_window
        if folder is None:
            folder = self.location if self.location and not self.is_virtual and os.path.isdir(self.location) else ""
            if not folder:
                self.note("Open a folder first — the photos inside it are the ones read.")
                return
        if not os.path.isdir(folder):
            return
        for w in _VIEWERS:                                 # one run at a time (the geocoder answers one a second)
            if isinstance(w, streets_window.StreetsWindow):
                w.raise_()
                w.activateWindow()
                if w.running or w.folder == folder:
                    return
                w.close()
        name = os.path.basename(folder.rstrip(os.sep)) or volume_name(Path(folder))
        whole = str(engine.volume_root(Path(folder))) == folder.rstrip(os.sep) and folder != os.sep
        win = streets_window.StreetsWindow(
            folder, f"“{name}”" + (" — the whole drive" if whole else " and the folders inside it"),
            parent=self.window())
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

        def done(report, naming: bool) -> None:
            self._load_where(force=True)                   # the search's suggestions: what was just read
            search_query.NAMES.forget()
            if report.files:
                self.note(streets_window.summary(report, naming))
        win.finished.connect(done)
        _VIEWERS.append(win)
        win.destroyed.connect(lambda _=None, w=win: _VIEWERS.remove(w) if w in _VIEWERS else None)
        win.show()

    def add_search_term(self, term: str) -> None:
        """Adds a filter to the field ("is:favorite", "date:week"…) and searches."""
        text = self.search.text().strip()
        key = term.split(":", 1)[0] + ":" if ":" in term and not term.startswith("-") else None
        if key in ("date:", "before:", "after:"):          # one of each: the new one replaces the old
            text = " ".join(t for t in text.split() if not t.lower().startswith(key))
        if term.lower() not in text.lower().split():
            text = (text + " " + term).strip()
        self.search.blockSignals(True)
        self.search.setText(text)
        self.search.blockSignals(False)
        self._live.stop()
        self.run_search(if_active=self.is_search)

    def _fill_search_filters(self, menu: QMenu) -> None:
        menu.clear()
        menu.addAction("Favorites", lambda: self.add_search_term("is:favorite"))
        menu.addAction("To AI", lambda: self.add_search_term("is:ai"))
        menu.addAction("Has Tags", lambda: self.add_search_term("is:tagged"))
        menu.addAction("No Tags", lambda: self.add_search_term("is:untagged"))
        tags = menu.addMenu("Tag")
        try:
            known = tag_store().counts()[:40]
        except Exception:  # noqa: BLE001
            known = []
        for name, n in known:
            term = f'tag:"{name}"' if " " in name else f"tag:{name}"
            tags.addAction(tag_dot(name), f"{name}  ({n:,})", lambda term=term: self.add_search_term(term))
        tags.setEnabled(bool(known))
        dates = menu.addMenu("Modified")
        for label, term in (("Today", "date:today"), ("Yesterday", "date:yesterday"), ("In the Last 7 Days", "date:week"),
                            ("In the Last 30 Days", "date:month"), ("In the Last Year", "date:year")):
            dates.addAction(label, lambda term=term: self.add_search_term(term))
        dates.addSeparator()
        year = time.localtime().tm_year
        for y in range(year, year - 8, -1):
            dates.addAction(str(y), lambda y=y: self.add_search_term(f"date:{y}"))
        found, lanes, sights = self._where
        self._load_where()                                   # (gathered off this thread: here by the next opening)
        where = menu.addMenu("Place")
        where.addAction("Has a Location", lambda: self.add_search_term("is:located"))
        where.addAction("No Location", lambda: self.add_search_term("-is:located"))
        if found:
            where.addSeparator()
        for name, n in found[:24]:
            where.addAction(f"{name}  ({n:,})", lambda t=self.where_term("place", name): self.add_search_term(t))
        street = menu.addMenu("Street")
        for name, n in lanes[:24]:
            street.addAction(f"{name}  ({n:,})", lambda t=self.where_term("street", name): self.add_search_term(t))
        if sights:
            marks = street.addMenu("Landmarks")
            for name, n in sights[:24]:
                marks.addAction(f"{name}  ({n:,})", lambda t=self.where_term("landmark", name): self.add_search_term(t))
        if lanes or sights:
            street.addSeparator()
        street.addAction("Read Locations and Street Names…", lambda: self.read_streets())
        sizes = menu.addMenu("Size")
        for label, term in (("Over 1 GB", "size:>1gb"), ("Over 100 MB", "size:>100mb"), ("Over 10 MB", "size:>10mb"),
                            ("Under 1 MB", "size:<1mb"), ("Empty", "size:0")):
            sizes.addAction(label, lambda term=term: self.add_search_term(term))
        menu.addSeparator()
        recent = menu.addMenu("Recent Searches")
        for text in self._recent_searches():
            recent.addAction(text, lambda text=text: (self.search.setText(text), self.run_search()))
        recent.setEnabled(bool(self._recent_searches()))

    # -- bars
    def update_pathbar(self) -> None:
        while self.path_layout.count():
            item = self.path_layout.takeAt(0)
            if item.widget():
                item.widget().hide()                        # gone now, not when the event loop gets to it
                item.widget().deleteLater()
        if not self.location:
            return
        if self.is_virtual:
            b = QToolButton(objectName="Crumb")
            text, icon = {VIDEOS: ("All Videos", "film"), EMPTY: ("Empty Folders", "trash")}.get(
                self.location, ("Search Results", "search"))
            if self.location.startswith(TAG):
                text, icon = f"Tag “{self.location[len(TAG):]}”", "tag"
            elif self.location.startswith(LABEL):
                label = self.location[len(LABEL):]
                text, icon = shared_tags.LABEL_NAMES.get(label, label), ("heart.fill" if label == "favorite" else
                                                                          "sparkles")
            elif collection_of(self.location):
                c, arg = collection_of(self.location)
                text, icon = c.title(arg), c.icon
            b.setText(text)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.setIcon(glyph(icon, THEME.accent, 14))
            b.setIconSize(QSize(14, 14))
            b.setToolTip("Click to look again")
            b.clicked.connect(lambda _=False, loc=self.location: self.go(loc))
            self.path_layout.addWidget(b)
            self.path_layout.addStretch(1)
            return
        p = Path(self.location)
        root = engine.volume_root(p)
        parts: list[tuple[str, Path]] = [(volume_name(p), root)]
        for comp in p.relative_to(root).parts:
            parts.append((comp, parts[-1][1] / comp))
        if len(parts) > 6:
            parts = parts[:1] + [("…", parts[-5][1])] + parts[-4:]
        provider = self.model.iconProvider()
        for i, (label, target) in enumerate(parts):
            if i:
                sep = QLabel("›")
                self.path_layout.addWidget(sep)
            b = QToolButton(objectName="Crumb")
            b.setText(label)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            if provider is not None and label != "…":
                b.setIcon(provider.icon(QFileInfo(str(target))))
                b.setIconSize(QSize(14, 14))
            b.clicked.connect(lambda _=False, t=str(target): self.go(t))
            self.path_layout.addWidget(b)
        self.path_layout.addStretch(1)

    def update_status(self) -> None:
        self._update_empty()
        self._update_chips()                              # (an Age page come to, or left)
        if not self.location or time.monotonic() - self._note_at < 1.5:
            return
        picked = self.selection()
        selected = picked.paths
        sel = len(selected)
        chosen = picked.file_bytes + sum(folder_size(p) or 0 for p in picked.folders)
        size_note = f" · {human(chosen)}" if chosen else ""
        tag_note = ""
        if sel == 1:
            tags = tag_store().tags(selected[0], fresh=False)
            if tags:
                tag_note = "  ·  " + ", ".join(f"#{t}" for t in tags[:4]) + (f" +{len(tags) - 4}" if len(tags) > 4 else "")
        if self.is_virtual:
            n = self.results.rowCount()
            shown = self.model.rowCount()
            what = {VIDEOS: "video", EMPTY: "empty folder"}.get(self.location, "result")
            text = f"{sel} of {n} selected{size_note}" if sel else f"{n} {what}{'s' if n != 1 else ''}"
            if self.location.startswith(TAG) and not sel:
                text = f"{n} item{'s' if n != 1 else ''} tagged “{self.location[len(TAG):]}”"
            elif self.location.startswith(LABEL) and not sel:
                text = (f"{n} favorite{'s' if n != 1 else ''}" if self.location.endswith("favorite") else
                        f"{n} item{'s' if n != 1 else ''} in To AI")
            elif collection_of(self.location) and not sel:
                c, arg = collection_of(self.location)
                text = c.status(arg, n)
            if shown != n:
                text += f" ({shown} shown — {self.filter_note()})" if self.any_filter() else f" ({shown} shown)"
            if self.scanner is not None:
                text += " so far — still looking…"
            self.status.setText(text + tag_note)
            self.fs_chip.setVisible(False)
            return
        root = self.fs.index(self.location)
        n = max(0, self.fs.rowCount(root) - len(self.model.bubbled))     # (highlights are counted by their bubbles)
        shown = self.model.rowCount(self.model.mapFromSource(root))
        free = self._free_space()
        text = f"{sel} of {n} selected{size_note}" if sel else f"{n} item{'s' if n != 1 else ''}"
        if self.any_filter() and shown != n:
            text += f" ({shown} shown — {self.filter_note()})"
        self.status.setText(f"{text}, {human(free)} available{tag_note}")
        fs = MOUNTS.get(self._volume, "")
        self.fs_chip.setText(FS_NAMES.get(fs, fs))
        self.fs_chip.setVisible(bool(fs))

    def _free_space(self) -> int:
        """The volume's free space, read again every few seconds at most: while files pour in, the status
        line is redrawn many times a second, and a busy drive needn't be asked each time."""
        now = time.monotonic()
        vol, when, free = self._free
        if vol != self._volume or now - when > 3:
            free = engine.free_space(Path(self._volume or self.location))
            self._free = (self._volume, now, free)
        return free

    # -- selection / actions
    @staticmethod
    def _selection_bytes(paths: list[str]) -> int:
        """Files by their size, folders by their calculated size where it's known."""
        total = 0
        for p in paths:
            if os.path.isdir(p):
                total += folder_size(p) or 0
            else:
                try:
                    total += os.path.getsize(p)
                except OSError:
                    pass
        return total

    def selected_paths(self) -> list[str]:
        return self.selection().paths

    def selection(self) -> Selection:
        """The selected items in one pass over the selection's row ranges, kinds and sizes from the
        listing itself — a selection of thousands is read in milliseconds, without touching the disk."""
        if self._acting_on:                                # a highlight bubble's menu: its folder, which isn't listed
            return Selection(list(self._acting_on), 0, 0, [p for p in self._acting_on if os.path.isdir(p)])
        src = self.model.sourceModel()
        seen: set[str] = set()
        paths: list[str] = []
        folders: list[str] = []
        files = nbytes = 0
        for rng in self.grid.selectionModel().selection():
            parent = rng.parent()
            for row in range(rng.top(), rng.bottom() + 1):
                idx = self.model.mapToSource(self.model.index(row, 0, parent))
                path = src.filePath(idx)
                if not path or path in seen:
                    continue
                seen.add(path)
                paths.append(path)
                if src.isDir(idx):
                    folders.append(path)
                else:
                    files += 1
                    nbytes += src.size(idx)
        return Selection(paths, files, nbytes, folders)

    def open_index(self, idx: QModelIndex) -> None:
        path = self.model.filePath(idx.siblingAtColumn(0))
        if self.model.isDir(idx):
            self.go(path)
        elif kind_of(path) != "other":
            self.view_media(path)
        elif self._pdf_viewer_ok(path):
            self.view_pdf(path)
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def open_selected(self) -> None:
        paths = self.selected_paths()
        if len(paths) == 1 and os.path.isdir(paths[0]):
            self.go(paths[0])
            return
        media = [p for p in paths if kind_of(p) != "other"]
        if media:
            # Several picked: the viewer goes through those; one: through the whole listing from it.
            self.view_media(media[0], media if len(media) > 1 else None)
        for p in paths:
            if p not in media and not os.path.isdir(p):
                if self._pdf_viewer_ok(p):
                    self.view_pdf(p)
                else:
                    QDesktopServices.openUrl(QUrl.fromLocalFile(p))

    def open_external(self) -> None:
        """Open With the Mac's app for it (Preview, QuickTime Player) — the old double-click."""
        for p in self.selected_paths():
            QDesktopServices.openUrl(QUrl.fromLocalFile(p))

    def listing_paths(self) -> list[str]:
        """The files shown, in the order shown (folders left out)."""
        root = self.grid.rootIndex() if self._is_fs_listing() else QModelIndex()
        out = []
        for r in range(self.model.rowCount(root)):
            idx = self.model.index(r, 0, root)
            if not self.model.isDir(idx):
                out.append(self.model.filePath(idx))
        return out

    def _is_fs_listing(self) -> bool:
        return not self.is_virtual

    def view_media(self, path: str, among: list[str] | None = None, review=None, triage=None):
        """The viewer (media_viewer.py — the iPhone's), on `path`, through `among` or the listing's photos and
        videos in the order shown. `review` (a `media_viewer.Review`): the items are results not saved yet — the
        viewer gets Save and Discard. `triage` (a `media_viewer.Triage`): it's a Clean Up — Delete / Keep /
        Favorite under the picture. Returns the viewer."""
        import frame_export
        import media_viewer
        items = among or [p for p in self.listing_paths() if kind_of(p) != "other"]
        if path not in items:
            items = [path] + items

        def poster(p: str) -> QImage | None:
            try:
                pm = THUMBS.get(p, os.stat(p).st_mtime) if THUMBS is not None else None
            except OSError:
                pm = None
            return pm.toImage() if pm is not None else None

        hooks = media_viewer.Hooks(
            trash=self._viewer_trash, tags_of=lambda p: tag_store().tags(p, fresh=False),
            edit_tags=lambda p: TagDialog(QApplication.activeWindow() or self.window(), [p], describe_items([p])).open(),
            reveal=self._reveal_from_viewer, export_frames=lambda p: self.export_frames([p]),
            save_frame=frame_export.save_frame, labels_of=lambda p: tag_store().labels(p, fresh=False),
            set_label=lambda p, label, on: self.set_label([p], label, on), remove_objects=self.remove_objects,
            reframe=self.reframe,
            set_to_delete=lambda p, on: self.set_to_delete([p], on, quiet=True),
            set_tag=lambda p, tag, on: self.set_tag([p], tag, on),
            age_of=self._age_of, age=age_of_file,
            set_cover=self.cover_from_viewer, gif_cover=self.gif_cover, clip_video=self.clip_video,
            edit_photo=self.edit_photo,
            video_cover=self.video_cover_from_viewer, has_video_cover=self.has_video_cover,
            edit_with_ai=self.ai_edit, shown=self._follow_viewer, live_motion=live_motion_of,
            review=review, triage=triage, extra={"frame_note": frame_export.engine_note})
        # Opens over Photo Browser for Mac's window, as tall as its display, and takes each item's shape within that.
        viewer = media_viewer.MediaViewer(items, items.index(path), hooks, poster, None, box=self.window().geometry())
        viewer.removed.connect(lambda _paths: self.refresh_results())
        _VIEWERS.append(viewer)
        viewer.destroyed.connect(lambda _=None, v=viewer: _VIEWERS.remove(v) if v in _VIEWERS else None)
        viewer.show()
        viewer.raise_()
        viewer.activateWindow()
        return viewer

    def make_book(self, paths: list[str]) -> None:
        """Make Book PDF… (book_window.py → bookify.py): each text file typeset like a printed book, the PDF put
        beside it the drive-safe way with its tags, opened in the PDF viewer from there."""
        import book_window
        import simpcity

        def carry(pairs: list[tuple[str, str]]) -> None:
            try:
                tag_store().carry(pairs)
                tags_changed()
            except OSError:
                pass

        def replace(tmp: str, book: str) -> None:
            """The book set again (with its pictures) over the one made a moment ago: whole before it takes the
            name (straight in on exFAT), the tags it carries kept."""
            if spare_folders.on_exfat(book):
                with open(tmp, "rb") as src, open(book, "r+b") as dst:
                    shutil.copyfileobj(src, dst)
                    dst.truncate()
                return
            part = os.path.join(os.path.dirname(book), f".{os.path.basename(book)}.part")
            shutil.copyfile(tmp, part)
            with open(part, "rb+") as f:
                os.fsync(f.fileno())
            batch_crop.copy_xattrs(book, part)
            os.replace(part, book)

        hooks = book_window.BookHooks(
            place=lambda tmp, folder, name: str(simpcity.place(tmp, folder, name)), replace=replace, carry_tags=carry,
            reveal=self._reveal_from_viewer,
            open_pdf=lambda p: self.view_pdf(p) if self._pdf_viewer_ok(p) else
            QDesktopServices.openUrl(QUrl.fromLocalFile(p)),
            made=lambda _paths: self.refresh_results())
        win = book_window.BookWindow(paths, hooks, self.window())
        _VIEWERS.append(win)
        win.destroyed.connect(lambda _=None, w=win: _VIEWERS.remove(w) if w in _VIEWERS else None)
        win.show()

    @staticmethod
    def _pdf_viewer_ok(path: str) -> bool:
        if not path.lower().endswith(".pdf"):
            return False
        import pdf_viewer
        return pdf_viewer.available()

    def view_pdf(self, path: str) -> None:
        """The PDF viewer (pdf_viewer.py), with its Optimize for Mac / for iPhone: the new PDF is put
        beside the original the drive-safe way, with the original's tags."""
        import pdf_viewer
        import simpcity

        def carry(pairs: list[tuple[str, str]]) -> None:
            try:
                tag_store().carry(pairs)
                tags_changed()
            except OSError:
                pass

        def send(files: list[str], note) -> None:
            def work() -> None:
                airdrop.send([Path(f) for f in files], log=note)
            threading.Thread(target=work, daemon=True).start()

        hooks = pdf_viewer.PdfHooks(
            place=lambda tmp, folder, name: str(simpcity.place(tmp, folder, name)), carry_tags=carry,
            reveal=self._reveal_from_viewer, airdrop=send if IS_MAC else None,
            made=lambda _p: self.refresh_results())
        viewer = pdf_viewer.PdfViewer(path, hooks, None, box=self.window().geometry())
        _VIEWERS.append(viewer)
        viewer.destroyed.connect(lambda _=None, v=viewer: _VIEWERS.remove(v) if v in _VIEWERS else None)
        viewer.show()
        viewer.raise_()
        viewer.activateWindow()

    def _follow_viewer(self, path: str) -> None:
        """The viewer moved to `path` (← → there): the highlight here moves with it — when that file is in the
        listing on show — so closing the viewer leaves the last file looked at selected, in view. A pane that has
        gone somewhere else meanwhile is left as it is."""
        if not self.is_virtual and os.path.dirname(path.rstrip(os.sep)) != self.location:
            return                                           # (the folder model knows every path: only this folder's)
        try:
            idx = self.index_for(path)
        except Exception:  # noqa: BLE001
            return
        if not idx.isValid():
            return
        sel = self.grid.selectionModel()
        if sel.currentIndex() == idx and sel.isSelected(idx) and len(sel.selectedRows()) <= 1:
            return
        sel.setCurrentIndex(idx, sel.SelectionFlag.ClearAndSelect | sel.SelectionFlag.Rows)
        self.view().scrollTo(idx)

    def _reveal_from_viewer(self, path: str) -> None:
        self.window().raise_()
        self.window().activateWindow()
        self.reveal(path)

    @staticmethod
    def _said_about(paths: list[str]) -> dict[str, tuple[list[str], list[str]]]:
        """The tags and labels of these items — and of everything inside the folders among them — as they are
        now: {path: (tags, labels)}. Taken before a move to the Trash, which forgets them, so Undo can give
        them back."""
        store = tag_store()
        out: dict[str, tuple[list[str], list[str]]] = {}
        for p in paths:
            inside = [p]
            if os.path.isdir(p):
                try:
                    table = store.table_for(p)
                    inside += [table.path(k) for k in table.keys_under(p)]
                except Exception:  # noqa: BLE001 — a drive with no tag file: nothing to remember
                    pass
            for q in inside:
                try:
                    tags, labels = store.tags(q, fresh=False), store.labels(q, fresh=False)
                except Exception:  # noqa: BLE001
                    continue
                if tags or labels:
                    out[q] = (list(tags), list(labels))
        return out

    def _trashed(self, moved: list[tuple[str, str]], said: dict[str, tuple[list[str], list[str]]],
                 line: str | None = None, title: str | None = None, also=None) -> None:
        """Items just went to the Trash: says so, with Undo (Edit ▸ Undo, ⌘Z) putting them back where they
        were — with the tags, Favorites and To AI they had. `line` / `title`: said instead (the move was part of
        something larger); `also(back)`: the rest of that something, taken back with it."""
        n = len(moved)
        line = line or f"Moved {n:,} item{'s' if n != 1 else ''} to the Trash."
        known = [(orig, there) for orig, there in moved if there]
        if not known:
            self._airdrop_noted(line)
            return

        def undo() -> str:
            back, taken, gone = [], 0, 0
            for orig, there in known:
                if os.path.lexists(orig):
                    taken += 1                             # something else has that name now: left in the Trash
                    continue
                if not os.path.lexists(there):
                    gone += 1                              # emptied, or put back by hand already
                    continue
                try:
                    os.rename(there, orig)
                except OSError:
                    try:
                        shutil.move(there, orig)
                    except OSError:
                        gone += 1
                        continue
                back.append(orig)
            store = tag_store()
            try:
                for q, (tags, labels) in said.items():
                    if any(q == b or q.startswith(b.rstrip(os.sep) + os.sep) for b in back):
                        if tags:
                            store.add([q], tags)
                        for label in labels:
                            store.set_label([q], label, True)
            except OSError:
                pass
            tags_changed()
            search_query.NAMES.forget()
            sizer().clear()
            self.refresh_results()
            m = len(back)
            said_back = f"Put {m:,} item{'s' if m != 1 else ''} back." if m else "Nothing could be put back."
            if taken:
                said_back += f" {taken:,} stayed in the Trash: something else has that name now."
            if gone:
                said_back += f" {gone:,} {'is' if gone == 1 else 'are'}n't in the Trash any more."
            if also is not None:
                also(back)
                tags_changed()
            return said_back

        self._undoable(title or ("Move to Trash" if n == 1 else f"Move to Trash of {n:,} Items"), undo, line)

    def _viewer_trash(self, paths: list[str]) -> bool:
        """The viewer's Move to Trash: asked first (over the viewer), as from the listing."""
        box = QMessageBox(QApplication.activeWindow() or self.window())
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Move to Trash")
        box.setText(f"Move “{os.path.basename(paths[0])}” to the Trash?" if len(paths) == 1
                    else f"Move these {len(paths)} items to the Trash?")
        box.setInformativeText("It can be put back from the Trash.")
        go = box.addButton("Move to Trash", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(go)
        box.exec()
        if box.clickedButton() is not go:
            return False
        return bool(self._trash_now(paths))

    def _trash_now(self, paths: list[str], line: str | None = None, title: str | None = None, also=None) -> list[str]:
        """To the Trash, already agreed to (the viewer's question, Clean Up's finish screen): each with its Live
        Photo movie, said in a toast with Undo, tags and labels kept for the put-back. Returns the ones that went.
        `line`, `title`, `also`: see `_trashed`."""
        paths = with_live_movies(paths)                   # a Live Photo's movie goes with its photo
        said = self._said_about(paths)
        went = [(p, MainWindow.trash_to(Path(p))) for p in paths]
        moved = [p for p, there in went if there is not None]
        try:
            _people_do(lambda store: store.forget_files(moved))
            if moved and tag_store().forget(moved):
                tags_changed()
        except OSError:
            pass
        sizer().clear()
        self.refresh_results()
        if moved:
            self._trashed([(p, there or "") for p, there in went if there is not None], said, line, title, also)
        return moved

    # -- Not Her (refusals.py): a photo out of a person's folder, and remembered
    def person_of(self, paths: list[str]):
        """The person whose folder every one of these files is in (refusals.Person) — None when they aren't all
        files in one person's folder."""
        import refusals
        if not paths or not all(os.path.isfile(p) for p in paths):
            return None
        found = None
        for folder in {os.path.dirname(os.path.abspath(p)) for p in paths}:
            person = refusals.person_for(folder) or refusals.person_for(folder, tag_store().names())
            if person is None or (found is not None and person.who != found.who):
                return None
            found = person
        return found

    @staticmethod
    def _person_of_folder(folder: str):
        import refusals
        return refusals.person_for(folder) or refusals.person_for(folder, tag_store().names())

    def not_her(self, paths: list[str], ask: bool = True) -> list[str]:
        """Not <Name> — Remove and Remember: these photos are in a folder named for someone and aren't that
        person. They go to the Trash, her tag comes off them and off every copy of them that carries it (a copy in
        another folder of hers goes to the Trash as well), and the pictures are remembered as not her
        (refusals.py) — Identify Players, Find Jersey Number and the Nebraska downloader won't bring them back.
        One undo puts all of it back. Returns the ones that went."""
        import refusals
        paths = list(dict.fromkeys(os.path.abspath(p) for p in paths))
        person = self.person_of(paths)
        if person is None:
            return []
        store = refusals.store_for(person.folder)
        ts = tag_store()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            found = {p: e for p, e in ((p, refusals.entry_of(p, store.base)) for p in paths) if e is not None}
            her_tags = [t for t in ts.names() if person.has_tag(t)]
            tagged = list(dict.fromkeys(q for t in her_tags for q in ts.files_with(t)))
            same = refusals.copies(found.values(), tagged, but=paths)
        finally:
            QApplication.restoreOverrideCursor()
        if not found:
            return []
        hers_too = [q for q in same if (refusals.person_for(q) or refusals.person_for(q, her_tags)) is not None
                    and (refusals.person_for(q) or refusals.person_for(q, her_tags)).who == person.who]
        elsewhere = [q for q in same if q not in hers_too]
        n = len(found)
        if ask:
            box = QMessageBox(QApplication.activeWindow() or self.window())
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle(f"Not {person.label}")
            box.setText(f"Remove “{os.path.basename(paths[0])}” from {person.label}?" if n == 1
                        else f"Remove these {n:,} photos from {person.label}?")
            more = ""
            if elsewhere:
                more += f" and off {len(elsewhere):,} cop{'ies' if len(elsewhere) != 1 else 'y'} in other folders"
            if hers_too:
                more += (f"; {len(hers_too):,} cop{'ies' if len(hers_too) != 1 else 'y'} in another folder of hers "
                         f"go{'es' if len(hers_too) == 1 else ''} to the Trash too")
            tag_said = " / ".join(f"“{t}”" for t in her_tags) or "her tag"
            box.setInformativeText(
                f"{'It goes' if n == 1 else 'They go'} to the Trash (and can be put back). The tag {tag_said} comes "
                f"off {'it' if n == 1 else 'them'}{more}, and {'it is' if n == 1 else 'they are'} remembered as not "
                f"{person.first}: identifying players or jersey numbers, and downloading, won't bring "
                f"{'it' if n == 1 else 'them'} back as hers.")
            go = box.addButton("Remove and Remember", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.setDefaultButton(go)
            box.exec()
            if box.clickedButton() is not go:
                return []
        try:
            store.add(person, found.values())
        except OSError as e:
            QMessageBox.warning(self.window(), f"Not {person.label}", f"Couldn't keep the note on the drive: {e}")
            return []
        going = list(found) + hers_too
        off: dict[str, list[str]] = {}                     # her tag → what it came off (for the way back)
        for q in going + elsewhere:
            for t in ts.tags(q, fresh=False):
                if person.has_tag(t):
                    off.setdefault(t, []).append(q)
        try:
            for t, qs in off.items():
                ts.remove(qs, [t])
        except OSError:
            pass
        if person.slug:                                    # what her face was taught from these is forgotten
            try:
                import players
                players.Learnt.drop(person.slug, going + elsewhere)
            except Exception:  # noqa: BLE001
                pass
        record, keys = None, []
        try:                                               # the downloader: taken out on purpose, not to be fetched again
            import nebraska_volleyball as nv
            coll = next((c for c in nv.COLLECTIONS.values()                 # the collection her folder is in
                         if c.folder in Path(person.folder).parts), nv.NEBRASKA)
            home = nv.home(person.folder, name=coll.folder)
            if home and os.path.isfile(os.path.join(home, coll.record)):
                record = nv.Record(home, coll.record)
                keys = record.keys_named({os.path.basename(q) for q in going if q.startswith(home.rstrip(os.sep) + os.sep)})
                if record.set_removed(keys):
                    record.save()
        except Exception:  # noqa: BLE001
            record, keys = None, []
        tags_changed()

        def also(_back: list[str]) -> None:                # with the photos back from the Trash: the rest, undone
            try:
                store.allow(person.who, [e.key for e in found.values()])
                for t, qs in off.items():
                    ts.add([q for q in qs if os.path.exists(q)], [t])
                if record is not None and keys and record.set_removed(keys, False):
                    record.save()
            except OSError:
                pass
        line = (f"Removed {n:,} photo{'s' if n != 1 else ''} from {person.label} — remembered as not {person.first}."
                + (f" Her tag came off {len(elsewhere):,} cop{'ies' if len(elsewhere) != 1 else 'y'} elsewhere."
                   if elsewhere else ""))
        went = self._trash_now(going, line, f"Not {person.label}" if n == 1 else f"Not {person.label} ({n:,} Photos)",
                               also)
        if not went:                                       # nothing could be moved: the note alone would mislead
            also([])
            tags_changed()
        return went

    # -- Clean Up (cleanup.py, cleanup_window.py): the iPhone's Randomized Clean Up
    def clean_up(self, folder: str | None = None) -> None:
        """Randomized Clean Up…: the folder's photos and videos one at a time, in shuffled order, each answered
        Delete, Keep or Favorite in the viewer — and nothing deleted until the finish screen's one press."""
        import cleanup_window
        folder = folder or (self.location if not self.is_virtual else "")
        if not folder or not os.path.isdir(folder):
            return
        for run in list(_CLEANUPS):                        # one at a time per folder: bring that one forward
            if run.folder == folder and run.alive and run.viewer is not None:
                try:
                    run.viewer.raise_()
                    run.viewer.activateWindow()
                    return
                except RuntimeError:
                    pass

        def thumb(p: str) -> QPixmap | None:
            try:
                return THUMBS.get(p, os.stat(p).st_mtime) if THUMBS is not None else None
            except OSError:
                return None

        def favorite(p: str, on: bool) -> None:           # (quietly: Clean Up has its own Undo and its own count)
            tag_store().set_label([p], "favorite", on)
            tags_changed()

        def skip(p: str) -> bool:                          # a Live Photo's movie is its photo's, not an item
            if os.path.splitext(p)[1].lower() not in (".mov", ".mp4"):
                return False
            stem = os.path.splitext(p)[0]
            for ext in (".heic", ".HEIC", ".jpg", ".JPG", ".jpeg", ".JPEG", ".png", ".PNG"):
                if os.path.isfile(stem + ext):
                    return live_motion_of(stem + ext) == p
            return False

        hooks = cleanup_window.CleanupHooks(
            is_media=lambda p: kind_of(p) != "other",
            view=lambda items, start, tri: self.view_media(start, among=items, triage=tri),
            trash=self._trash_now, is_favorite=lambda p: "favorite" in labels_of(p), set_favorite=favorite,
            thumb=thumb, thumbs_ready=THUMBS.ready if THUMBS is not None else None, skip=skip,
            note=self._airdrop_noted, parent=self.window(),
            person=self._person_of_folder, not_her=lambda paths: self.not_her(paths, ask=False))
        run = cleanup_window.CleanupRun(folder, hooks)
        _CLEANUPS.append(run)
        run.ended.connect(lambda r=run: _CLEANUPS.remove(r) if r in _CLEANUPS else None)
        run.start()

    def export_frames(self, videos: list[str]) -> None:
        """Export All Frames… (frame_export.py — the iPhone's): one video or several, each into a folder
        beside it."""
        import frame_export
        win = frame_export.FramesWindow(videos, self.window(), on_done=lambda _folders: self.refresh_results(),
                                        warm=THUMBS.warm if THUMBS is not None else None,
                                        warm_left=THUMBS.warm_left if THUMBS is not None else None)
        _VIEWERS.append(win)
        win.destroyed.connect(lambda _=None, w=win: _VIEWERS.remove(w) if w in _VIEWERS else None)
        win.show()

    def cache_thumbnails(self, folder: str | None = None) -> None:
        """Cache All Thumbnails… (View menu — the iPhone's command) / right-click a folder ▸ Cache Thumbnails
        Here…: every photo and video's thumbnail made ahead and kept on the Mac, so folders open with their
        pictures ready (thumb_cache_window.py). Without a folder it's the whole drive the pane is on — or, on
        the Mac's own disk, the folder on show (never the whole Mac)."""
        if THUMBS is None:
            return
        if folder is None:
            here = self.location if self.location and not self.is_virtual and os.path.isdir(self.location) else ""
            if not here:
                self.note("Open a folder first — its drive's thumbnails are cached from there.")
                return
            root = str(engine.volume_root(Path(here)))
            folder = here if root == os.sep else root
        if not os.path.isdir(folder):
            return
        name = os.path.basename(folder.rstrip(os.sep)) or folder
        whole = str(engine.volume_root(Path(folder))) == folder.rstrip(os.sep) and folder != os.sep
        for w in _VIEWERS:                                 # one run at a time: the one under way comes forward
            if isinstance(w, thumb_cache_window.ThumbCacheWindow) and w.running:
                w.raise_()
                w.activateWindow()
                self.note("Thumbnails are already being cached — one run at a time.")
                return
        win = thumb_cache_window.ThumbCacheWindow(
            THUMBS, [folder], f"“{name}”" + (" — the whole drive" if whole else " and the folders inside it"),
            is_media=lambda p: kind_of(p) in ("image", "video"), key_of=thumb_key,
            cached=lambda key: thumb_file(key).is_file(), where="Application Support ▸ Thumbnails" if IS_MAC else "",
            parent=self.window())
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

        def done(made: int, have: int, failed: int) -> None:
            if made:
                self.note(f"{made:,} thumbnail{'s' if made != 1 else ''} cached for “{name}”.")
                self.grid.viewport().update()
        win.finished.connect(done)
        _VIEWERS.append(win)
        win.destroyed.connect(lambda _=None, w=win: _VIEWERS.remove(w) if w in _VIEWERS else None)
        win.show()

    def find_jersey(self, folder: str) -> None:
        """Find Jersey Number… (jersey_window.py): the photos in `folder` of someone wearing a number — from the
        captions, the names the captions give it, and the number read in the pictures — each with a confidence;
        the unsure ones checked by the person; Tag puts the number on them as a tag ("27", shown #27)."""
        import jersey_window
        for w in _VIEWERS:
            if isinstance(w, jersey_window.JerseyWindow) and w.folder == folder:
                w.raise_()
                w.activateWindow()
                return
        hooks = jersey_window.JerseyHooks(
            tag=lambda paths, number: self.set_tag(paths, number, True),
            view=lambda paths, start: self.view_media(start, among=paths))
        win = jersey_window.JerseyWindow(folder, hooks, self.window())
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        _VIEWERS.append(win)
        win.destroyed.connect(lambda _=None, w=win: _VIEWERS.remove(w) if w in _VIEWERS else None)
        win.show()

    def find_players(self, folder: str) -> None:
        """Identify Players… (players_window.py): who on the team's roster is in each photo of `folder` — from the
        captions, each face against the roster's photos and the album's own captioned ones, and the numbers on the
        jerseys — with a confidence; the unsure ones checked by the person; Tag puts each player's name on hers."""
        import players_window
        for w in _VIEWERS:
            if isinstance(w, players_window.PlayersWindow) and w.folder == folder:
                w.raise_()
                w.activateWindow()
                return
        hooks = players_window.PlayersHooks(tag_many=self.set_tags_many, retag=self.retag,
                                            carries=lambda p, tag: any(t.casefold() == tag.casefold()
                                                                       for t in tag_store().tags(p, fresh=False)),
                                            view=lambda paths, start: self.view_media(start, among=paths))
        win = players_window.PlayersWindow(folder, hooks, self.window())
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        _VIEWERS.append(win)
        win.destroyed.connect(lambda _=None, w=win: _VIEWERS.remove(w) if w in _VIEWERS else None)
        win.show()

    def identify_outfits(self, folder: str) -> None:
        """Identify Outfits… (outfits_window.py): which photos and videos under `folder` show Taylor Swift's Lover,
        Midnights or Reputation bodysuits — read from the pictures (clothes, never a face), each with a confidence;
        the person says Yes or No; Tag puts the outfit's tags on (one undo)."""
        import outfits_window
        for w in _VIEWERS:
            if isinstance(w, outfits_window.OutfitsWindow) and w.folder == folder:
                w.raise_()
                w.activateWindow()
                return
        hooks = outfits_window.OutfitHooks(
            retag=lambda add, remove: self.retag(add, remove, whose="outfit"),
            carries=lambda p, tag: any(t.casefold() == tag.casefold() for t in tag_store().tags(p, fresh=False)),
            view=lambda paths, start: self.view_media(start, among=paths), taken=taken_of,
            tagged_under=lambda where: tag_store().under(where))
        win = outfits_window.OutfitsWindow(folder, hooks, self.window())
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        _VIEWERS.append(win)
        win.destroyed.connect(lambda _=None, w=win: _VIEWERS.remove(w) if w in _VIEWERS else None)
        win.show()

    def find_duplicates(self, folder: str | list[str]) -> None:
        """Find Duplicates… (duplicates_window.py — the iPhone's): likely copies in `folder` — or in several
        folders looked at as one — ticked and moved to the Trash from there."""
        import duplicates_window

        def thumb(p: str) -> QPixmap | None:
            try:
                return THUMBS.get(p, os.stat(p).st_mtime) if THUMBS is not None else None
            except OSError:
                return None

        def trash(paths: list[str]) -> list[str]:
            moved = [p for p in paths if MainWindow.trash_item(Path(p))]
            _people_do(lambda store: store.forget_files(moved))
            try:
                if moved and tag_store().forget(moved):
                    tags_changed()
            except OSError:
                pass
            sizer().clear()
            return moved

        def view(paths: list[str], start: str) -> None:
            self.view_media(start, among=paths)
            viewer = _VIEWERS[-1] if _VIEWERS else None
            if viewer is not None and hasattr(viewer, "removed"):
                viewer.removed.connect(lambda gone: [w.remove_paths(gone) for w in list(_VIEWERS)
                                                     if isinstance(w, duplicates_window.DuplicatesWindow)])

        def inherit(keep: str, going: list[str]) -> None:
            store = tag_store()
            pairs = [(p, keep) for p in going]
            if store.carry(pairs) + store.carry_labels(pairs):
                tags_changed()

        hooks = duplicates_window.DupHooks(
            thumb=thumb, thumbs_ready=THUMBS.ready if THUMBS is not None else None, trash=trash,
            tags_of=lambda p: tag_store().tags(p, fresh=False), view=view, reveal=self._reveal_from_viewer,
            changed=self.refresh_results, inherit=inherit,
            hide=lambda paths: self.set_app_hidden(paths, True, quiet=True))
        win = duplicates_window.DuplicatesWindow(folder, hooks, THEME, self.window())
        _VIEWERS.append(win)
        win.destroyed.connect(lambda _=None, w=win: _VIEWERS.remove(w) if w in _VIEWERS else None)
        win.show()

    def find_duplicate_pngs(self, folder: str | list[str]) -> None:
        """Find Duplicate PNGs… (png_duplicates_window.py — the iPhone's Compare PNGs, one way round): the PNGs
        in `folder` that it also has as a JPEG, HEIC or RAW photo; the confirmed ones are moved into a
        "Duplicate PNGs" folder beside them, with their tags, and Undo puts them back."""
        import png_duplicates
        import png_duplicates_window
        import rename_tools

        def thumb(p: str) -> QPixmap | None:
            try:
                return THUMBS.get(p, os.stat(p).st_mtime) if THUMBS is not None else None
            except OSError:
                return None

        def follow(pairs: list[tuple[str, str]]) -> None:
            self._names_changed(rename_tools.Result([rename_tools.Rename(a, b, False, b) for a, b in pairs], [], []))
            sizer().clear()
            self.refresh_results()

        def set_aside(pngs: list[str]):
            moved = png_duplicates.set_aside(pngs, tag_store())
            if not moved.done:
                return moved
            follow(moved.done)
            n = len(moved.done)

            def undo() -> str:
                back = png_duplicates.put_back(moved, tag_store())
                follow(back.done)
                k = len(back.done)
                return (f"Put {k:,} PNG{'s' if k != 1 else ''} back." if k else "The PNGs couldn't be put back.") + \
                    (f" {len(back.failed):,} stayed in {png_duplicates.FOLDER}." if back.failed and k else "")
            self._undoable(f"Move {n:,} PNG{'s' if n != 1 else ''} to {png_duplicates.FOLDER}", undo,
                           f"Moved {n:,} PNG{'s' if n != 1 else ''} to {png_duplicates.FOLDER}.")
            return moved

        hooks = png_duplicates_window.PngHooks(
            thumb=thumb, set_aside=set_aside, thumbs_ready=THUMBS.ready if THUMBS is not None else None,
            view=lambda paths, start: self.view_media(start, among=paths), reveal=self._reveal_from_viewer,
            hide=lambda paths: self.set_app_hidden(paths, True, quiet=True))
        win = png_duplicates_window.PngDuplicatesWindow(folder, hooks, self.window())
        _VIEWERS.append(win)
        win.destroyed.connect(lambda _=None, w=win: _VIEWERS.remove(w) if w in _VIEWERS else None)
        win.show()

    def find_ios_errors(self, folder: str) -> None:
        """Find iOS Errors… (ios_errors_window.py): the photos under `folder` that are only iOS's stand-in ("iOS
        cannot supply the full resolution image" on a black band), moved into an "iOS Errors" folder once agreed,
        with their tags; Undo puts them back."""
        import ios_errors
        import ios_errors_window
        import rename_tools

        def thumb(p: str) -> QPixmap | None:
            try:
                return THUMBS.get(p, os.stat(p).st_mtime) if THUMBS is not None else None
            except OSError:
                return None

        def follow(pairs: list[tuple[str, str]]) -> None:
            self._names_changed(rename_tools.Result([rename_tools.Rename(a, b, False, b) for a, b in pairs], [], []))
            sizer().clear()
            self.refresh_results()

        def set_aside(paths: list[str], each: bool):
            moved = ios_errors.set_aside(paths, folder, each, tag_store())
            if not moved.done:
                return moved
            follow(moved.done)
            n = len(moved.done)

            def undo() -> str:
                back = ios_errors.put_back(moved, tag_store())
                follow(back.done)
                k = len(back.done)
                return (f"Put {k:,} photo{'s' if k != 1 else ''} back." if k else "The photos couldn't be put back.") + \
                    (f" {len(back.failed):,} stayed in {ios_errors.FOLDER}." if back.failed and k else "")
            self._undoable(f"Move {n:,} Photo{'s' if n != 1 else ''} to {ios_errors.FOLDER}", undo,
                           f"Moved {n:,} photo{'s' if n != 1 else ''} to {ios_errors.FOLDER}.")
            return moved

        hooks = ios_errors_window.IosHooks(
            thumb=thumb, set_aside=set_aside, thumbs_ready=THUMBS.ready if THUMBS is not None else None,
            view=lambda paths, start: self.view_media(start, among=paths))
        win = ios_errors_window.IosErrorsWindow(folder, hooks, self.window())
        _VIEWERS.append(win)
        win.destroyed.connect(lambda _=None, w=win: _VIEWERS.remove(w) if w in _VIEWERS else None)
        win.show()

    def merge_root(self) -> str:
        """Where Smart Merge looks by default: the whole drive this folder is on."""
        if self.is_virtual or not self.location or not os.path.isdir(self.location):
            return ""
        try:
            return str(engine.volume_root(Path(self.location)))
        except Exception:  # noqa: BLE001 — no drive to speak of: this folder
            return self.location

    def content_merge(self, folder: str | None = None) -> None:
        """Smart Merge… (content_merge.py / content_merge_window.py): folders that hold the same photos and
        videos, each group merged into one of them — the person's choice, the recommended one ticked. Moves go
        through rename_tools (tags, labels, covers and the iPhone's journal follow); copies the destination
        already has pass their tags and labels on and go to the Trash with the folders left empty; one Undo for
        all of it."""
        import content_merge_window
        import rename_tools
        root = folder or self.merge_root()
        if not root or not os.path.isdir(root):
            self.note("Open a folder on the drive first.")
            return

        def thumb(p: str) -> QPixmap | None:
            try:
                return THUMBS.get(p, os.stat(p).st_mtime) if THUMBS is not None else None
            except OSError:
                return None

        def merge(plans) -> str:
            store = tag_store()
            plan = [rename_tools.Rename(a, b, False, b) for p in plans for a, b in p.moves]
            result = rename_tools.apply(plan, store) if plan else rename_tools.Result([], [], [])
            if result.done:
                self._names_changed(result)
            moved = [(r.old, r.new) for r in result.done]
            not_moved = {r.old for r, _why in result.failed}
            pairs, trash = [], []
            junk = {".ds_store", "thumbs.db", "desktop.ini", "icon\r"}
            for p in plans:
                if not p.trash_same:
                    continue
                same = [(a, b) for a, b in p.same if os.path.exists(b)]
                pairs += same
                going = {a for a, _b in same}
                for d in p.emptied:
                    try:
                        left = [n for n in os.listdir(d) if n.lower() not in junk and not n.startswith("._")
                                and os.path.join(d, n) not in going]
                    except OSError:
                        continue
                    if not left and not any(a.startswith(d.rstrip(os.sep) + os.sep) for a in not_moved):
                        trash.append(d)                        # the folder, with its copies in it: Undo puts it back whole
                gone = [d.rstrip(os.sep) + os.sep for d in trash]
                trash += [a for a, _b in same if not any(a.startswith(g) for g in gone)]
            if pairs:
                try:
                    if store.carry(pairs) + store.carry_labels(pairs):    # a copy's tags and labels stay with the one kept
                        tags_changed()
                except OSError:
                    pass
            sizer().clear()
            self.refresh_results()
            n_moved, n_groups = len(moved), len(plans)
            line = (f"Merged {n_groups} group{'s' if n_groups != 1 else ''}: moved {n_moved:,} file"
                    f"{'s' if n_moved != 1 else ''}")

            def undo_moves(_back=None) -> str:
                back = rename_tools.apply([rename_tools.Rename(b, a, False, a) for a, b in reversed(moved)
                                           if os.path.exists(b) and not os.path.lexists(a)], tag_store())
                if back.done:
                    self._names_changed(back)
                sizer().clear()
                self.refresh_results()
                return f"Moved {len(back.done):,} file{'s' if len(back.done) != 1 else ''} back."
            went = self._trash_now(trash, line=f"{line}, {len(trash):,} item{'s' if len(trash) != 1 else ''} to "
                                   "the Trash.", title="Smart Merge", also=undo_moves) if trash else []
            if trash:
                line += f", {len(went):,} to the Trash"
                if len(went) < len(trash):
                    line += f" ({len(trash) - len(went):,} couldn't go to the Trash and were left where they are)"
            if moved and not went:                       # the Trash step didn't happen: the moves still get their Undo
                self._undoable("Smart Merge", undo_moves, line + ".")
            if result.failed:
                line += f"; {len(result.failed):,} couldn't be moved ({result.failed[0][1]})"
            return line + "."

        hooks = content_merge_window.MergeHooks(
            merge=merge, thumb=thumb, thumbs_ready=THUMBS.ready if THUMBS is not None else None,
            reveal=self._reveal_from_viewer)
        win = content_merge_window.ContentMergeWindow(root, hooks, self.window())
        _VIEWERS.append(win)
        win.destroyed.connect(lambda _=None, w=win: _VIEWERS.remove(w) if w in _VIEWERS else None)
        win.show()

    # -- cloud AI (astria.py / ai_window.py — the iPhone's Edit with AI, Create with AI, Astria.ai Browser)
    def _ai_hooks(self):
        import ai_window

        def carry(pairs: list[tuple[str, str]]) -> None:
            try:
                tag_store().carry(pairs)                  # an edit's results get the photo's tags
                tags_changed()
            except OSError:
                pass

        def keep(w) -> None:
            _VIEWERS.append(w)
            w.destroyed.connect(lambda _=None, w=w: _VIEWERS.remove(w) if w in _VIEWERS else None)

        if not getattr(Pane, "_ai_recovery_hooked", False):
            Pane._ai_recovery_hooked = True
            ai_window.jobs().recovered.connect(self._airdrop_noted)
        def add_tags(paths: list[str], tags: list[str]) -> None:
            tag_store().add(paths, tags)                  # e.g. "AI" on what the Astria.ai Browser downloads
            tags_changed()
            search_query.NAMES.forget()

        def current_folder() -> str:
            return self.location if not self.is_virtual and os.path.isdir(self.location) else ""

        return ai_window.AIHooks(tags_of=lambda p: tag_store().tags(p, fresh=False), carry_tags=carry,
                                 reveal=self._reveal_from_viewer,
                                 view=lambda paths, start: self.view_media(start, among=paths) and None,
                                 review=lambda paths, start, rv: self.view_media(start, among=paths, review=rv),
                                 keep_open=keep,
                                 add_tags=add_tags, current_folder=current_folder, note=self._airdrop_noted,
                                 create=lambda settings: self.ai_create(current_folder() or str(Path.home() / "Pictures"),
                                                                        settings))

    def ai_edit(self, photo: str | list[str]) -> None:
        """Edit with AI…: one photo — or several at once: the same prompt goes to each, and the results come back
        together in one window (ai_window.BatchResultsWindow), each saved beside its own photo."""
        import ai_window
        hooks = self._ai_hooks()
        photos = [photo] if isinstance(photo, str) else list(photo)
        win = ai_window.RequestWindow("edit", photos[0] if len(photos) == 1 else photos, hooks, THEME, self.window())
        hooks.keep_open(win)
        win.show()

    def ai_create(self, folder: str, settings: dict | None = None) -> None:
        """Create with AI… — `settings` opens it filled in (an AI model's photos as references, its tune…)."""
        import ai_window
        hooks = self._ai_hooks()
        win = ai_window.RequestWindow("create", folder, hooks, THEME, self.window(), settings=settings)
        hooks.keep_open(win)
        win.show()

    # -- AI models (ai_models.py: a person, pet, object or style kept as its best photos; ai_models_window.py)
    def _model_hooks(self):
        import ai_models_window

        def folder() -> str:
            if not self.is_virtual and os.path.isdir(self.location):
                return self.location
            return str(Path.home() / "Pictures")

        return ai_models_window.ModelHooks(
            folder=folder, create_with_ai=lambda where, settings: self.ai_create(where, settings),
            view=lambda paths, start: self.view_media(start, among=paths), reveal=self._reveal_from_viewer,
            trash=lambda path: MainWindow.trash_item(Path(path)))

    # -- folder birthdays (birthday_window.py / birthdays.py — the iPhone app's Age, shared through the drive)
    def _age_of(self, path: str, taken: float | None) -> str:
        """The viewer's Info ▸ Age: "27" (and whose birthday it's counted from), or ""."""
        try:
            import birthdays
            store = birthdays.default(self.settings)
            years = store.age(path, taken)
            if years is None:
                return ""
            found = store.for_file(path)
            return f"{years}" + (f"  ·  born {time.strftime('%-d %b %Y', time.localtime(found[0]))}" if found else "")
        except Exception:  # noqa: BLE001 — an Age is a nicety
            return ""

    def folder_info(self, folder: str) -> None:
        """Right-click a folder ▸ Folder Info…: its Instagram, TikTok, Facebook, SimpCity and LinkedIn links and
        a free note (folder_info.py — kept on the drive, shared with the iPhone). Opening it fills in what the
        downloads already say."""
        import folder_info
        import folder_info_window
        store = folder_info.default(self.settings)
        name = os.path.basename(folder.rstrip("/")) or folder

        def save(where: str, values: dict) -> None:
            try:
                before = store.put(where, values)
            except OSError as e:
                QMessageBox.warning(self.window(), "Folder Info", f"Couldn't save it to the drive: {e.strerror or e}")
                return

            def undo() -> str:
                store.restore(where, before)
                return f"“{name}”'s info is as it was."
            titles = dict((k, n) for k, n, _p in folder_info.FIELDS)
            what = ", ".join(titles[k] for k in folder_info.KEYS if k in values)
            self._undoable("Folder Info", undo, f"Saved “{name}”'s info ({what}).")

        dlg = folder_info_window.FolderInfoDialog(self.window(), folder, store, save)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.open()

    def set_birthday(self, folder: str) -> None:
        """Right-click a folder ▸ Set Birthday…: its photos and videos (and those in its folders) show an Age —
        here and in the iPhone app."""
        import birthday_window
        import birthdays
        store = birthdays.default(self.settings)
        before = store.own(folder)
        name = os.path.basename(folder.rstrip("/")) or folder

        def save(where: str, born: float | None) -> None:
            if born == before:
                return
            try:
                store.set(where, born)
            except OSError as e:
                QMessageBox.warning(self.window(), "Folder Birthday", f"Couldn't save it to the drive: {e.strerror or e}")
                return
            self._birthdays_changed()

            def undo() -> str:
                store.set(where, before)
                self._birthdays_changed()
                return f"“{name}”'s birthday is as it was."
            self._undoable("Set Birthday" if born else "Remove Birthday", undo,
                           f"“{name}” has a birthday: {birthday_window.pretty(born)} — its photos show an Age." if born
                           else f"Removed “{name}”'s birthday.")

        dlg = birthday_window.BirthdayDialog(self.window(), folder, before, save)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.open()

    def _birthdays_changed(self) -> None:
        for w in list(_VIEWERS):                                   # an open viewer's Info shows the Age afresh
            if hasattr(w, "fill_info") and getattr(w, "info_btn", None) is not None and w.info_btn.isChecked():
                w.fill_info()

    def open_simpcity_threads(self) -> None:
        """File ▸ Download ▸ SimpCity Threads…: every person folder with a thread (simpcity_threads.py — the list
        shared with the iPhone through the drive, and kept on this Mac), to download from, add to or take off."""
        import simpcity_threads
        import simpcity_threads_window
        for w in _VIEWERS:
            if isinstance(w, simpcity_threads_window.ThreadsWindow):
                w.show()
                w.raise_()
                w.activateWindow()
                w.reload()
                return

        def bases() -> list[str]:
            found: list[str] = []
            for root in [str(v) for v in external_volumes()] + [self.location or ""]:
                base = simpcity_threads.drive_base(root) if root and os.path.isdir(root) else None
                if base and base not in found:
                    found.append(base)
            return found

        def show(folder: str) -> None:
            if os.path.isdir(folder):
                self.go(folder)

        def said(text: str, label: str | None, undo) -> None:
            self.note(text, label or "", (lambda: self.note(undo())) if undo else None)
        win = simpcity_threads_window.ThreadsWindow(
            self.window(), simpcity_threads.default(), bases,
            lambda folder, url: open_simpcity(folder, self.window(), thread=url), show,
            lambda: self.location if os.path.isdir(self.location or "") else os.path.expanduser("~"), said)
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        win.destroyed.connect(lambda _=None, w=win: _VIEWERS.remove(w) if w in _VIEWERS else None)
        _VIEWERS.append(win)
        win.show()

    def open_birthdays(self) -> None:
        """Go ▸ Folder Birthdays…: every folder with a birthday on the connected drives, to change or remove."""
        import birthday_window
        import birthdays
        store = birthdays.default(self.settings)

        def remove(folder: str) -> None:
            try:
                store.set(folder, None)
                self._birthdays_changed()
            except OSError as e:
                QMessageBox.warning(self.window(), "Folder Birthdays", f"Couldn't save it to the drive: {e.strerror or e}")

        def show(folder: str) -> None:
            if os.path.isdir(folder):
                self.go(folder)
        roots = lambda: [str(v) for v in external_volumes()] + ([self.location] if os.path.isdir(self.location or "") else [])   # noqa: E731
        win = birthday_window.BirthdaysWindow(self.window(), store, roots, self.set_birthday, remove, show)
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        win.show()

    def open_places(self) -> None:
        """Go ▸ Places… (places_window.py): where the photos were taken — a list by country and town, and a map."""
        import places_window
        for w in _VIEWERS:
            if isinstance(w, places_window.PlacesWindow):
                w.show()
                w.raise_()
                w.activateWindow()
                w.reload()
                return
        win = self.window()

        def show(arg: str) -> None:
            win.raise_()
            win.activateWindow()
            win._navigate(PLACE + arg)

        def scan_folder() -> str:
            ext = external_volumes()
            if ext:
                return str(ext[0])
            return self.location if not self.is_virtual and os.path.isdir(self.location) else ""
        w = places_window.PlacesWindow(places_window.PlaceHooks(
            show=show, roots=lambda: [str(v) for v in external_volumes()], scan_folder=scan_folder), THEME, win)
        self._ai_hooks().keep_open(w)
        w.show()

    def open_people(self, find_in: str | None = None) -> None:
        """Go ▸ People… (people_window.py): the faces in the photos, grouped into people — found on this Mac,
        named by the person. `find_in`: start looking in that folder straight away."""
        import people_window
        win = self.window()
        existing = next((w for w in _VIEWERS if isinstance(w, people_window.PeopleWindow)), None)
        if existing is None:
            def show(person_id: int) -> None:
                win.raise_()
                win.activateWindow()
                win._navigate(f"{PERSON}{person_id}")

            def tag(paths: list[str], name: str) -> None:
                tag_store().add(paths, [name])
                tags_changed()
                search_query.NAMES.forget()

            def folder() -> str:
                p = win.active_pane
                return p.location if not p.is_virtual and os.path.isdir(p.location) else ""
            existing = people_window.PeopleWindow(people_window.PeopleHooks(
                show=show, folder=folder, drives=lambda: [str(v) for v in external_volumes()], tag=tag,
                note=None), THEME, win)
            self._ai_hooks().keep_open(existing)
        existing.show()
        existing.raise_()
        existing.activateWindow()
        if find_in:
            QTimer.singleShot(200, lambda: existing.find_people([find_in]))

    def _people_menu(self, menu: QMenu, paths: list[str]) -> None:
        """Right-click ▸ People: who's in the photo (go to their photos), and — in a person's own collection —
        "This Is Not <name>" for the photos selected."""
        try:
            import people
            if not (people.folder() / "people.sqlite3").is_file():
                return
            store = people.shared()
            here = _person(self.location[len(PERSON):]) if self.location.startswith(PERSON) else None
            inside = store.people_in(paths[0]) if len(paths) == 1 else []
        except Exception:  # noqa: BLE001 — People is an extra: never in the way of the menu
            return
        if here is None and not inside:
            return
        sub = menu.addMenu(glyph("person", THEME.secondary, 16), "People")
        for person in inside:
            sub.addAction(f"Show {person.label}'s Photos" if person.name else "Show This Person's Photos",
                          lambda pid=person.id: self.window()._navigate(f"{PERSON}{pid}"))
        if here is not None:
            if inside:
                sub.addSeparator()
            n = len(paths)

            def not_them() -> None:
                got = store.remove_photos(paths, here.id)
                self.note(f"Took {got:,} face{'s' if got != 1 else ''} out of {here.label}'s photos — they won't be "
                          "suggested for them again." if got else f"{here.label} isn't in what's selected.")
                QTimer.singleShot(150, lambda: self.go(self.location, record=False))
            sub.addAction(f"This Is Not {here.label}" if n == 1 else f"These {n} Are Not {here.label}", not_them)
            if n == 1:
                def key() -> None:
                    face = next((f for f in store.faces_in(paths[0]) if f.person == here.id), None)
                    if face is not None:
                        store.set_key(here.id, face.id)
                        self.note(f"That's {here.label}'s key photo now.")
                sub.addAction("Make Key Photo", key)
        sub.addSeparator()
        sub.addAction("People…", self.open_people)

    def open_ai_models(self, select: str | None = None) -> None:
        """AI ▸ AI Models…: the models made so far, and pictures from them."""
        import ai_models_window
        for w in _VIEWERS:
            if isinstance(w, ai_models_window.ModelsWindow):
                w.reload(select)
                w.show()
                w.raise_()
                w.activateWindow()
                return
        win = ai_models_window.ModelsWindow(self.window(), self._model_hooks(), select)
        self._ai_hooks().keep_open(win)
        win.show()

    def make_ai_model(self, paths: list[str]) -> None:
        """Make AI Model…: the selected photos — or every photo in the selected folders — looked through, the
        best varied ones kept as a model."""
        import ai_models
        import ai_models_window

        def go(files: list[str], _folders: int) -> None:
            photos = [f for f in files if kind_of(f) == "image" and os.path.splitext(f)[1].lower() not in RAW_EXT]
            if len(photos) < ai_models.MIN_PHOTOS:
                QMessageBox.information(self, "Make AI Model", f"A model needs at least {ai_models.MIN_PHOTOS} photos; "
                                        f"{len(photos)} {'was' if len(photos) == 1 else 'were'} selected.")
                return
            dlg = ai_models_window.MakeModelDialog(self.window(), sorted(photos, key=natural_key))
            made = dlg.exec() == QDialog.DialogCode.Accepted and dlg.model is not None
            name = dlg.model.name if made else None
            dlg.deleteLater()
            if made:
                self.open_ai_models(name)
        expand_files(paths, go)

    def astria_browser(self, folder: str) -> None:
        """Astria.ai Browser… (astria_browser.py): everything the account has made — look, search, download."""
        import astria_browser
        for w in _VIEWERS:
            if isinstance(w, astria_browser.BrowserWindow):
                w.show()
                w.raise_()
                w.activateWindow()
                return
        hooks = self._ai_hooks()
        win = astria_browser.BrowserWindow(folder, hooks, THEME, self.window())
        hooks.keep_open(win)
        win.show()

    def open_taylor(self, near: str | None = None) -> None:
        """Browse taylorpictures.net… (taylor_window.py — the iPhone's gallery browser): albums download into
        the Taylor Swift folder, and what's already in it is marked. **That folder is one fixed place** —
        `Taylor Swift` at the top of the drive (`taylor.home`), whatever folder the command was run from."""
        import taylor
        import taylor_window
        folder = taylor.home(near or self.location, str(self.settings.value("taylor/root") or ""))
        if not folder:
            QMessageBox.information(self.window(), "taylorpictures.net",
                                    "Plug in the drive with your library first — albums are kept in "
                                    f"“{taylor.FOLDER_NAME}” at the top of it.")
            return
        for w in _VIEWERS:
            if isinstance(w, taylor_window.TaylorWindow) and w.root == folder:
                w.raise_()
                w.activateWindow()
                return
        self.settings.setValue("taylor/root", folder)
        def tag(paths: list[str], name: str) -> int:
            try:
                tag_store().add(paths, [name])
            except OSError as e:
                QMessageBox.warning(self.window(), "Tags", f"Couldn't save the tags: {e}")
                return 0
            tags_changed()
            return len(paths)

        hooks = taylor_window.TaylorHooks(
            view=lambda paths, start: self.view_media(start, among=paths), reveal=self._reveal_from_viewer,
            changed=lambda _folder: sizer().clear(), tag=tag)
        win = taylor_window.TaylorWindow(folder, hooks, THEME, self.window())
        _VIEWERS.append(win)
        win.destroyed.connect(lambda _=None, w=win: _VIEWERS.remove(w) if w in _VIEWERS else None)
        win.show()

    def quick_look(self) -> None:
        paths = self.selected_paths()
        if paths and IS_MAC:
            subprocess.Popen(["qlmanage", "-p", *paths], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # -- receive from iPhone (airdrop_window.py / airdrop_receive.py)
    def receive_drive(self) -> str:
        """The drive AirDrops are received onto: the one this pane is on, else the first connected one ("" when
        there's none — the Mac's own disk isn't searched for a folder)."""
        here = self.location if self.location and not self.is_virtual else ""
        if here:
            root = str(engine.volume_root(Path(here)))
            if root != "/":
                return root
        try:
            for v in sorted(Path("/Volumes").iterdir()):
                if not v.name.startswith(".") and os.path.realpath(v) != "/" and v.is_dir():
                    return str(v)
        except OSError:
            pass
        return ""

    def receive_hooks(self):
        import airdrop_receive
        import airdrop_window

        def done(res, dest: str) -> None:
            if res.of("moved") or res.of("already"):
                search_query.NAMES.forget()
                for pane in {self, getattr(self.window(), "src", self), getattr(self.window(), "dst", self)}:
                    if pane.location and not pane.is_virtual and os.path.normpath(pane.location) == os.path.normpath(dest):
                        pane.refresh()
            first = next((m.dst for m in res.moves if m.status == "moved"), "")
            self.note(airdrop_receive.summary(res, dest), "Show" if first else "",
                      (lambda: self.reveal(first)) if first else None)

        return airdrop_window.Hooks(self.receive_drive, lambda p: MainWindow.trash_item(Path(p)),
                                    lambda path: spare_folders.make_dir(path) and None, done,
                                    lambda: self.location if self.location and not self.is_virtual else "")

    def receive_from_iphone(self) -> None:
        """File ▸ Receive from iPhone… (⇧⌘I): the photos and videos AirDropped to this Mac (they land in
        Downloads), moved into the drive's "From iPhone" folder — each copy checked before its original goes."""
        import airdrop_window
        dlg = airdrop_window.ReceiveWindow(QApplication.activeWindow() or self.window(), self.settings, self.receive_hooks())
        dlg.finished.connect(lambda _r: getattr(self.window(), "airdrop_watcher", None) and self.window().airdrop_watcher.sync())
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.open()

    def airdrops_arrived(self, paths: list[str]) -> None:
        """Photos or videos were just AirDropped to this Mac: moved straight away when that's the setting,
        else offered in a toast."""
        import airdrop_receive
        import airdrop_window
        hooks = self.receive_hooks()
        dest = airdrop_window.destination(self.settings, self.receive_drive(), hooks.here())
        photos = sum(1 for p in paths if airdrop_receive.kind_of(p) == "photo")
        videos = len(paths) - photos
        what = " and ".join(b for b in (f"{photos:,} photo{'s' if photos != 1 else ''}" if photos else "",
                                        f"{videos:,} video{'s' if videos != 1 else ''}" if videos else "") if b)

        def move() -> None:
            if not dest or not os.path.isdir(dest):
                self.receive_from_iphone()
                return
            sig = airdrop_window._Signals()
            self._receiving = sig                      # kept alive until it reports
            sig.done.connect(lambda res: (hooks.done(res, dest), setattr(self, "_receiving", None)))
            airdrop_window.run_receive(paths, dest, self.settings, hooks, sig, threading.Event())

        if dest and str(self.settings.value(airdrop_window.AUTO_KEY, "false")).lower() == "true":
            self._airdrop_noted(f"{what} arrived by AirDrop — moving {'it' if len(paths) == 1 else 'them'} to "
                                f"“{os.path.basename(dest)}”…")
            move()
        else:
            name = os.path.basename(dest) if dest else airdrop_receive.FOLDER_NAME
            self.note(f"{what} arrived by AirDrop.", f"Move to “{name}”", move)

    def airdrop(self, paths: list[str]) -> None:
        """Pack the selection into .pbgallery archives (one per folder; loose files together) and open
        the Mac's AirDrop window — the Photo Browser app on the iPhone unpacks them into a drive folder
        of your choosing (see airdrop_to_iphone.py). Packing and the send run on a thread; progress and
        the outcome show on the status line."""
        if not paths:
            return
        self._airdrop_noted(f"Packing {len(paths)} item{'s' if len(paths) != 1 else ''} for AirDrop…")

        def work() -> None:
            try:
                archives = airdrop.archive_items([Path(p) for p in paths], airdrop.default_out_dir())
            except (OSError, ValueError) as e:
                self.airdrop_note.emit(f"AirDrop: {e}")
                return
            airdrop.send(archives, log=self.airdrop_note.emit)

        threading.Thread(target=work, daemon=True).start()

    def _airdrop_noted(self, line: str) -> None:
        """A transient note on the status line (an AirDrop step, a Trash result): it holds against
        the automatic refreshes for a moment, then the status comes back on its own. A line that ends in "…"
        is a step still under way and stays on the status line; anything else is a result, and is also said in
        the toast over the files, where it's seen."""
        self.status.setText(line)
        self._note_at = time.monotonic()
        QTimer.singleShot(15000, self.update_status)
        if line and not line.rstrip().endswith("…"):
            self.toast.show_message(line)

    def note(self, text: str, action_label: str = "", action=None) -> None:
        """What just happened, said where it's seen — the toast — with one thing to do about it when there is
        one ("Undo", "Show"). Also on the status line, for as long as that holds it."""
        self.status.setText(text)
        self._note_at = time.monotonic()
        self._note_text = text
        QTimer.singleShot(15000, self.update_status)
        self.toast.show_message(text, action_label, action)

    # -- what an empty view says
    # -- highlights (highlights.py): the iPhone app's bubble folders
    def bubbles_on(self) -> bool:
        return str(self.settings.value("highlights/show", "true")) != "false"

    def bubbles_in_list(self) -> bool:
        """View ▸ Highlight Folders in the List Too (off: a highlight is its bubble only, as on the iPhone)."""
        return str(self.settings.value("highlights/in_list", "false")) == "true"

    def set_bubbles_in_list(self, on: bool) -> None:
        self.settings.setValue("highlights/in_list", "true" if on else "false")
        self._highlights_changed()

    def _hide_bubbles(self) -> None:
        self.bubbles.hide()
        self.model.set_bubbled(())
        self.stack.show()

    # -- Live Photos (live_photo.py): a photo and its movie are one item
    def _load_live(self) -> None:
        """Which photos here are Live Photos — read on a thread when the folder has changed since it was last
        looked through; the listing then drops their movies and the tiles get their LIVE mark (`_live_looked`)."""
        path = self.location
        if not path or self.is_virtual or not os.path.isdir(path):
            return
        ix = live_index()
        if ix.known(path):
            return
        found = self._live_found

        def work() -> None:
            try:
                changed = ix.scan(path)
            except Exception:  # noqa: BLE001 — unread: its photos are plain photos
                changed = False
            try:
                found.emit(path, changed)
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True, name="live-photos").start()

    def _live_looked(self, path: str, changed: bool) -> None:
        if not changed:
            return
        for w in QApplication.topLevelWidgets():
            for pane in w.findChildren(Pane):
                if pane.location == path:
                    pane.model.invalidate()
                    pane.grid.viewport().update()
                    pane.list.viewport().update()
                    pane._status_soon.start()

    @staticmethod
    def live_pair(paths: list[str]) -> tuple[str, str] | None:
        """(photo, video) when exactly one photo and one video are selected — what Make Live Photo takes."""
        if len(paths) != 2 or any(os.path.isdir(p) for p in paths):
            return None
        image = next((p for p in paths if live_photo.is_image(p)), None)
        video = next((p for p in paths if kind_of(p) == "video"), None)
        return (image, video) if image and video and not live_motion_of(image) else None

    def make_live_photo(self, image: str, video: str) -> None:
        """Select a photo and a video ▸ Make Live Photo: the video becomes the photo's movie (it takes the photo's
        name; the video as it was is kept, hidden, beside it — live_photo.make). Off the window's thread: on a
        drive that can't clone, a long video is a real copy."""
        import edit_undo
        self.note(f"Making a Live Photo of “{os.path.basename(image)}”…")
        done = self._live_done

        def work() -> None:
            try:
                made = live_photo.make(image, video, write_image=lambda path, data: batch_crop.write_in_place(
                    path, data, label="Make Live Photo"))
                why = ""
            except live_photo.LiveError as e:
                made, why = None, str(e)
            except Exception as e:  # noqa: BLE001
                made, why = None, f"{type(e).__name__}: {e}"
            try:
                done.emit(made, why)
            except RuntimeError:
                pass
        threading.Thread(target=edit_undo.batched(work), daemon=True, name="live-make").start()

    def _live_finished(self, made, why: str) -> None:
        if made is None:
            QMessageBox.warning(self.window(), "Make Live Photo", why or "The Live Photo couldn't be made.")
            return
        self.live_made([made])

    def live_made(self, mades: list) -> None:
        """Live Photos were made (here, or in Find Live Photos): each video's tags and labels go to its photo, the
        folders are looked through again, and it's said — with Undo, which takes them apart again."""
        store = tag_store()
        for m in mades:
            try:
                pairs = [(m.was_video, m.image)]
                store.carry(pairs)
                store.carry_labels(pairs)
                store.forget([m.was_video])
            except OSError:
                pass
        folders = {os.path.dirname(m.image) for m in mades} | {os.path.dirname(m.was_video) for m in mades}
        self._live_refresh(folders)
        n = len(mades)
        line = (f"“{os.path.basename(mades[0].image)}” is a Live Photo now." if n == 1 else f"Made {n:,} Live Photos.") \
            + " The video as it was is kept, hidden, beside it." * (n == 1) \
            + " The videos as they were are kept, hidden, beside them." * (n != 1)

        def undo() -> str:
            back = 0
            for m in mades:
                try:
                    live_photo.separate(m.image)
                    back += 1
                except live_photo.LiveError:
                    pass
            self._live_refresh(folders)
            return f"{back:,} Live Photo{'s' if back != 1 else ''} taken apart again — the video{'s are' if back != 1 else ' is'} back."
        self._undoable("Make Live Photo" if n == 1 else f"Make {n:,} Live Photos", undo, line)

    def _live_refresh(self, folders) -> None:
        ix = live_index()
        for f in folders:
            ix.forget(f)
        search_query.NAMES.forget()
        tags_changed()
        for w in QApplication.topLevelWidgets():
            for pane in w.findChildren(Pane):
                pane._live_soon.start()
                pane.refresh_results()

    def separate_live(self, images: list[str]) -> None:
        """Separate Live Photo: the photo and its video are two items again (the video as it was comes back from
        the hidden folder — live_photo.separate)."""
        done, said, failed = 0, "", []
        for image in images:
            try:
                _back, said = live_photo.separate(image)
                done += 1
            except live_photo.LiveError as e:
                failed.append(str(e))
        self._live_refresh({os.path.dirname(i) for i in images})
        if failed and not done:
            QMessageBox.warning(self.window(), "Separate Live Photo", failed[0])
        elif done:
            self.note((said if done == 1 else f"{done:,} Live Photos taken apart — their videos are back.")
                      + (f" {len(failed):,} couldn't be." if failed else ""))

    def find_live_photos(self, folder: str) -> None:
        """Right-click a folder ▸ Find Live Photos…: its photo + video pairs that share a name, side by side, to
        tick and make into Live Photos together (live_window.py)."""
        import edit_undo
        import live_window

        def thumb(p: str) -> QPixmap | None:
            try:
                return THUMBS.get(p, os.stat(p).st_mtime) if THUMBS is not None else None
            except OSError:
                return None
        hooks = live_window.LiveHooks(
            thumb=thumb, thumbs_ready=THUMBS.ready if THUMBS is not None else None,
            write_image=lambda path, data: batch_crop.write_in_place(path, data, label="Make Live Photo"),
            batched=edit_undo.batched, made=self.live_made,
            view=lambda paths, start: self.view_media(start, among=paths))
        win = live_window.LiveFindWindow(folder, hooks, self.window())
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        _VIEWERS.append(win)
        win.destroyed.connect(lambda _=None, w=win: _VIEWERS.remove(w) if w in _VIEWERS else None)
        win.show()

    def _live_follow(self, res) -> None:
        """A Live Photo was renamed: its movie takes the new name too — it isn't listed, and the pair is by name."""
        import rename_tools
        ix = live_index()
        plan = []
        for r in res.done:
            movie = "" if r.is_dir else ix.motion(r.old)
            if not movie or not os.path.isfile(movie) or os.path.dirname(r.new) != os.path.dirname(movie):
                continue
            target = os.path.join(os.path.dirname(movie),
                                  os.path.splitext(os.path.basename(r.new))[0] + os.path.splitext(movie)[1])
            if target != movie and not os.path.lexists(target):
                plan.append((r, rename_tools.Rename(movie, target, False)))
        if not plan:
            return
        got = rename_tools.apply([x for _r, x in plan], tag_store())
        went = {x.old: x.new for x in got.done}
        for r, x in plan:
            if x.old in went:
                ix.moved(r.old, r.new, went[x.old])
                live_photo.movie_renamed(x.old, went[x.old])

    def _load_bubbles(self) -> None:
        """Which of this folder's folders are highlights — read on a thread (it looks into each for a profile's
        record, and may read the iPhone's backup), shown by `_show_bubbles`."""
        path = self.location
        if not path or self.is_virtual or not self.bubbles_on():
            self._hide_bubbles()
            return
        settings = self.settings

        def work() -> None:
            import highlights
            try:
                listing = highlights.default(settings).listing(path)
                mtimes = {}
                for b in listing.bubbles:
                    try:
                        mtimes[b.path] = int(os.stat(b.path).st_mtime)
                    except OSError:
                        pass
            except Exception:  # noqa: BLE001 — no bubbles is the worst that happens
                listing, mtimes = None, {}
            self._bubbles_found.emit(path, listing, mtimes)
        threading.Thread(target=work, daemon=True, name="highlights").start()

    def _show_bubbles(self, path: str, listing, mtimes) -> None:
        if path != self.location or self.is_virtual:
            return
        if listing is None or not (listing.bubbles or listing.reviews) or not self.bubbles_on():
            self._hide_bubbles()
            return
        same = (self.bubbles.isVisible() and self.bubbles.reviews == listing.reviews
                and self.bubbles.top == listing.top
                and self.bubbles.paths() == [b.path for b in listing.bubbles])
        if not same:
            self.bubbles.set_listing(listing.bubbles, listing.reviews, mtimes, self.review_files, listing.top)
        self.bubbles.show()
        # A folder that's a bubble up there isn't also listed below (the iPhone's grid leaves them out the same
        # way). Not in a Reviews folder — Show Files there means all of it — and not when the list is asked for.
        hidden = frozenset() if (listing.reviews or self.bubbles_in_list()) else \
            frozenset(unicodedata.normalize("NFC", b.path) for b in listing.bubbles)
        if len(self._bubbled_before) > 300:
            self._bubbled_before.clear()
        self._bubbled_before[path] = hidden
        self.model.set_bubbled(hidden)
        self._status_soon.start()
        # A Reviews folder shows only its highlight folders, as on the iPhone — unless Show Files is on.
        self.stack.setVisible(not listing.reviews or self.review_files)

    def _review_files(self, on: bool) -> None:
        self.review_files = bool(on)
        self.stack.setVisible(bool(on) or not self.bubbles.reviews)

    def set_bubbles_on(self, on: bool) -> None:
        """View ▸ Show Highlights."""
        self.settings.setValue("highlights/show", "true" if on else "false")
        for w in QApplication.topLevelWidgets():
            for pane in w.findChildren(Pane):
                pane._load_bubbles()

    def _highlights_changed(self) -> None:
        for w in QApplication.topLevelWidgets():
            for pane in w.findChildren(Pane):
                pane._load_bubbles()

    def highlight_state(self, folder: str) -> str:
        """"album" (a highlight the person made), "fixed" (a profile's folder or one of Instagram's highlights —
        a bubble by what it is), or "" (a plain folder)."""
        import highlights
        h = highlights.default(self.settings)
        if h.profile_kind(folder) or h.profile_kind(os.path.dirname(folder)) == "instagram":
            return "fixed"
        return "album" if h.is_album_highlight(folder) else ""

    def set_highlight(self, folder: str, on: bool) -> None:
        """Turn into Album Highlight / Remove from Highlights: the folder shown as a bubble above its parent's
        files — here and on the iPhone (the drive's folder-options.json)."""
        import highlights
        h = highlights.default(self.settings)
        name = os.path.basename(folder.rstrip("/")) or folder
        try:
            h.set_album_highlight(folder, on)
        except OSError as e:
            QMessageBox.warning(self.window(), "Highlights", f"Couldn't save it to the drive: {e.strerror or e}")
            return
        self._highlights_changed()

        def undo() -> str:
            h.set_album_highlight(folder, not on)
            self._highlights_changed()
            return f"“{name}” is {'a plain folder' if on else 'a highlight'} again."
        self._undoable("Turn into Album Highlight" if on else "Remove from Highlights", undo,
                       f"“{name}” is a highlight — a bubble above “{os.path.basename(os.path.dirname(folder)) or 'its folder'}”, "
                       "here and on the iPhone." if on else f"“{name}” is a plain folder again.")

    def highlightable(self, paths: list[str], on: bool) -> list[str]:
        """Which of `paths` Turn into Album Highlights (`on`) / Remove from Highlights would change: plain folders,
        or the person's own album highlights. A profile's folder or an Instagram highlight is a bubble by what it
        is, and files aren't folders — both are left out."""
        want = "" if on else "album"
        return [p for p in paths if os.path.isdir(p) and self.highlight_state(p) == want]

    def set_highlights(self, paths: list[str], on: bool) -> int:
        """Several folders selected ▸ Turn N Folders into Album Highlights / Remove N from Highlights: each shown
        as a bubble above its parent's files (or a plain folder again) — here and on the iPhone. One undo step
        for all of them. Returns how many changed."""
        folders = self.highlightable(paths, on)
        if len(folders) == 1:
            self.set_highlight(folders[0], on)
            return 1
        if not folders:
            self.note("None of the selected folders can be turned into a highlight — they already are, or they're "
                      "a profile's." if on else "None of the selected folders is an album highlight.")
            return 0
        import highlights
        h = highlights.default(self.settings)
        done: list[str] = []
        problem = ""
        for folder in folders:
            try:
                h.set_album_highlight(folder, on)
                done.append(folder)
            except OSError as e:
                problem = e.strerror or str(e)
                break
        self._highlights_changed()
        if problem:
            QMessageBox.warning(self.window(), "Highlights", f"{len(done)} of {len(folders)} folders were changed — the "
                                f"rest couldn't be saved to the drive: {problem}")
        if not done:
            return 0
        n = len(done)

        def undo() -> str:
            for folder in done:
                try:
                    h.set_album_highlight(folder, not on)
                except OSError:
                    pass
            self._highlights_changed()
            return f"{n} folders are {'plain folders' if on else 'highlights'} again."
        self._undoable(f"Turn {n} Folders into Album Highlights" if on else f"Remove {n} from Highlights", undo,
                       f"{n} folders are highlights — bubbles above their folder's files, here and on the iPhone."
                       if on else f"{n} folders are plain folders again.")
        return n

    def is_reviews(self, folder: str) -> bool:
        import highlights
        return highlights.default(self.settings).is_reviews(folder)

    def set_reviews(self, folder: str, on: bool) -> None:
        """Reviews Folder: every folder inside is shown as a large highlight, and nothing else — the iPhone's."""
        import highlights
        h = highlights.default(self.settings)
        name = os.path.basename(folder.rstrip("/")) or folder
        try:
            h.set_reviews(folder, on)
        except OSError as e:
            QMessageBox.warning(self.window(), "Reviews Folder", f"Couldn't save it to the drive: {e.strerror or e}")
            return
        self._highlights_changed()

        def undo() -> str:
            h.set_reviews(folder, not on)
            self._highlights_changed()
            return f"“{name}” is as it was."
        self._undoable("Reviews Folder", undo,
                       f"“{name}” is a Reviews folder — every folder in it shows as a highlight." if on
                       else f"“{name}” is an ordinary folder again.")

    def new_reviews_folder(self) -> None:
        """File ▸ New Reviews Folder…: a new folder here that holds only highlight folders (the iPhone's)."""
        if not self.location or self.is_virtual:
            return
        name, ok = QInputDialog.getText(self, "New Reviews Folder", "Name of the Reviews folder:", text="Reviews")
        if not ok or not name.strip():
            return
        target = Path(self.location) / safe_name(name.strip())
        if not target.exists():
            try:
                spare_folders.make_dir(str(target))
            except OSError as e:
                QMessageBox.warning(self, "New Reviews Folder", f"Couldn't create the folder: {e}")
                return
        self.set_reviews(str(target), True)
        QTimer.singleShot(0, lambda: self.go(str(target)))

    def _bubble_menu(self, folder: str, where) -> None:
        """A bubble's right-click menu is its folder's whole menu — Rename, Tags, Favorite, Download ▸, the
        Trash… — because the bubble is the only place the folder is shown. The commands that go by "what's
        selected" are pointed at the folder while the menu is up (`_acting_on`)."""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        self._acting_on = [folder]
        try:
            self._item_menu(menu, [folder])
            menu.exec(where)
        finally:
            self._acting_on = []
        menu.deleteLater()

    def _highlight_menu(self, menu: QMenu, folder: str) -> None:
        state = self.highlight_state(folder)
        if state == "album":
            menu.addAction("Remove from Highlights", lambda: self.set_highlight(folder, False))
        elif state == "":
            a = menu.addAction("Turn into Album Highlight", lambda: self.set_highlight(folder, True))
            a.setToolTip("Shown as a bubble above its folder's files — here and on the iPhone")
        r = menu.addAction("Reviews Folder", lambda: self.set_reviews(folder, not self.is_reviews(folder)))
        r.setCheckable(True)
        r.setChecked(self.is_reviews(folder))
        r.setToolTip("Every folder inside it is shown as a large highlight")

    def _dir_loaded(self, path: str) -> None:
        if path == self.location:
            self._loaded_dir = path
            self._update_empty()

    def _update_empty(self) -> None:
        """A view with nothing in it says why, and what to do — never just a blank pane."""
        title = detail = ""
        if not self.location:
            pass
        elif self.is_virtual:
            if self.model.rowCount() == 0:
                n = self.results.rowCount()
                run = self.searches.get(self.location)
                if self.scanner is not None:
                    title, detail = "Looking…", "Results appear here as they're found."
                elif n and self.specs_left():
                    title, detail = self._reading_sizes()
                elif n and self.any_filter():
                    title, detail = "Nothing Matches the Filter", (f"{n:,} item{'s' if n != 1 else ''} hidden by "
                                                                    f"{self.filter_summary()}. Filter ▸ Show Everything brings them back.")
                elif self.location == VIDEOS:
                    title, detail = "No Videos", "Videos on the drives and in your folders are gathered here."
                elif self.location == EMPTY:
                    title, detail = "No Empty Folders", "Every folder has something in it."
                elif self.location.startswith(TAG):
                    title, detail = "Nothing Has This Tag", "Select files and press ⌘T to tag them."
                elif collection_of(self.location):
                    c, arg = collection_of(self.location)
                    title, detail = c.empty(arg)
                elif self.location == LABEL + "favorite":
                    title, detail = "No Favorites Yet", "Select photos or videos and press ⇧⌘F — they show up here and in Favorites on the iPhone."
                elif self.location.startswith(LABEL):
                    title, detail = "Nothing in To AI", "Select photos and press ⇧⌘A — the iPhone app's To AI list."
                elif run is not None and run.query.by_street() and not (streets.in_use() and streets.shared().any_named()):
                    title = "No Street Names Yet"
                    detail = ("Streets, neighbourhoods and landmarks are read once, for a folder and everything "
                              "inside it: Tools ▸ Read Locations and Street Names… Then this search finds them.")
                elif run is not None:
                    title = "No Results"
                    detail = ("Nothing matches that here. Try fewer words, or search the whole drive or This Mac "
                              "in the bar above.")
        elif self._loaded_dir == self.location and os.path.isdir(self.location):
            root = self.fs.index(self.location)
            n = self.fs.rowCount(root)
            shown = self.model.rowCount(self.model.mapFromSource(root))
            if n == 0:
                title, detail = "This Folder Is Empty", "Drop files here, or press ⇧⌘N for a new folder."
            elif shown == 0 and n <= len(self.model.bubbled):
                pass                                       # all of it is highlights, and they're above
            elif shown == 0 and self.specs_left():
                title, detail = self._reading_sizes()
            elif shown == 0 and self.any_filter():
                title, detail = "Nothing Matches the Filter", (f"{n:,} item{'s' if n != 1 else ''} hidden by "
                                                                f"{self.filter_summary()}. Filter ▸ Show Everything brings them back.")
        self.empty_note.say(title, detail, THEME)

    def _reading_sizes(self) -> tuple[str, str]:
        left = self.specs_left()
        return "Reading Resolutions…", (f"{left:,} still to read — what matches {self.filter_summary()} appears "
                                        "here as it's found. Each file is read once and remembered.")

    def _confirm(self, title: str, text: str, detail: str) -> bool:
        box = QMessageBox(self.window())
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(title)
        box.setText(text)
        box.setInformativeText(detail)
        go = box.addButton("Move to Trash", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(go)
        box.exec()
        return box.clickedButton() is go

    def delete_selection(self) -> None:
        """Move the selected files and folders to the Trash (recoverable), after a confirmation —
        in a folder listing, search results, All Videos or Empty Folders alike. A Live Photo's movie goes with it."""
        paths = with_live_movies(self.selected_paths())
        if not paths:
            return
        search_query.NAMES.forget()
        names = [os.path.basename(p.rstrip(os.sep)) for p in paths]
        detail = "\n".join("• " + n for n in names[:8]) + (f"\n… and {len(names) - 8} more" if len(names) > 8 else "")
        total = self._selection_bytes(paths)
        what = f"“{names[0]}”" if len(paths) == 1 else f"these {len(paths)} items"
        size = f" ({human(total)})" if total else ""
        if not self._confirm("Move to Trash", f"Move {what} to the Trash?{size}",
                             detail + "\n\nThey can be put back from the Trash."):
            return
        said = self._said_about(paths)
        went = [(p, MainWindow.trash_to(Path(p))) for p in paths]
        failed = [p for p, there in went if there is None]
        moved = len(paths) - len(failed)
        try:
            _people_do(lambda store: store.forget_files([p for p in paths if p not in failed]))
            if tag_store().forget([p for p in paths if p not in failed]):
                tags_changed()
        except OSError:
            pass                                          # the tags of a trashed file are only orphaned
        sizer().clear()                                   # sizes up the tree changed
        self.view().clearSelection()
        self.refresh_results()
        win = self.window()
        if isinstance(win, MainWindow):
            win.update_actions()
            win.sidebar.refresh_empty()
        if failed:
            QMessageBox.warning(self.window(), "Move to Trash",
                                f"{len(failed)} of {len(paths)} couldn't be moved to the Trash:\n"
                                + "\n".join("• " + os.path.basename(f) for f in failed[:8]))
        if moved:
            self._trashed([(p, there or "") for p, there in went if there is not None], said)

    def new_folder(self) -> None:
        if not self.location or self.is_virtual:
            return
        name, ok = QInputDialog.getText(self, "New Folder", "Name of the new folder:", text="untitled folder")
        if not ok or not name.strip():
            return
        target = Path(self.location) / safe_name(name.strip())
        if target.exists():                                # nothing went wrong: it's there — show it
            self.note(f"“{target.name}” is already here.")
            QTimer.singleShot(0, lambda: self.reveal(str(target)))
            return
        try:
            # From a spare folder when the drive has one, so it opens on the iPhone (see spare_folders.py).
            from_spare = spare_folders.make_dir(str(target))
        except OSError as e:
            QMessageBox.warning(self, "New Folder", f"Couldn't create the folder: {e}")
            return
        if not from_spare and spare_folders.on_exfat(str(target)):
            QMessageBox.information(
                self, "New Folder",
                spare_folders.miss_message(spare_folders.last_miss, f"“{target.name}” was")
                + ", so it may not open on the iPhone. In Terminal:\n\n"
                + engine.spares_command(engine.volume_root(target)))

    # -- names (rename_tools.py)
    def _names_changed(self, res) -> None:
        """After renames: the caches keyed by the old names go, the views follow, tags repaint."""
        old = [r.old for r in res.done]
        self._live_follow(res)
        search_query.NAMES.forget()
        media_info.forget(old)
        _people_do(lambda store: store.renamed([(r.old, r.new) for r in res.done]))
        if THUMBS is not None:
            THUMBS.forget(old)
        tags_changed()
        self.grid.viewport().update()
        self.list.viewport().update()

    def rename_item(self, path: str) -> None:
        """Rename… (F2): one file or folder. Its tags, Favorites and To AI go with it — a folder's contents'
        too — and the rename is noted for the iPhone app, which moves its own captions, covers and the rest."""
        import rename_tools
        old = os.path.basename(path.rstrip("/"))
        box = QInputDialog(self.window())
        box.setWindowTitle("Rename")
        box.setLabelText(f"New name for “{old}”:")
        box.setTextValue(old)
        box.resize(460, box.height())
        edit = box.findChild(QLineEdit)
        if edit is not None and not os.path.isdir(path) and "." in old[1:]:
            QTimer.singleShot(0, lambda: edit.setSelection(0, len(os.path.splitext(old)[0])))     # the name, not its extension
        if box.exec() != QInputDialog.DialogCode.Accepted:
            return
        new = box.textValue()
        if new == old:
            return
        try:
            plan = [rename_tools.single(path, new)]
        except ValueError as e:
            QMessageBox.information(self.window(), "Rename", str(e))
            return
        res = rename_tools.apply(plan, tag_store())
        if res.failed:
            QMessageBox.warning(self.window(), "Rename", f"Couldn't rename “{old}”: {res.failed[0][1]}")
            return
        self._names_changed(res)
        self._renamed(res, f"Renamed to “{os.path.basename(res.done[0].new)}”.", "Rename")
        QTimer.singleShot(300, lambda: self.reveal(res.done[0].new) if os.path.dirname(res.done[0].new) == self.location else None)

    def _renamed(self, res, line: str, title: str) -> None:
        """Says what was renamed (with Undo), and keeps the way back: the same renames the other way round,
        through the same engine — so tags, labels and the note for the iPhone follow back too."""
        import rename_tools
        done = list(res.done)
        if not done:
            self.note(line)
            return

        def undo() -> str:
            back = [rename_tools.Rename(r.new, r.old, r.is_dir) for r in reversed(done)]
            got = rename_tools.apply_bulk(back, tag_store())
            self._names_changed(got)
            n = len(got.done)
            return (f"Put {n:,} name{'s' if n != 1 else ''} back." if n else "The names couldn't be put back.") + \
                (f" {len(got.failed):,} couldn't be." if got.failed and n else "")

        win = self.window()
        if isinstance(win, MainWindow):
            item = win.undo.push(title if len(done) == 1 else f"{title} of {len(done):,} Items", undo)
            self.note(line, "Undo", lambda: win.undo_this(item))
        else:
            self.note(line)

    def duplicate_items(self, paths: list[str]) -> None:
        """Duplicate (⌘D): a copy of each selected file beside it ("name copy.ext"), with its tags, Favorites
        and To AI — the iPhone app's Duplicate."""
        import rename_tools
        files = [p for p in paths if os.path.isfile(p)]
        if not files:
            self.note("Select files to duplicate — folders are copied with Copy in Split View.")
            return
        made: list[tuple[str, str]] = []
        failed: list[str] = []
        for p in files:
            try:
                made.append((p, rename_tools.duplicate(p)))
            except OSError as e:
                failed.append(f"{os.path.basename(p)}: {e.strerror or e}")
        if made:
            try:
                tag_store().carry(made)
                tag_store().carry_labels(made)
            except OSError as e:
                failed.append(f"the tags: {e}")
            tags_changed()
        n = len(made)
        self._airdrop_noted(f"Duplicated {n:,} file{'s' if n != 1 else ''}." if n else "Nothing was duplicated.")
        if failed:
            QMessageBox.warning(self.window(), "Duplicate", "Couldn't duplicate:\n\n" + "\n".join(failed[:12]))
        if len(made) == 1:
            QTimer.singleShot(400, lambda: self.reveal(made[0][1]))

    def rotate_items(self, paths: list[str], quarters: int) -> None:
        """Rotate ▸ Left / Right / 180°: each selected photo and video turned in place — the iPhone app's bulk
        rotate (mainly for videos that play upside down). A photo is re-encoded like a crop (metadata kept);
        a video only has its "show it turned" note changed — nothing is re-encoded."""
        import video_tools
        photos = [p for p in paths if batch_crop.can_crop(p)]
        videos = [p for p in paths if kind_of(p) == "video" and not os.path.isdir(p)]
        todo = photos + videos
        if not todo:
            return
        self._airdrop_noted(f"Rotating {len(todo):,} item{'s' if len(todo) != 1 else ''}…")

        def work() -> None:
            done: list[str] = []
            failed: list[str] = []
            for p in photos:
                try:
                    batch_crop.apply(batch_crop.CropSpec(quarters=quarters), p)
                    done.append(p)
                except (batch_crop.CropError, OSError) as e:
                    failed.append(f"{os.path.basename(p)}: {e}")
            for p in videos:
                outcome = video_tools.rotate(p, quarters)
                if outcome == "rotated":
                    done.append(p)
                elif outcome != "unchanged":
                    why = {"no-tool": "rotating a video needs ffmpeg (brew install ffmpeg)",
                           "unsupported": "a WebM/MKV can't be turned without re-encoding"}.get(outcome, "couldn't be rotated")
                    failed.append(f"{os.path.basename(p)}: {why}")
            QTimer.singleShot(0, self, lambda: finished(done, failed))

        def finished(done: list[str], failed: list[str]) -> None:
            media_info.forget(done)
            if THUMBS is not None:
                THUMBS.forget(done)
            self.grid.viewport().update()
            self.list.viewport().update()
            n = len(done)
            turned = [p for p in done if p in videos]
            win = self.window()
            if turned and isinstance(win, MainWindow):     # (the photos' undo comes from edit_undo, by itself)
                def undo() -> str:
                    back = [p for p in turned if os.path.isfile(p) and video_tools.rotate(p, -quarters % 4) == "rotated"]
                    media_info.forget(back)
                    if THUMBS is not None:
                        THUMBS.forget(back)
                    self.grid.viewport().update()
                    return f"Turned {len(back):,} video{'s' if len(back) != 1 else ''} back."
                win.undo.push("Rotate" if len(turned) == 1 else f"Rotate of {len(turned):,} Videos", undo)
            self._airdrop_noted(f"Rotated {n:,} item{'s' if n != 1 else ''}." + (f" {len(failed):,} couldn't be." if failed else ""))
            if failed:
                QMessageBox.warning(self.window(), "Rotate", "Couldn't rotate:\n\n" + "\n".join(failed[:12]))
        import edit_undo
        threading.Thread(target=edit_undo.batched(work), daemon=True, name="rotate").start()

    def rename_many(self, paths: list[str]) -> None:
        """Rename N Items… / Rename Files Inside…: a pattern for all of them — numbers, the capture date, the name
        they have — numbered in an order (by capture date, name, …), every new name shown before anything is
        renamed (rename_window.BulkRenameDialog). Tags, Favorites and the iPhone app's metadata follow."""
        import rename_window
        items = [p for p in paths if os.path.lexists(p) and not os.path.basename(p).startswith(".")]
        if len(items) == 1 and os.path.isdir(items[0]):               # a folder: the files in it
            try:
                with os.scandir(items[0]) as it:
                    items = sorted((e.path for e in it if e.is_file(follow_symlinks=False)
                                    and not e.name.startswith(".")), key=str.casefold)
            except OSError as e:
                QMessageBox.warning(self.window(), "Rename Files", f"Couldn't read the folder: {e}")
                return
        if not items:
            self.note("There are no files here to rename.")
            return

        def done(res) -> None:
            self._names_changed(res)
            n = len(res.done)
            line = f"Renamed {n:,} item{'s' if n != 1 else ''}."
            if res.failed:
                line += f" {len(res.failed):,} couldn't be renamed."
                QMessageBox.warning(self.window(), "Rename Files",
                                    line + "\n\n" + "\n".join(f"{os.path.basename(r.old)}: {why}"
                                                                 for r, why in res.failed[:12]))
            self._renamed(res, line, "Rename")

        dlg = rename_window.BulkRenameDialog(self.window(), items, tag_store(), done, self.settings)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.open()

    def rename_camera_style(self, folder: str) -> None:
        """Right-click a folder ▸ Rename as IMG_ and MOV_ by Date…: its photos become IMG_0001, IMG_0002… and its
        videos MOV_0001…, the oldest first by the capture date inside each file (rename_tools.camera_plan — every
        new name listed first, rename_window.CameraRenameDialog). Only names change: the files' own bytes, dates
        and attributes are untouched; tags, labels, covers and the iPhone's metadata follow; one Undo."""
        import rename_window
        if not folder or not os.path.isdir(folder):
            return

        def live(image: str, names: list[str]) -> str:
            return live_motion_of(image) or live_photo.motion_for(image, names)

        def done(res) -> None:
            # Live Photo movies were renamed with their photos: known under their new names at once.
            ix = live_index()
            new_of = {r.old: r.new for r in res.done}
            for r in res.done:
                movie = ix.motion(r.old)
                if movie and movie in new_of:
                    ix.moved(r.old, r.new, new_of[movie])
                    live_photo.movie_renamed(movie, new_of[movie])
            self._names_changed(res)
            n = len(res.done)
            line = f"Renamed {n:,} file{'s' if n != 1 else ''} as IMG_ and MOV_, the oldest first."
            if res.failed:
                line += f" {len(res.failed):,} couldn't be renamed."
                QMessageBox.warning(self.window(), "Rename as IMG_ and MOV_",
                                    line + "\n\n" + "\n".join(f"{os.path.basename(r.old)}: {why}"
                                                                 for r, why in res.failed[:12]))
            self._renamed(res, line, "Rename as IMG_ and MOV_")

        dlg = rename_window.CameraRenameDialog(self.window(), folder, tag_store(), done, live)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.open()

    def remove_leading_spaces(self, folder: str) -> None:
        """Right-click a folder ▸ Remove Leading Spaces from Names…: every file and folder inside whose name
        starts with a space gets the name without it (rename_window.py lists them first)."""
        import rename_window

        def done(res) -> None:
            self._names_changed(res)
            n = len(res.done)
            line = f"Took the leading spaces off {n:,} name{'s' if n != 1 else ''}."
            if res.failed:
                line += f" {len(res.failed):,} couldn't be renamed."
                QMessageBox.warning(self.window(), "Remove Leading Spaces",
                                    line + "\n\n" + "\n".join(f"{os.path.basename(r.old)}: {why}"
                                                                 for r, why in res.failed[:12]))
            self._airdrop_noted(line)

        dlg = rename_window.LeadingSpacesDialog(self.window(), folder, tag_store(), done)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.open()

    def set_drop_target(self, path: str | None) -> None:
        if path != self.drop_target:
            self.drop_target = path
            self.view().viewport().update()

    def set_drop_highlight(self, on: bool) -> None:
        v = self.view()
        v.setProperty("dropActive", "true" if on else "false")
        v.style().unpolish(v)
        v.style().polish(v)

    def context_menu(self, view: QAbstractItemView, pos) -> None:
        idx = view.indexAt(pos)
        if idx.isValid() and not view.selectionModel().isSelected(idx):
            view.selectionModel().select(idx, view.selectionModel().SelectionFlag.ClearAndSelect
                                         | view.selectionModel().SelectionFlag.Rows)
        paths = self.selected_paths() if idx.isValid() else []
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        if paths:
            self._item_menu(menu, paths)
        elif self.location == VIDEOS:
            menu.addAction("Look for Videos Again", lambda: self.go(VIDEOS))
        elif self.location == EMPTY:
            menu.addAction("Look for Empty Folders Again", lambda: self.go(EMPTY))
        elif self.is_search:
            menu.addAction("Search Again", lambda: self.go(self.location))
        elif self.location.startswith(TAG) or self.location.startswith(LABEL) or collection_of(self.location):
            menu.addAction("Look Again", lambda: self.go(self.location))
        else:
            self._here_menu(menu)
        menu.exec(view.viewport().mapToGlobal(pos))
        menu.deleteLater()                                 # a new menu each right-click: don't keep them all

    def _item_menu(self, menu: QMenu, paths: list[str]) -> None:
        """The right-click menu of what's selected, in the order things are reached for: open it · file it
        (move, rename, tag, label, its metadata) · change it (one "Edit Photo ▸" for the picture tools — they
        were ten loose items) · send it somewhere · where it is · the Trash, last and on its own."""
        one = len(paths) == 1
        folder = paths[0] if one and os.path.isdir(paths[0]) else None
        photos = [p for p in paths if os.path.splitext(p)[1].lower() in batch_crop.CROPPABLE]
        videos = [p for p in paths if kind_of(p) == "video"]
        folders = [p for p in paths if os.path.isdir(p)]

        # -- open
        menu.addAction("Open", self.open_selected)
        if any(kind_of(p) != "other" or p.lower().endswith(".pdf") for p in paths):
            menu.addAction("Open With Default App", self.open_external)
        if IS_MAC:
            menu.addAction("Quick Look", self.quick_look)
        menu.addSeparator()

        # -- file it
        win = self.window()
        if isinstance(win, MainWindow) and self is win.src:
            if win.split:
                menu.addAction(win.copy_btn.text(), lambda: win.transfer_selection(False))
                menu.addAction(win.move_btn.text(), lambda: win.transfer_selection(True))
            else:
                menu.addAction("Move or Copy in Split View…", lambda: win.set_split(True))
        if one:
            menu.addAction("Rename…", lambda: self.rename_item(paths[0])).setShortcut(QKeySequence("F2"))
        else:
            menu.addAction(f"Rename {len(paths)} Items…", lambda: self.rename_many(paths)).setShortcut(QKeySequence("F2"))
        if any(os.path.isfile(p) for p in paths):
            menu.addAction("Duplicate", lambda: self.duplicate_items(paths)).setShortcut(QKeySequence("Ctrl+D"))
        self._tags_menu(menu, paths)
        self._labels_menu(menu, paths)
        editable = [p for p in paths if os.path.isdir(p) or metadata_edit.can_edit(p)]
        if editable:
            label = "Edit Metadata…" if len(editable) == 1 and not os.path.isdir(editable[0]) else \
                "Edit Metadata of Everything Inside…" if len(editable) == 1 else \
                f"Edit Metadata of {len(editable)} Items…"
            menu.addAction(label, lambda: self.edit_metadata(editable)).setShortcut(QKeySequence("Ctrl+I"))
        import name_dates
        if any(os.path.isdir(p) or name_dates.is_media(p) for p in paths):
            dates = menu.addMenu("Dates")
            dates.addAction("Set Dates from File Names…", lambda: self.dates_from_names(paths))
            dates.addAction("Restore Capture Dates…", lambda: self.dates_from_names(paths, restore=True))
        self._cover_menu(menu, paths)
        self._people_menu(menu, paths)
        menu.addSeparator()

        # -- change it
        turnable = any(batch_crop.can_crop(p) or kind_of(p) == "video" for p in paths if not os.path.isdir(p))
        webps = [p for p in paths if webp_convert.is_webp(p) and not os.path.isdir(p)]
        if photos or videos or turnable or webps:
            n = len(photos) + len(videos)
            title = ("Edit Photo" if photos and not videos and len(photos) == 1 else
                     "Edit Video" if videos and not photos and len(videos) == 1 else
                     f"Edit {len(photos)} Photos" if photos and not videos else
                     f"Edit {len(videos)} Videos" if videos and not photos else f"Edit {n} Items" if n else "Edit")
            edit = menu.addMenu(title)
            if len(photos) == 1:
                edit.addAction("Photo Editor…", lambda: self.edit_photo(photos[0])).setShortcut(QKeySequence("Ctrl+E"))
                edit.addSeparator()
            if photos:
                edit.addAction("Paste Edits" if len(photos) == 1 else f"Paste Edits onto {len(photos)} Photos…",
                               lambda: self.paste_edits(photos))
                edit.addAction("Crop…", lambda: self.crop_photos(photos))
                edit.addAction("Crop Out Screenshot Bars…", lambda: self.crop_screenshots(photos))
            if turnable:
                turn = edit.addMenu("Rotate")
                turn.addAction("Left", lambda: self.rotate_items(paths, 3))
                turn.addAction("Right", lambda: self.rotate_items(paths, 1))
                turn.addAction("180°", lambda: self.rotate_items(paths, 2))
            if photos:
                edit.addSeparator()
                edit.addAction("AI Upscale 2×…", lambda: self.ai_upscale(photos))
                edit.addAction("Restore and Upscale to PNG…", lambda: self.restore_upscale(photos))
                edit.addAction("Erase Area…", lambda: self.erase_area(photos))
                edit.addAction("Remove Watermark…", lambda: self.remove_watermark(photos))
                if len(photos) == 1:
                    edit.addAction("Remove Objects…", lambda: self.remove_objects(photos[0]))
                    edit.addAction("Reframe…", lambda: self.reframe(photos[0]))
            if webps:
                edit.addSeparator()
                edit.addAction("Convert to JPEG…" if len(webps) == 1 else f"Convert {len(webps)} WebPs to JPEG…",
                               lambda: self.convert_webp(webps))
            if videos:
                edit.addSeparator()
                if len(videos) >= 2:
                    edit.addAction(f"Stitch {len(videos)} Videos…", lambda: self.stitch_videos(videos))
                edit.addAction("Export All Frames…", lambda: self.export_frames(videos))
                if len(videos) == 1:
                    edit.addAction("Clip Video…", lambda: self.clip_video(videos[0]))
                    edit.addAction("Create GIF Cover…", lambda: self.gif_cover(videos[0]))
                edit.addAction("Upscale Video…" if len(videos) == 1 else f"Upscale {len(videos)} Videos…",
                               lambda: self.upscale_videos(videos))
        if 2 <= len(photos) <= 9:
            menu.addAction(f"Make Collage of {len(photos)} Photos…", lambda: self.make_collage(photos))
        pair = self.live_pair(paths)
        if pair is not None:
            menu.addAction("Make Live Photo", lambda: self.make_live_photo(*pair))
        lives = [p for p in paths if LIVE is not None and LIVE.motion(p)]
        if lives:
            menu.addAction("Separate Live Photo" if len(lives) == 1 else f"Separate {len(lives)} Live Photos",
                           lambda: self.separate_live(lives))
        if photos:
            menu.addAction("Edit with AI…" if len(photos) == 1 else f"Edit {len(photos)} Photos with AI…",
                           lambda: self.ai_edit(photos))
            if len(photos) >= 5:
                menu.addAction(f"Make AI Model from {len(photos)} Photos…", lambda: self.make_ai_model(photos))
        if folder is not None:
            self._folder_tools(menu, folder)
        elif len(paths) > 1 and len(folders) == len(paths):
            menu.addAction(f"Find Duplicates in These {len(paths)} Folders…", lambda: self.find_duplicates(paths))
            menu.addAction(f"Find RAW Photos in These {len(paths)} Folders", lambda: self.find_raw(paths))
            menu.addAction(f"Find Screenshots in These {len(paths)} Folders", lambda: self.find_screenshots(paths))
            menu.addAction(f"Find Duplicate PNGs in These {len(paths)} Folders…",
                           lambda: self.find_duplicate_pngs(paths))
        if folders:
            inside = menu.addMenu("Photos Inside")
            inside.addAction("Remove Watermark…", lambda: self.remove_watermark(folders))
            inside.addAction("Convert WebP to JPEG…", lambda: self.convert_webp(folders))
            inside.addAction("Restore and Upscale to PNG…", lambda: self.restore_upscale(folders))
        texts = [p for p in paths if os.path.splitext(p)[1].lower() in (".txt", ".text", ".md", ".markdown", ".rtf")
                 and not os.path.isdir(p)]
        if texts:
            menu.addAction("Make Book PDF…" if len(texts) == 1 else f"Make Book PDFs of {len(texts)} Files…",
                           lambda: self.make_book(texts))
        menu.addSeparator()

        # -- send it somewhere
        sent = False
        if IS_MAC:
            menu.addAction("AirDrop to iPhone…", lambda: self.airdrop(paths))
            sent = True
        sendable = [p for p in paths if os.path.isdir(p) or capcut.is_clip(p)]
        if sendable and folder is None:                                          # (a folder: its CapCut menu)
            menu.addAction("Send to CapCut" if len(sendable) == 1 else f"Send {len(sendable)} Items to CapCut",
                           lambda: self.send_to_capcut(sendable)).setShortcut(QKeySequence("Ctrl+Shift+K"))
            sent = True
        if sent:
            menu.addSeparator()

        # -- where it is
        if IS_MAC:
            menu.addAction("Show in Finder", lambda: subprocess.Popen(["open", "-R", paths[0]]))
        if self.is_virtual:                                 # results, a tag, Favorites: the folder it's really in
            menu.addAction("Show in Enclosing Folder", lambda: self.reveal(paths[0]))
        menu.addAction("Copy Name" if one else f"Copy {len(paths)} Names", lambda: self.copy_names(paths))
        menu.addAction("Copy Path" if one else f"Copy {len(paths)} Paths", lambda: self.copy_names(paths, full=True))
        menu.addSeparator()
        menu.addAction("Move to Trash", self.delete_selection).setShortcut(QKeySequence("Ctrl+Backspace"))

    def copy_names(self, paths: list[str], full: bool = False) -> None:
        """Edit ▸ Copy Name / Copy Path: the selection's names (or whole paths) on the clipboard, one a line."""
        if not paths:
            return
        QApplication.clipboard().setText("\n".join(p if full else os.path.basename(p) for p in paths))
        what = "path" if full else "name"
        self.note(f"Copied the {what}." if len(paths) == 1 else f"Copied {len(paths):,} {what}s.")

    def _folder_tools(self, menu: QMenu, folder: str, here: bool = False) -> None:
        """A folder's tools in the right-click menu: Find Duplicates, then the downloaders and the AI grouped
        (the menu had grown past a screenful). `here`: it's the folder being shown (right-click on empty space),
        so the commands say "Here" rather than "Inside"."""
        menu.addAction("Find Duplicates in This Folder…" if here else "Find Duplicates…",
                       lambda: self.find_duplicates(folder))
        menu.addAction("Find Duplicate PNGs in This Folder…" if here else "Find Duplicate PNGs…",
                       lambda: self.find_duplicate_pngs(folder))
        menu.addAction("Find iOS Errors in This Folder…" if here else "Find iOS Errors…",
                       lambda: self.find_ios_errors(folder))
        menu.addAction("Find RAW Photos in This Folder" if here else "Find RAW Photos",
                       lambda: self.find_raw(folder))
        menu.addAction("Find Screenshots in This Folder" if here else "Find Screenshots",
                       lambda: self.find_screenshots(folder))
        menu.addAction("Read Locations and Street Names Here…" if here else "Read Locations and Street Names…",
                       lambda: self.read_streets(folder))
        menu.addAction("Smart Merge Folders in Here…" if here else "Smart Merge Folders Inside…",
                       lambda: self.content_merge(folder))
        menu.addAction("Cache Thumbnails Here…" if here else "Cache Thumbnails…",
                       lambda: self.cache_thumbnails(folder))
        menu.addAction("Crop Out Screenshot Bars Here…" if here else "Crop Out Screenshot Bars…",
                       lambda: self.crop_screenshots([folder]))
        menu.addAction("Find Live Photos Here…" if here else "Find Live Photos…",
                       lambda: self.find_live_photos(folder))
        menu.addAction("Randomized Clean Up…", lambda: self.clean_up(folder))
        menu.addAction("Find Jersey Number…", lambda: self.find_jersey(folder))
        menu.addAction("Identify Players…", lambda: self.find_players(folder))
        menu.addAction("Identify Outfits…", lambda: self.identify_outfits(folder))
        menu.addAction("Rename Files Here…" if here else "Rename Files Inside…", lambda: self.rename_many([folder]))
        menu.addAction("Rename as IMG_ and MOV_ by Date…", lambda: self.rename_camera_style(folder))
        menu.addAction("Remove Leading Spaces from Names Here…" if here else "Remove Leading Spaces from Names…",
                       lambda: self.remove_leading_spaces(folder))
        dl = menu.addMenu("Download")
        dl.addAction("Download from a Link…", lambda: open_link_download(folder, self.window()))
        dl.addSeparator()
        dl.addAction("Download from SimpCity…", lambda: open_simpcity(folder, self.window()))
        if (scored := simpcity_scores_folder(folder)) is not None:
            dl.addAction("Get Reaction Scores and Tags…", lambda: open_simpcity(scored, self.window(), scores_only=True))
        for kind in ("instagram", "facebook"):
            dl.addAction(social_label(folder, kind), lambda _=False, kind=kind: open_social(kind, folder, self.window()))
        dl.addAction(threads_label(folder), lambda: open_threads(folder, self.window()))
        dl.addAction(tiktok_label(folder), lambda: open_tiktok(folder, self.window()))
        dl.addAction(fanfix_label(folder), lambda: open_fanfix(folder, self.window()))
        dl.addAction(depop_label(folder), lambda: open_depop(folder, self.window()))
        dl.addAction("Download from WeAreHairy…", lambda: open_wearehairy(folder, self.window()))
        dl.addAction("Download from HotWifeRio…", lambda: open_hotwiferio(folder, self.window()))
        dl.addAction("Download from Google Drive…", lambda: open_gdrive(folder, self.window()))
        dl.addSeparator()
        dl.addAction("Browse taylorpictures.net…", lambda: self.open_taylor(folder))   # (→ the drive's Taylor Swift)
        dl.addAction("Download Nebraska Volleyball Photos…",                           # (→ its Nebraska Volleyball)
                     lambda: open_nebraska_volleyball(folder, self.window()))
        dl.addAction("Download Caitlin Clark Photos…",                                 # (→ its Caitlin Clark)
                     lambda: open_caitlin_clark(folder, self.window()))
        ai = menu.addMenu("AI")
        ai.addAction("Create with AI…", lambda: self.ai_create(folder))
        ai.addAction("Astria.ai Browser…", lambda: self.astria_browser(folder))
        ai.addSeparator()
        ai.addAction("Make AI Model from Photos Inside…", lambda: self.make_ai_model([folder]))
        ai.addAction("AI Models…", lambda: self.open_ai_models())
        menu.addAction("Find People in Photos Here…" if here else "Find People in Photos Inside…",
                       lambda: self.open_people(folder))
        cc = menu.addMenu("CapCut")
        cc.addAction("Send Photos & Videos Here to CapCut", lambda: self.send_to_capcut([folder]))
        cc.addAction("Import from CapCut…", lambda: self.import_from_capcut(folder))

    # -- metadata (metadata_window.py / metadata_edit.py — ExifTool)
    def edit_metadata(self, paths: list[str]) -> None:
        """Right-click ▸ Edit Metadata…: the capture date, location, caption, keywords, camera and any other tag
        of the selected photos and videos — or of every one inside the selected folders — in one go."""
        import metadata_window

        def done(changed: list[str], redraw: bool) -> None:
            media_info.forget(changed)
            if redraw and THUMBS is not None:
                THUMBS.forget(changed)
            self.grid.viewport().update()
            self.list.viewport().update()
            if changed:
                n = len(changed)
                self._airdrop_noted(f"Updated the metadata of {n:,} file{'s' if n != 1 else ''}.")

        dlg = metadata_window.MetadataDialog(self.window(), paths, self.settings, done)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.open()

    # -- dates from file names (name_dates_window.py / name_dates.py; the iPhone app's Restore Capture Dates)
    def dates_from_names(self, paths: list[str], restore: bool = False) -> None:
        """Right-click ▸ Dates ▸ Set Dates from File Names… / Restore Capture Dates…: each photo and video (inside
        folders too) gets the date in its name — or, restoring, the date inside it when the name has none — as its
        own created and modified date; optionally as its capture date inside. Undo puts the file dates back."""
        import name_dates
        import name_dates_window

        def done(result, restoring: bool) -> None:
            changed = list(result.changed)
            media_info.forget(changed)
            self.refresh()
            line = name_dates.summary(result, restoring)
            if result.failed:
                QMessageBox.warning(self.window(), "Set Dates", line + "\n\n" + "\n".join(
                    f"{os.path.basename(p) or '—'}: {why}" for p, why in result.failed[:12]))
            if not changed:
                if not result.failed:
                    self.note(line)
                return

            def undo() -> str:
                n = name_dates.undo(result)
                self.refresh()
                kept = f" (the capture date written inside {len(result.embedded):,} stays)" if result.embedded else ""
                return f"Put back the dates of {n:,} item{'s' if n != 1 else ''}{kept}."
            self._undoable("Restore Capture Dates" if restoring else "Set Dates from File Names", undo, line)

        dlg = name_dates_window.NameDatesDialog(self.window(), paths, self.settings, done, restore)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.open()

    # -- crop (crop_window.py / batch_crop.py — the iPhone app's Crop screen, on the Mac)
    def crop_photos(self, paths: list[str]) -> None:
        """Right-click ▸ Crop…: one crop, drawn on the first photo, put on all of them in place; each
        cropped photo gets the "cropped" tag."""
        photos = [p for p in paths if batch_crop.can_crop(p)]
        if not photos:
            QMessageBox.information(self.window(), "Crop", "None of these can be cropped here — JPEG, HEIC, PNG, "
                                    "WebP, TIFF and BMP photos can (HEIC needs pillow-heif; run mac/run.sh once).")
            return
        import crop_window

        def done(cropped: list[str], trimmed: bool, failed: int) -> None:
            if cropped and trimmed:
                try:
                    tag_store().add(cropped, [batch_crop.CROPPED_TAG])
                except OSError as e:
                    QMessageBox.warning(self.window(), "Crop", f"Couldn't save the “cropped” tag: {e}")
                tags_changed()
            if THUMBS is not None:
                THUMBS.forget(cropped)
            self.grid.viewport().update()
            self.list.viewport().update()
            n = len(cropped)
            note = f"{'Cropped' if trimmed else 'Turned'} {n:,} photo{'s' if n != 1 else ''}"
            self._airdrop_noted(note + (f"; {failed:,} couldn't be." if failed else "."))

        dlg = crop_window.CropDialog(self.window(), photos, self.settings, done)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.open()

    def crop_screenshots(self, paths: list[str]) -> None:
        """Crop Out Screenshot Bars… (smart_crop_window.py / smart_crop.py): the picture inside each screenshot —
        a photo in the Photos viewer, a story — found by itself and the black round it cropped off; photos and
        folders alike. Every crop is shown first; the cropped ones are replaced (undoable) or saved as new, and
        tagged "cropped"."""
        if not batch_crop.PIL_OK:
            QMessageBox.information(self.window(), "Crop Out Screenshot Bars", "This needs Pillow — quit and open "
                                    "“Photo Browser for Mac.command” again; it installs it.")
            return
        paths = [p for p in paths if os.path.isdir(p) or batch_crop.can_crop(p)]
        if not paths:
            QMessageBox.information(self.window(), "Crop Out Screenshot Bars", "None of these can be cropped here — "
                                    "JPEG, HEIC, PNG, WebP, TIFF and BMP photos can, and folders of them.")
            return
        import smart_crop
        import smart_crop_window

        def done(cropped: list[tuple[str, str]], as_new: bool, failed: int) -> None:
            made = [result for _shot, result in cropped]
            if cropped:
                try:
                    if as_new:
                        tag_store().carry(cropped)             # a new photo has its screenshot's tags…
                    tag_store().add(made, [smart_crop.TAG])    # …and "cropped"
                except OSError as e:
                    QMessageBox.warning(self.window(), "Crop Out Screenshot Bars", f"Couldn't save the tags: {e}")
                tags_changed()
            if THUMBS is not None and not as_new:
                THUMBS.forget(made)
            self.grid.viewport().update()
            self.list.viewport().update()
            n = len(cropped)
            note = f"Cropped the bars off {n:,} screenshot{'s' if n != 1 else ''}"
            if as_new and n:
                note += " — saved beside the original" + ("s" if n != 1 else "")
            self._airdrop_noted(note + (f"; {failed:,} couldn't be." if failed else "."))

        win = smart_crop_window.SmartCropWindow(paths, self.settings, done, self.window())
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        _VIEWERS.append(win)
        win.destroyed.connect(lambda _=None, w=win: _VIEWERS.remove(w) if w in _VIEWERS else None)
        win.show()

    def erase_area(self, paths: list[str]) -> None:
        """Right-click ▸ Erase Area…: a watermark (or anything else) boxed on one photo, erased from all of
        them — replaced, or saved as new photos with the originals' tags; the results tagged "retouched"."""
        try:
            import retouch
        except ImportError:                      # numpy, added for this, not in an older mac/.venv yet
            QMessageBox.information(self.window(), "Erase Area", "Erase Area needs numpy. Quit Photo Browser for Mac and open "
                                    "“Photo Browser for Mac.command” again — it installs it — or run: "
                                    "mac/.venv/bin/pip install numpy")
            return
        photos = [p for p in paths if retouch.can_erase(p)]
        if not photos:
            QMessageBox.information(self.window(), "Erase Area", "None of these can be retouched here — JPEG, HEIC, "
                                    "PNG, WebP, TIFF and BMP photos can (HEIC needs pillow-heif; run mac/run.sh once).")
            return
        import erase_window

        def done(erased: list[tuple[str, str]], as_new: bool, untouched: int, failed: int) -> None:
            made = [result for _photo, result in erased]
            if erased:
                try:
                    if as_new:
                        tag_store().carry(erased)                  # a new photo has its original's tags…
                    tag_store().add(made, [retouch.ERASED_TAG])    # …and "retouched"
                except OSError as e:
                    QMessageBox.warning(self.window(), "Erase Area", f"Couldn't save the tags: {e}")
                tags_changed()
            if THUMBS is not None and not as_new:
                THUMBS.forget(made)
            self.grid.viewport().update()
            self.list.viewport().update()
            n = len(erased)
            note = f"Erased the area on {n:,} photo{'s' if n != 1 else ''}"
            if as_new and n:
                note += " — saved beside the original" + ("s" if n != 1 else "")
            if untouched:
                note += f"; no mark found on {untouched:,}"
            if failed:
                note += f"; {failed:,} couldn't be"
            self._airdrop_noted(note + ".")

        dlg = erase_window.EraseDialog(self.window(), photos, self.settings, done)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.open()

    # -- CapCut (capcut_window.py / capcut.py — clips out to the desktop editor, finished videos back)
    def _capcut_hooks(self):
        import capcut_window

        def thumb(p: str) -> QPixmap | None:
            try:
                return THUMBS.get(p, os.stat(p).st_mtime) if THUMBS is not None else None
            except OSError:
                return None

        def imported(paths: list[str]) -> None:
            tags_changed()
            n = len(paths)
            self._airdrop_noted(f"Brought {n:,} video{'s' if n != 1 else ''} in from CapCut, tagged “{capcut.TAG}”.")

        def cover(video: str, picture: str) -> None:
            """The cover CapCut saved beside an export is the cover of the video brought in (the picture itself
            stays on the Mac, so it's kept as a chosen cover)."""
            import folder_covers
            import item_covers
            item_covers.default(self.settings).set(video, folder_covers.picture_of(picture))
            covers_changed()

        return capcut_window.CapCutHooks(thumb=thumb, thumbs_ready=THUMBS.ready if THUMBS is not None else None,
                                         store=tag_store(), settings=self.settings, imported=imported, cover=cover)

    def send_to_capcut(self, paths: list[str]) -> None:
        """Right-click ▸ Send to CapCut: CapCut opened, and beside it a small tray with the clips in timeline order —
        dragged into CapCut in one go — that also brings CapCut's exports back onto the drive."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            clips = capcut.clips_in(paths)
        finally:
            QApplication.restoreOverrideCursor()
        if not clips:
            QMessageBox.information(self.window(), "CapCut", "There are no photos or videos here to send to CapCut.")
            return
        import capcut_window
        why = capcut.open_app()
        tray = capcut_window.CapCutTray(clips, self._capcut_hooks(), self.window())
        tray.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        _VIEWERS.append(tray)
        tray.destroyed.connect(lambda _=None, w=tray: _VIEWERS.remove(w) if w in _VIEWERS else None)
        tray.show()
        if why:
            tray.warn(why)

    def import_from_capcut(self, folder: str | None) -> None:
        """Right-click a folder ▸ CapCut ▸ Import from CapCut…: CapCut's finished videos, brought onto the drive."""
        import capcut_window
        capcut_window.CapCutImportDialog(folder or "", self._capcut_hooks(), self.window()).open()

    # -- Convert WebP to JPEG (webp_window.py / webp_convert.py)
    def convert_webp(self, paths: list[str]) -> None:
        """Right-click ▸ Convert WebP to JPEG…: every .webp photo selected, or in the selected folder (and its subfolders,
        if wanted), made a full-resolution, quality-95 JPEG beside it — the originals to the Trash if wanted, their
        tags and Favorites / To AI moving to the JPEG as for a move (kept originals: the JPEG gets their tags, as a
        copy does)."""
        import webp_window

        def done(result, moved: bool) -> None:
            pairs = result.converted
            gone = set(result.trashed)
            try:
                if pairs:
                    tag_store().carry(pairs)                                    # the JPEG has its WebP's tags…
                if gone:
                    tag_store().carry_labels([(s, d) for s, d in pairs if s in gone])    # …and, replacing it, its labels
                    tag_store().forget(list(gone))
            except OSError as e:
                QMessageBox.warning(self.window(), "Convert WebP to JPEG", f"Couldn't move the tags over: {e}")
            if pairs:
                tags_changed()
            n = len(pairs)
            note = f"Made {n:,} JPEG{'s' if n != 1 else ''} from WebP"
            if gone:
                note += "; the originals are in the Trash"
            if result.untrashed:
                note += f"; {len(result.untrashed):,} original(s) couldn't go to the Trash"
            if result.animated:
                note += f"; {len(result.animated):,} animated left as they are"
            if result.failed:
                note += f"; {len(result.failed):,} couldn't be"
            self._airdrop_noted(note + ".")

        dlg = webp_window.WebPDialog(self.window(), paths, self.settings,
                                     lambda p: MainWindow.trash_item(Path(p)), done)
        dlg.open()

    # -- Remove Watermark (watermark_window.py / watermark.py — one's own see-through mark, learned and taken out)
    def remove_watermark(self, paths: list[str]) -> None:
        """Right-click photos (or folders) ▸ Remove Watermark…: one's own see-through watermark — repeated over
        each piece, in other places and words on other pieces — learned from a box round one copy (or from
        the ones learned before) and taken back out of every photo; replaced, or saved as new photos with
        the originals' tags; the results tagged "retouched"."""
        try:
            import watermark
        except ImportError:                      # numpy, not in an older mac/.venv yet
            QMessageBox.information(self.window(), "Remove Watermark", "Remove Watermark needs numpy. Quit Photo Browser for "
                                    "Mac and open “Photo Browser for Mac.command” again — it installs it — or run: "
                                    "mac/.venv/bin/pip install numpy")
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            photos = watermark.photos_in(paths)
        finally:
            QApplication.restoreOverrideCursor()
        if not photos:
            QMessageBox.information(self.window(), "Remove Watermark", "No photos here can be retouched — JPEG, "
                                    "HEIC, PNG, WebP, TIFF and BMP photos can (HEIC needs pillow-heif; run "
                                    "mac/run.sh once).")
            return
        import watermark_window

        def done(written: list[tuple[str, str]], as_new: bool, untouched: int, failed: int) -> None:
            made = [result for _photo, result in written]
            if written:
                try:
                    if as_new:
                        tag_store().carry(written)                 # a new photo has its original's tags…
                    tag_store().add(made, [watermark.TAG])         # …and "retouched"
                except OSError as e:
                    QMessageBox.warning(self.window(), "Remove Watermark", f"Couldn't save the tags: {e}")
                tags_changed()
            if THUMBS is not None and not as_new:
                THUMBS.forget(made)
            media_info.forget(made)
            for w in list(_VIEWERS):                                   # a viewer showing one: read it afresh
                if hasattr(w, "reload"):
                    for path in made:
                        w.reload(path)
            self.grid.viewport().update()
            self.list.viewport().update()
            n = len(written)
            note = f"Took the watermark off {n:,} photo{'s' if n != 1 else ''}"
            if as_new and n:
                note += " — saved beside the original" + ("s" if n != 1 else "")
            if untouched:
                note += f"; none found on {untouched:,}"
            if failed:
                note += f"; {failed:,} couldn't be"
            self._airdrop_noted(note + ".")

        dlg = watermark_window.WatermarkDialog(self.window(), photos, self.settings, done)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.open()

    # -- Remove Objects (remove_window.py / inpaint.py — TouchRetouch on the Mac)
    def remove_objects(self, path: str) -> None:
        """Right-click a photo ▸ Remove Objects…: a lasso (or a brush) round anything, and it's filled in from the
        photo itself; saved in place or as a new photo with the original's tags, tagged "retouched"."""
        try:
            import remove_window
            import retouch
        except ImportError:                      # numpy, not in an older mac/.venv yet
            QMessageBox.information(self.window(), "Remove Objects", "Remove Objects needs numpy. Quit Photo Browser for Mac "
                                    "and open “Photo Browser for Mac.command” again — it installs it — or run: "
                                    "mac/.venv/bin/pip install numpy")
            return
        if not retouch.can_erase(path):
            QMessageBox.information(self.window(), "Remove Objects", "This photo can't be retouched here — JPEG, HEIC, "
                                    "PNG, WebP, TIFF and BMP photos can (HEIC needs pillow-heif; run mac/run.sh once).")
            return

        def done(written: str, as_new: bool) -> None:
            try:
                if as_new:
                    tag_store().carry([(path, written)])             # a new photo has its original's tags…
                tag_store().add([written], [retouch.ERASED_TAG])     # …and "retouched"
            except OSError as e:
                QMessageBox.warning(self.window(), "Remove Objects", f"Couldn't save the tags: {e}")
            tags_changed()
            if THUMBS is not None and not as_new:
                THUMBS.forget([written])
            media_info.forget([written])
            for w in list(_VIEWERS):                                   # a viewer showing it: read it afresh
                if hasattr(w, "reload"):
                    w.reload(written)
            self.grid.viewport().update()
            self.list.viewport().update()
            self._airdrop_noted(f"Saved “{os.path.basename(written)}”" + (" beside the original." if as_new else "."))

        dlg = remove_window.RemoveWindow(QApplication.activeWindow() or self.window(), path, self.settings, done)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.open()

    # -- Reframe (reframe_window.py / reframe.py — Apple's Reframe on the Mac, docs/reframe-plan.md)
    def reframe(self, path: str) -> None:
        """Right-click a photo ▸ Edit ▸ Reframe…: drag to move the point of view a little, as if the photo had
        been taken from a step to one side; what the camera never saw is filled in from the photo itself. Saved
        as a new photo beside the original with its tags, tagged "reframed"."""
        try:
            import reframe as rf
            import reframe_window
            import retouch
        except ImportError as e:                 # numpy, not in an older mac/.venv yet
            QMessageBox.information(self.window(), "Reframe", f"Reframe needs numpy ({e}). Quit "
                                    f"{app_identity.APP_NAME} and open “{app_identity.APP_NAME}.command” again — it "
                                    "installs it.")
            return
        if not retouch.can_erase(path):
            QMessageBox.information(self.window(), "Reframe", "This photo can't be reframed here — JPEG, HEIC, PNG, "
                                    "WebP, TIFF and BMP photos can (HEIC needs pillow-heif; run mac/run.sh once).")
            return

        def done(written: str) -> None:
            try:
                tag_store().carry([(path, written)])                 # the new photo has its original's tags…
                tag_store().add([written], [rf.TAG])                 # …and "reframed"
            except OSError as e:
                QMessageBox.warning(self.window(), "Reframe", f"Couldn't save the tags: {e}")
            tags_changed()
            media_info.forget([written])
            self.grid.viewport().update()
            self.list.viewport().update()
            self._airdrop_noted(f"Saved “{os.path.basename(written)}” beside the original.")

        dlg = reframe_window.ReframeWindow(QApplication.activeWindow() or self.window(), path, self.settings, done)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.open()

    # -- the photo editor (photo_editor_window.py / photo_edit.py / photo_text.py)
    def edit_photo(self, path: str) -> None:
        """Right-click a photo ▸ Edit ▸ Photo Editor… (⌘E), or ⋯ in the viewer: filters, adjustments, crop,
        retouch, face, text and frames; saved as a new photo, over the original, or saved and upscaled — with
        the original's metadata, dates and tags, tagged "edited"."""
        try:
            import photo_editor_window
        except ImportError as e:                 # numpy, not in an older mac/.venv yet
            QMessageBox.information(self.window(), "Edit Photo", f"The photo editor needs numpy ({e}). Quit "
                                    f"{app_identity.APP_NAME} and open “{app_identity.APP_NAME}.command” again — it "
                                    "installs it.")
            return
        if not photo_editor_window.can_edit(path):
            QMessageBox.information(self.window(), "Edit Photo", "This photo can't be edited here — JPEG, HEIC, PNG, "
                                    "WebP, TIFF and BMP photos can (HEIC needs pillow-heif; run mac/run.sh once).")
            return

        def done(written: str, as_new: bool, tags: list[str]) -> None:
            try:
                if as_new:
                    tag_store().carry([(path, written)])             # a new photo has its original's tags…
                if tags:
                    tag_store().add([written], tags)                 # …and "edited" (and "cropped", "upscaled")
            except OSError as e:
                QMessageBox.warning(self.window(), "Edit Photo", f"Couldn't save the tags: {e}")
            tags_changed()
            if THUMBS is not None and not as_new:
                THUMBS.forget([written])
            media_info.forget([written])
            for w in list(_VIEWERS):                                   # a viewer showing it: read it afresh
                if hasattr(w, "reload"):
                    w.reload(written)
            self.refresh()
            said = getattr(dlg, "said", "")
            self.note(f"Saved “{os.path.basename(written)}”" + (" beside the original." if as_new else ".")
                      + (" " + said if said else ""),
                      "Show" if as_new else "", (lambda: self.reveal(written)) if as_new else None)

        dlg = photo_editor_window.EditorWindow(QApplication.activeWindow() or self.window(), path, self.settings, done)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.show()

    def paste_edits(self, paths: list[str]) -> None:
        """Right-click photos ▸ Edit ▸ Paste Edits onto N Photos…: the edit copied in the photo editor (Edits ▾
        ▸ Copy Edits — its filter, adjustments, face sliders, blur and frame) put on every selected photo,
        saved as new photos beside them or over the originals; tags carried, tagged "edited"."""
        import photo_edit
        import photo_editor_window
        carried = photo_editor_window.copied_edit(self.settings)
        if carried is None:
            self.note("Nothing's been copied yet — open a photo in the editor (⌘E), then Edits ▾ ▸ Copy Edits.")
            return
        photos = [p for p in paths if not os.path.isdir(p) and photo_editor_window.can_edit(p)]
        if not photos:
            return
        n = len(photos)
        box = QMessageBox(self.window())
        box.setWindowTitle("Paste Edits")
        box.setText(f"Paste the copied edit onto {n:,} photo{'s' if n != 1 else ''}?")
        box.setInformativeText("Its filter, adjustments, face sliders, blur and frame — not its crop, brush strokes "
                               "or text. Save as New leaves the originals as they are.")
        new_btn = box.addButton("Save as New", QMessageBox.ButtonRole.AcceptRole)
        over_btn = box.addButton("Overwrite Originals", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(new_btn)
        box.exec()
        if box.clickedButton() not in (new_btn, over_btn):
            return
        as_new = box.clickedButton() is new_btn

        def done(made: list[tuple[str, str]], failed: list[tuple[str, str]], not_hdr: int) -> None:
            written = [w for _p, w in made]
            try:
                if as_new:
                    tag_store().carry(made)
                if written:
                    tag_store().add(written, [photo_edit.EDITED_TAG])
            except OSError as e:
                QMessageBox.warning(self.window(), "Paste Edits", f"Couldn't save the tags: {e}")
            tags_changed()
            if THUMBS is not None and not as_new:
                THUMBS.forget(written)
            media_info.forget(written)
            self.refresh()
            line = f"Edited {len(made):,} photo{'s' if len(made) != 1 else ''}" + \
                (" — saved beside the originals" if as_new and made else "")
            if not_hdr:
                line += f"; {not_hdr:,} HDR photo{'s' if not_hdr != 1 else ''} saved in standard range"
            if failed:
                line += f"; {len(failed):,} couldn't be ({failed[0][1]})"
            self.note(line + ".")

        run = photo_editor_window.PasteRun(self.window(), photos, carried, as_new, done)
        run.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        run.open()

    # -- collage (collage_window.py / collage.py)
    def make_collage(self, paths: list[str]) -> None:
        """Select 2–9 photos ▸ Make Collage…: layouts, shapes and sizes; saved beside the first photo with the
        oldest photo's date and place and every photo's tags, tagged "collage"."""
        try:
            import collage
            import collage_window
        except ImportError as e:
            QMessageBox.information(self.window(), "Make Collage", f"The collage maker needs numpy and Pillow ({e}).")
            return
        photos = [p for p in paths if not os.path.isdir(p) and collage.can_use(p)]
        if not collage.MIN_PHOTOS <= len(photos) <= collage.MAX_PHOTOS:
            QMessageBox.information(self.window(), "Make Collage", "Select two to nine photos to make a collage of them."
                                    + (f" ({len(photos)} are selected.)" if len(photos) > collage.MAX_PHOTOS else ""))
            return

        def done(written: str, sources: list[str], edit: bool) -> None:
            try:
                tag_store().carry([(src, written) for src in sources])      # every photo's tags…
                tag_store().add([written], [collage.COLLAGE_TAG])           # …and "collage"
            except OSError as e:
                QMessageBox.warning(self.window(), "Make Collage", f"Couldn't save the tags: {e}")
            tags_changed()
            self.refresh()
            self.note(f"Saved “{os.path.basename(written)}”.", "Show", lambda: self.reveal(written))
            if edit:
                QTimer.singleShot(0, lambda: self.edit_photo(written))

        dlg = collage_window.CollageWindow(QApplication.activeWindow() or self.window(), photos, self.settings, done)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.show()

    # -- AI upscale (ai_upscale.py / upscale_window.py — Real-ESRGAN on this Mac)
    def ai_upscale(self, paths: list[str]) -> None:
        """Right-click ▸ AI Upscale 2×: each photo upscaled 2× by Real-ESRGAN — in place, or saved as a new
        photo beside it with the same metadata, dates and tags (asked each time; last answer first) — and
        the result tagged "upscaled". Without an engine on this Mac yet, says how to get one (or lets one
        be picked)."""
        import ai_upscale
        import upscale_window
        photos = [p for p in paths if ai_upscale.can_upscale(p)]
        if not photos:
            QMessageBox.information(self.window(), "AI Upscale", "None of these can be upscaled here — JPEG, HEIC, "
                                    "PNG, WebP, TIFF and BMP photos can (HEIC needs pillow-heif; run mac/run.sh once).")
            return
        engine = ai_upscale.find_engine(self.settings.value("upscale/engine") or None)
        if engine is None:
            picked = upscale_window.ask_for_engine(self.window())
            if picked is None:
                return
            engine, chosen = picked
            self.settings.setValue("upscale/engine", chosen)
        try:
            texture = float(self.settings.value("upscale/texture", upscale_window.TEXTURE))
        except (TypeError, ValueError):
            texture = upscale_window.TEXTURE
        choice = upscale_window.ask_options(self.window(), photos, engine,
                                            str(self.settings.value("upscale/save", "new")),
                                            self.settings.value("upscale/model") or None, texture)
        if choice is None:
            return
        self.settings.setValue("upscale/save", choice.how)
        self.settings.setValue("upscale/model", choice.model)
        self.settings.setValue("upscale/texture", choice.texture)
        engine = ai_upscale.with_model(engine, choice.model)
        as_new = choice.how == "new"
        started = time.monotonic()

        def done(upscaled: list[tuple[str, str]], skipped: list[tuple[str, str]],
                 failed: list[tuple[str, str]]) -> None:
            made = [result for _photo, result in upscaled]
            if upscaled:
                try:
                    if as_new:
                        tag_store().carry(upscaled)                # a new photo has its original's tags…
                    tag_store().add(made, [ai_upscale.UPSCALED_TAG])   # …and "upscaled"
                except OSError as e:
                    QMessageBox.warning(self.window(), "AI Upscale", f"Couldn't save the tags: {e}")
                tags_changed()
            if THUMBS is not None and not as_new:
                THUMBS.forget(made)
            self.grid.viewport().update()
            self.list.viewport().update()
            note = f"Upscaled {len(upscaled):,} photo{'s' if len(upscaled) != 1 else ''} 2×"
            if as_new and upscaled:
                note += " — saved beside the original" + ("s" if len(upscaled) != 1 else "")
            secs = time.monotonic() - started
            note += f" in {secs / 60:.0f} min {secs % 60:.0f} s" if secs >= 60 else f" in {secs:.0f} s"
            if skipped:
                big = sum(1 for _p, why in skipped if why.startswith("too large"))
                if len(skipped) - big:
                    note += f"; {len(skipped) - big:,} already large (left as they were)"
                if big:
                    note += f"; {big:,} too large to upscale"
            if failed:
                note += f"; {len(failed):,} couldn't be"
            self._airdrop_noted(note + ".")

        run = upscale_window.UpscaleRun(self.window(), photos, engine, done, as_new=as_new, texture=choice.texture,
                                        lanes=ai_upscale.lanes(len(photos)), allow_large=choice.allow_large)
        run.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        run.open()

    # -- Restore and Upscale to PNG (photo_restore_window.py / photo_restore.py — small, compressed photos)
    def restore_upscale(self, paths: list[str]) -> None:
        """Right-click photos (or folders) ▸ Restore and Upscale to PNG…: the small, compressed photos among them
        cleaned of compression damage and enlarged without the "AI look", each saved as a new PNG beside it with
        the original's EXIF, profile, XMP and dates (photo_restore's notes). Here the PNGs get their originals'
        tags, and "upscaled"; the originals are left as they are."""
        import photo_restore
        import photo_restore_window
        targets = [p for p in paths if os.path.isdir(p) or photo_restore.can_restore(p)]
        if not targets:
            QMessageBox.information(self.window(), "Restore and Upscale to PNG", "None of these can be read here — "
                                    "JPEG, PNG, WebP, HEIC, TIFF and BMP photos can (HEIC needs pillow-heif; run "
                                    "mac/run.sh once).")
            return

        def done(made: list[tuple[str, str]], skipped: list[tuple[str, str]], failed: list[tuple[str, str]],
                 secs: float, plain_way: int) -> None:
            if made:
                try:
                    tag_store().carry(made)                                  # the PNG has its original's tags…
                    tag_store().add([new for _src, new in made], [photo_restore.TAG])       # …and "upscaled"
                except OSError as e:
                    QMessageBox.warning(self.window(), "Restore and Upscale to PNG", f"Couldn't save the tags: {e}")
                tags_changed()
            self.grid.viewport().update()
            self.list.viewport().update()
            n = len(made)
            note = f"Restored and upscaled {n:,} photo{'s' if n != 1 else ''} — PNG{'s' if n != 1 else ''} saved " \
                   f"beside the original{'s' if n != 1 else ''}"
            if n:
                note += f" in {secs / 60:.0f} min {secs % 60:.0f} s" if secs >= 60 else f" in {secs:.0f} s"
            if plain_way:
                note += f"; {plain_way:,} the plain way (no models)"
            if skipped:
                note += f"; {len(skipped):,} already large (left out)"
            if failed:
                note += f"; {len(failed):,} couldn't be"
            self._airdrop_noted(note + ".")

        dlg = photo_restore_window.RestoreDialog(self.window(), targets, self.settings, done)
        dlg.open()

    # -- video upscale (video_upscale_window.py / video_tools.py — the iPhone app's 1080p / 4K upscale)
    def upscale_videos(self, paths: list[str]) -> None:
        """Right-click ▸ Upscale Video…: each video upscaled to 1080p or 4K (never down), at its own frame rate
        or 30 / 60 — replacing it, or saved as a new video beside it with the same metadata, dates and tags —
        and the result tagged "upscaled"."""
        import video_tools
        import video_upscale_window
        videos = [p for p in paths if kind_of(p) == "video" and not os.path.isdir(p)]
        if not videos:
            return
        started = time.monotonic()

        def done(upscaled: list[tuple[str, str]], skipped: list[str], failed: list[str], as_new: bool) -> None:
            made = [result for _src, result in upscaled]
            if upscaled:
                try:
                    tag_store().carry([(a, b) for a, b in upscaled if a != b])     # a new video has its original's tags…
                    tag_store().add(made, [video_tools.SIZE_TAG])                   # …and "upscaled"
                except OSError as e:
                    QMessageBox.warning(self.window(), "Upscale Video", f"Couldn't save the tags: {e}")
                tags_changed()
            media_info.forget(made)
            if THUMBS is not None:
                THUMBS.forget(made)
            self.grid.viewport().update()
            self.list.viewport().update()
            note = f"Upscaled {len(upscaled):,} video{'s' if len(upscaled) != 1 else ''}"
            fresh = sum(1 for a, b in upscaled if a != b)
            if fresh and fresh == len(upscaled):
                note += " — saved beside the original" + ("s" if fresh != 1 else "")
            elif fresh:
                note += f" ({fresh:,} saved as new beside the original{'s' if fresh != 1 else ''})"
            secs = time.monotonic() - started
            note += f" in {secs / 60:.0f} min" if secs >= 90 else f" in {secs:.0f} s"
            if skipped:
                note += f"; {len(skipped):,} already that size (left as {'it was' if len(skipped) == 1 else 'they were'})"
            if failed:
                note += f"; {len(failed):,} couldn't be"
            self._airdrop_noted(note + ".")
            if failed:
                QMessageBox.warning(self.window(), "Upscale Video", "Couldn't upscale:\n\n" +
                                    "\n".join(os.path.basename(p) for p in failed[:15]) +
                                    (f"\n… and {len(failed) - 15:,} more" if len(failed) > 15 else "") +
                                    ("\n\n" + video_tools.problem if video_tools.problem else ""))

        dlg = video_upscale_window.VideoUpscaleDialog(self.window(), videos, self.settings, done)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        # a window of its own, not a sheet over the main window: a 4K upscale runs a long time, and the app stays
        # usable meanwhile (Quit asks while it's running — MainWindow.busy_windows)
        dlg.setWindowModality(Qt.WindowModality.NonModal)
        dlg.show()

    # -- stitch videos (stitch_window.py / video_stitch.py)
    def stitch_videos(self, paths: list[str]) -> None:
        """Select two or more videos ▸ Stitch Videos…: joined in the order chosen into one video beside the
        first — with the oldest clip's date, the place, and every clip's tags, tagged "stitched"."""
        import stitch_window
        import video_stitch
        videos = [p for p in paths if kind_of(p) == "video" and not os.path.isdir(p)]
        if len(videos) < 2:
            QMessageBox.information(self.window(), "Stitch Videos", "Select two or more videos to stitch them together.")
            return

        def done(written: str, sources: list[str], notes: list[str]) -> None:
            try:
                tag_store().carry([(src, written) for src in sources])          # every clip's tags…
                tag_store().add([written], [video_stitch.STITCHED_TAG])         # …and "stitched"
            except OSError as e:
                QMessageBox.warning(self.window(), "Stitch Videos", f"Couldn't save the tags: {e}")
            tags_changed()
            media_info.forget([written])
            self.refresh()
            line = f"Stitched {len(sources):,} videos into “{os.path.basename(written)}”"
            self.note(line + (" — but " + "; ".join(notes) if notes else "") + ".", "Show", lambda: self.reveal(written))

        dlg = stitch_window.StitchWindow(QApplication.activeWindow() or self.window(), videos, self.settings, done)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.open()

    # -- tags (shared with the Photo Browser app — see shared_tags.py)
    def _labels_menu(self, menu: QMenu, paths: list[str]) -> None:
        """Favorite / Unfavorite and To AI / Remove To AI — the iPhone app's labels, which the app shows too."""
        fav = bool(paths) and all("favorite" in labels_of(p) for p in paths)
        menu.addAction(glyph("heart" if fav else "heart.fill", THEME.secondary, 16), "Unfavorite" if fav else "Favorite",
                       lambda: self.set_label(paths, "favorite", not fav)).setShortcut(QKeySequence("Ctrl+Shift+F"))
        marked = self._all_to_delete(paths)
        menu.addAction(glyph("trash", THEME.secondary, 16), "Not To Delete" if marked else "To Delete",
                       lambda: self.set_to_delete(paths, not marked)).setShortcut(QKeySequence("Ctrl+Shift+X"))
        ai = bool(paths) and all("ai" in labels_of(p) for p in paths)
        menu.addAction(glyph("sparkles", THEME.secondary, 16), "Remove To AI" if ai else "To AI",
                       lambda: self.set_label(paths, "ai", not ai)).setShortcut(QKeySequence("Ctrl+Shift+A"))
        hid = bool(paths) and all(hidden_items.is_hidden(p) for p in paths)
        menu.addAction(glyph("eye", THEME.secondary, 16), "Show in Photo Browser" if hid else "Hide from Photo Browser",
                       lambda: self.set_app_hidden(paths, not hid)).setShortcut(QKeySequence("Ctrl+Shift+J"))
        person = self.person_of(paths)                     # in a folder named for someone: "this isn't her"
        if person is not None:
            menu.addAction(glyph("trash", THEME.secondary, 16), f"Not {person.first} — Remove and Remember…",
                           lambda: self.not_her(paths))

    def set_label(self, paths: list[str], label: str, on: bool) -> int:
        """Favorites / unfavorites (or To AI) the items; the iPhone app picks it up from the drive."""
        changing = [p for p in paths if (label in labels_of(p)) != on]      # the ones this changes: Undo's list
        try:
            n = tag_store().set_label(paths, label, on)
        except OSError as e:
            QMessageBox.warning(self.window(), shared_tags.LABEL_NAMES.get(label, label),
                                f"Couldn't save it to the drive: {e}")
            return 0
        if n:
            tags_changed()
            name = "favorite" if label == "favorite" else "To AI"
            what = f"{n:,} item{'s' if n != 1 else ''}"
            line = (f"{'Favorited' if on else 'Unfavorited'} {what}." if label == "favorite" else
                    f"{'Added' if on else 'Removed'} {what} {'to' if on else 'from'} {name}.")

            def undo() -> str:
                tag_store().set_label(changing, label, not on)
                tags_changed()
                return f"{'Unfavorited' if on else 'Favorited'} {what} again." if label == "favorite" else \
                    f"{'Removed' if on else 'Added'} {what} {'from' if on else 'to'} {name} again."
            self._undoable(("Favorite" if on else "Unfavorite") if label == "favorite" else
                           ("To AI" if on else "Remove To AI"), undo, line)
        return n

    def _undoable(self, title: str, undo, line: str) -> None:
        """Notes something that can be taken back (Edit ▸ Undo, ⌘Z) and says it, with an Undo button."""
        win = self.window()
        if isinstance(win, MainWindow):
            item = win.undo.push(title, undo)
            self.note(line, "Undo", lambda: win.undo_this(item))     # this toast's Undo takes *this* back
        else:
            self.note(line)

    @staticmethod
    def _all_to_delete(paths: list[str]) -> bool:
        return bool(paths) and all(any(t.casefold() == TO_DELETE_TAG for t in tag_store().tags(p, fresh=False))
                                   for p in paths)

    def set_tag(self, paths: list[str], tag: str, on: bool) -> int:
        """One tag on (or off) the items — the viewer's A / B / H keys. Quiet (the viewer says it); ⌘Z takes it back."""
        items = [p for p in paths if shared_tags.taggable(p)
                 and any(t.casefold() == tag.casefold() for t in tag_store().tags(p, fresh=False)) != on]
        if not items:
            return 0
        try:
            n = tag_store().add(items, [tag]) if on else tag_store().remove(items, [tag])
        except OSError as e:
            QMessageBox.warning(self.window(), "Tags", f"Couldn't save the tag: {e}")
            return 0
        if on:
            tagged_by_hand(items, [tag])
        tags_changed()
        self.grid.viewport().update()
        self.list.viewport().update()

        def undo() -> str:
            (tag_store().remove if on else tag_store().add)(items, [tag])
            tags_changed()
            return f"“{tag}” {'taken off' if on else 'put back on'} again."
        win = self.window()
        if isinstance(win, MainWindow):
            win.undo.push(f"Tag “{tag}”" if on else f"Untag “{tag}”", undo)
        return n

    def set_tags_many(self, plan: dict) -> int:
        """Several tags at once, each on its own photos ({tag: [paths]} — Identify Players) as one step: one ⌘Z
        takes every one of them back. Returns how many photos got a tag they didn't have."""
        return self.retag(plan, {})[0]

    def retag(self, add: dict, remove: dict, whose: str = "player") -> tuple[int, int]:
        """Tags put on and taken off together ({tag: [paths]} each — Identify Players: a player's tag onto her
        photos, and off the ones the person said aren't her) as **one** step: one ⌘Z puts all of it back as it
        was. Only photos that change are touched. Returns (photos given a tag, photos that lost one)."""
        def has(p: str, tag: str) -> bool:
            return any(t.casefold() == tag.casefold() for t in tag_store().tags(p, fresh=False))
        added: list[tuple[str, list[str]]] = []
        removed: list[tuple[str, list[str]]] = []
        try:
            for tag, paths in add.items():
                items = [p for p in dict.fromkeys(paths) if shared_tags.taggable(p) and not has(p, tag)]
                if items:
                    tag_store().add(items, [tag])
                    added.append((tag, items))
            for tag, paths in remove.items():
                items = [p for p in dict.fromkeys(paths) if shared_tags.taggable(p) and has(p, tag)]
                if items:
                    tag_store().remove(items, [tag])
                    removed.append((tag, items))
        except OSError as e:
            QMessageBox.warning(self.window(), "Tags", f"Couldn't save the tags: {e}")
        if not added and not removed:
            return 0, 0
        tags_changed()
        self.grid.viewport().update()
        self.list.viewport().update()
        n = sum(len(items) for _t, items in added)
        m = sum(len(items) for _t, items in removed)

        def undo() -> str:
            for tag, items in added:
                tag_store().remove(items, [tag])
            for tag, items in removed:
                tag_store().add(items, [tag])
            tags_changed()
            if not n:
                return f"The tag is back on {m:,} photo{'' if m == 1 else 's'}."
            if whose != "player":               # (Identify Outfits: tags, not people)
                return (f"{len(added)} tag{'s' if len(added) != 1 else ''} taken off again ({n:,} in all)"
                        + (f", and put back on {m:,}" if m else "") + ".")
            return (f"{len(added)} player{'s’' if len(added) != 1 else '’s'} tags taken off {n:,} photos again"
                    + (f", and put back on {m:,}" if m else "") + ".")
        win = self.window()
        if isinstance(win, MainWindow):
            win.undo.push(f"Tag {n:,} Photos" if n else f"Untag {m:,} Photos", undo)
        return n, m

    def set_to_delete(self, paths: list[str], on: bool, quiet: bool = False) -> int:
        """To Delete (beside Favorite; ⇧⌘X): the "to-delete" tag on the items, or off — so they can be gone through
        later (sidebar ▸ Tags ▸ to-delete, or search tag:to-delete) and deleted then. Nothing is deleted here. The
        tag reaches the iPhone app through the drive's shared tags. Undo puts back what was there."""
        items = [p for p in paths if shared_tags.taggable(p)]
        changing = [p for p in items if self._all_to_delete([p]) != on]
        if not changing:
            return 0
        try:
            n = tag_store().add(changing, [TO_DELETE_TAG]) if on else tag_store().remove(changing, [TO_DELETE_TAG])
        except OSError as e:
            QMessageBox.warning(self.window(), "To Delete", f"Couldn't save the tag: {e}")
            return 0
        tags_changed()
        self.grid.viewport().update()
        self.list.viewport().update()
        what = f"{len(changing):,} item{'s' if len(changing) != 1 else ''}"
        line = f"Marked {what} To Delete (tagged “{TO_DELETE_TAG}”)." if on else f"{what.capitalize()} no longer To Delete."

        def undo() -> str:
            if on:
                tag_store().remove(changing, [TO_DELETE_TAG])
            else:
                tag_store().add(changing, [TO_DELETE_TAG])
            tags_changed()
            return f"{what.capitalize()} {'no longer' if on else 'marked'} To Delete again."
        if quiet:                                       # (the viewer says it itself; ⌘Z still takes it back)
            win = self.window()
            if isinstance(win, MainWindow):
                win.undo.push("To Delete" if on else "Not To Delete", undo)
        else:
            self._undoable("To Delete" if on else "Not To Delete", undo, line)
        return n

    def set_app_hidden(self, paths: list[str], on: bool, quiet: bool = False) -> int:
        """Hides the items from Photo Browser (or shows them again) — never deleted or moved: hidden_items.py.
        Undo puts back what was there."""
        changing = [p for p in paths if hidden_items.is_hidden(p) != on]
        if not changing:
            return 0
        try:
            n = hidden_items.set_hidden(changing, on)
        except OSError as e:
            QMessageBox.warning(self.window(), "Hide", f"Couldn't save that on the drive: {e}")
            return 0
        app_hidden_changed()
        what = f"{len(changing):,} item{'s' if len(changing) != 1 else ''}"
        line = (f"Hid {what} from Photo Browser — still on the drive (sidebar ▸ Hidden Items shows them)." if on
                else f"{what.capitalize()} shown in Photo Browser again.")

        def undo() -> str:
            hidden_items.set_hidden(changing, not on)
            app_hidden_changed()
            return f"{what.capitalize()} {'shown' if on else 'hidden'} again."
        if not quiet:
            self._undoable("Hide" if on else "Show", undo, line)
        else:
            win = self.window()
            if isinstance(win, MainWindow):
                win.undo.push("Hide" if on else "Show", undo)
        return n

    def toggle_app_hidden(self) -> None:
        """⇧⌘J: Hide from Photo Browser for the selection — or show it again when every item is hidden."""
        paths = self.selected_paths()
        if paths:
            self.set_app_hidden(paths, not all(hidden_items.is_hidden(p) for p in paths))

    def toggle_to_delete(self) -> None:
        """⇧⌘X: To Delete for the selection — off when every selected item is already marked."""
        paths = self.selected_paths()
        if paths:
            self.set_to_delete(paths, not self._all_to_delete(paths))

    def toggle_label(self, label: str) -> None:
        """⇧⌘F / ⇧⌘A: on for the selection — off when every selected item already has it."""
        paths = self.selected_paths()
        if paths:
            self.set_label(paths, label, not all(label in labels_of(p) for p in paths))

    def _tags_menu(self, menu: QMenu, paths: list[str]) -> None:
        """Right-click ▸ Tags: "Add Tags…", then every tag — ticked when every selected item has it; choosing
        one puts it on all of them, or takes it off when they all have it. A folder gets the tag itself,
        and is asked whether the files inside go too."""
        sub = menu.addMenu(glyph("tag", THEME.secondary, 16), "Tags")
        sub.addAction("Add Tags…", self.edit_tags).setShortcut(QKeySequence("Ctrl+T"))
        items = [p for p in paths if shared_tags.taggable(p)]
        have = tag_counts(items)
        names = tag_store().names()
        if names:
            sub.addSeparator()
            for name in names[:80]:
                n = have.get(shared_tags.fold(name), (name, 0))[1]
                label = name + (f"  ({n} of {len(items)})" if 0 < n < len(items) else "")
                act = sub.addAction(tag_dot(name), label)
                act.setCheckable(True)
                act.setChecked(bool(items) and n == len(items))
                act.triggered.connect(lambda _=False, name=name: self.tag_items(paths, name))
            if len(names) > 80:
                sub.addAction(f"… {len(names) - 80} more — Add Tags…", self.edit_tags)
        if have or any(os.path.isdir(p) for p in items):
            sub.addSeparator()
            sub.addAction("Remove All Tags…", lambda: self.clear_tags(paths))

    def _with_inside(self, paths: list[str], then, ask) -> None:
        """Folders among `paths`: find the files inside them (on a thread), let `ask(folders, inside)` put
        the question — it returns the files that go too, or None to cancel — then `then(items, inside)`.
        No folders: straight to `then(items, [])`."""
        items = [p for p in paths if shared_tags.taggable(p)]
        folders = [p for p in items if os.path.isdir(p)]
        if not folders:
            then(items, [])
            return
        self._airdrop_noted(f"Finding the files in {describe_items(folders)}…")

        def found(inside: list[str], _n: int) -> None:
            self.update_status()
            chosen = ask(folders, inside)
            if chosen is not None:
                then(items, chosen)
        expand_files(folders, found)

    def edit_tags(self) -> None:
        """⌘T: the Tags window for the selection. Folders get tags themselves — and, if wanted, so do the
        files inside them (asked first)."""
        paths = self.selected_paths()
        if not paths:
            self._airdrop_noted("Select files or folders to tag, then press ⌘T.")
            return

        def ask(folders: list[str], inside: list[str]) -> list[str] | None:
            if not inside:
                return []
            what = describe_items(folders)
            yes = ask_inside(self.window(), folders, len(inside),
                             f"Tag {what} only, or {'it' if len(folders) == 1 else 'them'} and the files inside?",
                             "Tags")
            return None if yes is None else inside if yes else []
        self._with_inside(paths, self._open_tags, ask)

    def _open_tags(self, items: list[str], inside: list[str]) -> None:
        if not items:
            self.note("There's nothing to tag in what's selected.")
            return
        TagDialog(self.window(), items + inside, describe_items(items, len(inside))).open()
        self.update_status()

    def tag_items(self, paths: list[str], name: str, remove: bool | None = None) -> None:
        """Puts `name` on every selected item — folders themselves included — or takes it off when they all
        have it (`remove` None), or as told. For folders, asks whether the files inside go too."""
        items = [p for p in paths if shared_tags.taggable(p)]
        if remove is None:
            remove = bool(items) and all(has_tag(p, name) for p in items)

        def ask(folders: list[str], inside: list[str]) -> list[str] | None:
            inside = [f for f in inside if has_tag(f, name) == remove]      # the ones it would change
            if not inside:
                return []
            what = describe_items(folders)
            q = (f"Also take “{name}” off the files inside {what} that have it?" if remove else
                 f"Also tag the files inside {what} “{name}”?")
            yes = ask_inside(self.window(), folders, len(inside), q, "Remove Tag" if remove else "Tag")
            return None if yes is None else inside if yes else []

        def apply(items: list[str], inside: list[str]) -> None:
            if not remove and inside:                      # "and the items inside" is about the folder: a photo
                import refusals                            # remembered as not this person stays untagged
                out = refusals.kept_out(inside, [name])
                inside = [p for p in inside if p not in out]
            targets = items + inside
            if not targets:
                return
            changing = [p for p in targets if has_tag(p, name) == remove]    # the ones this changes: Undo's list
            try:
                n = tag_store().remove(targets, [name]) if remove else tag_store().add(targets, [name])
            except OSError as e:
                QMessageBox.warning(self.window(), "Tags", f"Couldn't save the tags: {e}")
                return
            if not remove:
                tagged_by_hand(items, [name])              # (only what was tagged itself is "the later word")
            tags_changed()
            what = f"{n:,} item{'s' if n != 1 else ''}"
            if not n:
                self.note(f"None of those have “{name}”." if remove else f"Those already have “{name}”.")
                return

            def undo() -> str:
                (tag_store().add if remove else tag_store().remove)(changing, [name])
                tags_changed()
                search_query.NAMES.forget()
                return f"Put “{name}” back on {what}." if remove else f"Took “{name}” off {what} again."
            self._undoable(f"Remove Tag “{name}”" if remove else f"Tag “{name}”", undo,
                           f"Removed “{name}” from {what}." if remove else f"Tagged {what} “{name}”.")
        self._with_inside(paths, apply, ask)

    def toggle_tag(self, paths: list[str], name: str) -> None:
        self.tag_items(paths, name)

    def clear_tags(self, paths: list[str]) -> None:
        """Every tag off the selected items; for folders, asked whether the files inside lose theirs too."""
        asked = []

        def ask(folders: list[str], inside: list[str]) -> list[str] | None:
            inside = [f for f in inside if tag_store().tags(f, fresh=False)]
            if not inside:
                return []
            asked.append(True)
            yes = ask_inside(self.window(), folders, len(inside),
                             f"Also take every tag off the files inside {describe_items(folders)}?", "Remove All Tags")
            return None if yes is None else inside if yes else []

        def apply(items: list[str], inside: list[str]) -> None:
            tagged = [p for p in items if tag_store().tags(p, fresh=False)] + inside
            if not tagged:
                self._airdrop_noted("None of these has tags.")
                return
            if len(tagged) > 1 and not asked and QMessageBox.question(
                    self.window(), "Remove All Tags",
                    f"Take every tag off these {len(tagged):,} items?") != QMessageBox.StandardButton.Yes:
                return
            try:
                n = tag_store().clear(tagged)
            except OSError as e:
                QMessageBox.warning(self.window(), "Tags", f"Couldn't save the tags: {e}")
                return
            tags_changed()
            self._airdrop_noted(f"Removed the tags from {n:,} item{'s' if n != 1 else ''}.")
        self._with_inside(paths, apply, ask)

    def on_scores_changed(self) -> None:
        """Reaction scores were written (Get Reaction Scores, a SimpCity download): a view sorted by them
        sorts again with the new ones; the tiles' scores repaint."""
        if self.current_sort()[0] == "reactions":
            self.model.forget_keys()
            self.model.invalidate()
        self.grid.viewport().update()
        self.list.viewport().update()

    def on_tags_changed(self) -> None:
        """Tags changed (here, in the other pane, the sidebar or a transfer): repaint; a tag's collection
        drops the files that no longer carry it."""
        self.grid.viewport().update()
        self.list.viewport().update()
        if self.tag_filter:                                 # the chosen tags: what carries them now
            self._apply_tag_filter()
        if self.folder_fav_key or self.label_filter_key:   # favorited, unfavorited, tagged, untagged: it comes or goes
            self.model.invalidateFilter()
        if self.location.startswith(TAG):
            tag = self.location[len(TAG):]
            if self.results.remove_where(lambda path: not has_tag(path, tag)):
                self.model.forget_keys()
        elif self.location.startswith(LABEL):
            label = self.location[len(LABEL):]
            if self.results.remove_where(lambda path: label not in labels_of(path)):
                self.model.forget_keys()
        self.update_status()


# ============================================================================ tags window


class FlowLayout(QLayout):
    """Lays its widgets out left to right, wrapping onto new lines — the tag chips."""

    def __init__(self, parent: QWidget | None = None, spacing: int = 6) -> None:
        super().__init__(parent)
        self._items = []
        self._gap = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, i: int):  # noqa: N802
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i: int):  # noqa: N802
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._place(QRect(0, 0, width, 0), move=False)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._place(rect, move=True)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802
        size = QSize()
        for it in self._items:
            size = size.expandedTo(it.minimumSize())
        return size

    def _place(self, rect: QRect, move: bool) -> int:
        x, y, line = rect.x(), rect.y(), 0
        for it in self._items:
            hint = it.sizeHint()
            if x + hint.width() > rect.right() + 1 and line > 0:
                x, y, line = rect.x(), y + line + self._gap, 0
            if move:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._gap
            line = max(line, hint.height())
        return y + line - rect.y()


class _TagCompleter(QCompleter):
    """Suggests a known tag for the part after the last comma, and keeps what's before it."""

    def splitPath(self, path: str) -> list[str]:  # noqa: N802
        return [path.split(",")[-1].strip()]

    def pathFromIndex(self, index) -> str:  # noqa: N802
        before = self.widget().text().rsplit(",", 1)
        return (before[0] + ", " if len(before) == 2 else "") + super().pathFromIndex(index)


class TagDialog(QDialog):
    """The tags of a set of files and folders (⌘T). Type new ones — several at once with commas,
    suggestions as you type — and press Return; or click any tag below to put it on every item, and click
    it again to take it off (a tag only some of them have shows "3/12" and goes on all of them). Every
    change is saved at once: on a drive to its tag file, which Photo Browser on the iPhone syncs with."""

    def __init__(self, parent: QWidget, files: list[str], what: str) -> None:
        super().__init__(parent)
        self.files = files                                 # files and folders — each gets the tags itself
        self.noun = "item" if any(os.path.isdir(f) for f in files) else "file"
        self._have: dict[str, tuple[str, int]] | None = None
        self.setWindowTitle("Tags")
        self.setMinimumWidth(480)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(10)
        top = QHBoxLayout()
        icon = QLabel()
        icon.setPixmap(glyph("tag", THEME.accent, 22).pixmap(22, 22))
        top.addWidget(icon)
        title = QLabel(f"Tags for {what}", objectName="SheetTitle")
        title.setWordWrap(True)
        top.addWidget(title, 1)
        lay.addLayout(top)
        self.field = QLineEdit(objectName="TagField")
        self.field.setPlaceholderText("Add tags — separate several with commas, then press Return")
        self.completer = _TagCompleter(tag_store().names(), self)
        self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.field.setCompleter(self.completer)
        self.field.returnPressed.connect(self._return)
        self.field.textChanged.connect(lambda _t: self._fill())
        lay.addWidget(self.field)
        self.hint = QLabel(objectName="TagHint")
        lay.addWidget(self.hint)
        self.box = QWidget(objectName="TagBox")
        self.flow = FlowLayout(self.box, 6)
        scroll = QScrollArea(objectName="TagScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(self.box)
        scroll.setMinimumHeight(110)
        scroll.setMaximumHeight(260)
        lay.addWidget(scroll, 1)
        where = QLabel(self._where(), objectName="SheetSub")
        where.setWordWrap(True)
        lay.addWidget(where)
        buttons = QHBoxLayout()
        self.clear_btn = QPushButton("Remove All Tags", objectName="Danger")
        self.clear_btn.setAutoDefault(False)              # Return belongs to the field (add, or Done when empty)
        self.clear_btn.clicked.connect(self._clear)
        buttons.addWidget(self.clear_btn)
        buttons.addStretch(1)
        done = QPushButton("Done", objectName="Primary")
        done.setAutoDefault(False)
        done.clicked.connect(self.accept)
        buttons.addWidget(done)
        lay.addLayout(buttons)
        self._fill()
        self.field.setFocus()

    def _where(self) -> str:
        folders = {os.path.dirname(f) for f in self.files}
        drives = sorted({volume_name(Path(d)) for d in folders if is_external(Path(d))})
        if drives:
            return (f"Saved on “{'”, “'.join(drives)}” — Photo Browser on the iPhone picks them up the next time "
                    "it opens the drive, and tags added there show up here.")
        return (f"These {self.noun}s are on this Mac: their tags go along when Photo Browser for Mac moves or copies them onto "
                "the drive, and from there to the iPhone.")

    def _fill(self) -> None:
        while self.flow.count():
            item = self.flow.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()                       # gone now, not when the event loop gets to it
                item.widget().deleteLater()
        total = len(self.files)
        if self._have is None:                             # counted once per change, not per keystroke
            self._have = tag_counts(self.files)
        have = self._have
        typed = shared_tags.fold(self.field.text().split(",")[-1].strip())
        on = sorted(have.values(), key=lambda x: (-x[1], x[0].casefold()))
        others = [n for n in tag_store().names() if shared_tags.fold(n) not in have]
        shown = 0
        for name, n in [(name, n) for name, n in on] + [(name, 0) for name in others]:
            if typed and typed not in shared_tags.fold(name):
                continue
            b = QToolButton(objectName="TagChip")
            b.setIcon(tag_dot(name))
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            if n == total:
                b.setText(f"{name}  ✕")
                b.setProperty("state", "on")
                b.setToolTip(f"Remove “{name}”" + ("" if total == 1 else f" from all {total:,} {self.noun}s"))
            elif n:
                b.setText(f"{name}  {n}/{total}")
                b.setProperty("state", "part")
                b.setToolTip(f"{n:,} of the {total:,} {self.noun}s have “{name}” — click to put it on all of them")
            else:
                b.setText(name)
                b.setProperty("state", "off")
                b.setToolTip(f"Add “{name}”" + ("" if total == 1 else f" to all {total:,} {self.noun}s"))
            b.clicked.connect(lambda _=False, name=name, all_on=(n == total): self._toggle(name, all_on))
            self.flow.addWidget(b)
            shown += 1
        if not shown:
            empty = QLabel("No tags yet — type one above and press Return." if not typed else
                           "No tag like that yet — press Return to add it.", objectName="TagHint")
            self.flow.addWidget(empty)
        self.hint.setText(f"Click a tag to put it on every {self.noun} — ✕ takes it off:" if have else
                          "Click a tag to add it:" if others else "")
        self.hint.setVisible(bool(have or others))
        self.clear_btn.setEnabled(bool(have))
        self.box.updateGeometry()

    def _apply(self, change) -> None:
        try:
            change()
        except OSError as e:
            QMessageBox.warning(self, "Tags", f"Couldn't save the tags: {e}")
            return
        tags_changed()
        self._have = None
        model = self.completer.model()
        if isinstance(model, QStringListModel):
            model.setStringList(tag_store().names())
        self._fill()

    def _toggle(self, name: str, all_on: bool) -> None:
        if all_on:
            self._apply(lambda: tag_store().remove(self.files, [name]))
        else:
            self._apply(lambda: (tag_store().add(self.files, [name]), tagged_by_hand(self.files, [name]))[0])

    def _return(self) -> None:
        if self.completer.popup().isVisible():
            return                                         # Return picked a suggestion — press it again to add
        tags = shared_tags.split_tags(self.field.text())
        if not tags:
            self.accept()                                  # an empty field: Return is Done
            return
        self.field.clear()
        self._apply(lambda: (tag_store().add(self.files, tags), tagged_by_hand(self.files, tags))[0])

    def _clear(self) -> None:
        if len(self.files) > 1 and QMessageBox.question(
                self, "Remove All Tags", f"Take every tag off these {len(self.files):,} {self.noun}s?") \
                != QMessageBox.StandardButton.Yes:
            return
        self._apply(lambda: tag_store().clear(self.files))


# ============================================================================ sidebar


PATH_ROLE, EJECT_ROLE = 256, 257          # Qt.UserRole, Qt.UserRole + 1


class SidebarDelegate(QStyledItemDelegate):
    """Finder sidebar rows: full-width rounded highlight, icon, name, and an eject button for drives."""

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(0, 30 if index.data(PATH_ROLE) is None else 28)

    def paint(self, p: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        r = option.rect
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if index.data(PATH_ROLE) is None:                       # section heading — a click folds it away
            f = QFont(option.font)
            f.setBold(True)
            f.setPointSizeF(max(8.0, f.pointSizeF() - 2))
            p.setFont(f)
            hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
            p.setPen(QColor(THEME.text if hover else THEME.secondary))
            p.drawText(r.adjusted(10, 0, -24, -4), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
                       index.data(Qt.ItemDataRole.DisplayRole))
            tree = self.parent()
            if index.data(SECTION_ROLE) and isinstance(tree, QTreeView):
                # Finder's way: the chevron shows on hover, and always while the section is folded (so it's
                # clear something is put away there).
                open_ = tree.isExpanded(index)
                if hover or not open_:
                    pen = QPen(QColor(THEME.secondary if hover else THEME.tertiary), 1.5, Qt.PenStyle.SolidLine,
                               Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                    p.setPen(pen)
                    cx, cy = r.right() - 14.0, r.bottom() - 10.0
                    if open_:
                        p.drawPolyline([QPointF(cx - 4, cy - 2), QPointF(cx, cy + 2), QPointF(cx + 4, cy - 2)])
                    else:
                        p.drawPolyline([QPointF(cx - 2, cy - 4), QPointF(cx + 2, cy), QPointF(cx - 2, cy + 4)])
            p.restore()
            return
        row = QRectF(r).adjusted(0, 1, 0, -1)
        radius = glass.ROW if getattr(THEME, "glass", False) else 6     # concentric with the glass panel
        tree = self.parent()
        if isinstance(tree, SidebarTree) and tree.drop_path and index.data(PATH_ROLE) == tree.drop_path:
            p.setPen(QPen(QColor(THEME.accent), 1.5))           # a tag files are being dragged onto
            p.setBrush(QColor(THEME.accent).lighter(170) if not THEME.dark else QColor(10, 132, 255, 60))
            p.drawRoundedRect(row.adjusted(1, 0, -1, 0), radius, radius)
        elif option.state & QStyle.StateFlag.State_Selected:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(THEME.select_bg))
            p.drawRoundedRect(row, radius, radius)
        elif option.state & QStyle.StateFlag.State_MouseOver:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(THEME.hover))
            p.drawRoundedRect(row, radius, radius)
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        if isinstance(icon, QIcon):
            icon.paint(p, QRect(r.x() + 8, r.center().y() - 9, 18, 18))
        eject = bool(index.data(EJECT_ROLE))
        count = index.data(COUNT_ROLE)
        count_text = f"{count:,}" if isinstance(count, int) else ""
        count_w = QFontMetrics(option.font).horizontalAdvance(count_text) + 10 if count_text else 0
        width = r.width() - 36 - (28 if eject else 6) - count_w
        p.setPen(QColor(THEME.text) if index.flags() & Qt.ItemFlag.ItemIsSelectable else QColor(THEME.secondary))
        text = QFontMetrics(option.font).elidedText(index.data(Qt.ItemDataRole.DisplayRole), Qt.TextElideMode.ElideRight, width)
        p.drawText(QRect(r.x() + 34, r.y(), width, r.height()), Qt.AlignmentFlag.AlignVCenter, text)
        if count_text:
            p.setPen(QColor(THEME.secondary))
            p.drawText(QRect(r.right() - count_w - 4, r.y(), count_w, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, count_text)
        if eject:
            glyph("eject", THEME.secondary, 14).paint(p, QRect(r.right() - 24, r.center().y() - 7, 14, 14))
        p.restore()


class SidebarTree(QTreeWidget):
    """The sidebar's rows. Files dragged onto a tag (from either pane or the Finder) get that tag."""

    eject = Signal(str)
    tag_drop = Signal(str, list)          # tag, the paths dropped on it
    drop_path: str | None = None

    def mousePressEvent(self, event) -> None:  # noqa: N802
        idx = self.indexAt(event.position().toPoint())
        if idx.isValid() and idx.data(EJECT_ROLE) and event.position().x() >= self.visualRect(idx).right() - 30:
            self.eject.emit(idx.data(PATH_ROLE))
            event.accept()
            return
        super().mousePressEvent(event)

    def _tag_at(self, event) -> str | None:
        idx = self.indexAt(event.position().toPoint())
        path = idx.data(PATH_ROLE) if idx.isValid() else None
        return path if isinstance(path, str) and (path.startswith(TAG) or path.startswith(LABEL)) else None

    def _set_drop(self, path: str | None) -> None:
        if path != self.drop_path:
            self.drop_path = path
            self.viewport().update()

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        tag = self._tag_at(event) if event.mimeData().hasUrls() else None
        self._set_drop(tag)
        if tag:
            event.setDropAction(Qt.DropAction.CopyAction)     # never let the source "move" anything
            event.accept()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._set_drop(None)
        event.accept()

    def dropEvent(self, event) -> None:  # noqa: N802
        tag = self._tag_at(event)
        self._set_drop(None)
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if not tag or not paths:
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        QTimer.singleShot(0, lambda: self.tag_drop.emit(tag, paths))


REVEAL_ROLE = 258                         # a sidebar row that reveals its folder (selects it in its parent)
SECTION_ROLE = 260                        # a sidebar heading's lasting name ("hdr", "tags"…) — what's kept folded
SIDEBAR_FOLDED = "sidebar/collapsed"      # the headings folded away (remembered)
FOLDED_AT_FIRST = ("hdr", "empty")        # long lists that start folded
COUNT_ROLE = 259                          # a number shown at the row's right end (a tag's files)
FILTER_ROLE = 262                         # "tag" / "clear" / "mode": a row of the folder's Tags (§6ce), not a place


class Sidebar(QWidget):
    navigate = Signal(str)
    eject = Signal(str)
    reveal = Signal(str)
    tag_drop = Signal(str, list)          # tag, paths dropped on it
    tag_renamed = Signal(str, str)        # old, new
    tag_toggle = Signal(str)              # a tag of the folder's clicked: on or off as a filter of the listing
    tag_any = Signal(bool)                # Match Any (True) / Match All the chosen tags
    tag_clear = Signal()                  # every chosen tag off

    def __init__(self) -> None:
        super().__init__(objectName="Sidebar")
        self._tag_folder: str | None = None    # the active pane's folder: its tags are listed (None: every tag)
        self._tag_chosen: list[str] = []
        self._tag_match_any = False
        self.empty: list[str] = []              # the empty folders found under empty_roots()
        self._empty_scan: EmptyFolderScanner | None = None
        self._empty_found: list[str] = []
        self._hdr_stop: threading.Event | None = None      # the HDR Videos scan under way (hdr_videos.py)
        self._hdr_roots: list[str] = []                    # the drives it last looked through
        self._hdr_done = _HDRSignals()
        self._hdr_done.done.connect(self._hdr_finished, Qt.ConnectionType.QueuedConnection)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 8)
        self.tree = SidebarTree(objectName="SidebarTree")
        self.tree.setHeaderHidden(True)
        self.tree.setColumnCount(1)
        self.tree.setIndentation(0)
        self.tree.setRootIsDecorated(False)
        self.tree.setItemDelegate(SidebarDelegate(self.tree))
        self.tree.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.tree.setMouseTracking(True)
        self.tree.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.tree.itemClicked.connect(self._clicked)
        self.tree.setExpandsOnDoubleClick(False)         # a heading folds on one click (`_clicked`)
        self.tree.setAnimated(not reduce_motion())
        self.tree.collapsed.connect(lambda _i: self.tree.viewport().update())
        self.tree.expanded.connect(lambda _i: self.tree.viewport().update())
        self.tree.eject.connect(self.eject.emit)
        self.tree.setAcceptDrops(True)
        self.tree.viewport().setAcceptDrops(True)
        self.tree.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.tree.tag_drop.connect(self.tag_drop.emit)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self._tags_section: QTreeWidgetItem | None = None
        self._labels_section: QTreeWidgetItem | None = None
        holder = QFrame(objectName="SidebarGlass")     # the inset glass panel (glass.py; plain when it's off)
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(0, 6, 0, 6)
        hl.addWidget(self.tree)
        lay.addWidget(holder)
        self.provider = QFileIconProvider()
        self.watcher = QFileSystemWatcher(self)
        if VOLUMES.is_dir():
            self.watcher.addPath(str(VOLUMES))
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(600)
        self._debounce.timeout.connect(self.rebuild)
        self.watcher.directoryChanged.connect(lambda _p: self._debounce.start())
        self.rebuild()
        QTimer.singleShot(1200, self.refresh_empty)      # once the window is up: look for empty folders
        QTimer.singleShot(2500, self.refresh_hdr)        # …and for HDR videos on the drives

    def refresh_hdr(self) -> None:
        """Look through the connected drives for HDR videos (background; quick after the first time — what each
        video is, is kept on the Mac). The section rebuilds when it's done."""
        if self._hdr_stop is not None:
            self._hdr_stop.set()
        roots = [str(v) for v in external_volumes()]
        self._hdr_roots = roots
        stop = self._hdr_stop = threading.Event()
        signals = self._hdr_done

        def work() -> None:
            ok = hdr_videos.scan(roots, stop)
            try:
                signals.done.emit(ok and not stop.is_set())
            except RuntimeError:                         # the window closed meanwhile
                pass
        threading.Thread(target=work, name="hdr-scan", daemon=True).start()
        self.rebuild()

    def _hdr_finished(self, ok: bool) -> None:
        if ok:
            self._hdr_stop = None
            self.rebuild()

    def refresh_empty(self) -> None:
        """Look for empty folders under Documents, Pictures, Movies and Downloads (background); the
        section rebuilds when the scan is done."""
        if self._empty_scan is not None:
            self._empty_scan.cancel()
        scan = EmptyFolderScanner(empty_roots())
        self._empty_scan, self._empty_found = scan, []
        queued = Qt.ConnectionType.QueuedConnection
        scan.signals.found.connect(lambda batch, s=scan: self._empty_batch(s, batch), queued)
        scan.signals.done.connect(lambda ok, s=scan: self._empty_done(s, ok), queued)
        scan.start()

    def _empty_batch(self, scan: EmptyFolderScanner, batch: list) -> None:
        if scan is self._empty_scan:
            self._empty_found.extend(path for path, _size, _mtime, _is_dir in batch)

    def _empty_done(self, scan: EmptyFolderScanner, ok: bool) -> None:
        if scan is not self._empty_scan:
            return
        self._empty_scan = None
        if ok:
            self.empty = sorted(self._empty_found, key=lambda p: natural_key(p))
            self.rebuild()

    def _section(self, title: str, key: str = "") -> QTreeWidgetItem:
        it = QTreeWidgetItem([title])
        it.setFlags(Qt.ItemFlag.ItemIsEnabled)          # not selectable — but enabled, or its children are disabled too
        it.setData(0, SECTION_ROLE, key or title.split(" (")[0].lower())
        it.setToolTip(0, "Click to show or hide this section")
        self.tree.addTopLevelItem(it)
        return it

    def _folded(self) -> set[str]:
        got = app_identity.settings().value(SIDEBAR_FOLDED)
        if got is None:
            return set(FOLDED_AT_FIRST)
        return {str(x) for x in (got if isinstance(got, list) else [got]) if str(x)}

    def _set_folded(self, folded: set[str]) -> None:
        app_identity.settings().setValue(SIDEBAR_FOLDED, sorted(folded) or [""])

    def _apply_folding(self) -> None:
        folded = self._folded()
        for i in range(self.tree.topLevelItemCount()):
            sec = self.tree.topLevelItem(i)
            sec.setExpanded(sec.data(0, SECTION_ROLE) not in folded)

    def toggle_section(self, item: QTreeWidgetItem) -> None:
        key = item.data(0, SECTION_ROLE)
        folded = self._folded()
        if item.isExpanded():
            folded.add(key)
        else:
            folded.discard(key)
        self._set_folded(folded)
        item.setExpanded(not item.isExpanded())

    def fold_all(self, fold: bool) -> None:
        keys = {self.tree.topLevelItem(i).data(0, SECTION_ROLE) for i in range(self.tree.topLevelItemCount())}
        self._set_folded(keys if fold else set())
        self._apply_folding()

    def _entry(self, parent: QTreeWidgetItem, label: str, path: Path, ejectable: bool = False) -> None:
        it = QTreeWidgetItem([label])
        it.setData(0, PATH_ROLE, str(path))
        it.setData(0, EJECT_ROLE, ejectable)
        it.setIcon(0, self.provider.icon(QFileInfo(str(path))))
        it.setToolTip(0, str(path) + (" — click ⏏ to eject" if ejectable else ""))
        parent.addChild(it)

    def _collection(self, parent: QTreeWidgetItem, label: str, key: str, icon: QIcon, tip: str) -> None:
        it = QTreeWidgetItem([label])
        it.setData(0, PATH_ROLE, key)
        it.setData(0, EJECT_ROLE, False)
        it.setIcon(0, icon)
        it.setToolTip(0, tip)
        parent.addChild(it)

    def rebuild(self) -> None:
        global MOUNTS
        MOUNTS = mounts()
        tag_store().forget_volumes()                   # a drive came or went: its tags with it
        _people_drives()
        selected = [i.data(0, PATH_ROLE) for i in self.tree.selectedItems()]
        self.tree.clear()
        fav = self._section("Shortcuts", "shortcuts")                  # (Favorites are the hearted items; Places are where photos were taken)
        self._collection(fav, "All Videos", VIDEOS, glyph("film", THEME.accent, 16),
                         "Every video in your home folder, newest first — shown on the From side")
        home = Path.home()
        for label, p in (("Desktop", home / "Desktop"), ("Downloads", home / "Downloads"),
                         ("Documents", home / "Documents"), ("Pictures", home / "Pictures"),
                         ("Movies", home / "Movies"), (home.name, home)):
            if p.is_dir():
                self._entry(fav, label, p)
        loc = self._section("Locations", "locations")
        self._entry(loc, boot_volume_name(), Path("/"))
        for v in external_volumes():
            self._entry(loc, v.name, v, ejectable=True)
        lib = self._section("Library", "library")
        self._collection(lib, "Places", "@places", glyph("pin", THEME.accent, 16),
                         "Where your photos and videos were taken — a list by country and town, and a map")
        self._collection(lib, "People", "@people", glyph("person", THEME.accent, 16),
                         "The people in your photos, grouped by face — found on this Mac, named by you")
        self._collection(lib, "Hidden Items", HIDDEN, glyph("eye", THEME.accent, 16),
                         "Files and folders hidden from Photo Browser — still on the drive; show them again here")
        self._fill_hdr()
        if self._hdr_stop is None and hdr_videos.scanned() and \
                sorted(str(v) for v in external_volumes()) != sorted(self._hdr_roots):
            QTimer.singleShot(0, self.refresh_hdr)        # a drive came or went: look again
        self._labels_section = self._section("Labels", "labels")
        self._fill_labels()
        self._tags_section = self._section("Tags", "tags")
        self._fill_tags()
        # Empty folders (0 KB) under Documents, Pictures, Movies and Downloads: the collection
        # first (all of them, for a bulk Move to Trash), then each one — a click shows it in its
        # folder, selected, so ⌘⌫ is one keystroke away.
        n = len(self.empty)
        sec = self._section("Empty Folders" + (f" ({n})" if n else ""), "empty")
        self._collection(sec, "All Empty Folders" if n else ("Looking…" if self._empty_scan else "None found"),
                         EMPTY, glyph("trash", THEME.accent, 16),
                         "Folders with nothing in them under Documents, Pictures, Movies and Downloads — "
                         "shown on the From side; select some and press ⌘⌫")
        cap = 40
        for path in self.empty[:cap]:
            it = QTreeWidgetItem([os.path.basename(path.rstrip(os.sep))])
            it.setData(0, PATH_ROLE, path)
            it.setData(0, EJECT_ROLE, False)
            it.setData(0, REVEAL_ROLE, True)
            it.setIcon(0, self.provider.icon(QFileInfo(path)))
            it.setToolTip(0, path + " — empty; click to show it in its folder")
            sec.addChild(it)
        if n > cap:
            self._collection(sec, f"… and {n - cap} more", EMPTY, glyph("trash", THEME.secondary, 16),
                             "Open All Empty Folders to see every one")
        self._apply_folding()
        if selected:
            self.select_path(selected[0])

    def _fill_hdr(self) -> None:
        """HDR Videos: every one on the connected drives, then each folder that holds any, with how many."""
        found = hdr_videos.found()
        n = sum(len(v) for v in found.values())
        looking = self._hdr_stop is not None
        sec = self._section("HDR Videos" + (f" ({n:,})" if n else ""), "hdr")
        if not n:
            label = "Looking…" if looking or not hdr_videos.scanned() else (
                "None found" if external_volumes() else "Connect the drive")
            self._collection(sec, label, HDR, glyph("film", THEME.secondary, 16),
                             "HDR videos (HLG, PQ or Dolby Vision — what an iPhone records) on the connected drives")
            return
        self._collection(sec, "All HDR Videos" + (" — looking again…" if looking else ""), HDR,
                         glyph("film", THEME.accent, 16),
                         "Every HDR video on the connected drives — right-click to look again")
        folders = sorted(found, key=lambda f: (os.path.basename(f).lower(), f))
        cap = 40
        for folder in folders[:cap]:
            it = QTreeWidgetItem([f"{os.path.basename(folder.rstrip(os.sep)) or folder} ({len(found[folder]):,})"])
            it.setData(0, PATH_ROLE, HDR + folder)
            it.setData(0, EJECT_ROLE, False)
            it.setIcon(0, self.provider.icon(QFileInfo(folder)))
            it.setToolTip(0, f"{folder} — its {len(found[folder]):,} HDR video{'s' if len(found[folder]) != 1 else ''}")
            sec.addChild(it)
        if len(folders) > cap:
            self._collection(sec, f"… and {len(folders) - cap} more folders", HDR, glyph("film", THEME.secondary, 16),
                             "Open All HDR Videos to see every one")

    def show_tags_for(self, folder: str | None, chosen: list[str], match_any: bool) -> None:
        """The active pane is in `folder` (None: a collection or search) with these tags chosen: the Tags section
        lists that folder's tags — what's in it and in the folders inside — ticked where chosen (§6ce)."""
        state = (folder, list(chosen), bool(match_any))
        if state == (self._tag_folder, self._tag_chosen, self._tag_match_any):
            return
        self._tag_folder, self._tag_chosen, self._tag_match_any = state
        self._fill_tags()

    def _fill_tags(self) -> None:
        """The Tags section. In a folder: the tags on anything in it or in the folders inside, A to Z, with how
        many items carry each — a click narrows the listing to what carries it (several: all of them, or any with
        Match Any), clicked again it's off. In a collection or a search: every tag on this Mac and the connected
        drives, and a click shows its files. Files dropped on a tag get it either way."""
        sec = self._tags_section
        if sec is None:
            return
        for child in sec.takeChildren():
            del child
        if self._tag_folder:
            self._fill_folder_tags(sec)
            return
        sec.setText(0, "Tags")
        counts = sorted(tag_store().counts(), key=lambda x: x[0].casefold())
        if not counts:
            it = QTreeWidgetItem(["⌘T to tag files"])
            it.setToolTip(0, "Select files or folders and press ⌘T to tag them — tags show up here, and in Photo "
                             "Browser on the iPhone")
            it.setData(0, PATH_ROLE, "")
            it.setFlags(Qt.ItemFlag.ItemIsEnabled)
            it.setIcon(0, glyph("tag", THEME.tertiary, 16))
            it.setToolTip(0, "Tag files here and they show up in Photo Browser on the iPhone — and tags added "
                             "there show up here")
            sec.addChild(it)
            return
        for name, n in counts:
            it = QTreeWidgetItem([name])
            it.setData(0, PATH_ROLE, TAG + name)
            it.setData(0, EJECT_ROLE, False)
            it.setData(0, COUNT_ROLE, n)
            it.setIcon(0, tag_dot(name, 14))
            it.setToolTip(0, f"{n:,} file{'s' if n != 1 else ''} tagged “{name}” — click to see them, drop files "
                             "here to tag them, right-click to rename")
            sec.addChild(it)

    def _fill_folder_tags(self, sec: QTreeWidgetItem) -> None:
        folder = self._tag_folder or ""
        name = os.path.basename(folder.rstrip(os.sep)) or folder
        sec.setText(0, f"Tags in {name}" if len(name) <= 22 else f"Tags in {name[:20]}…")
        sec.setToolTip(0, f"The tags on what's in “{name}” and the folders inside it — click one to see only what "
                          "carries it. Click the heading to show or hide this section.")
        counts: dict[str, int] = {}
        shown: dict[str, str] = {}
        try:
            rows = tag_store().under(folder)
        except OSError:
            rows = []
        for _path, tags in rows:
            for tag in tags:
                f = shared_tags.fold(tag)
                counts[f] = counts.get(f, 0) + 1
                shown.setdefault(f, tag)
        chosen = {shared_tags.fold(t): t for t in self._tag_chosen}
        for f, t in chosen.items():                       # a chosen tag stays listed (to be clicked off)
            shown.setdefault(f, t)
            counts.setdefault(f, 0)
        if chosen:
            clear = QTreeWidgetItem(["Show Everything"])
            clear.setData(0, PATH_ROLE, "@tags-clear")
            clear.setData(0, FILTER_ROLE, "clear")
            clear.setData(0, EJECT_ROLE, False)
            clear.setIcon(0, glyph("list", THEME.accent, 16))
            clear.setToolTip(0, "Take every chosen tag off — the whole folder again")
            sec.addChild(clear)
            if len(chosen) > 1:
                mode = QTreeWidgetItem(["Matching: Any Tag" if self._tag_match_any else "Matching: All Tags"])
                mode.setData(0, PATH_ROLE, "@tags-mode")
                mode.setData(0, FILTER_ROLE, "mode")
                mode.setData(0, EJECT_ROLE, False)
                mode.setIcon(0, glyph("swap", THEME.secondary, 16))
                mode.setToolTip(0, "Click to show what carries " + ("all of the chosen tags" if self._tag_match_any
                                                                    else "any one of the chosen tags"))
                sec.addChild(mode)
        if not counts:
            it = QTreeWidgetItem(["No tags in this folder"])
            it.setData(0, PATH_ROLE, "")
            it.setFlags(Qt.ItemFlag.ItemIsEnabled)
            it.setIcon(0, glyph("tag", THEME.tertiary, 16))
            it.setToolTip(0, "Nothing in this folder or the folders inside it carries a tag — select files and press "
                             "⌘T to tag them")
            sec.addChild(it)
            return
        for f in sorted(counts, key=lambda f: shown[f].casefold()):
            tag, n = shown[f], counts[f]
            on = f in chosen
            it = QTreeWidgetItem([tag])
            it.setData(0, PATH_ROLE, TAG + tag)
            it.setData(0, FILTER_ROLE, "tag")
            it.setData(0, EJECT_ROLE, False)
            it.setData(0, COUNT_ROLE, n)
            it.setIcon(0, glyph("ok", THEME.accent, 14) if on else tag_dot(tag, 14))
            if on:
                font = it.font(0)
                font.setBold(True)
                it.setFont(0, font)
            it.setToolTip(0, f"{n:,} item{'s' if n != 1 else ''} here tagged “{tag}” — click to "
                             + ("stop narrowing by it" if on else "see only those (click more tags to narrow further)")
                             + "; drop files here to tag them; right-click for more")
            sec.addChild(it)

    def _fill_labels(self) -> None:
        """Favorites and To AI — the iPhone app's labels, with how many items carry each. A click shows them;
        items dropped on one get it."""
        sec = getattr(self, "_labels_section", None)
        if sec is None:
            return
        for child in sec.takeChildren():
            del child
        for label, icon, tip in (("favorite", "heart.fill", "Your favorites on this Mac and the connected drives — the "
                                  "iPhone app's Favorites; drop items here to favorite them"),
                                 ("ai", "sparkles", "Everything marked To AI — the iPhone app's To AI; drop items "
                                  "here to add them")):
            it = QTreeWidgetItem([shared_tags.LABEL_NAMES[label]])
            it.setData(0, PATH_ROLE, LABEL + label)
            it.setData(0, EJECT_ROLE, False)
            n = tag_store().label_count(label)
            if n:
                it.setData(0, COUNT_ROLE, n)
            it.setIcon(0, glyph(icon, "#FF375F" if label == "favorite" else AI_PURPLE, 16))
            it.setToolTip(0, tip)
            sec.addChild(it)

    def refresh_tags(self) -> None:
        selected = [i.data(0, PATH_ROLE) for i in self.tree.selectedItems()]
        self._fill_labels()
        self._fill_tags()
        if self._tags_section is not None:
            self._tags_section.setExpanded(True)
        if selected:
            self.select_path(selected[0])

    def _context_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        path = item.data(0, PATH_ROLE) if item is not None else None
        if item is not None and (isinstance(path, str) and path.startswith(HDR)
                                 or (path is None and item.text(0).startswith("HDR Videos"))):
            menu = QMenu(self)
            if isinstance(path, str):
                menu.addAction("Show These HDR Videos", lambda: self.navigate.emit(path))
            menu.addAction("Look for HDR Videos Again", self.refresh_hdr)
            self._fold_actions(menu)
            menu.exec(self.tree.viewport().mapToGlobal(pos))
            return
        if item is not None and item.parent() is None:
            menu = QMenu(self)
            menu.addAction(("Hide " if item.isExpanded() else "Show ") + item.text(0).split(" (")[0],
                           lambda: self.toggle_section(item))
            self._fold_actions(menu)
            menu.exec(self.tree.viewport().mapToGlobal(pos))
            return
        if not isinstance(path, str) or not path.startswith(TAG):
            return
        name = path[len(TAG):]
        menu = QMenu(self)
        if item.data(0, FILTER_ROLE) == "tag":
            on = any(shared_tags.fold(t) == shared_tags.fold(name) for t in self._tag_chosen)
            menu.addAction(("Stop Narrowing by “{}”" if on else "Narrow This Folder to “{}”").format(name),
                           lambda: self.tag_toggle.emit(name))
            if self._tag_chosen:
                any_act = menu.addAction("Match Any Chosen Tag", lambda: self.tag_any.emit(not self._tag_match_any))
                any_act.setCheckable(True)
                any_act.setChecked(self._tag_match_any)
                menu.addAction("Show Everything (No Tag Chosen)", self.tag_clear.emit)
            menu.addSeparator()
            menu.addAction(f"Show Every File Tagged “{name}” Everywhere", lambda: self.navigate.emit(path))
        else:
            menu.addAction(f"Show Files Tagged “{name}”", lambda: self.navigate.emit(path))
        menu.addAction("Rename Tag…", lambda: self._rename_tag(name))
        menu.addSeparator()
        menu.addAction(f"Remove “{name}” from Every File…", lambda: self._remove_tag(name))
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _fold_actions(self, menu: QMenu) -> None:
        menu.addSeparator()
        menu.addAction("Collapse All Sections", lambda: self.fold_all(True))
        menu.addAction("Expand All Sections", lambda: self.fold_all(False))

    def _rename_tag(self, name: str) -> None:
        new, ok = QInputDialog.getText(self.window(), "Rename Tag",
                                       f"New name for “{name}”, on every file that has it (on this Mac and the "
                                       "connected drives — the iPhone follows when it next opens the drive):",
                                       text=name)
        new = shared_tags.normalized(new) if ok else ""
        if not new or new == name:
            return
        try:
            tag_store().rename(name, new)
        except OSError as e:
            QMessageBox.warning(self.window(), "Rename Tag", f"Couldn't save the tags: {e}")
            return
        tags_changed()
        self.tag_renamed.emit(name, new)

    def _remove_tag(self, name: str) -> None:
        files = tag_store().files_with(name)
        if QMessageBox.question(
                self.window(), "Remove Tag",
                f"Take “{name}” off all {len(files):,} file{'s' if len(files) != 1 else ''} that have it, on this Mac "
                "and the connected drives? The iPhone follows when it next opens the drive.") \
                != QMessageBox.StandardButton.Yes:
            return
        try:
            tag_store().remove(files, [name])
        except OSError as e:
            QMessageBox.warning(self.window(), "Remove Tag", f"Couldn't save the tags: {e}")
            return
        tags_changed()

    def select_path(self, path: str) -> None:
        self.tree.clearSelection()
        for i in range(self.tree.topLevelItemCount()):
            sec = self.tree.topLevelItem(i)
            for j in range(sec.childCount()):
                it = sec.child(j)
                if it.data(0, PATH_ROLE) == path:
                    it.setSelected(True)

    def _clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        if item.parent() is None and item.data(0, SECTION_ROLE):
            self.toggle_section(item)
            return
        path = item.data(0, PATH_ROLE)
        if not path:
            return
        how = item.data(0, FILTER_ROLE)
        if how == "tag":                                  # a tag of the folder: on or off as a filter
            self.tag_toggle.emit(path[len(TAG):])
            return
        if how == "clear":
            self.tag_clear.emit()
            return
        if how == "mode":
            self.tag_any.emit(not self._tag_match_any)
            return
        if item.data(0, REVEAL_ROLE):
            self.reveal.emit(path)
        else:
            self.navigate.emit(path)


MOUNTS: dict[str, str] = {}


# ============================================================================ confirmation sheet


class _Planned(QObject):
    done = Signal(object)


class ConfirmSheet(QDialog):
    """Lists exactly what a transfer will do before anything is touched."""

    def __init__(self, parent: QWidget, sources: list[str], dest: str, move: bool, verify: bool) -> None:
        super().__init__(parent, Qt.WindowType.Sheet if IS_MAC else Qt.WindowType.Dialog)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        n = len(sources)
        self.setWindowTitle(f"{'Move' if move else 'Copy'} {n:,} Item{'s' if n != 1 else ''}")
        self.sources, self.dest = [Path(s) for s in sources], Path(dest)
        self.plan: engine.Plan | None = None
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(14)
        icon = QLabel()
        first = self.sources[0]
        thumb = None
        if first.is_file() and kind_of(str(first)) != "other" and THUMBS is not None:
            thumb = THUMBS.get(str(first), int(first.stat().st_mtime), 84)
        icon.setPixmap(thumb.scaled(52, 52, Qt.AspectRatioMode.KeepAspectRatio,
                                    Qt.TransformationMode.SmoothTransformation) if thumb is not None
                       else QFileIconProvider().icon(QFileInfo(str(first))).pixmap(48, 48))
        head.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        self.title = QLabel(objectName="SheetTitle")
        self.title.setWordWrap(True)
        drive = volume_name(self.dest)
        fs = FS_NAMES.get(MOUNTS.get(str(engine.volume_root(self.dest)), ""), "")
        where = (f"onto “{drive}”" if engine.volume_root(self.dest) == self.dest
                 else f"into “{self.dest.name}” on {drive}")
        sub = QLabel(where + (f" · {fs}" if fs else ""), objectName="SheetSub")
        sub.setWordWrap(True)
        texts.addWidget(self.title)
        texts.addWidget(sub)
        head.addLayout(texts, 1)
        lay.addLayout(head)

        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(6)
        self.checking = QLabel("Checking what's in the selection…", objectName="SheetSub")
        self.rows_box.addWidget(self.checking)
        lay.addLayout(self.rows_box)

        opts = QHBoxLayout()
        self.copy_seg = QPushButton("Copy", objectName="SegLeft")
        self.move_seg = QPushButton("Move", objectName="SegRight")
        for b in (self.copy_seg, self.move_seg):
            b.setCheckable(True)
        seg = QButtonGroup(self)
        seg.setExclusive(True)
        seg.addButton(self.copy_seg)
        seg.addButton(self.move_seg)
        (self.move_seg if move else self.copy_seg).setChecked(True)
        self.copy_seg.toggled.connect(self._refresh)
        opts.addWidget(self.copy_seg)
        opts.addWidget(self.move_seg)
        opts.addSpacing(16)
        self.verify = QCheckBox("Verify every file after copying")
        self.verify.setChecked(verify)
        self.verify.setToolTip("Re-reads each copy from the SSD and compares it with the original. Recommended.")
        opts.addWidget(self.verify)
        opts.addStretch(1)
        lay.addLayout(opts)
        self.mode_note = QLabel(objectName="SheetSub")
        self.mode_note.setWordWrap(True)
        lay.addWidget(self.mode_note)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.go_btn = QPushButton(objectName="Primary")
        self.go_btn.setDefault(True)
        self.go_btn.setEnabled(False)
        self.go_btn.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(self.go_btn)
        lay.addLayout(buttons)
        self._refresh()

        self._planned = _Planned()
        self._planned.done.connect(self._show_plan)
        threading.Thread(target=lambda: self._planned.done.emit(engine.build_plan(self.sources, self.dest)),
                         daemon=True).start()

    @property
    def move(self) -> bool:
        return self.move_seg.isChecked()

    def _refresh(self, *_args) -> None:
        verb = "Move" if self.move else "Copy"
        n = len(self.sources)
        what = f"“{self.sources[0].name}”" if n == 1 else f"{n} items"
        self.title.setText(f"{verb} {what}?")
        self.go_btn.setText(verb)
        self.mode_note.setText(
            "Move: each original goes to the Trash only after its copy has been checked. Items already on this "
            "drive are simply moved." if self.move else
            "Copy: the originals stay where they are.")
        if self.plan is not None:
            self._show_plan(self.plan)

    def _show_plan(self, plan: engine.Plan) -> None:
        self.plan = plan
        while self.rows_box.count():
            w = self.rows_box.takeAt(0).widget()
            if w:
                w.deleteLater()
        for kind, text in engine.describe(plan, self.move):
            row = QFrame(objectName="SheetRow")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(10, 7, 10, 7)
            rl.setSpacing(10)
            ic = QLabel()
            ic.setPixmap(glyph(kind, None, 16).pixmap(16, 16))
            rl.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)
            lab = QLabel(text)
            lab.setWordWrap(True)
            lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            rl.addWidget(lab, 1)
            self.rows_box.addWidget(row)
        QTimer.singleShot(0, self.adjustSize)
        self.go_btn.setEnabled(not engine.blocking(plan, self.move))


# ============================================================================ transfer panel


class _Bridge(QObject):
    log = Signal(str)
    progress = Signal(object)
    finished = Signal(object)


class TransferPanel(QFrame):
    """Finder's copy-progress window, docked at the bottom."""

    pause_toggled = Signal(bool)
    stop_requested = Signal()
    eject_requested = Signal(str)

    def __init__(self) -> None:
        super().__init__(objectName="TransferPanel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 10, 16, 12)
        lay.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(10)
        self.icon = QLabel()
        top.addWidget(self.icon)
        self.title = QLabel(objectName="TransferTitle")
        top.addWidget(self.title, 1)
        self.details_btn = QPushButton("Details")
        self.details_btn.setCheckable(True)
        self.details_btn.toggled.connect(lambda on: self.log.setVisible(on))
        self.eject_btn = QPushButton()
        self.eject_btn.setIcon(glyph("eject", THEME.text, 14))
        self.eject_btn.clicked.connect(lambda: self.eject_requested.emit(self.eject_path))
        self.pause_btn = QToolButton(objectName="Nav")
        self.pause_btn.setCheckable(True)
        self.pause_btn.setToolTip("Pause after the current file")
        self.pause_btn.toggled.connect(self._pause)
        self.stop_btn = QToolButton(objectName="Nav")
        self.stop_btn.setToolTip("Stop — the file being copied is cleaned up, finished files stay")
        self.stop_btn.clicked.connect(self.stop_requested.emit)
        self.close_btn = QToolButton(objectName="Nav")
        self.close_btn.setToolTip("Hide")
        self.close_btn.clicked.connect(self.hide)
        for w in (self.details_btn, self.eject_btn, self.pause_btn, self.stop_btn, self.close_btn):
            top.addWidget(w)
        lay.addLayout(top)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        lay.addWidget(self.bar)
        self.detail = QLabel(objectName="TransferDetail")
        lay.addWidget(self.detail)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        self.log.setFixedHeight(140)
        self.log.hide()
        lay.addWidget(self.log)
        self.eject_path = ""
        self.restyle()
        self.hide()

    def restyle(self) -> None:
        self.pause_btn.setIcon(glyph("play" if self.pause_btn.isChecked() else "pause", THEME.text, 16))
        self.stop_btn.setIcon(glyph("stop", THEME.secondary, 16))
        self.close_btn.setIcon(glyph("stop", THEME.tertiary, 14))
        self.eject_btn.setIcon(glyph("eject", THEME.text, 14))

    def _pause(self, on: bool) -> None:
        self.restyle()
        self.pause_toggled.emit(on)

    def running(self, title: str, queued: int) -> None:
        self.show()
        self.icon.setPixmap(glyph("arrow", THEME.accent, 22).pixmap(22, 22))
        self.title.setText(title + (f"   ·   {queued} more waiting" if queued else ""))
        self.pause_btn.setChecked(False)
        for w in (self.pause_btn, self.stop_btn, self.bar):
            w.setVisible(True)
        self.eject_btn.hide()
        self.close_btn.hide()
        self.bar.setValue(0)
        self.detail.setText("Starting…")

    def progress(self, done: int, total: int, files_done: int, files_total: int, name: str, phase: str,
                 speed: float) -> None:
        self.bar.setValue(int(1000 * done / total) if total else (1000 if phase == "Done" else 0))
        parts = [f"{human(done)} of {human(total)}", f"{files_done:,} of {files_total:,} files"]
        if speed > 0:
            parts.append(f"{human(speed)}/s")
            left = (total - done) / speed
            if left > 1:
                parts.append("about " + (f"{left / 60:.0f} min" if left >= 90 else f"{left:.0f} s") + " left")
        if self.pause_btn.isChecked():
            parts.append("paused")
        elif name:
            parts.append(f"{phase} {name}")
        self.detail.setText("  ·  ".join(parts))

    def finished(self, ok: bool, title: str, detail: str, eject_path: str) -> None:
        self.show()
        kind = "ok" if ok else "warn"
        self.icon.setPixmap(glyph(kind, None, 22).pixmap(22, 22))
        self.title.setText(title)
        self.detail.setText(detail)
        for w in (self.pause_btn, self.stop_btn, self.bar):
            w.setVisible(False)
        self.close_btn.show()
        self.eject_path = eject_path
        self.eject_btn.setText(f"Eject “{os.path.basename(eject_path)}”")
        self.eject_btn.setVisible(bool(eject_path))


# ============================================================================ window


class MainWindow(QMainWindow):
    def __init__(self, start_from: str | None, start_to: str | None) -> None:
        super().__init__()
        self.setWindowTitle(app_identity.APP_NAME)
        self.settings = app_identity.settings()
        self.undo = ui_extras.UndoStack()               # Edit ▸ Undo: renames, tags, Favorites / To AI, edits
        import edit_undo
        edit_undo.tags_before = lambda p: tag_store().tags(p, fresh=False)   # so an undo takes "cropped" off again
        self._edits = QTimer(self)                        # photos changed in place → undo steps (edit_undo.py)
        self._edits.setInterval(500)
        self._edits.timeout.connect(self._collect_edits)
        self._edits.start()
        self.show_hidden = str(self.settings.value("showHidden", "false")) == "true"
        self.show_live_videos = str(self.settings.value("live/showVideos", "false")) == "true"
        self.show_app_hidden = str(self.settings.value("hidden/show", "false")) == "true"
        self.resize(1320, 820)
        self.setMinimumSize(860, 600)
        self.queue: list[tuple[engine.Plan, bool, bool, str]] = []
        self.current: engine.Transfer | None = None
        self.caffeinate: subprocess.Popen | None = None
        self._speed = 0.0
        self._last = (0.0, 0)

        self.sidebar = Sidebar()
        self.sidebar.setMinimumWidth(170)
        self.sidebar.navigate.connect(self._navigate)
        self.sidebar.reveal.connect(lambda path: self.active_pane.reveal(path))
        self.sidebar.eject.connect(self.eject)
        self.sidebar.tag_drop.connect(self._tag_dropped)
        self.sidebar.tag_renamed.connect(self._tag_renamed)
        self.sidebar.tag_toggle.connect(lambda name: self.active_pane.toggle_tag_filter(name))
        self.sidebar.tag_any.connect(lambda any_: self.active_pane.set_tag_filter(self.active_pane.tag_filter, any_))
        self.sidebar.tag_clear.connect(lambda: self.active_pane.set_tag_filter([]))
        self.src = Pane("From", self.settings)
        self.dst = Pane("To", self.settings, self.src.views)
        for pane in (self.src, self.dst):
            pane.activated.connect(self.set_active)
            if self.show_hidden:
                pane.set_hidden(True)
            pane.model.hide_motion = not self.show_live_videos
            pane.model.show_app_hidden = self.show_app_hidden
            pane.dropped.connect(lambda paths, dest: self.confirm_transfer(
                paths, dest, self.settings.value("move", "true") == "true"))
            pane.location_changed.connect(lambda _p, pane=pane: self._location_changed(pane))
            pane.tag_filter_changed.connect(lambda pane=pane: pane.active and self._sidebar_tags(pane))
            pane.selection_changed.connect(self.update_actions)
            pane.selection_changed.connect(pane.update_status)

        panes = self.panes = QSplitter(Qt.Orientation.Horizontal)
        panes.setHandleWidth(1)
        panes.addWidget(self.src)
        panes.addWidget(self.dst)
        panes.setChildrenCollapsible(False)
        # One window, as Finder is; Split View (the main pane's toggle, View ▸ Split View, ⌘\) puts the
        # To pane beside it, with Move/Copy, for transfers. The To pane only reads its folder once shown.
        self.split = False
        self._dst_ready = False
        self.dst.split_btn.setVisible(False)
        self.src.split_btn.clicked.connect(lambda on: self.set_split(bool(on)))
        self.src.swap_btn.clicked.connect(lambda _on=False: self.swap_sides())
        self.dst.swap_btn.clicked.connect(lambda _on=False: self.swap_sides())
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setHandleWidth(1)
        split.addWidget(self.sidebar)
        split.addWidget(panes)
        split.setStretchFactor(1, 1)
        split.setSizes([200, 1120])
        split.setChildrenCollapsible(False)

        action = self.action_bar = QWidget(objectName="ActionBar")
        al = QHBoxLayout(action)
        al.setContentsMargins(16, 9, 16, 9)
        al.setSpacing(10)
        self.summary = QLabel(objectName="Summary")
        al.addWidget(self.summary, 1)
        self.copy_btn = QPushButton()
        self.copy_btn.clicked.connect(lambda: self.transfer_selection(False))
        self.move_btn = QPushButton(objectName="Primary")
        self.move_btn.setIcon(glyph("arrow", "#FFFFFF", 14))
        self.move_btn.clicked.connect(lambda: self.transfer_selection(True))
        al.addWidget(self.copy_btn)
        al.addWidget(self.move_btn)

        self.panel = TransferPanel()
        self.panel.pause_toggled.connect(lambda on: self.current and self.current.pause(on))
        self.panel.stop_requested.connect(self.stop_transfer)
        self.panel.eject_requested.connect(self.eject)

        central = QWidget()
        cl = QVBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(split, 1)
        cl.addWidget(action)
        cl.addWidget(self.panel)
        self.setCentralWidget(central)

        self.bridge = _Bridge()
        self.bridge.log.connect(self._log)
        self.bridge.progress.connect(self._progress)
        self.bridge.finished.connect(self._finished)
        # The transfer reports every file (twice, when verifying); the panel shows the latest a few
        # times a second and the log takes its lines in batches, so a run of thousands of small files
        # never queues more work for the window than it can do.
        self._log_lines: list[str] = []
        self._latest: dict | None = None
        self._panel_soon = QTimer(self)
        self._panel_soon.setSingleShot(True)
        self._panel_soon.setInterval(200)
        self._panel_soon.timeout.connect(self._show_progress)
        THUMBS.ready.connect(lambda: (self.src.grid.viewport().update(), self.dst.grid.viewport().update(),
                                      self.src.bubbles.refresh(), self.dst.bubbles.refresh()))
        THUMBS.fading.connect(lambda: (self.src.grid.viewport().update(), self.dst.grid.viewport().update()))
        for f in (*facts(), *video_cover_facts()):         # video lengths, folder covers, videos' own covers
            f.ready.connect(lambda: (self.src.grid.viewport().update(), self.dst.grid.viewport().update()))
        tag_events().changed.connect(self._tags_changed)
        tag_events().scores.connect(lambda: [pane.on_scores_changed() for pane in (self.src, self.dst)])

        home = str(Path.home())
        start_src = start_from or launch_drive(self.settings) \
            or app_identity.current_url(self.settings.value("From/location")) or str(Path.home() / "Downloads")
        self.src.go(start_src if os.path.isdir(start_src) else home)
        self._start_to = start_to
        self.set_active(self.src)
        # Split View if a To folder was asked for (--to), else as it was left (one window the first time)
        self.set_split(bool(start_to) or str(self.settings.value("split", "false")) == "true", remember=False)
        geo = self.settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        self._restore_layout()
        import menubar
        menubar.install(self, sys.modules[__name__])      # File, Edit, View, Go, Photos, Window, Help + shortcuts
        try:                                              # AirDrops arriving in Downloads, offered for "From iPhone"
            import airdrop_window
            self.airdrop_watcher = airdrop_window.Watcher(self, self.settings)
            self.airdrop_watcher.arrived.connect(lambda paths: self.active_pane.airdrops_arrived(paths))
        except Exception:  # noqa: BLE001 — receiving by hand (File ▸ Receive from iPhone…) still works
            self.airdrop_watcher = None
        self.update_actions()

    # -- panes
    @property
    def active_pane(self) -> Pane:
        return self.src if self.src.active or not self.split else self.dst

    def set_split(self, on: bool, remember: bool = True) -> None:
        """One window, or Split View: the To pane beside the main one, the FROM/TO chips, and the Move/Copy
        bar. The To pane opens on its last folder (else the SSD) the first time it's shown."""
        if on and not self._dst_ready:
            self._dst_ready = True
            home = str(Path.home())
            ext = external_volumes()
            start = self._start_to or app_identity.current_url(self.settings.value("To/location")) \
                or (str(ext[0]) if ext else home)
            self.dst.go(start if os.path.isdir(start) else (str(ext[0]) if ext else home))
        self.split = on
        self.setMinimumSize(1060 if on else 860, 600)  # two panes each need room for a name and a search field
        if remember:
            self.settings.setValue("split", "true" if on else "false")
        self.dst.setVisible(on)
        self.action_bar.setVisible(on)
        self.src.chip.setVisible(on)                   # FROM/TO only mean something side by side
        self.src.swap_btn.setVisible(on)
        self.dst.swap_btn.setVisible(on)
        self.src.split_btn.setChecked(on)
        self.src.split_btn.setToolTip("Close Split View (⌘\\)" if on else
                                      "Split View (⌘\\) — a second pane beside this one, to move or copy files "
                                      "into (the SSD, say)")
        if on:
            def halves() -> None:                      # once the To pane is laid out: side by side, equal
                w = max(sum(self.panes.sizes()), 2)
                self.panes.setSizes([w // 2, w - w // 2])
            halves()
            QTimer.singleShot(0, halves)
        elif self.dst.active:
            self.set_active(self.src)
        act = getattr(self, "menu_actions", {}).get("Split View")
        if act is not None:
            act.setChecked(on)
        self.update_actions()

    def swap_sides(self) -> None:
        """Split View ▸ Swap Sides: the folder (or search, or collection) on the left is shown on the right and the
        one on the right on the left — each with the view and order remembered for it. FROM stays the left pane
        and TO the right, so a transfer set up one way round can be turned round with one press."""
        if not self.split:
            self.set_split(True)
            return
        left, right = self.src.location, self.dst.location
        if not left or not right:
            return
        if left == right:
            self.active_pane.note("Both sides show the same place.")
            return
        for loc, frm, to in ((left, self.src, self.dst), (right, self.dst, self.src)):
            if loc.startswith(SEARCH) and loc in frm.searches:   # a search goes over with what was searched
                to.searches[loc] = frm.searches[loc]
        picked = (self.src.selection().paths, self.dst.selection().paths)
        self.src.go(right)
        self.dst.go(left)
        for pane, paths in ((self.dst, picked[0]), (self.src, picked[1])):
            if len(paths) == 1:                              # the one file that was highlighted stays highlighted
                pane._pending_reveal = paths[0]
                QTimer.singleShot(0, pane._try_reveal)
        self.update_actions()
        self.active_pane.note("Swapped the two sides.", "Swap Back", self.swap_sides)

    def _navigate(self, path: str) -> None:
        if path == "@places":                  # the sidebar's Library: windows of their own
            self.active_pane.open_places()
            return
        if path == "@people":
            self.active_pane.open_people()
            return
        if path in (VIDEOS, EMPTY):            # a collection of the Mac's own — always the From side
            self.set_active(self.src)
            self.src.go(path)
            if path == EMPTY:
                self.sidebar.refresh_empty()   # the sidebar's list looks again too
        else:
            self.active_pane.go(path)

    def set_active(self, pane: Pane) -> None:
        for p in (self.src, self.dst):
            p.set_active(p is pane)
        self.sidebar.select_path(pane.location)
        self._sidebar_tags(pane)
        self._title_for(pane)

    def _sidebar_tags(self, pane: Pane) -> None:
        """The sidebar's Tags follow the active pane: its folder's tags, its chosen ones ticked (§6ce)."""
        self.sidebar.show_tags_for(pane.location if pane.tags_here() else None, pane.tag_filter, pane.tag_any)

    # -- tags
    def _tags_changed(self) -> None:
        self.sidebar.refresh_tags()
        for pane in (self.src, self.dst):
            pane.on_tags_changed()

    def _tag_dropped(self, target: str, paths: list[str]) -> None:
        """Files and folders dropped on a tag in the sidebar get it (a folder: asked whether the files
        inside it do too) — or, dropped on Favorites or To AI, that label."""
        if target.startswith(LABEL):
            self.active_pane.set_label(paths, target[len(LABEL):], True)
        else:
            tag = target[len(TAG):] if target.startswith(TAG) else target
            self.active_pane.tag_items(paths, tag, remove=False)

    def _tag_renamed(self, old: str, new: str) -> None:
        for pane in (self.src, self.dst):
            if pane.location == TAG + old:
                pane.go(TAG + new, record=False)

    def _location_changed(self, pane: Pane) -> None:
        if pane.active:
            self.sidebar.select_path(pane.location)
            self._sidebar_tags(pane)
            self._title_for(pane)
        self.update_actions()

    def _title_for(self, pane: Pane) -> None:
        """The window is named for the folder it shows, as a Finder window is (and carries its path, so macOS
        puts the folder's icon in the title bar)."""
        loc = pane.location or ""
        if loc and not pane.is_virtual and os.path.isdir(loc):
            self.setWindowFilePath(loc)
            self.setWindowTitle(os.path.basename(loc.rstrip("/")) or loc)
        else:
            self.setWindowFilePath("")
            self.setWindowTitle(pane.title.text() or app_identity.APP_NAME)

    # -- undo, the command palette, help
    # -- undo for photos changed in place (edit_undo.py): crops, rotates, the editor's Overwrite, erases, upscales
    def _collect_edits(self) -> None:
        import edit_undo
        for op in edit_undo.drain():
            self._edit_made(op)

    def _edit_made(self, op) -> None:
        """A finished in-place edit becomes one undo step — Edit ▸ Undo, ⌘Z — and the toast gets its Undo button."""
        import edit_undo
        n = len(op.entries)
        pane = self.active_pane

        def put_back(r) -> None:
            if r.tags and tag_store() is not None:
                by_tags: dict[tuple, list[str]] = {}
                for path, tags in r.tags.items():
                    if tags:
                        by_tags.setdefault(tuple(tags), []).append(path)
                for tags, paths in by_tags.items():
                    try:
                        tag_store().remove(paths, list(tags))
                    except OSError:
                        pass
                tags_changed()
            media_info.forget(r.paths)
            if THUMBS is not None:
                THUMBS.forget(r.paths)
            for p in (self.src, self.dst):
                p.grid.viewport().update()
                p.list.viewport().update()
            for w in list(_VIEWERS):                         # an open viewer shows the photo as it is again
                if hasattr(w, "reload_current"):
                    w.reload_current()
            self.active_pane.note(edit_undo.summary(op, r))

        def undo() -> str:
            def work() -> None:
                r = edit_undo.restore(op)
                QTimer.singleShot(0, self, lambda: put_back(r))
            threading.Thread(target=work, daemon=True, name="undo-edit").start()
            return f"Putting {n:,} photo{'s' if n != 1 else ''} back as {'they were' if n != 1 else 'it was'}…"

        item = self.undo.push(op.title(), undo)
        recent = time.monotonic() - getattr(pane, "_note_at", 0) < 4 and getattr(pane, "_note_text", "")
        line = recent or f"{op.label}: {n:,} photo{'s' if n != 1 else ''} changed."
        pane.note(line, f"Undo {op.label}", lambda: self.undo_this(item))

    def undo_last(self) -> None:
        said = self.undo.pop_and_undo()
        if said:
            self.active_pane.note(said)

    def undo_this(self, item) -> None:
        """A toast's own Undo: that action, even if something else has been done since (in the other pane, say)."""
        said = self.undo.undo_item(item)
        self.active_pane.note(said or "That's already been undone.")

    def open_palette(self) -> None:
        """Edit ▸ Find a Command… (⇧⌘P): every menu command in one searchable list."""
        commands = [(label, a) for label, a in ui_extras.menu_commands(self.menuBar())
                    if a.text() not in ("Find a Command…",)]
        self._palette = ui_extras.CommandPalette(self, commands, THEME)
        self._palette.open_over(self)

    def open_help(self, tab: int = 0) -> None:
        """Help: the guide and the keyboard shortcuts, in a window of its own."""
        for w in _VIEWERS:
            if isinstance(w, ui_extras.HelpWindow):
                w.tabs.setCurrentIndex(tab)
                w.show()
                w.raise_()
                w.activateWindow()
                return
        readme = Path(getattr(sys, "_MEIPASS", HERE)) / "README.md"       # beside the code, or inside the built app
        extra = [("Open (in the file list)", "Return"), ("Quick Look (in the file list)", "Space"),
                 ("Clear the search / back to the folder", "Esc"), ("Select a range", "⇧-click"),
                 ("Add to the selection", "⌘-click"), ("Viewer: next / previous", "→ / ←"),
                 ("Viewer: play or pause", "Space"), ("Viewer: close", "Esc")]
        win = ui_extras.HelpWindow(self, readme, ui_extras.menu_commands(self.menuBar()), THEME, extra)
        win.tabs.setCurrentIndex(tab)
        _VIEWERS.append(win)
        win.destroyed.connect(lambda _=None, w=win: _VIEWERS.remove(w) if w in _VIEWERS else None)
        win.show()

    def about(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle(f"About {app_identity.APP_NAME}")
        icon = QPixmap(str(Path(getattr(sys, "_MEIPASS", HERE)) / "photo_browser_icon.png"))
        if not icon.isNull():
            box.setIconPixmap(icon.scaled(96, 96, Qt.AspectRatioMode.KeepAspectRatio,
                                          Qt.TransformationMode.SmoothTransformation))
        box.setText(f"<b>{app_identity.APP_NAME}</b>")
        box.setInformativeText("The Mac side of Photo Browser on the iPhone: the same drive, folders, tags, Favorites "
                               "and covers — with safe transfers and the tools that are easier at a desk.\n\n"
                               "Nothing is uploaded anywhere except by the tools that say so (the downloaders, "
                               "Edit and Create with AI). Places and People work entirely on this Mac.\n\n"
                               + geo_names.ATTRIBUTION + " Face models: OpenCV's YuNet (MIT) and SFace "
                               "(Apache-2.0), downloaded when People is first used.")
        box.exec()

    def show_welcome(self, first: bool = False) -> None:
        """The first launch's few lines (Help ▸ Welcome… shows them again)."""
        ext = external_volumes()
        dlg = ui_extras.WelcomeDialog(self, THEME, ext[0].name if ext else "")

        def chosen(what: str) -> None:
            if what == "drive" and ext:
                self.src.go(str(ext[0]))
            elif what == "split":
                self.set_split(True)
        dlg.chosen.connect(chosen)
        dlg.finished.connect(lambda _r: self.settings.setValue("welcomed", "true"))
        dlg.finished.connect(dlg.deleteLater)
        dlg.open()

    def set_show_live_videos(self, on: bool) -> None:
        """View ▸ Show Live Photo Videos: a Live Photo's movie listed beside its photo, or (as it comes) not."""
        self.show_live_videos = bool(on)
        self.settings.setValue("live/showVideos", "true" if on else "false")
        for pane in (self.src, self.dst):
            pane.model.hide_motion = not on
            pane.model.invalidate()
        self.active_pane.note("Live Photos' videos are listed beside their photos." if on
                              else "Live Photos are one item again.")

    def set_show_app_hidden(self, on: bool) -> None:
        """View ▸ Show Hidden Items: what's hidden from Photo Browser listed again (until turned off)."""
        self.show_app_hidden = bool(on)
        self.settings.setValue("hidden/show", "true" if on else "false")
        for pane in (self.src, self.dst):
            pane.model.show_app_hidden = self.show_app_hidden
            pane.model.invalidateFilter()
        self.active_pane.note("Items hidden from Photo Browser are listed too." if on
                              else "Hidden items are out of sight again.")

    def set_show_hidden(self, on: bool) -> None:
        self.show_hidden = bool(on)
        self.settings.setValue("showHidden", "true" if on else "false")
        for pane in (self.src, self.dst):
            pane.set_hidden(self.show_hidden)
        self.active_pane.note("Showing hidden files." if on else "Hidden files are hidden again.")

    def restyle(self) -> None:
        self.src.restyle()
        self.dst.restyle()
        self.panel.restyle()
        self.move_btn.setIcon(glyph("arrow", THEME.on_accent, 14))
        self.sidebar.rebuild()
        self.sidebar.select_path(self.active_pane.location)

    @property
    def dest(self) -> str:
        """Where Move/Copy put things: the To pane's folder — none while it shows search results."""
        return "" if self.dst.is_virtual else self.dst.location

    def update_actions(self) -> None:
        dest = self.dest
        if dest:
            dest_name = os.path.basename(dest.rstrip(os.sep)) or volume_name(Path(dest))
            if engine.volume_root(Path(dest)) == Path(dest):
                dest_name = volume_name(Path(dest))
            self.copy_btn.setText(f"Copy to “{dest_name}”")
            self.move_btn.setText(f"Move to “{dest_name}”")
        else:
            self.copy_btn.setText("Copy")
            self.move_btn.setText("Move")
        picked = self.src.selection()
        paths, folders = picked.paths, picked.folders
        enabled = bool(paths) and bool(dest)
        self.copy_btn.setEnabled(enabled)
        self.move_btn.setEnabled(enabled)
        if not paths:
            self.summary.setText("Select files or folders on the left, then Move or Copy — or drag them onto the right.")
            return
        if not dest:
            self.summary.setText("Open a folder on the right to move or copy into — the right pane is showing search results.")
            return
        known = [folder_size(p) for p in folders]
        bits = [f"{len(paths)} item{'s' if len(paths) != 1 else ''} selected"]
        if picked.files:
            bits.append(f"{picked.files} file{'s' if picked.files != 1 else ''} · {human(picked.file_bytes)}")
        if folders:
            folder_bytes = sum(k for k in known if k is not None)
            note = f" · {human(folder_bytes)}" if all(k is not None for k in known) else (f" · {human(folder_bytes)}+" if folder_bytes else "")
            bits.append(f"{len(folders)} folder{'s' if len(folders) != 1 else ''}{note}")
        self.summary.setText("   ·   ".join(bits))

    # -- transfers
    def transfer_selection(self, move: bool) -> None:
        if not self.split:                             # never into a pane you can't see: show it first
            self.set_split(True)
            self.src.note(f"Choose where they go in the pane on the right, then press {'Move' if move else 'Copy'} "
                          "again.")
            return
        paths = with_live_movies(self.src.selected_paths())      # a Live Photo travels whole
        if paths and self.dest:
            self.confirm_transfer(paths, self.dest, move)

    def confirm_transfer(self, paths: list[str], dest: str, move: bool = True) -> None:
        verify = self.settings.value("verify", "true") == "true"
        sheet = ConfirmSheet(self, paths, dest, move, verify)

        def accepted() -> None:
            if sheet.plan is None:
                return
            self.settings.setValue("verify", "true" if sheet.verify.isChecked() else "false")
            self.settings.setValue("move", "true" if sheet.move else "false")
            n = len(sheet.plan.tops)
            what = f"“{sheet.plan.tops[0].src.name}”" if n == 1 else f"{n} items"
            verb = "Moving" if sheet.move else "Copying"
            title = f"{verb} {what} to “{Path(dest).name or volume_name(Path(dest))}”"
            self.queue.append((sheet.plan, sheet.move, sheet.verify.isChecked(), title))
            if sheet.move:
                self._deselect(paths)
            if self.current is None:
                self._start_next()
            else:
                self.panel.running(self.panel.title.text().split("   ·   ")[0], len(self.queue))

        sheet.accepted.connect(accepted)
        sheet.open()

    def _deselect(self, paths: list[str]) -> None:
        """A move is starting: its originals leave the selection now, at once, rather than one by one
        as each goes to the Trash."""
        going = set(paths)
        for pane in (self.src, self.dst):
            if going.intersection(pane.selected_paths()):
                pane.grid.clearSelection()

    def _start_next(self) -> None:
        global TRANSFERRING
        if not self.queue:
            return
        TRANSFERRING = True
        if self.current is None and not getattr(self, "_in_batch", False):
            self._batch: list[tuple[bool, str, str]] = []
            self._in_batch = True
        plan, move, verify, title = self.queue.pop(0)
        self.panel.running(title, len(self.queue))
        self.panel.log.appendPlainText(f"— {time.strftime('%H:%M:%S')}  {title}")
        self._title = title
        self._dest = plan.dest
        self._verify = verify
        self._started = time.time()
        self._speed, self._last = 0.0, (time.time(), 0)

        self.current = engine.Transfer(plan, move, verify, self.bridge.log.emit, self.bridge.progress.emit,
                                       self.bridge.finished.emit, trash=self.trash_item)
        if IS_MAC and self.caffeinate is None and shutil.which("caffeinate"):
            self.caffeinate = subprocess.Popen(["caffeinate", "-ims"])     # no sleep mid-copy
        self.current.start()

    @staticmethod
    def trash_item(p: Path) -> bool:
        """The system Trash (recoverable). Called from the transfer thread."""
        from PySide6.QtCore import QFile
        return bool(QFile.moveToTrash(str(p))) or engine.trash_with_finder(p)

    @staticmethod
    def trash_to(p: Path) -> str | None:
        """The same, saying where in the Trash it went — so it can be put back (Undo). "" when it went by way
        of Finder (in the Trash, but where isn't known); None when it couldn't be moved."""
        from PySide6.QtCore import QFile
        f = QFile(str(p))
        if f.moveToTrash():
            there = f.fileName()
            return there if there and os.path.normpath(there) != os.path.normpath(str(p)) else ""
        return "" if engine.trash_with_finder(p) else None

    def _log(self, line: str) -> None:
        self._log_lines.append(line)
        if not self._panel_soon.isActive():
            self._panel_soon.start()

    def _flush_log(self) -> None:
        if self._log_lines:
            self.panel.log.appendPlainText("\n".join(self._log_lines))
            self._log_lines.clear()

    def _progress(self, d: dict) -> None:
        self._latest = d
        if not self._panel_soon.isActive():
            self._panel_soon.start()

    def _show_progress(self) -> None:
        self._flush_log()
        d, self._latest = self._latest, None
        if d is None or self.current is None:
            return
        now = time.time()
        t_last, b_last = self._last
        if now - t_last >= 0.5:
            inst = (d["done_bytes"] - b_last) / max(now - t_last, 1e-3)
            self._speed = inst if self._speed == 0 else 0.7 * self._speed + 0.3 * inst
            self._last = (now, d["done_bytes"])
        self.panel.progress(d["done_bytes"], d.get("total_bytes", 0), d["done_files"], d.get("total_files", 0),
                            d.get("name", ""), d.get("phase", ""), self._speed)

    def _finished(self, st: dict) -> None:
        global TRANSFERRING
        self._panel_soon.stop()
        self._flush_log()
        self._latest = None
        self.current = None
        self._carry_tags(st)
        sizer().clear()                                   # folder sizes on both sides changed
        self.src.refresh_results()
        self.dst.refresh_results()
        self.sidebar.refresh_empty()
        verb = "Moved" if "Moving" in self._title else "Copied"
        n_ok = st["copied"] + st["skipped"]
        secs = st["seconds"]
        if st["error"]:
            ok, title, detail = False, "Stopped — the drive went away", st["error"]
        elif st["stopped"]:
            ok, title = False, "Stopped"
            n = st["copied"]
            detail = (f"{n:,} file{' was' if n == 1 else 's were'} copied before you stopped. Run the same "
                      "transfer again to finish — what's already there is skipped. Nothing was moved to the Trash.")
        elif st["failed"]:
            ok = False
            title = f"{verb} {n_ok:,} of {st['files']:,} files — {st['failed']} failed"
            detail = "The originals of anything that failed were kept. See Details for which ones and why."
        elif st["kept"]:
            ok = False
            title = (f"Copied {st['files']:,} files — {st['kept']} original{'s' if st['kept'] != 1 else ''} "
                     "couldn't go to the Trash")
            detail = ("The copies are on the drive and verified; those originals are still where they were. "
                      "Delete them yourself once you've checked the copies.")
        else:
            ok = True
            what = f"{st['files']:,} file{'s' if st['files'] != 1 else ''}"
            title = f"{verb} {what} to “{self._dest.name or volume_name(self._dest)}”"
            bits = []
            if st["copied"]:
                bits.append(f"{st['copied']:,} copied" + (" and verified" if self._verify else ""))
            if st["skipped"]:
                bits.append(f"{st['skipped']:,} already there (identical)")
            if st["moved"]:
                bits.append(f"{st['moved']} moved within the drive")
            if st["trashed"]:
                bits.append(f"{st['trashed']} original{'s' if st['trashed'] != 1 else ''} moved to the Trash")
            if st.get("spare_dirs"):
                bits.append(f"{st['spare_dirs']} new folder{'s' if st['spare_dirs'] != 1 else ''} made from spares")
            bits.append(f"{secs:.0f} s")
            detail = "  ·  ".join(bits)
            if st.get("plain_dirs"):
                ok = False
                n = st["plain_dirs"]
                detail += ("\n" + spare_folders.miss_message(
                               st.get("spare_miss", ""), f"{n} new folder{'s were' if n != 1 else ' was'}")
                           + f", so {'they' if n != 1 else 'it'} may not open on the iPhone. In Terminal: "
                           + engine.spares_command(engine.volume_root(self._dest)))
        self.panel.log.appendPlainText(f"— {title}. {detail}")
        eject = str(engine.volume_root(self._dest)) if is_external(self._dest) else ""
        self._batch.append((ok, title, detail))
        if self.queue:
            self._start_next()
            return
        if self.caffeinate is not None:
            self.caffeinate.terminate()
            self.caffeinate = None
        self._in_batch = False
        TRANSFERRING = False
        for pane in (self.src, self.dst):                 # what check_carried passed over meanwhile
            if not pane.is_virtual and pane.location:
                _CARRIED_AT.pop(pane.location, None)
                check_carried(pane.location)
        if len(self._batch) > 1:
            bad = sum(1 for r in self._batch if not r[0])
            ok = bad == 0
            title = (f"All {len(self._batch)} transfers finished" if ok
                     else f"{len(self._batch)} transfers finished — {bad} need{'s' if bad == 1 else ''} a look")
            detail = "   ·   ".join(r[1] for r in self._batch)
        self.panel.finished(ok, title, detail, eject)
        if not ok:
            self.panel.details_btn.setChecked(True)

    def _carry_tags(self, st: dict) -> None:
        """Each copy gets its original's tags; an original that went to the Trash loses its own."""
        placed, gone = st.get("placed") or [], st.get("trashed_paths") or []
        if not placed and not gone:
            return
        try:
            n = tag_store().carry(placed)
            moved = {g.rstrip(os.sep) for g in gone}

            def was_moved(path: str) -> bool:             # it, or a folder it was in, went to the Trash after copying
                while path and path != os.sep:
                    if path in moved:
                        return True
                    path = os.path.dirname(path)
                return False
            # Favorites and To AI follow a moved item (as the app's do); a copy leaves them with the original.
            went = [(a, b) for a, b in placed if was_moved(a)]
            tag_store().carry_labels(went)
            tag_store().forget(gone)
            # People's faces go with a moved photo too (a copy is a new photo: the next scan finds its faces).
            _people_do(lambda store: (store.renamed(went), store.forget_files(gone)))
            try:                                           # a video's chosen cover goes with it, copy or move
                import item_covers
                item_covers.default(self.settings).carry(placed)
            except Exception:  # noqa: BLE001 — best effort: a cover lost is chosen again
                pass
        except OSError as e:
            self.panel.log.appendPlainText(f"   couldn't carry the tags over: {e}")
            return
        if n:
            self.panel.log.appendPlainText(f"   tags went along with {n:,} item{'s' if n != 1 else ''}")
        tags_changed()

    def stop_transfer(self) -> None:
        if self.current is None:
            return
        self.queue.clear()
        self.current.cancel()
        self.panel.detail.setText("Stopping after cleaning up the file in progress…")

    # -- eject
    def eject(self, path: str) -> None:
        if self.current is not None and str(engine.volume_root(self._dest)) == str(engine.volume_root(Path(path))):
            QMessageBox.information(self, "Eject", "Wait for the transfer to finish (or stop it) before ejecting.")
            return
        vol = str(engine.volume_root(Path(path)))
        for pane in (self.src, self.dst):
            if pane.location.startswith(vol) or (pane.is_virtual and pane.folder.startswith(vol)):
                pane.go(str(Path.home()))                   # also stops a search still reading the drive
        self.panel.show()
        self.panel.icon.setPixmap(glyph("eject", THEME.secondary, 22).pixmap(22, 22))
        self.panel.title.setText(f"Ejecting “{os.path.basename(vol)}”…")
        self.panel.detail.setText("Flushing everything to the drive first.")

        def work() -> None:
            os.sync()
            r = subprocess.run(["diskutil", "eject", vol] if IS_MAC else ["umount", vol],
                               capture_output=True, text=True)
            self.bridge.log.emit((r.stdout + r.stderr).strip())
            QTimer.singleShot(0, lambda: self._ejected(vol, r.returncode == 0, (r.stderr or r.stdout).strip()))

        threading.Thread(target=work, daemon=True).start()

    def _ejected(self, vol: str, ok: bool, msg: str) -> None:
        name = os.path.basename(vol)
        if ok:
            self.panel.finished(True, f"“{name}” was ejected", "It's safe to unplug the drive.", "")
        else:
            self.panel.finished(False, f"“{name}” couldn't be ejected",
                                (msg or "Something is still using it.") + " Close anything that has files open "
                                "on it and try again.", vol)
        self.sidebar.rebuild()

    # -- lifecycle
    def busy_windows(self) -> list[QWidget]:
        """The app's other windows that are in the middle of something — a clone, an upscale, a download, a
        save. Quitting with the main window would cut them off (or leave them with no main window)."""
        out = []
        for w in QApplication.topLevelWidgets():
            if w is self or not w.isVisible():
                continue
            if any(bool(getattr(w, name, False)) is True for name in ("running", "saving", "working", "busy")):
                out.append(w)
        return out

    def closeEvent(self, event) -> None:  # noqa: N802
        busy = self.busy_windows()
        if busy:
            names = "\n".join("•  " + (w.windowTitle() or type(w).__name__) for w in busy[:8])
            r = QMessageBox.question(self, app_identity.APP_NAME,
                                     f"Still at work:\n\n{names}\n\nQuit anyway? What's in progress is stopped; "
                                     "what's finished stays.")
            if r != QMessageBox.StandardButton.Yes:
                event.ignore()
                busy[0].raise_()
                return
        if self.current is not None:
            r = QMessageBox.question(self, app_identity.APP_NAME,
                                     "A transfer is still running. Stop it and quit? The file in progress is "
                                     "cleaned up; finished files stay on the drive.")
            if r != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.queue.clear()
            self.current.cancel()
            deadline = time.time() + 15
            while self.current is not None and time.time() < deadline:
                QApplication.processEvents()
                time.sleep(0.05)
        if self.caffeinate is not None:
            self.caffeinate.terminate()
        try:                                              # ffmpeg, mflux, a helper still at work: stopped with the app
            import children
            children.stop_all()
        except Exception:  # noqa: BLE001
            pass
        self.settings.setValue("geometry", self.saveGeometry())
        self._save_layout()
        event.accept()

    def _layout_splitter(self) -> "QSplitter | None":
        """The splitter between the sidebar and the panes."""
        w = self.sidebar.parentWidget()
        return w if isinstance(w, QSplitter) else None

    def _save_layout(self) -> None:
        """The sidebar's width and the list's column widths, for the next launch."""
        sp = self._layout_splitter()
        if sp is not None:
            self.settings.setValue("layout/sidebar", sp.saveState())
        self.settings.setValue("layout/columns", self.src.list.header().saveState())

    def _restore_layout(self) -> None:
        sp, state = self._layout_splitter(), self.settings.value("layout/sidebar")
        if sp is not None and state is not None:
            sp.restoreState(state)
        cols = self.settings.value("layout/columns")
        if cols is not None:
            for pane in (self.src, self.dst):
                pane.list.header().restoreState(cols)
                pane._columns_set = True


# ============================================================================ main


def apply_theme(app: QApplication, window: MainWindow | None = None) -> None:
    global THEME
    scheme = app.styleHints().colorScheme()
    dark = scheme == Qt.ColorScheme.Dark if scheme != Qt.ColorScheme.Unknown else \
        app.palette().color(QPalette.ColorRole.Window).lightness() < 128
    if os.environ.get("PHOTO_BROWSER_THEME") in ("dark", "light"):
        dark = os.environ["PHOTO_BROWSER_THEME"] == "dark"
    look = chosen_look()
    if seasonal_on():                                  # through the holidays, that season's theme of the day
        look = themes.seasonal(_today(), december_wears()) or look
    THEME = Theme(dark, look)
    app.setPalette(THEME.palette())
    global BASE_FONT
    if BASE_FONT is None:
        BASE_FONT = QFont(app.font())                  # the system's, to come back to
    font = QFont(BASE_FONT)
    import ui_sizes                                    # Settings ▸ Text size
    if BASE_FONT.pointSizeF() > 0 and ui_sizes.text_pct() != 100:
        font.setPointSizeF(BASE_FONT.pointSizeF() * ui_sizes.text())
    families = THEME.font_families()
    if families:
        font.setFamilies(families + [BASE_FONT.family()])
    app.setFont(font)
    # The stylesheet after the font, so every widget is polished with the new size; and its own sizes (set in
    # pixels for the path bar, chips, status line…) scaled by Settings ▸ Text size too.
    THEME.glass = glass.on()                           # Settings ▸ Look ▸ Liquid Glass (glass.py)
    app.setStyleSheet(scaled_sheet(THEME.stylesheet() + (glass.stylesheet(THEME) if THEME.glass else ""),
                                   ui_sizes.text()))
    if window is not None:
        window.restyle()
    for w in app.topLevelWidgets():                    # viewers, tool windows: their painted parts too
        w.update()


BASE_FONT: QFont | None = None


def scaled_sheet(sheet: str, scale: float) -> str:
    """A stylesheet with its font sizes (in px or pt) times `scale` — Settings ▸ Text size reaching the words the
    stylesheet sizes itself."""
    if abs(scale - 1.0) < 1e-3:
        return sheet
    return re.sub(r"font-size:\s*([\d.]+)(px|pt)",
                  lambda m: f"font-size: {float(m.group(1)) * scale:.1f}{m.group(2)}", sheet)


def current_look() -> "themes.Look | None":
    """The theme that's on — the season's, while Follow the Seasons has one, else the chosen one."""
    return THEME.look


def chosen_look() -> "themes.Look | None":
    """The theme the person chose (None: Match macOS) — what shows outside the holidays."""
    return themes.Look.from_json(app_identity.settings().value("theme", ""))


def _today():
    return datetime.date.today()


def seasonal_on() -> bool:
    return str(app_identity.settings().value("theme_seasonal", "")) in ("1", "true")


def december_wears() -> str:
    v = str(app_identity.settings().value("theme_december", "both"))
    return v if v in themes.DECEMBER else "both"


def set_seasonal(on: bool, december: str | None = None) -> None:
    """View ▸ Theme ▸ Follow the Seasons: through the holidays (October to New Year's Day) the window wears that
    season's themes, a different one each day; the chosen theme comes back afterwards."""
    s = app_identity.settings()
    s.setValue("theme_seasonal", "1" if on else "")
    if december in themes.DECEMBER:
        s.setValue("theme_december", december)
    _reapply_theme()


def _season_tick() -> None:
    """A new day may be a new theme (or the season's end): looked at now and then while the app is open."""
    if not seasonal_on():
        return
    want = themes.seasonal(_today(), december_wears()) or chosen_look()
    now = THEME.look
    if (want is None) != (now is None) or (want is not None and now is not None and not want.same_looks(now)):
        _reapply_theme()


def my_themes() -> "list[themes.Look]":
    return themes.looks_from_json(app_identity.settings().value("my_themes", ""))


def save_my_theme(name: str, look: "themes.Look") -> None:
    app_identity.settings().setValue(
        "my_themes", themes.looks_to_json(themes.with_saved(my_themes(), look, name)))


def remove_my_theme(name: str) -> None:
    app_identity.settings().setValue(
        "my_themes", themes.looks_to_json([m for m in my_themes() if m.name != name]))


def surprise_look() -> "themes.Look":
    """A ready-made theme other than the one that's on."""
    import random
    now = THEME.look
    return random.choice([p for p in themes.PRESETS if now is None or not p.same_looks(now)])


def _reapply_theme() -> None:
    app = QApplication.instance()
    win = next((w for w in app.topLevelWidgets() if isinstance(w, MainWindow)), None)
    apply_theme(app, win)


def open_settings(parent: QWidget | None = None) -> None:
    """Settings… (⌘,): sizes — text, tiles, the whole interface (settings_window.py, ui_sizes.py)."""
    import settings_window

    def tiles_changed() -> None:
        app = QApplication.instance()
        for w in app.topLevelWidgets():
            if isinstance(w, MainWindow):
                for pane in (w.src, w.dst):
                    pane._relayout()

    def hdr_changed() -> None:
        import media_viewer
        media_viewer.apply_hdr_setting()

    dlg = settings_window.SettingsDialog(parent, settings_window.SettingsHooks(
        text_changed=_reapply_theme, tiles_changed=tiles_changed, relaunch=relaunch_app, hdr_changed=hdr_changed,
        look_changed=_reapply_theme))
    dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dlg.open()


def relaunch_app() -> None:
    """Quits and starts the app again (Settings ▸ Interface size takes one) — after the main window has closed as
    it would on Quit (a running job asks first, and can keep the app open)."""
    app = QApplication.instance()
    win = next((w for w in app.topLevelWidgets() if isinstance(w, MainWindow)), None)
    if win is not None and not win.close():
        return
    from PySide6.QtCore import QProcess
    args = sys.argv[1:] if getattr(sys, "frozen", False) else sys.argv
    QProcess.startDetached(sys.executable, args)
    app.quit()


def open_themes(parent: QWidget | None = None) -> None:
    """View ▸ Theme…: the chooser (theme_window.py)."""
    import theme_window
    dlg = theme_window.ThemeDialog(parent, current_look(), set_look, theme_window.Extras(
        mine=my_themes, save=save_my_theme, remove=remove_my_theme, seasonal=seasonal_on, december=december_wears,
        set_seasonal=set_seasonal, surprise=surprise_look, chosen=chosen_look, today=_today))
    dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dlg.open()                 # over its own window only (a sheet on the Mac) — the rest of the app stays usable


def set_look(look: "themes.Look | None") -> None:
    """Chooses the theme (None: Match macOS) and shows it at once, everywhere. A theme chosen by hand is the
    one that shows: Follow the Seasons goes off (it would otherwise keep wearing the season's)."""
    settings = app_identity.settings()
    settings.setValue("theme", look.to_json() if look is not None else "")
    settings.setValue("theme_seasonal", "")
    _reapply_theme()


def main() -> None:
    ap = argparse.ArgumentParser(description=f"{app_identity.APP_NAME} — browse the SSD, and move files onto it safely.")
    ap.add_argument("--from", dest="src", help="folder to show on the left")
    ap.add_argument("--to", dest="dst", help="folder to show on the right (the SSD)")
    args, _ = ap.parse_known_args()        # launched as an app, Finder may add its own arguments
    # What the app kept under its old name (settings folder, saved logins, logs, thumbnails) comes along —
    # before Qt makes fresh folders under the new one.
    app_identity.carry_over()

    # Settings ▸ Interface size: Qt's scale factor, which has to be set before the app exists.
    import ui_sizes
    ui_sizes.apply_interface_scale()
    # The SimpCity window's browser (Qt WebEngine) needs this set before the app exists.
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv[:1])
    app.setApplicationName(app_identity.APP_NAME)
    app.setApplicationDisplayName(app_identity.APP_NAME)
    app.setStyle("Fusion")
    if not IS_MAC:
        f = app.font()
        f.setFamily("Inter")
        f.setPointSizeF(10)
        app.setFont(f)
    try:                                 # Qt refuses a picture over 256 MB once decoded (an 8K result, a big
        from PySide6.QtGui import QImageReader           # panorama) and hands back nothing: let it read them
        if 0 < QImageReader.allocationLimit() < 4096:
            QImageReader.setAllocationLimit(4096)
    except (ImportError, AttributeError):
        pass
    global THUMBS
    THUMBS = Thumbnails()
    prune_thumbs_later()                 # the thumbnail folder kept to its size (once a day, in the background)
    import edit_undo
    edit_undo.clear()                    # last session's kept originals: its undo steps went with it
    import viewer_surface
    viewer_surface.prepare()             # the viewer's HDR picture (Swift, built once in the background)
    apply_theme(app)
    win = MainWindow(args.src, args.dst)
    clear_download_leftovers_later(win)
    app.styleHints().colorSchemeChanged.connect(lambda _s: apply_theme(app, win))
    global _APP_STATE
    _APP_STATE = app.applicationState()
    app.applicationStateChanged.connect(on_app_state)        # the Dock icon brings every window forward
    season_timer = QTimer(app)                               # Follow the Seasons: a new day, a new theme
    season_timer.timeout.connect(_season_tick)
    season_timer.start(10 * 60 * 1000)
    icon = Path(getattr(sys, "_MEIPASS", HERE)) / "photo_browser_icon.png"
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))                  # run from the code: the Dock shows the app's icon too
    win.show()
    if str(win.settings.value("welcomed", "")) != "true":    # the first launch only
        QTimer.singleShot(400, lambda: win.show_welcome(first=True))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
