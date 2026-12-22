"""Find iOS Errors (Dec 22) — photos that are only iOS's stand-in: a small copy of the picture with a black band
across the bottom saying "iOS cannot supply the full resolution image" (what an app gets from the Photos library when
the original is in iCloud and couldn't be had). Found in a folder (and the folders inside it) and moved into an
"iOS Errors" folder — moved, never deleted; Undo puts them back.

**Found in two steps, the words deciding.**
1. `band(im)`: a band of black rows right against the bottom (or top) edge, 3–30 % of the height, with one to three
   lines of white text centred in it and plain black round them — and a picture above it that isn't black. Cheap:
   the picture is looked at at most 640 px on its long side.
2. `says_ios(text)`: the band's lines read (PaddleOCR — jersey.PictureReader — line by line, white on black and
   black on white; else Apple's reader on the band) and compared with the words, letters only, forgiving a reader's
   slips. A band whose words are something else (a film's subtitle, a caption) is left alone.
A photo with the band but nothing to read it with is listed unticked as "Check" — the person looks.
"""
from __future__ import annotations

import difflib
import os
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable

import rename_tools
import spare_folders

FOLDER = "iOS Errors"
WORDS = "ioscannotsupplythefullresolutionimage"
PIECES = ("cannotsupply", "supplythe", "fullresolution", "resolutionimage", "cannotsupplythefull")
PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".tif", ".tiff", ".avif", ".gif", ".bmp"}
LOOK_SIDE = 640                 # the band is looked for on a copy this size
DARK, BRIGHT = 48, 170          # grey levels: black, and the text's white
BAND_MIN, BAND_MAX = 0.03, 0.30  # of the height
WORKERS = 4


@dataclass
class Band:
    side: str                                     # "bottom" or "top"
    box: tuple[float, float, float, float]        # the band, fractions of the picture (x0, y0, x1, y1)
    lines: list[tuple[float, float, float, float]]   # each line of text, fractions of the picture


@dataclass
class Found:
    path: str
    verdict: str                                  # "sure" (the words read), "check" (the band, words unread)
    words: str = ""                               # what was read
    band: Band | None = None


@dataclass
class Scan:
    found: list[Found] = field(default_factory=list)
    looked: int = 0
    other_words: int = 0                          # bands with something else written in them (subtitles…)
    unreadable: int = 0                           # files that couldn't be opened
    reader: str = ""                              # what read the words, "" when nothing could


def letters(text: str) -> str:
    return re.sub(r"[^a-z]", "", (text or "").lower())


def says_ios(text: str) -> bool:
    """Whether what was read is iOS's sentence — its letters, forgiving a reader's slips (a dropped or misread letter,
    "i0S", one line of the two)."""
    t = letters(text)
    if len(t) < 8:
        return False
    if any(p in t for p in PIECES):
        return True
    m = difflib.SequenceMatcher(None, t, WORDS)
    best = max((b.size for b in m.get_matching_blocks()), default=0)
    return m.ratio() >= 0.72 or (best >= 10 and m.ratio() >= 0.55)


def _open(path: str):
    """The picture as it is shown (EXIF turned), small — None when it can't be opened."""
    from PIL import Image, ImageOps
    try:
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except ImportError:
            pass
        with Image.open(path) as im:
            try:
                im.draft("RGB", (LOOK_SIDE * 2, LOOK_SIDE * 2))
            except Exception:  # noqa: BLE001 — only JPEGs have a draft mode
                pass
            if getattr(im, "n_frames", 1) > 1:
                im.seek(0)
            im = ImageOps.exif_transpose(im)
            im = im.convert("RGB")
            im.thumbnail((LOOK_SIDE, LOOK_SIDE))
            return im
    except Exception:  # noqa: BLE001 — a damaged or strange file is simply not one
        return None


