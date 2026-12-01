"""HDR video → standard range for anything made from a video's frames by ffmpeg (GIF covers, Save Frame's and
Export All Frames' ffmpeg way): a 3D LUT, worked out here, that ffmpeg's own `lut3d` filter applies.

**Why not ffmpeg's tone mapping.** `zscale` + `tonemap` needs ffmpeg built with zimg — Homebrew's ffmpeg isn't
always, and without it the HDR signal went into the GIF as if it were ordinary video: flat, grey and pale, the
colours of a BT.2020 picture read as BT.709. And where zscale was there, `hable` put an iPhone video's reference
white at about 60% grey (measured: an HLG 0.75 patch came out 159 of 255) — dull, with the highlights blown flat.
`scale` and `lut3d` are in every ffmpeg, so this works with any of them, and the picture is the same everywhere.

**What the LUT does**, for each R′G′B′ (BT.2020, after `scale` turns the video's YUV into full-range RGB):

1. the signal to light — PQ by its EOTF (absolute nits), HLG by its inverse OETF and the BT.2100 system gamma for a
   1000-nit display (so HLG's reference white, 0.75, is 203 nits — BT.2408's graphics white);
2. BT.2020 → BT.709 primaries; a colour outside the smaller gamut is pulled toward its own grey, not clipped
   channel by channel (which shifts hue);
3. tone mapping by each pixel's brightest channel, so hue and saturation are kept: **light up to 55% of reference
   white is left as it is** and above that a smooth shoulder carries it up to white at 1000 nits — reference white
   lands at about 80% (sRGB 231), so the HDR highlights above it keep their detail instead of piling up at white;
4. the sRGB curve — what a GIF, a PNG or a JPEG is read as.

Made once per kind, kept in the app's support folder (`luts/`), re-made when `VERSION` changes.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np

import app_identity

VERSION = 2
SIZE = 65            # points a side: PQ's steep curve wants more than the usual 33
KNEE = 0.55          # light (as a part of reference white) below which nothing is changed
REF_NITS = 203.0     # BT.2408 reference ("graphics") white
HLG_PEAK = 1000.0    # the display HLG is shown for (BT.2100's nominal) — and the peak PQ is mapped to white

KINDS = {"smpte2084": "pq", "arib-std-b67": "hlg"}

_M_2020_TO_709 = np.array([[1.660491, -0.587641, -0.072850],
                           [-0.124550, 1.132900, -0.008349],
                           [-0.018151, -0.100579, 1.118730]])
_Y_2020 = np.array([0.2627, 0.6780, 0.0593])
_Y_709 = np.array([0.2126, 0.7152, 0.0722])


# ----------------------------------------------------------------------------- the curves

def pq_nits(e: np.ndarray) -> np.ndarray:
    m1, m2 = 2610 / 16384, 2523 / 4096 * 128
    c1, c2, c3 = 3424 / 4096, 2413 / 4096 * 32, 2392 / 4096 * 32
    p = np.power(np.clip(e, 0, 1), 1 / m2)
    return 10000.0 * np.power(np.maximum(p - c1, 0) / (c2 - c3 * p), 1 / m1)


def hlg_nits(rgb: np.ndarray) -> np.ndarray:
    """HLG R′G′B′ (…, 3) → display light in nits on a `HLG_PEAK` display (inverse OETF, then the OOTF)."""
    a, b, c = 0.17883277, 0.28466892, 0.55991073
    e = np.clip(rgb, 0, 1)
    scene = np.where(e <= 0.5, e * e / 3.0, (np.exp((e - c) / a) + b) / 12.0)
    gamma = 1.2 + 0.42 * np.log10(HLG_PEAK / 1000.0)
    ys = np.maximum(scene @ _Y_2020, 1e-9)[..., None]
    return HLG_PEAK * np.power(ys, gamma - 1) * scene


def roll_off(x: np.ndarray) -> np.ndarray:
    """Light (1 = reference white) → standard range (1 = white): unchanged below `KNEE`, then a Reinhard
    shoulder scaled so a 1000-nit highlight is exactly white — reference white lands near 80%, and everything
    between it and the peak keeps its gradation instead of piling up at white (what read as "overexposed")."""
    k = KNEE
    peak = (HLG_PEAK / REF_NITS - k) / (1 - k)
    t = np.maximum(x - k, 0) / (1 - k)
    return np.where(x <= k, x, np.minimum(1.0, k + (1 - k) * (t / (1 + t)) / (peak / (1 + peak))))


def srgb(lin: np.ndarray) -> np.ndarray:
    lin = np.clip(lin, 0, 1)
    return np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * np.power(lin, 1 / 2.4) - 0.055)


def to_sdr(rgb: np.ndarray, kind: str) -> np.ndarray:
    """HDR R′G′B′ (BT.2020, `kind` "pq" or "hlg"), any shape (…, 3) in 0–1 → sRGB R′G′B′ in 0–1."""
    nits = pq_nits(rgb) if kind == "pq" else hlg_nits(rgb)
    lin = (nits / REF_NITS) @ _M_2020_TO_709.T
    y = np.maximum(lin @ _Y_709, 0)[..., None]
    low = lin.min(axis=-1, keepdims=True)
    pull = np.where(low < 0, y / np.maximum(y - low, 1e-9), 1.0)           # into gamut toward its own grey
    lin = y + pull * (lin - y)
    top = np.maximum(lin.max(axis=-1, keepdims=True), 1e-9)
    lin = lin * (roll_off(top) / top)
    return srgb(lin)


# ----------------------------------------------------------------------------- the LUT and ffmpeg's filters

def cube(kind: str, folder: Path | None = None) -> Path:
    """The .cube file for `kind`, made if it isn't there yet."""
    folder = folder or (app_identity.support() / "luts")
    path = folder / f"{kind}-to-sdr-v{VERSION}-{SIZE}.cube"
    if path.is_file() and path.stat().st_size > 1000:
        return path
    folder.mkdir(parents=True, exist_ok=True)
    g = np.linspace(0, 1, SIZE)
    b, gg, r = np.meshgrid(g, g, g, indexing="ij")                         # red changes fastest, as .cube wants
    rgb = np.stack([r, gg, b], axis=-1).reshape(-1, 3)
    out = to_sdr(rgb, kind)
    tmp = path.with_suffix(".part")
    with open(tmp, "w", encoding="ascii") as f:
        f.write(f'TITLE "{kind.upper()} BT.2020 to sRGB, {app_identity.APP_NAME}"\nLUT_3D_SIZE {SIZE}\n'
                "DOMAIN_MIN 0 0 0\nDOMAIN_MAX 1 1 1\n")
        np.savetxt(f, out, fmt="%.6f")
    os.replace(tmp, path)
    return path


