"""Reframe — move the camera a little after the photo was taken (Photo Browser for Mac; no Qt here, so it's testable
on its own). The window is `reframe_window.py`; the research and plan behind it are `docs/reframe-plan.md`.

The three steps:

1. **Lift the photo into 3D.** Its depth comes from **Depth Anything V2 Small** (Apache-2.0 — the Small model only;
   Base and Large are not for commercial use), run with onnxruntime. The model gives *relative inverse depth*
   (bigger = nearer); `distances` turns it into distance between `1` (nearest) and `FAR` (farthest), and the
   camera's focal length in pixels comes from the photo's 35 mm-equivalent focal length, else a 65° view.
   The model is downloaded once, on first use, from Hugging Face, checked against its SHA-256, and kept in
   Application Support/…/Reframe Models. No photo ever leaves the Mac.
   A photo's *own* depth map (an iPhone Portrait HEIC) is read through pillow-heif when it's there and the same
   shape as the photo (`own_depth`) — **untried: no real Portrait HEIC has been through it.**
2. **See it from the new camera** (`render`). Every pixel becomes a point; the points are projected into the
   new camera and the nearest kept at each pixel (a depth buffer, each point covering the 2 × 2 pixels round
   where it lands, so a surface turned towards the new camera doesn't crack). Then each pixel looks back into
   the photo for its colour (bilinear), and is a **hole** when nothing landed there, or what landed isn't what
   the photo shows from there (it was hidden behind something nearer). That's the "cut" at every depth edge:
   points never join across one, so the background behind a person is a hole, never a stretched rubber sheet.
   Depth made larger is snapped at edges (`upsample`) so no point floats between a person and the wall.
3. **Fill the holes — and only the holes** (`fill`): PatchMatch completion from the photo itself
   (`inpaint.remove_region`, the Remove Objects fill), so the grain and light are the photo's own. Every other
   pixel is the warped photo, untouched by the fill.

**How far:** the camera orbits a pivot (the subject's distance, `pivot_of`), so the subject stays put while the
background slides — Apple's Reframe. `View(x, y, z)` is the camera's move as a fraction of the pivot's distance
(x right, y down, z towards it). A move that leaves more than `BUDGET` of the picture to be made up is refused
by the window: bigger moves mean inventing too much.

Measured here (Linux, CPU; a 4.3 MP photo): the model 0.9 s; a render 0.06 s at 480 px, 0.2 s at 900 px, 2 s at
full size; the fill 4 s at preview size, 5–7 s at full size. Not run on a Mac yet — see `docs/feature-notes.md` §6cb.
"""
from __future__ import annotations

import hashlib
import math
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

import app_identity

MODEL = {
    "file": "depth_anything_v2_small.onnx", "bytes": 99_060_839,
    "sha256": "afb6a5c28f3b6bf1618c6e43f02073ef9dfdc70e937502d51603e57b0a1df10c",
    "url": "https://huggingface.co/onnx-community/depth-anything-v2-small/resolve/main/onnx/model.onnx",
    "what": "Depth Anything V2 Small depth model (Apache-2.0 licence)"}
NET = 518                         # the model's picture: this on its shorter side, a multiple of 14 on both
MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)
FAR = 8.0                         # the farthest thing is this many times the nearest's distance
FOV = 65.0                        # degrees across the long side, when the photo doesn't say its focal length
BUDGET = 0.08                     # the most of the picture a move may leave to be made up (12 % looked made up at the edges)
AGREE = 0.06                      # a looked-back point is the photo's own when its distance is within this share
EDGE = 1.04                       # depth neighbours further apart than this ratio are an edge (no blending across)
TAG = "reframed"
NEW_LABEL = "reframed"
USE_LAMA = True                   # fill with LaMa when it's downloaded (else patches of the photo, inpaint.py)
BG_CLEAR = 1.5                    # depth-map pixels of the subject's blur also taken out of the background layer
SAVE_MOST = 24_000_000            # pixels: a bigger photo is reframed (and saved) at this size
BEHIND = 1.15                     # a pixel this much nearer than the background beside it isn't background
DECIDE = 3                        # depth pixels either side of an edge decided by colour (and separated)
SURE = 6                          # … and up to this far: the pixels sure of their side, whose colours are the sides'
THIN_SMOOTH = True                # thin holes filled smoothly (else with patches, like wide ones)
HALO = 1.0                        # the strip cleared beside an outline, in depth-map pixels
EDGES = "depth"                   # how a depth edge is placed: "depth" (the model's), "means" or "guided" (colours)
SEPARATE = False                  # edge pixels separated into their two sides' colours (`layers`)
GUIDED_EPS = 2e-3                 # the guided filter's smoothing: higher, softer edges that follow colour less
SEPARATE_MOST = 60                # levels (of 255) a separated edge pixel's colour may move at most
REACH = 0.5                       # sources for a tile's holes: within half a tile round it (the background beside it)
TILE = 240                        # px: holes are filled a tile at a time, at full size (inpaint.HOLE_MAX is 280)
SPAN = 12                         # px a point may cover when its surface is magnified (more: torn, a hole)


class Missing(Exception):
    """The model (or onnxruntime) isn't there yet."""


# ---------------------------------------------------------------------------------------------- the model
def models_folder() -> Path:
    env = os.environ.get("PHOTO_BROWSER_REFRAME_MODELS")
    return Path(env) if env else app_identity.support() / "Reframe Models"


def installed() -> bool:
    return (models_folder() / MODEL["file"]).is_file()


def runtime_ok() -> bool:
    try:
        import onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def download_size() -> int:
    return 0 if installed() else MODEL["bytes"]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def download(progress: Callable[[str], None] = lambda _t: None, stop: Callable[[], bool] | None = None) -> None:
    """Fetches the depth model, checked against its SHA-256 before it's kept. Raises `OSError` with a sentence."""
    import net_fetch
    folder = models_folder()
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / MODEL["file"]
    if dest.is_file():
        return
    part = folder / (MODEL["file"] + ".part")
    total = MODEL["bytes"]
    progress(f"Downloading the {MODEL['what']}…")
    got, why = net_fetch.fetch_to_file(
        MODEL["url"], {"User-Agent": "PhotoBrowser/1.0"}, str(part), limit=3600, stop=stop, min_bytes=1000,
        progress=lambda have, _t: progress(f"Downloading the depth model… {have / 1e6:.0f} of {total / 1e6:.0f} MB"))
    if not got:
        raise OSError(f"The depth model couldn't be downloaded: {why}.")
    if _sha256(part) != MODEL["sha256"]:
        part.unlink(missing_ok=True)
        raise OSError("The depth model that came down isn't the published file (its checksum differs) — it wasn't kept.")
    os.replace(part, dest)


_session = None
_lock = threading.Lock()


def _model():
    global _session
    with _lock:
        if _session is None:
            if not runtime_ok():
                raise Missing("onnxruntime isn't installed")
            if not installed():
                raise Missing("the depth model hasn't been downloaded")
            import onnxruntime as ort
            opts = ort.SessionOptions()
            opts.log_severity_level = 3
            _session = ort.InferenceSession(str(models_folder() / MODEL["file"]), opts,
                                            providers=["CPUExecutionProvider"])
        return _session


def estimate(rgb: np.ndarray) -> np.ndarray:
    """Relative inverse depth (bigger = nearer) for an (h, w, 3) uint8 photo, at the model's size (about 518 px
    on the shorter side). Raises `Missing`."""
    from PIL import Image
    h, w = rgb.shape[:2]
    s = NET / min(h, w)
    nh, nw = max(14, round(h * s / 14) * 14), max(14, round(w * s / 14) * 14)
    x = np.asarray(Image.fromarray(rgb).resize((nw, nh), Image.BICUBIC), dtype=np.float32) / 255.0
    x = ((x - MEAN) / STD).transpose(2, 0, 1)[None]
    sess = _model()
    out = sess.run(None, {sess.get_inputs()[0].name: np.ascontiguousarray(x, dtype=np.float32)})[0]
    return np.asarray(out, dtype=np.float32).reshape(out.shape[-2:])


def own_depth(path: str, size: tuple[int, int]) -> np.ndarray | None:
    """The photo's own depth map, as relative inverse depth like `estimate`'s — an iPhone Portrait HEIC carries
    one — or None. Only taken when it is the photo's shape (`size` = upright (w, h)); a map the other way round is
    not turned (which way it was taken isn't known for sure), the model is used instead. Untried on a real photo."""
    if not path.lower().endswith((".heic", ".heif")):
        return None
    try:
        import pillow_heif
        heif = pillow_heif.open_heif(path, convert_hdr_to_8bit=True)
        maps = heif.info.get("depth_images") or []
        if not maps:
            return None
        d = np.asarray(maps[0].to_pillow().convert("F"), dtype=np.float32)
    except Exception:  # noqa: BLE001 — no depth of its own: the model is asked
        return None
    w, h = size
    if d.ndim != 2 or min(d.shape) < 32 or abs(d.shape[1] / d.shape[0] - w / h) > 0.02:
        return None
    if float(d.max() - d.min()) <= 1e-6:
        return None
    return d


