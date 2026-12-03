"""Crop Out Screenshot Bars — where the picture inside a screenshot starts and ends (the window is
`smart_crop_window.py`; the cropping itself is `batch_crop.py`'s).

A screenshot of a photo has the photo in the middle and **black** around it: the bars above and below a photo in
the Photos viewer, or the phone's status bar and the "Reply to…" field round an Instagram story. `find(image)`
gives the picture's rectangle; the bars aren't pure, so it's found in two steps, rows first and then columns:

1. **The body** — rows that are mostly picture (at least `BODY` of the fullest rows' share of pixels that aren't
   black — a narrow picture on a wide screen fills no row half-way), in runs at least `RUN` of the height tall. That leaves out everything a bar holds: the clock and the battery (a few bright
   pixels a row), the home indicator (a third of the width), the outline of a text field (a whole row, two
   pixels tall). Every such run counts, from the first to the last — a photo with a black band across its
   middle isn't cut in two.
2. **Its edges** — from the body outward, row by row, for as long as a row holds *anything* (more than `CLEAN` of
   its pixels): the dark edge of the photo itself — a black chair along the bottom, a night sky — is the photo's,
   and is kept. It stops at the first `GAP` rows of nothing, which is the bar.

Rows, then columns within those rows, then once more each within the other: a picture with bars on all four
sides is measured against its own width and height, not the screen's.

**Which black is the bar's.** A bar is one flat black; a photo's dark corner isn't — it's near-black, with grain.
So the bar's own level is read off the screenshot (the commonest value among its dark pixels: 0 on an iPhone, a
little more in some apps), and a pixel counts as *held* — as picture — when it's brighter than `BLACK` **or**
more than `MARGIN` away from that level. A dim arena ceiling, a night sky that isn't pure black, stay with the
picture. (A photo that really is the bar's exact black at its edge can't be told from it.) A screenshot re-saved
as a JPEG rings a little beside anything bright: there, the lines at the picture's edge that hold nothing bright
and only a scatter of dim pixels (ringing follows what's bright beside it; a dark photo is dim right across) are
left off, up to a JPEG block's worth (`FRINGE`).

**Rounded corners** (a story's): a rounded corner is a quarter-circle of the bar's black — as deep along the
diagonal as 0.29 of its radius, and so wide a third and two thirds of the way in as a circle of that radius is. A corner that measures so is
rounded; one that's black with another shape is the photo being dark there, and says nothing; one that isn't
black at all means the picture is square. Two corners that agree on the radius (a third that measures otherwise
is a dark photo passing for round, and is outvoted), none that says square, and the rectangle is taken in by
that depth, so no black is left in the corners. (Only looked for when there are bars: a photo isn't
trimmed for its corners alone.)

**HDR and colour.** A crop is only a crop: the result is the same format with the same colour profile, colour
description and bit depth (a 10-bit HDR HEIC stays 10-bit — `batch_crop._render_deep`), and an iPhone HDR
photo's gain map is cropped with it. That last needs the Mac's own image library (`gainmap.py`'s helper); where
it can't be written back the photo is left alone unless the person says to crop it in standard range
(`hdr_of`, `can_keep_hdr`, `crop(keep_hdr=…)`). Measured on real iPhone HEICs: `docs/feature-notes.md` §6bo-3.

`find` also says how sure it is — `Found.note`, `Found.sure` — and the window shows every crop before anything is
written: a photo that is itself black at its edge (a night sky against the top bar) can't be told from the bar.
Black on one side only is left unticked for that reason: a screenshot's bars come in pairs. So is a crop that
would take off more than a bar holds (`_more_outside`): a photo with a black band near its edge is cut at the
band, and what's beyond it shows up as a solid stripe outside the crop. Only black bars are
looked for — white ones (the Photos viewer in light mode) aren't.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import batch_crop

BLACK = 28                 # a pixel no channel of which is above this is dark — a bar's black is among these
MARGIN = 6                 # a dark pixel further than this from the bar's own level is the photo's, not the bar's
DENSE = 0.4                # a dim line this full is the photo's dark edge, not ringing
FRINGE = 17                # lossy formats: dim-only lines at the edge, fewer than this (a JPEG block of 16, and one),
                           # are the picture's ringing
BODY = 0.5                 # a row (column) of the picture: at least this much of the fullest lines' share isn't black…
FULLEST = 90               # …"the fullest" being this percentile of the lines that hold anything
FLOOR = 0.10               # …and never less than this of the line
RUN = 0.04                 # …in runs at least this much of the height (width)
CLEAN = 0.02               # a row of the bar: less than this isn't black
GAP = 0.004                # this many rows of nothing in a row (of the height; at least 3) end the picture
LEAST = 0.12               # a picture smaller than this share of the screenshot isn't believed
WORK = 4096                # the longest side looked at as it is — every phone's and tablet's screenshot; a bigger
                           # one is looked at smaller, and its crop taken in by what that could be off by
TAG = batch_crop.CROPPED_TAG


@dataclass
class Found:
    rect: batch_crop.Rect           # x, y, w, h as fractions of the upright screenshot
    size: tuple[int, int]           # the screenshot's pixels
    trimmed: bool                   # there's something to crop off
    rounded: bool = False           # the picture has rounded corners (and `rect` is inside them)
    note: str = ""                  # why not, or a caution, for the window

    @property
    def sure(self) -> bool:
        """Cropped without being looked at first: something to trim, and nothing odd about it."""
        return self.trimmed and not self.note

    @property
    def pixels(self) -> tuple[int, int]:
        return max(1, round(self.rect[2] * self.size[0])), max(1, round(self.rect[3] * self.size[1]))


def _runs(flags) -> list[tuple[int, int]]:
    """[start, end) of each run of True."""
    import numpy as np
    f = np.concatenate(([False], np.asarray(flags, bool), [False]))
    d = np.flatnonzero(f[1:] != f[:-1])
    return [(int(a), int(b)) for a, b in zip(d[::2], d[1::2])]


def _span(share, n: int) -> tuple[int, int] | None:
    """[first, last) of the picture along one side, from each line's share of pixels that aren't black."""
    import numpy as np
    least = max(8, int(round(RUN * n)))
    held = share[share > CLEAN]
    if held.size < least:
        return None
    line = max(FLOOR, BODY * float(np.percentile(held, FULLEST)))
    body = [r for r in _runs(share >= line) if r[1] - r[0] >= least]
    if not body:
        return None
    a, b = body[0][0], body[-1][1]
    gap = max(3, int(round(GAP * n)))
    empty = share < CLEAN

    def grow(at: int, step: int) -> int:
        """The picture's edge, moved outward from `at` until `gap` lines of nothing."""
        edge, quiet, i = at, 0, at + step
        while 0 <= i < n:
            if empty[i]:
                quiet += 1
                if quiet >= gap:
                    break
            else:
                quiet, edge = 0, i
            i += step
        return edge

    return grow(a, -1), grow(b - 1, 1) + 1


