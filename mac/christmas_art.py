#!/usr/bin/env python3
"""Christmas stickers and frames for the iPhone app's photo editor — drawn once here, as plain shapes.

    python3 mac/christmas_art.py              lists them
    python3 mac/christmas_art.py --swift      writes PhotoBrowser/ChristmasArt.swift
    python3 mac/christmas_art.py --sheet DIR  draws contact sheets (stickers.png, frames.png) to look at

The same idea as wallpapers.py (whose shapes and motifs this builds on): a drawing is a list of filled polygons,
filled circles and strokes in its own box (−1…1 each way, y down), so it can be drawn sharp at any size — a sticker
on a 48-megapixel photo is as crisp as one on a screenshot. The iPhone draws them from the generated Swift file
(never edit that by hand); this file's own renderer (Pillow) exists only to look at them while drawing.

**Stickers** (50): each has a key, a title, its shapes and an `edge` colour — the die-cut border a sticker has
(drawn first, every shape grown by `EDGE`), so it reads on any photo.

**Frames** (30): a frame can't be a picture — photos come in every shape — so each is a short list of *layers*
the app draws for the photo's own size, every measure a fraction of the photo's short side:

    band     a border of solid colour                                   n: w (width), i (inset)       s: c
    stripes  a border of diagonal stripes (candy cane)                  n: w, i, p (stripe period)    s: c (2+)
    line     a thin rule                                                n: i, t (thickness)           s: c
    dots     dots round a rectangle (pearls, bulbs)                     n: i, r, gap                  s: c (cycled)
    corners  a sticker in each corner                                   n: z (size), i, turn (0/1)    s: s (keys), at
    edge     stickers along the sides (tilt 1: turned to lie along it)  n: z, i, gap, tilt            s: s, sides
    scatter  stickers strewn through the border                         n: n, z0, z1, w, seed         s: s
    snow     a snow bank along the bottom ("b") or caps on top ("t")    n: h                          s: side, c
    garland  a swagged wire of lights along the top                     n: swags, drop, r, t          s: c (wire), bulbs
    frost    a soft glow fading in from the edges                       n: w, a (strength)            s: c

`scatter` uses its own tiny generator (`Rand`, the same arithmetic in Swift) so both sides strew alike.
"""
from __future__ import annotations

import json
import math
import os
import sys

from wallpapers import (arc_pts, circle, ellipse_pts, gingerbread, holly, ornament, poly, present,
                        rect_pts, santa, snowflake, star_pts, stroke, tree, _leaf, _place)

EDGE = 0.075            # how far the die-cut border reaches past a sticker's shapes (in its −1…1 box)
FIT = 0.86              # stickers are drawn at this share of their box, leaving room for the border
SWIFT = "PhotoBrowser/ChristmasArt.swift"
# Drawings the frames use that aren't offered in the sticker picker (which holds fifty).
FRAME_ONLY = {"snow-cloud", "pine", "poinsettia", "mittens", "santa-boot", "candy-cane-green", "gift-stack",
              "ornament-drop", "bulb-red", "gift-blue", "drum", "cracker"}

RED, DARK_RED, GREEN, DARK_GREEN, GOLD, WHITE = "#D62839", "#A61B29", "#1F8A4C", "#14633A", "#F2C14E", "#FFFFFF"
SNOW, ICE, NAVY, BROWN, TAN, BLACK, SKIN = "#F4F8FB", "#9FD8F5", "#1D3557", "#6B4226", "#C98A4B", "#2B2B2B", "#F6CBA5"


def ell(c, cx, cy, rx, ry, a=0.0, n=24):
    return poly(c, ellipse_pts(cx, cy, rx, ry, a, n))


def rr(c, x0, y0, x1, y1, r=0.0):
    return poly(c, rect_pts(x0, y0, x1, y1, r))


def put(motif, x=0.0, y=0.0, s=1.0, a=0.0):
    return _place(motif, x, y, s, a)


def bow(c=RED, dark=DARK_RED):
    return [poly(c, [(0, 0), (-0.95, -0.55), (-0.95, 0.55)]), poly(c, [(0, 0), (0.95, -0.55), (0.95, 0.55)]),
            poly(dark, [(0, 0), (-0.62, -0.2), (-0.62, 0.2)]), poly(dark, [(0, 0), (0.62, -0.2), (0.62, 0.2)]),
            poly(c, [(-0.08, 0.1), (-0.5, 0.95), (-0.2, 0.86), (-0.05, 0.98), (0.06, 0.15)]),
            poly(c, [(0.08, 0.1), (0.5, 0.95), (0.2, 0.86), (0.05, 0.98), (-0.06, 0.15)]),
            rr(dark, -0.2, -0.22, 0.2, 0.22, 0.08)]


# ----------------------------------------------------------------------------- the stickers' drawings

def tree_snowy():
    return [rr(BROWN, -0.13, 0.62, 0.13, 0.95, 0.03),
            poly("#1B6E43", [(-0.78, 0.7), (0.78, 0.7), (0, 0.02)]),
            poly(SNOW, [(-0.3, 0.28), (0.3, 0.28), (0.46, 0.42), (0.3, 0.4), (0.16, 0.5), (0, 0.4), (-0.16, 0.5),
                        (-0.3, 0.4), (-0.46, 0.42)]),
            poly("#22824F", [(-0.62, 0.32), (0.62, 0.32), (0, -0.38)]),
            poly(SNOW, [(-0.22, -0.12), (0.22, -0.12), (0.36, 0.04), (0.22, 0.02), (0.1, 0.1), (0, 0.02), (-0.1, 0.1),
                        (-0.22, 0.02), (-0.36, 0.04)]),
            poly("#2A9A5E", [(-0.46, -0.08), (0.46, -0.08), (0, -0.74)]),
            poly(SNOW, [(0, -0.74), (0.17, -0.5), (0.08, -0.52), (0, -0.44), (-0.08, -0.52), (-0.17, -0.5)]),
            poly(GOLD, star_pts(0, -0.8, 0.2, 0.085))]


def tree_lights():
    out = [rr(BROWN, -0.14, 0.66, 0.14, 0.96, 0.03), poly("#145C38", [(-0.82, 0.72), (0.82, 0.72), (0, -0.82)])]
    for y, half in ((0.44, 0.62), (0.08, 0.42), (-0.28, 0.22)):
        out.append(stroke("#F6E7A8", [(-half, y + 0.06)] + [(-half + 2 * half * i / 6, y + 0.06 - 0.1 * math.sin(math.pi * i / 6))
                                                             for i in range(1, 7)], 0.035))
    cols = [RED, GOLD, "#4FC3F7", "#FF8FAB", WHITE, "#7BD389"]
    spots = [(-0.5, 0.56), (-0.2, 0.6), (0.14, 0.58), (0.48, 0.52), (-0.32, 0.22), (0, 0.24), (0.3, 0.18),
             (-0.14, -0.14), (0.12, -0.18), (0, -0.46), (-0.36, 0.42), (0.36, 0.38), (0.18, 0.02), (-0.2, 0.02)]
    for i, (x, y) in enumerate(spots):
        out.append(circle(cols[i % len(cols)], x, y, 0.065))
    out.append(poly(GOLD, star_pts(0, -0.82, 0.2, 0.085)))
    return out


def santa_hat():
    return [poly(RED, [(-0.7, 0.42), (-0.5, -0.2), (-0.1, -0.66), (0.4, -0.78), (0.78, -0.42), (0.86, 0.02),
                       (0.66, -0.12), (0.5, -0.18), (0.62, 0.42)]),
            poly(DARK_RED, [(0.5, -0.18), (0.66, -0.12), (0.86, 0.02), (0.8, -0.2), (0.62, -0.36)]),
            rr(SNOW, -0.86, 0.36, 0.78, 0.74, 0.19), circle(SNOW, 0.84, 0.14, 0.2)]


def snowman():
    return [circle(SNOW, 0, 0.5, 0.48), circle(SNOW, 0, -0.2, 0.36),
            stroke(BROWN, [(-0.4, 0.3), (-0.82, 0.0), (-0.92, -0.14)], 0.05), stroke(BROWN, [(-0.82, 0.0), (-0.92, 0.06)], 0.04),
            stroke(BROWN, [(0.4, 0.3), (0.82, 0.0), (0.92, -0.14)], 0.05), stroke(BROWN, [(0.82, 0.0), (0.92, 0.06)], 0.04),
            rr(RED, -0.36, 0.02, 0.36, 0.18, 0.07), poly(RED, [(0.14, 0.14), (0.32, 0.14), (0.4, 0.56), (0.2, 0.56)]),
            poly(DARK_RED, [(0.2, 0.44), (0.4, 0.44), (0.4, 0.56), (0.2, 0.56)]),
            circle(BLACK, -0.13, -0.28, 0.045), circle(BLACK, 0.13, -0.28, 0.045),
            poly("#F58A1F", [(0, -0.2), (0.34, -0.13), (0, -0.08)]),
            circle(BLACK, -0.14, -0.04, 0.025), circle(BLACK, -0.05, 0.0, 0.025), circle(BLACK, 0.05, 0.0, 0.025),
            circle(BLACK, 0.14, -0.04, 0.025),
            circle(BLACK, 0, 0.36, 0.045), circle(BLACK, 0, 0.56, 0.045), circle(BLACK, 0, 0.76, 0.045),
            rr(BLACK, -0.4, -0.56, 0.4, -0.46, 0.04), rr(BLACK, -0.26, -0.96, 0.26, -0.5, 0.04),
            rr(RED, -0.26, -0.64, 0.26, -0.54)]


def snowflake_crystal(c):
    out = []
    for k in range(8):
        a = k * math.pi / 4
        long = k % 2 == 0
        r = 0.95 if long else 0.6
        out.append(stroke(c, [(0, 0), (r * math.cos(a), r * math.sin(a))], 0.09 if long else 0.07))
        if long:
            for t in (0.5, 0.75):
                bx, by = t * math.cos(a), t * math.sin(a)
                for side in (1, -1):
                    b = a + side * math.pi / 3.2
                    out.append(stroke(c, [(bx, by), (bx + 0.2 * math.cos(b), by + 0.2 * math.sin(b))], 0.065))
    out.append(poly(c, star_pts(0, 0, 0.3, 0.16, 8, 0)))
    out.append(circle(WHITE, 0, 0, 0.08))
    return out


def snowflake_ring(c):
    out = [stroke(c, ellipse_pts(0, 0, 0.46, 0.46, 0, 6) + [ellipse_pts(0, 0, 0.46, 0.46, 0, 6)[0]], 0.08)]
    for k in range(6):
        a = k * math.pi / 3
        out.append(stroke(c, [(0.2 * math.cos(a), 0.2 * math.sin(a)), (0.95 * math.cos(a), 0.95 * math.sin(a))], 0.09))
        tip = (0.74 * math.cos(a), 0.74 * math.sin(a))
        for side in (1, -1):
            b = a + side * math.pi / 3.4
            out.append(stroke(c, [tip, (tip[0] + 0.24 * math.cos(b), tip[1] + 0.24 * math.sin(b))], 0.07))
        out.append(circle(c, 0.95 * math.cos(a), 0.95 * math.sin(a), 0.07))
    out.append(circle(c, 0, 0, 0.12))
    return out


def cane(colour):
    path = [(0.22, 0.95), (0.22, -0.3)] + arc_pts(-0.14, -0.3, 0.36, 0.0, -math.pi, 14)[1:] + [(-0.5, -0.12)]
    return [stroke(WHITE, path, 0.3), stroke(colour, path, 0.3, 0.14)]


def crossed_canes():
    return put(cane(RED), -0.12, 0.05, 0.86, -0.5) + put([(k, c, [-v if i % 2 == 0 else v for i, v in enumerate(vals)], *rest)
                                                          for (k, c, vals, *rest) in cane(GREEN)], 0.12, 0.05, 0.86, 0.5) \
        + put(bow(), 0, 0.28, 0.3)


def gift_stack():
    return put(present("#1F8A4C", GOLD), -0.3, 0.38, 0.6) + put(present(RED, WHITE), 0.42, 0.5, 0.48) \
        + put(present("#2D6CDF", "#DCE6F2"), 0.02, -0.42, 0.42)


def ornament_striped(c, band):
    return [stroke("#C9A227", [(0, -0.72), (0.09, -0.86), (0, -0.98), (-0.09, -0.86), (0, -0.74)], 0.05),
            rr("#D4AF37", -0.19, -0.8, 0.19, -0.6, 0.04), circle(c, 0, 0.02, 0.66),
            poly(band, [(-0.64, -0.14), (0.64, -0.14), (0.66, 0.02), (0.64, 0.18), (-0.64, 0.18), (-0.66, 0.02)]),
            stroke(WHITE, [(-0.6, -0.02), (-0.4, 0.08), (-0.2, -0.02), (0, 0.08), (0.2, -0.02), (0.4, 0.08), (0.6, -0.02)], 0.045),
            circle("#FFFFFF73", -0.26, -0.3, 0.13)]


def ornament_drop(c, light):
    body = [(0, -0.56), (0.3, -0.36), (0.44, 0.0), (0.36, 0.4), (0.14, 0.76), (0, 0.96), (-0.14, 0.76), (-0.36, 0.4),
            (-0.44, 0.0), (-0.3, -0.36)]
    return [stroke("#C9A227", [(0, -0.74), (0.08, -0.86), (0, -0.98), (-0.08, -0.86), (0, -0.76)], 0.045),
            rr("#D4AF37", -0.15, -0.78, 0.15, -0.56, 0.04), poly(c, body),
            stroke(light, [(-0.4, -0.08), (0.4, -0.08)], 0.07), stroke(light, [(-0.38, 0.22), (0.38, 0.22)], 0.07),
            poly(GOLD, star_pts(0, 0.07, 0.12, 0.05, 4, 0)), circle("#FFFFFF73", -0.18, -0.3, 0.09)]


def ornament_star(c):
    return [stroke("#C9A227", [(0, -0.82), (0.07, -0.9), (0, -0.98), (-0.07, -0.9), (0, -0.82)], 0.04),
            poly(c, star_pts(0, 0.06, 0.9, 0.4)), poly("#FFFFFF4D", star_pts(0, 0.06, 0.5, 0.22)),
            circle(WHITE, 0, 0.06, 0.09)]


def bethlehem_star():
    return [poly("#FFE9A8", star_pts(0, 0, 0.5, 0.12, 8, math.pi / 8)), poly(GOLD, star_pts(0, 0, 0.98, 0.14, 4, -math.pi / 2)),
            poly("#FFF4CC", star_pts(0, 0, 0.5, 0.1, 4, -math.pi / 2)), circle(WHITE, 0, 0, 0.12)]


def gold_star():
    return [poly("#E0A526", star_pts(0, 0.03, 0.98, 0.42)), poly(GOLD, star_pts(0, 0, 0.9, 0.38)),
            poly("#FFE08A", [(0, -0.9), (0.21, -0.26), (0, 0), (-0.21, -0.26)]), circle("#FFFFFFB3", -0.2, -0.2, 0.06)]


def wreath(with_bow=True):
    out = [stroke("#145C38", ellipse_pts(0, 0, 0.66, 0.66, 0, 40) + [(0.66, 0)], 0.36)]
    for k in range(18):
        a = k * 2 * math.pi / 18
        r = 0.66 + (0.07 if k % 2 else -0.07)
        out += _leaf(r * math.cos(a), r * math.sin(a), 0.2, 0.4, a + math.pi / 2 + (0.5 if k % 2 else -0.5),
                     "#239B56" if k % 2 else "#1E8449")
    for k in range(9):
        a = k * 2 * math.pi / 9 + 0.3
        out.append(circle(RED if k % 3 else "#E03145", 0.66 * math.cos(a), 0.66 * math.sin(a), 0.07))
    if with_bow:
        out += put(bow(), 0, 0.68, 0.34)
    return out


def mistletoe():
    out = [stroke("#6B8E4E", [(0, -0.9), (0, -0.3)], 0.06), stroke("#6B8E4E", [(0, -0.3), (-0.4, 0.2)], 0.05),
           stroke("#6B8E4E", [(0, -0.3), (0.4, 0.2)], 0.05), stroke("#6B8E4E", [(0, -0.3), (0, 0.3)], 0.05)]
    for (x, y, a) in ((-0.56, 0.42, 2.2), (-0.26, 0.5, 1.75), (0.56, 0.42, 0.95), (0.26, 0.5, 1.4), (-0.1, 0.62, 1.7),
                      (0.12, 0.62, 1.45)):
        out.append(ell("#3E9A5B", x, y, 0.34, 0.12, a))
        out.append(stroke("#2B7A45", [(x - 0.26 * math.cos(a), y - 0.26 * math.sin(a)), (x + 0.26 * math.cos(a), y + 0.26 * math.sin(a))], 0.025))
    out += [circle(SNOW, -0.1, 0.1, 0.1), circle(SNOW, 0.1, 0.12, 0.1), circle(SNOW, 0.0, 0.26, 0.1),
            circle("#D9E4EA", -0.07, 0.13, 0.03), circle("#D9E4EA", 0.13, 0.15, 0.03)]
    out += put(bow(), 0, -0.58, 0.3)
    return out


def bell(c=GOLD, dark="#D49B1E"):
    body = [(-0.1, -0.7), (0.1, -0.7), (0.34, -0.5), (0.46, -0.1), (0.52, 0.3), (0.74, 0.56), (-0.74, 0.56),
            (-0.52, 0.3), (-0.46, -0.1), (-0.34, -0.5)]
    return [circle(dark, 0, 0.68, 0.16), stroke(dark, [(0, -0.72), (0.08, -0.84), (0, -0.94), (-0.08, -0.84), (0, -0.72)], 0.05),
            poly(c, body), rr(dark, -0.78, 0.48, 0.78, 0.64, 0.08), stroke("#FFFFFF80", [(-0.28, -0.4), (-0.38, 0.1)], 0.07)]


def bells_pair():
    return put(bell(), -0.3, 0.14, 0.66, 0.42) + put(bell("#F7D070", "#D9A62B"), 0.3, 0.14, 0.66, -0.42) \
        + put(bow(), 0, -0.5, 0.36) + [circle(RED, 0, -0.5, 0.06)]


def stocking(c=RED, dark=DARK_RED):
    return [poly(c, [(-0.3, -0.6), (0.36, -0.6), (0.36, 0.2), (0.3, 0.42), (0.1, 0.62), (-0.2, 0.9), (-0.52, 0.96),
                     (-0.74, 0.8), (-0.76, 0.56), (-0.56, 0.36), (-0.3, 0.2)]),
            poly(dark, [(-0.76, 0.6), (-0.6, 0.62), (-0.48, 0.76), (-0.5, 0.96), (-0.74, 0.8)]),
            poly(dark, [(0.08, 0.22), (0.36, 0.2), (0.3, 0.42), (0.1, 0.62), (0.0, 0.42)]),
            rr(SNOW, -0.42, -0.9, 0.48, -0.5, 0.14), stroke("#C9A227", [(0.3, -0.9), (0.46, -1.0), (0.56, -0.9), (0.4, -0.84)], 0.045),
            circle(WHITE, 0.04, -0.2, 0.05), circle(WHITE, -0.12, 0.04, 0.05), circle(WHITE, 0.2, 0.02, 0.05)]


def gingerbread_house():
    return [rr("#B8743A", -0.62, -0.06, 0.62, 0.9), poly("#9C5E2B", [(-0.8, -0.02), (0, -0.82), (0.8, -0.02)]),
            stroke(WHITE, [(-0.8, -0.02), (-0.64, 0.06), (-0.48, -0.04), (-0.32, 0.06), (-0.16, -0.04), (0, 0.06),
                           (0.16, -0.04), (0.32, 0.06), (0.48, -0.04), (0.64, 0.06), (0.8, -0.02)], 0.08),
            stroke(WHITE, [(-0.74, -0.08), (0, -0.82), (0.74, -0.08)], 0.07),
            rr("#7A4320", -0.16, 0.36, 0.16, 0.9, 0.14), circle(GOLD, 0.09, 0.64, 0.03),
            rr("#FFE9A8", -0.5, 0.2, -0.26, 0.48, 0.03), rr("#FFE9A8", 0.26, 0.2, 0.5, 0.48, 0.03),
            stroke(WHITE, [(-0.38, 0.2), (-0.38, 0.48)], 0.03), stroke(WHITE, [(0.38, 0.2), (0.38, 0.48)], 0.03),
            circle(RED, 0, -0.32, 0.1), circle(WHITE, 0, -0.32, 0.045),
            circle(RED, -0.5, 0.76, 0.06), circle(GREEN, -0.34, 0.8, 0.06), circle(RED, 0.5, 0.76, 0.06), circle(GREEN, 0.34, 0.8, 0.06),
            rr(RED, 0.34, -0.74, 0.5, -0.36), rr(SNOW, 0.3, -0.82, 0.54, -0.7, 0.05)]


def reindeer():
    antler = [(-0.26, -0.46), (-0.44, -0.8), (-0.4, -0.96)]
    out = []
    for sx in (1, -1):
        out.append(stroke("#8A5A2B", [(sx * x, y) for x, y in antler], 0.07))
        out.append(stroke("#8A5A2B", [(sx * -0.4, -0.72), (sx * -0.62, -0.84)], 0.06))
        out.append(stroke("#8A5A2B", [(sx * -0.33, -0.6), (sx * -0.14, -0.78)], 0.06))
        out.append(ell("#A8703A", sx * 0.52, -0.3, 0.26, 0.13, sx * -0.5))
        out.append(ell("#E9B7A0", sx * 0.52, -0.3, 0.15, 0.06, sx * -0.5))
    out += [ell("#B87D45", 0, 0.1, 0.5, 0.6), ell("#E6C39B", 0, 0.42, 0.34, 0.3),
            circle(BLACK, -0.2, -0.06, 0.06), circle(BLACK, 0.2, -0.06, 0.06), circle(WHITE, -0.18, -0.08, 0.02),
            circle(WHITE, 0.22, -0.08, 0.02), circle(RED, 0, 0.3, 0.15), circle("#FFFFFF99", -0.05, 0.25, 0.04),
            stroke(BLACK, arc_pts(0, 0.44, 0.14, 0.5, math.pi - 0.5, 8), 0.035)]
    return out


def mitten(c=RED, cuff=SNOW):
    return [poly(c, rect_pts(-0.4, -0.5, 0.36, 0.6, 0.34)), ell(c, 0.5, 0.06, 0.2, 0.34, 0.5),
            rr(cuff, -0.48, 0.5, 0.44, 0.92, 0.1), stroke("#00000022", [(-0.3, 0.6), (-0.3, 0.84)], 0.04),
            stroke("#00000022", [(-0.1, 0.6), (-0.1, 0.84)], 0.04), stroke("#00000022", [(0.1, 0.6), (0.1, 0.84)], 0.04),
            stroke("#00000022", [(0.3, 0.6), (0.3, 0.84)], 0.04)] + put(snowflake(WHITE), -0.02, 0.02, 0.24)


