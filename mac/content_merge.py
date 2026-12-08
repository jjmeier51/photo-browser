"""Smart Merge — folders on the drive that hold the same photos and videos, gathered into one of them.

The same set often ends up in several places: a download made twice ("Kim K" and "Kim Kardashian"), a folder
copied before a reorganise ("Trip" and "Trip copy"), an AirDrop that landed beside the original. `scan` walks the
drive, finds files that are the same in more than one folder, groups folders that share enough of them, and
recommends which of each group should keep everything (`recommend`). The person can change that — another folder
of the group, any folder on the drive, or leave a folder out — before anything happens.

**What a merge does** (`plan`, then the window and `photo_browser.Pane.content_merge`):
- a source folder's own photos and videos that the destination doesn't have are **moved** into it — renamed only
  when the name is taken there ("IMG_1 2.jpg"), a Live Photo's still and movie kept on one name; tags, labels,
  covers and the iPhone's journal follow through `rename_tools.apply`;
- a copy the destination already has is **the same file twice**: its tags and labels pass to the copy that stays,
  and it goes to the Trash — but only after both are read whole and found byte for byte the same
  (`verify`, SHA-256); a pair that isn't is moved in instead, under a free name;
- a source folder left with nothing in it goes to the Trash as a folder (so Undo puts it back whole);
  one that still holds subfolders or other files stays where it is.

Nothing is deleted outright: everything removed goes to the Trash, every removal is listed with its reason before
the person agrees (`Plan.removals`), and Undo puts the moves and the Trash back. Subfolders are never moved — only
a folder's own files; a nested duplicate shows up as its own group.

**How files are told the same**: size first (no reading), then — only for sizes found in more than one folder —
the first and last 64 KB (`duplicates.quick_signature`); a full read before anything goes to the Trash. Folders
are grouped when they share at least `MIN_SHARED` files and those are at least `MIN_SHARE` of the smaller
folder's (or `MANY` files outright). Safe on a worker thread; nothing here touches Qt."""

from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass, field
from typing import Callable

import duplicates

MIN_SIZE = 4 * 1024                      # smaller files (icons, thumbnails) are left out of the matching
MIN_SHARED = 3                           # files two folders must share to be called the same content…
MIN_SHARE = 0.3                          # …and that part of the smaller folder's photos and videos
MANY = 100                               # …or this many outright, whatever the share
COMMON = 25                              # a file in more folders than this (a logo, a watermark) isn't evidence
SKIP_DIRS = {"recently deleted", "duplicate pngs", ".live photo originals", "videoeditor"}
JUNK = {".ds_store", "thumbs.db", "desktop.ini", "icon\r"}
# The downloaders' records: a folder that has one is where that downloader puts things — the natural home.
RECORDS = (".instagram.json", ".facebook.json", ".tiktok.json", ".simpcity.json", ".threads.json", ".fanfix.json",
           ".depop.json", ".wearehairy.json", ".taylorpictures.json", ".nebraska-volleyball.json", "gallery.json",
           "pornstar.json")
_COPYISH = re.compile(r"(\bcopy\b|\bbackup\b|\bold\b|\bduplicate|\buntitled\b|\bnew folder\b|\bdownloads?\b|\btemp\b"
                      r"|\(\d+\)\s*$|\s\d{1,2}\s*$)", re.I)


@dataclass
class Folder:
    path: str
    files: list[str] = field(default_factory=list)       # its own photos and videos
    records: list[str] = field(default_factory=list)     # downloaders' records in it
    rest: int = 0                                         # anything else in it: subfolders, other files
    size: int = 0                                         # its photos' and videos' bytes


@dataclass
class Group:
    folders: list[Folder]
    shared: int                                           # files found in more than one of them
    into: str = ""                                        # where everything goes (recommended, then the person's)
    why: str = ""                                         # why that one
    left_out: set[str] = field(default_factory=set)       # folders the person took out of the merge
    chosen: bool = False                                  # merge this group — the person ticks it (or Select All)
    merged: str = ""                                      # said once it has been merged ("Merged into …")

    def paths(self) -> list[str]:
        return [f.path for f in self.folders]

    def taking_part(self) -> list[Folder]:
        return [f for f in self.folders if f.path not in self.left_out]


