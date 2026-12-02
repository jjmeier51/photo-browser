"""Find Jersey Number — the photos in a folder of someone wearing a number (27 to start with), each with how sure
the finding is and why; the window is `jersey_window.py`.

**Three kinds of evidence**, each with its own weight, combined (`score`):

* **The caption** says it — "Nebraska outside hitter Harper Murray #27", "No. 27", "(27)" (`says_number`). Team
  photographers write numbers into their captions, and the Nebraska Volleyball downloader keeps or fills them in,
  so on a folder like that this is the strongest and most common evidence there is.
* **A name the captions tie to the number.** "Harper Murray #27" in one caption teaches that Harper Murray wears 27
  (`names_for`), so a caption that only names her ("Harper Murray serves…") counts too, a little less — the person
  is in the photo, though the number may not be showing. Names can also be typed in the window.
* **The picture**: the number read on a jersey (`PictureReader` — PaddleOCR's open text models through onnxruntime,
  downloaded once and checked; and, on the Mac, Apple's own text recognition through `ocr_helper.swift`, which reads
  shirt numbers better). Reading a number off a moving, creased shirt is hard: a clean "27" counts for a lot, a
  part of one ("7" beside a creased "2", "Z7") only puts the photo up for checking.

**Confidence** is 0–1 (`combine`: 1 − the product of what each piece of evidence leaves unexplained), shown as a
percentage, and banded: **Sure** (≥ 85%), **Likely** (≥ 60%), **Check** (≥ 15%) — the Check ones are for the person to
confirm or turn down, one by one, before anything is tagged. Nothing is tagged without the person pressing Tag.

**Speed**: captions are read for every photo first (a few milliseconds each). The pictures are read only for photos
the captions haven't already settled, two at a time, and what was read is kept (facts store "jersey-read", by path
and modified time, with the reader's version) so a second look at the folder is quick.
"""

from __future__ import annotations

import csv
import hashlib
import html
import json
import math
import os
import re
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

import app_identity

VERSION = "ppocr4-1"             # stamped on what's kept: another reader, read again
SURE, LIKELY, CHECK = 0.85, 0.60, 0.15
PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".tif", ".tiff", ".avif"}
MODELS = {
    "det": {"file": "ch_PP-OCRv4_det_infer.onnx", "bytes": 4_745_517,
            "sha256": "d2a7720d45a54257208b1e13e36a8479894cb74155a5efe29462512d42f49da9",
            "url": "https://huggingface.co/SWHL/RapidOCR/resolve/main/PP-OCRv4/ch_PP-OCRv4_det_infer.onnx",
            "what": "PaddleOCR text finder (Apache-2.0)"},
    "rec": {"file": "ch_PP-OCRv4_rec_infer.onnx", "bytes": 10_857_958,
            "sha256": "48fc40f24f6d2a207a2b1091d3437eb3cc3eb6b676dc3ef9c37384005483683b",
            "url": "https://huggingface.co/SWHL/RapidOCR/resolve/main/PP-OCRv4/ch_PP-OCRv4_rec_infer.onnx",
            "what": "PaddleOCR text reader (Apache-2.0)"},
}
LOOKALIKE = str.maketrans({"Z": "2", "z": "2", "T": "7", "O": "0", "o": "0", "I": "1", "l": "1", "S": "5", "B": "8"})


# ----------------------------------------------------------------------------- captions

def _heic() -> None:
    """HEIC with Pillow, when it can (batch_crop registers it on import)."""
    try:
        __import__("batch_crop")
    except ImportError:
        pass


