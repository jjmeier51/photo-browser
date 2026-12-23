"""Save Frame and Export All Frames for Photo Browser for Mac — the iPhone app's camera button (its press-and-hold
standard-range PNG) and its Export All Frames (`ExportFramesSheet`, `FileActions.exportAllFrames`,
`BulkFrameExportView`), with the same names and the same choices.

**Save Frame** (`save_frame`): the frame at the moment shown, upright, doubled up to a 4K long side, the video's
capture date kept, into a "Screenshots" folder beside the video as "Screenshot <date> at <time>…" — the iPhone's
camera button: **an HDR video's frame as a 10-bit HDR HEIC** (its tap screenshot: the helper's `hdrframe`, the
frame read as the video holds it, highlights eased — Dec 14; it had always been a PNG), any other video's as an 8-bit
sRGB PNG. `standard_range=True` (⌥-click — the iPhone's press-and-hold) makes the standard-range PNG of an HDR
frame instead, tone-mapped as the press-and-hold screenshot is. Without the helper an HDR frame is a PNG too.

**Export All Frames** (`export_all`, `FramesWindow`): every frame (or every other, every fourth) into a
folder beside the video — "<name> Frames" unless named otherwise — as "<folder name> <index>.heic", 1.5×
Lanczos, the capture date kept. An HDR video's frames get the screenshots' tone mapping: standard range
(the default, like the press-and-hold screenshot) or HDR with the tap screenshot's look; the choice is kept,
as on the iPhone. A stopped export carries on where it stopped: while it runs, the folder holds a small
hidden note (`.frames-export.json`: the video, the rate, the colour), gone once it finishes — exporting the
same video at the same rate and colour again resumes into that folder; anything else (a finished export, a
different rate) goes into a fresh "<name> 2", so two exports never mix in one folder. Several videos at once:
each into its own folder, one after another.

**Thumbnails as it goes** (Nov 18): the frames written are handed to the app's thumbnail cache while the export
runs (`ready_frames` → `FramesWindow(warm=…)` → `Thumbnails.warm`), so when it's done the folder opens with every
thumbnail already made.

Both are `video_helper.swift` (`frame`, `frames` — the iPhone's AVFoundation and Core Image code). Without it
(no Xcode Command Line Tools, or it didn't build) ffmpeg does them: the frame as PNG and the frames as JPEG —
always standard range (a JPEG can't hold HDR), tone-mapped with `zscale`/`tonemap` when this ffmpeg has them.
ffmpeg's tone mapping isn't Apple's, so its frames look different from the video in QuickTime: whatever made
them with ffmpeg says so (`engine_note`), with why the helper isn't there.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

import media_info
import simpcity as sc
import video_tools
import app_identity

FPS_CHOICES = (("Every frame", 1), ("Half", 2), ("Quarter", 4))


def _on_exfat(path: str) -> bool:
    try:
        return sc._on_exfat(path)
    except Exception:  # noqa: BLE001
        return False


def _unique(folder: Path, name: str) -> Path:
    dest = folder / name
    stem, ext = os.path.splitext(name)
    n = 2
    while dest.exists():
        dest = folder / f"{stem} {n}{ext}"
        n += 1
    return dest


NOTE = ".frames-export.json"


def _frames_in(folder: Path, base: str) -> int:
    try:
        return sum(1 for n in os.listdir(folder) if n.startswith(base + " ") and not n.startswith("."))
    except OSError:
        return 0


def _note_for(video: str, every: int, standard_range: bool) -> dict:
    try:
        size = os.path.getsize(video)
    except OSError:
        size = 0
    return {"video": os.path.basename(video), "size": size, "every": every, "standard_range": standard_range}


def _note_matches(folder: Path, note: dict) -> bool:
    try:
        with open(folder / NOTE, encoding="utf-8") as f:
            return json.load(f) == note
    except (OSError, ValueError):
        return False


def frames_folder(parent: Path, name: str, video: str, every: int, standard_range: bool) -> tuple[Path, int]:
    """Where this export goes and the frame to start at: `parent/name` when it's new or holds no frames, the
    same folder part way through when its note says it's this very export stopped early, else "name 2",
    "name 3"… (a finished export or another rate stays as it is; a file — a damaged entry — holding a name
    is stepped over too)."""
    note = _note_for(video, every, standard_range)
    for n in range(1, 100):
        cand = parent / (name if n == 1 else f"{name} {n}")
        if cand.exists() and not cand.is_dir():
            continue
        if not cand.exists() or _frames_in(cand, cand.name) == 0:
            sc.make_folder(cand)
            return cand, 0
        if _note_matches(cand, note):
            return cand, _resume_index(cand, cand.name)
    cand = parent / f"{name} {int(time.time())}"
    sc.make_folder(cand)
    return cand, 0


def usable_folder(parent: Path, name: str) -> Path:
    """`parent/name` — or "name 2", "name 3"… when a file (a damaged entry) holds the name — made if needed."""
    cand = parent / name
    n = 2
    while cand.exists() and not cand.is_dir() and n < 100:
        cand = parent / f"{name} {n}"
        n += 1
    sc.make_folder(cand)
    return cand


# ----------------------------------------------------------------------------- ffmpeg pieces

def _hdr_kind(video: str) -> str:
    """"pq", "hlg" or "" — how the video's light is encoded (hdr_lut.kind_of)."""
    import hdr_lut
    return hdr_lut.kind_of(video, video_tools.ffmpeg())


