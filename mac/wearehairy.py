"""WeAreHairy.com for Photo Browser for Mac — what a model's page and a set's page hold, and where the files go.
No Qt here; `wearehairy_downloader.py` is the window (a browser you sign in to, and the download queue).

**Whose content.** The site is a membership site: this takes what *your own signed-in membership* is shown and
offered, through the window's browser — the same pages, the same files, the session the site gave you. It never
signs in for you, never asks for or stores a password, makes no request that isn't the browser's own, and leaves
alone anything the site only streams (HLS/DASH playlists, `blob:` players) or protects — those are counted, not
worked around.

**Nothing about the site's pages is assumed that can't be seen on them.** This was written without the site in
front of it, so the reading is by *what things are*, not by the site's class names:

- `HARVEST_JS` runs in a page and hands back plain facts: its title and headings, every link (its text, the
  picture inside it, how big that picture is drawn), every picture, every video source, dates it shows, and the
  "next page" link.
- `read_listing` (a model's page) → the sets on it: links with a picture in them that lead further into the
  site — under `/models/<the model>/…` when the page is a model's — each a photo set or a movie by its words.
- `read_set` (a set's or movie's page) → its title, its date, its photos (links straight to picture files —
  how a gallery links its full sizes — else the large pictures on the page), its videos (files only), its zips,
  and **its size choices**: links worded "Super Hi-Res", "Hi-Res", "Medium"… `best_size` ranks them
  (`SIZE_WORDS`), and the largest offered is what's taken — the Super Hi-Res zip when there is one, else the
  Super Hi-Res version of the page, read in turn.

**The site's own layout comes first** (learned from its public pages, Nov 30 2026 — signed-in pages can only be
inferred, so the generic reading above stays as the fallback):

- a listing's sets are **cards** — `[data-post-id]` holding a link to `/models/<her>/<set>`, the title, an icon
  (`bi-camera-fill` a photo set, `bi-play-fill` a movie), and two `<small>`s: "110 photos" or "14:17", and the
  date. `read_listing` takes exactly those: on a model's page only hers (and not the page's other-language
  copies, which also sit under `/models/<her>`), on any other page the cards it shows.
- **a set's page has no heading of its own** — every `<h1>` on it is another set's tile ("More from …"). Its
  title and date are in the breadcrumb line (`… » Model » Title  <span>Apr 22, 2021</span>`), which is what
  `own` carries; reading the first `<h1>` named and filed sets as their neighbours.
- **photo sizes are zip buttons** — `a._zip_generate`: "Standard Res 1024 pixels", "Hi-Res 1600 pixels",
  "Super Hi-Res 3000+ pixels" — made by the site when pressed; **a movie's are download links** worded
  "1920I - Full HD Download", "1040I - HD Download", "480I - SD Low Download". Signed out, all of them lead to
  `/join` (`SetPage.locked`). The window **presses the site's own button** (the largest: `best_button`) and
  takes the download that follows — no address of the site's is built or guessed here.
- the gallery itself is `.grid a.grid-item[data-src]` — previews; they're counted, never taken for the set.

When a page reads as nothing, the window's **Save Page Report…** writes exactly what `HARVEST_JS` saw, which is
what's needed to teach this file the site's real shape.

**Where files go**: `<folder>/<Model Name>/<Set Title>/<the file's own name>` for a photo set, and
`<folder>/<Model Name>/Movies/<Movie Title>.<ext>` for a movie. Never over a file that's there. Tagged
"wearehairy". **Dates**: a photo or video that carries its own capture date keeps it (and everything else in
its EXIF — files are never re-encoded); one that doesn't gets the set's posting date; the file's own dates
follow (`simpcity.apply_date`). The record is `<Model Name>/.wearehairy.json`: each set's title, date and files,
so a later run takes only what's new.
"""
from __future__ import annotations

import json
import os
import re
import time
import unicodedata
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit

SITE = "wearehairy.com"
HOSTS = [SITE]                                  # (tests add their pretend site's host)
START = f"https://www.{SITE}/"
RECORD = ".wearehairy.json"
TAG = "wearehairy"
MOVIES = "Movies"
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".avif", ".heic", ".tif", ".tiff")
VIDEO_EXT = (".mp4", ".m4v", ".mov", ".wmv", ".avi", ".mkv", ".mpg", ".mpeg", ".webm")
STREAM_EXT = (".m3u8", ".mpd")                  # streamed, not files: counted and left
BIG = 600                                       # a picture drawn or made this wide is a photo, not a button
MOST_PAGES = 60                                 # pages of one listing / one set followed, at most

# The sizes a set is offered in, best first. A link's (or a zip's) words are looked up here.
SIZE_WORDS = [
    (r"super\s*-?\s*hi(gh)?\s*-?\s*res|super\s*hi|ultra|original|full\s*-?\s*size|largest|\b(8|6|5|4)k\b|\b(6000|5000|4000|3000)\b", 5),
    (r"\bhi(gh)?\s*-?\s*res|\blarge\b|\b(3000|2000|1920|1600)\b|\bhd\b", 4),
    (r"\bmed(ium)?\b|\bstandard\b|\b(1280|1200|1024)\b", 3),
    (r"\blow\b|\bsmall\b|\b(800|640)\b|\bsd\b", 2),
    (r"\bthumb|\bpreview|\bsample|\btrailer", 1),
]
VIDEO_WORDS = [(r"2160|\b4k\b|uhd", 6), (r"1440|\b2k\b", 5), (r"1080|full\s*hd|\bfhd\b", 4), (r"720|\bhd\b", 3),
               (r"540|480|\bsd\b", 2), (r"360|240|mobile|\blow\b", 1), (r"trailer|preview|sample|teaser", 0)]