@dataclass
class Plan:
    into: str
    moves: list[tuple[str, str]] = field(default_factory=list)      # (file, where it goes)
    same: list[tuple[str, str]] = field(default_factory=list)       # (copy that goes, the copy that stays)
    emptied: list[str] = field(default_factory=list)                # folders left with nothing: to the Trash
    staying: list[str] = field(default_factory=list)                # source folders that keep something
    trash_same: bool = True                                         # the person's choice: copies to the Trash

    def to_check(self) -> list[tuple[str, str]]:
        """The (copy, kept) pairs to read whole before any copy goes — a kept file that is itself being moved in
        (not there yet) is compared where it is now."""
        if not self.trash_same:
            return []
        src_of = {dst: src for src, dst in self.moves}
        return [(a, src_of.get(b, b)) for a, b in self.same]

    def removals(self) -> list[tuple[str, str]]:
        """Everything this plan puts in the Trash, with the reason — said to the person before they agree.
        A copy inside a folder that's going anyway goes with the folder (listed under it)."""
        out: list[tuple[str, str]] = []
        gone = [d.rstrip(os.sep) + os.sep for d in self.emptied]
        if self.trash_same:
            for src, kept in self.same:
                if not any(src.startswith(g) for g in gone):
                    out.append((src, f"the same file as “{_short(kept, self.into)}”, which stays"))
        for d in self.emptied:
            inside = sum(1 for src, _k in self.same if src.startswith(d.rstrip(os.sep) + os.sep))
            out.append((d, "empty once merged" + (f" — it holds {inside:,} cop{'y' if inside == 1 else 'ies'} of "
                                                  "files the destination already has" if inside else "")))
        return out


@dataclass
class Found:
    groups: list[Group]
    keys: dict[str, tuple]                                # file → (size, signature) — what "the same" goes by
    folders_read: int = 0
    files_read: int = 0
    stopped: bool = False


def _short(path: str, base: str) -> str:
    folder = os.path.basename(os.path.dirname(path))
    return f"{folder}/{os.path.basename(path)}" if folder else os.path.basename(path)


def _wanted_dir(name: str) -> bool:
    low = name.lower()
    return not (name.startswith(".") or low in SKIP_DIRS or low.endswith((".app", ".photoslibrary", ".fcpbundle")))


def read_folder(path: str) -> Folder:
    """One folder's own photos and videos, its records, and how much else it holds."""
    f = Folder(path)
    try:
        entries = list(os.scandir(path))
    except OSError:
        return f
    for e in entries:
        name = e.name
        low = name.lower()
        try:
            is_dir = e.is_dir(follow_symlinks=False)
        except OSError:
            continue
        if is_dir:
            f.rest += 1
            continue
        if low in RECORDS:
            f.records.append(name)
            continue
        if low in JUNK or name.startswith("._"):
            continue
        if not name.startswith(".") and duplicates.kind_of(name) != "other":
            f.files.append(e.path)
            try:
                f.size += e.stat(follow_symlinks=False).st_size
            except OSError:
                pass
        else:
            f.rest += 1
    f.files.sort(key=lambda p: duplicates._natural(os.path.basename(p)))      # noqa: SLF001
    return f


def scan(root: str, stop: threading.Event | None = None,
         progress: Callable[[str, int, int], None] = lambda what, done, total: None) -> Found:
    """The drive (or a folder) walked once; the groups of folders that hold the same content, each with a
    recommended destination."""
    folders: dict[str, Folder] = {}
    sizes: dict[str, int] = {}
    walked = 0
    for top, dirs, _files in os.walk(root):
        if stop is not None and stop.is_set():
            return Found([], {}, walked, len(sizes), True)
        dirs[:] = sorted(d for d in dirs if _wanted_dir(d))
        f = read_folder(top)
        walked += 1
        if walked % 200 == 0:
            progress("Reading folders…", walked, 0)
        if not f.files:
            continue
        folders[top] = f
        for p in f.files:
            try:
                sizes[p] = os.stat(p).st_size
            except OSError:
                pass
    # Sizes found in more than one folder are the only ones worth reading.
    by_size: dict[int, set[str]] = {}
    for p, n in sizes.items():
        if n >= MIN_SIZE:
            by_size.setdefault(n, set()).add(os.path.dirname(p))
    worth = [p for p, n in sizes.items() if n >= MIN_SIZE and len(by_size.get(n, ())) > 1]
    keys: dict[str, tuple] = {}
    for i, p in enumerate(worth):
        if stop is not None and stop.is_set():
            return Found([], keys, walked, len(sizes), True)
        sig = duplicates.quick_signature(p)
        if sig is not None:
            keys[p] = (sizes[p], sig)
        if i % 100 == 0:
            progress("Comparing files…", i, len(worth))
    groups = _group(folders, keys)
    for g in groups:
        g.into, g.why = recommend(g, keys)
    groups.sort(key=lambda g: (-g.shared, g.folders[0].path.lower()))
    return Found(groups, keys, walked, len(sizes))


