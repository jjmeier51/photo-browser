"""SimpCity Threads — the window onto the shared list (simpcity_threads.py keeps it: on the drive for the iPhone,
and on this Mac).

File ▸ Download ▸ SimpCity Threads…: every person folder that has a thread — the thread's title, the last page
read and when — to search, download from (Get New… opens the downloader on that folder with the thread filled
in), open in the browser, show in the main window, add to or take off. **Find Threads on the Drive** reads every
folder's own download record into the list, which is how folders downloaded before the list existed get on it.

A drive that isn't plugged in still shows what this Mac remembers of it, greyed: there to look at and copy from,
not to download into.
"""
from __future__ import annotations

import os
import threading
from datetime import datetime
from typing import Callable

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

import simpcity_threads as st

WHERE, URL, BASE = Qt.ItemDataRole.UserRole, Qt.ItemDataRole.UserRole + 1, Qt.ItemDataRole.UserRole + 2


def when(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%-d %b %Y") if ts else "not yet"


def matches(row: st.Row, words: str) -> bool:
    """Every word typed is somewhere in the folder, the title or the address (case-blind)."""
    hay = f"{row.folder} {row.title} {row.url}".casefold()
    return all(w in hay for w in words.casefold().split())


class ThreadsWindow(QDialog):
    """`bases()` → the drives connected (folders holding `.Photo Browser Metadata`); `download(folder, url)` opens
    the downloader; `show(folder)` goes there in the main window; `start_at()` → where Add… begins looking;
    `said(text, undo_label, undo)` shows a toast."""

    gathered = Signal(str, int, str)        # drive, threads new to the list, what went wrong ("" = nothing)
    looked = Signal(int, int)               # folders looked into so far, records found so far

    def __init__(self, parent, store: st.Threads, bases: Callable[[], list[str]],
                 download: Callable[[str, str], None], show: Callable[[str], None], start_at: Callable[[], str],
                 said: Callable[[str, str | None, Callable | None], None]) -> None:
        super().__init__(parent)
        self.store, self.bases, self.download, self.show_folder = store, bases, download, show
        self.start_at, self.said = start_at, said
        self.finding = False
        self.stopping = False
        self.setWindowTitle("SimpCity Threads")
        self.resize(900, 520)
        lay = QVBoxLayout(self)
        intro = QLabel("Each person's folder and its SimpCity thread. The list is kept on the drive — the iPhone app "
                       "reads and adds to the same one — and on this Mac. Only addresses, titles and page counts are "
                       "kept; what was downloaded stays in each folder's own record.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search folders, titles and addresses")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self.reload())
        lay.addWidget(self.search)
        self.list = QTreeWidget()
        self.list.setHeaderLabels(["Folder", "Thread", "Pages read", "Last read", "Where"])
        self.list.setRootIsDecorated(False)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setSortingEnabled(True)
        self.list.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        for col, width in enumerate((200, 300, 90, 110)):
            self.list.setColumnWidth(col, width)
        self.list.itemDoubleClicked.connect(lambda _it, _c: self._get_new())
        self.list.itemSelectionChanged.connect(self._selected)
        lay.addWidget(self.list, 1)
        self.empty = QLabel()
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        lay.addWidget(self.empty)
        self.status = QLabel()
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

        row = QHBoxLayout()
        self.get_btn = QPushButton("Get New…")
        self.get_btn.setToolTip("Opens the downloader on this folder with the thread filled in.")
        self.get_btn.clicked.connect(self._get_new)
        self.open_btn = QPushButton("Open Thread")
        self.open_btn.clicked.connect(self._open)
        self.copy_btn = QPushButton("Copy Address")
        self.copy_btn.clicked.connect(self._copy)
        self.show_btn = QPushButton("Show Folder")
        self.show_btn.clicked.connect(self._show)
        self.remove_btn = QPushButton("Remove from List")
        self.remove_btn.setToolTip("Takes the thread off the list on both apps. The folder, its files and its "
                                   "download record are not touched.")
        self.remove_btn.clicked.connect(self._remove)
        for w in (self.get_btn, self.open_btn, self.copy_btn, self.show_btn, self.remove_btn):
            row.addWidget(w)
        row.addStretch(1)
        lay.addLayout(row)
        foot = QHBoxLayout()
        self.add_btn = QPushButton("Add Thread…")
        self.add_btn.clicked.connect(self._add)
        self.find_btn = QPushButton("Find Threads on the Drive")
        self.find_btn.setToolTip("Reads every folder's own SimpCity download record on the connected drives into the "
                                 "list. Only those small record files are read.")
        self.find_btn.clicked.connect(self._find)
        close_btn = QPushButton("Done")
        close_btn.setDefault(True)
        close_btn.clicked.connect(self.accept)
        foot.addWidget(self.add_btn)
        foot.addWidget(self.find_btn)
        foot.addStretch(1)
        foot.addWidget(close_btn)
        lay.addLayout(foot)
        self.gathered.connect(self._found)
        self.looked.connect(lambda folders, records: self.status.setText(
            f"Looking through the drive… {folders:,} folders, {records:,} download records so far."))
        self.reload()

    # -- the list

    def reload(self) -> None:
        words = self.search.text()
        keep = self._current()
        self.list.setSortingEnabled(False)
        self.list.clear()
        connected = self.bases()
        names = {st.Threads.name_of(b) for b in connected}
        shown = total = 0
        for base in connected:
            try:
                rows = self.store.rows(base)
            except OSError:
                rows = []
            total += len(rows)
            for r in rows:
                if matches(r, words):
                    self._add_row(r, base, os.path.join(base, r.folder) if r.folder else base, True)
                    shown += 1
        for name in self.store.known_drives():
            if name in names:
                continue
            rows = self.store.remembered(name)
            total += len(rows)
            for r in rows:
                if matches(r, words):
                    self._add_row(r, "", r.folder, False, name)
                    shown += 1
        self.list.setSortingEnabled(True)
        self.empty.setVisible(shown == 0)
        self.list.setVisible(shown > 0)
        if total == 0:
            self.empty.setText("No threads yet.\nDownload from SimpCity on a person's folder and its thread is listed "
                               "here — or press Find Threads on the Drive to list the folders downloaded before.")
        elif shown == 0:
            self.empty.setText(f"Nothing matches “{words}”.")
        if keep:
            for i in range(self.list.topLevelItemCount()):
                it = self.list.topLevelItem(i)
                if (it.data(0, WHERE), it.data(0, URL)) == keep:
                    self.list.setCurrentItem(it)
                    break
        self._selected()

    def _add_row(self, r: st.Row, base: str, folder: str, here: bool, drive: str = "") -> None:
        name = os.path.basename(r.folder.rstrip("/")) or r.folder or "(the drive)"
        where = os.path.dirname(r.folder) if here else f"{drive} — not connected"
        it = QTreeWidgetItem([name, r.title or r.url, f"{r.pages:,}" if r.pages else "", when(r.read), where])
        it.setData(0, WHERE, folder)
        it.setData(0, URL, r.url)
        it.setData(0, BASE, base)
        it.setData(2, Qt.ItemDataRole.UserRole, r.pages)
        it.setToolTip(0, folder)
        it.setToolTip(1, r.url)
        it.setTextAlignment(2, int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
        if not here:
            for col in range(5):
                it.setForeground(col, self.palette().placeholderText())
        self.list.addTopLevelItem(it)

    def _current(self) -> tuple[str, str] | None:
        it = self.list.currentItem()
        return (it.data(0, WHERE), it.data(0, URL)) if it is not None else None

    def _here(self) -> bool:
        it = self.list.currentItem()
        return it is not None and bool(it.data(0, BASE)) and os.path.isdir(it.data(0, WHERE))

    def _selected(self) -> None:
        on, here = self.list.currentItem() is not None, self._here()
        self.get_btn.setEnabled(here)
        self.show_btn.setEnabled(here)
        self.remove_btn.setEnabled(on and bool(self.list.currentItem().data(0, BASE)))
        self.open_btn.setEnabled(on)
        self.copy_btn.setEnabled(on)

    # -- the buttons

    def _get_new(self) -> None:
        cur = self._current()
        if cur and self._here():
            self.download(*cur)

    def _open(self) -> None:
        cur = self._current()
        if cur:
            QDesktopServices.openUrl(QUrl(cur[1]))

    def _copy(self) -> None:
        cur = self._current()
        if cur:
            QGuiApplication.clipboard().setText(cur[1])
            self.said("The thread's address is copied.", None, None)

    def _show(self) -> None:
        cur = self._current()
        if cur and self._here():
            self.show_folder(cur[0])

    def _remove(self) -> None:
        cur = self._current()
        if not cur:
            return
        folder, url = cur
        try:
            self.store.remove(folder, url)
        except OSError as e:
            QMessageBox.warning(self, "SimpCity Threads", f"Couldn't save the list: {e.strerror or e}")
            return
        self.reload()

        def undo() -> str:
            self.store.note(folder, url)
            if self.isVisible():
                self.reload()
            return f"“{os.path.basename(folder)}”'s thread is back on the list."
        self.said(f"Took “{os.path.basename(folder)}”'s thread off the list. Its folder and files are untouched.",
                  "Undo", undo)

    def _add(self) -> None:
        import simpcity
        folder = QFileDialog.getExistingDirectory(self, "The Person's Folder", self.start_at())
        if not folder:
            return
        if os.path.basename(folder).lower() == simpcity.FOLDER:
            folder = os.path.dirname(folder)                # (from inside its "simpcity" folder: the person's)
        text, ok = QInputDialog.getText(self, "Add Thread", f"The SimpCity thread for “{os.path.basename(folder)}”:",
                                        QLineEdit.EchoMode.Normal, "")
        if not ok:
            return
        base = simpcity.thread_base(text)
        if not base:
            QMessageBox.information(self, "Add Thread", "That isn't a SimpCity thread address. It looks like\n"
                                    "https://simpcity.cr/threads/helen-owen-ig-helenowen.64622/")
            return
        try:
            self.store.note(folder, base)
        except OSError as e:
            QMessageBox.warning(self, "SimpCity Threads", f"Couldn't save the list: {e.strerror or e}")
            return
        self.reload()
        self.said(f"“{os.path.basename(folder)}” has its thread — on the iPhone too, once the drive is there.", None, None)

    def _find(self) -> None:
        if self.finding:
            self.stopping = True
            return
        bases = self.bases()
        if not bases:
            QMessageBox.information(self, "Find Threads on the Drive", "No drive the app knows is connected.")
            return
        self.finding, self.stopping = True, False
        self.find_btn.setText("Stop")
        self.status.setText("Looking through the drive…")

        def work() -> None:
            for base in bases:
                try:
                    n = self.store.gather(base, stop=lambda: self.stopping,
                                          progress=lambda folders, records: self.looked.emit(folders, records))
                    self.gathered.emit(base, n, "")
                except OSError as e:
                    self.gathered.emit(base, 0, e.strerror or str(e))
            self.gathered.emit("", 0, "")
        threading.Thread(target=work, daemon=True, name="simpcity-threads-find").start()

    def _found(self, base: str, new: int, problem: str) -> None:
        if not base:                                        # every drive is done
            self.finding = False
            self.find_btn.setText("Find Threads on the Drive")
            if self.stopping:
                self.status.setText("Stopped — what was found so far is on the list.")
            self.reload()
            return
        name = os.path.basename(base)
        if problem:
            self.status.setText(f"“{name}” couldn't be read: {problem}")
        else:
            self.status.setText(f"“{name}”: {new:,} thread{'' if new == 1 else 's'} new to the list." if new
                                else f"“{name}”: every download record's thread was already on the list.")

    def closeEvent(self, event) -> None:  # noqa: N802 — Qt override
        self.stopping = True
        super().closeEvent(event)
