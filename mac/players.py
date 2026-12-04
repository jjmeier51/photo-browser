"""Identify Players — who on a team's roster is in each photo of an album (the window is `players_window.py`).

Built on Find Jersey Number (`jersey.py`) and People's face reading (`faces.py`), for Nebraska volleyball from 2023
on: the rosters ship as data (`nebraska_volleyball_roster.json` — every season's numbers, names and the site's
address of each player's photo, read from huskers.com's roster pages) and can be read again from the site
(`fetch_season`) when a new season starts.

**A photo's season** is the year it was taken (the date inside it, else the date in its name, else its file's):
numbers change hands between seasons (#10 was Caroline Jurevicius in 2023 and Olivia Mauch from 2024), so a number
or a face is only ever matched against that season's roster.

**Evidence, per photo and player** (`identify`), combined as in `jersey.combine` into Sure / Likely / Check:

* **the caption names her** — her name as the roster has it or as the site's address does ("Bekka Allick" for
  Rebekah Allick). The team's own photos carry these, so this settles most of an album of them;
* **the caption gives her number** without a name ("#27") — the season's roster says whose it is;
* **her face** — each face in the photo against each player's reference faces (`References`): her roster photo
  from every season she played, plus faces the album itself vouches for (it teaches itself what each player looks
  like in play — hair up, mid-jump — which a posed roster photo doesn't): the face over a jersey whose number is
  a player's the caption names (`numbered` — the surest lesson), the one face of a photo whose caption names one
  player (`anchors`), the face most like a named player (`more_anchors`), and every face the person has said Yes
  to. What's learnt is weeded (`References.weed`: a learnt face unlike the player's others, or more like another
  player, is dropped) and **kept on the Mac** between runs (`Learnt`), so an album without captions is matched
  with what earlier albums taught. SFace's likeness, 0–1: its makers' "same person" line is 0.363; `face_score`
  offers nothing below it, wants about 0.45 for Likely and a clear lead over the next player;
* **her number read on a jersey** (`jersey.PictureReader` / Apple's reader) — worth less than in Find Jersey
  Number, because the other team wears numbers too: alone it's only ever Check (the person decides).
* **number and face together** (`under_faces`): a number is tied to the face it sits under — the same body. Her
  number under a face that's like her is Likely or Sure; another number under the face takes confidence away; her
  number under a face that's clearly someone else's (the other team's #27) is left out.

**Measured** (Dec 2026) on 383 of the team's own photos from 12 matches, 2023–2026, with players who weren't on the
team that season added to the roster as a test of false matches: see `docs/feature-notes.md` §6bn-2.

**What stays on the Mac**: the roster photos fetched for comparison, and every face's numbers (facts store
"player-faces", in Application Support) — nothing about a face goes on the drive or anywhere else. The only thing
written to the drive is the tag the person asks for.
"""

from __future__ import annotations

import base64
import csv
import json
import os
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable

import app_identity
import jersey

ROSTER = "nebraska_volleyball_roster.json"
SAME = 0.363                 # SFace's own "same person" line (cosine likeness)
ANCHORS = 40                 # reference faces kept per player beyond her roster photos
FACE_STEPS = ((SAME, 0.20), (0.40, 0.36), (0.45, 0.66), (0.50, 0.84), (0.58, 0.93), (0.70, 0.96))    # likeness → confidence
LEAD = 0.05                  # how much more like her than like the next player a face must be
HINT = 0.25                  # a likeness that means something only with other evidence (her number, her name)
UNLIKE = 0.10                # … and one that says a clear face is someone else's
SELF = (0.58, 0.15, 0.42)    # a face teaches without a caption: this like her and this far ahead — or this, over her number
WEED = 0.28                  # a learnt face less like the player's other references than this is dropped
SELF_TEACH = True
TRUST = {"roster": 0, "person": 1, "number": 2, "caption": 3, "likeness": 4}    # where a reference came from
# where a number sits under its wearer's face, in face widths / heights from the face's middle-bottom (measured:
# across 0 ± 0.3, down 1.5 ± 0.2, the reading about 0.6 of the face's height)
ZONE = {"across": 0.9, "down": (0.8, 2.6), "tall": (0.3, 1.1)}
TEAM_WORDS = {"nebraska", "huskers", "husker", "cornhuskers", "vb", "volleyball", "no", "ncaa", "big", "ten"}


# ----------------------------------------------------------------------------- the roster

@dataclass(frozen=True)
class Player:
    slug: str
    name: str
    number: str
    position: str = ""
    photo: str = ""

    @property
    def known_as(self) -> str:
        """The name the site's address uses — "Bekka Allick" where the roster says Rebekah Allick."""
        words = self.slug.replace("-", " ").split()
        full = self.name.split()
        if len(words) == len(full) and words[-1].casefold() == full[-1].casefold() and words[0] != full[0].casefold():
            return " ".join([words[0].title(), *full[1:]])
        return self.name

    def names(self) -> list[str]:
        out = [self.name]
        if self.known_as != self.name:
            out.append(self.known_as)
        return out

    def tag(self, style: str = "first") -> str:
        """The tag her photos get: her first name as she's known, lower case ("harper", "bekka") — or her whole
        name."""
        return self.known_as if style == "full" else self.known_as.split()[0].lower()


def _roster_file() -> Path:
    import sys
    here = Path(__file__).resolve().parent
    for base in (Path(getattr(sys, "_MEIPASS", here)), here):
        if (base / ROSTER).is_file():
            return base / ROSTER
    return here / ROSTER


