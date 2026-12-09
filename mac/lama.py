"""Filling what a camera never saw with a learned inpainting model — LaMa (no Qt here).

Reframe (`reframe.py`) uncovers the background behind a person when the camera moves. Filled by copying patches of
the photo (`inpaint.py`), the strip behind a leg came out with tile seams, a pale halo round the feet and a faint
outline where the fill met the real background. LaMa ("Resolution-robust Large Mask Inpainting with Fourier
Convolutions", Suvorov et al., 2022; Apache-2.0) sees the whole window at once and carries what's round a hole —
the bands of a sea, a horizon, a wall's line — through it.

- The model: big-lama as ONNX (Carve's conversion, `lama_fp32.onnx`, a fixed 512 × 512), run with onnxruntime;
  downloaded once, after asking, checked against its SHA-256, kept with Reframe's other models. Nothing leaves the
  Mac.
- **Windows at the photo's own resolution** (`fill`): a 512-pixel window is cut round the first pixel still to be
  filled, everything unknown in it masked (what's to be filled, and what mustn't be copied — a person taken out of
  the background), LaMa run, the window's share kept; the next window sees that as known. A fill is never made
  small and enlarged, so it has the photo's own sharpness. A picture smaller than a window is padded by
  reflection.
"""
from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path
from typing import Callable

import numpy as np

MODEL = {
    "file": "lama_fp32.onnx", "bytes": 208_044_816,
    "sha256": "1faef5301d78db7dda502fe59966957ec4b79dd64e16f03ed96913c7a4eb68d6",
    "url": "https://huggingface.co/Carve/LaMa-ONNX/resolve/main/lama_fp32.onnx",
    "what": "LaMa fill-in model (Apache-2.0 licence)"}
NET = 512
EDGE = 48                          # px of a window's border whose fill is left to the next window (less context)


class Missing(Exception):
    """The model (or onnxruntime) isn't there yet."""


def models_folder() -> Path:
    import reframe
    return reframe.models_folder()


def installed() -> bool:
    return (models_folder() / MODEL["file"]).is_file()


def download_size() -> int:
    return 0 if installed() else MODEL["bytes"]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def download(progress: Callable[[str], None] = lambda _t: None, stop: Callable[[], bool] | None = None) -> None:
    """Fetches the model, checked against its SHA-256 before it's kept. Raises `OSError` with a sentence."""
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
        progress=lambda have, _t: progress(f"Downloading the fill-in model… {have / 1e6:.0f} of {total / 1e6:.0f} MB"))
    if not got:
        raise OSError(f"The fill-in model couldn't be downloaded: {why}.")
    if _sha256(part) != MODEL["sha256"]:
        part.unlink(missing_ok=True)
        raise OSError("The fill-in model that came down isn't the published file (its checksum differs) — it wasn't "
                      "kept.")
    os.replace(part, dest)


_session = None
_lock = threading.Lock()


def _model():
    global _session
    with _lock:
        if _session is None:
            try:
                import onnxruntime as ort
            except ImportError as e:
                raise Missing("onnxruntime isn't installed") from e
            if not installed():
                raise Missing("the fill-in model hasn't been downloaded")
            _session = session_for(models_folder() / MODEL["file"])
        return _session


def release() -> None:
    """Let the model go (its memory with it) — after a photo's cut-out / a fill, not kept between photos."""
    global _session
    with _lock:
        _session = None


def session_for(path) -> "object":
    """An onnxruntime session that gives its working memory back after each run (with the pool on, the cut-out
    model kept 7.4 GB after one photo; off, 0.7 GB — the 6.7 GB peak while it runs is the model's own). On a Mac,
    Core ML first (Apple's engine: faster, less memory — not tried here), else the CPU."""
    import sys
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.log_severity_level = 3
    opts.enable_cpu_mem_arena = False
    opts.enable_mem_pattern = False
    if sys.platform == "darwin" and "CoreMLExecutionProvider" in ort.get_available_providers():
        try:
            return ort.InferenceSession(str(path), opts,
                                        providers=["CoreMLExecutionProvider", "CPUExecutionProvider"])
        except Exception:  # noqa: BLE001 — Core ML turned the model down: the CPU
            pass
    return ort.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])


