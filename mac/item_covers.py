"""A video's own cover — the picture its tile shows instead of a frame — separate from the cover of the folder
it's in (folder_covers.py). No Qt.

**Which picture a video shows**, in this order (`photo_browser.shown_as` asks; the first that's there wins):

1. **A cover chosen for it** — the viewer's ⋯ ▸ Use as Video Cover (the frame on screen), right-click ▸ Video
   Cover ▸ Choose Picture…, or a photo and a video selected together. Kept like a folder's cover (`ItemCovers`
   is `FolderCovers` with other file names): on a drive the iPhone app has opened, the picture in
   `<drive>/.Photo Browser Metadata/itemThumbs/<name>` and the choice in

       <drive>/.Photo Browser Metadata/item-covers.json
       {"format": "photobrowser-item-covers", "version": 1,
        "covers": {"<file, drive-relative>": {"file": "<name in itemThumbs/>", "at": stamp}}}

   — later `at` wins, `"file": ""` = removed then. `itemThumbs` is the folder the iPhone app's backups already
   keep its custom thumbnails in, and until the iPhone has written the shared file its backup's own list
   (`metadata.json` → `itemThumbnails`) is read, so **a thumbnail set on the iPhone shows here** (for a photo
   too). The iPhone reads and writes the shared file through `ItemCovers.swift`. Off such a drive: this Mac's
   settings and `~/Library/Application Support/Photo Browser for Mac/Item Covers`.
2. **A picture saved beside it as its cover** (`sidecars`): `clip.mp4` with `clip-Cover.jpg` in the same folder
   (also `_cover`, ` cover`, `.cover`, and `thumb` / `thumbnail` / `poster`; JPEG, PNG, HEIC, WebP) — what
   CapCut's desktop Export leaves beside a video when its cover is exported too, by the reports there are.
3. **Artwork inside the file** (`embedded`): an MP4 / MOV's `covr` item (iTunes-style metadata), or QuickTime's
   `com.apple.quicktime.artwork` — read straight from the file's boxes, nothing decoded.
4. **Its first frame, for a video that came back from CapCut** (tagged "capcut"): CapCut's phone app puts a
   chosen cover at the very start of the video, and the Photos app shows a video by its first frame — where the
   tiles here are otherwise made a moment in (a second, or a tenth of a short video), which is never the cover.

How CapCut stores a cover isn't documented and couldn't be checked here, which is why all three of 2–4 are
looked for. Whatever it turns out to be, 1 always works: pause on the frame, ⋯ ▸ Use as Video Cover.

`cover_beside(video)` is the same search as 2 for one file, looser about the name when the picture was made
within minutes of the video (capcut.py uses it when an export is brought onto the drive: the cover then goes
into the store as a chosen one, because the picture itself stays on the Mac).
"""
from __future__ import annotations

import os
import re
import struct
import unicodedata

from folder_covers import FolderCovers, Entry, COVER_PX, _jpeg, picture_of   # noqa: F401 — re-exported for callers

FILE_NAME = "item-covers.json"
PICTURES = "itemThumbs"
FORMAT = "photobrowser-item-covers"
COVER_WORDS = ("cover", "thumbnail", "thumb", "poster", "封面")
COVER_EXT = (".jpg", ".jpeg", ".png", ".heic", ".webp")
ART_EXT = (".mp4", ".mov", ".m4v")            # the kinds whose boxes are read for artwork
ART_MOST = 40 * 1024 * 1024                   # artwork larger than this isn't a cover
NEAR_S = 600                                  # "made with the video": within ten minutes of it


