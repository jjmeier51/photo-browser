"""SimpCity threads — which thread goes with which person's folder, kept where both apps can read it.

The downloader's own record (`<person>/simpcity/.simpcity.json`) knows the threads a folder was downloaded
from, but only there: nothing lists them, a folder that hasn't been downloaded yet has no record to hold an
address, and the iPhone learns of a thread the Mac was given only by opening that one folder. This is the list:
every person folder with its thread addresses, how far each was read, and the folder's Tags line. No Qt here;
simpcity_threads_window.py is the window, `SimpCityThreads.swift` the iPhone's reader and writer.

**Where it lives — in two places, kept the same:**

- **On the drive**, for the iPhone and for this Mac:

      <drive>/.Photo Browser Metadata/simpcity-threads.json
      {"format": "photobrowser-simpcity-threads", "version": 1,
       "folders": {"<person folder, drive-relative>": {
           "threads": {"https://simpcity.cr/threads/name.123/": {"title": "…", "pages": 41, "read": 1766…,
                                                                "at": 1766…, "gone": true}},
           "tags": {"value": "beach, gym", "at": 1766…}}}}

- **On the Mac**, the same folders by drive name (`<Application Support>/SimpCity/threads.json` — never Caches):
  the list is there to look at with the drive unplugged, and a drive that lost its file gets it back.

**The later one wins, thread by thread** (`merged`): each thread carries when it was last changed (`at`) — added,
read further, or taken off the list (`"gone": true`, kept so the removal crosses too) — and so does the Tags
line. `sync(base)` reads both copies, merges them and writes whichever is behind; every change here goes through
it, so a thread the iPhone added shows on the Mac the next time anything looks, and the other way round.

Only addresses, titles, page counts and the Tags line are kept — no cookies, no login, nothing from a page.
What was downloaded, what failed and where a read stopped stay in each folder's own record, as before.

Renames: `renamed(pairs)` moves a folder's threads, and those of the folders inside it (`rename_tools`).
"""
from __future__ import annotations

import json
import os
import threading
import time
import unicodedata
from pathlib import Path
from typing import NamedTuple

import app_identity

METADATA = ".Photo Browser Metadata"
FILE_NAME = "simpcity-threads.json"
FORMAT = "photobrowser-simpcity-threads"
RECORD_FOLDER = "simpcity"
RECORD_NAME = ".simpcity.json"
WALK_DEPTH = 8                       # how deep `gather` looks for a person's "simpcity" folder
LOCAL = ""                           # the Mac copy's key for folders that aren't on such a drive (full paths)


class Row(NamedTuple):
    folder: str         # the person folder, as the list keys it (drive-relative, or a full path off a drive)
    url: str            # the thread's address (`simpcity.thread_base` form)
    title: str
    pages: int          # the last page read
    read: float         # when a run last read it (0: listed, never read)
    at: float           # when the entry last changed


def drive_base(path: str) -> str | None:
    """The drive (a folder with `.Photo Browser Metadata`) `path` is on, or None."""
    p = os.path.abspath(path)
    for _ in range(40):
        if os.path.isdir(os.path.join(p, METADATA)):
            return p
        parent = os.path.dirname(p)
        if parent == p:
            return None
        p = parent
    return None


def _rel(base: str, folder: str) -> str:
    rel = os.path.relpath(os.path.abspath(folder), base)
    return "" if rel == "." else unicodedata.normalize("NFC", rel)


def _num(v, default: float = 0.0) -> float:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else default


def _clean(raw) -> dict:
    """`folders` as read from a file, with anything malformed left out."""
    out: dict = {}
    if not isinstance(raw, dict):
        return out
    for folder, entry in raw.items():
        if not isinstance(entry, dict):
            continue
        threads = {}
        for url, t in (entry.get("threads") or {}).items() if isinstance(entry.get("threads"), dict) else ():
            if not isinstance(t, dict) or not isinstance(url, str) or not url.startswith("http"):
                continue
            one = {"title": str(t.get("title") or ""), "pages": int(_num(t.get("pages"))), "at": _num(t.get("at"))}
            if _num(t.get("read")):
                one["read"] = _num(t.get("read"))
            if t.get("gone") is True:
                one["gone"] = True
            threads[url] = one
        kept: dict = {}
        if threads:
            kept["threads"] = threads
        tags = entry.get("tags")
        if isinstance(tags, dict) and isinstance(tags.get("value"), str):
            kept["tags"] = {"value": tags["value"], "at": _num(tags.get("at"))}
        if kept:
            out[unicodedata.normalize("NFC", str(folder))] = kept
    return out