def _ffmpeg_filters(video: str, standard_range: bool) -> list[str]:
    """Standard range from an HDR video by ffmpeg — through `hdr_lut`'s 3D LUT, which every ffmpeg can apply
    (`zscale` + `tonemap` needs one built with zimg, and without it the HDR signal went through unmapped: flat and
    pale). Ends in 8-bit RGB. Nothing for a standard-range video, or when HDR is wanted."""
    if not standard_range:
        return []
    kind = _hdr_kind(video)
    if not kind:
        return []
    import hdr_lut
    try:
        return hdr_lut.filters(kind)
    except (OSError, ValueError):
        return []


def engine_note() -> str:
    """"" when the Mac's own frame tools (the helper) make the frames; otherwise a note that ffmpeg did, and why."""
    if video_tools.helper():
        return ""
    if not video_tools.ffmpeg():
        return ""
    return f"made with ffmpeg, not the Mac's own tools — {video_tools.problem or 'the video helper is missing'}"


# ----------------------------------------------------------------------------- Save Frame

def frame_time(seconds: float) -> str:
    """A moment in a video, said so that the frame *at* it is the one taken: to the microsecond and never
    rounded up — "1.235" asked of a frame that starts at 1.234567 gets the frame after it."""
    return f"{math.floor(max(0.0, seconds) * 1e6) / 1e6:.6f}"


