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
SAVE_MOST = 24_000_000            # pixels: a bigger photo is reframed (and saved) at this size
BEHIND = 1.15                     # a pixel this much nearer than the background beside it isn't background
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


def upsample(z: np.ndarray, h: int, w: int) -> np.ndarray:
    """`z` brought to (h, w): smooth where the depth is smooth, but at an edge each pixel takes the nearer or
    the farther side — whichever the smooth value is closer to — never a distance between the two, which
    would float a point in mid-air between a person and the wall behind."""
    from PIL import Image
    zh, zw = z.shape
    if (zh, zw) == (h, w):
        return z.astype(np.float32)
    smooth = np.asarray(Image.fromarray(z.astype(np.float32), "F").resize((w, h), Image.BILINEAR), dtype=np.float32)
    p = np.pad(z, 1, mode="edge")
    stack = np.stack([p[1 + dy:1 + dy + zh, 1 + dx:1 + dx + zw] for dy in (-1, 0, 1) for dx in (-1, 0, 1)])
    near, far = stack.min(0), stack.max(0)
    ys = np.minimum((np.arange(h) + 0.5) * zh / h, zh - 1).astype(np.intp)
    xs = np.minimum((np.arange(w) + 0.5) * zw / w, zw - 1).astype(np.intp)
    near, far = near[ys][:, xs], far[ys][:, xs]
    edge = far > near * EDGE
    snapped = np.where(smooth - near < far - smooth, near, far)
    return np.where(edge, snapped, smooth).astype(np.float32)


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


@dataclass
class Scene:
    """A photo lifted into 3D at one size: its pixels, distances and focal length."""
    rgb: np.ndarray                 # (h, w, 3) uint8, or (h, w) float for a gain map
    z: np.ndarray                   # (h, w) float32 distances
    f: float                        # focal length, pixels
    pivot: float

    @staticmethod
    def of(rgb: np.ndarray, z_small: np.ndarray, f_full: float, full_long: int, pivot: float) -> "Scene":
        h, w = rgb.shape[:2]
        return Scene(rgb, upsample(z_small, h, w), f_full * max(h, w) / full_long, pivot)


