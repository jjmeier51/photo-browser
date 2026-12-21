#!/usr/bin/env python3
"""SimpCity thread downloader — the parts with no window (Photo Browser for Mac's window is simpcity_downloader.py).

From a person's folder, a simpcity.cr thread is read page by page; every goonbox.cr image is resolved
to its full-size file and every turbo.cr video to its file, and they are saved into a "simpcity"
folder inside the person's folder, tagged "simpcity". A photo or video that carries its own capture
date keeps it; one that doesn't gets the date of the forum post it came from.

**One record, both apps.** What was downloaded is kept on the drive, in the folder itself —
`<person>/simpcity/.simpcity.json` — so the iPhone app (`SimpCityService.swift`) and Photo Browser for Mac read
and write the same list: a thread downloaded on the Mac is never fetched again on the iPhone, and the
other way round. Keys are `goonbox:<id>` / `turbo:<id>`; files are named `<id>.<ext>`, so a file
already in the folder counts as done even if the record was lost. Something deleted from the folder
stays deleted: the record, not the folder, says what's done. A file that failed is listed too
("failed"), so the next run tries it again even when it doesn't re-read that page. A WebM video becomes
an MP4 (H.264 + AAC, `prepare_video`) when ffmpeg is installed — Apple's players don't open WebM — and
WebMs already in the folder (the iPhone's too: it can't convert them) are converted by the next run. Each save re-reads
the file and merges,
so neither app drops what the other added. The record also keeps each thread's address and the last
page read, so "Get New" starts where the thread had got to.

**Reaction scores.** Each page read also notes how many reactions each post holding a file or link has
(XenForo's reactions bar: the names it shows plus "and N others" — the post's own count, not the "Reaction
score" beside a member's name, which is that member's lifetime total). They're kept in the record by post
(`reactions`: post id → score and when it was read; the newer reading wins a merge), so both apps can sort
a folder's downloads by them (`folder_scores`, `Record.scores`): a file takes its post's score — the
highest, when the same file came from several posts. Photo Browser for Mac's "Get Reaction Scores and Tags" reads every page
of the folder's threads again for them alone (scores change after a download).

**Videos on file hosts.** A post's pixeldrain, gofile, cyberdrop, bunkr, filester or fileditch link is
listed (`filehosts.py`) and its videos downloaded beside the rest, keyed `<host>:<file id>` and named
`<host>-<file id>.<ext>`; the links are kept in the record too (`links`), so one done isn't listed again.
The same video is often posted on two or three hosts at once, so it's fetched once (`Dedup`): by its
exact size when the hosts say it up front (and the size of what's already downloaded), by the size the
server gives as a download starts, and by its SHA-256 once it's in — a copy found any of these ways is
recorded as the same as the one kept (`same_as`), never saved twice. "Download videos" off leaves turbo
and the hosts alone (noted, so turning it on later gets them without reading the thread again).

**Videos only, a smallest size, videos already here** (Mac, Dec 19): photos (and zips, which hold photos) can
be left for a later run the same way (`todo(photos=False)`, `host_items(photos=False)`); a file under the
window's smallest size is noted with its size (`note_small`) and not fetched again while the minimum stays
(`too_small`); and a video already anywhere in the person's folder — exact size, or size within 1 % and the
same length — isn't saved again (`FolderVideos`, `add_present`). docs/feature-notes.md §7.4d-3.

**Tags by the posts' words** (Mac, Dec 20): the Mac reads pages with `POSTS_JS` (the shared script plus each post's
text and links in order); `near_texts` gives each link the words beside it and `tags_in` the tags they name — on a
download as it's saved, and on earlier downloads through the record (`downloaded_tags`, Get Reaction Scores and Tags).

Both sites check that a real browser is asking (DDoS-Guard on simpcity.cr, Cloudflare on goonbox.cr),
so the pages are read in a real browser the person can see and answer — Qt WebEngine here, WebKit on
the iPhone. The JavaScript that reads a page (`EXTRACT_POSTS_JS`, `RESOLVE_JS`) is kept identical to
the Swift copy in `SimpCityService.swift`.
"""
from __future__ import annotations

import hashlib
import html as htmllib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

import filehosts as fh
import app_identity

FOLDER = "simpcity"
RECORD = ".simpcity.json"
FORMAT = "photobrowser-simpcity"
VERSION = 1
TAG = "simpcity"

IMAGE_EXTS = {"jpg", "jpeg", "png", "webp", "gif", "heic", "avif"}
VIDEO_EXTS = {"mp4", "mov", "m4v", "webm", "mkv"}

MIN_POST = 946_684_800       # 2000-01-01: no post is older — a time below this is a misread, not a date
UPSCALE_UNDER = 250 * 1024   # a photo smaller than this is upscaled 2× (Lanczos)
UPSCALED_TAG = "upscaled"    # what the app's own upscales are tagged too
MADE = 2                     # record marker: the file went through the current rules (WebP → JPEG, the
                             # upscale, the post date read right); older entries are brought up to it once
HOSTS_READ = 1               # thread marker: its pages were read for file-host links too (from Oct 28)

# Reading a thread's pages: SimpCity limits how fast one visitor reads (a 60-page thread read back to back
# got "too many requests"). Pages are read `PAGE_GAP` seconds apart (plus a little jitter); a limited
# answer means a wait from `LIMIT_WAITS`, the same page again, and twice the gap from then on (up to
# `MAX_GAP`). When the waits run out, the run keeps what it has read and carries on from there next time.
PAGE_GAP = 1.2                       # (Nov 18: was 2 s + up to 1 s *after* each read; now from each read's start —
                                     # the page's own load time counts — and eased back after `EASE_AFTER` clean pages)
EASE_AFTER = 20
MAX_GAP = 12.0
LIMIT_WAITS = (30, 60, 120, 240, 300)


# ----------------------------------------------------------------------------- addresses

_THREAD = re.compile(r"^(https?://[^/]*simpcity\.[a-z]+/threads/[^/?#]+?\.(\d+))(?:/.*)?$", re.I)


def thread_base(url: str) -> str | None:
    """The thread's first-page address, whatever page/post/query the pasted link points at:
    `https://simpcity.cr/threads/helen-owen-ig-helenowen.64622/page-3#post-9` →
    `https://simpcity.cr/threads/helen-owen-ig-helenowen.64622/`. None when it isn't a thread link."""
    u = (url or "").strip()
    if u and "://" not in u:
        u = "https://" + u
    m = _THREAD.match(u.split("#", 1)[0].split("?", 1)[0])
    return m.group(1).rstrip("/") + "/" if m else None


def thread_id(base: str) -> str:
    m = _THREAD.match(base)
    return m.group(2) if m else ""


def page_url(base: str, n: int) -> str:
    return base if n <= 1 else f"{base}page-{n}"


_GOONBOX = re.compile(r"^https?://(?:www\.)?goonbox\.[a-z]+/(?:img|i|image|v|f)/([A-Za-z0-9_-]{4,})", re.I)
_TURBO = re.compile(r"^https?://(?:www\.)?turbo\.[a-z]+/(?:v|d|e|embed|f)/([A-Za-z0-9_-]{4,})", re.I)


IMAGE_KINDS = ("goonbox", "pixhost")      # kinds whose files are photos (the rest are videos)
LINK_RULES = 2                            # what a file-host link is listed for: 1 videos, 2 videos and zips

# pixhost (pixhost.cc — also pixhost.to, pixhost.org, pixho.st): an image's show page
# `/show/<dir>/<id>_<name>`, its thumbnail `t<N>.<domain>/thumbs/<dir>/<id>_<name>` and the full-size file
# `img<N>.<domain>/images/<dir>/<id>_<name>` — the same server number N as the thumbnail. `<id>` is the key.
PIXHOST_DOMAIN = r"(pixhost\.(?:cc|to|org)|pixho\.st)"
_PIX_SHOW = re.compile(rf"^https?://(?:www\.)?{PIXHOST_DOMAIN}/show/(\d+)/((\d+)_[^/?#\s\"'<>]+)", re.I)
_PIX_FILE = re.compile(rf"^https?://(?:t|img)(\d+)\.{PIXHOST_DOMAIN}/(?:thumbs|images)/(\d+)/((\d+)_[^/?#\s\"'<>]+)", re.I)
_PIX_GALLERY = re.compile(rf"^https?://(?:www\.)?{PIXHOST_DOMAIN}/gallery/([A-Za-z0-9]+)", re.I)


def pixhost_link(url: str) -> tuple[str, str] | None:
    """(id, link) for a pixhost image: its full-size address when the post had the thumbnail or the file
    itself (`t<N>…/thumbs/` → `img<N>…/images/`), else its show page."""
    u = (url or "").strip()
    if m := _PIX_FILE.match(u):
        server, domain, folder, file, ident = m.groups()
        return ident, f"https://img{server}.{domain.lower()}/images/{folder}/{file}"
    if m := _PIX_SHOW.match(u):
        domain, folder, file, ident = m.groups()
        return ident, f"https://{domain.lower()}/show/{folder}/{file}"
    return None


def pixhost_show(link: str) -> str:
    """The show page of a pixhost image link (its own, or the one a full-size address belongs to)."""
    if m := _PIX_FILE.match(link):
        _server, domain, folder, file, _ident = m.groups()
        return f"https://{domain.lower()}/show/{folder}/{file}"
    return link


def pixhost_gallery(url: str) -> tuple[str, str] | None:
    """(id, address) of a pixhost gallery link."""
    if m := _PIX_GALLERY.match((url or "").strip()):
        return m.group(2), f"https://{m.group(1).lower()}/gallery/{m.group(2)}"
    return None


def media_key(url: str) -> tuple[str, str] | None:
    """(kind, id) for a link the downloader takes: a goonbox.cr image page, a turbo.cr video, a pixhost
    image (its show page, thumbnail or file)."""
    u = (url or "").strip()
    if m := _GOONBOX.match(u):
        return ("goonbox", m.group(1))
    if m := _TURBO.match(u):
        return ("turbo", m.group(1))
    if p := pixhost_link(u):
        return ("pixhost", p[0])
    return None


def page_link(kind: str, ident: str) -> str:
    """goonbox's image page for an id (its API takes the same id). turbo links are kept as posted, and a
    pixhost link can't be rebuilt from its id alone ("")."""
    if kind == "pixhost":
        return ""
    return f"https://goonbox.cr/img/{ident}" if kind == "goonbox" else f"https://turbo.cr/embed/{ident}"


def extension(url: str, kind: str, name: str = "") -> str:
    """The file extension for a resolved full-size URL (its path, not the query) — or, for a file-host
    video, its name there."""
    for path in (name, urlsplit(url).path):
        ext = path.rsplit(".", 1)[-1].lower() if "." in path.rsplit("/", 1)[-1] else ""
        if ext == "jpeg":
            ext = "jpg"
        if ext in IMAGE_EXTS or ext in VIDEO_EXTS or ext == "zip":
            return ext
    return "jpg" if kind in IMAGE_KINDS else "mp4"


# ----------------------------------------------------------------------------- what a thread holds


@dataclass
class Item:
    kind: str           # "goonbox" | "turbo" | a file host ("pixeldrain", "gofile", … — see filehosts.HOSTS)
    ident: str
    link: str           # the page the forum linked (resolved to the file at download time)
    post: str = ""      # forum post id it came from (the earliest, when posted more than once)
    posted: float = 0   # that post's time (unix)
    remote: fh.Remote | None = None     # a file-host video: what the host said about it
    via: str = ""       # a file-host video: the key of the link it was listed from
    near: list = field(default_factory=list)    # the words posted beside it, from every post that has it (Mac)

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.ident}"

    @property
    def stem(self) -> str:
        """Its file name without the extension: `<id>`, or `<host>-<id>` for a file-host video."""
        return self.ident if self.kind in ("goonbox", "turbo") else f"{self.kind}-{self.ident}"

    @property
    def video(self) -> bool:
        return self.kind not in IMAGE_KINDS and not self.archive

    @property
    def archive(self) -> bool:
        """A zip on a file host: downloaded, then its photos and videos taken out (`unpack`)."""
        return bool(self.remote and self.remote.archive)

    @property
    def photo(self) -> bool:
        return not self.video and not self.archive


def is_link(url: str) -> bool:
    """Something the downloader takes: a goonbox/turbo/pixhost link, a pixhost gallery or a file-host link."""
    return bool(media_key(url) or pixhost_gallery(url) or fh.classify(url))


def collect(posts: list[dict], into: dict[str, Item] | None = None,
            links: dict[str, fh.Link] | None = None) -> dict[str, Item]:
    """Items from the posts a page read returned (`[{id, time, urls}]`), one per key, keeping the
    earliest post a file appeared in — and, into `links`, the file-host links, the same way."""
    out = into if into is not None else {}
    for p in posts or []:
        when = float(p.get("time") or 0)
        if when < MIN_POST:
            when = 0
        post = str(p.get("id") or "")
        near = near_texts(p.get("parts"))
        for u in p.get("urls") or []:
            k = media_key(str(u))
            words = near.get(str(u), [])
            if not k:
                if links is not None and (lk := fh.classify(str(u))):
                    lk.post, lk.posted = post, when
                    have_link = links.get(lk.key)
                    if have_link is None or (when and (not have_link.posted or when < have_link.posted)):
                        lk.near = _joined(have_link.near if have_link else [], words)
                        links[lk.key] = lk
                    else:
                        have_link.near = _joined(have_link.near, words)
                continue
            if k[0] == "goonbox":
                link = page_link(*k)
            elif k[0] == "pixhost":
                link = pixhost_link(str(u))[1]
            else:
                link = str(u)
            item = Item(k[0], k[1], link, post, when)
            have = out.get(item.key)
            item.near = _joined(have.near if have else [], words)
            if have is None or (when and (not have.posted or when < have.posted)):
                if have is not None and k[0] == "pixhost" and "/images/" in have.link and "/images/" not in link:
                    item.link = have.link              # keep the full-size address over a show page
                out[item.key] = item
            else:
                have.near = item.near
                if k[0] == "pixhost" and "/images/" in link and "/images/" not in have.link:
                    have.link = link                   # the thumbnail beside a show link: the file's address
    return out


