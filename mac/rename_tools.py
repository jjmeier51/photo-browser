#!/usr/bin/env python3
"""Renaming on the drive without losing what's attached to the names — Photo Browser for Mac's Rename, Rename Files…
(many at once, by a pattern) and "Remove Leading Spaces from Names…" (no Qt here).

    python3 mac/rename_tools.py "/Volumes/SSD/Some Folder"            # dry run: what would be renamed
    python3 mac/rename_tools.py "/Volumes/SSD/Some Folder" --apply

**Leading spaces.** A name that starts with a space (or a tab, a no-break space, a zero-width space…) sorts
before everything else and is easy to mistype; downloads and exports leave them behind. `leading_space_plan`
finds every file and folder under a folder whose name starts with one and plans the name without it —
never onto a name that's taken (" a.jpg" beside "a.jpg" becomes "a 2.jpg"), never to a hidden name (" .x"
is left alone) and never to an empty one. Folders are renamed too, deepest items first.

**Many at once** (`bulk_plan`, `apply_bulk`). A pattern makes each name — `{n}` a number, `{name}` the name it
has, `{date}` `{time}` (and `{year}` `{month}` `{day}` …) the capture date, `{folder}`, `{camera}`, `{width}`
`{height}` — with the items numbered in an order: by **capture date** (a photo's EXIF, a video's own creation
date; the file's date when there's none), name, file dates, size, or as they're given. So "the photos in the order
they were taken, called 1, 2, 3…" is the pattern `{n}` ordered by capture date. Find/replace works on `{name}`.
Extensions are kept; two that come out the same are told apart (" 2"); a name taken by something outside the batch
stops the whole thing before it starts. Names may trade places within a batch — `apply_bulk` goes through passing
names when they do, and puts back any item whose new name it couldn't have.

**What follows a rename** (`apply`):
- the tags, Favorites and To AI in the shared tag file (`TagStore.renamed` — a folder's contents too);
- everything the iPhone app keeps by path on the phone — captions, covers, birthdays, hidden items, the
  downloaders' folder records, TikTok likes — through the **rename journal**: each rename is noted in the
  drive's `.Photo Browser Metadata/renames.json` (original path → final path, drive-relative), and the app
  applies the ones it hasn't yet the next time it opens the drive (`RenameJournal.swift` → `itemsMoved`).
  Without it a rename on the Mac would orphan them, exactly as a rename in Finder does.
The journal keeps the last 20,000 renames from the last 180 days.
"""
from __future__ import annotations

import json
import os
import sys
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import spare_folders  # noqa: E402
import app_identity

METADATA = ".Photo Browser Metadata"
JOURNAL = "renames.json"
FORMAT = "photobrowser-renames"
KEEP, KEEP_DAYS = 20_000, 180
INVISIBLE = "​‌‍⁠﻿"          # zero-width characters: not "space" to Python, a space to the eye


@dataclass
class Rename:
    old: str                  # the full path now
    new: str                  # the full path it gets (its parent as it is *now* — parents are renamed after)
    is_dir: bool
    final: str = ""           # where it ends up once the folders above it are renamed too


@dataclass
class Result:
    done: list[Rename]
    failed: list[tuple[Rename, str]]
    skipped: list[tuple[str, str]]          # (path, why) — from the plan


# ----------------------------------------------------------------------------- names

def without_leading_space(name: str) -> str:
    i = 0
    while i < len(name) and (name[i].isspace() or name[i] in INVISIBLE):
        i += 1
    return name[i:]


def free_name(folder: str, name: str, taken: set[str]) -> str:
    """`name`, or "stem 2.ext", "stem 3.ext"… — the first that's neither in `folder` nor in `taken` (compared
    without case: the drive may not tell "A.jpg" from "a.jpg")."""
    def busy(n: str) -> bool:
        return n.casefold() in taken or os.path.lexists(os.path.join(folder, n))
    if not busy(name):
        return name
    stem, ext = os.path.splitext(name)
    n = 2
    while busy(f"{stem} {n}{ext}"):
        n += 1
    return f"{stem} {n}{ext}"


def leading_space_plan(folder: str, recursive: bool = True, stop=lambda: False) -> tuple[list[Rename], list[tuple[str, str]]]:
    """→ (renames, skipped). The renames are in the order to make them: each folder's own items first, deeper
    folders before the ones above them. `final` is each item's path once every folder above it is renamed."""
    plan: list[Rename] = []
    skipped: list[tuple[str, str]] = []

    def walk(d: str, final_d: str) -> None:
        if stop():
            return
        try:
            with os.scandir(d) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as e:
            skipped.append((d, f"couldn't be read ({e.strerror or e})"))
            return
        taken: set[str] = set()
        here: list[Rename] = []
        subdirs: list[tuple[str, str]] = []
        for e in entries:
            if e.name.startswith(".") or e.name == "Icon\r":
                continue
            try:
                is_dir = e.is_dir(follow_symlinks=False)
            except OSError:
                continue
            fixed = without_leading_space(e.name)
            target_name = e.name
            if fixed != e.name:
                if not fixed:
                    skipped.append((e.path, "its name is nothing but spaces"))
                elif fixed.startswith("."):
                    skipped.append((e.path, "it would become a hidden item"))
                else:
                    target_name = free_name(d, fixed, taken)
                    taken.add(target_name.casefold())
                    here.append(Rename(e.path, os.path.join(d, target_name), is_dir,
                                       os.path.join(final_d, target_name)))
            if is_dir and recursive and not e.is_symlink():
                subdirs.append((e.path, os.path.join(final_d, target_name)))
        for sub, final_sub in subdirs:                       # the inside first: its paths are still the old ones
            walk(sub, final_sub)
        plan.extend(here)

    walk(os.path.abspath(folder), os.path.abspath(folder))
    return plan, skipped