def mittens_pair():
    left = put(mitten(), 0, 0, 1)
    mirrored = [(k, c, [-v if i % 2 == 0 else v for i, v in enumerate(vals)] if k != "circle" else [-vals[0], vals[1], vals[2]], *rest)
                for (k, c, vals, *rest) in mitten(GREEN)]
    return put(mirrored, -0.42, 0.12, 0.58, -0.2) + put(left, 0.42, 0.12, 0.58, 0.2) \
        + [stroke("#C9A227", [(-0.5, -0.36), (-0.2, -0.8), (0.2, -0.8), (0.5, -0.36)], 0.035)]


def beanie():
    return [poly(RED, [(-0.7, 0.4), (-0.66, -0.1), (-0.4, -0.5), (0, -0.64), (0.4, -0.5), (0.66, -0.1), (0.7, 0.4)]),
            stroke(WHITE, [(-0.62, 0.04), (-0.42, -0.16), (-0.22, 0.04), (0, -0.16), (0.22, 0.04), (0.42, -0.16), (0.62, 0.04)], 0.07),
            rr(SNOW, -0.8, 0.3, 0.8, 0.72, 0.12), circle(SNOW, 0, -0.74, 0.22),
            stroke("#00000018", [(-0.5, 0.38), (-0.5, 0.64)], 0.04), stroke("#00000018", [(-0.25, 0.38), (-0.25, 0.64)], 0.04),
            stroke("#00000018", [(0, 0.38), (0, 0.64)], 0.04), stroke("#00000018", [(0.25, 0.38), (0.25, 0.64)], 0.04),
            stroke("#00000018", [(0.5, 0.38), (0.5, 0.64)], 0.04)]


def candle():
    return [poly("#FFB52E", [(0, -0.98), (0.16, -0.66), (0.1, -0.48), (0, -0.42), (-0.1, -0.48), (-0.16, -0.66)]),
            poly("#FFE68A", [(0, -0.8), (0.07, -0.62), (0, -0.5), (-0.07, -0.62)]),
            stroke(BLACK, [(0, -0.46), (0, -0.34)], 0.035), rr(RED, -0.24, -0.34, 0.24, 0.62, 0.05),
            poly("#F2646F", [(-0.24, -0.3), (-0.08, -0.3), (-0.1, -0.02), (-0.18, 0.06), (-0.24, -0.04)]),
            rr("#D4AF37", -0.5, 0.58, 0.5, 0.74, 0.07)] + put(holly(), 0, 0.72, 0.42)


def light_string():
    wire = [(-0.98, -0.5)] + [(-0.98 + 1.96 * i / 20, -0.5 + 0.34 * math.sin(math.pi * i / 10) ** 2 * (1 if i < 10 else 1))
                              for i in range(1, 21)]
    out = [stroke("#2D4A3A", wire, 0.045)]
    cols = [RED, GOLD, "#4FC3F7", GREEN, "#FF8FAB"]
    for n, i in enumerate((2, 6, 10, 14, 18)):
        x, y = wire[i]
        out += [rr("#3A3A3A", x - 0.07, y - 0.02, x + 0.07, y + 0.12, 0.02),
                poly(cols[n], [(x - 0.14, y + 0.12), (x + 0.14, y + 0.12), (x + 0.17, y + 0.36), (x, y + 0.66), (x - 0.17, y + 0.36)]),
                circle("#FFFFFF80", x - 0.05, y + 0.26, 0.04)]
    return out


def big_bulb(c):
    return [rr("#3A3A3A", -0.2, -0.92, 0.2, -0.5, 0.05), stroke("#6A6A6A", [(-0.2, -0.78), (0.2, -0.78)], 0.04),
            stroke("#6A6A6A", [(-0.2, -0.64), (0.2, -0.64)], 0.04),
            poly(c, [(-0.3, -0.5), (0.3, -0.5), (0.52, -0.1), (0.46, 0.4), (0, 0.96), (-0.46, 0.4), (-0.52, -0.1)]),
            ell("#FFFFFF80", -0.2, -0.08, 0.09, 0.22, 0.3)] + put([poly("#FFFFFF59", star_pts(0, 0, 1, 0.3, 4, 0))], 0.16, 0.3, 0.16)


def snow_globe():
    return [circle("#CFEAF7", 0, -0.14, 0.76), circle("#E8F6FC", 0, -0.14, 0.68)] + put(tree(), 0, -0.02, 0.44) + [
        poly(SNOW, [(-0.6, 0.3), (-0.3, 0.2), (0, 0.28), (0.3, 0.2), (0.6, 0.3), (0.46, 0.5), (-0.46, 0.5)]),
        circle(WHITE, -0.4, -0.4, 0.04), circle(WHITE, 0.38, -0.5, 0.04), circle(WHITE, 0.46, -0.1, 0.035),
        circle(WHITE, -0.48, -0.06, 0.035), circle(WHITE, -0.12, -0.66, 0.035), circle(WHITE, 0.2, -0.7, 0.03),
        ell("#FFFFFF99", -0.44, -0.5, 0.07, 0.18, 0.7),
        poly(RED, [(-0.56, 0.46), (0.56, 0.46), (0.7, 0.92), (-0.7, 0.92)]), rr("#D4AF37", -0.6, 0.44, 0.6, 0.56, 0.05)]


def cocoa():
    return [stroke(RED, arc_pts(0.5, 0.2, 0.26, -1.3, 1.3, 10), 0.11), rr(RED, -0.56, -0.2, 0.5, 0.82, 0.16),
            ell("#5A3420", -0.03, -0.2, 0.53, 0.14), circle(SNOW, -0.2, -0.24, 0.12), circle(SNOW, 0.06, -0.2, 0.12),
            circle(SNOW, -0.06, -0.32, 0.11), rr(WHITE, -0.56, 0.2, 0.5, 0.34),
            stroke("#FFFFFFB3", [(-0.24, -0.5), (-0.34, -0.66), (-0.2, -0.8), (-0.3, -0.96)], 0.05),
            stroke("#FFFFFFB3", [(0.12, -0.5), (0.02, -0.66), (0.16, -0.8), (0.06, -0.96)], 0.05)] + put(snowflake(WHITE), -0.03, 0.58, 0.16)


def elf_hat():
    return [poly(GREEN, [(-0.64, 0.42), (-0.4, -0.2), (0.0, -0.6), (0.5, -0.8), (0.82, -0.6), (0.6, -0.5), (0.5, -0.1), (0.6, 0.42)]),
            poly(RED, [(-0.82, 0.36), (-0.6, 0.56), (-0.4, 0.38), (-0.2, 0.58), (0, 0.38), (0.2, 0.58), (0.4, 0.38),
                       (0.6, 0.56), (0.78, 0.36), (0.6, 0.2), (-0.64, 0.2)]),
            circle(GOLD, 0.84, -0.56, 0.13), circle("#D49B1E", 0.84, -0.5, 0.04),
            circle(GOLD, -0.6, 0.6, 0.05), circle(GOLD, -0.2, 0.62, 0.05), circle(GOLD, 0.2, 0.62, 0.05), circle(GOLD, 0.6, 0.6, 0.05)]


def sleigh():
    return [stroke("#D4AF37", [(-0.8, 0.5), (-0.6, 0.78), (0.7, 0.78), (0.92, 0.62), (0.92, 0.44)], 0.07),
            stroke("#D4AF37", [(-0.4, 0.42), (-0.4, 0.78)], 0.05), stroke("#D4AF37", [(0.4, 0.42), (0.4, 0.78)], 0.05),
            poly(RED, [(-0.9, -0.5), (-0.66, -0.56), (-0.5, -0.1), (0.3, -0.1), (0.5, -0.34), (0.86, -0.4), (0.78, 0.1),
                       (0.6, 0.46), (-0.6, 0.46), (-0.82, 0.2)]),
            stroke(GOLD, [(-0.86, -0.46), (-0.72, 0.2), (-0.56, 0.36), (0.56, 0.36), (0.72, 0.08), (0.8, -0.32)], 0.05),
            poly("#7A4320", [(-0.44, -0.1), (-0.3, -0.5), (0.1, -0.56), (0.26, -0.1)])] + put(present(GREEN, GOLD), -0.12, -0.5, 0.26)


def penguin():
    return [ell(BLACK, 0, 0.14, 0.56, 0.76), ell(SNOW, 0, 0.3, 0.38, 0.56), ell(BLACK, -0.58, 0.2, 0.12, 0.34, 0.3),
            ell(BLACK, 0.58, 0.2, 0.12, 0.34, -0.3), circle(WHITE, -0.17, -0.24, 0.12), circle(WHITE, 0.17, -0.24, 0.12),
            circle(BLACK, -0.15, -0.22, 0.055), circle(BLACK, 0.15, -0.22, 0.055),
            poly("#F58A1F", [(-0.12, -0.08), (0.12, -0.08), (0, 0.08)]),
            ell("#F58A1F", -0.22, 0.9, 0.2, 0.08), ell("#F58A1F", 0.22, 0.9, 0.2, 0.08),
            rr(RED, -0.46, 0.04, 0.46, 0.2, 0.07), poly(RED, [(0.16, 0.16), (0.36, 0.16), (0.42, 0.56), (0.22, 0.56)]),
            rr(WHITE, -0.46, 0.09, 0.46, 0.13)] + put(santa_hat(), 0.04, -0.66, 0.44, 0.12)


def poinsettia():
    out = []
    for k in range(6):
        a = k * math.pi / 3 + 0.2
        out += _leaf(0.6 * math.cos(a), 0.6 * math.sin(a), 0.4, 0.42, a, "#1E8449" if k % 2 else "#239B56")
    for k in range(6):
        a = k * math.pi / 3 + math.pi / 6 + 0.2
        tip = (0.86 * math.cos(a), 0.86 * math.sin(a))
        out.append(poly(RED, [(0, 0), (0.46 * math.cos(a - 0.5), 0.46 * math.sin(a - 0.5)), tip,
                              (0.46 * math.cos(a + 0.5), 0.46 * math.sin(a + 0.5))]))
        out.append(stroke(DARK_RED, [(0.1 * math.cos(a), 0.1 * math.sin(a)), (0.7 * math.cos(a), 0.7 * math.sin(a))], 0.03))
    for k in range(5):
        a = k * 2 * math.pi / 5
        tip = (0.5 * math.cos(a), 0.5 * math.sin(a))
        out.append(poly("#F2646F", [(0, 0), (0.26 * math.cos(a - 0.5), 0.26 * math.sin(a - 0.5)), tip,
                                    (0.26 * math.cos(a + 0.5), 0.26 * math.sin(a + 0.5))]))
    out += [circle(GOLD, 0, 0, 0.1), circle("#C9A227", -0.05, -0.03, 0.03), circle("#C9A227", 0.05, 0.03, 0.03),
            circle(GREEN, 0.02, -0.06, 0.025)]
    return out


def peppermint():
    out = [poly(SNOW, [(-0.52, 0), (-0.96, -0.3), (-0.84, 0), (-0.96, 0.3)]), poly(SNOW, [(0.52, 0), (0.96, -0.3), (0.84, 0), (0.96, 0.3)]),
           stroke(RED, [(-0.9, -0.22), (-0.66, -0.06)], 0.04), stroke(RED, [(-0.9, 0.22), (-0.66, 0.06)], 0.04),
           stroke(RED, [(0.9, -0.22), (0.66, -0.06)], 0.04), stroke(RED, [(0.9, 0.22), (0.66, 0.06)], 0.04),
           circle(SNOW, 0, 0, 0.6)]
    for k in range(6):
        a0 = k * math.pi / 3
        pts = [(0, 0)]
        for i in range(7):
            t = i / 6
            r = 0.6 * t
            pts.append((r * math.cos(a0 + 0.9 * t), r * math.sin(a0 + 0.9 * t)))
        for i in range(6, -1, -1):
            t = i / 6
            r = 0.6 * t
            pts.append((r * math.cos(a0 + 0.9 * t + 0.5 * t + 0.02), r * math.sin(a0 + 0.9 * t + 0.5 * t + 0.02)))
        out.append(poly(RED, pts))
    out += [stroke("#FFFFFF66", arc_pts(0, 0, 0.5, -2.6, -1.7, 6), 0.06), circle(WHITE, 0, 0, 0.08)]
    return out


def star_cookie():
    return [poly("#B8743A", star_pts(0, 0.03, 0.98, 0.5)), poly(TAN, star_pts(0, 0, 0.92, 0.47)),
            stroke(WHITE, star_pts(0, 0, 0.7, 0.36) + [star_pts(0, 0, 0.7, 0.36)[0]], 0.06),
            circle(RED, 0, -0.34, 0.05), circle(GREEN, 0.32, -0.1, 0.05), circle(RED, 0.2, 0.28, 0.05),
            circle(GREEN, -0.2, 0.28, 0.05), circle(RED, -0.32, -0.1, 0.05), circle(WHITE, 0, 0, 0.08)]


def pudding():
    return [ell("#DCE6F2", 0, 0.78, 0.84, 0.16), poly("#5A3420", arc_pts(0, 0.66, 0.68, math.pi, 2 * math.pi, 20) + [(0.68, 0.7), (-0.68, 0.7)]),
            poly(SNOW, arc_pts(0, 0.66, 0.68, math.pi + 0.5, 2 * math.pi - 0.5, 16)
                 + [(0.56, 0.3), (0.42, 0.18), (0.3, 0.42), (0.14, 0.2), (0, 0.5), (-0.14, 0.2), (-0.3, 0.42), (-0.42, 0.18), (-0.56, 0.3)]),
            circle("#3A2114", -0.4, 0.5, 0.045), circle("#3A2114", 0.36, 0.56, 0.045), circle("#3A2114", 0.1, 0.62, 0.04),
            circle("#3A2114", -0.14, 0.58, 0.04)] + put(holly(), 0, -0.2, 0.36)


def gift_tag():
    return [poly(TAN, [(-0.5, -0.5), (0, -0.92), (0.5, -0.5), (0.5, 0.9), (-0.5, 0.9)]),
            poly("#E3B67E", [(-0.4, -0.44), (0, -0.78), (0.4, -0.44), (0.4, 0.8), (-0.4, 0.8)]),
            circle(WHITE, 0, -0.56, 0.09), stroke(RED, [(0, -0.56), (0.2, -0.86), (0.5, -0.98)], 0.04),
            stroke("#A9773F", [(-0.24, 0.5), (0.24, 0.5)], 0.035), stroke("#A9773F", [(-0.24, 0.66), (0.24, 0.66)], 0.035)] \
        + put(holly(), 0, 0.02, 0.34)


def candy_heart():
    pts = []
    for i in range(40):
        t = 2 * math.pi * i / 40
        x = 16 * math.sin(t) ** 3
        y = -(13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t))
        pts.append((x / 18, y / 18 - 0.06))
    out = [poly(RED, pts)]
    out.append(poly("#FFFFFF33", [(p[0] * 0.8 - 0.06, p[1] * 0.8 - 0.06) for p in pts[20:34]]))
    out += put(snowflake(WHITE), 0, -0.06, 0.34)
    return out


def ice_skate():
    return [poly(SNOW, [(-0.36, -0.9), (0.14, -0.9), (0.16, -0.1), (0.52, 0.12), (0.76, 0.3), (0.78, 0.52), (-0.5, 0.52), (-0.46, 0.0)]),
            rr(RED, -0.42, -0.98, 0.2, -0.74, 0.1), rr("#B9C4CC", -0.52, 0.5, 0.8, 0.6, 0.03),
            stroke("#B9C4CC", [(-0.3, 0.6), (-0.3, 0.76)], 0.05), stroke("#B9C4CC", [(0.5, 0.6), (0.5, 0.76)], 0.05),
            stroke("#8A98A3", [(-0.7, 0.66), (-0.56, 0.8), (0.9, 0.8)], 0.06),
            stroke(RED, [(-0.08, -0.6), (0.14, -0.5)], 0.035), stroke(RED, [(-0.08, -0.42), (0.14, -0.32)], 0.035),
            stroke(RED, [(-0.06, -0.24), (0.16, -0.14)], 0.035), stroke(RED, [(0.06, -0.02), (0.3, 0.04)], 0.035)]


def pine_branch():
    out = [stroke(BROWN, [(-0.9, 0.5), (0.9, -0.5)], 0.06)]
    for i in range(11):
        t = -0.82 + 1.64 * i / 10
        x, y = t, -t * 0.5556
        for side in (1, -1):
            a = math.atan2(-0.5, 0.9) + side * 1.1
            ln = 0.42 - 0.02 * abs(i - 5)
            out.append(stroke("#1E8449" if (i + side) % 2 else "#2A9A5E", [(x, y), (x + ln * math.cos(a) + 0.12, y + ln * math.sin(a))], 0.045))
    out += [circle(RED, -0.5, 0.42, 0.1), circle("#E03145", -0.32, 0.36, 0.1), circle("#FFFFFF80", -0.53, 0.39, 0.03)]
    return out


def crescent_moon():
    outer = arc_pts(0, 0, 0.82, math.pi * 0.38, math.pi * 1.62, 28)
    inner = arc_pts(0.34, 0, 0.66, math.pi * 1.46, math.pi * 0.54, 24)
    return [poly("#FFE08A", outer + inner), poly(GOLD, star_pts(0.52, -0.5, 0.2, 0.085)),
            poly("#FFE9A8", star_pts(0.74, 0.14, 0.12, 0.05)), poly("#FFE9A8", star_pts(0.42, 0.56, 0.11, 0.04, 4, 0)),
            circle("#F2C14E66", -0.4, 0.3, 0.07), circle("#F2C14E66", -0.52, -0.1, 0.05)]


def cracker():
    return [poly(RED, [(-0.44, -0.3), (0.44, -0.3), (0.44, 0.3), (-0.44, 0.3)]),
            poly(GREEN, [(-0.44, -0.2), (-0.62, 0), (-0.44, 0.2)]), poly(GREEN, [(0.44, -0.2), (0.62, 0), (0.44, 0.2)]),
            poly(RED, [(-0.62, 0), (-0.96, -0.36), (-0.96, 0.36)]), poly(RED, [(0.62, 0), (0.96, -0.36), (0.96, 0.36)]),
            stroke(GOLD, [(-0.52, -0.22), (-0.52, 0.22)], 0.05), stroke(GOLD, [(0.52, -0.22), (0.52, 0.22)], 0.05),
            stroke(GOLD, [(-0.28, -0.3), (-0.28, 0.3)], 0.05), stroke(GOLD, [(0.28, -0.3), (0.28, 0.3)], 0.05),
            stroke(WHITE, [(-0.94, -0.2), (-0.86, -0.08), (-0.94, 0.04), (-0.86, 0.16)], 0.03),
            stroke(WHITE, [(0.94, -0.2), (0.86, -0.08), (0.94, 0.04), (0.86, 0.16)], 0.03),
            poly(GOLD, star_pts(0, 0, 0.2, 0.085))]


def drum():
    return [rr(RED, -0.6, -0.3, 0.6, 0.6), ell(RED, 0, 0.6, 0.6, 0.18), ell("#F4E6C8", 0, -0.3, 0.6, 0.18),
            stroke(GOLD, ellipse_pts(0, -0.3, 0.6, 0.18) + [(0.6, -0.3)], 0.06),
            stroke(GOLD, [(0.6 * math.cos(math.pi * i / 12), 0.6 + 0.18 * math.sin(math.pi * i / 12)) for i in range(13)], 0.06),
            stroke(GOLD, [(-0.6, -0.26), (-0.36, 0.72), (-0.1, -0.12), (0.14, 0.76), (0.38, -0.14), (0.6, 0.62)], 0.04),
            stroke(BROWN, [(-0.5, -0.9), (0.1, -0.36)], 0.06), stroke(BROWN, [(0.5, -0.9), (-0.1, -0.36)], 0.06),
            circle(TAN, -0.5, -0.9, 0.08), circle(TAN, 0.5, -0.9, 0.08)]


def nutcracker():
    return [rr(BLACK, -0.3, -0.98, 0.3, -0.52, 0.04), rr(GOLD, -0.3, -0.62, 0.3, -0.54), poly(GOLD, star_pts(0, -0.78, 0.1, 0.045)),
            rr(SKIN, -0.26, -0.52, 0.26, -0.1, 0.06), rr(SNOW, -0.3, -0.56, -0.2, -0.2, 0.04), rr(SNOW, 0.2, -0.56, 0.3, -0.2, 0.04),
            circle(BLACK, -0.1, -0.38, 0.035), circle(BLACK, 0.1, -0.38, 0.035), rr(BLACK, -0.16, -0.3, 0.16, -0.25, 0.02),
            rr(SNOW, -0.14, -0.22, 0.14, -0.06, 0.05), rr(WHITE, -0.1, -0.24, 0.1, -0.17),
            rr(RED, -0.36, -0.1, 0.36, 0.5, 0.05), rr(RED, -0.58, -0.08, -0.38, 0.4, 0.07), rr(RED, 0.38, -0.08, 0.58, 0.4, 0.07),
            circle(SKIN, -0.48, 0.44, 0.08), circle(SKIN, 0.48, 0.44, 0.08),
            rr(GOLD, -0.36, 0.2, 0.36, 0.3), circle(GOLD, 0, -0.0, 0.035), circle(GOLD, 0, 0.12, 0.035),
            stroke(GOLD, [(-0.36, -0.08), (0, 0.2), (0.36, -0.08)], 0.035),
            rr("#1D3557", -0.3, 0.5, -0.04, 0.84), rr("#1D3557", 0.04, 0.5, 0.3, 0.84), rr(BLACK, -0.36, 0.8, -0.02, 0.96, 0.04),
            rr(BLACK, 0.02, 0.8, 0.36, 0.96, 0.04)]


def milk_cookies():
    return [poly("#DCEAF2", [(-0.7, -0.6), (-0.06, -0.6), (-0.14, 0.86), (-0.62, 0.86)]),
            poly(WHITE, [(-0.66, -0.36), (-0.1, -0.36), (-0.17, 0.8), (-0.59, 0.8)]),
            stroke("#FFFFFF", [(-0.7, -0.6), (-0.06, -0.6)], 0.05),
            stroke(RED, [(-0.2, -0.36), (0.04, -0.96)], 0.07), stroke(WHITE, [(-0.2, -0.36), (0.04, -0.96)], 0.07, 0.09),
            circle("#B8743A", 0.44, 0.44, 0.44), circle(TAN, 0.42, 0.42, 0.42),
            circle("#5A3420", 0.24, 0.26, 0.07), circle("#5A3420", 0.56, 0.24, 0.07), circle("#5A3420", 0.4, 0.5, 0.07),
            circle("#5A3420", 0.66, 0.54, 0.06), circle("#5A3420", 0.22, 0.6, 0.06), circle("#5A3420", 0.46, 0.72, 0.05)]


