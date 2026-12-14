#!/usr/bin/env python3
"""Download from a Link — the parts with no window (the window is link_download_window.py).

Any address pasted in — a pixeldrain / gofile / cyberdrop / bunkr / filester / fileditch link (a file or a
whole folder), a turbo video, a goonbox or pixhost picture, a pixhost gallery, a file's own address, or any
other page — is worked out (`what`), listed file by file, and the files the person ticks are downloaded
**into the folder it was opened on**. It is the SimpCity downloader's host code turned to one link at a time:
the hosts are read exactly as `filehosts.py` / `simpcity.py` read them (their APIs, else their own page in
the window's browser, where the person answers any check), but every kind of file is taken — photos, videos,
zips, anything — not only the videos and zips a thread's posts are combed for (`filehosts.expand(…, every=True)`).

**A file is kept as it came.** Its bytes are never touched: no WebP → JPEG, no upscale, no WebM → MP4, a zip
is not unpacked — so everything inside it (EXIF, the QuickTime dates, GPS, the camera) is as the host had it.
Its **name is the original** — the one the host lists (`Remote.name`, goonbox's `original_filename`), else the
one the server gives the download, else the last part of its address — made safe for the drive
(`net_fetch.safe_name`), with an extension added only when it has none (`sniff_ext`). A file of the same name
and size already in the folder is left alone ("already here"); a different file of the same name gets
"name 2.ext" — nothing is ever written over. **What came from where is remembered** in the folder's hidden
`.link-downloads.json` (`Record`: the link's key → the file it became), so a link looked at again lists what's
already here as such — even a file whose date was written in since, which no longer matches the server's bytes.
The file's own dates on the drive follow its capture date when
it carries one (`own_date`); otherwise they're the download's.

**Setting the date** (optional, chosen before the download): the date the person picks is written

- *only into files that have no capture date of their own* (the default — a file's own date always wins), or
- *into every file*, replacing the date inside —

as EXIF (photos) or the QuickTime dates Photos and AVFoundation read (videos), with ExifTool, and as the
file's created and modified dates. Without ExifTool only the file dates are set. A file ExifTool can't write
(a zip, a PDF) just gets the file dates.

Nothing here answers a check or a captcha: the person does, in the window. No request pretends to be anything
but the window's own browser.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

import filehosts as fh
import simpcity as sc

TAG_FOR = {"goonbox": "goonbox", "turbo": "turbo", "pixhost": "pixhost"}   # (a file host is tagged by its name)

# A file's own address, by its extension: downloaded as it is, no page in between.
FILE_EXTS = ("jpg", "jpeg", "png", "gif", "webp", "heic", "heif", "avif", "bmp", "tif", "tiff", "jxl", "dng", "cr2",
             "cr3", "nef", "arw", "raf", "orf", "rw2", "mp4", "mov", "m4v", "webm", "mkv", "avi", "wmv", "flv", "mpg",
             "mpeg", "3gp", "ts", "m2ts", "mp3", "m4a", "aac", "wav", "flac", "ogg", "opus", "zip", "rar", "7z", "tar",
             "gz", "tgz", "bz2", "xz", "pdf", "epub", "txt", "srt", "vtt")
_FILE = re.compile(r"\.(" + "|".join(FILE_EXTS) + r")$", re.I)
PHOTO_EXTS = {"jpg", "jpeg", "png", "gif", "webp", "heic", "heif", "avif", "tif", "tiff", "dng", "jxl"}
VIDEO_EXTS = {"mp4", "mov", "m4v", "mkv", "webm", "avi", "3gp"}

_THREAD = re.compile(r"^https?://[^/]*simpcity\.[a-z]+/threads/", re.I)


# ----------------------------------------------------------------------------- what a link is


def what(url: str) -> tuple[str, object]:
    """What `url` is, as (kind, detail):

    - ("thread", url) — a SimpCity thread (that's Download from SimpCity's job, on a person's folder)
    - ("media", (kind, id, link)) — a goonbox picture, a turbo video or a pixhost picture
    - ("gallery", (id, url)) — a pixhost gallery
    - ("host", filehosts.Link) — a file or folder on pixeldrain, gofile, cyberdrop, bunkr, filester, fileditch
    - ("file", url) — a file's own address (by its extension)
    - ("page", url) — any other page: read in the browser for the files it shows and the links above it holds
    - ("bad", why) — not an address at all
    """
    u = (url or "").strip().strip("<>\"'")
    if not re.match(r"^https?://[^/\s]+", u, re.I):
        return "bad", "that isn't a web address (it should start with https://)"
    if _THREAD.match(u):
        return "thread", u
    if g := sc.pixhost_gallery(u):
        return "gallery", g
    if m := sc.media_key(u):
        kind, ident = m
        link = sc.pixhost_link(u)[1] if kind == "pixhost" else u
        return "media", (kind, ident, link)
    if lk := fh.classify(u, every=True):
        return "host", lk
    if _FILE.search(unquote(urlsplit(u).path)):
        return "file", u
    return "page", u


def split_addresses(text: str) -> list[str]:
    """The addresses in what was pasted (one or many, separated by spaces, commas or lines), in order, once each."""
    out: list[str] = []
    for part in re.split(r"[\s,]+", text or ""):
        part = part.strip().strip("<>\"'")
        if part and part not in out:
            out.append(part)
    return out


# ----------------------------------------------------------------------------- what's to download


@dataclass
class Entry:
    """One file to download, as listed in the window."""
    item: sc.Item                     # what the download lanes take (simpcity_downloader's machinery)
    name: str = ""                    # its original name, when known before the download
    size: int = 0                     # bytes, when the host says
    source: str = ""                  # the site it's on, for the list and the tag
    found_on: str = ""                # the address it was found through
    state: str = ""                   # "" waiting · "here" · "saved" · "failed" · "skipped"
    note: str = ""
    saved_as: str = ""
    subdir: str = ""                  # a folder inside a folder (gofile's): rebuilt under the destination
    extra: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        return self.item.key


def file_id(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8", "replace")).hexdigest()[:16]


def site_of(url: str) -> str:
    """A short name for the site an address is on ("bunkr", "example.com")."""
    host = (urlsplit(url).hostname or "").lower()
    host = host[4:] if host.startswith("www.") else host
    for h in fh.HOSTS:
        if h in host:
            return h
    return host or "web"


def entry_for_remote(r: fh.Remote, found_on: str) -> Entry:
    return Entry(sc.Item(r.host, r.fid, r.page or r.url, remote=r), name=r.name, size=r.size, source=r.host,
                 found_on=found_on)


def entry_for_media(kind: str, ident: str, link: str, found_on: str = "") -> Entry:
    return Entry(sc.Item(kind, ident, link), source=TAG_FOR.get(kind, kind), found_on=found_on or link)


def entry_for_file(url: str, found_on: str = "", name: str = "", size: int = 0) -> Entry:
    """A file's own address: downloaded as it is, with the page it was found on as its Referer."""
    fid = file_id(url)
    r = fh.Remote("web", fid, name=name or name_in_url(url), size=size, url=url, referer=found_on or url)
    return Entry(sc.Item("web", fid, url, remote=r), name=r.name, size=size, source=site_of(url), found_on=found_on or url)


# ----------------------------------------------------------------------------- reading a page in the browser

# Every file a page shows or links, for a page read in the window's browser: what it plays, pictures shown
# large, links to files (by extension, or marked as a download), gofile's own folder listing (`CAPTURE_JS`
# keeps it) — and every link on it, which Python sorts into host links worth listing too (`read_page`).
ALL_FILES_JS = r"""
(() => {
  const title = document.title || '';
  const text = ((document.body && document.body.innerText) || '').slice(0, 2000);
  const checking = /Just a moment|DDoS-Guard|Checking your browser|Attention Required|Verify you are human/i.test(title)
    || !!document.querySelector('#challenge-form, #cf-challenge-running, .cf-turnstile, [data-ddg-origin]');
  const abs = (v) => { try { return new URL(v || '', location.href).href; } catch (e) { return ''; } };
  const FILE = /\.(jpe?g|png|gif|webp|heic|heif|avif|bmp|tiff?|jxl|dng|mp4|mov|m4v|webm|mkv|avi|wmv|mpe?g|3gp|mp3|m4a|wav|flac|zip|rar|7z|pdf)(?:[?#]|$)/i;
  const small = (u) => !/^https?:/i.test(u) || /\/thumbs?\/|[._-](thumb|thumbnail|preview|poster|avatar|icon|logo|sprite)[._-]|favicon|\.svg(?:[?#]|$)/i.test(u);
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim().slice(0, 200);
  const files = [];
  const seen = new Set();
  const add = (raw, name, how, size) => {
    const u = abs(raw);
    if (!u || small(u) || seen.has(u)) return;
    seen.add(u);
    files.push({ url: u, name: clean(name), how: how, size: size || 0 });
  };
  // bunkr: an album's own list of its files (id, original name, size) — what its page is built from.
  let album = null;
  try { album = (typeof albumFiles !== 'undefined') ? albumFiles : window.albumFiles; } catch (e) {}
  if (Array.isArray(album)) album.forEach((f) => {
    if (!f || !f.slug) return;
    const u = abs('/f/' + f.slug);
    if (seen.has(u)) return;
    seen.add(u);
    files.push({ url: u, name: clean(f.original || f.name || ''), how: 'bunkr', size: Number(f.size) || 0,
                 id: String(f.id || ''), slug: String(f.slug), type: String(f.type || '') });
  });
  try { document.querySelectorAll('video').forEach((v) => { if (v.paused && v.play) { v.muted = true; v.play().catch(() => {}); } }); } catch (e) {}
  document.querySelectorAll('video').forEach((v) => add(v.currentSrc || v.getAttribute('src'), '', 'video'));
  document.querySelectorAll('video source[src]').forEach((s) => add(s.getAttribute('src'), '', 'video'));
  document.querySelectorAll('a[href]').forEach((a) => {
    const h = a.getAttribute('href') || '';
    const n = a.getAttribute('download') || '';
    if (FILE.test(h.split('?')[0]) || (a.hasAttribute('download') && /^https?:|^\//i.test(h))) add(h, n, 'link');
  });
  document.querySelectorAll('img').forEach((i) => {
    const w = i.naturalWidth || 0, h = i.naturalHeight || 0;
    if (w * h >= 160000 && Math.min(w, h) >= 300) add(i.currentSrc || i.src, '', 'picture');
  });
  document.querySelectorAll('meta[property="og:video"], meta[property="og:video:url"], meta[property="og:video:secure_url"]')
    .forEach((m) => add(m.getAttribute('content'), '', 'video'));
  const idEl = document.querySelector('[data-file-id]');
  const fileId = idEl ? String(idEl.getAttribute('data-file-id') || '') : '';
  // gofile: its own listing, as its site fetched it (every file in the folder, with its name and size), and
  // the folders inside it (each read in turn).
  const api = [];
  const folders = [];
  (window.__pbCaptured || []).forEach((c) => {
    const j = (c && c.json) || {};
    api.push({ status: c.status || 0, api: j.status || '' });
    const d = j.data;
    if (!d || d.canAccess === false) return;
    const kids = d.type === 'file' ? [d] : Object.values(d.children || {});
    kids.forEach((k) => {
      if (k && k.type === 'folder' && k.code) {
        if (!folders.some((x) => x.code === k.code)) folders.push({ code: String(k.code), name: clean(k.name) });
        return;
      }
      if (!k || k.type === 'folder' || !k.link || seen.has(k.link)) return;
      seen.add(k.link);
      files.push({ url: k.link, name: clean(k.name), how: 'listing', size: k.size || 0, id: k.id || '' });
    });
  });
  const links = [];
  const seenLinks = new Set([location.href.split('#')[0]]);
  document.querySelectorAll('a[href], iframe[src]').forEach((a) => {
    const u = abs(a.getAttribute('href') || a.getAttribute('src')).split('#')[0];
    if (!/^https?:/i.test(u) || seenLinks.has(u)) return;
    seenLinks.add(u);
    links.push({ url: u, name: clean(a.getAttribute('title') || a.getAttribute('download') || a.textContent) });
  });
  const h1 = document.querySelector('h1');
  const og = document.querySelector('meta[property="og:title"]');
  const name = clean((h1 && h1.textContent) || (og && og.getAttribute('content')) || title);
  const gone = files.length === 0 && /not found|404|removed|deleted|does ?n[o']t exist|no longer available|expired/i.test(title + ' ' + text.slice(0, 600));
  return { challenge: checking && files.length === 0, files: files.slice(0, 5000), links: links.slice(0, 3000), name: name,
           title: title, gone: gone, api: api, folders: folders.slice(0, 500), fileId: fileId,
           ready: document.readyState, href: location.href };
})()
"""


# Whether a page has loaded, where it is, and whether it's asking if a person is there.
READY_JS = r"""
(() => ({ ready: document.readyState, href: location.href,
          challenge: /Just a moment|DDoS-Guard|Checking your browser|Attention Required|Verify you are human/i.test(document.title || '')
            || !!document.querySelector('#challenge-form, #cf-challenge-running, .cf-turnstile, [data-ddg-origin]') }))()
"""


def read_page(page: dict, link: fh.Link | None, address: str) -> tuple[list[Entry], list[str]]:
    """What a page read with `ALL_FILES_JS` holds: (files to list, links to look into). On a host's own folder
    page (`link`), the files are its files — from the site's own listing, or its files' pages; on any other page,
    the files it shows and links, and the links to hosts, goonbox, turbo and pixhost to be listed in turn."""
    here = str(page.get("href") or address)
    files: dict[str, Entry] = {}
    for f in page.get("files") or []:
        url = str(f.get("url") or "")
        if not url.startswith("http"):
            continue
        if link is not None and link.host == "gofile":
            if f.get("how") != "listing":
                continue                                     # gofile's page shows only its own pictures besides
            r = fh.Remote("gofile", fh.safe_id(str(f.get("id") or "")) or fh.file_id_from_url("gofile", url),
                          name=str(f.get("name") or ""), size=int(f.get("size") or 0), url=url, page=here, referer=here)
            e = entry_for_remote(r, address)
        elif f.get("how") == "bunkr":
            e = entry_for_remote(bunkr_remote(f, url), address)
        elif link is not None and link.host == "bunkr":
            continue                                         # an album page's thumbnails and decorations
        else:
            if what(url)[0] in ("host", "media", "gallery"):
                continue                                     # listed through its own host below
            e = entry_for_file(url, here, name=str(f.get("name") or ""), size=int(f.get("size") or 0))
        files.setdefault(e.key, e)
    links: list[str] = []
    for lk in page.get("links") or []:
        u = str(lk.get("url") or "")
        kind, detail = what(u)
        if kind not in ("host", "media", "gallery"):
            continue
        if kind == "host" and link is not None and detail.host == link.host:
            if detail.kind == "file":                       # a file of this folder: its page, read at its turn
                r = fh.Remote(detail.host, fh.safe_id(detail.ident), name=str(lk.get("name") or "")
                              if _FILE.search(str(lk.get("name") or "")) else "", page=detail.url, referer=detail.url)
                files.setdefault(f"{r.host}:{r.fid}", entry_for_remote(r, address))
            continue
        if link is None and u not in links:
            links.append(u)
    return list(files.values()), links


def net_safe(name: str) -> str:
    """A folder's name fit for the drive."""
    import net_fetch
    return net_fetch.safe_name(name.replace("/", "-").strip()) or "Folder"


def bunkr_remote(f: dict, page: str) -> fh.Remote:
    """A file from a bunkr album's own list (`albumFiles`, read in the browser): its numeric id is what bunkr's
    download API is asked with (`filehosts.bunkr_file_url`), its page the fallback."""
    fid, slug = str(f.get("id") or ""), str(f.get("slug") or "")
    return fh.Remote("bunkr", fh.safe_id(slug or fid), name=str(f.get("name") or ""), size=int(f.get("size") or 0),
                     page=page, referer=f"{fh.BUNKR_HUB}/file/{fid}" if fid else page,
                     extra={"id": fid, "hub": fh.BUNKR_HUB} if fid.isdigit() else {})


def best_on_page(page: dict) -> tuple[str, str] | None:
    """The one file a file's own page holds (`ALL_FILES_JS`): what it plays, else a download link, else the picture
    it shows — (address, name)."""
    files = [f for f in page.get("files") or [] if str(f.get("url") or "").startswith("http")
             and f.get("how") in ("video", "link", "picture", "listing")]
    for how in ("listing", "video", "link", "picture"):
        for f in files:
            if f.get("how") == how and what(str(f["url"]))[0] not in ("host", "media", "gallery"):
                return str(f["url"]), str(f.get("name") or "")
    return None


# ----------------------------------------------------------------------------- names


def name_in_url(url: str) -> str:
    """The file name at the end of an address ("" when it ends in nothing that looks like one)."""
    last = unquote(urlsplit(url or "").path.rstrip("/").rsplit("/", 1)[-1])
    return last if "." in last.strip(".") else ""


_MAGIC = ((b"\xff\xd8\xff", "jpg"), (b"\x89PNG\r\n\x1a\n", "png"), (b"GIF87a", "gif"), (b"GIF89a", "gif"),
          (b"%PDF", "pdf"), (b"PK\x03\x04", "zip"), (b"Rar!", "rar"), (b"7z\xbc\xaf'\x1c", "7z"),
          (b"\x1a\x45\xdf\xa3", "webm"), (b"ID3", "mp3"))


def sniff_ext(path: str) -> str:
    """The file's kind by its first bytes, as an extension ("" when unknown)."""
    try:
        with open(path, "rb") as f:
            head = f.read(64)
    except OSError:
        return ""
    for magic, ext in _MAGIC:
        if head.startswith(magic):
            if ext == "webm" and b"matroska" in head:
                return "mkv"
            return ext
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"heic", b"heix", b"mif1", b"msf1", b"heim", b"heis"):
            return "heic"
        if brand in (b"avif", b"avis"):
            return "avif"
        return "mov" if brand == b"qt  " else "mp4"
    return ""


