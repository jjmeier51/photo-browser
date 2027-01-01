#!/usr/bin/env python3
"""Videoza's built-in music: thirty short instrumental beds, made entirely by this file.

What it makes
    Videoza/Videoza/Music/vzmusic_01.m4a … vzmusic_30.m4a   (AAC, stereo, 44.1 kHz, ~31–33 s each)
    Videoza/Videoza/Music/vzmusic.json                       (the list the app reads: id, file, title,
                                                              mood, bpm, key, seconds)

Where the tunes come from
    Nothing here is a recording, a sample or a transcription of any existing song. Every sound is
    worked out from arithmetic (decaying sine partials for plucked strings, bells and mallets, shaped
    noise for claps, snaps and shakers, a swept sine for the kick), and every tune is *generated*: a
    track is a line of the SPECS table (tempo, key, a common pop chord progression, which instruments
    play) plus a fixed random seed, from which the melody (pentatonic, built from a one-bar motif as
    A A' B A), the little timing and loudness differences of a player, and the noise in the
    percussion are drawn. Same seeds, same music: running this again makes the same tracks. There are
    no voices and nothing voice-like; the "whistle" is a sine with vibrato.

How to run it (from the repository's root; needs numpy and the system's ffmpeg, nothing else)
    python3 mac/videoza_music.py              # make all thirty and the list
    python3 mac/videoza_music.py --only 7     # make just track 7 (the list is rewritten too)
    python3 mac/videoza_music.py --out DIR    # into another folder
    python3 mac/videoza_music.py --check      # measure what's in the folder (see `check`)

The output folder is generated. Never edit a file in it by hand — change this file and run it again.

How a track is put together (see `render`)
    form      intro (1–2 bars, the main instrument alone) · A · [A'] · B · A'' · one last bar on the
              home chord that rings out and ends exactly on the bar line, so the file loops in time
    layers    a main harmony part (strummed / picked / comped), a second one that joins later, a bass,
              a lead, a bell doubling it, and a small kit (kick or stomp, clap / snap / rim, shaker,
              tambourine); each layer is rendered to its own stereo stem and set to a fixed level
    mix       stems → pans and a synthetic reverb (convolution with a made-up decaying-noise room) →
              loudness set to TARGET_LUFS (BS.1770-style measure) → a soft-knee look-ahead limiter →
              AAC by ffmpeg, decoded again and mastered lower if its true peak came out above −1 dBFS
    6/8       the "c" tracks are in compound time (12/8 — two bars of 6/8 to a bar here); their bpm
              is the dotted-quarter beat
"""

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor

import numpy as np

SR = 44100
HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DEFAULT = os.path.join(os.path.dirname(HERE), "Videoza", "Videoza", "Music")
FFMPEG = "/usr/bin/ffmpeg" if os.path.exists("/usr/bin/ffmpeg") else (shutil.which("ffmpeg") or "ffmpeg")
FFPROBE = "/usr/bin/ffprobe" if os.path.exists("/usr/bin/ffprobe") else (shutil.which("ffprobe") or "ffprobe")

BITRATE = "100k"
TARGET_LUFS = -14.0       # every track's loudness (about −17 dBFS RMS for this kind of music)
CEILING_DB = -2.6         # the limiter's ceiling before encoding (AAC adds up to a decibel on top)
TRUE_PEAK_MAX = -1.0      # what the decoded file must stay under
RMS_BAND = (-18.0, -16.0)  # where every file's plain RMS must fall (dBFS) — --check
SEED = 20270101
MOODS = ("Bright", "Playful", "Warm", "Bouncy", "Dreamy", "Driving")

# ---------------------------------------------------------------------------------------------
# The thirty tracks. title, mood, bpm, key, feel, A chords, B chords, main harmony (instrument,
# style, pattern), second harmony, lead, B-section lead, bell that doubles the lead, bass pattern,
# kit, B style ("lift" keeps the band in, "break" thins it out).
# feel: s8 straight eighths · s16 sixteenths (slower tunes) · sw swung eighths · c compound (12/8,
# the 6/8 lilt; bpm is the dotted-quarter beat). A bar with two chords is written I_V.
# ---------------------------------------------------------------------------------------------
SPECS = [
    ("Morning Lemonade", "Bright", 120, "C", "s8", "I V vi IV", "IV V vi V",
     ("uke", "strum", "island"), ("piano", "comp", "halves"), "whistle", "glock", "glock", "pop", "clap", "lift"),
    ("Porch Swing Days", "Warm", 96, "G", "s16", "I_V/3 vi_IV I_ii V", "IV I IV V",
     ("nylon", "arp", "roll"), ("epiano", "comp", "whole"), "piano", "kalimba", None, "two", "brush", "break"),
    ("Kite String", "Playful", 112, "F", "sw", "I vi IV V", "IV I ii V",
     ("marimba", "arp", "skip"), ("mute", "strum", "offbeat"), "kalimba", "glock", "glock", "walk", "snap", "lift"),
    ("Tin Robot Parade", "Bouncy", 126, "D", "s8", "I IV V IV", "vi IV I V",
     ("piano", "comp", "eighths"), ("uke", "strum", "offbeat"), "glock", "whistle", "musicbox", "bounce", "stomp", "lift"),
    ("Buttered Toast", "Warm", 104, "A", "s8", "Iadd9 V vi IVmaj7", "IV V vi V",
     ("guitar", "strum", "folk"), ("epiano", "comp", "whole"), "whistle", "piano", "glock", "dotted", "brush", "break"),
    ("Daydream Detour", "Dreamy", 92, "Eb", "s16", "vi IV I V", "IV V vi V",
     ("epiano", "arp", "sparse"), ("musicbox", "arp", "alberti"), "kalimba", "musicbox", None, "hold", "light", "break"),
    ("Polka Dot Umbrella", "Playful", 118, "Bb", "s8", "I iii IV V", "vi ii IV V",
     ("uke", "strum", "chuck"), ("kalimba", "arp", "alberti"), "marimba", "whistle", "glock", "two", "wood", "lift"),
    ("Bicycle Bell", "Bright", 132, "G", "s8", "I V vi IV", "IV I ii V",
     ("guitar", "strum", "drive"), ("piano", "comp", "quarters"), "glock", "piano", None, "drive8", "four", "lift"),
    ("Apricot Afternoon", "Warm", 100, "D", "c", "I vi IV V", "IV V I_vi ii_V",
     ("guitar", "arp", "roll"), ("epiano", "comp", "halves"), "piano", "whistle", "musicbox", "two", "brush", "break"),
    ("Paper Lantern Walk", "Dreamy", 96, "E", "s8", "Iadd9 IV vi V", "IV V vi IV",
     ("musicbox", "arp", "up"), ("epiano", "comp", "halves"), "kalimba", "glock", None, "hold", "light", "break"),
    ("Clementine Peel", "Bouncy", 124, "C", "sw", "I IV I V", "vi IV ii V",
     ("piano", "comp", "offbeats"), ("mute", "arp", "travis"), "whistle", "marimba", "glock", "walk", "snap", "lift"),
    ("Hopscotch Morning", "Playful", 128, "A", "s8", "I V IV V", "vi V IV V",
     ("marimba", "arp", "travis"), ("uke", "strum", "quarters"), "glock", "kalimba", None, "bounce", "clap", "lift"),
    ("Little Green Balloon", "Bright", 116, "F", "s8", "I V/3 vi IV", "ii IV I V",
     ("uke", "arp", "roll"), ("piano", "comp", "halves"), "glock", "whistle", "musicbox", "pop", "snap", "break"),
    ("Fresh Paint", "Driving", 130, "E", "s8", "I IV vi V", "IV vi I V",
     ("guitar", "strum", "drive"), ("piano", "comp", "eighths"), "piano", "glock", "glock", "drive8", "stomp2", "lift"),
    ("Chalk Drawings", "Playful", 108, "G", "s16", "I IV I V", "vi IV I V",
     ("uke", "strum", "island"), ("kalimba", "arp", "sparse"), "marimba", "whistle", None, "two", "wood", "break"),
    ("Pebble Skipping", "Dreamy", 100, "Ab", "s8", "vi IV I V", "IV V vi V",
     ("nylon", "arp", "travis"), ("epiano", "comp", "whole"), "musicbox", "whistle", None, "hold", "light", "break"),
    ("Maple Street Stroll", "Warm", 110, "Bb", "sw", "I vi ii V", "IV I/3 ii V",
     ("epiano", "comp", "halves"), ("nylon", "arp", "up"), "whistle", "piano", None, "walk", "brush", "lift"),
    ("Two Left Shoes", "Bouncy", 120, "D", "s8", "I ii IV V", "vi IV I V",
     ("uke", "strum", "offbeat"), ("piano", "comp", "quarters"), "marimba", "glock", "glock", "bounce", "stomp", "lift"),
    ("Honeycomb Hop", "Bouncy", 112, "G", "c", "I IV I V", "vi ii IV V",
     ("uke", "strum", "folk"), ("marimba", "arp", "up"), "glock", "whistle", None, "pop", "clap", "lift"),
    ("Dandelion Clock", "Dreamy", 94, "C", "s16", "Iadd9 vi IVmaj7 V", "ii IV vi V",
     ("kalimba", "arp", "roll"), ("epiano", "comp", "whole"), "piano", "glock", None, "hold", "light", "break"),
    ("Rooftop Tomatoes", "Bright", 124, "E", "s8", "I V vi IV", "vi IV I V",
     ("guitar", "strum", "island"), ("uke", "arp", "skip"), "whistle", "glock", "glock", "pop", "clap", "lift"),
    ("Saturday Pancakes", "Playful", 106, "F", "sw", "I IV ii V", "vi ii IV V",
     ("uke", "strum", "folk"), ("piano", "comp", "offbeats"), "glock", "marimba", None, "two", "snap", "break"),
    ("Picnic Blanket", "Warm", 98, "A", "s16", "I V/3 vi IV", "IV I ii V",
     ("guitar", "strum", "folk"), ("musicbox", "arp", "sparse"), "piano", "whistle", None, "dotted", "brush", "break"),
    ("Button Jar", "Playful", 122, "Eb", "s8", "I vi IV V", "IV V I V",
     ("marimba", "arp", "alberti"), ("mute", "strum", "quarters"), "musicbox", "whistle", None, "bounce", "wood", "lift"),
    ("Cloud Spotting", "Dreamy", 102, "B", "s8", "Iadd9 IV vi IV", "ii IV I V",
     ("epiano", "arp", "up"), ("nylon", "arp", "sparse"), "whistle", "musicbox", None, "hold", "light", "break"),
    ("Teacup Waltz", "Warm", 108, "C", "c", "I V vi IV", "IV I ii V",
     ("piano", "comp", "lilt"), ("uke", "strum", "island"), "musicbox", "piano", None, "two", "light", "lift"),
    ("Seaside Postcard", "Bright", 114, "D", "s8", "I IV vi V", "IV V vi V",
     ("uke", "strum", "island"), ("marimba", "arp", "roll"), "piano", "whistle", "glock", "two", "clap", "lift"),
    ("New Shoelaces", "Driving", 128, "Bb", "s8", "vi IV I V", "IV I V V",
     ("piano", "comp", "eighths"), ("guitar", "strum", "drive"), "glock", "whistle", None, "drive8", "four", "lift"),
    ("Windmill Meadow", "Driving", 118, "G", "s8", "I iii IV V", "vi IV I V",
     ("guitar", "arp", "travis"), ("piano", "comp", "push"), "kalimba", "piano", None, "pop", "stomp", "lift"),
    ("Up and Out", "Driving", 132, "A", "s8", "I V vi IV", "IV V vi V",
     ("guitar", "strum", "island"), ("piano", "comp", "eighths"), "piano", "whistle", "glock", "drive8", "stomp2", "lift"),
]

FIELDS = ("title", "mood", "bpm", "key", "feel", "prog_a", "prog_b", "h1", "h2", "lead", "lead2", "bell",
          "bass", "kit", "bstyle")


def spec(i):
    """Track i (1-based) as a dict."""
    d = dict(zip(FIELDS, SPECS[i - 1]))
    d["n"] = i
    d["id"] = "vzmusic_%02d" % i
    return d


# ---------------------------------------------------------------------------------------------
# Small signal helpers
# ---------------------------------------------------------------------------------------------
def hz(m):
    return 440.0 * 2.0 ** ((m - 69) / 12.0)


def db(x):
    return 20.0 * math.log10(max(float(x), 1e-12))


def undb(d):
    return 10.0 ** (d / 20.0)