def lollipop():
    out = [stroke(SNOW, [(0, 0.2), (0, 0.98)], 0.1), circle(SNOW, 0, -0.26, 0.66)]
    pts = []
    for i in range(60):
        t = i / 59
        a = t * 4.5 * math.pi
        pts.append((0.6 * t * math.cos(a), -0.26 + 0.6 * t * math.sin(a)))
    out.append(stroke(RED, pts, 0.13))
    out.append(stroke(GREEN, [(p[0] * 0.999, p[1]) for p in pts[::1]][30:], 0.04))
    out.append(stroke("#FFFFFF80", arc_pts(0, -0.26, 0.54, -2.5, -1.8, 6), 0.06))
    out += put(bow(), 0, 0.5, 0.24)
    return out


def santa_button():
    return [circle(DARK_RED, 0, 0.03, 0.92), circle(RED, 0, 0, 0.9), rr(BLACK, -0.9, -0.16, 0.9, 0.16),
            rr(GOLD, -0.3, -0.26, 0.3, 0.26, 0.06), rr(BLACK, -0.18, -0.14, 0.18, 0.14, 0.03), rr(GOLD, -0.04, -0.14, 0.2, -0.0, 0.02),
            circle(SNOW, 0, -0.56, 0.07), circle(SNOW, 0, 0.56, 0.07), ell("#FFFFFF33", -0.42, -0.5, 0.26, 0.12, -0.6)]


def santa_boot():
    return [poly(BLACK, [(-0.34, -0.5), (0.3, -0.5), (0.3, 0.2), (0.62, 0.34), (0.8, 0.56), (0.8, 0.84), (-0.4, 0.84), (-0.4, 0.2)]),
            rr("#4A4A4A", -0.44, 0.78, 0.84, 0.94, 0.05), rr(SNOW, -0.48, -0.86, 0.44, -0.44, 0.16),
            rr(GOLD, -0.42, 0.06, 0.34, 0.2), rr(BLACK, -0.14, 0.09, 0.06, 0.17), stroke("#FFFFFF33", [(-0.22, -0.34), (-0.22, 0.0)], 0.06)]


def snow_cloud():
    out = [circle(SNOW, -0.42, -0.2, 0.32), circle(SNOW, 0, -0.38, 0.42), circle(SNOW, 0.44, -0.2, 0.3), rr(SNOW, -0.7, -0.22, 0.72, 0.1, 0.16)]
    for (x, y, s) in ((-0.5, 0.42, 0.16), (0, 0.5, 0.2), (0.5, 0.4, 0.16), (-0.24, 0.8, 0.13), (0.28, 0.8, 0.14)):
        out += put(snowflake(ICE), x, y, s)
    return out


def angel():
    return [ell("#FFE9A8", -0.5, -0.06, 0.4, 0.2, -0.5), ell("#FFE9A8", 0.5, -0.06, 0.4, 0.2, 0.5),
            ell(WHITE, -0.46, -0.04, 0.3, 0.13, -0.5), ell(WHITE, 0.46, -0.04, 0.3, 0.13, 0.5),
            poly(SNOW, [(0, -0.3), (0.5, 0.9), (-0.5, 0.9)]), poly("#DCEAF2", [(0, 0.2), (0.18, 0.9), (-0.18, 0.9)]),
            circle(SKIN, 0, -0.42, 0.24), poly(GOLD, arc_pts(0, -0.44, 0.26, math.pi, 2 * math.pi, 10) + [(0.2, -0.36), (-0.2, -0.36)]),
            stroke(GOLD, ellipse_pts(0, -0.82, 0.24, 0.07) + [(0.24, -0.82)], 0.045),
            circle(BLACK, -0.08, -0.4, 0.025), circle(BLACK, 0.08, -0.4, 0.025), circle("#F28B8299", -0.14, -0.32, 0.04),
            circle("#F28B8299", 0.14, -0.32, 0.04), poly(GOLD, star_pts(0, 0.1, 0.12, 0.05))]


def teddy():
    return [circle("#A8703A", -0.44, -0.6, 0.2), circle("#A8703A", 0.44, -0.6, 0.2), circle("#E6C39B", -0.44, -0.6, 0.1),
            circle("#E6C39B", 0.44, -0.6, 0.1), ell("#A8703A", 0, 0.44, 0.5, 0.52), ell("#E6C39B", 0, 0.5, 0.3, 0.34),
            ell("#A8703A", -0.54, 0.26, 0.16, 0.3, 0.5), ell("#A8703A", 0.54, 0.26, 0.16, 0.3, -0.5),
            ell("#A8703A", -0.3, 0.86, 0.2, 0.14), ell("#A8703A", 0.3, 0.86, 0.2, 0.14),
            circle("#B87D45", 0, -0.3, 0.5), ell("#E6C39B", 0, -0.16, 0.22, 0.17), circle(BLACK, -0.18, -0.38, 0.05),
            circle(BLACK, 0.18, -0.38, 0.05), ell(BLACK, 0, -0.22, 0.07, 0.05),
            rr(RED, -0.4, 0.06, 0.4, 0.2, 0.07), poly(RED, [(0.1, 0.16), (0.3, 0.16), (0.36, 0.54), (0.16, 0.54)]),
            rr(WHITE, -0.4, 0.11, 0.4, 0.15)]


# ----------------------------------------------------------------------------- the cheeky pack's drawings

PINK, HOT, BLUSH, LACE, NUDE, HAIR = "#FF6FA8", "#E91E63", "#FFC2D6", "#1C1C1E", "#F3C6A5", "#5A3420"


def flip(shapes):
    """The same drawing mirrored left to right."""
    out = []
    for (k, c, vals, *rest) in shapes:
        if k == "circle":
            out.append((k, c, [-vals[0], vals[1], vals[2]], *rest))
        else:
            out.append((k, c, [-v if i % 2 == 0 else v for i, v in enumerate(vals)], *rest))
    return out


def heart_pts(cx=0.0, cy=0.0, s=1.0, n=40):
    pts = []
    for i in range(n):
        t = 2 * math.pi * i / n
        x = 16 * math.sin(t) ** 3
        y = -(13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t))
        pts.append((cx + s * x / 18, cy + s * (y / 18 - 0.06)))
    return pts


def twinkle(c, x, y, s):
    return [poly(c, star_pts(x, y, s, s * 0.24, 4, -math.pi / 2))]


def bra(c=PINK, trim=BLUSH, tie=HOT):
    out = []
    for sx in (-1, 1):
        cup = [(sx * 0.04, 0.02)] + [(sx * (0.4 + 0.36 * math.cos(a)), 0.02 + 0.44 * math.sin(a))
                                     for a in [math.pi * i / 14 for i in range(15)]][::-1] + [(sx * 0.62, -0.42)]
        out.append(stroke(c, [(sx * 0.62, -0.4), (sx * 0.56, -0.96)], 0.06))
        out.append(poly(c, cup))
        out.append(stroke(trim, [(sx * 0.06, 0.0), (sx * 0.34, -0.2), (sx * 0.6, -0.4)], 0.07, 0.05))
        out.append(ell("#FFFFFF40", sx * 0.34, 0.18, 0.12, 0.2, sx * 0.5))
        out.append(stroke(c, [(sx * 0.74, 0.1), (sx * 0.98, 0.04)], 0.14))
    out += put(bow(tie, tie), 0, 0.04, 0.14)
    return out


def thong(c=PINK, trim=BLUSH, tie=HOT):
    band = [(-0.92, -0.42), (-0.5, -0.3), (0, -0.26), (0.5, -0.3), (0.92, -0.42)]
    return [stroke(c, band, 0.12),
            poly(c, [(-0.5, -0.3), (0.5, -0.3), (0.1, 0.78), (-0.1, 0.78)]),
            stroke(trim, [(-0.86, -0.42), (-0.5, -0.31), (0, -0.27), (0.5, -0.31), (0.86, -0.42)], 0.05, 0.05),
            poly("#FFFFFF33", [(-0.3, -0.2), (-0.08, -0.2), (-0.04, 0.4)])] + put(bow(tie, tie), 0, -0.28, 0.15)


# --- lace, prints and swimwear

def _inside(x, y, pts):
    hit = False
    for i in range(len(pts)):
        (x0, y0), (x1, y1) = pts[i], pts[(i + 1) % len(pts)]
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


def _spots(pts, step, room):
    """Places inside a shape, in staggered rows `step` apart, each with `room` clear on every side."""
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    out, row, y = [], 0, min(ys) + step / 2
    while y < max(ys):
        x = min(xs) + (step / 2 if row % 2 else step)
        while x < max(xs):
            if all(_inside(x + dx, y + dy, pts) for dx, dy in ((room, 0), (-room, 0), (0, room), (0, -room))):
                out.append((x, y))
            x += step
        y += step * 0.86
        row += 1
    return out


def lace(pts, c, step=0.125, r=0.046):
    """A lace pattern over a shape: small rings with a dot in each, in staggered rows."""
    out = []
    for (x, y) in _spots(pts, step, r * 1.15):
        ring = ellipse_pts(x, y, r, r, 0.0, 8)
        out += [stroke(c, ring + [ring[0]], 0.016), circle(c, x, y, r * 0.3)]
    return out


def dotted(pts, c, step=0.16, r=0.035):
    return [circle(c, x, y, r) for (x, y) in _spots(pts, step, r * 1.2)]


def scallops(c, path, r=0.04):
    """A scalloped edge: half-moons along a line (drawn before the piece they trim, so only the outer half shows)."""
    out = []
    for (x0, y0), (x1, y1) in zip(path, path[1:]):
        n = max(1, round(math.hypot(x1 - x0, y1 - y0) / (r * 1.7)))
        for k in range(n + 1):
            out.append(circle(c, x0 + (x1 - x0) * k / n, y0 + (y1 - y0) * k / n, r))
    return out


def _cup(sx):
    return [(sx * 0.04, 0.02)] + [(sx * (0.4 + 0.36 * math.cos(a)), 0.02 + 0.44 * math.sin(a))
                                  for a in [math.pi * i / 14 for i in range(15)]][::-1] + [(sx * 0.62, -0.42)]


def lace_bra(c, web, tie, dots=False):
    """A bra in `c` with scalloped edges and a lace (or polka-dot) pattern in `web` over the cups."""
    out = []
    for sx in (-1, 1):
        under = [(sx * (0.4 + 0.38 * math.cos(a)), 0.03 + 0.46 * math.sin(a)) for a in [0.25 + (math.pi - 0.5) * i / 8 for i in range(9)]]
        out.append(stroke(c, [(sx * 0.62, -0.4), (sx * 0.56, -0.96)], 0.05))
        if not dots:
            out += scallops(c, [(sx * 0.07, -0.01), (sx * 0.61, -0.43)], 0.042) + scallops(c, under, 0.036)
        out.append(stroke(c, [(sx * 0.74, 0.1), (sx * 0.98, 0.04)], 0.14))
        out.append(poly(c, _cup(sx)))
        out += dotted(_cup(sx), web) if dots else lace(_cup(sx), web)
    return out + put(bow(tie, tie), 0, 0.04, 0.14)


THONG_FRONT = [(-0.5, -0.3), (0.5, -0.3), (0.1, 0.78), (-0.1, 0.78)]


def lace_thong(c, web, tie, dots=False):
    band = [(-0.92, -0.42), (-0.5, -0.3), (0, -0.26), (0.5, -0.3), (0.92, -0.42)]
    out = [] if dots else scallops(c, [(x, y - 0.05) for (x, y) in band], 0.04)
    out += [stroke(c, band, 0.12), poly(c, THONG_FRONT)]
    out += dotted(THONG_FRONT, web, 0.15, 0.032) if dots else lace(THONG_FRONT, web, 0.12, 0.044)
    return out + put(bow(tie, tie), 0, -0.28, 0.15)


def lace_set(c, web, tie, spark=GOLD):
    return put(lace_bra(c, web, tie), 0, -0.4, 0.62) + put(lace_thong(c, web, tie), 0, 0.52, 0.56) \
        + twinkle(spark, 0.78, -0.02, 0.16) + twinkle(spark, -0.8, 0.3, 0.12)


def bralette(c, web, tie):
    """A soft triangle bralette: two lace triangles on a scalloped band."""
    out = scallops(c, [(-0.84, 0.36), (0.84, 0.36)], 0.045)
    for sx in (-1, 1):
        tri = [(sx * 0.05, 0.22), (sx * 0.4, -0.5), (sx * 0.82, 0.22)]
        out.append(stroke(c, [(sx * 0.4, -0.48), (sx * 0.34, -0.97)], 0.045))
        out += scallops(c, [tri[0], tri[1]], 0.036)
        out.append(poly(c, tri))
        out += lace(tri, web, 0.12, 0.044)
    return out + [rr(c, -0.86, 0.2, 0.86, 0.36, 0.04), stroke(web, [(-0.8, 0.28), (0.8, 0.28)], 0.03, 0.05)] + put(bow(tie, tie), 0, 0.2, 0.12)


def bikini_top(c, string, web=None, dots=False):
    """A string triangle top: halter strings to a knot at the neck, one string across beneath, tied at the sides."""
    out = [stroke(string, [(-0.4, -0.34), (-0.1, -0.86), (0, -0.94), (0.1, -0.86), (0.4, -0.34)], 0.04),
           stroke(string, [(-0.96, 0.42), (-0.6, 0.46), (0, 0.44), (0.6, 0.46), (0.96, 0.42)], 0.04)]
    for sx in (-1, 1):
        tri = [(sx * 0.06, 0.44), (sx * 0.4, -0.36), (sx * 0.8, 0.44)]
        out.append(poly(c, tri))
        if web:
            out += dotted(tri, web) if dots else [stroke(web, [(sx * 0.4, -0.3), (sx * 0.43, 0.42)], 0.05),
                                                 stroke(web, [(sx * 0.3, -0.1), (sx * 0.2, 0.42)], 0.05),
                                                 stroke(web, [(sx * 0.5, -0.1), (sx * 0.66, 0.42)], 0.05)]
        out.append(poly("#FFFFFF33", [(sx * 0.36, -0.2), (sx * 0.44, -0.2), (sx * 0.62, 0.3), (sx * 0.5, 0.3)]))
        out += [stroke(string, [(sx * 0.96, 0.42), (sx * 0.9, 0.62)], 0.035), stroke(string, [(sx * 0.96, 0.42), (sx * 1.0, 0.6)], 0.035)]
    return out + [circle(string, 0, -0.92, 0.05)]


BIKINI_FRONT = [(-0.72, -0.3), (0.72, -0.3), (0.64, -0.08), (0.36, 0.3), (0.16, 0.72), (-0.16, 0.72), (-0.36, 0.3), (-0.64, -0.08)]


def bikini_bottom(c, string, web=None, dots=False):
    """Side-tie bikini bottoms."""
    out = [poly(c, BIKINI_FRONT)]
    if web:
        out += dotted(BIKINI_FRONT, web) if dots else [stroke(web, [(-0.66, -0.2), (0.66, -0.2)], 0.07)]
    out.append(poly("#FFFFFF2E", [(-0.4, -0.18), (-0.2, -0.18), (-0.06, 0.5), (-0.12, 0.5)]))
    for sx in (-1, 1):
        x, y = sx * 0.74, -0.24
        out += [stroke(string, ellipse_pts(x + sx * 0.1, y - 0.1, 0.1, 0.06, sx * -0.6) + [(x, y)], 0.035),
                stroke(string, ellipse_pts(x + sx * 0.12, y + 0.06, 0.1, 0.06, sx * 0.5) + [(x, y)], 0.035),
                stroke(string, [(x, y), (x + sx * 0.1, y + 0.3)], 0.035), stroke(string, [(x, y), (x + sx * 0.2, y + 0.24)], 0.035),
                circle(string, x, y, 0.045)]
    return out


def bikini_set(c, string, web=None, dots=False):
    return put(bikini_top(c, string, web, dots), 0, -0.44, 0.56) + put(bikini_bottom(c, string, web, dots), 0, 0.56, 0.54)


SUIT = [(0.0, -0.4), (0.14, -0.44), (0.24, -0.6), (0.27, -0.94), (0.41, -0.94), (0.43, -0.52), (0.56, -0.3), (0.45, 0.1), (0.6, 0.42),
        (0.36, 0.62), (0.13, 0.94)]


def swimsuit(c, web, belt=None, dots=False):
    """A one-piece: scoop neck, shoulder straps, high-cut legs."""
    body = SUIT + [(-x, y) for (x, y) in SUIT[:0:-1]]
    out = [poly(c, body)]
    if dots:
        out += dotted(body, web, 0.17, 0.036)
    else:
        for sx in (-1, 1):
            out.append(stroke(web, [(sx * 0.5, -0.3), (sx * 0.4, 0.1), (sx * 0.52, 0.4)], 0.06))
    if belt:
        out += [stroke(belt, [(-0.44, 0.1), (0.44, 0.1)], 0.08), rr(GOLD, -0.07, 0.04, 0.07, 0.16, 0.02)]
    return out + [poly("#FFFFFF2E", [(-0.3, -0.3), (-0.18, -0.34), (-0.2, 0.3), (-0.3, 0.3)])]


def retro_set(c, web):
    """A fifties two-piece: a sweetheart top and high-waisted bottoms, in polka dots."""
    top = [(0.0, -0.5), (0.2, -0.72), (0.5, -0.74), (0.72, -0.56), (0.7, -0.24), (0.0, -0.2), (-0.7, -0.24), (-0.72, -0.56),
           (-0.5, -0.74), (-0.2, -0.72)]
    pants = [(-0.66, 0.06), (0.66, 0.06), (0.72, 0.5), (0.4, 0.62), (0.14, 0.94), (-0.14, 0.94), (-0.4, 0.62), (-0.72, 0.5)]
    out = [poly(c, top), poly(c, pants)]
    out += dotted(top, web, 0.15, 0.032) + dotted(pants, web, 0.15, 0.032)
    return out + [rr(web, -0.66, 0.06, 0.66, 0.15, 0.02)] + put(bow(web, web), 0, -0.34, 0.12)


def bandeau_set(c, stripe, string):
    """A striped bandeau top and matching bottoms."""
    out = [rr(c, -0.74, -0.78, 0.74, -0.3, 0.14)]
    for k in range(5):
        x = -0.6 + 0.27 * k
        out.append(rr(stripe, x, -0.78, x + 0.13, -0.3))
    out += [rr(c, -0.1, -0.84, 0.1, -0.24, 0.06), stroke(string, [(-0.1, -0.54), (0.1, -0.54)], 0.03)]
    return out + put(bikini_bottom(c, string, stripe), 0, 0.5, 0.56)


def lingerie_set():
    return put(bra(), 0, -0.4, 0.62) + put(thong(), 0, 0.52, 0.56) + twinkle(GOLD, 0.78, -0.02, 0.16) + twinkle(GOLD, -0.8, 0.3, 0.12)


def lips(c=RED, dark=DARK_RED, gloss=True):
    upper = [(-0.92, 0.0), (-0.5, -0.4), (-0.18, -0.5), (0, -0.36), (0.18, -0.5), (0.5, -0.4), (0.92, 0.0),
             (0.4, 0.0), (0, 0.07), (-0.4, 0.0)]
    lower = [(-0.92, 0.0), (-0.4, 0.07), (0, 0.14), (0.4, 0.07), (0.92, 0.0), (0.56, 0.42), (0.2, 0.58), (-0.2, 0.58),
             (-0.56, 0.42)]
    out = [poly(c, upper), poly(c, lower), stroke(dark, [(-0.92, 0.0), (-0.4, 0.04), (0, 0.1), (0.4, 0.04), (0.92, 0.0)], 0.04)]
    if gloss:
        out += [ell("#FFFFFF73", 0.24, 0.34, 0.2, 0.07, -0.2), ell("#FFFFFF59", -0.3, -0.28, 0.14, 0.05, -0.5)]
    return out


def kiss_print():
    out = lips(HOT, "#B0124A", gloss=False)
    for x in (-0.5, -0.25, 0.0, 0.25, 0.5):
        out.append(stroke("#FFFFFF59", [(x, -0.3 + abs(x) * 0.3), (x * 1.04, -0.1)], 0.035))
        out.append(stroke("#FFFFFF59", [(x, 0.2), (x * 0.92, 0.46 - abs(x) * 0.2)], 0.035))
    return out


def blowing_kiss():
    out = [ell(HAIR, 0, 0.0, 0.74, 0.86), ell(HAIR, -0.5, 0.52, 0.3, 0.44, 0.2), ell(HAIR, 0.5, 0.52, 0.3, 0.44, -0.2),
           ell(NUDE, 0, 0.08, 0.5, 0.6),
           poly(HAIR, [(-0.52, 0.0), (-0.4, -0.5), (0.1, -0.62), (0.52, -0.36), (0.5, 0.0), (0.3, -0.3), (-0.2, -0.36)]),
           stroke(LACE, arc_pts(-0.22, 0.04, 0.12, 0.25, math.pi - 0.25, 8), 0.045),
           stroke(LACE, arc_pts(0.22, 0.04, 0.12, 0.25, math.pi - 0.25, 8), 0.045)]
    for sx in (-1, 1):
        for dx, a in ((-0.1, 2.3), (0.0, 1.57), (0.1, 0.85)):
            x, y = sx * 0.22 + dx, 0.14
            out.append(stroke(LACE, [(x, y), (x + 0.07 * math.cos(a), y + 0.07 * math.sin(a))], 0.03))
        out.append(circle("#FF8FAB80", sx * 0.3, 0.3, 0.1))
        out.append(stroke(GOLD, ellipse_pts(sx * 0.52, 0.42, 0.07, 0.1) + [(sx * 0.52 + 0.07, 0.42)], 0.035))
    out += [poly(HOT, heart_pts(0, 0.47, 0.1)), circle("#FFFFFF80", -0.03, 0.44, 0.02)]
    out += [poly(HOT, heart_pts(0.66, -0.18, 0.2)), poly(PINK, heart_pts(0.86, -0.62, 0.13)), poly(HOT, heart_pts(0.5, -0.7, 0.09))]
    out += twinkle(GOLD, -0.78, -0.56, 0.14) + twinkle(GOLD, 0.9, 0.2, 0.1)
    return out


