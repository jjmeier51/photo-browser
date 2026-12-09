"""Batch crop for Photo Browser for Mac — the Mac twin of the iPhone app's Crop screen (PhotoBrowser/BatchCrop.swift).

One crop, drawn on a photo, goes on every selected photo: the same quarter turn, then the same rectangle
as fractions of the photo, so it lands on the same spot of photos of another size. A fixed-ratio crop
(1:1, 4:5…) also keeps its own shape on photos shaped differently from the one it was drawn on —
`CropSpec.rect_for` is the same arithmetic as `CropSpec.rect(forWidth:height:)` in Swift, and the box
geometry (`resized`, `side_moved`, `moved`) is the iPhone crop box's. Every photo that comes out cropped
gets the "cropped" tag (the window adds it through the shared tag store).

Each photo is rewritten in place with Pillow (pillow-heif for HEIC): turned upright (its EXIF orientation
baked in and set back to 1), turned and cropped, and saved in its own format with its EXIF (pixel
dimensions updated), ICC profile and XMP. The new bytes are made and decoded again in memory first, so a
photo that can't be read or encoded is left exactly as it was. Then, on APFS/HFS, they go to a hidden
temp file beside it that gets the original's extended attributes (its Photo Browser tags, "where from"…)
and is renamed over it; on exFAT they're written into the original file in place — the Mac tools never
rename on exFAT (CLAUDE.md #12). Its modified and created dates are put back, as the iPhone app does, so
it keeps its place by date.

What Pillow can't carry: an HDR gain map (an HDR HEIC or JPEG comes out standard range here — the iPhone
app keeps HDR) and a JPEG's extra pictures (MPF). GIFs (they'd lose their animation) and RAW files (no
RAW writer) are left out. No Qt here (crop_window.py is the window), so it's testable on its own.
"""
from __future__ import annotations

import io
import json
import math
import os
import re
import stat
import uuid
from dataclasses import asdict, dataclass

import shared_tags
import spare_folders

try:
    from PIL import Image, ImageOps, JpegImagePlugin, PngImagePlugin
    try:
        import pillow_heif  # type: ignore
        pillow_heif.register_heif_opener()
        HEIF_OK = True
    except Exception:  # noqa: BLE001 - optional
        HEIF_OK = False
    PIL_OK = True
except Exception:  # noqa: BLE001 - optional
    PIL_OK = HEIF_OK = False

CROPPED_TAG = "cropped"
FULL = (0.0, 0.0, 1.0, 1.0)
EDGE = 0.004                    # a side trimmed by less than this is untouched (rounding, not a crop)
MIN_SIDE = 0.08                 # the smallest box side, as a fraction of the photo (as on the iPhone)
CROPPABLE = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".tif", ".tiff", ".webp", ".bmp"}
HEIF_EXT = {".heic", ".heif"}
ASPECTS = [("Freeform", None), ("Original", None), ("1:1", 1.0), ("4:5", 4 / 5), ("3:2", 3 / 2),
           ("16:9", 16 / 9)]      # the iPhone's EditAspect chips, in order; the number is width / height
_ORIENTATION, _EXIF_IFD, _PIXEL_X, _PIXEL_Y = 0x0112, 0x8769, 0xA002, 0xA003
_SKIP_XATTRS = {"com.apple.quarantine"}
_TIFF_KEPT = (270, 271, 272, 305, 306, 315, 33432)   # description, make, model, software, date, artist, copyright

Rect = tuple[float, float, float, float]          # x, y, w, h — normalized, top-left origin


class CropError(Exception):
    """Why a photo wasn't cropped (it is left as it was)."""


# ---------------------------------------------------------------------------- the crop

def is_trim(r: Rect) -> bool:
    x, y, w, h = r
    return not (x <= EDGE and y <= EDGE and x + w >= 1 - EDGE and y + h >= 1 - EDGE)


def clamp(r: Rect) -> Rect:
    """`r` inside the photo (the unit square); the whole photo when nothing of it is left."""
    x0, y0 = max(r[0], 0.0), max(r[1], 0.0)
    x1, y1 = min(r[0] + r[2], 1.0), min(r[1] + r[3], 1.0)
    return (x0, y0, x1 - x0, y1 - y0) if x1 > x0 and y1 > y0 else FULL


