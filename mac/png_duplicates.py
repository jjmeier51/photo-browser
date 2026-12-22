"""Find Duplicate PNGs for Photo Browser for Mac — the iPhone's Compare PNGs, asked one way round: *which PNGs
here are a photo this folder also has as a JPEG, HEIC or RAW?* A PNG like that is a screenshot of the photo, an
export, an old conversion — a second, bigger copy. The person looks at what was found and the PNGs they confirm
are moved into a **Duplicate PNGs** folder beside them (the iPhone's name for it, `DuplicateDetection`): moved,
not deleted, and put back by Undo. No Qt here (png_duplicates_window.py is the window), so it's testable alone.

The rules are the iPhone's (`PNGMatching` in PNGMatchesView.swift — keep the two in step):

- **Look alike**: the dHash (duplicates.dhash — the iPhone's `PerceptualHash`) within `MAX_DISTANCE` bits **and**
  the two shapes within 1 % (`ASPECT`; an unknown shape never blocks) **and, looked at closely, the same picture**
  (duplicates.same_picture — the iPhone's `PerceptualHash.samePicture`): the hash alone had called two different
  photos taken in the same spot "Same picture". A pair that can't be looked at closely (a RAW nothing here reads)
  is listed but never ticked.
- **Same name**: the names line up (`similar_names`): equal once the extension and "(1)" / "copy" are off, or
  one is the other plus "_" / "-" and a tag with a letter in it or at most two digits ("img_2225_402c6dbe",
  "img_2225_1"). A bare space is not a separator and a longer number is not a tag, so "Frame" and "Frame 97" stay
  apart.
- **Frames** (a name with "frame" in it) are never paired with a photo: a folder of frames from one video is
  hundreds of look-alike pictures that are not the same picture.
- Only **within one folder** — "IMG_0001" is in every folder; with subfolders, each folder is looked at by itself.
  Folders named "Duplicate PNGs" and "DUPLICATES" (what was set aside before) and hidden ones are not looked in.
- A pair the person called **Not the Same** (duplicates.NotDuplicates — Find Duplicates' own list) isn't shown
  again.

What a match is worth (`Match.sure`) — only the sure ones are ticked to begin with:
- look alike, and the PNG is **no larger** than the photo → sure: the PNG adds nothing;
- look alike but the PNG has more pixels (`LARGER`) → *not* ticked: that is an **upscale** — a PNG made from the
  photo on purpose (Restore and Upscale to PNG makes exactly these) — and the person decides;
- same name only (the pictures differ, or the photo — a RAW this Mac can't read — couldn't be looked at) → not
  ticked.

RAW photos are compared through their own preview (`raw_hash`: Pillow for the ones that are TIFFs inside, else
ExifTool's embedded preview, else macOS's `sips`); when none of those can read one, it can still match by name.

Moving goes through rename_tools.apply, so the PNG's tags and labels follow it and the iPhone hears of it
(the renames journal); the folder is made the way every folder on the drive is (spare_folders.make_dir).
"""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable

import duplicates as D
import hidden_items
import rename_tools
import spare_folders

FOLDER = "Duplicate PNGs"                      # the iPhone's `DuplicateDetection.duplicatePNGsFolder`
SET_ASIDE = {FOLDER.lower(), "duplicates"}     # folders of what was set aside before: never looked in
RAW_EXT = {".dng", ".cr2", ".cr3", ".nef", ".nrw", ".arw", ".raf", ".orf", ".rw2", ".pef", ".srw", ".raw"}
ORIGINAL_EXT = {".jpg", ".jpeg", ".heic", ".heif"} | RAW_EXT        # the iPhone's `originalExtensions`
MAX_DISTANCE = 7                               # bits; `PNGMatching.maxHashDistance`
ASPECT = 0.01                                  # `PNGMatching.aspectTolerance`
LARGER = 1.10                                  # a PNG with this many times the photo's pixels is an upscale


def is_png(path: str) -> bool:
    return os.path.splitext(path)[1].lower() == ".png"