def original_name(known: str, server: str, url: str, entry: Entry, path: str) -> str:
    """The name to save under: the host's name for it, else the server's, else the address's, else its id —
    made safe for the drive, and given an extension (by its first bytes) only when it has none."""
    for cand in (known, server, name_in_url(url), entry.name):
        cand = (cand or "").strip()
        if cand and cand.lower() not in ("download", "file", "index.html", "file.php"):
            name = cand
            break
    else:
        name = entry.item.ident
    name = os.path.basename(name.replace("\\", "/"))
    import net_fetch
    name = net_fetch.safe_name(name)
    stem, ext = os.path.splitext(name)
    if not ext or not re.fullmatch(r"\.[A-Za-z0-9]{1,5}", ext):
        sniffed = sniff_ext(path)
        if sniffed:
            name = f"{name}.{sniffed}"
    return name


def already_here(folder: str | Path, name: str, size: int) -> Path | None:
    """The file in `folder` this one would be: the same name (case aside) and — when the size is known — the
    same size."""
    if not name:
        return None
    folder = Path(folder)
    p = folder / name
    try:
        if p.is_file() and (not size or p.stat().st_size == size):
            return p
        low = name.lower()
        for q in folder.iterdir():
            if q.name.lower() == low and q.is_file() and (not size or q.stat().st_size == size):
                return q
    except OSError:
        pass
    return None


