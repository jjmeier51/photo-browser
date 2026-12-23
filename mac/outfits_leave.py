"""Identify Outfits ▸ Leave Out… — what a Find passes over (`outfits.LeaveOut`, kept by folder on the Mac).

Two halves. **Folders**: the folder's subfolders as a tree with a tick each — untick one and it, and everything in
it, isn't gone into. **Videos**: every video under the folder with its length and date (read in the background,
lengths kept between times), each with a tick; click a heading to sort — longest first finds the concert film —
and type to find one by name. Above the list, two rules that also cover videos added later: leave out videos
longer than so many minutes, and only look at videos dated within a span of days. Each video left out says why
(you chose / its folder / longer than… / its date).

Nothing here touches a file: it only decides what the next Find looks at.
"""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime
from typing import Callable

from PySide6.QtCore import QDate, QObject, Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QSplitter,
                               QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

import outfits

REL = Qt.ItemDataRole.UserRole
SORT = Qt.ItemDataRole.UserRole + 1
C_TICK, C_NAME, C_FOLDER, C_LENGTH, C_DATE, C_WHY = range(6)
SHOWS = [("all", "All Videos"), ("out", "Left Out"), ("in", "Looked At")]


def clock(seconds: float | None) -> str:
    if not seconds or seconds <= 0:
        return "—"
    s = int(round(seconds))
    h, rest = divmod(s, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class _Sorted(QTableWidgetItem):
    """A cell sorted by what it stands for (seconds, a time), not by its words."""

    def __lt__(self, other) -> bool:
        a, b = self.data(SORT), other.data(SORT)
        if a is None or b is None:
            return super().__lt__(other)
        return a < b


class _Bridge(QObject):
    rows = Signal(object)
    ended = Signal(int)


class LeaveOutDialog(QDialog):
    def __init__(self, folder: str, rules: outfits.LeaveOut, taken: Callable[[str], float | None] | None = None,
                 parent=None) -> None:
        super().__init__(parent)
        self.folder = folder
        self.taken = taken or (lambda p: None)
        self.no_folders: set[str] = set(rules.folders)
        self.no_videos: set[str] = set(rules.videos)
        self.videos: dict[str, tuple[float | None, float | None]] = {}       # rel → (seconds, taken)
        self.row_of: dict[str, QTableWidgetItem] = {}                         # rel → its tick cell
        self.stopped = threading.Event()
        self.bridge = _Bridge()
        self.bridge.rows.connect(self._add_rows)
        self.bridge.ended.connect(self._listed)
        self.listing = True
        self.setWindowTitle(f"Leave Out of a Find — {os.path.basename(folder.rstrip(os.sep)) or folder}")
        self.resize(1080, 640)
        self._build(rules)
        self._fill_folders()
        threading.Thread(target=self._list_videos, daemon=True, name="outfits-leave-videos").start()

    # ------------------------------------------------------------------ the window
    def _build(self, rules: outfits.LeaveOut) -> None:
        v = QVBoxLayout(self)
        split = QSplitter()
        v.addWidget(split, 1)

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(QLabel("<b>Folders</b> — untick one to leave it, and everything in it, out"))
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.itemExpanded.connect(self._expand)
        self.tree.itemChanged.connect(self._folder_ticked)
        lv.addWidget(self.tree, 1)
        split.addWidget(left)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.addWidget(QLabel("<b>Videos</b> — untick one to leave it out; click a heading to sort"))
        long_row = QHBoxLayout()
        self.long_box = QCheckBox("Leave out videos longer than")
        self.long_box.setChecked(bool(rules.longer))
        self.long_spin = QDoubleSpinBox()
        self.long_spin.setRange(0.5, 600)
        self.long_spin.setDecimals(1)
        self.long_spin.setSingleStep(5)
        self.long_spin.setValue(rules.longer or 20)
        self.long_spin.setSuffix(" minutes")
        long_row.addWidget(self.long_box)
        long_row.addWidget(self.long_spin)
        long_row.addStretch(1)
        rv.addLayout(long_row)
        date_row = QHBoxLayout()
        self.from_box = QCheckBox("Only videos dated from")
        self.from_edit = QDateEdit()
        self.to_box = QCheckBox("up to")
        self.to_edit = QDateEdit()
        for box, edit, day, fallback in ((self.from_box, self.from_edit, rules.since, QDate(2023, 3, 17)),
                                         (self.to_box, self.to_edit, rules.until, QDate.currentDate())):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("d MMM yyyy")
            got = QDate.fromString(day, "yyyy-MM-dd") if day else QDate()
            edit.setDate(got if got.isValid() else fallback)
            box.setChecked(bool(day) and got.isValid())
            date_row.addWidget(box)
            date_row.addWidget(edit)
        date_row.addStretch(1)
        rv.addLayout(date_row)
        find_row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a video by name or folder")
        self.search.setClearButtonEnabled(True)
        self.show_box = QComboBox()
        for key, text in SHOWS:
            self.show_box.addItem(text, key)
        find_row.addWidget(self.search, 1)
        find_row.addWidget(self.show_box)
        rv.addLayout(find_row)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["", "Name", "Folder", "Length", "Date", "Left out because"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        head = self.table.horizontalHeader()
        head.setSectionResizeMode(C_TICK, QHeaderView.ResizeMode.ResizeToContents)
        head.setSectionResizeMode(C_NAME, QHeaderView.ResizeMode.Stretch)
        head.setSectionResizeMode(C_FOLDER, QHeaderView.ResizeMode.Stretch)
        for c in (C_LENGTH, C_DATE, C_WHY):
            head.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemChanged.connect(self._video_ticked)
        rv.addWidget(self.table, 1)
        pick_row = QHBoxLayout()
        self.count = QLabel("Listing the videos…")
        self.out_btn = QPushButton("Leave Out the Selected")
        self.out_btn.clicked.connect(lambda: self._tick_selected(False))
        self.in_btn = QPushButton("Look at the Selected")
        self.in_btn.clicked.connect(lambda: self._tick_selected(True))
        pick_row.addWidget(self.count, 1)
        pick_row.addWidget(self.out_btn)
        pick_row.addWidget(self.in_btn)
        rv.addLayout(pick_row)
        split.addWidget(right)
        split.setSizes([300, 780])

        for w in (self.long_box, self.from_box, self.to_box):
            w.toggled.connect(lambda _on: self._reasons())
        self.long_spin.valueChanged.connect(lambda _v: self._reasons())
        self.from_edit.dateChanged.connect(lambda _d: self._reasons())
        self.to_edit.dateChanged.connect(lambda _d: self._reasons())
        self.search.textChanged.connect(lambda _t: self._filter())
        self.show_box.currentIndexChanged.connect(lambda _i: self._filter())

        bottom = QHBoxLayout()
        everything = QPushButton("Look at Everything")
        everything.setToolTip("Every folder and video ticked again, both rules off")
        everything.clicked.connect(self._everything)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        bottom.addWidget(everything)
        bottom.addStretch(1)
        bottom.addWidget(buttons)
        v.addLayout(bottom)

    # ------------------------------------------------------------------ the rules as they stand
    def rules(self) -> outfits.LeaveOut:
        return outfits.LeaveOut(
            folders=sorted(self.no_folders), videos=sorted(self.no_videos),
            longer=float(self.long_spin.value()) if self.long_box.isChecked() else None,
            since=self.from_edit.date().toString("yyyy-MM-dd") if self.from_box.isChecked() else "",
            until=self.to_edit.date().toString("yyyy-MM-dd") if self.to_box.isChecked() else "")

    def _in_left_out_folder(self, rel: str) -> bool:
        return any(rel.startswith(f + "/") for f in self.no_folders)

    def why(self, rel: str, rules: outfits.LeaveOut | None = None) -> str:
        """Why this video is passed over, in the person's words — "" when it's looked at."""
        rules = rules or self.rules()
        if rel in self.no_videos:
            return "you chose"
        if self._in_left_out_folder(rel):
            return "its folder"
        seconds, when = self.videos.get(rel, (None, None))
        got = rules.why(seconds, when)
        return f"longer than {rules.longer:g} min" if got == "long" else "its date" if got == "date" else ""

    # ------------------------------------------------------------------ folders
    def _children(self, path: str) -> list[str]:
        try:
            return sorted((e.name for e in os.scandir(path) if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")),
                          key=str.casefold)
        except OSError:
            return []

    def _folder_item(self, path: str) -> QTreeWidgetItem:
        rel = outfits.rel_key(path, self.folder)
        item = QTreeWidgetItem([os.path.basename(path)])
        item.setData(0, REL, rel)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(0, Qt.CheckState.Unchecked if rel in self.no_folders else Qt.CheckState.Checked)
        if self._children(path):
            item.addChild(QTreeWidgetItem(["…"]))                            # filled when it's opened
        return item

    def _fill_folders(self) -> None:
        self.tree.blockSignals(True)
        self.tree.clear()
        for name in self._children(self.folder):
            self.tree.addTopLevelItem(self._folder_item(os.path.join(self.folder, name)))
        self.tree.blockSignals(False)
        if not self.tree.topLevelItemCount():
            self.tree.addTopLevelItem(QTreeWidgetItem(["(no folders inside)"]))

    def _expand(self, item: QTreeWidgetItem) -> None:
        if item.childCount() == 1 and item.child(0).data(0, REL) is None:
            self.tree.blockSignals(True)
            item.takeChild(0)
            base = os.path.join(self.folder, *str(item.data(0, REL)).split("/"))
            for name in self._children(base):
                item.addChild(self._folder_item(os.path.join(base, name)))
            self.tree.blockSignals(False)

    def _folder_ticked(self, item: QTreeWidgetItem, _column: int) -> None:
        rel = item.data(0, REL)
        if rel is None:
            return
        if item.checkState(0) == Qt.CheckState.Checked:
            self.no_folders.discard(rel)
        else:
            self.no_folders.add(rel)
        self._reasons()

    # ------------------------------------------------------------------ videos
    def _list_videos(self) -> None:
        """Every video under the folder with its length and date — off the window's thread, a few dozen at a time."""
        kept = None
        try:
            kept = outfits.Kept()
        except Exception:  # noqa: BLE001 — no store: the lengths are read and not kept
            kept = None
        batch, n = [], 0
        try:
            for path in outfits.files_under(self.folder, "videos", self.stopped.is_set):
                if self.stopped.is_set():
                    break
                seconds = kept.length(path) if kept is not None else outfits.video_length(path)
                try:
                    when = self.taken(path)
                except Exception:  # noqa: BLE001 — no date to go by
                    when = None
                if when is None:
                    try:
                        when = os.stat(path).st_mtime
                    except OSError:
                        when = None
                batch.append((outfits.rel_key(path, self.folder), seconds, when))
                n += 1
                if len(batch) >= 40:
                    self.bridge.rows.emit(batch)
                    batch = []
            if batch and not self.stopped.is_set():
                self.bridge.rows.emit(batch)
        finally:
            if kept is not None:
                kept.flush()
            if not self.stopped.is_set():
                self.bridge.ended.emit(n)

    def _add_rows(self, rows: list) -> None:
        rules = self.rules()
        self.table.setSortingEnabled(False)
        self.table.blockSignals(True)
        for rel, seconds, when in rows:
            self.videos[rel] = (seconds, when)
            r = self.table.rowCount()
            self.table.insertRow(r)
            tick = QTableWidgetItem()
            tick.setFlags((tick.flags() | Qt.ItemFlag.ItemIsUserCheckable) & ~Qt.ItemFlag.ItemIsEditable)
            tick.setData(REL, rel)
            tick.setCheckState(Qt.CheckState.Unchecked if rel in self.no_videos else Qt.CheckState.Checked)
            name = _Sorted(os.path.basename(rel))
            name.setData(SORT, os.path.basename(rel).casefold())
            where = _Sorted(os.path.dirname(rel) or "(this folder)")
            where.setData(SORT, os.path.dirname(rel).casefold())
            length = _Sorted(clock(seconds))
            length.setData(SORT, float(seconds or 0))
            length.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            date = _Sorted(datetime.fromtimestamp(when).strftime("%-d %b %Y") if when else "—")
            date.setData(SORT, float(when or 0))
            for c, cell in ((C_TICK, tick), (C_NAME, name), (C_FOLDER, where), (C_LENGTH, length), (C_DATE, date),
                            (C_WHY, QTableWidgetItem(""))):
                self.table.setItem(r, c, cell)
            self.row_of[rel] = tick
            self._paint(tick, self.why(rel, rules))
        self.table.blockSignals(False)
        self.count.setText(f"Listing the videos… {len(self.videos):,} so far")
        self._filter(count=False)

    def _listed(self, _n: int) -> None:
        self.listing = False
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(C_LENGTH, Qt.SortOrder.DescendingOrder)       # the longest first: the film is on top
        self._filter()

    def _paint(self, tick: QTableWidgetItem, why: str) -> None:
        """A row's reason, and the row greyed when it's left out."""
        r = tick.row()
        cell = self.table.item(r, C_WHY)
        if cell is not None:
            cell.setText(why)
        brush = QBrush(QColor(140, 140, 140)) if why else QBrush()
        for c in (C_NAME, C_FOLDER, C_LENGTH, C_DATE, C_WHY):
            it = self.table.item(r, c)
            if it is not None:
                it.setForeground(brush)

    def _reasons(self) -> None:
        rules = self.rules()
        self.table.blockSignals(True)
        for rel, tick in self.row_of.items():
            self._paint(tick, self.why(rel, rules))
        self.table.blockSignals(False)
        self._filter()

    def _filter(self, count: bool = True) -> None:
        words = self.search.text().casefold().split()
        show = self.show_box.currentData()
        rules = self.rules()
        out = {"you chose": 0, "its folder": 0, "long": 0, "its date": 0}
        for rel, tick in self.row_of.items():
            why = self.why(rel, rules)
            if why:
                out["long" if why.startswith("longer") else why] += 1
            hidden = (bool(words) and not all(w in rel.casefold() for w in words)) \
                or (show == "out" and not why) or (show == "in" and bool(why))
            self.table.setRowHidden(tick.row(), hidden)
        if count and not self.listing:
            total, gone = len(self.row_of), sum(out.values())
            parts = [f"{n:,} {word}" for word, n in (("chosen", out["you chose"]), ("in folders left out", out["its folder"]),
                                                     ("too long", out["long"]), ("by date", out["its date"])) if n]
            self.count.setText(f"{total:,} video{'' if total == 1 else 's'}" + (
                f" — {gone:,} left out ({', '.join(parts)})" if gone else " — all looked at"))

    def _video_ticked(self, item: QTableWidgetItem) -> None:
        if item.column() != C_TICK:
            return
        rel = item.data(REL)
        if item.checkState() == Qt.CheckState.Checked:
            self.no_videos.discard(rel)
        else:
            self.no_videos.add(rel)
        self.table.blockSignals(True)
        self._paint(item, self.why(rel))
        self.table.blockSignals(False)
        self._filter()

    def _tick_selected(self, on: bool) -> None:
        rows = {i.row() for i in self.table.selectedItems()}
        self.table.blockSignals(True)
        for r in rows:
            tick = self.table.item(r, C_TICK)
            if tick is None or self.table.isRowHidden(r):
                continue
            rel = tick.data(REL)
            tick.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
            (self.no_videos.discard if on else self.no_videos.add)(rel)
        self.table.blockSignals(False)
        self._reasons()

    def _everything(self) -> None:
        self.no_folders.clear()
        self.no_videos.clear()
        for box in (self.long_box, self.from_box, self.to_box):
            box.setChecked(False)
        self._fill_folders()
        self.table.blockSignals(True)
        for tick in self.row_of.values():
            tick.setCheckState(Qt.CheckState.Checked)
        self.table.blockSignals(False)
        self._reasons()

    # ------------------------------------------------------------------ closing
    def _stop(self) -> None:
        self.stopped.set()

    def accept(self) -> None:
        self._stop()
        super().accept()

    def reject(self) -> None:
        self._stop()
        super().reject()

    def closeEvent(self, e) -> None:  # noqa: N802
        self._stop()
        super().closeEvent(e)


def wait_listed(dialog: LeaveOutDialog, app, seconds: float = 30.0) -> None:
    """(For trying it out: let the background listing finish.)"""
    began = time.monotonic()
    while dialog.listing and time.monotonic() - began < seconds:
        app.processEvents()
        time.sleep(0.02)
