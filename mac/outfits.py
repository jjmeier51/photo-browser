"""Identify Outfits (Dec 23) — which of Taylor Swift's tour bodysuits a photo or video shows, so it can be tagged:

    Lover Bodysuit (The Eras Tour)        → "Lover Bodysuit", "The Eras Tour"
    Midnights Bodysuit (The Eras Tour)    → "Midnights Bodysuit", "The Eras Tour"
    Reputation Bodysuit (The Eras Tour)   → "Reputation Bodysuit", "The Eras Tour"
    Reputation Bodysuit (Reputation Tour) → "Reputation Tour"

The window (outfits_window.py) shows what was found, most likely first, and **the person says Yes or No** — like
Identify Players. This is about clothes: nobody is recognised by their face, and nothing leaves the Mac.

**How a picture is read.** CLIP (ViT-B/16, the image half only, through onnxruntime; 345 MB, downloaded on first
use and SHA-checked like the face models) turns a picture into 512 numbers. Each photo gives up to four of them: the
whole picture, and the body under each of the three largest faces (`bodies` — the face *detector* only, to know
where a person stands). What they show is told by a small classifier (`_train`: softmax regression, made in a
fraction of a second each time the window looks) learnt from:

- **reference pictures** (`outfit_refs.npz`, shipped as numbers — credits in `outfit_refs_sources.json`), labelled
  by hand: the four outfits — the Lover bodysuit in each of its colours, the Midnights one in each of its versions —
  and "other": the tour's other outfits, dancers, crowds, venues, merchandise;
- **the person's own answers** (`Learnt`, on the Mac): a photo confirmed counts as its outfit, one turned down as
  "other", each `LEARNT_WEIGHT` times a reference — so it gets better at *this* library.

Whole pictures are learnt from whole pictures and bodies from bodies. A reading is scaled down when even the
nearest reference is unlike the picture (`FAMILIAR`). The nearest reference of the outfit found may also say which
version it is (`variant`: "blue and gold", "scalloped blue"…) — only when it clearly leads: the numbers hardly tell
the colours apart. (Until Dec 24 the nearest references voted instead,
mixed with words: that mistook the purple Lover bodysuit for Midnights and missed most Midnights close-ups — §6cg-3.
The file still carries the words' numbers; they are not used.)

**What else counts** (`tour_of`): the folder's or file's name saying which tour ("Eras Tour", "Reputation Stadium
Tour", "rep tour") — a photo named for the other tour can't be this tour's outfit — and, more weakly, the date being
inside a tour's run (a saved picture's date may only be the day it was saved: it supports, it never rules out).

**How sure** (`score`): Sure ≥ `SURE`, Likely ≥ `LIKELY`, Check ≥ `CHECK` — set against the measures in
docs/feature-notes.md §6cg-3 (the owner's own examples each judged without itself, photos of one show held apart
in blocks, other shows' photos): change a threshold, `PROBE_C` or the references only against those. Videos: `FRAMES` frames, the outfit two of them agree on.

Features are kept on the Mac (`features.sqlite`, by path + modified time + size) so a second look is quick.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import sys
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable

import numpy as np

import app_identity

HERE = Path(__file__).resolve().parent
VERSION = "clip-b16-1"                     # stamped on kept features: another model, read again
MODELS = {
    "vision": {"file": "clip-vit-base-patch16-vision.onnx", "bytes": 345_060_583,
               "sha256": "b5170b47c0ecc667c9af5b42ed460c341377706d1466d177798c65fe49ea1e6b",
               "url": "https://huggingface.co/Xenova/clip-vit-base-patch16/resolve/"
                      "342fdf2f67aded64d138ff074745fb4a5d2bba5f/onnx/vision_model.onnx",
               "what": "picture model (CLIP ViT-B/16, MIT licence)"},
}
MEAN = np.array([0.48145466, 0.4578275, 0.40821073], np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], np.float32)
PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".tif", ".tiff", ".bmp", ".avif"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}
DECODE = 1600                              # a photo's longer side as looked at
MOST_BODIES = 3
MIN_FACE = 10                              # px: smaller than this, where the body is can't be told
# The classifier learnt from the references (`_train`): softmax regression on the 512 numbers — what separates the
# outfits is learnt, how a photo is framed is ignored (nearest-neighbour votes mistook a purple Lover bodysuit for
# Midnights and missed most close-ups of Midnights: close-ups look like close-ups).
PROBE_C = 1.0                              # how freely it fits (measured at 0.3, 1, 3, 10 — §6cg-3)
PROBE_SCALE = 10.0                         # the numbers are scaled by this before it
PROBE_STEPS = 300
CLASS_POWER = 0.5                          # rarer outfits weigh more: (most ÷ this one's count) to this power
LEARNT_WEIGHT = 3.0                        # the person's own answers count this many times a reference
FAMILIAR = (0.50, 0.70)                    # the nearest reference's likeness: below → unknown, above → full weight
VARIANT_NEAR = 0.85                        # a reference this alike may say which version of the outfit it is…
VARIANT_LEAD = 0.04                        # …when no other version comes this close
NO_BODY = 0.79                             # a photo with no body found goes by the whole picture alone and is never Sure
#                                            (under SURE on purpose: a dark silhouette from another set read 0.96 — §6cg-6)
SURE, LIKELY, CHECK = 0.80, 0.60, 0.35
FRAMES = 4                                 # of a video, evenly spread
NEAR_FROM = 60.0                           # s: a video this long has its frames taken at the next key frame (quicker —
#                                            `frame_export.frame_image(near=)`); a short one's moments are exact
OTHER = "other"


@dataclass(frozen=True)
class Outfit:
    key: str
    name: str                              # as shown
    tags: tuple[str, ...]
    tour: str                              # "eras" / "reputation"


OUTFITS = (
    Outfit("lover", "Lover Bodysuit", ("Lover Bodysuit", "The Eras Tour"), "eras"),
    Outfit("midnights", "Midnights Bodysuit", ("Midnights Bodysuit", "The Eras Tour"), "eras"),
    Outfit("rep_eras", "Reputation Bodysuit (Eras Tour)", ("Reputation Bodysuit", "The Eras Tour"), "eras"),
    Outfit("rep_tour", "Reputation Bodysuit (Reputation Tour)", ("Reputation Tour",), "reputation"),
)
BY_KEY = {o.key: o for o in OUTFITS}
KEYS = [o.key for o in OUTFITS]
CLASSES = KEYS + ["other"]                 # what the classifier tells apart (OTHER, below, is "other")
# What the outfits are, and aren't, in words — embedded by the text half when the reference file is made
# (make_outfit_refs.py); change them there and make the file again.
PROMPTS = {
    "lover": ["Taylor Swift on stage in a sparkly pink and blue bejeweled bodysuit with sparkly boots, the Lover era of the Eras Tour",
              "a singer on stage in a pastel pink and aqua blue sequin bodysuit and glitter knee-high boots",
              "a singer on stage in a blue and gold jewelled bodysuit and gold glitter boots",
              "a singer on stage in a purple and blue jewelled bodysuit with tassels at the hips",
              "a singer on stage in a hot pink magenta jewelled bodysuit",
              "a singer on stage in an orange and pink tangerine jewelled bodysuit"],
    "midnights": ["Taylor Swift on stage in a dark navy blue sequin bodysuit with a garter, the Midnights era of the Eras Tour",
                  "a singer on stage in a midnight blue beaded bodysuit with fringe, a matching garter and dark glitter boots",
                  "a singer on stage in a navy bodysuit covered in silver stars and a crescent moon, with fringe and a garter",
                  "a singer on stage in a scalloped blue beaded bodysuit with long fringe",
                  "a singer on stage in a dark blue sequin bodysuit under a sparkly blue fringe jacket"],
    "rep_eras": ["Taylor Swift on stage in a black one-legged catsuit with red snakes, the Reputation era of the Eras Tour",
                 "a singer on stage in an asymmetric black bodysuit with a red snake pattern winding around it",
                 "a singer in a black and red snake jumpsuit with one bare leg"],
    "rep_tour": ["Taylor Swift on stage in a black sequin hooded bodysuit and thigh-high black boots, Reputation Stadium Tour 2018",
                 "a singer on stage in a black sparkly leotard with a hood and tall black boots",
                 "a singer in a black sequin bodysuit with dancers in black and a giant snake on stage, 2018"],
    OTHER: ["a crowd in a stadium at a concert", "an empty stage and big screens at a stadium", "concert merchandise",
            "a mannequin in a museum", "a singer on stage in a long ball gown", "a singer on stage in a gold fringe dress",
            "a singer on stage in a flowing folklore dress", "a singer on stage in a T-shirt and hat",
            "a singer on stage in a two-piece crop top and skirt", "a singer playing a piano", "a woman on a red carpet",
            "a casual street photo of a woman", "dancers on stage", "a selfie of fans at a concert",
            "a singer on stage in a white dress", "a singer in an oversized sparkly T-shirt dress",
            "a singer in a fuzzy lavender coat"],
}
# The tours' runs (first to last show) and how a name says which tour.
TOURS = {"eras": (datetime(2023, 3, 17), datetime(2024, 12, 9)), "reputation": (datetime(2018, 5, 8), datetime(2018, 11, 22))}
TOUR_WORDS = {"eras": re.compile(r"\beras?\b[\s_-]*tour|\bthe eras\b|\berastour\b|\bttpd\b", re.I),
              "reputation": re.compile(r"\brep(utation)?\b[\s_-]*(stadium[\s_-]*)?tour|\breptour\b|\brepstadiumtour\b", re.I)}


class Missing(Exception):
    """The picture model (or onnxruntime) isn't there yet."""