# What a page is asked for — facts only, so the reading above can be changed without touching the page side.
HARVEST_JS = r"""
(function () {
  function abs(u) { try { return new URL(u, document.baseURI).href; } catch (e) { return ""; } }
  function txt(n) { return (n && (n.innerText || n.textContent) || "").replace(/\s+/g, " ").trim().slice(0, 300); }
  function best(img) {
    var src = img.currentSrc || img.src || img.getAttribute("data-src") || img.getAttribute("data-lazy") ||
              img.getAttribute("data-original") || "";
    var set = img.getAttribute("srcset") || img.getAttribute("data-srcset") || "";
    var top = 0;
    set.split(",").forEach(function (part) {
      var bits = part.trim().split(/\s+/), w = parseFloat(bits[1] || "0");
      if (bits[0] && w >= top) { top = w; src = bits[0]; }
    });
    return abs(src);
  }
  function inChrome(n) { return !!(n.closest && n.closest("header, nav, footer, [role=navigation], [role=banner]")); }
  var out = {url: location.href, title: document.title, h1: [], links: [], images: [], videos: [], dates: [],
             meta: {}, next: "", text: ""};
  document.querySelectorAll("h1, h2").forEach(function (h) { var t = txt(h); if (t && out.h1.length < 12) out.h1.push(t); });
  document.querySelectorAll("meta[property], meta[name], meta[itemprop]").forEach(function (m) {
    var k = m.getAttribute("property") || m.getAttribute("name") || m.getAttribute("itemprop");
    var v = m.getAttribute("content");
    if (k && v && v.length < 600) out.meta[k] = v;
  });
  document.querySelectorAll("time, [datetime], [itemprop*=date], [class*=date], [class*=Date], [class*=added], [class*=posted]")
    .forEach(function (t) {
      var v = (t.getAttribute && t.getAttribute("datetime")) || txt(t);
      if (v && v.length < 80 && out.dates.length < 40) out.dates.push(v);
    });
  document.querySelectorAll("script[type='application/ld+json']").forEach(function (s) {
    var m = /"(?:datePublished|uploadDate|dateCreated)"\s*:\s*"([^"]+)"/.exec(s.textContent || "");
    if (m) out.dates.unshift(m[1]);
  });
  document.querySelectorAll("a[href]").forEach(function (a) {
    var href = abs(a.getAttribute("href"));
    if (!href || /^(javascript|mailto|tel):/i.test(href)) return;
    var img = a.querySelector("img"), box = img ? img.getBoundingClientRect() : null;
    var card = a.closest("li, article, figure, [class*=item], [class*=card], [class*=thumb], [class*=set], [class*=video]") || a.parentElement;
    out.links.push({href: href, text: txt(a), title: a.getAttribute("title") || "",
                    img: img ? best(img) : "", alt: img ? (img.getAttribute("alt") || "") : "",
                    w: box ? Math.round(box.width) : 0, h: box ? Math.round(box.height) : 0,
                    around: card && card !== document.body ? txt(card) : "",
                    download: a.hasAttribute("download"), rel: a.getAttribute("rel") || "", chrome: inChrome(a)});
  });
  document.querySelectorAll("img").forEach(function (img) {
    var box = img.getBoundingClientRect(), a = img.closest("a[href]");
    out.images.push({src: best(img), alt: img.getAttribute("alt") || "", w: Math.round(box.width),
                     nw: img.naturalWidth || 0, nh: img.naturalHeight || 0,
                     a: a ? abs(a.getAttribute("href")) : "", chrome: inChrome(img)});
  });
  document.querySelectorAll("video").forEach(function (v) {
    var label = v.getAttribute("title") || v.getAttribute("aria-label") || "";
    if (v.currentSrc || v.src) out.videos.push({src: abs(v.currentSrc || v.src), label: label, type: v.getAttribute("type") || ""});
    v.querySelectorAll("source").forEach(function (s) {
      if (s.getAttribute("src")) out.videos.push({src: abs(s.getAttribute("src")), type: s.getAttribute("type") || "",
        label: [s.getAttribute("label"), s.getAttribute("title"), s.getAttribute("res"), s.getAttribute("size"),
                s.getAttribute("data-quality"), s.getAttribute("data-res")].filter(Boolean).join(" ")});
    });
  });
  var next = document.querySelector("a[rel~=next], link[rel=next]");
  if (!next) {
    var links = document.querySelectorAll("a[href]");
    for (var i = 0; i < links.length; i++) {
      var t = txt(links[i]).toLowerCase();
      if (/^(next( page)?|next\s*[›»>]+|[›»]|>)$/.test(t) || /(^|\s)next(\s|$)/.test((links[i].className || "") + "")) { next = links[i]; break; }
    }
  }
  if (next) out.next = abs(next.getAttribute("href"));
  out.text = txt(document.body).slice(0, 300);
  out.body = (document.body ? (document.body.innerText || "") : "").slice(0, 6000);
  // -- the site's own pieces
  // A tile of another set: an element carrying a post id that holds a link to a set and little else. (A
  // signed-in page's own buttons carry the page's post id too — on themselves — and a wrapper may carry it
  // round the whole page: neither is a tile.)
  function isTile(el) {
    return !!el && el.hasAttribute && el.hasAttribute("data-post-id") && !!el.querySelector("a[href*='/models/']") &&
           !!el.querySelector("img") && el.querySelectorAll("a").length <= 6;
  }
  function inTile(el) {
    var c = el.parentElement ? el.parentElement.closest("[data-post-id]") : null;
    while (c) { if (isTile(c)) return true; c = c.parentElement ? c.parentElement.closest("[data-post-id]") : null; }
    return false;
  }
  var SIZE = /super\s*-?\s*hi|hi(gh)?\s*-?\s*res|standard\s*res|\d{3,4}\+?\s*pixels|\b\d{3,4}\s*[ip]\b|full\s*hd|\b4k\b/i;
  out.cards = [];
  document.querySelectorAll("[data-post-id]").forEach(function (card) {
    if (!isTile(card)) return;
    var a = card.querySelector("a[href*='/models/']");
    if (!a) return;
    var icon = card.querySelector("i[class*='bi-']"), smalls = [];
    card.querySelectorAll("small").forEach(function (s) { smalls.push(txt(s)); });
    var img = card.querySelector("img._image") || card.querySelector("img");
    var head = card.querySelector("h1, h2, h3, h4, h5");
    out.cards.push({id: card.getAttribute("data-post-id"), href: abs(a.getAttribute("href")),
                    title: a.getAttribute("title") || txt(head) || txt(a), icon: icon ? (icon.className + "") : "",
                    smalls: smalls, img: img ? best(img) : ""});
  });
  out.buttons = [];
  document.querySelectorAll("a, button, [role=button], [onclick], [data-format], [data-size]").forEach(function (b) {
    if (b.hasAttribute("data-pb-button")) b.removeAttribute("data-pb-button");
    var t = txt(b), cls = (b.className || "") + "", bits = [];
    b.querySelectorAll("span").forEach(function (s) { if (!s.querySelector("span") && txt(s)) bits.push(txt(s)); });
    if (bits.length > 1) t = bits.join(" ");                    // ("Super Hi-Res" + "3000+ pixels", each its own line)
    var zip = /zip/i.test(cls) || !!b.querySelector("[class*='zip']");
    var dl = /\bdownload\b/i.test(t) || b.hasAttribute("download");
    var sized = SIZE.test(t) && t.length < 60;                   // worded as a size, whatever it's made of
    if (!(zip || dl || sized) || !t || t.length > 90 || inChrome(b) || inTile(b)) return;
    if (b.querySelector("[data-pb-button]")) return;             // (its wrapper: the inner one is the button)
    var data = {};
    for (var i = 0; i < b.attributes.length; i++) {
      var at = b.attributes[i];
      if (/^data-/.test(at.name) && at.name !== "data-pb-button" && at.value.length < 200) data[at.name] = at.value;
    }
    b.setAttribute("data-pb-button", out.buttons.length);        // (so the one chosen can be pressed: CLICK)
    out.buttons.push({n: out.buttons.length, text: t, zip: zip, sized: sized, tag: b.tagName.toLowerCase(),
                      cls: cls.slice(0, 120), data: data,
                      href: b.getAttribute("href") ? abs(b.getAttribute("href")) : ""});
  });
  out.grid = [];
  document.querySelectorAll(".grid .grid-item, a.grid-item").forEach(function (g) {
    var data = {};
    for (var i = 0; i < g.attributes.length; i++) {
      var at = g.attributes[i];
      if (/^(data-|href$)/.test(at.name) && at.value && at.value.length < 900)
        data[at.name] = /^(href|data-src)$/.test(at.name) ? abs(at.value) : at.value;
    }
    if (out.grid.length < 3000) out.grid.push(data);
  });
  out.own = {title: "", date: "", model: "", rate: "", post: ""};
  var crumb = null;
  document.querySelectorAll("h6, .breadcrumb, [aria-label=breadcrumb]").forEach(function (h) {
    if (!crumb && h.querySelector("a[href*='/models/']") && txt(h).indexOf("»") >= 0) crumb = h;
  });
  if (crumb) {
    var span = crumb.querySelector("span"), when = span ? txt(span) : "", full = txt(crumb);
    if (when && full.slice(-when.length) === when) full = full.slice(0, full.length - when.length);
    var parts = full.split("»"), ml = crumb.querySelectorAll("a[href*='/models/']");
    out.own.title = (parts[parts.length - 1] || "").trim();
    out.own.date = when;
    if (ml.length) out.own.model = txt(ml[ml.length - 1]);
  }
  var rate = /Rate this ([A-Za-z ]{3,20}):/.exec(out.body);
  if (rate) out.own.rate = rate[1];
  var mark = document.querySelector("[data-xlabs-bookmark]");
  if (mark) out.own.post = mark.getAttribute("data-xlabs-bookmark") || "";
  var pager = document.querySelector("._pagination, .pagination");
  out.pager = pager ? txt(pager).slice(0, 160) : "";
  return JSON.stringify(out);
})()
"""