def _group(folders: dict[str, Folder], keys: dict[str, tuple]) -> list[Group]:
    where: dict[tuple, set[str]] = {}
    for p, k in keys.items():
        where.setdefault(k, set()).add(os.path.dirname(p))
    pairs: dict[tuple[str, str], int] = {}
    for dirs in where.values():
        if not 1 < len(dirs) <= COMMON:
            continue
        ds = sorted(dirs)
        for i, a in enumerate(ds):
            for b in ds[i + 1:]:
                pairs[(a, b)] = pairs.get((a, b), 0) + 1
    parent: dict[str, str] = {}

    def root_of(x: str) -> str:
        while parent.get(x, x) != x:
            parent[x] = parent.get(parent[x], parent[x])
            x = parent[x]
        return x
    for (a, b), n in pairs.items():
        smaller = min(len(folders[a].files), len(folders[b].files)) or 1
        if n >= MIN_SHARED and (n >= MIN_SHARE * smaller or n >= MANY):
            parent.setdefault(a, a)
            parent.setdefault(b, b)
            ra, rb = root_of(a), root_of(b)
            if ra != rb:
                parent[rb] = ra
    members: dict[str, list[str]] = {}
    for d in parent:
        members.setdefault(root_of(d), []).append(d)
    out = []
    for ds in members.values():
        if len(ds) < 2:
            continue
        inside = set(ds)
        counted: dict[tuple, set[str]] = {}
        for d in ds:
            for p in folders[d].files:
                k = keys.get(p)
                if k is not None:
                    counted.setdefault(k, set()).add(d)
        shared = sum(1 for dirs in counted.values() if len(dirs & inside) > 1)
        out.append(Group(sorted((folders[d] for d in ds), key=lambda f: f.path.lower()), shared))
    return out


def recommend(group: Group, keys: dict[str, tuple]) -> tuple[str, str]:
    """The folder that should keep everything, and why: one a downloader keeps its record in (it puts new
    downloads there), else the one with the most, preferring a name that isn't a copy's and a place nearer the top."""
    def score(f: Folder) -> tuple:
        name = os.path.basename(f.path.rstrip(os.sep))
        return (bool(f.records), not _COPYISH.search(name), len(f.files), -f.path.count(os.sep), -len(name))
    best = max(group.taking_part() or group.folders, key=score)
    name = os.path.basename(best.path.rstrip(os.sep))
    if best.records:
        why = f"a downloader keeps its record there ({best.records[0]}), so new downloads arrive there"
    else:
        most = max(len(f.files) for f in group.folders)
        why = ("it has the most" if len(best.files) == most else "its name isn't a copy's") + \
              f" ({len(best.files):,} photos and videos)"
        if len(best.files) == most and not _COPYISH.search(name) and any(
                _COPYISH.search(os.path.basename(f.path)) for f in group.folders if f is not best):
            why += " and its name isn't a copy's"
    return best.path, why


def copyish(name: str) -> bool:
    return bool(_COPYISH.search(name))


def _free_stem(folder: str, stem: str, exts: list[str], taken: set[str]) -> str:
    """A name in `folder` free for every one of `exts` — "IMG_1", else "IMG_1 2", "IMG_1 3"…"""
    def free(s: str) -> bool:
        return all((s + e).casefold() not in taken and not os.path.lexists(os.path.join(folder, s + e)) for e in exts)
    if free(stem):
        return stem
    n = 2
    while not free(f"{stem} {n}"):
        n += 1
    return f"{stem} {n}"


def key_of(path: str, keys: dict[str, tuple]) -> tuple | None:
    """What "the same" goes by for a file: the scan's (size, signature), else read now (a folder chosen from
    outside the group)."""
    k = keys.get(path)
    if k is not None:
        return k
    try:
        n = os.stat(path).st_size
    except OSError:
        return None
    if n < MIN_SIZE:
        return None
    sig = duplicates.quick_signature(path)
    if sig is None:
        return None
    keys[path] = (n, sig)
    return keys[path]