def caption_of(path: str) -> str:
    """The words written into a photo — EXIF ImageDescription, IPTC Caption-Abstract, XMP description — read with
    Pillow (no ExifTool: this runs for every photo in a folder)."""
    try:
        from PIL import Image, IptcImagePlugin
        _heic()
        found: list[str] = []
        with Image.open(path) as im:
            desc = im.getexif().get(0x010E)
            if isinstance(desc, bytes):
                desc = desc.decode("utf-8", "replace")
            if desc:
                found.append(str(desc))
            try:
                iptc = IptcImagePlugin.getiptcinfo(im) or {}
                raw = iptc.get((2, 120))
                if isinstance(raw, list):
                    raw = raw[0]
                if raw:
                    found.append(raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw))
            except Exception:  # noqa: BLE001 — a picture without IPTC
                pass
            xmp = im.info.get("xmp") or im.info.get("XML:com.adobe.xmp") or b""
            if isinstance(xmp, bytes):
                xmp = xmp.decode("utf-8", "replace")
            for m in re.finditer(r"<dc:description>(.*?)</dc:description>", xmp or "", re.S):
                found += [re.sub(r"<[^>]+>", " ", li) for li in re.findall(r"<rdf:li[^>]*>(.*?)</rdf:li>", m.group(1), re.S)]
        out, seen = [], set()
        for t in found:
            t = " ".join(html.unescape(t).split())     # XMP writes a line break as &#xA;: the same words as EXIF's
            if t and t.casefold() not in seen:
                seen.add(t.casefold())
                out.append(t)
        return " · ".join(out)
    except Exception:  # noqa: BLE001 — a file that can't be opened has no caption
        return ""


def _num(number: str) -> str:
    return re.escape(str(number).strip().lstrip("#"))


def says_number(text: str, number: str) -> str:
    """The bit of `text` that gives the number as someone's — "#27", "No. 27", "number 27", "(27)", "jersey 27" — or
    "". A bare "27" (a score, an age, a date) isn't taken."""
    n = _num(number)
    m = re.search(rf"(?:#\s?|\bNo\.?\s?|\bnumber\s|\bjersey\s(?:No\.?\s?|#\s?)?|\()({n})(?![\d])\)?", text, re.I)
    if not m:
        return ""
    a, b = max(0, m.start() - 40), min(len(text), m.end() + 10)
    return ("…" if a else "") + text[a:b].strip() + ("…" if b < len(text) else "")


NAME = r"((?:[A-Z][\w'’\-]+|[A-Z]\.)(?:\s+(?:[A-Z][\w'’\-]+|[A-Z]\.)){1,2})"


def names_for(text: str, number: str) -> list[str]:
    """The names a caption gives the number to: "Harper Murray #27", "Harper Murray (27)", "#27 Harper Murray"."""
    n = _num(number)
    out = []
    for pat in (rf"{NAME}\s*(?:,\s*)?(?:#\s?|No\.?\s?|\()\s*{n}(?!\d)", rf"(?:#|No\.?)\s?{n}(?!\d)\s*,?\s*{NAME}"):
        for m in re.finditer(pat, text):
            name = " ".join(m.group(1).split())
            words = name.split()
            # a team word in front ("Nebraska Harper Murray") is dropped by taking the last two words
            if len(words) == 3 and not words[0].endswith("."):
                name = " ".join(words[1:])
            if name not in out:
                out.append(name)
    return out


def names_in(text: str, names: Iterable[str]) -> list[str]:
    low = text.casefold()
    return [n for n in names if n and re.search(rf"(?<!\w){re.escape(n.casefold())}(?!\w)", low)]


# ----------------------------------------------------------------------------- evidence, scores

@dataclass
class Evidence:
    kind: str               # "caption" · "name" · "picture" · "partial"
    score: float            # what this alone would make of it, 0–1
    text: str               # for the report: the caption's words, the name, what was read
    box: tuple | None = None  # where in the picture (x, y, w, h as fractions of the upright picture)


@dataclass
class Finding:
    path: str
    evidence: list[Evidence] = field(default_factory=list)
    caption: str = ""
    decision: bool | None = None     # the person's word: True = it is, False = it isn't, None = not asked

    @property
    def score(self) -> float:
        return combine(e.score for e in self.evidence)

    @property
    def band(self) -> str:
        s = self.score
        return "sure" if s >= SURE else "likely" if s >= LIKELY else "check" if s >= CHECK else ""

    @property
    def tagged(self) -> bool:
        """Whether Tag takes it: the person's word, else Sure or Likely."""
        return self.decision if self.decision is not None else self.band in ("sure", "likely")

    def why(self) -> str:
        return "; ".join(f"{dict(caption='caption', name='named', picture='read', partial='maybe read')[e.kind]}: "
                         f"{e.text} ({e.score:.0%})" for e in sorted(self.evidence, key=lambda e: -e.score))

    def box(self) -> tuple | None:
        pics = [e for e in self.evidence if e.box]
        return max(pics, key=lambda e: e.score).box if pics else None