@dataclass
class Rendered:
    rgb: np.ndarray                 # the new view; holes black
    hole: np.ndarray                # bool: never seen from the photo (grown onto the background beside it)
    share: float                    # how much of the picture is hole (before growing)
    z: np.ndarray | None = None     # distance from the new camera; inf in the holes
    behind: np.ndarray | None = None  # each pixel's farthest distance nearby — what an uncovered hole there shows
    box: tuple[int, int, int, int] | None = None   # what's kept (x0, y0, x1, y1) when the edges are cropped

    def shown(self, holes: bool = True, picture: np.ndarray | None = None) -> np.ndarray:
        """The view (or `picture`, its filled version) for the window: holes as a checkerboard, and what the crop
        leaves out dimmed."""
        out = (self.rgb if picture is None else picture).copy()
        h, w = self.hole.shape
        if holes:
            yy, xx = np.mgrid[0:h, 0:w]
            check = np.where(((yy // 8 + xx // 8) % 2)[..., None] == 0, 72, 104).astype(np.uint8)
            out[self.hole] = np.broadcast_to(check, out.shape)[self.hole]
        if self.box is not None and self.box != (0, 0, w, h):
            x0, y0, x1, y1 = self.box
            keep = np.zeros((h, w), bool)
            keep[y0:y1, x0:x1] = True
            out[~keep] = (out[~keep] * 0.3).astype(out.dtype)
        return out

    def cropped(self, picture: np.ndarray) -> np.ndarray:
        if self.box is None:
            return picture
        x0, y0, x1, y1 = self.box
        return np.ascontiguousarray(picture[y0:y1, x0:x1])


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


def _farthest(z: np.ndarray, r: int) -> np.ndarray:
    """Each pixel's largest finite distance within about `r` px (worked on a grid r/6 coarse, so it costs the
    same for any r)."""
    h, w = z.shape
    k = max(1, r // 6)
    zf = np.where(np.isfinite(z), z, 0.0).astype(np.float32)
    ph, pw = -(-h // k) * k, -(-w // k) * k
    p = np.pad(zf, ((0, ph - h), (0, pw - w)))
    m = p.reshape(ph // k, k, pw // k, k).max(axis=(1, 3))
    def grown(m: np.ndarray) -> np.ndarray:
        q = np.pad(m, 1, mode="edge")
        return np.maximum.reduce([q[1 + dy:q.shape[0] - 1 + dy, 1 + dx:q.shape[1] - 1 + dx]
                                  for dy in (-1, 0, 1) for dx in (-1, 0, 1)])
    for _ in range(max(1, round(r / k))):
        m = grown(m)
    for _ in range(4 * max(m.shape)):              # a wide hole (a strip at the edge): reached from its sides
        if m.all() or not m.any():
            break
        m = np.where(m > 0, m, grown(m))
    return np.repeat(np.repeat(m, k, 0), k, 1)[:h, :w]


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


def render(scene: Scene, view: View, grow: int | None = None, crop: bool = True) -> Rendered:
    """The photo seen from `view`: the new view, its holes and how much of it they are (before growing). The
    holes are grown by `grow` px (default 2 per 1000 px) — but only over the background beside them, where the
    photo's own edge blur left a halo of whatever stood in front; never into the nearer thing's outline.

    `crop`: what the new camera sees beyond the photo's edges (the wedges a tilt opens, the strip a step opens) is
    cropped off rather than made up — `box` is the largest box of the photo's shape without it, and only the holes
    inside it count and are filled."""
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
    good = np.zeros((h, w), bool)
    good[ty[agree], tx[agree]] = True
    out = np.zeros(img.shape, dtype=np.float32)
    out[ty[agree], tx[agree]] = _bilinear(img, us[agree], vs[agree])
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
    g = grow if grow is not None else max(2, round(max(h, w) / 500))
    if g > 0 and hole.any():
        import retouch
        ring = retouch._grow(hole, g) & ~hole
        hole = hole | (ring & (zr >= behind / EDGE ** 3))
        zr[hole] = np.inf
    out[hole] = 0
    if img.dtype == np.uint8:
        out = np.clip(out + 0.5, 0, 255).astype(np.uint8)
    return Rendered(out, hole & inbox, share, zr, behind, box)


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
    0…255 and puts the result back at the picture's own depth, never rounded to 8 bits."""
    import inpaint
    out = r.rgb.copy()
    if not r.hole.any():
        return out
    deep = out.dtype != np.uint8
    scale = 257.0 if deep else 1.0
    work = out.astype(np.float32) / scale
    split = pivot * 1.25                           # behind the subject, by this much, is "the background"
    behind = r.behind if r.behind is not None else np.full(r.hole.shape, np.inf, np.float32)
    far = r.hole & (behind >= split)
    near = r.hole & ~far
    zr = r.z if r.z is not None else np.full(r.hole.shape, np.inf, np.float32)
    # nearer things: nearer than the subject's far side, or than the background right beside them — a hand or a
    # soft outline is given a distance between the person and the wall, and taken for background it smeared skin
    # into the wall behind her
    nearer = np.isfinite(zr) & ((zr < split / EDGE ** 2) | (zr < behind / BEHIND))
    if r.box is not None:                          # what the crop leaves out is never copied from either
        x0, y0, x1, y1 = r.box
        cut = np.ones(r.hole.shape, bool)
        cut[y0:y1, x0:x1] = False
        nearer = nearer | cut
    else:
        cut = None
    # never copied from a hole not yet filled; a background hole never from nearer things or their soft outline
    parts = [(m, a, o) for m, a, o in ((far, nearer | near, True), (near, cut, False)) if m.any()]
    pending = r.hole.copy()
    for i, (mask, avoid, outline) in enumerate(parts):
        if cancelled is not None and cancelled():
            break
        step = (lambda f, i=i: progress((i + f) / len(parts))) if progress is not None else None
        got = inpaint.filled_region(work, mask, step, cancelled, avoid, as_float=True)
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
