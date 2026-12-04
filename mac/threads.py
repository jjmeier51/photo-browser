"""Threads profiles: which of the posts a profile's page loads are the profile's own, and their photos and videos.

Photo Browser for Mac ▸ right-click a folder ▸ Download ▸ **Download Threads Profile…** opens the profile in a
browser the person can see and sign in to (threads_downloader.py), goes through its tabs, and downloads every photo
and video the profile posted. This file is the part with no window in it.

How a profile is read — **nothing here asks Threads anything**. The window's browser loads the profile's own page
and scrolls it at a person's pace; a script put into the page keeps a copy of every data answer the page itself
receives (fanfix.HOOK_JS — the watcher the Instagram, Fanfix and Depop windows use: the data written into the page,
and each answer to the page's own requests as more posts load). `Reader.read_text` looks through those copies for
things shaped like a post. Threads is built on Instagram's, and a post there is an Instagram media object:

    {"pk": "3401…", "code": "C8H5FiCtESk", "taken_at": 1718000000, "user": {"username": "jane", "pk": "…"},
     "caption": {"text": "…"}, "like_count": 12,
     "image_versions2": {"candidates": [{"url": …, "width": 1440, "height": 1800}, …]},     a photo (largest taken)
     "video_versions": [{"type": 101, "url": …}, …],                                        a video
     "carousel_media": [{…image_versions2…}, {…video_versions…}],                           several
     "text_post_app_info": {"share_info": {"reposted_post": {…}, "quoted_post": {…}}}}

so `instagram.media` picks the best of each (the largest photo; the best video, its two DASH halves when those are
better than the one-file version). What a post is isn't taken from a type number: several when it has
`carousel_media`, a video when it has `video_versions`, else a photo when it has picture candidates — a post of
words alone has none and gives nothing. It is found by shape, not by the address of the answer it came in, so it
goes on working when Threads moves its private API about.

**Only the profile's own posts.** A profile's page also loads other people's: the post a reply answers, a post it
quotes, suggested accounts. A post is taken when its own `user` is the profile's (by name, else by number). A
repost is the profile passing on someone else's post — left out unless asked for, and then kept apart in a
`Reposts` folder.

Files are named for the post — `<code>.jpg`, `<code>_1.jpg`, `_2.mp4`… (a post's place among its pictures, the
way the Instagram downloader names them) — into `<folder>/Threads/<handle>`, tagged "threads", dated with the post's
own time. The folder's `.threads.json` (social.Record) remembers which posts are in, so a later run takes only
what's new and a file deleted on purpose isn't fetched again. A post counts as in only when every one of its
pictures is.

Threads belongs to Meta, whose terms don't allow automated collecting. This reads only what the person's own
signed-in browser is shown as the profile is scrolled, no faster than a person would, and answers no check itself
(the person does, in the page). It has never been run against Threads: `shape` / `report` write down the layout of
what a page loaded (names and kinds of values — never the values) so the reader can be fitted if Threads' data
turns out different.
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

import app_identity
import instagram as ig
import social

TAG = "threads"
KEYWORD = "Threads"
RECORD = ".threads.json"
FORMAT = "photobrowser-threads"
SITE = "https://www.threads.com/"
DOMAINS = ("threads.com", "threads.net")     # (the site moved from .net to .com; links to either are the same profile)
FOLDER = "Threads"
REPOSTS = "Reposts"
MAIN, MEDIA, REPLIES, REPOSTED = "", "media", "replies", "reposts"      # a profile's tabs, as its addresses name them
TAB_NAMES = {MAIN: "Threads", MEDIA: "Media", REPLIES: "Replies", REPOSTED: "Reposts"}
SEEN_RUN = 30                                # posts with pictures in a row already here before a tab's scrolling may stop

# What a plain request for a picture says it is: itself. (Never a browser's name — a file the picture server won't
# give to this is downloaded by the window's own browser instead.)
HEAD = {"User-Agent": f"{app_identity.APP_NAME.replace(' ', '')}/1.0 (personal photo downloader)", "Accept": "*/*"}

# A stand-in site for the tests (PHOTO_BROWSER_THREADS_TEST=http://127.0.0.1:<port>). Never set in use.
_TEST = os.environ.get("PHOTO_BROWSER_THREADS_TEST", "").rstrip("/")
if _TEST:
    SITE = _TEST + "/"
    DOMAINS = DOMAINS + (urlsplit(_TEST).hostname or "",)

_HANDLE = re.compile(r"^[A-Za-z0-9._]{1,30}$")
_MEDIA_KEYS = ("image_versions2", "carousel_media", "video_versions")
ODD = ig.ODD


# ----------------------------------------------------------------------------- addresses

def on_site(host: str) -> bool:
    h = (host or "").lower().split(":")[0]
    return any(h == d or h.endswith("." + d) for d in DOMAINS if d)


def clean_handle(text: str) -> str:
    """"@jane", " jane ", "threads.com/@jane/post/C8H…?x=1", "https://www.threads.net/@jane" → "jane"; "" when it
    isn't a handle (a handle is letters, digits, dots and underscores)."""
    h = unquote((text or "").strip())
    m = re.search(r"threads\.(?:com|net)/+@?([^/?#\s]+)", h, re.I)
    if m:
        h = m.group(1)
    elif "://" in h or "/" in h.strip("/"):
        parts = [p for p in urlsplit(h if "://" in h else "//" + h).path.split("/") if p]
        h = next((p for p in parts if p.startswith("@")), "")
    h = h.strip("/").lstrip("@").strip()
    return h if _HANDLE.match(h) else ""


