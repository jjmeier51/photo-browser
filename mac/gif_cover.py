"""A few seconds of a video as an animated GIF — for a folder's cover (a moving thumbnail), or to keep.

`make(video, start, length, out)` writes the GIF. Two ways, in this order:

- **ffmpeg**, when it's installed: one pass that works out a palette for *this* clip and draws the frames with it
  (`palettegen` / `paletteuse`) — the difference between a GIF that looks like the video and one that looks like
  a 1990s web page. An HDR video is tone-mapped to standard range first, as Save Frame does.
- otherwise the Mac's own frame tool (`frame_export.frame_image` — the Swift helper), a frame at a time, put
  together with Pillow. Slower (a process per frame) and each frame gets its own 128 colours, but it needs
  nothing installed.

A cover is small on purpose: `COVER` (480 px on the long side, 12 frames a second) is ~1–4 MB for 3–5 seconds,
which both apps can animate in a grid of folders without strain. `PREVIEW` is what the Create GIF window loops
while you choose the moment — smaller and coarser, so it's back in about a second.

**A cover is a square of the frame** (`Framing`): tiles and highlight bubbles show a cover cropped square (the
bubble then cuts a circle from it), so the cover GIF is made of just that square — which the Create GIF window
lets you choose: `zoom` (1 = the largest square that fits the frame, up to `MOST_ZOOM`) and where its centre is.
Cut before the frames are shrunk, so a zoomed cover is as sharp as the video allows. Without a framing (Save
GIF…) the clip is the whole frame.

`shrink(data)` is for a GIF someone already has (Choose Cover… on a .gif): kept as it is when it's small, else
redrawn within the cover's size.

Nothing here touches the video; everything is written to a temporary folder and handed back.
"""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

import children
import frame_export
import video_tools

SHORTEST, LONGEST = 3.0, 5.0          # a cover clip's length, in seconds
MOST_BYTES = 12 * 1024 * 1024         # a cover GIF over this is made again smaller (both apps load covers whole)


@dataclass(frozen=True)
class Shape:
    side: int                         # the long side, in pixels
    fps: int
    colors: int = 160


COVER = Shape(480, 12)
PREVIEW = Shape(360, 8, 96)
SMALLER = Shape(360, 10, 128)         # the second try, when COVER came out over MOST_BYTES
SQUARE = Shape(400, 12)               # a framed (square) cover — every pixel of it is shown, so it needs fewer
SQUARE_SMALLER = Shape(320, 10, 128)
MOST_ZOOM = 4.0


@dataclass(frozen=True)
class Framing:
    """The square of the frame a cover is cut from: its centre as fractions of the frame's width and height,
    and a zoom — 1 is the largest square that fits, 2 a square half as wide."""
    cx: float = 0.5
    cy: float = 0.5
    zoom: float = 1.0

    def clamped(self, width: float, height: float) -> "Framing":
        """Zoom kept within 1…MOST_ZOOM and the centre moved so the square lies inside a frame that shape."""
        zoom = min(MOST_ZOOM, max(1.0, float(self.zoom)))
        if width <= 0 or height <= 0:
            return Framing(0.5, 0.5, zoom)
        side = min(width, height) / zoom
        hx, hy = side / (2 * width), side / (2 * height)
        return Framing(min(1 - hx, max(hx, float(self.cx))), min(1 - hy, max(hy, float(self.cy))), zoom)

    def box(self, width: float, height: float) -> tuple[float, float, float]:
        """(x, y, side) of the square in a frame `width` × `height`."""
        f = self.clamped(width, height)
        side = min(width, height) / f.zoom
        return f.cx * width - side / 2, f.cy * height - side / 2, side

    @property
    def plain(self) -> bool:
        return self.zoom <= 1.0001 and abs(self.cx - 0.5) < 1e-4 and abs(self.cy - 0.5) < 1e-4


class GifError(Exception):
    pass