class FolderIndex:
    """`already_here` for a whole Look at once: each folder's files listed one time (name, case aside → path and
    size), where `already_here` read the folder again for every file listed — slow on a folder of thousands."""

    def __init__(self, folder: str | Path) -> None:
        self.folder = Path(folder)
        self._lists: dict[str, dict[str, tuple[Path, int]]] = {}

    def _list(self, subdir: str) -> dict[str, tuple[Path, int]]:
        if subdir not in self._lists:
            found: dict[str, tuple[Path, int]] = {}
            try:
                with os.scandir(self.folder / subdir) as it:
                    for d in it:
                        try:
                            if d.is_file():
                                found.setdefault(d.name.lower(), (Path(d.path), d.stat().st_size))
                        except OSError:
                            continue
            except OSError:
                pass
            self._lists[subdir] = found
        return self._lists[subdir]

    def find(self, subdir: str, name: str, size: int) -> Path | None:
        """The file in `folder/subdir` this one would be: the same name (case aside), and the same size when known."""
        if not name:
            return None
        got = self._list(subdir).get(name.lower())
        if got and (not size or got[1] == size):
            return got[0]
        return None


def free_name(folder: str | Path, name: str) -> Path:
    """`folder/name`, or "name 2.ext", "name 3.ext"… — never a file that's there."""
    folder = Path(folder)
    dest = folder / name
    if not dest.exists():
        return dest
    stem, ext = os.path.splitext(name)
    n = 2
    while (folder / f"{stem} {n}{ext}").exists():
        n += 1
    return folder / f"{stem} {n}{ext}"