def _hair_back(style, hair, tie):
    """The hair behind the head, by style."""
    if style == "long":
        return [ell(hair, 0, 0.0, 0.74, 0.86), ell(hair, -0.5, 0.52, 0.3, 0.44, 0.2), ell(hair, 0.5, 0.52, 0.3, 0.44, -0.2)]
    if style == "waves":
        out = [ell(hair, 0, -0.04, 0.72, 0.8)]
        for i, y in enumerate((0.26, 0.52, 0.76)):
            for sx in (-1, 1):
                out.append(circle(hair, sx * (0.63 - 0.06 * i), y, 0.22))
        return out
    if style == "bob":
        return [ell(hair, 0, -0.06, 0.72, 0.72), rr(hair, -0.72, -0.06, 0.72, 0.52, 0.2)]
    if style == "straight":
        return [ell(hair, 0, -0.04, 0.7, 0.78), poly(hair, [(-0.7, -0.04), (0.7, -0.04), (0.6, 0.94), (0.3, 0.86), (-0.3, 0.86),
                                                          (-0.6, 0.94)])]
    if style == "pigtails":
        out = []
        for sx in (-1, 1):
            out += [ell(hair, sx * 0.82, 0.24, 0.2, 0.46, -sx * 0.22), circle(tie, sx * 0.66, -0.16, 0.09)]
        return out + [ell(hair, 0, -0.04, 0.62, 0.7)]
    if style == "puffs":
        out = []
        for sx in (-1, 1):
            for (dx, dy, r) in ((0.6, -0.56, 0.3), (0.78, -0.4, 0.2), (0.42, -0.78, 0.2), (0.74, -0.74, 0.18)):
                out.append(circle(hair, sx * dx, dy, r))
        return out + [ell(hair, 0, -0.04, 0.6, 0.68)]
    if style == "buns":
        return [circle(hair, -0.44, -0.72, 0.25), circle(hair, 0.44, -0.72, 0.25), ell(hair, 0, -0.04, 0.63, 0.7),
                ell(hair, -0.52, 0.42, 0.16, 0.3, 0.15), ell(hair, 0.52, 0.42, 0.16, 0.3, -0.15)]
    if style == "ponytail":
        return [ell(hair, 0.66, -0.46, 0.2, 0.5, -0.75), ell(hair, 0.9, -0.02, 0.16, 0.34, -0.1), circle(tie, 0.34, -0.68, 0.1),
                ell(hair, 0, -0.04, 0.6, 0.68)]
    return [ell(hair, 0, -0.04, 0.62, 0.7)]


def _hair_front(style, hair):
    """The hair over the forehead, by style."""
    part = [(-0.53, 0.08), (-0.47, -0.42), (0.0, -0.59), (0.0, -0.43), (-0.2, -0.35), (-0.38, -0.18)]
    if style == "swept":
        return [poly(hair, [(-0.52, 0.0), (-0.4, -0.5), (0.1, -0.62), (0.52, -0.36), (0.5, 0.0), (0.3, -0.3), (-0.2, -0.36)])]
    if style == "part":
        return [poly(hair, part), poly(hair, [(-x, y) for (x, y) in part])]
    if style == "bangs":
        return [poly(hair, [(-0.53, 0.04), (-0.47, -0.44), (0, -0.58), (0.47, -0.44), (0.53, 0.04), (0.44, -0.13), (0.22, -0.17),
                            (0, -0.14), (-0.22, -0.17), (-0.44, -0.13)])]
    return [ell(hair, 0, -0.41, 0.46, 0.19)]


def _eye_shut(x):
    """An eye closed in a wink: a curve with three lashes under it."""
    out = [stroke(LACE, arc_pts(x, 0.02, 0.12, 0.25, math.pi - 0.25, 8), 0.045)]
    for dx, a in ((-0.1, 2.3), (0.0, 1.57), (0.1, 0.85)):
        px, py = x + dx, 0.12
        out.append(stroke(LACE, [(px, py), (px + 0.07 * math.cos(a), py + 0.07 * math.sin(a))], 0.03))
    return out


def _eye_open(x, iris):
    """An open eye with a lash line that flicks outward."""
    sx = 1 if x > 0 else -1
    return [ell(WHITE, x, 0.05, 0.105, 0.115), circle(iris, x + 0.005, 0.06, 0.078), circle(LACE, x + 0.005, 0.06, 0.04),
            circle(WHITE, x - 0.025, 0.03, 0.024),
            stroke(LACE, arc_pts(x, 0.07, 0.13, math.pi + (0.3 if sx > 0 else 0.25), 2 * math.pi - (0.25 if sx > 0 else 0.3), 8), 0.042),
            stroke(LACE, [(x + sx * 0.11, 0.0), (x + sx * 0.18, -0.07)], 0.034)]


def _eye_squeezed(x):
    """An eye screwed shut in a laugh: a caret pointing at the nose."""
    sx = 1 if x > 0 else -1
    return [stroke(LACE, [(x + sx * 0.11, -0.04), (x - sx * 0.09, 0.05), (x + sx * 0.11, 0.13)], 0.045)]


def _tongue_out(lip, lean=0.0):
    """An open, laughing mouth with the tongue hanging out over the lower lip."""
    mouth = [(0.19 * math.cos(a), 0.37 + 0.2 * math.sin(a)) for a in [math.pi * i / 14 for i in range(15)]]
    return [poly("#7A1024", mouth), rr(WHITE, -0.13, 0.37, 0.13, 0.42, 0.02), stroke(lip, mouth + [mouth[0]], 0.04),
            ell("#FF7096", 0.05 * lean, 0.56, 0.1, 0.14, 0.22 * lean),
            stroke("#E04870", [(0.03 * lean, 0.49), (0.06 * lean, 0.62)], 0.022),
            ell("#FFFFFF59", 0.05 * lean - 0.04, 0.6, 0.025, 0.04, 0.22 * lean)]


def kiss_girl(skin, hair, back, front, iris="#4A7BD0", lip=HOT, tie=PINK, hearts=(HOT, PINK), blush="#FF8FAB80",
              extras=(), mirror=False, mouth="kiss", eyes="wink", lean=1.0):
    """A girl's face. As drawn first: winking and blowing a kiss — one eye shut with lashes, the other open,
    puckered lips, hearts flying off. With `mouth="tongue"`: mouth open, tongue out, sparkles instead of hearts,
    and `eyes` one of "wink", "open" (both) or "squeezed" (both screwed shut)."""
    out = _hair_back(back, hair, tie)
    if "horns" in extras:
        for sx in (-1, 1):
            out.append(poly(RED, [(sx * 0.5, -0.56), (sx * 0.66, -1.0), (sx * 0.24, -0.72)]))
    out.append(ell(skin, 0, 0.08, 0.5, 0.6))
    out += _hair_front(front, hair)
    if "headband" in extras:
        out.append(stroke(tie, arc_pts(0, 0.02, 0.6, math.pi + 0.62, 2 * math.pi - 0.62, 12), 0.08))
    if eyes == "open":
        out += _eye_open(-0.22, iris) + _eye_open(0.22, iris)
    elif eyes == "squeezed":
        out += _eye_squeezed(-0.22) + _eye_squeezed(0.22)
    else:                                       # the winking eye (left) and the open one (right)
        out += _eye_shut(-0.22) + _eye_open(0.22, iris)
    if front != "bangs":
        left = [(-0.35, -0.2), (-0.23, -0.25), (-0.11, -0.2)] if eyes == "open" else [(-0.33, -0.14), (-0.22, -0.18), (-0.11, -0.15)]
        out += [stroke(hair, left, 0.032), stroke(hair, [(0.11, -0.2), (0.23, -0.25), (0.35, -0.2)], 0.032)]
    if "freckles" in extras:
        for (x, y) in ((-0.3, 0.22), (-0.2, 0.25), (-0.25, 0.3), (0.3, 0.22), (0.2, 0.25), (0.25, 0.3), (0.0, 0.24)):
            out.append(circle("#C4764E", x, y, 0.017))
    out += [circle(blush, -0.31, 0.31, 0.1), circle(blush, 0.31, 0.31, 0.1)]
    if mouth == "tongue":
        out += _tongue_out(lip, lean)
    else:
        out += [poly(lip, heart_pts(0, 0.47, 0.105)), circle("#FFFFFF80", -0.03, 0.44, 0.02)]
    if "mark" in extras:
        out.append(circle(LACE, 0.17, 0.4, 0.018))
    if "hoops" in extras:
        for sx in (-1, 1):
            out.append(stroke(GOLD, ellipse_pts(sx * 0.53, 0.44, 0.075, 0.105) + [(sx * 0.53 + 0.075, 0.44)], 0.036))
    if "studs" in extras:
        for sx in (-1, 1):
            out += twinkle(GOLD, sx * 0.53, 0.36, 0.085)
    if "pearls" in extras:
        for sx in (-1, 1):
            out.append(circle(SNOW, sx * 0.52, 0.36, 0.05))
    if "bow" in extras:
        out += put(bow(tie, tie), -0.36, -0.52, 0.2, -0.35)
        out.append(circle("#FFFFFF59", -0.36, -0.52, 0.03))
    if "flower" in extras:
        for k in range(5):
            a = 2 * math.pi * k / 5
            out.append(circle(tie, 0.4 + 0.085 * math.cos(a), -0.44 + 0.085 * math.sin(a), 0.07))
        out.append(circle(GOLD, 0.4, -0.44, 0.05))
    if "halo" in extras:
        out.append(stroke(GOLD, ellipse_pts(0, -0.9, 0.36, 0.09) + [(0.36, -0.9)], 0.065))
    if mouth == "tongue":
        out += twinkle(GOLD, 0.8, -0.3, 0.17) + twinkle(hearts[1], 0.92, -0.66, 0.1) + [poly(hearts[0], heart_pts(0.8, 0.56, 0.09))]
    else:
        out += [poly(hearts[0], heart_pts(0.7, -0.14, 0.2)), poly(hearts[1], heart_pts(0.9, -0.56, 0.12)),
                poly(hearts[0], heart_pts(0.56, 0.4, 0.085))]
    out += twinkle(GOLD, -0.8, -0.5, 0.14) + twinkle(GOLD, 0.92, 0.22, 0.1) + twinkle(GOLD, -0.86, 0.5, 0.08)
    return flip(out) if mirror else out


def high_heel():
    return [poly(RED, [(-0.92, 0.62), (-0.62, 0.3), (-0.2, 0.14), (0.3, -0.36), (0.66, -0.72), (0.86, -0.6), (0.72, -0.1),
                       (0.4, 0.26), (-0.05, 0.56), (-0.6, 0.72)]),
            poly(DARK_RED, [(0.6, -0.3), (0.84, -0.56), (0.8, 0.74), (0.7, 0.74)]),
            poly("#F7D9C4", [(-0.56, 0.36), (-0.2, 0.22), (0.26, -0.24), (0.5, -0.5), (0.4, -0.12), (0.1, 0.24), (-0.2, 0.44)]),
            stroke("#7A0F1C", [(-0.92, 0.66), (-0.6, 0.74), (-0.05, 0.6), (0.4, 0.3)], 0.04),
            ell("#FFFFFF59", -0.6, 0.5, 0.16, 0.05, -0.4)] + twinkle(GOLD, -0.5, -0.4, 0.2) + twinkle(GOLD, -0.14, -0.66, 0.11)


def lipstick():
    return [rr("#D4AF37", -0.3, 0.14, 0.3, 0.94, 0.05), rr("#B8922A", -0.3, 0.14, 0.3, 0.3), rr(LACE, -0.24, -0.06, 0.24, 0.16),
            poly(HOT, [(-0.19, -0.06), (-0.19, -0.58), (0.19, -0.86), (0.19, -0.06)]),
            poly("#FFFFFF40", [(-0.13, -0.1), (-0.13, -0.56), (-0.03, -0.62), (-0.03, -0.1)]),
            stroke("#FFFFFF66", [(-0.18, 0.4), (-0.18, 0.84)], 0.05)] + twinkle(GOLD, 0.56, -0.5, 0.2) + twinkle(GOLD, -0.6, -0.2, 0.13)


def perfume():
    return [rr("#D4AF37", -0.12, -0.9, 0.12, -0.66, 0.03), rr("#B8922A", -0.2, -0.68, 0.2, -0.5, 0.03),
            rr(BLUSH, -0.56, -0.5, 0.56, 0.88, 0.16), rr("#FF8FBD", -0.46, 0.2, 0.46, 0.78, 0.1),
            poly(HOT, heart_pts(0, -0.1, 0.24)), ell("#FFFFFF80", -0.36, -0.18, 0.06, 0.24),
            stroke("#D4AF37", [(0.2, -0.78), (0.56, -0.86)], 0.04), circle(PINK, 0.68, -0.88, 0.13)] \
        + twinkle(GOLD, 0.8, -0.34, 0.14) + twinkle(GOLD, -0.82, -0.7, 0.12)


def sparkle_cluster(c, light):
    return (twinkle(c, -0.1, 0.06, 0.74) + twinkle(light, -0.1, 0.06, 0.36) + twinkle(c, 0.62, -0.58, 0.34)
            + twinkle(c, 0.6, 0.62, 0.24) + twinkle(c, -0.72, -0.66, 0.2) + [circle(c, -0.74, 0.58, 0.05), circle(c, 0.2, -0.84, 0.04)])


def sparkle_heart():
    return [poly(HOT, heart_pts(0, 0.04, 0.86)), poly(PINK, heart_pts(0, 0.02, 0.72)),
            ell("#FFFFFF66", -0.34, -0.3, 0.16, 0.08, -0.6)] + twinkle(WHITE, 0.3, 0.0, 0.26) + twinkle(GOLD, 0.78, -0.66, 0.2) \
        + twinkle(GOLD, -0.84, 0.4, 0.15) + twinkle(GOLD, -0.7, -0.74, 0.12)


def angel_wings():
    out = []
    feathers = [(0.34, -0.1, 0.5, 0.17, -0.5), (0.4, 0.14, 0.52, 0.16, -0.22), (0.4, 0.38, 0.46, 0.15, 0.08), (0.32, 0.58, 0.36, 0.13, 0.36)]
    side = []
    for (x, y, rx, ry, a) in feathers:
        side.append(ell("#CFE3F5", x + 0.02, y + 0.03, rx, ry, a))
        side.append(ell(SNOW, x, y, rx, ry, a))
    side.append(ell(SNOW, 0.12, 0.2, 0.14, 0.42, 0.1))
    out += side + flip(side)
    out += [stroke(GOLD, ellipse_pts(0, -0.66, 0.34, 0.1) + [(0.34, -0.66)], 0.07)]
    out += twinkle(GOLD, 0.78, -0.62, 0.16) + twinkle(GOLD, -0.8, -0.5, 0.12)
    return out


def devil_heart():
    return [poly(DARK_RED, [(-0.5, -0.46), (-0.74, -0.96), (-0.24, -0.62)]), poly(DARK_RED, [(0.5, -0.46), (0.74, -0.96), (0.24, -0.62)]),
            stroke(DARK_RED, [(0.5, 0.5), (0.86, 0.66), (0.92, 0.3), (0.74, 0.12)], 0.06),
            poly(DARK_RED, [(0.74, 0.12), (0.6, 0.0), (0.92, -0.06), (0.86, 0.24)]),
            poly(RED, heart_pts(0, 0.1, 0.76)), ell("#FFFFFF59", -0.32, -0.2, 0.15, 0.07, -0.6),
            stroke(LACE, arc_pts(-0.22, 0.02, 0.1, math.pi + 0.3, 2 * math.pi - 0.3, 6), 0.04),
            stroke(LACE, arc_pts(0.22, 0.02, 0.1, math.pi + 0.3, 2 * math.pi - 0.3, 6), 0.04),
            stroke(LACE, arc_pts(0, 0.2, 0.2, 0.4, math.pi - 0.4, 8), 0.045)]


def peach():
    return [ell("#FF9A76", -0.2, 0.14, 0.52, 0.62, 0.12), ell("#FFAE8A", 0.24, 0.14, 0.5, 0.62, -0.12),
            ell("#FFC9A8", 0.36, -0.06, 0.2, 0.3, -0.3), stroke("#E86A4A", [(0.02, -0.4), (-0.06, 0.1), (0.04, 0.66)], 0.045),
            stroke(BROWN, [(0.02, -0.44), (0.06, -0.72)], 0.06)] + _leaf(0.36, -0.7, 0.32, 0.5, -0.4, "#2A9A5E")


def cherries():
    return [stroke("#2B7A45", [(-0.42, 0.2), (-0.2, -0.4), (0.24, -0.82)], 0.05),
            stroke("#2B7A45", [(0.46, 0.3), (0.4, -0.3), (0.24, -0.82)], 0.05)] + _leaf(0.52, -0.78, 0.3, 0.5, 0.2, "#2A9A5E") + [
        circle(DARK_RED, -0.44, 0.44, 0.42), circle(RED, -0.46, 0.42, 0.38), circle(DARK_RED, 0.48, 0.52, 0.4), circle(RED, 0.46, 0.5, 0.36),
        ell("#FFFFFF80", -0.6, 0.26, 0.1, 0.06, -0.6), ell("#FFFFFF80", 0.32, 0.36, 0.1, 0.06, -0.6)]


def xoxo():
    out = []
    for i, x in enumerate((-0.72, -0.24, 0.24, 0.72)):
        c = HOT if i % 2 == 0 else PINK
        if i % 2 == 0:
            out += [stroke(c, [(x - 0.17, -0.22), (x + 0.17, 0.22)], 0.11), stroke(c, [(x + 0.17, -0.22), (x - 0.17, 0.22)], 0.11)]
        else:
            out.append(stroke(c, ellipse_pts(x, 0, 0.18, 0.22) + [(x + 0.18, 0)], 0.11))
    out += [poly(HOT, heart_pts(0.0, -0.62, 0.2)), poly(PINK, heart_pts(-0.5, 0.64, 0.14)), poly(PINK, heart_pts(0.5, 0.64, 0.14))]
    out += twinkle(GOLD, 0.84, -0.6, 0.14) + twinkle(GOLD, -0.84, -0.56, 0.12)
    return out


def striped_bag():
    out = [stroke(LACE, arc_pts(-0.2, -0.42, 0.24, math.pi, 2 * math.pi, 10), 0.05),
           stroke(LACE, arc_pts(0.2, -0.42, 0.24, math.pi, 2 * math.pi, 10), 0.05),
           rr(BLUSH, -0.62, -0.42, 0.62, 0.9, 0.04)]
    for i in range(5):
        x0 = -0.62 + 0.248 * i
        if i % 2 == 0:
            out.append(rr(PINK, x0, -0.42, x0 + 0.248, 0.9))
    out += [rr("#00000014", -0.62, -0.42, 0.62, -0.3)] + put(bow(LACE, LACE), 0, 0.2, 0.22) + twinkle(GOLD, 0.76, -0.72, 0.2) \
        + twinkle(GOLD, -0.82, 0.3, 0.13)
    return out


def handcuffs():
    out = [stroke("#9AA3AB", [(-0.2, 0.0), (0.2, 0.0)], 0.06, 0.07)]
    for sx in (-1, 1):
        ring = ellipse_pts(sx * 0.54, 0.0, 0.34, 0.4) + [(sx * 0.54 + 0.34, 0.0)]
        out.append(stroke(HOT, ring, 0.2))
        out.append(stroke(PINK, ring, 0.2, 0.06))
        out.append(circle("#C9D3DB", sx * 0.2, 0.0, 0.07))
    out += twinkle(GOLD, 0.0, -0.62, 0.18) + twinkle(GOLD, 0.84, -0.6, 0.11)
    return out


def garter():
    ring = ellipse_pts(0, 0.1, 0.72, 0.4) + [(0.72, 0.1)]
    return [stroke(LACE, ring, 0.2), stroke("#3A3A3C", ring, 0.2, 0.05), stroke(HOT, ring, 0.05)] + put(bow(HOT, "#B0124A"), 0, -0.3, 0.3) \
        + twinkle(GOLD, 0.8, -0.56, 0.14)


# ----------------------------------------------------------------------------- picture stickers (brand wordmarks)

ART = "sticker_art"                     # beside this file: the pictures as fetched (see SOURCES.txt there)
STICKER_DIR = "PhotoBrowser/Stickers"   # the finished stickers, which the app bundles

#: Stickers that are pictures, not drawings: a wordmark with gold sparkles and a die-cut edge, put together by
#: `--pictures`. A sparkle is (x, y, size) as parts of the sticker's width / height / width.
PICTURES = [
    {"key": "logo-vs-pink", "title": "Victoria's Secret (Pink)", "file": "victorias-secret-pink.png", "image": "StickerVSPink",
     "sparkles": [(0.055, 0.15, 0.04), (0.945, 0.14, 0.045), (0.165, 0.73, 0.05), (0.845, 0.72, 0.055), (0.5, 0.085, 0.02),
                  (0.955, 0.5, 0.02), (0.05, 0.56, 0.02)]},
    {"key": "logo-vs-black", "title": "Victoria's Secret", "file": "victorias-secret-black.png", "image": "StickerVSBlack",
     "sparkles": [(0.055, 0.15, 0.04), (0.945, 0.14, 0.045), (0.165, 0.75, 0.05), (0.845, 0.74, 0.055), (0.5, 0.085, 0.02),
                  (0.955, 0.5, 0.02), (0.05, 0.56, 0.02)]},
    {"key": "logo-pink", "title": "PINK", "file": "pink.png", "image": "StickerPINK",
     "sparkles": [(0.06, 0.16, 0.045), (0.94, 0.15, 0.05), (0.945, 0.86, 0.03), (0.055, 0.85, 0.032), (0.4, 0.085, 0.022),
                  (0.63, 0.92, 0.02)]},
    {"key": "logo-aerie", "title": "Aerie", "file": "aerie.png", "image": "StickerAerie",
     "sparkles": [(0.22, 0.26, 0.055), (0.38, 0.12, 0.028), (0.57, 0.2, 0.022), (0.945, 0.26, 0.045), (0.95, 0.8, 0.028),
                  (0.06, 0.9, 0.028)]},
    # plain: the wordmark alone, nothing added — no sparkles, no edge
    {"key": "logo-vs", "title": "Victoria's Secret Logo", "file": "victorias-secret-black.png", "image": "LogoVictoriasSecret"},
    {"key": "logo-vs-rose", "title": "Victoria's Secret Logo (Pink)", "file": "victorias-secret-pink.png",
     "image": "LogoVictoriasSecretPink"},
    {"key": "logo-vsfs", "title": "Victoria's Secret Fashion Show Logo", "file": "victorias-secret-fashion-show.png",
     "image": "LogoVSFashionShow"},
    {"key": "logo-skims", "title": "Skims Logo", "file": "skims.png", "image": "LogoSkims"},
    {"key": "logo-plt", "title": "PrettyLittleThing Logo", "file": "prettylittlething.png", "image": "LogoPrettyLittleThing"},
    {"key": "logo-asos", "title": "ASOS Logo", "file": "asos.png", "image": "LogoAsos"},
    {"key": "logo-ae", "title": "American Eagle Logo", "file": "american-eagle.png", "image": "LogoAmericanEagle"},
    {"key": "logo-lululemon", "title": "Lululemon Logo", "file": "lululemon.png", "image": "LogoLululemon", "width": 1100},
    {"key": "logo-nordstrom", "title": "Nordstrom Logo", "file": "nordstrom.png", "image": "LogoNordstrom"},
]

#: Six ways to dress a wordmark in hearts, and six in stars: (layout, glyph, colours, how many).
HEART_WAYS = [("scatter", "heart", ["#E91E63", "#FF6FA8"], 7), ("scatter", "heart", ["#D62839", "#FF6B81"], 8),
              ("row", "heart", ["#E91E63", "#FF6FA8"], 7), ("arch", "heart", ["#D62839", "#E91E63", "#FF6FA8"], 7),
              ("confetti", "heart", ["#E91E63", "#FF6FA8", "#D62839", "#F2C14E", "#B56BE0"], 18),
              ("flank", "heart", ["#E91E63", "#FF6FA8"], 2)]
