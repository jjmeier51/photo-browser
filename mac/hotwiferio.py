"""HotWifeRio — what a page of hotwiferio.com's members area holds, which files are the best ones, where they go,
and what is written into them. (`hotwiferio_downloader.py` is the window: the browser, the sign-in, the runs.)

**The site** (learned from its public tour, Dec 21 2026): an Elevated X site. The tour is `/newtour/`, the members'
area `/newmembers/` behind an HTTP **Basic** sign-in (realm "RESTRICTED" — the old-style username and password box).
An update is drawn as `.update_block` (its own page) or `.update_details[data-setid]` (a listing's tile): a title
(`.update_title` / `a.upmg`), a date (`.update_date`, "12/13/2026"), a description (`.update_description` /
`.latest_update_description`), the counts ("131 Photos, 6 min of video") and — in the members' pages — its tags,
links to `categories/<tag>.html` (or `category.php?id=…`). Listings go on in `updates/page_N.html` ("See More").

**The members' pages have never been seen here.** So a page is read by *what things are*, not by one layout:
every link, every `<option>` of a download menu, every `<video>`/`<source>`; a file is a video, a zip or a photo by
its extension, and how good it is from its words and its address (`rank`: 2160 / 4K > 1080 / Full HD > 720 / HD >
480 / SD > mobile; then the size the link states; then MP4 over MOV over WMV…). Trailers and previews come last.
An update's other pages (its videos page, its photos page — Elevated X's `…_vids.html` / `…_highres.html`, or
`gallery.php?id=…&type=…`) are found by sharing its slug or set id and read too (`related`).

**The record** is the chosen folder's `.hotwiferio.json`: each update by its set id (else its address's slug) →
title, date, caption, tags, its folder and files, and whether it was taken whole. An update taken whole is skipped
by Download All; asked for by name it's looked at again and only what isn't in its folder is fetched.
"""
from __future__ import annotations

import html as _html
import json
import os
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urljoin, urlsplit

import app_identity

SITE = "hotwiferio.com"
START = "https://hotwiferio.com/newmembers/"
TAG = "hotwiferio"
RECORD = ".hotwiferio.json"
HEAD = {"User-Agent": f"{app_identity.APP_NAME.replace(' ', '')}/1.0 (personal downloader)", "Accept": "*/*"}

VIDEO_EXT = (".mp4", ".m4v", ".mov", ".wmv", ".avi", ".mkv", ".mpg", ".mpeg", ".webm", ".flv")
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".tif", ".tiff", ".heic")
ZIP_EXT = (".zip",)
EXT_PREF = {".mp4": 6, ".m4v": 5, ".mov": 5, ".mkv": 4, ".webm": 3, ".wmv": 2, ".avi": 2, ".mpg": 1, ".mpeg": 1,
            ".flv": 0}
MOST_PAGES = 400              # listing pages followed by Download All (the site has a few thousand updates)
MOST_RELATED = 8              # an update's other pages read
MOST_PHOTO_PAGES = 40         # pages of one photo gallery followed when it has no zip
GENERIC_PAGES = {"index", "update", "updates", "gallery", "galleries", "scene", "scenes", "set", "sets", "video",
                 "videos", "view", "members", "newmembers", "page", "item", "content", "movie", "movies", "photos",
                 "pics", "show", "detail", "details", "trailer", "trailers", "download", "downloads", "category"}
VARYING_PARAMS = {"type", "page", "p", "nats", "s", "sort", "lang", "view", "t", "tab"}   # (the same update either way)
NOT_TAGS = {"updates", "categories", "tags", "models", "home", "more", "all", "see more", "next", "previous", "back"}


# ----------------------------------------------------------------------------- what a page holds