def pow2(n):
    return 1 << int(math.ceil(math.log2(max(int(n), 2))))


def band_gain(f, lo=0.0, hi=0.0, order=2):
    """A smooth band's gain at frequencies f: falls away below lo and above hi (Butterworth-like)."""
    g = np.ones_like(f)
    if lo:
        g = g / np.sqrt(1.0 + (lo / np.maximum(f, 1e-6)) ** (2 * order))
    if hi:
        g = g / np.sqrt(1.0 + (f / hi) ** (2 * order))
    return g


def shape(x, lo=0.0, hi=0.0, order=2):
    """x filtered to a band with no phase shift (through the spectrum; numpy has no IIR filter)."""
    n = len(x)
    m = pow2(n + 2048)
    f = np.fft.rfftfreq(m, 1.0 / SR)
    g = band_gain(f, lo, hi, order)
    if x.ndim == 1:
        return np.fft.irfft(np.fft.rfft(x, m) * g, m)[:n]
    return np.stack([np.fft.irfft(np.fft.rfft(x[:, c], m) * g, m)[:n] for c in range(x.shape[1])], axis=1)


def noise(rng, n, lo=0.0, hi=0.0, order=2):
    """n samples of noise in a band, peak 1."""
    y = shape(rng.standard_normal(n + 256), lo, hi, order)[128:128 + n]
    return y / (np.max(np.abs(y)) + 1e-12)


def ramp_in(x, ms):
    k = min(len(x), max(2, int(ms * SR / 1000.0)))
    x[:k] *= 0.5 - 0.5 * np.cos(np.pi * np.arange(k) / k)
    return x


def ramp_out(x, ms):
    k = min(len(x), max(2, int(ms * SR / 1000.0)))
    x[-k:] *= 0.5 + 0.5 * np.cos(np.pi * np.arange(k) / k)
    return x


def modal(freqs, amps, taus, n, rng=None, split=1400.0):
    """A sum of decaying sine partials, as two layers: `base` (the partials' mellow share) and
    `extra` (what a harder stroke adds on top — more of each partial the higher it is).
    Each partial is only computed until it has died (−78 dB); none is above 15 kHz, so nothing
    can alias."""
    base = np.zeros(n)
    extra = np.zeros(n)
    for f, a, tau in zip(freqs, amps, taus):
        if f >= 15000.0 or a <= 0.0 or tau <= 0.0:
            continue
        m = min(n, int(tau * 9.0 * SR) + 2)
        t = np.arange(m) / SR
        ph = rng.uniform(0, 2 * np.pi) if rng is not None else 0.0
        s = a * np.sin(2 * np.pi * f * t + ph) * np.exp(-t / tau)
        w = 1.0 / math.sqrt(1.0 + (f / split) ** 2)
        base[:m] += w * s
        extra[:m] += (1.0 - w) * s
    return base, extra


def body(f, peaks):
    """An instrument body's resonances as a gain on each partial's frequency."""
    g = np.ones_like(f)
    for fc, bw, gain in peaks:
        g = g + gain * np.exp(-0.5 * ((f - fc) / bw) ** 2)
    return g


# ---------------------------------------------------------------------------------------------
# Instruments. Each returns (base, extra) for one pitch at full strength, rung to its natural end;
# a played note is base + brightness × extra, cut short with a fade when it is damped.
# ---------------------------------------------------------------------------------------------
PLUCKS = {
    # seconds, most partials, top Hz, stiffness, pluck point, rolloff, fundamental's ring (s) at ref Hz,
    # damping of higher partials (linear, square), body peaks, low cut, pick noise (lo, hi, ms, level)
    "uke": dict(sec=1.7, kmax=24, top=10500, stiff=6e-5, point=0.21, roll=0.92, ring=0.62, ref=392, d1=0.09,
                d2=0.010, peaks=[(330, 110, 1.0), (620, 200, 0.7), (1150, 350, 0.5), (2900, 900, 0.9)],
                lowcut=180, pick=(900, 6500, 3.5, 0.45)),
    "guitar": dict(sec=3.0, kmax=60, top=11000, stiff=1.2e-4, point=0.16, roll=0.80, ring=1.9, ref=196,
                   d1=0.04, d2=0.003, peaks=[(105, 40, 1.0), (210, 70, 0.8), (420, 150, 0.5),
                                             (3000, 1200, 1.0)], lowcut=90, pick=(1500, 8500, 2.5, 0.36)),
    "nylon": dict(sec=2.6, kmax=40, top=8000, stiff=5e-5, point=0.26, roll=1.1, ring=1.3, ref=196, d1=0.07,
                  d2=0.006, peaks=[(110, 45, 1.0), (220, 80, 0.8), (440, 160, 0.5), (2400, 900, 0.6)],
                  lowcut=90, pick=(700, 4500, 3.5, 0.24)),
    "mute": dict(sec=0.7, kmax=20, top=6000, stiff=1e-4, point=0.14, roll=1.45, ring=0.16, ref=196, d1=0.15,
                 d2=0.0, peaks=[(110, 45, 0.8), (220, 80, 0.8), (450, 160, 0.5)], lowcut=90,
                 pick=(900, 4000, 2.5, 0.25)),
}