def profile_url(handle: str, tab: str = MAIN) -> str:
    return f"{SITE}@{handle}" + (f"/{tab}" if tab else "")


def tab_of(url: str, handle: str) -> str | None:
    """Which of the profile's tabs an address is: "" (its main page), "media", "replies", "reposts"… — None when
    it isn't one of this profile's tabs (a post's own page, someone else, the login)."""
    parts = [p for p in urlsplit(url or "").path.split("/") if p]
    if not parts or unquote(parts[0]).lower() != "@" + handle.lower():
        return None
    if len(parts) == 1:
        return MAIN
    return parts[1].lower() if len(parts) == 2 and re.fullmatch(r"[a-z_]{2,24}", parts[1].lower()) else None


def tabs_shown(links, handle: str) -> dict[str, str]:
    """The profile's tabs among the links its page shows ({"media": address, …}) — the main page left out."""
    out: dict[str, str] = {}
    for href in links if isinstance(links, list) else []:
        if isinstance(href, str):
            tab = tab_of(href, handle)
            if tab and tab not in out:
                out[tab] = href
    return out


# ----------------------------------------------------------------------------- posts

@dataclass
class Post:
    key: str                               # its shortcode, else its number: what the record and the files are named for
    owner: str = ""                        # who posted it (lower case; "" when the data doesn't say)
    owner_id: str = ""
    date: float = 0
    caption: str = ""
    likes: int = -1
    media: list = field(default_factory=list)          # instagram.Media, in the post's order
    repost: bool = False                   # someone else's post the profile passed on
    reposted: "Post | None" = None         # …and, on the profile's own (empty) repost, the post it passed on

    @property
    def photos(self) -> int:
        return sum(1 for m in self.media if not m.video)

    @property
    def videos(self) -> int:
        return sum(1 for m in self.media if m.video)


def looks_like_post(d: dict) -> bool:
    """A post: something with an id, Instagram's media fields, and something only a post has (who, when, what it
    says) — a carousel's own pictures have the media fields too, but sit inside their post and are never met alone."""
    if not any(k in d for k in _MEDIA_KEYS):
        return False
    if not (isinstance(d.get("code"), str) and d["code"]) and not ig.id_string(d.get("pk")):
        return False
    return any(k in d for k in ("user", "taken_at", "caption", "text_post_app_info"))


