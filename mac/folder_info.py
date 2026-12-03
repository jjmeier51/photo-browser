"""Folder info — the links that go with a folder (a person's, usually): their Instagram, TikTok and Facebook
profiles, their SimpCity thread, their LinkedIn, and a free "More" note. Shared with the iPhone app through the
drive. No Qt here; folder_info_window.py is the panel.

Where it lives:
- **On the drive**, for a folder on a drive the iPhone app has opened (one with `.Photo Browser Metadata`):

      <drive>/.Photo Browser Metadata/folder-info.json
      {"format": "photobrowser-folder-info", "version": 1,
       "folders": {"<folder, drive-relative>": {"instagram": {"value": "…", "at": stamp, "auto": true}, …}}}

  One entry per field (`FIELDS`), each with when it was set — **the later one wins, field by field** (`merged`),
  so the two apps can each change a different field of the same folder. An empty `value` with a time is a field
  that was cleared on purpose. The iPhone app reads and writes the same file (`FolderLinks.swift`, Get Info).
- **In Photo Browser for Mac's settings**, for any other folder, by its full path.

**Filled in from what's already known** (`known`, `FolderInfo.fill`): the first time a folder's panel is opened,
each field nobody has set is filled from the downloaders' own records — `.instagram.json` / `.tiktok.json`
(`handle`), `.facebook.json` (`profile_url`, else `profile_id`), `simpcity/.simpcity.json` (its threads) — in the
folder itself and the folders directly inside it (a person's folder holds an `@handle` folder per profile), and
from the iPhone app's backup on the drive (`metadata.json` → `instagramFolders`, `tiktokFolders`,
`facebookFolders`, `igLastHandle`, `lastTikTokHandleByFolder`). Such a value is kept with `"auto": true` and
`at` 0: anything typed replaces it, it follows the records if they change, and a field cleared by hand stays
empty. Nothing is asked of any website — only files on the drive are read. LinkedIn has no downloader, so it
is never filled in.

`links(key, value)` turns what's in a field — a full address, `@name`, or a bare name; several separated by
commas — into the addresses its Open button opens.

Renames: `renamed(pairs)` moves a folder's info, and that of the folders inside it (`rename_tools`).
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import unicodedata
from pathlib import Path

import app_identity

METADATA = ".Photo Browser Metadata"
FILE_NAME = "folder-info.json"
FORMAT = "photobrowser-folder-info"
BACKUP = "metadata.json"
SETTINGS_KEY = "folderInfo/local"
# (key, what the panel calls it, what an empty field says)
FIELDS = (
    ("instagram", "Instagram", "instagram.com/name  or  @name"),
    ("tiktok", "TikTok", "tiktok.com/@name  or  @name"),
    ("facebook", "Facebook", "facebook.com/name"),
    ("simpcity", "SimpCity thread", "https://simpcity.cr/threads/…"),
    ("linkedin", "LinkedIn", "linkedin.com/in/name"),
    ("more", "More", ""),
)
KEYS = tuple(k for k, _n, _p in FIELDS)
LINK_KEYS = tuple(k for k in KEYS if k != "more")
SOURCES = {"instagram": "the Instagram download", "tiktok": "the TikTok download",
           "facebook": "the Facebook download", "simpcity": "the SimpCity download"}
MOST_INSIDE = 400                    # folders directly inside that are looked into for records
RECORD_MOST = 64 * 1024 * 1024       # a record larger than this isn't read for a name

Field = tuple                        # (value: str, at: float, auto: bool)
Info = dict                          # key → Field


def merged(a: dict[str, Info], b: dict[str, Info]) -> dict[str, Info]:
    """Field by field, the one set later; a tie keeps `a`'s."""
    out = {k: dict(v) for k, v in a.items()}
    for folder, info in b.items():
        mine = out.setdefault(folder, {})
        for key, f in info.items():
            if key not in mine or f[1] > mine[key][1]:
                mine[key] = f
    return out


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


def _rel(base: str, folder: str) -> str:
    rel = os.path.relpath(os.path.abspath(folder), base)
    return "" if rel == "." else unicodedata.normalize("NFC", rel)


def _parse(raw) -> dict[str, Info]:
    out: dict[str, Info] = {}
    if not isinstance(raw, dict):
        return out
    for folder, fields in raw.items():
        if not isinstance(fields, dict):
            continue
        info: Info = {}
        for key, v in fields.items():
            if key not in KEYS or not isinstance(v, dict):
                continue
            value, at = v.get("value"), v.get("at")
            if not isinstance(value, str) or isinstance(at, bool) or not isinstance(at, (int, float)):
                continue
            info[key] = (value, float(at), bool(v.get("auto")))
        if info:
            out[unicodedata.normalize("NFC", str(folder))] = info
    return out


