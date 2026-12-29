"""Street names for the search — which street, neighbourhood, landmark and postcode a photo or video was taken at
(no Qt here; the window is `streets_window.py`, the search's side `photo_browser.Query`).

**A layer above `places.py`.** That index keeps each file's ~1 km *bin* and each bin's town ("Paris, France") — the
iPhone's, shared. A town is too coarse for a street, so this keeps, on the Mac only:

- each file's **spot**: its GPS to three decimals ("48.861|2.336" — about 110 m north–south, less east–west), keyed
  exactly as `places` keys files ("<path inside the drive>|<modified>|<size>"), "" for no location;
- each spot's **names**, asked once: the street, the neighbourhood, the landmarks it is at ("Jardin des Tuileries",
  a lake, a sea), the postcode, and the place's own name when it has one that isn't an address.

Both in `~/Library/Application Support/Photo Browser for Mac/streets.json`. Never on the drive: it is a list of
where photos were taken, to the street.

**Where the names come from.** Apple's geocoder (CLGeocoder, through `geocode_helper.swift` run with `streets`) —
there is no street table small enough to ship, and Apple's is the one the place names already use. **Only a spot's
coordinates go to it, rounded to those three decimals — never a photo, a name or a date** — and only when the person
runs Read Street Names (`scan(…, naming=True)`); a search never asks it anything. One request every 1.2 s (the
helper's own pace), the most-photographed spots first, kept as they come, so Stop loses nothing and the next run goes
on where this one stopped. A refusal (throttled, offline) is waited out and tried again a few times, then the run
ends and says so. **House numbers are not kept**: a spot is a hundred metres across, and a number would claim more
than is known.

**Reading locations needs no network at all** (`scan(…, naming=False)`): the GPS inside each file is read once —
which also fills `places`' index, so a plain word then finds photos by town — and files `places` already knows to
have no location aren't opened again.

**What a search can ask** (`Spot`): `street:` its street, `area:` its neighbourhood, `landmark:` its landmarks and
name, `zip:` its postcode; `place:` and plain words match all of it (`text`). A search reads a file's GPS when it
must (`spot_now`, for `street:` and its kin) but only ever looks names up.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import app_identity
import geo_names
import places

FILE_NAME = "streets.json"
DECIMALS = 3                        # a spot: about 110 m × 110 m·cos(latitude)
PACE = 1.25                         # seconds a name takes (the helper's 1.2 s between requests, and the answer)
TRIES = 3                           # a refused spot is asked for again this many times…
WAIT = 20.0                         # …this long apart, before the run gives up for now
KEEP_EVERY = 25                     # names between saves


def spot_of(lat: float, lng: float) -> str:
    """A point as its spot ("48.861|2.336"); "" for no — or a meaningless — place."""
    if places.bin_of(lat, lng) == "":
        return ""
    return f"{lat:.{DECIMALS}f}|{lng:.{DECIMALS}f}"


def centre(spot: str) -> tuple[float, float] | None:
    try:
        lat, _, lng = spot.partition("|")
        lat, lng = float(lat), float(lng)
    except ValueError:
        return None
    return (lat, lng) if places.bin_of(lat, lng) else None


@dataclass(frozen=True)
class Spot:
    """What a spot is called. Every part may be empty (the middle of a desert has a spot and no names)."""
    street: str = ""
    area: str = ""                  # the neighbourhood
    sights: tuple[str, ...] = ()    # landmarks, parks, waters it is at
    postcode: str = ""
    name: str = ""                  # the place's own name, when it isn't just the address

    @classmethod
    def read(cls, row) -> "Spot":
        row = list(row) + [""] * 5
        sights = tuple(s.strip() for s in str(row[2]).split(";") if s.strip())
        return cls(str(row[0]), str(row[1]), sights, str(row[3]), str(row[4]))

    def row(self) -> list[str]:
        return [self.street, self.area, "; ".join(self.sights), self.postcode, self.name]

    def landmarks(self) -> tuple[str, ...]:
        return self.sights + ((self.name,) if self.name and self.name not in self.sights else ())

    def line(self) -> str:
        """"Rue de Rivoli · Louvre" — for the viewer's Info and the like."""
        seen: list[str] = []
        for part in (self.street, *self.landmarks(), self.area):
            if part and part not in seen:
                seen.append(part)
        return " · ".join(seen[:3])

    def text(self) -> str:
        """Everything a search may match, folded."""
        return geo_names.fold(", ".join(x for x in (self.street, self.area, *self.landmarks(), self.postcode) if x))

    def empty(self) -> bool:
        return not (self.street or self.area or self.sights or self.postcode or self.name)


@dataclass
class Report:
    """What a `scan` came to."""
    files: int = 0                  # photos and videos looked at
    read: int = 0                   # …whose location was read from the file just now
    located: int = 0                # …that have a location
    spots: int = 0                  # the different spots they were taken at
    named: int = 0                  # spots named in this run
    left: int = 0                   # spots still without names
    stopped: bool = False
    problem: str = ""               # why naming ended early, when it did