# ----------------------------------------------------------------------------- what came from where

RECORD = ".link-downloads.json"
FORMAT = "photobrowser-link-downloads"


class Record:
    """The folder's `.link-downloads.json`: each downloaded link's key (`host:id`, `web:<hash of the address>`) → the
    file it became, its address and when. Read with `net_fetch.load_json` (a damaged one comes back from its
    `.bak`), merged with the drive's copy and backed up before every save."""

    def __init__(self, folder: str | Path) -> None:
        self.folder = Path(folder)
        self.items: dict[str, dict] = {}
        self._merge(self._read())

    @property
    def file(self) -> Path:
        return self.folder / RECORD

    def _read(self) -> dict:
        import net_fetch
        doc, _state = net_fetch.load_json(self.file)
        return doc if doc.get("format") == FORMAT else {}

    def _merge(self, doc: dict) -> None:
        for k, v in (doc.get("items") or {}).items():
            if isinstance(v, dict) and k not in self.items:
                self.items[k] = v

    def have(self, key: str) -> str | None:
        """The file in the folder this link became, while it's still there."""
        name = str((self.items.get(key) or {}).get("file") or "")
        return name if name and (self.folder / name).is_file() else None

    def add(self, key: str, file: str, link: str) -> None:
        try:
            rel = os.path.relpath(file, self.folder)
        except ValueError:
            rel = os.path.basename(file)
        if rel.startswith(".."):
            rel = os.path.basename(file)
        self.items[key] = {"file": rel, "url": link, "at": int(time.time())}

    def save(self) -> None:
        """Raises OSError when the drive can't be written."""
        import net_fetch
        self._merge(self._read())
        doc = {"format": FORMAT, "version": 1, "updated": int(time.time()), "items": dict(sorted(self.items.items()))}
        net_fetch.keep_backup(self.file)
        sc.write_file(self.file, json.dumps(doc, ensure_ascii=False, indent=1).encode("utf-8"))