def is_original(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in ORIGINAL_EXT


def is_frame(name: str) -> bool:
    return "frame" in name.lower()


# ----------------------------------------------------------------------------- names

_COPY = (re.compile(r"\s*\(\d+\)$"), re.compile(r"\s+copy(\s+\d+)?$"))


def name_key(filename: str) -> str:
    """`PNGMatching.nameKey`: lower case, the extension off, " (1)" / " copy" / " copy 2" taken off the end until
    none is left. Numbers that are part of the name stay ("Frame 97" is not "Frame")."""
    base = os.path.splitext(filename)[0].lower().strip()
    changed = True
    while changed:
        changed = False
        for rx in _COPY:
            new = rx.sub("", base).strip()
            if new != base:
                base, changed = new, True
    return base


def similar_names(a: str, b: str) -> bool:
    """`PNGMatching.similarNames`, on two name keys."""
    if not a or not b:
        return False
    if a == b:
        return True
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    if len(short) < 3 or len(long) <= len(short) + 1 or not long.startswith(short):
        return False
    rest = long[len(short):]
    if rest[0] not in "_-":
        return False
    tag = rest[1:]
    if not tag:
        return False
    if any(c.isalpha() for c in tag):
        return True
    return len(tag) <= 2 and tag.isdigit()


def aspect_agrees(a: float | None, b: float | None) -> bool:
    if not a or not b:
        return True                            # an unknown shape never blocks
    return abs(a - b) / max(a, b) <= ASPECT


# ----------------------------------------------------------------------------- reading RAW

def _exiftool() -> str | None:
    return shutil.which("exiftool") or next((x for x in ("/opt/homebrew/bin/exiftool", "/usr/local/bin/exiftool")
                                             if os.path.exists(x)), None)


def raw_hash(path: str) -> tuple[int | None, bool]:
    """A RAW photo's dHash from its own preview: (hash or None, whether a None is only for now). Tried in turn:
    Pillow (a DNG, and others that are TIFFs inside, when the picture it opens isn't a postage stamp), the
    preview ExifTool finds inside it, macOS's `sips`."""
    return _raw_read(path, D.dhash)


def raw_fingerprint(path: str):
    """A RAW photo's close-comparison fingerprint (duplicates.fingerprint), from its preview the same way."""
    return _raw_read(path, D.fingerprint)[0]


def _raw_read(path: str, read) -> tuple:
    """`read` (a file or file-like → a value or None) of a RAW photo's own picture or preview — (value or None,
    whether a None is only for now)."""
    try:
        from PIL import Image
        with Image.open(path) as im:
            big_enough = min(im.size) >= 96
        if big_enough:
            got = read(path)
            if got is not None:
                return got, False
    except Exception:  # noqa: BLE001 — not a file Pillow reads: the next way
        pass
    tool = _exiftool()
    if tool:
        for tag in ("-PreviewImage", "-JpgFromRaw", "-OtherImage", "-ThumbnailImage"):
            try:
                raw = subprocess.run([tool, "-b", tag, path], capture_output=True, timeout=30).stdout
            except (OSError, subprocess.SubprocessError):
                break
            if len(raw) > 2000:
                got = read(io.BytesIO(raw))
                if got is not None:
                    return got, False
    if sys.platform == "darwin" and shutil.which("sips"):
        with tempfile.TemporaryDirectory(prefix="pb-raw-") as tmp:
            out = os.path.join(tmp, "preview.jpg")
            try:
                subprocess.run(["sips", "-s", "format", "jpeg", "-Z", "256", path, "--out", out],
                               capture_output=True, timeout=60)
            except (OSError, subprocess.SubprocessError):
                return None, True
            if os.path.exists(out):
                got = read(out)
                if got is not None:
                    return got, False
    return None, False


def fingerprint_of(path: str):
    return raw_fingerprint(path) if os.path.splitext(path)[1].lower() in RAW_EXT else D.fingerprint(path)


def hash_of(path: str, cache: D.HashCache) -> int | None:
    return cache.get(path, raw_hash if os.path.splitext(path)[1].lower() in RAW_EXT else None)


# ----------------------------------------------------------------------------- what was found

@dataclass
class Match:
    """A PNG and the photo(s) in its folder it is a copy of."""
    png: str
    originals: list[str]                       # the best match first
    name: bool                                 # the names line up
    look: bool                                 # the pictures look alike
    distance: int | None = None                # dHash bits apart from the best match (None: couldn't be compared)
    close: bool | None = None                  # looked at closely and the same picture (None: couldn't be read so)
    png_pixels: tuple[int, int] = (0, 0)
    original_pixels: tuple[int, int] = (0, 0)  # the best match's
    sizes: dict[str, int] = field(default_factory=dict)
    stamps: dict[str, tuple[int, int]] = field(default_factory=dict)      # (size, mtime_ns) when found

    @property
    def larger(self) -> bool:
        """The PNG has clearly more pixels than the photo: an upscale, made on purpose."""
        a, b = self.png_pixels[0] * self.png_pixels[1], self.original_pixels[0] * self.original_pixels[1]
        return a > 0 and b > 0 and a > b * LARGER

    @property
    def sure(self) -> bool:
        return self.look and self.close is True and not self.larger

    @property
    def why(self) -> str:
        if self.look and self.larger:
            return "Larger than the photo — an upscale?"
        if self.look and self.close is None:
            return "Looks alike (couldn't be compared closely)"
        if self.look and self.name:
            return "Same name, same picture"
        if self.look:
            return "Same picture"
        return "Same name only" if self.distance is None else "Same name, different picture"

    def changed(self) -> bool:
        """Whether any of its files isn't the file that was compared any more."""
        for p, was in self.stamps.items():
            try:
                st = os.stat(p)
            except OSError:
                return True
            if (st.st_size, st.st_mtime_ns) != was:
                return True
        return False


def folders_in(top: list[str], recursive: bool, stop: threading.Event) -> list[str]:
    out: list[str] = []
    for f in top:
        if not recursive:
            out.append(f)
            continue
        for root, dirs, _files in os.walk(f):
            if stop.is_set():
                break
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d.lower() not in SET_ASIDE
                             and not d.endswith((".app", ".photoslibrary")))
            out.append(root)
    return list(dict.fromkeys(out))


