"""Find iOS Errors… — the window (ios_errors.py finds and moves). Every photo under the folder that is only iOS's
stand-in ("iOS cannot supply the full resolution image" on a black band) is shown as a tile: the ones whose words
were read come ticked; a band whose words couldn't be read is listed unticked as "Check". **Move to iOS Errors** is
the confirmation: the ticked photos go into an "iOS Errors" folder — one in this folder, or one beside each photo —
moved, never deleted; Undo in the main window puts them back. Double-click a tile to see it in the viewer.
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QObject, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem,
                               QProgressBar, QPushButton, QVBoxLayout, QWidget)

import ios_errors as E

PIC = 150
PATH = Qt.ItemDataRole.UserRole


@dataclass
class IosHooks:
    thumb: Callable[[str], QPixmap | None]                   # a thumbnail, or None while it's being made
    set_aside: Callable[[list[str], bool], "E.Moved"]        # (photos, one folder beside each) → moved, with Undo
    thumbs_ready: object | None = None                       # a Qt signal: thumbnails arrived
    view: Callable[[list[str], str], None] | None = None     # (the photos, the one to start at)


def whole_picture(path: str) -> bytes:
    """The whole photo, small, as PNG bytes — not the app's square tile, which crops the band off (made on the
    looking thread: Qt's pixmaps are the window's)."""
    import io
    im = E._open(path)
    if im is None:
        return b""
    im.thumbnail((PIC * 2, PIC * 2))
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


class _Bridge(QObject):
    found = Signal(object, bytes)
    progress = Signal(int, int, int)
    note = Signal(str)
    done = Signal(object)


class IosErrorsWindow(QWidget):
    def __init__(self, folder: str, hooks: IosHooks, parent=None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.folder, self.hooks = folder, hooks
        self.running = False                       # (MainWindow.busy_windows: Quit asks)
        self.stopping = False
        self.setWindowTitle(f"Find iOS Errors — {os.path.basename(folder.rstrip(os.sep)) or folder}")
        self.resize(940, 680)
        self.bridge = _Bridge()
        self.bridge.found.connect(self._found)
        self.bridge.progress.connect(self._progress)
        self.bridge.note.connect(lambda t: self.status.setText(t))
        self.bridge.done.connect(self._done)

        v = QVBoxLayout(self)
        intro = QLabel("Photos that are only iOS's stand-in — a small copy with “iOS cannot supply the full resolution "
                       "image” on a black band — are found by that band and its words. The ones you leave ticked are "
                       "moved into an “iOS Errors” folder: nothing is deleted, and Undo puts them back.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        opts = QHBoxLayout()
        self.inside = QCheckBox("Look in the folders inside too")
        self.inside.setChecked(True)
        self.where = QComboBox()
        self.where.addItems([f"Into one “{E.FOLDER}” folder in {os.path.basename(folder.rstrip(os.sep)) or 'this folder'}",
                             f"Into an “{E.FOLDER}” folder beside each photo"])
        self.again = QPushButton("Look Again")
        self.again.clicked.connect(self.start)
        opts.addWidget(self.inside)
        opts.addStretch(1)
        opts.addWidget(self.where)
        opts.addWidget(self.again)
        v.addLayout(opts)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setMaximumHeight(6)
        v.addWidget(self.bar)
        self.list = QListWidget()
        self.list.setViewMode(QListView.ViewMode.IconMode)
        self.list.setIconSize(QSize(PIC, PIC))
        self.list.setGridSize(QSize(PIC + 30, PIC + 64))
        self.list.setSpacing(6)
        self.list.setResizeMode(QListView.ResizeMode.Adjust)
        self.list.setMovement(QListView.Movement.Static)
        self.list.setWordWrap(True)
        self.list.itemDoubleClicked.connect(self._open)
        self.list.itemChanged.connect(lambda _it: self._buttons())
        v.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.all_btn = QPushButton("Select All")
        self.all_btn.clicked.connect(lambda: self._tick_all(True))
        self.none_btn = QPushButton("Deselect All")
        self.none_btn.clicked.connect(lambda: self._tick_all(False))
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop)
        self.move_btn = QPushButton("Move to iOS Errors")
        self.move_btn.setDefault(True)
        self.move_btn.clicked.connect(self.move)
        for b in (self.all_btn, self.none_btn):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.stop_btn)
        row.addWidget(self.move_btn)
        v.addLayout(row)
        if hooks.thumbs_ready is not None:
            hooks.thumbs_ready.connect(lambda *_a: self._load_thumbs())
        self.start()

    # ------------------------------------------------------------------ looking
    def start(self) -> None:
        if self.running:
            return
        self.list.clear()
        self.running, self.stopping = True, False
        self.status.setText("Looking…")
        self.bar.setRange(0, 0)
        self._buttons()
        inside = self.inside.isChecked()

        def work() -> None:
            try:
                words = E.Words(self.bridge.note.emit, lambda: self.stopping)
            except Exception as e:  # noqa: BLE001 — no reader: bands are still found, for the person to check
                self.bridge.note.emit(f"The words can't be read here ({e}) — photos with the band are listed to check.")
                words = None
            try:
                result = E.scan(self.folder, inside, words,
                                progress=lambda d, t, f: self.bridge.progress.emit(d, t, f),
                                stop=lambda: self.stopping,
                                on_found=lambda f: self.bridge.found.emit(f, whole_picture(f.path)))
            except Exception as e:  # noqa: BLE001 — said; the window is never left "running"
                result = e
            finally:
                if words is not None:
                    words.close()
            self.bridge.done.emit(result)

        threading.Thread(target=work, daemon=True, name="ios-errors").start()

    def stop(self) -> None:
        self.stopping = True
        self.status.setText("Stopping…")

    def _found(self, f: "E.Found", picture: bytes = b"") -> None:
        sure = f.verdict == "sure"
        it = QListWidgetItem(os.path.basename(f.path) + ("" if sure else "\nCheck — words not read"))
        it.setData(PATH, f.path)
        it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        it.setCheckState(Qt.CheckState.Checked if sure else Qt.CheckState.Unchecked)
        rel = os.path.relpath(f.path, self.folder)
        it.setToolTip(rel + (f"\nRead: “{f.words.strip()}”" if f.words else
                             "\nA black band with white words at the edge — they couldn't be read: have a look"))
        pm = QPixmap()
        if picture and pm.loadFromData(picture):
            it.setIcon(QIcon(pm))
        self.list.blockSignals(True)
        self.list.addItem(it)
        self.list.blockSignals(False)
        if it.icon().isNull():
            self._thumb_for(it)
        self._buttons()

    def _thumb_for(self, it: QListWidgetItem) -> None:
        pm = self.hooks.thumb(it.data(PATH))
        if pm is not None and not pm.isNull():
            it.setIcon(QIcon(pm))

    def _load_thumbs(self) -> None:
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.icon().isNull():
                self._thumb_for(it)

    def _progress(self, done: int, total: int, found: int) -> None:
        self.bar.setRange(0, max(total, 1))
        self.bar.setValue(done)
        self.status.setText(f"Looked at {done:,} of {total:,} photos — {found:,} found so far…")

    def _done(self, result) -> None:
        self.running = False
        self.bar.setRange(0, 1)
        self.bar.setValue(1)
        if isinstance(result, Exception):
            self.status.setText(f"The look stopped: {result}")
        else:
            n = len(result.found)
            sure = sum(1 for f in result.found if f.verdict == "sure")
            parts = [f"Looked at {result.looked:,} photo{'s' if result.looked != 1 else ''}"
                     + (" (stopped)" if self.stopping else "") + ": "
                     + (f"{n:,} {'is' if n == 1 else 'are'} iOS's stand-in" if n else "none is iOS's stand-in")]
            if n and sure < n:
                parts.append(f"{n - sure:,} with the band but words that couldn't be read are unticked — have a look")
            if result.other_words:
                k = result.other_words
                parts.append(f"{k:,} with a black band saying something else (a subtitle?) "
                             f"{'was' if k == 1 else 'were'} left alone")
            if result.reader:
                parts.append(f"Words read by {result.reader}")
            self.status.setText(". ".join(parts) + ".")
        self._buttons()

    # ------------------------------------------------------------------ choosing and moving
    def _ticked(self) -> list[str]:
        return [self.list.item(i).data(PATH) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.CheckState.Checked]

    def _tick_all(self, on: bool) -> None:
        self.list.blockSignals(True)
        for i in range(self.list.count()):
            self.list.item(i).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.list.blockSignals(False)
        self._buttons()

    def _buttons(self) -> None:
        n = len(self._ticked())
        self.move_btn.setText(f"Move {n:,} to {E.FOLDER}" if n else f"Move to {E.FOLDER}")
        self.move_btn.setEnabled(bool(n) and not self.running)
        self.stop_btn.setVisible(self.running)
        self.again.setEnabled(not self.running)
        self.inside.setEnabled(not self.running)
        has = self.list.count() > 0
        self.all_btn.setEnabled(has)
        self.none_btn.setEnabled(has)

    def move(self) -> None:
        paths = self._ticked()
        if not paths or self.running:
            return
        moved = self.hooks.set_aside(paths, self.where.currentIndex() == 1)
        gone = {old for old, _new in moved.done}
        for i in range(self.list.count() - 1, -1, -1):
            if self.list.item(i).data(PATH) in gone:
                self.list.takeItem(i)
        msg = f"Moved {len(gone):,} to “{E.FOLDER}”."
        if moved.failed:
            msg += f" {len(moved.failed):,} couldn't be moved: " + "; ".join(
                f"{os.path.basename(p)} ({why})" for p, why in moved.failed[:4])
        self.status.setText(msg + " Undo in the main window puts them back.")
        self._buttons()

    def _open(self, it: QListWidgetItem) -> None:
        if self.hooks.view is not None:
            paths = [self.list.item(i).data(PATH) for i in range(self.list.count())]
            self.hooks.view(paths, it.data(PATH))

    def closeEvent(self, e) -> None:  # noqa: N802
        self.stopping = True
        super().closeEvent(e)