def frame_image(video: str, seconds: float, longest: int | None = None, near: bool = False):
    """The frame of `video` at `seconds` as a Pillow RGB picture (standard range), or None. A worker thread, or a
    moment's wait: it runs the helper (AVFoundation) or ffmpeg once. With `longest`, a frame no bigger than that
    is all that's wanted (a look at the picture, not a saved frame): ffmpeg makes it small itself — a 4K frame
    written whole as a PNG and read back costs far more than the frame — and is asked first. `near`: the next
    key frame at or after the moment will do (`-skip_frame nokey`): one frame decoded instead of every frame from
    the key frame before up to the moment — on a downloaded video, whose key frames are seconds apart, most of
    the cost. Nothing comes when no key frame follows (a moment in the last stretch): then the exact frame.
    (`-noaccurate_seek` was tried for "the key frame before": slower than the exact seek on ffmpeg 6.1.)"""
    from PIL import Image
    tmp = Path(tempfile.mkdtemp(prefix="photo-browser-frame-"))
    out = tmp / "frame.png"
    try:
        ok = False
        if longest and (ff := video_tools.ffmpeg()):
            small = (f"scale=w='if(gte(iw,ih),min({longest},iw),-2)':h='if(gte(iw,ih),-2,min({longest},ih))'"
                     ":flags=bilinear")
            chain = ",".join([*_ffmpeg_filters(video, True), small, "format=rgb24"])
            for key_frames_only in ([True, False] if near else [False]):
                try:
                    r = subprocess.run([ff, "-y", "-v", "error", *(["-skip_frame", "nokey"] if key_frames_only else []),
                                        "-ss", frame_time(seconds), "-i", video, "-an", "-sn",
                                        "-frames:v", "1", "-vf", chain, "-compression_level", "1", str(out)],
                                       capture_output=True, timeout=120)
                    ok = r.returncode == 0 and out.is_file() and out.stat().st_size > 0
                except (OSError, subprocess.SubprocessError):
                    ok = False
                if ok:
                    break
        helper = None if ok else video_tools.helper()
        if helper:
            try:
                r = subprocess.run([*helper, "frame", video, frame_time(seconds), str(out)],
                                   capture_output=True, timeout=120)
                ok = r.returncode == 0 and out.is_file() and out.stat().st_size > 0
            except (OSError, subprocess.SubprocessError):
                ok = False
        if not ok and (ff := video_tools.ffmpeg()):
            chain = ",".join([*_ffmpeg_filters(video, True), "format=rgb24"])
            try:
                r = subprocess.run([ff, "-y", "-v", "error", "-ss", frame_time(seconds), "-i", video,
                                    "-frames:v", "1", "-vf", chain, str(out)], capture_output=True, timeout=120)
                ok = r.returncode == 0 and out.is_file() and out.stat().st_size > 0
            except (OSError, subprocess.SubprocessError):
                ok = False
        if not ok:
            return None
        with Image.open(out) as im:
            return im.convert("RGB")
    except OSError:
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def save_frame(video: str, seconds: float, standard_range: bool = False) -> str | None:
    """The frame of `video` at `seconds` in the "Screenshots" folder beside it — an HDR video's as an HDR HEIC,
    unless `standard_range`; else a standard-range PNG (module notes). Returns the file, or None. A worker thread."""
    folder = usable_folder(Path(video).parent, "Screenshots")
    stem = f"Screenshot {datetime.now():%Y-%m-%d at %H.%M.%S}"
    helper = video_tools.helper()
    if not standard_range and helper and media_info.video_info(video).get("hdr"):
        tmp = Path(tempfile.mkdtemp(prefix="photo-browser-frame-"))
        out = tmp / f"{stem}.heic"
        try:
            try:
                r = subprocess.run([*helper, "hdrframe", video, frame_time(seconds), str(out)],
                                   capture_output=True, timeout=180)
                if r.returncode == 0 and out.is_file() and out.stat().st_size > 0:
                    return str(sc.place(out, folder, _unique(folder, out.name).name))
            except (OSError, subprocess.SubprocessError):
                pass                                     # (the PNG, below)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    name = f"{stem}.png"
    tmp = Path(tempfile.mkdtemp(prefix="photo-browser-frame-"))
    out = tmp / name
    try:
        ok = False
        if helper:
            try:
                r = subprocess.run([*helper, "frame", video, frame_time(seconds), str(out)],
                                   capture_output=True, timeout=180)
                ok = r.returncode == 0 and out.is_file() and out.stat().st_size > 0
            except (OSError, subprocess.SubprocessError):
                ok = False
        if not ok and (ff := video_tools.ffmpeg()):
            chain = ",".join([*_ffmpeg_filters(video, True), "format=rgb24"])
            try:
                r = subprocess.run([ff, "-y", "-v", "error", "-ss", frame_time(seconds), "-i", video,
                                    "-frames:v", "1", "-vf", chain, str(out)], capture_output=True, timeout=180)
                ok = r.returncode == 0 and out.is_file() and out.stat().st_size > 0
            except (OSError, subprocess.SubprocessError):
                ok = False
        if not ok:
            return None
        return str(sc.place(out, folder, _unique(folder, name).name))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ----------------------------------------------------------------------------- Export All Frames

def default_name(video: str) -> str:
    return f"{Path(video).stem} Frames"


def _resume_index(folder: Path, base: str) -> int:
    """How far an earlier export of this video got (its frames are named by index): the run of frames from 0
    that are there, less two (they may have been mid-write when it stopped)."""
    have = set()
    rx = re.compile(re.escape(base) + r" (\d+)\.(?:heic|jpg)$")
    try:
        for n in os.listdir(folder):
            if m := rx.match(n):
                have.add(int(m.group(1)))
    except OSError:
        return 0
    i = 0
    while i in have:
        i += 1
    return max(0, i - 2)