def single(path: str, new_name: str) -> Rename:
    """One item renamed by hand. Raises ValueError with a sentence when the name can't be used."""
    new_name = unicodedata.normalize("NFC", new_name.strip("\n\r"))
    folder = os.path.dirname(os.path.abspath(path))
    if not new_name or new_name in (".", ".."):
        raise ValueError("Type a name.")
    if "/" in new_name or ":" in new_name:
        raise ValueError("A name can't contain “/” or “:”.")
    if spare_folders.on_exfat(folder) and any(c in new_name for c in '\\*?"<>|'):
        raise ValueError('On this drive a name can\'t contain  \\ * ? " < > |')
    if len(new_name.encode("utf-8")) > 255:
        raise ValueError("That name is too long.")
    target = os.path.join(folder, new_name)
    same_file = _key(os.path.basename(path)) == _key(new_name)      # only its capitals (or how an accent is written) change
    if os.path.lexists(target) and not same_file and not _same_item(target, path):
        raise ValueError(f"“{new_name}” is already taken in this folder.")
    return Rename(os.path.abspath(path), target, os.path.isdir(path), target)


# ----------------------------------------------------------------------------- many names at once

ORDERS = [("capture", "Capture date"), ("name", "Name"), ("modified", "Date modified"), ("created", "Date created"),
          ("size", "Size"), ("given", "The order they're in now")]
PRESETS = [("1, 2, 3 …", "{n}"), ("Photo 1, Photo 2 …", "Photo {n}"),
           ("The capture date and time — 2024-03-15 14.30.05", "{date} {time}"),
           ("The capture date, then a number — 2024-03-15 1", "{date} {n}"),
           ("The capture date, then the name it has", "{date} {name}"),
           ("The folder's name and a number — Paris 1", "{folder} {n}"),
           ("The name it has (for Find and Replace)", "{name}")]
TOKENS = ("n", "name", "date", "time", "year", "month", "day", "hour", "minute", "second", "folder", "camera",
          "width", "height")
TOKEN_HELP = ("{n} a number · {name} the name now · {date} {time} the capture date · {year} {month} {day} · "
              "{folder} · {camera} · {width} {height}")


@dataclass
class Facts:
    """What a name can be made from."""
    path: str
    stem: str
    ext: str                  # with its dot, as it is
    is_dir: bool
    folder: str               # the name of the folder it's in
    when: float               # the capture date — or the file's own date when it has none
    has_capture: bool
    modified: float
    created: float
    size: int
    width: int = 0
    height: int = 0
    camera: str = ""


def facts(path: str) -> Facts:
    """Reads one item: its capture date from the file itself (a photo's EXIF, a video's own creation date —
    media_info), else the file's modification date."""
    path = os.path.abspath(path)
    st = os.stat(path)
    is_dir = os.path.isdir(path)
    name = os.path.basename(path)
    stem, ext = (name, "") if is_dir else os.path.splitext(name)
    info: dict = {}
    if not is_dir:
        try:
            import media_info
            info = media_info.video_info(path) or media_info.image_info(path)
        except Exception:  # noqa: BLE001 — a file that can't be read as a photo or video has only its dates
            info = {}
    taken = info.get("taken") or info.get("created")
    created = getattr(st, "st_birthtime", None) or st.st_mtime
    return Facts(path, stem, ext, is_dir, os.path.basename(os.path.dirname(path)),
                 float(taken) if taken else st.st_mtime, bool(taken), st.st_mtime, created, st.st_size,
                 int(info.get("width") or 0), int(info.get("height") or 0), str(info.get("camera") or ""))


def natural_key(name: str):
    """"IMG_9" before "IMG_10"."""
    import re
    return [int(x) if x.isdigit() else x.casefold() for x in re.split(r"(\d+)", name)]


def ordered(items: list[Facts], order: str, descending: bool = False) -> list[Facts]:
    """`items` in the order they're numbered by; ties go by name (so two shots in one second stay in order)."""
    if order == "given":
        out = list(items)
    else:
        key = {"capture": lambda f: f.when, "modified": lambda f: f.modified, "created": lambda f: f.created,
               "size": lambda f: f.size, "name": lambda f: 0}[order]
        out = sorted(items, key=lambda f: (key(f), natural_key(f.stem), f.ext.casefold()))
    return out[::-1] if descending else out


def _key(path: str) -> str:
    """A path as the drive compares names: capitals and the two ways of writing an accented letter (macOS
    hands back "é" as e + accent; a typed or pasted name has it as one letter) are the same name."""
    return unicodedata.normalize("NFC", path).casefold()