def click_js(n: int) -> str:
    """Press the page's button that the harvest numbered `n` — the site's own handler does the rest."""
    return ("(function () { var b = document.querySelector('[data-pb-button=\"%d\"]'); if (!b) return 'missing';"
            " b.click(); return 'clicked'; })()" % int(n))


# Put into the page just before a button is pressed: it keeps a short note of what the page then asks its own
# site for and what it's answered (the address, the status, the start of the answer), of any window it tries to
# open, and whether the press was a real one. Nothing is changed or sent anywhere — the notes stay in the page,
# for READY_JS. This is how a zip the site has built but not started downloading is found, and how a press that
# leads nowhere can be explained.
WATCH_JS = r"""
(function () {
  if (window.__pb) return "watching";
  var pb = window.__pb = {net: [], opened: [], clicked: 0, trusted: 0};
  function note(kind, url, status, body) {
    if (pb.net.length < 60) pb.net.push({kind: kind, url: String(url || "").slice(0, 600), status: status || 0,
                                         body: String(body == null ? "" : body).slice(0, 1500), at: Date.now()});
  }
  try {
    var open = XMLHttpRequest.prototype.open, send = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function (m, u) { this.__pb_url = u; return open.apply(this, arguments); };
    XMLHttpRequest.prototype.send = function () {
      var x = this;
      x.addEventListener("loadend", function () {
        var body = "";
        try { body = (x.responseType === "" || x.responseType === "text") ? x.responseText : "(" + x.responseType + ")"; } catch (e) {}
        note("xhr", x.responseURL || x.__pb_url, x.status, body);
      });
      return send.apply(this, arguments);
    };
  } catch (e) {}
  try {
    var f = window.fetch;
    if (f) window.fetch = function (input) {
      var url = (input && input.url) || input;
      return f.apply(this, arguments).then(function (r) {
        try { r.clone().text().then(function (t) { note("fetch", r.url || url, r.status, t); }, function () { note("fetch", url, r.status, ""); }); } catch (e) {}
        return r;
      });
    };
  } catch (e) {}
  try {
    var wopen = window.open;
    window.open = function (u) { pb.opened.push(String(u || "")); return wopen.apply(this, arguments); };
  } catch (e) {}
  return "watching";
})()
"""


def spot_js(n: int) -> str:
    """Bring the page's button `n` into view and say where it is (for a real click there) — and note when it
    is pressed, and whether by a real click."""
    return r"""
(function () {
  var b = document.querySelector('[data-pb-button="%d"]');
  if (!b) return "";
  if (!b.__pb_heard) {
    b.__pb_heard = true;
    b.addEventListener("click", function (e) { if (window.__pb) { window.__pb.clicked += 1; if (e.isTrusted) window.__pb.trusted += 1; } }, true);
  }
  try { b.scrollIntoView({block: "center", inline: "center"}); } catch (e) { b.scrollIntoView(); }
  var r = b.getBoundingClientRect();
  return JSON.stringify({x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height,
                         vw: window.innerWidth, vh: window.innerHeight});
})()
""" % int(n)