def find(image, corners: bool = True, lossy: bool = False) -> Found:
    """The picture inside a screenshot (a PIL image, upright). `lossy`: it was saved as a JPEG (or HEIC, WebP) —
    its edges ring."""
    import numpy as np
    from PIL import Image
    W, H = image.size
    k = min(1.0, WORK / max(W, H))
    small = image.convert("RGB")
    if k < 1:
        small = small.resize((max(1, round(W * k)), max(1, round(H * k))), Image.Resampling.BILINEAR)
    level = np.asarray(small).max(axis=2)
    lit = level > BLACK                                 # brighter than any bar
    dark = level[~lit]
    base = int(np.bincount(dark, minlength=BLACK + 1).argmax()) if dark.size else 0     # the bar's own black
    held = lit | (np.abs(level.astype(np.int16) - base) > MARGIN)                       # …and what isn't it
    h, w = lit.shape
    whole = Found(batch_crop.FULL, (W, H), False)
    if float(held.mean()) < 0.01:
        whole.note = "mostly black — nothing to tell the picture from"
        return whole
    y0, y1, x0, x1 = 0, h, 0, w
    for _ in range(2):                                  # rows within the columns found, columns within the rows
        rows = _span(held[:, x0:x1].mean(axis=1), h)
        if rows is None:
            whole.note = "no picture found between the bars"
            return whole
        y0, y1 = rows
        cols = _span(held[y0:y1].mean(axis=0), w)
        if cols is None:
            whole.note = "no picture found between the bars"
            return whole
        if cols == (x0, x1):
            break
        x0, x1 = cols
    if lossy:                                           # a thin dim fringe at an edge is ringing, not picture
        firm = lit | (np.abs(level.astype(np.int16) - base) > 2 * MARGIN)      # ringing is faint as well as sparse
        y0, y1 = _unfringed(lit[:, x0:x1].mean(axis=1), firm[:, x0:x1].mean(axis=1), y0, y1)
        x0, x1 = _unfringed(lit[y0:y1].mean(axis=0), firm[y0:y1].mean(axis=0), x0, x1)
    more = _more_outside(held, x0, y0, x1, y1)          # (before the corners come in: those lines are picture)
    rounded = False
    if corners and (x0, y0, x1, y1) != (0, 0, w, h):
        depth = _corner_depth(lit if lossy else held, x0, y0, x1, y1)
        if depth:
            rounded = True
            x0, y0, x1, y1 = x0 + depth, y0 + depth, x1 - depth, y1 - depth
    if k < 1:                                           # found on a smaller copy: a pixel there is several here
        x0, y0, x1, y1 = (x0 + 1 if x0 > 0 else 0, y0 + 1 if y0 > 0 else 0,
                          x1 - 1 if x1 < w else w, y1 - 1 if y1 < h else h)
    rect = batch_crop.clamp((x0 / w, y0 / h, (x1 - x0) / w, (y1 - y0) / h))
    found = Found(rect, (W, H), batch_crop.is_trim(rect), rounded)
    if not found.trimmed:
        found.note = "no black bars"
    elif rect[2] * rect[3] < LEAST:
        found = Found(batch_crop.FULL, (W, H), False, note="what's left would be too small to be the picture")
    elif more:
        found.note = "more than a bar would come off — part of the picture may be black; look before cropping"
    else:
        sides = [rect[0] > batch_crop.EDGE, rect[1] > batch_crop.EDGE,
                 rect[0] + rect[2] < 1 - batch_crop.EDGE, rect[1] + rect[3] < 1 - batch_crop.EDGE]
        if rect[2] * rect[3] > 0.93:
            found.note = "only a sliver — look before cropping"
        elif sum(sides) == 1:                           # a screenshot's bars come in pairs; a photo's own dark edge doesn't
            found.note = "black on one side only — it may be the photo's own; look before cropping"
    return found