def plan(group: Group, keys: dict[str, tuple], trash_same: bool = True) -> Plan:
    """What merging the group into `group.into` would do — nothing done yet."""
    into = group.into
    p = Plan(into, trash_same=trash_same)
    dest = read_folder(into) if os.path.isdir(into) else Folder(into)
    sizes_wanted = set()
    for f in group.taking_part():
        if f.path == into:
            continue
        for path in f.files:
            k = keys.get(path)
            if k is not None:
                sizes_wanted.add(k[0])
    have: dict[tuple, str] = {}
    for path in dest.files:
        k = keys.get(path)
        if k is None:
            try:
                if os.stat(path).st_size in sizes_wanted:
                    k = key_of(path, keys)
            except OSError:
                k = None
        if k is not None:
            have.setdefault(k, path)
    taken = {os.path.basename(x).casefold() for x in dest.files}
    try:
        taken |= {n.casefold() for n in os.listdir(into)}
    except OSError:
        pass
    for f in group.taking_part():
        if f.path == into:
            continue
        # A Live Photo's still and movie share a name: they're placed under one name together.
        by_stem: dict[str, list[str]] = {}
        for path in f.files:
            by_stem.setdefault(os.path.splitext(os.path.basename(path))[0], []).append(path)
        moved_all = True
        for stem, paths in by_stem.items():
            going = []
            for path in paths:
                k = keys.get(path)
                if k is not None and k in have:
                    p.same.append((path, have[k]))
                else:
                    going.append(path)
            if not going:
                continue
            exts = [os.path.splitext(x)[1] for x in going]
            new_stem = _free_stem(into, stem, exts, taken)
            for path, ext in zip(going, exts):
                dst = os.path.join(into, new_stem + ext)
                taken.add((new_stem + ext).casefold())
                p.moves.append((path, dst))
                k = keys.get(path)
                if k is not None:
                    have.setdefault(k, dst)          # a later copy of it in another source is "the same" as this
        if not trash_same and any(src.startswith(f.path.rstrip(os.sep) + os.sep) for src, _k in p.same):
            moved_all = False
        if moved_all and f.rest == 0 and not f.records and not into.startswith(f.path.rstrip(os.sep) + os.sep):
            p.emptied.append(f.path)
        else:
            p.staying.append(f.path)
    return p


@dataclass
class Checked:
    """`verify`'s answer: copies confirmed byte for byte the same, and ones that weren't (moved in instead)."""
    same: list[tuple[str, str]]
    differ: list[tuple[str, str]]


def verify(pairs: list[tuple[str, str]], stop: threading.Event | None = None,
           progress: Callable[[int, int], None] = lambda done, total: None) -> Checked:
    """Each (copy, kept) read whole: the same SHA-256, or it isn't sent to the Trash. A file kept in the plan
    as a move's destination (not there yet) is compared with the move's source."""
    same, differ = [], []
    cache: dict[str, str | None] = {}

    def h(path: str) -> str | None:
        if path not in cache:
            cache[path] = duplicates.content_hash(path, stop)
        return cache[path]
    for i, (a, b) in enumerate(pairs):
        if stop is not None and stop.is_set():
            differ += pairs[i:]
            break
        ha, hb = h(a), h(b)
        (same if ha is not None and ha == hb else differ).append((a, b))
        progress(i + 1, len(pairs))
    return Checked(same, differ)


def settle(p: Plan, checked: Checked) -> Plan:
    """The plan after `verify`: a copy that turned out not to be the same is moved in under a free name, and
    its folder isn't emptied any more."""
    if not checked.differ:
        return p
    taken = {os.path.basename(d).casefold() for _s, d in p.moves}
    try:
        taken |= {n.casefold() for n in os.listdir(p.into)}
    except OSError:
        pass
    bad = {a for a, _b in checked.differ}
    p.same = [(a, b) for a, b in p.same if a not in bad]
    for a, _b in checked.differ:
        stem, ext = os.path.splitext(os.path.basename(a))
        new = _free_stem(p.into, stem, [ext], taken)
        taken.add((new + ext).casefold())
        p.moves.append((a, os.path.join(p.into, new + ext)))
    return p