def combine(scores: Iterable[float]) -> float:
    left = 1.0
    for s in scores:
        left *= 1.0 - max(0.0, min(0.99, s))
    return round(1.0 - left, 4)


def from_caption(caption: str, number: str, names: Iterable[str]) -> list[Evidence]:
    out = []
    said = says_number(caption, number)
    if said:
        out.append(Evidence("caption", 0.97, f"“{said}”"))
    else:
        for name in names_in(caption, names):
            out.append(Evidence("name", 0.80, f"{name} (wears #{number.lstrip('#')} in other captions)"))
            break
    return out


def from_readings(readings: list[dict], number: str, source: str = "") -> list[Evidence]:
    """What the pictures' text says: the number read cleanly, the number inside a longer reading, or something that
    may be it ("Z7", a lone "7" beside a "2")."""
    n = str(number).strip().lstrip("#")
    out: list[Evidence] = []
    for r in readings:
        text, conf, box = str(r.get("t", "")).strip(), float(r.get("c", 0) or 0), r.get("b")
        bare = re.sub(r"[\s.,:;'\"]", "", text)
        box = tuple(box) if box else None
        label = f"“{text}” in the picture{source}"
        if bare == n:
            out.append(Evidence("picture", 0.50 + 0.42 * conf, label, box))
        elif n in bare and len(bare) <= len(n) + 2 and not re.search(rf"\d{n}|{n}\d", bare):
            out.append(Evidence("picture", 0.35 + 0.25 * conf, label, box))
        elif bare.translate(LOOKALIKE) == n:
            out.append(Evidence("partial", 0.20 + 0.15 * conf, label, box))
        elif len(n) == 2 and bare in (n[0], n[1]) and conf >= 0.8:
            out.append(Evidence("partial", 0.16, label, box))
    best: dict[str, Evidence] = {}                    # the same number read at two sizes is one piece of evidence
    for e in out:
        if e.kind not in best or e.score > best[e.kind].score:
            best[e.kind] = e
    return sorted(best.values(), key=lambda e: -e.score)


# ----------------------------------------------------------------------------- the picture readers

class Missing(Exception):
    """The text models (or onnxruntime) aren't there yet."""


def models_folder() -> Path:
    env = os.environ.get("PHOTO_BROWSER_OCR_MODELS")
    return Path(env) if env else app_identity.support() / "Text Models"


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
    """The text models, each checked against its published SHA-256 before it's kept. `OSError` with a sentence."""
    import net_fetch
    folder = models_folder()
    folder.mkdir(parents=True, exist_ok=True)
    for m in MODELS.values():
        dest = folder / m["file"]
        if dest.is_file():
            continue
        part = folder / (m["file"] + ".part")
        progress(f"Downloading the {m['what']}…")
        got, why = net_fetch.fetch_to_file(
            m["url"], {"User-Agent": "PhotoBrowser/1.0"}, str(part), limit=3600, stop=stop, min_bytes=1000,
            progress=lambda have, _t, m=m: progress(f"Downloading the {m['what']}… {have / 1e6:.1f} of "
                                                    f"{m['bytes'] / 1e6:.1f} MB"))
        if not got:
            raise OSError(f"The {m['what']} couldn't be downloaded: {why}.")
        if _sha256(part) != m["sha256"]:
            part.unlink(missing_ok=True)
            raise OSError(f"The {m['what']} that came down isn't the published file (its checksum differs) — it "
                          "wasn't kept.")
        os.replace(part, dest)