HARVEST_JS = r"""
(function(){
  function txt(el){ return el ? (el.textContent||'').replace(/\s+/g,' ').trim() : ''; }
  var TILES='.update_details, [data-setid], .category_listing_wrapper_updates, .updateItem, .update_item';
  function first(root, sels){
    // on the whole page, other updates' tiles ("More Updates") are never this update's words
    for (var i=0;i<sels.length;i++){
      var es=root.querySelectorAll(sels[i]);
      for (var j=0;j<es.length;j++){
        var e=es[j];
        if (root===document && e.closest(TILES)) continue;
        if (txt(e)) return txt(e);
      }
    }
    return '';
  }
  function abs(h){ try { return new URL(h, document.baseURI || location.href).href; } catch(e){ return ''; } }
  function tagsIn(root){
    var out=[], seen={};
    var boxes = root.querySelectorAll('[class*="tag"]:not([class*="listing"]):not([class*="nav"]), [class*="categor"]:not([class*="listing"]):not([class*="nav"]), [class*="niche"]');
    function take(a){ var t=txt(a); if(!t||t.length>40||seen[t.toLowerCase()]) return;
                      if (a.closest('nav, [class*="nav"], [class*="menu"], header, footer')) return;
                      seen[t.toLowerCase()]=1; out.push(t); }
    for (var i=0;i<boxes.length;i++){ var as=boxes[i].querySelectorAll('a'); for (var j=0;j<as.length;j++) take(as[j]); }
    if (root !== document) {   // (a whole page's category links are its menus: only an update's own count)
      var cats = root.querySelectorAll('a[href*="categories/"], a[href*="category.php"], a[href*="tag="], a[href*="/tags/"]');
      for (var k=0;k<cats.length;k++) take(cats[k]);
    }
    return out;
  }
  function bestSrc(im){
    for (var n=6;n>=1;n--){ var v=im.getAttribute('src0_'+n+'x'); if (v) return v; }
    return im.getAttribute('data-src') || im.getAttribute('data-original') || im.getAttribute('src') || '';
  }
  function usable(s){ return s && !/^data:/i.test(s) && !/(logo|banner|icon|spacer|blank|button)/i.test(s); }
  function thumbIn(root){
    // The picture the site shows for an update in its listings: a tile's `img.update_thumb` (Elevated X keeps its
    // sizes in src0_1x … src0_4x; the largest is taken). An update's own page draws a different, larger picture
    // first (`large_update_thumb`) — only when there's no tile picture is that one (or the large image a fancybox
    // link round it names) used.
    var tile = root.querySelector('img.update_thumb, img[id^="set-target-"]:not([class*="large_update"]):not([class*="small_update"])');
    if (tile) { var s=bestSrc(tile); if (usable(s)) return abs(s); }
    var imgs = root.querySelectorAll('img[id^="set-target-"], img[class*="update_thumb"], img.stdimage, img[class*="thumb"], img');
    for (var i=0;i<imgs.length;i++){
      var im=imgs[i], best='';
      if (im.closest('nav, header, footer, [class*="logo"], [class*="banner"]')) continue;
      best = bestSrc(im);
      var wrap = im.closest('a'), wh = wrap ? (wrap.getAttribute('href')||'') : '';
      if (!best && /\.(jpe?g|png|webp)(\?|$)/i.test(wh)) best = wh;
      if (usable(best)) return abs(best);
    }
    return '';
  }
  function info(root){
    return { thumb: root === document ? '' : thumbIn(root),
             title: first(root, ['.update_title','[class*="update_title"]','a.upmg','h1','.title','h2']),
             date: first(root, ['.update_date','[class*="update_date"]','[class*="date"]']),
             desc: first(root, ['.update_description','[class*="update_description"]','.latest_update_description',
                                '[class*="description"]']),
             counts: first(root, ['.update_counts','[class*="update_counts"]']),
             tags: tagsIn(root) };
  }
  var errors=[];
  var blocks=[], seenB=[];
  try {
  var bs = document.querySelectorAll('.update_details, [data-setid], .update_block, .updateItem, .update_item');
  for (var i=0;i<bs.length;i++){
    var b=bs[i]; if (seenB.some(function(o){ return o.contains(b); })) continue; seenB.push(b);
    var d=info(b);
    var link = b.querySelector('a.upmg') || b.querySelector('a[href*="/updates/"], a[href*="/scenes/"], a[href*="gallery.php"], a[href*="update.php"], a[href*="set.php"]');
    d.url = link ? abs(link.getAttribute('href')) : '';
    var sid = b.getAttribute('data-setid') || '';
    if (!sid){ var im=b.querySelector('[id^="set-target-"]'); if (im) sid=im.id.replace('set-target-',''); }
    d.setid = sid;
    blocks.push(d);
  }
  } catch (err) { errors.push('blocks: ' + (err && err.message || err)); }
  var links=[];
  try {
  var as=document.querySelectorAll('a[href]');
  for (var j=0;j<as.length && links.length<4000;j++){
    var a=as[j], h=a.getAttribute('href')||'';
    if (!h || h.charAt(0)=='#' || /^(javascript|mailto):/i.test(h)) continue;
    var row=a.closest('li, tr, p, div');
    links.push({href: abs(h), text: txt(a).slice(0,160), title: (a.getAttribute('title')||'').slice(0,160),
                ctx: txt(row).slice(0,200), img: a.querySelector('img') ? 1 : 0,
                download: a.hasAttribute('download') ? 1 : 0});
  }
  } catch (err) { errors.push('links: ' + (err && err.message || err)); }
  var options=[], os_=document.querySelectorAll('option[value], [data-href], [data-url], [data-file]');
  for (var k=0;k<os_.length && options.length<1000;k++){
    var o=os_[k], v=o.getAttribute('value')||o.getAttribute('data-href')||o.getAttribute('data-url')||o.getAttribute('data-file')||'';
    if (v && /[\/.]/.test(v)) options.push({href: abs(v), text: txt(o).slice(0,160)});
  }
  var media=[], vs=document.querySelectorAll('video[src], video source[src], source[src]');
  for (var m=0;m<vs.length;m++){ media.push({href: abs(vs[m].getAttribute('src')), text: (vs[m].getAttribute('label')||vs[m].getAttribute('res')||vs[m].getAttribute('title')||'')}); }
  var next='', all=document.querySelectorAll('a[href]');
  for (var n=0;n<all.length && !next;n++){
    var a2=all[n], t=txt(a2).toLowerCase(), cls=(a2.className||'')+' '+(a2.getAttribute('aria-label')||'');
    if (a2.getAttribute('rel')=='next' || /(^|\s)next(\s|$)/i.test(cls) || a2.querySelector('.see_more_button') ||
        /^(next|next page|see more|more updates|›|»|>|>>|next ›|next »|next >|next >>)$/.test(t))
      next=abs(a2.getAttribute('href'));
  }
  var scripts=[], ss=document.querySelectorAll('script:not([src])');
  for (var s=0;s<ss.length;s++){ var c=ss[s].textContent||''; var re=/["'](https?:\/\/[^"'\s]+?\.(?:mp4|m4v|mov|wmv|zip)(?:\?[^"'\s]*)?|\/[^"'\s]+?\.(?:mp4|m4v|mov|wmv|zip)(?:\?[^"'\s]*)?)["']/gi, mm;
    while ((mm=re.exec(c)) && scripts.length<200) scripts.push({href: abs(mm[1]), text: ''}); }
  // The blog: each `.blog_entry` with its words (links and pictures taken out), its photos (the link's address —
  // the full picture — and the little one shown), and its `.blog_date`: the one in the smallest box that holds this
  // entry and no other, else the nearest one before it on the page.
  var blog=[];
  try {
    var bEntries=document.querySelectorAll('.blog_entry, [class*="blog_entry"], [class*="blog-entry"]');
    var bDates=[].slice.call(document.querySelectorAll('.blog_date, [class*="blog_date"], [class*="blog-date"]'));
    var bHeads=[].slice.call(document.querySelectorAll('.blog_details, [class*="blog_title"], [class*="blog-title"]'));
    var before=function(list, el){ for (var q=list.length-1;q>=0;q--){
      if (list[q].compareDocumentPosition(el) & 4) return list[q]; } return null; };   // 4: el follows it
    var seenE=[];
    for (var be=0; be<bEntries.length; be++){
      var bE=bEntries[be];
      if (seenE.some(function(o){ return o.contains(bE); })) continue; seenE.push(bE);
      var bDate='', bBox=bE.parentElement;
      while (bBox && bBox!==document.documentElement){
        if (bBox.querySelectorAll('.blog_entry').length>1) break;
        var bD=bBox.querySelector('.blog_date, [class*="blog_date"]'); if (bD){ bDate=txt(bD); break; }
        bBox=bBox.parentElement;
      }
      if (!bDate){ var bPrev=before(bDates, bE); if (bPrev) bDate=txt(bPrev); }
      var bHead='', bH=before(bHeads, bE);
      if (bH){ var bHa=bH.querySelector('a'); bHead = bHa ? txt(bHa) : txt(bH).replace(bDate, '').trim(); }
      var bCl=bE.cloneNode(true), bGone=bCl.querySelectorAll('a, img, script, style, noscript');
      for (var bg=0; bg<bGone.length; bg++){ if (bGone[bg].parentNode) bGone[bg].parentNode.removeChild(bGone[bg]); }
      var bWords=(bCl.textContent||'').replace(/\s+/g,' ').trim(), bPhotos=[], bSeen={};
      var bLinks=bE.querySelectorAll('a[href]'), picRe=/\.(jpe?g|png|webp|gif|heic|tiff?)(\?|$)/i;
      for (var bl=0; bl<bLinks.length; bl++){
        var bHref=abs(bLinks[bl].getAttribute('href')), bIm=bLinks[bl].querySelector('img');
        if (!picRe.test(bHref) && !bIm) continue;
        var bTh = bIm ? abs(bIm.getAttribute('src')||'') : '';
        if (!picRe.test(bHref)) bHref='';
        var bK=bHref||bTh; if (!bK || bSeen[bK]) continue; bSeen[bK]=1;
        bPhotos.push({href:bHref, thumb:bTh, how: bHref ? 'link' : 'page', to: bHref ? '' : abs(bLinks[bl].getAttribute('href'))});
      }
      var bLoose=bE.querySelectorAll('img');
      for (var bm=0; bm<bLoose.length; bm++){ if (bLoose[bm].closest('a')) continue;
        var bSrc=abs(bLoose[bm].getAttribute('src')||'');
        if (bSrc && !bSeen[bSrc]){ bSeen[bSrc]=1; bPhotos.push({href:'', thumb:bSrc, how:'loose'}); } }
      blog.push({date: bDate, text: bWords.slice(0, 6000), title: bHead, photos: bPhotos});
    }
  } catch (err) { errors.push('blog: ' + (err && err.message || err)); }
  var own={};
  try { own=info(document); } catch (err) { errors.push('own: ' + (err && err.message || err)); }
  return JSON.stringify({url: location.href, title: document.title, own: own, blocks: blocks, blog: blog, errors: errors,
                         links: links, options: options, media: media.concat(scripts), next: next,
                         text: txt(document.body).slice(0, 600),
                         scroll: (function(){ var se=document.scrollingElement||document.documentElement, b=document.body;
                           function ov(el){ if(!el) return ''; var c=getComputedStyle(el); return c.overflowX+'/'+c.overflowY+' '+c.position+' '+c.height; }
                           return {height: se.scrollHeight, view: innerHeight, at: se.scrollTop, html: ov(document.documentElement),
                                   body: ov(b), frames: frames.length, framesets: document.getElementsByTagName('frameset').length}; })()});
})()
"""