SETTLED = 2.0          # seconds a frame file must have been left alone before it counts as written (direct writes)
WATCH_EVERY = 1.5      # how often, at most, the folder is looked at for frames done while the export runs


def ready_frames(folder: Path, base: str, upto: int | None, seen: set[str], now: float | None = None) -> list[str]:
    """Frames in `folder` that are written and weren't handed on yet (`seen` gets them): named "<base> <i>" with
    i ≤ `upto` (None: any — the export is over), and left alone for `SETTLED` seconds — a frame written straight to
    its name (an exFAT drive, ffmpeg) may still be growing. In name order, so thumbnails are made as they'll show."""
    now = time.time() if now is None else now
    rx = re.compile(re.escape(base) + r" (\d+)\.(?:heic|jpg)$")
    found: list[tuple[int, str]] = []
    try:
        with os.scandir(folder) as it:
            for e in it:
                m = rx.match(e.name)
                if not m or e.path in seen:
                    continue
                i = int(m.group(1))
                if upto is not None and i > upto:
                    continue
                try:
                    st = e.stat()
                except OSError:
                    continue
                if st.st_size <= 0 or (upto is not None and now - st.st_mtime < SETTLED):
                    continue
                found.append((i, e.path))
    except OSError:
        return []
    found.sort()
    out = [path for _i, path in found]
    seen.update(out)
    return out


def export_all(video: str, folder_name: str = "", every: int = 1, standard_range: bool = True,
               progress: Callable[[int, int], None] | None = None, stop: threading.Event | None = None,
               on_frames: Callable[[list[str]], None] | None = None) -> tuple[str | None, int, str]:
    """Every `every`-th frame of `video` into a folder beside it (module notes). Returns (folder, frames now in
    it, why — "" unless nothing could be done). `progress(i, total)` is called from this (worker) thread.

    `on_frames(paths)` — the frames written so far, a batch at a time while the export runs (`ready_frames`, every
    `WATCH_EVERY` s, the ones the export has moved past) and the rest at the end, in order: the window hands them to
    the thumbnail cache, so the folder's thumbnails are ready when the export is (Nov 18). Frames already there
    from a stopped export are included."""
    wanted = (folder_name or "").strip() or default_name(video)
    info = media_info.video_info(video)
    native = float(info.get("fps") or 0)
    fps = 0.0 if every <= 1 else (native / every if native else 30.0 / every)
    folder, start = frames_folder(Path(video).parent, wanted, video, every, standard_range)
    name = folder.name                                   # frames are named by their folder, as on the iPhone
    if on_frames is not None:
        seen: set[str] = set()
        watched = [0.0]
        user_progress = progress

        def progress(i: int, total: int) -> None:       # noqa: F811 — the caller's, plus the frames done so far
            if user_progress:
                user_progress(i, total)
            now = time.monotonic()
            if now - watched[0] >= WATCH_EVERY:
                watched[0] = now
                # two frames are encoded while the next is read: the ones well behind the count are written
                done = ready_frames(folder, name, i - 4, seen)
                if done:
                    on_frames(done)
    try:
        sc.write_file(folder / NOTE, json.dumps(_note_for(video, every, standard_range)).encode())
    except OSError:
        pass                                             # without the note a stopped export starts afresh
    helper = video_tools.helper()
    if helper:
        mode = "direct" if _on_exfat(str(folder)) else "atomic"
        cmd = [*helper, "frames", video, str(folder), name, f"{fps:.4f}", "sdr" if standard_range else "hdr",
               str(start), mode]
        why = _run_lines(cmd, progress, stop)
    elif video_tools.ffmpeg():
        why = _ffmpeg_frames(video, folder, name, fps, standard_range, progress, stop, start)
    else:
        why = "exporting frames needs Xcode's Command Line Tools (xcode-select --install) or ffmpeg (brew install ffmpeg)"
    if not why and not (stop is not None and stop.is_set()):
        try:
            os.remove(folder / NOTE)                     # finished: nothing to carry on
        except OSError:
            pass
    count = _frames_in(folder, name)
    if on_frames is not None and count:
        rest = ready_frames(folder, name, None, seen)
        if rest:
            on_frames(rest)
    if count == 0:
        try:
            os.remove(folder / NOTE)
        except OSError:
            pass
        try:
            folder.rmdir()                      # don't leave an empty folder behind
        except OSError:
            pass
        return None, 0, why or "the video produced no frames"
    return str(folder), count, ""