def _same_item(a: str, b: str) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def clean_name(name: str, exfat: bool) -> str:
    """What a pattern made, as a name a folder can hold: no "/" or ":" (nor exFAT's others), no leading or
    trailing spaces or trailing dots."""
    bad = '/:' + ('\\*?"<>|' if exfat else "")
    out = "".join("-" if c in bad or ord(c) < 32 else c for c in unicodedata.normalize("NFC", name))
    return out.strip().rstrip(". ").lstrip()


def render(pattern: str, f: Facts, n: int, digits: int = 0, find: str = "", replace: str = "",
           match_case: bool = False) -> str:
    """The new name (without its extension) for `f`, the n-th item."""
    import re
    stem = f.stem
    if find:
        stem = stem.replace(find, replace) if match_case else re.sub(re.escape(find), lambda _m: replace, stem, flags=re.I)
    t = time.localtime(f.when)
    values = {"n": str(n).zfill(digits) if digits else str(n), "name": stem,
              "date": time.strftime("%Y-%m-%d", t), "time": time.strftime("%H.%M.%S", t),
              "year": time.strftime("%Y", t), "month": time.strftime("%m", t), "day": time.strftime("%d", t),
              "hour": time.strftime("%H", t), "minute": time.strftime("%M", t), "second": time.strftime("%S", t),
              "folder": f.folder, "camera": f.camera, "width": str(f.width or ""), "height": str(f.height or "")}
    return re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1).lower(), m.group(0)), pattern)


@dataclass
class BulkPlan:
    renames: list[Rename]                     # what changes, in order
    rows: list[tuple[Facts, str, str]]        # every item in order: (it, its new name, "" or what's wrong)
    problems: list[str]                       # sentences; any of them means nothing should be renamed
    no_capture: int = 0                       # items whose file date stood in for a capture date


def bulk_plan(items: list[Facts], pattern: str, order: str = "capture", descending: bool = False, start: int = 1,
              digits: int = 0, find: str = "", replace: str = "", match_case: bool = False) -> BulkPlan:
    """New names for `items` from `pattern` (TOKENS), numbered in `order` from `start`. Extensions are kept.
    Two items that would get the same name are told apart with " 2", " 3" (in order). A name that's taken by
    something that isn't being renamed, an empty name, or a hidden one is a problem — the plan says so and
    nothing should be applied."""
    import re
    exfat_cache: dict[str, bool] = {}
    seq = ordered(items, order, descending)
    uses_date = bool(re.search(r"\{(date|time|year|month|day|hour|minute|second)\}", pattern, re.I)) or order == "capture"
    unknown = sorted({m.lower() for m in re.findall(r"\{(\w+)\}", pattern)} - set(TOKENS))
    problems = [f"“{{{u}}}” isn't something a name can be made from." for u in unknown]
    if not pattern.strip():
        problems.append("Type what the names should be.")
    sources = {_key(f.path) for f in items}
    taken: dict[str, int] = {}
    listing: dict[str, set[str]] = {}          # each folder read once per plan, not one look per item per keystroke
    rows: list[tuple[Facts, str, str]] = []
    renames: list[Rename] = []
    clashes = 0
    for i, f in enumerate(seq):
        folder = os.path.dirname(f.path)
        if folder not in exfat_cache:
            exfat_cache[folder] = spare_folders.on_exfat(folder)
            try:
                listing[folder] = {_key(n) for n in os.listdir(folder)}
            except OSError:
                listing[folder] = set()
        stem = clean_name(render(pattern, f, start + i, digits, find, replace, match_case), exfat_cache[folder])
        wrong = ""
        if not stem:
            wrong = "the name would be empty"
        elif stem.startswith("."):
            wrong = "the name would be hidden"
        name = stem + f.ext
        key = _key(os.path.join(folder, name))
        if not wrong:
            k = taken.get(key, 0) + 1
            taken[key] = k
            if k > 1:                                      # the same name twice in this batch: numbered apart
                while True:
                    name = f"{stem} {k}{f.ext}"
                    if _key(os.path.join(folder, name)) not in taken:
                        break
                    k += 1
                taken[_key(os.path.join(folder, name))] = 1
            if len(name.encode("utf-8")) > 255:
                wrong = "the name would be too long"
        target = os.path.join(folder, name)
        nfc = unicodedata.normalize("NFC", target)
        changes = nfc != unicodedata.normalize("NFC", f.path)      # (the same name written the other way is no change)
        if (not wrong and changes and _key(target) not in sources and _key(name) in listing[folder]
                and os.path.lexists(target) and not _same_item(target, f.path)):
            wrong = "that name is taken by something that isn't being renamed"
            clashes += 1
        rows.append((f, name, wrong))
        if not wrong and changes:
            renames.append(Rename(f.path, target, f.is_dir, target))
    bad = sum(1 for _f, _n, w in rows if w)
    if clashes:
        problems.append(f"{clashes:,} of the new names {'is' if clashes == 1 else 'are'} already taken by other "
                        "items in the folder — change the pattern or where the numbers start.")
    if bad - clashes:
        problems.append(f"{bad - clashes:,} of the new names can't be used (empty, hidden or too long).")
    return BulkPlan(renames, rows, problems,
                    sum(1 for f in items if not f.has_capture and not f.is_dir) if uses_date else 0)


