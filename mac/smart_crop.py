"""Crop Out Screenshot Bars — where the picture inside a screenshot starts and ends (the window is
`smart_crop_window.py`; the cropping itself is `batch_crop.py`'s).

A screenshot of a photo has the photo in the middle and **black** around it: the bars above and below a photo in
the Photos viewer, or the phone's status bar and the "Reply to…" field round an Instagram story. `find(image)`
gives the picture's rectangle; the bars aren't pure, so it's found in two steps, rows first and then columns:

1. **The body** — rows that are mostly picture (at least `BODY` of their pixels aren't black), in runs at least
   `RUN` of the height tall. That leaves out everything a bar holds: the clock and the battery (a few bright
   pixels a row), the home indicator (a third of the width), the outline of a text field (a whole row, two
   pixels tall). Every such run counts, from the first to the last — a photo with a black band across its
   middle isn't cut in two.
2. **Its edges** — from the body outward, row by row, for as long as a row holds *anything* (more than `CLEAN` of
   its pixels): the dark edge of the photo itself — a black chair along the bottom, a night sky — is the photo's,
   and is kept. It stops at the first `GAP` rows of nothing, which is the bar.

Black is "no channel above `BLACK`": a screenshot saved as a JPEG isn't exactly 0, and rings a little beside
anything bright.

**Rounded corners** (a story's): when all four corners of the rectangle are black to about the same depth, it's
a rounded picture and `trim_corners` takes the rectangle in by that much, so no black is left in the corners.

`find` also says how sure it is — `Found.note`, `Found.sure` — and the window shows every crop before anything is
written: a photo that is itself black at its edge (a night sky against the top bar) can't be told from the bar.
Black on one side only is left unticked for that reason: a screenshot's bars come in pairs. Only black bars are
looked for — white ones (the Photos viewer in light mode) aren't.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import batch_crop

BLACK = 28                 # a pixel no channel of which is above this is black
BODY = 0.5                 # a row (column) of the picture: at least this much of it isn't black…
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
    least = max(8, int(round(RUN * n)))
    body = [r for r in _runs(share >= BODY) if r[1] - r[0] >= least]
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


def find(image, corners: bool = True) -> Found:
    """The picture inside a screenshot (a PIL image, upright)."""
    import numpy as np
    from PIL import Image
    W, H = image.size
    k = min(1.0, WORK / max(W, H))
    small = image.convert("RGB")
    if k < 1:
        small = small.resize((max(1, round(W * k)), max(1, round(H * k))), Image.Resampling.BILINEAR)
    lit = np.asarray(small).max(axis=2) > BLACK             # True where it isn't black
    h, w = lit.shape
    whole = Found(batch_crop.FULL, (W, H), False)
    rows = _span(lit.mean(axis=1), h)
    if rows is None:
        whole.note = "mostly black — nothing to tell the picture from"
        return whole
    y0, y1 = rows
    cols = _span(lit[y0:y1].mean(axis=0), w)
    if cols is None:
        whole.note = "no picture found between the bars"
        return whole
    x0, x1 = cols
    rounded = False
    if corners:
        depth = _corner_depth(lit, x0, y0, x1, y1)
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
    else:
        sides = [rect[0] > batch_crop.EDGE, rect[1] > batch_crop.EDGE,
                 rect[0] + rect[2] < 1 - batch_crop.EDGE, rect[1] + rect[3] < 1 - batch_crop.EDGE]
        if rect[2] * rect[3] > 0.93:
            found.note = "only a sliver — look before cropping"
        elif sum(sides) == 1:                           # a screenshot's bars come in pairs; a photo's own dark edge doesn't
            found.note = "black on one side only — it may be the photo's own; look before cropping"
    return found


def _corner_depth(lit, x0: int, y0: int, x1: int, y1: int) -> int:
    """How far in the picture's rounded corners go (0: they're square). A rounded picture is black at all four
    corners to much the same depth along the diagonal; a photo that's just dark in one corner isn't."""
    most = int(0.08 * min(x1 - x0, y1 - y0))
    if most < 3:
        return 0
    depths = []
    for cx, cy, sx, sy in ((x0, y0, 1, 1), (x1 - 1, y0, -1, 1), (x0, y1 - 1, 1, -1), (x1 - 1, y1 - 1, -1, -1)):
        d = 0
        while d <= most and not lit[cy + sy * d, cx + sx * d]:
            d += 1
        depths.append(d)
    if min(depths) < 2 or max(depths) > most or max(depths) > 2 * min(depths) + 3:
        return 0
    return max(depths) + 1


def find_in(path: str, corners: bool = True) -> Found:
    """`find` for a file. Raises `batch_crop.CropError` when it can't be read."""
    return find(batch_crop.open_upright(path).image, corners)


def spec_for(found: Found) -> batch_crop.CropSpec:
    return batch_crop.CropSpec(rect=found.rect, ref_w=float(found.size[0]), ref_h=float(found.size[1]))


def crop(path: str, found: Found, replace: bool = True) -> str:
    """Crops one screenshot to what was found — in place (undoable: `write_in_place` keeps the original first) or
    as a new photo beside it ("name (cropped)"). Returns the cropped file's path. Raises CropError / OSError."""
    data = batch_crop.render(spec_for(found), path)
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