def clamp(start: float, length: float, duration: float) -> tuple[float, float]:
    """`start` and `length` kept inside the video and the 3–5 s a cover runs (a video shorter than 3 s gives all
    of itself)."""
    duration = max(0.0, float(duration or 0))
    length = min(LONGEST, max(SHORTEST, float(length)))
    if duration and length > duration:
        length = duration
    start = max(0.0, float(start))
    if duration:
        start = min(start, max(0.0, duration - length))
    return round(start, 3), round(length, 3)


def available() -> str:
    """"ffmpeg", "helper" (the Mac's own frame tool) or "" — what can make a GIF here."""
    if video_tools.ffmpeg():
        return "ffmpeg"
    return "helper" if video_tools.helper() else ""


def _scale(shape: Shape) -> str:
    # the long side to `side`, never enlarged, even numbers (lanczos: fine lines survive the shrink)
    s = shape.side
    return (f"scale='if(gt(iw,ih),min({s},iw),-2)':'if(gt(iw,ih),-2,min({s},ih))':flags=lanczos")


def _crop(framing: Framing) -> str:
    # the square, worked out by ffmpeg from the frame it actually decoded (rotation applied): side = the short
    # side over the zoom, its corner kept inside the frame
    z, cx, cy = f"{max(1.0, framing.zoom):.4f}", f"{framing.cx:.5f}", f"{framing.cy:.5f}"
    return (f"crop='min(iw,ih)/{z}':'min(iw,ih)/{z}':'min(max({cx}*iw-ow/2,0),iw-ow)':"
            f"'min(max({cy}*ih-oh/2,0),ih-oh)'")


def _with_ffmpeg(ff: str, video: str, start: float, length: float, out: Path, shape: Shape,
                 stop: threading.Event | None, framing: Framing | None = None) -> None:
    chain = [*frame_export._ffmpeg_filters(video, True), *([_crop(framing)] if framing is not None else []),
             f"fps={shape.fps}", _scale(shape)]
    graph = (",".join(chain) + f",split[a][b];[a]palettegen=max_colors={shape.colors}:stats_mode=diff[p];"
             "[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle")
    cmd = [ff, "-y", "-v", "error", "-ss", frame_export.frame_time(start), "-t", f"{length:.3f}", "-i", video,
           "-an", "-filter_complex", graph, "-loop", "0", str(out)]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **children.OWN_GROUP)
    with children.tracked(proc):
        done = children.wait_or_stop(proc, lambda: stop is not None and stop.is_set())
        err = (proc.stderr.read() or b"").decode("utf-8", "replace").strip() if proc.stderr else ""
    if not done:
        raise GifError("stopped")
    if proc.returncode != 0 or not out.is_file() or out.stat().st_size < 64:
        raise GifError(err.splitlines()[-1] if err else "ffmpeg couldn't make the GIF")


def _with_frames(video: str, start: float, length: float, out: Path, shape: Shape,
                 stop: threading.Event | None, progress, framing: Framing | None = None) -> None:
    from PIL import Image
    n = max(2, int(round(length * shape.fps)))
    frames = []
    for i in range(n):
        if stop is not None and stop.is_set():
            raise GifError("stopped")
        im = frame_export.frame_image(video, start + i / shape.fps)
        if im is None:
            if not frames:
                raise GifError("the video's frames couldn't be read")
            break                                         # past its end: what there is
        if framing is not None:
            x, y, side = framing.box(*im.size)
            im = im.crop((int(round(x)), int(round(y)), int(round(x + side)), int(round(y + side))))
        if max(im.size) > shape.side:
            im.thumbnail((shape.side, shape.side), Image.Resampling.LANCZOS)
        frames.append(im.quantize(colors=shape.colors, method=Image.Quantize.MEDIANCUT,
                                  dither=Image.Dither.FLOYDSTEINBERG))
        if progress is not None:
            progress(i + 1, n)
    if len(frames) < 2:
        raise GifError("too little of the video could be read")
    frames[0].save(out, "GIF", save_all=True, append_images=frames[1:], duration=int(round(1000 / shape.fps)),
                   loop=0, optimize=False, disposal=1)