def posts_in(doc, out: list | None = None, depth: int = 0) -> list[dict]:
    """Every post object in what a page loaded, outermost first: a post inside another (the one it quotes or
    passes on) is that post's business, not a find of its own."""
    out = [] if out is None else out
    if depth > 120:
        return out
    if isinstance(doc, dict):
        if looks_like_post(doc):
            out.append(doc)
            return out
        for v in doc.values():
            if isinstance(v, (dict, list)):
                posts_in(v, out, depth + 1)
    elif isinstance(doc, list):
        for v in doc:
            if isinstance(v, (dict, list)):
                posts_in(v, out, depth + 1)
    return out


def media(d: dict) -> list:
    """A post's photos and videos, the best of each (`instagram.media`), told by what the post holds."""
    many = d.get("carousel_media")
    if isinstance(many, list) and many:
        return [m for c in many if isinstance(c, dict) for m in media(c)]
    if any(isinstance(v, dict) and v.get("url") for v in d.get("video_versions") or []):
        return ig.media({**d, "media_type": 2, "carousel_media": None})
    return ig.media({**d, "media_type": 1, "carousel_media": None})


def post_from(d: dict, inner: bool = False) -> Post | None:
    """The post in one of the page's objects — None when it's in a shape that can't be read."""
    try:
        key = d.get("code") if isinstance(d.get("code"), str) and d.get("code") else ig.id_string(d.get("pk"))
        if not key or not re.fullmatch(r"[A-Za-z0-9_-]{3,40}", key):
            return None
        u = d.get("user") if isinstance(d.get("user"), dict) else {}
        cap = d.get("caption") if isinstance(d.get("caption"), dict) else {}
        likes = d.get("like_count")
        post = Post(key, ig.uname(u), ig.id_string(u.get("pk")) or ig.id_string(u.get("id")) or "",
                    ig._number(d.get("taken_at")), ig.text_of(cap.get("text")),
                    int(likes) if isinstance(likes, (int, float)) and not isinstance(likes, bool) else -1,
                    [m for m in media(d) if isinstance(m.url, str) and m.url.startswith(("http://", "https://"))])
        if not inner:
            info = d.get("text_post_app_info") if isinstance(d.get("text_post_app_info"), dict) else {}
            share = info.get("share_info") if isinstance(info.get("share_info"), dict) else {}
            passed = share.get("reposted_post")
            if isinstance(passed, dict) and looks_like_post(passed):
                post.reposted = post_from(passed, inner=True)
        return post
    except ODD:
        return None


class Reader:
    """A profile's posts, gathered from what its pages load. Not thread-safe: one thread reads."""

    def __init__(self, handle: str, done: set[str] | None = None, reposts: bool = False, user_id: str = "") -> None:
        self.handle = handle.lower()
        self.user_id = user_id
        self.done = set(done or ())               # posts already downloaded (the record's)
        self.reposts = reposts
        self.posts: dict[str, Post] = {}          # the profile's posts with photos or videos, by key
        self.met: set[str] = set()                # every post of the profile's met (words-only ones too)
        self.every: set[str] = set()              # every post met, anyone's: grows for as long as the page loads more
        self.others = 0                           # other people's posts the pages loaded
        self.unreadable = 0
        self.before: set[str] = set()             # what was known when the tab now open was opened…
        self.run = 0                              # …and how many of its posts in a row were among those
        self.tab_met: set[str] = set()            # the posts with pictures this tab has shown
        self.tab_posts = 0

    def begin_tab(self) -> None:
        self.before = self.done | set(self.posts)
        self.tab_met = set()
        self.run = self.tab_posts = 0

    @property
    def enough(self) -> bool:
        """The tab has shown `SEEN_RUN` posts in a row that were already known: what follows is known too."""
        return self.run >= SEEN_RUN

    def theirs(self, post: Post, tab: str) -> bool:
        if post.owner:
            return post.owner == self.handle
        if post.owner_id and self.user_id:
            return post.owner_id == self.user_id
        return tab in (MAIN, MEDIA) and not post.owner_id      # no one named: only on the profile's own listings

    def read_text(self, text: str, tab: str = MAIN) -> list[Post]:
        """The posts to download that one of the page's answers adds — new to this run, in the page's order."""
        import fanfix
        try:
            docs = fanfix.documents(text)
        except ODD + (RecursionError,):
            return []
        new: list[Post] = []
        for doc in docs:
            for d in posts_in(doc):
                post = post_from(d)
                if post is None:
                    self.unreadable += 1
                    continue
                self.every.add(post.key)
                self._take(post, tab, new)
        return new

    def _take(self, post: Post, tab: str, new: list[Post]) -> None:
        mine = self.theirs(post, tab)
        if mine and not self.user_id and post.owner == self.handle and post.owner_id:
            self.user_id = post.owner_id                       # learnt from its own posts
        if mine and post.reposted is not None and not post.media:
            post = post.reposted                               # the profile's repost: the post it passed on
            post.repost = True
        elif not mine and tab == REPOSTED:
            post.repost = True                                 # the Reposts tab lists the passed-on posts themselves
        elif not mine:
            self.others += 1
            return
        if post.repost and not self.reposts:
            return
        self.met.add(post.key)
        if not post.media:
            return
        if post.key not in self.tab_met:                       # (a page hands the same post over more than once)
            self.tab_met.add(post.key)
            self.tab_posts += 1
            self.run = self.run + 1 if post.key in self.before else 0
        if post.key in self.posts or post.key in self.done:
            return
        self.posts[post.key] = post
        new.append(post)