def _newer(mine: dict, theirs: dict) -> dict:
    """Of two entries for one thread, the one changed later — keeping the furthest page, the latest read and
    the title either has (a removal keeps none of that: gone is gone until the thread is added again)."""
    first, second = (mine, theirs) if _num(mine.get("at")) >= _num(theirs.get("at")) else (theirs, mine)
    out = dict(first)
    if not out.get("gone"):
        out["pages"] = max(int(_num(first.get("pages"))), int(_num(second.get("pages"))) if not second.get("gone") else 0)
        read = max(_num(first.get("read")), _num(second.get("read")))
        if read:
            out["read"] = read
        if not out.get("title"):
            out["title"] = str(second.get("title") or "")
    return out


def merged(a: dict, b: dict) -> dict:
    """Two copies of the list as one: thread by thread and Tags line by Tags line, the one changed later (a tie
    keeps `a`'s)."""
    out = {folder: {"threads": {u: dict(t) for u, t in (e.get("threads") or {}).items()},
                    **({"tags": dict(e["tags"])} if e.get("tags") else {})} for folder, e in a.items()}
    for folder, entry in b.items():
        mine = out.setdefault(folder, {"threads": {}})
        for url, t in (entry.get("threads") or {}).items():
            mine["threads"][url] = _newer(mine["threads"][url], t) if url in mine["threads"] else dict(t)
        tags = entry.get("tags")
        if tags and ("tags" not in mine or _num(tags.get("at")) > _num(mine["tags"].get("at"))):
            mine["tags"] = dict(tags)
    for folder in list(out):
        if not out[folder].get("threads"):
            out[folder].pop("threads", None)
        if not out[folder]:
            del out[folder]
    return out