def folder() -> Path:
    return app_identity.support() / "Outfits"


def models_folder() -> Path:
    env = os.environ.get("PHOTO_BROWSER_OUTFIT_MODELS")
    return Path(env) if env else folder() / "models"


def installed() -> bool:
    return all((models_folder() / m["file"]).is_file() for m in MODELS.values())


def download_size() -> int:
    return sum(m["bytes"] for m in MODELS.values() if not (models_folder() / m["file"]).is_file())


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def download(progress: Callable[[str], None] = lambda _t: None, stop: Callable[[], bool] | None = None) -> None:
    """The picture model, checked against its published SHA-256 before it's kept (and the face finder's, for where
    a body is). `OSError` with a sentence when it can't."""
    import faces
    import net_fetch
    if not faces.installed():
        faces.download(progress, stop)
    dest_dir = models_folder()
    dest_dir.mkdir(parents=True, exist_ok=True)
    for m in MODELS.values():
        dest = dest_dir / m["file"]
        if dest.is_file():
            continue
        part = dest_dir / (m["file"] + ".part")
        total = m["bytes"]
        progress(f"Downloading the {m['what']}…")
        got, why = net_fetch.fetch_to_file(
            m["url"], {"User-Agent": "PhotoBrowser/1.0"}, str(part), limit=7200, stop=stop, min_bytes=1000,
            progress=lambda have, _t, m=m: progress(f"Downloading the {m['what']}… {have / 1e6:.0f} of {total / 1e6:.0f} MB"))
        if not got:
            raise OSError(f"The {m['what']} couldn't be downloaded: {why}.")
        if _sha256(part) != m["sha256"]:
            part.unlink(missing_ok=True)
            raise OSError(f"The {m['what']} that came down isn't the published file (its checksum differs) — it wasn't kept.")
        os.replace(part, dest)


_session = None
_session_lock = threading.Lock()
BATCH = 16                                 # pictures to the model at once (a body counts as one)
SKIP_BODIES = 0.004                        # a whole picture reading under this for every outfit: its bodies aren't looked
#                                            for (of 277 true finds none read under 0.008; half the other photos do — §6cg-8)
CORE_ML_BATCH = 8                          # Core ML wants a fixed number: short batches are filled out
AGREE = 0.995                              # Core ML's numbers must be this like the processor's, picture by picture…
FASTER = 0.8                               # …and take at most this much of its time, or the processor is used
TRIAL_PATIENCE = 300.0                     # seconds to wait for Core ML to get the model ready before giving up


def cores() -> tuple[int, int]:
    """(fast cores, all cores). An Apple chip has slow cores too, and the model spread over those as well runs
    slower than on the fast ones alone."""
    total = os.cpu_count() or 4
    fast = total
    if sys.platform == "darwin":
        try:
            import subprocess
            got = subprocess.run(["sysctl", "-n", "hw.perflevel0.physicalcpu"], capture_output=True, text=True, timeout=5)
            fast = max(1, min(total, int(got.stdout.strip())))
        except (OSError, ValueError, subprocess.SubprocessError):
            fast = total
    return fast, total


def _model_path() -> Path:
    try:
        import onnxruntime  # noqa: F401
    except ImportError as e:
        raise Missing("onnxruntime isn't installed") from e
    path = models_folder() / MODELS["vision"]["file"]
    if not path.is_file():
        raise Missing("the picture model isn't downloaded")
    return path


def _cpu_session():
    import onnxruntime as ort
    opts = ort.SessionOptions()
    fast, total = cores()
    opts.intra_op_num_threads = max(1, min(12, fast if fast < total else total - 1))
    opts.log_severity_level = 3
    return ort.InferenceSession(str(_model_path()), opts, providers=["CPUExecutionProvider"])


def session():
    """The model on the processor (what the references were made with)."""
    global _session
    with _session_lock:
        if _session is None:
            _session = _cpu_session()
        return _session


class Engine:
    """What the pictures are put through: the model on the processor, or — on a Mac, when it has shown itself both
    right and faster (`choose`) — on the Mac's graphics chip through Core ML."""

    def __init__(self, sess, name: str = "the processor", batch: int | None = None) -> None:
        self.sess, self.name, self.batch = sess, name, batch
        self.input = sess.get_inputs()[0].name

    def run(self, x: np.ndarray) -> np.ndarray:
        """n prepared pictures → n rows of 512 numbers, each of length 1."""
        if not len(x):
            return np.zeros((0, 512), np.float32)
        step = self.batch or BATCH
        rows = []
        for i in range(0, len(x), step):
            part = np.ascontiguousarray(x[i:i + step], np.float32)
            n = len(part)
            if self.batch and n < self.batch:                       # a fixed-size engine: filled out, the extra dropped
                part = np.concatenate([part, np.zeros((self.batch - n, *part.shape[1:]), np.float32)])
            rows.append(self.sess.run(None, {self.input: part})[0][:n])
        out = np.concatenate(rows).astype(np.float32)
        return out / np.linalg.norm(out, axis=1, keepdims=True)