# ----------------------------------------------------------------------------- camera names: IMG_0001, MOV_0001

CAMERA_PHOTO, CAMERA_VIDEO = "IMG_", "MOV_"
CAMERA_DIGITS = 4
CAMERA_PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".hif", ".webp", ".gif", ".tif", ".tiff", ".bmp", ".avif",
                     ".jxl", ".dng", ".raw", ".cr2", ".cr3", ".nef", ".arw", ".raf", ".rw2", ".orf", ".srw", ".pef",
                     ".sr2", ".3fr", ".erf", ".nrw"}
CAMERA_VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm", ".3gp", ".3g2", ".mts", ".m2ts", ".wmv", ".flv", ".qt"}
SIDECAR_EXTS = {".aae", ".xmp"}             # an edit's instructions, a description: they go by their photo's name
RECORD_NAMES = (".simpcity.json", ".instagram.json", ".facebook.json", ".tiktok.json", ".threads.json", ".fanfix.json",
                ".depop.json", ".wearehairy.json", ".hotwiferio.json", ".link-downloads.json", ".taylorpictures.json",
                ".nebraska-volleyball.json", "gallery.json")


@dataclass
class CameraRow:
    path: str
    new: str                  # the name it gets
    kind: str                 # "photo" | "video" | "live" (a Live Photo's movie) | "cover" | "sidecar"
    when: float               # what it was ordered by (a follower: its photo's or video's)
    has_capture: bool         # False: the file's own date stood in for a capture date


@dataclass
class CameraPlan:
    folder: str
    renames: list[Rename]                     # what changes, in order
    rows: list[CameraRow]                     # every photo, video and file that follows one, in order
    photos: int = 0
    videos: int = 0
    no_capture: int = 0
    problems: list[str] = field(default_factory=list)     # any of them means nothing should be renamed
    records: list[str] = field(default_factory=list)      # downloaders' records found here (a caution, see below)