def turned(r: Rect, step: int) -> Rect:
    """`r` turned with its photo: a quarter clockwise (`step` 1) or counter-clockwise (−1)."""
    x, y, w, h = r
    return (1 - (y + h), x, h, w) if step > 0 else (y, 1 - (x + w), h, w)


@dataclass
class CropSpec:
    quarters: int = 0               # clockwise quarter turns, done before the crop
    rect: Rect = FULL               # within the turned photo
    ref_w: float = 1.0              # the photo it was drawn on, after the turn — only its shape matters
    ref_h: float = 1.0
    keeps_shape: bool = False       # a fixed ratio was chosen: keep the crop's own ratio on other shapes
    source: str | None = None       # that photo's name, for the "Last Crop" label

    @property
    def trims(self) -> bool:
        return is_trim(self.rect)

    @property
    def changes(self) -> bool:
        return self.trims or self.quarters % 4 != 0

    def rect_for(self, w: float, h: float) -> Rect:
        """The crop for a photo of w×h (after the turn): the same fractions of each side — or, when
        `keeps_shape` and the photo isn't shaped like the reference, a rect of the crop's own pixel
        ratio, centered on the same spot, as tall (or as wide) as the fractions allow, kept inside."""
        r = clamp(self.rect)
        if not (self.keeps_shape and w > 0 and h > 0 and self.ref_w > 0 and self.ref_h > 0):
            return r
        ref = self.ref_w / self.ref_h
        if abs(w / h - ref) / ref < 0.01:
            return r
        rx, ry, rw, rh = r
        want = (rw * self.ref_w) / (rh * self.ref_h)          # the crop's pixel w/h
        pw, ph = rw * w, rh * h
        if pw / ph > want:
            pw = ph * want
        else:
            ph = pw / want
        if pw > w:
            pw, ph = w, w / want
        if ph > h:
            ph, pw = h, h * want
        x = min(max((rx + rw / 2) * w - pw / 2, 0), w - pw)
        y = min(max((ry + rh / 2) * h - ph / 2, 0), h - ph)
        return (x / w, y / h, pw / w, ph / h)

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, text: str | None) -> "CropSpec | None":
        try:
            d = json.loads(text or "")
            r = tuple(float(v) for v in d["rect"])
            if len(r) != 4:
                return None
            return cls(int(d.get("quarters", 0)), r, float(d.get("ref_w", 1)), float(d.get("ref_h", 1)),
                       bool(d.get("keeps_shape", False)), d.get("source"))
        except (ValueError, TypeError, KeyError):
            return None


def pixel_box(r: Rect, w: int, h: int) -> tuple[int, int, int, int]:
    """The crop in pixels (left, top, right, bottom) — rounded outward like CGRect.integral, inside the photo."""
    x, y, rw, rh = r
    left, top = max(0, math.floor(x * w + 1e-9)), max(0, math.floor(y * h + 1e-9))
    right, bottom = min(w, math.ceil((x + rw) * w - 1e-9)), min(h, math.ceil((y + rh) * h - 1e-9))
    return left, top, max(right, left + 1), max(bottom, top + 1)


def box_constraint(aspect: str, ratio: float | None, w: float, h: float) -> float | None:
    """The normalized w/h the box keeps on a w×h photo: None for Freeform, 1 (the photo's own ratio)
    for Original, else the chosen pixel ratio over the photo's."""
    if aspect == "Freeform" or w <= 0 or h <= 0:
        return None
    if aspect == "Original" or ratio is None:
        return 1.0
    return ratio / (w / h)


def centered_box(ratio: float, w: float, h: float) -> Rect:
    """The largest centered box of pixel ratio `ratio` on a w×h photo."""
    nr = ratio / (w / h)
    return (0.0, (1 - 1 / nr) / 2, 1.0, 1 / nr) if nr >= 1 else ((1 - nr) / 2, 0.0, nr, 1.0)


# ---------------------------------------------------------------------------- the box, dragged

def moved(s: Rect, dx: float, dy: float) -> Rect:
    x, y, w, h = s
    return (min(max(x + dx, 0), 1 - w), min(max(y + dy, 0), 1 - h), w, h)