def _core_ml_sessions() -> list[list]:
    """Ways of asking Core ML for the model, in groups, the best group first: an onnxruntime that doesn't know an
    option refuses it, and the next group (asking for less) is tried. Within a group, the Mac's graphics chip
    alone and then everything it has (on an Apple chip, the Neural Engine too) — whichever turns out faster."""
    import onnxruntime as ort
    if sys.platform != "darwin" or "CoreMLExecutionProvider" not in ort.get_available_providers():
        return []
    cache = folder() / "coreml"

    def maker(options: dict):
        def make():
            if "ModelCacheDirectory" in options:
                cache.mkdir(parents=True, exist_ok=True)
            opts = ort.SessionOptions()
            opts.log_severity_level = 3
            opts.add_free_dimension_override_by_name("batch_size", CORE_ML_BATCH)   # Core ML: fixed shapes only
            return ort.InferenceSession(str(_model_path()), opts,
                                        providers=[("CoreMLExecutionProvider", options), "CPUExecutionProvider"])
        return make
    kept = {"ModelCacheDirectory": str(cache)}                                  # (made ready once, not at every Find)
    return [[maker({"ModelFormat": "MLProgram", "MLComputeUnits": units, **kept}) for units in ("CPUAndGPU", "ALL")],
            [maker({"ModelFormat": "MLProgram", "MLComputeUnits": units}) for units in ("CPUAndGPU", "ALL")],
            [maker({})]]


def _trial_pictures() -> np.ndarray:
    """Eight made-up pictures, the same every time — what the two engines are compared on."""
    rng = np.random.default_rng(7)
    base = rng.random((CORE_ML_BATCH, 3, 8, 8), dtype=np.float32)
    x = np.repeat(np.repeat(base, 28, axis=2), 28, axis=3)                      # blocks of colour, 224 × 224
    return (x - MEAN[None, :, None, None]) / STD[None, :, None, None]


def _choice_file() -> Path:
    return folder() / "engine.json"


def choose(candidates=None, note: Callable[[str], None] = lambda _t: None, patience: float = TRIAL_PATIENCE) -> Engine:
    """The engine to use. Core ML is used only after a trial on this Mac: the same eight pictures through both, its
    numbers as good as the same (`AGREE` — the references were made on the processor) and its time well under
    (`FASTER`); of the ways that pass, the fastest. The verdict is kept (by onnxruntime's version), so the trial
    is run once. A trial that never came back — the app quit or crashed in the middle of it — isn't tried again.
    `candidates`: groups of session makers (a plain list = each its own group)."""
    global _session
    if os.environ.get("PHOTO_BROWSER_OUTFIT_CPU"):
        return Engine(session())
    try:
        import onnxruntime as ort
        version = f"{ort.__version__}|{VERSION}|2"
    except ImportError:
        return Engine(session())
    groups = _core_ml_sessions() if candidates is None else [g if isinstance(g, list) else [g] for g in candidates]
    makers = [m for g in groups for m in g]
    if not makers:
        return Engine(session())
    name = "the Mac's graphics chip"
    path = _choice_file()
    try:
        kept = json.loads(path.read_text())
    except (OSError, ValueError):
        kept = {}
    if kept.get("version") == version:
        which = kept.get("use")
        if which == "trying":
            note("The Mac's graphics chip wasn't tried again: the last trial never finished.")
            return Engine(session())
        if isinstance(which, int) and 0 <= which < len(makers):
            try:
                return Engine(makers[which](), name, CORE_ML_BATCH)
            except Exception:  # noqa: BLE001 — it worked before and doesn't now: the processor
                return Engine(session())
        if which == "cpu":
            return Engine(session())

    def keep(use) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"version": version, "use": use}))
        except OSError:
            pass

    note("Trying the Mac's graphics chip for speed (once — it can take a few minutes)…")
    keep("trying")
    cpu = Engine(session())
    x = _trial_pictures()
    cpu.run(x)
    began = time.perf_counter()
    want = cpu.run(x)
    cpu_time = time.perf_counter() - began
    best: dict = {}

    def trial() -> None:
        at = 0
        for group in groups:
            made_one = False
            for make in group:
                i, at = at, at + 1
                try:
                    e = Engine(make(), name, CORE_ML_BATCH)
                    made_one = True
                    e.run(x)                                                    # the first run readies it
                    began = time.perf_counter()
                    got = e.run(x)
                    took = time.perf_counter() - began
                except Exception:  # noqa: BLE001 — this way isn't to be had: the next
                    continue
                if float((got * want).sum(axis=1).min()) >= AGREE and took <= FASTER * cpu_time \
                        and took < best.get("took", 1e9):
                    best.update(use=i, engine=e, took=took)
            if made_one:                                                        # this onnxruntime knows these options:
                return                                                          # the groups after only ask for less

    worker = threading.Thread(target=trial, daemon=True, name="outfits-core-ml")
    worker.start()
    worker.join(patience)
    got = dict(best)                                                            # (what has passed so far, if it's still at it)
    if "engine" not in got:
        keep("cpu")
        note("The processor is used: the graphics chip was no faster, or not to be had." if not worker.is_alive()
             else "The processor is used: the graphics chip took too long to get ready.")
        return cpu
    keep(got["use"])
    note(f"Using the Mac's graphics chip — {cpu_time / max(got['took'], 1e-6):.1f} times the processor's speed.")
    with _session_lock:
        _session = None                                                         # the processor's copy isn't needed now
    return got["engine"]


_engine: Engine | None = None


def engine(note: Callable[[str], None] = lambda _t: None) -> Engine:
    global _engine
    if _engine is None:
        _engine = choose(note=note)
    return _engine


def release() -> None:
    """The model's memory given back (a third of a gigabyte) — the window calls it when a look ends."""
    global _session, _engine
    with _session_lock:
        _session = None
        _engine = None