def camera_plan(folder: str, read=None, live=None, stop=lambda: False, progress=lambda done, total: None) -> CameraPlan:
    """Camera names for a folder's own files: every photo `IMG_0001`, `IMG_0002`… and every video `MOV_0001`…,
    **the oldest first** — by the capture date inside each file (a photo's EXIF, a video's own creation date), else
    the file's date; two taken in the same second go by the names they have. Extensions are kept as they are.

    Only names change: a rename leaves a file's bytes — its EXIF and every other tag inside — its created and
    modified dates and its extended attributes exactly as they were (`apply_bulk` re-keys the app's own tags,
    labels, covers and the note for the iPhone).

    What belongs together stays together:
    - **a Live Photo's movie** takes its photo's new name (`IMG_0007.HEIC` + `IMG_0007.MOV`) and is not counted
      among the videos (`live(photo, names)` → its movie's path or ""; live_photo.motion_for by default — matching
      identifiers, never names alone);
    - **photos of one name** — a RAW and its JPEG — share a number, and so do videos of one name;
    - **an edit's sidecar** (`.aae`, `.xmp`, also `name.jpg.xmp`) and **a video's cover picture** (`clip-Cover.jpg`,
      item_covers.sidecars) go by the new name of the photo or video they belong to.
    Anything else in the folder — documents, records, hidden files, folders — is left alone.

    `records`: the folder holds a downloader's record. Those name or recognise their files by name, so a later
    "Get New" may fetch a renamed file again — said in the window, never a reason to refuse."""
    read = read or facts
    folder = os.path.abspath(folder)
    plan = CameraPlan(folder, [], [])
    try:
        with os.scandir(folder) as it:
            entries = [e for e in it]
    except OSError as e:
        plan.problems.append(f"The folder couldn't be read: {e.strerror or e}")
        return plan
    names = sorted((e.name for e in entries if e.is_file(follow_symlinks=False) and not e.name.startswith(".")),
                   key=natural_key)
    every = {e.name for e in entries}
    plan.records = sorted(n for n in every if n in RECORD_NAMES)
    ext_of = lambda n: os.path.splitext(n)[1].lower()                    # noqa: E731
    photos = [n for n in names if ext_of(n) in CAMERA_PHOTO_EXTS]
    videos = [n for n in names if ext_of(n) in CAMERA_VIDEO_EXTS]
    follows: dict[str, list[tuple[str, str, str]]] = {}     # leader's name → [(follower's name, what follows the new stem, kind)]
    taken: set[str] = set()                                 # followers: not numbered themselves

    # A video's cover picture ("clip-Cover.jpg" beside "clip.mp4") goes by the video's new name.
    try:
        import item_covers
        covers = item_covers.sidecars(names)
    except Exception:  # noqa: BLE001 — without it a cover is a photo like any other
        covers = {}
    for video, picture in covers.items():
        if video in videos and picture in photos:
            stem = os.path.splitext(video)[0]
            follows.setdefault(video, []).append((picture, picture[len(stem):], "cover"))
            taken.add(picture)
    # A Live Photo's movie goes by its photo's new name (matching identifiers — two small reads, and only for a
    # photo that has a same-named movie beside it).
    if live is None:
        def live(image: str, listing: list[str]) -> str:
            import live_photo
            return live_photo.motion_for(image, listing)
    by_stem: dict[str, list[str]] = {}
    for n in videos:
        by_stem.setdefault(os.path.splitext(n)[0].casefold(), []).append(n)
    for n in photos:
        if stop():
            return plan
        if n in taken or os.path.splitext(n)[0].casefold() not in by_stem:
            continue
        try:
            movie = os.path.basename(live(os.path.join(folder, n), names) or "")
        except Exception:  # noqa: BLE001 — a photo that can't be read isn't a Live Photo
            movie = ""
        if movie and movie in videos and movie not in taken:
            follows.setdefault(n, []).append((movie, os.path.splitext(movie)[1], "live"))
            taken.add(movie)
    # Sidecars: "IMG_1.AAE" / "IMG_1.xmp" by stem, "IMG_1.jpg.xmp" by whole name. A stem shared by a photo and a
    # video goes with the photo.
    leaders = {}
    for n in videos + photos:
        if n not in taken:
            leaders[os.path.splitext(n)[0].casefold()] = n
            leaders[n.casefold()] = n
    for n in names:
        if ext_of(n) in SIDECAR_EXTS:
            stem = os.path.splitext(n)[0]
            leader = leaders.get(stem.casefold())
            if leader is not None:
                whole = leader.casefold() == stem.casefold()            # "name.jpg.xmp": the photo's whole name + .xmp
                follows.setdefault(leader, []).append(
                    (n, (os.path.splitext(leader)[1] if whole else "") + n[len(stem):], "sidecar"))
                taken.add(n)

    numbered = [n for n in photos + videos if n not in taken]
    info: dict[str, Facts] = {}
    for i, n in enumerate(numbered):
        if stop():
            return plan
        try:
            info[n] = read(os.path.join(folder, n))
        except OSError:
            continue                                        # gone since the folder was listed
        progress(i + 1, len(numbered))

    exfat = spare_folders.on_exfat(folder)
    targets: dict[str, str] = {}                            # old name → new name

    def number(kind_names: list[str], prefix: str, kind: str) -> int:
        groups: dict[str, list[str]] = {}
        for n in kind_names:
            if n in taken or n not in info:
                continue
            stem, ext = os.path.splitext(n)
            key, k = stem.casefold(), 2
            # Two of one name and one extension (capitals apart, on a drive that tells them apart) can't share a number.
            while any(os.path.splitext(m)[1].casefold() == ext.casefold() for m in groups.get(key, [])):
                key, k = f"{stem.casefold()}\0{k}", k + 1
            groups.setdefault(key, []).append(n)
        def taken_at(group: list[str]) -> float:
            # The date inside any of them (a JPEG's, when its RAW can't be read) before a file's own date.
            dated = [info[m].when for m in group if info[m].has_capture]
            return min(dated) if dated else min(info[m].when for m in group)
        order = sorted(groups.values(), key=lambda g: (taken_at(g), natural_key(os.path.splitext(g[0])[0]), g[0].casefold()))
        digits = max(CAMERA_DIGITS, len(str(len(order))))
        for i, group in enumerate(order, 1):
            stem = f"{prefix}{str(i).zfill(digits)}"
            when = taken_at(group)
            for n in sorted(group, key=lambda m: (os.path.splitext(m)[1].casefold(), m)):
                targets[n] = stem + os.path.splitext(n)[1]
                plan.rows.append(CameraRow(os.path.join(folder, n), targets[n], kind, info[n].when, info[n].has_capture))
                for follower, rest, what in follows.get(n, []):
                    targets[follower] = clean_name(stem + rest, exfat)
                    plan.rows.append(CameraRow(os.path.join(folder, follower), targets[follower], what, when,
                                               info[n].has_capture))
        return len(order)

    plan.photos = number(photos, CAMERA_PHOTO, "photo")
    plan.videos = number(videos, CAMERA_VIDEO, "video")
    plan.no_capture = sum(1 for r in plan.rows if r.kind in ("photo", "video") and not r.has_capture)

    # Nothing may land on a name held by something that isn't being renamed, or on another new name.
    sources = {_key(n) for n in targets}
    listing = {_key(n) for n in every}
    seen: dict[str, str] = {}
    clashes = 0
    for old, new in targets.items():
        k = _key(new)
        if k in seen and seen[k] != old:
            clashes += 1
        seen[k] = old
        if k not in sources and k in listing:
            clashes += 1
    if clashes:
        plan.problems.append(f"{clashes:,} of the new names {'is' if clashes == 1 else 'are'} taken by other files in "
                             "the folder that aren't photos or videos — move or rename those first.")
        return plan
    for row in plan.rows:
        target = os.path.join(folder, row.new)
        if unicodedata.normalize("NFC", target) != unicodedata.normalize("NFC", row.path):
            plan.renames.append(Rename(row.path, target, False, target))
    return plan