# ----------------------------------------------------------------------------- downloads

def items_for(post: Post, folder: Path, handle: str, photos: bool = True, videos: bool = True) -> list[social.Item]:
    """A post's photos and videos as downloads: `<key>`, or `<key>_1`, `_2`… for several — numbered by their
    place in the post whichever kinds are wanted, so a name always means the same picture."""
    dest = Path(folder) / REPOSTS if post.repost else Path(folder)
    who = post.owner or handle
    out = []
    for i, m in enumerate(post.media):
        if (m.video and not videos) or (not m.video and not photos):
            continue
        out.append(social.Item(post.key, dest, f"{post.key}_{i + 1}" if len(post.media) > 1 else post.key, m.video,
                               m.url, audio=m.audio, fallback=m.fallback, date=post.date, caption=post.caption,
                               poster=f"@{who}" if who else "", keyword=KEYWORD))
    return out


# ----------------------------------------------------------------------------- on the drive

def record(folder: str | Path) -> social.Record:
    return social.Record.load(folder, RECORD, FORMAT)


def _subfolders(folder: Path) -> list[Path]:
    try:
        return sorted((Path(e.path) for e in os.scandir(folder) if e.is_dir() and not e.name.startswith(".")),
                      key=lambda p: p.name.lower())
    except OSError:
        return []


def destination(person: str | Path, handle: str) -> Path:
    """Where @handle goes from the folder that was chosen: the folder itself when its record says it's that
    profile's, a folder inside (or inside its `Threads`) that is, else `<folder>/Threads/<handle>`. Never the
    folder named for the handle alone — that's where the same person's Instagram posts are, under like names."""
    person = Path(person)
    want = handle.lower()
    if ig.uname(record(person).fields, "handle") == want:
        return person
    for sub in _subfolders(person / FOLDER) + _subfolders(person):
        if ig.uname(record(sub).fields, "handle") == want:
            return sub
    return person / FOLDER / handle


def handle_of_folder(folder: str | Path) -> str:
    """The profile a folder holds (its record's — or, for a person's folder, the one profile in its `Threads`)."""
    folder = Path(folder)
    h = ig.uname(record(folder).fields, "handle")
    if h:
        return h
    found = [ig.uname(record(sub).fields, "handle") for sub in _subfolders(folder / FOLDER)]
    found = [h for h in found if h]
    return found[0] if len(found) == 1 else ""


# ----------------------------------------------------------------------------- what the page shows (run in the page)

