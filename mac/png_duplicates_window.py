"""Find Duplicate PNGs… — the window (png_duplicates.py finds and moves). Every PNG that its own folder also has
as a JPEG, HEIC or RAW is listed beside that photo: the PNG on the left, the photo on the right, and why they
were matched. The ones that are surely the same picture, with the PNG no larger than the photo, come ticked;
an upscale (a PNG larger than its photo) and a name-only match are listed unticked. **Move to Duplicate PNGs**
is the confirmation: the ticked PNGs go into a "Duplicate PNGs" folder beside them — moved, never deleted, and
Undo in the main window puts them back. **Hide** is the other way: they stay where they are, out of sight in Photo
Browser (hidden_items.py).

Double-click a picture to see both in the viewer; right-click a row for Not the Same Picture (remembered — the
list Find Duplicates keeps) and Show in Photo Browser.
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QMenu, QProgressBar, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)

import app_identity
import duplicates as D
import png_duplicates as P

PAGE = 80                                          # rows shown at a time ("Show More" for the next)
PIC = 104
COLOR = {"sure": "#30D158", "upscale": "#0A84FF", "check": "#FF9F0A"}


@dataclass
class PngHooks:
    thumb: Callable[[str], QPixmap | None]                   # a thumbnail, or None while it's being made
    set_aside: Callable[[list[str]], "P.Moved"]              # moves them (and says so, with Undo)
    thumbs_ready: object | None = None                       # a Qt signal: thumbnails arrived
    view: Callable[[list[str], str], None] | None = None     # (the pair's files, the one to start at)
    reveal: Callable[[str], None] | None = None
    hide: Callable[[list[str]], int] | None = None           # hidden from the app, left where they are


def human(n: float) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:,.0f} {unit}" if unit in ("bytes", "KB") else f"{n:,.1f} {unit}"
        n /= 1024
    return ""


def kind_of(m: "P.Match") -> str:
    return "sure" if m.sure else "upscale" if (m.look and m.larger) else "check"


class _Pic(QLabel):
    """One picture of a row; a double-click opens the pair in the viewer."""
    opened = Signal(str)

    def __init__(self, path: str, row: "Row") -> None:
        super().__init__(row)
        self.path = path
        self.have = False
        self.setFixedSize(PIC, PIC)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet("background: rgba(128,128,128,40); border-radius: 6px; color: gray")
        self.setText(os.path.splitext(path)[1].upper().lstrip("."))
        self.setToolTip(path)

    def load(self, thumb) -> None:
        if self.have:
            return
        pm = thumb(self.path)
        if pm is not None and not pm.isNull():
            self.setPixmap(pm.scaled(PIC, PIC, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation))
            self.have = True

    def mouseDoubleClickEvent(self, _e) -> None:  # noqa: N802
        self.opened.emit(self.path)


class Row(QFrame):
    """A PNG and the photo it's a copy of."""

    def __init__(self, match: "P.Match", win: "PngDuplicatesWindow") -> None:
        super().__init__()
        self.match = match
        self.win = win
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.tick = QCheckBox()
        self.tick.setChecked(match.png in win.ticked)
        self.tick.setToolTip("Move this PNG to Duplicate PNGs")
        self.tick.toggled.connect(lambda on: win.set_ticked(match.png, on))
        self.pics = [_Pic(match.png, self)] + [_Pic(o, self) for o in match.originals[:2]]
        for pic in self.pics:
            pic.opened.connect(lambda start: win.view(match, start))
        best = match.originals[0]
        more = f"  (+{len(match.originals) - 1} more)" if len(match.originals) > 1 else ""
        title = QLabel(f"<b>{os.path.basename(match.png)}</b> &nbsp;↔&nbsp; "
                       f"<b>{os.path.basename(best)}</b>{more}")
        title.setTextFormat(Qt.TextFormat.RichText)

        def facts(path: str, px: tuple[int, int]) -> str:
            size = human(match.sizes.get(path, 0))
            return f"{px[0]:,} × {px[1]:,} · {size}" if px[0] else size
        detail = QLabel(f"PNG {facts(match.png, match.png_pixels)}     ·     "
                        f"{os.path.splitext(best)[1].upper().lstrip('.')} {facts(best, match.original_pixels)}")
        detail.setStyleSheet("color: gray")
        why = QLabel(match.why)
        why.setStyleSheet(f"color: white; background: {COLOR[kind_of(match)]}; border-radius: 8px; padding: 1px 8px")
        where = os.path.dirname(match.png)
        rel = os.path.relpath(where, win.folder) if win.several else ""
        text = QVBoxLayout()
        text.addWidget(title)
        text.addWidget(detail)
        line = QHBoxLayout()
        line.addWidget(why)
        if rel and rel != ".":
            folder = QLabel(f"in {rel}")
            folder.setStyleSheet("color: gray")
            line.addWidget(folder)
        line.addStretch(1)
        text.addLayout(line)
        text.addStretch(1)
        lay = QHBoxLayout(self)
        lay.addWidget(self.tick)
        lay.addWidget(self.pics[0])
        arrow = QLabel("→")
        arrow.setStyleSheet("color: gray")
        lay.addWidget(arrow)
        for pic in self.pics[1:]:
            lay.addWidget(pic)
        lay.addLayout(text, 1)

    def load(self) -> None:
        for pic in self.pics:
            pic.load(self.win.hooks.thumb)

    def contextMenuEvent(self, e) -> None:  # noqa: N802
        menu = QMenu(self)
        menu.addAction("View Both", lambda: self.win.view(self.match, self.match.png))
        menu.addAction("Not the Same Picture", lambda: self.win.not_same(self.match))
        if self.win.hooks.reveal is not None:
            menu.addAction("Show the PNG in Photo Browser", lambda: self.win.hooks.reveal(self.match.png))
            menu.addAction("Show the Photo in Photo Browser",
                           lambda: self.win.hooks.reveal(self.match.originals[0]))
        menu.exec(e.globalPos())
        menu.deleteLater()


