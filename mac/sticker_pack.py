"""Stickers for Photo Browser for Mac's photo editor — the iPhone editor's packs, and the person's own.

**The packs** are the ones the iPhone has (christmas_art.py is where both get them): the Christmas drawings, the
Cheeky pack's drawings, its sayings and its wordmarks. A drawing is drawn here from its shapes; a saying or a
wordmark is a picture — the very files the iPhone bundles (`PhotoBrowser/Stickers`, carried inside the built app
as `stickers`; made again from `sticker_art` / the fonts when a file is missing and this runs from the
repository). A picture sticker may have **effects** — the hearts, stars and sparkles round it — and then also a
plain picture without them; `ratio` is how much narrower the plain one is placed so the words keep their size.

**My Stickers** are made from free text (sticker_window.py's maker): the words, one of the bundled fonts, one of
the eight styles the sayings use, colours, and an effect or none — drawn by the same `saying_image`, kept as
pictures in Application Support/…/My Stickers with their recipes in `stickers.json` there.

Everything is found by text (`search`): each sticker's words are its name, its pack, what it is and what is strewn
round it, lower case with accents and punctuation off — the iPhone's rule.

No Qt here; photo_text.py turns a picture into something the editor can draw.
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

import app_identity
import christmas_art as art

#: The styles a saying (and a sticker of one's own) can be set in, as the maker names them.
STYLES = [("pop", "Pop — white outline"), ("retro", "Retro — 3D"), ("gold", "Gold"), ("neon", "Neon glow"),
          ("candy", "Candy — two colours in turn"), ("badge", "Badge — on a pill"), ("script", "Soft shadow"),
          ("outline", "Hollow letters")]
EFFECTS = [("", "None"), ("heart", "Hearts"), ("star4", "Sparkles"), ("star5", "Stars")]
MINE = "my:"


def _carried(name: str, in_repo: str) -> Path | None:
    here = Path(__file__).resolve().parent
    for base in (Path(getattr(sys, "_MEIPASS", here)) / name, here.parent / "PhotoBrowser" / in_repo):
        if base.is_dir():
            return base
    return None


def stickers_dir() -> Path | None:
    return _carried("stickers", "Stickers")


def fonts_dir() -> Path | None:
    return _carried("fonts", "Fonts")


def _ready() -> None:
    """Tells christmas_art where this build keeps the fonts and pictures."""
    if not art.FONTS_AT and fonts_dir():
        art.FONTS_AT = str(fonts_dir())
    if not art.STICKERS_AT and stickers_dir():
        art.STICKERS_AT = str(stickers_dir())


def fonts() -> list[tuple[str, str]]:
    """[(file stem, name to show)] — the fonts a sticker of one's own can be set in."""
    base = fonts_dir()
    if not base:
        return []
    out = []
    for f in sorted(base.glob("*.ttf")):
        name = f.stem.replace("-Regular", "").replace("-", " ")
        out.append((f.stem, "".join(" " + c if c.isupper() and i and name[i - 1].islower() else c
                                    for i, c in enumerate(name)).strip()))
    return out


# ----------------------------------------------------------------------------- the packs

_packs: list[dict] | None = None
_raw: dict[str, dict] = {}


def packs() -> list[dict]:
    """Every pack sticker the picker offers: key, title, pack, kind ("drawing" / "saying" / "logo"), whether it
    has effects, its plain ratio, whether it is wide, and the words it is found by."""
    global _packs
    if _packs is None:
        _ready()
        out = []
        for st in art.sticker_list():
            if not st["listed"]:
                continue
            _raw[st["key"]] = st
            kind = st["kind"] or "drawing"
            out.append({"key": st["key"], "title": st["title"], "pack": st["pack"], "kind": kind,
                        "effects": bool(st["plain"]), "ratio": float(st["ratio"] or 1), "wide": bool(st["image"]),
                        "words": art.search_words(st)})
        _packs = out
    return _packs


def _picture_of(image_name: str) -> dict | None:
    return next((p for p in art.PICTURES if p["image"] == image_name), None)


def _pack_image(st: dict, effects: bool, side: int):
    from PIL import Image
    if not st["image"]:
        return art.sticker_image(st, side)
    name = st["image"] if effects or not st["plain"] else st["plain"]
    base = stickers_dir()
    if base and (base / f"{name}.png").is_file():
        return Image.open(base / f"{name}.png").convert("RGBA")
    pic = _picture_of(st["image"])                    # not built yet: make it, when the makings are here
    if pic is None:
        return None
    try:
        if effects or not st["plain"]:
            return art.picture_image(pic)
        return art.saying_image(pic, effects=False) if pic.get("saying") else art.plain_logo_image(pic["file"])
    except OSError:
        return None


# ----------------------------------------------------------------------------- one's own