def galleries(posts: list[dict], into: dict[str, dict] | None = None) -> dict[str, dict]:
    """The pixhost galleries the posts link (id → url, post, posted — the earliest post that has it); their
    images are listed before the downloads (`pixhost_gallery_items`)."""
    out = into if into is not None else {}
    for p in posts or []:
        when = float(p.get("time") or 0)
        when = when if when >= MIN_POST else 0
        near = near_texts(p.get("parts"))
        for u in p.get("urls") or []:
            g = pixhost_gallery(str(u))
            if not g:
                continue
            have = out.get(g[0])
            words = _joined((have or {}).get("near") or [], near.get(str(u), []))
            if have is None or (when and (not have["posted"] or when < have["posted"])):
                out[g[0]] = {"url": g[1], "post": str(p.get("id") or ""), "posted": when}
            out[g[0]]["near"] = words
    return out


# ----------------------------------------------------------------------------- tags from the posts' words

NEAR_CHARS = 300        # how much text either side of a link counts as "beside" it, when a post has several


def near_texts(parts) -> dict[str, list[str]]:
    """url → the words posted beside it, from a post's `parts` (Mac: `POSTS_JS` — its text and links in order:
    strings, and {"u": address, "l": the link's own words}). One group of links (nothing written between them)
    takes the whole post. With several groups, a group takes the text just before it — what a label like
    "Beach:" is — or, for a first group with nothing before it, the text after it; the last group also takes
    the text after it (a caption under it). Each within `NEAR_CHARS`; a link's own words always count."""
    seq: list[list] = []
    for x in parts or []:
        if isinstance(x, str):
            if x.strip():
                if seq and seq[-1][0] == "t":
                    seq[-1][1] += " " + x.strip()
                else:
                    seq.append(["t", x.strip()])
        elif isinstance(x, dict) and x.get("u"):
            if seq and seq[-1][0] == "c":
                seq[-1][1].append(x)
            else:
                seq.append(["c", [x]])
    groups = [i for i, s in enumerate(seq) if s[0] == "c"]
    whole = " ".join(s[1] for s in seq if s[0] == "t")
    out: dict[str, list[str]] = {}
    for n, i in enumerate(groups):
        if len(groups) == 1:
            ctx = whole
        else:
            before = seq[i - 1][1] if i > 0 and seq[i - 1][0] == "t" else ""
            after = seq[i + 1][1] if i + 1 < len(seq) and seq[i + 1][0] == "t" else ""
            ctx = before[-NEAR_CHARS:] if before else after[:NEAR_CHARS]
            if before and n == len(groups) - 1:
                ctx += " " + after[:NEAR_CHARS]
        for x in seq[i][1]:
            label = re.sub(r"\S*https?://\S+|\S+\.(?:com|net|org|cr|io|su|cc|to|li|is|me)/\S*", " ", str(x.get("l") or ""))
            text = (ctx + " " + label).strip()
            if text:
                out.setdefault(str(x["u"]), [])
                if text not in out[str(x["u"])]:
                    out[str(x["u"])].append(text)
    return out


def _joined(a: list[str], b: list[str]) -> list[str]:
    return list(a) + [t for t in b if t not in a]


def _words(s: str) -> str:
    """Lower case, accents and punctuation gone, padded with spaces: " red dress " — what a tag is looked for in."""
    import unicodedata
    s = unicodedata.normalize("NFKD", str(s).casefold())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " " + re.sub(r"[\W_]+", " ", s).strip() + " "


def tag_words(text: str) -> list[str]:
    """The tags a person typed: separated by commas, semicolons or new lines; each one also the word (or words)
    looked for. Duplicates (by case) dropped."""
    out: list[str] = []
    seen: set[str] = set()
    for t in re.split(r"[,;\n]+", text or ""):
        t = " ".join(t.split())
        if t and _words(t).strip() and _words(t) not in seen:
            seen.add(_words(t))
            out.append(t)
    return out


def tags_in(texts: list[str], tags: list[str]) -> list[str]:
    """The tags whose words appear in any of `texts` — whole words, in order, case- and accent-blind."""
    if not tags or not texts:
        return []
    hay = [_words(t) for t in texts]
    return [t for t in tags if any(_words(t) in h for h in hay)]


def downloaded_tags(record: "Record", folder: str | Path, items: dict[str, Item], links: dict[str, fh.Link],
                    gals: dict[str, dict], tags: list[str]) -> dict[str, list[str]]:
    """For files already downloaded (Get Reaction Scores and Tags): path → the tags the words beside their links
    give — each media link's file, each file-host link's files and each pixhost gallery's, by the record (a zip's
    files, a copy recorded as another's, a video found already in the person's folder)."""
    folder = Path(folder)
    out: dict[str, list[str]] = {}

    def files(key: str) -> list[Path]:
        e = record.items.get(key) or {}
        names = [record.file_of(key), *(e.get("files") or [])]
        other = record.items.get(str(e.get("same_as") or "")) or {}
        names += list(other.get("files") or [])
        found = [folder / n for n in names if n]
        for f in (e.get("same_file"), other.get("same_file")):
            if f:
                found.append(folder.parent / str(f))
        return found

    def give(keys, texts) -> None:
        got = tags_in(texts, tags)
        if not got:
            return
        for k in keys:
            for p in files(str(k)):
                if p.is_file():
                    have = out.setdefault(str(p), [])
                    have += [t for t in got if t not in have]
    for k, it in items.items():
        give([k], it.near)
    for k, lk in links.items():
        give((record.links.get(k) or {}).get("files") or [], lk.near)
    for gid, g in gals.items():
        give((record.galleries.get(gid) or {}).get("files") or [], g.get("near") or [])
    return out


def reactions(posts: list[dict]) -> dict[str, int]:
    """Post id → reaction score, for the posts a page read returned that hold something the downloader
    takes (a chatty thread's other posts aren't worth keeping). A post without a reactions bar (-1: the
    page didn't show one) is left out — that's not a score of 0."""
    out: dict[str, int] = {}
    for p in posts or []:
        post = str(p.get("id") or "")
        try:
            n = int(p.get("reactions"))
        except (TypeError, ValueError):
            continue
        if post and n >= 0 and any(is_link(str(u)) for u in p.get("urls") or []):
            out[post] = n
    return out


# ----------------------------------------------------------------------------- the shared record