def _units(plan: list[Rename]) -> list[tuple[str, list[Rename]]]:
    """The batch as runs that can each be made one rename at a time: ("path", [renames in an order in which
    every new name is free when its turn comes]) or ("ring", [renames whose names go round in a circle — the
    last one's new name is the first one's old one]). Each new name is at most one item's old name, so the
    batch is nothing but such paths and rings. (A loop, not recursion: a path can be thousands long.)"""
    waiting = {_key(r.old): r for r in plan}
    units: list[tuple[str, list[Rename]]] = []
    for first in plan:
        if _key(first.old) not in waiting:
            continue
        run, seen, r, ring = [], set(), first, False
        while True:
            key = _key(r.old)
            run.append(r)
            seen.add(key)
            want = _key(r.new)
            holder = waiting.get(want)
            if holder is None or want == key:              # its new name is free (or is its own, re-capitalised)
                break
            if want in seen:                               # …is held by one of this run: a ring
                ring = True
                if holder is not run[0]:                   # (two items after one name: only the ring itself is one)
                    at = run.index(holder)
                    units.append(("path", run[:at][::-1]))  # those leading into it wait their turn — and will be told no
                    for x in run[:at]:
                        waiting.pop(_key(x.old), None)
                    run = run[at:]
                break
            r = holder
        for x in run:
            waiting.pop(_key(x.old), None)
        units.append(("ring", run) if ring else ("path", run[::-1]))
    return units


def apply_bulk(plan: list[Rename], tags=None, progress=lambda done, total: None, stop=lambda: False) -> Result:
    """Makes a batch of renames whose names may be each other's ("2.jpg" becomes "1.jpg" while "3.jpg" becomes
    "2.jpg"; or two that trade places). When no new name is another item's old one, it's `apply`. Otherwise the
    renames are made in an order in which each new name is free when its turn comes — one rename, and one line
    in the journal, per item. Only names that go round in a circle (a swap) need a passing name
    ("renaming-<id>-<n>.ext") for one of them; if anything in such a circle can't be renamed, the whole circle is
    put back as it was, so nothing is left under a passing name. An item whose new name is still held (something
    before it failed, or the run was stopped) keeps the name it had. Stop is heeded between renames, never in
    the middle of a circle."""
    old_names = {_key(r.old) for r in plan}
    if not any(_key(r.new) in old_names and _key(r.new) != _key(r.old) for r in plan):
        return apply(plan, tags, progress, stop)
    token = uuid.uuid4().hex[:8]
    steps: list[Rename] = []                   # every rename made, in the order made — what tags and the journal follow
    done: list[Rename] = []
    failed: list[tuple[Rename, str]] = []
    total, count = len(plan), 0
    HELD = "its new name is in use — left as it was"

    def tick() -> None:
        nonlocal count
        count += 1
        if count % 50 == 0:
            progress(count, total)

    def one(r: Rename) -> str:
        """"" when renamed, else why not."""
        try:
            _rename(r.old, r.new)
            return ""
        except FileExistsError:
            return HELD
        except OSError as e:
            return e.strerror or str(e)

    stopped = False
    for n, (kind, run) in enumerate(_units(plan)):
        if kind == "path":
            for r in run:
                stopped = stopped or stop()
                if stopped:
                    break                      # the rest keep their names; nothing is half-done
                why = one(r)
                if why:
                    failed.append((r, why))
                else:
                    steps.append(Rename(r.old, r.new, r.is_dir, r.new))
                    done.append(r)
                tick()
            continue
        stopped = stopped or stop()
        if stopped:
            continue
        # A ring: the last item steps aside, the others move up one by one into the name just left, and the
        # last takes the first one's old name. Anything going wrong → everything back, in reverse.
        last = run[-1]
        passing = os.path.join(os.path.dirname(last.old),
                               f"renaming-{token}-{n}{os.path.splitext(last.old)[1] if not last.is_dir else ''}")
        try:
            os.rename(last.old, passing)
        except OSError as e:
            failed.extend((r, e.strerror or str(e)) if r is last else (r, HELD) for r in run)
            continue
        moved: list[Rename] = []
        why = ""
        for r in run[-2::-1]:                  # the one before the last first: its new name is the one just left
            why = one(r)
            if why:
                break
            moved.append(r)
        if not why:
            try:
                if os.path.lexists(last.new):
                    raise FileExistsError(17, "its new name is still in use", last.new)
                os.rename(passing, last.new)
            except OSError as e:
                why = e.strerror or str(e)
        if not why:
            steps.append(Rename(last.old, passing, last.is_dir, passing))
            steps.extend(Rename(r.old, r.new, r.is_dir, r.new) for r in moved)
            steps.append(Rename(passing, last.new, last.is_dir, last.new))
            done.extend(run)
        else:
            stuck = ""
            for r in moved[::-1]:              # back the way they came: each old name is free again in this order
                try:
                    os.rename(r.new, r.old)
                except OSError as e:
                    stuck = stuck or f"“{os.path.basename(r.old)}” is now “{os.path.basename(r.new)}” ({e.strerror or e})"
            try:
                if os.path.lexists(last.old):
                    raise FileExistsError(17, "its old name is in use", last.old)
                os.rename(passing, last.old)
            except OSError as e:
                stuck = stuck or f"“{os.path.basename(last.old)}” is now “{os.path.basename(passing)}” ({e.strerror or e})"
            for r in run:
                failed.append((r, f"{stuck} — rename it by hand" if stuck else
                               f"couldn't be renamed ({why}) — left as it was" if r not in moved and r is not last
                               else "left as it was (another name in the same swap couldn't be changed)"))
        for _ in run:
            tick()
    progress(total, total)
    if steps:
        if tags is not None:
            try:
                tags.renamed([(x.old, x.new) for x in steps])
            except OSError:
                pass
        _item_choices([(x.old, x.new) for x in steps])
        _folder_choices([(x.old, x.new) for x in steps if x.is_dir])
        note_renames(steps)
    return Result(done, failed, [])


