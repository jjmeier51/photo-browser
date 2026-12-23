"""Clip Video — the engine: a stretch of a video cut out as a new video beside it, cropped as drawn, at a chosen size
and frame rate, with stickers on it (the window is `clip_window.py`).

One pass of ffmpeg does all of it: the stretch (`-ss … -t …`, exact to the frame — the video is re-encoded, so the
cut needn't fall on a key frame, and there is no limit to how long it is), the crop (in the picture as it's shown:
ffmpeg has turned a sideways video upright before any filter sees it), the size (the short side — 720p, 1080p, 1440p,
4K, or as cropped; larger than the video is allowed), the frame rate, and one transparent picture of the stickers
laid over every frame. The stickers are the photo editor's own layers (`photo_text`), painted once at the output's
size by the window — this file has no Qt in it.

**Colour.** A sticker is sRGB; a video frame is YCbCr by some matrix. The sticker picture is converted with the
*video's* matrix (BT.709 for HD, BT.601 for an old small video) and the video's own numbers are never converted —
so a sticker's red is the red that was drawn and nothing in the video shifts. An HDR video (PQ / HLG) either stays
HDR — 10-bit HEVC, only when there are no stickers, for an sRGB picture has no place on a PQ frame — or comes to
standard range through `hdr_lut` (the same table Export All Frames and the thumbnails use), stickers and all.

The new video takes the original's dates, its capture date and place inside (`-map_metadata 0`), and its
extended attributes; the window carries its tags over and adds "clipped".
"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass

import video_tools

TAG = "clipped"
LABEL = "clip"                                  # "<name> (clip).mp4"
SIZES = [(0, "As Cropped"), (720, "720p"), (1080, "1080p"), (1440, "1440p"), (2160, "4K")]      # the short side
RATES = [(0, "Same as the Video"), (24, "24 fps"), (25, "25 fps"), (30, "30 fps"), (50, "50 fps"), (60, "60 fps")]
MIN_LENGTH = 0.1                                # seconds: the shortest clip
MIN_SIDE = 16
LONGEST = 8192                  # the longer side an HEVC encoder takes; H.264's is half that (`H264_LONGEST`)
H264_LONGEST = 4096                                   # pixels: the smallest crop an encoder takes
FULL = (0.0, 0.0, 1.0, 1.0)
AUDIO = ["-c:a", "aac", "-b:a", "256k"]         # re-encoded: a copied stream can only be cut at its packets


class ClipError(Exception):
    pass


class Stopped(ClipError):
    pass


@dataclass
class Source:
    """What the editor needs to know of the video."""
    path: str
    duration: float = 0.0
    width: int = 0                               # as shown (a sideways video turned upright)
    height: int = 0
    fps: float = 30.0
    hdr: str = ""                                # "pq" / "hlg" / ""
    transfer: str = ""
    matrix: str = ""                             # the stream's own word for its YCbCr matrix ("bt709", "smpte170m", …)
    primaries: str = ""
    sound: bool = False


@dataclass
class Plan:
    """What the person chose."""
    start: float = 0.0
    end: float = 0.0
    crop: tuple[float, float, float, float] = FULL    # x, y, w, h — fractions of the picture as shown
    size: int = 0                                # the short side wanted; 0 = as cropped
    fps: float = 0.0                             # 0 = the video's own
    sound: bool = True
    keep_hdr: bool = True                        # an HDR video stays HDR when it can (no stickers on it)

    @property
    def length(self) -> float:
        return max(0.0, self.end - self.start)


def ffprobe() -> str | None:
    ff = video_tools.ffmpeg()
    if not ff:
        return None
    exe = os.path.join(os.path.dirname(ff), os.path.basename(ff).replace("ffmpeg", "ffprobe"))
    return exe if os.path.isfile(exe) else None


def read(path: str) -> Source:
    """The video's shape, length, rate and colour — one ffprobe. Raises ClipError when it can't be read."""
    exe = ffprobe()
    if exe is None:
        raise ClipError("ffmpeg isn't installed — clipping a video needs it (brew install ffmpeg)")
    try:
        r = subprocess.run([exe, "-v", "error", "-show_entries",
                            "stream=codec_type,width,height,avg_frame_rate,r_frame_rate,color_transfer,color_space,"
                            "color_primaries:stream_side_data=rotation:stream_tags=rotate:format=duration",
                            "-of", "json", path], capture_output=True, text=True, timeout=120)
        doc = json.loads(r.stdout or "{}")
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        raise ClipError(f"the video couldn't be read: {e}") from e
    streams = doc.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise ClipError("there's no picture in that file")
    try:
        w, h = int(video["width"]), int(video["height"])
    except (KeyError, TypeError, ValueError) as e:
        raise ClipError("the video's size couldn't be read") from e
    try:
        turn = abs(int(float((video.get("tags") or {}).get("rotate") or next(
            (d.get("rotation") for d in video.get("side_data_list") or [] if "rotation" in d), 0))))
    except (TypeError, ValueError):
        turn = 0
    if turn % 180 == 90:
        w, h = h, w
    fps = 30.0
    for key in ("avg_frame_rate", "r_frame_rate"):
        num, _, den = str(video.get(key) or "").partition("/")
        try:
            if float(num) > 0 and float(den or 1) > 0:
                fps = float(num) / float(den or 1)
                break
        except ValueError:
            continue
    try:
        duration = float((doc.get("format") or {}).get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    transfer = str(video.get("color_transfer") or "")
    return Source(path=path, duration=duration, width=w, height=h, fps=fps,
                  hdr={"smpte2084": "pq", "arib-std-b67": "hlg"}.get(transfer, ""), transfer=transfer,
                  matrix=str(video.get("color_space") or ""), primaries=str(video.get("color_primaries") or ""),
                  sound=any(s.get("codec_type") == "audio" for s in streams))


# ----------------------------------------------------------------------------- the arithmetic

def even(v: float) -> int:
    return max(2, int(round(v / 2.0)) * 2)


def clamp_crop(crop: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    x, y, w, h = (float(v) for v in crop)
    w, h = min(1.0, max(0.01, w)), min(1.0, max(0.01, h))
    return min(max(0.0, x), 1.0 - w), min(max(0.0, y), 1.0 - h), w, h


def crop_pixels(src: Source, crop: tuple[float, float, float, float]) -> tuple[int, int, int, int]:
    """The crop as whole pixels of the picture as shown: (x, y, w, h), sides even (a video's colour is kept at half
    size) and no smaller than an encoder takes, never over the edge."""
    x, y, w, h = clamp_crop(crop)
    pw = min(src.width - src.width % 2, max(MIN_SIDE, even(w * src.width)))
    ph = min(src.height - src.height % 2, max(MIN_SIDE, even(h * src.height)))
    px = min(max(0, int(round(x * src.width))), src.width - pw)
    py = min(max(0, int(round(y * src.height))), src.height - ph)
    return px, py, pw, ph


def out_size(src: Source, plan: Plan) -> tuple[int, int]:
    """The clip's width and height: the crop, its short side brought to the size chosen."""
    _x, _y, w, h = crop_pixels(src, plan.crop)
    if not plan.size:
        return w, h
    # By the shape as drawn, not as its whole pixels came out: a 9:16 box on a 1080-line video is 607.5 wide,
    # cut as 608 — and 1080p of that is 1080 × 1920, not × 1918.
    _fx, _fy, fw, fh = clamp_crop(plan.crop)
    ratio = (fw * src.width) / max(1e-6, fh * src.height)
    if abs(ratio - w / h) > 0.02:                       # (a box pushed to the smallest an encoder takes)
        ratio = w / h
    size = even(plan.size)
    ow, oh = (size, even(size / ratio)) if ratio <= 1 else (even(size * ratio), size)
    longest = max(ow, oh)
    if longest > LONGEST:                               # a thin strip at "4K" would be 38,400 wide: no encoder's
        ow, oh = even(ow * LONGEST / longest), even(oh * LONGEST / longest)
    return ow, oh


