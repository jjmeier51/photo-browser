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
   most `CLEAN_MOST` on one compressed hard), and a little more beside strong edges, where compression smears
   (`edge_zone`, `edges_for`). The file's own JPEG quality says nothing here — these photos were saved again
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
4. **Texture** (`add_texture`): a small photo holds nothing finer than its own pixels, so an enlargement is
   smooth between them — skin and walls come out flat, with about a tenth of the fine variation a real photo
   of that size has. Real photos were measured: how strongly each fine band of detail varies goes with how
   textured the photo is at that place. So each place is given, band by band, the grain it is short of —
   none on edges and real detail (they already have it), more on skin and fabric than on a plain wall,
   brightness only. It is grain with a real photo's statistics, not recovered detail, and it's a choice
   (`TEXTURES`: None / Light / Natural / Grainy).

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


# How much fine texture the result is given (`add_texture`): 1.0 = what real photos of this size were measured to
# have beside the same coarse texture. An enlargement has about a tenth of it, which is what reads as "too clean".
TEXTURES = (
    ("none", "None", "nothing added: smooth, the way an enlargement comes out.", 0.0),
    ("light", "Light", "a little fine texture.", 0.6),
    ("natural", "Natural", "as much fine texture as a real photo of this size has.", 1.0),
    ("grainy", "Grainy", "more than that: visible grain, like film or a high-ISO photo.", 1.7),
)
DEFAULT_TEXTURE = "natural"


def texture_amount(key: str) -> float:
    return next((t[3] for t in TEXTURES if t[0] == key), 1.0)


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
    edges: float            # …and the further share it gets beside strong edges, where compression's smear sits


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
    """The share of the restorer's cleaning a photo's brightness gets everywhere, from how much its blocks show:
    none for a photo without them (there the restorer takes real fine detail — freckles, fabric — for damage,
    and measured against the truth it costs more than it mends), `CLEAN_MOST` of it for one compressed hard —
    never all: even there, part of what it removes was the photo."""
    return CLEAN_MOST * _blocky(blocks)


def edges_for(blocks: float) -> float:
    """The cleaning's share beside strong edges, where compression smears: it comes in twice as early as the
    cleaning everywhere (a lightly blocked photo is mended at its edges first), and not at all for a photo with
    no blocks — there it measured a loss."""
    return EDGE_SHARE * min(1.0, 2.0 * _blocky(blocks))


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
        share, edges = 1.0, 1.0
    elif clean == "colour":
        share, edges = 0.0, 0.0
    else:
        share = clean_for(reading.blocks)
        edges = edges_for(reading.blocks)
    return Plan(f, w * f, h * f, share, edges)


# ----------------------------------------------------------------------------- the picture itself

BLOCKS_NONE, BLOCKS_FULL = 1.04, 1.20           # blockiness: none to see … compressed hard
CLEAN_MOST = 0.5                               # the most of the restorer's cleaning Auto gives a photo's brightness
BLOCK_STEP = 0.04                              # the most one step between pixels counts towards blockiness
EDGE_SHARE = 0.6                               # the cleaning's share beside strong edges, on a blocky photo
EDGE_FROM, EDGE_FULL, EDGE_REACH = 0.035, 0.11, 2      # an edge: this steep (brightness a pixel); the smear's reach, px
CLEANING = (
    ("auto", "Auto", "measured for each photo: blocky ones cleaned, fine detail kept."),
    ("colour", "Colour only", "colour blotches out, the brightness left exactly as it is."),
    ("strong", "Strong", "everything the restorer finds. Smoothest; skin can lose its texture."),
)
DEFAULT_CLEANING = "auto"
# Texture (`add_texture`), measured on photos whose true large version is known — 8-bit levels of local variation,
# away from edges. `OCTAVES`: the blur widths (px of the result) that split brightness into bands, finest first;
# the last band is one the small photo still holds. `TEXTURE_HAS`: that band's strength in a result; `TEXTURE_REAL`:
# what the three finer bands of the real photo measured beside it (medians). Docs: feature-notes §6br-2.
OCTAVES = (0.7, 1.4, 2.8, 5.6)
TEXTURE_HAS = (0.07, 0.28, 0.50, 0.76, 1.14)
TEXTURE_REAL = ((0.64, 0.96, 1.40, 1.82, 1.93),
                (0.31, 0.55, 0.90, 1.31, 1.55),
                (0.20, 0.43, 0.76, 1.14, 1.59))