class ItemCovers(FolderCovers):
    """The chosen covers of single files (videos, and the iPhone's custom photo thumbnails)."""
    FILE = FILE_NAME
    DIR = PICTURES
    DOC = FORMAT
    LOCAL_KEY = "itemCovers/local"
    LOCAL_DIR = "Item Covers"
    BACKUP_KEY = "itemThumbnails"

    def _base(self, path: str) -> str | None:
        return self._drive(os.path.dirname(os.path.abspath(path)))     # by folder: a file isn't walked up from

    def name(self, path: str) -> str:
        """The file name of the cover `path` shows ("" = none) — cheap enough to ask for every tile painted."""
        got = self.cover(path)
        return os.path.basename(got[0]) if got else ""

    def entry(self, path: str) -> Entry | None:
        """The choice as it's kept (not the iPhone backup's) — what an undo puts back."""
        path = os.path.abspath(path)
        with self._lock:
            base = self._base(path)
            if base is None:
                return self._local().get(path)
            from folder_covers import _rel
            return self._read(base, fresh=True).get(_rel(base, path))

    def put_back(self, path: str, entry: Entry | None) -> None:
        """Undo: the file's choice is what it was — `entry` (dated now, so it stands), or none at all."""
        import time
        path = os.path.abspath(path)
        with self._lock:
            base = self._base(path)
            if base is None:
                entries = dict(self._local())
                key = path
            else:
                from folder_covers import _rel
                entries = dict(self._read(base, fresh=True))
                key = _rel(base, path)
            if entry is None:
                entries.pop(key, None)
            else:
                entries[key] = (entry[0], time.time() if entry[1] > 0 else 0.0)
            self._save_local(entries) if base is None else self._write(base, entries)


    def carry(self, pairs: list[tuple[str, str]]) -> int:
        """Copies or moves made (`pairs`: original, where it went — files, or folders of them): each file that
        had a chosen cover has it at the new place too, on whichever drive that is. Returns how many."""
        n = 0
        for old, new in pairs:
            for a, b in self._files_under(old, new):
                got = self.cover(a)
                if not got or self.cover(b):
                    continue
                try:
                    with open(got[0], "rb") as f:
                        data = f.read()
                    self._set_bytes(b, data, os.path.splitext(got[0])[1].lower() or ".jpg")
                    n += 1
                except OSError:
                    continue
        return n

    def _files_under(self, old: str, new: str):
        """(old file, new file) for `old` itself, or — a folder — for the files in it that have a choice kept."""
        old, new = os.path.abspath(old), os.path.abspath(new)
        if not os.path.isdir(new):
            yield old, new
            return
        with self._lock:
            base = self._drive(os.path.dirname(old))
            if base is None:
                keys = [k for k in self._local() if k.startswith(old + os.sep)]
            else:
                from folder_covers import _rel
                rel = _rel(base, old)
                known = {**{k: None for k in self._backup(base)}, **self._read(base)}
                keys = [os.path.join(base, k) for k in known if k.startswith(rel + os.sep)]
        for k in keys:
            yield k, new + k[len(old):]


_default: ItemCovers | None = None


def default(settings=None) -> ItemCovers:
    global _default
    if _default is None:
        _default = ItemCovers(settings)
    elif settings is not None and _default.settings is None:
        _default.settings = settings
    return _default


# ----------------------------------------------------------------------------- a picture beside the video

def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


_TAIL = re.compile(r"^[\s._-]*(?:" + "|".join(re.escape(w) for w in COVER_WORDS) + r")\s*$")


def sidecars(names: list[str]) -> dict[str, str]:
    """Of a folder's file names: video name → the picture beside it named as its cover (module notes, 2)."""
    stems: dict[str, str] = {}
    pictures: list[tuple[str, str]] = []
    for n in names:
        if n.startswith("."):
            continue
        stem, ext = os.path.splitext(n)
        ext = ext.lower()
        if ext in COVER_EXT:
            pictures.append((_fold(stem), n))
        elif ext in ART_EXT or ext in (".mkv", ".webm", ".avi"):
            stems.setdefault(_fold(stem), n)
    out: dict[str, str] = {}
    if not pictures or not stems:
        return out
    for stem, n in sorted(pictures):
        for cut in range(len(stem) - 1, 0, -1):               # the longest video name the picture's begins with
            video = stems.get(stem[:cut])
            if video is not None and _TAIL.match(stem[cut:]):
                out.setdefault(video, n)
                break
    return out


def sidecars_in(folder: str) -> dict[str, str]:
    try:
        with os.scandir(folder) as it:
            return sidecars([e.name for e in it])
    except OSError:
        return {}