def out_fps(src: Source, plan: Plan) -> float:
    return float(plan.fps) if plan.fps else float(src.fps or 30.0)


def keeps_hdr(src: Source, plan: Plan, stickers: bool) -> bool:
    """Does the clip stay HDR? Only an HDR video, asked to, with nothing drawn on it."""
    return bool(src.hdr) and plan.keep_hdr and not stickers


def is_trim(plan: Plan, src: Source) -> bool:
    return plan.start > 0.02 or (src.duration and plan.end < src.duration - 0.02)


def matrix_for(src: Source) -> str:
    """The matrix a sticker is converted by — the video's own; untold, what players take it for (BT.709 from 720
    lines up, BT.601 below)."""
    known = {"bt709": "bt709", "smpte170m": "smpte170m", "bt470bg": "bt470bg", "bt2020nc": "bt2020", "bt2020c": "bt2020"}
    if src.matrix in known:
        return known[src.matrix]
    return "bt709" if min(src.width, src.height) >= 720 else "smpte170m"


def estimate(src: Source, plan: Plan, stickers: bool = False) -> int:
    """About how many bytes the clip comes to, at most (the encoders are set to come out no larger)."""
    w, h = out_size(src, plan)
    hevc = keeps_hdr(src, plan, stickers) or min(w, h) >= 2160
    mbps = (18 if hevc else 30) * (w * h) / (1920 * 1080) * max(0.6, out_fps(src, plan) / 30.0)
    return int(mbps * 1e6 / 8 * plan.length) + (int(256e3 / 8 * plan.length) if plan.sound and src.sound else 0)


