"""Media types — the Photos app's list (Selfies, Live Photos, Portraits, Panoramas, Slo-Mo, Bursts, Screenshots,
Screen Recordings, RAW), told from each file by what the camera wrote into it.

Photos keeps these as flags in its own library; a file on the drive has only what's inside it, so each type is
read from the marks an iPhone leaves:

  selfie      the lens is the front camera — Exif LensModel says "front", Apple's maker note says camera 6, or a
              video's `com.apple.quicktime.camera.lens_model` / `.camera.identifier` does
  live        the still of a Live Photo: a same-named movie beside it carrying its identifier (live_photo.py)
  portrait    Exif CustomRendered 7 / 8 (Apple's Portrait / Portrait HDR), or the maker note's capture type 2
  panorama    Exif CustomRendered 6, or a camera's photo at least twice as wide as tall (or tall as wide) and
              4,000 pixels along
  slomo       a video recorded at 100 frames a second or more
  burst       Apple's maker note carries a burst identifier
  screenshot  Exif UserComment "Screenshot" (what iOS writes), macOS's screen-capture attribute, a name that
              says so, or a PNG with no camera and exactly an iPhone's or iPad's screen size
  screenrec   a video named as iOS / macOS name their screen recordings, or of exactly an iPhone's or iPad's
              screen size with no camera named in it
  raw         a RAW file, by its extension

**The iPhone app reads the same marks by the same rules (`MediaTypes.swift`) — keep the two in step.**

Everything here is a header read, safe on worker threads; nothing is cached (the caller keeps it —
`photo_browser.media_kinds`, facts "media-types", by path + modified time). A file whose marks were stripped (a
re-encode, a messaging app) is simply none of these: nothing is ever guessed from how a picture looks."""

from __future__ import annotations

import os
import re
import struct

TYPES = [
    ("selfie", "Selfies"), ("live", "Live Photos"), ("portrait", "Portraits"), ("panorama", "Panoramas"),
    ("slomo", "Slo-Mo"), ("burst", "Bursts"), ("screenshot", "Screenshots"), ("screenrec", "Screen Recordings"),
    ("raw", "RAW"),
]
NAMES = dict(TYPES)
# What a search may call them (`is:selfie`, `is:slo-mo`, `is:screen-recording` …) — folded: lower case, no
# spaces, hyphens or underscores.
WORDS = {
    "selfie": "selfie", "selfies": "selfie",
    "live": "live", "livephoto": "live", "livephotos": "live",
    "portrait": "portrait", "portraits": "portrait",
    "panorama": "panorama", "panoramas": "panorama", "pano": "panorama",
    "slomo": "slomo", "slowmotion": "slomo", "slowmo": "slomo",
    "burst": "burst", "bursts": "burst",
    "screenshot": "screenshot", "screenshots": "screenshot",
    "screenrecording": "screenrec", "screenrecordings": "screenrec", "screenrec": "screenrec",
    "raw": "raw",
}
PHOTO_TYPES = {"selfie", "live", "portrait", "panorama", "burst", "screenshot", "raw"}
VIDEO_TYPES = {"selfie", "slomo", "screenrec"}

RAW_EXTS = {".dng", ".raw", ".cr2", ".cr3", ".nef", ".arw", ".raf", ".rw2", ".orf", ".srw", ".pef", ".sr2", ".3fr",
            ".erf", ".nrw"}
SLOMO_FPS = 100.0                       # 120 and 240 are what phones record; nothing ordinary reaches 100
PANO_RATIO = 2.0                        # twice as long as it is high…
PANO_LONG = 4000                        # …and this many pixels along: a camera's sweep, not a cropped banner

# The screens iPhones and iPads have had, in pixels (short side, long side) — what a screenshot or a screen
# recording measures when nothing else in the file says what it is. The two sizes any picture might have
# (768×1024, 1536×2048) and 1080×1920 are left out on purpose.
SCREENS = frozenset({
    (640, 960), (640, 1136), (750, 1334), (1242, 2208), (1125, 2436), (828, 1792), (1242, 2688), (1170, 2532),
    (1284, 2778), (1080, 2340), (1179, 2556), (1290, 2796), (1206, 2622), (1320, 2868), (1260, 2736),
    (1668, 2224), (1668, 2388), (2048, 2732), (1620, 2160), (1640, 2360), (1488, 2266), (1668, 2420),
    (2064, 2752), (1032, 1376),
})
# A recording's sides are even numbers, so an odd screen size is met one pixel either way too.
RECORDING_SCREENS = SCREENS | frozenset(
    (short + d, long_side) for short, long_side in SCREENS if short % 2 for d in (-1, 1))

_RECORDING_NAME = re.compile(r"^(screenrecording[_ -]|rpreplay[_-]|screen recording )", re.I)
_SCREENSHOT_NAME = re.compile(r"screen ?shot", re.I)
ONLY_PHOTOS = PHOTO_TYPES - VIDEO_TYPES      # what a video can never be (live, portrait, panorama, burst, screenshot, raw)
ONLY_VIDEOS = VIDEO_TYPES - PHOTO_TYPES      # what a photo can never be (slo-mo, a screen recording)