def side_moved(side: str, s: Rect, dx: float, dy: float) -> Rect:
    """One side of a free box moved ("top", "bottom", "left", "right"); the opposite side stays."""
    x, y, w, h = s
    if side == "top":
        ny = min(max(y + dy, 0), y + h - MIN_SIDE)
        return (x, ny, w, y + h - ny)
    if side == "bottom":
        nb = max(min(y + h + dy, 1), y + MIN_SIDE)
        return (x, y, w, nb - y)
    if side == "left":
        nx = min(max(x + dx, 0), x + w - MIN_SIDE)
        return (nx, y, x + w - nx, h)
    nr = max(min(x + w + dx, 1), x + MIN_SIDE)
    return (x, y, nr - x, h)


def resized(corner: str, s: Rect, dx: float, dy: float, ratio: float | None) -> Rect:
    """`corner` ("tl", "tr", "bl", "br") moved while the opposite one stays; keeps the normalized
    `ratio` when set. The iPhone crop box's `resized(corner:start:dx:dy:)`."""
    x, y, w, h = s
    fx, fy, sx, sy, mx0, my0 = {
        "tl": (x + w, y + h, -1, -1, x, y), "tr": (x, y + h, 1, -1, x + w, y),
        "bl": (x + w, y, -1, 1, x, y + h), "br": (x, y, 1, 1, x + w, y + h)}[corner]
    mx, my = min(max(mx0 + dx, 0), 1), min(max(my0 + dy, 0), 1)
    room_x = 1 - fx if sx > 0 else fx
    room_y = 1 - fy if sy > 0 else fy
    nw = min(max(abs(mx - fx), MIN_SIDE), room_x)
    nh = min(max(abs(my - fy), MIN_SIDE), room_y)
    if ratio:
        if nw / nh > ratio:
            nw = nh * ratio
        else:
            nh = nw / ratio
        if nw > room_x:
            nw, nh = room_x, room_x / ratio
        if nh > room_y:
            nh, nw = room_y, room_y * ratio
        nw, nh = max(nw, MIN_SIDE), max(nh, MIN_SIDE)
    nmx, nmy = fx + sx * nw, fy + sy * nh
    return (min(fx, nmx), min(fy, nmy), nw, nh)


# ---------------------------------------------------------------------------- the photos

def can_crop(path: str) -> bool:
    ext = os.path.splitext(path)[1].lower()
    return PIL_OK and ext in CROPPABLE and (ext not in HEIF_EXT or HEIF_OK) and os.path.isfile(path)


def upright_size(path: str) -> tuple[int, int]:
    """The photo's pixel size as it displays (EXIF orientation applied). Raises CropError."""
    try:
        with Image.open(path) as im:
            w, h = im.size
            o = im.getexif().get(_ORIENTATION, 1)
    except Exception as e:  # noqa: BLE001 - any decoder error
        raise CropError(f"can't read it ({e})") from e
    return (h, w) if o in (5, 6, 7, 8) else (w, h)


_TURNS = {1: "ROTATE_270", 2: "ROTATE_180", 3: "ROTATE_90"}    # PIL's ROTATE_n is counter-clockwise


@dataclass
class Source:
    """A photo opened for rewriting: its pixels upright (EXIF orientation applied), and what saving new
    pixels "like it" needs — its format and metadata. Shared with ai_upscale.py."""
    image: "Image.Image"
    fmt: str
    info: dict
    exif: "Image.Exif"
    sampling: int                   # a JPEG's chroma subsampling, else -1
    text: dict                      # a PNG's text chunks
    tiff_tags: dict                 # a TIFF's descriptive tags
    path: str = ""                  # where it was read from (its HDR gain map is read from there — gainmap.py)
    gain_kept: bool = False         # the last encode_like wrote the gain map back


def open_upright(path: str) -> Source:
    """The photo, read and turned upright. Raises CropError."""
    try:
        src = Image.open(path)
        src.load()
    except Exception as e:  # noqa: BLE001
        raise CropError(f"can't read it ({e})") from e
    fmt = src.format
    if not fmt:
        raise CropError("unknown image format")
    info = dict(src.info)
    exif = src.getexif()
    sampling = JpegImagePlugin.get_sampling(src) if fmt == "JPEG" else -1
    text = {k: v for k, v in info.items() if isinstance(v, str)} if fmt == "PNG" else {}
    tags = getattr(src, "tag_v2", {}) if fmt == "TIFF" else {}
    tiff_tags = {t: tags[t] for t in _TIFF_KEPT if t in tags}
    return Source(ImageOps.exif_transpose(src) or src, fmt, info, exif, sampling, text, tiff_tags, path)