def pluck(kind, m, rng):
    """A plucked string: what Karplus–Strong makes (harmonics dying faster the higher they are),
    written as the sum it converges to, so the pitch is exact and the spectrum is band-limited."""
    p = PLUCKS[kind]
    f0 = hz(m) * 2.0 ** (rng.uniform(-2.5, 2.5) / 1200.0)       # no string is tuned to the cent
    n = int(p["sec"] * SR)
    K = int(max(3, min(p["kmax"], p["top"] // f0)))
    k = np.arange(1, K + 1)
    fk = f0 * k * np.sqrt(1.0 + p["stiff"] * k * k)
    a = (np.abs(np.sin(np.pi * k * p["point"])) + 0.05) / k ** p["roll"] * rng.uniform(0.75, 1.25, K)
    a = a * body(fk, p["peaks"]) * fk / (fk + p["lowcut"])
    ring = p["ring"] * (p["ref"] / f0) ** 0.32
    tau = ring / (1.0 + p["d1"] * (k - 1) + p["d2"] * (k - 1) ** 2)
    base, extra = modal(fk, a, tau, n, rng, split=1500.0)
    peak = np.max(np.abs(base + extra)) + 1e-12
    lo, hi, ms, level = p["pick"]
    j = int(0.014 * SR)
    extra[:j] += level * peak * noise(rng, j, lo, hi) * np.exp(-np.arange(j) / (ms * SR / 1000.0))
    ramp_in(base, 1.2)
    ramp_in(extra, 0.6)
    return base / peak, extra / peak


def mallet(m, rng, sec, ratios, amps, ring, ref, slope, rel, click):
    f0 = hz(m)
    n = int(sec * SR)
    t1 = ring * (ref / f0) ** slope
    taus = [t1 * r if r <= 1.0 else r for r in rel]          # a share of the fundamental's ring
    base, extra = modal([f0 * r for r in ratios], amps, taus, n, None, split=2.2 * f0)
    peak = np.max(np.abs(base + extra)) + 1e-12
    lo, hi, ms, level = click
    j = int(0.012 * SR)
    extra[:j] += level * peak * noise(rng, j, lo, hi) * np.exp(-np.arange(j) / (ms * SR / 1000.0))
    ramp_in(base, 0.8)
    ramp_in(extra, 0.4)
    return base / peak, extra / peak


def glock(m, rng):      # a steel bar: 1 : 2.76 : 5.40 : 8.93
    return mallet(m, rng, 2.2, [1, 2.756, 5.404, 8.933], [1, 0.40, 0.16, 0.06], 1.1, 1568, 0.5,
                  [1, 0.28, 0.12, 0.05], (2000, 8000, 1.5, 0.12))


def marimba(m, rng):    # a tuned wooden bar: 1 : 4 : ~9.2, short, with the mallet's thump
    return mallet(m, rng, 1.5, [1, 3.93, 9.2], [1, 0.22, 0.05], 0.42, 262, 0.6,
                  [1, 0.18, 0.07], (0, 900, 5.0, 0.30))


def kalimba(m, rng):    # a tine: a strong fundamental and a quick high overtone
    return mallet(m, rng, 2.0, [1, 2.0, 5.43, 6.8], [1, 0.08, 0.30, 0.10], 0.80, 523, 0.4,
                  [1, 0.5, 0.09, 0.05], (1000, 5000, 2.0, 0.20))


def musicbox(m, rng):   # a comb tooth: near-harmonic low partials and a bright ping
    return mallet(m, rng, 2.5, [1, 2.0, 3.0, 4.1, 5.4, 6.8], [1, 0.35, 0.12, 0.08, 0.10, 0.04], 1.4, 1047,
                  0.5, [1, 0.6, 0.4, 0.25, 0.15, 0.10], (3000, 9000, 1.0, 0.10))


def piano(m, rng):
    """A simple piano-like tone: slightly stretched harmonics, a felt hammer's soft spectrum, a quick
    first decay over a slow one, and two 'strings' a fraction of a cent apart so it moves a little."""
    f0 = hz(m)
    n = int(3.0 * SR)
    K = int(max(4, min(28, 10000 // f0)))
    k = np.arange(1, K + 1)
    fk = f0 * k * np.sqrt(1.0 + 3.5e-4 * k * k)
    a = (np.abs(np.sin(np.pi * k / 8.0)) + 0.12) / k * np.exp(-fk / 5000.0) * rng.uniform(0.85, 1.15, K)
    fast = 0.45 * (261.6 / f0) ** 0.4 / (1.0 + 0.08 * (k - 1))
    slow = 2.6 * (261.6 / f0) ** 0.5 / (1.0 + 0.12 * (k - 1))
    b1, e1 = modal(fk, 0.65 * a, fast, n, rng, split=1300.0)
    b2, e2 = modal(fk * 2 ** (0.8 / 1200.0), 0.35 * a, slow, n, rng, split=1300.0)
    base, extra = b1 + b2, e1 + e2
    peak = np.max(np.abs(base + extra)) + 1e-12
    j = int(0.03 * SR)
    base[:j] += 0.10 * peak * noise(rng, j, 0, 1200) * np.exp(-np.arange(j) / (0.008 * SR))
    ramp_in(base, 2.5)
    ramp_in(extra, 1.5)
    return base / peak, extra / peak


def epiano(m, rng):
    """A tine electric piano: a sine bent by itself (low FM index, so it stays band-limited) whose
    bend dies away, and a short high 'tine' ping."""
    f0 = hz(m)
    n = int(3.0 * SR)
    t = np.arange(n) / SR
    env = np.exp(-t / (1.8 * (261.6 / f0) ** 0.4))
    w = 2 * np.pi * f0 * t
    mellow = np.sin(w + 0.25 * np.sin(w)) * env
    full = np.sin(w + (1.3 * np.exp(-t / 0.22) + 0.25) * np.sin(w)) * env
    tine = 0.10 * np.sin(2 * np.pi * min(f0 * 7.1, 9000.0) * t) * np.exp(-t / 0.05)
    base, extra = mellow, full - mellow + tine
    peak = np.max(np.abs(base + extra)) + 1e-12
    ramp_in(base, 2.0)
    ramp_in(extra, 2.0)
    return base / peak, extra / peak


def bass(m, rng):
    """A soft plucked bass: a strong fundamental with enough second and third harmonic to be heard
    on a phone's speaker."""
    f0 = hz(m)
    n = int(2.8 * SR)
    k = np.arange(1, 11)
    a = 1.0 / k ** 1.5
    a[1] = 0.55
    a[2] = 0.30
    tau = 1.3 / (1.0 + 0.6 * (k - 1))
    base, extra = modal(f0 * k, a, tau, n, None, split=260.0)
    peak = np.max(np.abs(base + extra)) + 1e-12
    ramp_in(base, 5.0)
    ramp_in(extra, 3.0)
    return base / peak, extra / peak


INSTRUMENTS = {"glock": glock, "marimba": marimba, "kalimba": kalimba, "musicbox": musicbox, "piano": piano,
               "epiano": epiano, "bass": bass}
RINGS = {"glock", "marimba", "kalimba", "musicbox"}          # struck and left to ring; never damped
_NOTES = {}


def note(inst, m):
    """(base, extra) for an instrument's pitch — made once; seeded by what it is, so the same
    whichever track asks first."""
    key = (inst, int(m))
    if key not in _NOTES:
        rng = np.random.default_rng([SEED, sorted(list(INSTRUMENTS) + list(PLUCKS)).index(inst), int(m)])
        base, extra = pluck(inst, m, rng) if inst in PLUCKS else INSTRUMENTS[inst](m, rng)
        _NOTES[key] = (base.astype(np.float32), extra.astype(np.float32))
    return _NOTES[key]


def whistle(f0, dur, rng):
    """The 'whistled' lead: a sine with a trace of second and third harmonic, a small scoop up into
    the pitch, vibrato that arrives after the note has settled, and a breath of narrow noise."""
    n = int((dur + 0.09) * SR)
    t = np.arange(n) / SR
    depth = 0.0045 * np.clip((t - 0.12) / 0.25, 0.0, 1.0)
    rate = 5.2 + rng.uniform(-0.3, 0.3)
    f = f0 * (1.0 - 0.018 * np.exp(-t / 0.03) + depth * np.sin(2 * np.pi * rate * t + rng.uniform(0, 6.28)))
    ph = 2 * np.pi * np.cumsum(f) / SR
    y = np.sin(ph) + 0.06 * np.sin(2 * ph) + 0.015 * np.sin(3 * ph)
    y = y + 0.045 * noise(rng, n, f0 * 0.85, f0 * 1.5, 3)
    env = np.ones(n)
    a = min(n // 2, int(0.04 * SR))
    env[:a] = 0.5 - 0.5 * np.cos(np.pi * np.arange(a) / a)
    r = min(n // 2, int(0.085 * SR))
    env[-r:] *= 0.5 + 0.5 * np.cos(np.pi * np.arange(r) / r)
    env *= 0.88 + 0.12 * np.exp(-t / 0.25)
    return y * env / 1.08


# --- percussion: each returns a list of variants (different noise), mono unless said otherwise ---
def make_kick(rng):
    n = int(0.45 * SR)
    t = np.arange(n) / SR
    f = 48.0 + 92.0 * np.exp(-t / 0.035)
    y = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / 0.15)
    j = int(0.012 * SR)
    y[:j] += 0.10 * noise(rng, j, 400, 3500) * np.exp(-np.arange(j) / (0.003 * SR))
    return ramp_out(ramp_in(y, 1.5), 30)


def make_stomp(rng):
    n = int(0.40 * SR)
    t = np.arange(n) / SR
    f = 44.0 + 55.0 * np.exp(-t / 0.05)
    y = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / 0.12)
    y += 0.30 * np.sin(2 * np.pi * 172.0 * t) * np.exp(-t / 0.04)
    y += 0.45 * noise(rng, n, 60, 700) * np.exp(-t / 0.045)
    return ramp_out(ramp_in(y / np.max(np.abs(y)), 2.0), 30)


def make_clap(rng):
    """A few people clapping: each is three quick noise bursts and a short tail, in a band round
    1–3 kHz, a few milliseconds apart and at different places. Stereo."""
    n = int(0.30 * SR)
    out = np.zeros((n, 2))
    for person in range(3):
        centre = rng.uniform(1100, 1900)
        y = np.zeros(n)
        start = rng.uniform(0, 0.006)
        for b, gap in enumerate((0.0, 0.010, 0.021, 0.031)):
            i = max(0, int((start + gap + rng.uniform(-0.0015, 0.0015)) * SR))
            length = int((0.09 if b == 3 else 0.012) * SR)
            tau = (0.040 if b == 3 else 0.005) * SR
            y[i:i + length] += (1.0 if b == 3 else 0.7) * noise(rng, length, centre * 0.6, centre * 2.2) * \
                np.exp(-np.arange(length) / tau)
        pan = (person - 1) * 0.45 + rng.uniform(-0.1, 0.1)
        th = (pan + 1) * np.pi / 4
        out[:, 0] += y * math.cos(th)
        out[:, 1] += y * math.sin(th)
    return out / np.max(np.abs(out))


def make_snap(rng):
    n = int(0.12 * SR)
    t = np.arange(n) / SR
    y = np.zeros(n)
    i = int(0.016 * SR)
    j = int(0.006 * SR)
    y[:j] += 0.25 * noise(rng, j, 1500, 6000) * np.exp(-np.arange(j) / (0.0015 * SR))      # the flick
    m = n - i
    y[i:] += noise(rng, m, 1700, 5200) * np.exp(-np.arange(m) / (0.011 * SR))
    y[i:] += 0.5 * np.sin(2 * np.pi * 2350.0 * t[:m]) * np.exp(-t[:m] / 0.008)
    return ramp_in(y / np.max(np.abs(y)), 0.5)


def make_rim(rng):
    n = int(0.10 * SR)
    t = np.arange(n) / SR
    y = np.sin(2 * np.pi * 1720.0 * t) * np.exp(-t / 0.010) + 0.6 * np.sin(2 * np.pi * 430.0 * t) * np.exp(-t / 0.020)
    y += 0.3 * noise(rng, n, 800, 6000) * np.exp(-t / 0.004)
    return ramp_in(y / np.max(np.abs(y)), 0.4)


def make_wood(rng):
    n = int(0.16 * SR)
    t = np.arange(n) / SR
    f = 1020.0 * rng.uniform(0.995, 1.005)
    y = np.sin(2 * np.pi * f * t) * np.exp(-t / 0.028) + 0.35 * np.sin(2 * np.pi * f * 2.63 * t) * np.exp(-t / 0.010)
    y += 0.15 * noise(rng, n, 1000, 5000) * np.exp(-t / 0.003)
    return ramp_in(y / np.max(np.abs(y)), 0.5)


def make_shaker(rng):
    n = int(0.13 * SR)
    t = np.arange(n) / SR
    env = (1.0 - np.exp(-t / 0.006)) * np.exp(-t / 0.030)
    y = noise(rng, n, 3800, 9500, 2) * env
    return ramp_out(y / np.max(np.abs(y)), 10)


def make_tamb(rng):
    n = int(0.30 * SR)
    t = np.arange(n) / SR
    y = 0.8 * noise(rng, n, 5200, 12000, 2) * np.exp(-t / 0.055)
    for f in (4230.0, 5710.0, 7340.0, 9150.0, 10800.0):
        y += 0.12 * np.sin(2 * np.pi * f * rng.uniform(0.98, 1.02) * t + rng.uniform(0, 6.28)) * np.exp(-t / 0.09)
    return ramp_out(ramp_in(y / np.max(np.abs(y)), 2.0), 20)


def make_chuck(rng):     # the strumming hand's damped 'chk'
    n = int(0.07 * SR)
    t = np.arange(n) / SR
    y = noise(rng, n, 900, 4200) * np.exp(-t / 0.014)
    return ramp_in(y, 1.0)


PERC = {"kick": make_kick, "stomp": make_stomp, "clap": make_clap, "snap": make_snap, "rim": make_rim,
        "wood": make_wood, "shaker": make_shaker, "tamb": make_tamb, "chuck": make_chuck}
_PERC = {}


def perc(name, variant):
    key = (name, variant % 4)
    if key not in _PERC:
        rng = np.random.default_rng([SEED, 777, sorted(PERC).index(name), key[1]])
        _PERC[key] = PERC[name](rng).astype(np.float32)
    return _PERC[key]


# ---------------------------------------------------------------------------------------------
# Harmony
# ---------------------------------------------------------------------------------------------
PITCH = {"C": 0, "Db": 1, "D": 2, "Eb": 3, "E": 4, "F": 5, "Gb": 6, "G": 7, "Ab": 8, "A": 9, "Bb": 10, "B": 11}
MAJOR = (0, 2, 4, 5, 7, 9, 11)
PENTATONIC = (0, 2, 4, 7, 9)
ROMAN = {"I": 0, "II": 1, "III": 2, "IV": 3, "V": 4, "VI": 5, "VII": 6}


class Chord:
    """A chord of the key from its roman numeral: I, vi, IVmaj7, Iadd9, Vsus4, V/3 (third in the bass)."""

    def __init__(self, token, tonic):
        m = re.match(r"^([iIvV]+)(maj7|add9|sus2|sus4|7|6)?(?:/([35]))?$", token)
        if not m:
            raise ValueError("chord? " + token)
        numeral, ext, inv = m.groups()
        self.token = token
        self.root = (tonic + MAJOR[ROMAN[numeral.upper()]]) % 12
        third = 3 if numeral.islower() else 4
        tones = [0, third, 7]
        if ext == "sus2":
            tones = [0, 2, 7]
        elif ext == "sus4":
            tones = [0, 5, 7]
        self.triad = [(self.root + x) % 12 for x in tones]
        self.stable = self.triad[:2]
        if ext in ("maj7", "7", "6", "add9"):
            tones = tones + [{"maj7": 11, "7": 10, "6": 9, "add9": 14}[ext]]
        self.pcs = [(self.root + x) % 12 for x in tones]
        self.bass = (self.root + (0 if not inv else (third if inv == "3" else 7))) % 12
        self.is_home = numeral == "I"


def voice_strings(ch, opens, bass_first):
    """A fretted chord: each string plays the lowest chord note at or above its open pitch — which is
    how the ordinary open shapes come about. With bass_first, low strings under the root are left out."""
    notes = []
    for o in opens:
        m = o
        while m % 12 not in ch.pcs:
            m += 1
        notes.append(m)
    if bass_first:
        while len(notes) > 4 and notes[0] % 12 != ch.bass:
            notes.pop(0)
    return notes


def voice_close(ch, centre, n=4):
    """n chord notes in close position around a fixed centre — the nearest inversion each time, so
    the part moves smoothly from chord to chord."""
    cands = [m for m in range(centre - 16, centre + 17) if m % 12 in ch.pcs]
    best = min(range(len(cands) - n + 1), key=lambda i: abs(sum(cands[i:i + n]) / n - centre))
    return cands[best:best + n]


STRINGS = {"uke": ([67, 60, 64, 69], False), "guitar": ([40, 45, 50, 55, 59, 64], True),
           "nylon": ([40, 45, 50, 55, 59, 64], True), "mute": ([45, 50, 55, 59, 64], True)}
CENTRE = {"uke": 67, "guitar": 57, "nylon": 57, "mute": 57, "marimba": 64, "epiano": 62, "musicbox": 79,
          "kalimba": 72, "piano": 63, "glock": 84}
LEAD_RANGE = {"whistle": (74, 93), "glock": (74, 93), "marimba": (60, 84), "kalimba": (65, 89),
              "musicbox": (72, 91), "piano": (62, 86), "uke": (64, 84), "epiano": (60, 84)}
BELL_RANGE = {"glock": (79, 100), "musicbox": (79, 98), "kalimba": (72, 93), "piano": (72, 96)}

# ---------------------------------------------------------------------------------------------
# Patterns. Strums are one character per grid slot of a bar (8 / 16 / 12 slots by feel):
# D d down strokes (strong, light), U u up strokes, x a damped 'chuck', . nothing.
# ---------------------------------------------------------------------------------------------
N_ = None
STRUM = {
    "s8": {"island": "D.du.uDu", "folk": "D.dud.du", "chuck": "D.xuD.xu", "drive": "DuduDudu",
           "offbeat": ".U.u.U.u", "quarters": "D.d.D.d.", "sparse": "D...d.u."},
    "s16": {"island": "D...d.u...u.D.u.", "folk": "D...d.u.D...d.u.", "chuck": "D...x.u.D...x.u.",
            "drive": "D.u.d.u.D.u.d.u.", "offbeat": "..U...u...U...u.", "quarters": "D...d...D...d...",
            "sparse": "D.......d.....u."},
    "c": {"island": "D..d.uD..d.u", "folk": "D.ud.uD.ud.u", "chuck": "D..x.uD..x.u", "drive": "D.uD.uD.uD.u",
          "offbeat": "..U..u..U..u", "quarters": "D..d..D..d..", "sparse": "D.....d....u"},
}
ARP = {
    "s8": {"roll": [0, 2, 3, 2, 1, 2, 3, 2], "travis": [0, 2, 1, 3, 0, 2, 1, 3], "alberti": [0, 2, 1, 2, 0, 2, 1, 2],
           "up": [0, 1, 2, 3, 2, 1, 2, 3], "skip": [0, 3, 1, 3, 2, 3, 1, 3], "sparse": [0, N_, 2, 3, N_, 2, 1, N_]},
    "s16": {"roll": [0, 2, 3, 2, 1, 2, 3, 2, 0, 2, 3, 2, 1, 3, 2, 1],
            "travis": [0, N_, 2, N_, 1, N_, 3, 2, 0, N_, 2, N_, 1, 3, 2, N_],
            "alberti": [0, 2, 1, 2] * 4, "up": [0, 1, 2, 3, 2, 1, 2, 3, 0, 1, 2, 3, 2, 3, 2, 1],
            "skip": [0, N_, 3, 1, N_, 3, 2, N_, 0, N_, 3, 1, N_, 3, 2, 3],
            "sparse": [0, N_, N_, 2, N_, N_, 3, N_, N_, 2, N_, N_, 1, N_, 2, N_]},
    "c": {"roll": [0, 2, 3, 1, 2, 3] * 2, "travis": [0, 2, 1, 3, 2, 1] * 2, "alberti": [0, 2, 1] * 4,
          "up": [0, 1, 2, 3, 2, 1] * 2, "skip": [0, 3, 2, 1, 3, 2] * 2,
          "sparse": [0, N_, 2, 3, N_, 2, 0, N_, 3, 2, N_, 1]},
}
T3 = 1.0 / 3.0
COMP = {                                                  # (beat, length in beats, strength)
    "s": {"quarters": [(0, 1, .9), (1, 1, .7), (2, 1, .8), (3, 1, .7)], "halves": [(0, 2, .85), (2, 2, .75)],
          "whole": [(0, 4, .8)], "push": [(0, 1.5, .9), (1.5, 1.5, .75), (3, 1, .7)],
          "offbeats": [(0.5, .5, .7), (1.5, .5, .8), (2.5, .5, .7), (3.5, .5, .8)],
          "eighths": [(i * .5, .5, .85 if i % 2 == 0 else .58) for i in range(8)],
          "lilt": [(0, 1.5, .9), (1.5, .5, .6), (2, 1.5, .8), (3.5, .5, .6)]},
    "c": {"quarters": [(0, 1, .9), (1, 1, .7), (2, 1, .8), (3, 1, .7)], "halves": [(0, 2, .85), (2, 2, .75)],
          "whole": [(0, 4, .8)], "push": [(0, 5 * T3, .9), (5 * T3, 4 * T3, .75), (3, 1, .7)],
          "offbeats": [(b + 2 * T3, T3, .75) for b in range(4)],
          "eighths": [(i * T3, T3, (.85, .5, .6)[i % 3]) for i in range(12)],
          "lilt": [(b + o, d, v) for b in range(4) for o, d, v in ((0, 2 * T3, .85 if b % 2 == 0 else .72), (2 * T3, T3, .55))]},
}
BASS = {                                                  # (beat, length, which note, strength)
    "s": {"hold": [(0, 4, "R", .9)], "two": [(0, 2, "R", .9), (2, 2, "5", .8)],
          "pop": [(0, 1.5, "R", .9), (1.5, .5, "R", .7), (2, 1.5, "R", .85), (3.5, .5, "a", .7)],
          "bounce": [(0, 1, "R", .9), (1.5, .5, "8", .7), (2, 1, "R", .85), (3.5, .5, "8", .7)],
          "drive8": [(i * .5, .5, "a" if i == 7 else "R", .9 if i % 2 == 0 else .68) for i in range(8)],
          "walk": [(0, 1, "R", .9), (1, 1, "3", .75), (2, 1, "5", .8), (3, 1, "a", .75)],
          "dotted": [(0, 1.5, "R", .9), (1.5, .5, "5", .7), (2, 2, "R", .85)]},
    "c": {"hold": [(0, 4, "R", .9)], "two": [(0, 2, "R", .9), (2, 5 * T3, "5", .8), (3 + 2 * T3, T3, "a", .65)],
          "pop": [(0, 5 * T3, "R", .9), (5 * T3, T3, "R", .7), (2, 5 * T3, "R", .85), (3 + 2 * T3, T3, "a", .7)],
          "bounce": [(0, 2 * T3, "R", .9), (5 * T3, T3, "8", .7), (2, 2 * T3, "R", .85), (3 + 2 * T3, T3, "8", .7)],
          "drive8": [(i * T3, T3, "R", (.9, .55, .7)[i % 3]) for i in range(12)],
          "walk": [(0, 1, "R", .9), (1, 1, "3", .75), (2, 1, "5", .8), (3, 1, "a", .75)],
          "dotted": [(0, 5 * T3, "R", .9), (5 * T3, T3, "5", .7), (2, 2, "R", .85)]},
}
KITS = {   # low drum + its beats, the backbeat sound + its beats, how the shaker and tambourine go
    "clap": dict(low="kick", low_at=[(0, 1), (2, .9)], low_alt=[(0, 1), (2, .85), (2.5, .6)],
                 back="clap", back_at=[(1, .9), (3, 1)], shaker="all", tamb="back"),
    "snap": dict(low="kick", low_at=[(0, 1), (2.5, .75)], low_alt=[(0, 1), (2, .8), (2.5, .6)],
                 back="snap", back_at=[(1, .9), (3, 1)], shaker="all", tamb="back"),
    "stomp": dict(low="stomp", low_at=[(0, 1), (2, .95)], low_alt=[(0, 1), (2, .95), (3.5, .55)],
                  back="clap", back_at=[(1, .9), (3, 1)], shaker="off", tamb="all"),
    "stomp2": dict(low="stomp", low_at=[(0, 1), (0.5, .7), (2, .95), (2.5, .7)],
                   low_alt=[(0, 1), (0.5, .7), (2, .95), (2.5, .7)],
                   back="clap", back_at=[(1, .9), (3, 1)], shaker="off", tamb="all"),
    "four": dict(low="kick", low_at=[(0, 1), (1, .8), (2, .95), (3, .8)], low_alt=[(0, 1), (1, .8), (2, .95), (3, .8)],
                 back="clap", back_at=[(1, .9), (3, 1)], shaker="off", tamb="all"),
    "brush": dict(low="kick", low_at=[(0, .9), (2, .8)], low_alt=[(0, .9), (2, .8), (3.5, .5)],
                  back="rim", back_at=[(1, .85), (3, .95)], shaker="all", tamb="back"),
    "light": dict(low="kick", low_at=[(0, .8)], low_alt=[(0, .8), (2, .6)],
                  back="snap", back_at=[(1, .7), (3, .85)], shaker="all", tamb="back"),
    "wood": dict(low="kick", low_at=[(0, 1), (2, .85)], low_alt=[(0, 1), (2, .85), (2.5, .55)],
                 back="wood", back_at=[(1, .85), (2.5, .6), (3, .9)], shaker="all", tamb="back"),
}
# Melody rhythms: one bar each, (beat, length).
CELLS = {
    "s": [[(0, 1), (1, .5), (1.5, .5), (2, 1.5)], [(0, .5), (.5, .5), (1, 1), (2, .5), (2.5, .5), (3, 1)],
          [(0, 1.5), (1.5, .5), (2, 1), (3, 1)], [(.5, .5), (1, .5), (1.5, .5), (2, 2)],
          [(0, 1.5), (1.5, 1.5), (3, 1)], [(0, .5), (.5, 1), (1.5, .5), (2, 1), (3, .5), (3.5, .5)],
          [(0, 1), (1, 1), (2, .5), (2.5, .5), (3, 1)], [(0, .5), (.5, .5), (1, .5), (1.5, 1.5), (3, 1)],
          [(0, 1), (1.5, .5), (2, .5), (2.5, .5), (3, 1)]],
    "c": [[(0, 2 * T3), (2 * T3, T3), (1, 1), (2, 2 * T3), (2 + 2 * T3, T3), (3, 1)],
          [(0, 1), (1, T3), (1 + T3, T3), (1 + 2 * T3, T3), (2, 2)],
          [(0, T3), (T3, T3), (2 * T3, T3), (1, 1), (2, 1), (3, 1)],
          [(0, 1), (1, 2 * T3), (1 + 2 * T3, T3), (2, 2)], [(0, 2), (2, 2 * T3), (2 + 2 * T3, T3), (3, 1)],
          [(0, 2 * T3), (2 * T3, T3), (1, 2 * T3), (1 + 2 * T3, T3), (2, 1), (3, 1)]],
}
CADENCES = {"s": [[(0, 1), (1, 1), (2, 2)], [(0, 1.5), (1.5, .5), (2, 2)], [(0, .5), (.5, .5), (1, 1), (2, 2)]],
            "c": [[(0, 1), (1, 1), (2, 2)], [(0, 2 * T3), (2 * T3, T3), (1, 1), (2, 2)], [(0, 1), (1, 2 * T3), (1 + 2 * T3, T3), (2, 2)]]}
SHAPES_A = ("arch", "dip", "turn", "hold", "zig", "fall", "hold2")
SHAPES_B = ("rise", "arch", "zig", "hold")


def contour(name, n):
    """n−1 steps along the scale for an n-note motif."""
    k = n - 1
    if name == "arch":
        d = [1] * ((k + 1) // 2) + [-1] * (k // 2)
    elif name == "dip":
        d = [-1] * ((k + 1) // 2) + [1] * (k // 2)
    elif name == "rise":
        d = [1] * k
    elif name == "fall":
        d = [-1] * k
    elif name == "zig":
        d = [2 if i % 2 == 0 else -1 for i in range(k)]
    elif name == "turn":
        d = [(1, -1, -1, 1)[i % 4] for i in range(k)]
    elif name == "hold":
        d = [(0, 1, 0, -1)[i % 4] for i in range(k)]
    else:
        d = [(0, 0, 2, -1)[i % 4] for i in range(k)]
    return d


# ---------------------------------------------------------------------------------------------
# The piece: bars, sections, and who plays where
# ---------------------------------------------------------------------------------------------
class Bar:
    def __init__(self, idx, sec, k, chords):
        self.idx, self.sec, self.k, self.chords = idx, sec, k, chords       # chords: [(beat, Chord)]

    def chord(self, beat):
        c = self.chords[0][1]
        for b, ch in self.chords:
            if beat + 1e-6 >= b:
                c = ch
        return c


def form(sp):
    """The bars of a track: how many (about 32 s, ending on a bar line), and each one's section."""
    tonic = PITCH[sp["key"]]
    n = int(round(32.0 / (240.0 / sp["bpm"])))
    intro = 2 if n % 2 else 1
    layout = {10: [("A", 4), ("B", 4), ("A3", 2)], 12: [("A", 4), ("B", 4), ("A3", 4)],
              14: [("A", 4), ("A2", 4), ("B", 4), ("A3", 2)],
              16: [("A", 4), ("A2", 4), ("B", 4), ("A3", 4)]}[n - intro - 1]

    def parse(text):
        return [[(2.0 * i, Chord(tok, tonic)) for i, tok in enumerate(bar.split("_"))] for bar in text.split()]

    pa, pb = parse(sp["prog_a"]), parse(sp["prog_b"])
    bars = [Bar(i, "intro", i, ch) for i, ch in enumerate(pa[-intro:])]     # the intro: the end of A's chords
    for name, count in layout:
        for k in range(count):
            bars.append(Bar(len(bars), name, k, (pb if name == "B" else pa)[k]))
    home = pa[0][0][1].token if pa[0][0][1].is_home else "I"
    bars.append(Bar(len(bars), "final", 0, [(0.0, Chord(home, tonic))]))
    return bars


def seconds_of(sp):
    return round(len(form(sp)) * 240.0 / sp["bpm"], 2)


class Stem:
    """One layer's stereo audio."""

    def __init__(self, n):
        self.b = np.zeros((n, 2), np.float32)
        self.used = False

    def add(self, seg, t, pan=0.0, gain=1.0):
        i0 = int(round(t * SR))
        if i0 < 0:
            seg, i0 = seg[-i0:], 0
        n = min(len(seg), len(self.b) - i0)
        if n <= 0:
            return
        self.used = True
        if seg.ndim == 2:
            self.b[i0:i0 + n] += seg[:n] * gain
            return
        th = (pan + 1.0) * math.pi / 4.0
        self.b[i0:i0 + n, 0] += seg[:n] * (gain * math.cos(th))
        self.b[i0:i0 + n, 1] += seg[:n] * (gain * math.sin(th))

    def play(self, inst, m, t, vel, pan=0.0, dur=None, rel=0.04):
        """A note: harder = louder and brighter; `dur` damps it (with a fade), None lets it ring."""
        base, extra = note(inst, m)
        n = len(base) if (dur is None or inst in RINGS) else min(len(base), int((dur + rel) * SR))
        seg = (base[:n] + (0.15 + 0.85 * min(vel, 1.0)) * extra[:n]) * (max(vel, 0.05) ** 1.2)
        if n < len(base):
            ramp_out(seg, rel * 1000.0)
        self.add(seg, t, pan)


class Piece:
    def __init__(self, sp):
        self.sp = sp
        self.rng = np.random.default_rng([SEED, sp["n"]])
        self.feel = sp["feel"]
        self.group = "c" if self.feel == "c" else "s"
        self.grid = {"s8": 8, "sw": 8, "s16": 16, "c": 12}[self.feel]
        self.tables = "s8" if self.feel == "sw" else self.feel
        self.spb = 60.0 / sp["bpm"]
        self.swing = 0.60 + 0.04 * self.rng.random() if self.feel == "sw" else 0.5
        self.tonic = PITCH[sp["key"]]
        self.bars = form(sp)
        self.n = int(round(len(self.bars) * 4 * self.spb * SR))
        self.t0 = 0.02
        self.sections = []                      # (name, first bar, bars)
        for b in self.bars:
            if not self.sections or self.sections[-1][0] != b.sec:
                self.sections.append([b.sec, b.idx, 0])
            self.sections[-1][2] += 1
        self.has_a2 = any(s[0] == "A2" for s in self.sections)
        self.energetic = sp["mood"] in ("Bright", "Bouncy", "Driving")

    def T(self, beat):
        """Seconds at a beat of the piece (swung when the feel is)."""
        whole = math.floor(beat + 1e-9)
        frac = beat - whole
        s = self.swing
        frac = frac * (s / 0.5) if frac < 0.5 else s + (frac - 0.5) * ((1.0 - s) / 0.5)
        return self.t0 + (whole + frac) * self.spb

    def jit(self, ms):
        return float(self.rng.normal(0.0, ms / 1000.0))

    def vel(self, v, spread=0.07):
        return float(np.clip(v * (1.0 + self.rng.normal(0.0, spread)), 0.05, 1.1))


SECTION_LEVEL = {"intro": 0.80, "A": 0.90, "A2": 0.96, "B": 0.86, "A3": 1.0, "final": 1.0}


def harmony_on(pc, which, bar):
    """Whether a harmony layer plays in this bar, and its pattern there (None = the layer's own)."""
    sec, style = bar.sec, pc.sp["bstyle"]
    if which == "h1":
        if sec == "B" and style == "break":
            return True, "sparse"
        return True, None
    if sec in ("A2", "A3"):
        return True, None
    if sec == "B":
        return (style == "lift" or not pc.has_a2), None
    return False, None


def render_strum(pc, stem, inst, name, which, pan, chuck_stem):
    opens, bass_first = STRINGS.get(inst, STRINGS["uke"])
    events = []                                      # (beat, char, chord, level)
    for bar in pc.bars:
        on, over = harmony_on(pc, which, bar)
        if not on:
            continue
        if bar.sec == "final":
            events.append((bar.idx * 4.0, "F", bar.chord(0), 1.0))
            continue
        pat = STRUM[pc.tables][over or name]
        for i, c in enumerate(pat):
            if c != ".":
                beat = i * 4.0 / pc.grid
                events.append((bar.idx * 4.0 + beat, c, bar.chord(beat), SECTION_LEVEL[bar.sec]))
    for j, (beat, c, ch, level) in enumerate(events):
        t = pc.T(beat) + pc.jit(4.0)
        nxt = pc.T(events[j + 1][0]) if j + 1 < len(events) else t + 4.0
        notes = voice_strings(ch, opens, bass_first)
        k = len(notes)
        if c == "x":
            chuck_stem.add(perc("chuck", j) * pc.vel(0.5), t, pan)
            for s, m in enumerate(notes):
                stem.play(inst, m, t + s * 0.004, pc.vel(0.4), pan + (s / max(1, k - 1) - 0.5) * 0.8, dur=0.035, rel=0.02)
            continue
        down = c in "DdF"
        strength = {"D": 1.0, "d": 0.72, "U": 0.78, "u": 0.55, "F": 1.0}[c] * level
        order = list(range(k)) if down else list(range(k - 1, max(-1, k - 4), -1))
        gap = (0.030 if c == "F" else (0.014 if down else 0.010)) * pc.rng.uniform(0.85, 1.2)
        start = t - gap * (len(order) - 1) / 2.0 if c != "F" else t
        for o, s in enumerate(order):
            v = pc.vel(strength * (1.0 - 0.12 * o / max(1, len(order) - 1)))
            ts = start + o * gap
            stem.play(inst, notes[s], ts, v, pan + (s / max(1, k - 1) - 0.5) * 0.8,
                      dur=None if c == "F" else max(0.05, nxt - ts - 0.01), rel=0.03)


def render_arp(pc, stem, inst, name, which, pan):
    for bar in pc.bars:
        on, over = harmony_on(pc, which, bar)
        if not on:
            continue
        level = SECTION_LEVEL[bar.sec] * (0.85 if over else 1.0)
        if bar.sec == "final":
            notes = voice_close(bar.chord(0), CENTRE[inst])
            for s, m in enumerate(notes):                       # a rolled chord
                stem.play(inst, m, pc.T(bar.idx * 4.0) + s * 0.045, pc.vel(0.9), pan + (s - 1.5) * 0.1)
            continue
        pat = ARP[pc.tables][name]
        per_beat = pc.grid // 4
        for i, s in enumerate(pat):
            if s is None:
                continue
            beat = i * 4.0 / pc.grid
            ch = bar.chord(beat)
            notes = voice_close(ch, CENTRE[inst])
            accent = 0.92 if i % per_beat == 0 else 0.68
            if i == 0:
                accent = 1.0
            end = 4.0 if len(bar.chords) == 1 or beat >= 2.0 else 2.0
            ring = (pc.T(bar.idx * 4.0 + end) - pc.T(bar.idx * 4.0 + beat)) + 0.12
            stem.play(inst, notes[s], pc.T(bar.idx * 4.0 + beat) + pc.jit(4.0), pc.vel(accent * level),
                      pan + (s - 1.5) * 0.22, dur=min(ring, 2.6), rel=0.08)


def render_comp(pc, stem, inst, name, which, pan):
    for bar in pc.bars:
        on, over = harmony_on(pc, which, bar)
        if not on:
            continue
        level = SECTION_LEVEL[bar.sec]
        pat = COMP[pc.group][name]
        if bar.sec == "final":
            pat = [(0, 4, 1.0)]
        elif over:
            pat = COMP[pc.group]["halves"]
        for beat, length, strength in pat:
            ch = bar.chord(beat)
            notes = voice_close(ch, CENTRE[inst], 3 if inst == "piano" and name == "eighths" else 4)
            t = pc.T(bar.idx * 4.0 + beat) + pc.jit(4.0)
            dur = pc.T(bar.idx * 4.0 + beat + length) - pc.T(bar.idx * 4.0 + beat)
            for s, m in enumerate(notes):
                stem.play(inst, m, t + s * 0.005 + abs(pc.jit(2.0)), pc.vel(strength * level * (0.9 if s else 1.0)),
                          pan + (s - 1.5) * 0.1, dur=dur * (0.95 if length >= 1 else 0.8), rel=0.09)


def render_bass(pc, stem):
    spans = [(bar.idx * 4.0 + b, ch) for bar in pc.bars for b, ch in bar.chords]

    def root_of(ch):
        return 36 + ch.bass % 12                                # C2 … B2

    def next_root(beat):
        for b, ch in spans:
            if b > beat + 1e-6:
                return root_of(ch)
        return None

    for bar in pc.bars:
        sec = bar.sec
        if sec == "intro":
            continue
        name = pc.sp["bass"]
        if sec == "B" and pc.sp["bstyle"] == "break":
            name = "hold"
        pat = list(BASS[pc.group][name])
        if sec == "final":
            pat = [(0, 3.5, "R", 1.0)]
        if len(bar.chords) == 2:                               # two chords: the first half of the pattern under each
            half = [(b, min(ln, 2.0 - b), tone, v) for b, ln, tone, v in pat if b < 2.0 - 1e-6]
            pat = half + [(b + 2.0, ln, tone, v * 0.95) for b, ln, tone, v in half]
        for beat, length, tone, strength in pat:
            ch = bar.chord(beat)
            r = root_of(ch)
            fifth = (ch.triad[2] - ch.root) % 12
            third = (ch.triad[1] - ch.root) % 12
            plain = ch.bass == ch.root                          # under a slash chord the bass stays on its note
            if tone == "R":
                m = r
            elif tone == "5":
                m = r + (fifth if plain else 0)
                if m > 50:
                    m -= 12
            elif tone == "3":
                m = r + (third if plain else 0)
            elif tone == "8":
                m = r + 12
            else:                                               # an approach to the next root, from a scale step below or above
                nr = next_root(bar.idx * 4.0 + beat)
                if nr is None or nr == r:
                    m = r + (fifth if plain else 0)
                    if m > 50:
                        m -= 12
                else:
                    below = nr - 1
                    while (below - pc.tonic) % 12 not in MAJOR:
                        below -= 1
                    above = nr + 1
                    while (above - pc.tonic) % 12 not in MAJOR:
                        above += 1
                    m = below if r <= nr else above
            end = min(beat + length, 2.0 if (len(bar.chords) == 2 and beat < 2.0) else 4.0)
            t = pc.T(bar.idx * 4.0 + beat) + pc.jit(3.0)
            dur = pc.T(bar.idx * 4.0 + end) - pc.T(bar.idx * 4.0 + beat)
            stem.play("bass", m, t, pc.vel(strength * (0.85 + 0.15 * SECTION_LEVEL[sec]), 0.05), 0.0,
                      dur=max(0.08, dur * 0.93), rel=0.05)


def render_drums(pc, stems):
    kit = KITS[pc.sp["kit"]]
    third = pc.group == "c"
    sub = {"s8": 0.5, "sw": 0.5, "s16": 0.25, "c": T3}[pc.feel]
    hit = 0
    for bar in pc.bars:
        sec, base = bar.sec, bar.idx * 4.0
        next_sec = pc.bars[bar.idx + 1].sec if bar.idx + 1 < len(pc.bars) else None
        brk = sec == "B" and pc.sp["bstyle"] == "break"
        level = SECTION_LEVEL[sec]
        low = back = shaker = tamb = False
        if sec == "intro":
            shaker = bar.k == 1
        elif sec == "A":
            low, shaker, back = True, True, pc.energetic or not pc.has_a2
        elif sec == "A2":
            low = back = shaker = True
        elif sec == "B":
            low, back, shaker, tamb = not brk, True, True, not brk
        elif sec == "A3":
            low = back = shaker = tamb = True
        if sec == "final":
            stems[kit["low"]].add(perc(kit["low"], 0), pc.T(base), 0.0, 1.0)
            if pc.energetic:
                stems[kit["back"]].add(perc(kit["back"], 1), pc.T(base) + 0.004, 0.15, 0.8)
            continue
        if low:
            for beat, v in (kit["low_alt"] if sec in ("A2", "A3") and bar.k % 2 == 1 else kit["low_at"]):
                beat = round(beat / sub) * sub if third else beat
                stems[kit["low"]].add(perc(kit["low"], hit), pc.T(base + beat) + pc.jit(2.0), 0.0, pc.vel(v * level, 0.04))
                hit += 1
        if back:
            at = list(kit["back_at"])
            soft = 0.72 if (brk or (sec == "A" and not pc.energetic)) else 1.0
            if sec != "A3" and next_sec == "A3" and not brk and kit["back"] == "clap":
                at += [(2.5, .6), (3.5, .75)]                   # a little push into the last section
            for beat, v in at:
                beat = round(beat / sub) * sub if third else beat
                pan = {"clap": 0.0, "snap": 0.22, "rim": -0.2, "wood": 0.3}[kit["back"]]
                stems[kit["back"]].add(perc(kit["back"], hit), pc.T(base + beat) + pc.jit(3.0), pan,
                                       pc.vel(v * level * soft, 0.06))
                hit += 1
        if shaker:
            steps = int(round(4.0 / sub))
            for i in range(steps):
                beat = i * sub
                on_beat = abs(beat - round(beat)) < 1e-6
                if kit["shaker"] == "off" and on_beat:
                    continue
                if pc.feel == "s16":
                    v = (0.85, 0.40, 0.62, 0.40)[i % 4]
                elif third:
                    v = (0.85, 0.42, 0.60)[i % 3]
                else:
                    v = 0.80 if on_beat else 0.58
                if kit["shaker"] == "off":
                    v = 0.8
                stems["shaker"].add(perc("shaker", hit), pc.T(base + beat) - 0.008 + pc.jit(3.0), 0.5, pc.vel(v * level, 0.1))
                hit += 1
        if tamb:
            beats = [1.0, 3.0] if kit["tamb"] == "back" else [i * (1.0 if third else 0.5) for i in range(4 if third else 8)]
            for beat in beats:
                strong = abs(beat % 2 - 1.0) < 1e-6
                stems["tamb"].add(perc("tamb", hit), pc.T(base + beat) + pc.jit(3.0), -0.45,
                                  pc.vel((0.9 if strong else 0.45) * level, 0.08))
                hit += 1


# --- the tune ---------------------------------------------------------------------------------
def make_phrase(pc, rng, chord_at, lo, hi, anchor):
    """Four bars of melody as (beat from the section's start, length, pitch, strength): a one-bar
    motif, the motif again over the next chord with its end changed, a second idea higher up, and a
    cadence that steps onto a note of the last chord — A A' B A."""
    ladder = [m for m in range(lo, hi + 1) if (m - pc.tonic) % 12 in PENTATONIC]
    cells = CELLS[pc.group]
    ia = int(rng.integers(len(cells)))
    ib = int((ia + 1 + rng.integers(len(cells) - 1)) % len(cells))
    ca, cb = cells[ia], cells[ib]
    sa = contour(SHAPES_A[int(rng.integers(len(SHAPES_A)))], len(ca))
    sa2 = list(sa)
    sa2[-1] = -sa2[-1] if sa2[-1] else int(rng.choice([-1, 1]))
    sb = contour(SHAPES_B[int(rng.integers(len(SHAPES_B)))], len(cb))
    cad = CADENCES[pc.group][int(rng.integers(len(CADENCES[pc.group])))]

    def tones(ch):
        return [m for m in range(lo, hi + 1) if m % 12 in ch.triad]

    def nearest(cands, p, prefer=0):
        return min(cands, key=lambda m: (abs(m - p), -prefer * (m - p)))

    def step(p, d):
        if d == 0:
            return p
        i = min(range(len(ladder)), key=lambda j: abs(ladder[j] - p))
        if ladder[i] != p:                                   # off the scale (a chord note): move to the next scale note that way
            i = i if (ladder[i] - p) * d > 0 else i + (1 if d > 0 else -1)
            d -= 1 if d > 0 else -1
        j = i + d
        if j < 0 or j >= len(ladder):
            j = i - d
        return ladder[int(np.clip(j, 0, len(ladder) - 1))]

    def clash(p, ch):                                        # a semitone above a chord note grates
        return any((p - t) % 12 == 1 for t in ch.triad)

    out = []
    p = anchor
    plan = [(ca, sa, 0), (ca, sa2, int(rng.choice([0, 0, 2, -2, 3]))), (cb, sb, int(rng.choice([3, 4, 5]))), None]
    for bar, item in enumerate(plan):
        if item is None:                                     # the cadence: walk by step onto a stable chord note
            ch = chord_at(bar, cad[-1][0])
            target = nearest([m for m in range(lo, hi + 1) if m % 12 in ch.stable], p - 1)
            direction = 1 if rng.random() < 0.65 else -1     # mostly from above
            pitches = [target]
            for _ in range(len(cad) - 1):
                pitches.insert(0, step(pitches[0], direction))
            for (onset, length), q in zip(cad, pitches):
                out.append((bar * 4.0 + onset, length, q, 0.95 if onset in (0, 2) else 0.8))
            p = target
            continue
        cell, shape_, shift = item
        for i, (onset, length) in enumerate(cell):
            ch = chord_at(bar, onset)
            if i == 0:
                q = nearest(tones(ch), anchor + shift)
            else:
                d = shape_[i - 1]
                q = step(p, d)
                strong = abs(onset - 2.0) < 1e-6 or length >= 1.5
                if strong:
                    q = nearest(tones(ch), q, d)
                elif clash(q, ch):
                    q = step(q, d if d else 1)
                if len(out) >= 2 and out[-1][2] == q and out[-2][2] == q:      # not a third time on one note
                    others = [m for m in (tones(ch) if strong else ladder) if m != q]
                    q = nearest(others, q, d if d else 1)
            out.append((bar * 4.0 + onset, length, q, 0.95 if onset in (0, 2) else 0.8))
            p = q
    return out, ladder


def ornament(pc, rng, phrase, ladder):
    """The tune the second time round: some long notes turned into two, and a pickup into the next bar."""
    c = pc.group == "c"
    out = []
    for i, (beat, length, p, v) in enumerate(phrase):
        nxt = phrase[i + 1] if i + 1 < len(phrase) else None
        bar_end = (math.floor(beat / 4.0 + 1e-6) + 1) * 4.0
        if nxt and length >= 1.0 and length < 2.0 and rng.random() < 0.45:
            first = (2 * T3 if length == 1.0 else length / 2.0) if c else length / 2.0
            i0 = min(range(len(ladder)), key=lambda j: abs(ladder[j] - p))
            q = ladder[int(np.clip(i0 + (1 if nxt[2] >= p else -1), 0, len(ladder) - 1))]
            out += [(beat, first, p, v), (beat + first, length - first, q, v * 0.85)]
        else:
            out.append((beat, length, p, v))
        if nxt and abs(nxt[0] - bar_end) < 1e-6 and beat + length <= bar_end - (T3 if c else 0.5) + 1e-6 \
                and rng.random() < 0.6:
            i1 = min(range(len(ladder)), key=lambda j: abs(ladder[j] - nxt[2]))
            q = ladder[max(0, i1 - 1)]
            out.append((bar_end - (T3 if c else 0.5), T3 if c else 0.5, q, 0.7))
    return sorted(out)


def render_melody(pc, lead_a, lead_b, bell):
    """Writes the lead (the B section's on its own stem) and the bell that doubles it."""
    sp = pc.sp
    rng_a = np.random.default_rng([SEED, sp["n"], 1])
    rng_b = np.random.default_rng([SEED, sp["n"], 2])
    secs = {s[0]: s for s in pc.sections}

    def chords_of(name):
        first = secs[name][1]
        return lambda bar, beat: pc.bars[min(first + bar, first + secs[name][2] - 1)].chord(beat)

    lo, hi = LEAD_RANGE[sp["lead"]]
    phrase_a, ladder_a = make_phrase(pc, rng_a, chords_of("A"), lo, hi, int(lo + (hi - lo) * 0.42))
    lo2, hi2 = LEAD_RANGE[sp["lead2"]]
    phrase_b, _ = make_phrase(pc, rng_b, chords_of("B"), lo2, hi2, int(lo2 + (hi2 - lo2) * 0.5))
    top = max(p for _, _, p, _ in phrase_a)
    lift = 12 if top + 12 <= hi + 3 and sp["lead"] not in ("whistle", "glock", "musicbox") else 0
    bell_inst = sp["bell"]

    def sing(inst, notes, first_bar, bars, level, pan, double, lead=lead_a):
        notes = [x for x in notes if x[0] < bars * 4.0 - 1e-6]
        for i, (beat, length, p, v) in enumerate(notes):
            t = pc.T(first_bar * 4.0 + beat) + pc.jit(5.0)
            nxt = notes[i + 1][0] if i + 1 < len(notes) else beat + length
            dur = pc.T(first_bar * 4.0 + beat + length) - pc.T(first_bar * 4.0 + beat)
            if inst == "whistle":
                lead.add(whistle(hz(p), max(0.09, dur * 0.93 - 0.03), pc.rng) * (pc.vel(v * level, 0.05) ** 1.1), t, pan)
            else:
                ring = pc.T(first_bar * 4.0 + max(nxt, beat + length)) - pc.T(first_bar * 4.0 + beat) + 0.10
                lead.play(inst, p, t, pc.vel(v * level), pan, dur=ring, rel=0.10)
            if bell_inst and bell_inst != inst and double and (double == "all" or beat % 2.0 < 1e-6) and length >= 0.45:
                blo, bhi = BELL_RANGE[bell_inst]
                q = p + 12
                while q < blo:
                    q += 12
                while q > bhi:
                    q -= 12
                bell.play(bell_inst, q, t + 0.006, pc.vel(v * level * 0.8), 0.4)

    last = None
    for name, first, count in pc.sections:
        if name == "A":
            sing(sp["lead"], phrase_a, first, count, 0.92, 0.06, None)
        elif name == "A2":
            sing(sp["lead"], ornament(pc, rng_a, phrase_a, ladder_a), first, count, 0.96, 0.06, "strong")
        elif name == "B":
            sing(sp["lead2"], phrase_b, first, count, 0.92, -0.12, None, lead_b)
        elif name == "A3":
            notes = [(b, ln, p + lift, v) for b, ln, p, v in phrase_a]
            sing(sp["lead"], notes, first, count, 1.0, 0.06, "all")
            kept = [x for x in notes if x[0] < count * 4.0 - 1e-6]
            last = kept[-1][2]
        elif name == "final":
            home = min((m for m in range(lo, hi + 13) if m % 12 == pc.tonic), key=lambda m: abs(m - (last or lo + 7)))
            t = pc.T(first * 4.0)
            if sp["lead"] == "whistle":
                lead_a.add(whistle(hz(home), 2.0 * pc.spb, pc.rng) * 0.95, t, 0.06)
            else:
                lead_a.play(sp["lead"], home, t, 0.95, 0.06)
            ding = bell_inst or ("glock" if sp["lead"] != "glock" else "musicbox")
            blo, bhi = BELL_RANGE.get(ding, (79, 100))
            q = min((m for m in range(blo, bhi + 1) if m % 12 == pc.tonic), key=lambda m: abs(m - (blo + 9)))
            bell.play(ding, q, t + 0.01, 0.8, 0.4)
            bell.play(ding, q + (7 if q + 7 <= bhi else -5), pc.T(first * 4.0 + 1.0), 0.5, 0.3)
            bell.play(ding, q + (12 if q + 12 <= bhi else 0), pc.T(first * 4.0 + 2.0), 0.6, 0.45)   # the last note: two beats to ring


# ---------------------------------------------------------------------------------------------
# Mixing and mastering
# ---------------------------------------------------------------------------------------------
# Every stem is set to its own level (dB): tonal layers by their loudness while playing, with their
# attacks held to PEAK_OVER above that by the limiter; percussion by its peak. (level, reverb send)
LEVELS = {"lead": (-19.0, 0.24), "lead2": (-19.0, 0.24), "bell": (-27.0, 0.30), "h1": (-20.5, 0.15),
          "h2": (-25.5, 0.17), "bass": (-22.0, 0.0), "chuck": (-22.0, 0.08)}
PEAK_OVER = 12.0
PERC_LEVELS = {"kick": (-11.5, 0.02), "stomp": (-11.0, 0.07), "clap": (-10.5, 0.22), "snap": (-11.5, 0.25),
               "rim": (-13.5, 0.18), "wood": (-14.5, 0.20), "shaker": (-15.0, 0.06), "tamb": (-15.5, 0.10)}
LEAD_TRIM = {"whistle": -2.5, "glock": -1.0, "musicbox": -1.0, "kalimba": 0.5, "marimba": 1.0, "piano": 0.5}
H1_TRIM = {"strum": 0.0, "arp": 0.5, "comp": -0.5}
RING_TRIM = {"musicbox": -2.5, "kalimba": -1.0, "marimba": -1.0, "glock": -2.5}     # ringing layers pile up


def playing_rms(x):
    """RMS over the 200 ms blocks where the layer is actually playing (within 20 dB of its loudest)."""
    blk = int(0.2 * SR)
    nb = len(x) // blk
    p = (x[:nb * blk].astype(np.float64) ** 2).reshape(nb, blk, 2).mean(axis=(1, 2))
    if p.max() <= 0:
        return 0.0
    return float(math.sqrt(p[p > p.max() * 0.01].mean()))


_IR = None


def room():
    """The reverb: a made-up room — a few early reflections, then noise that dies away, faster at
    the top than the bottom, different in each ear. Convolving with it is the whole reverb."""
    global _IR
    if _IR is None:
        rng = np.random.default_rng([SEED, 4242])
        n = int(1.25 * SR)
        t = np.arange(n) / SR
        ir = np.zeros((n, 2))
        pre = int(0.012 * SR)
        for c in range(2):
            w = rng.standard_normal(n)
            tail = (shape(w, 180, 700) * np.exp(-6.91 * t / 1.0) + shape(w, 700, 3500) * np.exp(-6.91 * t / 0.85)
                    + 0.8 * shape(w, 3500, 9000) * np.exp(-6.91 * t / 0.45)) * (1.0 - np.exp(-t / 0.015))
            ir[pre:, c] = tail[:n - pre]
        ir /= math.sqrt((ir ** 2).sum() / 2.0)
        for k in range(7):                                    # early reflections, alternating sides
            i = int(rng.uniform(0.008, 0.055) * SR)
            ir[i, k % 2] += 0.35 * rng.uniform(0.5, 1.0) * (-1) ** k
        _IR = ir / math.sqrt((ir ** 2).sum() / 2.0)
    return _IR


def reverb(send):
    ir = room()
    n = len(send)
    m = pow2(n + len(ir))
    feed = [0.7 * send[:, 0] + 0.3 * send[:, 1], 0.7 * send[:, 1] + 0.3 * send[:, 0]]
    return np.stack([np.fft.irfft(np.fft.rfft(feed[c], m) * np.fft.rfft(ir[:, c], m), m)[:n] for c in range(2)], axis=1)


def k_weight(x):
    """x through the BS.1770 loudness weighting (a high shelf and a low cut), by its frequency response."""
    n = len(x)
    m = pow2(n)
    z = np.exp(-2j * np.pi * np.fft.rfftfreq(m, 1.0))

    def biquad(b, a):
        return (b[0] + b[1] * z + b[2] * z * z) / (1.0 + a[0] * z + a[1] * z * z)

    K = math.tan(math.pi * 1681.974450955533 / SR)
    vh = 10.0 ** (3.999843853973347 / 20.0)
    vb = vh ** 0.4996667741545416
    q = 0.7071752369554196
    a0 = 1.0 + K / q + K * K
    shelf = biquad([(vh + vb * K / q + K * K) / a0, 2.0 * (K * K - vh) / a0, (vh - vb * K / q + K * K) / a0],
                   [2.0 * (K * K - 1.0) / a0, (1.0 - K / q + K * K) / a0])
    K = math.tan(math.pi * 38.13547087602444 / SR)
    q = 0.5003270373238773
    a0 = 1.0 + K / q + K * K
    high = biquad([1.0, -2.0, 1.0], [2.0 * (K * K - 1.0) / a0, (1.0 - K / q + K * K) / a0])
    h = shelf * high
    return np.stack([np.fft.irfft(np.fft.rfft(x[:, c], m) * h, m)[:n] for c in range(2)], axis=1)


def loudness(x):
    """Integrated loudness, LUFS, the BS.1770 way (400 ms blocks, −70 and −10 LU gates)."""
    y = k_weight(x)
    blk, hop = int(0.4 * SR), int(0.1 * SR)
    c = np.concatenate([[0.0], np.cumsum((y ** 2).sum(axis=1))])
    starts = np.arange(0, len(y) - blk + 1, hop)
    z = (c[starts + blk] - c[starts]) / blk
    lk = -0.691 + 10.0 * np.log10(np.maximum(z, 1e-12))
    z1 = z[lk > -70.0]
    if not len(z1):
        return -100.0
    gate = -0.691 + 10.0 * math.log10(z1.mean()) - 10.0
    z2 = z[(lk > -70.0) & (lk > gate)]
    return -0.691 + 10.0 * math.log10(z2.mean())


def sliding_min(x, w):
    """The least of x over a window of w samples centred on each sample."""
    half = w // 2
    y = np.concatenate([np.ones(half), x, np.ones(w)])
    span = 1
    while 2 * span <= w:
        y = np.minimum(y[:-span], y[span:])
        span *= 2
    if span < w:
        y = np.minimum(y[:-(w - span)], y[(w - span):])
    return y[:len(x)]


def limit(x, ceiling):
    """A soft-knee look-ahead limiter. Up to 70 % of the ceiling nothing happens; above, a peak is
    eased towards the ceiling and never passes it. The gain is the least wanted over a 12 ms window,
    then smoothed over the same window — so it is already down when the peak arrives and it can
    never be above what the peak needs. Returns the audio and the gain."""
    peak = np.max(np.abs(x), axis=1)
    knee = 0.70 * ceiling
    over = np.maximum(peak - knee, 0.0)
    want = np.where(peak > knee, knee + (ceiling - knee) * np.tanh(over / (ceiling - knee)), peak)
    g = np.where(peak > knee, want / np.maximum(peak, 1e-9), 1.0)
    w = int(0.012 * SR) | 1
    g = sliding_min(g, w)
    c = np.cumsum(np.concatenate([np.ones(w // 2 + 1), g, np.ones(w // 2)]))
    g = (c[w:] - c[:-w]) / w
    return x * g[:, None], g


def true_peak(x):
    """The peak between samples too (4× oversampled through the spectrum), linear."""
    n = len(x)
    m = pow2(n)
    best = 0.0
    for c in range(x.shape[1]):
        s = np.fft.rfft(x[:, c], m)
        up = np.fft.irfft(np.concatenate([s, np.zeros(3 * (m // 2))]), 4 * m) * 4.0
        best = max(best, float(np.max(np.abs(up[:4 * n]))))
    return best


def air(x, gain_db=6.0, corner=2800.0):
    """A gentle lift of the top (a shelf above `corner`), so the plucks and shakers sparkle."""
    n = len(x)
    m = pow2(n + 2048)
    f = np.fft.rfftfreq(m, 1.0 / SR)
    g = 1.0 + (undb(gain_db) - 1.0) * f ** 2 / (f ** 2 + corner ** 2)
    return np.stack([np.fft.irfft(np.fft.rfft(x[:, c], m) * g, m)[:n] for c in range(2)], axis=1)


def master(mix, ceiling_db, stats=None):
    """Low rumble and the very top off, loudness to TARGET_LUFS, limiter, fades."""
    x = air(shape(mix, 32.0, 16500.0, 2))
    ceiling = undb(ceiling_db)
    gain = undb(TARGET_LUFS - loudness(x))
    y, g = x, None
    for _ in range(4):                                       # limiting takes a little loudness back: go round
        y, g = limit(x * gain, ceiling)
        gain *= undb(TARGET_LUFS - loudness(y))
    y, g = limit(x * gain, ceiling)
    k = int(0.010 * SR)
    y[:k] *= (0.5 - 0.5 * np.cos(np.pi * np.arange(k) / k))[:, None]
    k = int(0.40 * SR)
    y[-k:] *= (np.cos(0.5 * np.pi * np.arange(k) / k) ** 2)[:, None]
    if stats is not None:
        stats["limit_max_db"] = round(-db(g.min()), 2)
        stats["limit_share"] = round(float((g < undb(-0.5)).mean()), 4)
    return y


def render(i, stats=None):
    """Track i as stereo float audio (before mastering), and its Piece."""
    sp = spec(i)
    pc = Piece(sp)
    names = ["h1", "h2", "bass", "lead", "lead2", "bell", "chuck"] + list(PERC_LEVELS)
    stems = {k: Stem(pc.n) for k in names}
    for which, pan in (("h1", -0.10), ("h2", 0.30)):
        inst, style, name = sp[which]
        if style == "strum":
            render_strum(pc, stems[which], inst, name, which, pan, stems["chuck"])
        elif style == "arp":
            render_arp(pc, stems[which], inst, name, which, pan)
        else:
            render_comp(pc, stems[which], inst, name, which, pan)
    render_bass(pc, stems["bass"])
    render_drums(pc, stems)
    render_melody(pc, stems["lead"], stems["lead2"], stems["bell"])

    mix = np.zeros((pc.n, 2))
    send = np.zeros((pc.n, 2))
    for k, st in stems.items():
        if not st.used:
            continue
        peak = float(np.max(np.abs(st.b)))
        if k in PERC_LEVELS:
            level, wet = PERC_LEVELS[k]
            gain = undb(level) / peak
        else:
            level, wet = LEVELS[k]
            if k in ("lead", "lead2"):
                level += LEAD_TRIM.get(sp[k], 0.0)
            if k == "h1":
                level += H1_TRIM[sp["h1"][1]]
            if k in ("h1", "h2"):
                level += RING_TRIM.get(sp[k][0], 0.0)
            gain = undb(level) / playing_rms(st.b)
        part = st.b * gain
        if k in LEVELS and peak * gain > undb(level + PEAK_OVER):      # a peaky layer's attacks are held in
            part = limit(part, undb(level + PEAK_OVER))[0]
        if stats is not None:
            stats.setdefault("stems", {})[k] = (round(db(playing_rms(part)), 1), round(db(np.max(np.abs(part))), 1))
        mix += part
        if wet:
            send += part * wet
    mix += reverb(shape(send, 220.0, 8500.0, 1))
    return mix, pc


def encode(audio, path, title):
    """Float stereo → AAC in an .m4a, through ffmpeg's standard input (no file in between)."""
    cmd = [FFMPEG, "-v", "error", "-y", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "pipe:0",
           "-map_metadata", "-1", "-metadata", "title=" + title, "-c:a", "aac", "-b:a", BITRATE,
           "-ar", str(SR), "-ac", "2", "-fflags", "+bitexact", "-flags:a", "+bitexact",
           "-movflags", "+faststart", path]
    subprocess.run(cmd, input=audio.astype("<f4").tobytes(), check=True)


def decode(path):
    raw = subprocess.run([FFMPEG, "-v", "error", "-i", path, "-f", "f32le", "-ac", "2", "-ar", str(SR), "pipe:1"],
                         check=True, stdout=subprocess.PIPE).stdout
    return np.frombuffer(raw, "<f4").reshape(-1, 2).astype(np.float64)


def make(i, out, debug=False):
    """Render, master and encode track i into `out`; the encoded file is decoded again and, if its
    true peak is over the line, the track is mastered a little lower and encoded again."""
    stats = {} if debug else None
    mix, pc = render(i, stats)
    sp = pc.sp
    ceiling = CEILING_DB
    final = os.path.join(out, sp["id"] + ".m4a")
    with tempfile.TemporaryDirectory(prefix="vzmusic-") as tmp:
        scratch = os.path.join(tmp, sp["id"] + ".m4a")
        for _ in range(4):
            audio = master(mix, ceiling, stats)
            encode(audio, scratch, sp["title"])
            tp = db(true_peak(decode(scratch)))
            if tp <= TRUE_PEAK_MAX - 0.05:
                break
            ceiling -= tp - TRUE_PEAK_MAX + 0.25
        shutil.move(scratch, final)
    line = "%s  %-22s %3d bpm %-2s %-8s %5.2f s  true peak %5.2f dB" % (
        sp["id"], sp["title"], sp["bpm"], sp["key"], sp["mood"], pc.n / SR, tp)
    if debug:
        line += "\n     limiter: up to %.1f dB, working %.1f %% of the time; stems (level, peak): %s" % (
            stats["limit_max_db"], 100 * stats["limit_share"], stats["stems"])
    return line


def manifest():
    return [{"id": s["id"], "file": s["id"] + ".m4a", "title": s["title"], "mood": s["mood"], "bpm": s["bpm"],
             "key": s["key"], "seconds": seconds_of(s)} for s in (spec(i) for i in range(1, len(SPECS) + 1))]


# ---------------------------------------------------------------------------------------------
# --check: measure what is in the folder
# ---------------------------------------------------------------------------------------------
BANDS = (60, 120, 250, 500, 1000, 2000, 4000, 8000)


def probe(path):
    out = subprocess.run([FFPROBE, "-v", "error", "-show_entries",
                          "stream=codec_name,channels,sample_rate,bit_rate:format=duration", "-of", "json", path],
                         check=True, stdout=subprocess.PIPE).stdout
    d = json.loads(out)
    s = d["streams"][0]
    return s["codec_name"], int(s["channels"]), int(s["sample_rate"]), float(d["format"]["duration"]), \
        int(s.get("bit_rate", 0))


def measure(args):
    """One file's numbers and its problems (run in a worker)."""
    path, entry, intro_s = args
    bad = []
    codec, ch, sr, dur, rate = probe(path)
    if codec != "aac" or ch != 2 or sr != SR:
        bad.append("format %s/%d ch/%d Hz" % (codec, ch, sr))
    if not 28.0 <= dur <= 40.0:
        bad.append("length %.2f s" % dur)
    if abs(dur - entry["seconds"]) > 0.2:
        bad.append("length %.2f s, the list says %.2f" % (dur, entry["seconds"]))
    x = decode(path)
    peak = db(np.max(np.abs(x)))
    tp = db(true_peak(x))
    rms = db(math.sqrt(float((x ** 2).mean())))
    lufs = loudness(x)
    if peak >= 0.0 or tp > TRUE_PEAK_MAX:
        bad.append("peak %.2f dBFS, true peak %.2f" % (peak, tp))
    if not RMS_BAND[0] <= rms <= RMS_BAND[1]:
        bad.append("RMS %.2f dBFS, outside %.0f … %.0f" % (rms, RMS_BAND[0], RMS_BAND[1]))
    left, right = db(math.sqrt(float((x[:, 0] ** 2).mean()))), db(math.sqrt(float((x[:, 1] ** 2).mean())))
    width = float(np.corrcoef(x[:, 0], x[:, 1])[0, 1])
    if abs(left - right) > 2.0:
        bad.append("left %.1f dB, right %.1f dB" % (left, right))
    if not 0.2 <= width <= 0.98:                             # 1 = mono, 0 = nothing in common
        bad.append("left and right agree %.2f" % width)
    win, hop = 2 * SR, SR // 2                               # no 2-second stretch of silence after the intro
    c = np.concatenate([[0.0], np.cumsum((x ** 2).mean(axis=1))])
    starts = np.arange(int(intro_s * SR), len(x) - win - int(1.5 * SR), hop)
    quiet = 10 * np.log10(np.maximum((c[starts + win] - c[starts]) / win, 1e-12))
    if quiet.min() < -40.0:
        bad.append("a silent stretch (%.1f dBFS) at %.1f s" % (quiet.min(), starts[int(np.argmin(quiet))] / SR))
    mono = x.mean(axis=1)                                    # where the energy is
    frame, step = 4096, 2048
    frames = np.lib.stride_tricks.sliding_window_view(mono, frame)[::step] * np.hanning(frame)
    spec_ = np.abs(np.fft.rfft(frames, axis=1)) ** 2
    f = np.fft.rfftfreq(frame, 1.0 / SR)
    total = spec_.sum()
    band = np.array([spec_[:, (f >= lo) & (f < hi)].sum() for lo, hi in zip(BANDS[:-1], BANDS[1:])])
    share = band / band.sum()
    inside = band.sum() / total
    if share.max() > 0.60:
        bad.append("one band holds %.0f %% of the energy" % (100 * share.max()))
    if (share > 0.015).sum() < 5:
        bad.append("energy in only %d of 7 bands" % int((share > 0.015).sum()))
    if inside < 0.85:
        bad.append("only %.0f %% of the energy between 60 Hz and 8 kHz" % (100 * inside))
    # a coarse fingerprint for telling tracks apart: each band's loudness over time (50 ms steps) with
    # its slow rise and fall taken out — what is left is the rhythm — and the twelve pitch classes'
    # share of the energy
    hopf = int(0.05 * SR)
    fr2 = np.lib.stride_tricks.sliding_window_view(mono, 2048)[::hopf] * np.hanning(2048)
    s2 = np.abs(np.fft.rfft(fr2, axis=1)) ** 2
    f2 = np.fft.rfftfreq(2048, 1.0 / SR)
    env = np.stack([np.log10(s2[:, (f2 >= lo) & (f2 < hi)].sum(axis=1) + 1e-9) for lo, hi in zip(BANDS[:-1], BANDS[1:])])
    k = 21
    pad = np.pad(env, ((0, 0), (k // 2, k // 2)), mode="edge")
    c2 = np.cumsum(np.concatenate([np.zeros((env.shape[0], 1)), pad], axis=1), axis=1)
    env = env - (c2[:, k:] - c2[:, :-k]) / k
    fr3 = np.lib.stride_tricks.sliding_window_view(mono, 8192)[::4096] * np.hanning(8192)
    long_ = (np.abs(np.fft.rfft(fr3, axis=1)) ** 2).sum(axis=0)
    f3 = np.fft.rfftfreq(8192, 1.0 / SR)
    ok = (f3 >= 110) & (f3 < 2000)
    pcs = np.round(69 + 12 * np.log2(f3[ok] / 440.0)).astype(int) % 12
    chroma = np.bincount(pcs, weights=long_[ok], minlength=12)
    chroma = chroma / chroma.sum()
    # is the list right about the music? The key: the major scale that holds most of the energy must
    # be the listed one. The tempo: the onsets (rises in the spectrum, 10 ms steps) must come round
    # again one listed beat later.
    fit = [sum(chroma[(k + d) % 12] for d in MAJOR) for k in range(12)]
    heard = sorted(PITCH, key=PITCH.get)[int(np.argmax(fit))]
    if heard != entry["key"]:
        bad.append("sounds in %s, the list says %s" % (heard, entry["key"]))
    fr4 = np.lib.stride_tricks.sliding_window_view(mono, 1024)[::441] * np.hanning(1024)
    s4 = np.log1p(50.0 * np.abs(np.fft.rfft(fr4, axis=1)))
    flux = np.maximum(s4[1:] - s4[:-1], 0.0).sum(axis=1)
    flux = flux - flux.mean()
    ac = np.correlate(flux, flux, "full")[len(flux) - 1:]
    lag = int(round(60.0 / entry["bpm"] / 0.01))
    pulse = float(ac[lag - 1:lag + 2].max() / ac[0])
    if pulse < 0.4:
        bad.append("no clear pulse at %d bpm (%.2f)" % (entry["bpm"], pulse))
    return dict(id=entry["id"], bad=bad, dur=dur, rate=rate, peak=peak, tp=tp, rms=rms, lufs=lufs,
                balance=left - right, width=width, quiet=float(quiet.min()), heard=heard, in_key=max(fit),
                pulse=pulse,
                share=share, env=env[:, :560], chroma=chroma, size=os.path.getsize(path))


def check(out, jobs):
    """Measures every file in the folder against the list and against each other. Prints a table and
    returns how many problems there are."""
    with open(os.path.join(out, "vzmusic.json")) as fh:
        entries = json.load(fh)
    problems = []
    if len(entries) != len(SPECS):
        problems.append("the list has %d tracks, not %d" % (len(entries), len(SPECS)))
    if entries != manifest():
        problems.append("vzmusic.json is not what this file would write")
    titles = [e["title"] for e in entries]
    if len(set(titles)) != len(titles) or any(not 2 <= len(t.split()) <= 3 for t in titles):
        problems.append("titles must be different and two or three words")
    if any(e["mood"] not in MOODS for e in entries):
        problems.append("a mood outside " + ", ".join(MOODS))
    work = []
    for e in entries:
        path = os.path.join(out, e["file"])
        if not os.path.exists(path):
            problems.append(e["file"] + " is missing")
            continue
        sp = spec(int(e["id"][-2:]))
        intro = sum(1 for b in form(sp) if b.sec == "intro") * 240.0 / sp["bpm"]
        work.append((path, e, intro))
    with ProcessPoolExecutor(jobs) as pool:
        res = list(pool.map(measure, work))
    print("%-10s %6s %5s %6s %6s %6s %6s %5s %5s %6s %-8s %5s   %% of energy 60–120 … 4k–8k Hz" % (
        "track", "sec", "kbps", "peak", "true", "RMS", "LUFS", "L−R", "L~R", "quiet", "key", "pulse"))
    for r in res:
        print("%-10s %6.2f %5.0f %6.2f %6.2f %6.2f %6.2f %5.1f %5.2f %6.1f %-2s %3.0f %%  %5.2f   %s" % (
            r["id"], r["dur"], r["rate"] / 1000.0, r["peak"], r["tp"], r["rms"], r["lufs"], r["balance"],
            r["width"], r["quiet"], r["heard"], 100 * r["in_key"], r["pulse"],
            " ".join("%2.0f" % (100 * s) for s in r["share"])))
        problems += ["%s: %s" % (r["id"], b) for b in r["bad"]]
    rms = [r["rms"] for r in res]
    lufs = [r["lufs"] for r in res]
    rates = [r["rate"] / 1000.0 for r in res]
    if max(rms) - min(rms) > 1.5:
        problems.append("RMS spread %.2f dB" % (max(rms) - min(rms)))
    if max(lufs) - min(lufs) > 1.5:
        problems.append("loudness spread %.2f LU" % (max(lufs) - min(lufs)))
    if min(rates) < 94 or max(rates) > 114:
        problems.append("bit rates %.0f–%.0f kbps" % (min(rates), max(rates)))
    # no two alike: no two tracks may share tempo and key; their rhythms (the band pictures, slid up
    # to 0.3 s either way for the best fit) must not line up; and where the rhythms half agree (the
    # same tempo does that) the notes must differ
    worst, pair, same = -1.0, None, []
    by_id = {e["id"]: e for e in entries}
    for a in range(len(res)):
        for b in range(a + 1, len(res)):
            n = min(res[a]["env"].shape[1], res[b]["env"].shape[1]) - 12
            ea = res[a]["env"][:, 6:6 + n]
            r = -1.0
            for lag in range(-6, 7):
                eb = res[b]["env"][:, 6 + lag:6 + lag + n]
                r = max(r, float((ea * eb).sum() / math.sqrt((ea ** 2).sum() * (eb ** 2).sum())))
            notes = float(np.corrcoef(res[a]["chroma"], res[b]["chroma"])[0, 1])
            if r > worst:
                worst, pair = r, (res[a]["id"], res[b]["id"], notes)
            if r > 0.75 or (r > 0.55 and notes > 0.90):
                problems.append("%s and %s are alike (rhythm %.2f, notes %.2f)" % (res[a]["id"], res[b]["id"], r, notes))
            ea_, eb_ = by_id[res[a]["id"]], by_id[res[b]["id"]]
            if (ea_["bpm"], ea_["key"]) == (eb_["bpm"], eb_["key"]):
                same.append((ea_["id"], eb_["id"]))
    if same:
        problems.append("same tempo and key: %s" % same)
    total = sum(r["size"] for r in res) + os.path.getsize(os.path.join(out, "vzmusic.json"))
    if total >= 13_000_000:
        problems.append("the folder is %.2f MB" % (total / 1e6))
    print()
    print("files %d · length %.2f–%.2f s · bit rate %.0f–%.0f kbps" % (
        len(res), min(r["dur"] for r in res), max(r["dur"] for r in res), min(rates), max(rates)))
    print("RMS %.2f … %.2f dBFS (spread %.2f) · loudness %.2f … %.2f LUFS (spread %.2f)" % (
        min(rms), max(rms), max(rms) - min(rms), min(lufs), max(lufs), max(lufs) - min(lufs)))
    print("quietest 2 s after an intro: %.1f dBFS · left/right balance within %.1f dB" % (
        min(r["quiet"] for r in res), max(abs(r["balance"]) for r in res)))
    print("every track sounds in its listed key (%.0f–%.0f %% of the energy on that scale) and pulses at its "
          "listed tempo (%.2f–%.2f)" % (100 * min(r["in_key"] for r in res), 100 * max(r["in_key"] for r in res),
                                        min(r["pulse"] for r in res), max(r["pulse"] for r in res))
          if not any("sounds in" in b or "pulse" in b for r in res for b in r["bad"]) else "key or tempo: see below")
    print("sample peak %.2f dBFS at most · true peak %.2f dBFS at most" % (
        max(r["peak"] for r in res), max(r["tp"] for r in res)))
    print("most alike in rhythm: %s and %s, %.2f, their notes %.2f (1 = the same; over 0.75, or over 0.55 with "
          "notes over 0.90, fails)" % (pair[0], pair[1], worst, pair[2]))
    print("folder: %.2f MB (%d bytes)" % (total / 1e6, total))
    print()
    for p in problems:
        print("PROBLEM  " + p)
    print("%d problem%s" % (len(problems), "" if len(problems) == 1 else "s"))
    return len(problems)


def _make(args):
    return make(*args)


def main():
    ap = argparse.ArgumentParser(description="Make Videoza's thirty built-in music tracks.")
    ap.add_argument("--only", type=int, metavar="N", help="make just track N (1–%d)" % len(SPECS))
    ap.add_argument("--out", default=OUT_DEFAULT, metavar="DIR", help="the folder to write (default: %(default)s)")
    ap.add_argument("--check", action="store_true", help="measure the files in the folder instead of making them")
    ap.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1), help="tracks made at once")
    ap.add_argument("--debug", action="store_true", help="print each layer's level and what the limiter did")
    a = ap.parse_args()
    if a.check:
        sys.exit(1 if check(a.out, a.jobs) else 0)
    os.makedirs(a.out, exist_ok=True)
    which = [a.only] if a.only else list(range(1, len(SPECS) + 1))
    if a.only and not 1 <= a.only <= len(SPECS):
        ap.error("--only takes 1–%d" % len(SPECS))
    if len(which) == 1:
        print(make(which[0], a.out, a.debug))
    else:
        with ProcessPoolExecutor(a.jobs) as pool:
            for line in pool.map(_make, [(i, a.out, a.debug) for i in which]):
                print(line, flush=True)
    with open(os.path.join(a.out, "vzmusic.json"), "w") as fh:
        json.dump(manifest(), fh, indent=2)
        fh.write("\n")
    print("wrote %d track%s and vzmusic.json to %s" % (len(which), "" if len(which) == 1 else "s", a.out))


if __name__ == "__main__":
    main()