TEXTURE_AREA = 6.0                             # px: the neighbourhood a place's texture is measured over
TEXTURE_COARSE, TEXTURE_REACH = 4, 4           # `_texture_here`: worked at 1/4 size; the least within ±16 px
TEXTURE_SWEEPS = 3                             # passes that settle how much grain each band gets (`_spill`)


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
    """0…1 for every pixel: how surely it is beside a strong edge — where compression rings and smears, and where
    cleaning costs nothing real."""
    import photo_edit as pe
    gy, gx = np.gradient(y)
    g = np.hypot(gx, gy)[..., None]
    for _ in range(EDGE_REACH):
        g = _around(g, np.maximum)
    return np.clip((pe.gauss(np.ascontiguousarray(g[..., 0]), 1.2) - EDGE_FROM) / (EDGE_FULL - EDGE_FROM), 0.0, 1.0)


def cleaned_mix(a: np.ndarray, cleaned: np.ndarray, share: float, edges: float) -> np.ndarray:
    """The photo with the restorer's cleaning applied in part (module notes, step 1): its **colour** entirely
    (compression's colour blotches are never detail), its **brightness** by `share` everywhere and by `edges`
    beside strong edges — whichever is more at each pixel."""
    y, yc = _luma(a), _luma(cleaned)
    m = np.maximum(F32(share), F32(edges) * edge_zone(yc)) if edges > share else F32(share)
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


def _bands(y: np.ndarray) -> list[np.ndarray]:
    """Brightness split by `OCTAVES` into bands of detail, finest first."""
    import photo_edit as pe
    blurred = [y] + [pe.gauss(y, s) for s in OCTAVES]
    return [blurred[i] - blurred[i + 1] for i in range(len(OCTAVES))]


def _strength(band: np.ndarray) -> np.ndarray:
    """How strongly a band varies around each pixel, in 8-bit levels."""
    import photo_edit as pe
    return np.sqrt(np.maximum(pe.gauss(band * band, TEXTURE_AREA), 0.0)) * F32(255.0)


_SPILL: list[list[float]] | None = None


def _spill() -> list[list[float]]:
    """How the bands overlap: [j][k] = the share of band k's grain (its energy) that shows when band j is
    measured. The bands are differences of blurs, so they overlap a good deal — grain made for one band is
    counted in its finer neighbours too, and only part of it in its own."""
    global _SPILL
    if _SPILL is None:
        grain = _bands(np.random.default_rng(1).standard_normal((512, 512), dtype=F32))
        _SPILL = [[float((_bands(g / F32(g.std()))[j] ** 2).mean()) for g in grain] for j in range(len(grain))]
    return _SPILL