def _quoted(path: Path) -> str:
    # a filter option inside the graph: quoted, so the path's spaces, colons and commas are its own
    return "'" + str(path).replace("\\", "\\\\").replace("'", "'\\''") + "'"


def filters(kind: str) -> list[str]:
    """ffmpeg filters that turn an HDR video of `kind` into standard-range RGB (8 bits a channel)."""
    return ["scale=in_color_matrix=bt2020:in_range=auto:out_range=full:flags=accurate_rnd+full_chroma_int",
            "format=gbrp16le", f"lut3d=file={_quoted(cube(kind))}:interp=tetrahedral", "format=rgb24"]


def kind_of(video: str, ffmpeg: str | None) -> str:
    """"pq", "hlg" or "" — how `video` is encoded, from ffprobe (beside ffmpeg, else on the path), or failing
    that from what `ffmpeg -i` says about the stream."""
    if not ffmpeg:
        return ""
    probe = os.path.join(os.path.dirname(ffmpeg), "ffprobe")
    probe = probe if os.path.exists(probe) else shutil.which("ffprobe")
    if probe:
        try:
            r = subprocess.run([probe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                                "stream=color_transfer", "-of", "json", video], capture_output=True, text=True,
                               timeout=60)
            streams = json.loads(r.stdout or "{}").get("streams") or [{}]
            return KINDS.get(str(streams[0].get("color_transfer") or ""), "")
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    try:
        r = subprocess.run([ffmpeg, "-hide_banner", "-i", video], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return ""
    line = next((ln for ln in r.stderr.splitlines() if "Video:" in ln), "")
    m = re.search(r"\b(smpte2084|arib-std-b67)\b", line)
    return KINDS[m.group(1)] if m else ""