def _run_lines(cmd: list[str], progress, stop) -> str:
    """The helper's `frames`: its "total"/"progress"/"done"/"error" lines read as they come; Stop ends it."""
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
    except OSError as e:
        return str(e)
    why, total = "", 0
    watcher = None
    if stop is not None:
        def watch() -> None:
            while proc.poll() is None:
                if stop.wait(0.3):
                    proc.terminate()
                    return
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
    for line in proc.stdout or []:
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "total" and len(parts) > 1:
            total = int(parts[1])
            if progress:
                progress(0, total)
        elif parts[0] == "progress" and len(parts) > 2 and progress:
            progress(int(parts[1]), int(parts[2]))
        elif parts[0] == "error":
            why = line.split(" ", 1)[1].strip()
    proc.wait()
    return why if why or proc.returncode == 0 or (stop is not None and stop.is_set()) else "the video helper failed"


def _ffmpeg_frames(video: str, folder: Path, name: str, fps: float, standard_range: bool, progress, stop,
                   start: int = 0) -> str:
    """ffmpeg's way: JPEG frames (index from 0 — from `start` when carrying on, read from that moment),
    tone-mapped when it can; `-progress` for the bar."""
    ff = video_tools.ffmpeg()
    info = media_info.video_info(video)
    duration = float(info.get("duration") or 0)
    native = float(info.get("fps") or 30)
    rate = fps or native
    total = max(1, int(round(duration * rate))) if duration else 0
    # Standard range whatever was chosen: these are JPEGs, and an HDR picture written as one unmapped comes out flat.
    filters = [*(["fps=" + f"{fps:.4f}"] if fps else []), *_ffmpeg_filters(video, True),
               "scale=iw*1.5:ih*1.5:flags=lanczos"]
    seek = ["-ss", f"{start / rate:.4f}"] if start and rate else []
    cmd = [ff, "-y", "-v", "error", *seek, "-i", video, "-vf", ",".join(filters), "-q:v", "2",
           "-start_number", str(start if seek else 0), "-progress", "pipe:1", str(folder / f"{name} %d.jpg")]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
    except OSError as e:
        return str(e)
    first = start if seek else 0
    if progress:
        progress(first, total)
    for line in proc.stdout or []:
        if stop is not None and stop.is_set():
            proc.terminate()
            break
        if line.startswith("frame=") and progress:
            try:
                progress(min(total, first + int(line.split("=", 1)[1])), total)
            except ValueError:
                pass
    proc.wait()
    if proc.returncode not in (0, None) and not (stop is not None and stop.is_set()):
        err = (proc.stderr.read() if proc.stderr else "").strip().splitlines()
        return err[-1] if err else "ffmpeg failed"
    return ""


# ----------------------------------------------------------------------------- the window

def _qt():
    from PySide6.QtCore import QObject, QSettings, Qt, Signal
    from PySide6.QtWidgets import (QButtonGroup, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                                   QProgressBar, QPushButton, QRadioButton, QVBoxLayout, QWidget)
    return locals()