# ---------------------------------------------------------------------------------------------- 3D
def focal_px(exif, long_side: int) -> float:
    """The camera's focal length in pixels for a picture `long_side` pixels long: from the EXIF 35 mm-equivalent
    focal length — a phone's 4:3 frame, whose diagonal is 35 mm film's, is 34.6 mm across its long side (a 16:9
    crop keeps that side) — else a `FOV` view."""
    f35 = 0.0
    try:
        f35 = float(exif.get_ifd(0x8769).get(0xA405) or 0)
    except Exception:  # noqa: BLE001
        f35 = 0.0
    if 8 <= f35 <= 600:
        return long_side * f35 / 34.6
    return (long_side / 2) / math.tan(math.radians(FOV / 2))


def gravity(exif) -> tuple[float, float, float] | None:
    """Which way gravity pointed when an iPhone took the photo, in the phone's own axes (x to its right, y to its
    top, z out of the screen; in g) — Apple's maker note tag 0x0008 ("AccelerationVector"). ExifTool names the
    axes the other way round and calls it the acceleration; the numbers are the same. Read: the maker note is
    "Apple iOS\0", 00 01, the byte order, then an IFD whose offsets count from the note's start. None for any
    other camera, or a note that doesn't read."""
    try:
        mn = exif.get_ifd(0x8769).get(0x927C)
    except Exception:  # noqa: BLE001
        return None
    if not mn:
        return None
    mn = bytes(mn)
    if not mn.startswith(b"Apple iOS\0") or len(mn) < 16 or mn[12:14] not in (b"MM", b"II"):
        return None
    import struct
    e = ">" if mn[12:14] == b"MM" else "<"
    try:
        n = struct.unpack(e + "H", mn[14:16])[0]
        for i in range(min(n, 200)):
            tag, typ, cnt, at = struct.unpack(e + "HHII", mn[16 + 12 * i:28 + 12 * i])
            if tag == 8 and typ == 10 and cnt == 3:
                vals = [struct.unpack(e + "ii", mn[at + 8 * k:at + 8 * k + 8]) for k in range(3)]
                g = tuple(a / b if b else 0.0 for a, b in vals)
                return g if 0.5 < math.sqrt(sum(v * v for v in g)) < 2.0 else None
    except struct.error:
        return None
    return None


def looked_down(exif) -> float | None:
    """How many degrees below level the camera was pointing (negative: above), from the iPhone's motion sensor —
    the camera looks out of the back of the phone, along −z. Checked on a real iPhone 13 Pro photo: 6° up, and
    its horizon sits below the middle as it should. None without the sensor's reading."""
    g = gravity(exif)
    if g is None:
        return None
    n = math.sqrt(sum(v * v for v in g))
    return math.degrees(math.asin(max(-1.0, min(1.0, -g[2] / n))))


def distances(inv: np.ndarray) -> np.ndarray:
    """Relative inverse depth → distance, nearest 1 and farthest `FAR` (the 1st and 99th percentiles set the
    range, so a stray speck doesn't stretch it)."""
    lo, hi = np.percentile(inv, [1, 99])
    t = np.clip((inv - lo) / max(float(hi - lo), 1e-6), 0.0, 1.0)
    return (1.0 / (t * (1.0 - 1.0 / FAR) + 1.0 / FAR)).astype(np.float32)