class _Bridge(QObject):
    progress = Signal(str, int, int)
    scanned = Signal(object)                        # the matches, or None when stopped


class PngDuplicatesWindow(QWidget):
    def __init__(self, folder: str | list[str], hooks: PngHooks, parent=None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.folders = [folder] if isinstance(folder, str) else list(folder)
        self.folder = self.folders[0] if len(self.folders) == 1 else os.path.commonpath(self.folders)
        self.hooks = hooks
        self.settings = app_identity.settings()
        self.recursive = str(self.settings.value("pngdups/subfolders", "false")) == "true"
        self.several = self.recursive or len(self.folders) > 1
        self.not_dupes = D.NotDuplicates()
        self.matches: list[P.Match] = []
        self.ticked: set[str] = set()
        self.filter = "all"
        self.shown = PAGE
        self.rows: list[Row] = []
        self.stop = threading.Event()
        self.scanning = False
        self.bridge = _Bridge()
        self.bridge.progress.connect(self._progress)
        self.bridge.scanned.connect(self._scanned)
        if hooks.thumbs_ready is not None:
            self._again = QTimer(self)
            self._again.setSingleShot(True)
            self._again.setInterval(150)
            self._again.timeout.connect(self._load_pictures)
            hooks.thumbs_ready.connect(self._again.start)
        name = os.path.basename(self.folder) or self.folder
        self.setWindowTitle(f"Find Duplicate PNGs — {name}" if len(self.folders) == 1
                            else f"Find Duplicate PNGs — {len(self.folders)} folders")
        self.resize(900, 720)
        self._build()
        QTimer.singleShot(0, self.rescan)

    # ------------------------------------------------------------------ layout
    def _build(self) -> None:
        self.status = QLabel("Looking…")
        self.status.setWordWrap(True)
        self.deep = QCheckBox("Include subfolders")
        self.deep.setChecked(self.recursive)
        self.deep.setToolTip("Each folder is looked at by itself: a PNG is only a copy of a photo in its own folder")
        self.deep.toggled.connect(self._set_deep)
        self.show_box = QComboBox()
        self.show_box.currentIndexChanged.connect(self._set_filter)
        self.rescan_btn = QPushButton("Look Again")
        self.rescan_btn.clicked.connect(self.rescan)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(lambda: self.stop.set())
        self.stop_btn.setVisible(False)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setVisible(False)
        top = QHBoxLayout()
        top.addWidget(self.deep)
        top.addWidget(self.show_box)
        top.addStretch(1)
        top.addWidget(self.stop_btn)
        top.addWidget(self.rescan_btn)

        self.body = QWidget()
        self.list = QVBoxLayout(self.body)
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.addStretch(1)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setWidget(self.body)
        self.more_btn = QPushButton("Show More")
        self.more_btn.clicked.connect(self._more)

        self.sure_btn = QPushButton("Tick the Sure Ones")
        self.sure_btn.setToolTip("The same picture, and the PNG no larger than the photo")
        self.sure_btn.clicked.connect(self.tick_sure)
        self.none_btn = QPushButton("Untick All")
        self.none_btn.clicked.connect(lambda: self.tick_all(False))
        self.count = QLabel("")
        self.count.setStyleSheet("color: gray")
        self.move_btn = QPushButton("Move to Duplicate PNGs")
        self.move_btn.setDefault(True)
        self.move_btn.setToolTip("Each ticked PNG goes into a “Duplicate PNGs” folder beside it. Nothing is "
                                 "deleted, and Undo puts them back.")
        self.move_btn.clicked.connect(self.move_ticked)
        self.hide_btn = QPushButton("Hide")
        self.hide_btn.setToolTip("Leave each ticked PNG where it is, out of sight in Photo Browser — nothing is moved "
                                 "or deleted. Sidebar ▸ Hidden Items shows them again.")
        self.hide_btn.clicked.connect(self.hide_ticked)
        self.hide_btn.setVisible(self.hooks.hide is not None)
        bottom = QHBoxLayout()
        bottom.addWidget(self.sure_btn)
        bottom.addWidget(self.none_btn)
        bottom.addStretch(1)
        bottom.addWidget(self.count)
        bottom.addWidget(self.hide_btn)
        bottom.addWidget(self.move_btn)

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.status)
        lay.addWidget(self.bar)
        lay.addWidget(self.area, 1)
        lay.addWidget(self.more_btn)
        lay.addLayout(bottom)
        self._update_bar()

    # ------------------------------------------------------------------ looking
    def _set_deep(self, on: bool) -> None:
        self.recursive = on
        self.several = on or len(self.folders) > 1
        self.settings.setValue("pngdups/subfolders", "true" if on else "false")
        self.rescan()

    def rescan(self) -> None:
        if self.scanning:
            self.stop.set()
            QTimer.singleShot(150, self.rescan)
            return
        self.stop = threading.Event()
        self.scanning = True
        self.rescan_btn.setEnabled(False)
        self.stop_btn.setVisible(True)
        self.bar.setVisible(True)
        self.bar.setRange(0, 0)
        self.status.setText("Looking…")
        folders, recursive, stop, nd = self.folders, self.recursive, self.stop, self.not_dupes

        def work() -> None:
            found = P.scan(folders, recursive, nd, progress=self.bridge.progress.emit, stop=stop)
            self.bridge.scanned.emit(None if stop.is_set() else found)
        threading.Thread(target=work, daemon=True).start()

    def _progress(self, stage: str, done: int, total: int) -> None:
        if total:
            self.bar.setRange(0, total)
            self.bar.setValue(done)
            self.status.setText(f"{stage}… {done:,} of {total:,}")
        else:
            self.bar.setRange(0, 0)
            self.status.setText(f"{stage}…")

    def _scanned(self, found) -> None:
        self.scanning = False
        self.rescan_btn.setEnabled(True)
        self.stop_btn.setVisible(False)
        self.bar.setVisible(False)
        if found is None:
            self.status.setText("Stopped." + (" Showing the last look." if self.matches else ""))
            return
        self.matches = found
        self.ticked = {m.png for m in found if m.sure}              # the sure ones come ticked
        self.shown = PAGE
        self._fill_filter()
        self._render()
        self._say()

    def _say(self) -> None:
        n = len(self.matches)
        if not n:
            self.status.setText("No PNG here is also a JPEG, HEIC or RAW photo in its folder."
                                + ("" if self.recursive else " (Turn on Include subfolders to look further.)"))
            return
        sure = sum(1 for m in self.matches if m.sure)
        rest = n - sure
        self.status.setText(
            f"{n:,} PNG{'s' if n != 1 else ''} that {'are' if n != 1 else 'is'} also a photo here — "
            f"{sure:,} surely the same picture (ticked)"
            + (f", {rest:,} to look at (an upscale, or only the name matches)." if rest else "."))

    # ------------------------------------------------------------------ the list
    def _fill_filter(self) -> None:
        counts = {"all": len(self.matches), "sure": 0, "upscale": 0, "check": 0}
        for m in self.matches:
            counts[kind_of(m)] += 1
        self.show_box.blockSignals(True)
        self.show_box.clear()
        for key, text in (("all", "All"), ("sure", "Same picture"), ("upscale", "Upscales"), ("check", "Name only")):
            self.show_box.addItem(f"{text} ({counts[key]:,})", key)
        self.show_box.setCurrentIndex(max(0, self.show_box.findData(self.filter)))
        self.show_box.blockSignals(False)

    def _set_filter(self, _i: int) -> None:
        self.filter = str(self.show_box.currentData() or "all")
        self.shown = PAGE
        self._render()

    def _visible(self) -> list["P.Match"]:
        return [m for m in self.matches if self.filter == "all" or kind_of(m) == self.filter]

    def _render(self) -> None:
        for row in self.rows:
            self.list.removeWidget(row)
            row.deleteLater()
        self.rows = []
        visible = self._visible()
        for m in visible[:self.shown]:
            row = Row(m, self)
            self.list.insertWidget(self.list.count() - 1, row)
            self.rows.append(row)
        left = len(visible) - len(self.rows)
        self.more_btn.setVisible(left > 0)
        self.more_btn.setText(f"Show {min(PAGE, left):,} More ({left:,} left)")
        self._load_pictures()
        self._update_bar()

    def _more(self) -> None:
        self.shown += PAGE
        self._render()

    def _load_pictures(self) -> None:
        for row in self.rows:
            row.load()

    # ------------------------------------------------------------------ ticks
    def set_ticked(self, png: str, on: bool) -> None:
        (self.ticked.add if on else self.ticked.discard)(png)
        self._update_bar()

    def tick_sure(self) -> None:
        self.ticked = {m.png for m in self.matches if m.sure}
        self._sync_ticks()

    def tick_all(self, on: bool) -> None:
        self.ticked = {m.png for m in self._visible()} if on else set()
        self._sync_ticks()

    def _sync_ticks(self) -> None:
        for row in self.rows:
            row.tick.blockSignals(True)
            row.tick.setChecked(row.match.png in self.ticked)
            row.tick.blockSignals(False)
        self._update_bar()

    def _update_bar(self) -> None:
        chosen = [m for m in self.matches if m.png in self.ticked]
        n = len(chosen)
        size = sum(m.sizes.get(m.png, 0) for m in chosen)
        self.count.setText(f"{n:,} ticked · {human(size)}" if n else "")
        self.move_btn.setEnabled(n > 0 and not self.scanning)
        self.move_btn.setText(f"Move {n:,} to Duplicate PNGs" if n else "Move to Duplicate PNGs")
        self.hide_btn.setEnabled(n > 0 and not self.scanning and self.hooks.hide is not None)
        self.hide_btn.setText(f"Hide {n:,}" if n else "Hide")
        self.sure_btn.setEnabled(any(m.sure for m in self.matches))
        self.none_btn.setEnabled(n > 0)

    # ------------------------------------------------------------------ doing things
    def view(self, match: "P.Match", start: str) -> None:
        if self.hooks.view is not None:
            self.hooks.view([match.png] + match.originals, start)

    def not_same(self, match: "P.Match") -> None:
        for o in match.originals:
            self.not_dupes.mark([match.png, o])
        self._drop({match.png})
        self._say()

    def _drop(self, pngs: set[str]) -> None:
        self.matches = [m for m in self.matches if m.png not in pngs]
        self.ticked -= pngs
        self._fill_filter()
        self._render()

    def move_ticked(self) -> None:
        """The confirmation: every ticked PNG into the Duplicate PNGs folder beside it. A pair whose files have
        changed since they were compared is left where it is."""
        chosen = [m for m in self.matches if m.png in self.ticked]
        stale = [m for m in chosen if m.changed()]
        pngs = [m.png for m in chosen if m not in stale]
        if not pngs:
            self.status.setText("Those files have changed since they were compared — Look Again.")
            return
        moved = self.hooks.set_aside(pngs)
        self._drop({old for old, _new in moved.done})
        n = len(moved.done)
        said = f"Moved {n:,} PNG{'s' if n != 1 else ''} to Duplicate PNGs — Undo in the main window puts them back."
        if moved.failed:
            first = moved.failed[0]
            said += f" {len(moved.failed):,} couldn't be moved ({os.path.basename(first[0])}: {first[1]})."
        if stale:
            said += f" {len(stale):,} had changed since they were compared and were left — Look Again."
        self.status.setText(said)

    def hide_ticked(self) -> None:
        """The other way: every ticked PNG left where it is, hidden from Photo Browser (hidden_items.py)."""
        chosen = [m.png for m in self.matches if m.png in self.ticked]
        if not chosen or self.hooks.hide is None:
            return
        n = self.hooks.hide(chosen)
        if not n:
            self.status.setText("Nothing was hidden — the drive's record couldn't be written.")
            return
        self._drop(set(chosen))
        self.status.setText(f"Hid {len(chosen):,} PNG{'s' if len(chosen) != 1 else ''} from Photo Browser — left where "
                            "they are. Sidebar ▸ Hidden Items shows them; ⌘Z in the main window takes it back.")

    def closeEvent(self, event) -> None:  # noqa: N802
        self.stop.set()
        super().closeEvent(event)