def is_site(url: str) -> bool:
    host = (urlsplit(url or "").hostname or "").lower()
    return host == SITE or host.endswith("." + SITE)


def members(url: str) -> bool:
    return is_site(url) and "/newmembers" in (urlsplit(url).path or "").lower()


def bare(url: str) -> str:
    """An address without its fragment (and without a trailing "index.html"), for telling pages apart."""
    u = (url or "").split("#", 1)[0]
    return re.sub(r"/index\.(html?|php)$", "/", u)


def ext_of(url: str) -> str:
    """A file's extension from its address — or, for a download script (`download.php?file=…/x.mp4`), from the
    file its query names."""
    parts = urlsplit(url or "")
    ext = os.path.splitext(unquote(parts.path))[1].lower()
    if ext in VIDEO_EXT + IMAGE_EXT + ZIP_EXT:
        return ext
    if m := re.search(r"\.(mp4|m4v|mov|wmv|avi|mkv|mpg|mpeg|webm|flv|zip|jpe?g|png)(?=$|[&#])", unquote(parts.query), re.I):
        return "." + m[1].lower()
    return ext


def clean(name: str, fallback: str = "Untitled", limit: int = 110) -> str:
    """A title as a folder or file name."""
    import unicodedata
    name = unicodedata.normalize("NFC", _html.unescape(name or ""))
    name = re.sub(r'[/\\:?%*|"<>\x00-\x1f]', " ", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if len(name) > limit:
        name = name[:limit].rstrip(" .")
    return name or fallback


def file_name(url: str, fallback: str) -> str:
    """The file's own name, from its address — or from the query of a download script that names it."""
    parts = urlsplit(url)
    base = clean(unquote(parts.path.rsplit("/", 1)[-1]), "", 150)
    if os.path.splitext(base)[1].lower() not in VIDEO_EXT + IMAGE_EXT + ZIP_EXT:
        named = re.findall(r"([^/=&?]+\.(?:mp4|m4v|mov|wmv|avi|mkv|mpg|mpeg|webm|flv|zip|jpe?g|png))(?=$|&)",
                           unquote(parts.query), re.I)
        base = clean(named[-1], "", 150) if named else base
    return base if base and "." in base else fallback


# ----------------------------------------------------------------------------- dates and captions

def parse_date(raw: str) -> float:
    """The date a page prints → a timestamp (0 when there's none). "06/30/2003" (the site's), "2003-06-30",
    "June 30, 2003"; a clock time after it ("01:59pm") is kept, else local noon — a calendar day that doesn't move
    with the time zone (the iPhone's `parseCaptureDate`)."""
    raw = (raw or "").strip()
    if not raw:
        return 0.0
    day = None
    if m := re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", raw):
        mo, d, y = int(m[1]), int(m[2]), int(m[3])
        day = (y, mo, d)
    elif m := re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", raw):
        day = (int(m[1]), int(m[2]), int(m[3]))
    elif m := re.search(r"\b([A-Za-z]{3,9})\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})\b", raw):
        for fmt in ("%B %d %Y", "%b %d %Y"):
            try:
                dt = datetime.strptime(f"{m[1]} {m[2]} {m[3]}", fmt)
                day = (dt.year, dt.month, dt.day)
                break
            except ValueError:
                pass
    if day is None:
        return 0.0
    hour, minute = 12, 0
    if t := re.search(r"\b(\d{1,2}):(\d{2})\s*([ap]m)?\b", raw, re.I):
        hour, minute = int(t[1]) % 24, int(t[2]) % 60
        if t[3]:
            hour = hour % 12 + (12 if t[3].lower() == "pm" else 0)
    try:
        ts = datetime(day[0], day[1], day[2], hour, minute).timestamp()
    except (ValueError, OverflowError, OSError):
        return 0.0
    return ts if 0 < ts < time.time() + 86400 else 0.0


def clean_caption(text: str) -> str:
    text = _html.unescape(text or "").replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text).strip()
    return text[:2000]


# ----------------------------------------------------------------------------- updates

@dataclass
class Update:
    url: str
    title: str = ""
    date: float = 0.0
    caption: str = ""
    tags: list[str] = field(default_factory=list)
    setid: str = ""
    counts: str = ""
    thumb: str = ""                           # the site's own picture for it (the folder's cover)
    from_tile: bool = False                   # read off a listing's tile (so `thumb` is the listing's picture)

    @property
    def key(self) -> str:
        return self.keys()[0]

    def keys(self) -> list[str]:
        """Every name the update may be known by in the record: its set id's, and its page's (the slug without
        `_vids` / `_highres`) — a listing's tile gives the set id, an update's own page often doesn't."""
        out = ["set-" + self.setid] if self.setid else []
        slug = self._slug()
        if slug and slug not in out:
            out.append(slug)
        return out or ["?"]

    def _slug(self) -> str:
        """The update's name from its page's address: the page's own name without `_vids` / `_highres`, or a set id
        in its query. An address whose page name says nothing of the update (`update.php?scene=…`, `index.php`) is
        named by its whole path and query instead — never by the bare script name, which every update would share
        (it did: every download went into the first update's folder)."""
        parts = urlsplit(self.url)
        path = parts.path.rstrip("/")
        stem = path.rsplit("/", 1)[-1]
        stem = re.sub(r"\.(html?|php\d?|aspx?|cgi|pl)$", "", stem, flags=re.I)
        stem = re.sub(r"_(vids|highres|hd|pics|photos|video|gallery)$", "", stem, flags=re.I)
        if m := re.search(r"(?:^|&)(?:id|set|setid|gid|sceneid|scene_id|updateid|update_id)=(\d+)", parts.query, re.I):
            return "set-" + m[1]
        if stem and stem.lower() not in GENERIC_PAGES and not parts.query:
            return stem.lower()
        if not path and not parts.query:
            return ""
        query = "&".join(f"{k}={v}" for k, v in sorted(parse_qsl(parts.query))
                         if k.lower() not in VARYING_PARAMS)
        return "url:" + path.lower() + (("?" + query.lower()) if query else "")

    def folder_name(self) -> str:
        """The update's folder (and video) name: its title alone — no date in front (the person's word, Dec 22: the
        date is in the files themselves). Two updates of one title get " 2"… (`Window._new_folder`)."""
        return clean(self.title or self.key, "Untitled Update")

    def line(self) -> str:
        bits = [self.title or self.key]
        if self.date:
            bits.append(datetime.fromtimestamp(self.date).strftime("%b %-d, %Y"))
        if self.counts:
            bits.append(self.counts)
        return " — ".join(bits)