def folder() -> Path:
    """Where this feature keeps things on the Mac: roster photos, rosters read since the app was built."""
    return app_identity.support() / "Players"


class Roster:
    """Every season's players: what ships with the app, with any season read from the site since laid over it."""

    def __init__(self, doc: dict | None = None) -> None:
        if doc is None:
            with open(_roster_file(), encoding="utf-8") as f:
                doc = json.load(f)
            try:
                later = json.loads((folder() / "roster.json").read_text(encoding="utf-8"))
                doc["seasons"].update(later.get("seasons") or {})
            except (OSError, ValueError, AttributeError):
                pass
        self.doc = doc
        keep = Player.__dataclass_fields__
        self.seasons: dict[int, list[Player]] = {
            int(year): [Player(**{k: str(v) for k, v in row.items() if k in keep}) for row in rows]
            for year, rows in (doc.get("seasons") or {}).items() if str(year).isdigit()}

    def years(self) -> list[int]:
        return sorted(self.seasons)

    def season(self, year: int) -> list[Player]:
        """That year's roster — the nearest season's when there's none for it."""
        if not self.seasons:
            return []
        if year in self.seasons:
            return self.seasons[year]
        return self.seasons[min(self.seasons, key=lambda y: (abs(y - year), -y))]

    def everyone(self) -> list[Player]:
        """Each player once, as her latest season has her."""
        out: dict[str, Player] = {}
        for year in self.years():
            for p in self.seasons[year]:
                out[p.slug] = p
        return sorted(out.values(), key=lambda p: p.name)

    def by_slug(self, slug: str) -> Player | None:
        return next((p for p in self.everyone() if p.slug == slug), None)

    def keep_season(self, year: int, rows: list[dict]) -> None:
        """A season read from the site: used from now on, and kept for the next launch."""
        self.doc.setdefault("seasons", {})[str(year)] = rows
        keep = Player.__dataclass_fields__
        self.seasons[year] = [Player(**{k: str(v) for k, v in r.items() if k in keep}) for r in rows]
        path = folder() / "roster.json"
        try:
            later = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            later = {"seasons": {}}
        later.setdefault("seasons", {})[str(year)] = rows
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(later, indent=1, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass


def read_roster_page(page: str) -> tuple[int, list[dict]]:
    """(season, players) from a roster page of the team's site — its own data, as the page carries it."""
    import nebraska_volleyball as nv
    root = nv.nuxt_root(page)
    data = root.get("data") if isinstance(root, dict) else None
    rows = next((v for k, v in (data or {}).items() if re.fullmatch(r"roster-\d+-players-list", k)), None)
    if not isinstance(rows, list) or not rows:
        return 0, []
    out, year = [], 0
    for o in rows:
        p = o.get("player") if isinstance(o, dict) else None
        if not isinstance(p, dict) or not p.get("full_name") or not p.get("slug"):
            continue
        season = ((o.get("roster") or {}).get("season") or {}).get("name")
        year = year or (int(season) if str(season).isdigit() else 0)
        photo = o.get("photo") or p.get("master_photo") or {}
        pos = o.get("player_position") or p.get("player_position") or {}
        out.append({"number": str(o.get("jersey_number") or p.get("jersey_number") or ""), "name": str(p["full_name"]),
                    "slug": str(p["slug"]), "position": str(pos.get("name") or "") if isinstance(pos, dict) else "",
                    "photo": str(photo.get("url") or "") if isinstance(photo, dict) else ""})
    out.sort(key=lambda r: int(r["number"]) if r["number"].isdigit() else 999)
    return year, out


def fetch_season(doc: dict, year: int | None, stop: Callable[[], bool] | None = None) -> tuple[int, list[dict], str]:
    """A season's roster from the site (`year` None: the current one) → (season, players, why not)."""
    import nebraska_volleyball as nv
    import net_fetch
    pages = doc.get("pages") or {}
    url = str(pages.get("current") or "") if year is None else str(pages.get("season") or "").replace("{year}", str(year))
    if not url:
        return 0, [], "no roster page is known"
    body, _kind, why = net_fetch.fetch_bytes(url, nv.HEAD, max_bytes=16 << 20, timeout=40, attempts=2, busy=True, stop=stop)
    if body is None:
        return 0, [], why
    season, rows = read_roster_page(body.decode("utf-8", "replace"))
    return (season, rows, "") if rows else (0, [], "the page held no roster")


# ----------------------------------------------------------------------------- a photo's season, its caption

def taken_year(path: str) -> int:
    """The year a photo was taken: the date inside it, else a date in its name, else its file's."""
    try:
        from PIL import Image
        jersey._heic()
        with Image.open(path) as im:
            ex = im.getexif()
            when = ex.get_ifd(0x8769).get(0x9003) or ex.get(0x0132)
        m = re.match(r"(\d{4}):\d\d:\d\d", str(when or ""))
        if m and 1990 < int(m.group(1)) < 2100:
            return int(m.group(1))
    except Exception:  # noqa: BLE001 — no date inside
        pass
    here = Path(path)
    for name in (here.name, here.parent.name, here.parent.parent.name):      # the file's name, then its folders'
        m = re.search(r"(?<!\d)(20\d\d)[-_.](\d\d)[-_.](\d\d)(?!\d)", name)
        if m:
            return int(m.group(1))
    try:
        return datetime.fromtimestamp(os.stat(path).st_mtime).year
    except OSError:
        return datetime.now().year


def named_in(caption: str, season: list[Player]) -> list[tuple[Player, jersey.Evidence]]:
    """The season's players a caption names — or whose number it gives ("#27") without a name."""
    out: list[tuple[Player, jersey.Evidence]] = []
    low = caption.casefold()
    for p in season:
        hit = next((n for n in p.names() if re.search(rf"(?<!\w){re.escape(n.casefold())}(?!\w)", low)), None)
        if hit:
            i = low.find(hit.casefold())
            a, b = max(0, i - 30), min(len(caption), i + len(hit) + 8)
            said = ("…" if a else "") + caption[a:b].strip() + ("…" if b < len(caption) else "")
            out.append((p, jersey.Evidence("caption", 0.97, f"“{said}”")))
        elif p.number and jersey.says_number(caption, p.number) and ("nebraska" in low or "husker" in low):
            whose = number_owner(caption, p)
            if whose is False:
                continue                               # the caption gives that number to someone else by name
            out.append((p, jersey.Evidence("caption", 0.95 if whose else 0.62,
                                           f"“{jersey.says_number(caption, p.number)}” — #{p.number} that season")))
    return out


def number_owner(caption: str, p: Player) -> bool | None:
    """Whose the caption says her number is, wherever it gives it: True — hers by (last) name ("Murray #27");
    False — someone else's ("Nebraska Cornhuskers guard Ramel Lloyd Jr. #2", a basketball player in the stands);
    None — nobody's by name ("#27 celebrates")."""
    mine = {w.casefold().strip(".") for n in p.names() for w in n.split()}
    word = r"[^\W\d_][\w'’.\-]*"
    verdict: bool | None = None
    for m in re.finditer(rf"(?:#\s?|\bNo\.?\s?|\()({re.escape(p.number)})(?!\d)", caption):
        before = re.findall(word, caption[max(0, m.start() - 48):m.start()])[-3:]
        after = re.findall(word, caption[m.end():m.end() + 40])[:2]
        if any(w.casefold().strip(".") in mine for w in before[-2:] + after):
            return True
        named = [w for w in before[-1:] if w[:1].isupper() and w.casefold().strip(".") not in TEAM_WORDS]
        named += after if len(after) == 2 and all(w[:1].isupper() and w.casefold().strip(".") not in TEAM_WORDS
                                                   for w in after) else []
        if named:
            verdict = False
        else:
            return None
    return verdict


# ----------------------------------------------------------------------------- faces

def _pack(emb) -> str:
    import numpy as np
    v = np.asarray(emb, dtype=np.float32)
    n = float(np.linalg.norm(v)) or 1.0
    return base64.b64encode((v / n).astype(np.float16).tobytes()).decode("ascii")


def _unpack(text: str):
    import numpy as np
    return np.frombuffer(base64.b64decode(text), dtype=np.float16).astype(np.float32)


def faces_of(path: str) -> list[dict]:
    """The faces in a photo — [{"b": box, "q": quality, "e": its numbers}] — read once and kept on the Mac (facts
    "player-faces", by path, modified time and face model). Raises `faces.Missing` without the models."""
    import faces
    import facts_store
    key = (path, int(os.stat(path).st_mtime), faces.MODEL)
    store = facts_store.default()
    kept = store.get("player-faces", key)
    if isinstance(kept, list):
        return kept
    try:
        found = faces.analyse(path)
    except (OSError, ValueError):
        found = []
    out = [{"b": [round(float(x), 4) for x in f["box"]], "q": round(float(f["quality"]), 3), "e": _pack(f["emb"])}
           for f in found]
    store.put("player-faces", key, out)
    return out


def headshot(p: Player, year: int = 0, stop: Callable[[], bool] | None = None) -> str:
    """The player's roster photo (that season's, when `year` is given), fetched to the Mac the first time ("" when
    it can't be had)."""
    import nebraska_volleyball as nv
    import net_fetch
    if not p.photo:
        return ""
    dest = folder() / "headshots" / (f"{p.slug}-{year}.jpg" if year else f"{p.slug}.jpg")
    if dest.is_file() and dest.stat().st_size > 2000:
        return str(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = str(dest) + ".part"
    for url in dict.fromkeys([p.photo, nv.bare(p.photo)]):      # the site's own size is plenty for a face
        got, _why = net_fetch.fetch_to_file(url, nv.HEAD, part, attempts=2, stop=stop, resume=False, limit=120)
        if got:
            os.replace(part, dest)
            return str(dest)
    return ""


class References:
    """What each player looks like: the faces of her roster photos, and faces something vouches for — the person
    ("person"), her number under the face in a photo whose caption names her ("number"), a caption naming her
    alone ("caption"), a likeness among the players a caption names ("likeness"), in that order of trust."""

    def __init__(self) -> None:
        self.faces: dict[str, list] = {}           # slug → unit vectors
        self.sources: dict[str, list[str]] = {}    # slug → where each came from ("roster:2024", a photo's path)
        self.kinds: dict[str, list[str]] = {}      # slug → "roster" · "person" · "number" · "caption" · "likeness"
        self.lock = threading.Lock()

    def add(self, slug: str, emb, source: str, kind: str = "roster") -> bool:
        with self.lock:
            faces_, sources, kinds = (d.setdefault(slug, []) for d in (self.faces, self.sources, self.kinds))
            if source in sources:
                if kind == "roster":
                    return False
                i = sources.index(source)              # one face of hers a photo: the more trusted lesson stays
                if TRUST[kind] >= TRUST[kinds[i]]:
                    return False
                faces_[i], kinds[i] = emb, kind
                return True
            if kind != "roster" and sum(k != "roster" for k in kinds) >= ANCHORS:
                worst = max((i for i, k in enumerate(kinds) if k != "roster"), key=lambda i: (TRUST[kinds[i]], i))
                if TRUST[kind] >= TRUST[kinds[worst]]:
                    return False
                for d in (faces_, sources, kinds):
                    del d[worst]
            faces_.append(emb)
            sources.append(source)
            kinds.append(kind)
            return True

    def count(self, slug: str) -> int:
        return len(self.faces.get(slug, []))

    def learnt(self, slug: str) -> int:
        return sum(k != "roster" for k in self.kinds.get(slug, []))

    def has(self, slug: str, source: str) -> bool:
        return source in self.sources.get(slug, [])

    def likeness(self, emb, slug: str, but: str = "") -> float:
        """How like the player a face is: the mean of its three best likenesses to her reference faces (leaving
        out any that came from the photo `but` — a face isn't evidence for itself)."""
        import numpy as np
        refs = [r for r, s in zip(self.faces.get(slug, []), self.sources.get(slug, [])) if not but or s != but]
        if not refs:
            return 0.0
        sims = np.sort(np.stack(refs) @ emb)[::-1]
        return float(sims[:3].mean())

    def weed(self, rounds: int = 2) -> int:
        """Takes out learnt faces that don't belong: less like the player's other references than `WEED`, or more
        like another player's than like hers — a caption that named the wrong player, a face that was a
        team-mate's. Roster photos and the person's own word are never weeded. Returns how many went."""
        gone = 0
        for _ in range(rounds):
            drop: list[tuple[str, str]] = []
            for slug in list(self.faces):
                for emb, source, kind in zip(self.faces[slug], self.sources[slug], self.kinds[slug]):
                    if kind in ("roster", "person"):
                        continue
                    alone = self.count(slug) < 2
                    mine = self.likeness(emb, slug, but=source)
                    other = max((self.likeness(emb, t, but=source) for t in self.faces if t != slug), default=0.0)
                    if (other >= SAME and other > mine) or (not alone and mine < WEED):
                        drop.append((slug, source))
            if not drop:
                break
            with self.lock:
                for slug, source in drop:
                    i = self.sources[slug].index(source)
                    for d in (self.faces, self.sources, self.kinds):
                        del d[slug][i]
            gone += len(drop)
        return gone


class Learnt:
    """The faces learnt so far, kept **on the Mac** between runs (Application Support/…/Players/learnt.json — never
    on the drive): an album without captions is matched with what the captioned ones taught."""

    @staticmethod
    def path() -> Path:
        return folder() / "learnt.json"

    @staticmethod
    def load() -> list[tuple[str, object, str, str]]:
        """[(slug, face, source, kind)] — nothing when the face model has changed since."""
        import faces
        try:
            doc = json.loads(Learnt.path().read_text(encoding="utf-8"))
            if doc.get("model") != faces.MODEL:
                return []
            return [(slug, _unpack(r["e"]), str(r["src"]), r["kind"]) for slug, rows in doc["faces"].items()
                    for r in rows if r.get("kind") in TRUST and r.get("kind") != "roster"]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return []

    @staticmethod
    def save(refs: References) -> None:
        import faces
        doc = {"model": faces.MODEL, "faces": {
            slug: [{"e": _pack(e), "src": src, "kind": kind}
                   for e, src, kind in zip(refs.faces[slug], refs.sources[slug], refs.kinds[slug]) if kind != "roster"]
            for slug in refs.faces}}
        dest = Learnt.path()
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            part = dest.with_suffix(".part")
            part.write_text(json.dumps(doc), encoding="utf-8")
            os.replace(part, dest)
        except OSError:
            pass

    @staticmethod
    def drop(slug: str, sources: Iterable[str]) -> int:
        """Forgets the faces learnt for this player from these photos (the person said they aren't her): how
        many went. The file is edited as it is — whatever model it was learnt with."""
        gone = set(sources)
        try:
            doc = json.loads(Learnt.path().read_text(encoding="utf-8"))
            rows = doc["faces"].get(slug, [])
            kept = [r for r in rows if str(r.get("src")) not in gone]
            if len(kept) == len(rows):
                return 0
            doc["faces"][slug] = kept
            part = Learnt.path().with_suffix(".part")
            part.write_text(json.dumps(doc), encoding="utf-8")
            os.replace(part, Learnt.path())
            return len(rows) - len(kept)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return 0

    @staticmethod
    def count() -> int:
        return len(Learnt.load())

    @staticmethod
    def forget() -> None:
        Learnt.path().unlink(missing_ok=True)


def face_score(best: float, second: float) -> float:
    """A likeness (and the next player's) as a confidence: nothing under SFace's line (0.363 — below it a face says
    as much about a stranger as about her), Check up to about 0.44, Likely from there, Sure from about 0.51 — much
    less when another player is nearly as like."""
    if best < FACE_STEPS[0][0]:
        return 0.0
    score = FACE_STEPS[-1][1]
    for (x0, y0), (x1, y1) in zip(FACE_STEPS, FACE_STEPS[1:]):
        if best <= x1:
            score = y0 + (y1 - y0) * (best - x0) / (x1 - x0)
            break
    if best - second < LEAD:
        score *= 0.55
    return round(score, 4)


def _number(reading: dict) -> str:
    bare = re.sub(r"[\s.,:;'\"#]", "", str(reading.get("t", "")))
    return bare if re.fullmatch(r"\d{1,2}", bare) else ""


def under_faces(found: list[dict], readings: list[dict], least: float = 0.5) -> dict[int, dict]:
    """Which face each read number sits under — the same body: {face index: its reading}. A number belongs to the
    face it's below (`ZONE`, in that face's widths and heights), the nearest when there are two; a face keeps the
    surest number."""
    out: dict[int, dict] = {}
    for r in readings:
        if not _number(r) or not r.get("b") or float(r.get("c", 0) or 0) < least:
            continue
        rx, ry, rw, rh = r["b"]
        best: tuple[float, int] | None = None
        for i, f in enumerate(found):
            fx, fy, fw, fh = f["b"]
            if fw <= 0 or fh <= 0:
                continue
            across = ((rx + rw / 2) - (fx + fw / 2)) / fw
            down = ((ry + rh / 2) - (fy + fh)) / fh
            if abs(across) > ZONE["across"] or not ZONE["down"][0] <= down <= ZONE["down"][1] \
                    or not ZONE["tall"][0] <= rh / fh <= ZONE["tall"][1]:
                continue
            off = abs(across) / 0.5 + abs(down - 1.5) / 0.5
            if best is None or off < best[0]:
                best = (off, i)
        if best is not None and (best[1] not in out or float(r["c"]) > float(out[best[1]]["c"])):
            out[best[1]] = r
    return out


# ----------------------------------------------------------------------------- findings

@dataclass
class Sighting:
    """One player in one photo."""
    path: str
    player: Player
    year: int
    evidence: list[jersey.Evidence] = field(default_factory=list)
    caption: str = ""
    decision: bool | None = None

    @property
    def score(self) -> float:
        best: dict[str, jersey.Evidence] = {}
        for e in self.evidence:
            if e.kind not in best or e.score > best[e.kind].score:
                best[e.kind] = e
        return jersey.combine(e.score for e in best.values())

    @property
    def band(self) -> str:
        s = self.score
        return "sure" if s >= jersey.SURE else "likely" if s >= jersey.LIKELY else "check" if s >= jersey.CHECK else ""

    @property
    def tagged(self) -> bool:
        return self.decision if self.decision is not None else self.band in ("sure", "likely")

    def why(self) -> str:
        words = {"caption": "caption", "face": "face", "picture": "number read", "partial": "number maybe read"}
        return "; ".join(f"{words.get(e.kind, e.kind)}: {e.text} ({e.score:.0%})"
                         for e in sorted(self.evidence, key=lambda e: -e.score))

    def box(self) -> tuple | None:
        faces_ = [e for e in self.evidence if e.box and e.kind == "face"] or [e for e in self.evidence if e.box]
        return max(faces_, key=lambda e: e.score).box if faces_ else None

    @property
    def key(self) -> tuple[str, str]:
        return self.path, self.player.slug


Lesson = tuple[str, list[Player], list[dict], list[dict]]      # a photo: path, who its caption names, faces, numbers


def numbered(refs: References, photos: Iterable[Lesson], allowed: Callable[[str, str], bool] = lambda _p, _s: True) -> int:
    """The surest lesson: the caption names a player, and her number is read on the jersey under a face — that
    face is hers. Returns how many were learnt."""
    learnt = 0
    for path, named, found, readings in photos:
        if not named or not found or not readings:
            continue
        for i, r in under_faces(found, readings, 0.6).items():
            p = next((q for q in named if q.number == _number(r)), None)
            if p is not None and found[i]["q"] >= 0.35 and allowed(path, p.slug):
                learnt += refs.add(p.slug, _unpack(found[i]["e"]), path, "number")
    return learnt


def anchors(refs: References, photos: Iterable[Lesson], allowed: Callable[[str, str], bool] = lambda _p, _s: True) -> int:
    """A photo whose caption names one player and that shows one face (or one far larger than the rest) gives that
    face to her — unless the jersey under it reads another number. Returns how many were learnt."""
    learnt = 0
    for path, named, found, readings in photos:
        if len(named) != 1 or not found or not allowed(path, named[0].slug):
            continue
        order = sorted(range(len(found)), key=lambda i: -(found[i]["b"][2] * found[i]["b"][3]))
        main = found[order[0]]
        if len(order) > 1 and found[order[1]]["b"][2] * found[order[1]]["b"][3] > 0.35 * main["b"][2] * main["b"][3]:
            continue                                   # two faces of a size: the caption doesn't say which is hers
        if main["q"] < 0.35:
            continue
        worn = under_faces(found, readings, 0.6).get(order[0])
        if worn is not None and named[0].number and not _could_be(_number(worn), named[0].number):
            continue                                   # the big face is over someone else's number
        learnt += refs.add(named[0].slug, _unpack(main["e"]), path, "caption")
    return learnt


def more_anchors(refs: References, photos: Iterable[Lesson],
                 allowed: Callable[[str, str], bool] = lambda _p, _s: True) -> int:
    """Once `refs` knows something: in a photo whose caption names players, the face most like each of them — and
    more like her than like the others named — is hers, when it's clearly a likeness (0.40) and the jersey under
    it doesn't read another number. The caption narrows it to a few people, so this is much safer than matching
    against a whole roster."""
    learnt = 0
    for path, named, found, readings in photos:
        if not named or not found:
            continue
        worn = under_faces(found, readings, 0.6)
        embs = [(_unpack(f["e"]), i) for i, f in enumerate(found) if f["q"] >= 0.35]
        for p in named:
            if not refs.count(p.slug) or refs.has(p.slug, path) or not allowed(path, p.slug):
                continue
            scored = sorted(((refs.likeness(e, p.slug, but=path), k) for k, (e, _i) in enumerate(embs)), reverse=True)
            if not scored or scored[0][0] < 0.40:
                continue
            e, i = embs[scored[0][1]]
            if any(refs.likeness(e, q.slug, but=path) >= scored[0][0] for q in named if q.slug != p.slug):
                continue
            if i in worn and p.number and not _could_be(_number(worn[i]), p.number):
                continue
            learnt += refs.add(p.slug, e, path, "likeness")
    return learnt


def confident(refs: References, photos: Iterable[tuple[str, list[Player], list[dict], list[dict]]],
              allowed: Callable[[str, str], bool] = lambda _p, _s: True) -> int:
    """The album teaching itself without captions: a face that's unmistakably a player's (`SELF`: very like her,
    far ahead of the next player), or like her with her number on the jersey under it, becomes a reference too —
    the same match's light and hair, which the roster photo and other albums don't have. `photos` here carry the
    season's players, not a caption's. Returns how many were learnt."""
    learnt = 0
    for path, season, found, readings in photos:
        known = [p for p in season if refs.count(p.slug)]
        if not known or not found:
            continue
        worn = under_faces(found, readings, 0.6)
        for i, f in enumerate(found):
            if f["q"] < 0.5:
                continue
            emb = _unpack(f["e"])
            sims = sorted(((refs.likeness(emb, p.slug, but=path), p) for p in known), key=lambda t: -t[0])
            best, p = sims[0]
            second = sims[1][0] if len(sims) > 1 else 0.0
            read = _number(worn[i]) if i in worn else ""
            if read and p.number and not _could_be(read, p.number):
                continue
            sure = best >= SELF[0] and best - second >= SELF[1]
            if (sure or (read == p.number and p.number and best >= SELF[2] and best - second >= LEAD)) \
                    and not refs.has(p.slug, path) and allowed(path, p.slug):
                learnt += refs.add(p.slug, emb, path, "likeness")
    return learnt


def _could_be(read: str, number: str) -> bool:
    """Whether a number as read may be this number: the same, or one of its two digits (half of it was read)."""
    return read == number or (len(read) == 1 and len(number) == 2 and read in number)


def from_numbers(readings: list[dict], season: list[Player], source: str = "") -> list[tuple[Player, jersey.Evidence]]:
    """Numbers read on jerseys, as the season's players who wear them. Worth less than a number looked for on
    purpose: the other team wears numbers too, and a lone digit may be half of another number."""
    out: list[tuple[Player, jersey.Evidence]] = []
    for p in season:
        if not p.number:
            continue
        best = None
        for r in readings:
            if _number(r) != p.number:
                continue
            e = _number_evidence(r, p, source)
            if best is None or e.score > best.score:
                best = e
        if best is not None:
            out.append((p, best))
    return out


def _number_evidence(r: dict, p: Player, source: str = "", like: float | None = None) -> jersey.Evidence:
    """A reading of her number: by itself (Check at most), or under a face that's `like` her (the same body)."""
    c = float(r.get("c", 0) or 0)
    source = source or str(r.get("src", ""))
    box = tuple(r["b"]) if r.get("b") else None
    if like is not None:
        score = (0.50 + 0.28 * c) if len(p.number) > 1 else (0.36 + 0.22 * c)
        return jersey.Evidence("picture", round(score, 4), f"“{p.number}” on the jersey{source} under a face "
                               f"{like:.2f} like hers — #{p.number} that season", box)
    score = (0.34 + 0.24 * c) if len(p.number) > 1 else (0.20 + 0.18 * c)
    return jersey.Evidence("picture", round(score, 4), f"“{p.number}” on a jersey{source} — #{p.number} that season", box)


def match(path: str, found: list[dict], readings: list[dict], season: list[Player], refs: References,
          named: Iterable[str] = ()) -> list[tuple[Player, jersey.Evidence]]:
    """The photo's faces and numbers, taken together, as the season's players.

    **Faces**: every (face, player) likeness, the likeliest pairs first, each face going to one player and each
    player to one face. Under SFace's line a face is offered only when the caption names her (then it's just where
    she is in the picture). A jersey under the face that reads another number halves it.

    **Numbers**: her number alone is Check at most; under a face that's something like her (`HINT`) it's the same
    body and worth much more; under a clear face that's nothing like her, when she's well known, it's the other
    team's and is left out."""
    named = set(named)
    out: list[tuple[Player, jersey.Evidence]] = []
    known = [p for p in season if refs.count(p.slug)]
    embs = [_unpack(f["e"]) for f in found]
    like = [[refs.likeness(e, p.slug, but=path) for p in known] for e in embs]
    worn = under_faces(found, readings)
    face_of: dict[str, int] = {}                       # who each face went to, by player
    taken: set[int] = set()
    for best, i, j in sorted(((like[i][j], i, j) for i in range(len(found)) for j in range(len(known))), reverse=True):
        if best < HINT:
            break
        p = known[j]
        if i in taken or p.slug in face_of:
            continue
        others = sorted(((like[i][k], known[k]) for k in range(len(known)) if k != j), key=lambda t: -t[0])
        second = others[0][0] if others else 0.0
        score = face_score(best, second)
        text = f"a face {best:.2f} like hers" + (f" (next: {others[0][1].known_as} {second:.2f})" if others else "")
        read = _number(worn[i]) if i in worn else ""
        hers = bool(read) and read == p.number
        if read and p.number and not _could_be(read, p.number) and float(worn[i].get("c", 0) or 0) >= 0.8:
            score = round(score * 0.5, 4)
            text += f" — but the jersey under it reads {read}"
        if p.slug in named:
            score = max(score, 0.3)                    # the caption says she's here, and this is the face most like her
        if score <= 0 and not hers:
            continue
        taken.add(i)
        face_of[p.slug] = i
        if score > 0:
            out.append((p, jersey.Evidence("face", score, text, tuple(found[i]["b"]))))
    col = {p.slug: j for j, p in enumerate(known)}
    under = {id(r): i for i, r in worn.items()}
    for p in season:
        if not p.number:
            continue
        best_e = None
        for r in readings:
            if _number(r) != p.number:
                continue
            i = under.get(id(r))
            l = like[i][col[p.slug]] if i is not None and p.slug in col else None
            if l is not None and l >= HINT and face_of.get(p.slug, i) == i:
                e = _number_evidence(r, p, like=l)
            elif l is not None and l < UNLIKE and found[i]["q"] >= 0.6 and (refs.learnt(p.slug) >= 3 or i in taken):
                continue                               # her number, on someone who clearly isn't her
            else:
                e = _number_evidence(r, p)
            if best_e is None or e.score > best_e.score:
                best_e = e
        if best_e is not None:
            out.append((p, best_e))
    return out


def identify(folder_: str, roster: Roster, *, inside: bool = True, use_faces: bool = True, use_numbers: bool = True,
             remember: bool = True,
             decided: Callable[[str, str], bool | None] = lambda _path, _slug: None,
             tell: Callable[..., None] = lambda what, value=None: None,
             stop: Callable[[], bool] = lambda: False) -> list[Sighting]:
    """Everyone on the roster found in the photos under `folder_`. `tell(what, value)` hears "note" (text), "range"
    (n), "step" (i) and "found" (a Sighting — the same photo and player may be told again as more is learnt).
    `remember`: start from the faces learnt in earlier runs and keep what this one learns (`Learnt`)."""
    from concurrent.futures import ThreadPoolExecutor
    photos = jersey.photos_under(folder_, inside)
    tell("note", f"Reading the captions and dates of {len(photos):,} photos…")
    tell("range", len(photos))
    info: dict[str, dict] = {}
    sightings: dict[tuple[str, str], Sighting] = {}

    def add(path: str, p: Player, e: jersey.Evidence) -> None:
        s = sightings.get((path, p.slug))
        if s is None:
            s = sightings[(path, p.slug)] = Sighting(path, p, info[path]["year"], [], info[path]["caption"],
                                                     decided(path, p.slug))
        s.evidence.append(e)
        tell("found", s)

    def first(path: str) -> tuple[str, str, int]:
        return path, jersey.caption_of(path), taken_year(path)

    with ThreadPoolExecutor(4, thread_name_prefix="players-caption") as pool:
        for i, (path, caption, year) in enumerate(pool.map(first, photos), 1):
            season = roster.season(year)
            named = named_in(caption, season)
            info[path] = {"caption": caption, "year": year, "season": season, "named": [p for p, _e in named],
                          "vouched": [p for p, e in named if e.score >= 0.9], "faces": [], "reads": []}
            for p, e in named:
                add(path, p, e)
            if i % 50 == 0:
                tell("step", i)
            if stop():
                return list(sightings.values())
    refs: References | None = None
    if use_faces and not stop():
        import faces
        try:
            if not faces.installed():
                faces.download(lambda text: tell("note", text), stop)
            ok = faces.installed() and faces.runtime_ok()
        except OSError as e:
            tell("note", str(e))
            ok = False
        if ok:
            refs = References()
            years = sorted({d["year"] for d in info.values()})
            wanted = {p.slug for y in years for p in roster.season(y)}
            shots: dict[str, tuple[int, Player]] = {}     # a player's roster photo from each season she played
            for y in roster.years():
                for p in roster.seasons[y]:
                    if p.slug in wanted and p.photo:
                        shots.setdefault(p.photo, (y, p))
            tell("note", f"Fetching the roster photos of {len(wanted)} players…")
            tell("range", len(shots))
            for i, (y, p) in enumerate(shots.values(), 1):
                shot = headshot(p, y, stop)
                found = faces_of(shot) if shot else []
                if found:
                    refs.add(p.slug, _unpack(max(found, key=lambda f: f["b"][2] * f["b"][3])["e"]), f"roster:{y}")
                tell("step", i)
                if stop():
                    return list(sightings.values())
            tell("note", f"Finding the faces in {len(photos):,} photos…")
            tell("range", len(photos))
            with ThreadPoolExecutor(2, thread_name_prefix="players-face") as pool:
                for i, (path, found) in enumerate(zip(photos, pool.map(lambda q: faces_of(q) if not stop() else [],
                                                                         photos)), 1):
                    info[path]["faces"] = found
                    tell("step", i)
            _flush()
            if stop():
                return list(sightings.values())
    if use_numbers and not stop():
        using = jersey.readers(lambda text: tell("note", text), stop)
        if using:
            tell("note", f"Reading the jersey numbers in {len(photos):,} photos…")
            tell("range", len(photos))
            with ThreadPoolExecutor(2, thread_name_prefix="players-number") as pool:
                for i, (path, read) in enumerate(zip(photos, pool.map(
                        lambda q: jersey.readings_of(q, using) if not stop() else [], photos)), 1):
                    info[path]["reads"] = [dict(r, src=label) for got, label in read for r in got]
                    tell("step", i)
            _flush()
            if stop():
                return list(sightings.values())
    if refs is not None:
        allowed = lambda path, slug: decided(path, slug) is not False     # noqa: E731 — a "No" un-teaches
        kept = 0
        if remember:
            for slug, emb, source, kind in Learnt.load():
                if allowed(source, slug):
                    kept += refs.add(slug, emb, source, kind)
        lessons = [(path, d["vouched"], d["faces"], d["reads"]) for path, d in info.items()]
        learnt = numbered(refs, lessons, allowed) + anchors(refs, lessons, allowed)
        refs.weed()
        learnt += more_anchors(refs, lessons, allowed)
        refs.weed()
        if SELF_TEACH:
            for _round in range(2):
                if not confident(refs, [(path, d["season"], d["faces"], d["reads"]) for path, d in info.items()], allowed):
                    break
                refs.weed()
        said = 0                                       # the faces the person has said Yes to teach it too
        for path, d in info.items():
            for p, e in match(path, d["faces"], d["reads"], d["season"], refs, {q.slug for q in d["named"]}):
                if e.kind == "face" and decided(path, p.slug) is True:
                    i = next((i for i, f in enumerate(d["faces"]) if tuple(f["b"]) == e.box), None)
                    if i is not None:
                        said += refs.add(p.slug, _unpack(d["faces"][i]["e"]), path, "person")
        if remember:
            Learnt.save(refs)
        total = sum(refs.learnt(slug) for slug in refs.faces)
        tell("note", f"{total:,} faces known from captions, jerseys and your answers"
                     + (f" ({kept:,} from earlier albums)" if kept else "") + "; matching…")
    for path, d in info.items():
        if stop():
            break
        if refs is not None:
            got = match(path, d["faces"], d["reads"], d["season"], refs, {q.slug for q in d["named"]})
        else:
            got = from_numbers(d["reads"], d["season"])
        for p, e in got:
            add(path, p, e)
    return list(sightings.values())


class Results:
    """What was found in a folder last time, kept **on the Mac** (Application Support/…/Players/results) — the
    window opens on it instead of empty. The person's answers aren't in it: they're read from `jersey.Decisions`
    as it's opened, so an answer given since counts — and whether a player is tagged is read from the tags."""

    VERSION = 1

    @staticmethod
    def path(folder_: str) -> Path:
        import hashlib
        key = hashlib.sha1(os.path.abspath(folder_).encode("utf-8")).hexdigest()[:20]
        return folder() / "results" / f"{key}.json"

    @staticmethod
    def save(folder_: str, sightings: Iterable[Sighting]) -> bool:
        base = os.path.abspath(folder_)
        captions: dict[str, str] = {}
        rows = []
        for s in sightings:
            if not s.band and s.decision is None:
                continue
            rel = os.path.relpath(s.path, base)
            if s.caption:
                captions[rel] = s.caption
            rows.append([rel, s.player.slug, s.year,
                         [[e.kind, e.score, e.text, list(e.box) if e.box else None] for e in s.evidence]])
        doc = {"version": Results.VERSION, "folder": base, "when": datetime.now().isoformat(timespec="seconds"),
               "captions": captions, "found": rows}
        dest = Results.path(folder_)
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            part = dest.with_suffix(".part")
            part.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            os.replace(part, dest)
            return True
        except OSError:
            return False

    @staticmethod
    def load(folder_: str, roster: Roster, decided: Callable[[str, str], bool | None] = lambda _p, _s: None
             ) -> tuple[list[Sighting], str] | None:
        """(findings, when they were found) — None when there's nothing kept for this folder."""
        try:
            doc = json.loads(Results.path(folder_).read_text(encoding="utf-8"))
            if doc.get("version") != Results.VERSION or doc.get("folder") != os.path.abspath(folder_):
                return None
            base, captions = doc["folder"], doc.get("captions") or {}
            out = []
            for rel, slug, year, evidence in doc["found"]:
                p = next((q for q in roster.season(int(year)) if q.slug == slug), None) or roster.by_slug(slug)
                if p is None:
                    continue
                path = os.path.join(base, rel)
                out.append(Sighting(path, p, int(year),
                                    [jersey.Evidence(k, float(sc), str(t), tuple(b) if b else None)
                                     for k, sc, t, b in evidence], captions.get(rel, ""), decided(path, slug)))
            return out, str(doc.get("when") or "")
        except (OSError, ValueError, KeyError, TypeError):
            return None

    @staticmethod
    def forget(folder_: str) -> None:
        Results.path(folder_).unlink(missing_ok=True)


def _flush() -> None:
    try:
        import facts_store
        facts_store.default().flush()
    except Exception:  # noqa: BLE001
        pass


def write_report(sightings: list[Sighting], dest: str, style: str = "first") -> None:
    rows = sorted(sightings, key=lambda s: (s.player.name, -s.score, s.path))
    with open(dest, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Player", "Number", "Season", "File", "Folder", "Confidence", "Band", "Reviewed", "Tag", "Why"])
        for s in rows:
            w.writerow([s.player.name, s.player.number, s.year, os.path.basename(s.path), os.path.dirname(s.path),
                        f"{s.score:.0%}", s.band.title(), {True: "Yes", False: "No", None: ""}[s.decision],
                        s.player.tag(style) if s.tagged else "", s.why()])