@dataclass
class Record:
    """`<person>/simpcity/.simpcity.json` — see the module notes. Shared with the iPhone app."""
    folder: Path
    items: dict[str, dict] = field(default_factory=dict)
    threads: dict[str, dict] = field(default_factory=dict)
    failed: dict[str, dict] = field(default_factory=dict)    # not downloaded yet: tried again by the next run
    links: dict[str, dict] = field(default_factory=dict)     # file-host links: what each held, whether it's done
    reactions: dict[str, dict] = field(default_factory=dict) # post id → {"score": n, "checked": when read}
    galleries: dict[str, dict] = field(default_factory=dict) # pixhost gallery id → url, post, posted, files (once listed)

    @property
    def file(self) -> Path:
        return self.folder / RECORD

    @classmethod
    def load(cls, folder: str | Path) -> "Record":
        rec = cls(Path(folder))
        rec.state = "missing"
        rec._merge(rec._read())
        return rec

    def _read(self) -> dict:
        """The record on the drive. One that can't be read (a save cut off by a pulled cable) is taken from the
        copy kept before the last save — `state` says so — rather than treated as "nothing downloaded yet"."""
        import net_fetch
        doc, self.state = net_fetch.load_json(self.file)
        return doc if doc.get("format") == FORMAT else {}

    def _merge(self, doc: dict) -> None:
        for k, v in (doc.get("items") or {}).items():
            if isinstance(v, dict) and k not in self.items:
                self.items[k] = v
        for k, v in (doc.get("failed") or {}).items():
            if isinstance(v, dict) and k not in self.failed:
                self.failed[k] = v
        for k in [k for k in self.failed if k in self.items]:
            del self.failed[k]
        for k, v in (doc.get("links") or {}).items():
            if not isinstance(v, dict):
                continue
            mine = self.links.get(k)
            # A link done on either side is done; otherwise the newer word on it stands.
            if mine is None or (v.get("done") and not mine.get("done")) or \
                    (bool(v.get("done")) == bool(mine.get("done")) and float(v.get("checked") or 0) > float(mine.get("checked") or 0)):
                self.links[k] = v
        for k, v in (doc.get("galleries") or {}).items():
            if not isinstance(v, dict):
                continue
            mine = self.galleries.get(k)
            # A gallery listed on either side is listed; otherwise the newer word on it stands.
            if mine is None or ("files" in v and "files" not in mine) or \
                    (("files" in v) == ("files" in mine) and float(v.get("checked") or 0) > float(mine.get("checked") or 0)):
                self.galleries[k] = v
        for k, v in (doc.get("reactions") or {}).items():
            if not isinstance(v, dict):
                continue
            mine = self.reactions.get(k)
            if mine is None or float(v.get("checked") or 0) > float(mine.get("checked") or 0):
                self.reactions[k] = v                  # the newer reading of a post stands
        for k, v in (doc.get("threads") or {}).items():
            if not isinstance(v, dict):
                continue
            mine = self.threads.get(k)
            if mine is None or float(v.get("checked") or 0) > float(mine.get("checked") or 0):
                self.threads[k] = {**(mine or {}), **v,
                                   "pages": max(int(v.get("pages") or 0), int((mine or {}).get("pages") or 0))}

    def has(self, key: str) -> bool:
        return key in self.items

    def add(self, item: Item, file: str, upscaled: bool = False, size: int = 0, sha256: str = "") -> None:
        """A file saved into the folder. For a video, `size`/`sha256` are those of the file as it was
        downloaded (before its date was written into it) — what another host's copy is compared with."""
        entry = {"file": file, "post": item.post, "posted": int(item.posted or 0), "at": int(time.time()), "made": MADE}
        if upscaled or self.items.get(item.key, {}).get("upscaled"):
            entry["upscaled"] = True
        if size:
            entry["size"] = int(size)
        if sha256:
            entry["sha256"] = sha256
        if item.via:
            entry["via"] = item.via
        if item.remote and item.remote.name:
            entry["name"] = item.remote.name
        self.items[item.key] = entry
        self.failed.pop(item.key, None)

    def refile(self, item: Item, file: str, upscaled: bool = False) -> None:
        """An earlier download brought up to the current rules (`fixes`): its name now, its post and date,
        the `made` mark — the rest of its entry (the size and hash it was downloaded with, the link it
        came from) kept, so the same video on another host is still recognised."""
        entry = dict(self.items.get(item.key) or {})
        entry.update({"file": file, "post": item.post or str(entry.get("post") or ""), "posted": int(item.posted or 0),
                      "made": MADE})
        entry.setdefault("at", int(time.time()))
        if upscaled:
            entry["upscaled"] = True
        self.items[item.key] = entry
        self.failed.pop(item.key, None)

    def add_same(self, item: Item, other: str) -> None:
        """A video that is one already downloaded (`other`'s key), on another host or link: done, not saved."""
        entry = {"same_as": other, "post": item.post, "posted": int(item.posted or 0), "at": int(time.time()), "made": MADE}
        if item.via:
            entry["via"] = item.via
        self.items[item.key] = entry
        self.failed.pop(item.key, None)

    def add_archive(self, item: Item, files: list[str], upscaled: list[str] | None = None, size: int = 0) -> None:
        """A zip downloaded and unpacked: the photos and videos it held, as saved into the folder (`files`;
        `file` stays empty — the zip itself isn't kept). Done: never downloaded again."""
        entry = {"file": "", "archive": True, "files": list(files), "post": item.post, "posted": int(item.posted or 0),
                 "at": int(time.time()), "made": MADE}
        if upscaled:
            entry["upscaled_files"] = list(upscaled)
        if size:
            entry["size"] = int(size)
        if item.via:
            entry["via"] = item.via
        if item.remote and item.remote.name:
            entry["name"] = item.remote.name
        self.items[item.key] = entry
        self.failed.pop(item.key, None)

    def add_present(self, item: Item, rel: str, how: str) -> None:
        """A video already in the person's folder (`rel`, from the person folder — any subfolder, and not one
        this record knows): done, not saved again. `how` says why it's taken for the same video."""
        self.items[item.key] = {"skipped": f"already in the folder as {rel}", "same_file": rel, "how": how,
                                "post": item.post, "posted": int(item.posted or 0), "at": int(time.time()), "made": MADE,
                                **({"via": item.via} if item.via else {})}
        self.failed.pop(item.key, None)

    def add_skipped(self, item: Item, why: str) -> None:
        """Nothing to keep (a file-host link that turned out not to be a video): done, never tried again."""
        self.items[item.key] = {"skipped": why, "post": item.post, "posted": int(item.posted or 0),
                                "at": int(time.time()), "made": MADE, **({"via": item.via} if item.via else {})}
        self.failed.pop(item.key, None)

    def file_of(self, key: str) -> str:
        """The file a key was saved as — following `same_as` to the copy kept."""
        e = self.items.get(key) or {}
        return str(e.get("file") or (self.items.get(str(e.get("same_as") or "")) or {}).get("file") or "")

    def misdated(self) -> bool:
        """Entries written while post times were misread (Oct 28: XenForo's `data-time` holds "12:34 PM",
        read as 12 seconds after 1970) — a full read of the thread recovers their dates."""
        return any(0 < float(v.get("posted") or 0) < MIN_POST for v in self.items.values())

    def redate(self, items: dict[str, Item], read_all: bool) -> None:
        """After reading the thread: a misread post time is replaced by the real one; when every page
        was read, one still unknown (its post is gone) becomes 0 — no date — so the thread isn't read
        from page 1 again for it."""
        for k, v in self.items.items():
            if 0 < float(v.get("posted") or 0) < MIN_POST:
                fresh = items.get(k)
                if fresh and fresh.posted >= MIN_POST:
                    v["posted"] = int(fresh.posted)
                elif read_all:
                    v["posted"] = 0

    def fixes(self, items: dict[str, Item], folder: str | Path, webm: bool = False) -> list[tuple[Item, str]]:
        """Downloaded files still in the folder that predate the current rules (`made`) — and, when `webm`
        (WebM can be converted here), every WebM, whichever app downloaded it: each with the best post
        date known — the one just read from the thread, else the recorded one if it's real."""
        try:
            present = set(os.listdir(folder))
        except OSError:
            return []
        out: list[tuple[Item, str]] = []
        for key, entry in sorted(self.items.items()):
            name = str(entry.get("file") or "")
            if not name or name not in present or \
                    (int(entry.get("made") or 0) >= MADE and
                     not (webm and name.lower().endswith(".webm") and entry.get("mp4") != "failed")):
                continue
            kind, _, ident = key.partition(":")
            fresh = items.get(key)
            recorded = float(entry.get("posted") or 0)
            posted = fresh.posted if fresh and fresh.posted >= MIN_POST else (recorded if recorded >= MIN_POST else 0)
            out.append((Item(kind, ident, fresh.link if fresh else page_link(kind, ident),
                             fresh.post if fresh else str(entry.get("post") or ""), posted), name))
        return out

    def note_failed(self, item: Item, skipped: bool = False) -> None:
        """Remembered so a later run tries it again even when it doesn't re-read the page it was on. A
        file-host video is tried again through its link (`via`), which stays not done. `skipped`: a video
        left alone because "Download videos" was off."""
        entry = {"link": item.link, "post": item.post, "posted": int(item.posted or 0)}
        if item.via:
            entry["via"] = item.via
        if skipped:
            entry["skipped"] = True
        self.failed[item.key] = entry

    def note_small(self, item: Item, size: int) -> None:
        """Left out for being under the run's smallest file size: kept for later (a run with a lower minimum
        gets it — and the iPhone, which has none) with its size, so a run with the same minimum leaves it
        alone without fetching it again (`too_small`)."""
        self.note_failed(item, skipped=True)
        self.failed[item.key]["small"] = int(size)

    def too_small(self, key: str, min_bytes: int) -> bool:
        """Known — from an earlier run — to be under `min_bytes`."""
        e = self.failed.get(key) or {}
        return bool(min_bytes and e.get("small") and int(e["small"]) < min_bytes)

    def retry_items(self, videos: bool = True, photos: bool = True) -> dict[str, Item]:
        out: dict[str, Item] = {}
        for k, v in self.failed.items():
            kind, _, ident = k.partition(":")
            if (kind == "turbo" and not videos) or (kind in IMAGE_KINDS and not photos):
                continue
            link = str(v.get("link") or page_link(kind, ident))
            if kind in ("goonbox", "turbo", "pixhost") and ident and link and k not in self.items:
                out[k] = Item(kind, ident, link, str(v.get("post") or ""), float(v.get("posted") or 0))
        return out

    # -- file-host links

    def links_todo(self, found: dict[str, fh.Link], videos: bool, again: bool) -> list[fh.Link]:
        """The file-host links to list this run: the ones the pages read hold that aren't done (all of
        them when `again` — a folder can gain files), plus every earlier one not done. With videos off
        none are listed; the ones found are noted (`skipped`) so a later run with videos on gets them.
        A link listed before zips were downloaded (`LINK_RULES`) that held nothing is listed once more."""
        out: dict[str, fh.Link] = {}
        for k, e in self.links.items():
            if e.get("done") and not e.get("files") and not e.get("gone") and \
                    int(e.get("rules") or 1) < LINK_RULES and videos:
                e["done"] = False                  # (held no video then — it may hold a zip)
        for k, lk in found.items():
            e = self.links.get(k)
            if not videos:
                if e is None:
                    self.links[k] = {"url": lk.url, "post": lk.post, "posted": int(lk.posted or 0), "done": False,
                                     "skipped": True, "checked": int(time.time())}
                continue
            if e and e.get("done") and not again:
                continue
            if e is None or e.get("skipped"):
                # Noted now, so a run stopped before it's listed still lists it next time.
                self.links[k] = {"url": lk.url, "post": lk.post, "posted": int(lk.posted or 0), "done": False,
                                 "checked": int(time.time())}
            out[k] = lk
        if videos:
            vias = {str(v.get("via")) for v in self.failed.values() if v.get("via")}
            for k, e in self.links.items():
                if k in out or (e.get("done") and k not in vias):
                    continue
                lk = fh.classify(str(e.get("url") or ""))
                if lk and lk.key == k:
                    lk.post, lk.posted = str(e.get("post") or ""), float(e.get("posted") or 0)
                    out[k] = lk
        return sorted(out.values(), key=lambda lk: (lk.posted or 0, lk.key))

    def note_link(self, lk: fh.Link, files: list[str], why: str = "", gone: bool = False) -> None:
        """What a link held (its videos' keys) — done once every one is in `items`; a dead link is done.
        A video that failed before and the link no longer holds (or the link is gone) is done too: there's
        nothing left to fetch."""
        if not why:
            for k, v in list(self.failed.items()):
                if v.get("via") == lk.key and (gone or k not in files):
                    self.items[k] = {"skipped": "its link is gone" if gone else "no longer in its link", "via": lk.key,
                                     "post": str(v.get("post") or ""), "posted": int(v.get("posted") or 0),
                                     "at": int(time.time()), "made": MADE}
                    del self.failed[k]
        self.links[lk.key] = {"url": lk.url, "post": lk.post, "posted": int(lk.posted or 0), "files": files,
                              "done": gone or (not why and all(f in self.items for f in files)),
                              "checked": int(time.time()), "rules": LINK_RULES,
                              **({"why": why} if why else {}), **({"gone": True} if gone else {})}

    def settle_links(self) -> None:
        """At the end of a run: a link is done when everything it held is."""
        for e in self.links.values():
            if not e.get("done") and not e.get("why") and not e.get("skipped") and "files" in e:
                e["done"] = all(f in self.items for f in e["files"])

    def note_thread(self, base: str, title: str, pages: int, hosts: bool = False, resume: int = 0) -> None:
        """`resume`: a read from page 1 that stopped short (rate-limited, stopped) — the last page it read,
        where the next run carries on; 0 once a read gets to the end."""
        t = self.threads.get(base, {})
        self.threads[base] = {**t, "title": title or t.get("title", ""), "pages": max(pages, int(t.get("pages") or 0)),
                              "checked": int(time.time())}
        if hosts:
            self.threads[base]["hosts"] = HOSTS_READ
        if resume:
            self.threads[base]["resume"] = int(resume)
        else:
            self.threads[base].pop("resume", None)

    def full_read(self, base: str, videos: bool = False) -> bool:
        """Whether this run reads the thread from page 1 (or carries on such a read): while any entry's date
        was misread, or when the thread was last read before file-host links were collected and videos
        are wanted, or when an earlier read from page 1 stopped short."""
        t = self.threads.get(base, {})
        return self.misdated() or bool(t.get("resume")) or (videos and int(t.get("hosts") or 0) < HOSTS_READ)

    def start_page(self, base: str, videos: bool = False) -> int:
        """Where a run picks the thread up: the last page read (it may have grown since) — or, for a read
        from page 1 (`full_read`), page 1, or the page an earlier one stopped at."""
        t = self.threads.get(base, {})
        if self.full_read(base, videos):
            return max(1, int(t.get("resume") or 1))
        return max(1, int(t.get("pages") or 1))

    # -- pixhost galleries

    def galleries_todo(self, found: dict[str, dict]) -> list[tuple[str, dict]]:
        """The galleries to list this run: the ones the pages read link that were never listed, plus every
        earlier one whose listing failed (it's tried again even when its page isn't read again)."""
        out: dict[str, dict] = {}
        for k, g in found.items():
            if "files" not in self.galleries.get(k, {}):
                out[k] = g
        for k, g in self.galleries.items():
            if "files" not in g and k not in out:
                out[k] = {"url": g.get("url") or f"https://pixhost.cc/gallery/{k}", "post": str(g.get("post") or ""),
                          "posted": float(g.get("posted") or 0)}
        return sorted(out.items(), key=lambda kv: (kv[1].get("posted") or 0, kv[0]))

    def note_gallery(self, gid: str, g: dict, files: list[str] | None, why: str = "") -> None:
        """What a gallery held (its images' keys) — or, when it couldn't be listed, why (listed next run)."""
        entry = {"url": g.get("url", ""), "post": str(g.get("post") or ""), "posted": int(g.get("posted") or 0),
                 "checked": int(time.time())}
        if files is not None and not why:
            entry["files"] = list(files)
        else:
            entry["why"] = why or "couldn't be listed"
        self.galleries[gid] = entry

    # -- reaction scores

    def note_reactions(self, scores: dict[str, int], when: float | None = None) -> None:
        """Post id → score, as just read from the thread."""
        at = int(when if when is not None else time.time())
        for post, n in scores.items():
            self.reactions[str(post)] = {"score": int(n), "checked": at}

    def scores(self) -> dict[str, int]:
        """File name → reaction score: its post's — the highest, when the same file came from more than one
        post (a video on two hosts, posted twice). A file whose post wasn't read has none."""
        out: dict[str, int] = {}
        for key, entry in self.items.items():
            r = self.reactions.get(str(entry.get("post") or ""))
            if not r:
                continue
            # a zip's photos and videos all take its post's score
            names = [str(f) for f in entry.get("files") or []] or [self.file_of(key)]
            try:
                n = int(r.get("score") or 0)
            except (TypeError, ValueError):
                continue
            for name in names:
                if name and n > out.get(name, -1):
                    out[name] = n
        return out

    def posts(self) -> set[str]:
        """The posts the downloads came from (what "Get Reaction Scores" wants a score for)."""
        return {str(e.get("post")) for e in self.items.values()
                if e.get("post") and (e.get("file") or e.get("files") or e.get("same_as"))}

    def last_thread(self) -> str | None:
        if not self.threads:
            return None
        return max(self.threads.items(), key=lambda kv: float(kv[1].get("checked") or 0))[0]

    def save(self) -> None:
        """Writes the record, merged with whatever is on the drive now (the other app may have added
        to it). Raises OSError when the drive can't be written."""
        self._merge(self._read())
        doc = {"format": FORMAT, "version": VERSION, "updated": int(time.time()), "by": app_identity.APP_NAME,
               "threads": dict(sorted(self.threads.items())), "items": dict(sorted(self.items.items())),
               "failed": dict(sorted(self.failed.items())), "links": dict(sorted(self.links.items())),
               "reactions": dict(sorted(self.reactions.items())), "galleries": dict(sorted(self.galleries.items()))}
        import net_fetch
        net_fetch.keep_backup(self.file)               # the last good record, should this save be cut off
        write_file(self.file, json.dumps(doc, ensure_ascii=False, indent=1).encode("utf-8"))


_scores: dict[str, tuple[tuple | None, float, dict[str, int]]] = {}
_scores_lock = threading.Lock()
SCORES_RECHECK = 2.0          # seconds a folder's scores are trusted before its record is looked at again


def folder_scores(folder: str | Path) -> dict[str, int]:
    """File name → reaction score for the files in `folder`, from its SimpCity record ({} when it has none)
    — read once, and again only when the record changes (looked at no more than every `SCORES_RECHECK` s,
    so sorting a big folder doesn't stat the record per file)."""
    key = str(folder)
    now = time.monotonic()
    with _scores_lock:
        hit = _scores.get(key)
    if hit and now - hit[1] < SCORES_RECHECK:
        return hit[2]
    try:
        st = os.stat(os.path.join(key, RECORD))
        stamp: tuple | None = (st.st_mtime_ns, st.st_size)
    except OSError:
        stamp = None
    if hit and hit[0] == stamp:
        scores = hit[2]
    else:
        scores = Record.load(key).scores() if stamp else {}
    with _scores_lock:
        _scores[key] = (stamp, now, scores)
    return scores


def score_of(path: str | Path) -> int | None:
    """A downloaded file's reaction score, or None when there's none (not from SimpCity, or not read)."""
    folder, name = os.path.split(str(path))
    return folder_scores(folder).get(name)


def forget_scores(folder: str | Path | None = None) -> None:
    """Read the record again next time (after a run wrote it)."""
    with _scores_lock:
        if folder is None:
            _scores.clear()
        else:
            _scores.pop(str(folder), None)


# ----------------------------------------------------------------------------- zips from file hosts

UNPACK_EXTS = IMAGE_EXTS | VIDEO_EXTS | {"heif", "bmp", "tif", "tiff"}
MAX_UNPACKED = 64 * 1024 ** 3             # bytes a zip may unpack to (a zip bomb is refused, not filled)
MAX_RATIO = 400                           # …or a member that claims to grow more than this


