"""Nebraska Volleyball photos — every gallery on a list, into one folder (the window is
`nebraska_volleyball_window.py`).

**The list** is `nebraska_volleyball_galleries.json` beside this file: 440 galleries from January 2023 to November
2026 — Nebraska Athletics' own (huskers.com, indoor and beach), opponents' official ones, the university photo
archive, and newspapers' and other media albums — each with the date of its match or event. It's data, not code:
a gallery is added by adding a line. Links the list calls dead are left alone unless asked for.

**Reading a gallery.** Nothing here is written for one page's markup. A page is read for what it is:

* *Nebraska's site and the school sites built like it* (Stanford, Northwestern, Penn State, Iowa…): the page names
  its gallery (`website-api/galleries/<slug>/images`) and that same address on the site gives every photo with its
  caption, a page of 24 at a time — the request the page itself makes for the photos after the first screen. A
  recap with a slider of photos has them in the page's own data (`__NUXT_DATA__`).
* *A page that says what it holds* — schema.org `ImageGallery` data (Hail Varsity), or one `<figure>` per photo
  with its `<figcaption>` (the newspapers, Sports Illustrated).
* *The university archive*: an event's tag page lists its photos; a single photo's page stands for its set, found
  by walking the archive's Volleyball listing for photos shot the same day.
* *A page built by script, or one that refuses a plain request* (Sidearm school sites sit behind a bot check): read
  in the window's own browser — a real one the person can see and answer a check in — keeping what the page shows
  and the data it was sent (`fanfix.HOOK_JS`). **A request is never dressed up as a browser's and a check is never
  answered here.**

**The highest resolution.** Every address a photo is offered at is kept, and the best is tried first: the original
an image-resizer address names (`/imgproxy/…/<base64 of the source>`, an upload path under its transforms, a
`?resize=` query dropped), then the widest size the page lists. What comes back is opened and measured; if the
"original" turns out smaller than a size the page listed, that one is fetched and the larger kept. A photo is
never re-encoded.

**Dates and captions.** A photo's own capture date and caption are kept as they are (the originals on Nebraska's
site carry both). Only where one is missing is it written (ExifTool): the date of the match from the list, else the
gallery's own publishing date; the caption the gallery gave that photo. File dates follow the capture date.

**Collections.** The same engine and window run any list of galleries (`Collection`): Nebraska Volleyball
(`NEBRASKA`) and Caitlin Clark (`CLARK` — `caitlin_clark_galleries.json`: Iowa 2020–2024, the Fever, Team USA, into
`Caitlin Clark`, tagged "caitlin clark"). A collection names its folder, tag, record, list file and groups; a list's
`without` galleries (games she didn't play) are left out unless asked for. Student papers on SNO's WordPress
(the Daily Iowan) show one slide of a slideshow and name the rest by media id (`media_ids`) — those come from the
site's own media API (`wp_photos`: the uploaded original before WordPress's "-scaled" copy).

**The record** is `.nebraska-volleyball.json` in the folder: which photo (by its original's address) is which file,
and which galleries were read to the end — a second run fetches only what's new, and nothing is ever overwritten.
"""

from __future__ import annotations

import base64
import html as _html
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import parse_qsl, unquote, urljoin, urlsplit, urlunsplit

import app_identity
import net_fetch
import simpcity as sc
import social

@dataclass(frozen=True)
class Collection:
    """One list of galleries and where it goes: its folder at the top of the drive, its tag, its record, its list
    file and the groups the list is sorted into. The engine and the window are the same for every collection."""
    key: str                  # settings and window names ("nebraska", "clark")
    title: str                # "Nebraska Volleyball"
    folder: str               # the folder's name at the top of the drive
    tag: str
    record: str               # the record file in that folder
    list_file: str            # the gallery list, beside this file (and in the built app's Resources)
    groups: tuple             # (key, name) in the window's order
    open_group: str           # the group shown opened at first
    feed_group: str = ""      # the group "Look for galleries newer than the list" adds to ("" — the list has no feeds)
    feed_name: str = ""       # whose site that asks ("Nebraska's site")

    def list_path(self) -> Path:
        here = Path(__file__).resolve().parent
        for base in (Path(getattr(sys, "_MEIPASS", here)), here):
            if (base / self.list_file).is_file():
                return base / self.list_file
        return here / self.list_file


NEBRASKA = Collection(
    "nebraska", "Nebraska Volleyball", "Nebraska Volleyball", "volleyball", ".nebraska-volleyball.json",
    "nebraska_volleyball_galleries.json",
    (("nebraska", "Nebraska Athletics — huskers.com"), ("opponent", "Opponents' official galleries"),
     ("archive", "University photo archive"), ("media", "Newspapers and other media")),
    "nebraska", feed_group="nebraska", feed_name="Nebraska's site")
CLARK = Collection(
    "clark", "Caitlin Clark", "Caitlin Clark", "caitlin clark", ".caitlin-clark.json", "caitlin_clark_galleries.json",
    (("iowa", "Iowa Athletics — hawkeyesports.com (Iowa, 2020–2024)"), ("media", "Newspapers — Iowa games"), ("fever", "Indiana Fever games (2024 on)"), ("usa", "Team USA"),
     ("off", "Off the court — events, signings, appearances, media days")),
    "iowa")
COLLECTIONS = {c.key: c for c in (NEBRASKA, CLARK)}

# Nebraska's names, as they were before there were collections (other modules use them)
FOLDER_NAME, TAG, RECORD, GROUPS = NEBRASKA.folder, NEBRASKA.tag, NEBRASKA.record, list(NEBRASKA.groups)


def _list_file() -> Path:
    return NEBRASKA.list_path()


LIST = _list_file()
ARCHIVE = "ucommphotos.unl.edu"

# Said plainly: who is asking. (A site that refuses this is read in the window's browser instead.)
HEAD = {"User-Agent": f"{app_identity.APP_NAME.replace(' ', '')}/1.0 (personal photo downloader)", "Accept": "*/*"}
PAGE_GAP = 2.5        # seconds between pages of one site, from each request's start
PHOTO_GAP = 0.2       # … and between photo requests to one host
LANES = 4             # photos fetched at once, per gallery
GALLERIES = 3         # galleries read and downloaded at once (each paced per site, so one site is never asked faster)
BROWSERS = 3          # the window's browsers — one per gallery being read, for the sites that need one
SMALL = 420           # a picture whose long side is under this is a thumbnail, not a gallery photo
LOW_DISK = 600 << 20
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".heic", ".tif", ".tiff")
JUNK = re.compile(r"logo|icon|sprite|avatar|favicon|placeholder|spacer|blank\.|/ads?/|pixel|badge|sponsor|post_preview|"
                  r"headshot|/flags?/|emoji|gravatar", re.I)