def FramesWindow(videos: list[str], parent=None, on_done: Callable[[list[str]], None] | None = None,
                 warm: Callable[[list[str]], None] | None = None, warm_left: Callable[[], int] | None = None):
    """The Export All Frames window for one video or several (module notes). `warm(paths)` (on the window's
    thread): frames as they're written, for the thumbnail cache (photo_browser's `Thumbnails.warm`); `warm_left()`:
    how many of those thumbnails are still being made — the window says when they're all ready."""
    q = _qt()
    QWidget, QVBoxLayout, QHBoxLayout, QLabel = q["QWidget"], q["QVBoxLayout"], q["QHBoxLayout"], q["QLabel"]
    QLineEdit, QRadioButton, QButtonGroup, QPushButton = q["QLineEdit"], q["QRadioButton"], q["QButtonGroup"], q["QPushButton"]
    QProgressBar, QListWidget, QListWidgetItem, QSettings = q["QProgressBar"], q["QListWidget"], q["QListWidgetItem"], q["QSettings"]
    QObject, Signal, Qt = q["QObject"], q["Signal"], q["Qt"]

    class Bridge(QObject):
        moved = Signal(int, int, int)             # video index, frame, total
        made = Signal(list)                       # frames written — for the thumbnail cache
        finished = Signal(int, str, int, str)     # video index, folder, count, why
        all_done = Signal()

    class Window(QWidget):
        def __init__(self) -> None:
            super().__init__(parent, Qt.WindowType.Window)
            self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self.videos = list(videos)
            self.settings = app_identity.settings()
            self.stop = threading.Event()
            self.running = False
            self.folders: list[str] = []
            self.bridge = Bridge()
            self.bridge.moved.connect(self._moved)
            self.bridge.finished.connect(self._finished)
            self.bridge.all_done.connect(self._all_done)
            if warm is not None:
                self.bridge.made.connect(warm)
            self.setWindowTitle("Export All Frames" + (f" — {len(videos)} videos" if len(videos) > 1 else ""))
            self.resize(560, 470 if len(videos) > 1 else 360)
            v = QVBoxLayout(self)
            v.setContentsMargins(18, 16, 18, 16)
            v.setSpacing(10)
            title = QLabel("Export All Frames")
            title.setObjectName("SheetTitle")
            v.addWidget(title)
            sub = QLabel(("Each video's frames go into a folder beside it, named “<video> Frames”."
                          if len(videos) > 1 else f"From “{os.path.basename(videos[0])}”, into a folder beside it."))
            sub.setObjectName("SheetSub")
            sub.setWordWrap(True)
            v.addWidget(sub)
            self.name = QLineEdit()
            self.name.setPlaceholderText(default_name(videos[0]))
            if len(videos) == 1:
                v.addWidget(QLabel("Folder name"))
                v.addWidget(self.name)
            native = float(media_info.video_info(videos[0]).get("fps") or 0) if len(videos) == 1 else 0
            v.addWidget(QLabel("Frames per second"))
            self.rates = QButtonGroup(self)
            row = QHBoxLayout()
            for i, (label, every) in enumerate(FPS_CHOICES):
                text = label + (f" · {max(1, round(native / every))} fps" if native else "")
                b = QRadioButton(text)
                b.setChecked(i == 0)
                self.rates.addButton(b, every)
                row.addWidget(b)
            row.addStretch(1)
            v.addLayout(row)
            hint = QLabel("“Every frame” exports the video's full frame rate; the lighter rates export fewer — faster "
                          "and smaller.")
            hint.setObjectName("SheetSub")
            hint.setWordWrap(True)
            v.addWidget(hint)
            v.addWidget(QLabel("HDR video"))
            self.colour = QButtonGroup(self)
            crow = QHBoxLayout()
            sdr = QRadioButton("Standard range")
            hdr = QRadioButton("HDR")
            self.colour.addButton(sdr, 1)
            self.colour.addButton(hdr, 0)
            keep_sdr = str(self.settings.value("frames/standard_range", "true")) == "true"
            (sdr if keep_sdr else hdr).setChecked(True)
            crow.addWidget(sdr)
            crow.addWidget(hdr)
            crow.addStretch(1)
            v.addLayout(crow)
            self.colour_hint = QLabel()
            self.colour_hint.setObjectName("SheetSub")
            self.colour_hint.setWordWrap(True)
            v.addWidget(self.colour_hint)
            self.colour.idToggled.connect(self._hint)
            self._hint()
            self.list = QListWidget()
            for p in self.videos:
                QListWidgetItem(f"{os.path.basename(p)} — waiting", self.list)
            self.list.setVisible(len(videos) > 1)
            v.addWidget(self.list, 1)
            if len(videos) == 1:
                v.addStretch(1)
            self.bar = QProgressBar()
            self.bar.setVisible(False)
            v.addWidget(self.bar)
            self.status = QLabel("")
            self.status.setObjectName("SheetSub")
            self.status.setWordWrap(True)
            v.addWidget(self.status)
            buttons = QHBoxLayout()
            buttons.addStretch(1)
            self.cancel = QPushButton("Cancel")
            self.cancel.clicked.connect(self._cancel)
            self.go = QPushButton("Export")
            self.go.setObjectName("Primary")
            self.go.setDefault(True)
            self.go.clicked.connect(self.start)
            buttons.addWidget(self.cancel)
            buttons.addWidget(self.go)
            v.addLayout(buttons)
            # tall enough for every wrapped line at this width (a fixed height clipped the hints)
            self.resize(560, max(self.height(), v.totalHeightForWidth(560) + 40))

        def _hint(self, *_a) -> None:
            self.colour_hint.setText(
                "HDR frames are tone-mapped to standard range, like the iPhone's press-and-hold screenshot — they "
                "look right anywhere." if self.colour.checkedId() == 1 else
                "HDR frames stay HDR, with the screenshot look — highlights eased so they aren't blown out.")

        def start(self) -> None:
            if self.running:
                return
            self.running = True
            self.stop.clear()
            sdr = self.colour.checkedId() == 1
            self.settings.setValue("frames/standard_range", "true" if sdr else "false")
            every = self.rates.checkedId()
            name = self.name.text().strip()
            for w in (self.go, self.name):
                w.setEnabled(False)
            self.cancel.setText("Stop")
            self.bar.setVisible(True)
            self.bar.setRange(0, 0)
            self.status.setText("Starting…")

            def work() -> None:
                for i, p in enumerate(self.videos):
                    if self.stop.is_set():
                        break
                    folder, count, why = export_all(p, name if len(self.videos) == 1 else "", every, sdr,
                                                    lambda a, b, i=i: self.bridge.moved.emit(i, a, b), self.stop,
                                                    on_frames=(self.bridge.made.emit if warm is not None else None))
                    self.bridge.finished.emit(i, folder or "", count, why)
                self.bridge.all_done.emit()
            threading.Thread(target=work, daemon=True).start()

        def _moved(self, i: int, frame: int, total: int) -> None:
            if total:
                self.bar.setRange(0, total)
                self.bar.setValue(min(frame, total))
            pre = f"{os.path.basename(self.videos[i])}: " if len(self.videos) > 1 else ""
            self.status.setText(f"{pre}frame {frame:,} of {total:,}…" if total else f"{pre}reading…")
            if len(self.videos) > 1:
                self.list.item(i).setText(f"{os.path.basename(self.videos[i])} — {frame * 100 // max(total, 1)}%")

        def _finished(self, i: int, folder: str, count: int, why: str) -> None:
            if folder:
                self.folders.append(folder)
            text = (f"{count:,} frames in “{os.path.basename(folder)}”" if count else f"didn't export — {why}")
            if count and (made_with := engine_note()):
                text += f" ({made_with})"
            if len(self.videos) > 1:
                self.list.item(i).setText(f"{os.path.basename(self.videos[i])} — {text}")
            else:
                self.status.setText(text[:1].upper() + text[1:] + ".")

        def _all_done(self) -> None:
            self.running = False
            self.bar.setVisible(False)
            stopped = self.stop.is_set()
            done = len(self.folders)
            if len(self.videos) > 1:
                self.status.setText(("Stopped — " if stopped else "") +
                                    f"{done} of {len(self.videos)} videos exported." +
                                    (" Export again to carry on where it stopped." if stopped else ""))
            elif stopped:
                self.status.setText("Stopped — export again to carry on where it stopped.")
            self.cancel.setText("Close")
            self.go.setText("Export Again" if stopped else "Export")
            self.go.setEnabled(True)
            if on_done is not None and self.folders:
                on_done(list(self.folders))
            if warm_left is not None and self.folders:
                self._said = self.status.text()
                self._thumbs_tick()

        def _thumbs_tick(self) -> None:
            """After the export: the thumbnails still being made, until they're all there."""
            from PySide6.QtCore import QTimer
            if self.running:
                return
            left = warm_left()
            base = self._said.rstrip()
            if left > 0:
                self.status.setText(f"{base} Making thumbnails — {left:,} to go…")
                QTimer.singleShot(500, self, self._thumbs_tick)     # (with the window as context: closing it ends this)
            else:
                self.status.setText(f"{base} Thumbnails ready.")

        def _cancel(self) -> None:
            if self.running:
                self.stop.set()
                self.status.setText("Stopping…")
            else:
                self.close()

        def closeEvent(self, event) -> None:  # noqa: N802
            self.stop.set()
            super().closeEvent(event)

    return Window()