def _guided(I: np.ndarray, p: np.ndarray, r: int, eps: float) -> np.ndarray:
    """He, Sun & Tang's guided filter, the fast way (worked at a quarter of the radius, its coefficients brought
    back up): `p` made locally a linear function of the colours `I` (0…1) — so it follows the photo's edges and
    is smooth where the colours are only noise."""
    import retouch
    h, w = p.shape
    s = max(1, r // 4)
    sh, sw = max(4, h // s), max(4, w // s)
    Is = _sized_f(I, sw, sh, _box())
    ps = _sized_f(p, sw, sh, _box())
    rs = max(1, r // s)

    def box(a: np.ndarray) -> np.ndarray:
        return retouch._box_blur(a if a.ndim == 3 else a[..., None], rs) if a.ndim == 3 else \
            retouch._box_blur(a[..., None], rs)[..., 0]
    mI = box(Is)
    mp = box(ps)
    cov = box(Is * ps[..., None]) - mI * mp[..., None]
    var = np.empty((sh, sw, 3, 3), np.float32)
    for i in range(3):
        for j in range(i, 3):
            v = box((Is[..., i] * Is[..., j])[..., None])[..., 0] - mI[..., i] * mI[..., j]
            var[..., i, j] = var[..., j, i] = v
    var += eps * np.eye(3, dtype=np.float32)
    a = np.linalg.solve(var.reshape(-1, 3, 3), cov.reshape(-1, 3, 1)).reshape(sh, sw, 3)
    b = mp - (a * mI).sum(-1)
    a, b = box(a), box(b)
    a = _sized_f(a, w, h, _bilin())
    b = _sized_f(b, w, h, _bilin())
    return (a * I).sum(-1) + b


def _box():
    from PIL import Image
    return Image.BOX


def _bilin():
    from PIL import Image
    return Image.BILINEAR


def _lowres_range(z: np.ndarray, r: int) -> tuple[np.ndarray, np.ndarray]:
    """Each low-res pixel's nearest and farthest distance within r pixels."""
    zh, zw = z.shape
    p = np.pad(z, r, mode="edge")
    near = far = z
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            q = p[r + dy:r + dy + zh, r + dx:r + dx + zw]
            near, far = np.minimum(near, q), np.maximum(far, q)
    return near, far


def upsample(z: np.ndarray, h: int, w: int, rgb: np.ndarray | None = None) -> np.ndarray:
    """`z` brought to (h, w) — `layers`' depth (see there)."""
    return layers(z, h, w, rgb)[0]


def layers(z: np.ndarray, h: int, w: int, guide: np.ndarray | None = None, img: np.ndarray | None = None
           ) -> tuple[np.ndarray, np.ndarray | None, np.ndarray | None]:
    """The depth at (h, w), and — given the picture — the picture with its edge pixels **separated**.

    Depth: smooth where it's smooth; at an edge each pixel takes the nearer or the farther side, never a distance
    between (that floats a point in mid-air between a person and the wall). **Which side, by the photo's own
    colours** (`guide`, 0…255): the depth model works at ~518 px, so its outline of a person is a few photo pixels
    off. In a band `DECIDE` depth pixels either side of an edge each pixel goes with the side whose colour it's
    nearer — the mean colour of the pixels just beyond the band that are sure of their side (`SURE`). Where the two
    sides' colours are alike, the depth decides.

    Separated (`img`, the picture itself — 8-bit or a deep one's 16-bit values): a pixel at a soft edge is part
    person, part wall — I = a·F + (1 − a)·B, with F and B the two sides' local colours. Moved with her, its share
    of wall went along as a pale fringe; left on the wall, its share of her stayed as a dark ghost outline. Each
    band pixel is given its own side's colour alone: (I − (1 − a)·B) / a for hers, (I − a·F) / (1 − a) for the
    wall's. Returned with the mask of the pixels that changed; `render` uses them only where the two sides move
    apart (a turn alone keeps the photo's own soft edges)."""
    from PIL import Image
    zh, zw = z.shape
    if (zh, zw) == (h, w):
        return z.astype(np.float32), None, None
    smooth = np.asarray(Image.fromarray(z.astype(np.float32), "F").resize((w, h), Image.BILINEAR), dtype=np.float32)
    ys = np.minimum((np.arange(h) + 0.5) * zh / h, zh - 1).astype(np.intp)
    xs = np.minimum((np.arange(w) + 0.5) * zw / w, zw - 1).astype(np.intp)

    def up(a: np.ndarray) -> np.ndarray:
        return a[ys][:, xs]
    n1, f1 = _lowres_range(z, 1)
    near, far = up(n1), up(f1)
    edge = far > near * EDGE
    out = np.where(edge, np.where(smooth - near < far - smooth, near, far), smooth).astype(np.float32)
    if guide is None or guide.ndim != 3 or guide.shape[:2] != (h, w) or not edge.any():
        return out, None, None
    if EDGES == "depth":
        return out, None, None
    import retouch
    nd, fd = _lowres_range(z, DECIDE)
    ns, fs = _lowres_range(z, SURE)
    band = up(fd > nd * EDGE)
    nearS, farS = up(ns), up(fs)
    mid = np.sqrt(nearS * farS)
    sure = up(fs > ns * EDGE) & ~band
    fore = (sure & (smooth < mid)).astype(np.float32)[..., None]
    back = (sure & (smooth >= mid)).astype(np.float32)[..., None]
    r = max(2, int(round((SURE + 1) * h / zh)))
    nf, nb = retouch._box_blur(fore, r), retouch._box_blur(back, r)
    both = (nf[..., 0] > 1e-3) & (nb[..., 0] > 1e-3)
    col = guide.astype(np.float32)
    if EDGES == "guided":
        # the depth fitted to the photo's colours (a guided filter): edges follow its outlines, smoothly
        q = _guided(col / 255.0, np.log(smooth), max(2, int(round(1.5 * h / zh))), GUIDED_EPS)
        ln, lf = np.log(nearS), np.log(farS)
        share = np.clip((lf - q) / np.maximum(lf - ln, 1e-6), 0.0, 1.0)
        known = band & (farS > nearS * EDGE) & both
    else:
        # by colour: the side whose colour (the mean of the pixels sure of their side) a pixel is nearer
        mf = retouch._box_blur(col * fore, r) / np.maximum(nf, 1e-6)
        mb = retouch._box_blur(col * back, r) / np.maximum(nb, 1e-6)
        d = mf - mb
        share = np.clip(((col - mb) * d).sum(-1) / np.maximum((d * d).sum(-1), 1e-6), 0.0, 1.0)
        share = retouch._box_blur(share[..., None], 1)[..., 0]       # a 3 × 3 say, not one noisy pixel's
        known = band & both & (np.abs(d).sum(-1) > 30)
    hers = share >= 0.5
    depth = np.where(known, np.where(hers, nearS, farS), out).astype(np.float32)
    if img is None or not SEPARATE or not known.any() or img.ndim != 3:
        return depth, None, None
    # separated, in the picture's own values
    pic = img.astype(np.float32)
    pf = retouch._box_blur(pic * fore, r) / np.maximum(nf, 1e-6)
    pb = retouch._box_blur(pic * back, r) / np.maximum(nb, 1e-6)
    a = share[..., None]
    as_hers = (pic - (1 - a) * pb) / np.maximum(a, 0.5)    # dividing by a small share only magnified noise
    as_wall = (pic - a * pf) / np.maximum(1 - a, 0.5)
    top = 255.0 if img.dtype == np.uint8 else 65535.0
    most = SEPARATE_MOST * top / 255.0
    sep = np.where(hers[..., None], as_hers, as_wall)
    sep = np.clip(pic + np.clip(sep - pic, -most, most), 0, top)     # a colour is corrected, never replaced
    known = known & (share > 0.04) & (share < 0.96)
    clean = np.where(known[..., None], sep, pic)
    if img.dtype == np.uint8:
        clean = np.clip(np.rint(clean), 0, 255).astype(np.uint8)
    else:
        clean = clean.astype(img.dtype)
    return depth, clean, known


def pivot_of(z: np.ndarray) -> float:
    """The distance the camera turns about: the subject's — the nearer part of the picture's middle (its 10th
    percentile: a standing person is a fifth of the middle at most, and the 35th percentile was the wall behind
    her — every step then moved her ten times too far). The floor at the bottom is outside the middle."""
    h, w = z.shape
    mid = z[h // 4:h - h // 4, w // 4:w - w // 4]
    return float(np.percentile(mid, 10))


@dataclass(frozen=True)
class View:
    """Where the new camera is. x (right) and y (down) are measured by what they do on screen — how far the
    farthest things slide past the subject, as a share of the picture's width — so a move looks the same with a
    wide lens or a long one; z is a step towards the subject, as a share of its distance. `tilt`: degrees the
    camera is turned up from where it pointed (a photo taken looking down 15° is level at tilt 15).

    Up and down are a **camera height**, not an orbit: the camera keeps its angle (`tilt` alone sets that) and the
    picture is shifted so the subject stays where it was — a shift lens. Left and right orbit the subject."""
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    tilt: float = 0.0

    @property
    def moved(self) -> bool:
        return abs(self.x) + abs(self.y) + abs(self.z) > 1e-4 or abs(self.tilt) > 0.01


def _camera(view: View, pivot: float, f: float, w: int) -> tuple[np.ndarray, np.ndarray, tuple[float, float]]:
    """(R, C, shift): the new camera's rows (right, down, forward), its position, and how far its picture's centre
    is moved (px) so the subject stays put. A sideways step t slides a thing at distance d past the pivot by about
    f·t·(1/d − 1/pivot) px: t is chosen so the farthest things (`FAR`) slide `view.x` of the width. Turned towards
    the pivot left and right (yaw), then up by `tilt` about its own right-hand axis."""
    reach = max(1.0 / pivot - 1.0 / FAR, 0.1 * (1.0 - 1.0 / FAR))
    side = w / (f * reach)
    c = np.array([view.x * side, view.y * side, view.z * pivot], dtype=np.float64)
    to = np.array([0.0, 0.0, pivot]) - c
    yaw = math.atan2(to[0], to[2])
    fwd = np.array([math.sin(yaw), 0.0, math.cos(yaw)])
    right = np.array([math.cos(yaw), 0.0, -math.sin(yaw)])
    down = np.array([0.0, 1.0, 0.0])
    p = math.radians(view.tilt)
    fwd, down = math.cos(p) * fwd - math.sin(p) * down, math.cos(p) * down + math.sin(p) * fwd
    R = np.stack([right, down, fwd])
    P = R @ to
    return R, c, (-f * P[0] / P[2], -f * P[1] / P[2])


def _guide(rgb: np.ndarray) -> np.ndarray:
    """The picture as 0…255 colours for `upsample` to read edges from (a deep picture's 16-bit values scaled)."""
    return rgb if rgb.dtype == np.uint8 else np.clip(rgb / 257.0, 0, 255)


@dataclass
class Scene:
    """A photo lifted into 3D at one size: its pixels, distances and focal length."""
    rgb: np.ndarray                 # (h, w, 3) uint8, or (h, w) float for a gain map
    z: np.ndarray                   # (h, w) float32 distances
    f: float                        # focal length, pixels
    pivot: float
    cell: float = 1.0               # photo pixels per depth-map pixel: how far off a depth edge can be
    clean: np.ndarray | None = None  # the picture with its edge pixels separated (`layers`)
    changed: np.ndarray | None = None  # where `clean` differs
    valid: np.ndarray | None = None  # bool: pixels there to be seen (a layer's taken-out parts aren't)

    @staticmethod
    def of(rgb: np.ndarray, z_small: np.ndarray, f_full: float, full_long: int, pivot: float) -> "Scene":
        h, w = rgb.shape[:2]
        guide = _guide(rgb) if rgb.ndim == 3 else None
        depth, clean, changed = layers(z_small, h, w, guide, rgb if rgb.ndim == 3 else None)
        return Scene(rgb, depth, f_full * max(h, w) / full_long, pivot, max(h, w) / max(z_small.shape),
                     clean, changed)


@dataclass
class Layered:
    """A photo in two layers, each lifted into 3D on its own (Dec 9, after the owner's "no traces at all"):

    - **The subject** (`fg`): its own colours where the matte is soft (`matte.foreground`), times the matte, and the
      matte — four channels; its depth is the subject's, carried smoothly past its outline so a soft edge moves with
      it.
    - **The background** (`bg`): the photo with the subject taken out (everything the matte touches, grown 2 px),
      its depth carried in under the subject from round it. What's behind the subject is filled **before** the
      layers move — only as far in from the outline as a move uncovers (`reach`, `ensure_behind`), only from the
      real background — and marked (a fourth channel) so it counts as made up.

    Each layer is moved by its own depth and the subject laid over the background with its matte: a strand of hair
    is half hair and half whatever is behind it *now*. Nothing of the subject is left on the background and nothing
    of the background goes with her — the traces the depth edges alone left."""
    bg: Scene
    fg: Scene
    subject: np.ndarray             # bool: where the background is hidden (and taken out)
    original: np.ndarray            # the photo
    pivot: float
    deep: bool
    filled_to: int = 0              # how far in from the outline the background behind the subject is filled
    plain: Scene | None = None      # the photo as one layer — for a turn alone, where nothing parts (exact)
    lo: np.ndarray | None = None    # the photo's own darkest and brightest, per channel (a composite stays in them)
    hi: np.ndarray | None = None

    @property
    def f(self) -> float:
        return self.bg.f

    @staticmethod
    def of(rgb: np.ndarray, z_small: np.ndarray, f_full: float, full_long: int, pivot: float,
           alpha: np.ndarray) -> "Layered":
        import retouch
        import matte
        from PIL import Image
        h, w = rgb.shape[:2]
        if alpha.shape != (h, w):
            alpha = np.asarray(Image.fromarray(alpha.astype(np.float32), "F").resize((w, h), Image.BILINEAR))
        alpha = np.clip(alpha.astype(np.float32), 0.0, 1.0)
        deep = rgb.dtype != np.uint8
        top = 65535.0 if deep else 255.0
        zh, zw = z_small.shape
        a_small = np.asarray(Image.fromarray(alpha, "F").resize((zw, zh), Image.BOX), dtype=np.float32)
        inside = ~retouch._grow(~(a_small > 0.9), 1)
        outside = ~retouch._grow(~(a_small < 0.05), 1)
        lz = np.log(np.maximum(z_small, 1e-3)).astype(np.float32)[..., None]
        zb_s = np.exp(retouch._membrane(lz, ~outside)[..., 0]) if outside.any() else z_small
        zf_s = np.exp(retouch._membrane(lz, ~inside)[..., 0]) if inside.any() else z_small
        zf_s = np.minimum(zf_s, zb_s / 1.02)            # the subject stands in front of what's behind it
        cell = max(h, w) / max(zh, zw)
        f = f_full * max(h, w) / full_long
        zb = upsample(zb_s.astype(np.float32), h, w)
        zf = _sized_f(zf_s.astype(np.float32), w, h, _bilin())
        F = matte.foreground(rgb, alpha, top)
        fg_img = np.concatenate([F * alpha[..., None], alpha[..., None]], -1).astype(np.float32)
        # taken out of the background: everything the matte touches, and the subject's blur past it (out of focus,
        # a leg's haze reaches past where the matte ends — left there, it stayed behind as a ghost outline)
        g = max(3, int(round(BG_CLEAR * cell)))
        subject = _max_along(_max_along((alpha > 0.005).astype(np.float32), g, 0), g, 1) > 0
        bg_img = np.zeros((h, w, 4), np.float32)
        bg_img[..., :3] = np.where(subject[..., None], 0.0, rgb.astype(np.float32))
        bg = Scene(bg_img, zb, f, pivot, cell, valid=~subject)
        fg = Scene(fg_img, zf, f, pivot, cell)
        plain = Scene.of(rgb, z_small, f_full, full_long, pivot)
        flat = rgb.reshape(-1, rgb.shape[-1]).astype(np.float32)
        return Layered(bg, fg, subject, rgb, pivot, deep, plain=plain, lo=flat.min(0), hi=flat.max(0))

    def reach(self, view: View) -> int:
        """How far in from the subject's outline a move can uncover (px): each pixel's line of sight followed to the
        subject's nearest and to the background's farthest distance, the two taken back into the photo — the most
        they differ by, and a margin."""
        h, w = self.subject.shape
        if not self.subject.any() or not view.moved:
            return 0
        f, pivot = self.f, self.pivot
        near = float(np.percentile(self.fg.z[self.fg.rgb[..., 3] > 0.5], 5)) if (self.fg.rgb[..., 3] > 0.5).any() \
            else pivot
        far = float(np.percentile(self.bg.z[self.subject], 95))
        R, c, (sx, sy) = _camera(view, pivot, f, w)
        gx = ((np.linspace(0, w - 1, 33) - ((w - 1) / 2 + sx)) / f)[None, :]
        gy = ((np.linspace(0, h - 1, 33) - ((h - 1) / 2 + sy)) / f)[:, None]
        dx = R[0, 0] * gx + R[1, 0] * gy + R[2, 0]
        dy = R[0, 1] * gx + R[1, 1] * gy + R[2, 1]
        dz = R[0, 2] * gx + R[1, 2] * gy + R[2, 2]

        def at(Z: float):
            s = (Z - c[2]) / np.where(dz > 1e-6, dz, 1e-6)
            return f * (c[0] + dx * s) / Z, f * (c[1] + dy * s) / Z
        un, vn = at(near)
        uf, vf = at(far)
        return int(np.ceil(np.hypot(un - uf, vn - vf).max())) + 8 + int(2 * self.bg.cell)

    def ensure_behind(self, reach: int, progress: Callable[[float], None] | None = None,
                      cancelled: Callable[[], bool] | None = None) -> None:
        """The background behind the subject filled `reach` px in from its outline (more only when a bigger move
        needs it — kept between moves), a tile at a time, only from the real background."""
        import inpaint
        if reach <= self.filled_to:
            return
        h, w = self.subject.shape
        valid = self.bg.valid
        band = self.subject & (_max_along(_max_along((~self.subject).astype(np.float32), reach, 0), reach, 1) > 0)
        todo = band & ~valid
        if todo.any():
            scale = 257.0 if self.deep else 1.0
            work = self.bg.rgb[..., :3] / scale
            if _lama_ok():
                # LaMa (lama.py): learned, it carries a sea's bands, a horizon, a wall's line through the strip —
                # patches copied there left seams, a halo round the feet and a faint outline
                import lama
                try:
                    valid |= lama.fill(work, todo, ~valid & ~todo, progress, cancelled)
                finally:
                    lama.release()
                got = None
            else:
                # one fill of the whole strip, at full size: worked coarse to fine as one (tiles disagreed at seams)
                got = inpaint.filled_region(work, todo, progress, cancelled, ~valid & ~todo, as_float=True,
                                            reach=0.5, whole=True)
            if got is not None:
                y0, x0, patch = got
                ph, pw = patch.shape[:2]
                keep = todo[y0:y0 + ph, x0:x0 + pw]
                region = work[y0:y0 + ph, x0:x0 + pw]
                # the fill's light brought to the real background beside it, so no seam shows where they meet
                lifted = _matched(region, patch, keep, (~valid)[y0:y0 + ph, x0:x0 + pw], False,
                                  max(3, round(max(h, w) / 120)))
                region[keep] = lifted[keep]
                valid |= todo
            self.bg.rgb[..., :3] = work * scale
            self.bg.rgb[..., 3] = np.where(todo & valid, 1.0, self.bg.rgb[..., 3])
            self.bg.valid = valid
            if cancelled is not None and cancelled():
                return                                   # stopped part-way: what's filled stays, the rest next time
        self.filled_to = reach


@dataclass
class Rendered:
    rgb: np.ndarray                 # the new view; holes black
    hole: np.ndarray                # bool: never seen from the photo (grown onto the background beside it)
    share: float                    # how much of the picture is hole (before growing)
    z: np.ndarray | None = None     # distance from the new camera; inf in the holes
    behind: np.ndarray | None = None  # each pixel's farthest distance nearby — what an uncovered hole there shows
    box: tuple[int, int, int, int] | None = None   # what's kept (x0, y0, x1, y1) when the edges are cropped
    cell: float = 1.0               # the scene's: photo pixels per depth-map pixel
    layered: "Layered | None" = None  # rendered in layers: `rgb` is the background, `fg` / `fga` the subject
    view: View | None = None
    fg: np.ndarray | None = None    # the subject, moved: its colours times its matte
    fga: np.ndarray | None = None   # … and its matte
    crop: bool = True
    hidden: np.ndarray | None = None  # holes no one sees (behind an opaque subject): never filled, never copied from

    def shown(self, holes: bool = True, picture: np.ndarray | None = None) -> np.ndarray:
        """The view (or `picture`, its filled version) for the window: holes as a checkerboard, and what the crop
        leaves out dimmed."""
        if self.fg is not None and picture is None:
            return self._composite(holes)
        out = (self.rgb if picture is None else picture).copy()
        if self.layered is not None and self.layered.deep and out.dtype != np.uint8:
            out = np.clip(out / 257.0, 0, 255).astype(np.uint8)
        h, w = self.hole.shape
        if holes and picture is None:
            yy, xx = np.mgrid[0:h, 0:w]
            check = np.where(((yy // 8 + xx // 8) % 2)[..., None] == 0, 72, 104).astype(np.uint8)
            out[self.hole] = np.broadcast_to(check, out.shape)[self.hole]
        if self.box is not None and self.box != (0, 0, w, h):
            x0, y0, x1, y1 = self.box
            keep = np.zeros((h, w), bool)
            keep[y0:y1, x0:x1] = True
            out[~keep] = (out[~keep] * 0.3).astype(out.dtype)
        return out

    def _composite(self, holes: bool) -> np.ndarray:
        base = self.rgb.astype(np.float32)
        h, w = self.hole.shape
        if holes:
            yy, xx = np.mgrid[0:h, 0:w]
            check = np.where(((yy // 8 + xx // 8) % 2) == 0, 72.0, 104.0).astype(np.float32)
            if self.layered is not None and self.layered.deep:
                check = check * 257.0
            base[self.hole] = check[self.hole][:, None]
        out = self.fg + (1.0 - self.fga)[..., None] * base
        if self.layered is not None and self.layered.deep:
            out = out / 257.0
        plain = Rendered(np.clip(out + 0.5, 0, 255).astype(np.uint8), self.hole, self.share, box=self.box)
        return plain.shown(False)

    def cropped(self, picture: np.ndarray) -> np.ndarray:
        if self.box is None:
            return picture
        x0, y0, x1, y1 = self.box
        return np.ascontiguousarray(picture[y0:y1, x0:x1])


def _bilinear_at(img: np.ndarray, z: np.ndarray, u: np.ndarray, v: np.ndarray, want: np.ndarray) -> np.ndarray:
    """`_bilinear`, but only from the four pixels at the distance wanted (within `AGREE`): a pixel at a person's
    edge doesn't take in the wall behind her, nor the wall her hair — that mixing was the fringes. None of the
    four agreeing (it happens only at the thinnest edges): the nearest pixel."""
    h, w = img.shape[:2]
    u = np.clip(u, 0, w - 1.001)
    v = np.clip(v, 0, h - 1.001)
    x0 = u.astype(np.intp)
    y0 = v.astype(np.intp)
    fx, fy = (u - x0).astype(np.float32), (v - y0).astype(np.float32)
    f = img.astype(np.float32) if img.dtype != np.float32 else img
    acc = 0.0
    wsum = np.zeros(len(u), np.float32)
    for yy, xx, wt in ((y0, x0, (1 - fx) * (1 - fy)), (y0, x0 + 1, fx * (1 - fy)), (y0 + 1, x0, (1 - fx) * fy),
                       (y0 + 1, x0 + 1, fx * fy)):
        ok = np.abs(z[yy, xx] - want) <= AGREE * want
        wt = np.where(ok, wt, 0.0).astype(np.float32)
        acc = acc + f[yy, xx] * (wt[:, None] if f.ndim == 3 else wt)
        wsum += wt
    nearest = f[np.rint(v).astype(np.intp), np.rint(u).astype(np.intp)]
    got = wsum > 1e-4
    s = np.maximum(wsum, 1e-4)
    return np.where(got[:, None] if f.ndim == 3 else got, acc / (s[:, None] if f.ndim == 3 else s), nearest)


def _bilinear(img: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    h, w = img.shape[:2]
    u = np.clip(u, 0, w - 1.001)
    v = np.clip(v, 0, h - 1.001)
    x0 = u.astype(np.intp)
    y0 = v.astype(np.intp)
    fx, fy = (u - x0).astype(np.float32), (v - y0).astype(np.float32)
    if img.ndim == 3:
        fx, fy = fx[:, None], fy[:, None]
    f = img.astype(np.float32) if img.dtype != np.float32 else img
    top = f[y0, x0] * (1 - fx) + f[y0, x0 + 1] * fx
    bot = f[y0 + 1, x0] * (1 - fx) + f[y0 + 1, x0 + 1] * fx
    return top * (1 - fy) + bot * fy


def _max_along(a: np.ndarray, r: int, axis: int) -> np.ndarray:
    """The largest value within r pixels along one axis (a sparse table: log r passes)."""
    n = a.shape[axis]
    L = 2 * r + 1
    pad = [(0, 0)] * a.ndim
    pad[axis] = (r, r + L)
    m = np.pad(a, pad)
    span = 1
    while span * 2 <= L:
        sh = [slice(None)] * a.ndim
        sh[axis] = slice(span, None)
        tail = [(0, 0)] * a.ndim
        tail[axis] = (0, span)
        m = np.maximum(m, np.pad(m[tuple(sh)], tail))
        span *= 2
    lo = [slice(None)] * a.ndim
    hi = [slice(None)] * a.ndim
    lo[axis] = slice(0, n)
    hi[axis] = slice(L - span, L - span + n)
    return np.maximum(m[tuple(lo)], m[tuple(hi)])


def _farthest(z: np.ndarray, r: int) -> np.ndarray:
    """Each pixel's largest finite distance within r px — exactly, at full size (worked on a coarse grid it made
    the holes' edges, and so the fills, come out in squares). A wide hole, deeper than r from anything seen,
    takes its value from a coarse pass that reaches across it."""
    zf = np.where(np.isfinite(z), z, 0.0).astype(np.float32)
    m = _max_along(_max_along(zf, r, 0), r, 1)
    if not (m > 0).all() and (m > 0).any():
        h, w = z.shape
        k = max(1, r // 2)
        ph, pw = -(-h // k) * k, -(-w // k) * k
        c = np.pad(zf, ((0, ph - h), (0, pw - w))).reshape(ph // k, k, pw // k, k).max(axis=(1, 3))

        def grown(a: np.ndarray) -> np.ndarray:
            q = np.pad(a, 1, mode="edge")
            return np.maximum.reduce([q[1 + dy:q.shape[0] - 1 + dy, 1 + dx:q.shape[1] - 1 + dx]
                                      for dy in (-1, 0, 1) for dx in (-1, 0, 1)])
        for _ in range(4 * max(c.shape)):
            if c.all():
                break
            c = np.where(c > 0, c, grown(c))
        m = np.where(m > 0, m, np.repeat(np.repeat(c, k, 0), k, 1)[:h, :w])
    return m


def crop_box(outside: np.ndarray, aspect: float) -> tuple[int, int, int, int]:
    """The largest box of the picture's own shape (`aspect` = w / h) holding nothing `outside`, nearest the middle.
    Worked on a grid of at most 256 cells a side (a cell counts as outside if any of its pixels is)."""
    h, w = outside.shape
    if not outside.any():
        return 0, 0, w, h
    k = max(1, -(-max(h, w) // 256))
    ph, pw = -(-h // k) * k, -(-w // k) * k
    o = np.pad(outside, ((0, ph - h), (0, pw - w)), constant_values=True)
    o = o.reshape(ph // k, k, pw // k, k).any(axis=(1, 3))
    H, W = o.shape
    I = np.zeros((H + 1, W + 1), np.int64)
    I[1:, 1:] = o.astype(np.int64).cumsum(0).cumsum(1)

    def at(rh: int, rw: int):
        if rh < 1 or rw < 1 or rh > H or rw > W:
            return None
        s = I[rh:, rw:] - I[:-rh, rw:] - I[rh:, :-rw] + I[:-rh, :-rw]
        ys, xs = np.nonzero(s == 0)
        if not len(ys):
            return None
        i = int(np.argmin((ys - (H - rh) / 2) ** 2 + (xs - (W - rw) / 2) ** 2))
        return int(ys[i]), int(xs[i])

    lo, hi, best = 0.0, 1.0, None
    for _ in range(16):
        m = (lo + hi) / 2
        rw = int(m * w / k)
        rh = int(rw * k / aspect / k)
        got = at(rh, rw)
        if got is None:
            hi = m
        else:
            lo, best = m, (got, rh, rw)
    if best is None:
        return 0, 0, w, h
    (cy, cx), rh, rw = best
    x0, y0 = cx * k, cy * k
    bw = min(rw * k, w - x0)
    bh = min(int(round(bw / aspect)), rh * k, h - y0)
    bw = min(bw, int(round(bh * aspect)))
    return x0, y0, x0 + bw, y0 + bh


def render(scene: "Scene | Layered", view: View, grow: int | None = None, crop: bool = True) -> Rendered:
    """The photo seen from `view`: the new view, its holes and how much of it they are (before growing). The
    holes are grown by `grow` px (default 2 per 1000 px) — but only over the background beside them, where the
    photo's own edge blur left a halo of whatever stood in front; never into the nearer thing's outline.

    `crop`: what the new camera sees beyond the photo's edges (the wedges a tilt opens, the strip a step opens) is
    cropped off rather than made up — `box` is the largest box of the photo's shape without it, and only the holes
    inside it count and are filled. A `Layered` scene is drawn a layer at a time (`_render_layered`)."""
    if isinstance(scene, Layered):
        return _render_layered(scene, view, grow, crop)
    img, z, f = scene.rgb, scene.z, scene.f
    h, w = z.shape
    cx, cy = (w - 1) / 2.0, (h - 1) / 2.0
    if not view.moved:
        return Rendered(img.copy(), np.zeros((h, w), bool), 0.0, box=(0, 0, w, h))
    R, c, (sx, sy) = _camera(view, scene.pivot, f, w)
    tcx, tcy = cx + sx, cy + sy                     # the new picture's centre
    R32 = R.astype(np.float32)
    # every pixel a point …
    xs = ((np.arange(w, dtype=np.float32) - cx) / f)[None, :]
    ys = ((np.arange(h, dtype=np.float32) - cy) / f)[:, None]
    X = (xs * z - c[0]).ravel()
    Y = (ys * z - c[1]).ravel()
    Z = (z - c[2]).ravel()
    xc = R32[0, 0] * X + R32[0, 1] * Y + R32[0, 2] * Z
    yc = R32[1, 0] * X + R32[1, 1] * Y + R32[1, 2] * Z
    zc = R32[2, 0] * X + R32[2, 1] * Y + R32[2, 2] * Z
    del X, Y, Z
    ok = zc > 0.05
    if scene.valid is not None:
        ok &= scene.valid.ravel()
        z = np.where(scene.valid, z, -1.0).astype(np.float32)       # a look back at a taken-out pixel never agrees
    zc = np.where(ok, zc, np.inf).astype(np.float32)
    u = f * xc / np.where(ok, zc, 1) + tcx
    v = f * yc / np.where(ok, zc, 1) + tcy
    del xc, yc
    # … kept where it's nearest. Each point covers the patch out to its right and lower neighbours when they're
    # on the same surface (as a mesh would: a floor the camera comes down towards is magnified, not cracked), up
    # to `SPAN` px; at a depth edge it covers only the 2 × 2 pixels round where it lands — the cut.
    zbuf = np.full(h * w, np.inf, dtype=np.float32)
    u, v, zc, ok = u.reshape(h, w), v.reshape(h, w), zc.reshape(h, w), ok.reshape(h, w)
    lo_u, hi_u, lo_v, hi_v = u.copy(), u.copy(), v.copy(), v.copy()
    for sl_a, sl_b in (((slice(None), slice(0, -1)), (slice(None), slice(1, None))),
                       ((slice(0, -1), slice(None)), (slice(1, None), slice(None))),
                       ((slice(0, -1), slice(0, -1)), (slice(1, None), slice(1, None)))):
        za, zb = z[sl_a], z[sl_b]
        same = ok[sl_a] & ok[sl_b] & (np.maximum(za, zb) <= np.minimum(za, zb) * EDGE)
        ub, vb = u[sl_b], v[sl_b]
        lo_u[sl_a] = np.where(same, np.minimum(lo_u[sl_a], ub), lo_u[sl_a])
        hi_u[sl_a] = np.where(same, np.maximum(hi_u[sl_a], ub), hi_u[sl_a])
        lo_v[sl_a] = np.where(same, np.minimum(lo_v[sl_a], vb), lo_v[sl_a])
        hi_v[sl_a] = np.where(same, np.maximum(hi_v[sl_a], vb), hi_v[sl_a])
    u0 = np.floor(np.where(ok, lo_u, 0)).astype(np.intp).ravel()
    v0 = np.floor(np.where(ok, lo_v, 0)).astype(np.intp).ravel()
    nx = np.clip(np.floor(np.where(ok, hi_u, 0)).astype(np.intp).ravel() - u0 + 1, 2, SPAN)
    ny = np.clip(np.floor(np.where(ok, hi_v, 0)).astype(np.intp).ravel() - v0 + 1, 2, SPAN)
    del lo_u, hi_u, lo_v, hi_v
    okf, zcf = ok.ravel(), zc.ravel()
    for dy in range(SPAN):
        rows = okf & (ny > dy)
        if not rows.any():
            break
        for dx in range(SPAN):
            sel = rows & (nx > dx)
            if not sel.any():
                break
            uu, vv = u0[sel] + dx, v0[sel] + dy
            inside = (uu >= 0) & (uu < w) & (vv >= 0) & (vv < h)
            np.minimum.at(zbuf, vv[inside] * w + uu[inside], zcf[sel][inside])
    del u, v, u0, v0, ok, zc, okf, zcf, nx, ny
    zbuf = zbuf.reshape(h, w)
    seen = np.isfinite(zbuf)
    # each pixel looks back into the photo
    ty, tx = np.nonzero(seen)
    zt = zbuf[ty, tx]
    pxn = (tx.astype(np.float32) - tcx) / f * zt
    pyn = (ty.astype(np.float32) - tcy) / f * zt
    wx = R32[0, 0] * pxn + R32[1, 0] * pyn + R32[2, 0] * zt + c[0]
    wy = R32[0, 1] * pxn + R32[1, 1] * pyn + R32[2, 1] * zt + c[1]
    wz = R32[0, 2] * pxn + R32[1, 2] * pyn + R32[2, 2] * zt + c[2]
    us = f * wx / wz + cx
    vs = f * wy / wz + cy
    within = (us >= -0.5) & (us <= w - 0.5) & (vs >= -0.5) & (vs <= h - 0.5) & (wz > 0)
    zi = z[np.clip(np.rint(vs), 0, h - 1).astype(np.intp), np.clip(np.rint(us), 0, w - 1).astype(np.intp)]
    agree = within & (np.abs(zi - wz) <= AGREE * wz)
    # A second look where it didn't agree: a point covering 2 × 2 spreads a person a pixel onto the wall, and
    # the wall pixel under it then looked back at the wrong distance and became a hole — a ring of holes round
    # every outline, even for a turn alone (which uncovers nothing). Looked at again at the distance the photo
    # shows there, a pixel that sees that surface takes it; one that truly was hidden still doesn't agree.
    for _ in range(2):
        again = np.nonzero(within & ~agree)[0]
        if not len(again):
            break
        P = np.stack([(us[again] - cx) / f * zi[again], (vs[again] - cy) / f * zi[again], zi[again]]) - c[:, None]
        z2 = (R[2] @ P).astype(np.float32)
        ok2 = z2 > 0.05
        again, z2 = again[ok2], z2[ok2]
        px2 = (tx[again].astype(np.float32) - tcx) / f * z2
        py2 = (ty[again].astype(np.float32) - tcy) / f * z2
        wx2 = R32[0, 0] * px2 + R32[1, 0] * py2 + R32[2, 0] * z2 + c[0]
        wy2 = R32[0, 1] * px2 + R32[1, 1] * py2 + R32[2, 1] * z2 + c[1]
        wz2 = R32[0, 2] * px2 + R32[1, 2] * py2 + R32[2, 2] * z2 + c[2]
        u2, v2 = f * wx2 / wz2 + cx, f * wy2 / wz2 + cy
        in2 = (u2 >= -0.5) & (u2 <= w - 0.5) & (v2 >= -0.5) & (v2 <= h - 0.5) & (wz2 > 0)
        zi2 = z[np.clip(np.rint(v2), 0, h - 1).astype(np.intp), np.clip(np.rint(u2), 0, w - 1).astype(np.intp)]
        us[again], vs[again], wz[again], zi[again] = u2, v2, wz2, zi2
        within[again] = in2
        agree[again] = in2 & (np.abs(zi2 - wz2) <= AGREE * wz2)
        zbuf[ty[again], tx[again]] = z2
    good = np.zeros((h, w), bool)
    good[ty[agree], tx[agree]] = True
    out = np.zeros(img.shape, dtype=np.float32)
    out[ty[agree], tx[agree]] = _bilinear_at(img, z, us[agree], vs[agree], wz[agree])
    if scene.clean is not None and scene.changed is not None:
        # where a person moves against what's behind her (the two sides' shifts differ by over half a pixel
        # nearby), her edge pixels take their separated colours — never for a turn alone, where nothing parts
        sel = np.nonzero(agree)[0]
        rad = max(2, int(round(2 * scene.cell)))
        big = 1.0e4
        apart = np.zeros((h, w), bool)
        # the parallax alone: each pixel's shift less what it would be if everything stood at the subject's distance
        # (a turn's own smooth stretch is then nothing)
        gx = (tx[sel].astype(np.float64) - tcx) / f
        gy = (ty[sel].astype(np.float64) - tcy) / f
        dxr = R[0, 0] * gx + R[1, 0] * gy + R[2, 0]
        dyr = R[0, 1] * gx + R[1, 1] * gy + R[2, 1]
        dzr = R[0, 2] * gx + R[1, 2] * gy + R[2, 2]
        sr = (scene.pivot - c[2]) / np.where(dzr > 1e-6, dzr, 1e-6)
        u0 = f * (c[0] + dxr * sr) / scene.pivot + cx
        v0 = f * (c[1] + dyr * sr) / scene.pivot + cy
        for comp in ((us[sel] - u0).astype(np.float32), (vs[sel] - v0).astype(np.float32)):
            hi = np.zeros((h, w), np.float32)
            lo = np.zeros((h, w), np.float32)
            hi[ty[sel], tx[sel]] = big + comp
            lo[ty[sel], tx[sel]] = big - comp
            spread = _max_along(_max_along(hi, rad, 0), rad, 1) + _max_along(_max_along(lo, rad, 0), rad, 1) - 2 * big
            apart |= spread > 0.5
        src_y = np.clip(np.rint(vs[sel]), 0, h - 1).astype(np.intp)
        src_x = np.clip(np.rint(us[sel]), 0, w - 1).astype(np.intp)
        use = apart[ty[sel], tx[sel]] & scene.changed[src_y, src_x]
        if use.any():
            k = sel[use]
            out[ty[k], tx[k]] = _bilinear_at(scene.clean, z, us[k], vs[k], wz[k])
    del ty, tx, zt, pxn, pyn, wx, wy, wz, us, vs, within, zi, agree
    hole = ~good
    # cracks one pixel wide in a smooth surface aren't holes: closed from either side
    for a, b in (((slice(None), slice(0, -2)), (slice(None), slice(2, None))),
                 ((slice(0, -2), slice(None)), (slice(2, None), slice(None)))):
        mid = (slice(None), slice(1, -1)) if a[0] == slice(None) else (slice(1, -1), slice(None))
        za, zb = np.where(good[a], zbuf[a], np.inf), np.where(good[b], zbuf[b], np.inf)
        crack = hole[mid] & good[a] & good[b] & (np.maximum(za, zb) <= np.minimum(za, zb) * EDGE)
        if crack.any():
            out[mid][crack] = (out[a][crack] + out[b][crack]) / 2
            hole[mid][crack] = False
            good[mid][crack] = True
    box = (0, 0, w, h)
    if crop:
        box = crop_box(_beyond(R, c, (tcx, tcy), f, scene.pivot, w, h), w / h)
    x0, y0, x1, y1 = box
    inbox = np.zeros((h, w), bool)
    inbox[y0:y1, x0:x1] = True
    share = float(hole[inbox].mean()) if inbox.any() else 1.0
    zr = np.where(hole, np.inf, zbuf).astype(np.float32)
    behind = _farthest(zr, max(4, round(max(h, w) / 60)))
    # grown by the photo's own edge blur — a depth-map pixel and a half: the original's background beside a person
    # holds her blurred edge, and left in place it stays behind as a pale or dark outline
    g = grow if grow is not None else max(2, round(HALO * scene.cell))
    if g > 0 and hole.any():
        import retouch
        ring = retouch._grow(hole, g) & ~hole
        hole = hole | (ring & (zr >= behind / EDGE ** 3))
        zr[hole] = np.inf
    out[hole] = 0
    if img.dtype == np.uint8:
        out = np.clip(out + 0.5, 0, 255).astype(np.uint8)
    return Rendered(out, hole & inbox, share, zr, behind, box, scene.cell)


def _render_layered(L: Layered, view: View, grow: int | None, crop: bool) -> Rendered:
    h, w = L.subject.shape
    if not view.moved:
        return Rendered(L.original.copy(), np.zeros((h, w), bool), 0.0, box=(0, 0, w, h), cell=L.bg.cell)
    if abs(view.x) + abs(view.y) + abs(view.z) < 1e-6 and L.plain is not None:
        # a turn alone: nothing parts from anything, so the photo as one layer is exact and nothing is made up
        # (the layers' rebuilt soft edges measured 1.20 levels off the exact warp there, one layer 0.72)
        return render(L.plain, view, grow, crop)
    rb = render(L.bg, view, grow, crop)
    rf_ = render(L.fg, view, 0, False)
    fg = rf_.rgb.astype(np.float32)
    # the subject's own holes (a chin uncovering its neck): smooth from round them; past its outline it's clear
    if rf_.hole.any():
        a_near = _max_along(_max_along(np.where(rf_.hole, 0.0, fg[..., 3]), 4, 0), 4, 1) > 0.01
        mend = rf_.hole & a_near
        fg[rf_.hole & ~mend] = 0.0
        for m in _tiles(mend):
            _smooth_fill(fg, m, rf_.hole & ~m, 4)
    fg[..., 3] = np.clip(fg[..., 3], 0.0, 1.0)
    a = fg[..., 3]
    visible = rb.hole & (a < 0.995)
    x0, y0, x1, y1 = rb.box or (0, 0, w, h)
    flag = np.clip(rb.rgb[..., 3], 0.0, 1.0)
    made = (1.0 - a) * np.clip(flag + visible, 0.0, 1.0)
    share = float(made[y0:y1, x0:x1].mean()) if (y1 > y0 and x1 > x0) else 1.0
    return Rendered(rb.rgb[..., :3].copy(), visible, share, rb.z, rb.behind, rb.box, rb.cell, layered=L, view=view,
                    fg=fg[..., :3], fga=a, crop=crop, hidden=rb.hole & ~visible)


def _fill_layered(r: Rendered, pivot: float, progress, cancelled) -> np.ndarray:
    """The background filled behind the subject as far as this move uncovers, the layers drawn again, the
    background's own holes filled — and the subject laid over it with its matte."""
    L, view = r.layered, r.view
    L.ensure_behind(L.reach(view), (lambda p: progress(0.7 * p)) if progress else None, cancelled)
    rr = _render_layered(L, view, None, r.crop)
    top = 65535.0 if L.deep else 255.0
    bg = rr.rgb if L.deep else np.clip(rr.rgb + 0.5, 0, 255).astype(np.uint8)
    plain = Rendered(bg, rr.hole, rr.share, rr.z, rr.behind, rr.box, rr.cell, hidden=rr.hidden)
    filled = fill(plain, pivot, (lambda p: progress(0.7 + 0.3 * p)) if progress else None, cancelled)
    out = rr.fg + (1.0 - rr.fga)[..., None] * filled.astype(np.float32)
    if L.lo is not None:
        out = np.clip(out, L.lo, L.hi)             # never past the photo's own darkest and brightest
    r.box = rr.box
    if L.deep:
        return np.clip(out, 0, top).astype(np.float32)
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)


def _beyond(R: np.ndarray, c: np.ndarray, centre: tuple[float, float], f: float, pivot: float, w: int,
            h: int) -> np.ndarray:
    """Which pixels of the new picture look at something past the photo's edges — each pixel's line of sight
    followed to the nearest distance, the subject's and the farthest, and taken back into the photo: past the
    edges at any of them counts (exact for a turn alone; a step uncovers the far wall by more than the subject —
    checked at the subject's distance only, a strip above a lowered camera's subject was filled with her hair).
    Worked on a grid about 512 px across."""
    k = max(1, max(h, w) // 512)
    gx = ((np.arange(0, w, k, dtype=np.float64) + k / 2 - 0.5 - centre[0]) / f)[None, :]
    gy = ((np.arange(0, h, k, dtype=np.float64) + k / 2 - 0.5 - centre[1]) / f)[:, None]
    dx = R[0, 0] * gx + R[1, 0] * gy + R[2, 0]
    dy = R[0, 1] * gx + R[1, 1] * gy + R[2, 1]
    dz = R[0, 2] * gx + R[1, 2] * gy + R[2, 2]
    out = dz <= 1e-6
    for depth in (1.0, pivot, FAR):
        s = (depth - c[2]) / np.where(dz > 1e-6, dz, 1e-6)
        us = f * (c[0] + dx * s) / depth + (w - 1) / 2.0
        vs = f * (c[1] + dy * s) / depth + (h - 1) / 2.0
        out |= (s <= 0) | (us < -0.5) | (us > w - 0.5) | (vs < -0.5) | (vs > h - 0.5)
    return np.repeat(np.repeat(out, k, 0), k, 1)[:h, :w]


def fill(r: Rendered, pivot: float, progress: Callable[[float], None] | None = None,
         cancelled: Callable[[], bool] | None = None) -> np.ndarray:
    """The holes — and only the holes — filled from the picture itself (PatchMatch, inpaint.py). A hole is what
    was behind something, so it's filled from what's as far away as its surroundings' far side: a hole
    uncovered behind the subject never takes the subject's own texture (a cat's fur in the sky beside it).

    An 8-bit picture or a deep one (a 10/12-bit HDR photo's 16-bit values, as floats) — the fill works on it at
    0…255 and puts the result back at the picture's own depth, never rounded to 8 bits.

    Layers (`r.layered`): see `_fill_layered`. With LaMa there (`lama.py`), it fills every hole — told what's
    nearer than the hole's background and what the crop leaves out, so it never draws from them."""
    if r.layered is not None:
        return _fill_layered(r, pivot, progress, cancelled)
    import inpaint
    out = r.rgb.copy()
    if not r.hole.any():
        return out
    deep = out.dtype != np.uint8
    scale = 257.0 if deep else 1.0
    work = out.astype(np.float32) / scale
    if _lama_ok():
        import lama
        zr0 = r.z if r.z is not None else np.full(r.hole.shape, np.inf, np.float32)
        behind0 = r.behind if r.behind is not None else np.full(r.hole.shape, np.inf, np.float32)
        nearer0 = np.isfinite(zr0) & (zr0 < behind0 / BEHIND) & (behind0 >= pivot * 1.25)
        cut0 = np.zeros(r.hole.shape, bool)
        if r.box is not None:
            bx0, by0, bx1, by1 = r.box
            cut0[...] = True
            cut0[by0:by1, bx0:bx1] = False
        # slivers (a few px across — cracks along branches) are filled smoothly from round them; a window of LaMa
        # each cost 2–3 s and they gain nothing from it. LaMa for anything wider.
        import retouch
        w_thin = max(3, round(2 * r.cell))
        thick = retouch._grow(r.hole & ~retouch._grow(~r.hole, w_thin), w_thin) & r.hole
        thin = r.hole & ~thick
        # the background's own holes under an opaque subject are black and must never be read as background (LaMa
        # copied that black into a hole beside a cat's shoulder)
        unknown0 = (nearer0 | cut0 | (r.hidden if r.hidden is not None else False)) & ~r.hole
        try:
            if thick.any():
                lama.fill(work, thick, unknown0 | thin, progress, cancelled)
        finally:
            lama.release()
        for m in _tiles(thin):
            _smooth_fill(work, m, (thin & ~m) | unknown0, w_thin)
        known = ~r.hole
        if known.any():
            work[r.hole] = np.clip(work[r.hole], work[known].min(axis=0), work[known].max(axis=0))
        if deep:
            out[r.hole] = np.clip(work[r.hole] * scale, 0, 65535)
        else:
            out[r.hole] = np.clip(np.rint(work[r.hole]), 0, 255).astype(np.uint8)
        if not np.array_equal(out[~r.hole], r.rgb[~r.hole]):
            raise RuntimeError("the fill changed pixels outside the holes")
        return out
    split = pivot * 1.25                           # behind the subject, by this much, is "the background"
    behind = r.behind if r.behind is not None else np.full(r.hole.shape, np.inf, np.float32)
    far = r.hole & (behind >= split)
    near = r.hole & ~far
    zr = r.z if r.z is not None else np.full(r.hole.shape, np.inf, np.float32)
    # nearer things: nearer than the subject's far side, or than the background right beside them — a hand or a
    # soft outline is given a distance between the person and the wall, and taken for background it smeared skin
    # into the wall behind her
    nearer = np.isfinite(zr) & ((zr < split / EDGE ** 2) | (zr < behind / BEHIND))
    if r.hidden is not None:
        nearer = nearer | r.hidden                  # never copied from: black holes under an opaque subject
    if r.box is not None:                          # what the crop leaves out is never copied from either
        x0, y0, x1, y1 = r.box
        cut = np.ones(r.hole.shape, bool)
        cut[y0:y1, x0:x1] = False
        nearer = nearer | cut
    else:
        cut = None
    # never copied from a hole not yet filled; a background hole never from nearer things or their soft outline
    near_avoid = cut if r.hidden is None else (r.hidden if cut is None else cut | r.hidden)
    parts = [(m, a, o) for m, a, o in ((far, nearer | near, True), (near, near_avoid, False)) if m.any()]
    pending = r.hole.copy()
    # Filled a tile at a time: a hole running thinly right round a person spans the picture, and filled whole it was
    # worked at a fraction of its size (inpaint shrinks a hole to `HOLE_MAX` across) and came back in squares.
    # A wide hole gets texture — patches of the photo, a tile at a time — and a thin one (most of them: the sliver a
    # step uncovers beside an outline) a smooth fill from its background side only. Copied patches in a sliver
    # against a soft, out-of-focus background showed as seams and pale strips; a smooth fill is what's there.
    import retouch
    thin_w = max(3, round(2 * r.cell))
    plan = []
    for mask_all, avoid, outline in parts:
        core = mask_all & ~retouch._grow(~mask_all, thin_w)
        thick = retouch._grow(core, thin_w) & mask_all
        plan += [("patch", m, avoid, outline) for m in _tiles(thick)]
        plan += [("smooth" if THIN_SMOOTH else "patch", m, avoid, outline) for m in _tiles(mask_all & ~thick)]
    for i, (how, mask, avoid, outline) in enumerate(plan):
        if cancelled is not None and cancelled():
            break
        if progress is not None:
            progress(i / len(plan))
        if how == "smooth":
            _smooth_fill(work, mask, pending | (False if avoid is None else
                                                (retouch._grow(avoid, max(2, thin_w // 2)) if outline else avoid)),
                         thin_w)
            pending &= ~mask
            continue
        step = (lambda f, i=i: progress((i + f) / len(plan))) if progress is not None else None
        got = inpaint.filled_region(work, mask, step, cancelled, (pending & ~mask) | (avoid if avoid is not None
                                                                                    else False), as_float=True,
                                    reach=REACH)
        if got is None:
            continue
        y0, x0, patch = got
        ph, pw = patch.shape[:2]
        region = work[y0:y0 + ph, x0:x0 + pw]
        keep = mask[y0:y0 + ph, x0:x0 + pw]
        unknown = pending if avoid is None else pending | avoid
        lifted = _matched(region, patch, keep, unknown[y0:y0 + ph, x0:x0 + pw], outline,
                          max(3, round(max(out.shape[:2]) / 120)))
        region[keep] = lifted[keep]
        pending &= ~mask
    put = r.hole & ~pending
    known = ~r.hole                                # a fill's colour match never goes past the picture's own range
    if known.any():
        lo = work[known].min(axis=0)
        hi = work[known].max(axis=0)
        work[put] = np.clip(work[put], lo, hi)
    if deep:
        out[put] = np.clip(work[put] * scale, 0, 65535)
    else:
        out[put] = np.clip(np.rint(work[put]), 0, 255).astype(np.uint8)
    if not np.array_equal(out[~r.hole], r.rgb[~r.hole]):       # only the holes may change — checked, not assumed
        raise RuntimeError("the fill changed pixels outside the holes")
    return out


def _smooth_fill(work: np.ndarray, mask: np.ndarray, unknown: np.ndarray, reach: int) -> None:
    """`mask`'s pixels of `work` filled smoothly from what's round them that isn't `unknown` (holes, nearer things),
    in place — worked on the tile and a margin round it."""
    import retouch
    ys, xs = np.nonzero(mask)
    h, w = mask.shape
    m = 4 * reach + 16
    y0, y1 = max(0, ys.min() - m), min(h, ys.max() + m + 1)
    x0, x1 = max(0, xs.min() - m), min(w, xs.max() + m + 1)
    sub = work[y0:y1, x0:x1]
    a = sub if sub.ndim == 3 else sub[..., None]
    filled = retouch._membrane(a.astype(np.float32), (unknown | mask)[y0:y1, x0:x1])
    keep = mask[y0:y1, x0:x1]
    if sub.ndim == 3:
        sub[keep] = filled[keep]
    else:
        sub[keep] = filled[..., 0][keep]


def _lama_ok() -> bool:
    """LaMa is there to fill with (and wanted: `USE_LAMA`)."""
    if not USE_LAMA:
        return False
    try:
        import lama
        return lama.installed()
    except Exception:  # noqa: BLE001
        return False


def _tiles(mask: np.ndarray) -> list[np.ndarray]:
    """`mask` cut into the `TILE`-square pieces that hold any of it (each a full-size mask)."""
    h, w = mask.shape
    out = []
    for y in range(0, h, TILE):
        for x in range(0, w, TILE):
            part = mask[y:y + TILE, x:x + TILE]
            if part.any():
                m = np.zeros_like(mask)
                m[y:y + TILE, x:x + TILE] = part
                out.append(m)
    return out


def _sized_f(a: np.ndarray, w: int, h: int, how) -> np.ndarray:
    """A float picture (h, w[, c]) resized channel by channel."""
    from PIL import Image
    if a.ndim == 2:
        return np.asarray(Image.fromarray(a.astype(np.float32), "F").resize((w, h), how), dtype=np.float32)
    return np.stack([_sized_f(a[..., i], w, h, how) for i in range(a.shape[2])], -1)


def _matched(region: np.ndarray, patch: np.ndarray, hole: np.ndarray, unknown: np.ndarray, outline: bool,
             r: int) -> np.ndarray:
    """The fill's light and colour brought to what's right round each hole: the copied texture is kept, but
    its local average is moved to that of a smooth fill from the hole's own edge — read only from what isn't
    `unknown` (holes not filled yet, and the nearer things a background hole mustn't take after; with `outline`,
    their soft edge too) — so a patch copied from paler sky further off doesn't glow beside the subject.
    Floats in, floats out (0…255)."""
    import retouch
    from PIL import Image
    h, w = hole.shape
    unknown = hole | (retouch._grow(unknown, max(2, r // 3)) if outline else unknown)
    k = max(1, max(h, w) // 600)                     # it's smooth: worked small, brought back up
    base = region.astype(np.float32)
    if k > 1:
        sh, sw = max(2, h // k), max(2, w // k)
        small = _sized_f(base, sw, sh, Image.BOX)
        u = np.asarray(Image.fromarray(unknown.astype(np.uint8) * 255).resize((sw, sh), Image.BOX)) > 0
        smooth = _sized_f(retouch._membrane(small, u), w, h, Image.BILINEAR)
    else:
        smooth = retouch._membrane(base, unknown)
    f = patch.astype(np.float32)
    d = np.where(hole[..., None], smooth - f, 0.0).astype(np.float32)
    wt = hole.astype(np.float32)[..., None]
    corr = retouch._box_blur(d, r) / np.maximum(retouch._box_blur(wt, r), 1e-3)
    return f + corr


def gain_through(scene_z: np.ndarray, f_full: float, full_long: int, pivot: float, view: View,
                 box: tuple[float, float, float, float] | None = None):
    """The function `batch_crop.encode_like(gain=…)` wants: the HDR gain map seen from the same new camera and
    cut to the same `box` (fractions: x, y, width, height), its holes taken from the nearest kept values."""
    def through(g: np.ndarray) -> np.ndarray:
        import gainmap
        plane = np.asarray(g, dtype=np.float32)
        sc = Scene.of(plane, scene_z, f_full, full_long, pivot)
        r = render(sc, view, grow=0, crop=False)
        out = gainmap.filled(r.rgb, r.hole)
        return gainmap.cropped(out, box) if box is not None else out
    return through


def deep_picture(path: str) -> tuple[np.ndarray, str, int] | None:
    """A 10- or 12-bit HEIC's pixels at their own depth — (h, w, 3) float32 of its 16-bit values, its mode, its
    bits — or None for any other photo (it's reframed from the 8-bit picture)."""
    import batch_crop
    bits = batch_crop.deep_bits(path)
    if not bits:
        return None
    import pillow_heif
    hf = pillow_heif.open_heif(path, convert_hdr_to_8bit=False)
    if hf.mode != "RGB;16":
        return None
    return np.asarray(hf).astype(np.float32), hf.mode, bits