STAR_WAYS = [("scatter", "star4", ["#F2C14E"], 7), ("scatter", "star4", ["#FF6FA8", "#E91E63"], 7),
             ("scatter", "star5", ["#F2C14E", "#FFD86B"], 7), ("row", "star5", ["#F2C14E"], 7),
             ("arch", "star4", ["#F2C14E", "#FF6FA8"], 7),
             ("confetti", "mix", ["#F2C14E", "#FF6FA8", "#B56BE0", "#4FC3F7"], 18)]
#: The wordmarks that get them: (tag, name, file, which sets).
DRESSED = [("PLT", "PrettyLittleThing", "prettylittlething.png", ("Stars", "Hearts")),
           ("Asos", "ASOS", "asos.png", ("Stars", "Hearts")),
           ("VS", "Victoria's Secret", "victorias-secret-black.png", ("Hearts",)),
           ("Aerie", "Aerie", "aerie.png", ("Hearts",)),
           ("VSPink", "Victoria's Secret (Pink)", "victorias-secret-pink.png", ("Hearts",))]
for _n, (_tag, _name, _file, _sets) in enumerate(DRESSED):
    for _set in _sets:
        for _i, _way in enumerate(HEART_WAYS if _set == "Hearts" else STAR_WAYS):
            PICTURES.append({"key": f"logo-{_tag.lower()}-{_set.lower()}-{_i + 1}", "title": f"{_name} with {_set} {_i + 1}",
                             "file": _file, "image": f"Deco{_tag}{_set}{_i + 1}", "deco": _way,
                             "seed": 11 + 37 * _n + 5 * _i + (100 if _set == "Stars" else 0)})


# --- sayings: words set in the app's bundled festive fonts, as picture stickers

FONT_DIR = "PhotoBrowser/Fonts"
#: Where the fonts and the finished sticker pictures really are, when that isn't the repository's own folders
#: (the built Mac app carries them inside itself — sticker_pack.py sets these).
FONTS_AT = ""
STICKERS_AT = ""
_G, _LILAC, _AQUA, _CORAL, _BLUE = "#1F8A4C", "#B56BE0", "#19B5C8", "#FF7A59", "#2F80ED"
_HEARTS, _REDS, _GOLDS = ["#E91E63", "#FF6FA8"], ["#D62839", "#FF6B81"], ["#F2C14E", "#FFD86B"]
_PEACH, _PEACHES, _XMAS = "#FF9E6D", ["#FF9E6D", "#FF6FA8"], ["#D62839", "#1F8A4C"]

#: (words, font, style, colour, second colour, glyph round it, the glyphs' colours, how many).
#: Styles: pop (white outline, drop), retro (extruded), gold (gradient), neon (glow), candy (letters in turn),
#: badge (on a pill), script (soft shadow), outline (hollow letters).
SAYINGS = [
    ("Naughty or Nice", "MountainsofChristmas-Bold", "candy", "#D62839", _G, "star5", _GOLDS, 6),
    ("Naughty\nNot Nice", "SpicyRice-Regular", "retro", "#D62839", "", "heart", _REDS, 6),
    ("Get Ready\nWith Me", "Pacifico-Regular", "pop", "#E91E63", "", "star4", _GOLDS, 6),
    ("Try-On Haul", "Lobster-Regular", "pop", _LILAC, "", "star4", ["#FF6FA8", "#E91E63"], 6),
    ("Strike a Pose", "BerkshireSwash-Regular", "gold", "", "", "star4", _GOLDS, 6),
    ("Sexy and Cute", "KaushanScript-Regular", "pop", "#D62839", "", "heart", _HEARTS, 6),
    ("Adorable", "EmilysCandy-Regular", "outline", "#FF6FA8", "", "heart", _HEARTS, 6),
    ("Lovely", "GreatVibes-Regular", "script", "#1C1C1E", "#FF6FA8", "heart", _HEARTS, 6),
    ("Ho Ho Ho", "MountainsofChristmas-Bold", "candy", "#D62839", _G, "star4", _GOLDS, 7),
    ("I'm Hot", "SpicyRice-Regular", "neon", "#FF5A36", "", "heart", _REDS, 5),
    ("I Look Good", "Lobster-Regular", "retro", _AQUA, "", "star4", _GOLDS, 6),
    ("Babydoll", "Pacifico-Regular", "outline", "#E91E63", "", "heart", _HEARTS, 6),
    ("Hot Stuff", "Rye-Regular", "retro", "#D62839", "", "star5", _GOLDS, 6),
    ("Too Cute", "HennyPenny-Regular", "pop", "#FF6FA8", "", "heart", _HEARTS, 6),
    ("Feeling Myself", "KaushanScript-Regular", "gold", "", "", "star4", _GOLDS, 6),
    ("Main Character", "CinzelDecorative-Bold", "gold", "", "", "star5", _GOLDS, 6),
    ("Ooh La La", "Parisienne-Regular", "script", "#E91E63", "#FFC2D6", "heart", _HEARTS, 6),
    ("XOXO", "SpicyRice-Regular", "candy", "#E91E63", "#FF6FA8", "heart", _REDS, 6),
    ("Kiss Me", "Pacifico-Regular", "neon", "#E91E63", "", "heart", _HEARTS, 5),
    ("Santa Baby", "MountainsofChristmas-Bold", "pop", "#D62839", "", "star4", _GOLDS, 6),
    ("On the\nNaughty List", "BerkshireSwash-Regular", "badge", "#D62839", "#FFFFFF", "star5", _GOLDS, 6),
    ("Nice-ish", "EmilysCandy-Regular", "pop", _G, "", "star4", _GOLDS, 6),
    ("Dear Santa,\nI Can Explain", "KaushanScript-Regular", "pop", "#D62839", "", "star4", _GOLDS, 6),
    ("Cutie", "Lobster-Regular", "outline", _LILAC, "", "heart", [_LILAC, "#FF6FA8"], 6),
    ("Bombshell", "SpicyRice-Regular", "retro", "#E91E63", "", "star5", _GOLDS, 6),
    ("Angel", "GreatVibes-Regular", "gold", "", "", "star4", _GOLDS, 6),
    ("Little Devil", "Rye-Regular", "pop", "#A61B29", "", "heart", _REDS, 6),
    ("Heartbreaker", "BerkshireSwash-Regular", "neon", "#D62839", "", "heart", _REDS, 5),
    ("Flirty", "Parisienne-Regular", "script", _LILAC, "#E6D6FF", "heart", [_LILAC, "#FF6FA8"], 6),
    ("Sassy", "HennyPenny-Regular", "retro", _LILAC, "", "star4", _GOLDS, 6),
    ("Sweet but Spicy", "Lobster-Regular", "candy", "#FF6FA8", "#D62839", "heart", _HEARTS, 6),
    ("Hey Gorgeous", "Pacifico-Regular", "gold", "", "", "star4", _GOLDS, 6),
    ("Yes, Please", "KaushanScript-Regular", "badge", "#E91E63", "#FFFFFF", "heart", _HEARTS, 6),
    ("Trouble", "Rye-Regular", "outline", "#1C1C1E", "", "star5", _GOLDS, 6),
    ("Wink Wink", "EmilysCandy-Regular", "pop", _AQUA, "", "star4", _GOLDS, 6),
    ("Blushing", "Sacramento-Regular", "script", "#E91E63", "#FFC2D6", "heart", _HEARTS, 6),
    ("Outfit of\nthe Day", "CinzelDecorative-Bold", "badge", "#1C1C1E", "#F2C14E", "star4", _GOLDS, 6),
    ("Fit Check", "SpicyRice-Regular", "pop", "#FF8A00", "", "star5", _GOLDS, 6),
    ("New Lingerie Day", "Pacifico-Regular", "badge", _LILAC, "#FFFFFF", "heart", [_LILAC, "#FF6FA8"], 6),
    ("Bikini Season", "Lobster-Regular", "pop", _AQUA, "", "star5", _GOLDS, 6),
    ("Beach Babe", "KaushanScript-Regular", "retro", _CORAL, "", "star4", _GOLDS, 6),
    ("Pretty in Pink", "BerkshireSwash-Regular", "outline", "#E91E63", "", "heart", _HEARTS, 6),
    ("Lace & Love", "GreatVibes-Regular", "script", "#1C1C1E", "#FF8A95", "heart", _REDS, 6),
    ("All Dolled Up", "EmilysCandy-Regular", "gold", "", "", "star4", _GOLDS, 6),
    ("Cute & Cozy", "HennyPenny-Regular", "pop", "#C8502A", "", "star4", _GOLDS, 6),
    ("Unwrap Me", "MountainsofChristmas-Bold", "badge", _G, "#FFFFFF", "star5", _GOLDS, 6),
    ("Under the\nMistletoe", "BerkshireSwash-Regular", "pop", _G, "", "heart", _REDS, 6),
    ("Naughty List\nVIP", "SpicyRice-Regular", "gold", "", "", "star5", _GOLDS, 6),
    ("Hot Girl Winter", "Lobster-Regular", "neon", "#29B6F6", "", "star4", ["#4FC3F7", "#B3E5FC"], 5),
    ("Sugar & Spice", "Pacifico-Regular", "candy", "#FF6FA8", _LILAC, "heart", _HEARTS, 6),
    # sixty more (Dec 6)
    ("Lingerie Haul", "Pacifico-Regular", "pop", "#E91E63", "", "heart", _HEARTS, 6),
    ("All Dressed Up", "BerkshireSwash-Regular", "gold", "", "", "star4", _GOLDS, 6),
    ("Merry Xmas", "MountainsofChristmas-Bold", "candy", "#D62839", _G, "star5", _GOLDS, 6),
    ("I Love You", "Lobster-Regular", "pop", "#D62839", "", "heart", _REDS, 7),
    ("I Love Boys", "SpicyRice-Regular", "retro", _BLUE, "", "heart", _HEARTS, 6),
    ("I Love Girls", "SpicyRice-Regular", "retro", "#E91E63", "", "heart", _HEARTS, 6),
    ("Cutie Pie", "EmilysCandy-Regular", "outline", "#FF6FA8", "", "heart", _HEARTS, 6),
    ("How Do\nI Look?", "KaushanScript-Regular", "pop", _LILAC, "", "star4", _GOLDS, 6),
    ("Look at Me", "Lobster-Regular", "neon", "#E91E63", "", "star4", ["#FF6FA8", "#FFC2D6"], 5),
    ("Good Morning,\nGorgeous", "Pacifico-Regular", "pop", "#FF8A00", "", "star4", _GOLDS, 6),
    ("Date Night", "GreatVibes-Regular", "script", "#1C1C1E", "#FF8A95", "heart", _REDS, 6),
    ("Girls' Night", "HennyPenny-Regular", "pop", _LILAC, "", "star4", ["#FF6FA8", "#E91E63"], 6),
    ("Self Love Club", "BerkshireSwash-Regular", "badge", "#FF6FA8", "#FFFFFF", "heart", _HEARTS, 6),
    ("Besties", "Lobster-Regular", "outline", _AQUA, "", "heart", _HEARTS, 6),
    ("That Girl", "Parisienne-Regular", "script", "#E91E63", "#FFC2D6", "star4", _GOLDS, 6),
    ("It Girl", "CinzelDecorative-Bold", "gold", "", "", "star5", _GOLDS, 6),
    ("Pretty Please", "Pacifico-Regular", "candy", "#FF6FA8", _LILAC, "heart", _HEARTS, 6),
    ("Kisses", "GreatVibes-Regular", "script", "#D62839", "#FFC2D6", "heart", _REDS, 6),
    ("Be Mine", "SpicyRice-Regular", "pop", "#D62839", "", "heart", _REDS, 6),
    ("Hugs & Kisses", "KaushanScript-Regular", "pop", "#E91E63", "", "heart", _HEARTS, 6),
    ("Love Me", "Lobster-Regular", "retro", "#D62839", "", "heart", _REDS, 6),
    ("Crush", "Pacifico-Regular", "neon", "#FF3D7F", "", "heart", _HEARTS, 5),
    ("So In Love", "Parisienne-Regular", "script", "#D62839", "#FFC2D6", "heart", _REDS, 6),
    ("Hello, Handsome", "BerkshireSwash-Regular", "pop", _BLUE, "", "star4", _GOLDS, 6),
    ("Hello, Beautiful", "BerkshireSwash-Regular", "pop", "#E91E63", "", "star4", _GOLDS, 6),
    ("Hot Mess", "Rye-Regular", "retro", "#FF5A36", "", "star5", _GOLDS, 6),
    ("Oops!", "HennyPenny-Regular", "outline", "#D62839", "", "star4", _GOLDS, 6),
    ("Guilty", "Rye-Regular", "badge", "#1C1C1E", "#FFFFFF", "star5", _GOLDS, 6),
    ("Not Sorry", "SpicyRice-Regular", "candy", "#E91E63", "#1C1C1E", "star4", _GOLDS, 6),
    ("Catch Me\nIf You Can", "KaushanScript-Regular", "gold", "", "", "star4", _GOLDS, 6),
    ("Come Here\nOften?", "Lobster-Regular", "pop", _AQUA, "", "heart", _HEARTS, 6),
    ("Miss Me?", "Pacifico-Regular", "outline", _LILAC, "", "heart", [_LILAC, "#FF6FA8"], 6),
    ("Thinking\nof You", "Sacramento-Regular", "script", "#E91E63", "#FFC2D6", "heart", _HEARTS, 6),
    ("Just for You", "GreatVibes-Regular", "gold", "", "", "heart", _REDS, 6),
    ("Mirror Selfie", "Lobster-Regular", "pop", _LILAC, "", "star4", _GOLDS, 6),
    ("No Filter", "SpicyRice-Regular", "badge", _AQUA, "#FFFFFF", "star4", _GOLDS, 6),
    ("New Fit", "SpicyRice-Regular", "pop", "#FF8A00", "", "star5", _GOLDS, 6),
    ("Swimsuit Haul", "Pacifico-Regular", "pop", _AQUA, "", "star5", _GOLDS, 6),
    ("Bikini Haul", "Lobster-Regular", "retro", _CORAL, "", "star5", _GOLDS, 6),
    ("Poolside", "KaushanScript-Regular", "neon", "#29B6F6", "", "star4", ["#4FC3F7", "#B3E5FC"], 5),
    ("Sun Kissed", "BerkshireSwash-Regular", "gold", "", "", "star5", _GOLDS, 6),
    ("Vacay Mode", "HennyPenny-Regular", "pop", _CORAL, "", "star4", _GOLDS, 6),
    ("Pajama Party", "EmilysCandy-Regular", "pop", _LILAC, "", "star5", _GOLDS, 6),
    ("Cozy Season", "BerkshireSwash-Regular", "retro", "#C8502A", "", "star4", _GOLDS, 6),
    ("Merry & Bright", "MountainsofChristmas-Bold", "pop", _G, "", "star5", _GOLDS, 6),
    ("Happy Holidays", "Lobster-Regular", "candy", "#D62839", _G, "star4", _GOLDS, 6),
    ("All I Want\nfor Christmas", "KaushanScript-Regular", "pop", "#D62839", "", "heart", _REDS, 6),
    ("Mrs. Claus", "MountainsofChristmas-Bold", "badge", "#D62839", "#FFFFFF", "star5", _GOLDS, 6),
    ("Santa's Favorite", "Pacifico-Regular", "pop", "#D62839", "", "star4", _GOLDS, 6),
    ("Let It Snow", "MountainsofChristmas-Bold", "neon", "#29B6F6", "", "star4", ["#4FC3F7", "#B3E5FC"], 5),
    ("Baby, It's Cold\nOutside", "Lobster-Regular", "pop", _BLUE, "", "star4", ["#4FC3F7", "#B3E5FC"], 6),
    ("Jingle Belle", "EmilysCandy-Regular", "gold", "", "", "star5", _GOLDS, 6),
    ("Sleigh All Day", "SpicyRice-Regular", "retro", _G, "", "star5", _GOLDS, 6),
    ("Feeling Festive", "HennyPenny-Regular", "candy", "#D62839", _G, "star4", _GOLDS, 6),
    ("Happy\nNew Year", "CinzelDecorative-Bold", "gold", "", "", "star4", _GOLDS, 7),
    ("Birthday Girl", "Pacifico-Regular", "candy", "#E91E63", _AQUA, "star5", _GOLDS, 6),
    ("Queen", "CinzelDecorative-Bold", "gold", "", "", "star5", _GOLDS, 6),
    ("Goddess", "GreatVibes-Regular", "gold", "", "", "star4", _GOLDS, 6),
    ("Iconic", "SpicyRice-Regular", "outline", "#1C1C1E", "", "star5", _GOLDS, 6),
    ("Stunning", "Parisienne-Regular", "script", _LILAC, "#E6D6FF", "star4", _GOLDS, 6),
    # twenty-one more (Dec 6) — four of them second looks for sayings above
    ("Do Me", "SpicyRice-Regular", "neon", "#E91E63", "", "heart", _HEARTS, 5),
    ("Bend Me Over", "Lobster-Regular", "pop", "#D62839", "", "heart", _REDS, 6),
    ("Make Love\nto Me", "GreatVibes-Regular", "script", "#D62839", "#FFC2D6", "heart", _REDS, 6),
    ("Booty", "SpicyRice-Regular", "retro", "#FF8A65", "", "heart", _HEARTS, 6),
    ("Big Boobies", "Lobster-Regular", "retro", "#FF6FA8", "", "heart", _HEARTS, 6),
    ("How Do I Look?", "Lobster-Regular", "pop", "#E91E63", "", "heart", _HEARTS, 6),
    ("How About\nLike This?", "KaushanScript-Regular", "pop", _AQUA, "", "star4", _GOLDS, 6),
    ("Sexy and Cute", "Lobster-Regular", "candy", "#E91E63", _LILAC, "star4", _GOLDS, 6),
    ("I Want You", "BerkshireSwash-Regular", "neon", "#D62839", "", "heart", _REDS, 5),
    ("I Need You Now", "Pacifico-Regular", "pop", _LILAC, "", "heart", [_LILAC, "#FF6FA8"], 6),
    ("Do Me\nRight Here", "Rye-Regular", "retro", "#D62839", "", "star5", _GOLDS, 6),
    ("Striptease", "Parisienne-Regular", "script", "#E91E63", "#FFC2D6", "star4", _GOLDS, 6),
    ("Strip Show", "SpicyRice-Regular", "badge", "#1C1C1E", "#F2C14E", "star5", _GOLDS, 6),
    ("Lovely", "Pacifico-Regular", "pop", "#FF6FA8", "", "heart", _HEARTS, 6),
    ("Mommy", "EmilysCandy-Regular", "outline", _LILAC, "", "heart", [_LILAC, "#FF6FA8"], 6),
    ("Daddy's Girl", "Lobster-Regular", "pop", "#E91E63", "", "heart", _HEARTS, 6),
    ("Yes Please", "SpicyRice-Regular", "candy", "#D62839", "#E91E63", "heart", _REDS, 6),
    ("Oh Yes", "KaushanScript-Regular", "gold", "", "", "star4", _GOLDS, 6),
    ("Spank Me", "Rye-Regular", "pop", "#A61B29", "", "heart", _REDS, 6),
    ("Naughty Girl", "Lobster-Regular", "retro", "#E91E63", "", "heart", _HEARTS, 6),
    ("Let's Go\nShopping", "Pacifico-Regular", "badge", "#FF6FA8", "#FFFFFF", "star4", _GOLDS, 6),
    # sixteen more (Dec 6) — Mommy and Love Me are second looks
    ("Do Me!", "Lobster-Regular", "pop", "#D62839", "", "heart", _REDS, 6),
    ("Mommy", "Pacifico-Regular", "pop", "#E91E63", "", "heart", _HEARTS, 6),
    ("I Need You", "BerkshireSwash-Regular", "neon", "#E91E63", "", "heart", _HEARTS, 5),
    ("Clothing Review", "BerkshireSwash-Regular", "badge", _LILAC, "#FFFFFF", "star4", _GOLDS, 6),
    ("In My Mouth", "KaushanScript-Regular", "pop", "#E91E63", "", "heart", _HEARTS, 6),
    ("Do Me Hard", "SpicyRice-Regular", "retro", "#D62839", "", "star5", _GOLDS, 6),
    ("Boobs!", "SpicyRice-Regular", "candy", "#FF6FA8", "#E91E63", "heart", _HEARTS, 6),
    ("Titties", "EmilysCandy-Regular", "outline", "#FF6FA8", "", "heart", _HEARTS, 6),
    ("Love Me", "Pacifico-Regular", "neon", "#D62839", "", "heart", _REDS, 5),
    ("Panty Try-On", "Lobster-Regular", "pop", _LILAC, "", "heart", [_LILAC, "#FF6FA8"], 6),
    ("G-String Girly", "KaushanScript-Regular", "pop", "#FF3D7F", "", "star4", _GOLDS, 6),
    ("Girly Pop", "EmilysCandy-Regular", "pop", "#FF6FA8", "", "star4", ["#FF6FA8", "#B56BE0"], 6),
    ("Cum Here", "Lobster-Regular", "retro", _CORAL, "", "heart", _HEARTS, 6),
    ("Up My Butt\nPlease", "Pacifico-Regular", "pop", "#FF8A65", "", "heart", _HEARTS, 6),
    ("Girlz Rule", "SpicyRice-Regular", "candy", _LILAC, "#E91E63", "star5", _GOLDS, 6),
    ("DTF", "SpicyRice-Regular", "neon", _LILAC, "", "star4", [_LILAC, "#E6D6FF"], 5),
    # fifteen more (Dec 6) — Cutie is a second look
    ("Slap Me", "Rye-Regular", "pop", "#D62839", "", "star5", _GOLDS, 6),
    ("Spank Me\nHarder", "SpicyRice-Regular", "retro", "#A61B29", "", "heart", _REDS, 6),
    ("Cum in\nMy Mouth", "KaushanScript-Regular", "pop", "#E91E63", "", "heart", _HEARTS, 6),
    ("I Love Shopping", "Pacifico-Regular", "pop", "#FF6FA8", "", "star4", _GOLDS, 6),
    ("Clothing Haul\nReview", "BerkshireSwash-Regular", "badge", _AQUA, "#FFFFFF", "star4", _GOLDS, 6),
    ("Cutie", "Pacifico-Regular", "pop", "#E91E63", "", "heart", _HEARTS, 6),
    ("Ass", "SpicyRice-Regular", "neon", "#FF5A36", "", "heart", _REDS, 5),
    ("Boobs", "Lobster-Regular", "retro", "#FF6FA8", "", "heart", _HEARTS, 6),
    ("Smile", "EmilysCandy-Regular", "pop", "#FF8A00", "", "star4", _GOLDS, 6),
    ("Booty Cheeks", "Lobster-Regular", "pop", "#FF8A65", "", "heart", _HEARTS, 6),
    ("Cheeky", "Lobster-Regular", "outline", "#E91E63", "", "heart", _HEARTS, 6),
    ("Butt Cheeks", "SpicyRice-Regular", "candy", "#FF8A65", "#E91E63", "heart", _HEARTS, 6),
    ("Booty Booty\nBooty", "SpicyRice-Regular", "candy", "#E91E63", _LILAC, "star5", _GOLDS, 6),
    ("Melons", "EmilysCandy-Regular", "candy", _G, "#FF6FA8", "heart", _HEARTS, 6),
    ("Soft n Cute", "GreatVibes-Regular", "script", "#E91E63", "#FFC2D6", "heart", _HEARTS, 6),
    # fifty-one more (Dec 6) — Kiss Me and Santa Baby are second looks. Asked for in pink, red, light orange or
    # red-and-green only, effects included.
    ("I Love Me", "Pacifico-Regular", "pop", "#E91E63", "", "heart", _HEARTS, 6),
    ("Pull My Hair", "Lobster-Regular", "retro", "#D62839", "", "heart", _REDS, 6),
    ("I Love Nudes", "KaushanScript-Regular", "pop", "#FF6FA8", "", "star4", _HEARTS, 6),
    ("Christmas Girly", "MountainsofChristmas-Bold", "candy", "#D62839", _G, "star5", _XMAS, 6),
    ("Nudey Pics!", "BerkshireSwash-Regular", "pop", _PEACH, "", "star4", _PEACHES, 6),
    ("Tight Ass", "EmilysCandy-Regular", "pop", "#FF6FA8", "", "heart", _HEARTS, 6),
    ("I Have\nHuge Tits", "Lobster-Regular", "neon", "#E91E63", "", "heart", _HEARTS, 5),
    ("Big Titties", "SpicyRice-Regular", "pop", _PEACH, "", "star5", _PEACHES, 6),
    ("Lingerie Model", "Pacifico-Regular", "badge", "#FF6FA8", "#FFFFFF", "heart", _HEARTS, 6),
    ("Boob Girl", "Lobster-Regular", "outline", "#D62839", "", "heart", _REDS, 6),
    ("Bikini Model", "GreatVibes-Regular", "script", "#D62839", "#FFC2D6", "heart", _REDS, 6),
    ("Thong Bikini\nGirly", "SpicyRice-Regular", "retro", "#E91E63", "", "star5", _HEARTS, 6),
    ("Check Out\nMy Nudes", "KaushanScript-Regular", "pop", "#D62839", "", "star4", _REDS, 6),
    ("Merry Sexmas", "Lobster-Regular", "candy", "#D62839", _G, "star4", _XMAS, 6),
    ("Merry Titsmas", "MountainsofChristmas-Bold", "candy", "#D62839", _G, "star5", _XMAS, 6),
    ("Smile!", "Lobster-Regular", "retro", "#D62839", "", "heart", _REDS, 6),
    ("Lingerie Girly", "KaushanScript-Regular", "pop", "#FF6FA8", "", "star4", _HEARTS, 6),
    ("Do You Like\nMy Panties?", "SpicyRice-Regular", "candy", "#FF6FA8", "#E91E63", "heart", _HEARTS, 6),
    ("Nice Butt", "BerkshireSwash-Regular", "pop", _PEACH, "", "star4", _PEACHES, 6),
    ("Office Baddie", "EmilysCandy-Regular", "pop", "#FF6FA8", "", "heart", _HEARTS, 6),
    ("Brown Baddie", "Lobster-Regular", "neon", "#E91E63", "", "heart", _HEARTS, 5),
    ("Bubble Butt", "SpicyRice-Regular", "pop", _PEACH, "", "star5", _PEACHES, 6),
    ("Let Me Ride You", "Pacifico-Regular", "badge", "#FF6FA8", "#FFFFFF", "heart", _HEARTS, 6),
    ("Santa's Baby", "Pacifico-Regular", "candy", "#D62839", _G, "heart", _REDS, 6),
    ("I'm a Mommy Now", "GreatVibes-Regular", "script", "#D62839", "#FFC2D6", "heart", _REDS, 6),
    ("Sexy Mommy", "SpicyRice-Regular", "retro", "#E91E63", "", "star5", _HEARTS, 6),
    ("New Mommy", "KaushanScript-Regular", "pop", "#D62839", "", "star4", _REDS, 6),
    ("Watch Me Strip", "Lobster-Regular", "pop", _PEACH, "", "heart", _HEARTS, 6),
    ("Sister Sister", "Pacifico-Regular", "pop", "#E91E63", "", "heart", _HEARTS, 6),
    ("Squeeze These Tits", "Lobster-Regular", "retro", "#D62839", "", "heart", _REDS, 6),
    ("Slap This Ass", "KaushanScript-Regular", "pop", "#FF6FA8", "", "star4", _HEARTS, 6),
    ("Spank This Ass", "SpicyRice-Regular", "candy", "#FF6FA8", "#E91E63", "heart", _HEARTS, 6),
    ("Thong Model", "BerkshireSwash-Regular", "pop", _PEACH, "", "star4", _PEACHES, 6),
    ("Secret Nudes", "EmilysCandy-Regular", "pop", "#FF6FA8", "", "heart", _HEARTS, 6),
    ("I Like It Rough", "Lobster-Regular", "neon", "#E91E63", "", "heart", _HEARTS, 5),
    ("Stick It Here", "SpicyRice-Regular", "pop", _PEACH, "", "star5", _PEACHES, 6),
    ("Lingerie Haul\nReview", "Pacifico-Regular", "badge", "#FF6FA8", "#FFFFFF", "heart", _HEARTS, 6),
    ("Like My Lingerie?", "Lobster-Regular", "outline", "#D62839", "", "heart", _REDS, 6),
    ("Public Ass", "GreatVibes-Regular", "script", "#D62839", "#FFC2D6", "heart", _REDS, 6),
    ("Ass in Jeans", "SpicyRice-Regular", "retro", "#E91E63", "", "star5", _HEARTS, 6),
    ("Mommy!", "KaushanScript-Regular", "pop", "#D62839", "", "star4", _REDS, 6),
    ("I Love My Mom", "Lobster-Regular", "pop", _PEACH, "", "heart", _HEARTS, 6),
    ("I Love My Dad", "Pacifico-Regular", "pop", "#E91E63", "", "heart", _HEARTS, 6),
    ("Tight Bikini", "Lobster-Regular", "retro", "#D62839", "", "heart", _REDS, 6),
    ("Want to See\nMy Tits?", "KaushanScript-Regular", "pop", "#FF6FA8", "", "star4", _HEARTS, 6),
    ("Perky Tits", "SpicyRice-Regular", "candy", "#FF6FA8", "#E91E63", "heart", _HEARTS, 6),
    ("Kiss Me", "Lobster-Regular", "pop", "#D62839", "", "heart", _REDS, 6),
    ("Santa Baby", "Lobster-Regular", "candy", "#D62839", _G, "star4", _XMAS, 6),
    ("G-String\nUp My Ass", "Lobster-Regular", "neon", "#E91E63", "", "heart", _HEARTS, 5),
    ("Irish Girly", "SpicyRice-Regular", "pop", _PEACH, "", "star5", _PEACHES, 6),
    ("Stuff Me", "Pacifico-Regular", "badge", "#FF6FA8", "#FFFFFF", "heart", _HEARTS, 6),
]
assert len(SAYINGS) == 213 and len({s[:3] for s in SAYINGS}) == 213     # (the same words may come in two looks)