def render(spec: CropSpec, path: str, keep_hdr: bool = False) -> bytes:
    """The cropped photo, encoded like the original, checked by decoding it again. Raises CropError.

    `keep_hdr`: an HDR photo is cropped only if it stays HDR — when its gain map can't be written back here (no
    helper on this Mac, a kind of map it doesn't know) that's a CropError and the photo is left as it was,
    instead of being saved in standard range. A 10- or 12-bit HEIC keeps its depth either way (`_render_deep`)."""
    deep = _render_deep(spec, path)
    if deep is not None:
        return deep
    data, src = _render(spec, path)
    if keep_hdr and not src.gain_kept:
        import gainmap
        if gainmap.sniff(path):
            raise CropError("it's an HDR photo and its HDR can't be kept on this Mac"
                            + (f" ({gainmap.problem})" if gainmap.problem else "") + " — left as it was")
    return data


def on_colour_grid(box: tuple[int, int, int, int], across: bool, down: bool) -> tuple[int, int, int, int]:
    """`box` begun on an even pixel, for a HEIC: its colour is stored at half size — one colour sample covers two
    pixels — and a crop that starts between them has every colour sample worked out anew when it's saved.
    Measured on real iPhone HEICs: 40–48 dB like the original from an odd start, 56–62 from an even one. The
    start moves **in** by one pixel at most (never out: a crop of bars mustn't take a bar's edge back in).
    (Not done for JPEG: there the loss is its 8-pixel blocks being cut afresh, and an even start gains nothing —
    42.5 dB against 42.3.)"""
    x0, y0, x1, y1 = box
    if across and x0 % 2 and x1 - x0 > 2:
        x0 += 1
    if down and y0 % 2 and y1 - y0 > 2:
        y0 += 1
    return x0, y0, x1, y1


def _render(spec: CropSpec, path: str) -> tuple[bytes, Source]:
    src = open_upright(path)
    im = src.image
    q = spec.quarters % 4
    if q:
        im = im.transpose(getattr(Image.Transpose, _TURNS[q]))
    w, h = im.size
    box = pixel_box(spec.rect_for(w, h), w, h)
    if box != (0, 0, w, h) and src.fmt == "HEIF":
        box = on_colour_grid(box, True, True)
    if box != (0, 0, w, h):
        im = im.crop(box)

    def gain(g):                                   # the HDR gain map, turned and cropped like the photo
        import gainmap
        return gainmap.cropped(gainmap.turned(g, q), (box[0] / w, box[1] / h, (box[2] - box[0]) / w, (box[3] - box[1]) / h))
    return encode_like(src, im, gain=gain), src


def deep_bits(path: str) -> int:
    """A HEIC's bits per channel when it's more than 8 (a 10-bit HDR photo — PQ or HLG), else 0."""
    if not HEIF_OK or os.path.splitext(path)[1].lower() not in HEIF_EXT:
        return 0
    try:
        bits = int(pillow_heif.open_heif(path, convert_hdr_to_8bit=False).info.get("bit_depth") or 8)
        return bits if bits > 8 else 0
    except Exception:  # noqa: BLE001
        return 0


def _render_deep(spec: CropSpec, path: str) -> bytes | None:
    """A 10- or 12-bit HEIC, turned and cropped **at its own depth** — Pillow would have made it 8-bit (and
    banded an HDR sky). The pixels are cut out of the decoded 16-bit array and written back with the photo's
    colour description (primaries, PQ / HLG, matrix), profile, EXIF and XMP. None for every other photo."""
    bits = deep_bits(path)
    if not bits:
        return None
    try:
        import numpy as np
        hf = pillow_heif.open_heif(path, convert_hdr_to_8bit=False)
        mode = hf.mode
        if mode not in ("RGB;16", "RGBA;16", "I;16"):
            return None
        a = np.asarray(hf)
        q = spec.quarters % 4
        if q:
            a = np.rot90(a, k=-q)
        h, w = a.shape[:2]
        box = pixel_box(spec.rect_for(w, h), w, h)
        if box != (0, 0, w, h):
            box = on_colour_grid(box, True, True)
        a = np.ascontiguousarray(a[box[1]:box[3], box[0]:box[2]])
        return _encode_deep(hf, a, mode, bits)
    except CropError:
        raise
    except Exception as e:  # noqa: BLE001
        raise CropError(f"it's a {bits}-bit HDR photo and couldn't be saved at that depth ({e}) — left as it was") from e