def named_screenshot(name: str) -> bool:
    """Whether a photo's name alone says it is a screenshot ("Screenshot 2026-01-04 at 10.12.png",
    "Screen Shot…", "IMG_1234 screenshot.jpg") — `photo_types`' own rule, for when the file needn't be opened."""
    return bool(_SCREENSHOT_NAME.search(os.path.basename(name)))


APPLE = b"Apple iOS\x00\x00\x01MM"       # how an Apple maker note begins (live_photo.APPLE)
SCREEN_CAPTURE_XATTR = "com.apple.metadata:kMDItemIsScreenCapture"


def word(text: str) -> str:
    """A typed word as one of the types' keys ("Slo-Mo" → "slomo", "screen recordings" → "screenrec"), or ""."""
    return WORDS.get(re.sub(r"[\s_\-]+", "", text.lower()), "")


# ----------------------------------------------------------------------------- Exif

def _ifd(block: bytes, at: int, little: bool, base: int = 0) -> dict[int, tuple[int, int, bytes]]:
    """One directory of a TIFF block: tag → (type, count, the entry's 4 value bytes). `base` is added to
    nothing here — the caller resolves offsets (an Apple maker note counts them from its own start)."""
    out: dict[int, tuple[int, int, bytes]] = {}
    end = "<" if little else ">"
    try:
        n = struct.unpack_from(end + "H", block, at)[0]
        for i in range(min(n, 512)):
            tag, kind, count = struct.unpack_from(end + "HHI", block, at + 2 + 12 * i)
            out[tag] = (kind, count, block[at + 10 + 12 * i:at + 14 + 12 * i])
    except struct.error:
        pass
    return out


_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 6: 1, 7: 1, 8: 2, 9: 4}


def _number(entry: tuple[int, int, bytes] | None, little: bool) -> int | None:
    """A directory entry's first value when it's a whole number held in the entry itself."""
    if entry is None:
        return None
    kind, count, raw = entry
    size = _SIZES.get(kind)
    if not size or count < 1 or size * count > 4 or len(raw) < 4:
        return None
    end = "<" if little else ">"
    code = {1: "B", 3: "H", 4: "I", 6: "b", 7: "B", 8: "h", 9: "i"}.get(kind)
    return struct.unpack_from(end + code, raw, 0)[0] if code else None


def _bytes(block: bytes, entry: tuple[int, int, bytes] | None, little: bool, base: int = 0, most: int = 4096) -> bytes:
    """A directory entry's bytes — in the entry when they fit, else where it points."""
    if entry is None:
        return b""
    kind, count, raw = entry
    length = _SIZES.get(kind, 1) * count
    if length <= 4:
        return raw[:length]
    at = struct.unpack("<I" if little else ">I", raw)[0] + base
    return block[at:at + min(length, most)] if 0 <= at < len(block) else b""


def _text(block: bytes, entry, little: bool, base: int = 0) -> str:
    return _bytes(block, entry, little, base).split(b"\x00")[0].decode("utf-8", "replace").strip()


def exif_marks(block: bytes) -> dict:
    """What an Exif block (TIFF data) says that a media type is told by: {make, lens, custom, comment, burst,
    capture, camera} — each only when present."""
    out: dict = {}
    if len(block) < 8 or block[:2] not in (b"II", b"MM"):
        return out
    little = block[:2] == b"II"
    end = "<" if little else ">"
    try:
        first = struct.unpack_from(end + "I", block, 4)[0]
    except struct.error:
        return out
    top = _ifd(block, first, little)
    make = _text(block, top.get(0x010F), little)
    if make:
        out["make"] = make
    sub = _number(top.get(0x8769), little)
    if not sub:
        return out
    exif = _ifd(block, sub, little)
    lens = _text(block, exif.get(0xA434), little)
    if lens:
        out["lens"] = lens
    custom = _number(exif.get(0xA401), little)
    if custom is not None:
        out["custom"] = custom
    comment = _bytes(block, exif.get(0x9286), little, most=256)
    if len(comment) > 8:                              # 8 bytes naming the encoding, then the words
        body = comment[8:]
        words = body.decode("utf-16-be" if comment[:7] == b"UNICODE" and not little else
                            "utf-16-le" if comment[:7] == b"UNICODE" else "utf-8", "replace")
        out["comment"] = words.strip("\x00 ").strip()
    note = exif.get(0x927C)
    if note is not None:
        at = struct.unpack(end + "I", note[2])[0] if note[1] > 4 else -1
        if at >= 0 and block[at:at + len(APPLE)] == APPLE:
            apple = _ifd(block, at + len(APPLE), False)               # always big-endian, offsets from its start
            if _bytes(block, apple.get(0x000B), False, base=at, most=64).strip(b"\x00 "):
                out["burst"] = True
            capture = _number(apple.get(0x0014), False)
            if capture is not None:
                out["capture"] = capture                              # 1 ProRAW, 2 Portrait, 10 Photo …
            camera = _number(apple.get(0x002E), False)
            if camera is not None:
                out["camera"] = camera                                # 0 back wide, 1 back, 6 front
    return out