def _tags(raw: list) -> list[str]:
    out: list[str] = []
    for t in raw or []:
        t = clean_caption(str(t)).strip(" ,;:#")
        if not t or len(t) > 40 or t.lower() in NOT_TAGS or t.lower().startswith("tags"):
            continue
        if t.lower() not in (o.lower() for o in out):
            out.append(t)
    return out


def _update(d: dict, url: str = "") -> Update:
    title = clean_caption(d.get("title") or "")
    desc = clean_caption(d.get("desc") or "")
    return Update(url=d.get("url") or url, title=title, date=parse_date(d.get("date") or ""),
                  caption=desc, tags=_tags(d.get("tags") or []), setid=str(d.get("setid") or "").strip(),
                  counts=clean_caption(d.get("counts") or ""), thumb=d.get("thumb") or "")


def read_listing(page: dict) -> tuple[list[Update], str]:
    """The updates a listing page shows (its tiles, with what each says of itself), and its next page."""
    out: list[Update] = []
    seen: set[str] = set()
    for b in page.get("blocks") or []:
        u = _update(b)
        if not u.url or not is_site(u.url):
            continue
        if bare(u.url) == bare(page.get("url") or ""):
            continue                                    # (the page's own update: not a listing entry)
        if u.key in seen:
            continue
        seen.add(u.key)
        u.from_tile = True
        out.append(u)
    nxt = page.get("next") or ""
    return out, nxt if nxt and bare(nxt) != bare(page.get("url") or "") else ""


def own_update(page: dict) -> Update | None:
    """The update a page is about, when it's an update's own page: one `.update_block` on it, or a page that offers
    a video or a zip to download."""
    blocks = page.get("blocks") or []
    url = page.get("url") or ""
    mine = [b for b in blocks if not b.get("url") or bare(b.get("url")) == bare(url)]
    ids = {b.get("setid") or b.get("title") or "" for b in mine}
    vids, zips, _photos = candidates(page)
    doc = page.get("own") or {}
    if mine and len(ids) == 1:
        # (an update's page draws it once in full and often again as a tile: the fuller of the two)
        u = _update(max(mine, key=lambda b: (len(b.get("desc") or ""), len(b.get("tags") or []))), url)
        if not u.setid:
            u.setid = next((str(b.get("setid")) for b in mine if b.get("setid")), "")
        # the tile of itself (a block that links to this page) carries the listing's picture
        tile = next((b.get("thumb") for b in mine if b.get("url") and b.get("thumb")), "")
        u.thumb = tile or u.thumb
    elif vids or zips:
        u = _update(doc, url)
    else:
        return None
    u.url = url
    # what the page says outside its block fills what the block doesn't: the members' pages put the description
    # (`update_description`) and the date where they like
    whole = _update(doc, url)
    if len(whole.caption) > len(u.caption):
        u.caption = whole.caption
    u.date = u.date or whole.date
    u.title = u.title or whole.title or clean_caption(re.sub(r"\s*[-|–].*$", "", page.get("title") or ""))
    u.tags = u.tags or whole.tags
    u.thumb = u.thumb or next((b.get("thumb") for b in mine if b.get("thumb")), "")   # (never the page's
    # first picture at large: on an update's page that may be another update's tile)
    return u


SCROLL_FIX_JS = r"""
(function(){
  // A page that turned its own scrolling off (an age gate's or a pop-up's overflow:hidden left behind) is given it
  // back — only when there is more page than window, and only on the page itself (html / body).
  function unlock(){
    var se=document.scrollingElement||document.documentElement, b=document.body;
    if (!b) return;
    var tall = Math.max(se.scrollHeight, b.scrollHeight) > innerHeight + 20;
    if (!tall) return;
    [document.documentElement, b].forEach(function(el){
      var c=getComputedStyle(el);
      if (c.overflowY==='hidden' || c.overflowY==='clip') el.style.setProperty('overflow-y','auto','important');
      if (el===b && c.position==='fixed') el.style.setProperty('position','static','important');
      if (c.height===innerHeight+'px' && el===b && c.overflowY!=='visible') el.style.setProperty('height','auto','important');
    });
  }
  addEventListener('load', unlock);
  addEventListener('DOMContentLoaded', unlock);
  var n=0, t=setInterval(function(){ unlock(); if (++n>20) clearInterval(t); }, 1500);
})();
"""


# ----------------------------------------------------------------------------- which files are the best

@dataclass
class Cand:
    url: str
    label: str = ""

    @property
    def ext(self) -> str:
        return ext_of(self.url)


_HEIGHT_WORDS = [(r"\b(4k|uhd|2160p?)\b", 2160), (r"\b1440p?\b", 1440), (r"\b(full ?hd|fhd|1080[pi]?)\b", 1080),
                 (r"\b(720[pi]?|hd)\b", 720), (r"\b(540p?|qhd)\b", 540), (r"\b(480p?|sd|dvd)\b", 480),
                 (r"\b360p?\b", 360), (r"\b(240p?|mobile|ipod|iphone|phone|3gp|small|low|lo)\b", 240)]
_SIZE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(gb|mb|kb|gigs?|megs?)\b", re.I)
_LOWER = re.compile(r"\b(trailer|preview|teaser|sample|promo|clip ?preview|thumb|thumbs|tour)\b", re.I)


def size_of(text: str) -> int:
    best = 0
    for m in _SIZE.finditer(text or ""):
        n = float(m[1].replace(",", "."))
        unit = m[2].lower()
        mult = 1024 ** 3 if unit.startswith("g") else 1024 ** 2 if unit.startswith("m") else 1024
        best = max(best, int(n * mult))
    return best