class Unpacked(NamedTuple):
    name: str                             # where it was in the zip ("photos/IMG_1.jpg")
    path: str                             # where it was taken out to (a work folder on the Mac)
    stem: str                             # the file name it gets in the folder, without the extension


def member_stem(zip_stem: str, inner: str, taken: set[str]) -> str:
    """`<zip's stem>-<its path in the zip>`: folders joined with "_", made safe, kept unique in the zip."""
    base = os.path.splitext(inner)[0].replace("\\", "/").strip("/").replace("/", "_")
    base = re.sub(r'[^\w.\- ()]+', "_", base).strip(" ._") or "file"
    stem = f"{zip_stem}-{base}"
    while len(stem.encode("utf-8")) > 200:               # bytes, not characters: a name may hold 255 of them
        stem = stem[:-1]
    out, n = stem, 2
    while out.lower() in taken:
        out = f"{stem} {n}"
        n += 1
    taken.add(out.lower())
    return out


def unpack(zip_path: str, work: str, zip_stem: str, depth: int = 0) -> tuple[list[Unpacked], list[str]]:
    """The photos and videos in a zip (and in zips inside it, one level down), taken out into `work`.
    Never outside it (only the member's file name is used — no "../" paths), never an encrypted member,
    nothing past `MAX_UNPACKED` or a member that would grow more than `MAX_RATIO`×. Returns (what was taken
    out, notes on what wasn't)."""
    import zipfile
    got: list[Unpacked] = []
    notes: list[str] = []
    taken: set[str] = set()
    try:
        zf = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError) as e:
        return [], [f"not a zip that opens ({e})"]
    with zf:
        total = 0
        skipped_other = 0
        for info in zf.infolist():
            name = info.filename
            base = os.path.basename(name.replace("\\", "/"))
            if info.is_dir() or not base or base.startswith(("._", ".")) or "__MACOSX/" in name:
                continue
            ext = base.rsplit(".", 1)[-1].lower() if "." in base else ""
            if ext == "zip" and depth == 0:
                inner_zip = os.path.join(work, f"inner-{len(got)}-{len(notes)}.zip")
                try:
                    with zf.open(info) as src, open(inner_zip, "wb") as dst:
                        shutil.copyfileobj(src, dst, 1 << 20)
                    more, more_notes = unpack(inner_zip, work, zip_stem + "-" + os.path.splitext(base)[0][:40], depth + 1)
                    got += more
                    notes += more_notes
                finally:
                    try:
                        os.remove(inner_zip)
                    except OSError:
                        pass
                continue
            if ext not in UNPACK_EXTS:
                skipped_other += 1
                continue
            if info.flag_bits & 0x1:
                notes.append(f"{name}: encrypted (needs a password) — left in the zip")
                continue
            if info.compress_size and info.file_size / max(info.compress_size, 1) > MAX_RATIO and info.file_size > 50_000_000:
                notes.append(f"{name}: claims to unpack to {info.file_size:,} bytes from {info.compress_size:,} — left alone")
                continue
            total += info.file_size
            if total > MAX_UNPACKED:
                notes.append(f"stopped at {name}: over {MAX_UNPACKED // 1024 ** 3} GB unpacked")
                break
            stem = member_stem(zip_stem, name, taken)
            # a name of its own in the work folder (a zip inside this one unpacks into the same folder)
            out = os.path.join(work, f"{depth}-{len(got)}-{os.urandom(4).hex()}.{ext}")
            try:
                with zf.open(info) as src, open(out, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
            except (zipfile.BadZipFile, OSError, RuntimeError, EOFError) as e:
                notes.append(f"{name}: couldn't be taken out ({e})")
                try:
                    os.remove(out)
                except OSError:
                    pass
                continue
            got.append(Unpacked(name, out, stem))
        if skipped_other:
            notes.append(f"{skipped_other} other file{'s' if skipped_other != 1 else ''} (not photos or videos) left in the zip")
    return got, notes


def files_by_id(folder: str | Path) -> dict[str, str]:
    """`<id>` → file name for what's already in the folder (its downloads are named `<id>.<ext>`)."""
    out: dict[str, str] = {}
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for n in names:
        if n.startswith(".") or "." not in n:
            continue
        stem, ext = n.rsplit(".", 1)
        if ext.lower() in IMAGE_EXTS or ext.lower() in VIDEO_EXTS:
            out.setdefault(stem, n)
    return out


def todo(items: dict[str, Item], record: Record, folder: str | Path, videos: bool = True, photos: bool = True,
         min_bytes: int = 0) -> tuple[list[Item], int]:
    """The items still to download — what the pages read hold plus what failed last time — and how many
    the folder already had without the record knowing (those are added to the record — they're done).
    With videos off, turbo's are noted for later instead; with photos off ("Videos only"), goonbox's and
    pixhost's. One an earlier run found under the smallest size (`min_bytes`) is left noted, not fetched."""
    for k, it in record.retry_items(videos, photos).items():
        items.setdefault(k, it)
    on_disk = files_by_id(folder)
    left: list[Item] = []
    adopted = 0
    for item in items.values():
        if record.has(item.key):
            continue
        if item.stem in on_disk:
            record.add(item, on_disk[item.stem])
            adopted += 1
            continue
        if (item.video and not videos) or (item.photo and not photos):
            if item.key not in record.failed:
                record.note_failed(item, skipped=True)
            continue
        if record.too_small(item.key, min_bytes):
            continue
        left.append(item)
    left.sort(key=lambda i: (i.posted or 0, i.key))
    return left, adopted


class Planned(NamedTuple):
    left: list[Item]       # to download
    adopted: int           # already in the folder under its own name
    same: int              # the same as one downloaded before
    small: int = 0         # under the smallest size (noted for later)
    present: int = 0       # already in the person's folder (`FolderVideos`)
    later: int = 0         # zips, kept for a run with photos on


def host_items(listed: list[tuple[fh.Link, list[fh.Remote]]], record: Record, folder: str | Path,
               dedup: "Dedup", photos: bool = True, min_bytes: int = 0,
               present: "FolderVideos | None" = None) -> Planned:
    """The file-host videos still to download, from the links listed this run (one item per file, the
    copy on the preferred host first). A video the record has, or the folder holds, is done; one the
    host says is the same size (or SHA-256) as one already downloaded is recorded as that one; one the
    same size as another to download this run waits on it (`Dedup.wait`) — fetched only if that fails.
    A video the host says is under `min_bytes` is noted for later; one exactly the size of a video already in
    the person's folder (`present`) is recorded as that one; with photos off, a zip waits (it holds photos
    too — its link stays not done, so a run with photos on lists it again)."""
    on_disk = files_by_id(folder)
    seen: dict[str, Item] = {}
    for lk, remotes in listed:
        for r in remotes:
            it = Item(r.host, r.fid, r.page or r.url or lk.url, lk.post, lk.posted, remote=r, via=lk.key,
                      near=list(lk.near))
            have = seen.get(it.key)
            if have is not None:
                it.near = _joined(have.near, it.near)
                have.near = it.near
            if have is None or (it.posted and (not have.posted or it.posted < have.posted)):
                seen[it.key] = it
    # A locked pixeldrain file (its hotlink captcha) comes last: any other host's copy is fetched instead.
    ordered = sorted(seen.values(), key=lambda i: (99 if i.remote and i.remote.locked else fh.PREFERENCE.get(i.kind, 9),
                                                   i.posted or 0, i.key))
    left: list[Item] = []
    adopted = same = small = here = later = 0
    locked_sizes: dict[int, str] = {}
    for it in ordered:
        if record.has(it.key):
            continue
        if it.stem in on_disk:
            record.add(it, on_disk[it.stem])
            adopted += 1
            continue
        r = it.remote
        if it.archive and not photos:
            later += 1
            continue
        if min_bytes and not it.archive and ((r and r.size and r.size < min_bytes) or record.too_small(it.key, min_bytes)):
            if r and r.size:
                record.note_small(it, r.size)
            small += 1
            continue
        if present and r and r.size and not it.archive and (rel := present.exact(r.size)):
            record.add_present(it, rel, "the same size")
            here += 1
            continue
        if it.archive:                            # a zip: never "the same as" a video — its contents are checked
            left.append(it)                       # one by one once it's unpacked
            continue
        if r and r.locked:
            # Never claims a size: a copy that turns up elsewhere (turbo, a browser-read host) still wins.
            other = dedup.peek_hash(r.sha256) or dedup.peek(r.size) or \
                (locked_sizes.get(r.size) if r.size >= Dedup.MIN_SIZE else None)
            if other and record.has(other):
                record.add_same(it, other)
                same += 1
            elif other:
                dedup.wait(other, it)
            else:
                if r.size >= Dedup.MIN_SIZE:
                    locked_sizes[r.size] = it.key
                left.append(it)
            continue
        other = (dedup.match_hash(it.key, r.sha256) if r and r.sha256 else None) or \
                (dedup.claim(it.key, r.size) if r and r.size else None)
        if other and record.has(other):
            record.add_same(it, other)
            same += 1
        elif other:
            dedup.wait(other, it)
        else:
            left.append(it)
    left.sort(key=lambda i: (i.posted or 0, i.key))
    return Planned(left, adopted, same, small, here, later)


class Skip(Exception):
    """A download not to keep, known as it starts or once it's in."""


class Duplicate(Skip):
    """The same video as `other` (another host's copy, or one downloaded before)."""

    def __init__(self, other: str) -> None:
        super().__init__(f"the same video as {other}")
        self.other = other


class NotVideo(Skip):
    """A file-host link that turned out to be something other than a video."""


class TooSmall(Skip):
    """Under the run's smallest file size — as downloaded, or as it would be saved (`after`: "as an MP4", a WebM
    whose MP4 came out smaller)."""

    def __init__(self, size: int, after: str = "") -> None:
        super().__init__(megabytes(size) + (f" {after}" if after else ""))
        self.size = int(size)


class InFolder(Skip):
    """A video already in the person's folder (`rel`), told by `how`."""

    def __init__(self, rel: str, how: str) -> None:
        super().__init__(f"already in the folder as {rel} ({how})")
        self.rel, self.how = rel, how


MB = 1_000_000          # a megabyte as Finder counts it (the smallest-size box is read in these)


def megabytes(n: int) -> str:
    return f"{n / MB:,.1f} MB" if n < 10 * MB else f"{n / MB:,.0f} MB"


def video_shape(path: str | Path) -> tuple[float | None, tuple[int, int] | None]:
    """(length in seconds, (short side, long side)) of a video — read from an MP4/MOV's own boxes, else asked of
    ffprobe when it's installed; None for what can't be told."""
    path = str(path)
    length, sides = None, None
    try:
        import media_info
        info = media_info.video_info(path)
        if info.get("duration") and float(info["duration"]) > 0:
            length = float(info["duration"])
        if info.get("width") and info.get("height"):
            sides = tuple(sorted((int(info["width"]), int(info["height"]))))
    except Exception:  # noqa: BLE001 — a file the reader can't take
        pass
    if length is None:
        try:
            import video_tools
            d = float(video_tools.probe(path).get("duration") or 0)
            length = d if d > 0 else None
        except Exception:  # noqa: BLE001 — no ffprobe
            pass
    return length, sides


class FolderVideos:
    """The videos already in a person's folder — every subfolder too (Instagram, TikTok, …), hidden folders left
    out — that the SimpCity record doesn't know (its own downloads are `Dedup`'s): what a video download is
    checked against, so one already here isn't saved twice.

    As a download starts, by its exact size (from 1 MB — the same rule as `Dedup`); once it's in, by **size and
    length**: a size within `NEAR_SIZE` and a length within `NEAR_LENGTH` s (a host that re-saved or remuxed the
    file changes a few bytes, never the length) — and, when both can be read, the same picture size. Lengths are
    read only for the videos whose size is near, never for the whole folder. Thread-safe."""

    NEAR_SIZE = 0.01
    NEAR_LENGTH = 0.1

    def __init__(self, root: str | Path, files: list[tuple[int, str]]) -> None:
        self.root = Path(root)
        self.lock = threading.Lock()
        self.files = sorted(files)                     # (size, path)
        self.shapes: dict[str, tuple] = {}

    @classmethod
    def scan(cls, root: str | Path, known: set[str] = frozenset(), stop=None) -> "FolderVideos":
        """Every video under `root` but the paths in `known` (the record's own files) — sizes only."""
        files: list[tuple[int, str]] = []
        for top, dirs, names in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            if stop and stop():
                break
            for n in names:
                if n.startswith(".") or "." not in n or n.rsplit(".", 1)[1].lower() not in VIDEO_EXTS:
                    continue
                p = os.path.join(top, n)
                if p in known:
                    continue
                try:
                    files.append((os.path.getsize(p), p))
                except OSError:
                    continue
        return cls(root, files)

    def __len__(self) -> int:
        return len(self.files)

    def rel(self, path: str) -> str:
        try:
            return os.path.relpath(path, self.root)
        except ValueError:
            return path

    def exact(self, size: int | None) -> str | None:
        """A video here of exactly `size` bytes (from 1 MB up), as a path from the person folder."""
        if not size or size < Dedup.MIN_SIZE:
            return None
        import bisect
        with self.lock:
            i = bisect.bisect_left(self.files, (int(size), ""))
            if i < len(self.files) and self.files[i][0] == int(size):
                return self.rel(self.files[i][1])
        return None

    def _shape(self, path: str) -> tuple:
        with self.lock:
            got = self.shapes.get(path)
        if got is None:
            got = video_shape(path)
            with self.lock:
                self.shapes[path] = got
        return got

    def same(self, path: str | Path, size: int) -> tuple[str, str] | None:
        """The video here that a download (`path`, `size` bytes) is — (path from the person folder, how it was
        told) — or None."""
        if (rel := self.exact(size)):
            return rel, "the same size"
        import bisect
        lo, hi = size * (1 - self.NEAR_SIZE), size * (1 + self.NEAR_SIZE)
        with self.lock:
            i = bisect.bisect_left(self.files, (int(lo), ""))
            me = os.path.abspath(str(path))
            near = []
            for s, p in self.files[i:]:
                if s > hi:
                    break
                if os.path.abspath(p) != me:
                    near.append(p)
        if not near:
            return None
        length, sides = video_shape(path)
        if length is None:
            return None                                # a length can't be told: never taken for the same
        for p in near:
            other_len, other_sides = self._shape(p)
            if other_len is None or abs(other_len - length) > self.NEAR_LENGTH:
                continue
            if sides and other_sides and sides != other_sides:
                continue
            return self.rel(p), f"the same length, {length:,.1f} s, and nearly the same size"
        return None

    def add(self, path: str | Path) -> None:
        """A video just saved joins (so two downloads of one run are compared too)."""
        import bisect
        try:
            size = os.path.getsize(path)
        except OSError:
            return
        with self.lock:
            bisect.insort(self.files, (size, str(path)))


class Dedup:
    """Which videos are which: by the exact size of the file as downloaded, and its SHA-256. A size is
    only trusted from 1 MB up (two different videos of one exact size that big don't happen). Thread-
    safe — the download lanes check sizes as downloads start, on worker threads. `waiting` holds the
    copies waiting on another to download (`wait`); they're recorded as it if it's saved, and tried
    themselves if it fails (`release`)."""

    MIN_SIZE = 1 << 20

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.sizes: dict[int, str] = {}
        self.hashes: dict[str, str] = {}
        self.waiting: dict[str, list[Item]] = {}
        self.lost: set[str] = set()          # downloads that failed this run

    def seed(self, record: Record, folder: str | Path) -> None:
        """What's downloaded already: the recorded sizes and hashes — and, for videos recorded before
        these were kept, the size of the file in the folder (right whenever its own date was kept)."""
        folder = Path(folder)
        for k, v in record.items.items():
            name = str(v.get("file") or "")
            if not name or not is_video(name):
                continue
            size = int(v.get("size") or 0)
            if not size:
                try:
                    size = os.path.getsize(folder / name)
                except OSError:
                    size = 0
            if size >= self.MIN_SIZE:
                self.sizes.setdefault(size, k)
            if v.get("sha256"):
                self.hashes.setdefault(str(v["sha256"]).lower(), k)

    def claim(self, key: str, size: int | None) -> str | None:
        """The key of a video already this size (downloaded or on its way) — else `size` is `key`'s."""
        if not size or size < self.MIN_SIZE:
            return None
        with self.lock:
            other = self.sizes.get(int(size))
            if other and other != key:
                return other
            self.sizes[int(size)] = key
            return None

    def match_hash(self, key: str, sha: str) -> str | None:
        if not sha:
            return None
        with self.lock:
            other = self.hashes.get(sha.lower())
            if other and other != key:
                return other
            self.hashes[sha.lower()] = key
            return None

    def peek(self, size: int | None) -> str | None:
        """The key of a video already this size, without claiming the size."""
        if not size or size < self.MIN_SIZE:
            return None
        with self.lock:
            return self.sizes.get(int(size))

    def peek_hash(self, sha: str) -> str | None:
        if not sha:
            return None
        with self.lock:
            return self.hashes.get(sha.lower())

    def note_size(self, key: str, size: int) -> None:
        """A downloaded video's size, for the copies still to come (a match found once it's in is by its
        hash, never its size alone)."""
        if size >= self.MIN_SIZE:
            with self.lock:
                self.sizes.setdefault(int(size), key)

    def wait(self, other: str, item: Item) -> bool:
        """`item` is the same video as `other`, still on its way: it waits for `other`'s outcome. False
        when `other` already failed (then `item` should be tried itself)."""
        with self.lock:
            if other in self.lost:
                return False
            self.waiting.setdefault(other, []).append(item)
            return True

    def settle(self, key: str, ok: bool) -> list[Item]:
        """`key`'s download ended: the copies that waited on it. When it failed, its size and hash are
        let go — the copies are tried instead (the first one to start takes them)."""
        with self.lock:
            waiters = self.waiting.pop(key, [])
            if not ok:
                self.lost.add(key)
                for s in [s for s, k in self.sizes.items() if k == key]:
                    del self.sizes[s]
                for h in [h for h, k in self.hashes.items() if k == key]:
                    del self.hashes[h]
            return waiters

    def left_waiting(self) -> list[Item]:
        with self.lock:
            out = [it for its in self.waiting.values() for it in its]
            self.waiting.clear()
            return out


def file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(4 << 20):
            h.update(chunk)
    return h.hexdigest()


# ----------------------------------------------------------------------------- writing to the drive


def _on_exfat(path: str) -> bool:
    try:
        import spare_folders
        return spare_folders.on_exfat(path)
    except Exception:
        return False


def make_folder(path: str | Path) -> None:
    """The simpcity folder — from a spare on an exFAT drive (CLAUDE.md #12), a plain mkdir otherwise."""
    p = Path(path)
    if p.is_dir():
        return
    try:
        import spare_folders
        if spare_folders.make_dir(str(p)):
            return
    except Exception:
        pass
    p.mkdir(parents=True, exist_ok=True)


def write_file(dest: Path, data: bytes) -> None:
    """Small file onto the drive: in place on exFAT (no rename, no fsync), temp → fsync → rename elsewhere."""
    if _on_exfat(str(dest.parent)):
        with open(dest, "wb") as f:
            f.write(data)
        return
    tmp = dest.parent / f".{dest.name}.saving"
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, dest)