def encode_deep_like(path: str, a, mode: str = "RGB;16") -> bytes:
    """New 16-bit pixels (`a`, (h, w, 3) uint16, upright) for a 10- or 12-bit HEIC, saved **at its own depth** with
    its colour description (primaries, PQ / HLG, matrix), profile, EXIF and XMP, and checked by decoding them
    again — Reframe's save for a deep HDR photo. Raises CropError."""
    bits = deep_bits(path)
    if not bits:
        raise CropError("it isn't a 10- or 12-bit photo")
    try:
        hf = pillow_heif.open_heif(path, convert_hdr_to_8bit=False)
        return _encode_deep(hf, a, mode, bits)
    except CropError:
        raise
    except Exception as e:  # noqa: BLE001
        raise CropError(f"it's a {bits}-bit HDR photo and couldn't be saved at that depth ({e})") from e


def _encode_deep(hf, a, mode: str, bits: int) -> bytes:
    """`a` written as `hf` was: its depth, colour description, profile, EXIF and XMP; checked by decoding."""
    import numpy as np
    a = np.ascontiguousarray(a)
    nh, nw = a.shape[:2]
    out = pillow_heif.from_bytes(mode=mode, size=(nw, nh), data=a.tobytes())
    info = hf.info
    params: dict = {"quality": 92}
    nclx = info.get("nclx_profile") or {}
    for key in ("color_primaries", "transfer_characteristics", "matrix_coefficients", "full_range_flag"):
        if key in nclx:
            params[key] = nclx[key]
    if info.get("icc_profile"):
        params["icc_profile"] = info["icc_profile"]
    if info.get("exif"):
        ex = Image.Exif()
        ex.load(info["exif"])
        if _ORIENTATION in ex:
            ex[_ORIENTATION] = 1
        sub = ex.get_ifd(_EXIF_IFD)
        if _PIXEL_X in sub:
            sub[_PIXEL_X] = nw
        if _PIXEL_Y in sub:
            sub[_PIXEL_Y] = nh
        params["exif"] = ex.tobytes()
    if info.get("xmp"):
        params["xmp"] = _fixed_xmp(info["xmp"], nw, nh)
    buf = io.BytesIO()
    out.save(buf, **params)
    data = buf.getvalue()
    check = pillow_heif.open_heif(io.BytesIO(data), convert_hdr_to_8bit=False)
    if check.size != (nw, nh) or int(check.info.get("bit_depth") or 8) != bits:
        raise CropError("the saved photo came out the wrong size or depth")
    return data


def _with_gain(src: Source, im: "Image.Image", gain) -> bytes | None:
    """`im` saved with the photo's HDR gain map (gainmap.py), or None when it has none or it can't be kept.
    `gain`: "same" — the picture is the same shape and nothing in it moved; "local" — the same, but things
    were taken out of it (the map is filled in there); or a function that does to the map (an upright
    (h, w) array) what was done to the picture."""
    if gain is None or not src.path or src.fmt not in ("HEIF", "JPEG") or im.mode not in ("RGB", "L"):
        return None
    try:
        import gainmap
        if not gainmap.can_keep(src.path):
            return None
        g = gainmap.read(src.path)
        if g is None:
            return None
        data = g.data
        if callable(gain):
            data = gain(data)
        elif gain == "local":
            data = gainmap.filled(data, gainmap.changed_mask(src.image, im, data.shape))
        if data is None or min(data.shape[:2]) < 2:
            return None
        carried = im
        if src.info.get("icc_profile") and not im.info.get("icc_profile"):
            carried = im.copy()
            carried.info["icc_profile"] = src.info["icc_profile"]
        return gainmap.encode(src.path, carried, g.like(data), src.fmt)
    except Exception:  # noqa: BLE001 — never a reason to lose the edit: it's saved the plain way
        return None