# ----------------------------------------------------------------------------- dates


def own_date(path: str, tool) -> datetime | None:
    """The capture date the file carries itself (ExifTool; None without it or when it has none)."""
    try:
        return sc.embedded_date(path, tool)
    except Exception:  # noqa: BLE001 — a file ExifTool can't read just has no date of its own
        return None


def write_date(path: str, when: datetime, every: bool, tool) -> tuple[datetime | None, str]:
    """The person's date onto a downloaded file (in the Mac's temp folder, before it reaches the drive):
    → (the date its file dates should take, what happened: "kept" its own / "set" inside / "files" dates only)."""
    have = None if every else own_date(path, tool)
    if have:
        return have, "kept"
    ext = path.rsplit(".", 1)[-1].lower() if "." in os.path.basename(path) else ""
    video, photo = ext in VIDEO_EXTS - {"webm", "mkv", "avi"}, ext in PHOTO_EXTS - {"gif"}
    if not tool or not (video or photo):
        return when, "files"
    s = when.strftime("%Y:%m:%d %H:%M:%S")
    if video:
        tz = when.astimezone().strftime("%z")
        tags = ["-api", "QuickTimeUTC", f"-QuickTime:CreateDate={s}", f"-QuickTime:ModifyDate={s}",
                f"-QuickTime:TrackCreateDate={s}", f"-QuickTime:MediaCreateDate={s}",
                f"-Keys:CreationDate={s}{tz[:3]}:{tz[3:]}"]
    else:
        tags = [f"-EXIF:DateTimeOriginal={s}", f"-EXIF:CreateDate={s}", f"-EXIF:ModifyDate={s}"]
        if every:
            tags.append(f"-XMP:DateCreated={s}")       # a date read there first would otherwise still win
    out = tool.run("-m", "-overwrite_original_in_place", "-api", "largefilesupport=1", *tags, path)
    return when, ("set" if "1 image files updated" in out else "files")