def height_of(text: str) -> int:
    t = (text or "").lower().replace("_", " ").replace("-", " ")
    if m := re.search(r"\b(\d{3,4})\s*x\s*(\d{3,4})\b", t):
        return min(int(m[1]), int(m[2])) if int(m[1]) >= int(m[2]) else int(m[1])
    if m := re.search(r"\b(\d{3,4})\s*p\b", t):
        return int(m[1])
    for pat, h in _HEIGHT_WORDS:
        if re.search(pat, t):
            return h
    if re.search(r"\b(high|hi|hq|best|original|full|large|big|highres|hi ?res)\b", t):
        return 900                                       # "high" with no number: above HD's 720, below a real 1080
    if re.search(r"\b(med|medium|mid)\b", t):
        return 400
    return 0


def rank(c: Cand) -> tuple:
    """How good a file looks: not a trailer, its height, the size its link says, its kind of file. Words of the
    link and its address both count; a size in the words breaks a tie in height."""
    words = f"{c.label} {unquote(urlsplit(c.url).path)}"
    return (0 if _LOWER.search(words) else 1, height_of(words), size_of(c.label), EXT_PREF.get(c.ext, 0))


def _parts_like(cands: list[Cand]) -> bool:
    return any(re.search(r"\b(part|pt|clip|scene|disc|cd)\s*\.?\s*\d", f"{c.label} {unquote(c.url)}", re.I)
               for c in cands)


def best(cands: list[Cand]) -> list[Cand]:
    """The best of several versions of one thing — or, when the best quality comes in parts ("Part 1", "Part 2"),
    every part at that quality."""
    uniq: dict[str, Cand] = {}
    for c in cands:
        k = bare(c.url)
        if k not in uniq or (len(c.label) > len(uniq[k].label)):
            uniq[k] = c
    pool = list(uniq.values())
    if not pool:
        return []
    top = max(rank(c)[:2] + rank(c)[3:] for c in pool)
    level = [c for c in pool if rank(c)[:2] + rank(c)[3:] == top]
    if len(level) > 1 and _parts_like(level):
        return sorted(level, key=lambda c: _natural(c.label + " " + c.url))
    return [max(level, key=rank)]


def _natural(s: str) -> list:
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", s)]


def _photo_link(href: str) -> bool:
    if ext_of(href) not in IMAGE_EXT:
        return False
    path = unquote(urlsplit(href).path).lower()
    return not re.search(r"(contentthumbs|/thumbs?/|_thumb|-thumb|thumb_|tour-|/tour/|/images?/(?:site|layout|template)|"
                         r"banner|logo|icon|button|sprite|/newtour/)", path)


def candidates(page: dict) -> tuple[list[Cand], list[Cand], list[str]]:
    """(videos, zips, photos) a page offers. Links, download menus' options, `<video>` sources and addresses
    written in its scripts — only the site's own and the files it serves (its hosts or links that say download)."""
    videos: list[Cand] = []
    zips: list[Cand] = []
    photos: list[str] = []
    seen_photo: set[str] = set()
    items = [(x, "link") for x in page.get("links") or []] + [(x, "opt") for x in page.get("options") or []] + \
            [(x, "media") for x in page.get("media") or []]
    for x, _how in items:
        href = (x.get("href") or "").strip()
        if not href.lower().startswith(("http://", "https://")):
            continue
        label = " ".join(s for s in (x.get("text"), x.get("title"), x.get("ctx")) if s)[:300]
        ext = ext_of(href)
        if ext in VIDEO_EXT:
            videos.append(Cand(href, label))
        elif ext in ZIP_EXT or re.search(r"\bzip\b", (x.get("text") or "") + " " + href, re.I) and \
                re.search(r"(download|zip)", href, re.I) and ext not in IMAGE_EXT + (".html", ".htm"):
            zips.append(Cand(href, label))
        elif _photo_link(href) and (x.get("img") or _how != "link"):
            k = bare(href)
            if k not in seen_photo:
                seen_photo.add(k)
                photos.append(href)
    return videos, zips, photos


def related(page: dict, update: Update) -> list[str]:
    """An update's other pages on the site: its videos page, its photos page, its download page — links on its
    page sharing its slug or set id, and saying what they are."""
    me = bare(page.get("url") or "")
    path = urlsplit(me).path
    stem = re.sub(r"(_(vids|highres|hd|pics|photos|video|gallery))?\.(html?|php)$", "", path.rsplit("/", 1)[-1],
                  flags=re.I).lower()
    out: list[str] = []
    for x in page.get("links") or []:
        href = bare(x.get("href") or "")
        if not href or href == me or not is_site(href) or ext_of(href) in VIDEO_EXT + ZIP_EXT + IMAGE_EXT:
            continue
        low = unquote(href).lower()
        mine = (stem and len(stem) > 3 and stem in low) or (update.setid and re.search(
            rf"(?:[?&](?:id|set|setid|gid)={re.escape(update.setid)}\b|/{re.escape(update.setid)}[/_.-])", low))
        if not mine:
            continue
        words = f"{x.get('text') or ''} {low}"
        if re.search(r"(vids|video|movie|highres|hi-?res|photos?|pics|pictures|gallery|images|download|zip|hd)",
                     words, re.I) and href not in out:
            out.append(href)
    return out[:MOST_RELATED]


def gallery_next(page: dict) -> str:
    """A photo gallery's next page — the page's own Next, when it stays inside the same gallery."""
    nxt = bare(page.get("next") or "")
    me = bare(page.get("url") or "")
    if not nxt or nxt == me or not is_site(nxt):
        return ""
    a, b = urlsplit(nxt), urlsplit(me)
    return nxt if a.path.rsplit("/", 1)[0] == b.path.rsplit("/", 1)[0] else ""


def looks_signed_out(page: dict) -> bool:
    text = (page.get("text") or "").lower()
    url = (page.get("url") or "").lower()
    return "/newtour" in url or "join now" in text and not members(url) or "authorization required" in text


# ----------------------------------------------------------------------------- the record

