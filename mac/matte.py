"""A photo's subject cut out — soft, hair included — and its own colours at the soft edge (no Qt here).

Reframe (`reframe.py`) moves a person and what's behind her by different amounts. Told apart only by the depth map,
every pixel was all person or all wall, so a soft edge — hair — left a pale or dark trace wherever she moved: the
wall's share of an edge pixel went with her, her share stayed on the wall. With a **matte** (how much of each pixel
is the subject, 0…1) and her **own colours** there, she's a layer of her own that can be laid over any background
as a camera would have seen it: I = a·F + (1 − a)·B, done again with the new B.

- **The matte**: BiRefNet (Zheng et al., 2024 — "Bilateral Reference for High-Resolution Dichotomous Image
  Segmentation"; MIT licence), the *lite* model as ONNX from Hugging Face's onnx-community, run with onnxruntime at
  its 1024 × 1024. Downloaded once, after asking, checked against its SHA-256, kept in Application Support/…/Reframe
  Models. No photo leaves the Mac.
- **Her colours** (`foreground`): Forte & Pitié's blur-fusion estimate (2021, "Approximate Fast Foreground Colour
  Estimation") — two passes of local means of F and B weighted by the matte, then each pixel's F from its own
  colour: F = F̄ + a·(I − a·F̄ − (1 − a)·B̄). Without it a strand of hair keeps the sea's colour it was seen against.
"""
from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path
from typing import Callable

import numpy as np

MODEL = {
    "file": "birefnet_lite.onnx", "bytes": 224_005_088,
    "sha256": "5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333",
    "url": "https://huggingface.co/onnx-community/BiRefNet_lite-ONNX/resolve/main/onnx/model.onnx",
    "what": "BiRefNet subject cut-out model (MIT licence)"}
NET = 1024
MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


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
        progress=lambda have, _t: progress(f"Downloading the cut-out model… {have / 1e6:.0f} of {total / 1e6:.0f} MB"))
    if not got:
        raise OSError(f"The cut-out model couldn't be downloaded: {why}.")
    if _sha256(part) != MODEL["sha256"]:
        part.unlink(missing_ok=True)
        raise OSError("The cut-out model that came down isn't the published file (its checksum differs) — it wasn't "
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
                raise Missing("the cut-out model hasn't been downloaded")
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


def matte(rgb: np.ndarray) -> np.ndarray:
    """How much of each pixel of an (h, w, 3) uint8 photo is its subject, 0…1 (float32, the photo's size)."""
    from PIL import Image
    h, w = rgb.shape[:2]
    x = np.asarray(Image.fromarray(rgb).resize((NET, NET), Image.BICUBIC), dtype=np.float32) / 255.0
    x = ((x - MEAN) / STD).transpose(2, 0, 1)[None]
    sess = _model()
    y = sess.run(None, {sess.get_inputs()[0].name: np.ascontiguousarray(x, dtype=np.float32)})[0]
    y = np.asarray(y, dtype=np.float32).reshape(y.shape[-2:])
    a = 1.0 / (1.0 + np.exp(-np.clip(y, -60, 60))) if (y.min() < 0 or y.max() > 1) else y
    a = np.asarray(Image.fromarray(a.astype(np.float32), "F").resize((w, h), Image.BILINEAR), dtype=np.float32)
    return np.clip(a, 0.0, 1.0)


def _box(a: np.ndarray, r: int) -> np.ndarray:
    import retouch
    return retouch._box_blur(a if a.ndim == 3 else a[..., None], r) if a.ndim == 3 else \
        retouch._box_blur(a[..., None], r)[..., 0]


def _fusion(img: np.ndarray, F: np.ndarray, B: np.ndarray, a: np.ndarray, r: int):
    a3 = a[..., None]
    ba = _box(a3, r)
    bF = _box(F * a3, r) / (ba + 1e-5)
    bB = _box(B * (1 - a3), r) / ((1 - ba) + 1e-5)
    F = bF + a3 * (img - a3 * bF - (1 - a3) * bB)
    return F, bB


def foreground(img: np.ndarray, a: np.ndarray, top: float = 255.0) -> np.ndarray:
    """The subject's own colours (float32, the picture's scale — `top` is its white) where the matte `a` is soft:
    blur fusion, a wide pass then a narrow one (Forte & Pitié: windows of 90 px then 6 px on ~2 MP photos; the wide one
    scaled with the photo here)."""
    pic = img.astype(np.float32) / top
    r1 = max(8, round(max(a.shape) * 0.025))          # radius: the paper's 90-px window on ~1800-px photos
    F, B = _fusion(pic, pic, pic, a, r1)
    F = np.clip(F, 0.0, 1.0)
    F, _ = _fusion(pic, F, B, a, 3)
    return np.clip(F, 0.0, 1.0) * top