def human_size(path: str | Path) -> str:
    try:
        n = float(os.path.getsize(path))
    except OSError:
        return "?"
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{int(n)} bytes" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return "?"


# ----------------------------------------------------------------------------- the Mac's temporary folder

# Every download lands in a temporary folder on the Mac first, then is copied to the drive (`place`). What was left
# there — a failed or stopped download's piece (a half video can be gigabytes), a window closed mid-run, a quit or a
# crash — used to stay until macOS cleared it, which it may not do for days: 20 GB was seen (Dec 21). These are the
# downloaders' own folders, by the names they're made with; nothing else is ever touched.
TEMP_PREFIXES = ("simpcity-", "link-download-", "photo-browser-threads-", "photo-browser-depop-", "wearehairy-")
LIVE_TEMP: set[str] = set()            # this run of the app's folders still in use (never swept)


def _tree_size_and_age(path: str) -> tuple[int, float]:
    """(bytes inside, seconds since anything in it last changed)."""
    total, newest = 0, 0.0
    try:
        newest = os.stat(path).st_mtime
    except OSError:
        return 0, 0.0
    for root, _dirs, files in os.walk(path):
        for n in files:
            try:
                st = os.stat(os.path.join(root, n))
            except OSError:
                continue
            total += st.st_size
            newest = max(newest, st.st_mtime)
    return total, time.time() - newest


def sweep_temp(idle: float = 600.0) -> tuple[int, int]:
    """Deletes the downloaders' leftover temporary folders — not one this run of the app is using, nor one anything
    has written to in the last `idle` seconds (another copy of the app could be downloading into it). Returns
    (folders removed, bytes freed)."""
    import tempfile
    base = tempfile.gettempdir()
    removed = freed = 0
    try:
        names = os.listdir(base)
    except OSError:
        return 0, 0
    for n in names:
        p = os.path.join(base, n)
        if not n.startswith(TEMP_PREFIXES) or p in LIVE_TEMP or not os.path.isdir(p) or os.path.islink(p):
            continue
        size, age = _tree_size_and_age(p)
        if age < idle:
            continue
        shutil.rmtree(p, ignore_errors=True)
        if not os.path.exists(p):
            removed += 1
            freed += size
    return removed, freed


def empty_dir(path: str | Path) -> int:
    """Everything inside `path` deleted, the folder kept (a window's temporary folder between runs). Bytes freed."""
    freed = 0
    try:
        names = os.listdir(path)
    except OSError:
        return 0
    for n in names:
        p = os.path.join(path, n)
        try:
            if os.path.isdir(p) and not os.path.islink(p):
                freed += _tree_size_and_age(p)[0]
                shutil.rmtree(p, ignore_errors=True)
            else:
                freed += os.path.getsize(p)
                os.remove(p)
        except OSError:
            pass
    return freed


def place(src: str | Path, folder: str | Path, name: str) -> Path:
    """Moves a finished download from the Mac's temp folder into the drive folder under `name`
    (never over an existing file). Copy-then-delete: the temp folder is on another volume."""
    folder = Path(folder)
    dest = folder / name
    if dest.exists():
        stem, ext = os.path.splitext(name)
        n = 2
        while (folder / f"{stem} {n}{ext}").exists():
            n += 1
        dest = folder / f"{stem} {n}{ext}"
    import net_fetch
    net_fetch.put(src, dest, _on_exfat(str(folder)))      # whole or not there: a failed copy leaves no partial
    st = os.stat(src)
    os.utime(dest, (st.st_atime, st.st_mtime))
    try:
        os.remove(src)
    except OSError:
        pass
    return dest


# ----------------------------------------------------------------------------- fetching a file


# The image servers (simp*.cuckcapital.cr) refuse a request without a Referer — 403 {"message": "not
# allowed"} — and serve the original to one with goonbox's (checked Oct 28: no signature needed).
REFERER = "https://goonbox.cr/"
REFERER_HOSTS = ("cuckcapital.cr",)

_SSL = None


def ssl_context():
    """HTTPS checks against the usual certificates — and, for a Python with none of its own (the
    python.org installer before "Install Certificates"), the Mac's (`/etc/ssl/cert.pem`)."""
    global _SSL
    if _SSL is None:
        import ssl
        ctx = ssl.create_default_context()
        if not ctx.cert_store_stats().get("x509_ca"):
            for bundle in ("/etc/ssl/cert.pem", "/usr/local/etc/openssl/cert.pem", "/opt/homebrew/etc/openssl@3/cert.pem"):
                if os.path.exists(bundle):
                    ctx.load_verify_locations(bundle)
                    break
            else:
                try:
                    import certifi
                    ctx.load_verify_locations(certifi.where())
                except ImportError:
                    pass
        _SSL = ctx
    return _SSL


BUSY_WAITS = (5, 15, 40)          # seconds before asking a busy server again (503, 429, 502, 504)


# ----------------------------------------------------------------------------- how many downloads per site

ALL_AT_ONCE = 14          # downloads under way at once, every site together (Dec 21; was 8 lanes that each
                          # also resolved, so fewer were really downloading)

# Per site: (downloads at once to start with, the most it may grow to, seconds between two starts). The file
# hosts that limit hardest start low; image CDNs, whose files are small, start higher. Keyed by `Item.kind`.
SITE_POLICY: dict[str, tuple[int, int, float]] = {
    "goonbox": (6, 12, 0.12), "pixhost": (4, 8, 0.25), "turbo": (4, 8, 0.4),
    "pixeldrain": (2, 3, 1.0), "gofile": (1, 2, 2.0), "bunkr": (2, 4, 0.75), "cyberdrop": (2, 4, 0.75),
    "filester": (2, 3, 1.0), "fileditch": (2, 3, 1.0),
}
SITE_DEFAULT = (2, 4, 0.5)
COOL_FIRST, COOL_MOST = 10.0, 120.0      # seconds a site is left alone after it says it's busy (doubling)
RATE_WINDOW = 90.0                       # seconds of finished downloads a site's speed is measured over


class _Site:
    def __init__(self, policy: tuple[int, int, float]) -> None:
        self.limit, self.most, self.gap = policy
        self.active = 0
        self.last_start = 0.0
        self.cool_until = 0.0
        self.cool = COOL_FIRST
        self.streak = 0                  # good downloads since the limit last changed
        self.fails = 0                   # failures in a row that weren't "busy"
        self.ceiling: int | None = None  # where more at once stopped adding speed
        self.rate_at: dict[int, float] = {}
        self.done: list[tuple[float, float, int]] = []   # (finished, took, bytes)

    def rate(self, now: float) -> float:
        """Bytes a second this site has delivered lately, all its downloads together."""
        recent = [(t, took, n) for t, took, n in self.done if now - t <= RATE_WINDOW]
        self.done = recent
        if len(recent) < 2:
            return 0.0
        start = min(t - took for t, took, _n in recent)
        span = max(1.0, now - start)
        return sum(n for _t, _took, n in recent) / span