def _plain(entries: dict[str, Info]) -> dict:
    out = {}
    for folder in sorted(entries):
        fields = {}
        for key in KEYS:
            f = entries[folder].get(key)
            if f is not None:
                fields[key] = {"value": f[0], "at": f[1], **({"auto": True} if f[2] else {})}
        if fields:
            out[folder] = fields
    return out


class FolderInfo:
    """`settings`: a QSettings (or anything with value/setValue) for folders that aren't on such a drive."""

    def __init__(self, settings=None) -> None:
        self.settings = settings
        self._lock = threading.RLock()
        self._files: dict[str, tuple[tuple | None, dict[str, Info]]] = {}
        self._extra: dict[str, dict] = {}
        self._unreadable: set[str] = set()

    # -- the files
    @staticmethod
    def _path(base: str) -> Path:
        return Path(base) / METADATA / FILE_NAME

    @staticmethod
    def _stamp(file: Path):
        try:
            st = os.stat(file)
            return st.st_mtime_ns, st.st_size
        except OSError:
            return None

    def _read(self, base: str) -> dict[str, Info]:
        file = self._path(base)
        stamp = self._stamp(file)
        hit = self._files.get(base)
        if hit and hit[0] == stamp:
            return hit[1]
        entries: dict[str, Info] = {}
        if stamp is not None:
            import net_fetch
            doc, how = net_fetch.load_json(file)            # a torn file is read from its .bak, never "nothing set"
            if how == "corrupt":
                self._unreadable.add(base)
            if doc.get("format") == FORMAT:
                entries = _parse(doc.get("folders"))
                self._extra[base] = {k: v for k, v in doc.items()
                                     if k not in ("format", "version", "updated", "by", "folders")}
        self._files[base] = (stamp, entries)
        return entries

    def _write(self, base: str, entries: dict[str, Info]) -> None:
        import spare_folders
        file = self._path(base)
        doc = {**self._extra.get(base, {}), "format": FORMAT, "version": 1, "updated": round(time.time(), 3),
               "by": app_identity.APP_NAME, "folders": _plain(entries)}
        data = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        try:
            import net_fetch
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
        self._files.pop(base, None)

    def _local(self) -> dict[str, Info]:
        if self.settings is None:
            return {}
        try:
            return _parse(json.loads(str(self.settings.value(SETTINGS_KEY, "") or "{}")))
        except ValueError:
            return {}

    def _save_local(self, entries: dict[str, Info]) -> None:
        if self.settings is not None:
            self.settings.setValue(SETTINGS_KEY, json.dumps(_plain(entries)))

    def _change(self, folder: str, change) -> None:
        """Runs `change(info)` on the folder's entry as the store has it *now* (the iPhone may have written since
        it was read), and saves when it changed anything."""
        folder = os.path.abspath(folder)
        with self._lock:
            base = drive_base(folder)
            if base is None:
                entries, key = self._local(), folder
            else:
                self._files.pop(base, None)
                entries, key = {k: dict(v) for k, v in self._read(base).items()}, _rel(base, folder)
            info = dict(entries.get(key, {}))
            before = dict(info)
            change(info)
            if info == before:
                return
            if info:
                entries[key] = info
            else:
                entries.pop(key, None)
            self._save_local(entries) if base is None else self._write(base, entries)

    # -- asking
    def get(self, folder: str) -> Info:
        """The folder's fields as they're kept: key → (value, when set, whether it was filled in by itself)."""
        folder = os.path.abspath(folder)
        with self._lock:
            base = drive_base(folder)
            entries = self._local() if base is None else self._read(base)
            return dict(entries.get(folder if base is None else _rel(base, folder), {}))

    def values(self, folder: str) -> dict[str, str]:
        info = self.get(folder)
        return {k: info[k][0] if k in info else "" for k in KEYS}

    # -- changing
    def fill(self, folder: str, found: dict[str, str] | None = None) -> list[str]:
        """Fills the fields nobody has set from what the downloads say (`known`; pass `found` when it's been read
        already). A field typed in — or cleared — by hand is left. Returns the keys that got a (new) value."""
        found = known(folder) if found is None else found
        got: list[str] = []

        def change(info: Info) -> None:
            for key, value in found.items():
                have = info.get(key)
                if key in KEYS and value and (have is None or (have[2] and have[0] != value)):
                    info[key] = (value, 0.0, True)
                    got.append(key)
        self._change(folder, change)
        return got

    def put(self, folder: str, values: dict[str, str]) -> Info:
        """Sets the fields whose text differs from what's kept — dated now, the person's own word. Returns the
        entry as it was, for `restore`."""
        before = self.get(folder)
        now = time.time()

        def change(info: Info) -> None:
            for key, value in values.items():
                if key not in KEYS:
                    continue
                value = value.strip()
                have = info.get(key)
                if (have[0] if have else "") != value:
                    info[key] = (value, now, False)
        self._change(folder, change)
        return before

    def restore(self, folder: str, before: Info) -> None:
        """Undo: the folder's fields are what they were (those set by hand dated now, so they stand)."""
        now = time.time()

        def change(info: Info) -> None:
            for key in KEYS:
                was = before.get(key)
                if was is None:
                    if key in info:
                        info[key] = ("", now, False)
                elif info.get(key, (None,))[0] != was[0] or info[key][2] != was[2]:
                    info[key] = (was[0], 0.0 if was[2] else now, was[2])
        self._change(folder, change)

    def renamed(self, pairs: list[tuple[str, str]]) -> None:
        """Folders renamed or moved (old path, new path): their info, and that of the folders inside, follows."""
        with self._lock:
            by_base: dict[str | None, list[tuple[str, str]]] = {}
            for old, new in pairs:
                old, new = os.path.abspath(old), os.path.abspath(new)
                base = drive_base(os.path.dirname(new)) or drive_base(os.path.dirname(old))
                by_base.setdefault(base, []).append((old, new))
            for base, moves in by_base.items():
                if base is None:
                    entries, key = self._local(), (lambda p: p)
                else:
                    self._files.pop(base, None)
                    entries, key = dict(self._read(base)), (lambda p, base=base: _rel(base, p))
                changed = False
                for old, new in moves:
                    ko, kn = key(old), key(new)
                    for k in [k for k in entries if k == ko or k.startswith(ko + os.sep)]:
                        entries[kn + k[len(ko):]] = entries.pop(k)
                        changed = True
                if changed:
                    self._save_local(entries) if base is None else self._write(base, entries)