def _more_outside(held, x0: int, y0: int, x1: int, y1: int) -> bool:
    """Whether what would be cropped off holds more than a bar does: a band of lines at least `BODY` full, 8 or
    more together (0.3% of the side). A bar's furniture never is — the clock and the icons fill a tenth of a
    line, the home bar a third, and a text field's outline, which does run most of the width, is 4 lines thin on
    the largest phone (measured on a real story's "Reply to…" field). A photo with a black band near its edge
    leaves just such a band outside the crop."""
    h, w = held.shape
    for share, n in ((held[:y0, x0:x1].mean(axis=1) if y0 > 0 else None, h), (held[y1:, x0:x1].mean(axis=1) if y1 < h else None, h),
                     (held[y0:y1, :x0].mean(axis=0) if x0 > 0 else None, w), (held[y0:y1, x1:].mean(axis=0) if x1 < w else None, w)):
        if share is not None and any(b - a >= max(8, round(0.003 * n)) for a, b in _runs(share >= BODY)):
            return True
    return False


def _unfringed(bright, held, a: int, b: int) -> tuple[int, int]:
    """[a, b) without its ringing: lines at an edge with nothing bright in them (`bright` < `CLEAN`) and only a
    scatter of dim pixels (`held` < `DENSE`) — fewer than `FRINGE` of them — go. A line that's dim right across is
    the photo's own dark edge (ringing only follows what's bright beside it), and stays."""
    def edge(at: int, step: int) -> int:
        i, n = at, 0
        while a <= i < b and n < FRINGE and bright[i] < CLEAN and held[i] < DENSE:
            i += step
            n += 1
        return i if n < FRINGE and a <= i < b else at
    return edge(a, 1), edge(b - 1, -1) + 1