class Threads:
    """`home`: where the Mac's copy is kept (Application Support/…/SimpCity by default)."""

    def __init__(self, home: str | Path | None = None) -> None:
        self.home = Path(home) if home is not None else app_identity.support() / "SimpCity"
        self._lock = threading.RLock()
        self._unreadable: set[str] = set()

    # -- the Mac's copy

    @property
    def mac_file(self) -> Path:
        return self.home / "threads.json"

    def _mac(self) -> dict:
        """drive name → folders."""
        import net_fetch
        doc, _how = net_fetch.load_json(self.mac_file) if self.mac_file.is_file() else ({}, "missing")
        drives = doc.get("drives") if doc.get("format") == FORMAT else None
        return {str(k): _clean((v or {}).get("folders")) for k, v in drives.items()} if isinstance(drives, dict) else {}

    def _save_mac(self, drives: dict) -> None:
        import net_fetch
        self.home.mkdir(parents=True, exist_ok=True)
        doc = {"format": FORMAT, "version": 1, "updated": round(time.time(), 3), "by": app_identity.APP_NAME,
               "drives": {name: {"folders": folders} for name, folders in sorted(drives.items()) if folders}}
        data = json.dumps(doc, ensure_ascii=False, indent=1).encode("utf-8")
        try:
            net_fetch.keep_backup(self.mac_file)
        except OSError:
            pass
        tmp = self.mac_file.with_name("." + self.mac_file.name + ".saving")
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.mac_file)

    # -- the drive's copy

    @staticmethod
    def drive_file(base: str) -> Path:
        return Path(base) / METADATA / FILE_NAME

    def _drive(self, base: str) -> dict | None:
        """The drive's folders — None when its file is there and can't be read (then it is never written over
        as if it were empty)."""
        file = self.drive_file(base)
        if not file.is_file():
            return {}
        import net_fetch
        doc, how = net_fetch.load_json(file)
        if how == "corrupt":
            self._unreadable.add(base)
            return None
        return _clean(doc.get("folders")) if doc.get("format") == FORMAT else {}

    def _write_drive(self, base: str, folders: dict) -> None:
        import net_fetch
        import spare_folders
        file = self.drive_file(base)
        doc = {"format": FORMAT, "version": 1, "updated": round(time.time(), 3), "by": app_identity.APP_NAME,
               "folders": dict(sorted(folders.items()))}
        data = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        try:
            if base in self._unreadable:
                file.with_name(file.name + ".damaged").write_bytes(file.read_bytes())
                self._unreadable.discard(base)
            else:
                net_fetch.keep_backup(file)
        except OSError:
            pass
        if spare_folders.on_exfat(str(file.parent)):
            with open(file, "wb") as f:                # exFAT: in place — no rename, no fsync (CLAUDE.md #12)
                f.write(data)
        else:
            tmp = file.parent / f".{FILE_NAME}.saving"
            with open(tmp, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, file)

    # -- the two as one

    @staticmethod
    def name_of(base: str | None) -> str:
        return os.path.basename(os.path.abspath(base)) if base else LOCAL

    def sync(self, base: str | None, change=None) -> dict:
        """The list for `base` (a drive; None = folders on no such drive, kept on the Mac alone): both copies
        merged, `change(folders)` applied to the result, and whichever copy is behind written. Returns the
        folders. A drive that can't be written is left for next time — the Mac's copy still takes the change."""
        with self._lock:
            name = self.name_of(base)
            drives = self._mac()
            mine = drives.get(name, {})
            theirs = self._drive(base) if base else {}
            both = merged(mine, theirs or {})
            if change is not None:
                change(both)
                both = merged(both, {})                 # (drops folders the change emptied)
            if both != mine:
                drives[name] = both
                self._save_mac(drives)
            if base and theirs is not None and both != theirs:
                try:
                    self._write_drive(base, both)
                except OSError:
                    pass                                # read-only or gone: the Mac's copy carries it over later
            elif base and theirs is None and both:
                try:
                    self._write_drive(base, both)       # the damaged file is kept aside first (`_write_drive`)
                except OSError:
                    pass
            return both

    def known_drives(self) -> list[str]:
        """The drive names the Mac's copy holds a list for."""
        with self._lock:
            return sorted(n for n, f in self._mac().items() if n != LOCAL and f)

    def remembered(self, name: str) -> list[Row]:
        """The Mac's own copy of a drive's list (for when the drive isn't plugged in)."""
        with self._lock:
            return _rows(self._mac().get(name, {}))

    # -- asking

    def _where(self, person: str) -> tuple[str | None, str]:
        person = os.path.abspath(person)
        base = drive_base(person)
        return base, (_rel(base, person) if base else person)

    def rows(self, base: str | None) -> list[Row]:
        """Every thread on the list (not the removed ones), by person folder then the latest first."""
        return _rows(self.sync(base))

    def for_folder(self, person: str) -> list[Row]:
        base, key = self._where(person)
        return [r for r in self.rows(base) if r.folder == key]

    def last(self, person: str) -> str:
        """The thread to offer for a folder: the one read (or added) last. "" when it has none."""
        rows = self.for_folder(person)
        return max(rows, key=lambda r: (r.read or r.at, r.at)).url if rows else ""

    def tags(self, person: str) -> str | None:
        """The folder's Tags line as either app last left it — None when neither has set one."""
        base, key = self._where(person)
        entry = self.sync(base).get(key, {}).get("tags")
        return str(entry["value"]) if entry else None

    # -- changing

    def note(self, person: str, url: str, title: str = "", pages: int = 0, read: bool = False,
             when: float | None = None) -> None:
        """A thread for a folder: added, or brought up to date (its title, the last page read, that it was read
        now). Adding one that was removed puts it back."""
        if not url:
            return
        base, key = self._where(person)
        now = time.time() if when is None else float(when)

        def change(folders: dict) -> None:
            threads = folders.setdefault(key, {}).setdefault("threads", {})
            old = threads.get(url, {})
            if when is not None and _num(old.get("at")) >= now:
                return                                  # (a record's older word never undoes a later change)
            was = {} if old.get("gone") else old
            one = {"title": title or str(was.get("title") or ""),
                   "pages": max(int(pages or 0), int(_num(was.get("pages")))), "at": now}
            seen = now if read else _num(was.get("read"))
            if seen:
                one["read"] = seen
            threads[url] = one
        self.sync(base, change)

    def note_record(self, person: str, threads: dict) -> None:
        """A folder's own download record (`Record.threads`: address → title, pages, checked): what it knows
        joins the list, dated as the record dates it — so it never overrides something changed since."""
        base, key = self._where(person)
        found = {}
        for url, t in (threads or {}).items():
            if isinstance(t, dict) and str(url).startswith("http"):
                when = _num(t.get("checked"))
                found[str(url)] = {"title": str(t.get("title") or ""), "pages": int(_num(t.get("pages"))),
                                   "at": when, **({"read": when} if when else {})}
        if found:
            self.sync(base, lambda folders: folders.update(merged(folders, {key: {"threads": found}})))

    def remove(self, person: str, url: str) -> None:
        """Off the list (on both apps). Nothing is deleted: the folder, its files and its record stay."""
        base, key = self._where(person)

        def change(folders: dict) -> None:
            threads = folders.setdefault(key, {}).setdefault("threads", {})
            threads[url] = {"title": str(threads.get(url, {}).get("title") or ""), "pages": 0, "at": time.time(),
                            "gone": True}
        self.sync(base, change)

    def set_tags(self, person: str, text: str) -> None:
        base, key = self._where(person)
        text = " ".join(str(text).split())

        def change(folders: dict) -> None:
            have = folders.get(key, {}).get("tags")
            if have is None and not text:
                return
            if have is not None and have.get("value") == text:
                return
            folders.setdefault(key, {})["tags"] = {"value": text, "at": time.time()}
        self.sync(base, change)

    def renamed(self, pairs: list[tuple[str, str]]) -> None:
        """Folders renamed or moved (old path, new path): their threads, and those of the folders inside them,
        follow — on the drive they are on."""
        by_base: dict[str | None, list[tuple[str, str]]] = {}
        for old, new in pairs:
            base = drive_base(new) or drive_base(os.path.dirname(old))
            if base and os.path.abspath(old).startswith(base + os.sep) and os.path.abspath(new).startswith(base + os.sep):
                by_base.setdefault(base, []).append((_rel(base, old), _rel(base, new)))
            elif base is None:
                by_base.setdefault(None, []).append((os.path.abspath(old), os.path.abspath(new)))
        for base, moves in by_base.items():
            sep = "/" if base else os.sep
            if not any(k == old or k.startswith(old + sep) for k in self._peek(base) for old, _ in moves):
                continue

            def change(folders: dict, moves=moves, sep=sep) -> None:
                now = time.time()
                for old, new in moves:
                    for key in [k for k in folders if k == old or k.startswith(old + sep)]:
                        target = new + key[len(old):]
                        entry = folders.pop(key)
                        # The old place keeps a note that its threads left, so the other copy lets go of them too.
                        folders[key] = {"threads": {u: {"title": "", "pages": 0, "at": now, "gone": True}
                                                    for u in entry.get("threads", {})}}
                        moved = {"threads": {u: {**t, "at": now} for u, t in entry.get("threads", {}).items()},
                                 **({"tags": {**entry["tags"], "at": now}} if entry.get("tags") else {})}
                        folders[target] = merged({target: moved}, {target: folders.get(target, {})}).get(target, moved)
            self.sync(base, change)

    def _peek(self, base: str | None) -> dict:
        with self._lock:
            return merged(self._mac().get(self.name_of(base), {}), (self._drive(base) or {}) if base else {})

    def gather(self, base: str, stop=None, progress=None) -> int:
        """Reads every person's download record on the drive (`…/simpcity/.simpcity.json`, at most `WALK_DEPTH`
        folders down) into the list. Returns how many threads were new to it. Only those small files are read."""
        found: dict[str, dict] = {}
        stack = [(base, 0)]
        seen = 0
        while stack:
            if stop and stop():
                break
            folder, depth = stack.pop()
            try:
                with os.scandir(folder) as it:
                    names = [e.name for e in it if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")]
            except OSError:
                continue
            seen += 1
            if progress and seen % 200 == 0:
                progress(seen, len(found))
            for name in names:
                path = os.path.join(folder, name)
                if name.lower() == RECORD_FOLDER:
                    threads = _record_threads(os.path.join(path, RECORD_NAME))
                    if threads:
                        found[_rel(base, folder)] = {"threads": threads}
                elif depth < WALK_DEPTH:
                    stack.append((path, depth + 1))
        before = {(r.folder, r.url) for r in self.rows(base)}
        if found:
            self.sync(base, lambda folders: folders.update(merged(folders, found)))
        return len({(r.folder, r.url) for r in self.rows(base)} - before)


def _rows(folders: dict) -> list[Row]:
    out = [Row(folder, url, str(t.get("title") or ""), int(_num(t.get("pages"))), _num(t.get("read")), _num(t.get("at")))
           for folder, entry in folders.items() for url, t in (entry.get("threads") or {}).items() if not t.get("gone")]
    out.sort(key=lambda r: (r.folder.casefold(), -(r.read or r.at), r.url))
    return out


def _record_threads(path: str) -> dict:
    """A download record's threads as list entries (dated by when the record last read each)."""
    try:
        if os.path.getsize(path) > 256 * 1024 * 1024:
            return {}
        with open(path, "rb") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return {}
    out = {}
    threads = doc.get("threads") if isinstance(doc, dict) else None
    for url, t in (threads or {}).items() if isinstance(threads, dict) else ():
        if isinstance(t, dict) and str(url).startswith("http"):
            when = _num(t.get("checked"))
            out[str(url)] = {"title": str(t.get("title") or ""), "pages": int(_num(t.get("pages"))), "at": when,
                             **({"read": when} if when else {})}
    return out


_default: Threads | None = None


def default() -> Threads:
    global _default
    if _default is None:
        _default = Threads()
    return _default
