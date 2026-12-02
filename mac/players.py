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
* **her face** — each face in the photo against each player's reference faces (`References`): the roster photo,
  plus faces from this album whose caption names one player and shows one face (the album teaches itself what
  each player looks like in play — hair up, mid-jump — which a posed roster photo doesn't). SFace's likeness,
  0–1: its makers' "same person" line is 0.363; `face_score` wants more than that for Likely and a clear lead
  over the next player;
* **her number read on a jersey** (`jersey.PictureReader` / Apple's reader) — worth less than in Find Jersey
  Number, because the other team wears numbers too: alone it's only ever Check (the person decides), with a face
  that's like her it's Likely or Sure.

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
ANCHORS = 30                 # reference faces kept per player from the album itself
FACE_STEPS = ((0.30, 0.16), (SAME, 0.42), (0.45, 0.74), (0.55, 0.92), (0.70, 0.95))    # likeness → confidence
LEAD = 0.04                  # how much more like her than like the next player a face must be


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
    m = re.search(r"(?<!\d)(20\d\d)[-_.](\d\d)[-_.](\d\d)(?!\d)", os.path.basename(path))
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
        elif p.number and jersey.says_number(caption, p.number) and "nebraska" in low:
            out.append((p, jersey.Evidence("caption", 0.62, f"“{jersey.says_number(caption, p.number)}” — #{p.number} "
                                                            f"that season")))
    return out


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


def headshot(p: Player, stop: Callable[[], bool] | None = None) -> str:
    """The player's roster photo, fetched to the Mac the first time ("" when it can't be had)."""
    import nebraska_volleyball as nv
    import net_fetch
    if not p.photo:
        return ""
    dest = folder() / "headshots" / f"{p.slug}.jpg"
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
    """What each player looks like: her roster photo's face, and faces from the album that a caption vouches for."""

    def __init__(self) -> None:
        self.faces: dict[str, list] = {}           # slug → unit vectors
        self.sources: dict[str, list[str]] = {}    # slug → where each came from ("roster", a photo's path)
        self.lock = threading.Lock()

    def add(self, slug: str, emb, source: str) -> None:
        with self.lock:
            have = self.faces.setdefault(slug, [])
            if source != "roster" and sum(1 for s in self.sources.get(slug, []) if s != "roster") >= ANCHORS:
                return
            have.append(emb)
            self.sources.setdefault(slug, []).append(source)

    def count(self, slug: str) -> int:
        return len(self.faces.get(slug, []))

    def likeness(self, emb, slug: str, but: str = "") -> float:
        """How like the player a face is: the mean of its three best likenesses to her reference faces (leaving
        out any that came from the photo `but` — a face isn't evidence for itself)."""
        import numpy as np
        refs = [r for r, s in zip(self.faces.get(slug, []), self.sources.get(slug, [])) if not but or s != but]
        if not refs:
            return 0.0
        sims = np.sort(np.stack(refs) @ emb)[::-1]
        return float(sims[:3].mean())


def face_score(best: float, second: float) -> float:
    """A likeness (and the next player's) as a confidence: nothing under 0.30, Check around SFace's line, Likely
    from about 0.42, Sure from about 0.50 — less when another player is nearly as like."""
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


def anchors(refs: References, photos: Iterable[tuple[str, list[Player], list[dict]]]) -> int:
    """Teaches `refs` from the album: a photo whose caption names one player and that shows one face (or one far
    larger than the rest) gives that face to her. Returns how many were learnt."""
    learnt = 0
    for path, named, found in photos:
        if len(named) != 1 or not found:
            continue
        ranked = sorted(found, key=lambda f: -(f["b"][2] * f["b"][3]))
        main = ranked[0]
        if len(ranked) > 1 and ranked[1]["b"][2] * ranked[1]["b"][3] > 0.35 * main["b"][2] * main["b"][3]:
            continue                                   # two faces of a size: the caption doesn't say which is hers
        if main["q"] < 0.35:
            continue
        refs.add(named[0].slug, _unpack(main["e"]), path)
        learnt += 1
    return learnt


def more_anchors(refs: References, photos: Iterable[tuple[str, list[Player], list[dict]]]) -> int:
    """A second lesson, once `refs` knows something: in a photo whose caption names players, the face most like
    each of them — and more like her than like the others named — is hers, when it's clearly a likeness (0.40).
    The caption narrows it to a few people, so this is much safer than matching against a whole roster."""
    learnt = 0
    for path, named, found in photos:
        if not named or not found or (len(named) == 1 and path in refs.sources.get(named[0].slug, [])):
            continue
        embs = [(_unpack(f["e"]), f) for f in found if f["q"] >= 0.35]
        for p in named:
            if not refs.count(p.slug) or path in refs.sources.get(p.slug, []):
                continue
            scored = sorted(((refs.likeness(e, p.slug, but=path), i) for i, (e, _f) in enumerate(embs)), reverse=True)
            if not scored or scored[0][0] < 0.40:
                continue
            e = embs[scored[0][1]][0]
            if any(refs.likeness(e, q.slug, but=path) >= scored[0][0] for q in named if q.slug != p.slug):
                continue
            refs.add(p.slug, e, path)
            learnt += 1
    return learnt


def from_faces(path: str, found: list[dict], season: list[Player], refs: References,
               named: Iterable[str] = ()) -> list[tuple[Player, jersey.Evidence]]:
    """Each face in the photo given to the season's player it's most like, when it's like her enough. Players the
    caption already names get their face's place (for the box) but no more confidence than the face earns."""
    out: list[tuple[Player, jersey.Evidence]] = []
    taken: dict[str, float] = {}
    for f in found:
        emb = _unpack(f["e"])
        sims = sorted(((refs.likeness(emb, p.slug, but=path), p) for p in season if refs.count(p.slug)),
                      key=lambda t: -t[0])
        if not sims:
            continue
        best, p = sims[0]
        second = sims[1][0] if len(sims) > 1 else 0.0
        score = face_score(best, second)
        if p.slug in set(named) and best >= 0.25:
            score = max(score, 0.3)                    # the caption says she's here, and this is the face most like her
        if score <= 0 or taken.get(p.slug, 0) >= score:
            continue
        taken[p.slug] = score
        out = [(q, e) for q, e in out if q.slug != p.slug]
        out.append((p, jersey.Evidence("face", score, f"a face {best:.2f} like hers"
                                       + (f" (next: {sims[1][1].known_as} {second:.2f})" if len(sims) > 1 else ""),
                                       tuple(f["b"]))))
    return out


def from_numbers(readings: list[dict], season: list[Player], source: str = "") -> list[tuple[Player, jersey.Evidence]]:
    """Numbers read on jerseys, as the season's players who wear them. Worth less than a number looked for on
    purpose: the other team wears numbers too, and a lone digit may be half of another number."""
    out: list[tuple[Player, jersey.Evidence]] = []
    for p in season:
        if not p.number:
            continue
        best = None
        for r in readings:
            bare = re.sub(r"[\s.,:;'\"#]", "", str(r.get("t", "")))
            if bare != p.number:
                continue
            c = float(r.get("c", 0) or 0)
            score = (0.34 + 0.24 * c) if len(p.number) > 1 else (0.20 + 0.18 * c)
            if best is None or score > best.score:
                best = jersey.Evidence("picture", round(score, 4), f"“{bare}” on a jersey{source} — #{p.number} that "
                                       f"season", tuple(r["b"]) if r.get("b") else None)
        if best is not None:
            out.append((p, best))
    return out


def identify(folder_: str, roster: Roster, *, inside: bool = True, use_faces: bool = True, use_numbers: bool = True,
             decided: Callable[[str, str], bool | None] = lambda _path, _slug: None,
             tell: Callable[..., None] = lambda what, value=None: None,
             stop: Callable[[], bool] = lambda: False) -> list[Sighting]:
    """Everyone on the roster found in the photos under `folder_`. `tell(what, value)` hears "note" (text), "range"
    (n), "step" (i) and "found" (a Sighting — the same photo and player may be told again as more is learnt)."""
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

    def first(path: str) -> tuple[str, str, int]:
        return path, jersey.caption_of(path), taken_year(path)

    with ThreadPoolExecutor(4, thread_name_prefix="players-caption") as pool:
        for i, (path, caption, year) in enumerate(pool.map(first, photos), 1):
            season = roster.season(year)
            named = named_in(caption, season)
            info[path] = {"caption": caption, "year": year, "season": season, "named": [p for p, _e in named], "faces": []}
            for p, e in named:
                add(path, p, e)
                tell("found", sightings[(path, p.slug)])
            if i % 50 == 0:
                tell("step", i)
            if stop():
                return list(sightings.values())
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
            wanted = {p.slug: p for d in info.values() for p in d["season"]}
            tell("note", f"Fetching the roster photos of {len(wanted)} players…")
            tell("range", len(wanted))
            for i, p in enumerate(wanted.values(), 1):
                shot = headshot(p, stop)
                found = faces_of(shot) if shot else []
                if found:
                    refs.add(p.slug, _unpack(max(found, key=lambda f: f["b"][2] * f["b"][3])["e"]), "roster")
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
            lessons = [(path, d["named"], d["faces"]) for path, d in info.items()]
            learnt = anchors(refs, lessons) + more_anchors(refs, lessons)
            tell("note", f"Learnt {learnt:,} faces from captioned photos; matching…")
            for path, d in info.items():
                for p, e in from_faces(path, d["faces"], d["season"], refs, {q.slug for q in d["named"]}):
                    add(path, p, e)
                    tell("found", sightings[(path, p.slug)])
    if use_numbers and not stop():
        using = jersey.readers(lambda text: tell("note", text), stop)
        if using:
            tell("note", f"Reading the jersey numbers in {len(photos):,} photos…")
            tell("range", len(photos))
            with ThreadPoolExecutor(2, thread_name_prefix="players-number") as pool:
                for i, (path, read) in enumerate(zip(photos, pool.map(
                        lambda q: jersey.readings_of(q, using) if not stop() else [], photos)), 1):
                    for got, label in read:
                        for p, e in from_numbers(got, info[path]["season"], label):
                            add(path, p, e)
                            tell("found", sightings[(path, p.slug)])
                    tell("step", i)
            _flush()
    return list(sightings.values())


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