def _corner_depth(picture, x0: int, y0: int, x1: int, y1: int) -> int:
    """How far in the picture's rounded corners go (0: they're square). `picture`: True where a pixel is the
    picture's (module notes: a corner counts when its black is a quarter-circle's — as wide, part of the way in
    from each edge, as its depth along the diagonal says a circle of that radius is)."""
    w, h = x1 - x0, y1 - y0
    most = int(0.08 * min(w, h))
    if most < 3:
        return 0

    def run(cx: int, cy: int, dx: int, dy: int, cap: int) -> int:
        n = 0
        while n < cap and not picture[cy + dy * n, cx + dx * n]:
            n += 1
        return n

    radii, depths = [], []
    for cx, cy, sx, sy in ((x0, y0, 1, 1), (x1 - 1, y0, -1, 1), (x0, y1 - 1, 1, -1), (x1 - 1, y1 - 1, -1, -1)):
        d = run(cx, cy, sx, sy, most + 1)
        if d < 2:
            return 0                                    # the picture reaches this corner: it's square
        if d > most:
            continue                                    # black a long way in: the photo is dark here
        r = d / 0.2929
        cap = int(2 * r) + 4
        fits = True                                     # a quarter-circle's black, a third and two thirds of the way in
        for part, expect in ((0.3, 0.286), (0.6, 0.083)):       # (not at the edge itself: that may be a line out)
            j = round(part * r)
            for got in (run(cx, cy + sy * j, sx, 0, cap), run(cx + sx * j, cy, 0, sy, cap)):
                fits = fits and abs(got - expect * r) <= 0.15 * r + 2
        if fits:
            radii.append(r)
            depths.append(d)
    best: list[int] = []                                # the corners that agree on a radius — the most of them
    for r in radii:
        group = [d for q, d in zip(radii, depths) if r / 1.2 - 1 <= q <= r * 1.2 + 1]
        if len(group) > len(best) or (len(group) == len(best) and sum(group) < sum(best)):
            best = group
    return max(best) + 1 if len(best) >= 2 else 0


def find_in(path: str, corners: bool = True) -> Found:
    """`find` for a file. Raises `batch_crop.CropError` when it can't be read."""
    src = batch_crop.open_upright(path)
    return find(src.image, corners, lossy=src.fmt not in ("PNG", "TIFF", "BMP"))


def spec_for(found: Found) -> batch_crop.CropSpec:
    return batch_crop.CropSpec(rect=found.rect, ref_w=float(found.size[0]), ref_h=float(found.size[1]))


def hdr_of(path: str) -> str:
    """"gain" — an iPhone HDR photo (a standard picture plus a gain map saying how much brighter each part is);
    "deep" — a 10- or 12-bit HDR HEIC (PQ / HLG); "" — neither. Read from the file's own boxes: cheap."""
    try:
        if batch_crop.deep_bits(path):
            return "deep"
        import gainmap
        return "gain" if gainmap.sniff(path) else ""
    except Exception:  # noqa: BLE001
        return ""


def can_keep_hdr() -> bool:
    """Whether this Mac can write an HDR gain map back (`gainmap.available` — builds its helper the first time;
    call it off the window's thread)."""
    try:
        import gainmap
        return gainmap.available()
    except Exception:  # noqa: BLE001
        return False


def crop(path: str, found: Found, replace: bool = True, keep_hdr: bool = True) -> str:
    """Crops one screenshot to what was found — in place (undoable: `write_in_place` keeps the original first) or
    as a new photo beside it ("name (cropped)"). Returns the cropped file's path. Raises CropError / OSError.

    Only the crop: the photo's format, colour profile and bit depth stay, and with `keep_hdr` (the default) an
    HDR photo whose gain map can't be written back is **not cropped** (CropError) rather than saved in standard
    range. Pass False only on the person's say-so."""
    data = batch_crop.render(spec_for(found), path, keep_hdr=keep_hdr)
    if replace:
        batch_crop.write_in_place(path, data, label="Crop Out Screenshot Bars")
        return path
    return batch_crop.write_beside(path, data, "cropped")


def photos_under(paths: list[str]) -> list[str]:
    """The photos among `paths` that can be cropped — folders are looked into (hidden ones left out)."""
    out: list[str] = []
    for p in paths:
        if os.path.isdir(p):
            for directory, dirs, files in os.walk(p):
                dirs[:] = sorted(d for d in dirs if not d.startswith("."))
                out += [os.path.join(directory, f) for f in sorted(files)
                        if not f.startswith(".") and batch_crop.can_crop(os.path.join(directory, f))]
        elif batch_crop.can_crop(p):
            out.append(p)
    return list(dict.fromkeys(out))