class SiteGates:
    """How many files each site downloads at once, learnt as the run goes (Dec 21) — the reading of SimpCity's
    pages isn't touched; this is only the downloads once their addresses are known.

    - **Per site, not overall**: goonbox's image CDN, turbo, pixeldrain, gofile… each its own number at once and
      its own least gap between two starts (`SITE_POLICY`), with `ALL_AT_ONCE` over them all. The scheduler
      starts whatever site has room, so one slow host never holds up the others.
    - **Grows while it pays**: after 3 × its number of downloads in a row with no "busy", a site gets one more —
      but only while its speed (bytes a second over the last `RATE_WINDOW`, every download of it together) went
      up by a tenth with the last one added; when it didn't, that number is its ceiling for the run (the link or
      the host is full, and more would only risk its limit).
    - **Backs off at once**: a "busy" answer (429, 503, 502, 504 — `is_busy`), even one the download then got
      past, halves the site's number and leaves it alone for `cool` seconds (10, doubling to 120), its ceiling
      lowered to what it had; three other failures in a row take one away.
    Thread-safe: a download on a worker thread reports "busy" as it's met (`busy`)."""

    def __init__(self, policy: dict[str, tuple[int, int, float]] | None = None, at_once: int = ALL_AT_ONCE) -> None:
        self.policy = SITE_POLICY if policy is None else policy
        self.at_once = at_once
        self.lock = threading.Lock()
        self.sites: dict[str, _Site] = {}
        self.notes: list[str] = []       # what changed, for the log (taken by the window's thread)

    def _site(self, name: str) -> _Site:
        s = self.sites.get(name)
        if s is None:
            s = self.sites[name] = _Site(self.policy.get(name, SITE_DEFAULT))
        return s

    def active(self) -> int:
        with self.lock:
            return sum(s.active for s in self.sites.values())

    def limit(self, name: str) -> int:
        with self.lock:
            return self._site(name).limit

    def wait(self, name: str, now: float) -> float:
        """0: a download of `name` may start now; else seconds until it may (inf: when one of it finishes)."""
        with self.lock:
            if sum(s.active for s in self.sites.values()) >= self.at_once:
                return float("inf")
            s = self._site(name)
            if now < s.cool_until:
                return s.cool_until - now
            if s.active >= s.limit:
                return float("inf")
            return max(0.0, s.last_start + s.gap - now)

    def started(self, name: str, now: float) -> None:
        with self.lock:
            s = self._site(name)
            s.active += 1
            s.last_start = now

    def busy(self, name: str, now: float | None = None) -> None:
        """`name` said it's busy or limiting: half as many at once, and a pause."""
        now = time.monotonic() if now is None else now
        with self.lock:
            s = self._site(name)
            if now < s.cool_until:                 # (the same burst: one halving)
                return
            before = s.limit
            s.ceiling = min(s.ceiling or before, before)
            s.limit = max(1, before // 2)
            s.cool_until = now + s.cool
            s.cool = min(COOL_MOST, s.cool * 2)
            s.streak = 0
            self.notes.append(f"{name} asked to slow down — {s.limit} at a time from now, after a {int(s.cool_until - now)} s pause.")

    def finished(self, name: str, ok: bool, busy: bool = False, nbytes: int = 0, took: float = 0.0,
                 now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        if busy:
            self.busy(name, now)
        with self.lock:
            s = self._site(name)
            s.active = max(0, s.active - 1)
            if busy:
                return
            if not ok:
                s.fails += 1
                s.streak = 0
                if s.fails >= 3 and s.limit > 1:
                    s.limit -= 1
                    s.fails = 0
                    self.notes.append(f"{name}: several failures in a row — {s.limit} at a time.")
                return
            s.fails = 0
            s.cool = max(COOL_FIRST, s.cool * 0.75)
            if nbytes > 0:
                s.done.append((now, max(0.05, took), int(nbytes)))
            s.streak += 1
            if s.streak < 3 * s.limit or s.limit >= s.most or (s.ceiling is not None and s.limit >= s.ceiling):
                return
            rate = s.rate(now)
            s.rate_at[s.limit] = rate
            before = s.rate_at.get(s.limit - 1)
            if before and rate and rate < before * 1.1:
                s.ceiling = s.limit                # one more didn't make it faster: this is enough
                self.notes.append(f"{name}: {s.limit} at a time is as fast as it goes ({rate / 1e6:,.1f} MB/s).")
                return
            s.limit += 1
            s.streak = 0
            self.notes.append(f"{name}: going well — {s.limit} at a time" +
                              (f" ({rate / 1e6:,.1f} MB/s so far)." if rate else "."))

    def take_notes(self) -> list[str]:
        with self.lock:
            out, self.notes = self.notes, []
            return out

    def summary(self) -> str:
        with self.lock:
            busy = [(n, s) for n, s in self.sites.items() if s.active]
            return ", ".join(f"{n} {s.active}/{s.limit}" for n, s in sorted(busy, key=lambda kv: -kv[1].active))


def is_busy(why: str) -> bool:
    """A plain download refused because the server is busy or limiting — worth asking again shortly."""
    return why.startswith(("HTTP 503", "HTTP 429", "HTTP 502", "HTTP 504"))


def is_gone(why: str) -> bool:
    """A plain download the server says isn't there (HTTP 404)."""
    return why.startswith("HTTP 404")


def referer_origin(url: str) -> str:
    """A page's address cut to its site (`https://bunkr.cr/v/x` → `https://bunkr.cr/`) — the most a browser
    sends as the Referer of a request to another site."""
    parts = urlsplit(url or "")
    return f"{parts.scheme}://{parts.netloc}/" if parts.scheme and parts.netloc else url


def fetch(url: str, headers: dict[str, str], path: str, connect_timeout: float = 20,
          limit: float = 600, check=None, attempts: int = 3, busy: bool = True, stop=None,
          progress=None) -> tuple[str | None, str]:
    """Downloads `url` to `path` with a plain request (on a worker thread). Returns (path, "") or
    (None, why): an HTTP status, a page where a file belongs, no connection, cut off, too slow. `connect_timeout`
    bounds the wait for an answer and each read; `limit` the whole transfer. `check(size, type)` sees
    the answer before any of it is read and may raise `Skip` (a video already downloaded), which is
    passed on.

    All of it is `net_fetch.fetch_to_file` now: the length is checked (a transfer cut short used to pass for a
    finished file), a cut-off one resumes from where it got to, timeouts and resets — and, unless `busy` is
    False, a busy server's 429 / 5xx — are tried again after a growing, random wait, a cross-host redirect
    doesn't carry the cookies along, and `stop()` ends it at once."""
    import net_fetch
    return net_fetch.fetch_to_file(url, headers, path, connect_timeout=connect_timeout, limit=limit, check=check,
                                   attempts=attempts, busy=busy, stop=stop, context=ssl_context(), progress=progress)


# ----------------------------------------------------------------------------- pixhost: reading it

PIXHOST_REFERER = "https://pixhost.cc/"
_PIX_IMG_TAGS = (re.compile(r'<img\b[^>]*\bclass="[^"]*\bimage-img\b[^"]*"[^>]*\bsrc="([^"]+)"', re.I),
                 re.compile(r'<img\b[^>]*\bsrc="([^"]+)"[^>]*\bclass="[^"]*\bimage-img\b', re.I),
                 re.compile(r'<img\b[^>]*\bid="image"[^>]*\bsrc="([^"]+)"', re.I))


def _no_redirect_opener():
    import urllib.request

    class Refuse(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):           # a redirect is an answer here, not something to follow
            return None
    return urllib.request.build_opener(Refuse, urllib.request.HTTPSHandler(context=ssl_context()))


def _answers_image(url: str, headers: dict[str, str]) -> bool:
    """Whether `url` answers with an image itself (headers only). pixhost sends a wrong guess of the server
    to a "removed" picture by a redirect — that's a no, never a picture to keep."""
    import urllib.error
    import urllib.request
    try:
        with _no_redirect_opener().open(urllib.request.Request(url, headers=headers), timeout=20) as r:
            return r.status == 200 and (r.headers.get("Content-Type") or "").startswith("image/")
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _page_text(url: str, headers: dict[str, str]) -> tuple[str | None, str]:
    import urllib.error
    import urllib.request
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=25,
                                    context=ssl_context()) as r:
            return r.read(4 << 20).decode("utf-8", "replace"), ""
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code}"
    except (urllib.error.URLError, OSError, ValueError) as e:
        return None, f"couldn't connect ({getattr(e, 'reason', e)})"


def pixhost_image(page: str, show: str) -> str | None:
    """The full-size file a pixhost show page shows: its main picture (`class="image-img"`), checked to be
    an `/images/` original — never a logo, an ad or a thumbnail."""
    for rx in _PIX_IMG_TAGS:
        if m := rx.search(page):
            url = htmllib.unescape(m.group(1)).strip()
            if url.startswith("//"):
                url = "https:" + url
            if _PIX_FILE.match(url) and "/images/" in url:
                return url
    want = urlsplit(show).path.split("/show/", 1)[-1]
    if m := re.search(rf"https?://img\d+\.{PIXHOST_DOMAIN}/images/{re.escape(want)}", page, re.I):
        return m.group(0)
    return None


def pixhost_resolve(link: str, headers: dict[str, str]) -> tuple[str | None, str]:
    """The full-size file for a pixhost link (on a worker thread): the address worked out from its thumbnail
    when the server answers it with the image, else the one its show page shows. (None, why) when neither
    does — a removed image's page is a 404."""
    if _PIX_FILE.match(link) and "/images/" in link and _answers_image(link, headers):
        return link, ""
    show = pixhost_show(link)
    page, why = _page_text(show, headers)
    if page is None:
        return None, f"its page ({show}) answered {why}" if why.startswith("HTTP") else why
    url = pixhost_image(page, show)
    return (url, "") if url else (None, f"its page ({show}) shows no image — removed?")


def pixhost_gallery_items(gid: str, g: dict, headers: dict[str, str]) -> tuple[list[Item], str]:
    """The images of a pixhost gallery (on a worker thread), as items dated by the post that linked it — each
    at its full-size address worked out from its thumbnail, else its show page. Follows the gallery's own
    `?page=` links, should a big one be split. ([], why) when it can't be read."""
    out: dict[str, Item] = {}
    url, seen = g["url"], set()
    while url and url not in seen and len(seen) < 50:
        seen.add(url)
        page, why = _page_text(url, headers)
        if page is None:
            return ([], why) if not out else (list(out.values()), "")
        for raw in re.findall(r'(?:href|src|data-src)="([^"]+)"', page):
            u = htmllib.unescape(raw)
            if (p := pixhost_link(u)) is None:
                continue
            ident, link = p
            have = out.get(ident)
            if have is None:
                out[ident] = Item("pixhost", ident, link, str(g.get("post") or ""), float(g.get("posted") or 0),
                                  near=list(g.get("near") or []))
            elif "/images/" in link and "/images/" not in have.link:
                have.link = link
        nxt = None
        for m in re.finditer(r'href="([^"]*/gallery/' + re.escape(gid) + r'[^"]*[?&]page=\d+[^"]*)"', page):
            cand = htmllib.unescape(m.group(1))
            cand = cand if cand.startswith("http") else f"https://{urlsplit(g['url']).hostname}{cand}"
            if cand not in seen:
                nxt = cand
                break
        url = nxt
    return list(out.values()), ""


# ----------------------------------------------------------------------------- dates

_DATE_FMT = "%Y:%m:%d %H:%M:%S"


def find_exiftool() -> str | None:
    p = shutil.which("exiftool")
    if p:
        return p
    for cand in ("/opt/homebrew/bin/exiftool", "/usr/local/bin/exiftool"):
        if os.path.exists(cand):
            return cand
    return None


_READY = re.compile(rb"\{ready\d*\}\r?\n")


class ExifSession:
    """One ExifTool kept running for a whole run (`-stay_open`): starting a fresh one for every read and
    write cost about a second a file. Each call sends its arguments, one per line, then `-execute`, and
    reads the answer up to ExifTool's `{ready}` — **within `timeout` seconds**: an ExifTool that doesn't
    answer is killed and the call made the old way, one ExifTool for it; after two such failures the run
    stays with one-at-a-time (`broken`, said once in `note`). A kept-open ExifTool that never answered had
    stalled a whole run with nothing logged. Thread-safe (the files are settled on worker threads)."""

    TIMEOUT = 60.0                                       # seconds an answer may take (a big video's write)

    def __init__(self, path: str, errors: bool = False) -> None:
        self.path = path
        self.errors = errors                             # ExifTool's error lines in the answer too (else dropped)
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()
        self.buf = b""
        self.failures = 0
        self.broken = False
        self.note = ""                                   # set once when it falls back, for the log

    def run(self, *args: str, timeout: float | None = None) -> str:
        if any("\n" in a for a in args):
            return ""
        timeout = timeout or self.TIMEOUT
        with self.lock:
            if not self.broken:
                try:
                    out = self._kept_open(args, timeout)
                    self.failures = 0                    # a slow answer now and then doesn't end the session
                    return out
                except (OSError, ValueError, TimeoutError, EOFError) as e:
                    self._kill()
                    self.failures += 1
                    if self.failures >= 3:
                        self.broken = True
                        self.note = (f"ExifTool didn't answer when kept open ({type(e).__name__}) — running it "
                                     "once per file instead.")
            return self._once(args, timeout)

    def _kept_open(self, args: tuple[str, ...], timeout: float) -> str:
        import select
        if self.proc is None or self.proc.poll() is not None:
            self.proc = subprocess.Popen([self.path, "-stay_open", "True", "-@", "-"], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT if self.errors else subprocess.DEVNULL)
            self.buf = b""
        if self.proc.stdin is None or self.proc.stdout is None:
            raise OSError("no pipes")
        # A numbered -execute: ExifTool always answers "{readyN}" to one — to a bare -execute it says nothing at all
        # when -q is among the arguments (Edit Metadata's reads), and every call waited out its whole timeout.
        self.calls = getattr(self, "calls", 0) + 1
        self.proc.stdin.write(("\n".join([*args, f"-execute{self.calls}"]) + "\n").encode("utf-8"))
        self.proc.stdin.flush()
        fd = self.proc.stdout.fileno()
        deadline = time.monotonic() + timeout
        mine = re.compile(rb"\{ready" + str(self.calls).encode() + rb"\}\r?\n")   # this call's own answer:
        while not (m := mine.search(self.buf)):                     # an earlier one cut off by a timeout isn't it
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("no answer")
            ready, _, _ = select.select([fd], [], [], left)
            if ready:
                chunk = os.read(fd, 65536)
                if not chunk:
                    raise EOFError("ExifTool quit")
                self.buf += chunk
        out, self.buf = self.buf[:m.start()], self.buf[m.end():]
        late = list(_READY.finditer(out))                           # (what came of a call that was given up on)
        if late:
            out = out[late[-1].end():]
        return out.decode("utf-8", "replace")

    def _once(self, args: tuple[str, ...], timeout: float) -> str:
        try:
            res = subprocess.run([self.path, *args], capture_output=True, timeout=timeout * 4)
            return (res.stdout + (res.stderr if self.errors else b"")).decode("utf-8", "replace")
        except (OSError, subprocess.SubprocessError):
            return ""

    def _kill(self) -> None:
        if self.proc is not None:
            try:
                self.proc.kill()
                self.proc.wait(timeout=5)
            except (OSError, subprocess.SubprocessError):
                pass
        self.proc = None
        self.buf = b""

    def close(self) -> None:
        with self.lock:
            if self.proc and self.proc.poll() is None:
                try:
                    self.proc.stdin.write(b"-stay_open\nFalse\n")
                    self.proc.stdin.flush()
                    self.proc.wait(timeout=10)
                except (OSError, ValueError, subprocess.SubprocessError):
                    self._kill()
            self.proc = None