class Streets:
    def __init__(self, own: Path | None = None, lookup: "places.Places | None" = None,
                 geocode: Callable[..., dict] | None = None) -> None:
        self.own_path = own or (app_identity.support() / FILE_NAME)
        self.lookup = lookup                              # (None: `places.shared()`, asked for when first needed)
        self.geocode = geocode or geocode_spots
        self._lock = threading.Lock()
        self._dirty = False
        self._texts: dict[str, str] = {}
        self.file_spots: dict[str, str] = {}
        self.names: dict[str, Spot] = {}
        try:
            data = json.loads(self.own_path.read_text(encoding="utf-8"))
            self.file_spots = {str(k): str(v) for k, v in (data.get("fileSpots") or {}).items()}
            self.names = {str(k): Spot.read(v) for k, v in (data.get("spots") or {}).items()}
        except (OSError, ValueError, AttributeError, TypeError):
            pass

    def _places(self) -> "places.Places":
        if self.lookup is None:
            self.lookup = places.shared()
        return self.lookup

    # -- lookups (no disk)
    def any_named(self) -> bool:
        return any(not s.empty() for s in self.names.values())

    def spot(self, path: str, mtime: int, size: int) -> str | None:
        """The file's spot: "" = no location, None = never read."""
        return self.file_spots.get(self._places().key(path, mtime, size))

    def named(self, spot: str) -> Spot | None:
        """The spot's names — None while it hasn't been asked for."""
        return self.names.get(spot) if spot else None

    def at(self, lat: float, lng: float) -> Spot | None:
        return self.named(spot_of(lat, lng))

    def text(self, spot: str) -> str:
        if not spot:
            return ""
        hit = self._texts.get(spot)
        if hit is None:
            found = self.names.get(spot)
            hit = found.text() if found is not None else ""
            if found is not None:
                self._texts[spot] = hit
        return hit

    def known_texts(self) -> set[str]:
        """Every named spot's search text — what a plain word is checked against before any file is."""
        with self._lock:
            spots = list(self.names)
        return {t for t in (self.text(s) for s in spots) if t}

    def counts(self) -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
        """(streets, landmarks) with how many files were taken at each, most first — for suggestions."""
        with self._lock:
            per_spot: dict[str, int] = {}
            for spot in self.file_spots.values():
                if spot:
                    per_spot[spot] = per_spot.get(spot, 0) + 1
            names = dict(self.names)
        streets: dict[str, int] = {}
        sights: dict[str, int] = {}
        for spot, n in per_spot.items():
            found = names.get(spot)
            if found is None:
                continue
            if found.street:
                streets[found.street] = streets.get(found.street, 0) + n
            for sight in found.landmarks():
                sights[sight] = sights.get(sight, 0) + n
        order = lambda d: sorted(d.items(), key=lambda kv: (-kv[1], kv[0].casefold()))     # noqa: E731
        return order(streets), order(sights)

    # -- one file, now (a search's thread)
    def spot_now(self, path: str, mtime: int, size: int) -> str:
        """The file's spot, reading its GPS if that was never done. A file `places` knows to have no location
        isn't opened. Kept for next time — `save()` when the run is over."""
        lookup = self._places()
        key = lookup.key(path, mtime, size)
        hit = self.file_spots.get(key)
        if hit is not None:
            return hit
        spot = ""
        if lookup.bin_now(path, mtime, size):
            try:
                place = lookup.read_gps(path)
            except Exception:  # noqa: BLE001 — a damaged file has no place
                place = None
            spot = spot_of(*place) if place else ""
        with self._lock:
            self.file_spots[key] = spot
            self._dirty = True
        return spot

    # -- a folder (a worker thread)
    def scan(self, folder: str, naming: bool = True, progress: Callable[[str, float | None], None] | None = None,
             stop: threading.Event | None = None) -> Report:
        """Reads where every photo and video under `folder` was taken (from the files — no network), then, with
        `naming`, asks for the names of the spots that have none yet. `progress(words, part done or None)`."""
        say = progress or (lambda _t, _f: None)
        halted = lambda: stop is not None and stop.is_set()                             # noqa: E731
        lookup = self._places()
        report = Report()
        found: list[tuple[str, int, int]] = []
        say("Looking for photos and videos…", None)
        for root, dirs, files in os.walk(folder):
            if halted():
                break
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            lookup.load_drive(root)
            for name in files:
                if name.startswith(".") or os.path.splitext(name)[1].lower() not in places.IMAGE_EXTS | places.VIDEO_EXTS:
                    continue
                path = os.path.join(root, name)
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                found.append((path, int(st.st_mtime), st.st_size))
            if len(found) % 400 < 20:
                say(f"Looking for photos and videos… {len(found):,}", None)
        report.files = len(found)
        todo = [f for f in found if self.spot(*f) is None]
        report.read = len(todo)
        if todo and not halted():
            done = 0
            with ThreadPoolExecutor(max_workers=8) as pool:
                for _spot in pool.map(lambda f: self.spot_now(*f), todo):
                    done += 1
                    if done % 40 == 0 or done == len(todo):
                        say(f"Reading where they were taken… {done:,} of {len(todo):,}", done / len(todo))
                    if halted():
                        pool.shutdown(wait=True, cancel_futures=True)
                        break
            lookup.save()
            self.save()
        per_spot: dict[str, int] = {}
        for f in found:
            spot = self.spot(*f)
            if spot:
                report.located += 1
                per_spot[spot] = per_spot.get(spot, 0) + 1
        report.spots = len(per_spot)
        unnamed = sorted((s for s in per_spot if s not in self.names), key=lambda s: (-per_spot[s], s))
        report.left = len(unnamed)
        if naming and unnamed and not halted():
            def named(spot: str, row: list[str]) -> None:
                with self._lock:
                    self.names[spot] = Spot.read(row)
                    self._texts.pop(spot, None)
                    self._dirty = True
                report.named += 1
                report.left -= 1
                if report.named % KEEP_EVERY == 0:
                    self.save()
                left = report.left * PACE
                wait = f"about {max(1, round(left / 60)):,} min left" if left >= 90 else f"about {max(1, round(left)):,} s left"
                say(f"Naming streets… {report.named:,} of {len(unnamed):,} — {wait}", report.named / len(unnamed))

            say(f"Naming streets… 0 of {len(unnamed):,}", 0.0)
            report.problem = self.geocode(unnamed, named, stop) or ""
            self.save()
        report.stopped = halted()
        return report

    def save(self) -> None:
        with self._lock:
            if not self._dirty:
                return
            data = json.dumps({"version": 1, "fileSpots": self.file_spots,
                               "spots": {k: v.row() for k, v in self.names.items()}}, ensure_ascii=False)
            self._dirty = False
        try:
            self.own_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.own_path.with_name(f".{self.own_path.name}.{os.getpid()}.tmp")
            tmp.write_text(data, encoding="utf-8")
            os.replace(tmp, self.own_path)                  # the Mac's own disk: a rename is safe here
        except OSError:
            pass

    def forget_names(self) -> int:
        """Drops every street name (Settings / the window's Forget): where files were taken stays read."""
        with self._lock:
            n = len(self.names)
            self.names.clear()
            self._texts.clear()
            self._dirty = bool(n) or self._dirty
        self.save()
        return n


