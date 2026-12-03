"""Folder Info — the panel for a folder's links (folder_info.py keeps them, shared with the iPhone app).

Right-click a folder ▸ **Folder Info…** (Photos ▸ Folder Info…, ⌥⌘I): the folder's Instagram, TikTok and
Facebook profiles, its SimpCity thread, its LinkedIn — each a line to type or paste into, with an **Open**
button beside it — and **More**, a box for anything else.

**Opening it fills in what's already known**: the fields nobody has set are looked up in the downloaders' own
records on the drive (off the window's thread — a record can be megabytes) and filled the moment they're found,
with a line under each saying where it came from. Those are kept as found (`FolderInfo.fill`); what's typed is
kept when Save is pressed, as one undo step (`on_save`).
"""
from __future__ import annotations

import os
import threading
from typing import Callable

from PySide6.QtCore import QObject, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QGridLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
                               QVBoxLayout)

import folder_info as fi


class _Bridge(QObject):
    found = Signal(object)             # what the downloads say, back on the window's thread


class FolderInfoDialog(QDialog):
    """`on_save(folder, {key: text})` is called with the fields as typed when Save is pressed and something
    changed. `open_url(address)` opens a link (the default: the Mac's browser)."""

    def __init__(self, parent, folder: str, store: fi.FolderInfo, on_save: Callable[[str, dict], None],
                 open_url: Callable[[str], None] | None = None, look: bool = True) -> None:
        super().__init__(parent)
        self.folder, self.store, self.on_save = os.path.abspath(folder), store, on_save
        self.open_url = open_url or (lambda url: QDesktopServices.openUrl(QUrl(url)))
        name = os.path.basename(self.folder) or self.folder
        self.setWindowTitle(f"Folder Info — {name}")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        head = QLabel(f"<b>{name}</b>")
        head.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(head)
        where = QLabel(self.folder)
        where.setObjectName("SheetSub")
        where.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        where.setWordWrap(True)
        lay.addWidget(where)

        info = store.get(self.folder)
        self.kept = {k: info[k][0] if k in info else "" for k in fi.KEYS}       # as the store has them
        self.auto = {k for k in fi.KEYS if k in info and info[k][2]}
        self.edits: dict[str, QLineEdit] = {}
        self.hints: dict[str, QLabel] = {}
        self.opens: dict[str, QPushButton] = {}
        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        grid.setHorizontalSpacing(12)
        row = 0
        for key, title, placeholder in fi.FIELDS:
            if key == "more":
                continue
            grid.addWidget(QLabel(title), row, 0)
            edit = QLineEdit(self.kept[key])
            edit.setPlaceholderText(placeholder)
            edit.setClearButtonEnabled(True)
            edit.textEdited.connect(lambda _t, k=key: self._typed(k))
            edit.textChanged.connect(lambda _t, k=key: self._links_changed(k))
            grid.addWidget(edit, row, 1)
            btn = QPushButton("Open")
            btn.setToolTip("Open it in the browser")
            btn.clicked.connect(lambda _=False, k=key: self.open_field(k))
            grid.addWidget(btn, row, 2)
            hint = QLabel("")
            hint.setObjectName("SheetSub")
            grid.addWidget(hint, row + 1, 1, 1, 2)
            self.edits[key], self.hints[key], self.opens[key] = edit, hint, btn
            row += 2
        lay.addLayout(grid)
        lay.addWidget(QLabel("More"))
        self.more = QPlainTextEdit()
        self.more.setPlainText(self.kept["more"])
        self.more.setPlaceholderText("Anything else worth keeping with this folder — other profiles, notes…")
        self.more.setMinimumHeight(96)
        self.more.setTabChangesFocus(True)
        lay.addWidget(self.more, 1)
        self.status = QLabel("")
        self.status.setObjectName("SheetSub")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        QShortcut(QKeySequence.StandardKey.Save, self, self.save)
        for key in self.edits:
            self._hint(key)
            self._links_changed(key)
        self.status.setText(self._kept_note())

        self.looking = False
        self.bridge = _Bridge(self)
        self.bridge.found.connect(self._found, Qt.ConnectionType.QueuedConnection)
        if look:
            self.look()

    # -- what's already known
    def look(self) -> None:
        """Reads the folder's download records off the window's thread; `_found` takes what they say."""
        if self.looking:
            return
        self.looking = True
        self.status.setText("Looking in this folder's downloads for its profiles…")
        folder, bridge = self.folder, self.bridge

        def work() -> None:
            try:
                found = fi.known(folder)
            except Exception:  # noqa: BLE001 — a record that can't be read just fills nothing in
                found = {}
            try:
                bridge.found.emit(found)
            except RuntimeError:                           # the panel was closed meanwhile
                pass
        threading.Thread(target=work, name="folder-info", daemon=True).start()

    def _found(self, found: dict) -> None:
        self.looking = False
        try:
            got = self.store.fill(self.folder, found)
        except OSError as e:
            self.status.setText(f"What the downloads say couldn't be kept: {e.strerror or e}")
            got = []
        for key in got:
            edit = self.edits.get(key)
            if edit is None:
                continue
            untouched = edit.text().strip() == self.kept[key]       # not typed into since the panel opened
            self.kept[key] = found[key]
            self.auto.add(key)
            if untouched:
                edit.setText(found[key])
            self._hint(key)
        if got:
            names = [dict((k, n) for k, n, _p in fi.FIELDS)[k] for k in got]
            self.status.setText(f"Filled in {', '.join(names)} from this folder's downloads.   " + self._kept_note())
        else:
            self.status.setText(self._kept_note())

    def _kept_note(self) -> str:
        return ("Kept on the drive — the iPhone app's Get Info shows the same." if fi.drive_base(self.folder)
                else "Kept on this Mac (this folder isn't on a drive the iPhone app has opened).")

    # -- the fields
    def _typed(self, key: str) -> None:
        self._hint(key)

    def _hint(self, key: str) -> None:
        """The line under a field: where its value came from, while it's still the one that was found."""
        found = key in self.auto and self.edits[key].text().strip() == self.kept[key] and bool(self.kept[key])
        self.hints[key].setText(f"From {fi.SOURCES.get(key, 'the downloads')} — type over it to change it."
                                if found else "")
        self.hints[key].setVisible(found)

    def _links_changed(self, key: str) -> None:
        urls = fi.links(key, self.edits[key].text())
        self.opens[key].setEnabled(bool(urls))
        self.opens[key].setText("Open" if len(urls) < 2 else f"Open {len(urls)}")

    def open_field(self, key: str) -> list[str]:
        urls = fi.links(key, self.edits[key].text())
        for url in urls[:6]:
            self.open_url(url)
        return urls

    def values(self) -> dict[str, str]:
        out = {k: e.text().strip() for k, e in self.edits.items()}
        out["more"] = self.more.toPlainText().strip()
        return out

    def changed(self) -> dict[str, str]:
        """The fields whose text isn't what's kept."""
        return {k: v for k, v in self.values().items() if v != self.kept.get(k, "")}

    def save(self) -> None:
        changed = self.changed()
        if changed:
            self.on_save(self.folder, changed)
        self.accept()