def cover_beside(video: str) -> str | None:
    """The picture that is `video`'s cover, in the folder it's in: one named for it (`sidecars`), else a
    picture with a cover word in its name — or the video's own name — made within minutes of the video."""
    folder, name = os.path.split(os.path.abspath(video))
    try:
        with os.scandir(folder) as it:
            entries = [e for e in it if not e.name.startswith(".")]
    except OSError:
        return None
    beside = sidecars([e.name for e in entries])
    named = beside.get(name)
    if named:
        return os.path.join(folder, named)
    taken = set(beside.values())                              # pictures that are another video's cover
    try:
        made = os.stat(video).st_mtime
    except OSError:
        return None
    stem = _fold(os.path.splitext(name)[0])
    best: tuple[float, str] | None = None
    for e in entries:
        s, ext = os.path.splitext(e.name)
        if ext.lower() not in COVER_EXT or e.name in taken:
            continue
        s = _fold(s)
        if s != stem and not any(w in s for w in COVER_WORDS):
            continue
        try:
            apart = abs(e.stat().st_mtime - made)
        except OSError:
            continue
        if apart <= NEAR_S and (best is None or apart < best[0]):
            best = (apart, e.path)
    return best[1] if best else None


# ----------------------------------------------------------------------------- artwork inside the file

def _boxes(f, start: int, end: int):
    """(type, where its contents start, where it ends) for each box between `start` and `end`."""
    at = start
    while at + 8 <= end:
        f.seek(at)
        head = f.read(8)
        if len(head) < 8:
            return
        size, kind = struct.unpack(">I4s", head)
        body = at + 8
        if size == 1:
            big = f.read(8)
            if len(big) < 8:
                return
            size, body = struct.unpack(">Q", big)[0], at + 16
        elif size == 0:
            size = end - at
        if size < body - at or at + size > end:
            return
        yield kind, body, at + size
        at += size


def _find(f, start: int, end: int, kind: bytes):
    for k, a, b in _boxes(f, start, end):
        if k == kind:
            return a, b
    return None


def _meta_body(f, a: int, b: int) -> int:
    """Where a `meta` box's children start: after its version and flags — which QuickTime sometimes leaves out."""
    f.seek(a)
    head = f.read(12)
    if len(head) == 12 and head[4:8] in (b"hdlr", b"keys", b"ilst", b"mhdr"):
        return a
    return a + 4


def _data(f, a: int, b: int) -> bytes | None:
    """The picture in an item's `data` box (its type and locale words skipped)."""
    hit = _find(f, a, b, b"data")
    if hit is None:
        return None
    da, db = hit
    if not 8 < db - da <= ART_MOST:
        return None
    f.seek(da + 8)
    data = f.read(db - da - 8)
    return data if _is_picture(data) else None


def _is_picture(data: bytes) -> bool:
    return (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n" or data[:2] == b"BM"
            or data[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1", b"ftypavif"))


def _artwork(f, a: int, b: int) -> bytes | None:
    """The artwork a `meta` box holds: iTunes-style `covr`, or the item keyed `com.apple.quicktime.artwork`."""
    a = _meta_body(f, a, b)
    ilst = _find(f, a, b, b"ilst")
    if ilst is None:
        return None
    wanted: set[bytes] = {b"covr"}
    keys = _find(f, a, b, b"keys")
    if keys is not None and keys[1] - keys[0] <= 1 << 20:
        f.seek(keys[0])
        raw = f.read(keys[1] - keys[0])
        if len(raw) >= 8:
            count, at = struct.unpack(">I", raw[4:8])[0], 8
            for i in range(1, min(count, 4096) + 1):
                if at + 8 > len(raw):
                    break
                size = struct.unpack(">I", raw[at:at + 4])[0]
                if size < 8 or at + size > len(raw):
                    break
                if raw[at + 8:at + size].lower() in (b"com.apple.quicktime.artwork", b"artwork"):
                    wanted.add(struct.pack(">I", i))
                at += size
    for kind, ia, ib in _boxes(f, *ilst):
        if kind in wanted:
            data = _data(f, ia, ib)
            if data:
                return data
    return None


def embedded(path: str) -> bytes | None:
    """The cover picture kept inside an MP4 / MOV (module notes, 3), as its bytes — or None. A few small reads:
    the boxes are walked by seeking, and only the artwork itself is read."""
    if os.path.splitext(path)[1].lower() not in ART_EXT:
        return None
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            moov = _find(f, 0, size, b"moov")
            if moov is None:
                return None
            for holder in (_find(f, *moov, b"udta"), moov):
                if holder is None:
                    continue
                meta = _find(f, *holder, b"meta")
                if meta is not None:
                    data = _artwork(f, *meta)
                    if data:
                        return data
    except (OSError, struct.error, ValueError):
        return None
    return None