def checked(src: Source, plan: Plan) -> Plan:
    """The plan made sound: the stretch inside the video and no shorter than a clip can be, the crop inside the
    picture."""
    end = plan.end if plan.end > 0 else src.duration
    if src.duration:
        end = min(end, src.duration)
    start = max(0.0, min(plan.start, max(0.0, end - MIN_LENGTH)))
    return Plan(start=start, end=max(end, start + MIN_LENGTH), crop=clamp_crop(plan.crop), size=int(plan.size or 0),
                fps=float(plan.fps or 0), sound=plan.sound, keep_hdr=plan.keep_hdr)


# ----------------------------------------------------------------------------- ffmpeg

def filters(src: Source, plan: Plan, overlay: bool) -> tuple[str, bool]:
    """The filter graph (its last pad is [out]) and whether the clip is HDR."""
    import frame_export
    x, y, w, h = crop_pixels(src, plan.crop)
    ow, oh = out_size(src, plan)
    hdr = keeps_hdr(src, plan, overlay)
    rate = [f"fps={plan.fps:g}"] if plan.fps else []
    shape = [f"crop={w}:{h}:{x}:{y}", f"scale={ow}:{oh}:flags=lanczos", "setsar=1", *rate]
    if src.hdr and not hdr:
        tone = frame_export._ffmpeg_filters(src.path, True)                    # → standard range, 8-bit RGB
        if not tone:
            raise ClipError("the HDR video couldn't be brought to standard range")
        back = "scale=out_color_matrix=bt709:out_range=limited,format=yuv420p"
        if overlay:
            return (f"[0:v]{','.join([*tone, *shape])}[v];[v][1:v]overlay=0:0:format=rgb[o];[o]{back}[out]"), False
        return f"[0:v]{','.join([*tone, *shape])},{back}[out]", False
    if overlay:
        m = matrix_for(src)
        return (f"[0:v]{','.join(shape)}[v];[1:v]scale=out_color_matrix={m}:out_range=limited,format=yuva444p[s];"
                f"[v][s]overlay=0:0:format=auto[out]"), hdr
    return f"[0:v]{','.join(shape)}[out]", hdr


def colour_args(src: Source, hdr: bool) -> list[str]:
    """How the clip says what its numbers mean. HDR's are in `video_tools.encoders`; a tone-mapped clip is BT.709;
    otherwise the video's own words, when it had any."""
    if hdr:
        return []
    if src.hdr:
        return ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
    out = []
    if src.matrix and src.matrix != "unknown":
        out += ["-colorspace", src.matrix]
    if src.primaries and src.primaries != "unknown":
        out += ["-color_primaries", src.primaries]
    if src.transfer and src.transfer != "unknown":
        out += ["-color_trc", src.transfer]
    return out


