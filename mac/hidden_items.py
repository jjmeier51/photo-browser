"""Files and folders **hidden from Photo Browser for Mac** — kept on the drive, just not shown: the gentle choice
in Find Duplicates and Find Duplicate PNGs, and right-click ▸ Hide from Photo Browser anywhere.

Kept beside the app's other per-path choices (folder_options.py, option `hidden`): on a drive the iPhone app has
opened, the drive's `.Photo Browser Metadata/folder-options.json` → `"hidden": {"<drive-relative path>": stamp}` —
**positive = hidden, negative = shown again**, the later stamp wins; anywhere else, Photo Browser for Mac's settings
by full path. The iPhone app keeps the key as it found it (FolderOptions.swift writes back what it doesn't know).

A hidden item isn't listed in folders, searches or collections (`PaneModel`) unless View ▸ Show Hidden Items is on;
Library ▸ Hidden Items in the sidebar lists them all, to show again. Renames carry the mark (rename_tools →
`FolderOptions.renamed`). Nothing here ever deletes or moves a file.
"""
from __future__ import annotations

import os
import threading
import time
import unicodedata

import folder_options

OPTION = "hidden"
FRESH = 2.0           # seconds a drive's hidden set is trusted before its file is looked at again

_lock = threading.Lock()
_sets: dict[str | None, tuple[float, frozenset[str]]] = {}      # base (None = this Mac's) → (when read, paths)
_version = [0]


def _nfc(p: str) -> str:
    return p if p.isascii() else unicodedata.normalize("NFC", p)


def _opts() -> folder_options.FolderOptions:
    return folder_options.default()


def _set_for(base: str | None, folder: str) -> frozenset[str]:
    now = time.monotonic()
    with _lock:
        hit = _sets.get(base)
        if hit and now - hit[0] < FRESH:
            return hit[1]
    got_base, marks = _opts().marks(OPTION, folder)
    if got_base is not None:
        paths = frozenset(_nfc(os.path.join(got_base, rel)) for rel, stamp in marks.items() if stamp > 0)
    else:
        paths = frozenset(_nfc(p) for p, stamp in marks.items() if stamp > 0)
    with _lock:
        _sets[base] = (now, paths)
    return paths


def hidden_under(folder: str) -> frozenset[str]:
    """Every hidden path on `folder`'s drive (or this Mac's, for a folder on no drive the iPhone app has opened)."""
    if not folder or not os.path.isabs(folder):
        return frozenset()
    base = _opts()._base(folder)
    return _set_for(base, folder)


def is_hidden(path: str) -> bool:
    if not path or not os.path.isabs(path):
        return False
    s = hidden_under(os.path.dirname(path))
    return bool(s) and _nfc(path) in s


def set_hidden(paths, on: bool) -> int:
    """Hides (or shows again) the items. Raises OSError when a drive's file can't be written."""
    paths = [os.path.abspath(p) for p in paths if p]
    n = _opts().set_many(OPTION, paths, on) if paths else 0
    with _lock:
        _sets.clear()
        _version[0] += 1
    return n


def version() -> int:
    """Goes up with every change made here — a listing that shows hidden items or not filters again."""
    return _version[0]


def all_hidden(roots) -> list[str]:
    """Every hidden item that's there now: on the drives `roots` (each drive's file) and on this Mac."""
    out: list[str] = []
    seen_bases: set[str | None] = set()
    known = [b for b in list(_opts()._files) if b]          # (drives whose record was read this session too)
    for root in [*roots, *known, os.path.expanduser("~")]:
        base = _opts()._base(root) if os.path.isdir(root) else None
        if base in seen_bases:
            continue
        seen_bases.add(base)
        out += [p for p in _set_for(base, root) if os.path.lexists(p)]
    return sorted(set(out), key=lambda p: p.lower())