class Record:
    """The chosen folder's `.hotwiferio.json` (module notes). Read once, written after each update (backed up
    first)."""

    def __init__(self, folder: str) -> None:
        self.path = Path(folder) / RECORD
        import net_fetch
        data, _why = net_fetch.load_json(self.path)
        self.data = data if isinstance(data, dict) else {}
        self.data.setdefault("updates", {})
        # An earlier version named some updates by a bare script name ("update", "index"…) that every update shared,
        # so one entry stood for many and they all went into one folder. Such entries are set aside: their updates
        # are looked at afresh, each into its own folder. (`shared` says which folders, for the log.)
        self.shared: list[str] = []
        for key in [k for k in self.data["updates"] if not k or k == "?" or k.lower() in GENERIC_PAGES]:
            entry = self.data["updates"].pop(key)
            if entry.get("folder"):
                self.shared.append(entry["folder"])
            self.data.setdefault("set_aside", {})[key] = entry
        for name in ("aliases", "thumbs"):
            table = self.data.get(name) or {}
            for k in [k for k, v in table.items() if (k.lower() in GENERIC_PAGES or k == "?" or
                                                     (name == "aliases" and v not in self.data["updates"]))]:
                table.pop(k, None)

    def key_of(self, u: Update) -> str:
        """The record's name for `u`: whichever of its names the record already has (a set id or a page name —
        `aliases`), else its first."""
        aliases = self.data.get("aliases") or {}
        for k in u.keys():
            if k == "?" or not k:
                continue
            for key, by in ((k, k), (aliases.get(k), "alias")):
                if key and key in self.data["updates"] and self._agrees(self.data["updates"][key], u, by):
                    return key
        return u.keys()[0]

    @staticmethod
    def _agrees(entry: dict, u: Update, by: str) -> bool:
        """Whether a record entry found under one of `u`'s names is really `u`: a set id is the site's own number;
        any other name must also have the same page or the same title — two updates never share an entry, even if
        a page name turns out to say nothing of the update."""
        if by.startswith("set-"):
            return True
        if entry.get("url") and u.url and bare(entry["url"]) == bare(u.url):
            return True
        a, b = clean_caption(entry.get("title") or "").casefold(), clean_caption(u.title).casefold()
        return not a or not b or a == b

    def done(self, u: Update) -> bool:
        return bool((self.data["updates"].get(self.key_of(u)) or {}).get("complete"))

    def folder_of(self, u: Update) -> str:
        return str((self.data["updates"].get(self.key_of(u)) or {}).get("folder") or "")

    def files(self, u: Update) -> list[str]:
        return list((self.data["updates"].get(self.key_of(u)) or {}).get("files") or [])

    def note(self, u: Update, folder: str, files: list[str], complete: bool, failed: list[str]) -> None:
        key = self.key_of(u)
        was = self.data["updates"].get(key) or {}
        names = list(dict.fromkeys([*(was.get("files") or []), *files]))
        aliases = self.data.setdefault("aliases", {})
        for k in u.keys():
            if k != key:
                aliases[k] = key
        self.data["updates"][key] = {
            **{k: was[k] for k in ("cover", "cover_at") if k in was},
            "url": u.url, "title": u.title, "date": u.date, "caption": u.caption, "tags": u.tags,
            "thumb": u.thumb or was.get("thumb", ""),
            "folder": folder, "files": names, "complete": complete or bool(was.get("complete")),
            "failed": failed, "at": time.time()}

    def entry(self, u: Update) -> dict:
        return self.data["updates"].get(self.key_of(u)) or {}

    def note_cover(self, u: Update, url: str, at: float) -> None:
        key = self.key_of(u)
        if key in self.data["updates"]:
            self.data["updates"][key].update({"cover": url, "cover_at": at})

    def blog_file(self, key: str) -> str:
        """The file name a blog photo was saved under, "" when it never was."""
        return str((self.data.get("blog") or {}).get(key, {}).get("file") or "")

    def note_blog(self, p: "BlogPhoto", name: str, source: str) -> None:
        self.data.setdefault("blog", {})[p.key] = {"file": name, "url": source, "date": p.date,
                                                   "caption": p.caption[:300], "at": time.time()}

    def note_thumbs(self, updates: list[Update]) -> None:
        """The listing's picture of each update met, by every name it may have — so an update downloaded from its
        own page later still gets the picture the listing showed."""
        seen = self.data.setdefault("thumbs", {})
        for u in updates:
            if u.thumb:
                for k in u.keys():
                    seen[k] = u.thumb

    def thumb_seen(self, u: Update) -> str:
        seen = self.data.get("thumbs") or {}
        return next((seen[k] for k in u.keys() if seen.get(k)), "") or self.entry(u).get("thumb", "")

    def save(self) -> None:
        import net_fetch
        if self.path.exists():
            net_fetch.keep_backup(self.path)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self.data, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    def summary(self) -> dict:
        return {k: asdict(v) if hasattr(v, "__dataclass_fields__") else v for k, v in self.data.items()}


# ----------------------------------------------------------------------------- written into the files

def describe(path: str, u: Update, tool) -> list[str]:
    """The update's caption, title and tags written into a file, where both apps read them — over whatever caption
    the file carried (the site's words are the caption; a file that already says them isn't written again). Photos: IPTC Caption-Abstract (JPEG/TIFF), EXIF ImageDescription, XMP
    description / title / subject; videos: the QuickTime description and title (AVFoundation's common keys) and
    XMP subject. Returns what was written ("caption", "title", "keywords")."""
    if tool is None:
        return []
    import simpcity as sc
    video = sc.is_video(path)
    caption = clean_caption(u.caption) or ""
    title = clean_caption(u.title) or ""
    caption_is_title = bool(caption and title and caption.lower() == title.lower())
    have = tool.run("-s3", "-m", "-q", "-f", "-EXIF:ImageDescription", "-IPTC:Caption-Abstract", "-XMP-dc:Description",
                    "-QuickTime:Description", "-XMP-dc:Title", "-QuickTime:Title", path)
    have_lines = [ln.strip() for ln in have.splitlines()]
    text = caption or title
    # the update's own words win over what a file carried (an encoder's or camera's leftover); a file that already
    # says them (written before) isn't written again
    has_caption = bool(text) and any(ln and ln != "-" and text.lower() in ln.lower() for ln in have_lines[:4])
    has_title = any(ln and ln != "-" and ln.lower() == title.lower() for ln in have_lines[4:6]) if title else True

    def esc(s: str) -> str:
        return _html.escape(s, quote=False).replace("\n", "&#xa;")

    args: list[str] = []
    wrote: list[str] = []
    if text and not has_caption:
        if video:
            args += [f"-Keys:Description={esc(text)}", f"-ItemList:Description={esc(text)}",
                     f"-UserData:Description={esc(text)}"]
        else:
            args += [f"-EXIF:ImageDescription={esc(text)}", f"-XMP-dc:Description={esc(text)}"]
            if path.lower().endswith((".jpg", ".jpeg", ".tif", ".tiff")):
                args.append(f"-IPTC:Caption-Abstract={esc(text)}")
        wrote.append("caption")
    if title and not has_title and not caption_is_title:
        args += [f"-Keys:Title={esc(title)}", f"-ItemList:Title={esc(title)}"] if video else [f"-XMP-dc:Title={esc(title)}"]
        wrote.append("title")
    if u.tags:
        for t in u.tags:
            args += [f"-XMP-dc:Subject-={esc(t)}", f"-XMP-dc:Subject+={esc(t)}"]
            if not video and path.lower().endswith((".jpg", ".jpeg", ".tif", ".tiff")):
                args += [f"-IPTC:Keywords-={esc(t)}", f"-IPTC:Keywords+={esc(t)}"]
        wrote.append("keywords")
    if not args:
        return []
    st = None
    try:
        st = os.stat(path)
    except OSError:
        pass
    out = tool.run("-m", "-E", "-overwrite_original_in_place", "-codedcharacterset=utf8", "-api", "largefilesupport=1",
                   *args, path)
    if st is not None:
        try:
            os.utime(path, (st.st_atime, st.st_mtime))      # (the dates `apply_date` set stay)
        except OSError:
            pass
    return wrote if "1 image files updated" in out else []