def put_file_dates(path: str | Path, when: datetime) -> None:
    """Created and modified dates both `when` (one call on a Mac: a bare utime would pull the creation date back)."""
    ns = int(when.timestamp() * 1_000_000_000)
    try:
        import clone_drive
        if clone_drive.set_dates(str(path), ns, ns, ns):
            return
    except Exception:  # noqa: BLE001 — not on a Mac: the modified date is what there is
        pass
    try:
        os.utime(path, ns=(ns, ns))
    except OSError:
        pass


def settle(tmp: str, folder: str | Path, name: str, size_known: int, when: datetime | None, every: bool,
           tool) -> tuple[str, str, str]:
    """A finished download (in the Mac's temp folder) into `folder` as `name` (on a worker thread):
    → ("here", path, "") when the same file is already there, else ("saved", path, how it was dated)."""
    import net_fetch
    # Under its own name in the temp folder first: what ExifTool may write and how the date is read go by the
    # file's real extension, not the download's temporary one.
    named = os.path.join(os.path.dirname(tmp), f"{os.path.basename(tmp)}-{name}")
    try:
        os.replace(tmp, named)
        tmp = named
    except OSError:
        pass
    size = os.path.getsize(tmp)
    same = already_here(folder, name, size) if os.path.isdir(folder) else None
    if same is not None:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return "here", str(same), ""
    if when is not None:
        date, how = write_date(tmp, when, every, tool)
    else:
        date, how = own_date(tmp, tool), "own"
    if not os.path.isdir(folder):
        import spare_folders
        spare_folders.make_dirs(str(folder))           # a folder inside the link's (gofile's), made like any other
    dest = free_name(folder, name)
    net_fetch.put(tmp, dest, sc._on_exfat(str(folder)))
    try:
        os.remove(tmp)
    except OSError:
        pass
    if date is not None:
        put_file_dates(dest, date)
    elif how == "own":
        how = "none"
    return "saved", str(dest), how