class PictureReader:
    """PaddleOCR (PP-OCRv4 mobile): the text finder marks where text is, the reader reads each place. Pure numpy +
    Pillow around onnxruntime. `read(path)` → [{"t": text, "c": confidence, "b": (x, y, w, h) fractions}]."""

    MEAN = (0.485, 0.456, 0.406)
    STD = (0.229, 0.224, 0.225)
    SIDES = (960, 1600)              # the finder's picture: the whole photo, then nearer — small numbers too

    def __init__(self) -> None:
        try:
            import numpy as np
            import onnxruntime as ort
        except ImportError as e:
            raise Missing("onnxruntime isn't installed") from e
        if not installed():
            raise Missing("the text models aren't downloaded")
        self.np = np
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 4) // 2))
        folder = models_folder()
        self.det = ort.InferenceSession(str(folder / MODELS["det"]["file"]), opts, providers=["CPUExecutionProvider"])
        self.rec = ort.InferenceSession(str(folder / MODELS["rec"]["file"]), opts, providers=["CPUExecutionProvider"])
        meta = self.rec.get_modelmeta().custom_metadata_map.get("character", "")
        self.chars = ["blank"] + meta.split("\n") + [" "]

    def _places(self, im, side: int) -> list[tuple[tuple[float, float, float, float], float]]:
        np = self.np
        from PIL import Image
        w, h = im.size
        s = side / max(w, h)
        nw, nh = max(32, int(round(w * s / 32)) * 32), max(32, int(round(h * s / 32)) * 32)
        a = np.asarray(im.resize((nw, nh), Image.Resampling.BILINEAR), np.float32)[:, :, ::-1] / 255.0
        a = ((a - np.array(self.MEAN, np.float32)) / np.array(self.STD, np.float32)).transpose(2, 0, 1)[None]
        prob = self.det.run(None, {self.det.get_inputs()[0].name: a.astype(np.float32)})[0][0, 0]
        step = 2                                      # flood-filled at half size: quick, and boxes are widened anyway
        mask = prob[::step, ::step] > 0.3
        seen = np.zeros(mask.shape, bool)
        out = []
        for y0, x0 in zip(*np.nonzero(mask)):
            if seen[y0, x0]:
                continue
            stack, pts = [(y0, x0)], []
            seen[y0, x0] = True
            while stack:
                y, x = stack.pop()
                pts.append((y, x))
                for yy, xx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                    if 0 <= yy < mask.shape[0] and 0 <= xx < mask.shape[1] and mask[yy, xx] and not seen[yy, xx]:
                        seen[yy, xx] = True
                        stack.append((yy, xx))
            if len(pts) < 3:
                continue
            p = np.array(pts) * step
            y1, x1 = p.min(0)
            y2, x2 = p.max(0) + step
            score = float(prob[p[:, 0], p[:, 1]].mean())
            if score < 0.5:
                continue
            bw, bh = x2 - x1, y2 - y1
            d = bw * bh * 1.6 / (2 * (bw + bh))
            fx, fy = w / nw, h / nh
            out.append(((max(0.0, (x1 - d) * fx), max(0.0, (y1 - d) * fy), min(w, (x2 + d) * fx), min(h, (y2 + d) * fy)),
                        score))
        return out

    def _read(self, crop) -> tuple[str, float]:
        np = self.np
        from PIL import Image
        w, h = crop.size
        if w < 4 or h < 4:
            return "", 0.0
        nw = max(16, int(math.ceil(48 * w / h)))
        a = np.asarray(crop.resize((nw, 48), Image.Resampling.BILINEAR), np.float32)[:, :, ::-1] / 255.0
        a = ((a - 0.5) / 0.5).transpose(2, 0, 1)[None].astype(np.float32)
        p = self.rec.run(None, {self.rec.get_inputs()[0].name: a})[0][0]
        idx, conf = p.argmax(1), p.max(1)
        text, cs, last = "", [], 0
        for i, c in zip(idx, conf):
            if i != last and i != 0 and i < len(self.chars):
                text += self.chars[i]
                cs.append(float(c))
            last = i
        return text, (sum(cs) / len(cs)) if cs else 0.0

    def read(self, path: str) -> list[dict]:
        import faces
        im = faces.open_upright(path, 2560)
        w, h = im.size
        out, seen = [], set()
        for side in self.SIDES:
            if side > max(w, h) * 1.5 and side != self.SIDES[0]:
                continue
            for (x1, y1, x2, y2), _s in self._places(im, side):
                text, conf = self._read(im.crop((int(x1), int(y1), int(math.ceil(x2)), int(math.ceil(y2)))))
                if not text or not any(ch.isdigit() or ch in "ZzT" for ch in text):
                    continue                          # numbers only: the rest of what's written doesn't matter here
                key = (text, round(x1 / w, 2), round(y1 / h, 2))
                if key in seen:
                    continue
                seen.add(key)
                out.append({"t": text, "c": round(conf, 3), "b": (round(x1 / w, 4), round(y1 / h, 4),
                                                                   round((x2 - x1) / w, 4), round((y2 - y1) / h, 4))})
        return out