def band(im) -> Band | None:
    """The black band with white words against the bottom or top edge, or None."""
    import numpy as np
    g = np.asarray(im.convert("L"), np.int16)
    h, w = g.shape
    if h < 40 or w < 40:
        return None
    dark = (g < DARK).mean(1)
    bright = (g > BRIGHT).mean(1)
    mid = 1.0 - dark - bright
    for side in ("bottom", "top"):
        edge = g[-2:] if side == "bottom" else g[:2]
        black = int(np.median(edge))
        if black > 30:
            continue
        # iOS draws the band in true black: a row of it is black *at the band's own level*, not merely dark — so a
        # night photo above it isn't taken for more band
        deep = (g <= black + 5).mean(1)
        rows = range(h - 1, -1, -1) if side == "bottom" else range(h)
        run = []
        for y in rows:
            # a row of the band: nearly all black, the rest the text's white and its soft edges
            # (small pictures: the words are mostly their soft edges — a third of a row can be grey, Dec 22's
            #  180 × 320 stand-in; the true-black test keeps a dark photo out all the same)
            if dark[y] >= 0.5 and mid[y] <= 0.4 and deep[y] >= 0.45:
                run.append(y)
            else:
                break
        if not run:
            continue
        y0, y1 = min(run), max(run) + 1
        tall = (y1 - y0) / h
        if not BAND_MIN <= tall <= BAND_MAX:
            continue
        # the picture beyond it isn't the band's black (past a row or two blended by resizing)
        beyond = [y for y in (range(y0 - 1, y0 - 4, -1) if side == "bottom" else range(y1, y1 + 3)) if 0 <= y < h]
        if beyond and not any(dark[y] < 0.55 or deep[y] < 0.3 for y in beyond):
            continue
        part = g[y0:y1]
        lit = part > BRIGHT
        per_row = lit.mean(1)
        # a row of words is lit like the band's busiest rows, not a speck of JPEG ringing at its edge
        text_rows = per_row >= max(0.004, 0.25 * float(per_row.max()))
        if text_rows.sum() < 3:
            continue                                    # (a plain black bar: no words)
        # the band's edges stay black: words sit inside it, with a margin
        if text_rows[0] or text_rows[-1]:
            continue
        cols = np.nonzero(lit.any(0))[0]
        cx0, cx1 = cols.min() / w, (cols.max() + 1) / w
        if not (0.25 <= cx1 - cx0 <= 0.98) or abs((cx0 + cx1) / 2 - 0.5) > 0.12:
            continue                                    # the words are centred and fill a good part of the width
        lines, start = [], None
        for i, on in enumerate(list(text_rows) + [False]):
            if on and start is None:
                start = i
            elif not on and start is not None:
                if i - start >= 2:
                    seg = lit[start:i]
                    c = np.nonzero(seg.any(0))[0]
                    lines.append((c.min() / w, (y0 + start) / h, (c.max() + 1) / w, (y0 + i) / h))
                start = None
        merged = []                                     # (a letter's tail can split a line: gaps under a sixth of a
        for ln in lines:                                #  line's height are the same line)
            if merged and ln[1] - merged[-1][3] < 0.15 * (merged[-1][3] - merged[-1][1]):
                a = merged[-1]
                merged[-1] = (min(a[0], ln[0]), a[1], max(a[2], ln[2]), ln[3])
            else:
                merged.append(ln)
        lines = merged
        if not 1 <= len(lines) <= 3:
            continue
        return Band(side, (0.0, y0 / h, 1.0, y1 / h), lines)
    return None


class Words:
    """What reads a band's words: PaddleOCR line by line, else Apple's reader on the band — the first that has
    anything to say. `read(path, band)` → the text, "" when nothing was read."""

    def __init__(self, note: Callable[[str], None] = lambda _t: None, stop=None) -> None:
        import jersey
        self.paddle = self.vision = None
        for which, reader, _label in jersey.readers(note, stop):
            if which == "ppocr":
                self.paddle = reader
            elif which == "vision":
                self.vision = reader
        self.name = " and ".join(n for n, r in (("PaddleOCR", self.paddle), ("Apple's text reader", self.vision)) if r)
        self.tmp = tempfile.mkdtemp(prefix="ios-errors-")

    def read(self, path: str, b: Band) -> str:
        from PIL import Image, ImageOps
        try:
            with Image.open(path) as full:
                full = ImageOps.exif_transpose(full).convert("RGB")
                W, H = full.size
                said = []
                if self.paddle is not None:
                    for (x0, y0, x1, y1) in b.lines:
                        lh = (y1 - y0) * H
                        crop = full.crop((max(0, int(x0 * W - lh)), max(0, int(y0 * H - lh * 0.35)),
                                          min(W, int(x1 * W + lh)), min(H, int(y1 * H + lh * 0.35))))
                        best = ""
                        for im in (crop, ImageOps.invert(crop)):
                            text, _conf = self.paddle._read(im)
                            if len(letters(text)) > len(letters(best)):
                                best = text
                        said.append(best)
                    if says_ios(" ".join(said)):
                        return " ".join(said)
                if self.vision is not None:
                    bx = b.box
                    crop = full.crop((0, int(bx[1] * H), W, int(bx[3] * H)))
                    spot = os.path.join(self.tmp, f"band-{os.getpid()}-{abs(hash(path))}.png")
                    crop.save(spot)
                    try:
                        items = self.vision.read(spot)
                    finally:
                        try:
                            os.remove(spot)
                        except OSError:
                            pass
                    text = " ".join(str(i.get("t") or "") for i in items)
                    if letters(text):
                        said.append(text)
                return " ".join(s for s in said if s)
        except Exception:  # noqa: BLE001 — unread: the person looks
            return ""

    def close(self) -> None:
        if self.vision is not None:
            try:
                self.vision.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            os.rmdir(self.tmp)
        except OSError:
            pass


