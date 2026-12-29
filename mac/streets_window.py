"""Read Locations and Street Names (right-click a folder / Tools menu; the store is `streets.py`).

Two things a search needs before it can find photos by *where*, and this window does both for a folder and the
folders inside it:

- **Read Locations** — the GPS inside each photo and video, read once and kept on the Mac. Nothing leaves the Mac.
  After it a plain word finds photos by town, region or country ("paris"), and `place:`, `near:` and the rest answer
  at once instead of reading files as they go.
- **Read Locations and Name Streets** — the same, then the street, neighbourhood, landmarks and postcode of each
  spot the photos were taken at, from Apple's geocoder. **The window says exactly what is sent before anything is**:
  each spot's coordinates rounded to about a hundred metres — never a photo, a name or a date. About a spot a
  second (Apple's limit), the most-photographed first; Stop keeps what was named, and the next run goes on from
  there.

While it runs the window sets `running`, so Quit asks first. The work is on its own thread and tells the window
through signals.
"""
from __future__ import annotations

import os
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget

import streets


def _n(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def summary(r: "streets.Report", naming: bool) -> str:
    """What a run came to, in a sentence or two."""
    if r.files == 0:
        return "No photos or videos in there."
    if r.located == 0:
        return f"None of the {_n(r.files, 'photo or video', 'photos and videos')} has a location inside it."
    bits = [f"{_n(r.located, 'photo or video', 'photos and videos')} of {r.files:,} "
            f"{'has' if r.located == 1 else 'have'} a location, at {_n(r.spots, 'spot')}."]
    if naming:
        if r.named:
            bits.append(f"{_n(r.named, 'spot')} named just now.")
        if r.left and r.stopped:
            bits.append(f"Stopped — {_n(r.left, 'spot')} still to name; run it again to go on.")
        elif r.left and r.problem:
            bits.append(f"{_n(r.left, 'spot')} still to name: {r.problem}.")
        elif not r.left:
            bits.append("Every one has its street — search street:… or just type a street's name.")
    else:
        if r.stopped:
            bits.append("Stopped.")
        elif r.left:
            bits.append(f"{_n(r.left, 'spot')} of them {'has' if r.left == 1 else 'have'} no street name yet.")
    return " ".join(bits)


class _Signals(QObject):
    said = Signal(str, object)          # words, part done (a float) or None
    done = Signal(object)               # the Report


class StreetsWindow(QWidget):
    finished = Signal(object, bool)     # (the Report, whether streets were asked for)

    def __init__(self, folder: str, what: str, store: "streets.Streets | None" = None, parent=None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle("Locations and Street Names")
        self.setMinimumWidth(560)
        self.folder = folder
        self.store = store or streets.shared()
        self.running = False                    # (MainWindow.busy_windows: Quit asks)
        self.naming = False
        self.stop = threading.Event()
        self.signals = _Signals()
        self.signals.said.connect(self._said)
        self.signals.done.connect(self._done)

        v = QVBoxLayout(self)
        title = QLabel(f"Where the photos in {what} were taken")
        title.setObjectName("SheetTitle")
        title.setWordWrap(True)
        v.addWidget(title)
        about = QLabel(
            "<b>Read Locations</b> reads the location inside each photo and video, once, and keeps it on this Mac. "
            "Nothing leaves the Mac. Afterwards a search finds photos by town, region or country — just type "
            "“paris”.<br><br>"
            "<b>Read Locations and Name Streets</b> also finds the street, neighbourhood, landmarks and postcode "
            "of each spot, so a search finds “abbey road” or <i>street:rivoli</i>. For that, each spot's "
            "coordinates — rounded to about 100 metres, and nothing else: no photo, no file name, no date — are "
            "sent to Apple's geocoder, the one Maps uses. It answers about one spot a second; the names are kept "
            "on this Mac, never on the drive.")
        about.setWordWrap(True)
        about.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(about)
        self.status = QLabel(self._standing())
        self.status.setWordWrap(True)
        self.status.setObjectName("SheetSub")
        v.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setVisible(False)
        v.addWidget(self.bar)
        row = QHBoxLayout()
        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self._close_pressed)
        self.locate_btn = QPushButton("Read Locations")
        self.locate_btn.setToolTip("Reads the location inside each file — nothing leaves this Mac")
        self.locate_btn.clicked.connect(lambda: self.start(False))
        self.name_btn = QPushButton("Read Locations and Name Streets")
        self.name_btn.setObjectName("Primary")
        self.name_btn.setToolTip("Also asks Apple's geocoder for each spot's street — only rounded coordinates are sent")
        self.name_btn.clicked.connect(lambda: self.start(True))
        row.addWidget(self.close_btn)
        row.addStretch(1)
        row.addWidget(self.locate_btn)
        row.addWidget(self.name_btn)
        v.addLayout(row)

    def _standing(self) -> str:
        named = sum(1 for s in self.store.names.values() if not s.empty())
        if not self.store.file_spots:
            return "Nothing has been read yet."
        located = sum(1 for s in self.store.file_spots.values() if s)
        return (f"So far, on this Mac: {_n(located, 'located photo or video', 'located photos and videos')}, "
                f"{_n(named, 'spot')} with street names.")

    def start(self, naming: bool) -> None:
        if self.running:
            return
        self.running, self.naming = True, naming
        self.stop.clear()
        self.bar.setRange(0, 0)
        self.bar.setVisible(True)
        self.locate_btn.setEnabled(False)
        self.name_btn.setEnabled(False)
        self.close_btn.setText("Stop")
        self.status.setText("Looking for photos and videos…")
        folder, store, signals, stop = self.folder, self.store, self.signals, self.stop

        def work() -> None:
            awake = None
            try:
                import clone_drive
                awake = clone_drive.keep_awake() if naming else None       # (naming a library's streets takes a while)
            except Exception:  # noqa: BLE001 — not a Mac
                awake = None
            try:
                report = store.scan(folder, naming=naming, progress=lambda t, f: signals.said.emit(t, f), stop=stop)
            except Exception as e:  # noqa: BLE001 — said in the window; it's never left "running"
                report = streets.Report(problem=str(e) or type(e).__name__)
            finally:
                if awake is not None:
                    try:
                        awake.terminate()
                    except OSError:
                        pass
            try:
                signals.done.emit(report)
            except RuntimeError:                 # the window was closed meanwhile
                pass
        threading.Thread(target=work, daemon=True, name="streets-scan").start()

    def _said(self, words: str, part) -> None:
        self.status.setText(words)
        if part is None:
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(float(part) * 1000))

    def _done(self, report) -> None:
        self.running = False
        self.bar.setVisible(False)
        self.locate_btn.setEnabled(True)
        self.name_btn.setEnabled(True)
        self.name_btn.setText("Name the Rest" if report.left and self.naming else "Read Locations and Name Streets")
        self.close_btn.setText("Close")
        self.close_btn.setEnabled(True)
        if report.files == 0 and report.problem:
            self.status.setText(f"That couldn't be read: {report.problem}")
        else:
            self.status.setText(summary(report, self.naming))
        self.finished.emit(report, self.naming)

    def _close_pressed(self) -> None:
        if self.running:
            self.stop.set()
            self.close_btn.setEnabled(False)
            self.status.setText("Stopping — keeping what was read…")
        else:
            self.close()

    def closeEvent(self, e) -> None:  # noqa: N802
        if self.running:                         # closing stops it; what was read and named is kept by the run
            self.stop.set()
        super().closeEvent(e)


def name_of(folder: str) -> str:
    return os.path.basename(folder.rstrip(os.sep)) or folder