# ----------------------------------------------------------------------------- a copy beside the original

def duplicate_name(path: str) -> str:
    """"name copy.ext", then "name copy 2.ext"… — Finder's names for a duplicate."""
    folder, name = os.path.split(os.path.abspath(path))
    stem, ext = os.path.splitext(name) if not os.path.isdir(path) else (name, "")
    out = os.path.join(folder, f"{stem} copy{ext}")
    n = 2
    while os.path.lexists(out):
        out = os.path.join(folder, f"{stem} copy {n}{ext}")
        n += 1
    return out


def duplicate(path: str) -> str:
    """A copy of the file beside it (its dates and attributes too). Written under a temporary name and renamed
    once whole — straight in on exFAT (CLAUDE.md #12). Returns the copy's path. Files only."""
    import shutil
    if not os.path.isfile(path) or os.path.islink(path):
        raise OSError("only files can be duplicated")
    out = duplicate_name(path)
    st = os.stat(path)
    if spare_folders.on_exfat(os.path.dirname(out)):
        shutil.copyfile(path, out)
        target = out
    else:
        target = os.path.join(os.path.dirname(out), f".{os.path.basename(out)}.copying")
        try:
            shutil.copyfile(path, target)
            with open(target, "rb+") as f:
                os.fsync(f.fileno())
        except BaseException:
            if os.path.exists(target):
                os.remove(target)
            raise
    try:
        import shared_tags
        for name in shared_tags.xattr_names(path):
            if name in ("com.apple.quarantine", "com.photobrowser.tags"):     # the tags go through the tag store
                continue
            value = shared_tags.xattr_get(path, name)
            if value is not None:
                try:
                    shared_tags.xattr_set(target, name, value)
                except OSError:
                    pass
    except ImportError:
        pass
    if target != out:
        os.replace(target, out)
    os.utime(out, ns=(st.st_atime_ns, st.st_mtime_ns))
    return out


# ----------------------------------------------------------------------------- the journal

def drive_base(path: str) -> str | None:
    """The folder above `path` holding the app's metadata folder — the root the iPhone app browses."""
    p = os.path.abspath(path)
    for _ in range(40):
        if os.path.isdir(os.path.join(p, METADATA)):
            return p
        parent = os.path.dirname(p)
        if parent == p:
            return None
        p = parent
    return None


def _when(entry: dict) -> float:
    try:
        return float(entry.get("at") or 0)
    except (TypeError, ValueError):                # a journal someone edited: an entry with no usable date is old
        return 0.0


def note_renames(done: list[Rename]) -> int:
    """Adds the renames to their drive's journal (module notes). Items on a drive the app has never opened
    (no metadata folder) have nothing to note. Returns how many were noted."""
    by_base: dict[str, list[dict]] = {}
    now = round(time.time(), 3)
    nfc = lambda s: unicodedata.normalize("NFC", s)                      # noqa: E731 — the app's keys are NFC
    for r in done:
        base = drive_base(os.path.dirname(r.final or r.new))
        if base is None:
            continue
        old_rel, new_rel = os.path.relpath(r.old, base), os.path.relpath(r.final or r.new, base)
        if old_rel.startswith("..") or new_rel.startswith("..") or old_rel == new_rel:
            continue
        by_base.setdefault(base, []).append({"id": uuid.uuid4().hex, "from": nfc(old_rel), "to": nfc(new_rel),
                                             "dir": bool(r.is_dir), "at": now})
    noted = 0
    for base, entries in by_base.items():
        file = Path(base) / METADATA / JOURNAL
        doc: dict = {}
        try:
            doc = json.loads(file.read_bytes().decode("utf-8"))
        except (OSError, ValueError):
            doc = {}
        old = doc.get("renames") if isinstance(doc, dict) and doc.get("format") == FORMAT else []
        floor = now - KEEP_DAYS * 86400
        kept = [e for e in (old if isinstance(old, list) else []) if isinstance(e, dict) and _when(e) >= floor]
        # Old entries make room; this batch is never cut — half a batch would send tags to the wrong names.
        room = max(0, KEEP - len(entries))
        out = {"format": FORMAT, "version": 1, "by": app_identity.APP_NAME, "updated": now,
               "renames": (kept[-room:] if room else []) + entries}
        data = json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        try:
            if spare_folders.on_exfat(str(file.parent)):
                with open(file, "wb") as f:              # exFAT: in place — no rename, no fsync (CLAUDE.md #12)
                    f.write(data)
            else:
                tmp = file.parent / f".{JOURNAL}.saving"
                with open(tmp, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, file)
            noted += len(entries)
        except OSError:
            pass                                         # best effort: the tags have followed either way
    return noted


# ----------------------------------------------------------------------------- doing it