def _window(img: np.ndarray, hole: np.ndarray) -> np.ndarray:
    """LaMa on one 512 × 512 window (float 0…255 in and out)."""
    sess = _model()
    x = np.where(hole[..., None], 0.0, img / 255.0).astype(np.float32).transpose(2, 0, 1)[None]
    m = hole.astype(np.float32)[None, None]
    names = [i.name for i in sess.get_inputs()]
    y = sess.run(None, {names[0]: x, names[1]: m})[0][0].transpose(1, 2, 0)
    return np.clip(y, 0.0, 255.0).astype(np.float32)


def fill(work: np.ndarray, todo: np.ndarray, unknown: np.ndarray | None = None,
         progress: Callable[[float], None] | None = None, cancelled: Callable[[], bool] | None = None) -> np.ndarray:
    """`todo`'s pixels of `work` (h, w, 3 float, 0…255) filled, in place, window by window; `unknown`: more pixels
    that aren't to be seen as known (masked in each window, never filled). Returns the pixels filled (bool)."""
    h, w = todo.shape
    left = todo.copy()
    hidden = todo | (unknown if unknown is not None else False)
    total = max(1, int(left.sum()))
    filled = np.zeros_like(todo)
    runs = [0]
    while left.any():
        if cancelled is not None and cancelled():
            break
        ys, xs = np.nonzero(left)
        cy, cx = int(ys[0]), int(xs[0])
        # the window: its usable part starting at the topmost pixel still to fill, and across, centred on what's
        # still to fill below it (centred on that pixel, half of each window looked at nothing: 190 s for a cat)
        y0 = min(max(0, cy - EDGE), max(0, h - NET))
        near = (ys < y0 + NET - EDGE) & (np.abs(xs - cx) < NET // 2)
        mx = int(np.median(xs[near])) if near.any() else cx
        x0 = min(max(0, mx - NET // 2), max(0, w - NET))
        y1, x1 = min(h, y0 + NET), min(w, x0 + NET)
        win = work[y0:y1, x0:x1]
        hid = hidden[y0:y1, x0:x1]
        ph, pw = NET - (y1 - y0), NET - (x1 - x0)
        if ph or pw:
            win = np.pad(win, ((0, ph), (0, pw), (0, 0)), mode="reflect" if min(win.shape[:2]) > 1 else "edge")
            hid = np.pad(hid, ((0, ph), (0, pw)), mode="reflect" if min(hid.shape) > 1 else "edge")
        out = _window(win, hid)[:y1 - y0, :x1 - x0]
        runs[0] += 1
        # what this window settles: its share of what's left, less a border (unless the border is the picture's)
        take = left[y0:y1, x0:x1].copy()
        ty0 = EDGE if y0 > 0 else 0
        tx0 = EDGE if x0 > 0 else 0
        ty1 = (y1 - y0) - (EDGE if y1 < h else 0)
        tx1 = (x1 - x0) - (EDGE if x1 < w else 0)
        core = np.zeros_like(take)
        core[ty0:ty1, tx0:tx1] = True
        if (take & core).any():
            take &= core
        else:
            take[...] = False
            take[cy - y0, cx - x0] = True               # never stuck: the first pixel at least
            take |= left[y0:y1, x0:x1] & core
        region = work[y0:y1, x0:x1]
        region[take] = out[take]
        left[y0:y1, x0:x1] &= ~take
        hidden[y0:y1, x0:x1] &= ~take
        filled[y0:y1, x0:x1] |= take
        if progress is not None:
            progress(1.0 - left.sum() / total)
    fill.runs = runs[0]
    return filled