def encode_like(src: Source, im: "Image.Image", gain=None) -> bytes:
    """New pixels for `src`'s photo, saved in its format with its metadata — EXIF (orientation 1, the
    new pixel size), ICC profile, XMP, a PNG's text, a TIFF's tags — and checked by decoding them again.
    Raises CropError.

    `gain` says what became of the picture, so an iPhone photo's **HDR gain map** can go with it (see
    `_with_gain`); None leaves it out. `src.gain_kept` says afterwards whether it went in."""
    src.gain_kept = False
    kept = _with_gain(src, im, gain)
    if kept is not None:
        src.gain_kept = True
        return kept
    fmt, info, exif, sampling, text = src.fmt, src.info, src.exif, src.sampling, src.text
    w, h = im.size
    if _ORIENTATION in exif:
        exif[_ORIENTATION] = 1
    sub = exif.get_ifd(_EXIF_IFD)
    if _PIXEL_X in sub:
        sub[_PIXEL_X] = w
    if _PIXEL_Y in sub:
        sub[_PIXEL_Y] = h
    params: dict = {}
    if fmt == "TIFF":                              # its metadata is its own tag directory: the descriptive tags
        params["tiffinfo"] = dict(src.tiff_tags)
    elif len(exif):
        params["exif"] = exif.tobytes()
    if info.get("icc_profile"):
        params["icc_profile"] = info["icc_profile"]
    xmp = info.get("xmp") or info.get("XML:com.adobe.xmp")
    if isinstance(xmp, str):
        xmp = xmp.encode("utf-8")
    if xmp and fmt in ("JPEG", "WEBP", "HEIF"):
        params["xmp"] = _fixed_xmp(xmp, w, h)

    if fmt == "JPEG":
        if im.mode not in ("RGB", "L", "CMYK"):
            im = im.convert("RGB")
        params.update(quality=95, subsampling=sampling if sampling >= 0 else 0,
                      progressive=bool(info.get("progressive")))
        if info.get("dpi"):
            params["dpi"] = info["dpi"]
    elif fmt == "HEIF":
        params["quality"] = 92
    elif fmt == "WEBP":
        params.update(quality=95, method=4)
    elif fmt == "PNG":
        if text:
            meta = PngImagePlugin.PngInfo()
            for k, v in text.items():
                if k != "XML:com.adobe.xmp":
                    meta.add_text(k, v)
            if xmp:
                meta.add_itxt("XML:com.adobe.xmp", _fixed_xmp(xmp, w, h).decode("utf-8", "replace"))
            params["pnginfo"] = meta
        if info.get("dpi"):
            params["dpi"] = info["dpi"]
    elif fmt == "TIFF":
        if info.get("compression") and info["compression"] != "raw":
            params["compression"] = info["compression"]
        if info.get("dpi"):
            params["dpi"] = info["dpi"]

    out = io.BytesIO()
    try:
        im.save(out, format=fmt, **params)
    except Exception:  # noqa: BLE001 — a format option this Pillow doesn't take: once more, plainer
        out = io.BytesIO()
        plain = {k: v for k, v in params.items() if k in ("exif", "icc_profile", "quality", "tiffinfo")}
        try:
            im.save(out, format=fmt, **plain)
        except Exception as e:  # noqa: BLE001
            raise CropError(f"can't save it as {fmt} ({e})") from e
    data = out.getvalue()
    try:
        with Image.open(io.BytesIO(data)) as check:
            check.load()
            if check.size != (w, h):
                raise CropError("the saved photo came out the wrong size")
    except CropError:
        raise
    except Exception as e:  # noqa: BLE001
        raise CropError(f"the saved photo doesn't open ({e})") from e
    return data


def _fixed_xmp(xmp: bytes, w: int, h: int) -> bytes:
    """XMP that agrees with the new pixels: orientation 1, the new pixel size."""
    def put(names: str, value: int, data: bytes) -> bytes:
        data = re.sub(rb"((?:" + names.encode() + rb')\s*=\s*")\d+(")', rb"\g<1>" + str(value).encode() + rb"\2", data)
        return re.sub(rb"(<(" + names.encode() + rb")>)\s*\d+\s*(</\2>)", rb"\g<1>" + str(value).encode() + rb"\3", data)
    xmp = put("tiff:Orientation", 1, xmp)
    xmp = put("exif:PixelXDimension|tiff:ImageWidth", w, xmp)
    return put("exif:PixelYDimension|tiff:ImageLength", h, xmp)