# ----------------------------------------------------------------------------- what the downloads already say

_THREAD = re.compile(r'"(https?://[^"\s]*simpcity\.[a-z]+/threads/[^"/\s]+\.\d+/?)"\s*:\s*\{', re.I)


def _record(path: str) -> dict:
    """A downloader's record without its long lists — just what names the profile."""
    try:
        if os.path.getsize(path) > RECORD_MOST:
            return {}
        with open(path, "rb") as f:
            doc = json.loads(f.read().decode("utf-8"))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def _handle(v) -> str:
    return v.strip().lstrip("@").strip("/") if isinstance(v, str) else ""


def instagram_url(handle: str) -> str:
    return f"https://www.instagram.com/{handle}/"


def tiktok_url(handle: str) -> str:
    return f"https://www.tiktok.com/@{handle}"


def _facebook(doc: dict, url_key: str, id_key: str) -> str:
    url = doc.get(url_key)
    if isinstance(url, str) and url.strip().lower().startswith("http"):
        return url.strip()
    pid = doc.get(id_key)
    if isinstance(pid, (str, int)) and str(pid).strip().isdigit():
        return f"https://www.facebook.com/profile.php?id={str(pid).strip()}"
    return ""


def _threads(path: str) -> list[str]:
    """The thread addresses in a `.simpcity.json`, the one read most recently first."""
    try:
        if os.path.getsize(path) > RECORD_MOST:
            return []
        with open(path, "rb") as f:
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return []
    try:
        threads = json.loads(text).get("threads")
        if isinstance(threads, dict):
            order = sorted(threads, key=lambda k: -float((threads[k] or {}).get("checked") or 0)
                           if isinstance(threads[k], dict) else 0.0)
            return [k for k in order if isinstance(k, str) and k.lower().startswith("http")]
    except (ValueError, AttributeError, TypeError):
        pass
    return list(dict.fromkeys(_THREAD.findall(text)))             # a record that doesn't parse: its keys, as text