# After a button is pressed: where the page is now, what it has asked for and been answered (WATCH_JS), any
# link to a finished file it has put up, and what it is saying (a dialog, a notice) — for the wait, and for the
# report when nothing comes.
READY_JS = r"""
(function () {
  function tileAbove(a) {
    var c = a.parentElement ? a.parentElement.closest("[data-post-id]") : null;
    return !!c && c.querySelectorAll("a").length <= 6 && !!c.querySelector("img");
  }
  var found = "";
  document.querySelectorAll("a[href]").forEach(function (a) {
    var h = a.href || "";
    if (!found && /\.(zip|mp4|m4v|mov|wmv)(\?|#|$)/i.test(h) && !tileAbove(a) && !/trailer/i.test(h)) found = h;
  });
  var saying = [];
  document.querySelectorAll(".modal.show, .modal.in, [role=dialog], [role=alert], .alert, .toast.show, .swal2-popup, .noty_body")
    .forEach(function (m) { var t = (m.innerText || "").replace(/\s+/g, " ").trim(); if (t && saying.length < 4) saying.push(t.slice(0, 300)); });
  var pb = window.__pb || {net: [], opened: [], clicked: 0, trusted: 0};
  return JSON.stringify({at: location.href, file: found, net: pb.net, opened: pb.opened, clicked: pb.clicked,
                         trusted: pb.trusted, saying: saying, hidden: document.hidden});
})()
"""


def file_named(seen: dict) -> str:
    """The address of a finished file in what the page was answered after its button was pressed — a zip the
    site built and named in its answer (a window it tried to open counts too). "" when there's none."""
    here = seen.get("at") or ""
    texts = list(seen.get("opened") or [])
    for hit in seen.get("net") or []:
        if 200 <= int(hit.get("status") or 0) < 400:
            texts.append(hit.get("body") or "")
    for text in reversed(texts):
        text = text.replace("\\/", "/").replace("\\u0026", "&").replace("&amp;", "&")
        m = re.search(r"""(https?://[^\s"'<>\\]+?\.zip(?:\?[^\s"'<>\\]*)?)""", text, re.I) or \
            re.search(r"""["'=\s](/[^\s"'<>\\]+?\.zip(?:\?[^\s"'<>\\]*)?)""", " " + text, re.I)
        if m:
            from urllib.parse import urljoin
            return urljoin(here, m[1])
    return ""


def what_happened(seen: dict) -> str:
    """One line, for the person, of what the page did after its button was pressed and no download came."""
    if not seen:
        return ""
    bits = []
    if not seen.get("clicked"):
        bits.append("the press didn't reach the button")
    net = seen.get("net") or []
    if net:
        last = net[-1]
        path = urlsplit(last.get("url") or "").path or "?"
        body = " ".join((last.get("body") or "").split())[:120]
        bits.append(f"the site answered {last.get('status')} at {path}" + (f": {body}" if body else ""))
    elif seen.get("clicked"):
        bits.append("the page asked the site for nothing after the press")
    for said in (seen.get("saying") or [])[:1]:
        bits.append(f"the page says “{said[:140]}”")
    return "; ".join(bits)

# The listing's own "next page" control, pressed (for a pager that isn't made of links).
NEXT_JS = r"""
(function () {
  var box = document.querySelector("._pagination, .pagination");
  if (!box) return "none";
  var items = box.querySelectorAll("a, button, li"), next = null;
  for (var i = 0; i < items.length && !next; i++) {
    var t = (items[i].innerText || "").replace(/\s+/g, " ").trim().toLowerCase();
    if (/^(next|next page|›|»|>)$/.test(t) || /(^|\s)next(\s|$)/.test(items[i].className + "") || items[i].getAttribute("rel") === "next") next = items[i];
  }
  if (!next) {
    var on = box.querySelector(".active, .current, [aria-current]");
    var li = on ? (on.closest("li") || on) : null;
    next = li && li.nextElementSibling ? (li.nextElementSibling.querySelector("a, button") || li.nextElementSibling) : null;
  }
  if (!next || /disabled/.test(next.className + "") || next.hasAttribute("disabled")) return "none";
  next.click();
  return "clicked";
})()
"""


# ----------------------------------------------------------------------------- addresses

def on_site(url: str) -> bool:
    host = (urlsplit(url or "").hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in HOSTS)


def bare(url: str) -> str:
    """An address without its query's noise or a trailing slash — what two links to the same page share."""
    p = urlsplit(url)
    return f"{(p.hostname or '').lower()}{p.path.rstrip('/')}" + (f"?{p.query}" if p.query and "page" in p.query.lower() else "")


def model_slug(url: str) -> str:
    """"mia-sanders" from …/models/mia-sanders (and from pages under it); "" for any other page."""
    parts = [s for s in urlsplit(url or "").path.split("/") if s]
    for i, part in enumerate(parts[:-1]):
        if part.lower() in ("models", "model"):
            return unquote(parts[i + 1])
    return ""


def where(url: str) -> tuple[str, list[str], str]:
    """What a page is by its address: ("model" | "set" | "", the parts before "models" — a language, usually
    none — , the model's slug)."""
    parts = [s for s in urlsplit(url or "").path.split("/") if s]
    for i, part in enumerate(parts):
        if part.lower() == "models" and i + 1 < len(parts):
            rest = parts[i + 2:]
            return ("model" if not rest else "set" if len(rest) == 1 else ""), parts[:i], unquote(parts[i + 1])
    return "", [], ""


def site_title(page: dict) -> str:
    """A page's title without the site's name after it."""
    t = (page.get("title") or (page.get("meta") or {}).get("og:title") or "").strip()
    return re.sub(r"\s*[-|–—]\s*we\s*are\s*hairy(\.com)?\s*$", "", t, flags=re.I).strip()


def model_address(text: str) -> str:
    """What was typed — a model's address, or just her name — as an address to open ("" when it's neither)."""
    text = (text or "").strip()
    if not text:
        return ""
    if re.match(r"^https?://", text, re.I):
        return text if on_site(text) else ""
    if on_site("https://" + text.split("/", 1)[0]):
        return "https://" + text
    slug = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()).strip("-")
    return f"{START}models/{slug}" if slug else ""


def name_from_slug(slug: str) -> str:
    return " ".join(w.capitalize() for w in re.split(r"[-_ ]+", slug) if w)