class ExifPool:
    """Several `ExifSession`s, each call on whichever is free — so the download lanes' dates and captions are
    written side by side, not one file at a time through a single ExifTool (Nov 18: with four to eight lanes
    finishing at once, the one session had become the queue). Same calls as one session (`run`, `close`,
    `note`)."""

    def __init__(self, path: str, size: int = 3, errors: bool = False) -> None:
        import queue
        self.path = path
        self.sessions = [ExifSession(path, errors) for _ in range(max(1, size))]
        self._free: "queue.Queue[ExifSession]" = queue.Queue()
        for s in self.sessions:
            self._free.put(s)

    @property
    def note(self) -> str:
        return next((s.note for s in self.sessions if s.note), "")

    @property
    def broken(self) -> bool:
        return all(s.broken for s in self.sessions)

    def run(self, *args: str, timeout: float | None = None) -> str:
        s = self._free.get()
        try:
            return s.run(*args, timeout=timeout)
        finally:
            self._free.put(s)

    def close(self) -> None:
        for s in self.sessions:
            s.close()


def _parse(s) -> datetime | None:
    if not isinstance(s, str) or not s.strip():
        return None
    core = s.strip()[:19]
    for fmt in (_DATE_FMT, "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            d = datetime.strptime(core, fmt)
            # Unset dates read as 0000/1904, and the 1969-12-31/1970-01-01 a misread time wrote are no date.
            return d if d.year > 1970 else None
        except ValueError:
            continue
    return None


def is_video(path: str) -> bool:
    return path.rsplit(".", 1)[-1].lower() in VIDEO_EXTS


def embedded_date(path: str, tool: ExifSession | None) -> datetime | None:
    """The capture date the file carries itself (what both apps sort by), or None."""
    if not tool:
        return None
    tags = ["-Keys:CreationDate", "-QuickTime:CreateDate", "-QuickTime:MediaCreateDate"] if is_video(path) \
        else ["-EXIF:DateTimeOriginal", "-EXIF:CreateDate", "-EXIF:ModifyDate", "-XMP:DateCreated"]
    out = tool.run("-j", "-q", "-m", "-api", "largefilesupport=1", "-d", _DATE_FMT, *tags, path)
    try:
        meta = (json.loads(out) or [{}])[0] if out.strip() else {}
    except ValueError:
        return None
    # The same fields, in the same order, the iPhone app reads a capture date from.
    for k in ("CreationDate", "DateTimeOriginal", "CreateDate", "ModifyDate", "MediaCreateDate", "DateCreated"):
        d = _parse(meta.get(k))
        if d:
            return d
    return None


def apply_date(path: str, posted: float, tool: ExifSession | None) -> str:
    """Keeps a capture date the file already has; otherwise writes the forum post's date into it
    (EXIF for photos; the QuickTime dates Photos/AVFoundation read for videos). The file's own dates
    follow the capture date either way. Returns "kept", "post", or "none" (nothing to go on / no
    ExifTool — then only the file dates are set). Writes keep the file itself (its inode, so its
    tag attribute), whether it's a temp download or a file already in the drive folder."""
    have = embedded_date(path, tool)
    if posted and posted < MIN_POST:
        posted = 0
    if have:
        when, outcome = have, "kept"
    elif posted:
        when, outcome = datetime.fromtimestamp(posted), "none"
    else:
        return "none"
    s = when.strftime(_DATE_FMT)
    tags = [f"-FileCreateDate={s}", f"-FileModifyDate={s}"]
    if outcome == "none" and tool:
        if is_video(path):
            tz = when.astimezone().strftime("%z")
            tags += ["-api", "QuickTimeUTC", f"-QuickTime:CreateDate={s}", f"-QuickTime:ModifyDate={s}",
                     f"-QuickTime:TrackCreateDate={s}", f"-QuickTime:MediaCreateDate={s}",
                     f"-Keys:CreationDate={s}{tz[:3]}:{tz[3:]}"]
        else:
            tags += [f"-EXIF:DateTimeOriginal={s}", f"-EXIF:CreateDate={s}", f"-EXIF:ModifyDate={s}"]
    if tool:
        out = tool.run("-m", "-overwrite_original_in_place", "-api", "largefilesupport=1", *tags, path)
        if outcome == "none" and "1 image files updated" in out:
            outcome = "post"
    ts = when.timestamp()
    try:
        os.utime(path, (ts, ts))
    except OSError:
        pass
    return outcome


# ----------------------------------------------------------------------------- photos: WebP → JPEG, small → 2×


def prepare_image(path: str) -> tuple[str, bool]:
    """A downloaded photo made ready: a WebP becomes a JPEG, and one under 250 KB is upscaled 2× with
    Lanczos. EXIF and the colour profile are carried over (the orientation tag too — pixels aren't
    turned). Returns the file now to use (a new `.jpg` beside it for a WebP) and whether it was
    upscaled. Animated WebP/GIF, and anything Pillow can't open, are left as they are."""
    ext = path.rsplit(".", 1)[-1].lower() if "." in os.path.basename(path) else ""
    if ext not in ("jpg", "jpeg", "png", "webp"):
        return path, False
    try:
        small = os.path.getsize(path) < UPSCALE_UNDER
    except OSError:
        return path, False
    if ext != "webp" and not small:
        return path, False
    try:
        from PIL import Image
    except ImportError:
        return path, False
    try:
        with Image.open(path) as img:
            if getattr(img, "n_frames", 1) > 1:
                return path, False
            img.load()
            exif = img.info.get("exif")
            icc = img.info.get("icc_profile")
            out_img = img.resize((img.width * 2, img.height * 2), Image.Resampling.LANCZOS) if small else img.copy()
        as_png = ext == "png"
        if not as_png and out_img.mode not in ("RGB", "L"):
            # JPEG has no transparency: put it on white.
            rgba = out_img.convert("RGBA")
            flat = Image.new("RGB", rgba.size, (255, 255, 255))
            flat.paste(rgba, mask=rgba.split()[3])
            out_img = flat
        dest = path.rsplit(".", 1)[0] + (".png" if as_png else ".jpg")
        part = dest + ".part"
        kw = {"icc_profile": icc} if icc else {}
        if exif:
            kw["exif"] = exif
        if as_png:
            out_img.save(part, "PNG", **kw)
        else:
            out_img.save(part, "JPEG", quality=95, subsampling=0, **kw)
        os.replace(part, dest)
        if dest != path:
            os.remove(path)
        return dest, small
    except (OSError, ValueError, Image.DecompressionBombError):
        try:
            os.remove(path.rsplit(".", 1)[0] + (".png" if ext == "png" else ".jpg") + ".part")
        except OSError:
            pass
        return path, False


# ----------------------------------------------------------------------------- videos: WebM → MP4


def can_convert_webm() -> bool:
    """Whether WebM downloads can be made MP4s here (it takes ffmpeg — `video_tools.webm_to_mp4`)."""
    import video_tools
    return bool(video_tools.ffmpeg())


def prepare_video(path: str, out: str | None = None) -> tuple[str, str]:
    """A downloaded WebM made into an MP4 (`video_tools.webm_to_mp4`: H.264 + AAC, which Apple's players
    open — WebM only plays in a browser), written to `out` or beside it as `<name>.mp4` (the WebM is
    removed then). Returns the file to use now and the outcome ("converted", "renamed", "no-tool",
    "failed", or "" for anything that isn't a WebM — left alone, as is a WebM that couldn't be made one)."""
    if not path.lower().endswith(".webm"):
        return path, ""
    import video_tools
    dest = out or os.path.splitext(path)[0] + ".mp4"
    how = video_tools.webm_to_mp4(path, dest)
    if how not in ("converted", "renamed"):
        return path, how
    if out is None:
        try:
            os.remove(path)
        except OSError:
            pass
    return dest, how


def fix_file(folder: str | Path, item: Item, name: str, tool: ExifSession | None, tmp: str | Path,
             webm: bool = False) -> tuple[str, str, bool]:
    """Brings a file downloaded before the current rules up to them, where it lies: WebP → JPEG and the
    small-photo upscale (on a copy in `tmp`, then back into the folder), WebM → MP4 when `webm` (made in
    `tmp`, then into the folder), and the post's date when it has no real one of its own (the 1969 a
    misread time wrote doesn't count). Returns (its name now, the date outcome, upscaled). A file that
    changes name (`.webp` → `.jpg`, `.webm` → `.mp4`) is a new file beside the old, which is removed — the
    caller moves its tags across."""
    folder = Path(folder)
    path = folder / name
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if webm and ext == "webm":
        made, how = prepare_video(str(path), str(Path(tmp) / f"fix-{item.ident}-{int(time.time() * 1000)}.mp4"))
        if how in ("converted", "renamed"):
            outcome = apply_date(made, item.posted, tool)
            final = place(made, folder, f"{os.path.splitext(name)[0]}.mp4")
            os.remove(path)
            return final.name, outcome, False
    try:
        small = os.path.getsize(path) < UPSCALE_UNDER
    except OSError:
        return name, "none", False
    if ext == "webp" or (small and ext in ("jpg", "jpeg", "png")):
        work = Path(tmp) / f"fix-{item.ident}-{int(time.time() * 1000)}.{ext}"
        shutil.copyfile(path, work)
        made, upscaled = prepare_image(str(work))
        if made != str(work) or upscaled:
            outcome = apply_date(made, item.posted, tool)
            new_ext = made.rsplit(".", 1)[-1]
            if f".{new_ext}" == os.path.splitext(name)[1].lower():
                replace_file(made, path)
                return name, outcome, upscaled
            final = place(made, folder, f"{os.path.splitext(name)[0]}.{new_ext}")
            os.remove(path)
            return final.name, outcome, upscaled
        try:
            os.remove(work)
        except OSError:
            pass
    return name, apply_date(str(path), item.posted, tool), False


def replace_file(src: str | Path, dest: Path) -> None:
    """New contents for a file already in the folder, keeping its tag attribute: written in place on
    exFAT (no rename), else beside it and swapped in with the attribute copied over."""
    if _on_exfat(str(dest.parent)):
        shutil.copyfile(src, dest)
    else:
        part = dest.parent / f".{dest.name}.part"
        shutil.copyfile(src, part)
        with open(part, "rb+") as f:
            os.fsync(f.fileno())
        try:
            import shared_tags
            marker = shared_tags.xattr_get(str(dest), shared_tags.MARKER)
            if marker is not None:
                shared_tags.xattr_set(str(part), shared_tags.MARKER, marker)
        except Exception:
            pass
        os.replace(part, dest)
    st = os.stat(src)
    os.utime(dest, (st.st_atime, st.st_mtime))
    try:
        os.remove(src)
    except OSError:
        pass


# ----------------------------------------------------------------------------- page scripts
# Kept identical to the copies in PhotoBrowser/SimpCityService.swift.

EXTRACT_POSTS_JS = r"""
(() => {
  const title = document.title || '';
  // "Too many requests" — SimpCity limiting how fast pages are read (HTTP 429, or its page saying so).
  let status = 0;
  try { const nav = performance.getEntriesByType('navigation')[0]; status = (nav && nav.responseStatus) || 0; } catch (e) {}
  const said = title + ' ' + ((document.body && document.body.innerText) || '').slice(0, 1500);
  const limited = !document.querySelector('article.message')
    && (status === 429 || /too many requests|rate.?limit|error 1015|slow down|must wait at least|request limit/i.test(said));
  const challenge = (/DDoS-Guard|Just a moment|Checking your browser|Attention Required/i.test(title)
    || !!document.querySelector('#challenge-form, #cf-challenge-running, .ddg-captcha, [data-ddg-origin]'))
    && !document.querySelector('.p-body, article.message') && !limited;
  const html = document.documentElement;
  const loggedIn = html.getAttribute('data-logged-in') === 'true';
  const inQuote = (e) => !!e.closest('blockquote, .bbCodeBlock--quote, .bbCodeQuote, .message-signature');
  const link = (v) => {
    try {
      const x = new URL(v, location.href);
      const to = /\/redirect\/?$/.test(x.pathname) ? x.searchParams.get('to') : null;
      if (to) {
        if (/^https?:\/\//i.test(to)) return to;
        let b = to.replace(/-/g, '+').replace(/_/g, '/');
        while (b.length % 4) b += '=';
        const d = atob(b);
        if (/^https?:\/\//i.test(d)) return d;
      }
      return x.href;
    } catch (e) { return ''; }
  };
  // A post's reactions, from XenForo's reactions bar: the names it shows ("You" isn't one of the <bdi>s)
  // plus "and N others". -1 when the post has no reactions bar at all (not a reading of 0).
  const reactionsOf = (p) => {
    const holder = p.querySelector('.reactionsBar, .js-reactionsList');
    const bar = p.querySelector('.reactionsBar-link, .reactionsBar a[href*="/reactions"]');
    if (!bar) return holder ? 0 : -1;
    const text = (bar.textContent || '').replace(/\s+/g, ' ').trim();
    if (!text) return 0;
    const more = text.match(/\band ([\d.,]+) others?\b/i);
    const others = more ? (parseInt(more[1].replace(/\D/g, ''), 10) || 0) : 0;
    const head = more ? text.slice(0, more.index) : text;
    const names = [...bar.querySelectorAll('bdi')].map((b) => (b.textContent || '').trim()).filter(Boolean);
    let named = names.length || head.split(/,\s*|\s+and\s+/).filter((x) => x.trim()).length;
    // The visitor shows as a bare "You" — text of the bar itself, not inside a name.
    const loose = [...bar.childNodes].filter((x) => x.nodeType === 3).map((x) => x.textContent).join('');
    if (names.length && /^\s*you\b/i.test(loose)) named += 1;
    return named + others;
  };
  const posts = [];
  document.querySelectorAll('article.message, .message--post, li.message').forEach((p) => {
    const id = (p.getAttribute('data-content') || p.id || '').replace(/^(js-)?post-/, '');
    const t = p.querySelector('.message-attribution time, time.u-dt, time[data-timestamp], time[datetime], time[data-time]');
    let time = 0;
    if (t) {
      // XenForo 2.2+: data-timestamp is the time, data-time is a label ("12:34 PM"); older: data-time.
      const num = (v) => (/^\d{9,}$/.test(v || '') ? parseInt(v, 10) : 0);
      time = num(t.getAttribute('data-timestamp'))
        || Math.floor(Date.parse((t.getAttribute('datetime') || '').replace(/([+-]\d\d)(\d\d)$/, '$1:$2')) / 1000)
        || num(t.getAttribute('data-time')) || 0;
      if (!(time >= 946684800)) time = 0;
    }
    const body = p.querySelector('.message-userContent') || p.querySelector('.message-body') || p;
    const urls = new Set();
    const add = (e, v) => { if (v && !inQuote(e)) urls.add(link(v)); };
    body.querySelectorAll('a[href]').forEach((a) => add(a, a.getAttribute('href')));
    body.querySelectorAll('[data-url]').forEach((e) => add(e, e.getAttribute('data-url')));
    body.querySelectorAll('img').forEach((i) => ['data-url', 'data-src', 'src'].forEach((k) => add(i, i.getAttribute(k))));
    body.querySelectorAll('iframe, embed, video, video source').forEach((e) => add(e, e.getAttribute('src') || e.getAttribute('data-src') || e.getAttribute('data-url')));
    body.querySelectorAll('[data-s9e-mediaembed-src]').forEach((e) => add(e, e.getAttribute('data-s9e-mediaembed-src')));
    posts.push({ id, time, urls: [...urls].filter(Boolean), reactions: reactionsOf(p) });
  });
  let last = 1;
  document.querySelectorAll('.pageNav-main a, .pageNav-page a, a.pageNav-jump, .pageNavSimple a').forEach((a) => {
    const m = (a.getAttribute('href') || '').match(/\/page-(\d+)/); if (m) last = Math.max(last, parseInt(m[1], 10));
    const n = parseInt((a.textContent || '').trim(), 10); if (n) last = Math.max(last, n);
  });
  const cur = (location.pathname.match(/\/page-(\d+)/) || [0, 1])[1];
  const heading = document.querySelector('h1.p-title-value');
  return { title: heading ? heading.textContent.trim() : title, challenge, limited, status, loggedIn, posts, ready: document.readyState, href: location.href,
           last: Math.max(last, parseInt(cur, 10) || 1), page: parseInt(cur, 10) || 1,
           blocked: !!document.querySelector('.blockMessage--error, .p-body-pageContent .blockMessage') && posts.length === 0 };
})()
"""

# The Mac's page reader: `EXTRACT_POSTS_JS` (kept identical to the iPhone's) plus each post's `parts` — its text
# and links in order, for the tags a run puts on by the words beside a link (`near_texts`). Quoted posts and
# signatures are left out, as they are for the links; a link's own words are its "l".
_PARTS_FN = r"""
  const partsOf = (body) => {
    const out = [];
    let text = '', total = 0;
    const flush = () => {
      const t = text.replace(/[ \t\r\f\v]+/g, ' ').replace(/\s*\n\s*/g, '\n').trim();
      if (t && total < 20000) { out.push(t.slice(0, 4000)); total += t.length; }
      text = '';
    };
    const walk = (n, inLink) => {
      if (n.nodeType === 3) { if (!inLink) text += n.textContent; return; }
      if (n.nodeType !== 1) return;
      if (n.matches('blockquote, .bbCodeBlock--quote, .bbCodeQuote, .message-signature, script, style, noscript')) return;
      const tag = n.tagName;
      const vals = [];
      if (tag === 'A') vals.push(n.getAttribute('href'));
      vals.push(n.getAttribute('data-url'));
      if (tag === 'IMG') { vals.push(n.getAttribute('data-src')); vals.push(n.getAttribute('src')); }
      if (/^(IFRAME|EMBED|VIDEO|SOURCE)$/.test(tag)) vals.push(n.getAttribute('src') || n.getAttribute('data-src'));
      vals.push(n.getAttribute('data-s9e-mediaembed-src'));
      const us = [...new Set(vals.filter(Boolean).map(link).filter(Boolean))];
      const label = tag === 'A' ? (n.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 300) : '';
      if (us.length) { flush(); us.forEach((u) => out.push(label ? { u, l: label } : { u })); }
      const block = /^(BR|DIV|P|LI|UL|OL|H[1-6]|TR|TABLE|HR)$/.test(tag);
      if (block) text += '\n';
      n.childNodes.forEach((c) => walk(c, inLink || tag === 'A'));
      if (block) text += '\n';
    };
    walk(body, false);
    flush();
    return out;
  };
"""
POSTS_JS = EXTRACT_POSTS_JS.replace("  const posts = [];\n", _PARTS_FN + "  const posts = [];\n", 1).replace(
    "reactions: reactionsOf(p) });", "reactions: reactionsOf(p), parts: partsOf(body) });", 1)
assert POSTS_JS.count("partsOf(body)") == 1 and "const partsOf" in POSTS_JS


# What a goonbox.cr image page or turbo.cr video page holds: the full-size file's address. `__KIND__`
# is replaced with "goonbox" or "turbo" before it runs. Candidates are ranked — the page's own video or
# download link, then direct media links, the og:/twitter: tags, then the largest picture showing —
# and thumbnails (`.md.` / `.th.` / `/thumbs/`) are never taken for the full-size file.
RESOLVE_JS = r"""
(() => {
  const KIND = "__KIND__";
  const title = document.title || '';
  const checking = /Just a moment|DDoS-Guard|Checking your browser|Attention Required|Verify you are human/i.test(title)
    || !!document.querySelector('#challenge-form, #cf-challenge-running, .cf-turnstile, [data-ddg-origin]');
  const abs = (v) => { try { return new URL(v, location.href).href; } catch (e) { return ''; } };
  const thumb = (u) => !u || /^(data|blob):/i.test(u) || /\.(md|th|thumb|sm|small)\.[a-z0-9]+(\?|$)|\/thumbs?\/|favicon|logo|avatar|\.svg(\?|$)/i.test(u);
  const isVideo = (u) => /\.(mp4|mov|m4v|webm|mkv)(\?|$)/i.test(u);
  const isImage = (u) => /\.(jpe?g|png|webp|gif|heic|avif)(\?|$)/i.test(u);
  const cands = [];
  const push = (raw, w) => {
    const u = abs(raw || '');
    if (thumb(u)) return;
    let s = w;
    if (KIND === 'turbo' && isVideo(u)) s += 30;
    if (KIND === 'goonbox' && isImage(u)) s += 30;
    if (/cuckcapital|\/panda\//i.test(u)) s += 20;
    if (/[?&]s=/.test(u)) s += 5;
    cands.push([u, s]);
  };
  try { const v = document.querySelector('video'); if (v && v.paused && v.play) { v.muted = true; v.play().catch(() => {}); } } catch (e) {}
  document.querySelectorAll('video source[src], video[src]').forEach((v) => push(v.currentSrc || v.getAttribute('src'), 100));
  try { performance.getEntriesByType('resource').forEach((e) => { if (isVideo(e.name)) push(e.name, 95); }); } catch (e) {}
  document.querySelectorAll('a[download][href]').forEach((a) => push(a.getAttribute('href'), 90));
  document.querySelectorAll('a[href]').forEach((a) => { const h = a.getAttribute('href') || ''; if (isVideo(h) || isImage(h)) push(h, 80); });
  document.querySelectorAll('meta[property="og:video"], meta[property="og:video:url"], meta[property="og:video:secure_url"]').forEach((m) => push(m.content, 70));
  document.querySelectorAll('meta[property="og:image"], meta[name="twitter:image"]').forEach((m) => push(m.content, 60));
  document.querySelectorAll('link[rel="image_src"]').forEach((l) => push(l.href, 60));
  let best = '', area = 0;
  document.querySelectorAll('img').forEach((i) => {
    const a = (i.naturalWidth || 0) * (i.naturalHeight || 0), src = i.currentSrc || i.src;
    if (a > area && !thumb(src)) { area = a; best = src; }
  });
  if (best && area >= 120000) push(best, 75);
  cands.sort((a, b) => b[1] - a[1]);
  const gone = /not found|404|removed|deleted/i.test(title) && cands.length === 0;
  const challenge = checking && cands.length === 0;
  return { challenge, url: cands.length ? cands[0][0] : '', title, gone, ready: document.readyState, href: location.href };
})()
"""


def resolve_js(kind: str) -> str:
    return RESOLVE_JS.replace("__KIND__", "turbo" if kind == "turbo" else "goonbox")


# goonbox.cr is a script-built viewer over a JSON API: `GET /api/images/<id>` answers
# `{image: {original_url, original_filename, …}, is_deleted, …}` — `original_url` is the full-size file.
# Asked from a goonbox page (so the browser's clearance and cookies go with it). Qt's runJavaScript
# doesn't wait for a promise, so the answer is left in `window.__simpcity[id]` and read by polling.
GOONBOX_API_START_JS = r"""
(() => {
  const id = "__ID__";
  window.__simpcity = window.__simpcity || {};
  delete window.__simpcity[id];
  fetch('/api/images/' + encodeURIComponent(id), { headers: { 'Accept': 'application/json' }, credentials: 'include' })
    .then((r) => r.text().then((t) => {
      let j = {}; try { j = JSON.parse(t); } catch (e) {}
      const im = j.image || {};
      window.__simpcity[id] = { status: r.status, url: im.original_url || '', name: im.original_filename || '',
                                deleted: !!(j.is_deleted || im.deleted_at) };
    }))
    .catch(() => { window.__simpcity[id] = { status: 0, url: '' }; });
  return true;
})()
"""

GOONBOX_API_RESULT_JS = r"""((window.__simpcity || {})["__ID__"] || null)"""


def goonbox_api_js(ident: str) -> tuple[str, str]:
    """(start, read-the-answer) scripts for one goonbox id. Ids are [A-Za-z0-9_-] (see `media_key`)."""
    safe = re.sub(r"[^A-Za-z0-9_-]", "", ident)
    return GOONBOX_API_START_JS.replace("__ID__", safe), GOONBOX_API_RESULT_JS.replace("__ID__", safe)


# Whether the person is logged in to SimpCity: XenForo's own flag, or — once its login page has been
# seen — that page being gone (the login form submitted and the forum shown).
LOGGED_IN_JS = r"""
(() => {
  if (document.documentElement.getAttribute('data-logged-in') === 'true') return 'yes';
  if (document.querySelector('input[type="password"]') || /\/login/.test(location.pathname)) return 'login-page';
  return document.readyState === 'complete' ? 'left-login' : 'loading';
})()
"""


def json_call(expr: str) -> str:
    """A page script made to answer with JSON text — the one form every browser bridge hands back intact
    (an object can arrive as nothing at all) — and to say what went wrong when it throws."""
    return ("(() => { try { return JSON.stringify(" + expr.strip() + "); } "
            "catch (e) { return JSON.stringify({ error: String(e) }); } })()")


def parse_result(raw) -> dict:
    """The answer of a `json_call` script as a dict ({} for nothing / not an object)."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, (str, bytes)):
        try:
            v = json.loads(raw)
        except ValueError:
            return {}
        return v if isinstance(v, dict) else {}
    return {}


def describe_page(r: dict | None) -> str:
    """What a thread page showed, for the message when it couldn't be read."""
    if not r:
        return "the page never answered (still loading, or blocked)"
    if r.get("limited"):
        return "SimpCity said too many requests"
    if r.get("challenge"):
        return "SimpCity kept showing its “checking your browser” page — answer it in the window"
    if r.get("error"):
        return f"reading it failed: {r['error']}"
    posts = len(r.get("posts") or [])
    return (f"it showed “{r.get('title') or 'no title'}” ({r.get('href') or '?'}), {posts} post{'s' if posts != 1 else ''}, "
            f"page {r.get('page') or '?'}, {r.get('ready') or '?'}")
