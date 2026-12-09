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
    focal length (36 mm across the long side), else a `FOV` view."""
    f35 = 0.0
    try:
        f35 = float(exif.get_ifd(0x8769).get(0xA405) or 0)
    except Exception:  # noqa: BLE001
        f35 = 0.0
    if 8 <= f35 <= 600:
        return long_side * f35 / 36.0
    return (long_side / 2) / math.tan(math.radians(FOV / 2))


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
    """The distance the camera turns about: the subject's — the nearer part of the picture's middle."""
    h, w = z.shape
    mid = z[h // 4:h - h // 4, w // 4:w - w // 4]
    return float(np.percentile(mid, 35))


@dataclass(frozen=True)
class View:
    """Where the new camera is. x (right) and y (down) are measured by what they do on screen — how far the
    farthest things slide past the subject, as a share of the picture's width — so a move looks the same with a
    wide lens or a long one; z is a step towards the subject, as a share of its distance."""
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0

    @property
    def moved(self) -> bool:
        return abs(self.x) + abs(self.y) + abs(self.z) > 1e-4


def _camera(view: View, pivot: float, f: float, w: int) -> tuple[np.ndarray, np.ndarray]:
    """(R, C): the new camera's rows (right, down, forward) and its position, looking at the pivot. A sideways
    step t slides a thing at distance d past the pivot by about f·t·(1/d − 1/pivot) px: t is chosen so the
    farthest things (`FAR`) slide `view.x` of the width."""
    reach = max(1.0 / pivot - 1.0 / FAR, 0.1 * (1.0 - 1.0 / FAR))
    side = w / (f * reach)
    c = np.array([view.x * side, view.y * side, view.z * pivot], dtype=np.float64)
    fwd = np.array([0.0, 0.0, pivot]) - c
    fwd /= np.linalg.norm(fwd)
    right = np.cross([0.0, 1.0, 0.0], fwd)
    right /= np.linalg.norm(right)
    down = np.cross(fwd, right)
    return np.stack([right, down, fwd]), c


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

    def shown(self, holes: bool = True) -> np.ndarray:
        """The view with its holes as a checkerboard (as in the window while moving)."""
        if not holes:
            return self.rgb
        h, w = self.hole.shape
        yy, xx = np.mgrid[0:h, 0:w]
        check = np.where(((yy // 8 + xx // 8) % 2)[..., None] == 0, 72, 104).astype(np.uint8)
        out = self.rgb.copy()
        out[self.hole] = np.broadcast_to(check, out.shape)[self.hole]
        return out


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


def render(scene: Scene, view: View, grow: int | None = None) -> Rendered:
    """The photo seen from `view`: the new view, its holes and how much of it they are (before growing). The
    holes are grown by `grow` px (default 2 per 1000 px) — but only over the background beside them, where the
    photo's own edge blur left a halo of whatever stood in front; never into the nearer thing's outline."""
    img, z, f = scene.rgb, scene.z, scene.f
    h, w = z.shape
    cx, cy = (w - 1) / 2.0, (h - 1) / 2.0
    if not view.moved:
        return Rendered(img.copy(), np.zeros((h, w), bool), 0.0)
    R, c = _camera(view, scene.pivot, f, w)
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
    u = f * xc / np.where(ok, zc, 1) + cx
    v = f * yc / np.where(ok, zc, 1) + cy
    del xc, yc
    # … kept where it's nearest, each covering the 2 × 2 pixels round where it lands
    zbuf = np.full(h * w, np.inf, dtype=np.float32)
    u0 = np.floor(u).astype(np.intp)
    v0 = np.floor(v).astype(np.intp)
    for dy in (0, 1):
        for dx in (0, 1):
            uu, vv = u0 + dx, v0 + dy
            inside = ok & (uu >= 0) & (uu < w) & (vv >= 0) & (vv < h)
            np.minimum.at(zbuf, (vv[inside] * w + uu[inside]), zc[inside])
    del u, v, u0, v0, ok, zc
    zbuf = zbuf.reshape(h, w)
    seen = np.isfinite(zbuf)
    # each pixel looks back into the photo
    ty, tx = np.nonzero(seen)
    zt = zbuf[ty, tx]
    pxn = (tx.astype(np.float32) - cx) / f * zt
    pyn = (ty.astype(np.float32) - cy) / f * zt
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
    share = float(hole.mean())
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
    return Rendered(out, hole, share, zr, behind)


def fill(r: Rendered, pivot: float, progress: Callable[[float], None] | None = None,
         cancelled: Callable[[], bool] | None = None) -> np.ndarray:
    """The holes — and only the holes — filled from the picture itself (PatchMatch, inpaint.py). A hole is what
    was behind something, so it's filled from what's as far away as its surroundings' far side: a hole
    uncovered behind the subject never takes the subject's own texture (a cat's fur in the sky beside it)."""
    import inpaint
    out = r.rgb.copy()
    if not r.hole.any():
        return out
    split = pivot * 1.25                           # behind the subject, by this much, is "the background"
    behind = r.behind if r.behind is not None else np.full(r.hole.shape, np.inf, np.float32)
    far = r.hole & (behind >= split)
    near = r.hole & ~far
    zr = r.z if r.z is not None else np.full(r.hole.shape, np.inf, np.float32)
    nearer = np.isfinite(zr) & (zr < split / EDGE ** 2)
    parts = [(m, a) for m, a in ((far, nearer | near), (near, None)) if m.any()]   # never copied from a hole not yet filled
    pending = r.hole.copy()
    for i, (mask, avoid) in enumerate(parts):
        if cancelled is not None and cancelled():
            break
        step = (lambda f, i=i: progress((i + f) / len(parts))) if progress is not None else None
        got = inpaint.filled_region(out, mask, step, cancelled, avoid)
        if got is None:
            continue
        y0, x0, patch = got
        ph, pw = patch.shape[:2]
        region = out[y0:y0 + ph, x0:x0 + pw]
        keep = mask[y0:y0 + ph, x0:x0 + pw]
        unknown = pending if avoid is None else pending | avoid
        lifted = _matched(region, patch, keep, unknown[y0:y0 + ph, x0:x0 + pw], avoid is not None,
                          max(3, round(max(out.shape[:2]) / 120)))
        region[keep] = lifted[keep]                # whatever the fill did elsewhere is not taken
        pending &= ~mask
    if not np.array_equal(out[~r.hole], r.rgb[~r.hole]):       # only the holes may change — checked, not assumed
        raise RuntimeError("the fill changed pixels outside the holes")
    return out


def _matched(region: np.ndarray, patch: np.ndarray, hole: np.ndarray, unknown: np.ndarray, outline: bool,
             r: int) -> np.ndarray:
    """The fill's light and colour brought to what's right round each hole: the copied texture is kept, but
    its local average is moved to that of a smooth fill from the hole's own edge — read only from what isn't
    `unknown` (holes not filled yet, and the nearer things a background hole mustn't take after; with `outline`,
    their soft edge too) — so a patch copied from paler sky further off doesn't glow beside the subject."""
    import retouch
    from PIL import Image
    h, w = hole.shape
    unknown = hole | (retouch._grow(unknown, max(2, r // 3)) if outline else unknown)
    k = max(1, max(h, w) // 600)                     # it's smooth: worked small, brought back up
    if k > 1:
        sh, sw = max(2, h // k), max(2, w // k)
        small = np.asarray(Image.fromarray(region).resize((sw, sh), Image.BOX), dtype=np.float32)
        u = np.asarray(Image.fromarray(unknown.astype(np.uint8) * 255).resize((sw, sh), Image.BOX)) > 0
        sm = retouch._membrane(small, u)
        smooth = np.stack([np.asarray(Image.fromarray(sm[..., c]).resize((w, h), Image.BILINEAR), dtype=np.float32)
                           for c in range(sm.shape[2])], -1)
    else:
        smooth = retouch._membrane(region.astype(np.float32), unknown)
    f = patch.astype(np.float32)
    d = np.where(hole[..., None], smooth - f, 0.0).astype(np.float32)
    w = hole.astype(np.float32)[..., None]
    corr = retouch._box_blur(d, r) / np.maximum(retouch._box_blur(w, r), 1e-3)
    return np.clip(np.rint(f + corr), 0, 255).astype(np.uint8)


def gain_through(scene_z: np.ndarray, f_full: float, full_long: int, pivot: float, view: View):
    """The function `batch_crop.encode_like(gain=…)` wants: the HDR gain map seen from the same new camera,
    its holes taken from the nearest kept values."""
    def through(g: np.ndarray) -> np.ndarray:
        import gainmap
        plane = np.asarray(g, dtype=np.float32)
        sc = Scene.of(plane, scene_z, f_full, full_long, pivot)
        r = render(sc, view, grow=0)
        return gainmap.filled(r.rgb, r.hole)
    return through