def _listing(folder: str) -> tuple[list[str], list[str]]:
    """(the PNGs that can be a copy, the photos they could be a copy of) directly in `folder`."""
    pngs, originals = [], []
    try:
        with os.scandir(folder) as it:
            entries = sorted((e for e in it if not e.name.startswith(".")), key=lambda e: e.name.lower())
    except OSError:
        return [], []
    for e in entries:
        try:
            if not e.is_file():
                continue
        except OSError:
            continue
        if is_png(e.name):
            if not is_frame(e.name):
                pngs.append(e.path)
        elif is_original(e.name) and not is_frame(e.name):
            originals.append(e.path)
    return pngs, originals


def _aspect(px: tuple[int, int]) -> float | None:
    w, h = px
    return max(w, h) / min(w, h) if w > 0 and h > 0 else None


def scan(folder: str | list[str], recursive: bool = False, not_dupes: D.NotDuplicates | None = None,
         cache: D.HashCache | None = None, progress: Callable[[str, int, int], None] | None = None,
         stop: threading.Event | None = None) -> list[Match]:
    """Every PNG under `folder` that its own folder also has as a photo — the sure ones first, then by folder
    and name. `progress(stage, done, total)` from this (worker) thread."""
    stop = stop or threading.Event()
    say = progress or (lambda *_a: None)
    say("Listing", 0, 0)
    top = [folder] if isinstance(folder, str) else list(folder)
    work = []                                  # (pngs, originals) for each folder that has both
    for f in folders_in(top, recursive, stop):
        if os.path.basename(os.path.normpath(f)).lower() in SET_ASIDE:
            continue
        pngs, originals = _listing(f)
        pngs = [p for p in pngs if not hidden_items.is_hidden(p)]     # hidden already: dealt with
        if pngs and originals:
            work.append((pngs, originals))
    cache = cache or D.HashCache()
    files = [p for pngs, originals in work for p in pngs + originals]
    hashes: dict[str, int] = {}
    pixels: dict[str, tuple[int, int]] = {}

    def read(p: str) -> tuple[int | None, tuple[int, int]]:
        return hash_of(p, cache), D._dims(p)

    with ThreadPoolExecutor(max_workers=max(4, min(8, os.cpu_count() or 4))) as pool:
        for i, (p, (h, px)) in enumerate(zip(files, pool.map(read, files))):
            if h is not None:
                hashes[p] = h
            pixels[p] = px
            if i % 10 == 0:
                say("Comparing photos", i, len(files))
            if stop.is_set():
                cache.save()
                return []
    cache.save()
    say("Matching", 0, 0)
    found: list[Match] = []
    fine = D.Fingerprints()                    # look-alikes by the hash are looked at closely (duplicates.py notes)
    for pngs, originals in work:
        keys = {p: name_key(os.path.basename(p)) for p in pngs + originals}
        for png in pngs:
            scored = []                        # (not look, distance, not name, path)
            for o in originals:
                named = similar_names(keys[png], keys[o])
                d = D.distance(hashes[png], hashes[o]) if png in hashes and o in hashes else None
                look = d is not None and d <= MAX_DISTANCE and aspect_agrees(_aspect(pixels[png]), _aspect(pixels[o]))
                close = None
                if look:
                    if stop.is_set():
                        return []
                    close = fine.same(png, o, fingerprint_of)
                    if close is False:         # alike as a sketch, another photo up close (same room, other pose)
                        look = False
                if not (named or look):
                    continue
                if not_dupes is not None and not_dupes.all_dismissed([png, o]):
                    continue
                scored.append((not look, close is not True, 99 if d is None else d, not named, o, named, look, d,
                               close))
            if not scored:
                continue
            scored.sort(key=lambda t: t[:5])
            best = scored[0]
            paths = [png] + [t[4] for t in scored]
            sizes, stamps = {}, {}
            for p in paths:
                try:
                    st = os.stat(p)
                    sizes[p], stamps[p] = st.st_size, (st.st_size, st.st_mtime_ns)
                except OSError:
                    pass
            found.append(Match(png, [t[4] for t in scored], any(t[5] for t in scored), best[6], best[7],
                               best[8] if best[6] else None, pixels.get(png, (0, 0)), pixels.get(best[4], (0, 0)),
                               sizes, stamps))
    found.sort(key=lambda m: (not m.sure, not m.look, os.path.dirname(m.png).lower(),
                              rename_tools.natural_key(os.path.basename(m.png))))
    return found