SIZE_KEYS = {"resize", "width", "w", "height", "h", "fit", "crop", "quality", "q", "order", "auto", "format", "fm",
             "itok", "strip", "zoom", "dpr", "mode", "scale", "size", "type"}


# ----------------------------------------------------------------------------- the list

@dataclass
class Gallery:
    url: str
    date: str = ""            # the match or event, YYYY-MM-DD ("" = not known)
    event: str = ""
    outlet: str = ""
    group: str = "media"
    status: str = "confirmed"   # confirmed · index · seen · dead · new
    count: int = 0              # photos the list says it holds (0 = not said)

    @property
    def host(self) -> str:
        return host_of(self.url)

    def when(self) -> float:
        """Noon, local time, on the day of the match — what a photo with no date of its own is given."""
        try:
            d = datetime.strptime(self.date, "%Y-%m-%d")
        except ValueError:
            return 0.0
        return d.replace(hour=12).timestamp()

    def stem(self) -> str:
        """What its photos are called before their number: "2023-08-25 Utah State - Huskers"."""
        event = re.sub(r"\s+", " ", re.sub(r"[\\/:*?\"<>|]", " ", self.event)).strip(" .")[:60].strip()
        parts = [self.date or "Undated", event or "Photos"]
        return net_fetch.safe_name(f"{' '.join(parts)} - {self.outlet or self.host}", 180)


def host_of(url: str) -> str:
    h = (urlsplit(url).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def load_list(path: str | os.PathLike | None = None, coll: Collection = None) -> tuple[list[Gallery], dict]:
    with open(path or (coll or NEBRASKA).list_path(), encoding="utf-8") as f:
        doc = json.load(f)
    keep = Gallery.__dataclass_fields__
    return [Gallery(**{k: v for k, v in g.items() if k in keep}) for g in doc.get("galleries", [])], doc


def home(near: str | None = None, remembered: str = "", volumes: str = "/Volumes", name: str = FOLDER_NAME) -> str:
    """A collection's folder (`name`, Nebraska Volleyball's by default): the one `near` is (or is inside), else `name`
    at the top of the drive `near` is on, else a plugged-in drive's, else the last one used. "" when there's
    nothing to go by."""
    import spare_folders
    FOLDER_NAME = name                                          # noqa: N806 — the name below is this collection's
    here = ""
    if near:
        p = Path(near)
        for q in (p, *p.parents):
            if q.name == FOLDER_NAME and q.is_dir():
                return str(q)
        root = spare_folders.volume_root(near)
        if root not in (os.sep, ""):
            here = os.path.join(root, FOLDER_NAME)
            if os.path.isdir(here):
                return here
    if remembered and os.path.isdir(remembered):
        return remembered
    try:
        for name in sorted(os.listdir(volumes)):
            p = os.path.join(volumes, name, FOLDER_NAME)
            if os.path.isdir(p):
                return p
    except OSError:
        pass
    return here or (os.path.join(near, FOLDER_NAME) if near and os.path.isdir(near) else "")


# ----------------------------------------------------------------------------- a photo's addresses

@dataclass
class Photo:
    key: str                              # its original's address, sizes left off — what makes it this photo
    tries: list[str] = field(default_factory=list)   # best first
    caption: str = ""
    listed: int = 0                       # the widest size the page named (0 = didn't say)


def imgproxy_source(url: str) -> str:
    """The original that an image-resizer address names in its last part, or ""."""
    m = re.search(r"/imgproxy/[^/]+/(?:[^/]+/)*?([A-Za-z0-9_-]{24,})(?:\.[A-Za-z0-9]{2,5})?$", urlsplit(url).path)
    if not m:
        return ""
    seg = m.group(1)
    try:
        src = base64.urlsafe_b64decode(seg + "=" * (-len(seg) % 4)).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return ""
    return src if re.match(r"https?://[^\s]+$", src) else ""


_TRANSFORM = re.compile(r"^[a-z]{1,3}_[^/,]+(,[a-z]{1,3}_[^/,]+)*$")


def bare(url: str) -> str:
    """The picture as it was uploaded, where the address shows how to ask for it: the source a resizer names, an
    upload path without its transforms, a styled copy's file, a size suffix or a resizing query left off."""
    src = imgproxy_source(url)
    if src:
        return src
    m = re.search(r"/image/fetch/(?:[^/]*/)*?(https?(?::|%3A)(?:/|%2F).+)$", url, re.I)
    if m and re.match(r"https?://\S+$", unquote(m.group(1))):     # a fetching resizer (Substack's, Cloudinary's
        return unquote(m.group(1))                                  # "fetch"): the original it names, encoded last
    p = urlsplit(url)
    path = p.path
    if "/image/upload/" in path:                                   # …/image/upload/<transform>/<transform>/<file>
        head, rest = path.split("/image/upload/", 1)
        parts = unquote(rest).split("/")
        while len(parts) > 1 and _TRANSFORM.match(parts[0]):
            parts.pop(0)
        path = head + "/image/upload/" + "/".join(parts)
    path = re.sub(r"/styles/[^/]+/public/", "/", path)             # a Drupal image style's copy
    path = re.sub(r"-\d{2,4}x\d{2,4}(\.[A-Za-z0-9]{3,4})$", r"\1", path)   # WordPress's "-300x200"
    query = p.query
    if query and any(k.lower() in SIZE_KEYS for k, _ in parse_qsl(query, keep_blank_values=True)):
        query = ""
    return urlunsplit((p.scheme, p.netloc, path, query, ""))


def identity(url: str) -> str:
    p = urlsplit(bare(url))
    return f"{(p.hostname or '').lower()}{unquote(p.path)}"


def declared_width(url: str, descriptor: str = "") -> int:
    """How wide the address (or its srcset note) says the picture is; 0 when it doesn't."""
    m = re.fullmatch(r"(\d{2,5})w", descriptor.strip())
    if m:
        return int(m.group(1))
    u = unquote(url)
    for pat in (r"[?&]resize=(\d{2,5})[,x]", r"[?&](?:width|w)=(\d{2,5})\b", r"[/,]w_(\d{2,5})\b", r"/rs:[a-z]+:(\d{2,5}):",
                r"-(\d{2,4})x\d{2,4}\.[A-Za-z0-9]{3,4}(?:$|\?)"):
        m = re.search(pat, u)
        if m:
            return int(m.group(1))
    return 0


def looks_image(url: str) -> bool:
    if not url.startswith(("http://", "https://")):
        return False
    if "/imgproxy/" in url:
        return True
    return unquote(urlsplit(url).path).lower().endswith(IMAGE_EXT)


def srcset(value: str, base: str = "") -> list[tuple[str, str]]:
    """A srcset's (address, note) pairs. Addresses may have commas of their own, so entries are cut only after a
    width/density note or before the next address."""
    out = []
    for part in re.split(r"(?<=\d[wx])\s*,\s*|\s*,\s+(?=https?:|/)", _html.unescape(value or "").strip()):
        bits = part.strip().split()
        if not bits:
            continue
        note = bits[-1] if len(bits) > 1 and re.fullmatch(r"[\d.]+[wx]", bits[-1]) else ""
        out.append((urljoin(base, bits[0]), note))
    return out


class Bag:
    """The photos of a page, each with every address it was offered at; `photos()` puts the best first."""

    def __init__(self) -> None:
        self.items: dict[str, dict] = {}

    def add(self, url: str, caption: str = "", note: str = "", width: int = 0) -> None:
        url = _html.unescape(url or "").strip()
        if not looks_image(url):
            return
        key = identity(url)
        if JUNK.search(key.rsplit("/", 2)[-1]) or JUNK.search(urlsplit(url).path):
            return
        it = self.items.setdefault(key, {"urls": {}, "caption": ""})
        it["urls"][url] = max(it["urls"].get(url, 0), width or declared_width(url, note))
        if caption and len(caption) > len(it["caption"]):
            it["caption"] = caption

    def photos(self) -> list[Photo]:
        out = []
        for key, it in self.items.items():
            listed = sorted(it["urls"].items(), key=lambda kv: -kv[1])
            tries = []
            for u in [bare(listed[0][0])] + [u for u, _ in listed[:3]]:
                if u not in tries:
                    tries.append(u)
            out.append(Photo(key=key, tries=tries, caption=it["caption"], listed=listed[0][1]))
        return out


def clean_caption(text) -> str:
    if not isinstance(text, str):
        return ""
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.replace("\r", "\n").split("\n")]
    return "\n".join(ln for ln in lines if ln).strip()