def photos_in(folder: str, inside: bool = True) -> list[str]:
    out = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != FOLDER) if inside else []
        for f in sorted(files):
            if not f.startswith(".") and os.path.splitext(f)[1].lower() in PHOTO_EXTS:
                out.append(os.path.join(root, f))
    return out


def look(path: str) -> Band | None:
    im = _open(path)
    return band(im) if im is not None else None


def scan(folder: str, inside: bool = True, words: Words | None = None,
         progress: Callable[[int, int, int], None] = lambda done, total, found: None,
         stop: Callable[[], bool] = lambda: False, on_found: Callable[[Found], None] = lambda f: None) -> Scan:
    """Every photo under `folder` looked at for the band; the ones with it read (`words`)."""
    paths = photos_in(folder, inside)
    out = Scan(reader=words.name if words else "")
    done = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        for start in range(0, len(paths), 64):
            if stop():
                break
            batch = paths[start:start + 64]
            for path, b in zip(batch, pool.map(look, batch)):
                done += 1
                out.looked += 1
                if b is None:
                    continue
                text = words.read(path, b) if words is not None else ""
                if text and says_ios(text):
                    f = Found(path, "sure", text, b)
                elif letters(text):
                    out.other_words += 1
                    continue
                else:
                    f = Found(path, "check", "", b)
                out.found.append(f)
                on_found(f)
            progress(done, len(paths), len(out.found))
    return out


def destination(path: str, into: str, taken: set[str]) -> str:
    """`into`/<name>, or "<name> 2" when that's taken — never onto another file."""
    stem, ext = os.path.splitext(os.path.basename(path))
    n = 1
    while True:
        target = os.path.join(into, f"{stem}{ext}" if n == 1 else f"{stem} {n}{ext}")
        if not os.path.lexists(target) and rename_tools._key(target) not in taken:
            taken.add(rename_tools._key(target))
            return target
        n += 1


@dataclass
class Moved:
    done: list[tuple[str, str]]                   # (where it was, where it is)
    failed: list[tuple[str, str]]                 # (path, why)
    folders: list[str]                            # "iOS Errors" folders made for this


def set_aside(paths: list[str], folder: str, each: bool = False, tags=None) -> Moved:
    """Moves them into "iOS Errors" — one in `folder`, or (`each`) one beside each photo. Tags and labels follow
    (`rename_tools.apply`), and the iPhone hears of the moves."""
    plan, failed, made, taken = [], [], [], set()
    for p in paths:
        p = os.path.abspath(p)
        if not os.path.isfile(p):
            failed.append((p, "it isn't there any more"))
            continue
        into = os.path.join(os.path.dirname(p) if each else folder, FOLDER)
        if not os.path.isdir(into):
            if os.path.lexists(into):
                failed.append((p, f"“{FOLDER}” there is a file, not a folder"))
                continue
            try:
                spare_folders.make_dir(into)
                made.append(into)
            except OSError as e:
                failed.append((p, e.strerror or str(e)))
                continue
        target = destination(p, into, taken)
        plan.append(rename_tools.Rename(p, target, False, target))
    result = rename_tools.apply(plan, tags) if plan else rename_tools.Result([], [], [])
    failed += [(r.old, why) for r, why in result.failed]
    return Moved([(r.old, r.new) for r in result.done], failed, made)


def put_back(moved: Moved, tags=None) -> Moved:
    """Undo of `set_aside`: each back where it was (left where it is if its old name has been taken since), and
    the folders made for the move removed again when they're empty."""
    plan, failed = [], []
    for old, new in moved.done:
        if not os.path.isfile(new):
            failed.append((new, "it isn't there any more"))
        elif os.path.lexists(old):
            failed.append((new, f"“{os.path.basename(old)}” is taken again"))
        else:
            plan.append(rename_tools.Rename(new, old, False, old))
    result = rename_tools.apply(plan, tags) if plan else rename_tools.Result([], [], [])
    failed += [(r.old, why) for r, why in result.failed]
    for f in moved.folders:
        try:
            if os.listdir(f) == [".DS_Store"]:
                os.remove(os.path.join(f, ".DS_Store"))
            os.rmdir(f)
        except OSError:
            pass
    return Moved([(r.old, r.new) for r in result.done], failed, [])