def clean(name: str, fallback: str = "Untitled", limit: int = 110) -> str:
    """A title as a folder or file name."""
    name = unicodedata.normalize("NFC", name or "")
    name = re.sub(r'[/\\:?%*|"<>\x00-\x1f]', " ", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if len(name) > limit:
        name = name[:limit].rstrip(" .")
    return name or fallback


def file_name(url: str, fallback: str) -> str:
    base = unquote(urlsplit(url).path.rsplit("/", 1)[-1])
    base = clean(base, "", 150)
    return base if base and "." in base else fallback


def ext_of(url: str) -> str:
    return os.path.splitext(urlsplit(url).path)[1].lower()


# ----------------------------------------------------------------------------- dates

_MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                           "nov", "dec"))}


def parse_date(text: str) -> float:
    """A posting date found on a page → a time (noon that day when it gives no hour); 0 when it isn't one."""
    s = (text or "").strip()
    if not s:
        return 0.0
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?)?", s)
    try:
        if m:
            y, mo, d = int(m[1]), int(m[2]), int(m[3])
            h, mi, se = (int(m[4]), int(m[5]), int(m[6] or 0)) if m[4] else (12, 0, 0)
            return _stamp(y, mo, d, h, mi, se)
        m = re.search(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", s)        # March 5, 2024
        if m and m[1][:3].lower() in _MONTHS:
            return _stamp(int(m[3]), _MONTHS[m[1][:3].lower()], int(m[2]))
        m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})\b", s)        # 5 March 2024
        if m and m[2][:3].lower() in _MONTHS:
            return _stamp(int(m[3]), _MONTHS[m[2][:3].lower()], int(m[1]))
        m = re.search(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b", s)                                   # 03/05/2024 (US)
        if m:
            a, b, y = int(m[1]), int(m[2]), int(m[3])
            mo, d = (a, b) if a <= 12 else (b, a)
            return _stamp(y, mo, d)
    except (ValueError, OverflowError):
        return 0.0
    return 0.0


def _stamp(y: int, mo: int, d: int, h: int = 12, mi: int = 0, s: int = 0) -> float:
    if not (1990 <= y <= 2100):
        return 0.0
    return datetime(y, mo, d, h, mi, s).timestamp()


def page_date(page: dict, near: str = "") -> float:
    """The posting date a page gives: its own date fields first, then a date in `near` (a tile's words), then a
    date beside a word like "added" in what the page says."""
    meta = page.get("meta") or {}
    for key in ("article:published_time", "datePublished", "uploadDate", "og:video:release_date", "date", "DC.date"):
        t = parse_date(meta.get(key, ""))
        if t:
            return t
    for value in page.get("dates") or []:
        t = parse_date(value)
        if t:
            return t
    t = parse_date(near)
    if t:
        return t
    body = page.get("body") or ""
    m = re.search(r"(?:added|posted|published|released|date)\s*(?:on)?\s*[:\-]?\s*([^\n|]{6,24})", body, re.I)
    return parse_date(m[1]) if m else 0.0


# ----------------------------------------------------------------------------- sizes

def rank(words: str, table=SIZE_WORDS) -> int:
    """How large the size those words name is (0: they name none)."""
    low = (words or "").lower()
    for pattern, value in table:
        if re.search(pattern, low):
            return value
    return 0


def best_size(choices: list[tuple[str, str]], table=SIZE_WORDS) -> tuple[str, str, int]:
    """(words, address, rank) of the largest of `choices` — ("", "", 0) when there are none."""
    ranked = sorted(((rank(words, table), i, words, url) for i, (words, url) in enumerate(choices)),
                    key=lambda r: (-r[0], r[1]))
    return (ranked[0][2], ranked[0][3], ranked[0][0]) if ranked else ("", "", 0)


# ----------------------------------------------------------------------------- reading a listing (a model's page)

@dataclass
class SetRef:
    """A photo set or a movie as a listing shows it."""
    url: str
    title: str
    kind: str = ""            # "photos" · "movie" · "" (not known until its page is read)
    thumb: str = ""
    posted: float = 0.0
    words: str = ""           # what its tile says (a date may be in it)
    model: str = ""           # whose it is (her folder's name) — a page of many models' sets says so per set
    count: str = ""           # "110 photos", "14:17"

    @property
    def key(self) -> str:
        return bare(self.url)


_MOVIE = re.compile(r"\b(movie|movies|video|videos|film|clip|scene|hd\s*video|\d{1,2}:\d{2}(\s*min)?|\d+\s*min(ute)?s?)\b", re.I)
_PHOTOS = re.compile(r"\b(photo|photos|pics?|pictures?|images?|gallery|photoset|photo\s*set|\d+\s*(photos|pics|images))\b", re.I)
_NOT_SETS = re.compile(r"/(join|signup|sign-up|login|logout|account|members?/?$|tour|categories|category|tags?|search|"
                       r"models/?$|updates/?$|faq|support|contact|terms|privacy|2257|dmca|cart|billing)(/|$|\?)", re.I)


def kind_of(words: str, url: str = "") -> str:
    path = urlsplit(url).path.lower()
    if re.search(r"/(movies?|videos?|films?|scenes?)/", path) or _MOVIE.search(words or ""):
        if not (_PHOTOS.search(words or "") and not re.search(r"/(movies?|videos?)/", path)):
            return "movie"
    if re.search(r"/(photos?|galler(y|ies)|pictures?|sets?)/", path) or _PHOTOS.search(words or ""):
        return "photos"
    return ""


def read_listing(page: dict) -> tuple[str, str, list[SetRef]]:
    """(the model's slug, her name, the sets the page lists) — in the page's order, each once."""
    here = page.get("url") or ""
    slug = model_slug(here)
    if page.get("cards"):
        return _read_cards(page)
    name = ""
    words = [w for w in re.split(r"[-_ ]+", slug.lower()) if w]
    for h in page.get("h1") or []:
        # a heading is her name only when it's just that: every word of her address, and nothing much more
        # ("More from Mia" on a set's page is not — her folder must be the same from every page)
        said = re.findall(r"[a-z0-9]+", h.lower())
        if words and all(w in said for w in words) and len(said) <= len(words) + 1:
            name = h
            break
    name = clean(re.sub(r"\s*[|–—-]\s*(we\s*are\s*hairy.*|wearehairy.*)$", "", name, flags=re.I), "") or name_from_slug(slug)
    under = f"/models/{slug.lower()}/" if slug else ""
    seen: dict[str, SetRef] = {}
    self_key = bare(here)
    for link in page.get("links") or []:
        href = link.get("href") or ""
        if not on_site(href) or link.get("chrome") or _NOT_SETS.search(urlsplit(href).path + "/"):
            continue
        key = bare(href)
        path = urlsplit(href).path.lower()
        if key == self_key or ext_of(href) in IMAGE_EXT + VIDEO_EXT + (".zip",):
            continue
        if bare(href.split("?", 1)[0]) == bare(here.split("?", 1)[0]):
            continue                                       # the same page again (another page of it, a sort order)
        own = urlsplit(here).path.lower().rstrip("/") + "/"
        if under and len(own) > len(under) and (path.rstrip("/") + "/").startswith(own):
            continue                                       # on a set's page: its own further pages and sizes
        label = " ".join(x for x in (link.get("text"), link.get("title")) if x)
        if not link.get("img") and rank(label) and len(label) < 40:
            continue                                       # a size choice ("Super Hi-Res"), not a set
        inside = bool(under) and under in path + "/" and len([s for s in path.split("/") if s]) >= 3
        pictured = bool(link.get("img")) and (link.get("w") or 0) >= 90
        if under and not inside:
            continue                                       # on a model's page: only what's hers
        if not inside and not pictured:
            continue
        words = " ".join(x for x in (link.get("title"), link.get("alt"), link.get("text"), link.get("around")) if x)
        title = next((t for t in (link.get("title"), link.get("alt"), link.get("text")) if t and len(t) > 2), "")
        ref = seen.get(key)
        if ref is None:
            ref = seen[key] = SetRef(href, "", "", "", 0.0, "")
        if title and (not ref.title or (len(title) < len(ref.title) and len(title) > 4)):
            ref.title = title
        if link.get("img") and not ref.thumb:
            ref.thumb = link["img"]
        ref.words = (ref.words + " " + words).strip()[:600]
    out = []
    for ref in seen.values():
        if not ref.thumb and not ref.title:
            continue
        ref.kind = kind_of(ref.words, ref.url)
        ref.posted = parse_date(ref.words)
        ref.title = clean(_untitle(ref.title, name), "") or name_from_slug(urlsplit(ref.url).path.rstrip("/").rsplit("/", 1)[-1])
        out.append(ref)
    return slug, name, out


def _slugged(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()).strip("-")


def _read_cards(page: dict) -> tuple[str, str, list[SetRef]]:
    """A listing by the site's own cards. On a model's page: her sets. On a set's own page: nothing (its tiles
    are other sets — "More from…" — and the page is about the one set). Anywhere else: the cards shown."""
    here = page.get("url") or ""
    kind_here, lang_here, slug = where(here)
    name = ""
    if kind_here == "model":
        said = site_title(page)
        name = clean(said, "") if said and _slugged(said) == slug.lower() else name_from_slug(slug)
    elif slug:
        name = name_from_slug(slug)
    if kind_here == "set":
        return slug, name, []
    refs: list[SetRef] = []
    seen: set[str] = set()
    for card in page.get("cards") or []:
        href = card.get("href") or ""
        kind_there, lang, hers = where(href)
        if not on_site(href) or kind_there != "set" or lang != lang_here:
            continue                                       # (the page's other-language copies are /xx/models/…)
        if kind_here == "model" and hers.lower() != slug.lower():
            continue
        key = bare(href)
        if key in seen:
            continue
        seen.add(key)
        smalls = [s for s in card.get("smalls") or [] if s]
        icon = (card.get("icon") or "").lower()
        if re.search(r"play|film|video|reel", icon):
            kind = "movie"
        elif re.search(r"camera|image|photo", icon):
            kind = "photos"
        else:
            kind = "movie" if any(re.match(r"^\d{1,3}:\d\d", s) for s in smalls) else kind_of(" ".join(smalls), href)
        posted = next((t for t in (parse_date(s) for s in smalls) if t), 0.0)
        count = next((s for s in smalls if not parse_date(s)), "")
        title = clean(card.get("title") or "", "") or name_from_slug(urlsplit(href).path.rstrip("/").rsplit("/", 1)[-1])
        refs.append(SetRef(href, title, kind, card.get("img") or "", posted, " ".join(smalls),
                           model=name if kind_here == "model" else name_from_slug(hers), count=count))
    return slug, name, refs


def _untitle(title: str, model: str) -> str:
    """A tile's words without the site's name or a trailing "- Photos" counter that isn't the set's title."""
    t = re.sub(r"\s*[|–—]\s*(we\s*are\s*hairy.*|wearehairy.*)$", "", title or "", flags=re.I)
    t = re.sub(r"\s+\d+\s*(photos|pics|images|min(ute)?s?)\b.*$", "", t, flags=re.I)
    return t.strip()


# ----------------------------------------------------------------------------- reading a set's (or a movie's) page

@dataclass
class SetPage:
    url: str
    title: str = ""
    kind: str = ""                                     # "photos" · "movie" · "" (nothing to take was found)
    posted: float = 0.0
    photos: list[str] = field(default_factory=list)    # full-size pictures, in order
    videos: list[tuple[str, str]] = field(default_factory=list)    # (words, address) — files
    zips: list[tuple[str, str]] = field(default_factory=list)      # (words, address)
    sizes: list[tuple[str, str]] = field(default_factory=list)     # (words, address of the page at that size)
    streams: int = 0                                   # things the site only streams: not taken
    next: str = ""
    model: str = ""
    site: bool = False                                 # read by the site's own layout (its buttons are pressed)
    zip_buttons: list[tuple[str, int]] = field(default_factory=list)      # (words, the button's number)
    movie_buttons: list[tuple[str, int]] = field(default_factory=list)
    locked: bool = False                               # its download buttons lead to Join: not signed in
    previews: int = 0                                  # pictures in its gallery (previews — never taken for it)


def read_set(page: dict, model: str = "") -> SetPage:
    here = page.get("url") or ""
    own = page.get("own") or {}
    # the site's own layout, when the page is recognisably that: its breadcrumb line, its gallery grid, or its
    # zip-making buttons (a page with none of them is read the general way, below)
    if where(here)[0] == "set" and (own.get("title") or page.get("grid") or any(
            "_zip_generate" in (b.get("cls") or "") for b in page.get("buttons") or [])):
        return _read_set_site(page, model)
    out = SetPage(here, model=model or name_from_slug(model_slug(here)))
    meta = page.get("meta") or {}
    title = next((h for h in page.get("h1") or [] if 2 < len(h) < 140), "") or meta.get("og:title", "") or page.get("title", "")
    out.title = clean(_untitle(title, out.model), "")
    out.posted = page_date(page)
    seen: set[str] = set()

    def add(url: str, into: list) -> None:
        k = url.split("#", 1)[0]
        if k and k not in seen:
            seen.add(k)
            into.append(k)
    for link in page.get("links") or []:
        href = (link.get("href") or "").split("#", 1)[0]
        if not href or link.get("chrome"):
            continue
        ext = ext_of(href)
        words = " ".join(x for x in (link.get("text"), link.get("title"), link.get("alt")) if x)
        if ext in IMAGE_EXT:
            add(href, out.photos)
        elif ext in VIDEO_EXT:
            if href not in seen:
                seen.add(href)
                out.videos.append((words or link.get("around") or "", href))
        elif ext == ".zip":
            if href not in seen:
                seen.add(href)
                out.zips.append((words + " " + href.rsplit("/", 1)[-1], href))
        elif ext in STREAM_EXT:
            out.streams += 1
        elif (link.get("download") or re.search(r"\b(zip|download)\b", words, re.I)) and len(words) < 60 and \
                bare(href) != bare(here) and not _NOT_SETS.search(urlsplit(href).path + "/"):
            if href not in seen:                            # a download link with no file name in its address —
                seen.add(href)                              # what comes down says what it is (`kind_of_file`)
                out.zips.append((words, href))
        elif on_site(href) and rank(words) and len(words) < 40 and bare(href) != bare(here) and \
                not _NOT_SETS.search(urlsplit(href).path + "/"):
            out.sizes.append((words, href))                # "Super Hi-Res", "Medium"… — this set at another size
    for v in page.get("videos") or []:
        src = v.get("src") or ""
        if src.startswith("blob:") or ext_of(src) in STREAM_EXT:
            out.streams += 1
        elif src and ext_of(src) in VIDEO_EXT and src not in seen:
            seen.add(src)
            out.videos.append(((v.get("label") or "") + " " + (v.get("type") or ""), src))
    if not out.photos:                                      # no links to picture files: the large pictures shown
        for img in page.get("images") or []:
            if img.get("chrome") or not img.get("src") or img["src"].startswith("data:"):
                continue
            if max(img.get("nw") or 0, img.get("w") or 0) >= BIG:
                add(img["src"], out.photos)
    if out.videos:
        out.kind = "movie" if len(out.photos) < 4 or kind_of(title, here) == "movie" else "photos"
    elif out.photos or out.zips:
        out.kind = "photos"
    nxt = page.get("next") or ""
    if nxt and on_site(nxt) and bare(nxt) != bare(here):
        out.next = nxt
    return out


def _read_set_site(page: dict, model: str = "") -> SetPage:
    """A set's or a movie's own page, by the site's layout: its title and date from the breadcrumb line (never
    from an <h1> — those are other sets' tiles), its zip buttons / download links, its gallery counted."""
    here = page.get("url") or ""
    own = page.get("own") or {}
    _kind, _lang, slug = where(here)
    out = SetPage(here, site=True)
    out.model = clean(own.get("model") or "", "") or model or name_from_slug(slug)
    out.title = clean(own.get("title") or "", "") or clean(site_title(page), "") or \
        name_from_slug(urlsplit(here).path.rstrip("/").rsplit("/", 1)[-1])
    out.posted = parse_date(own.get("date") or "")
    leads: list[str] = []
    buttons = page.get("buttons") or []
    rate = (own.get("rate") or "").lower()
    # Which kind of page: the site says ("Rate this Movie:" / "Rate this Photo Set:"). A movie's download links
    # carry the same zip-file icon as a photo set's size buttons, so the icon says nothing — the page does.
    is_movie = "movie" in rate or "video" in rate or (
        not rate and not any("_zip_generate" in (b.get("cls") or "") for b in buttons)
        and ("full length movie" in (page.get("body") or "").lower() or bool(page.get("videos"))))
    for b in buttons:
        words, n, href = b.get("text") or "", int(b.get("n") or 0), b.get("href") or ""
        if is_movie:
            if re.search(r"\bdownload\b", words, re.I) or video_rank(words) not in (1, 1000):
                out.movie_buttons.append((words, n))
                leads.append(href)
        elif "_zip_generate" in (b.get("cls") or "") or rank(words) or (b.get("zip") and not out.zip_buttons):
            out.zip_buttons.append((words, n))               # a size by its class, by its words, or the one zip
            leads.append(href)
    out.locked = bool(leads) and all(urlsplit(h).path.rstrip("/").lower().endswith(("/join", "/login", "/signup"))
                                     for h in leads)
    for g in page.get("grid") or []:
        out.previews += 1
        full = g.get("href") or ""
        if full and ext_of(full) in IMAGE_EXT and full not in out.photos:
            out.photos.append(full)                         # (a gallery whose items link their pictures)
    for v in page.get("videos") or []:
        src, label = v.get("src") or "", f"{v.get('label') or ''} {v.get('type') or ''}"
        if src.startswith("blob:") or ext_of(src) in STREAM_EXT:
            out.streams += 1
        elif src and ext_of(src) in VIDEO_EXT and not re.search(r"trailer|preview|teaser", label + " " + src, re.I):
            out.videos.append((label, src))
    if is_movie or (out.movie_buttons and not out.zip_buttons):
        out.kind = "movie"
    elif "photo" in rate or out.zip_buttons or out.previews:
        out.kind = "photos"
    elif out.videos:
        out.kind = "movie"
    return out


def video_rank(words: str) -> int:
    """How large the movie file those words name is — the number they lead with ("1920I - Full HD Download" →
    1920), else what they call it. A trailer is 1; words that name no size are 1000."""
    low = (words or "").lower()
    if re.search(r"trailer|preview|sample|teaser", low):
        return 1
    m = re.search(r"\b(\d{3,4})\s*[ip]?\b", low)
    if m:
        return int(m[1])
    for pattern, value in ((r"\b(4k|uhd)\b", 3840), (r"full\s*hd|\bfhd\b", 1920), (r"\bhd\b", 1280),
                           (r"\bsd\b|\blow\b|mobile", 480)):
        if re.search(pattern, low):
            return value
    return 1000


def best_button(buttons: list[tuple[str, int]], movie: bool = False) -> tuple[str, int | None]:
    """(words, number) of the button to press: the largest size a set's zips are offered in, or a movie's
    largest file — ("", None) when the page has none."""
    if not buttons:
        return "", None
    how = video_rank if movie else rank
    words, n = max(enumerate(buttons), key=lambda item: (how(item[1][0]), -item[0]))[1]
    return words, n


def best_video(videos: list[tuple[str, str]]) -> tuple[str, str]:
    """(words, address) of the movie file to keep: the highest quality named, an MP4 before another format at
    the same quality; a trailer only when it's all there is."""
    if not videos:
        return "", ""
    def score(item):
        i, (words, url) = item
        r = rank(words + " " + urlsplit(url).path, VIDEO_WORDS)
        return (-(r if r else 2.5), 0 if ext_of(url) in (".mp4", ".m4v", ".mov") else 1, i)
    words, url = min(enumerate(videos), key=score)[1]
    return words, url


# ----------------------------------------------------------------------------- the record, and placing files

class Record:
    """`<model's folder>/.wearehairy.json`: the sets taken, by their address — title, kind, date, files."""

    def __init__(self, folder: str | Path) -> None:
        self.folder = Path(folder)
        self.path = self.folder / RECORD
        self.sets: dict[str, dict] = {}
        self.load()

    def load(self) -> None:
        try:
            import net_fetch
            doc, _how = net_fetch.load_json(self.path)     # (its .bak when the file itself can't be read)
        except Exception:  # noqa: BLE001 — no record is a first run
            doc = {}
        sets = doc.get("sets") if isinstance(doc, dict) else None
        self.sets = {str(k): v for k, v in (sets or {}).items() if isinstance(v, dict)}

    def done(self, key: str) -> bool:
        e = self.sets.get(key)
        return bool(e) and bool(e.get("complete"))

    def files(self, key: str) -> list[str]:
        return list((self.sets.get(key) or {}).get("files") or [])

    def note(self, key: str, title: str, kind: str, posted: float, files: list[str], complete: bool,
             folder: str = "", size: str = "") -> None:
        import net_fetch
        import simpcity as sc
        fresh = Record(self.folder)                        # (the other app, or another window, may have added)
        merged = dict(fresh.sets)
        merged.update({k: v for k, v in self.sets.items() if k not in merged})
        old = merged.get(key, {})
        merged[key] = {"title": title, "kind": kind, "posted": posted or old.get("posted") or 0,
                       "files": sorted(set(old.get("files") or []) | set(files)),
                       "complete": bool(complete or old.get("complete")), "folder": folder or old.get("folder", ""),
                       "size": size or old.get("size", ""), "at": time.time()}
        self.sets = merged
        sc.make_folder(self.folder)
        net_fetch.keep_backup(self.path)
        sc.write_file(self.path, json.dumps({"version": 1, "site": SITE, "sets": merged}, indent=1,
                                            sort_keys=True).encode())


def model_folder(root: str, name: str) -> Path:
    return Path(root) / clean(name, "Model", 80)


def set_folder(root: str, model: str, title: str) -> Path:
    return model_folder(root, model) / clean(title, "Untitled Set")


def movie_path(root: str, model: str, title: str, ext: str) -> Path:
    return model_folder(root, model) / MOVIES / (clean(title, "Untitled Movie") + (ext or ".mp4"))


def unpack(zip_path: str, into: str) -> list[str]:
    """The photos and videos in a set's zip, unpacked flat into `into` (a temporary folder) → their paths, in
    the zip's order. Names are the files' own; nothing is written outside `into`, and only pictures and videos
    are taken out."""
    out: list[str] = []
    used: set[str] = set()
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            base = clean(os.path.basename(info.filename.replace("\\", "/")), "", 150)
            ext = os.path.splitext(base)[1].lower()
            if not base or base.startswith(".") or ext not in IMAGE_EXT + VIDEO_EXT:
                continue
            if info.file_size > 8 * 1024 ** 3:
                continue                                   # (not a photo set's file: a zip bomb's)
            name, n = base, 2
            while name.lower() in used:
                stem, e = os.path.splitext(base)
                name, n = f"{stem} {n}{e}", n + 1
            used.add(name.lower())
            dest = os.path.join(into, name)
            with z.open(info) as src, open(dest, "wb") as dst:
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    dst.write(chunk)
            # the zip remembers each file's own time: kept, for a file with no date inside it
            try:
                t = datetime(*info.date_time).timestamp()
                if t > 631152000:                           # (1990: a zip with no times says 1980)
                    os.utime(dest, (t, t))
            except (ValueError, OSError, OverflowError):
                pass
            out.append(dest)
    return out


def kind_of_file(path: str) -> str:
    """What a downloaded file is, by how it begins: "zip", "image", "video", "page" or "" (something else)."""
    try:
        with open(path, "rb") as f:
            head = f.read(64)
    except OSError:
        return ""
    if head[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        return "zip"
    if head[:2] == b"\xff\xd8" or head[:8] == b"\x89PNG\r\n\x1a\n" or (head[:4] == b"RIFF" and head[8:12] == b"WEBP"):
        return "image"
    if head[4:8] == b"ftyp":
        return "image" if head[8:12] in (b"heic", b"heix", b"avif", b"mif1") else "video"
    if head[:4] in (b"\x1aE\xdf\xa3", b"0&\xb2u", b"RIFF"):
        return "video"
    low = head.lstrip().lower()
    return "page" if low[:1] == b"<" else ""


def looks_whole(path: str) -> str:
    """"" when the downloaded file is what it's named — a picture, a video, a zip — else what's wrong (a web
    page that came down instead is the usual thing: a sign-in page, a "join to see this")."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            head = f.read(64)
    except OSError as e:
        return str(e)
    if size < 512:
        return "the site sent almost nothing"
    if head.lstrip()[:1] == b"<" or b"<html" in head.lower() or b"<!doctype" in head.lower():
        return "the site sent a page, not the file — are you signed in?"
    return ""


def utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d") if ts else ""