def says(path: str, u: Update, tool) -> bool:
    """Whether the file carries the update's caption (or, with none, its title) where the Info panels read it."""
    text = clean_caption(u.caption) or clean_caption(u.title)
    if not text or tool is None:
        return False
    out = tool.run("-s3", "-m", "-q", "-EXIF:ImageDescription", "-IPTC:Caption-Abstract", "-XMP-dc:Description",
                   "-Keys:Description", "-ItemList:Description", "-UserData:Description", path)
    return text.lower()[:60] in out.lower()


# ----------------------------------------------------------------------------- the blog

BLOG_FOLDER = "Blog"
BLOG_TAG = "blog"


@dataclass
class BlogPhoto:
    """One photo of a blog entry: its full picture's address (the link round it), the little one shown, and the
    entry's date and words (its caption)."""
    url: str
    thumb: str
    date: float
    caption: str
    entry: int                                 # which entry on the page (for the list)
    title: str = ""

    @property
    def key(self) -> str:
        return "blog:" + bare(self.url or self.thumb).split("?", 1)[0].lower()

    @property
    def name(self) -> str:
        return file_name(self.url or unthumbed(self.thumb) or self.thumb, "blog photo.jpg")

    def sources(self) -> list[str]:
        """Where its picture may be had, the largest first: the link's own address (the full photo), the shown
        picture without its "_thumb" ending, then the shown picture itself as a last resort."""
        out: list[str] = []
        for u in (self.url, unthumbed(self.thumb), self.thumb):
            if u and u not in out:
                out.append(u)
        return out


# Picking blog photos in the page itself (Dec 22: "multi-select them in-line on the blog"). Run in the window's own
# script world every half second: marks each photo of a `.blog_entry` (a round tick in its corner, a blue ring when
# picked, "✓" when already downloaded), makes a click on a photo pick it instead of opening it (⇧-click picks a run,
# ⌥-click opens it as before), and shows a bar with the count, Select All, Clear and Download. Photos are named by the
# same address the page read gives them (the link's when it is a picture, else the picture's), so the window's list
# and the page agree; `rev` goes up on every pick made in the page, `go` when its Download is pressed.
PICK_JS = r"""
(function(arg){
  var here = arg.here || [], want = {}; (arg.want || []).forEach(function(k){ want[k] = 1; });
  var P = window.__pbBlog;
  if (!P){
    P = window.__pbBlog = {picked: {}, rev: 0, go: 0, last: null, here: {}};
    var pic = /\.(jpe?g|png|webp|gif|heic|tiff?)(\?|$)/i;
    P.keyOf = function(el){
      if (el.tagName === 'A'){ var im = el.querySelector('img');
        return pic.test(el.href) ? el.href : (im ? im.src : ''); }
      return el.src || '';
    };
    P.all = function(){ return [].slice.call(document.querySelectorAll('[data-pb-key]')); };
    P.paint = function(){
      var n = 0;
      P.all().forEach(function(el){
        var k = el.getAttribute('data-pb-key'), on = !!P.picked[k], mark = el.querySelector('.pb-tick');
        if (on) n++;
        el.style.outline = on ? '4px solid #2f7cf6' : '';
        el.style.outlineOffset = on ? '-4px' : '';
        if (mark){ mark.textContent = on ? '✓' : (P.here[k] ? '✓' : '');
          mark.style.background = on ? '#2f7cf6' : (P.here[k] ? 'rgba(40,160,80,.9)' : 'rgba(0,0,0,.45)'); }
      });
      var bar = document.getElementById('pb-pickbar');
      if (bar){ bar.querySelector('.pb-count').textContent = n ? (n + ' selected') : 'Click photos to select them';
        bar.querySelector('.pb-go').disabled = !n; bar.querySelector('.pb-go').style.opacity = n ? '1' : '.45';
        bar.querySelector('.pb-go').textContent = n ? ('Download ' + n) : 'Download'; }
    };
    P.set = function(keys){ P.picked = {}; (keys || []).forEach(function(k){ P.picked[k] = 1; }); P.paint(); };
    P.toggle = function(el, run){
      var k = el.getAttribute('data-pb-key'), list = P.all(), on = !P.picked[k];
      if (run && P.last){
        var a = list.indexOf(P.last), b = list.indexOf(el);
        if (a >= 0 && b >= 0){ for (var i = Math.min(a, b); i <= Math.max(a, b); i++)
          P.picked[list[i].getAttribute('data-pb-key')] = 1; on = true; }
      }
      if (on) P.picked[k] = 1; else delete P.picked[k];
      P.last = el; P.rev++; P.paint();
    };
    window.addEventListener('click', function(ev){
      var bar = ev.target.closest && ev.target.closest('#pb-pickbar');
      if (bar) return;
      var el = ev.target.closest && ev.target.closest('[data-pb-key]');
      if (!el || ev.altKey) return;
      ev.preventDefault(); ev.stopImmediatePropagation();
      P.toggle(el, ev.shiftKey);
    }, true);
  }
  P.here = {}; (here || []).forEach(function(k){ P.here[k] = 1; });
  var entries = document.querySelectorAll('.blog_entry, [class*="blog_entry"], [class*="blog-entry"]');
  for (var e = 0; e < entries.length; e++){
    var els = [].slice.call(entries[e].querySelectorAll('a[href]')).filter(function(a){
      return a.querySelector('img') || /\.(jpe?g|png|webp|gif|heic|tiff?)(\?|$)/i.test(a.href); });
    [].slice.call(entries[e].querySelectorAll('img')).forEach(function(im){ if (!im.closest('a')) els.push(im); });
    els.forEach(function(el){
      if (el.hasAttribute('data-pb-key')){
        if (!want[el.getAttribute('data-pb-key')]){               // (no longer one of the photos: unmarked)
          var old = el.querySelector('.pb-tick'); if (old) old.remove();
          el.removeAttribute('data-pb-key'); el.style.outline = ''; el.style.cursor = ''; }
        return;
      }
      var k = P.keyOf(el); if (!k || !want[k]) return;
      if (el.tagName === 'IMG'){ var w = document.createElement('span'); el.parentNode.insertBefore(w, el);
        w.appendChild(el); w.setAttribute('data-pb-key', k); el = w; }
      else el.setAttribute('data-pb-key', k);
      el.style.position = 'relative'; el.style.display = 'inline-block'; el.style.cursor = 'pointer';
      var t = document.createElement('span'); t.className = 'pb-tick';
      t.style.cssText = 'position:absolute;top:8px;left:8px;width:26px;height:26px;border-radius:13px;' +
        'border:2px solid #fff;color:#fff;font:bold 16px/22px -apple-system,sans-serif;text-align:center;' +
        'box-shadow:0 1px 4px rgba(0,0,0,.5);pointer-events:none;z-index:5';
      el.appendChild(t);
    });
  }
  if (!document.getElementById('pb-pickbar') && P.all().length){
    var bar = document.createElement('div'); bar.id = 'pb-pickbar';
    bar.style.cssText = 'position:fixed;left:50%;bottom:18px;transform:translateX(-50%);z-index:2147483647;' +
      'background:rgba(28,28,30,.92);color:#fff;border-radius:22px;padding:8px 10px 8px 16px;display:flex;gap:8px;' +
      'align-items:center;font:14px -apple-system,sans-serif;box-shadow:0 4px 18px rgba(0,0,0,.4)';
    function btn(label, cls, fn){ var b = document.createElement('button'); b.textContent = label; b.className = cls;
      b.style.cssText = 'border:0;border-radius:14px;padding:6px 12px;font:600 13px -apple-system,sans-serif;' +
        'cursor:pointer;background:' + (cls === 'pb-go' ? '#2f7cf6' : 'rgba(255,255,255,.16)') + ';color:#fff';
      b.addEventListener('click', function(ev){ ev.preventDefault(); ev.stopPropagation(); fn(); }); return b; }
    var c = document.createElement('span'); c.className = 'pb-count'; c.style.marginRight = '6px'; bar.appendChild(c);
    bar.appendChild(btn('Select All', 'pb-allbtn', function(){ P.all().forEach(function(el){
      P.picked[el.getAttribute('data-pb-key')] = 1; }); P.rev++; P.paint(); }));
    bar.appendChild(btn('Clear', 'pb-clear', function(){ P.picked = {}; P.rev++; P.paint(); }));
    bar.appendChild(btn('Download', 'pb-go', function(){ if (Object.keys(P.picked).length){ P.go++; } }));
    document.body.appendChild(bar);
  }
  P.paint();
  return JSON.stringify({picked: Object.keys(P.picked), rev: P.rev, go: P.go, url: location.href,
                         marked: P.all().length});
})(%s)
"""