# -- Apple's text recognition, on the Mac

_vision: "VisionReader | None | bool" = False
_vision_problem = ""
_vision_lock = threading.Lock()


def _helper_source() -> Path | None:
    here = Path(__file__).resolve().parent
    for p in (here / "ocr_helper.swift", Path(getattr(sys, "_MEIPASS", here)) / "ocr_helper.swift"):
        if p.is_file():
            return p
    return None


def vision() -> "VisionReader | None":
    """Apple's text recognition (Vision) through `ocr_helper.swift`, built the first time — None off a Mac or
    without Xcode's Command Line Tools (`vision_problem()` says why). PHOTO_BROWSER_OCR_HELPER: a stand-in."""
    global _vision, _vision_problem
    with _vision_lock:
        if _vision is not False:
            return _vision  # type: ignore[return-value]
        _vision = None
        env = os.environ.get("PHOTO_BROWSER_OCR_HELPER")
        if env:
            _vision = VisionReader(env.split("\x1f"))
            return _vision
        src = _helper_source()
        if sys.platform != "darwin" or src is None:
            _vision_problem = "Apple's text recognition is a Mac's"
            return None
        out = Path.home() / "Library" / "Caches" / "PhotoBrowser" / "ocr_helper"
        log = out.with_name("ocr_helper.log")
        if not (out.is_file() and out.stat().st_mtime >= src.stat().st_mtime):
            if subprocess.run(["xcode-select", "-p"], capture_output=True).returncode != 0:
                _vision_problem = "Apple's text recognition needs Xcode's Command Line Tools (xcode-select --install)"
                return None
            out.parent.mkdir(parents=True, exist_ok=True)
            try:
                r = subprocess.run(["xcrun", "swiftc", "-O", "-parse-as-library", "-swift-version", "5", "-o", str(out),
                                    str(src)], capture_output=True, text=True, timeout=600)
            except (OSError, subprocess.SubprocessError) as e:
                _vision_problem = f"the text reader couldn't be built ({e})"
                return None
            if r.returncode != 0 or not out.is_file():
                _vision_problem = f"the text reader didn't build — see {log}"
                try:
                    log.write_text(f"swiftc failed ({r.returncode}) building {src}\n\n{r.stderr or ''}{r.stdout or ''}")
                except OSError:
                    pass
                return None
        _vision = VisionReader([str(out)])
        return _vision


def vision_problem() -> str:
    return _vision_problem


class VisionReader:
    """One `ocr_helper` kept running: a path in, a line of JSON out ({"path", "items": [{"t", "c", "b"}]})."""

    def __init__(self, command: list[str]) -> None:
        self.command = command
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()

    def _start(self) -> None:
        import children
        self.proc = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, bufsize=1, **children.OWN_GROUP)
        children.track(self.proc)

    def read(self, path: str) -> list[dict]:
        with self.lock:
            for _attempt in range(2):
                try:
                    if self.proc is None or self.proc.poll() is not None:
                        self._start()
                    assert self.proc and self.proc.stdin and self.proc.stdout
                    self.proc.stdin.write(path.replace("\n", " ") + "\n")
                    self.proc.stdin.flush()
                    line = self.proc.stdout.readline()
                    if not line:
                        raise OSError("the text reader stopped")
                    doc = json.loads(line)
                    return [i for i in doc.get("items") or [] if isinstance(i, dict)]
                except (OSError, ValueError, AssertionError):
                    self.close()
            return []

    def close(self) -> None:
        if self.proc is not None:
            try:
                self.proc.kill()
            except OSError:
                pass
            self.proc = None