# Where the page is, how tall, the profile's tab links, and whether it's asking the person to sign in. The links are
# taken by what they are — an address of the form /@name/word — not by how Threads draws its tabs.
STATE_JS = r"""
(function () {
  var tabs = [], seen = {}, posts = {};
  var links = document.querySelectorAll('a[href]');
  for (var i = 0; i < links.length; i++) {
    var p = '';
    try { p = new URL(links[i].href, location.href).pathname; } catch (e) { continue; }
    if (/^\/@[^\/]+\/[a-z_]{2,24}\/?$/i.test(p) && !seen[p]) { seen[p] = 1; tabs.push(links[i].href); }
    var m = p.match(/^\/@[^\/]+\/post\/([A-Za-z0-9_-]+)/);
    if (m) posts[m[1]] = 1;
  }
  var el = document.scrollingElement || document.documentElement;
  return JSON.stringify({
    url: location.href, title: document.title, ready: document.readyState,
    height: el ? el.scrollHeight : 0, top: el ? el.scrollTop : 0,
    tabs: tabs, shown: Object.keys(posts).length,
    login: !!document.querySelector('a[href*="/login"], input[type="password"]'),
    hooked: !!window.__pbHooked
  });
})()
"""


# ----------------------------------------------------------------------------- a report to fit the reader by

def shape(v, depth: int = 0):
    """The layout of a value and nothing of what it says: a dict's keys with the shape of each, a list's length
    and the shape of its first items, a text's length (and, for an address, that it is one), a number as "number".
    What a page loaded holds the person's own session; none of it is in here."""
    if isinstance(v, dict):
        if depth > 14:
            return "{…}"
        return {str(k)[:60]: shape(x, depth + 1) for k, x in list(v.items())[:80]}
    if isinstance(v, list):
        if depth > 14:
            return "[…]"
        return {"list of": len(v), "first": [shape(x, depth + 1) for x in v[:2]]}
    if isinstance(v, bool):
        return "true/false"
    if isinstance(v, (int, float)):
        return "number"
    if isinstance(v, str):
        return ("address" if v.startswith(("http://", "https://")) else "text") + f" ({len(v)})"
    return "nothing" if v is None else type(v).__name__


def _where(url: str) -> str:
    """An answer's address without what was asked of it."""
    try:
        s = urlsplit(url or "")
        return f"{s.hostname or ''}{s.path}"[:200]
    except ValueError:
        return ""


def report(answers: list[tuple[str, str, str]], state: dict, handle: str, reader: Reader | None = None) -> str:
    """The layout of what the profile's pages loaded, written to the logs folder on this Mac — for fitting the
    reader when a profile comes up empty. `answers`: (address, kind, text). Returns the file ("" when it couldn't
    be written)."""
    import fanfix
    out = []
    for url, kind, text in answers[-120:]:
        entry = {"from": _where(url), "kind": kind, "length": len(text)}
        try:
            docs = fanfix.documents(text)
        except ODD + (RecursionError,):
            docs = []
        found = [d for doc in docs for d in posts_in(doc)]
        entry["documents"] = len(docs)
        entry["posts"] = len(found)
        entry["shape"] = [shape(d) for d in found[:2]] if found else [shape(doc) for doc in docs[:1]]
        out.append(entry)
    doc = {"what": "Threads page report — the layout of what the page loaded, without its contents",
           "made": time.strftime("%Y-%m-%d %H:%M:%S"), "handle": handle,
           "page": {"at": _where(str((state or {}).get("url") or "")), "title words": len(str((state or {}).get("title") or "").split()),
                    "tabs": [_where(t) for t in (state or {}).get("tabs") or [] if isinstance(t, str)][:20],
                    "posts shown": (state or {}).get("shown"), "asks to sign in": (state or {}).get("login"),
                    "watched": (state or {}).get("hooked")},
           "read": None if reader is None else {"posts with pictures": len(reader.posts), "posts met": len(reader.met),
                                                "other people's": reader.others, "unreadable": reader.unreadable},
           "answers": out}
    folder = app_identity.logs()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"threads-page-report-{time.strftime('%Y%m%d-%H%M%S')}.json"
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        return str(path)
    except OSError:
        return ""
