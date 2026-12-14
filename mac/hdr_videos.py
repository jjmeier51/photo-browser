"""Photo Browser for Mac's sidebar ▸ HDR Videos: every HDR video on the connected drives, by the folder it's in.

**What is HDR** is what the viewer's HDR badge says (`media_info.video_info(...)["hdr"]`): the video track's own
colour box names the HLG or PQ curve — what an iPhone records — or it carries Dolby Vision. Read from the file's
header only (a few kilobytes), never the picture.

**Fast after the first time.** What each video turned out to be is kept on the Mac (`<support>/hdr-videos.json`, by
path, with the file's modified time and size): a later scan only reads the videos that are new or changed, and a
folder walk is all the rest costs. Hidden folders (the drive's Recently Deleted, the metadata folder, `.Live Photo
Originals`…) are left out.

`scan` runs on a worker thread (the sidebar's `HDRScanner`); the window reads `found()` / `paths(arg)` — `arg` is
"" for every HDR video, else one folder's path (the sidebar's rows and the `HDR` collection).
"""
from __future__ import annotations

import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

import app_identity
import media_info

READERS = 4                     # headers read side by side (the drive is an SSD: reading isn't the slow part)
SKIP_DIRS = {"$RECYCLE.BIN", "System Volume Information"}

_lock = threading.Lock()
_found: dict[str, list[str]] = {}       # folder → its HDR videos (paths), from the last finished scan
_scanned_once = False


def _cache_file() -> Path:
    return Path(app_identity.support()) / "hdr-videos.json"


def _load_cache() -> dict[str, list]:
    try:
        with open(_cache_file(), encoding="utf-8") as f:
            doc = json.load(f)
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_cache(cache: dict[str, list]) -> None:
    path = _cache_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cache, f)
        os.replace(tmp, path)
    except OSError:
        pass


def _videos(root: str, stop: threading.Event):
    """Every video under `root` (by extension) as (path, modified, size); hidden folders left out."""
    stack = [root]
    while stack and not stop.is_set():
        folder = stack.pop()
        try:
            with os.scandir(folder) as it:
                entries = list(it)
        except OSError:
            continue
        for d in entries:
            name = d.name
            if name.startswith(".") or name in SKIP_DIRS:
                continue
            try:
                if d.is_dir(follow_symlinks=False):
                    stack.append(d.path)
                elif os.path.splitext(name)[1].lower() in media_info.VIDEO_EXTS:
                    st = d.stat()
                    yield d.path, int(st.st_mtime), st.st_size
            except OSError:
                continue


def scan(roots: list[str], stop: threading.Event, progress: Callable[[int], None] = lambda n: None) -> bool:
    """Looks through `roots` for HDR videos (on a worker thread). True when it finished (not stopped)."""
    global _scanned_once
    cache = _load_cache()
    fresh: dict[str, list] = {}
    to_read: list[tuple[str, int, int]] = []
    seen = 0
    for root in roots:
        for path, mtime, size in _videos(root, stop):
            seen += 1
            was = cache.get(path)
            if isinstance(was, list) and len(was) == 3 and was[0] == mtime and was[1] == size:
                fresh[path] = was
            else:
                to_read.append((path, mtime, size))
            if seen % 500 == 0:
                progress(seen)
    if stop.is_set():
        return False

    def read(item: tuple[str, int, int]) -> tuple[str, list]:
        path, mtime, size = item
        try:
            hdr = bool(media_info.video_info(path).get("hdr"))
        except Exception:  # noqa: BLE001 — a video that can't be read isn't listed as HDR
            hdr = False
        return path, [mtime, size, hdr]

    with ThreadPoolExecutor(max_workers=READERS) as pool:
        for n, (path, entry) in enumerate(pool.map(read, to_read), 1):
            fresh[path] = entry
            if n % 200 == 0:
                progress(seen)
            if stop.is_set():
                break
    if stop.is_set():
        return False
    # Kept: what this scan saw, plus what an earlier one saw on drives not connected now (they'll be back).
    root_prefixes = tuple(r.rstrip(os.sep) + os.sep for r in roots)
    kept = {p: v for p, v in cache.items() if not p.startswith(root_prefixes)}
    kept.update(fresh)
    _save_cache(kept)
    by_folder: dict[str, list[str]] = {}
    for path, (_m, _s, hdr) in fresh.items():
        if hdr:
            by_folder.setdefault(os.path.dirname(path), []).append(path)
    for paths in by_folder.values():
        paths.sort(key=lambda p: os.path.basename(p).lower())
    with _lock:
        _found.clear()
        _found.update(by_folder)
        _scanned_once = True
    return True


def found() -> dict[str, list[str]]:
    """Folder → its HDR videos, from the last finished scan (a copy)."""
    with _lock:
        return {k: list(v) for k, v in _found.items()}


def scanned() -> bool:
    return _scanned_once


def paths(arg: str) -> list[str]:
    """The `HDR` collection's files: every HDR video (`arg` ""), else one folder's."""
    with _lock:
        if arg:
            return list(_found.get(arg, []))
        return [p for folder in sorted(_found, key=str.lower) for p in _found[folder]]


def total() -> int:
    with _lock:
        return sum(len(v) for v in _found.values())