def text_of(markup: str) -> str:
    t = re.sub(r"<(script|style)\b.*?</\1>", " ", markup, flags=re.S | re.I)
    t = re.sub(r"<br\s*/?>|</p>|</div>", "\n", t, flags=re.I)
    return clean_caption(_html.unescape(re.sub(r"<[^>]+>", " ", t)))


# ----------------------------------------------------------------------------- reading a page

@dataclass
class Found:
    photos: list[Photo] = field(default_factory=list)
    published: float = 0.0
    slugs: list[str] = field(default_factory=list)     # galleries the page names on its own site (read next)
    media_ids: list[str] = field(default_factory=list) # a WordPress slideshow's photos, by media id (read next)
    how: str = ""


def published_of(page: str) -> float:
    for pat in (r'"datePublished"\s*:\s*"([^"]+)"', r'property="article:published_time"\s+content="([^"]+)"',
                r'"published_time"\s*:\s*"([^"]+)"', r'<time[^>]+datetime="([^"]+)"'):
        m = re.search(pat, page)
        ts = parse_time(m.group(1)) if m else 0.0
        if ts:
            return ts
    return 0.0


def parse_time(text: str) -> float:
    t = (text or "").strip().replace("Z", "+00:00")
    t = re.sub(r"\.\d+", "", t)
    t = re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", t)
    try:
        d = datetime.fromisoformat(t)
    except ValueError:
        return 0.0
    return d.timestamp() if d.year >= 2000 else 0.0


def revive(arr: list):
    """A Nuxt page's data (`__NUXT_DATA__`: one flat list whose containers hold positions in it) as ordinary nested
    values. Shared values stay shared; anything it can't make sense of is None."""
    memo: dict[int, object] = {}
    wrappers = ("ShallowReactive", "Reactive", "Ref", "ShallowRef")

    def at(i, depth):
        if not isinstance(i, int) or isinstance(i, bool) or i < 0 or i >= len(arr) or depth > 400:
            return None
        if i in memo:
            return memo[i]
        v = arr[i]
        if isinstance(v, dict):
            out = memo[i] = {}
            for k, j in v.items():
                out[k] = at(j, depth + 1)
            return out
        if isinstance(v, list):
            if v and isinstance(v[0], str):
                memo[i] = None
                if v[0] in wrappers and len(v) > 1:
                    memo[i] = at(v[1], depth + 1)
                return memo[i]
            out = memo[i] = []
            out.extend(at(j, depth + 1) for j in v)
            return out
        memo[i] = v
        return v

    return at(0, 0) if arr else None