def known(folder: str) -> dict[str, str]:
    """What the downloaders' records — and the iPhone app's backup — already say about `folder`: key → value,
    for the fields that can be found (module notes). Reads files on the drive only; call it off the window's
    thread (a record can be megabytes)."""
    folder = os.path.abspath(folder)
    found: dict[str, list[str]] = {k: [] for k in LINK_KEYS}

    def add(key: str, value: str) -> None:
        if value and value.casefold() not in (v.casefold() for v in found[key]):
            found[key].append(value)

    def look(d: str) -> None:
        h = _handle(_record(os.path.join(d, ".instagram.json")).get("handle")) \
            if os.path.isfile(os.path.join(d, ".instagram.json")) else ""
        if h:
            add("instagram", instagram_url(h))
        h = _handle(_record(os.path.join(d, ".tiktok.json")).get("handle")) \
            if os.path.isfile(os.path.join(d, ".tiktok.json")) else ""
        if h:
            add("tiktok", tiktok_url(h))
        if os.path.isfile(os.path.join(d, ".facebook.json")):
            add("facebook", _facebook(_record(os.path.join(d, ".facebook.json")), "profile_url", "profile_id"))
        if os.path.isfile(os.path.join(d, ".simpcity.json")):
            for url in _threads(os.path.join(d, ".simpcity.json")):
                add("simpcity", url)

    look(folder)
    inside: list[str] = []
    try:
        with os.scandir(folder) as it:
            for e in it:
                if e.name.startswith("."):
                    continue
                try:
                    if e.is_dir(follow_symlinks=False):
                        inside.append(e.path)
                except OSError:
                    continue
                if len(inside) >= MOST_INSIDE:
                    break
    except OSError:
        pass
    for d in sorted(inside):
        look(d)

    base = drive_base(folder)
    if base is not None:                                   # the iPhone app's own tables, as of its last backup
        try:
            with open(os.path.join(base, METADATA, BACKUP), "rb") as f:
                doc = json.loads(f.read().decode("utf-8"))
        except (OSError, ValueError):
            doc = {}
        rel = _rel(base, folder)

        def here(key: str) -> bool:
            key = unicodedata.normalize("NFC", str(key))
            return key == rel or os.path.dirname(key) == rel and bool(key)
        if isinstance(doc, dict):
            for table, field, put in (("instagramFolders", "handle", "instagram"), ("tiktokFolders", "handle", "tiktok")):
                for k, v in (doc.get(table) or {}).items() if isinstance(doc.get(table), dict) else ():
                    if here(k) and isinstance(v, dict) and _handle(v.get(field)):
                        add(put, (instagram_url if put == "instagram" else tiktok_url)(_handle(v.get(field))))
            for table, put in (("igLastHandle", "instagram"), ("lastTikTokHandleByFolder", "tiktok")):
                for k, v in (doc.get(table) or {}).items() if isinstance(doc.get(table), dict) else ():
                    if here(k) and _handle(v):
                        add(put, (instagram_url if put == "instagram" else tiktok_url)(_handle(v)))
            fb = doc.get("facebookFolders")
            for k, v in (fb.items() if isinstance(fb, dict) else ()):
                if here(k) and isinstance(v, dict):
                    add("facebook", _facebook(v, "profileURL", "profileID"))
    return {k: ", ".join(v) for k, v in found.items() if v}


# ----------------------------------------------------------------------------- what a field opens

_SITES = {"instagram": ("instagram.com", "https://www.instagram.com/{}/"),
          "tiktok": ("tiktok.com", "https://www.tiktok.com/@{}"),
          "facebook": ("facebook.com", "https://www.facebook.com/{}"),
          "linkedin": ("linkedin.com", "https://www.linkedin.com/in/{}/")}
_NAME = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


def links(key: str, value: str) -> list[str]:
    """The addresses a field's text stands for: full addresses as they are, `site.com/…` with https:// put in
    front, and — for the profile fields — a bare `name` or `@name` as that site's profile. Several may be
    separated by commas or spaces. Text that's none of these opens nothing."""
    out: list[str] = []
    for token in re.split(r"[,\s]+", value.strip()):
        token = token.strip()
        if not token:
            continue
        low = token.lower()
        if low.startswith(("http://", "https://")):
            url = token
        elif re.match(r"^[a-z0-9-]+(\.[a-z0-9-]+)+/", low) or re.match(r"^(www\.)?[a-z0-9-]+\.(com|cr|su|net|org|me|io)$", low):
            url = "https://" + token
        elif key in _SITES and _NAME.match(token.lstrip("@")) and token.lstrip("@"):
            url = _SITES[key][1].format(token.lstrip("@"))
        else:
            continue
        if url not in out:
            out.append(url)
    return out


_default: FolderInfo | None = None


def default(settings=None) -> FolderInfo:
    global _default
    if _default is None:
        _default = FolderInfo(settings)
    elif settings is not None and _default.settings is None:
        _default.settings = settings
    return _default