def _wait(seconds: float, stop: threading.Event | None) -> bool:
    """Waits; False if stopped meanwhile."""
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if stop is not None and stop.is_set():
            return False
        time.sleep(0.1)
    return True


def geocode_spots(spots: list[str], named: Callable[[str, list[str]], None],
                  stop: threading.Event | None = None, wait: float = WAIT) -> str:
    """Asks the geocoder for each spot's names (`geocode_helper streets`: one coordinate a line in, one answer a
    line out), handing each to `named(spot, [street, area, sights, postcode, name])` as it comes — a spot with no
    names is handed five empty ones, so it isn't asked for again. Returns "" or why it ended early."""
    command = places.helper()
    if not command:
        return f"streets can't be named here — {places._helper_problem or 'the place namer is missing'}"
    try:
        proc = subprocess.Popen(command + ["streets"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, bufsize=1)
    except OSError as e:
        return f"streets can't be named here — {e}"
    problem = ""
    try:
        for spot in spots:
            if stop is not None and stop.is_set():
                break
            where = centre(spot)
            if where is None:
                named(spot, [""] * 5)
                continue
            line = ""
            for attempt in range(TRIES):
                try:
                    proc.stdin.write(f"{where[0]} {where[1]}\n")
                    proc.stdin.flush()
                    line = (proc.stdout.readline() or "").rstrip("\n")
                except (OSError, ValueError):
                    line = ""
                if not line.startswith("error") or attempt == TRIES - 1:
                    break
                if not _wait(wait, stop):              # throttled or offline: a pause, then the same spot again
                    break
            if line.startswith("ok\t") or line == "ok":
                parts = (line.split("\t")[1:] + [""] * 5)[:5]
                named(spot, [p.strip() for p in parts])
            elif line == "none":
                named(spot, [""] * 5)
            elif not line:
                if not (stop is not None and stop.is_set()):
                    problem = "the place namer stopped answering — what was named is kept; run it again to go on"
                break
            else:                                       # still an error after the waits
                why = line[len("error"):].strip() or "no answer"
                problem = (f"Apple's geocoder isn't answering just now ({why}) — what was named is kept; "
                           "run it again later to go on")
                break
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
    return problem


_shared: Streets | None = None
_shared_lock = threading.Lock()


def shared() -> Streets:
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = Streets()
        return _shared


def in_use() -> bool:
    """Whether anything was ever read — so a search that has nothing to do with streets never loads the file."""
    return _shared is not None or (app_identity.support() / FILE_NAME).is_file()