def unthumbed(url: str) -> str:
    """"…/news-12011_thumb.jpg" → "…/news-12011.jpg" (also "-thumb", "_t", "_small"); "" when it isn't a thumb's."""
    if not url:
        return ""
    head, sep, query = url.partition("?")
    base, ext = os.path.splitext(head)
    new = re.sub(r"[_-](thumb|thumbnail|t|small|sm|tn)$", "", base, flags=re.I)
    return (new + ext + (sep + query if sep else "")) if new != base else ""


BLOG_PICTURES = re.compile(r"/content/contentthumbs/news-\d", re.I)


def not_blog(page: dict) -> set[str]:
    """The keys (`BlogPhoto.key`) of pictures in a blog page's posts that `read_blog` leaves out — what an earlier
    version downloaded as blog photos, and the person may want taken back out (`Window._extras`)."""
    taken = {p.key for p in read_blog(page)}
    out: set[str] = set()
    for e in page.get("blog") if isinstance(page.get("blog"), list) else []:
        for ph in (e.get("photos") or []) if isinstance(e, dict) else []:
            if not isinstance(ph, dict):
                continue
            k = BlogPhoto(ph.get("href") or "", ph.get("thumb") or "", 0, "", 0).key
            if k != "blog:" and k not in taken:
                out.add(k)
    return out


def read_blog(page: dict) -> list[BlogPhoto]:
    """Every photo the blog page shows, each with its own entry's date and words — a page holds many entries, and a
    photo's caption is always the entry it sits in."""
    out: list[BlogPhoto] = []
    seen: set[str] = set()
    entries = page.get("blog")
    for i, e in enumerate(entries if isinstance(entries, list) else []):
        if not isinstance(e, dict):
            continue
        when = parse_date(e.get("date") or "")
        title = clean_caption(e.get("title") or "")
        words = clean_caption(e.get("text") or "") or title    # (a post of photos only: its title is its words)
        photos = [ph for ph in (e.get("photos") if isinstance(e.get("photos"), list) else []) if isinstance(ph, dict)]
        # A blog photo is a link straight to a picture (`how` "link": the post's own <a href="…news-N.jpg">). A picture
        # in a link to a *page*, or one standing alone, is something else — an advert or another site's banner put in
        # every post (Dec 22: "random photos of women added into each one") — and is taken only in a post that has
        # no picture links at all, and then only from the blog's own picture folder (`BLOG_PICTURES`).
        linked = [ph for ph in photos if (ph.get("how") or "link") == "link"]
        if not linked:
            linked = [ph for ph in photos if BLOG_PICTURES.search(ph.get("thumb") or "")]
        for ph in linked:
            href, thumb = (ph.get("href") or "").strip(), (ph.get("thumb") or "").strip()
            if not (href or thumb) or not is_site(href or thumb):
                continue
            p = BlogPhoto(href, thumb, when, words, i, title)
            if p.key in seen:
                continue
            seen.add(p.key)
            out.append(p)
    return out


def write_date(path: str, ts: float, tool) -> bool:
    """The blog's date as the photo's capture date — written over whatever date the file carried (the person asked
    for the blog's), with the file's created and modified dates following."""
    if not ts:
        return False
    s = datetime.fromtimestamp(ts).strftime("%Y:%m:%d %H:%M:%S")
    done = False
    if tool is not None:
        out = tool.run("-m", "-overwrite_original_in_place", f"-EXIF:DateTimeOriginal={s}", f"-EXIF:CreateDate={s}",
                       f"-EXIF:ModifyDate={s}", f"-XMP:DateCreated={s}", f"-FileCreateDate={s}",
                       f"-FileModifyDate={s}", path)
        done = "1 image files updated" in out
    try:
        os.utime(path, (ts, ts))
    except OSError:
        pass
    return done


def report(page: dict | None) -> dict:
    """What a page was seen to hold, for Save Page Report… — what's needed to fit the reading to the members' pages."""
    if not page:
        return {}
    v, z, p = candidates(page)
    out = {"url": page.get("url"), "title": page.get("title"), "own": page.get("own"),
           "blocks": (page.get("blocks") or [])[:60], "next": page.get("next"),
           "videos": [asdict(c) | {"rank": list(rank(c))} for c in v][:80],
           "zips": [asdict(c) | {"rank": list(rank(c))} for c in z][:80],
           "photos": p[:40], "photos_total": len(p),
           "options": (page.get("options") or [])[:120], "media": (page.get("media") or [])[:60],
           "links": [{"href": x.get("href"), "text": x.get("text")} for x in (page.get("links") or [])][:600],
           "text": page.get("text"), "scroll": page.get("scroll"),
           "blog": [{"date": e.get("date"), "text": (e.get("text") or "")[:300], "photos": e.get("photos")}
                    for e in (page.get("blog") or [])][:40]}
    own = own_update(page)
    if own is not None:
        out["update"] = asdict(own) | {"key": own.key}
        out["related"] = related(page, own)
    blocks, nxt = read_listing(page)
    out["listing"] = [asdict(b) | {"key": b.key} for b in blocks][:60]
    out["listing_next"] = nxt
    return out


def absolute(href: str, base: str) -> str:
    return urljoin(base, href)