def _darker(c: str, by: float = 0.38):
    r, g, b = (int(c[i:i + 2], 16) for i in (1, 3, 5))
    return tuple(round(v * (1 - by)) for v in (r, g, b)) + (255,)


def saying_image(pic: dict, width: int = 1400, ss: int = 2, effects: bool = True):
    """One saying as a sticker: the words in their style, its effects (glyphs strewn clear of them), a die-cut
    edge. Without `effects` it is the words alone, the same size, on a canvas that just holds them."""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    words, font, style, c1, c2, glyph, glyph_colours, count = pic["saying"]
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    lines = words.split("\n")
    w = width * ss
    face = os.path.join(FONTS_AT or os.path.join(root, FONT_DIR), font + ".ttf")
    trial = ImageFont.truetype(face, 400)
    size = int(400 * (w * 0.7) / max(trial.getlength(line) for line in lines))
    size = min(size, int(w * (0.23 if len(lines) == 1 else 0.15)))
    f = ImageFont.truetype(face, size)
    up, down = f.getmetrics()
    step = (up + down) * 0.9
    big = Image.new("RGBA", (w, int(step * len(lines) + size * 3)), (0, 0, 0, 0))
    d = ImageDraw.Draw(big, "RGBA")
    y0 = size * 1.5 + up

    def put_words(fill, sw=0, stroke=None, dx=0.0, dy=0.0, turn=None, on=d):
        k = 0
        for i, line in enumerate(lines):
            y = y0 + i * step + dy
            if not turn:
                on.text((w / 2 + dx, y), line, font=f, fill=fill, anchor="ms", stroke_width=sw, stroke_fill=stroke or fill)
                continue
            x = w / 2 - f.getlength(line) / 2 + dx
            for ch in line:
                if ch != " ":
                    on.text((x, y), ch, font=f, fill=turn[k % len(turn)] if fill is None else fill, anchor="ls",
                            stroke_width=sw, stroke_fill=stroke)
                    k += 1
                x += f.getlength(ch)

    edge = True
    sw = max(2, round(size * 0.075))
    if style == "pop":
        put_words(_darker(c1), sw, dx=size * 0.05, dy=size * 0.06)
        put_words(c1, sw, "#FFFFFF")
    elif style == "retro":
        for k in range(9, 0, -1):
            put_words(_darker(c1), 0, dx=size * 0.011 * k, dy=size * 0.011 * k)
        put_words(c1, 0)
        put_words(_lighter(c1, 0.45), 0, dx=-size * 0.008, dy=-size * 0.008)
        put_words(c1, 0)
    elif style == "gold":
        put_words("#6B4A12", max(2, round(size * 0.035)))
        mask = Image.new("L", big.size, 0)
        put_words(255, 0, on=ImageDraw.Draw(mask))
        top, bottom = y0 - up, y0 + (len(lines) - 1) * step + down
        ramp = Image.new("RGBA", (1, big.height))
        for y in range(big.height):
            t = min(1.0, max(0.0, ((y - top) % max(1.0, step)) / max(1.0, step)))
            a, b = ((255, 244, 196), (242, 193, 78)) if t < 0.5 else ((242, 193, 78), (176, 124, 20))
            u = t * 2 if t < 0.5 else t * 2 - 1
            ramp.putpixel((0, y), tuple(round(a[n] + (b[n] - a[n]) * u) for n in range(3)) + (255,))
        big.paste(ramp.resize(big.size), (0, 0), mask)
    elif style == "neon":
        edge = False
        glow = Image.new("RGBA", big.size, (0, 0, 0, 0))
        put_words(c1, max(2, round(size * 0.06)), on=ImageDraw.Draw(glow))
        halo = glow.filter(ImageFilter.GaussianBlur(size * 0.1))
        big.alpha_composite(halo)
        big.alpha_composite(halo)
        d = ImageDraw.Draw(big, "RGBA")
        put_words(_lighter(c1, 0.88), max(2, round(size * 0.035)), c1, on=d)
    elif style == "candy":
        put_words(_darker(c1), sw, _darker(c1)[:3] + (255,), dx=size * 0.04, dy=size * 0.05, turn=[c1, c2])
        put_words("#FFFFFF", sw, "#FFFFFF", turn=[c1, c2])
        put_words(None, 0, None, turn=[c1, c2])
    elif style == "badge":
        box = None
        for i, line in enumerate(lines):
            x0, top, x1, bottom = d.textbbox((w / 2, y0 + i * step), line, font=f, anchor="ms")
            box = (x0, top, x1, bottom) if box is None else (min(box[0], x0), min(box[1], top), max(box[2], x1), max(box[3], bottom))
        mx, my = size * 0.42, size * 0.3
        pill = (box[0] - mx, box[1] - my, box[2] + mx, box[3] + my)
        r = min((pill[3] - pill[1]) / 2, size * 0.75)
        d.rounded_rectangle(pill, r, fill=c1)
        inset = size * 0.09
        d.rounded_rectangle((pill[0] + inset, pill[1] + inset, pill[2] - inset, pill[3] - inset), max(1, r - inset),
                            outline=_lighter(c1, 0.55), width=max(2, round(size * 0.02)))
        put_words(c2 or "#FFFFFF", 0)
    elif style == "script":
        thick = max(1, round(size * 0.012))
        put_words(c2, thick + max(2, round(size * 0.03)), dx=size * 0.035, dy=size * 0.045)
        put_words(c1, thick)
    else:                                       # outline: hollow letters
        put_words(_darker(c1), sw, dx=size * 0.045, dy=size * 0.055)
        put_words("#FFFFFF", sw, c1)

    x0, top, x1, bottom = big.getbbox()
    full_w = w
    if not effects:                              # the words alone: the canvas shrinks to them, the letters don't
        pad = int(full_w * 0.03)
        w = (x1 - x0) + 2 * pad
    else:
        pad = int(w * 0.11)
    h = (bottom - top) + 2 * pad
    art = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    art.alpha_composite(big.crop((x0, top, x1, bottom)), ((w - (x1 - x0)) // 2, pad))
    if effects:
        rng, rim, q = Rand(pic["seed"]), w * 0.012, 8
        sizes = [v * w for v in (0.042, 0.037, 0.031, 0.026, 0.022, 0.018, 0.016)[:count]]
        mask = art.getchannel("A").resize((w // q, h // q), Image.BILINEAR)
        da = ImageDraw.Draw(art, "RGBA")
        for i, (x, y, r) in enumerate(_strewn(rng, mask, q, w, h, sizes, rim)):
            _glyph(da, glyph, x, y, r, glyph_colours[i % len(glyph_colours)], (rng.next() - 0.5) * (0.7 if glyph == "heart" else 0.5))
    if not edge:
        return art.resize((w // ss, h // ss), Image.LANCZOS)
    grown = art.getchannel("A").filter(ImageFilter.GaussianBlur(full_w * 0.007)).point(lambda a: 255 if a > 10 else 0)
    out = Image.new("RGBA", (w, h), (255, 255, 255, 0))
    out.putalpha(grown.filter(ImageFilter.GaussianBlur(ss)))
    out.alpha_composite(art)
    return out.resize((w // ss, h // ss), Image.LANCZOS)


def _lighter(c: str, by: float = 0.7):
    r, g, b = (int(c[i:i + 2], 16) for i in (1, 3, 5))
    return tuple(round(v + (255 - v) * by) for v in (r, g, b)) + (255,)


def _glyph(d, kind, cx, cy, r, colour, turn=0.0):
    """A heart, a four-point sparkle or a five-point star, `r` from its middle to its edge."""
    if kind == "heart":
        ca, sa = math.cos(turn), math.sin(turn)
        d.polygon([(cx + x * ca - y * sa, cy + x * sa + y * ca) for (x, y) in heart_pts(0, 0, r)], fill=colour)
        if r > 20:
            hx, hy = cx + (-0.4 * ca + 0.45 * sa) * r, cy + (-0.4 * sa - 0.45 * ca) * r
            d.ellipse([hx - r * 0.2, hy - r * 0.13, hx + r * 0.2, hy + r * 0.13], fill=(255, 255, 255, 110))
    elif kind == "star5":
        d.polygon(star_pts(cx, cy, r, r * 0.45, 5, -math.pi / 2 + turn), fill=colour)
        d.polygon(star_pts(cx, cy, r * 0.45, r * 0.2, 5, -math.pi / 2 + turn), fill=_lighter(colour, 0.45))
    else:
        d.polygon(star_pts(cx, cy, r, r * 0.24, 4, -math.pi / 2 + turn), fill=colour)
        d.polygon(star_pts(cx, cy, r * 0.46, r * 0.11, 4, -math.pi / 2 + turn), fill=_lighter(colour))


def _strewn(rng, mask, q, w, h, sizes, edge):
    """Places for glyphs of these sizes that touch neither the wordmark nor each other, spread over the corners."""
    placed = []
    for i, r in enumerate(sizes):
        for attempt in range(600):
            if attempt in (250, 450):
                r *= 0.85
            x, y = rng.next(), rng.next()
            if attempt < 250:
                x, y = (i % 2 + x) / 2, ((i // 2) % 2 + y) / 2
            cx, cy, m = x * w, y * h, r + edge
            if cx - m < 0 or cx + m > w or cy - m < 0 or cy + m > h:
                continue
            g = r * 1.2 + edge * 1.5
            if mask.crop((int((cx - g) / q), int((cy - g) / q), int((cx + g) / q) + 1, int((cy + g) / q) + 1)).getextrema()[1] > 0:
                continue
            if any(math.hypot(cx - px, cy - py) < (r + pr) * 1.2 + edge * 2 for (px, py, pr) in placed):
                continue
            placed.append((cx, cy, r))
            break
    return placed


for _i, _say in enumerate(SAYINGS):
    PICTURES.append({"key": f"saying-{_i + 1:02d}", "title": _say[0].replace("\n", " "), "file": "", "image": f"Saying{_i + 1:02d}",
                     "saying": _say, "seed": 300 + 13 * _i, "kind": "saying"})


def dressed_image(pic: dict, width: int = 1600, ss: int = 2):
    """A wordmark with hearts or stars round it — strewn clear of the letters, in a row beneath, in an arch
    above, as confetti, or one large one at each end — and the white die-cut edge."""
    from PIL import Image, ImageDraw, ImageFilter
    layout, kind, colours, count = pic["deco"]
    here = os.path.dirname(os.path.abspath(__file__))
    logo = Image.open(os.path.join(here, ART, pic["file"])).convert("RGBA")
    logo = logo.crop(logo.getbbox())
    w = width * ss
    lw = int(w * (0.62 if layout == "flank" else 0.7))
    lh = round(logo.height * lw / logo.width)
    top = int(w * (0.2 if layout == "arch" else 0.12))
    bottom = int(w * (0.16 if layout == "row" else 0.12))
    h = lh + top + bottom
    art = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    art.alpha_composite(logo.resize((lw, lh), Image.LANCZOS), ((w - lw) // 2, top))
    rng, edge, q = Rand(pic["seed"]), w * 0.012, 8
    marks = []                                  # (x, y, r, colour, glyph, turn)

    def one(i, x, y, r, turn=0.0):
        g = kind if kind != "mix" else ("star4", "star5")[i % 2]
        marks.append((x, y, r, colours[i % len(colours)], g, turn))
    if layout in ("scatter", "confetti"):
        if layout == "scatter":
            sizes = [0.046, 0.042, 0.036, 0.03, 0.026, 0.022, 0.018, 0.016][:count]
        else:
            sizes = [0.026 - 0.0008 * k for k in range(count)]
        mask = art.getchannel("A").resize((w // q, h // q), Image.BILINEAR)
        for i, (x, y, r) in enumerate(_strewn(rng, mask, q, w, h, [v * w for v in sizes], edge)):
            one(i, x, y, r, (rng.next() - 0.5) * (0.7 if kind == "heart" else 0.5))
    elif layout == "row":
        for i in range(count):
            one(i, w * (0.2 + 0.6 * i / (count - 1)), top + lh + w * 0.075, w * (0.034 if i % 2 == 0 else 0.022))
    elif layout == "arch":
        for i in range(count):
            t = i / (count - 1)
            one(i, w * (0.2 + 0.6 * t), top - w * (0.04 + 0.05 * math.sin(math.pi * t)), w * (0.022 + 0.016 * math.sin(math.pi * t)),
                (t - 0.5) * 0.5 if kind == "heart" else 0.0)
    else:                                       # flank: one large at each end, two small beside each
        mid = top + lh / 2
        for sx in (-1, 1):
            at = lambda fx: w / 2 + sx * (w / 2 - w * fx)    # noqa: E731
            one(0, at(0.095), mid, w * 0.062, sx * 0.18)
            one(1, at(0.04), mid - w * 0.08, w * 0.018, -sx * 0.3)
            one(1, at(0.155), mid + w * 0.075, w * 0.016, sx * 0.3)
    d = ImageDraw.Draw(art, "RGBA")
    for (x, y, r, c, g, turn) in marks:
        _glyph(d, g, x, y, r, c, turn)
    grown = art.getchannel("A").filter(ImageFilter.GaussianBlur(w * 0.008)).point(lambda a: 255 if a > 10 else 0)
    out = Image.new("RGBA", (w, h), (255, 255, 255, 0))
    out.putalpha(grown.filter(ImageFilter.GaussianBlur(ss)))
    out.alpha_composite(art)
    return out.resize((width, h // ss), Image.LANCZOS)


def picture_image(pic: dict, width: int = 2000, ss: int = 2):
    """One picture sticker: the wordmark, its sparkles, and a white die-cut edge round both — or, for an entry
    without sparkles, the wordmark alone at `width` across with a hair of clear space round it."""
    from PIL import Image, ImageDraw, ImageFilter
    if pic.get("saying"):
        return saying_image(pic, min(width, 1400), ss)
    if pic.get("deco"):
        return dressed_image(pic, min(width, 1600), ss)
    here = os.path.dirname(os.path.abspath(__file__))
    logo = Image.open(os.path.join(here, ART, pic["file"])).convert("RGBA")
    logo = logo.crop(logo.getbbox())
    if not pic.get("sparkles"):
        width = min(width, pic.get("width", width))
        rim = max(2, width // 100)
        lw = width - 2 * rim
        lh = round(logo.height * lw / logo.width)
        out = Image.new("RGBA", (width, lh + 2 * rim), (0, 0, 0, 0))
        out.alpha_composite(logo.resize((lw, lh), Image.LANCZOS), (rim, rim))
        return out
    w = width * ss
    lw = int(w * 0.74)
    lh = round(logo.height * lw / logo.width)
    pad = int(w * 0.1)
    h = lh + 2 * pad
    art = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    art.alpha_composite(logo.resize((lw, lh), Image.LANCZOS), ((w - lw) // 2, pad))
    d = ImageDraw.Draw(art)
    for (x, y, size) in pic["sparkles"]:
        cx, cy, r = x * w, y * h, size * w
        d.polygon(star_pts(cx, cy, r, r * 0.24, 4, -math.pi / 2), fill=GOLD)
        d.polygon(star_pts(cx, cy, r * 0.46, r * 0.11, 4, -math.pi / 2), fill="#FFF4CC")
    grown = art.getchannel("A").filter(ImageFilter.GaussianBlur(w * 0.008)).point(lambda a: 255 if a > 10 else 0)
    out = Image.new("RGBA", (w, h), (255, 255, 255, 0))
    out.putalpha(grown.filter(ImageFilter.GaussianBlur(ss)))
    out.alpha_composite(art)
    return out.resize((width, h // ss), Image.LANCZOS)


# --- effects off: the same sticker without its hearts, stars and sparkles

#: A wordmark with effects → the one picture of it without them (a brand's six ways share it).
PLAIN_LOGOS = {"victorias-secret-pink.png": "PlainVSPink", "victorias-secret-black.png": "PlainVSBlack", "pink.png": "PlainPINK",
               "aerie.png": "PlainAerie", "prettylittlething.png": "PlainPLT", "asos.png": "PlainAsos"}
PLAIN_LOGO_W, PLAIN_LOGO_PAD = 1200, 48


def plain_name(pic: dict) -> str:
    """The picture this one becomes with its effects off ("" when it has none to take off)."""
    if pic.get("saying"):
        return pic["image"] + "Plain"
    if pic.get("sparkles") or pic.get("deco"):
        return PLAIN_LOGOS[pic["file"]]
    return ""


def plain_logo_image(file: str, ss: int = 2):
    """A wordmark with its die-cut edge and nothing else."""
    from PIL import Image, ImageFilter
    here = os.path.dirname(os.path.abspath(__file__))
    logo = Image.open(os.path.join(here, ART, file)).convert("RGBA")
    logo = logo.crop(logo.getbbox())
    lw, pad = PLAIN_LOGO_W * ss, PLAIN_LOGO_PAD * ss
    lh = round(logo.height * lw / logo.width)
    w, h = lw + 2 * pad, lh + 2 * pad
    art = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    art.alpha_composite(logo.resize((lw, lh), Image.LANCZOS), (pad, pad))
    grown = art.getchannel("A").filter(ImageFilter.GaussianBlur(lw / 0.7 * 0.008)).point(lambda a: 255 if a > 10 else 0)
    out = Image.new("RGBA", (w, h), (255, 255, 255, 0))
    out.putalpha(grown.filter(ImageFilter.GaussianBlur(ss)))
    out.alpha_composite(art)
    return out.resize((w // ss, h // ss), Image.LANCZOS)


def plain_ratio(pic: dict) -> float:
    """How much narrower (as a part of the photo's width) the plain picture must be placed so that the words stay
    the size they were: (how much of the full picture's width the words take) ÷ (how much of the plain one's)."""
    if not plain_name(pic):
        return 1.0
    if pic.get("saying"):                        # same letters, same pixels: the widths of the two files say it
        from PIL import Image
        root = STICKERS_AT or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), STICKER_DIR)
        try:
            return Image.open(os.path.join(root, plain_name(pic) + ".png")).width / Image.open(
                os.path.join(root, pic["image"] + ".png")).width
        except OSError:
            return 0.75
    full = 0.74 if pic.get("sparkles") else (0.62 if pic["deco"][0] == "flank" else 0.7)
    return full / (PLAIN_LOGO_W / (PLAIN_LOGO_W + 2 * PLAIN_LOGO_PAD))


def write_pictures() -> list[str]:
    from PIL import Image
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.makedirs(os.path.join(root, STICKER_DIR), exist_ok=True)
    made = []

    def keep(im, name, flat):
        # Flat colour with soft edges fits a 255-colour palette (with transparency) at a fifth of the size and no
        # visible change; a glow or a gradient bands in one, so those two styles stay full colour.
        if flat:
            im = im.quantize(255, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
        path = os.path.join(root, STICKER_DIR, name + ".png")
        im.save(path, optimize=True)
        made.append(path)

    for pic in PICTURES:
        flat = not (pic.get("saying") and pic["saying"][2] in ("neon", "gold"))
        keep(picture_image(pic), pic["image"], flat)
        if pic.get("saying"):
            keep(saying_image(pic, effects=False), plain_name(pic), flat)
    for file, name in PLAIN_LOGOS.items():
        keep(plain_logo_image(file), name, True)
    return made


#: The girls: (key, name, how she looks). The first eight wink and blow a kiss; all twelve stick their tongues out.
GIRLS = [
    ("blonde", "Blonde", dict(skin="#FFDCC2", hair="#F2CF6B", back="waves", front="part", extras=("bow", "pearls"))),
    ("redhead", "Redhead", dict(skin="#FFE0CC", hair="#C8502A", back="pigtails", front="part", iris="#3E9B5F", lip=RED,
                                tie="#3FA7D6", hearts=(PINK, HOT), extras=("freckles",), mirror=True)),
    ("bob", "Black Bob", dict(skin="#F3C6A5", hair=LACE, back="bob", front="bangs", iris="#7A5230", lip=RED, hearts=(RED, PINK),
                              extras=("studs", "mark"))),
    ("puffs", "Puffs", dict(skin="#8D5A3B", hair="#2A1A14", back="puffs", front="cap", iris="#3B2416", lip="#D81B60",
                            blush="#E0607A80", extras=("hoops",), mirror=True)),
    ("pink", "Pink Buns", dict(skin="#FFDCC2", hair="#FF8FC2", back="buns", front="bangs", iris="#8E5BD0", lip=HOT,
                               hearts=(RED, "#B56BE0"), extras=("studs",))),
    ("ponytail", "Ponytail", dict(skin="#D9A374", hair="#3B2416", back="ponytail", front="swept", iris="#5A3A1E", lip="#E0457B",
                                  tie="#FFD166", blush="#F0708A80", extras=("hoops", "mark"), mirror=True)),
    ("devil", "Little Devil", dict(skin="#FFE0CC", hair="#5B2A86", back="straight", front="part", iris="#C0283A", lip=DARK_RED,
                                   hearts=(RED, DARK_RED), extras=("horns",))),
    ("angel", "Angel", dict(skin="#C68E5F", hair="#7A4A22", back="long", front="swept", iris="#3E9B5F", lip=HOT, tie=WHITE,
                            blush="#F0708A80", extras=("halo", "pearls", "flower"), mirror=True)),
    ("brunette", "Brunette", dict(skin=NUDE, hair=HAIR, back="long", front="swept", iris="#7A5230", lip=HOT, extras=("hoops",))),
    ("lilac", "Lilac Waves", dict(skin="#FFDCC2", hair="#B79CED", back="waves", front="bangs", iris="#2FA8C9", lip="#E0457B",
                                  hearts=(HOT, "#B56BE0"), extras=("studs",), mirror=True)),
    ("ginger", "Ginger Bob", dict(skin="#FFE0CC", hair="#E07B39", back="bob", front="swept", iris="#3E9B5F", lip=RED, tie=WHITE,
                                  hearts=(RED, PINK), extras=("freckles", "flower"))),
    ("headband", "Headband", dict(skin="#A8734A", hair=LACE, back="straight", front="part", iris="#3B2416", lip="#D81B60",
                                  tie="#FFD166", blush="#E0607A80", extras=("hoops", "headband"), mirror=True)),
]


#: Other words a sticker should be found by: (part of its key, the words).
ALSO = [("bra", "bra lingerie underwear"), ("thong", "thong panties lingerie underwear"), ("garter", "lingerie"),
        ("lingerie", "underwear bra thong"), ("santa-set", "santa christmas lingerie"), ("dots", "polka dots"),
        ("bikini", "bikini swimwear swim beach"), ("swimsuit", "swimwear swim beach bathing suit one piece"),
        ("bandeau", "bikini swimwear swim beach stripes"), ("retro-set", "bikini swimwear swim polka dots"),
        ("wink-", "girl face wink kiss character"), ("tongue-", "girl face tongue out character"),
        ("blowing-kiss", "girl face kiss character"), ("kiss", "kiss lips"), ("lips", "lips mouth kiss"),
        ("heart", "heart love"), ("sparkle", "sparkles stars glitter shine"), ("xoxo", "hugs kisses love"),
        ("peach", "fruit"), ("cherries", "fruit cherry"), ("handcuffs", "cuffs"), ("heel", "shoe stiletto"),
        ("perfume", "fragrance bottle scent"), ("bag", "shopping"), ("wings", "angel"), ("devil", "horns naughty"),
        ("tree", "christmas tree pine fir"), ("santa", "santa claus father christmas"), ("gift", "present gift box"),
        ("present", "present gift box"), ("snow", "snow winter"), ("candy", "candy cane sweet"), ("bell", "bells jingle"),
        ("reindeer", "rudolph deer"), ("gingerbread", "cookie biscuit"), ("ornament", "bauble ball"),
        ("bulb", "light lights"), ("holly", "berries leaves"), ("stocking", "sock"), ("cocoa", "hot chocolate mug drink"),
        ("wreath", "garland"), ("mitten", "gloves"), ("elf", "elves"), ("penguin", "bird"), ("star", "star stars")]


def _plain(text: str) -> str:
    """Lower case, accents off, punctuation out — how the words are kept for searching."""
    import unicodedata
    flat = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return " ".join("".join(ch if ch.isalnum() else " " for ch in flat).split())


def search_words(st: dict) -> str:
    """Everything a sticker can be found by, as one plain string."""
    parts = [st["title"], st["title"].replace("'", ""), st["key"], st["pack"]]
    if st["pack"] == "christmas" or any(w in st["title"].lower() for w in ("santa", "xmas", "christmas", "claus", "snow", "sleigh",
                                                                      "jingle", "mistletoe", "merry", "festive", "holiday", "ho ho")):
        parts += ["christmas xmas holiday festive"]
    parts += [more for (part, more) in ALSO if part in st["key"]]
    pic = next((p for p in PICTURES if p["image"] == st["image"]), None) if st["image"] else None
    if pic and pic.get("saying"):
        glyph = {"heart": "hearts love", "star4": "sparkles stars", "star5": "stars"}[pic["saying"][5]]
        parts += ["saying text words quote", pic["saying"][2], glyph]
    elif pic:
        parts += ["logo brand wordmark"]
        if pic.get("sparkles"):
            parts += ["sparkles stars"]
        if pic.get("deco"):
            parts += [{"heart": "hearts love", "star4": "sparkles stars", "star5": "stars", "mix": "stars sparkles"}[pic["deco"][1]]]
    else:
        parts += ["sticker drawing"]
    seen, out = set(), []
    for word in _plain(" ".join(parts)).split():
        if word not in seen:
            seen.add(word)
            out.append(word)
    return " ".join(out)


def sticker_list() -> list[dict]:
    """Every sticker: the fifty Christmas ones in the picker's order (plus the frames' own), then the cheeky pack."""
    S = []

    def add(key, title, shapes, edge=WHITE, pack="christmas"):
        S.append({"key": key, "title": title, "edge": edge, "shapes": shapes, "listed": key not in FRAME_ONLY, "pack": pack,
                  "image": "", "kind": "", "plain": "", "ratio": 1})

    def cheeky(key, title, shapes, edge=WHITE):
        add(key, title, shapes, edge, "cheeky")
    add("tree", "Christmas Tree", tree())
    add("tree-snowy", "Snowy Tree", tree_snowy())
    add("tree-lights", "Tree with Lights", tree_lights())
    add("santa", "Santa", santa())
    add("santa-hat", "Santa Hat", santa_hat())
    add("santa-button", "Santa's Belt", santa_button())
    add("santa-boot", "Santa's Boot", santa_boot())
    add("elf-hat", "Elf Hat", elf_hat())
    add("reindeer", "Reindeer", reindeer())
    add("snowman", "Snowman", snowman(), ICE)
    add("penguin", "Penguin", penguin())
    add("teddy", "Teddy Bear", teddy())
    add("angel", "Angel", angel(), "#FFE9A8")
    add("nutcracker", "Nutcracker", nutcracker())
    add("gingerbread", "Gingerbread Man", gingerbread())
    add("gingerbread-house", "Gingerbread House", gingerbread_house())
    add("snowflake", "Snowflake", snowflake(WHITE), ICE)
    add("snowflake-crystal", "Ice Crystal", snowflake_crystal("#BFE6FA"), "#3B7FB0")
    add("snowflake-ring", "Frost Flake", snowflake_ring(ICE), WHITE)
    add("snow-cloud", "Snow Cloud", snow_cloud(), ICE)
    add("candy-cane", "Candy Cane", cane(RED), "#E8C9CE")
    add("candy-cane-green", "Green Candy Cane", cane(GREEN), "#C9E3D3")
    add("candy-canes", "Crossed Candy Canes", crossed_canes(), "#E8C9CE")
    add("peppermint", "Peppermint", peppermint(), "#E8C9CE")
    add("lollipop", "Lollipop", lollipop(), "#E8C9CE")
    add("gift-red", "Red Present", present(RED, GOLD))
    add("gift-green", "Green Present", present(GREEN, RED))
    add("gift-blue", "Blue Present", present("#2D6CDF", "#DCE6F2"))
    add("gift-stack", "Pile of Presents", gift_stack())
    add("gift-tag", "Gift Tag", gift_tag())
    add("ornament-red", "Red Ornament", ornament(RED))
    add("ornament-gold", "Gold Ornament", ornament_striped("#E0A526", RED))
    add("ornament-blue", "Blue Ornament", ornament_striped("#2D6CDF", "#1D3557"))
    add("ornament-drop", "Drop Ornament", ornament_drop(GREEN, "#7BD389"))
    add("ornament-star", "Star Ornament", ornament_star(RED))
    add("star", "Gold Star", gold_star())
    add("star-bethlehem", "Christmas Star", bethlehem_star(), "#FFF4CC")
    add("moon", "Winter Moon", crescent_moon(), WHITE)
    add("holly", "Holly", holly())
    add("wreath", "Wreath", wreath())
    add("mistletoe", "Mistletoe", mistletoe())
    add("poinsettia", "Poinsettia", poinsettia())
    add("pine", "Pine Branch", pine_branch())
    add("bell", "Bell", bell())
    add("bells", "Jingle Bells", bells_pair())
    add("bow", "Red Bow", bow())
    add("stocking", "Stocking", stocking())
    add("mittens", "Mittens", mittens_pair())
    add("beanie", "Winter Hat", beanie())
    add("ice-skate", "Ice Skate", ice_skate(), ICE)
    add("candle", "Candle", candle())
    add("lights", "String of Lights", light_string())
    add("bulb-red", "Red Light", big_bulb(RED))
    add("snow-globe", "Snow Globe", snow_globe())
    add("cocoa", "Hot Cocoa", cocoa())
    add("milk-cookies", "Milk and Cookies", milk_cookies())
    add("star-cookie", "Star Cookie", star_cookie())
    add("pudding", "Christmas Pudding", pudding())
    add("cracker", "Christmas Cracker", cracker())
    add("drum", "Toy Drum", drum())
    add("sleigh", "Sleigh", sleigh())
    add("heart", "Snowflake Heart", candy_heart())

    cheeky("bra-pink", "Pink Bra", bra())
    cheeky("bra-black", "Black Bra", bra(LACE, "#6E6E73", RED))
    cheeky("thong-pink", "Pink Thong", thong())
    cheeky("thong-red", "Red Thong", thong(RED, "#FF8A95", LACE))
    cheeky("lingerie-set", "Bra and Thong", lingerie_set())
    cheeky("garter", "Lace Garter", garter())
    cheeky("lace-bra-red", "Red Lace Bra", lace_bra(RED, "#FFB3BC", LACE))
    cheeky("lace-bra-white", "White Lace Bra", lace_bra("#FBF7F2", "#D8C9BC", BLUSH), BLUSH)
    cheeky("lace-bra-lilac", "Lilac Lace Bra", lace_bra("#B79CED", "#EDE4FF", "#7E57C2"))
    cheeky("lace-thong-black", "Black Lace Thong", lace_thong(LACE, "#8E8E93", RED))
    cheeky("lace-thong-white", "White Lace Thong", lace_thong("#FBF7F2", "#D8C9BC", BLUSH), BLUSH)
    cheeky("lace-thong-lilac", "Lilac Lace Thong", lace_thong("#B79CED", "#EDE4FF", "#7E57C2"))
    cheeky("lace-set-red", "Red Lace Set", lace_set(RED, "#FFB3BC", LACE))
    cheeky("lace-set-black", "Black Lace Set", lace_set(LACE, "#8E8E93", HOT, PINK))
    cheeky("bralette", "Lace Bralette", bralette("#F48FB1", "#FFE3EC", HOT))
    cheeky("dots-set", "Polka Dot Set", put(lace_bra(HOT, WHITE, WHITE, dots=True), 0, -0.4, 0.62)
           + put(lace_thong(HOT, WHITE, WHITE, dots=True), 0, 0.52, 0.56))
    cheeky("lace-bra-black", "Black Lace Bra", lace_bra(LACE, "#8E8E93", HOT))
    cheeky("lace-bra-pink", "Pink Lace Bra", lace_bra(PINK, "#FFE3EC", HOT))
    cheeky("lace-thong-pink", "Pink Lace Thong", lace_thong(PINK, "#FFE3EC", HOT))
    cheeky("lace-set-emerald", "Emerald Lace Set", lace_set("#1F8A4C", "#A8E0BE", GOLD))
    cheeky("bra-red", "Red Satin Bra", bra(RED, "#FF8A95", LACE))
    cheeky("lace-thong-red", "Red Lace Thong", lace_thong(RED, "#FFB3BC", LACE))
    cheeky("bralette-red", "Red Lace Bralette", bralette(RED, "#FFB3BC", LACE))
    cheeky("santa-set", "Santa Baby Set", put(bra(RED, WHITE, WHITE), 0, -0.4, 0.62) + put(thong(RED, WHITE, WHITE), 0, 0.52, 0.56)
           + scallops(WHITE, [(-0.5, 0.26), (0.5, 0.26)], 0.05) + twinkle(GOLD, 0.78, -0.02, 0.16) + twinkle(GOLD, -0.8, 0.3, 0.12))
    cheeky("bikini-top", "Bikini Top", bikini_top("#19B5C8", "#0E7C8A", "#8FE3EC"))
    cheeky("bikini-bottom", "Bikini Bottoms", bikini_bottom("#FF7A59", "#D9532F", "#FFD166"))
    cheeky("bikini-set", "String Bikini", bikini_set("#FFD166", "#E0457B", "#E0457B", dots=True))
    cheeky("swimsuit", "One-Piece Swimsuit", swimsuit(RED, "#FFFFFF59", WHITE))
    cheeky("retro-set", "Retro Two-Piece", retro_set(NAVY, WHITE))
    cheeky("bandeau-set", "Striped Bandeau Bikini", bandeau_set("#FF8FC2", WHITE, "#E0457B"))
    cheeky("blowing-kiss", "Blowing a Kiss", blowing_kiss())
    for (key, name, look) in GIRLS[:8]:
        cheeky(f"wink-{key}", f"Wink and a Kiss: {name}", kiss_girl(**look))
    faces = ("wink", "open", "squeezed")
    for i, (key, name, look) in enumerate(GIRLS):
        cheeky(f"tongue-{key}", f"Tongue Out: {name}", kiss_girl(**look, mouth="tongue", eyes=faces[i % 3], lean=(1.0, -1.0, 0.0)[i % 3]))
    cheeky("kiss", "Kiss Mark", kiss_print(), BLUSH)
    cheeky("lips", "Glossy Lips", lips())
    cheeky("lipstick", "Lipstick", lipstick())
    cheeky("high-heel", "High Heel", high_heel())
    cheeky("perfume", "Perfume", perfume())
    cheeky("striped-bag", "Shopping Bag", striped_bag())
    cheeky("sparkle-heart", "Sparkle Heart", sparkle_heart())
    cheeky("sparkles-gold", "Gold Sparkles", sparkle_cluster(GOLD, "#FFF4CC"), "#FFF4CC")
    cheeky("sparkles-pink", "Pink Sparkles", sparkle_cluster(PINK, WHITE), WHITE)
    cheeky("angel-wings", "Angel Wings", angel_wings(), "#CFE3F5")
    cheeky("devil-heart", "Little Devil", devil_heart())
    cheeky("xoxo", "XOXO", xoxo())
    cheeky("peach", "Peach", peach())
    cheeky("cherries", "Cherries", cherries())
    cheeky("handcuffs", "Fuzzy Handcuffs", handcuffs())
    first = next(i for i, st in enumerate(S) if st["pack"] == "cheeky")
    for n, pic in enumerate(PICTURES):      # the pack opens with the wordmarks
        S.insert(first + n, {"key": pic["key"], "title": pic["title"], "edge": "", "shapes": [], "listed": True,
                               "pack": "cheeky", "image": pic["image"], "kind": pic.get("kind", "logo"),
                               "plain": plain_name(pic), "ratio": round(plain_ratio(pic), 4)})
    return S


# ----------------------------------------------------------------------------- the frames

def L(kind: str, **kw) -> dict:
    """One layer: numbers under "n", lists of text (colours, sticker keys, sides) under "s"."""
    n, s = {}, {}
    for k, v in kw.items():
        if isinstance(v, (int, float)):
            n[k] = float(v)
        elif isinstance(v, str):
            s[k] = [v]
        else:
            s[k] = list(v)
    return {"k": kind, "n": n, "s": s}


def frame_list() -> list[dict]:
    """The thirty, in the picker's order."""
    F = []

    def add(key, title, *layers):
        F.append({"key": key, "title": title, "layers": list(layers)})
    cream, pine, berry, night = "#FBF6EA", "#14633A", "#B3202A", "#12233F"
    add("candy-cane", "Candy Cane", L("stripes", w=0.055, p=0.05, c=[RED, WHITE]), L("line", i=0.055, t=0.006, c=WHITE))
    add("candy-green", "Peppermint Twist", L("stripes", w=0.055, p=0.075, c=[RED, WHITE, GREEN, WHITE]), L("line", i=0.055, t=0.006, c=WHITE))
    add("holly-corners", "Holly Corners", L("band", w=0.04, c=cream), L("line", i=0.04, t=0.005, c=berry),
        L("corners", s="holly", z=0.24, i=0.1, turn=1))
    add("red-gold", "Red and Gold", L("band", w=0.06, c=berry), L("line", i=0.012, t=0.004, c=GOLD), L("line", i=0.048, t=0.004, c=GOLD),
        L("corners", s="star", z=0.12, i=0.06))
    add("green-gold", "Evergreen and Gold", L("band", w=0.06, c=pine), L("line", i=0.012, t=0.004, c=GOLD), L("line", i=0.048, t=0.004, c=GOLD),
        L("corners", s="star-bethlehem", z=0.16, i=0.06))
    add("snowflakes", "Snowflake Border", L("band", w=0.085, c="#2D6CA8"), L("line", i=0.085, t=0.005, c=WHITE),
        L("edge", s=["snowflake", "snowflake-ring"], z=0.07, i=0.0425, gap=0.1, sides="tblr"),
        L("corners", s="snowflake-crystal", z=0.085, i=0.0425))
    add("frost", "Frosted Glass", L("frost", w=0.2, a=0.85, c=WHITE),
        L("scatter", s=["snowflake", "snowflake-ring", "snowflake-crystal"], n=26, z0=0.04, z1=0.1, w=0.13, seed=7))
    add("snowfall", "Snowfall", L("frost", w=0.12, a=0.5, c=WHITE),
        L("scatter", s=["snowflake"], n=44, z0=0.018, z1=0.055, w=0.5, seed=21), L("snow", side="b", h=0.075, c=WHITE))
    add("lights", "String of Lights", L("frost", w=0.08, a=0.35, c="#000000"),
        L("garland", swags=5, drop=0.055, r=0.02, t=0.007, c="#2D4A3A", bulbs=[RED, GOLD, "#4FC3F7", GREEN, "#FF8FAB"]))
    add("lights-all", "Lights All Round", L("band", w=0.022, c=night), L("line", i=0.04, t=0.004, c="#2D4A3A"),
        L("dots", i=0.04, r=0.016, gap=0.066, c=[RED, GOLD, "#4FC3F7", GREEN, "#FF8FAB"]))
    add("gifts", "Presents", L("band", w=0.035, c=cream), L("snow", side="b", h=0.03, c=cream),
        L("edge", s=["gift-red", "gift-green", "gift-blue", "gift-stack"], z=0.17, i=0.1, gap=0.19, sides="b"))
    add("ornaments", "Hanging Ornaments", L("band", w=0.03, c=pine),
        L("edge", s=["ornament-red", "ornament-gold", "ornament-blue", "ornament-drop", "ornament-star"], z=0.15, i=0.1, gap=0.17, sides="t"))
    add("wreath-corners", "Wreaths", L("band", w=0.045, c=berry), L("line", i=0.045, t=0.005, c=GOLD), L("corners", s="wreath", z=0.22, i=0.1))
    add("gingerbread", "Gingerbread", L("band", w=0.06, c="#B8743A"), L("dots", i=0.03, r=0.009, gap=0.045, c=[WHITE]),
        L("line", i=0.06, t=0.007, c=WHITE), L("corners", s="gingerbread", z=0.2, i=0.1))
    add("plaid", "Christmas Plaid", L("band", w=0.065, c=berry), L("stripes", w=0.065, p=0.13, c=["#00000000", "#0B3D2466"]),
        L("line", i=0.02, t=0.006, c=pine), L("line", i=0.045, t=0.006, c=pine), L("line", i=0.0325, t=0.003, c=GOLD),
        L("line", i=0.065, t=0.004, c=GOLD))
    add("poinsettia", "Poinsettias", L("band", w=0.03, c=cream), L("line", i=0.03, t=0.004, c=berry), L("corners", s="poinsettia", z=0.26, i=0.1))
    add("santa", "Santa's Coat", L("band", w=0.07, c=RED), L("snow", side="b", h=0.06, c=SNOW), L("snow", side="t", h=0.05, c=SNOW),
        L("corners", s="santa-button", z=0.11, i=0.085, at="tl-tr"))
    add("north-pole", "North Pole", L("stripes", w=0.04, p=0.05, c=[RED, WHITE]), L("corners", s="santa", z=0.24, i=0.13, at="bl"),
        L("corners", s="reindeer", z=0.24, i=0.13, at="br"), L("corners", s="star-bethlehem", z=0.16, i=0.1, at="tl-tr"))
    add("starry", "Starry Night", L("frost", w=0.22, a=0.8, c=night),
        L("scatter", s=["star", "star-bethlehem"], n=30, z0=0.02, z1=0.07, w=0.16, seed=3), L("corners", s="moon", z=0.18, i=0.11, at="tr"))
    add("gold-foil", "Gold Foil", L("band", w=0.022, c="#C9A227"), L("line", i=0.03, t=0.003, c=GOLD), L("line", i=0.007, t=0.003, c="#FFE9A8"),
        L("corners", s="star-bethlehem", z=0.16, i=0.03))
    add("silver-snow", "Silver and Snow", L("band", w=0.05, c="#C9D3DB"), L("line", i=0.05, t=0.004, c=WHITE), L("line", i=0.012, t=0.003, c=WHITE),
        L("corners", s="snowflake-crystal", z=0.17, i=0.055))
    add("bells-bows", "Bells and Bows", L("band", w=0.04, c=cream), L("line", i=0.04, t=0.004, c=GOLD),
        L("corners", s="bells", z=0.24, i=0.115, at="tl-tr"), L("corners", s="bow", z=0.17, i=0.09, at="bl-br"))
    add("cozy", "Cosy Winter", L("band", w=0.05, c="#6B4226"), L("line", i=0.05, t=0.005, c=cream),
        L("corners", s="cocoa", z=0.2, i=0.11, at="bl"), L("corners", s="mittens", z=0.22, i=0.12, at="br"),
        L("corners", s="beanie", z=0.19, i=0.11, at="tl"), L("corners", s="ice-skate", z=0.19, i=0.11, at="tr"))
    add("sweets", "Sweet Shop", L("band", w=0.045, c="#FFE3EA"), L("line", i=0.045, t=0.005, c=RED),
        L("edge", s=["peppermint", "lollipop", "candy-cane", "star-cookie", "candy-cane-green"], z=0.11, i=0.06, gap=0.15, sides="tb"))
    add("evergreen", "Evergreen Boughs", L("edge", s=["pine"], z=0.2, i=0.05, gap=0.15, sides="tblr", tilt=1),
        L("corners", s="holly", z=0.2, i=0.08))
    add("ribbon", "Wrapped with a Bow", L("band", w=0.03, c=RED), L("line", i=0.015, t=0.004, c=GOLD), L("corners", s="bow", z=0.26, i=0.12, at="tl"),
        L("corners", s="gift-tag", z=0.22, i=0.14, at="br"))
    add("nutcracker", "Toy Parade", L("band", w=0.045, c=night), L("line", i=0.045, t=0.005, c=GOLD),
        L("corners", s="nutcracker", z=0.26, i=0.14, at="bl-br"), L("corners", s="drum", z=0.16, i=0.1, at="tl-tr"))
    add("penguins", "Penguin Pals", L("frost", w=0.1, a=0.5, c=ICE), L("snow", side="b", h=0.085, c=WHITE),
        L("corners", s="penguin", z=0.24, i=0.15, at="bl"), L("corners", s="snowman", z=0.26, i=0.16, at="br"),
        L("scatter", s=["snowflake"], n=18, z0=0.02, z1=0.05, w=0.3, seed=11))
    add("angels", "Angels and Stars", L("band", w=0.035, c="#FFF4CC"), L("line", i=0.035, t=0.004, c=GOLD),
        L("corners", s="angel", z=0.24, i=0.125, at="tl-tr"), L("corners", s="candle", z=0.22, i=0.125, at="bl-br"))
    add("polaroid", "Christmas Card", L("band", w=0.05, c=cream), L("snow", side="b", h=0.1, c=cream),
        L("line", i=0.05, t=0.003, c="#D9CDB4"), L("corners", s="holly", z=0.18, i=0.095, at="bl"),
        L("corners", s="tree", z=0.2, i=0.11, at="br"))
    return F


# ----------------------------------------------------------------------------- the generator both sides share

class Rand:
    """The scatter layers' numbers: x → (x · 1103515245 + 12345) mod 2³¹, as a fraction. The same in Swift."""

    def __init__(self, seed: float) -> None:
        self.x = (int(seed) * 2654435761 + 1) & 0x7FFFFFFF

    def next(self) -> float:
        self.x = (self.x * 1103515245 + 12345) & 0x7FFFFFFF
        return self.x / 0x80000000


# ----------------------------------------------------------------------------- drawing them here (to look at)

def _rgba(c: str):
    c = c.lstrip("#")
    v = int(c, 16)
    if len(c) == 8:
        return ((v >> 24) & 255, (v >> 16) & 255, (v >> 8) & 255, v & 255)
    return ((v >> 16) & 255, (v >> 8) & 255, v & 255, 255)


def _draw_shapes(img, shapes, at, scale, grow=0.0, colour=None):
    """`shapes` onto `img` (RGBA) through `at` (a point in the box → pixels); strokes' widths × `scale`. With
    `grow`, every shape is drawn `grow` larger in `colour` — the die-cut border."""
    from PIL import Image, ImageDraw
    for sh in shapes:
        kind, c, v = sh[0], sh[1], sh[2]
        rgba = _rgba(colour or c)
        if grow and _rgba(c)[3] < 40:
            continue
        layer = img if rgba[3] == 255 else Image.new("RGBA", img.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        if kind == "circle":
            x, y = at(v[0], v[1])
            r = (v[2] + grow) * scale
            d.ellipse([x - r, y - r, x + r, y + r], fill=rgba)
        else:
            pts = [at(v[i], v[i + 1]) for i in range(0, len(v), 2)]
            if kind == "poly":
                d.polygon(pts, fill=rgba)
                if grow:
                    _line(d, pts + [pts[0]], 2 * grow * scale, rgba)
            else:
                w, dash = sh[3] * scale, sh[4] * scale
                if dash > 0 and not grow:
                    _dashed(d, pts, w, dash, rgba)
                else:
                    _line(d, pts, w + 2 * grow * scale, rgba)
        if layer is not img:
            img.alpha_composite(layer)


def _line(d, pts, w, rgba):
    d.line(pts, fill=rgba, width=max(1, int(round(w))), joint="curve")
    r = w / 2
    for x, y in pts:
        d.ellipse([x - r, y - r, x + r, y + r], fill=rgba)


def _dashed(d, pts, w, dash, rgba):
    pos, on = 0.0, True
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        seg = math.hypot(x1 - x0, y1 - y0)
        t = 0.0
        while t < seg - 1e-9:
            step = min(dash - pos, seg - t)
            if on:
                a, b = t / seg, (t + step) / seg
                d.line([(x0 + (x1 - x0) * a, y0 + (y1 - y0) * a), (x0 + (x1 - x0) * b, y0 + (y1 - y0) * b)], fill=rgba,
                       width=max(1, int(round(w))))
            t += step
            pos += step
            if pos >= dash - 1e-9:
                pos, on = 0.0, not on


def sticker_image(st: dict, side: int = 256, edge: bool = True, ss: int = 3):
    from PIL import Image
    if st.get("image"):
        pic = picture_image(next(p for p in PICTURES if p["image"] == st["image"]), 800)
        pic.thumbnail((side, side), Image.LANCZOS)
        img = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        img.alpha_composite(pic, ((side - pic.width) // 2, (side - pic.height) // 2))
        return img
    n = side * ss
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    half = n / 2 * FIT

    def at(x, y):
        return (n / 2 + x * half, n / 2 + y * half)
    if edge and st.get("edge"):
        _draw_shapes(img, st["shapes"], at, half, EDGE, st["edge"])
    _draw_shapes(img, st["shapes"], at, half)
    return img.resize((side, side), Image.LANCZOS)


def _motif(img, st, cx, cy, size, angle):
    ca, sa = math.cos(angle), math.sin(angle)
    half = size / 2 * FIT

    def at(x, y):
        return (cx + half * (x * ca - y * sa), cy + half * (x * sa + y * ca))
    _draw_shapes(img, st["shapes"], at, half)


def _corner_spots(W, H, inset, at):
    names = {"tl": (inset, inset, 0), "tr": (W - inset, inset, 1), "br": (W - inset, H - inset, 2), "bl": (inset, H - inset, 3)}
    want = ["tl", "tr", "br", "bl"] if at in ("", "all") else at.split("-")
    return [names[k] for k in want if k in names]


def frame_image(fr: dict, W: int, H: int, stickers: dict | None = None, ss: int = 2):
    """A frame for a W×H photo — the same steps, in the same order, as `ChristmasArt.drawFrame` in the Swift file."""
    from PIL import Image, ImageDraw
    stickers = stickers or {s["key"]: s for s in sticker_list()}
    W0, H0 = W, H
    W, H = W * ss, H * ss
    S = min(W, H)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    for layer in fr["layers"]:
        k, n, s = layer["k"], layer["n"], layer["s"]
        cols = s.get("c", [WHITE])
        if k in ("band", "stripes"):
            i, w = n.get("i", 0) * S, n["w"] * S
            mask = Image.new("L", (W, H), 0)
            md = ImageDraw.Draw(mask)
            md.rectangle([i, i, W - i, H - i], fill=255)
            md.rectangle([i + w, i + w, W - i - w, H - i - w], fill=0)
            tile = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            td = ImageDraw.Draw(tile)
            if k == "band":
                td.rectangle([0, 0, W, H], fill=_rgba(cols[0]))
            else:
                p = n["p"] * S
                step = p / len(cols)
                x, j = -H - p, 0
                while x < W + p:
                    td.polygon([(x, 0), (x + step, 0), (x + step + H, H), (x + H, H)], fill=_rgba(cols[j % len(cols)]))
                    x += step
                    j += 1
            tile.putalpha(Image.composite(tile.getchannel("A"), Image.new("L", (W, H), 0), mask))
            img.alpha_composite(tile)
        elif k == "line":
            i, t = n["i"] * S, max(1.0, n["t"] * S)
            lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            ImageDraw.Draw(lay).rectangle([i - t / 2, i - t / 2, W - i + t / 2, H - i + t / 2], outline=_rgba(cols[0]), width=int(round(t)))
            img.alpha_composite(lay)
        elif k == "dots":
            i, r, gap = n["i"] * S, n["r"] * S, n["gap"] * S
            d = ImageDraw.Draw(img)
            for j, (x, y) in enumerate(_perimeter(W, H, i, gap)):
                d.ellipse([x - r, y - r, x + r, y + r], fill=_rgba(cols[j % len(cols)]))
        elif k == "corners":
            keys = s.get("s", [])
            for j, (x, y, q) in enumerate(_corner_spots(W, H, n["i"] * S, (s.get("at") or ["all"])[0])):
                st = stickers.get(keys[j % len(keys)]) if keys else None
                if st:
                    _motif(img, st, x, y, n["z"] * S, q * math.pi / 2 if n.get("turn") else 0.0)
        elif k == "edge":
            keys, sides = s.get("s", []), (s.get("sides") or ["tblr"])[0]
            j = 0
            for side in sides:
                for (x, y, a) in _along(W, H, side, n["i"] * S, n["gap"] * S):
                    st = stickers.get(keys[j % len(keys)]) if keys else None
                    if st:
                        _motif(img, st, x, y, n["z"] * S, a if n.get("tilt") else 0.0)
                    j += 1
        elif k == "scatter":
            keys, rnd, band = s.get("s", []), Rand(n.get("seed", 1)), n["w"] * S
            for _ in range(int(n["n"])):
                u, v, zz, kk, aa = rnd.next(), rnd.next(), rnd.next(), rnd.next(), rnd.next()
                x, y = _in_border(W, H, band, u, v)
                st = stickers.get(keys[int(kk * len(keys)) % len(keys)]) if keys else None
                if st:
                    _motif(img, st, x, y, (n["z0"] + (n["z1"] - n["z0"]) * zz) * S, (aa - 0.5) * 1.2)
        elif k == "snow":
            h, side = n["h"] * S, (s.get("side") or ["b"])[0]
            d = ImageDraw.Draw(img)
            c = _rgba(cols[0])
            r = h * 0.9
            count = max(3, int(math.ceil(W / (r * 1.3))))
            for j in range(count + 1):
                x = W * j / count
                rr_ = r * (1.0 if j % 2 == 0 else 0.72)
                if side == "b":
                    d.ellipse([x - rr_, H - h * 0.55 - rr_, x + rr_, H - h * 0.55 + rr_], fill=c)
                else:
                    d.ellipse([x - rr_, h * 0.45 - rr_, x + rr_, h * 0.45 + rr_], fill=c)
            if side == "b":
                d.rectangle([0, H - h * 0.55, W, H], fill=c)
            else:
                d.rectangle([0, 0, W, h * 0.45], fill=c)
        elif k == "garland":
            swags, drop, r, t = int(n["swags"]), n["drop"] * S, n["r"] * S, max(1.0, n["t"] * S)
            bulbs = s.get("bulbs", [RED])
            pts = []
            per = 16
            for j in range(swags * per + 1):
                u = j / per
                x = W * u / swags
                y = t + drop * math.sin(math.pi * (u % 1.0)) + S * 0.012
                pts.append((x, y))
            d = ImageDraw.Draw(img)
            _line(d, pts, t, _rgba(cols[0]))
            b = 0
            for j in range(2, len(pts) - 1, 4):
                x, y = pts[j]
                d.ellipse([x - r, y + r * 0.2, x + r, y + r * 2.6], fill=_rgba(bulbs[b % len(bulbs)]))
                d.rectangle([x - r * 0.45, y - r * 0.2, x + r * 0.45, y + r * 0.6], fill=_rgba("#3A3A3A"))
                b += 1
        elif k == "frost":
            import numpy as np
            w, a = n["w"] * S, n.get("a", 0.6)
            yy, xx = np.mgrid[0:H, 0:W]
            dist = np.minimum(np.minimum(xx, W - 1 - xx), np.minimum(yy, H - 1 - yy)).astype("float32")
            alpha = np.clip(1.0 - dist / max(1.0, w), 0.0, 1.0) ** 2 * a
            c = _rgba(cols[0])
            arr = np.zeros((H, W, 4), dtype="uint8")
            arr[..., 0], arr[..., 1], arr[..., 2] = c[0], c[1], c[2]
            arr[..., 3] = (alpha * 255).astype("uint8")
            img.alpha_composite(Image.fromarray(arr, "RGBA"))
    return img.resize((W0, H0), Image.LANCZOS)


def _perimeter(W, H, inset, gap):
    """Points round the rectangle `inset` in from the edges, about `gap` apart, clockwise from the top left."""
    w, h = W - 2 * inset, H - 2 * inset
    nx, ny = max(1, int(round(w / gap))), max(1, int(round(h / gap)))
    out = [(inset + w * j / nx, inset) for j in range(nx)]
    out += [(W - inset, inset + h * j / ny) for j in range(ny)]
    out += [(W - inset - w * j / nx, H - inset) for j in range(nx)]
    out += [(inset, H - inset - h * j / ny) for j in range(ny)]
    return out


def _along(W, H, side, inset, gap):
    """Centres along one side ("t", "b", "l", "r"), evenly spaced about `gap` apart, clear of the corners; with the
    angle a sticker laid along that side would turn by."""
    if side in "tb":
        count = max(1, int(round((W - 2 * gap) / gap)))
        y = inset if side == "t" else H - inset
        return [(gap + (W - 2 * gap) * (j + 0.5) / count, y, 0.0 if side == "t" else math.pi) for j in range(count)]
    count = max(1, int(round((H - 2 * gap) / gap)))
    x = inset if side == "l" else W - inset
    return [(x, gap + (H - 2 * gap) * (j + 0.5) / count, -math.pi / 2 if side == "l" else math.pi / 2) for j in range(count)]


def _in_border(W, H, band, u, v):
    """A point in the border `band` wide, from two fractions: `u` picks the place round the photo, `v` the depth."""
    per = 2 * (W + H)
    d = u * per
    depth = v * band
    if d < W:
        return (d, depth)
    d -= W
    if d < H:
        return (W - depth, d)
    d -= H
    if d < W:
        return (W - d, H - depth)
    return (depth, H - (d - W))


# ----------------------------------------------------------------------------- the Swift file

def _round(shapes):
    out = []
    for sh in shapes:
        code = {"poly": 0, "circle": 1, "stroke": 2}[sh[0]]
        out.append([code, sh[1], [round(v, 3) for v in sh[2]]] + [round(v, 3) for v in sh[3:]])
    return out


def data() -> dict:
    return {"edge": EDGE, "fit": FIT,
            "stickers": [{"key": s["key"], "title": s["title"], "edge": s["edge"], "listed": s["listed"],
                          "pack": s["pack"], "image": s["image"], "kind": s["kind"], "words": search_words(s),
                          "plain": s["plain"], "ratio": s["ratio"],
                          "shapes": _round(s["shapes"])}
                         for s in sticker_list()],
            "frames": frame_list()}


def swift_source() -> str:
    blob = json.dumps(data(), separators=(",", ":"))
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "christmas_art.swift.in"), encoding="utf-8") as f:
        template = f.read()
    assert "__JSON__" in template
    return template.replace("__JSON__", blob)


def main() -> None:
    stickers, frames = sticker_list(), frame_list()
    if "--swift" in sys.argv:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(root, SWIFT)
        with open(path, "w", encoding="utf-8") as f:
            f.write(swift_source())
        print(f"wrote {path} ({len(stickers)} stickers, {len(frames)} frames)")
        return
    if "--pictures" in sys.argv:
        for path in write_pictures():
            print("wrote", path)
        return
    if "--sheet" in sys.argv:
        from PIL import Image, ImageDraw
        out = sys.argv[sys.argv.index("--sheet") + 1]
        os.makedirs(out, exist_ok=True)
        cols, cell = 10, 200
        rows = (len(stickers) + cols - 1) // cols
        sheet = Image.new("RGBA", (cols * cell, rows * cell), (70, 84, 100, 255))
        shown = [st for st in stickers if st["pack"] == "christmas" and st["listed"]] + [st for st in stickers if not st["listed"]]
        saucy = [st for st in stickers if st["pack"] == "cheeky"]
        csheet = Image.new("RGBA", (8 * 220, ((len(saucy) + 7) // 8) * 220), (70, 84, 100, 255))
        for i, st in enumerate(saucy):
            csheet.alpha_composite(sticker_image(st, 204), ((i % 8) * 220 + 8, (i // 8) * 220 + 8))
        csheet.convert("RGB").save(os.path.join(out, "cheeky.png"))
        for i, st in enumerate(shown):
            sheet.alpha_composite(sticker_image(st, cell - 16), ((i % cols) * cell + 8, (i // cols) * cell + 8))
        sheet.convert("RGB").save(os.path.join(out, "stickers.png"))
        by_key = {s["key"]: s for s in stickers}
        fw, fh, fcols = 300, 380, 6
        frows = (len(frames) + fcols - 1) // fcols
        fs = Image.new("RGBA", (fcols * (fw + 12) + 12, frows * (fh + 12) + 12), (40, 40, 44, 255))
        for i, fr in enumerate(frames):
            w, h = (fw, fh) if i % 3 else (fw, int(fw * 0.7))
            photo = Image.new("RGBA", (w, h), (120, 140, 160, 255))
            pd = ImageDraw.Draw(photo)
            for y in range(h):
                pd.line([(0, y), (w, y)], fill=(90 + y * 60 // h, 120 + y * 40 // h, 150 - y * 30 // h, 255))
            photo.alpha_composite(frame_image(fr, w, h, by_key))
            fs.alpha_composite(photo, (12 + (i % fcols) * (fw + 12), 12 + (i // fcols) * (fh + 12)))
        fs.convert("RGB").save(os.path.join(out, "frames.png"))
        print(f"wrote {out}/stickers.png and frames.png")
        return
    for s in stickers:
        print(f"sticker {s['key']:20s} {s['title']:22s} {len(s['shapes']):3d} shapes")
    for f in frames:
        print(f"frame   {f['key']:20s} {f['title']:22s} {' '.join(layer['k'] for layer in f['layers'])}")
    xmas = [s for s in stickers if s["pack"] == "christmas"]
    print(f"{sum(1 for s in xmas if s['listed'])} Christmas stickers in the picker (+{sum(1 for s in xmas if not s['listed'])} "
          f"for frames only), {sum(1 for s in stickers if s['pack'] == 'cheeky')} cheeky, {len(frames)} frames")


if __name__ == "__main__":
    main()