def _texture_here(band: np.ndarray) -> np.ndarray:
    """How textured the photo is around each pixel, in 8-bit levels of its coarse band — as an *area's* quality:
    the least found nearby (an edge's own strength mustn't count as texture for the plain wall beside it — the
    grain gathered in a ring round every edge), then smoothed wide (so it can't follow compression's blocks in
    patches). Worked at a quarter of the size; it varies slowly."""
    import photo_edit as pe
    h, w = band.shape
    sw, sh = max(2, w // TEXTURE_COARSE), max(2, h // TEXTURE_COARSE)
    small = np.asarray(Image.fromarray(_strength(band), "F").resize((sw, sh), Image.Resampling.BOX))[..., None]
    for _ in range(TEXTURE_REACH):
        small = _around(small, np.minimum)
    small = pe.gauss(np.ascontiguousarray(small[..., 0]), float(TEXTURE_REACH))
    return np.asarray(Image.fromarray(small, "F").resize((w, h), Image.Resampling.BILINEAR))


def add_texture(a: np.ndarray, amount: float, seed: int) -> np.ndarray:
    """The fine texture an enlargement lacks, put back in proportion (module notes, step 4). A small photo holds
    nothing finer than its own pixels, so its enlargement is smooth between them — skin and walls come out flat,
    with about a tenth of a real photo's fine variation. Real photos were measured: how strongly each fine band
    varies goes with how strongly the photo's coarse texture varies at that place (`TEXTURE_REAL` against
    `TEXTURE_HAS`). So, band by band, each place is given the grain it is **short of** — none where the result
    already has that much (edges, real detail), most where the photo is textured, a little where it's plain.
    Brightness only (no colour speckle), fading out in black and white; `amount` scales the measured amount
    (1 = a real photo's); `seed` makes it the same each time for a photo. It is grain with a real photo's
    statistics — not recovered detail."""
    if amount <= 0:
        return a
    y = np.ascontiguousarray(_luma(a))
    bands = _bands(y)
    has = np.clip(_texture_here(bands[-1]), TEXTURE_HAS[0], TEXTURE_HAS[-1])
    grain = _bands(np.random.default_rng(seed).standard_normal(y.shape, dtype=F32))
    spill = _spill()
    n = len(TEXTURE_REAL)
    short = []                                                     # the energy each band is short of, per pixel
    for j in range(n):
        want = np.interp(has, TEXTURE_HAS, TEXTURE_REAL[j]).astype(F32) * F32(amount)
        short.append(np.maximum(want * want - _strength(bands[j]) ** 2, 0.0))
    energy = [np.zeros_like(y) for _ in range(n)]                  # the grain each band is given
    for _ in range(TEXTURE_SWEEPS):                                # each band's grain shows in its neighbours too
        for j in range(n - 1, -1, -1):
            rest = short[j].copy()
            for k in range(n):
                if k != j:
                    rest -= F32(spill[j][k]) * energy[k]
            energy[j] = np.maximum(rest, 0.0) / F32(spill[j][j])
    add = np.zeros_like(y)
    for j in range(n):
        add += grain[j] * (np.sqrt(energy[j]) / F32(255.0 * max(1e-6, float(grain[j].std()))))
    weight = np.clip(4.0 * y * (1.0 - y), 0.0, 1.0) ** F32(0.5)
    return np.clip(a + (add * weight)[..., None], 0.0, 1.0)


Progress = Callable[[str, float], None]


def enhance(a: np.ndarray, pl: Plan, lk: Look, net: Nets | None, seed: int = 0,
            progress: Progress | None = None, stop: Callable[[], bool] | None = None,
            texture: float = 1.0) -> tuple[np.ndarray, str]:
    """`a` (h, w, 3 — 0…1, the photo's own colour encoding) restored and enlarged by its plan: (the result,
    "networks" or "plain" — how it was made). `progress(stage, 0…1)`; `stop()` ends it (Stopped)."""
    say = progress or (lambda _s, _d: None)
    f = pl.factor
    if net is None:
        say("enlarge", 0.1)
        im = Image.fromarray(np.clip(a * 255.0 + 0.5, 0, 255).astype(np.uint8), "RGB")
        big = np.asarray(_plain_clean(im, f), dtype=F32) / F32(255.0)
        say("enlarge", 1.0)
        return add_texture(big, texture, seed), "plain"
    say("restore", 0.0)
    cleaned = np.clip(_tiled(net.restore, a, RESTORE_TILE, RESTORE_OVERLAP, 1, RESTORE_GRID,
                             lambda d: say("restore", d), stop), 0.0, 1.0)
    small = cleaned_mix(a, cleaned, pl.clean, pl.edges)
    say("enlarge", 0.0)
    big = np.clip(_tiled(net.enlarge, small, ENLARGE_TILE, ENLARGE_OVERLAP, NET_SCALE, 1,
                         lambda d: say("enlarge", d), stop), 0.0, 1.0)
    if f != NET_SCALE:                                             # 2× and 3× are cut from the network's 4×
        big = _resize(big, (a.shape[1] * f, a.shape[0] * f),
                      Image.Resampling.BOX if NET_SCALE % f == 0 else Image.Resampling.LANCZOS)
    say("finish", 0.0)
    out = fuse(small, big, f, lk.detail, lk.margin)
    return add_texture(out, texture, seed), "networks"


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
           texture: str = DEFAULT_TEXTURE) -> tuple["Image.Image", Plan, str]:
    """The photo opened as `src`, restored and enlarged: (the new picture, its plan, how it was made)."""
    a, alpha, grey = _arrays(src)
    pl = plan(read(a), factor, clean)
    out, how = enhance(a, pl, lk, net, _seed(src.path, (pl.width, pl.height)), progress, stop,
                       texture_amount(texture))
    im = Image.fromarray(np.clip(out * 255.0 + 0.5, 0, 255).astype(np.uint8), "RGB")
    if grey:
        im = im.convert("L")
    if alpha is not None:
        im.putalpha(alpha.resize(im.size, Image.Resampling.LANCZOS))
    return im, pl, how


def restore_file(path: str, factor: int = 0, look_key: str = DEFAULT_LOOK, net: Nets | None = None,
                 progress: Progress | None = None, stop: Callable[[], bool] | None = None,
                 clean: str = DEFAULT_CLEANING, texture: str = DEFAULT_TEXTURE) -> Made:
    """One photo restored, enlarged and saved as a new PNG beside it — "name (upscaled).png", never over
    anything — with the original's metadata, extended attributes and dates. Raises Skipped (already large),
    Stopped, RestoreError or OSError; the original is never touched."""
    try:
        src = batch_crop.open_upright(path)
    except batch_crop.CropError as e:
        raise RestoreError(str(e)) from e
    im, pl, how = render(src, factor, look(look_key), net, progress, stop, clean, texture)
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
               thumb: int = 150, texture: str = DEFAULT_TEXTURE) -> Preview:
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
                       texture=texture_amount(texture))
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
