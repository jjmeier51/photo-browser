"""Smart Merge… — the window (content_merge.py finds and plans; `photo_browser.Pane.content_merge` does it).

The drive (or the folder it was opened on) is read once; every group of folders holding the same photos and
videos is a card: its folders, how many files they share, which one is recommended to keep everything and why,
and — worked out again on every change — what merging would do ("8 moved in · 13 copies already there go to the
Trash · “Kim K” emptied, to the Trash"). The person can pick another folder of the group as the destination,
choose any folder on the drive, leave a folder out, or leave the whole group alone; Details lists every file.

**Merge N Groups…** lists everything that would go to the Trash, each with its reason, and asks. Then each copy
to be thrown away is read whole beside the one that stays (`content_merge.verify`) — one that isn't the same is
moved in instead — and the merge is done in the main window, with Undo (⌘Z) for all of it.
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QRadioButton, QScrollArea,
                               QVBoxLayout, QWidget)

import content_merge as M

PAGE = 40                                            # groups shown at a time ("Show More" for the next)
PIC = 64


@dataclass
class MergeHooks:
    merge: Callable[[list["M.Plan"]], str]           # does it (moves, tags, the Trash, Undo); returns what to say
    thumb: Callable[[str], QPixmap | None] | None = None
    thumbs_ready: object | None = None               # a Qt signal: thumbnails arrived
    reveal: Callable[[str], None] | None = None


class _Bridge(QObject):
    progress = Signal(str, int, int)
    scanned = Signal(object)
    checked = Signal(object, object)                 # plans, [content_merge.Checked]


def _rel(path: str, root: str) -> str:
    try:
        rel = os.path.relpath(path, root)
    except ValueError:
        return path
    return os.path.basename(root.rstrip(os.sep)) if rel == "." else rel


class Card(QFrame):
    """One group: its folders (the destination chosen with a radio button, each folder in or out), what
    merging would do, and Details."""
    changed = Signal()

    def __init__(self, group: "M.Group", win: "ContentMergeWindow") -> None:
        super().__init__()
        self.setObjectName("MergeCard")
        self.setStyleSheet("#MergeCard { border: 1px solid rgba(128,128,128,0.35); border-radius: 12px; }")
        self.g, self.win = group, win
        self.done = group.merged
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        top = QHBoxLayout()
        self.take = QCheckBox()
        self.take.setChecked(group.chosen)
        self.take.setToolTip("Tick to merge this group (unticked, these folders are left as they are)")
        self.take.toggled.connect(self._taken)
        n = len(group.folders)
        title = QLabel(f"<b>{n} folders</b> share {group.shared:,} photo{'s' if group.shared != 1 else ''} "
                       "and videos" if group.shared != 1 else f"<b>{n} folders</b> share a photo")
        top.addWidget(self.take)
        top.addWidget(title, 1)
        self.pics = QHBoxLayout()
        self.pics.setSpacing(4)
        top.addLayout(self.pics)
        lay.addLayout(top)
        self.dest = QButtonGroup(self)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(2)
        lay.addLayout(self.rows)
        self.ins: dict[str, QCheckBox] = {}
        self.radios: dict[str, QRadioButton] = {}
        for f in group.folders:
            self._row(f.path, f)
        if group.into not in self.radios:
            self._row(group.into, None)
        self.radios[group.into].setChecked(True)
        self.dest.buttonToggled.connect(self._dest_changed)
        self.why = QLabel("")
        self.why.setWordWrap(True)
        self.why.setObjectName("SheetSub")
        lay.addWidget(self.why)
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        btns = QHBoxLayout()
        other = QPushButton("Merge Into Another Folder…")
        other.setToolTip("Any folder on the drive — the group's files all go there")
        other.clicked.connect(self._choose)
        self.details_btn = QPushButton("Details")
        self.details_btn.setCheckable(True)
        self.details_btn.toggled.connect(self._details)
        btns.addWidget(other)
        btns.addStretch(1)
        btns.addWidget(self.details_btn)
        lay.addLayout(btns)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setVisible(False)
        self.details.setMinimumHeight(160)
        lay.addWidget(self.details)
        self.plan: M.Plan | None = None
        self.refresh()
        self.load_pictures()

    def _row(self, path: str, f: "M.Folder | None") -> None:
        row = QHBoxLayout()
        radio = QRadioButton(_rel(path, self.win.root))
        radio.setToolTip("Keep everything here: the other folders' files are moved into this one")
        self.dest.addButton(radio)
        self.radios[path] = radio
        row.addWidget(radio, 1)
        if f is not None:
            extra = f" · {', '.join(f.records)}" if f.records else ""
            extra += f" · {f.rest} other item{'s' if f.rest != 1 else ''}" if f.rest else ""
            info = QLabel(f"{len(f.files):,} photos and videos{extra}")
            info.setObjectName("SheetSub")
            row.addWidget(info)
            box = QCheckBox("Include")
            box.setChecked(True)
            box.setToolTip("Untick to leave this folder out of the merge")
            box.toggled.connect(lambda on, p=path: self._include(p, on))
            self.ins[path] = box
            row.addWidget(box)
        else:
            info = QLabel("chosen by you")
            info.setObjectName("SheetSub")
            row.addWidget(info)
        self.rows.addLayout(row)

    # -- the person's changes
    def _taken(self, on: bool) -> None:
        self.g.chosen = on
        self.refresh()
        self.changed.emit()

    def _include(self, path: str, on: bool) -> None:
        if on:
            self.g.left_out.discard(path)
        else:
            self.g.left_out.add(path)
        self.refresh()
        self.changed.emit()

    def _dest_changed(self, button, on: bool) -> None:
        if not on:
            return
        for path, r in self.radios.items():
            if r is button:
                self.g.into = path
                self.g.left_out.discard(path)                     # the destination is always in
                if path in self.ins:
                    self.ins[path].setChecked(True)
        self.g.why = "chosen by you"
        self.refresh()
        self.changed.emit()

    def _choose(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Merge Into", self.g.into)
        if not path:
            return
        path = os.path.abspath(path)
        if path not in self.radios:
            self._row(path, None)
        self.radios[path].setChecked(True)

    def _details(self, on: bool) -> None:
        self.details.setVisible(on)
        if on:
            self._fill_details()

    # -- what it would do
    def refresh(self) -> None:
        for path, box in self.ins.items():
            box.setEnabled(not self.done and path != self.g.into)
        if self.done:
            self.summary.setText(self.done)
            self.why.setText("")
            self.setEnabled(False)
            return
        self.why.setText(f"Recommended: “{_rel(self.g.into, self.win.root)}” — {self.g.why}."
                         if self.g.why and self.g.why != "chosen by you" else
                         f"Everything goes into “{_rel(self.g.into, self.win.root)}”.")
        self.plan = M.plan(self.g, self.win.found.keys, trash_same=self.win.trash_same())
        self.win.plans_known[id(self.g)] = self.plan
        p = self.plan
        bits = []
        if p.moves:
            bits.append(f"{len(p.moves):,} moved in")
        if p.same:
            bits.append(f"{len(p.same):,} cop{'y' if len(p.same) == 1 else 'ies'} already there "
                        + ("go to the Trash" if p.trash_same else "left where they are"))
        if p.emptied:
            names = ", ".join(f"“{os.path.basename(d)}”" for d in p.emptied[:3]) + (" …" if len(p.emptied) > 3 else "")
            bits.append(f"{names} emptied — to the Trash")
        if p.staying:
            bits.append(f"{len(p.staying)} folder{'s' if len(p.staying) != 1 else ''} keep{'s' if len(p.staying) == 1 else ''} "
                        "subfolders or other files, and stay")
        said = " · ".join(bits) if bits else "Nothing to do — the destination already has everything."
        self.summary.setText(said if self.g.chosen else f"Not ticked — merging it would do this: {said}")
        if self.details.isVisible():
            self._fill_details()

    def _fill_details(self) -> None:
        p = self.plan
        if p is None:
            self.details.setPlainText("Left as it is.")
            return
        root = self.win.root
        lines = [f"Into: {_rel(p.into, root)}", ""]
        if p.moves:
            lines.append(f"Moved in ({len(p.moves):,}):")
            lines += [f"  {_rel(a, root)}  →  {os.path.basename(b)}" for a, b in p.moves]
            lines.append("")
        gone = p.removals()
        if gone:
            lines.append(f"To the Trash ({len(gone):,}):")
            lines += [f"  {_rel(a, root)} — {why}" for a, why in gone]
            lines.append("")
        if p.same and not p.trash_same:
            lines.append(f"Copies left where they are ({len(p.same):,}).")
        self.details.setPlainText("\n".join(lines))

    def load_pictures(self) -> None:
        if self.win.hooks.thumb is None:
            return
        while self.pics.count():
            w = self.pics.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        shown = 0
        for f in self.g.folders:
            for path in f.files:
                if path in self.win.found.keys and shown < 4:
                    pm = self.win.hooks.thumb(path)
                    lab = QLabel()
                    lab.setFixedSize(PIC, PIC)
                    lab.setStyleSheet("background: rgba(128,128,128,0.2); border-radius: 6px;")
                    if pm is not None and not pm.isNull():
                        lab.setPixmap(pm.scaled(PIC, PIC, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                                Qt.TransformationMode.SmoothTransformation).copy(0, 0, PIC, PIC))
                    lab.setToolTip(os.path.basename(path))
                    self.pics.addWidget(lab)
                    shown += 1
            if shown >= 4:
                break

    def set_chosen(self, on: bool) -> None:
        """Select All / Deselect All: the tick, quietly (the window counts once for all of them)."""
        if self.done or self.take.isChecked() == on:
            return
        self.take.blockSignals(True)
        self.take.setChecked(on)
        self.take.blockSignals(False)
        self.g.chosen = on
        self.refresh()

    def merged(self, line: str) -> None:
        self.g.merged = line
        self.done = line
        self.refresh()


class ContentMergeWindow(QWidget):
    def __init__(self, root: str, hooks: MergeHooks, parent=None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.root, self.hooks = os.path.abspath(root), hooks
        self.found = M.Found([], {})
        self.cards: list[Card] = []
        self.plans_known: dict[int, M.Plan] = {}       # group (by id) → its plan as last worked out
        self.shown = PAGE
        self.stop = threading.Event()
        self.busy = False
        self.bridge = _Bridge()
        self.bridge.progress.connect(self._progress)
        self.bridge.scanned.connect(self._scanned)
        self.bridge.checked.connect(self._checked)
        if hooks.thumbs_ready is not None:
            self._again = QTimer(self)
            self._again.setSingleShot(True)
            self._again.setInterval(200)
            self._again.timeout.connect(lambda: [c.load_pictures() for c in self.cards])
            hooks.thumbs_ready.connect(self._again.start)
        self.setWindowTitle(f"Smart Merge — {os.path.basename(self.root.rstrip(os.sep)) or self.root}")
        self.resize(860, 760)
        self._build()
        QTimer.singleShot(0, self.rescan)

    def _build(self) -> None:
        self.status = QLabel("Reading…")
        self.status.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setVisible(False)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop.set)
        self.stop_btn.setVisible(False)
        self.rescan_btn = QPushButton("Look Again")
        self.rescan_btn.clicked.connect(self.rescan)
        self.same_box = QComboBox()
        self.same_box.addItem("Copies the destination already has: to the Trash", True)
        self.same_box.addItem("Copies the destination already has: leave them where they are", False)
        self.same_box.setToolTip("A copy is only thrown away once it has been read whole and found byte for byte the "
                                 "same as the one that stays; its tags and labels pass to that one")
        self.same_box.currentIndexChanged.connect(
            lambda _i: self.plans_known.clear() or [c.refresh() for c in self.cards] or self._update())
        self.all_btn = QPushButton("Select All")
        self.all_btn.setToolTip("Tick every group found — the ones further down (Show More) too")
        self.all_btn.clicked.connect(self.toggle_all)
        self.all_btn.setEnabled(False)
        top = QHBoxLayout()
        top.addWidget(self.all_btn)
        top.addWidget(self.same_box, 1)
        top.addWidget(self.stop_btn)
        top.addWidget(self.rescan_btn)
        self.body = QWidget()
        self.list = QVBoxLayout(self.body)
        self.list.setSpacing(10)
        self.list.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.body)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.more_btn = QPushButton("Show More")
        self.more_btn.clicked.connect(self._more)
        self.more_btn.setVisible(False)
        self.merge_btn = QPushButton("Merge…", objectName="Primary")
        self.merge_btn.clicked.connect(self.merge)
        self.merge_btn.setEnabled(False)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        bottom = QHBoxLayout()
        bottom.addWidget(self.more_btn)
        bottom.addStretch(1)
        bottom.addWidget(close)
        bottom.addWidget(self.merge_btn)
        lay = QVBoxLayout(self)
        lay.addWidget(self.status)
        lay.addWidget(self.bar)
        lay.addLayout(top)
        lay.addWidget(scroll, 1)
        lay.addLayout(bottom)

    def trash_same(self) -> bool:
        return bool(self.same_box.currentData())

    # -- reading
    def rescan(self) -> None:
        if self.busy:
            return
        self.busy = True
        self.stop.clear()
        for c in self.cards:
            c.deleteLater()
        self.cards.clear()
        self.plans_known.clear()
        self.shown = PAGE
        self.status.setText(f"Reading every folder in “{os.path.basename(self.root.rstrip(os.sep)) or self.root}”…")
        self.bar.setRange(0, 0)
        self.bar.setVisible(True)
        self.stop_btn.setVisible(True)
        self.rescan_btn.setEnabled(False)
        self.merge_btn.setEnabled(False)
        root, stop, bridge = self.root, self.stop, self.bridge

        def work() -> None:
            try:
                found = M.scan(root, stop, lambda what, done, total: bridge.progress.emit(what, done, total))
            except Exception as e:  # noqa: BLE001
                found = M.Found([], {})
                found.stopped = True
                bridge.progress.emit(f"Couldn't finish reading: {e}", 0, 0)
            bridge.scanned.emit(found)
        threading.Thread(target=work, daemon=True).start()

    def _progress(self, what: str, done: int, total: int) -> None:
        self.status.setText(f"{what} {done:,}" + (f" of {total:,}" if total else ""))
        if total:
            self.bar.setRange(0, total)
            self.bar.setValue(done)
        else:
            self.bar.setRange(0, 0)

    def _scanned(self, found: "M.Found") -> None:
        self.busy = False
        self.found = found
        self.bar.setVisible(False)
        self.stop_btn.setVisible(False)
        self.rescan_btn.setEnabled(True)
        self._show()
        n = len(found.groups)
        if found.stopped and not n:
            self.status.setText("Stopped before the end — Look Again to read it all.")
        elif not n:
            self.status.setText(f"No folders hold the same photos and videos — {found.folders_read:,} folders and "
                                f"{found.files_read:,} files read.")
        else:
            self.status.setText(f"{n:,} group{'s' if n != 1 else ''} of folders hold the same photos and videos "
                                f"({found.folders_read:,} folders read). None is ticked yet: tick the ones to merge, or "
                                "Select All. Each goes into the folder chosen in it — change that, or leave folders out.")
        self._update()

    def _show(self) -> None:
        for g in self.found.groups[len(self.cards):self.shown]:
            c = Card(g, self)
            c.changed.connect(self._update)
            self.list.insertWidget(self.list.count() - 1, c)
            self.cards.append(c)
        self.more_btn.setVisible(len(self.found.groups) > len(self.cards))
        self.more_btn.setText(f"Show More ({len(self.found.groups) - len(self.cards):,} more)")

    def _more(self) -> None:
        self.shown += PAGE
        self._show()

    def _plan_of(self, g: "M.Group") -> "M.Plan":
        """A group's plan: its card's, else worked out (a group further down, not shown yet, is as recommended)."""
        p = self.plans_known.get(id(g))
        if p is None:
            p = self.plans_known[id(g)] = M.plan(g, self.found.keys, trash_same=self.trash_same())
        return p

    def _plans(self) -> list[tuple["M.Group", "M.Plan"]]:
        out = []
        for g in self.found.groups:
            if g.merged or not g.chosen:
                continue
            p = self._plan_of(g)
            if p.moves or p.emptied or (p.same and p.trash_same):
                out.append((g, p))
        return out

    def _open_groups(self) -> list["M.Group"]:
        return [g for g in self.found.groups if not g.merged]

    def toggle_all(self) -> None:
        """Select All, or — when every group is ticked — Deselect All."""
        groups = self._open_groups()
        on = not (groups and all(g.chosen for g in groups))
        for g in groups:
            g.chosen = on
        for c in self.cards:
            c.set_chosen(on)
        self._update()

    def _update(self) -> None:
        n = len(self._plans())
        self.merge_btn.setText(f"Merge {n} Group{'s' if n != 1 else ''}…" if n else "Merge…")
        self.merge_btn.setEnabled(n > 0 and not self.busy)
        groups = self._open_groups()
        every = bool(groups) and all(g.chosen for g in groups)
        self.all_btn.setText("Deselect All" if every else "Select All")
        self.all_btn.setToolTip("Untick every group" if every else
                                "Tick every group found — the ones further down (Show More) too")
        self.all_btn.setEnabled(bool(groups) and not self.busy)

    # -- merging
    def merge(self) -> None:
        chosen = self._plans()
        if not chosen or self.busy:
            return
        plans = [p for _c, p in chosen]
        moves = sum(len(p.moves) for p in plans)
        gone = [(a, why) for p in plans for a, why in p.removals()]
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Smart Merge")
        box.setText(f"Merge {len(plans)} group{'s' if len(plans) != 1 else ''}?")
        info = f"{moves:,} file{'s' if moves != 1 else ''} will be moved into the folders chosen."
        if gone:
            info += (f"\n\n{len(gone):,} item{'s' if len(gone) != 1 else ''} will go to the Trash — listed under "
                     "Show Details, each with why. A copy goes only once it has been read whole and found the same "
                     "as the one that stays; its tags and labels pass to that one.")
        info += "\n\nNothing is deleted outright, and Undo (⌘Z) puts it all back."
        box.setInformativeText(info)
        if gone:
            box.setDetailedText("\n".join(f"{_rel(a, self.root)} — {why}" for a, why in gone))
        go = box.addButton("Merge", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(go)
        box.exec()
        if box.clickedButton() is not go:
            return
        self.busy = True
        self.stop.clear()
        self.merge_btn.setEnabled(False)
        self.rescan_btn.setEnabled(False)
        self.stop_btn.setVisible(True)
        pairs = [p.to_check() for p in plans]
        total = sum(len(x) for x in pairs)
        self.status.setText("Reading the copies through before anything goes…" if total else "Merging…")
        self.bar.setRange(0, max(1, total))
        self.bar.setValue(0)
        self.bar.setVisible(True)
        stop, bridge = self.stop, self.bridge
        self._merging = chosen

        def work() -> None:
            done = [0]

            def tick(_i: int, _n: int) -> None:
                done[0] += 1
                if done[0] % 10 == 0:
                    bridge.progress.emit("Reading the copies through…", done[0], total)
            checked = [M.verify(x, stop, tick) for x in pairs]
            bridge.checked.emit(plans, checked)
        threading.Thread(target=work, daemon=True).start()

    def _checked(self, plans: list, checked: list) -> None:
        self.bar.setVisible(False)
        self.stop_btn.setVisible(False)
        if self.stop.is_set():
            self.busy = False
            self.rescan_btn.setEnabled(True)
            self.status.setText("Stopped — nothing was moved or thrown away.")
            self._update()
            return
        for p, c in zip(plans, checked):
            M.settle(p, c)                                # a copy that wasn't the same is moved in instead
        try:
            line = self.hooks.merge(plans)
        except Exception as e:  # noqa: BLE001
            line = ""
            QMessageBox.warning(self, "Smart Merge", f"The merge stopped: {e}")
        self.busy = False
        self.rescan_btn.setEnabled(True)
        shown = {id(c.g): c for c in self.cards}
        for g, p in self._merging:
            line2 = f"Merged into “{_rel(p.into, self.root)}”."
            card = shown.get(id(g))
            if card is not None:
                card.merged(line2)
            else:
                g.merged = line2
                g.chosen = False
        differ = sum(len(c.differ) for c in checked)
        self.status.setText((line or "Merged.") + (f" {differ:,} cop{'y' if differ == 1 else 'ies'} turned out not "
                                                   "to be the same, and were moved in instead." if differ else ""))
        self._update()

    def closeEvent(self, event) -> None:  # noqa: N802
        self.stop.set()
        super().closeEvent(event)