def my_dir() -> Path:
    d = app_identity.support() / "My Stickers"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _list_file() -> Path:
    return my_dir() / "stickers.json"


_mine_cache: dict[str, list[dict]] = {}     # (read once, not on every repaint that asks about a layer)


def mine() -> list[dict]:
    """The person's own stickers' recipes, newest first."""
    if "all" not in _mine_cache:
        try:
            got = json.loads(_list_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            got = {}
        _mine_cache["all"] = [r for r in got.get("stickers", []) if isinstance(r, dict) and r.get("id") and r.get("text")]
    return list(_mine_cache["all"])


def _keep(recipes: list[dict]) -> None:
    tmp = _list_file().with_suffix(".tmp")
    tmp.write_text(json.dumps({"stickers": recipes}, indent=1), encoding="utf-8")
    os.replace(tmp, _list_file())
    _mine_cache.clear()


def recipe(text: str, font: str, style: str, colour: str, colour2: str = "", effect: str = "",
           effect_colour: str = "") -> dict:
    return {"text": text.strip(), "font": font, "style": style, "colour": colour, "colour2": colour2,
            "effect": effect, "effect_colour": effect_colour or colour}


def _as_saying(r: dict) -> dict:
    """A recipe as christmas_art's sayings are written, so the same code draws it."""
    glyph = r.get("effect") or ""
    c = r.get("effect_colour") or r.get("colour") or "#E91E63"
    lighter = "#%02X%02X%02X" % art._lighter(c, 0.4)[:3]
    seed = sum(ord(ch) * (i + 1) for i, ch in enumerate(r["text"])) % 100000
    return {"saying": (r["text"], r["font"], r["style"], r.get("colour") or "#E91E63", r.get("colour2") or "#FF6FA8",
                       glyph or "heart", [c, lighter], 6 if glyph else 0),
            "seed": seed}


def render(r: dict, width: int = 1400, effects: bool = True):
    """A recipe as a picture (None when its font isn't here or it has no words)."""
    _ready()
    if not r.get("text", "").strip():
        return None
    try:
        return art.saying_image(_as_saying(r), width, effects=bool(effects and r.get("effect")))
    except (OSError, ValueError, ZeroDivisionError):
        return None


def save_mine(r: dict) -> dict | None:
    """Keeps a recipe as one of My Stickers: both its pictures are made now. Returns it with its id."""
    full, plain = render(r, effects=True), render(r, effects=False)
    if full is None or plain is None:
        return None
    r = {**r, "id": uuid.uuid4().hex[:12], "made": int(time.time()), "ratio": round(plain.width / max(1, full.width), 4)}
    full.save(my_dir() / f"{r['id']}.png", optimize=True)
    plain.save(my_dir() / f"{r['id']}-plain.png", optimize=True)
    _keep([r] + mine())
    return r


def delete_mine(sticker_id: str) -> None:
    _mine_cache.clear()
    _keep([r for r in mine() if r["id"] != sticker_id])
    for name in (f"{sticker_id}.png", f"{sticker_id}-plain.png"):
        try:
            (my_dir() / name).unlink()
        except OSError:
            pass


def my_stickers() -> list[dict]:
    """My Stickers as the picker lists them."""
    return [{"key": MINE + r["id"], "title": r["text"].replace("\n", " "), "pack": "mine", "kind": "mine",
             "effects": bool(r.get("effect")), "ratio": float(r.get("ratio") or 1), "wide": True,
             "words": art._plain(r["text"] + " " + r["text"].replace("'", "") + " my sticker own text")}
            for r in mine()]


# ----------------------------------------------------------------------------- any sticker

def everything() -> list[dict]:
    return my_stickers() + packs()


def find(key: str) -> dict | None:
    return next((s for s in (my_stickers() if key.startswith(MINE) else packs()) if s["key"] == key), None)


def pil(key: str, effects: bool = True, side: int = 1024):
    """The sticker as a picture with a clear background (None when it is gone)."""
    from PIL import Image
    if key.startswith(MINE):
        r = next((r for r in mine() if r["id"] == key[len(MINE):]), None)
        if r is None:
            return None
        path = my_dir() / (f"{r['id']}.png" if effects or not r.get("effect") else f"{r['id']}-plain.png")
        if path.is_file():
            return Image.open(path).convert("RGBA")
        return render(r, effects=effects)
    packs()
    st = _raw.get(key)
    return _pack_image(st, effects, side) if st else None


def search(query: str, among: list[dict] | None = None) -> list[dict]:
    """The stickers whose words hold every word of the query (as a word or part of one)."""
    plain = art._plain(query)
    squeezed = art._plain(query.replace("'", ""))
    if not plain:
        return []
    out = []
    for s in (everything() if among is None else among):
        if all(t in s["words"] for t in plain.split()) or all(t in s["words"] for t in squeezed.split()):
            out.append(s)
    return out