# ----------------------------------------------------------------------------- the types

def _front(lens: str) -> bool:
    return "front" in lens.lower() or "truedepth" in lens.lower()


def _screen(width: int, height: int, table=SCREENS) -> bool:
    return (min(width, height), max(width, height)) in table


def _is_screen_capture(path: str) -> bool:
    """macOS marks its own screenshots with an attribute (kept through a copy onto APFS)."""
    try:
        import shared_tags
        return bool(shared_tags.xattr_get(path, SCREEN_CAPTURE_XATTR))
    except Exception:  # noqa: BLE001 — no attributes here (exFAT, another system): told by the rest
        return False


def photo_types(path: str, marks: dict, size: tuple[int, int] | None, live: bool) -> set[str]:
    """A photo's types from what was read of it — the rules themselves, apart from the reading (so they can be
    tried on made-up values, and are the same list the iPhone's `MediaTypes.photoTypes` goes down)."""
    name = os.path.basename(path)
    ext = os.path.splitext(name)[1].lower()
    out: set[str] = set()
    if ext in RAW_EXTS:
        out.add("raw")
    if live:
        out.add("live")
    if marks.get("burst"):
        out.add("burst")
    custom, comment = marks.get("custom"), marks.get("comment", "")
    made_by_ai = comment.startswith("AI-generated")
    shot = comment.strip().lower() == "screenshot" or bool(_SCREENSHOT_NAME.search(name))
    if not shot and not marks.get("make") and not made_by_ai and ext == ".png" and size and _screen(*size):
        shot = True
    if shot:
        out.add("screenshot")
        return out                                    # a screenshot is nothing else a camera makes
    if _front(marks.get("lens", "")) or marks.get("camera") == 6:
        out.add("selfie")
    if custom in (7, 8) or marks.get("capture") == 2:
        out.add("portrait")
    if custom == 6:
        out.add("panorama")
    elif size and marks.get("make") and "portrait" not in out:
        long_side, short = max(size), max(1, min(size))
        if long_side >= PANO_LONG and long_side / short >= PANO_RATIO:
            out.add("panorama")
    return out


def video_types(path: str, info: dict) -> set[str]:
    """A video's types from `media_info.video_info`'s reading of it (fps, width, height, make, lens, camera_id)."""
    name = os.path.basename(path)
    out: set[str] = set()
    w, h = int(info.get("width") or 0), int(info.get("height") or 0)
    if _RECORDING_NAME.match(name) or (w and h and not info.get("make") and not info.get("lens")
                                       and _screen(w, h, RECORDING_SCREENS)):
        out.add("screenrec")
        return out
    if (info.get("fps") or 0) >= SLOMO_FPS:
        out.add("slomo")
    if _front(info.get("lens", "")) or str(info.get("camera_id", "")).strip().lower() == "front":
        out.add("selfie")
    return out


def read(path: str, kind: str) -> tuple[str, ...] | None:
    """The media types a photo (`kind` "image") or a video ("video") is — sorted keys of `TYPES`, () for none.
    None when the file couldn't be opened at all (asked again another time, never kept)."""
    try:
        if not os.path.isfile(path):
            return None
    except OSError:
        return None
    if kind == "video":
        import media_info
        return tuple(sorted(video_types(path, media_info.video_info(path))))
    if kind != "image":
        return ()
    import live_photo
    import media_info
    try:
        with open(path, "rb") as f:                   # can it be read at all? (a drive that's gone → asked again)
            f.read(16)
    except OSError:
        return None
    marks = exif_marks(live_photo._exif_of(path))     # noqa: SLF001 — the one Exif finder for JPEG / HEIC / PNG / TIFF
    size = None
    ext = os.path.splitext(path)[1].lower()
    # The picture's size is wanted for two rules only: a camera photo that may be a panorama, and a PNG without
    # a camera that may be a screenshot — so most files are never opened a second time.
    if (marks.get("make") and marks.get("custom") != 6) or (ext == ".png" and not marks.get("make")):
        size = media_info._image_size(path)           # noqa: SLF001
    live = False
    if ext not in RAW_EXTS and ext != ".png":
        try:
            live = bool(live_photo.motion_for(path))
        except Exception:  # noqa: BLE001 — a movie that can't be read isn't a Live Photo's
            live = False
    found = photo_types(path, marks, size, live)
    if "screenshot" not in found and ext == ".png" and not marks.get("make") and _is_screen_capture(path):
        found = {"screenshot"}
    return tuple(sorted(found))