def write_in_place(path: str, data: bytes, label: str = "Edit") -> None:
    """Puts `data` in place of the photo's bytes, keeping its name, extended attributes and dates. The bytes it had
    are kept first, so the change can be undone (edit_undo.py — `label` is what the undo step is called)."""
    import edit_undo
    kept = edit_undo.before_write(path, label)
    try:
        _replace_bytes(path, data)
    except BaseException:
        edit_undo.failed(kept)
        raise
    edit_undo.after_write(kept, data)


def _replace_bytes(path: str, data: bytes) -> None:
    st = os.stat(path)
    if spare_folders.on_exfat(path):
        with open(path, "r+b") as f:              # in place: no temp file, no rename on exFAT
            f.write(data)
            f.truncate()
            f.flush()
    else:
        folder, name = os.path.split(path)
        tmp = os.path.join(folder, f".{name}.crop-{uuid.uuid4().hex[:8]}")
        try:
            with open(tmp, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            copy_xattrs(path, tmp)
            os.chmod(tmp, stat.S_IMODE(st.st_mode))
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    restore_dates(path, st)
    try:                                           # its size-and-date may be as before: the drive's checksum record
        import clone_drive                         # (Clone Drive's Check Files) mustn't take the edit for damage
        clone_drive.forget_checksum(path)
    except Exception:  # noqa: BLE001
        pass


def write_beside(path: str, data: bytes, label: str, ext: str | None = None) -> str:
    """A new photo beside `path` holding `data` — “name (label).ext”, or “name (label 2).ext” when that's
    taken — with the original's extended attributes (not its tag marker: the new photo's tags go through
    the tag store) and its created and modified dates. Never replaces anything. Returns the new path.
    `ext` (".png") is the new photo's when `data` is another kind of file than the original."""
    st = os.stat(path)
    folder, name = os.path.split(path)
    stem, own = os.path.splitext(name)
    ext = ext or own

    def names():
        n = 1
        while True:
            yield os.path.join(folder, f"{stem} ({label}{'' if n == 1 else f' {n}'}){ext}")
            n += 1

    if spare_folders.on_exfat(path):
        for new in names():                       # created under its name and written straight in; no
            try:                                  # attributes copied — they'd be "._" files on exFAT
                with open(new, "xb") as f:
                    f.write(data)
                    f.flush()
                break
            except FileExistsError:
                continue
    else:
        tmp = os.path.join(folder, f".{stem}.new-{uuid.uuid4().hex[:8]}")
        try:
            with open(tmp, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            copy_xattrs(path, tmp, skip={shared_tags.MARKER})
            os.chmod(tmp, stat.S_IMODE(st.st_mode))
            for new in names():
                try:
                    os.link(tmp, new)             # fails, rather than replaces, if the name was just taken
                    break
                except FileExistsError:
                    continue
                except OSError:                   # no hard links here: the name was free a moment ago
                    if os.path.lexists(new):
                        continue
                    os.rename(tmp, new)
                    break
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    restore_dates(new, st)
    return new


def copy_xattrs(src: str, dst: str, skip: set[str] = frozenset()) -> None:
    for name in shared_tags.xattr_names(src):
        if name in _SKIP_XATTRS or name in skip:
            continue
        value = shared_tags.xattr_get(src, name)
        if value is not None:
            try:
                shared_tags.xattr_set(dst, name, value)
            except OSError:
                pass                                       # best effort, like the tags themselves


def restore_dates(path: str, st: os.stat_result) -> None:
    """The photo's modified and created dates back as they were. On a Mac both are put on together and read back
    (`clone_drive.put_dates` — setattrlist), which is exact whichever of the two is the earlier. The fallback
    below can only *pull* a created date back: right when it's no later than the modified date, but a file whose
    created date is the later one (a photo copied onto the drive after it was taken) would get its modified
    date as its created date."""
    try:
        import clone_drive
        if clone_drive.IS_MAC:
            clone_drive.put_dates(path, st)
            return
    except Exception:  # noqa: BLE001 — the plain way below
        pass
    try:
        birth = getattr(st, "st_birthtime", None)
        if birth is not None and birth < st.st_mtime:
            os.utime(path, (st.st_atime, birth))
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    except OSError:
        pass


def apply(spec: CropSpec, path: str) -> None:
    """Turns and crops one photo in place. Raises CropError (or OSError) and leaves it as it was when the
    new photo can't be made; an OSError from the write itself is passed on."""
    write_in_place(path, render(spec, path), label="Crop" if spec.trims else "Rotate")