def _prepare(im) -> np.ndarray:
    """CLIP's picture: the whole of it, set on a black square (nothing cut off — a wide stage keeps its ends), 224 px."""
    from PIL import Image
    im = im.convert("RGB")
    w, h = im.size
    side = max(w, h)
    square = Image.new("RGB", (side, side), (0, 0, 0))
    square.paste(im, ((side - w) // 2, (side - h) // 2))
    a = np.asarray(square.resize((224, 224), Image.Resampling.BICUBIC), np.float32) / 255.0
    return ((a - MEAN) / STD).transpose(2, 0, 1)


def embed(images: list) -> np.ndarray:
    """One row of 512 numbers (length 1) for each Pillow picture — on the processor, as the references were made."""
    if not images:
        return np.zeros((0, 512), np.float32)
    return Engine(session()).run(np.stack([_prepare(im) for im in images]).astype(np.float32))


def bodies(im) -> list[tuple[float, float, float, float]]:
    """Where people stand: the box of the body under each of the largest faces (the face *finder* only — nobody is
    recognised), as pixels (x0, y0, x1, y1), the largest face first."""
    import faces
    W, H = im.size
    out = []
    for row in faces.detect(im, 0.6):
        x, y, w, h = (float(v) for v in row[:4])
        if min(w, h) < MIN_FACE:
            continue
        cx = x + w / 2
        box = (max(0.0, cx - 2.6 * h), max(0.0, y - 0.7 * h), min(float(W), cx + 2.6 * h), min(float(H), y + 7.3 * h))
        if box[2] - box[0] >= 24 and box[3] - box[1] >= 24:
            out.append((h, box))
    out.sort(key=lambda t: -t[0])
    return [b for _h, b in out[:MOST_BODIES]]


@dataclass
class Features:
    whole: np.ndarray                                   # 512
    crops: np.ndarray                                   # n × 512
    boxes: list[tuple[float, float, float, float]]      # the crops' boxes, fractions of the picture
    partial: bool = False                               # the bodies weren't looked for (`SKIP_BODIES`)


def bodies_ready(im) -> tuple[np.ndarray, list[tuple[float, float, float, float]]]:
    """The bodies in a picture as 224-px squares for the model, and their boxes (fractions of the picture)."""
    W, H = im.size
    found = bodies(im)
    x = np.stack([_prepare(im.crop(tuple(int(v) for v in b))) for b in found]).astype(np.float32) if found \
        else np.zeros((0, 3, 224, 224), np.float32)
    return x, [(b[0] / W, b[1] / H, b[2] / W, b[3] / H) for b in found]


def prepared(im) -> tuple[np.ndarray, list[tuple[float, float, float, float]]]:
    """A picture made ready for the model — itself and each body in it, as 224-px squares — and the bodies' boxes
    (fractions of the picture). Everything about a photo but the model itself: this is what runs side by side."""
    W, H = im.size
    found = bodies(im)
    x = np.stack([_prepare(p) for p in [im] + [im.crop(tuple(int(v) for v in b)) for b in found]]).astype(np.float32)
    return x, [(b[0] / W, b[1] / H, b[2] / W, b[3] / H) for b in found]


def features_of(im) -> Features:
    """What a picture is compared by: the whole of it, and each body in it."""
    x, boxes = prepared(im)
    vectors = Engine(session()).run(x)
    return Features(vectors[0], vectors[1:], boxes)


# ----------------------------------------------------------------------------- kept features (on the Mac)

class Kept:
    """Each file's features by path, modified time and size — so a second look reads nothing again."""

    def __init__(self) -> None:
        folder().mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(folder() / "features.sqlite"), check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock:
            self.db.execute("CREATE TABLE IF NOT EXISTS f (path TEXT PRIMARY KEY, stamp TEXT, doc BLOB)")
            self.db.execute("CREATE TABLE IF NOT EXISTS d (path TEXT PRIMARY KEY, stamp TEXT, seconds REAL)")
            self.db.commit()
        self.pending = 0

    @staticmethod
    def stamp(path: str) -> str:
        st = os.stat(path)
        return f"{VERSION}|{st.st_mtime_ns}|{st.st_size}"

    def get(self, path: str) -> list[Features] | None:
        try:
            stamp = self.stamp(path)
        except OSError:
            return None
        with self.lock:
            row = self.db.execute("SELECT stamp, doc FROM f WHERE path = ?", (path,)).fetchone()
        if not row or row[0] != stamp:
            return None
        try:
            doc = json.loads(row[1])
            out = []
            for d in doc:
                v = np.frombuffer(bytes.fromhex(d["v"]), np.float16).astype(np.float32).reshape(-1, 512)
                out.append(Features(v[0], v[1:], [tuple(b) for b in d["b"]], bool(d.get("p"))))
            return out
        except (ValueError, KeyError, IndexError):
            return None

    def put(self, path: str, feats: list[Features]) -> None:
        try:
            stamp = self.stamp(path)
        except OSError:
            return
        doc = json.dumps([{"v": np.vstack([f.whole[None], f.crops]).astype(np.float16).tobytes().hex(), "b": f.boxes,
                           **({"p": 1} if f.partial else {})} for f in feats])
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO f (path, stamp, doc) VALUES (?, ?, ?)", (path, stamp, doc))
            self.pending += 1
            if self.pending >= 50:
                self.db.commit()
                self.pending = 0

    def flush(self) -> None:
        with self.lock:
            self.db.commit()
            self.pending = 0

    def length(self, path: str) -> float | None:
        """A video's length in seconds — read once and kept while the file is the same; None when it can't be told."""
        try:
            stamp = self.stamp(path)
        except OSError:
            return None
        with self.lock:
            row = self.db.execute("SELECT stamp, seconds FROM d WHERE path = ?", (path,)).fetchone()
        if row and row[0] == stamp:
            return row[1] if row[1] and row[1] > 0 else None
        seconds = video_length(path)
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO d (path, stamp, seconds) VALUES (?, ?, ?)", (path, stamp, seconds or 0))
            self.pending += 1
        return seconds


def video_length(path: str) -> float | None:
    try:
        import media_info
        return media_info.video_duration(path)
    except Exception:  # noqa: BLE001 — a video that can't be read has no length to go by
        return None


# ----------------------------------------------------------------------------- references

class References:
    """What a picture is compared with: the shipped reference pictures (as numbers), what the person has confirmed
    or turned down (`Learnt`), and the words. Whole pictures are compared with whole pictures, bodies with bodies."""

    def __init__(self, learnt: "Learnt | None" = None, without: set[str] | None = None) -> None:
        """`without`: source ids (outfit_refs_sources.json) left out — only for measuring (§6cg-2): a photo is
        never judged with itself among the references."""
        doc = np.load(str(refs_path()), allow_pickle=False)
        vectors = doc["vectors"].astype(np.float32)
        labels = [str(x) for x in doc["labels"]]
        whole = doc["whole"].astype(bool)
        notes = [str(x) for x in doc["notes"]] if "notes" in doc.files else [""] * len(labels)
        if without and "sources" in doc.files:
            keep = np.array([str(x) not in without for x in doc["sources"]])
            vectors, whole = vectors[keep], whole[keep]
            labels = [x for x, k in zip(labels, keep) if k]
            notes = [x for x, k in zip(notes, keep) if k]
        extra_v, extra_l, extra_w = learnt.rows() if learnt is not None else (np.zeros((0, 512), np.float32), [], [])
        self.learnt = len(extra_l)
        self.sets = {}
        self.notes: dict[bool, list[str]] = {}
        self.models: dict[bool, tuple[np.ndarray, np.ndarray]] = {}
        for kind in (True, False):
            v = [vectors[i] for i in range(len(labels)) if whole[i] == kind] + \
                [extra_v[i] for i in range(len(extra_l)) if extra_w[i] == kind]
            lab = [labels[i] for i in range(len(labels)) if whole[i] == kind] + \
                  [extra_l[i] for i in range(len(extra_l)) if extra_w[i] == kind]
            self.sets[kind] = (np.array(v, np.float32).reshape(-1, 512), lab)
            self.notes[kind] = [notes[i] for i in range(len(labels)) if whole[i] == kind] + \
                               ["" for i in range(len(extra_l)) if extra_w[i] == kind]
            shipped = sum(1 for i in range(len(labels)) if whole[i] == kind)
            weights = np.array([1.0] * shipped + [LEARNT_WEIGHT] * (len(lab) - shipped), np.float32)
            self.models[kind] = _train(self.sets[kind][0], lab, weights)

    def variant(self, f: np.ndarray, whole: bool, key: str) -> str:
        """Which version of an outfit a row of numbers is most like ("blue and gold", "scalloped blue"…): the note
        of its nearest reference of that outfit that has one — when that reference is close enough to mean it."""
        R, labels = self.sets[whole]
        notes = self.notes[whole]
        idx = [i for i, lab in enumerate(labels) if lab == key and notes[i]]
        if not idx:
            return ""
        s = R[idx] @ f
        j = int(np.argmax(s))
        best = notes[idx[j]]
        rest = max((float(s[i]) for i in range(len(idx)) if notes[idx[i]] != best), default=0.0)
        # the numbers hardly tell the colours apart (three versions tie at 0.91 for one photo): a version is named
        # only when one clearly leads — otherwise saying nothing is the true answer
        return best if float(s[j]) >= VARIANT_NEAR and float(s[j]) - rest >= VARIANT_LEAD else ""

    def reading(self, f: np.ndarray, whole: bool) -> dict[str, float]:
        """How much one row of numbers is each outfit (0–1 each): the classifier's answer, less when even the
        nearest reference isn't much like it (a picture of a kind never seen)."""
        Wt, b = self.models[whole]
        z = (f * PROBE_SCALE) @ Wt + b
        p = np.exp(z - z.max())
        p /= p.sum()
        R, labels = self.sets[whole]
        near = float((R @ f).max()) if len(labels) else 0.0
        familiar = min(1.0, max(0.0, (near - FAMILIAR[0]) / (FAMILIAR[1] - FAMILIAR[0])))
        return {k: float(p[CLASSES.index(k)]) * familiar for k in KEYS}


def _train(X: np.ndarray, labels: list[str], weights: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Softmax regression (numpy, a fraction of a second): rows of numbers → which of `CLASSES`. Rarer classes and
    the person's answers weigh more; `PROBE_C` keeps it from fitting the references too closely."""
    k = len(CLASSES)
    if not len(labels):
        return np.zeros((512, k), np.float32), np.zeros(k, np.float32)
    y = np.array([CLASSES.index(x) if x in CLASSES else k - 1 for x in labels])
    n = len(y)
    count = np.bincount(y, minlength=k).astype(np.float32)
    sample = (count.max() / np.maximum(count, 1)) ** CLASS_POWER
    sample = sample[y] * weights
    sample /= sample.mean()
    target = np.eye(k, dtype=np.float32)[y]
    Xs = X * PROBE_SCALE
    Wt, b = np.zeros((X.shape[1], k), np.float32), np.zeros(k, np.float32)
    mW, mb = np.zeros_like(Wt), np.zeros_like(b)
    for _ in range(PROBE_STEPS):
        z = Xs @ Wt + b
        z -= z.max(1, keepdims=True)
        p = np.exp(z)
        p /= p.sum(1, keepdims=True)
        g = (p - target) * sample[:, None] / n
        mW = 0.9 * mW + (Xs.T @ g + Wt / (PROBE_C * n))
        mb = 0.9 * mb + g.sum(0)
        Wt -= 0.5 * mW
        b -= 0.5 * mb
    return Wt, b


def refs_path() -> Path:
    return HERE / "outfit_refs.npz"


class Learnt:
    """The person's answers as references, on the Mac: a confirmed photo's rows for its outfit, a turned-down one's
    as "other". Kept by path so an answer changed or taken back replaces what was learnt from it."""

    def __init__(self) -> None:
        self.path = folder() / "learnt.json"
        try:
            self.doc = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.doc = {}

    def put(self, path: str, outfit: str, value: bool | None, feats: list[Features]) -> None:
        key = f"{outfit}|{path}"
        if value is None or not feats:
            self.doc.pop(key, None)
            return
        f = feats[0] if len(feats) == 1 else max(feats, key=lambda x: len(x.crops))     # (a video: its fullest frame)
        rows = [{"w": True, "v": f.whole.astype(np.float16).tobytes().hex()}] + \
               [{"w": False, "v": c.astype(np.float16).tobytes().hex()} for c in f.crops]
        self.doc[key] = {"label": outfit if value else OTHER, "rows": rows}

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".part")
            tmp.write_text(json.dumps(self.doc), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    def rows(self) -> tuple[np.ndarray, list[str], list[bool]]:
        v, labels, whole = [], [], []
        for entry in self.doc.values():
            for r in entry.get("rows") or []:
                try:
                    v.append(np.frombuffer(bytes.fromhex(r["v"]), np.float16).astype(np.float32))
                except (ValueError, KeyError):
                    continue
                labels.append(str(entry.get("label") or OTHER))
                whole.append(bool(r.get("w")))
        return np.array(v, np.float32).reshape(-1, 512), labels, whole

    def count(self) -> int:
        return len(self.doc)

    def forget(self) -> None:
        self.doc = {}
        self.save()


# ----------------------------------------------------------------------------- which tour

def tour_of(path: str, taken: float | None = None, under: str = "") -> tuple[str, str]:
    """(the tour a file is from, how that's known) — by its folders' and its own name (below `under`), else by its
    date being inside a tour's run; ("", "") when neither says."""
    rel = os.path.relpath(path, under) if under else path
    text = rel.replace(os.sep, " / ")
    hits = [t for t, pat in TOUR_WORDS.items() if pat.search(text)]
    if len(hits) == 1:
        return hits[0], "its folder or name"
    if taken:
        when = datetime.fromtimestamp(taken)
        for t, (a, b) in TOURS.items():
            if a <= when <= b:
                return t, "its date"
    return "", ""


# ----------------------------------------------------------------------------- one file

@dataclass
class Finding:
    path: str
    outfit: str                                  # an OUTFITS key
    score: float                                 # 0–1
    why: str = ""
    box: tuple[float, float, float, float] | None = None    # the body it was read from, fractions (None: the whole picture)
    video: bool = False
    others: dict = field(default_factory=dict)   # the other outfits' scores (for the report)
    variant: str = ""                            # which version of the outfit ("blue and gold"…), when a reference says

    @property
    def band(self) -> str:
        return "sure" if self.score >= SURE else "likely" if self.score >= LIKELY else "check"


def score(feats: Features, refs: References) -> tuple[dict[str, float], dict[str, tuple | None]]:
    """({outfit: 0–1}, {outfit: the body it was read from}) for one picture: the whole picture's reading and its
    best body's, half each — a body alone can be a dancer's, a whole picture alone only the stage."""
    whole = refs.reading(feats.whole, True)
    per_crop = [refs.reading(c, False) for c in feats.crops]
    out, where = {}, {}
    for k in KEYS:
        if per_crop:
            i = max(range(len(per_crop)), key=lambda j: per_crop[j][k])
            out[k] = 0.5 * (whole[k] + per_crop[i][k])
            where[k] = feats.boxes[i] if i < len(feats.boxes) else None
        else:
            out[k] = whole[k] * NO_BODY
            where[k] = None
    return out, where


def judge(path: str, feats: list[Features], refs: References, tour: tuple[str, str] = ("", "")) -> Finding | None:
    """What a file (its picture, or a video's frames) shows, or None when no outfit reaches `CHECK`."""
    video = len(feats) > 1 or os.path.splitext(path)[1].lower() in VIDEO_EXTS
    per = [score(f, refs) for f in feats]
    if not per:
        return None
    totals: dict[str, float] = {}
    where = {}
    for k in KEYS:
        vals = sorted((p[0][k] for p in per), reverse=True)
        # a video is the outfit two of its frames agree on (one frame alone counts for less)
        totals[k] = vals[0] if len(vals) == 1 else 0.5 * (vals[0] + vals[1])
        best = max(range(len(per)), key=lambda i: per[i][0][k])
        where[k] = per[best][1][k]
    said, how = tour
    notes = []
    if said:
        named = how != "its date"
        for k in KEYS:
            if BY_KEY[k].tour != said:
                if named:
                    totals[k] = 0.0              # named for the other tour: it can't be this outfit
            elif totals[k] >= CHECK * 0.8 and sum(1 for o in OUTFITS if o.tour == said) == 1:
                # the tour's only outfit here (the Reputation tour's): the tour being known speaks for it. Not so
                # for the Eras Tour — most photos in an "Eras Tour" folder show its *other* outfits, and the boost
                # had pushed a wrong one (an orange two-piece read as Lover) to the edge of Sure.
                # A name is the person's (or the album's) word; a date may only be when the file was saved.
                totals[k] = min(1.0, totals[k] * 1.15 + 0.03) if named else min(1.0, totals[k] * 1.06)
        notes.append(f"{'The Eras Tour' if said == 'eras' else 'the Reputation Stadium Tour'} by {how}")
    k = max(totals, key=totals.get)
    if totals[k] < CHECK:
        return None
    second = max((v for kk, v in totals.items() if kk != k), default=0.0)
    notes.insert(0, f"looks like the {BY_KEY[k].name} ({totals[k] * 100:.0f}%)" +
                 (f"; next {second * 100:.0f}%" if second >= CHECK * 0.6 else ""))
    best = max(range(len(per)), key=lambda i: per[i][0][k])
    f = feats[best]
    variant = ""
    if where[k] is not None and where[k] in f.boxes:
        variant = refs.variant(f.crops[f.boxes.index(where[k])], False, k)
    variant = variant or refs.variant(f.whole, True, k)
    if variant:
        notes.insert(1, f"most like the {variant} one")
    if video:
        notes.append(f"{len(feats)} frames looked at")
    return Finding(path, k, float(totals[k]), "; ".join(notes), where[k], video,
                   {kk: round(v, 3) for kk, v in totals.items()}, variant)


def open_upright(path: str):
    import faces
    return faces.open_upright(path, DECODE)


def frames_of(video: str, stop: Callable[[], bool] = lambda: False) -> list:
    """`FRAMES` pictures of a video, evenly spread (one from the middle of a very short one)."""
    import frame_export
    import media_info
    length = media_info.video_duration(video) or 0
    moments = [length * (i + 0.5) / FRAMES for i in range(FRAMES)] if length > 2 else [max(0.0, length / 2)]
    out = []
    for t in moments:
        if stop():
            return []
        im = frame_export.frame_image(video, t, longest=DECODE, near=length >= NEAR_FROM)
        if im is not None:
            im.thumbnail((DECODE, DECODE))
            out.append(im)
    return out


def pictures_of(path: str, stop: Callable[[], bool] = lambda: False) -> list:
    """A file's pictures: a photo's one, a video's `FRAMES` frames."""
    if os.path.splitext(path)[1].lower() in VIDEO_EXTS:
        return frames_of(path, stop)
    return [open_upright(path)]


def prepare_file(path: str, kept: Kept | None = None, stop: Callable[[], bool] = lambda: False):
    """A file made ready for the model — everything but the model itself, so many files can be at this at once:
    ("kept", features) when the file hasn't changed since it was last read, else ("new", [(pictures, boxes) for a
    photo's one picture or each of a video's frames]); None for what can't be read."""
    if kept is not None:
        got = kept.get(path)
        if got is not None:
            return "kept", got
    try:
        made = [prepared(im) for im in pictures_of(path, stop)]
    except Missing:
        raise
    except Exception:  # noqa: BLE001 — a file that can't be read just isn't looked at
        return None
    return ("new", made) if made else None


def finish(made: list, vectors: np.ndarray) -> list[Features]:
    """`prepare_file`'s "new" pictures and the model's rows for them, in order → the file's features."""
    out, i = [], 0
    for x, boxes in made:
        v = vectors[i:i + len(x)]
        i += len(x)
        out.append(Features(v[0], v[1:], boxes))
    return out


def read_file(path: str, kept: Kept | None = None, stop: Callable[[], bool] = lambda: False) -> list[Features]:
    """A file's features: a photo's one picture, a video's `FRAMES` frames. Kept from the last time when the file
    hasn't changed. [] for what can't be read."""
    got = prepare_file(path, kept, stop)
    if got is None:
        return []
    if got[0] == "kept":
        return got[1]
    out = finish(got[1], Engine(session()).run(np.concatenate([x for x, _b in got[1]])))
    if kept is not None and out:
        kept.put(path, out)
    return out


def same_file_key(path: str) -> str:
    """A path as two lists of the same files can be compared by (a walk gives a Mac's names decomposed, the tag
    file keeps them composed)."""
    return unicodedata.normalize("NFC", os.path.abspath(path))


def settled(tagged: Iterable[tuple[str, list[str]]], turned_down: dict[str, Iterable[str]]) -> set[str]:
    """The files (as `same_file_key`s) that already carry an outfit's own tag — its first: "Lover Bodysuit", …,
    "Reputation Tour" — and so have nothing left to be asked. One the person turned down for that very outfit is
    not settled while the tag is still on it: Tag has yet to take it off. `tagged` = (path, its tags);
    `turned_down` = outfit → the paths answered No."""
    own = {o.tags[0].casefold(): o.key for o in OUTFITS}
    no = {k: {same_file_key(p) for p in paths} for k, paths in turned_down.items()}
    out: set[str] = set()
    for path, tags in tagged:
        key = same_file_key(path)
        for t in tags:
            k = own.get(t.casefold())
            if k is not None and key not in no.get(k, ()):
                out.add(key)
                break
    return out


KINDS = ("both", "photos", "videos")


@dataclass
class LeaveOut:
    """What a Find passes over, by the person's choice (kept by folder on the Mac — `leave_out_of`): subfolders
    and single videos (paths relative to the folder looked at), videos longer than so many minutes, and videos
    dated outside a span of days ("2024-05-01"; a video's date is when it was taken, else its file's)."""
    folders: list[str] = field(default_factory=list)
    videos: list[str] = field(default_factory=list)
    longer: float | None = None                       # minutes
    since: str = ""
    until: str = ""

    def any(self) -> bool:
        return bool(self.folders or self.videos or self.longer or self.since or self.until)

    def timed(self) -> bool:
        """Does it take reading the videos (their lengths, their dates) to apply?"""
        return bool(self.longer or self.since or self.until)

    def span(self) -> tuple[float | None, float | None]:
        """The dates as times: from the first day's start to the last day's end."""
        def at(day: str, end: bool) -> float | None:
            try:
                d = datetime.strptime(day, "%Y-%m-%d")
            except ValueError:
                return None
            return d.timestamp() + (86400 if end else 0)
        return at(self.since, False), at(self.until, True)

    def why(self, seconds: float | None, taken: float | None) -> str:
        """"long" / "date" when a video of this length and date is passed over, else ""."""
        if self.longer and seconds is not None and seconds > self.longer * 60:
            return "long"
        lo, hi = self.span()
        if taken is not None and ((lo is not None and taken < lo) or (hi is not None and taken >= hi)):
            return "date"
        return ""

    def summary(self) -> str:
        """"2 folders, 3 videos, videos over 20 min" — "" when nothing is left out."""
        parts = []
        if self.folders:
            parts.append(f"{len(self.folders):,} folder{'' if len(self.folders) == 1 else 's'}")
        if self.videos:
            parts.append(f"{len(self.videos):,} video{'' if len(self.videos) == 1 else 's'}")
        if self.longer:
            parts.append(f"videos over {self.longer:g} min")
        if self.since and self.until:
            parts.append(f"videos not from {self.since} to {self.until}")
        elif self.since:
            parts.append(f"videos before {self.since}")
        elif self.until:
            parts.append(f"videos after {self.until}")
        return ", ".join(parts)


def rel_key(path: str, root: str) -> str:
    """A path as `LeaveOut` keeps it: relative to the folder looked at, composed, "/" between names."""
    return unicodedata.normalize("NFC", os.path.relpath(path, root)).replace(os.sep, "/")


def _leave_file() -> Path:
    return folder() / "leave-out.json"


def leave_out_of(root: str) -> LeaveOut:
    try:
        got = json.loads(_leave_file().read_text()).get(same_file_key(root)) or {}
        return LeaveOut(folders=[str(x) for x in got.get("folders", [])], videos=[str(x) for x in got.get("videos", [])],
                        longer=float(got["longer"]) if got.get("longer") else None,
                        since=str(got.get("since") or ""), until=str(got.get("until") or ""))
    except (OSError, ValueError, TypeError, AttributeError):
        return LeaveOut()


def keep_leave_out(root: str, rules: LeaveOut) -> None:
    path = _leave_file()
    try:
        doc = json.loads(path.read_text())
        if not isinstance(doc, dict):
            doc = {}
    except (OSError, ValueError):
        doc = {}
    key = same_file_key(root)
    if rules.any():
        doc[key] = {"folders": sorted(rules.folders), "videos": sorted(rules.videos), "longer": rules.longer,
                    "since": rules.since, "until": rules.until}
    else:
        doc.pop(key, None)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=1))
        os.replace(tmp, path)
    except OSError:
        pass


def files_under(root: str, videos: bool | str = True, stop: Callable[[], bool] = lambda: False,
                leave: LeaveOut | None = None) -> list[str]:
    """The photos and videos under `root`. `videos`: "both" / "photos" / "videos" (True and False = both, photos).
    A subfolder `leave` names isn't gone into at all, and a video it names isn't listed."""
    kinds = videos if isinstance(videos, str) else ("both" if videos else "photos")
    wanted = (PHOTO_EXTS if kinds != "videos" else set()) | (VIDEO_EXTS if kinds != "photos" else set())
    no_dirs = set(leave.folders) if leave else set()
    no_videos = set(leave.videos) if leave else set()
    out = []
    for base, dirs, names in os.walk(root):
        if stop():
            break
        dirs[:] = sorted(d for d in dirs if not d.startswith(".")
                         and not (no_dirs and rel_key(os.path.join(base, d), root) in no_dirs))
        for n in sorted(names):
            ext = os.path.splitext(n)[1].lower()
            if n.startswith(".") or ext not in wanted:
                continue
            if no_videos and ext in VIDEO_EXTS and rel_key(os.path.join(base, n), root) in no_videos:
                continue
            out.append(os.path.join(base, n))
    return out


def by_the_clock(paths: list[str], leave: LeaveOut, kept: Kept | None, taken: Callable[[str], float | None],
                 stop: Callable[[], bool] = lambda: False) -> tuple[list[str], dict[str, int]]:
    """`paths` without the videos `leave` passes over for their length or date, and how many of each
    ({"long": n, "date": n}). Lengths are read several at once and kept; a video whose length can't be told
    is looked at."""
    from concurrent.futures import ThreadPoolExecutor
    videos = [p for p in paths if os.path.splitext(p)[1].lower() in VIDEO_EXTS]
    if not videos or not leave.timed():
        return paths, {}
    lengths: dict[str, float | None] = {}
    if leave.longer:
        read = kept.length if kept is not None else video_length
        with ThreadPoolExecutor(8, thread_name_prefix="outfits-lengths") as pool:
            for p, seconds in zip(videos, pool.map(lambda p: None if stop() else read(p), videos)):
                lengths[p] = seconds
        if kept is not None:
            kept.flush()
    dated = bool(leave.since or leave.until)
    out_of: dict[str, int] = {}
    gone = set()
    for p in videos:
        if stop():
            break
        why = leave.why(lengths.get(p), None)
        if not why and dated:
            why = leave.why(None, taken(p))
        if why:
            gone.add(p)
            out_of[why] = out_of.get(why, 0) + 1
    return [p for p in paths if p not in gone], out_of


def workers_for(engine_name: str = "") -> int:
    """How many files are made ready at once. With the model on the processor it takes most of the cores itself;
    on the graphics chip the cores are all free for opening photos."""
    fast, total = cores()
    return max(2, min(12, total - 1 if "graphics" in engine_name else max(2, total // 2)))


def scan(root: str, refs: References, kept: Kept | None = None, videos: bool | str = True,
         taken: Callable[[str], float | None] = lambda _p: None,
         progress: Callable[[int, int, int], None] = lambda done, total, found: None,
         found: Callable[[Finding], None] = lambda f: None, stop: Callable[[], bool] = lambda: False,
         note: Callable[[str], None] = lambda _t: None, skip: Callable[[str], bool] | None = None,
         left_out: Callable[[int], None] = lambda _n: None, workers: int | None = None,
         use: Engine | None = None, cut: float = SKIP_BODIES, leave: LeaveOut | None = None,
         passed_over: Callable[[dict], None] = lambda _d: None) -> list[Finding]:
    """Every photo and / or video under `root` looked at (`videos`: "both" / "photos" / "videos"); the ones showing
    an outfit, most sure first. Files `skip` says yes to aren't read at all (the window's "already tagged" —
    `left_out` is told how many). `leave`: the subfolders and videos the person has chosen to pass over, and
    videos by length and date (`passed_over` is told how many went for being long, or for their date).

    **Side by side**: `workers` threads open the files and make their pictures ready (Pillow, ffmpeg and the face
    finder all work outside Python's lock); this thread alone puts pictures through the model, `BATCH` at a time,
    and judges. **In two steps**: a picture goes through whole first, and only one that reads at least `cut` for
    some outfit has its bodies found and read as well — the rest (most of a mixed folder) are done at half the
    work, and kept as `partial` so a later, wiser look can go back for the bodies. `cut` 0 = bodies always.
    What a file comes to doesn't depend on which others it shared a batch with."""
    import queue
    note("Listing the folder…")
    paths = files_under(root, videos, stop, leave)
    if skip is not None:
        wanted = [p for p in paths if not skip(p)]
        left_out(len(paths) - len(wanted))
        paths = wanted
    if leave is not None and leave.timed() and paths:
        note("Checking the videos' lengths and dates…")
        paths, gone = by_the_clock(paths, leave, kept, taken, stop)
        passed_over(gone)
    out: list[Finding] = []
    if not paths:
        note("Nothing to look at.")
        return out
    eng = use or engine(note)
    began = time.monotonic()
    n_workers = max(1, min(workers or workers_for(eng.name), len(paths)))
    todo = iter(paths)
    todo_lock = threading.Lock()
    ready: queue.Queue = queue.Queue(maxsize=max(2 * BATCH, 4 * n_workers))    # full → the workers wait for the model
    second: queue.SimpleQueue = queue.SimpleQueue()      # work handed back: a picture's bodies, or a file over again
    halt, all_done = threading.Event(), threading.Event()
    halted = lambda: halt.is_set() or stop()  # noqa: E731
    none = np.zeros((0, 512), np.float32)

    def give(item) -> None:
        while not halt.is_set():
            try:
                ready.put(item, timeout=0.25)
                return
            except queue.Full:
                continue

    def do(job):
        kind, path = job[0], job[1]
        try:
            if kind == "first":
                if kept is not None:
                    got = kept.get(path)
                    if got is not None:
                        return "kept", path, got
                ims = pictures_of(path, halted)
                if not ims:
                    return "fail", path
                if cut <= 0:
                    return "full", path, [prepared(im) for im in ims]
                return "whole", path, ims, np.stack([_prepare(im) for im in ims]).astype(np.float32)
            if kind == "bodies":
                return "bodies", path, {i: bodies_ready(im) for i, im in job[2]}
            ims = pictures_of(path, halted)                                    # "full": the file over again
            return ("full", path, [prepared(im) for im in ims]) if ims else ("fail", path)
        except Missing:
            raise
        except Exception:  # noqa: BLE001 — a file that can't be read just isn't looked at
            return "fail", path

    def work() -> None:
        try:
            while not halted():
                try:
                    job = second.get_nowait()                                  # what's begun is finished first
                except queue.Empty:
                    with todo_lock:
                        path = next(todo, None)
                    if path is None:
                        if all_done.wait(0.1):
                            break
                        continue
                    job = ("first", path)
                give(do(job))
        except BaseException as e:  # noqa: BLE001 — told to the one place that can raise it (Missing: no models)
            give(("error", e))

    threads = [threading.Thread(target=work, daemon=True, name=f"outfits-ready-{i}") for i in range(n_workers)]
    for t in threads:
        t.start()
    done = 0
    for_model: list[tuple[np.ndarray, Callable[[np.ndarray], None]]] = []
    flight: dict[str, tuple[np.ndarray, dict]] = {}       # a file between its two steps: its whole pictures' rows

    def top(whole: np.ndarray) -> float:
        got = refs.reading(whole, True)
        return max(got[k] for k in KEYS)

    def settle(path: str, feats: list[Features], keep: bool = False) -> None:
        nonlocal done
        done += 1
        if feats:
            if keep and kept is not None:
                kept.put(path, feats)
            f = judge(path, feats, refs, tour_of(path, taken(path), root))
            if f is not None:
                out.append(f)
                found(f)
        if done % 5 == 0 or done == len(paths):
            progress(done, len(paths), len(out))
        if done % 200 == 0 and kept is not None:
            kept.flush()

    def after_whole(path: str, ims: list, v: np.ndarray) -> None:
        need = [i for i in range(len(ims)) if top(v[i]) >= cut]
        if not need:
            settle(path, [Features(v[i], none, [], True) for i in range(len(ims))], keep=True)
        else:
            flight[path] = (v, {})
            second.put(("bodies", path, [(i, ims[i]) for i in need]))

    def after_bodies(path: str, parts: dict, v: np.ndarray) -> None:
        whole, _ = flight.pop(path)
        feats, at = [], 0
        for i in range(len(whole)):
            if i in parts:
                x, boxes = parts[i]
                feats.append(Features(whole[i], v[at:at + len(x)], boxes))
                at += len(x)
            else:
                feats.append(Features(whole[i], none, [], True))
        settle(path, feats, keep=True)

    def take(item) -> None:
        kind, path = item[0], item[1]
        if kind == "error":
            raise path
        if kind == "fail":
            flight.pop(path, None)
            settle(path, [])
        elif kind == "kept":
            feats = item[2]
            if any(f.partial and (cut <= 0 or top(f.whole) >= cut) for f in feats):
                second.put(("full", path))                                     # it reads differently now: the bodies too
            else:
                settle(path, feats)
        elif kind == "full":
            made = item[2]
            for_model.append((np.concatenate([x for x, _b in made]), lambda v, p=path, m=made: settle(p, finish(m, v), keep=True)))
        elif kind == "whole":
            for_model.append((item[3], lambda v, p=path, ims=item[2]: after_whole(p, ims, v)))
        elif kind == "bodies":
            parts = item[2]
            xs = [parts[i][0] for i in sorted(parts) if len(parts[i][0])]
            if xs:
                for_model.append((np.concatenate(xs), lambda v, p=path, parts=parts: after_bodies(p, parts, v)))
            else:
                after_bodies(path, parts, none)

    def put_through() -> None:
        if not for_model:
            return
        batch = list(for_model)
        for_model.clear()
        vectors = eng.run(np.concatenate([x for x, _fn in batch]))
        at = 0
        for x, fn in batch:
            fn(vectors[at:at + len(x)])
            at += len(x)

    try:
        while done < len(paths) and not stop():
            try:
                item = ready.get(timeout=0.2)
            except queue.Empty:
                put_through()                                                  # nothing arriving: what's waiting goes
                if not for_model and ready.empty() and not any(t.is_alive() for t in threads):
                    break
                continue
            take(item)
            if sum(len(x) for x, _fn in for_model) >= BATCH:
                put_through()
    finally:
        halt.set()
        all_done.set()
        for t in threads:
            t.join(timeout=5)
        if kept is not None:
            kept.flush()
    took = time.monotonic() - began
    note(f"Looked at {done:,} file{'' if done == 1 else 's'} in {took:.0f} s"
         + (f" ({done / took:.1f} a second, on {eng.name})." if took > 1 else "."))
    out.sort(key=lambda f: -f.score)
    return out
