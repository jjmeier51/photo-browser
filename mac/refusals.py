"""Not Her — a photo taken out of a person's folder and **remembered** as not that person.

A folder named for a person ("Harper Murray") holds the photos tagged as hers. When one of them isn't her, the
person removes it there — and that should be the end of it: the same photo must not come back as hers from a copy
in another folder, from Identify Players or Find Jersey Number looking at it again, or from the downloader
fetching it afresh. So the removal is remembered **by the picture itself**, not by where the file was:

- `picture_key(path)`: a SHA-256 of the *picture data* — a JPEG without its metadata segments (APPn, comments), a
  PNG's own image chunks, any other file whole. A copy is the same key wherever it is and whatever it's called,
  and so is a copy whose caption, date or tags were edited since.
- `picture_len(path)`: how many bytes that picture data is, found by stepping over the file's segments without
  reading them. It's what makes looking a photo up cheap: only a file whose length matches a remembered one is
  read through for its key.

**Who** a folder is for (`person_for`): the nearest folder above the photo whose name is a player's on the
Nebraska volleyball roster (her name as the roster or the site has it) — then the answer also binds Identify
Players and Find Jersey Number (`who` = "player:<slug>") — or else a folder whose name is a tag in use and reads
like a person's (two words or more: "Aunt May", never "Trip") ("tag:<tag>"). Her tags are every way the tag is
written: "harper", "Harper Murray".

**The record is on the drive** — `.Photo Browser Metadata/refusals.json`, by person: each picture's key, length,
the name it had and when. It is the person's word about their photos, like a tag; nothing of a face is in it.
Read with net_fetch.load_json, backed up before a write.

What "not her" does (photo_browser.Pane.not_her puts the steps together; this module has no Qt):
`Store.add` remembers; `copies` finds the same picture among the files that carry her tag; the caller takes the
tag off those and moves the folder's own copy to the Trash. `Store.refused(who, path)` is what Identify Players,
Find Jersey Number and the tagging commands ask. Tagging a remembered photo as her again by hand takes the
memory back (`Store.allow` — the later word wins).
"""
from __future__ import annotations

import hashlib
import json
import os
import struct
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import app_identity

METADATA = ".Photo Browser Metadata"
FILE_NAME = "refusals.json"
FORMAT = "photobrowser-refusals"
_JPEG = (".jpg", ".jpeg")


def fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).strip().lstrip("#").casefold()


# ----------------------------------------------------------------------------- the picture itself

def _jpeg_parts(f, size: int) -> list[tuple[int, int]] | None:
    """The stretches of a JPEG that are its picture: every segment but the metadata ones, then everything from
    the scan on. [(offset, length)], or None when it isn't laid out like a JPEG."""
    f.seek(0)
    if f.read(2) != b"\xff\xd8":
        return None
    parts, at = [], 2
    while at + 4 <= size:
        f.seek(at)
        head = f.read(4)
        if len(head) < 4 or head[0] != 0xFF:
            return None
        marker = head[1]
        if marker == 0xFF:                                  # padding
            at += 1
            continue
        if marker == 0xDA:                                  # the scan: the rest of the file is picture
            parts.append((at, size - at))
            return parts
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            at += 2
            continue
        length = struct.unpack(">H", head[2:4])[0]
        if length < 2:
            return None
        if not (0xE0 <= marker <= 0xEF or marker == 0xFE):  # APPn and comments are metadata: left out
            parts.append((at, 2 + length))
        at += 2 + length
    return None


def _png_parts(f, size: int) -> list[tuple[int, int]] | None:
    f.seek(0)
    if f.read(8) != b"\x89PNG\r\n\x1a\n":
        return None
    parts, at = [], 8
    while at + 12 <= size:
        f.seek(at)
        head = f.read(8)
        if len(head) < 8:
            return None
        length, kind = struct.unpack(">I", head[:4])[0], head[4:8]
        if kind in (b"IHDR", b"PLTE", b"tRNS", b"IDAT"):
            parts.append((at + 8, length))
        at += 12 + length
        if kind == b"IEND":
            return parts
    return None


def _parts(path: str, f, size: int) -> list[tuple[int, int]]:
    ext = os.path.splitext(path)[1].lower()
    try:
        got = _jpeg_parts(f, size) if ext in _JPEG else _png_parts(f, size) if ext == ".png" else None
    except (OSError, struct.error):
        got = None
    return got if got else [(0, size)]