# ----------------------------------------------------------------------------- setting them aside

def destination(png: str, taken: set[str] | None = None) -> str:
    """Where `png` goes: "Duplicate PNGs" beside it, under its own name — or "name 2.png" when that's taken
    (never onto another file)."""
    folder = os.path.join(os.path.dirname(os.path.abspath(png)), FOLDER)
    stem, ext = os.path.splitext(os.path.basename(png))
    taken = taken if taken is not None else set()
    n = 1
    while True:
        target = os.path.join(folder, f"{stem}{ext}" if n == 1 else f"{stem} {n}{ext}")
        if not os.path.lexists(target) and rename_tools._key(target) not in taken:
            taken.add(rename_tools._key(target))
            return target
        n += 1


@dataclass
class Moved:
    done: list[tuple[str, str]]                # (where it was, where it is)
    failed: list[tuple[str, str]]              # (path, why)
    folders: list[str]                         # the Duplicate PNGs folders made for this


def set_aside(pngs: list[str], tags=None) -> Moved:
    """Moves each PNG into the "Duplicate PNGs" folder beside it (made when it isn't there). Tags and labels
    follow (`tags`: the TagStore) and the move is noted for the iPhone."""
    plan, failed, made, taken = [], [], [], set()
    for png in pngs:
        png = os.path.abspath(png)
        if not os.path.isfile(png):
            failed.append((png, "it isn't there any more"))
            continue
        folder = os.path.join(os.path.dirname(png), FOLDER)
        if not os.path.isdir(folder):
            if os.path.lexists(folder):
                failed.append((png, f"“{FOLDER}” here is a file, not a folder"))
                continue
            try:
                spare_folders.make_dir(folder)
                made.append(folder)
            except OSError as e:
                failed.append((png, e.strerror or str(e)))
                continue
        target = destination(png, taken)
        plan.append(rename_tools.Rename(png, target, False, target))
    result = rename_tools.apply(plan, tags) if plan else rename_tools.Result([], [], [])
    failed += [(r.old, why) for r, why in result.failed]
    return Moved([(r.old, r.new) for r in result.done], failed, made)


def put_back(moved: Moved, tags=None) -> Moved:
    """Undo of `set_aside`: each PNG back where it was (left in Duplicate PNGs if its old name has been taken
    since), and the folders made for the move removed again when they're empty."""
    plan, failed = [], []
    for old, new in moved.done:
        if not os.path.isfile(new):
            failed.append((new, "it isn't there any more"))
        elif os.path.lexists(old):
            failed.append((new, f"“{os.path.basename(old)}” is taken again"))
        else:
            plan.append(rename_tools.Rename(new, old, False, old))
    result = rename_tools.apply(plan, tags) if plan else rename_tools.Result([], [], [])
    failed += [(r.old, why) for r, why in result.failed]
    for folder in moved.folders:
        try:                                   # only ever an empty folder: rmdir refuses anything else
            if os.listdir(folder) == [".DS_Store"]:
                os.remove(os.path.join(folder, ".DS_Store"))
            os.rmdir(folder)
        except OSError:
            pass
    return Moved([(r.old, r.new) for r in result.done], failed, [])