def make(video: str, start: float, length: float, shape: Shape = COVER, stop: threading.Event | None = None,
         progress=None, framing: Framing | None = None) -> bytes:
    """`length` seconds of `video` from `start`, as a looping GIF of `shape` — the whole frame, or the square
    `framing` says. Raises GifError (its text is for the person). `progress(done, of)` is called per frame on
    the slow way only."""
    how = available()
    if not how:
        raise GifError("Making a GIF needs ffmpeg (brew install ffmpeg) or the app's video helper.")
    tmp = Path(tempfile.mkdtemp(prefix="photo-browser-gif-"))
    out = tmp / "clip.gif"
    try:
        if how == "ffmpeg":
            try:
                _with_ffmpeg(video_tools.ffmpeg(), video, start, length, out, shape, stop, framing)
            except GifError as e:
                if str(e) == "stopped" or not video_tools.helper():
                    raise
                _with_frames(video, start, length, out, shape, stop, progress, framing)   # (a video ffmpeg can't read)
        else:
            _with_frames(video, start, length, out, shape, stop, progress, framing)
        return out.read_bytes()
    except OSError as e:
        raise GifError(str(e)) from e
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def make_cover(video: str, start: float, length: float, stop: threading.Event | None = None, progress=None,
               framing: Framing | None = None) -> bytes:
    """The clip as a cover — the square `framing` says (`SQUARE`), or with none the whole frame (`COVER`) — made
    again a size down when it came out too big to load comfortably."""
    first, second = (SQUARE, SQUARE_SMALLER) if framing is not None else (COVER, SMALLER)
    data = make(video, start, length, first, stop, progress, framing)
    if len(data) > MOST_BYTES:
        data = make(video, start, length, second, stop, progress, framing)
    return data


def info(data: bytes) -> tuple[int, int, int, float]:
    """(width, height, frames, seconds) of a GIF — (0, 0, 0, 0) when it isn't one."""
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data)) as im:
            if (im.format or "").upper() != "GIF":
                return 0, 0, 0, 0.0
            n = getattr(im, "n_frames", 1)
            total = 0.0
            for i in range(n):
                im.seek(i)
                total += float(im.info.get("duration", 100) or 100) / 1000
            return im.width, im.height, n, total
    except Exception:  # noqa: BLE001 — not a picture Pillow reads
        return 0, 0, 0, 0.0


def is_animated(path: str) -> bool:
    """Whether the file is a GIF with more than one frame (a cover that moves)."""
    if os.path.splitext(path)[1].lower() != ".gif":
        return False
    from PIL import Image
    try:
        with Image.open(path) as im:
            return getattr(im, "n_frames", 1) > 1
    except Exception:  # noqa: BLE001
        return False


def shrink(data: bytes, shape: Shape = COVER, most: int = MOST_BYTES) -> bytes:
    """A GIF someone already has, for a cover: as it is when it's within the cover's size and weight; otherwise
    redrawn at `shape.side` (every frame, its own timing kept). Raises GifError when it isn't a GIF."""
    from PIL import Image, ImageSequence
    w, h, n, _secs = info(data)
    if not n:
        raise GifError("that isn't a GIF")
    if max(w, h) <= shape.side and len(data) <= most:
        return data
    try:
        with Image.open(io.BytesIO(data)) as im:
            frames, times = [], []
            step = max(1, n // 120)                           # (a very long GIF: every other frame, and so on)
            for i, frame in enumerate(ImageSequence.Iterator(im)):
                if i % step:
                    continue
                f = frame.convert("RGB")
                f.thumbnail((shape.side, shape.side), Image.Resampling.LANCZOS)
                frames.append(f.quantize(colors=shape.colors, method=Image.Quantize.MEDIANCUT))
                times.append(int(float(frame.info.get("duration", 100) or 100) * step))
            out = io.BytesIO()
            frames[0].save(out, "GIF", save_all=True, append_images=frames[1:], duration=times, loop=0,
                           optimize=False, disposal=1)
            return out.getvalue()
    except (OSError, ValueError, IndexError) as e:
        raise GifError(f"that GIF couldn't be read ({e})") from e