def nuxt_root(page: str):
    m = re.search(r'<script[^>]*id="__NUXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    if not m:
        return None
    try:
        return revive(json.loads(m.group(1)))
    except (ValueError, RecursionError):
        return None


def site_slugs(page: str) -> list[str]:
    """The galleries a Nebraska-style page names in its own data, in order."""
    out = []
    for s in re.findall(r"website-api/galleries/([A-Za-z0-9][A-Za-z0-9_-]*)/images", page.replace("\\u002F", "/")):
        if s not in out:
            out.append(s)
    return out


def site_photo(im: dict) -> Photo | None:
    """One image record of a Nebraska-style site (`url` = a resizer address naming the original)."""
    url = im.get("url") if isinstance(im, dict) else None
    if not isinstance(url, str) or "/imgproxy/" not in url:
        return None
    bag = Bag()
    bag.add(url, clean_caption(im.get("caption")) or clean_caption(im.get("alt")))
    for u, note in srcset(im.get("srcset") or ""):
        bag.add(u, note=note)
    got = bag.photos()
    return got[0] if got else None


def site_photos(doc: dict) -> list[Photo]:
    out = []
    for row in doc.get("data") or [] if isinstance(doc, dict) else []:
        p = site_photo(row.get("image") if isinstance(row, dict) and isinstance(row.get("image"), dict) else row)
        if p:
            out.append(p)
    return out


def embedded_photos(root) -> list[Photo]:
    """The photos set into a Nebraska-style article's own content (a recap's slider) — its content blocks only:
    the page's data also holds every sport's banner and the site's footer pictures."""
    out, seen = [], set()

    def walk(o, depth):
        if depth > 60 or id(o) in seen:
            return
        if isinstance(o, dict):
            seen.add(id(o))
            if isinstance(o.get("url"), str) and "/imgproxy/" in o["url"] and ("mime_type" in o or "original_name" in o):
                p = site_photo(o)
                if p and p.key not in {q.key for q in out}:
                    out.append(p)
                return
            for v in o.values():
                walk(v, depth + 1)
        elif isinstance(o, list):
            seen.add(id(o))
            for v in o:
                walk(v, depth + 1)

    data = root.get("data") if isinstance(root, dict) else None
    for k, article in (data or {}).items() if isinstance(data, dict) else []:
        if isinstance(article, dict) and "content_blocks" in article:
            walk(article["content_blocks"], 0)
    return out


def ld_photos(page: str) -> list[Photo]:
    """A page's schema.org data, where it lists a gallery's pictures (an ImageGallery, or three or more images)."""
    bag = Bag()
    for m in re.finditer(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            doc = json.loads(m.group(1))
        except ValueError:
            continue
        things = doc if isinstance(doc, list) else [doc]
        things = [t for d in things if isinstance(d, dict) for t in (d.get("@graph") if isinstance(d.get("@graph"), list) else [d])]
        for t in things:
            if not isinstance(t, dict):
                continue
            images = t.get("image") or t.get("associatedMedia")
            images = images if isinstance(images, list) else []
            images = [i for i in images if isinstance(i, dict) and (i.get("contentUrl") or i.get("url"))]
            kind = t.get("@type")
            kinds = kind if isinstance(kind, list) else [kind]
            if not images or not (any(k in ("ImageGallery", "MediaGallery", "CollectionPage") for k in kinds) or len(images) >= 3):
                continue
            for i in images:
                bag.add(str(i.get("contentUrl") or i.get("url")), clean_caption(i.get("caption") or i.get("description")),
                        width=int(i["width"]) if str(i.get("width", "")).isdigit() else 0)
    return bag.photos()


_ATTR = re.compile(r'\b(src|data-src|data-lazy-src|data-full|data-original|data-orig-file|data-large-file|data-image|'
                   r'content|href)\s*=\s*"([^"]+)"', re.I)
_SRCSET = re.compile(r'\b(?:data-)?srcset\s*=\s*"([^"]+)"', re.I)


def _gather(bag: Bag, markup: str, base: str, caption: str) -> None:
    for m in _SRCSET.finditer(markup):
        for u, note in srcset(m.group(1), base):
            bag.add(u, caption, note)
    w = re.search(r'itemprop="width"\s+content="(\d+)"', markup)
    for m in _ATTR.finditer(markup):
        bag.add(urljoin(base, _html.unescape(m.group(2))), caption, width=int(w.group(1)) if w and m.group(1) == "content" else 0)


def figure_photos(page: str, base: str) -> list[Photo]:
    """One photo for each `<figure>` — every address inside it is that picture — with its `<figcaption>`. Where
    three or more figures carry a caption, the ones without are the page's furniture and are left out."""
    bag = Bag()
    figs = [m.group(0) for m in re.finditer(r"<figure\b.*?</figure>", page, re.S | re.I)]
    told = [f for f in figs if re.search(r"<figcaption\b", f, re.I)]
    for fig in (told if len(told) >= 3 else figs):     # a gallery's photos have captions; related-story tiles don't
        cap = re.search(r'<[a-z]+[^>]*class="[^"]*caption-text[^"]*"[^>]*>(.*?)</span>\s*<span', fig, re.S | re.I) \
            or re.search(r"<figcaption\b[^>]*>(.*?)</figcaption>", fig, re.S | re.I)
        _gather(bag, fig, base, text_of(cap.group(1)) if cap else "")
    return bag.photos()


def loose_photos(page: str, base: str) -> list[Photo]:
    """The last resort: pictures linked or shown large in the page's main part."""
    m = re.search(r"<(main|article)\b.*?</\1>", page, re.S | re.I)
    body = m.group(0) if m else page
    bag = Bag()
    for a in re.finditer(r'<a\b[^>]*href="([^"]+)"[^>]*>\s*(<img\b[^>]*>)', body, re.S | re.I):
        alt = re.search(r'\balt="([^"]*)"', a.group(2))
        bag.add(urljoin(base, _html.unescape(a.group(1))), clean_caption(_html.unescape(alt.group(1))) if alt else "")
    for im in re.finditer(r"<img\b[^>]*>", body, re.I):
        tag = im.group(0)
        w = re.search(r'\bwidth="(\d+)"', tag)
        if (w and int(w.group(1)) >= 480) or "srcset" in tag:
            alt = re.search(r'\balt="([^"]*)"', tag)
            _gather(bag, tag, base, clean_caption(_html.unescape(alt.group(1))) if alt else "")
    return [p for p in bag.photos() if p.listed == 0 or p.listed >= SMALL]


_CAPTION_KEYS = ("caption", "description", "title", "alt", "headline", "name")


def answer_photos(answers: list[dict]) -> list[Photo]:
    """Pictures in the data a page was sent while it loaded (a gallery built by script): any record with a
    picture's address in it, with the caption beside it. An answer with fewer than three is page furniture."""
    out: list[Photo] = []
    for a in answers or []:
        text = a.get("t") if isinstance(a, dict) else None
        if not isinstance(text, str) or not text.lstrip().startswith(("{", "[")):
            continue
        try:
            doc = json.loads(text)
        except ValueError:
            continue
        base, bag = str(a.get("u") or ""), Bag()

        def walk(o, depth=0):
            if depth > 40:
                return
            if isinstance(o, dict):
                cap = next((clean_caption(o[k]) for k in _CAPTION_KEYS if isinstance(o.get(k), str) and o[k].strip()), "")
                for v in o.values():
                    if isinstance(v, str) and 8 < len(v) < 2000 and re.search(r"\.(jpe?g|png|webp)(\?|$)", v, re.I):
                        bag.add(urljoin(base, v), cap)
                    else:
                        walk(v, depth + 1)
            elif isinstance(o, list):
                for v in o:
                    walk(v, depth + 1)

        walk(doc)
        got = bag.photos()
        if len(got) >= 3:
            out += [p for p in got if p.key not in {q.key for q in out}]
    return out


def media_ids(page: str) -> list[str]:
    """The photos of a slideshow on a student paper's WordPress site (SNO: `data-photo-ids='174569,174570,…'`), by
    their media ids, in order. The page shows the first slide only; the site's own media API names every one's file."""
    out: list[str] = []
    for ids in re.findall(r"""data-photo-ids\s*=\s*['"]([\d,\s]+)['"]""", page):
        for i in re.findall(r"\d+", ids):
            if i not in out:
                out.append(i)
    return out


def wp_photos(rows: list) -> list[Photo]:
    """WordPress media records (`/wp-json/wp/v2/media`) as photos: the original upload first — WordPress keeps a
    large upload's own file beside its "-scaled" copy (`media_details.original_image`) — with its caption."""
    out = []
    for r in rows if isinstance(rows, list) else []:
        src = r.get("source_url") if isinstance(r, dict) else None
        if not isinstance(src, str) or not src.startswith("http"):
            continue
        caption = text_of(str((r.get("caption") or {}).get("rendered") or "")) or clean_caption(r.get("alt_text"))
        details = r.get("media_details") if isinstance(r.get("media_details"), dict) else {}
        original = details.get("original_image")
        tries = [src]
        if isinstance(original, str) and original and "/" not in original:
            tries.insert(0, src.rsplit("/", 1)[0] + "/" + original)
        out.append(Photo(key=identity(src), tries=list(dict.fromkeys(tries)), caption=caption,
                         listed=int(details.get("width") or 0)))
    return out


def read_page(url: str, page: str, answers: list[dict] | None = None) -> Found:
    """What a gallery page holds, by the first way that finds something (module notes)."""
    found = Found(published=published_of(page))
    found.slugs = site_slugs(page)
    if found.slugs:
        found.how = "the site's gallery"
        return found
    found.media_ids = media_ids(page)
    if len(found.media_ids) >= 3:
        found.how = "the paper's photo library"
        return found
    found.media_ids = []
    root = nuxt_root(page)
    ways = (("the article's own photos", lambda: embedded_photos(root) if root is not None else []),
            ("the page's gallery data", lambda: ld_photos(page)),
            ("the page's figures", lambda: figure_photos(page, url)),
            ("what the page was sent", lambda: answer_photos(answers or [])),
            ("pictures in the page", lambda: loose_photos(page, url)))
    for how, read in ways:                  # the first way that finds a gallery's worth; failing that, the most
        photos = read()
        if len(photos) > len(found.photos):
            found.photos, found.how = photos, how
        if len(photos) >= 3:
            break
    return found


# -- the university archive

def archive_listing(page: str, base: str) -> tuple[list[tuple[str, str]], list[str]]:
    """A tag's or term's grid: (photo page, file title) for each tile, and the other pages of the grid."""
    items = []
    for m in re.finditer(r'<a\b[^>]*href="([^"]*/media/\d+)"[^>]*>\s*<img\b[^>]*\btitle="([^"]*)"', page, re.S | re.I):
        it = (urljoin(base, m.group(1)), _html.unescape(m.group(2)))
        if it not in items:
            items.append(it)
    pages = []
    for m in re.finditer(r'href="(\?page=\d+[^"]*)"', page):
        u = urljoin(base, _html.unescape(m.group(1)))
        if u not in pages:
            pages.append(u)
    return items, pages


def archive_photo(page: str, base: str) -> tuple[Photo | None, str]:
    """A photo's own page in the archive: the file, its caption (the page's text, not the cut-off alt), its title."""
    m = re.search(r'media--view-mode-full.*?<img\b[^>]*\bsrc="([^"]+)"[^>]*>', page, re.S | re.I) \
        or re.search(r'<img\b[^>]*\bsrc="(/sites/default/files/[^"]+)"[^>]*>', page, re.I)
    if not m:
        return None, ""
    tag = m.group(0)[m.group(0).rfind("<img"):]
    alt = re.search(r'\balt="([^"]*)"', tag)
    title = re.search(r'\btitle="([^"]*)"', tag)
    start = clean_caption(_html.unescape(alt.group(1))) if alt else ""
    caption = start
    if start:
        for d in re.finditer(r"<div>([^<]{20,3000})</div>", page):
            t = clean_caption(_html.unescape(d.group(1)))
            if t.startswith(start[:40]) and len(t) > len(caption):
                caption = t
    bag = Bag()
    bag.add(urljoin(base, _html.unescape(m.group(1))), caption)
    got = bag.photos()
    return (got[0] if got else None), (_html.unescape(title.group(1)) if title else "")


def shoot_day(title: str) -> str:
    """The archive names its files by the day they were shot: "251120_NU_vs_Iowa_1098.jpg" → "251120"."""
    m = re.match(r"(\d{6})_", title or "")
    return m.group(1) if m else ""


# ----------------------------------------------------------------------------- the record

class Record:
    """`.nebraska-volleyball.json` in the folder: photo → file, and the galleries read to the end."""

    def __init__(self, folder: str | os.PathLike, name: str = RECORD) -> None:
        self.folder = Path(folder)
        self.path = self.folder / name
        doc, _how = net_fetch.load_json(self.path)
        self.doc = doc if isinstance(doc, dict) else {}
        self.doc.setdefault("photos", {})
        self.doc.setdefault("galleries", {})
        self.dirty = False
        self.lock = threading.Lock()
        self.saving = threading.Lock()

    def file_of(self, key: str) -> str:
        """The file a photo was saved as, if it's still there."""
        name = self.doc["photos"].get(key)
        return name if isinstance(name, str) and (self.folder / name).is_file() else ""

    def have(self, key: str) -> bool:
        """Whether a photo is not to be fetched: its file is here, or the person took it out on purpose
        (`removed` — a photo removed from a player's folder as "not her" must not come back by itself)."""
        return bool(self.file_of(key)) or key in self.doc.get("removed", {})

    def keys_named(self, names: Iterable[str]) -> list[str]:
        want = set(names)
        return [k for k, name in self.doc["photos"].items() if isinstance(name, str) and name in want]

    def set_removed(self, keys: Iterable[str], on: bool = True) -> int:
        """Notes photos as taken out on purpose (or, `on` False, takes the note back): how many changed."""
        n = 0
        with self.lock:
            removed = self.doc.setdefault("removed", {})
            for k in keys:
                if on and k not in removed:
                    removed[k] = round(time.time(), 3)
                    n += 1
                elif not on and removed.pop(k, None) is not None:
                    n += 1
            self.dirty = self.dirty or bool(n)
        return n

    def add(self, key: str, name: str) -> None:
        with self.lock:
            self.doc["photos"][key] = name
            self.dirty = True

    def finished(self, g: Gallery) -> dict | None:
        d = self.doc["galleries"].get(g.url)
        return d if isinstance(d, dict) and d.get("done") else None

    def note(self, g: Gallery, **facts) -> None:
        with self.lock:
            self.doc["galleries"].setdefault(g.url, {}).update(facts)
            self.dirty = True

    def save(self) -> None:
        with self.saving:                                   # galleries finish at the same time: one write at a time
            with self.lock:
                if not self.dirty:
                    return
                data = json.dumps(self.doc, indent=1, ensure_ascii=False).encode("utf-8")
                self.dirty = False
            sc.make_folder(self.folder)
            net_fetch.keep_backup(self.path)
            sc.write_file(self.path, data)


# ----------------------------------------------------------------------------- captions

def has_caption(path: str, tool) -> bool:
    if tool:
        out = tool.run("-s3", "-m", "-q", "-IPTC:Caption-Abstract", "-EXIF:ImageDescription", "-XMP-dc:Description", path)
        return bool(out.strip())
    try:
        from PIL import Image
        with Image.open(path) as im:
            return bool(str(im.getexif().get(0x010E) or "").strip())
    except Exception:
        return False


def keep_caption(path: str, caption: str, tool) -> str:
    """A caption the photo carries is left as it is; one it lacks is written from the gallery's. Returns "kept",
    "written", or "none" (nothing to write, or no ExifTool to write it with). Written where the iPhone reads a
    caption: IPTC Caption-Abstract (JPEG/TIFF), EXIF ImageDescription, XMP description."""
    if has_caption(path, tool):
        return "kept"
    caption = clean_caption(caption)
    if not caption or not tool:
        return "none"
    esc = _html.escape(caption, quote=False).replace("\n", "&#xa;")
    tags = [f"-EXIF:ImageDescription={esc}", f"-XMP-dc:Description={esc}"]
    if path.lower().endswith((".jpg", ".jpeg", ".tif", ".tiff")):
        tags.insert(0, f"-IPTC:Caption-Abstract={esc}")
    out = tool.run("-m", "-E", "-overwrite_original_in_place", "-codedcharacterset=utf8", *tags, path)
    return "written" if "1 image files updated" in out else "none"


def measure(path: str) -> tuple[int, int, str]:
    """(width, height, extension) of a downloaded picture — (0, 0, "") when it isn't one, or isn't whole."""
    try:
        from PIL import Image
        with Image.open(path) as im:
            fmt, size = (im.format or "").upper(), im.size
            im.verify()
    except Exception:
        return 0, 0, ""
    ext = {"JPEG": ".jpg", "MPO": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif", "TIFF": ".tif", "AVIF": ".avif",
           "HEIF": ".heic"}.get(fmt, "")
    return size[0], size[1], ext


# ----------------------------------------------------------------------------- the run

@dataclass
class Options:
    groups: set = field(default_factory=lambda: {k for k, _ in GROUPS})
    dead: bool = False        # also try the links the list calls dead
    without: bool = False     # also the galleries the list marks "without" (games the person didn't play)
    again: bool = False       # go through galleries already read to the end


@dataclass
class Outcome:
    new: list[str] = field(default_factory=list)      # paths saved by this run
    had: int = 0                                      # photos already in the folder
    failed: list[str] = field(default_factory=list)   # "photo 12: HTTP 404"
    small: int = 0                                    # thumbnails left out
    total: int = 0
    why: str = ""                                     # why the gallery couldn't be read ("" = it was)
    how: str = ""
    captions: int = 0
    dated: int = 0


class Browser:
    """What the window's browser does for a run (both called from the run's thread, both wait): `page` loads an
    address the way a person would and gives back (the page as shown, the data it was sent, why not); `data`
    fetches one address from inside that page."""

    def page(self, url: str) -> tuple[str, list[dict], str]:
        return "", [], "no browser"

    def data(self, url: str, referer: str) -> tuple[bytes | None, str]:
        return None, "no browser"


# A plain request turned away — read in the window's browser instead (402: how the Gannett papers, IndyStar and Hawk
# Central, answer one).
REFUSED = re.compile(r"HTTP (401|402|403|405|406|409|410|429|5\d\d)|sent a page|page instead", re.I)


class Run:
    """One pass over the chosen galleries. `on(what, **facts)` is told as it goes (from the run's thread):
    "gallery" (g, state, text), "progress" (g, done, total), "saved" (g, paths), "finished" (g, outcome)."""

    def __init__(self, folder: str, opts: Options, browser: Browser | None = None,
                 on: Callable[..., None] | None = None, stop: Callable[[], bool] | None = None,
                 list_doc: dict | None = None, coll: Collection = NEBRASKA) -> None:
        self.folder = Path(folder)
        self.coll = coll
        self.opts = opts
        self.browser = browser
        self.on = on or (lambda what, **facts: None)
        self.stop = stop or (lambda: False)
        self.list_doc = list_doc or {}
        self.record = Record(folder, coll.record)
        self.walled: set[str] = set()          # sites that refused a plain request: straight to the browser
        self.last: dict[str, float] = {}
        self.lock = threading.Lock()
        self.archive_index: list[tuple[str, str]] | None = None
        self.archive_lock = threading.Lock()              # the archive's listing is walked once, by whoever's first
        self.parallel = max(1, GALLERIES)
        path = sc.find_exiftool()
        # one ExifTool per gallery at work: dates and captions are written for every photo, and a single session
        # would make three galleries take turns there
        self.tool = sc.ExifPool(path, size=self.parallel) if path else None
        self.tmp = tempfile.mkdtemp(prefix=f"{coll.key}-galleries-")
        self.saved_at = time.monotonic()

    def close(self) -> None:
        if self.tool:
            self.tool.close()
        self.record.save()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- asking

    def _pace(self, url: str, gap: float) -> None:
        host = host_of(url)
        with self.lock:
            due = self.last.get(host, 0.0) + gap
            now = time.monotonic()
            self.last[host] = max(now, due)
        if due > now:
            net_fetch.wait(due - now, self.stop)

    def _plain(self, url: str, referer: str = "") -> tuple[bytes | None, str]:
        self._pace(url, PAGE_GAP)
        head = dict(HEAD, **({"Referer": referer} if referer else {}))
        body, _kind, why = net_fetch.fetch_bytes(url, head, max_bytes=24 << 20, timeout=40, attempts=3, busy=True,
                                                 stop=self.stop)
        return body, why

    def _page(self, url: str, shown: bool = False) -> tuple[str, list[dict], str, bool]:
        """(page, data it was sent, why not, read in the browser?)."""
        host = host_of(url)
        why = ""
        if not shown and host not in self.walled:
            body, why = self._plain(url)
            if body is not None:
                return body.decode("utf-8", "replace"), [], "", False
            if not REFUSED.search(why) or not self.browser:
                return "", [], why, False
            self.walled.add(host)
        if not self.browser:
            return "", [], why or "this site needs the browser", False
        self._pace(url, PAGE_GAP)
        page, answers, bwhy = self.browser.page(url)
        return page, answers, ("" if page else bwhy or why or "the page didn't load"), True

    def _json(self, url: str, referer: str) -> tuple[dict | None, str]:
        doc, why = self._data(url, referer)
        return (doc, "") if isinstance(doc, dict) else (None, why or "the site's answer wasn't data")

    def _data(self, url: str, referer: str):
        """Any JSON answer (an object or a list), or (None, why)."""
        body, why = (None, "") if host_of(url) in self.walled else self._plain(url, referer)
        if body is None and self.browser and (host_of(url) in self.walled or REFUSED.search(why)):
            self.walled.add(host_of(url))
            self._pace(url, PAGE_GAP)
            body, why = self.browser.data(url, referer)
        if body is None:
            return None, why
        try:
            doc = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            return None, "the site's answer wasn't data"
        return (doc, "") if isinstance(doc, (dict, list)) else (None, "the site's answer wasn't data")

    # -- reading

    def read(self, g: Gallery) -> tuple[list[Photo], float, str, str]:
        """(photos, the gallery's own date, how it was read, why not)."""
        if g.host == ARCHIVE:
            return self._read_archive(g)
        page, answers, why, shown = self._page(g.url)
        if not page:
            return [], 0.0, "", why
        found = read_page(g.url, page, answers)
        if not found.photos and not found.slugs and not found.media_ids and not shown and self.browser:
            page2, answers2, _why2, _ = self._page(g.url, shown=True)      # built by script: look at it as shown
            if page2:
                later = read_page(g.url, page2, answers2)
                if later.photos or later.slugs:
                    found = later
        photos = list(found.photos)
        for slug in found.slugs:
            n, last = 1, 1
            while n <= min(last, 80) and not self.stop():
                doc, why = self._json(f"https://{urlsplit(g.url).netloc}/website-api/galleries/{slug}/images?page={n}", g.url)
                if doc is None:
                    if not photos:
                        return [], found.published, found.how, why
                    break
                photos += [p for p in site_photos(doc) if p.key not in {q.key for q in photos}]
                meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}
                last = int(meta.get("last_page") or 1)
                n += 1
        if found.media_ids:
            parts = urlsplit(g.url)
            for i in range(0, len(found.media_ids), 100):
                if self.stop():
                    break
                chunk = ",".join(found.media_ids[i:i + 100])
                rows, why = self._data(f"{parts.scheme}://{parts.netloc}/wp-json/wp/v2/media?include={chunk}"
                                       f"&orderby=include&per_page=100", g.url)
                if rows is None:
                    if not photos:
                        return [], found.published, found.how, why
                    break
                photos += [p for p in wp_photos(rows) if p.key not in {q.key for q in photos}]
        if not photos:
            return [], found.published, found.how, "no photos were found on its page"
        return photos, found.published, found.how, ""

    def _archive_pages(self, first: str) -> list[tuple[str, str]]:
        """Every tile of a tag's or term's grid, across its pages."""
        items, todo, seen = [], [first], set()
        while todo and len(seen) < 60 and not self.stop():
            url = todo.pop(0)
            seen.add(url)
            body, _why = self._plain(url)
            if body is None:
                break
            got, pages = archive_listing(body.decode("utf-8", "replace"), url)
            items += [it for it in got if it not in items]
            todo += [p for p in pages if p not in seen and p not in todo and p.split("?")[0] == first.split("?")[0]]
        return items

    def _read_archive(self, g: Gallery) -> tuple[list[Photo], float, str, str]:
        if "/media/" in g.url:
            body, why = self._plain(g.url)
            if body is None:
                return [], 0.0, "", why
            first, title = archive_photo(body.decode("utf-8", "replace"), g.url)
            pages, day = [], shoot_day(title)
            listing = str(self.list_doc.get("archive_listing") or "")
            if day and listing:                       # the rest of its set: the same day in the Volleyball listing
                with self.archive_lock:
                    if self.archive_index is None:
                        self.archive_index = self._archive_pages(listing)
                pages = [u for u, t in self.archive_index if shoot_day(t) == day and u != g.url]
            photos = [first] if first else []
        else:
            pages, photos = [u for u, _t in self._archive_pages(g.url)], []
        for url in pages:
            if self.stop():
                break
            body, _why = self._plain(url)
            p = archive_photo(body.decode("utf-8", "replace"), url)[0] if body is not None else None
            if p and p.key not in {q.key for q in photos}:
                photos.append(p)
        return photos, 0.0, "the archive's pages", "" if photos else "no photos were found on its page"

    # -- one photo

    def _fetch(self, url: str, referer: str, path: str) -> tuple[bool, str]:
        self._pace(url, PHOTO_GAP)
        if host_of(url) not in self.walled:
            got, why = net_fetch.fetch_to_file(url, dict(HEAD, Referer=referer), path, attempts=2, stop=self.stop,
                                               resume=False, limit=300)
            if got:
                return True, ""
            if not (self.browser and REFUSED.search(why)):
                return False, why
        if not self.browser:
            return False, "refused"
        data, why = self.browser.data(url, referer)
        if not data:
            return False, why
        with open(path, "wb") as f:
            f.write(data)
        return True, ""

    def fetch(self, photo: Photo, referer: str, n: int) -> tuple[str, int, int, str, str]:
        """The photo at its best: (temp file, width, height, extension, why not)."""
        best: tuple[str, int, int, str] | None = None
        why = "no address"
        for i, url in enumerate(photo.tries):
            if self.stop():
                return "", 0, 0, "", "stopped"
            if best and best[1] >= photo.listed:
                break                                    # as wide as anything the page offered
            path = os.path.join(self.tmp, f"{threading.get_ident()}-{n}-{i}")
            ok, w = self._fetch(url, referer, path)
            if not ok:
                why = w
                continue
            width, height, ext = measure(path)
            if not width:
                why = "what came wasn't a whole picture"
                _unlink(path)
                continue
            if best is None or width * height > best[1] * best[2]:
                if best:
                    _unlink(best[0])
                best = (path, width, height, ext)
            else:
                _unlink(path)
        if not best:
            return "", 0, 0, "", why
        return best[0], best[1], best[2], best[3], ""

    # -- one gallery

    def gallery(self, g: Gallery) -> Outcome:
        out = Outcome()
        done = self.record.finished(g)
        if done and not self.opts.again:
            out.had = out.total = int(done.get("count") or 0)
            out.how = "read before"
            return out
        self.on("gallery", g=g, state="reading", text="Reading the gallery…")
        try:
            free = shutil.disk_usage(self.folder if self.folder.is_dir() else self.folder.parent).free
        except OSError:
            free = LOW_DISK + 1
        if free < LOW_DISK:
            out.why = "the drive is nearly full"
            return out
        photos, published, out.how, out.why = self.read(g)
        if out.why or self.stop():
            return out
        out.total = len(photos)
        stem, when = g.stem(), g.when() or published
        self.on("progress", g=g, done=0, total=out.total)
        todo = []
        for n, p in enumerate(photos, 1):
            if self.record.have(p.key):
                out.had += 1
            else:
                todo.append((n, p))
        count = out.had
        with ThreadPoolExecutor(LANES) as pool:
            for (n, p), got in zip(todo, pool.map(lambda np: self.fetch(np[1], g.url, np[0]), todo)):
                path, width, height, ext, why = got
                count += 1
                self.on("progress", g=g, done=count, total=out.total)
                if why == "stopped" or self.stop():
                    _unlink(path)
                    continue
                if not path:
                    out.failed.append(f"photo {n}: {why}")
                    continue
                if max(width, height) < SMALL:
                    out.small += 1
                    _unlink(path)
                    self.record.add(p.key, "")              # a thumbnail: not asked for again
                    continue
                ext = ext or os.path.splitext(urlsplit(p.tries[0]).path)[1].lower() or ".jpg"
                final = path + ext
                os.replace(path, final)
                if keep_caption(final, p.caption, self.tool) == "written":
                    out.captions += 1
                if sc.apply_date(final, when, self.tool) == "post":
                    out.dated += 1
                placed = None
                for name in (f"{stem} {n:03d}{ext}", *(f"{stem} {n:03d} ({k}){ext}" for k in range(2, 30))):
                    try:
                        placed = social.place(final, self.folder, name)
                    except OSError as e:
                        out.failed.append(f"photo {n}: couldn't be saved ({e})")
                        break
                    if placed:
                        self.record.add(p.key, name)
                        out.new.append(placed)
                        break
                _unlink(final)
                if time.monotonic() - self.saved_at > 60:
                    self.saved_at = time.monotonic()
                    self.record.save()
        if out.new:
            self.on("saved", g=g, paths=list(out.new))
        if not self.stop() and not out.failed:
            self.record.note(g, done=int(time.time()), count=out.total, how=out.how)
        self.record.save()
        return out

    def _one(self, g: Gallery) -> None:
        if self.stop():
            return
        try:
            out = self.gallery(g)
        except Exception as e:                              # one gallery's trouble mustn't end the run
            out = Outcome(why=f"{type(e).__name__}: {e}")
        self.on("finished", g=g, outcome=out)

    def run(self, galleries: list[Gallery]) -> None:
        """Every gallery, `parallel` at a time, in the list's order of starting. Each site is still paced as one
        (`_pace` is per host, across all of them), so three galleries from one site go no faster at its pages —
        the gain is galleries from different sites at once, and their photos and metadata in parallel."""
        try:
            with ThreadPoolExecutor(self.parallel, thread_name_prefix="nebraska-gallery") as pool:
                for f in [pool.submit(self._one, g) for g in galleries]:
                    f.result()
        finally:
            self.close()


def _unlink(path: str) -> None:
    try:
        if path:
            os.remove(path)
    except OSError:
        pass


def chosen(galleries: list[Gallery], opts: Options) -> list[Gallery]:
    return [g for g in galleries if g.group in opts.groups and (opts.dead or g.status != "dead")
            and (opts.without or g.status != "without")]


# ----------------------------------------------------------------------------- galleries newer than the list

def _central(ts: float) -> str:
    """The day in Lincoln a time falls on (galleries go up the night of the match, already the next day in UTC)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.fromtimestamp(ts, ZoneInfo("America/Chicago")).strftime("%Y-%m-%d")
    except Exception:
        return (datetime.fromtimestamp(ts, timezone.utc) - timedelta(hours=6)).strftime("%Y-%m-%d")


def newer(list_doc: dict, known: list[Gallery], stop: Callable[[], bool] | None = None) -> tuple[list[Gallery], str]:
    """Volleyball galleries Nebraska has published since the list was made (its own gallery feed, newest first)."""
    since = str(list_doc.get("read") or "")
    have = {g.url.rstrip("/") for g in known}
    out, why = [], ""
    for feed in list_doc.get("feeds") or []:
        body, _kind, w = net_fetch.fetch_bytes(feed, HEAD, max_bytes=24 << 20, timeout=40, attempts=2, busy=True, stop=stop)
        if body is None:
            why = w
            continue
        try:
            rows = json.loads(body.decode("utf-8", "replace")).get("data") or []
        except (ValueError, AttributeError):
            why = "the site's answer wasn't data"
            continue
        for r in rows:
            url = str(r.get("permalink") or "").rstrip("/") if isinstance(r, dict) else ""
            ts = parse_time(str(r.get("published_at") or "")) if url else 0.0
            if not url or not ts or url in have or r.get("type") != "gallery":
                continue
            day = _central(ts)
            if day <= since:
                continue
            have.add(url)
            title = re.sub(r"\s*[-–]?\s*\(?photos?\)?\s*$", "", str(r.get("title") or ""), flags=re.I).strip()
            out.append(Gallery(url=url, date=day, event=title or "Nebraska Volleyball", outlet="Huskers",
                               group="nebraska", status="new"))
    return sorted(out, key=lambda g: g.date), why