def command(src: Source, plan: Plan, overlay: str | None, codec: list[str], out: str) -> list[str]:
    import frame_export
    graph, hdr = filters(src, plan, bool(overlay))
    sound = ["-map", "0:a:0?", *AUDIO] if plan.sound and src.sound else ["-an"]
    decode = ["-hwaccel", "videotoolbox"] if video_tools.IS_MAC else []        # (falls back by itself)
    return [video_tools.ffmpeg(), "-y", "-v", "error", "-nostats", "-progress", "pipe:1", *decode,
            "-ss", frame_export.frame_time(plan.start), "-t", f"{plan.length:.6f}", "-i", src.path,
            *(["-i", overlay] if overlay else []),
            "-filter_complex", graph, "-map", "[out]", *sound, *codec, *colour_args(src, hdr),
            "-map_metadata", "0", "-movflags", "+use_metadata_tags", out]


def export(src: Source, plan: Plan, overlay: str | None = None, out: str | None = None, progress=None, stop=None) -> str:
    """The clip written beside the video ("<name> (clip).mp4", never over a file that's there). → its path.
    `overlay`: a transparent PNG of the stickers at exactly `out_size`. `progress(0…1)`; `stop()` true ends it
    and nothing is left behind (raises `Stopped`)."""
    if not video_tools.ffmpeg():
        raise ClipError("ffmpeg isn't installed — clipping a video needs it (brew install ffmpeg)")
    plan = checked(src, plan)
    final = out or video_tools.new_name(src.path, LABEL)
    folder, name = os.path.split(final)
    ext = os.path.splitext(name)[1] or ".mp4"
    tmp = os.path.join(folder, f".{os.path.splitext(name)[0]}.clipping{ext}")
    video_tools._remove(tmp)
    say = progress or (lambda _f: None)
    stopped = stop or (lambda: False)
    ow, oh = out_size(src, plan)
    hdr = keeps_hdr(src, plan, bool(overlay))
    # (HEVC over 1080p as everywhere else — and for anything too long for H.264, however short its other side)
    codecs = video_tools.encoders(2160 if max(ow, oh) > H264_LONGEST else min(ow, oh), hdr, src.transfer if hdr else "")
    reached = [0.0]

    def line(text: str) -> None:
        if text.startswith("out_time_ms=") and plan.length > 0:
            try:
                reached[0] = max(0.0, min(1.0, int(text.split("=", 1)[1]) / 1e6 / plan.length))
                say(reached[0] * 0.99)
            except ValueError:
                pass
    st = os.stat(src.path)
    done = False
    try:
        for codec in codecs:
            reached[0] = 0.0
            code, _last = video_tools._stream(command(src, plan, overlay, codec, tmp), line, stopped, 24 * 3600)
            if code == 0 and os.path.isfile(tmp) and os.path.getsize(tmp) > 1024:
                done = True
                break
            video_tools._remove(tmp)
            if stopped():
                raise Stopped("stopped")
            if reached[0] > video_tools.EARLY:
                break                                    # (failed well in: not the encoder — don't start over)
        if not done:
            raise ClipError(video_tools.said or "ffmpeg couldn't make the clip")
        try:
            import batch_crop
            import shared_tags
            import spare_folders
            if not spare_folders.on_exfat(folder):       # (there they'd become "._" files)
                batch_crop.copy_xattrs(src.path, tmp, skip={shared_tags.MARKER})    # a new file: its tags are its own
        except Exception:  # noqa: BLE001 — best effort
            pass
        if out is None and os.path.lexists(final):       # taken while it was being made
            final = video_tools.new_name(src.path, LABEL)
        os.replace(tmp, final)
        video_tools._put_dates(final, st)
        say(1.0)
        return final
    finally:
        if not done:
            video_tools._remove(tmp)