_CACHE: dict[tuple[str, int, int], tuple[int, str | None]] = {}
_LOCK = threading.Lock()


def _stamp(path: str) -> tuple[str, int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return path, st.st_mtime_ns, st.st_size


def picture_len(path: str) -> int:
    """The length of the file's picture data in bytes (0: the file can't be read)."""
    stamp = _stamp(path)
    if stamp is None:
        return 0
    with _LOCK:
        if stamp in _CACHE:
            return _CACHE[stamp][0]
    try:
        with open(path, "rb") as f:
            n = sum(length for _at, length in _parts(path, f, stamp[2]))
    except OSError:
        return 0
    with _LOCK:
        if len(_CACHE) > 200_000:
            _CACHE.clear()
        _CACHE[stamp] = (n, None)
    return n


def picture_key(path: str) -> str | None:
    """The picture's identity (module notes). None when the file can't be read."""
    stamp = _stamp(path)
    if stamp is None:
        return None
    with _LOCK:
        got = _CACHE.get(stamp)
        if got is not None and got[1] is not None:
            return got[1]
    h, n = hashlib.sha256(), 0
    try:
        with open(path, "rb") as f:
            for at, length in _parts(path, f, stamp[2]):
                f.seek(at)
                left = length
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    h.update(chunk)
                    left -= len(chunk)
                    n += len(chunk)
    except OSError:
        return None
    key = h.hexdigest()
    with _LOCK:
        _CACHE[stamp] = (n, key)
    return key


# ----------------------------------------------------------------------------- whose folder

@dataclass(frozen=True)
class Person:
    label: str                                 # "Harper Murray"
    who: str                                   # "player:harper-murray" or "tag:harper murray" — the record's key
    tags: tuple[str, ...]                      # her tag, every way it's written — folded ("harper", "harper murray")
    folder: str                                # the folder named for her
    slug: str = ""                             # the roster's, when she's on it

    @property
    def first(self) -> str:
        """What she's called in a button: a player's first name; anyone else's name whole."""
        return self.label.split()[0] if self.slug and self.label.split() else self.label

    def has_tag(self, tag: str) -> bool:
        return fold(tag) in self.tags


_ROSTER = None


def _players() -> list:
    """Everyone on the rosters that ship with the app (none when they can't be read)."""
    global _ROSTER
    if _ROSTER is None:
        try:
            import players
            _ROSTER = players.Roster().everyone()
        except Exception:  # noqa: BLE001 — no roster: folders are matched by tag alone
            _ROSTER = []
    return _ROSTER


def player_named(name: str):
    want = fold(name)
    for p in _players():
        if want in {fold(n) for n in p.names()}:
            return p
    return None


def person_of(folder: str, tags_in_use: Iterable[str] = ()) -> Person | None:
    """The person `folder` itself is named for."""
    name = os.path.basename(os.path.normpath(folder))
    if not name or name.startswith("."):
        return None
    p = player_named(name)
    in_use = {fold(t) for t in tags_in_use}
    if p is not None:
        tags = {fold(p.tag("first")), fold(p.tag("full")), *(fold(n) for n in p.names()), fold(name)}
        return Person(p.name, f"player:{p.slug}", tuple(sorted(tags)), os.path.abspath(folder), p.slug)
    # Not on the roster: a folder counts as a person's only when its name is a tag in use *and* reads like a
    # name — two words or more. ("Trip", "Screenshots", "AI" are tags and folders too; offering "Not Trip" in
    # every folder under one was the first version's mistake.)
    if len(name.split()) >= 2 and fold(name) in in_use:
        return Person(name, f"tag:{fold(name)}", (fold(name),), os.path.abspath(folder))
    return None


def person_for(path: str, tags_in_use: Iterable[str] = (), base: str | None = None) -> Person | None:
    """The person whose folder `path` is in: the nearest folder above it (or `path` itself, a folder) named for
    one — not looking above the drive."""
    in_use = list(tags_in_use)
    base = base if base is not None else drive_base(path)
    p = os.path.abspath(path)
    p = p if os.path.isdir(p) else os.path.dirname(p)
    for _ in range(40):
        got = person_of(p, in_use)
        if got is not None:
            return got
        parent = os.path.dirname(p)
        if parent == p or (base and os.path.normpath(p) == os.path.normpath(base)):
            return None
        p = parent
    return None


# ----------------------------------------------------------------------------- the record

def drive_base(path: str) -> str | None:
    p = os.path.abspath(path)
    for _ in range(40):
        if os.path.isdir(os.path.join(p, METADATA)):
            return p
        parent = os.path.dirname(p)
        if parent == p:
            return None
        p = parent
    return None


@dataclass
class Entry:
    key: str
    length: int
    name: str = ""
    at: float = 0.0
    was: str = ""                              # the folder it was removed from, under the drive


@dataclass
class Store:
    """One drive's record (or, for files not on a drive with the app's folder, the Mac's own)."""
    file: Path
    base: str = ""
    doc: dict = field(default_factory=dict)
    _read: tuple[int, int] | None = None       # (mtime_ns, size) the file had when it was read
    _lens: dict[str, set[int]] = field(default_factory=dict)

    def _stat(self) -> tuple[int, int] | None:
        try:
            st = os.stat(self.file)
            return st.st_mtime_ns, st.st_size
        except OSError:
            return None

    def load(self, force: bool = False) -> "Store":
        now = self._stat()
        if not force and self.doc and now == self._read:
            return self
        import net_fetch
        doc, _how = net_fetch.load_json(self.file) if now is not None else (None, "")
        self.doc = doc if isinstance(doc, dict) and isinstance(doc.get("who"), dict) else {"who": {}}
        self._read = now
        self._lens = {}
        return self

    def _save(self) -> None:
        import net_fetch
        import spare_folders
        self.doc.update(format=FORMAT, version=1, updated=round(time.time(), 3), by=app_identity.APP_NAME)
        data = json.dumps(self.doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.file.parent.mkdir(parents=True, exist_ok=True)
        try:
            net_fetch.keep_backup(self.file)
        except OSError:
            pass
        if spare_folders.on_exfat(str(self.file.parent)):
            with open(self.file, "wb") as f:               # exFAT: in place — no rename, no fsync (CLAUDE.md #12)
                f.write(data)
        else:
            tmp = self.file.parent / f".{FILE_NAME}.saving"
            with open(tmp, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.file)
        self._read = self._stat()
        self._lens = {}

    # -- asking
    def whos(self) -> list[str]:
        return [w for w, rec in self.load().doc["who"].items() if rec.get("photos")]

    def entries(self, who: str) -> dict[str, dict]:
        rec = self.load().doc["who"].get(who)
        return rec.get("photos", {}) if isinstance(rec, dict) else {}

    def tags_refused(self) -> dict[str, list[str]]:
        """{who: her folded tags} for everyone with something remembered."""
        return {w: [fold(t) for t in self.doc["who"][w].get("tags", [])] for w in self.whos()}

    def refused(self, who: str, path: str) -> bool:
        """Whether the picture at `path` is remembered as not `who`. Cheap for a photo that isn't: only a file
        whose picture is as long as a remembered one is read through."""
        photos = self.entries(who)
        if not photos:
            return False
        lens = self._lens.get(who)
        if lens is None:
            lens = self._lens[who] = {int(e.get("len", 0)) for e in photos.values()}
        if picture_len(path) not in lens:
            return False
        return picture_key(path) in photos

    # -- telling
    def add(self, person: Person, found: Iterable[Entry]) -> int:
        self.load(force=True)                              # another Mac (or the last run) may have written since
        rec = self.doc["who"].setdefault(person.who, {})
        rec["label"], rec["tags"] = person.label, sorted(person.tags)
        photos = rec.setdefault("photos", {})
        n = 0
        for e in found:
            if e.key and e.key not in photos:
                n += 1
            if e.key:
                photos[e.key] = {"len": e.length, "name": e.name, "at": round(e.at or time.time(), 3), "from": e.was}
        self._save()
        return n

    def allow(self, who: str, keys: Iterable[str]) -> int:
        """Takes the memory back for these pictures."""
        self.load(force=True)
        photos = self.doc["who"].get(who, {}).get("photos", {})
        n = sum(1 for k in set(keys) if photos.pop(k, None) is not None)
        if n:
            self._save()
        return n


_STORES: dict[str, Store] = {}


def store_for(path: str) -> Store:
    base = drive_base(path)
    file = Path(base) / METADATA / FILE_NAME if base else Path(app_identity.support()) / FILE_NAME
    key = str(file)
    if key not in _STORES:
        _STORES[key] = Store(file, base or "")
    return _STORES[key]


def entry_of(path: str, base: str = "") -> Entry | None:
    key = picture_key(path)
    if key is None:
        return None
    was = os.path.relpath(os.path.dirname(os.path.abspath(path)), base) if base else os.path.dirname(path)
    return Entry(key, picture_len(path), os.path.basename(path), time.time(), unicodedata.normalize("NFC", was))


def copies(entries: Iterable[Entry], candidates: Iterable[str], but: Iterable[str] = ()) -> dict[str, str]:
    """{path: key} — the candidates that are one of these pictures (the same picture data), other than `but`."""
    want = {e.key: e.length for e in entries}
    lens = set(want.values())
    skip = {os.path.abspath(p) for p in but}
    out: dict[str, str] = {}
    for p in dict.fromkeys(candidates):
        if os.path.abspath(p) in skip or picture_len(p) not in lens:
            continue
        key = picture_key(p)
        if key in want:
            out[p] = key
    return out


def kept_out(paths: Iterable[str], tags: Iterable[str]) -> set[str]:
    """The paths among these that are remembered as *not* a person one of `tags` names — what a tag put on "a
    folder and the items inside" must leave alone (that is a statement about the folder, not about each photo
    in it). Empty, and nothing read, when nothing is remembered for those tags."""
    want = {fold(t) for t in tags}
    out: set[str] = set()
    try:
        by_store: dict[str, tuple[Store, list[str]]] = {}
        for p in paths:
            st = store_for(p)
            by_store.setdefault(str(st.file), (st, []))[1].append(p)
        for st, mine in by_store.values():
            whos = [who for who, theirs in st.tags_refused().items() if want & set(theirs)]
            if whos:
                out |= {p for p in mine if any(st.refused(who, p) for who in whos)}
    except Exception:  # noqa: BLE001 — a record that can't be read keeps nothing out
        pass
    return out


def refused(who: str, path: str) -> bool:
    """`Store.refused` for the drive `path` is on — never raises (a record that can't be read refuses nothing)."""
    try:
        return store_for(path).refused(who, path)
    except Exception:  # noqa: BLE001
        return False


def number_refuser(folder: str, number: str):
    """For Find Jersey Number: a function saying whether a photo is remembered as *not* the player who wore
    `number` in the photo's season — or None when nothing is remembered about anyone who ever wore it (the usual
    case: then no photo is looked at for this at all)."""
    try:
        import players
        roster = players.Roster()
        wore = {(year, f"player:{p.slug}") for year in roster.years() for p in roster.seasons[year]
                if p.number == str(number)}
        store = store_for(folder)
        known = set(store.whos())
    except Exception:  # noqa: BLE001
        return None
    whos = {who for _year, who in wore} & known
    if not whos:
        return None

    def refuses(path: str) -> bool:
        try:
            hit = [who for who in whos if store.refused(who, path)]
            return bool(hit) and any((players.taken_year(path), who) in wore for who in hit)
        except Exception:  # noqa: BLE001
            return False
    return refuses


# ----------------------------------------------------------------------------- the iPhone's copy of the names

SWIFT_FILE = "PhotoBrowser/RosterNames.swift"


def swift_roster() -> str:
    """`PhotoBrowser/RosterNames.swift` — the rosters' names for the iPhone app, which has Not Her too
    (Refusals.swift) and must give a player's folder the same `who` as this module does."""
    import players
    rows = "\n".join(f"        ({json.dumps(p.slug, ensure_ascii=False)}, {json.dumps(p.name, ensure_ascii=False)}, "
                     f"{json.dumps(p.known_as, ensure_ascii=False)})," for p in players.Roster().everyone())
    return f"""import Foundation

/// The names on the Nebraska volleyball rosters that ship with Photo Browser for Mac — what makes a folder
/// called "Harper Murray" a *player's* folder for Not Her (`Refusals.swift`), with the same key
/// ("player:harper-murray") on both apps, so what one remembers the other knows.
///
/// **Generated by `python3 mac/refusals.py --swift` from `mac/nebraska_volleyball_roster.json` — don't edit by
/// hand.** Run it again when the roster gains a season.
nonisolated enum RosterNames {{
    /// (the roster's slug, her name as the roster has it, her name as the site's address has it)
    static let players: [(slug: String, name: String, knownAs: String)] = [
{rows}
    ]
}}
"""


def main() -> None:
    import sys
    if "--swift" in sys.argv:
        dest = Path(__file__).resolve().parent.parent / SWIFT_FILE
        dest.write_text(swift_roster(), encoding="utf-8")
        print(f"wrote {dest}")
    else:
        print("python3 mac/refusals.py --swift   writes " + SWIFT_FILE)


if __name__ == "__main__":
    main()