def readers(note: Callable[[str], None] = lambda _t: None, stop: Callable[[], bool] | None = None) -> list:
    """The picture readers there are here, as (name, reader, a word for the report): Apple's on a Mac that can build
    it, and PaddleOCR — downloading its models the first time. `note` hears about a download or why there's none."""
    out = []
    try:
        v = vision()
    except Exception:  # noqa: BLE001
        v = None
    if v is not None:
        out.append(("vision", v, " (Apple)"))
    if not installed():
        try:
            download(note, stop)
        except OSError as e:
            note(str(e))
    try:
        out.append(("ppocr", PictureReader(), ""))
    except Missing as e:
        if not out:
            note(f"The numbers in the pictures can't be read here: {e}.")
    return out


def readings_of(path: str, using: list) -> list[tuple[list[dict], str]]:
    """What each reader makes of a photo — kept from the last time when the photo hasn't changed."""
    out = []
    for which, reader, label in using:
        got = kept_readings(path, which)
        if got is None:
            try:
                got = reader.read(path)
            except Exception:  # noqa: BLE001 — a photo that can't be read just has no numbers
                got = []
            keep_readings(path, which, got)
        out.append((got, label))
    return out


# ----------------------------------------------------------------------------- one folder

def photos_under(folder: str, inside: bool = True) -> list[str]:
    out = []
    for directory, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".")) if inside else []
        out += [os.path.join(directory, f) for f in sorted(files)
                if not f.startswith(".") and os.path.splitext(f)[1].lower() in PHOTO_EXTS]
    return out


def kept_readings(path: str, which: str):
    """What a reader made of this photo before (None: never read, or since changed)."""
    try:
        import facts_store
        kept = facts_store.default().get("jersey-read", (path, int(os.stat(path).st_mtime), which, VERSION))
        return kept if isinstance(kept, list) else None
    except Exception:  # noqa: BLE001
        return None


def keep_readings(path: str, which: str, readings: list[dict]) -> None:
    try:
        import facts_store
        facts_store.default().put("jersey-read", (path, int(os.stat(path).st_mtime), which, VERSION), readings)
    except Exception:  # noqa: BLE001
        pass


def write_report(findings: list[Finding], number: str, dest: str) -> None:
    """A CSV, most likely first: file, folder, confidence, band, the person's word, whether Tag takes it, why."""
    rows = sorted(findings, key=lambda f: (-f.score, f.path))
    with open(dest, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["File", "Folder", "Confidence", "Band", "Reviewed", f"Tagged #{number}", "Why"])
        for f in rows:
            w.writerow([os.path.basename(f.path), os.path.dirname(f.path), f"{f.score:.0%}", f.band.title(),
                        {True: "Yes, it is", False: "No, it isn't", None: ""}[f.decision], "yes" if f.tagged else "",
                        f.why()])


class Decisions:
    """The person's answers, kept on the Mac by folder and number — a second look starts where the first left off."""

    def __init__(self) -> None:
        self.path = app_identity.support() / "jersey-reviews.json"
        try:
            self.doc = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.doc = {}

    def of(self, folder: str, number: str) -> dict[str, bool]:
        got = self.doc.get(f"{number}|{folder}")
        return {k: bool(v) for k, v in got.items()} if isinstance(got, dict) else {}

    def put(self, folder: str, number: str, path: str, value: bool | None) -> None:
        self.put_many(folder, {number: {path: value}})

    def put_many(self, folder: str, answers: dict[str, dict[str, bool | None]]) -> None:
        """Several answers at once — {number: {path: True / False / None (taken back)}} — written once."""
        for number, by_path in answers.items():
            slot = self.doc.setdefault(f"{number}|{folder}", {})
            for path, value in by_path.items():
                if value is None:
                    slot.pop(path, None)
                else:
                    slot[path] = bool(value)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".part")
            tmp.write_text(json.dumps(self.doc, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass
