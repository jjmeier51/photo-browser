"""Restore and Upscale to PNG for Photo Browser for Mac: small, compressed photos — the copies a social site
hands back, a screenshot of a photo, an old phone picture saved again and again — made larger and clearer
**without the "AI look"**, many at once, each saved as a new PNG that keeps the original's EXIF, colour
profile, XMP, dates and tags. No Qt here (photo_restore_window.py is the window), so it's testable alone.

Why not just the AI upscaler (ai_upscale.py): a super-resolution network on a compressed photo gives exactly
what people call AI-looking — hair painted in strokes, skin like wax, a bright line round every dark edge —
and, measured against photos whose real large version is known (docs/feature-notes.md §6br), it is *further*
from the truth than a plain enlargement: it drifts from the photo it was given. And why not a plain
enlargement: it's soft, and it enlarges the compression's smear along with the photo. So each photo goes
through four steps, and the network is used only for what it's good at:

1. **Restore** (at the photo's own size): the compression's damage — blocks, the smear round edges, colour
   blotches — taken out by a restoration network trained for fidelity, not looks (SCUNet "real PSNR": it
   removes, it doesn't invent). Even so it takes real fine detail (freckles, fabric) for damage, so only part
   of its cleaning is applied, decided per photo (`cleaned_mix`): the **colour** is always its (colour
   blotches are never detail — +2 dB of colour accuracy on every kind of photo measured); the **brightness**
   by how much the photo's 8 × 8 blocks show (`blockiness` → `clean_for`: none on a photo without them, at
   most `CLEAN_MOST` on one compressed hard) — and **mostly withheld beside edges** (`edge_zone`,
   `FEATURE_SPARE`): that is where a photo's small features are — teeth, lashes, an earring, lettering —
   and the restorer takes their few levels of contrast for the smear compression leaves there (it halved
   the dip between two teeth). The file's own JPEG quality says nothing here — these photos were saved again
   at high quality after the damage was done — so the damage is measured from the pixels.
2. **Enlarge twice**: a plain Lanczos enlargement of the restored photo (faithful, soft), and a
   super-resolution network's (Real-ESRGAN general: crisp, but it drifts and over-draws).
3. **Tame the network** — the heart of it (`fuse`):
   - *agree with the photo*: the network's picture, shrunk back, must be the restored photo; the difference is
     enlarged and added back, so its colours, tones and shapes are the photo's own;
   - *take part of its detail*: the result is the plain enlargement plus a share (`Look.detail`) of what the
     network adds over it — edges firm up without being redrawn;
   - *no halos*: every pixel is kept within the range of the photo's own pixels around it (a little over),
     so nothing can ring or glow along an edge, however hard the network pushed.
4. **Grain** (`add_grain`): a small photo holds nothing finer than its own pixels, so its enlargement is
   smooth between them — it reads as too clean, skin as flat. A real photo isn't: its sensor leaves a fine
   grain over everything. So the result is given one, **evenly** — the same on hair, skin, edges and walls,
   never chosen by what is in the picture — shaped as real phone photos measured (how far it reaches from
   pixel to pixel, how it changes with brightness), in the brightness only. It is grain, not recovered
   detail, and it's a choice (`GRAINS`: None / Light / Natural / Heavy).

No sharpening filter is applied anywhere. Nothing is recognised or redrawn: there is no face model, and the
networks see pixels only — a face comes out as the photo had it, clearer, never "improved".

**Bulk**: every photo is read first (`read`) and gets its own plan (`plan`): how much larger (Auto aims the
long side at about `TARGET_LONG`: 4× for a 360 × 480 copy, 3× for a 768 × 1022 one), how much cleaning. A
photo that's already large (`MAX_SOURCE_PIXELS`) is left out — this is for the small ones.

**The models** are downloaded on first use (about 82 MB, once), each checked against its SHA-256 before it's
kept, into Application Support/…/Restore Models — like the People models (faces.py). They run on this Mac
through onnxruntime (already used for faces); nothing is uploaded. Without them (or without onnxruntime) a
photo still goes through, the plain way: cleaned by the guided filter, enlarged, nothing sharpened
(`upscale_methods`' Clean) — `Made.how` says which it was.

**What's kept** (`png_bytes`, `write`): the EXIF block *as it is in the file* — every tag, the maker's notes,
the GPS, the time zone — with only the orientation (the pixels are upright now) and the stated pixel size
changed in place; the ICC profile; the XMP (its pixel size fixed; made from the EXIF when the photo had
none, so a reader that doesn't look for EXIF in a PNG still finds the date and place); a PNG's text. The new
file gets the original's extended attributes and its created and modified dates (batch_crop.write_beside).
Its tags are the caller's to carry (the window does: the original's tags, and "upscaled"). The original is
never touched.
"""
from __future__ import annotations

import hashlib
import io
import os
import struct
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, NamedTuple
from xml.sax.saxutils import escape

import numpy as np

import app_identity
import batch_crop
from batch_crop import Image

TAG = "upscaled"                               # the tag every upscale gets (both apps)
LABEL = "upscaled"                             # the new photo is "name (upscaled).png"
TARGET_LONG = 2800                             # px Auto aims the long side at
FACTORS = (2, 3, 4)
MAX_SOURCE_PIXELS = 4_200_000                  # a photo over this is "already large": not what this is for
MAX_RESULT_PIXELS = 40_000_000
NET_SCALE = 4                                  # what the enlarging network makes; other sizes are cut from it
PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".tif", ".tiff", ".bmp", ".avif"}

F32 = np.float32


class RestoreError(Exception):
    """A photo that couldn't be done — the message says why. The original is as it was."""


class Skipped(RestoreError):
    """A photo left out on purpose (already large)."""


class Stopped(RestoreError):
    """The person pressed Stop."""


# ----------------------------------------------------------------------------- the looks

@dataclass(frozen=True)
class Look:
    """How far the result goes from a plain enlargement: `detail` — the share of the network's added detail
    taken (0 = none of it); `margin` — how far past the photo's own nearby pixels a result may go (halos)."""
    key: str
    name: str
    about: str
    detail: float
    margin: float


LOOKS = (
    Look("faithful", "Faithful", "Cleaned and enlarged; the least added. Softest.", 0.35, 0.008),
    Look("natural", "Natural", "Clearer edges and detail, nothing over-drawn. The one to start with.", 0.6, 0.012),
    Look("crisp", "Crisp", "The most detail that still holds to the photo. Can look processed on faces.", 0.85, 0.02),
)
DEFAULT_LOOK = "natural"


def look(key: str) -> Look:
    return next((k for k in LOOKS if k.key == key), LOOKS[1])


# The grain a result is given (`add_grain`): its strength in 8-bit levels at mid-grey. A real phone photo measures
# 1.1–1.7 in its calmest areas at its own pixels; an enlargement has none, which is what reads as "too clean".
GRAINS = (
    ("none", "None", "nothing added: smooth, the way an enlargement comes out.", 0.0),
    ("light", "Light", "a camera's grain at its faintest.", 1.3),
    ("natural", "Natural", "a real photo's grain, evenly over everything.", 2.0),
    ("heavy", "Heavy", "clearly grainy, like a photo taken in dim light.", 3.0),
)
DEFAULT_GRAIN = "natural"


def grain_levels(key: str) -> float:
    return next((g[3] for g in GRAINS if g[0] == key), 2.0)


# ----------------------------------------------------------------------------- the models

MODELS = {
    "restore": {
        "file": "scunet_color_real_psnr.onnx", "bytes": 3_798_678,
        "sha256": "231be201ab413dbc999d7951caa9844846b93a12a40a41e037d6b5888ed4e88c",
        "url": "https://huggingface.co/Heliosoph/scunet-onnx/resolve/6d11417ee2fbcc73783c502a238ac115097754fe/"
               "scunet_color_real_psnr.onnx",
        "what": "photo restorer (SCUNet, Apache-2.0 licence)"},
    "restore-data": {
        "file": "scunet_color_real_psnr.onnx.data", "bytes": 73_138_176,
        "sha256": "98825ea1210b641c71e5f052f582c70c49fd44b35387ebe2c034268c17df3feb",
        "url": "https://huggingface.co/Heliosoph/scunet-onnx/resolve/6d11417ee2fbcc73783c502a238ac115097754fe/"
               "scunet_color_real_psnr.onnx.data",
        "what": "photo restorer's weights (SCUNet, Apache-2.0 licence)"},
    "enlarge": {
        "file": "realesr-general-x4v3.onnx", "bytes": 4_871_181,
        "sha256": "09b757accd747d7e423c1d352b3e8f23e77cc5742d04bae958d4eb8082b76fa4",
        "url": "https://huggingface.co/Heliosoph/realesrgan-onnx/resolve/488e5dda07333179f229a6205d92135eea4c25e9/"
               "realesr-general-x4v3.onnx",
        "what": "enlarging network (Real-ESRGAN general, BSD-3-Clause licence)"},
}
RESTORE_TILE, RESTORE_OVERLAP, RESTORE_GRID = 384, 32, 64      # px; the restorer needs sides in 64s
ENLARGE_TILE, ENLARGE_OVERLAP = 512, 24


def models_folder() -> Path:
    env = os.environ.get("PHOTO_BROWSER_RESTORE_MODELS")
    return Path(env) if env else app_identity.support() / "Restore Models"


def installed() -> bool:
    return all((models_folder() / m["file"]).is_file() for m in MODELS.values())


def runtime_ok() -> bool:
    try:
        import onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def download_size() -> int:
    return sum(m["bytes"] for m in MODELS.values() if not (models_folder() / m["file"]).is_file())


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def download(progress: Callable[[str], None] = lambda _t: None, stop: Callable[[], bool] | None = None) -> None:
    """Fetches the models not here yet, each checked against its SHA-256 before it's kept (the addresses name
    one exact revision). Raises `OSError` with a sentence when it can't."""
    import net_fetch
    folder = models_folder()
    folder.mkdir(parents=True, exist_ok=True)
    for m in MODELS.values():
        dest = folder / m["file"]
        if dest.is_file():
            continue
        part = folder / (m["file"] + ".part")
        total = m["bytes"]
        progress(f"Downloading the {m['what']}…")
        got, why = net_fetch.fetch_to_file(
            m["url"], {"User-Agent": "PhotoBrowser/1.0"}, str(part), limit=3600, stop=stop, min_bytes=1000,
            progress=lambda have, _t, m=m, total=total: progress(
                f"Downloading the {m['what']}… {have / 1e6:.1f} of {total / 1e6:.1f} MB"))
        if not got:
            raise OSError(f"The {m['what']} couldn't be downloaded: {why}.")
        if _sha256(part) != m["sha256"]:
            part.unlink(missing_ok=True)
            raise OSError(f"The {m['what']} that came down isn't the published file (its checksum differs) — "
                          "it wasn't kept.")
        os.replace(part, dest)


class Nets:
    """The two networks, loaded once and shared (a session is safe to run from any one thread at a time; the
    window runs one photo at a time and lets the network have every core)."""

    def __init__(self, restore, enlarge) -> None:
        self.restore, self.enlarge = restore, enlarge


_nets: Nets | None = None
_lock = threading.Lock()


def nets() -> Nets | None:
    """The networks, or None when they (or onnxruntime) aren't here — the plain way is used then."""
    global _nets
    with _lock:
        if _nets is not None:
            return _nets
        if not installed():
            return None
        try:
            import onnxruntime as ort
        except ImportError:
            return None
        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        opts.intra_op_num_threads = max(1, min(8, (os.cpu_count() or 4)))
        folder = models_folder()
        try:
            made = [ort.InferenceSession(str(folder / MODELS[k]["file"]), opts, providers=["CPUExecutionProvider"])
                    for k in ("restore", "enlarge")]
        except Exception:  # noqa: BLE001 — a model that won't load: the plain way, and the window says so
            return None
        _nets = Nets(*made)
        return _nets


def _run(session, x: np.ndarray) -> np.ndarray:
    name = session.get_inputs()[0].name
    return session.run(None, {name: np.ascontiguousarray(x.transpose(2, 0, 1)[None], dtype=F32)})[0][0].transpose(1, 2, 0)


def _feather(h: int, w: int, pad: int) -> np.ndarray:
    def ramp(n: int) -> np.ndarray:
        r = np.ones(n, F32)
        k = min(pad, n // 2)
        if k > 0:
            edge = np.linspace(0, 1, k + 2, dtype=F32)[1:-1]
            r[:k], r[-k:] = edge, edge[::-1]
        return r
    return ramp(h)[:, None] * ramp(w)[None, :]


def _tiled(session, a: np.ndarray, tile: int, overlap: int, scale: int, grid: int = 1,
           tick: Callable[[float], None] | None = None, stop: Callable[[], bool] | None = None) -> np.ndarray:
    """`a` (h, w, 3 — 0…1) through a network in tiles of `tile` px that share `overlap`, each feathered into its
    neighbours so no seam shows; memory is a tile's, whatever the photo's size. `grid`: sides the network
    needs a multiple of (the photo is mirrored out to it, and cut back)."""
    H, W = a.shape[:2]
    ph, pw = (-H) % grid, (-W) % grid
    if ph or pw:
        a = np.pad(a, ((0, ph), (0, pw), (0, 0)), mode="reflect" if min(H, W) > max(ph, pw) else "edge")
    h, w = a.shape[:2]
    if h <= tile and w <= tile:
        if stop is not None and stop():
            raise Stopped("stopped")
        out = _run(session, a)
        if tick:
            tick(1.0)
        return out[:H * scale, :W * scale]
    step = tile - overlap
    step -= step % grid
    ys = list(range(0, max(1, h - tile + 1), step))
    xs = list(range(0, max(1, w - tile + 1), step))
    if ys[-1] != max(0, h - tile):
        ys.append(max(0, h - tile))
    if xs[-1] != max(0, w - tile):
        xs.append(max(0, w - tile))
    out = np.zeros((h * scale, w * scale, 3), F32)
    weight = np.zeros((h * scale, w * scale, 1), F32)
    done, total = 0, len(ys) * len(xs)
    for y in ys:
        for x in xs:
            if stop is not None and stop():
                raise Stopped("stopped")
            piece = a[y:y + tile, x:x + tile]
            got = _run(session, piece)
            win = _feather(got.shape[0], got.shape[1], overlap * scale // 2)[..., None]
            out[y * scale:y * scale + got.shape[0], x * scale:x * scale + got.shape[1]] += got * win
            weight[y * scale:y * scale + got.shape[0], x * scale:x * scale + got.shape[1]] += win
            done += 1
            if tick:
                tick(done / total)
    return (out / np.maximum(weight, 1e-6))[:H * scale, :W * scale]


# ----------------------------------------------------------------------------- reading a photo, and its plan

class Reading(NamedTuple):
    """What a photo is like, measured from its pixels (never from its JPEG tables: these photos have been saved
    several times, and the last save says nothing about the damage done before it)."""
    width: int
    height: int
    blocks: float           # how much its 8 × 8 compression blocks show: 1.0 = not at all (`blockiness`)


class Plan(NamedTuple):
    factor: int
    width: int              # the result's
    height: int
    clean: float            # the share of the restorer's cleaning its brightness gets everywhere (0…1)
    spare: float            # …and how much of that is withheld beside edges, where the small features are (0…1)


def _luma(a: np.ndarray) -> np.ndarray:
    return a[..., 0] * F32(0.299) + a[..., 1] * F32(0.587) + a[..., 2] * F32(0.114)


def _box3(y: np.ndarray) -> np.ndarray:
    p = np.pad(y, 1, mode="edge")
    h, w = y.shape
    return sum(p[dy:dy + h, dx:dx + w] for dy in range(3) for dx in range(3)) / F32(9.0)


def blockiness(a: np.ndarray) -> float:
    """How much stronger the photo's steps are on an 8-pixel grid than off it — 1.0 for a photo with no blocks
    (or one resized since it was compressed: its blocks are smeared out and no longer on any grid), 1.15 and up
    for one compressed hard as it is. Every one of the eight places the grid could start is tried, each way, so a
    cropped or turned photo reads the same."""
    y = _luma(a)
    if y.shape[0] < 32 or y.shape[1] < 32:
        return 1.0
    worst = 1.0
    for axis in (0, 1):
        # one number per row / column boundary; a step counts for at most `BLOCK_STEP`, so one real edge that
        # happens to run along a boundary (a door frame, a horizon) doesn't read as a grid
        step = np.minimum(np.abs(np.diff(y, axis=axis)), F32(BLOCK_STEP)).mean(axis=1 - axis)
        if step.size < 24:
            continue
        sums = np.array([step[o::8].mean() for o in range(8)], dtype=np.float64)
        for o in range(8):
            rest = (sums.sum() - sums[o]) / 7.0
            if rest > 1e-7:
                worst = max(worst, float(sums[o] / rest))
    return worst


def read(a: np.ndarray) -> Reading:
    return Reading(a.shape[1], a.shape[0], blockiness(a))


def auto_factor(w: int, h: int) -> int:
    """How many times larger Auto makes a photo: the whole number that brings its long side nearest
    `TARGET_LONG`, 2–4."""
    long = max(1, max(w, h))
    return min(FACTORS, key=lambda f: (abs(long * f - TARGET_LONG), f))


def _blocky(blocks: float) -> float:
    """0…1: where a blockiness reading sits between "none to see" and "compressed hard"."""
    return float(np.clip((blocks - BLOCKS_NONE) / (BLOCKS_FULL - BLOCKS_NONE), 0.0, 1.0))


def clean_for(blocks: float) -> float:
    """The share of the restorer's cleaning a photo's brightness gets in the open, from how much its blocks show:
    none for a photo without them (there the restorer takes real fine detail — freckles, fabric — for damage,
    and measured against the truth it costs more than it mends), `CLEAN_MOST` of it for one compressed hard —
    never all: even there, part of what it removes was the photo."""
    return CLEAN_MOST * _blocky(blocks)


def plan(reading: Reading, factor: int = 0, clean: str = "auto") -> Plan:
    """This photo's plan. `factor` 0 = Auto; `clean` is one of `CLEANING`. Raises Skipped for a photo that's
    already large."""
    w, h = reading.width, reading.height
    if w * h > MAX_SOURCE_PIXELS:
        raise Skipped(f"already {w} × {h}")
    f = factor if factor in FACTORS else auto_factor(w, h)
    while f > FACTORS[0] and w * f * h * f > MAX_RESULT_PIXELS:
        f -= 1
    if clean == "strong":
        share, spare = 1.0, 0.0
    elif clean == "colour":
        share, spare = 0.0, 0.0
    else:
        share = clean_for(reading.blocks)
        spare = FEATURE_SPARE
    return Plan(f, w * f, h * f, share, spare)


# ----------------------------------------------------------------------------- the picture itself

BLOCKS_NONE, BLOCKS_FULL = 1.04, 1.20           # blockiness: none to see … compressed hard
CLEAN_MOST = 0.5                               # the most of the restorer's cleaning Auto gives a photo's brightness
BLOCK_STEP = 0.04                              # the most one step between pixels counts towards blockiness
FEATURE_SPARE = 0.7                            # of the brightness cleaning, the part withheld beside edges
EDGE_FROM, EDGE_FULL, EDGE_REACH = 0.035, 0.11, 2      # an edge: this steep (brightness a pixel); the smear's reach, px
CLEANING = (
    ("auto", "Auto", "measured for each photo: blocky ones cleaned, fine detail kept."),
    ("colour", "Colour only", "colour blotches out, the brightness left exactly as it is."),
    ("strong", "Strong", "everything the restorer finds. Smoothest; skin can lose its texture."),
)
DEFAULT_CLEANING = "auto"
# Grain (`add_grain`), shaped as a real phone photo's was measured at its own pixels (feature-notes §6br-3): one
# pixel's grain reaches 0.68 / 0.35 / 0.13 into the pixels one, two and three away — a fine grain with a softer
# one under it — and it is strongest at mid-grey, about two thirds of that in shadows and highlights.
GRAIN_FINE, GRAIN_SOFT, GRAIN_SOFT_SHARE = 0.7, 1.5, 0.38     # px of blur for each part; the softer part's share
GRAIN_TONE = 0.5                                              # (4·y·(1−y)) to this power: grain by brightness


def _resize(a: np.ndarray, size: tuple[int, int], how) -> np.ndarray:
    """A float picture (h, w, c) resized to `size` (w, h), a channel at a time (Pillow's float images)."""
    return np.stack([np.asarray(Image.fromarray(np.ascontiguousarray(a[..., c]), "F").resize(size, how))
                     for c in range(a.shape[2])], -1)


def _around(a: np.ndarray, op) -> np.ndarray:
    """The least / greatest of each pixel and its eight neighbours, a channel at a time."""
    p = np.pad(a, ((1, 1), (1, 1), (0, 0)), mode="edge")
    h, w = a.shape[:2]
    out = a
    for dy in range(3):
        for dx in range(3):
            out = op(out, p[dy:dy + h, dx:dx + w])
    return out


def edge_zone(y: np.ndarray) -> np.ndarray:
    """0…1 for every pixel: how surely it is beside an edge. Compression smears there — and a photo's small
    features (teeth, lashes, lettering) are there too, a few levels of contrast the restorer can't tell from
    the smear. So the brightness cleaning is mostly withheld here (`cleaned_mix`)."""
    import photo_edit as pe
    gy, gx = np.gradient(y)
    g = np.hypot(gx, gy)[..., None]
    for _ in range(EDGE_REACH):
        g = _around(g, np.maximum)
    return np.clip((pe.gauss(np.ascontiguousarray(g[..., 0]), 1.2) - EDGE_FROM) / (EDGE_FULL - EDGE_FROM), 0.0, 1.0)


def cleaned_mix(a: np.ndarray, cleaned: np.ndarray, share: float, spare: float) -> np.ndarray:
    """The photo with the restorer's cleaning applied in part (module notes, step 1): its **colour** entirely
    (compression's colour blotches are never detail), its **brightness** by `share` in the open — skin, walls,
    sky, where blocks show and nothing small is lost — and by only `share × (1 − spare)` beside edges, where
    the photo's small features are."""
    y, yc = _luma(a), _luma(cleaned)
    m = F32(share) * (1.0 - F32(spare) * edge_zone(yc)) if share > 0 and spare > 0 else F32(share)
    return np.clip(cleaned + ((1.0 - m) * (y - yc))[..., None], 0.0, 1.0)


def fuse(small: np.ndarray, net: np.ndarray, factor: int, detail: float, margin: float) -> np.ndarray:
    """The result (module notes, step 3): the plain enlargement of `small` (the restored photo) plus `detail` of
    what the network's picture `net` adds over it — after the network's picture is made to agree with `small`
    — every pixel kept within the range of `small`'s own pixels around it, `margin` over."""
    h, w = small.shape[:2]
    size = (w * factor, h * factor)
    plain = _resize(small, size, Image.Resampling.LANCZOS)
    drift = small - _resize(net, (w, h), Image.Resampling.BOX)       # what the network changed of the photo itself
    net = net + _resize(drift, size, Image.Resampling.BICUBIC)
    out = plain + F32(detail) * (net - plain)
    lo = _resize(_around(small, np.minimum), size, Image.Resampling.BILINEAR) - F32(margin)
    hi = _resize(_around(small, np.maximum), size, Image.Resampling.BILINEAR) + F32(margin)
    return np.clip(np.minimum(np.maximum(out, lo), hi), 0.0, 1.0)


def add_grain(a: np.ndarray, levels: float, seed: int) -> np.ndarray:
    """A camera's grain over the whole picture (module notes, step 4). **Evenly**: it never looks at what is in
    the picture — hair, skin, edges and walls get the same, as they do from a sensor; grain given to some
    surfaces and not others is what looked wrong (§6br-3). Shaped like a real photo's (`GRAIN_*`), in the
    brightness only (no colour speckle), changing only with how bright a place is and fading to nothing in pure
    black and white. `levels` — its strength at mid-grey, in 8-bit levels; `seed` makes it the same each time
    for a photo."""
    if levels <= 0:
        return a
    import photo_edit as pe
    y = _luma(a)
    rng = np.random.default_rng(seed)
    grain = np.zeros_like(y)
    for blur, share in ((GRAIN_FINE, 1.0 - GRAIN_SOFT_SHARE), (GRAIN_SOFT, GRAIN_SOFT_SHARE)):
        part = pe.gauss(rng.standard_normal(y.shape, dtype=F32), blur)
        grain += part * F32((share ** 0.5) / max(1e-6, float(part.std())))
    grain *= F32(levels / 255.0) / max(1e-6, float(grain.std()))
    weight = np.clip(4.0 * y * (1.0 - y), 0.0, 1.0) ** F32(GRAIN_TONE)
    return np.clip(a + (grain * weight)[..., None], 0.0, 1.0)


Progress = Callable[[str, float], None]


def enhance(a: np.ndarray, pl: Plan, lk: Look, net: Nets | None, seed: int = 0,
            progress: Progress | None = None, stop: Callable[[], bool] | None = None,
            grain: float = 2.0) -> tuple[np.ndarray, str]:
    """`a` (h, w, 3 — 0…1, the photo's own colour encoding) restored and enlarged by its plan: (the result,
    "networks" or "plain" — how it was made). `progress(stage, 0…1)`; `stop()` ends it (Stopped)."""
    say = progress or (lambda _s, _d: None)
    f = pl.factor
    if net is None:
        say("enlarge", 0.1)
        im = Image.fromarray(np.clip(a * 255.0 + 0.5, 0, 255).astype(np.uint8), "RGB")
        big = np.asarray(_plain_clean(im, f), dtype=F32) / F32(255.0)
        say("enlarge", 1.0)
        return add_grain(big, grain, seed), "plain"
    say("restore", 0.0)
    cleaned = np.clip(_tiled(net.restore, a, RESTORE_TILE, RESTORE_OVERLAP, 1, RESTORE_GRID,
                             lambda d: say("restore", d), stop), 0.0, 1.0)
    small = cleaned_mix(a, cleaned, pl.clean, pl.spare)
    say("enlarge", 0.0)
    big = np.clip(_tiled(net.enlarge, small, ENLARGE_TILE, ENLARGE_OVERLAP, NET_SCALE, 1,
                         lambda d: say("enlarge", d), stop), 0.0, 1.0)
    if f != NET_SCALE:                                             # 2× and 3× are cut from the network's 4×
        big = _resize(big, (a.shape[1] * f, a.shape[0] * f),
                      Image.Resampling.BOX if NET_SCALE % f == 0 else Image.Resampling.LANCZOS)
    say("finish", 0.0)
    out = fuse(small, big, f, lk.detail, lk.margin)
    return add_grain(out, grain, seed), "networks"


def _plain_clean(im: "Image.Image", factor: int) -> "Image.Image":
    """Without the networks: upscale_methods' Clean, less its sharpening (nothing here is sharpened)."""
    import photo_edit as pe
    size = (im.width * factor, im.height * factor)
    a = np.asarray(im.resize(size, Image.Resampling.LANCZOS), dtype=F32) / F32(255.0)
    y = pe.luma(a)
    smooth = pe.guided(y, y, max(1.0, 0.75 * factor), 0.0009)
    a = np.clip(a + (smooth - y)[..., None] * 0.85, 0.0, 1.0)
    return Image.fromarray(np.clip(a * 255.0 + 0.5, 0, 255).astype(np.uint8), "RGB")


# ----------------------------------------------------------------------------- the PNG, with everything kept

_ORIENTATION, _WIDTH, _HEIGHT, _EXIF_IFD, _PIXEL_X, _PIXEL_Y = 0x0112, 0x0100, 0x0101, 0x8769, 0xA002, 0xA003


def exif_block(raw: bytes | None, w: int, h: int, turned: bool) -> bytes | None:
    """The photo's EXIF block **as it is in the file** — every tag, the maker's notes, the GPS, the time zone,
    byte for byte — with only what the new pixels change set right in place: orientation 1 (they're upright),
    the stated pixel size. `turned`: the photo was stored on its side, so the block's small preview is too —
    it's left in, not pointed to. None when the block can't be read this way (the caller writes Pillow's)."""
    if not raw:
        return None
    t = raw[6:] if raw[:6] == b"Exif\x00\x00" else raw
    if len(t) < 8 or t[:2] not in (b"II", b"MM"):
        return None
    e = "<" if t[:2] == b"II" else ">"
    if struct.unpack_from(e + "H", t, 2)[0] != 42:
        return None
    b = bytearray(t)

    def entries(off: int):
        if not 8 <= off <= len(b) - 2:
            return
        for k in range(struct.unpack_from(e + "H", b, off)[0]):
            p = off + 2 + 12 * k
            if p + 12 > len(b):
                return
            tag, kind, count = struct.unpack_from(e + "HHI", b, p)
            yield p, tag, kind, count

    def put(p: int, kind: int, count: int, value: int) -> None:
        if count != 1:
            return
        if kind == 3 and value <= 0xFFFF:                          # SHORT
            struct.pack_into(e + "HH", b, p + 8, value, 0)
        elif kind == 4:                                            # LONG
            struct.pack_into(e + "I", b, p + 8, value)

    last = None
    for p, tag, kind, count in entries(struct.unpack_from(e + "I", b, 4)[0]):
        last = p
        if tag == _ORIENTATION:
            put(p, kind, count, 1)
        elif tag == _WIDTH:
            put(p, kind, count, w)
        elif tag == _HEIGHT:
            put(p, kind, count, h)
        elif tag == _EXIF_IFD and kind == 4 and count == 1:
            for q, tag2, kind2, count2 in entries(struct.unpack_from(e + "I", b, p + 8)[0]):
                if tag2 == _PIXEL_X:
                    put(q, kind2, count2, w)
                elif tag2 == _PIXEL_Y:
                    put(q, kind2, count2, h)
    if turned and last is not None and last + 16 <= len(b):
        struct.pack_into(e + "I", b, last + 12, 0)
    return bytes(b)


def _xmp_date(exif: "Image.Exif") -> str:
    sub = exif.get_ifd(_EXIF_IFD)
    when = sub.get(0x9003) or sub.get(0x9004) or exif.get(0x0132)
    if not isinstance(when, str) or len(when) < 19:
        return ""
    d = when.strip()[:19]
    if d[4] != ":" or d[7] != ":" or not d[:4].isdigit():
        return ""
    out = f"{d[:4]}-{d[5:7]}-{d[8:10]}T{d[11:19]}"
    zone = sub.get(0x9011) or sub.get(0x9010)
    if isinstance(zone, str) and len(zone.strip()) == 6 and zone.strip()[0] in "+-":
        out += zone.strip()
    return out


def _xmp_gps(value, ref) -> str:
    try:
        d, m, s = (float(v) for v in value)
        minutes = m + s / 60.0
        return f"{int(d)},{minutes:.6f}{str(ref).strip()[:1].upper()}"
    except Exception:  # noqa: BLE001
        return ""


def xmp_from_exif(exif: "Image.Exif", caption: str = "") -> bytes | None:
    """A small XMP packet saying what the EXIF says — when, where, with what, the caption — for a photo that had
    no XMP: some readers look in a PNG's XMP and not for its EXIF. None when there's nothing to say."""
    parts: list[str] = []
    when = _xmp_date(exif)
    if when:
        parts += [f"<exif:DateTimeOriginal>{when}</exif:DateTimeOriginal>", f"<xmp:CreateDate>{when}</xmp:CreateDate>",
                  f"<photoshop:DateCreated>{when}</photoshop:DateCreated>"]
    for tag, name in ((0x010F, "tiff:Make"), (0x0110, "tiff:Model")):
        v = exif.get(tag)
        if isinstance(v, str) and v.strip("\x00 "):
            parts.append(f"<{name}>{escape(v.strip(chr(0) + ' '))}</{name}>")
    gps = exif.get_ifd(0x8825)
    lat, lng = _xmp_gps(gps.get(2), gps.get(1)), _xmp_gps(gps.get(4), gps.get(3))
    if lat and lng and lat[-1] in "NS" and lng[-1] in "EW":
        parts += [f"<exif:GPSLatitude>{lat}</exif:GPSLatitude>", f"<exif:GPSLongitude>{lng}</exif:GPSLongitude>"]
    text = caption or (exif.get(0x010E) if isinstance(exif.get(0x010E), str) else "")
    if text and text.strip("\x00 "):
        parts.append('<dc:description><rdf:Alt><rdf:li xml:lang="x-default">'
                     f"{escape(text.strip(chr(0) + ' '))}</rdf:li></rdf:Alt></dc:description>")
    if not parts:
        return None
    body = "\n   ".join(parts)
    return ('<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>\n<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
            ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
            '  <rdf:Description rdf:about="" xmlns:exif="http://ns.adobe.com/exif/1.0/" '
            'xmlns:tiff="http://ns.adobe.com/tiff/1.0/" xmlns:xmp="http://ns.adobe.com/xap/1.0/" '
            'xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
            f"   {body}\n  </rdf:Description>\n </rdf:RDF>\n</x:xmpmeta>\n<?xpacket end=\"w\"?>").encode("utf-8")


def _iptc_caption(path: str) -> str:
    try:
        from PIL import IptcImagePlugin
        with Image.open(path) as im:
            raw = (IptcImagePlugin.getiptcinfo(im) or {}).get((2, 120))
        return raw.decode("utf-8", "replace").strip() if isinstance(raw, (bytes, bytearray)) else ""
    except Exception:  # noqa: BLE001
        return ""


class Kept(NamedTuple):
    """What of the original went into the PNG — for the window to say, and for the tests."""
    exif: str               # "whole" (its own block), "rewritten" (Pillow's), "" (it had none)
    profile: bool
    xmp: str                # "its own", "made from the EXIF", ""


def png_bytes(src: "batch_crop.Source", im: "Image.Image") -> tuple[bytes, Kept]:
    """`im` (the new pixels, upright) as a PNG carrying `src`'s metadata (module notes: "What's kept"), checked
    by reading it back. Raises RestoreError."""
    from PIL import PngImagePlugin
    w, h = im.size
    info, exif = src.info, src.exif
    turned = exif.get(_ORIENTATION) not in (None, 1)
    params: dict = {}
    kept_exif = ""
    block = exif_block(info.get("exif") if isinstance(info.get("exif"), (bytes, bytearray)) else None, w, h, turned)
    if block is not None:
        params["exif"], kept_exif = block, "whole"
    elif len(exif):
        if _ORIENTATION in exif:
            exif[_ORIENTATION] = 1
        sub = exif.get_ifd(_EXIF_IFD)
        if _PIXEL_X in sub:
            sub[_PIXEL_X] = w
        if _PIXEL_Y in sub:
            sub[_PIXEL_Y] = h
        params["exif"], kept_exif = exif.tobytes(), "rewritten"
    profile = info.get("icc_profile") if im.mode in ("RGB", "RGBA") or src.image.mode in ("L", "LA") else None
    if profile:
        params["icc_profile"] = profile
    xmp = info.get("xmp") or info.get("XML:com.adobe.xmp")
    if isinstance(xmp, str):
        xmp = xmp.encode("utf-8")
    kept_xmp = ""
    if xmp:
        xmp, kept_xmp = batch_crop._fixed_xmp(bytes(xmp), w, h), "its own"
    elif len(exif):
        xmp = xmp_from_exif(exif, _iptc_caption(src.path) if src.fmt == "JPEG" and src.path else "")
        kept_xmp = "made from the EXIF" if xmp else ""
    meta = PngImagePlugin.PngInfo()
    for k, v in src.text.items():
        if k != "XML:com.adobe.xmp":
            meta.add_text(k, v)
    if xmp:
        meta.add_itxt("XML:com.adobe.xmp", xmp.decode("utf-8", "replace"))
    params["pnginfo"] = meta
    if info.get("dpi"):
        params["dpi"] = info["dpi"]
    out = io.BytesIO()
    try:
        im.save(out, format="PNG", **params)
    except Exception as e:  # noqa: BLE001
        raise RestoreError(f"can't save it as a PNG ({e})") from e
    data = out.getvalue()
    try:
        with Image.open(io.BytesIO(data)) as check:
            check.load()
            if check.size != (w, h):
                raise RestoreError("the saved PNG came out the wrong size")
            if kept_exif and not len(check.getexif()):
                raise RestoreError("the saved PNG lost its EXIF")
    except RestoreError:
        raise
    except Exception as e:  # noqa: BLE001
        raise RestoreError(f"the saved PNG doesn't open ({e})") from e
    return data, Kept(kept_exif, bool(profile), kept_xmp)


# ----------------------------------------------------------------------------- one photo, start to finish

class Made(NamedTuple):
    path: str               # the new PNG
    width: int
    height: int
    factor: int
    how: str                # "networks" or "plain"
    kept: Kept


def can_restore(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in PHOTO_EXTS and batch_crop.can_crop(path)


def _seed(path: str, size: tuple[int, int]) -> int:
    return int.from_bytes(hashlib.sha256(f"{os.path.basename(path)}|{size[0]}x{size[1]}".encode()).digest()[:4], "big")


def _arrays(src: "batch_crop.Source") -> tuple[np.ndarray, "Image.Image | None", bool]:
    """(the photo as RGB 0…1, its transparency if it has any, whether it's a grey photo)."""
    im = src.image
    alpha = im.getchannel("A") if im.mode in ("RGBA", "LA") else None
    if im.mode == "P" and "transparency" in im.info:
        im = im.convert("RGBA")
        alpha = im.getchannel("A")
    grey = im.mode in ("L", "LA", "1", "I;16", "I", "F")
    return np.asarray(im.convert("RGB"), dtype=F32) / F32(255.0), alpha, grey


def render(src: "batch_crop.Source", factor: int, lk: Look, net: Nets | None, progress: Progress | None = None,
           stop: Callable[[], bool] | None = None, clean: str = DEFAULT_CLEANING,
           grain: str = DEFAULT_GRAIN) -> tuple["Image.Image", Plan, str]:
    """The photo opened as `src`, restored and enlarged: (the new picture, its plan, how it was made)."""
    a, alpha, grey = _arrays(src)
    pl = plan(read(a), factor, clean)
    out, how = enhance(a, pl, lk, net, _seed(src.path, (pl.width, pl.height)), progress, stop,
                       grain_levels(grain))
    im = Image.fromarray(np.clip(out * 255.0 + 0.5, 0, 255).astype(np.uint8), "RGB")
    if grey:
        im = im.convert("L")
    if alpha is not None:
        im.putalpha(alpha.resize(im.size, Image.Resampling.LANCZOS))
    return im, pl, how


def restore_file(path: str, factor: int = 0, look_key: str = DEFAULT_LOOK, net: Nets | None = None,
                 progress: Progress | None = None, stop: Callable[[], bool] | None = None,
                 clean: str = DEFAULT_CLEANING, grain: str = DEFAULT_GRAIN) -> Made:
    """One photo restored, enlarged and saved as a new PNG beside it — "name (upscaled).png", never over
    anything — with the original's metadata, extended attributes and dates. Raises Skipped (already large),
    Stopped, RestoreError or OSError; the original is never touched."""
    try:
        src = batch_crop.open_upright(path)
    except batch_crop.CropError as e:
        raise RestoreError(str(e)) from e
    im, pl, how = render(src, factor, look(look_key), net, progress, stop, clean, grain)
    if progress:
        progress("save", 0.0)
    data, kept = png_bytes(src, im)
    made = batch_crop.write_beside(path, data, LABEL, ext=".png")
    if progress:
        progress("save", 1.0)
    return Made(made, pl.width, pl.height, pl.factor, how, kept)


class Preview(NamedTuple):
    before: "Image.Image"       # the piece, plainly enlarged
    after: "Image.Image"        # the piece, restored and enlarged
    whole: "Image.Image"        # the whole photo, small
    box: tuple[float, float, float, float]     # where the piece is, as fractions of the photo
    plan: Plan
    how: str


def busiest(a: np.ndarray, side: int) -> tuple[int, int]:
    """The top-left corner of the `side`-px square with the most going on (the steepest brightness, summed) — a
    face or hair rather than a wall: the place to judge a look by."""
    y = _luma(a)
    h, w = y.shape
    if h <= side or w <= side:
        return max(0, (w - side) // 2), max(0, (h - side) // 2)
    gy, gx = np.gradient(y)
    g = np.pad(np.hypot(gx, gy).astype(np.float64).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    total = g[side:, side:] - g[:-side, side:] - g[side:, :-side] + g[:-side, :-side]
    yy, xx = np.unravel_index(int(np.argmax(total)), total.shape)
    return int(xx), int(yy)


def preview_at(path: str, factor: int = 0, look_key: str = DEFAULT_LOOK, clean: str = DEFAULT_CLEANING,
               net: Nets | None = None, spot: tuple[float, float] | None = None, shown: int = 384,
               thumb: int = 150, grain: str = DEFAULT_GRAIN) -> Preview:
    """A piece of the photo both ways, for looking at before a long run. The piece is as much of the photo as
    fills `shown` px once enlarged, centred on `spot` (fractions of the photo) — or, with none, on the busiest
    part. It's worked with some of the photo round it, and the photo's plan is the whole photo's, so the piece
    is what the whole result will show there. Raises RestoreError."""
    try:
        src = batch_crop.open_upright(path)
    except batch_crop.CropError as e:
        raise RestoreError(str(e)) from e
    a, _alpha, _grey = _arrays(src)
    pl = plan(read(a), factor, clean)
    h, w = a.shape[:2]
    f = pl.factor
    side = max(16, min(shown // f, w, h))
    if spot is None:
        x0, y0 = busiest(a, side)
    else:
        x0 = int(min(max(0, round(spot[0] * w - side / 2)), w - side))
        y0 = int(min(max(0, round(spot[1] * h - side / 2)), h - side))
    x1, y1 = x0 + side, y0 + side
    pad = 32
    px0, py0, px1, py1 = max(0, x0 - pad), max(0, y0 - pad), min(w, x1 + pad), min(h, y1 + pad)
    out, how = enhance(a[py0:py1, px0:px1], pl, look(look_key), net, _seed(src.path, (pl.width, pl.height)),
                       grain=grain_levels(grain))
    cut = ((x0 - px0) * f, (y0 - py0) * f, (x1 - px0) * f, (y1 - py0) * f)
    to_im = lambda arr: Image.fromarray(np.clip(arr * 255.0 + 0.5, 0, 255).astype(np.uint8), "RGB")  # noqa: E731
    after = to_im(out).crop(cut)
    before = to_im(a[y0:y1, x0:x1]).resize(after.size, Image.Resampling.LANCZOS)
    whole = to_im(a)
    whole.thumbnail((thumb, thumb), Image.Resampling.LANCZOS)
    return Preview(before, after, whole, (x0 / w, y0 / h, x1 / w, y1 / h), pl, how)


def photos_in(paths: list[str], recursive: bool = True) -> list[str]:
    """The photos among `paths`, and inside the folders among them (hidden files and folders left out), in
    name order."""
    out: list[str] = []
    for p in paths:
        if os.path.isdir(p):
            for root, dirs, files in os.walk(p):
                dirs[:] = sorted(d for d in dirs if not d.startswith(".")) if recursive else []
                out += [os.path.join(root, f) for f in sorted(files) if not f.startswith(".")
                        and os.path.splitext(f)[1].lower() in PHOTO_EXTS]
        elif os.path.splitext(p)[1].lower() in PHOTO_EXTS:
            out.append(p)
    seen: set[str] = set()
    return [p for p in out if not (p in seen or seen.add(p))]


def small_enough(path: str) -> tuple[int, int] | None:
    """The photo's size as shown when it's one this is for (not already large), else None — read from the file's
    header only, for listing a folder's candidates quickly."""
    try:
        w, h = batch_crop.upright_size(path)
    except Exception:  # noqa: BLE001
        return None
    return (w, h) if 0 < w * h <= MAX_SOURCE_PIXELS else None