def _rename(old: str, new: str) -> None:
    """os.rename that never lands on another item (a name that differs only in capitals from the item itself
    is the item — a two-step rename gets there on a drive that ignores case)."""
    if os.path.lexists(new):
        try:
            same = os.path.samefile(old, new)
        except OSError:
            same = False
        if not same:
            raise FileExistsError(f"“{os.path.basename(new)}” is already there")
        tmp = os.path.join(os.path.dirname(old), f".renaming-{uuid.uuid4().hex[:8]}")
        os.rename(old, tmp)
        os.rename(tmp, new)
        return
    os.rename(old, new)


def apply(plan: list[Rename], tags=None, progress=lambda done, total: None, stop=lambda: False,
          skipped: list[tuple[str, str]] | None = None) -> Result:
    """Makes the renames in order, then carries the tags/labels (`tags`: the TagStore) and notes the journal
    for what was actually renamed. A rename that fails is reported and the rest go on."""
    done: list[Rename] = []
    failed: list[tuple[Rename, str]] = []
    for i, r in enumerate(plan):
        if stop():
            break
        try:
            _rename(r.old, r.new)
            done.append(r)
        except OSError as e:
            failed.append((r, e.strerror or str(e)))
        if i % 50 == 0:
            progress(i + 1, len(plan))
    progress(len(plan), len(plan))
    if done:
        if failed:                     # a folder that didn't get renamed: what's under it ends up under its old name
            fix_finals(done, failed)
        if tags is not None:
            try:
                tags.renamed([(r.old, r.new) for r in done])
            except OSError:
                pass
        _item_choices([(r.old, r.new) for r in done])
        _hidden_marks([(r.old, r.new) for r in done if not r.is_dir])
        _folder_choices([(r.old, r.new) for r in done if r.is_dir])
        note_renames(done)
    return Result(done, failed, skipped or [])


def _item_choices(pairs: list[tuple[str, str]]) -> None:
    """A renamed video keeps the cover chosen for it — and so does every video in a renamed folder
    (item_covers.py)."""
    if not pairs:
        return
    try:
        import item_covers
        item_covers.default().renamed(pairs)
    except Exception:  # noqa: BLE001 — best effort: a cover lost is chosen again
        pass


def _hidden_marks(pairs: list[tuple[str, str]]) -> None:
    """A renamed file hidden from the app stays hidden (hidden_items.py — a folder's mark moves with
    `_folder_choices`, its option file being the same)."""
    if not pairs:
        return
    try:
        import folder_options
        import hidden_items
        folder_options.default().renamed(pairs)
        hidden_items.set_hidden([], True)              # (forgets what was read)
    except Exception:  # noqa: BLE001 — best effort: an item shown again is hidden again with a click
        pass


def _folder_choices(pairs: list[tuple[str, str]]) -> None:
    """A renamed folder keeps its own choices (Videos at the Top — folder_options.py) and its cover
    (folder_covers.py)."""
    if not pairs:
        return
    try:
        import folder_options
        folder_options.default().renamed(pairs)
    except Exception:  # noqa: BLE001 — best effort: a choice lost is set again with a click
        pass
    try:
        import birthdays
        birthdays.default().renamed(pairs)
    except Exception:  # noqa: BLE001 — best effort: a birthday lost is set again
        pass
    try:
        import folder_covers
        folder_covers.default().renamed(pairs)
    except Exception:  # noqa: BLE001 — best effort: a cover lost is chosen again
        pass
    try:
        import folder_info
        folder_info.default().renamed(pairs)
    except Exception:  # noqa: BLE001 — best effort: the links are filled in again from the downloads
        pass
    try:
        import simpcity_threads
        simpcity_threads.default().renamed(pairs)
    except Exception:  # noqa: BLE001 — best effort: a thread's address is read again from the folder's record
        pass


def fix_finals(done: list[Rename], failed: list[tuple[Rename, str]]) -> None:
    for bad, _why in failed:
        if not bad.is_dir:
            continue
        want = (bad.final or bad.new).rstrip("/") + "/"
        got = os.path.join(os.path.dirname(bad.final or bad.new), os.path.basename(bad.old)).rstrip("/") + "/"
        for r in done:
            if (r.final or r.new).startswith(want):
                r.final = got + (r.final or r.new)[len(want):]


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser(description="Take the spaces off the start of every name under a folder.")
    ap.add_argument("folder")
    ap.add_argument("--apply", action="store_true", help="rename (default: only list what would change)")
    ap.add_argument("--top", action="store_true", help="this folder's own items only, not its subfolders'")
    a = ap.parse_args()
    plan, skipped = leading_space_plan(a.folder, recursive=not a.top)
    for r in plan:
        print(f"{'folder' if r.is_dir else 'file  '}  {r.old!r}  →  {os.path.basename(r.new)!r}")
    for path, why in skipped:
        print(f"left    {path!r}: {why}")
    if not plan:
        print("No names here start with a space.")
        return
    if not a.apply:
        print(f"\n{len(plan):,} name(s) would change. Run again with --apply to rename.")
        return
    try:
        import shared_tags
        store = shared_tags.default_store()
    except Exception:  # noqa: BLE001
        store = None
    res = apply(plan, store)
    print(f"\nRenamed {len(res.done):,}" + (f", {len(res.failed):,} couldn't be" if res.failed else "") + ".")
    for r, why in res.failed:
        print(f"  {r.old!r}: {why}")


if __name__ == "__main__":
    main()
