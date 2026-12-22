"""Video work for Photo Browser for Mac: putting a DASH video's two halves together (`mux`), upscaling a video to 1080p
or 4K (`upscale` — in place or as a new file, its metadata and dates kept; `upscale_1080` for the downloaders)
— and turning a WebM into an MP4
(`webm_to_mp4`, the SimpCity downloader), which only ffmpeg can do: AVFoundation doesn't open WebM.

On a Mac it's AVFoundation, through `video_helper.swift` — the iPhone app's own code for both, built once
with `swiftc` into ~/Library/Caches/PhotoBrowser/ (like the thumbnail helper). Without Xcode's tools,
ffmpeg does it when it's installed (`brew install ffmpeg`). With neither, a DASH video falls back to its
one-file version and no video is upscaled — the log says so once. A helper that won't build leaves the
compiler's output in `video_helper.log` beside it (`problem` says why it isn't there), so falling back to
ffmpeg — which tone-maps HDR its own way — is never silent. `PHOTO_BROWSER_VIDEO_HELPER` names a stand-in
helper and `PHOTO_BROWSER_FFMPEG` an ffmpeg (tests).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
IS_MAC = sys.platform == "darwin"
TARGET = 1080
_lock = threading.Lock()
_converting = threading.Semaphore(1)           # one WebM conversion at a time: each one uses every core
_helper: list[str] | None | bool = False       # False = not looked for yet
problem = ""                                   # why there's no helper, once it's been looked for
said = ""                                      # what the last ffmpeg / helper run that failed said (for the window)
MP4_AUDIO = {"aac", "alac", "mp3", "ac3", "eac3"}       # what an MP4 carries well; anything else is made AAC
note = ""                                      # set once when neither tool is here


def _source() -> Path | None:
    for base in (HERE, Path(getattr(sys, "_MEIPASS", HERE))):
        p = base / "video_helper.swift"
        if p.is_file():
            return p
    return None


def helper() -> list[str] | None:
    """The command that runs the helper, building it the first time (or when its source is newer)."""
    global _helper, problem
    with _lock:
        if _helper is not False:
            return _helper
        env = os.environ.get("PHOTO_BROWSER_VIDEO_HELPER")
        if env:
            _helper = env.split("\x1f")
            return _helper
        _helper = None
        src = _source()
        if not IS_MAC or src is None:
            problem = "the video helper isn't here"
            return None
        out = Path.home() / "Library" / "Caches" / "PhotoBrowser" / "video_helper"
        log = out.with_name("video_helper.log")
        if out.is_file() and out.stat().st_mtime >= src.stat().st_mtime:
            _helper = [str(out)]
            return _helper
        if subprocess.run(["xcode-select", "-p"], capture_output=True).returncode != 0:
            problem = "Xcode's Command Line Tools aren't installed (xcode-select --install)"
            return None                                    # no Command Line Tools: don't pop their installer
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            r = subprocess.run(["xcrun", "swiftc", "-O", "-parse-as-library", "-swift-version", "5", "-o", str(out),
                                str(src)], capture_output=True, text=True, timeout=900)
        except (OSError, subprocess.SubprocessError) as e:
            problem = f"the video helper couldn't be built ({e})"
            return None
        if r.returncode == 0 and out.is_file():
            _helper = [str(out)]
            try:
                log.unlink()
            except OSError:
                pass
        else:
            problem = f"the video helper didn't build — see {log}"
            try:
                log.write_text(f"swiftc failed ({r.returncode}) building {src}\n\n{r.stderr or ''}{r.stdout or ''}")
            except OSError:
                pass
        return _helper


def ffmpeg() -> str | None:
    env = os.environ.get("PHOTO_BROWSER_FFMPEG")
    if env is not None:
        return env or None
    for cand in (shutil.which("ffmpeg"), "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
        if cand and os.path.exists(cand):
            return cand
    return None


def available() -> str:
    """"helper", "ffmpeg" or "" — what will do the work."""
    global note
    if helper():
        return "helper"
    if ffmpeg():
        return "ffmpeg"
    note = ("Videos can't be put together or upscaled here — install Xcode's Command Line Tools "
            "(xcode-select --install) or ffmpeg (brew install ffmpeg).")
    return ""


def _run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None


# ----------------------------------------------------------------------------- the two jobs

def mux(video: str, audio: str, out: str, date: float = 0, lat=None, lng=None) -> bool:
    """`video` + `audio` → `out` (mp4), streams copied as they are."""
    tool = available()
    if tool == "helper":
        args = [*helper(), "mux", video, audio, out, str(int(date or 0))]
        if lat is not None and lng is not None:
            args += [str(lat), str(lng)]
        r = _run(args, 1800)
    elif tool == "ffmpeg":
        r = _run([ffmpeg(), "-y", "-v", "error", "-i", video, "-i", audio, "-map", "0:v:0", "-map", "1:a:0",
                  "-c", "copy", "-movflags", "+faststart", out], 1800)
    else:
        return False
    ok = r is not None and r.returncode == 0 and os.path.isfile(out) and os.path.getsize(out) > 0
    if not ok and os.path.exists(out):
        os.remove(out)
    return ok


def size(path: str) -> tuple[int, int] | None:
    """The size the video is shown at (turned as it plays)."""
    tool = available()
    if tool == "helper":
        r = _run([*helper(), "size", path], 120)
        try:
            w, h = (int(x) for x in r.stdout.split()[:2])
            return w, h
        except (AttributeError, ValueError):
            return None
    if tool == "ffmpeg":
        probe = ffmpeg().replace("ffmpeg", "ffprobe")
        r = _run([probe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                  "stream=width,height:stream_side_data=rotation:stream_tags=rotate", "-of", "json", path], 120)
        try:
            s = json.loads(r.stdout)["streams"][0]
            w, h = int(s["width"]), int(s["height"])
            rot = abs(int(float((s.get("tags") or {}).get("rotate") or
                                next((d.get("rotation") for d in s.get("side_data_list") or [] if "rotation" in d), 0))))
            return (h, w) if rot % 180 == 90 else (w, h)
        except (AttributeError, ValueError, KeyError, IndexError, TypeError):
            return None
    return None


TARGETS = {"1080p": 1080, "4K": 2160}           # the short side each one means
EARLY = 0.02                                     # an attempt that failed before this much was done: try the next way
# What an upscale makes, megabits a second — for the free-space check (`estimate`): Apple's highest-quality presets
# run about this (HEVC 4K ≈ half of H.264 4K); ffmpeg's settings are made to come out no larger.
MBPS = {(2160, "hevc"): 45, (2160, "h264"): 90, (1080, "h264"): 30, (1080, "hevc"): 18}


def encoders(target: int, hdr: bool, transfer: str = "") -> list[list[str]]:
    """ffmpeg's ways to encode an upscale, fastest first. On a Mac the video hardware (VideoToolbox): constant
    quality where the Mac has it (Apple silicon), else a bit rate (Intel); then the processor — the "faster"
    preset (x264 "medium" at 4K ran at a few frames a second: hours for a long video). 4K and HDR are HEVC (half the
    size at the same quality; HDR keeps its 10 bits), 1080p H.264."""
    hevc = hdr or target >= 2160
    rate = f"{MBPS[(2160 if target >= 2160 else 1080, 'hevc' if hevc else 'h264')]}M"
    color = ["-color_primaries", "bt2020", "-color_trc", transfer, "-colorspace", "bt2020nc"] if hdr else []
    out: list[list[str]] = []
    if hevc:
        pix_hw, pix_sw = ("p010le", "yuv420p10le") if hdr else ("yuv420p", "yuv420p")
        prof = ["-profile:v", "main10"] if hdr else []
        if IS_MAC:
            out.append(["-c:v", "hevc_videotoolbox", "-q:v", "65", *prof, "-pix_fmt", pix_hw, "-tag:v", "hvc1", *color])
            out.append(["-c:v", "hevc_videotoolbox", "-b:v", rate, "-maxrate", rate, *prof, "-pix_fmt", pix_hw,
                        "-tag:v", "hvc1", *color])
        if hdr:
            out.append(["-c:v", "libx265", "-crf", "19", "-preset", "fast", "-pix_fmt", pix_sw, "-tag:v", "hvc1", *color])
        else:                                          # (x265 is several times slower than x264: H.264 here)
            out.append(["-c:v", "libx264", "-crf", "18", "-preset", "faster", "-pix_fmt", "yuv420p"])
    else:
        if IS_MAC:
            out.append(["-c:v", "h264_videotoolbox", "-q:v", "70", "-pix_fmt", "yuv420p"])
            out.append(["-c:v", "h264_videotoolbox", "-b:v", rate, "-maxrate", rate, "-pix_fmt", "yuv420p"])
        out.append(["-c:v", "libx264", "-crf", "18", "-preset", "faster", "-pix_fmt", "yuv420p"])
    return out


def estimate(path: str, target: int, shown: tuple[int, int] | None = None) -> int:
    """About how many bytes an upscale of `path` will take (its length × `MBPS`, the sound added) — else, when its
    length can't be read, by its size and how many more pixels it gets."""
    secs = duration(path) or ((probe(path).get("duration") or 0) if ffmpeg() else 0)
    hevc = target >= 2160
    if secs:
        return int(secs * (MBPS[(2160 if hevc else 1080, "hevc" if hevc else "h264")] + 0.3) * 1e6 / 8)
    try:
        size_now = os.path.getsize(path)
    except OSError:
        return 0
    grow = (target / min(shown)) ** 2 if shown and min(shown) else (4 if hevc else 2)
    return int(size_now * max(1.0, grow * 0.6))


def duration(path: str) -> float | None:
    """The video's length in seconds, from its own header (media_info — no program run): None when unknown."""
    try:
        import media_info
        return media_info.video_duration(path)
    except Exception:  # noqa: BLE001
        return None
SIZE_TAG = "upscaled"


def _last_line(text: str | None) -> str:
    lines = [x.strip() for x in (text or "").splitlines() if x.strip()]
    return lines[-1] if lines else ""


def upscale_1080(path: str) -> str:
    """The video at `path`, upscaled so its short side is 1080 (never down), in place: "upscaled",
    "skipped" (already 1080p or more) or "failed" (left as it was). Its metadata and file dates are kept."""
    return upscale(path, TARGET)


def probe(path: str) -> dict:
    """What ffprobe says of the first video stream: {"duration", "fps", "transfer"} — what it can read."""
    ff = ffmpeg()
    if not ff:
        return {}
    exe = os.path.join(os.path.dirname(ff), os.path.basename(ff).replace("ffmpeg", "ffprobe"))
    r = _run([exe, "-v", "error", "-select_streams", "v:0", "-show_entries",
              "stream=avg_frame_rate,r_frame_rate,color_transfer,codec_name:format=duration", "-of", "json", path], 120)
    try:
        doc = json.loads(r.stdout)
        st = (doc.get("streams") or [{}])[0]
        out: dict = {"transfer": st.get("color_transfer") or "", "codec": st.get("codec_name") or ""}
        for key in ("avg_frame_rate", "r_frame_rate"):
            num, _, den = str(st.get(key) or "").partition("/")
            if num and float(num) > 0 and float(den or 1) > 0:
                out["fps"] = float(num) / float(den or 1)
                break
        out["duration"] = float((doc.get("format") or {}).get("duration") or 0)
        return out
    except (AttributeError, ValueError, KeyError, IndexError, TypeError, ZeroDivisionError):
        return {}


def new_name(path: str, label: str) -> str:
    """Where an upscale saved as a new file goes: "<name> (1080p).<ext>" beside the original (a WebM/MKV
    becomes an .mp4 — what comes out isn't one), never over a file that's there ("… (1080p) 2")."""
    folder, name = os.path.split(path)
    stem, ext = os.path.splitext(name)
    if ext.lower() not in (".mp4", ".mov", ".m4v"):
        ext = ".mp4"
    out = os.path.join(folder, f"{stem} ({label}){ext}")
    n = 2
    while os.path.lexists(out):
        out = os.path.join(folder, f"{stem} ({label}) {n}{ext}")
        n += 1
    return out


def _keep_attributes(src: str, dst: str) -> None:
    """The original's extended attributes onto the file replacing it — the tags a file carries
    (`com.photobrowser.tags`), Finder's tags and "where from". Best effort; nothing on a drive without them."""
    try:
        import shared_tags
        for name in shared_tags.xattr_names(src):
            if name == "com.apple.quarantine":
                continue
            value = shared_tags.xattr_get(src, name)
            if value is not None:
                try:
                    shared_tags.xattr_set(dst, name, value)
                except OSError:
                    pass
    except Exception:  # noqa: BLE001
        pass


def _stream(cmd: list[str], on_line, stop, timeout: float) -> tuple[int, str]:
    """Runs `cmd`, handing each line it prints to `on_line`; `stop()` true kills it. → (exit code, last line)."""
    import time as _time
    import children
    global said
    said = ""
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace",
                                **children.OWN_GROUP)
    except OSError as e:
        said = str(e)
        return 1, ""
    children.track(proc)                         # not left running (writing a hidden half-made video) when the app quits
    errors: list[str] = []

    def hear() -> None:                          # why it failed, when it does — it used to be thrown away
        for err in proc.stderr:
            if err.strip():
                errors.append(err.strip())
                del errors[:-6]
    threading.Thread(target=hear, daemon=True).start()
    last = ""
    started = _time.monotonic()
    killer_done = threading.Event()

    def watch() -> None:
        while not killer_done.wait(0.3):
            if (stop is not None and stop()) or _time.monotonic() - started > timeout:
                children.stop(proc, 1.0)
                return
    threading.Thread(target=watch, daemon=True).start()
    try:
        for line in proc.stdout:
            line = line.strip()
            if line:
                last = line
                on_line(line)
    finally:
        code = proc.wait()
        killer_done.set()
        children.forget(proc)
    if code != 0:
        said = " — ".join(errors[-2:])[-400:]
    return code, last


def upscale(path: str, target: int = TARGET, fps: float | None = None, out: str | None = None,
            progress=None, stop=None) -> str:
    """The video at `path` upscaled so its short side is `target` (1080, or 2160 for 4K) — never down. In
    place (`out` None: the file is replaced, its name, dates, metadata and attributes kept) or written to
    `out` (a new file; the original untouched). `fps` 30 or 60 retimes it as the iPhone's upscale does — frames
    repeated or dropped, none interpolated; None keeps the source's rate. `progress(0–1)` is called as it goes,
    `stop()` true abandons it (nothing is left behind). Returns "upscaled", "skipped" (already that size or
    more), "stopped" or "failed" (the original as it was).

    AVFoundation does it where the helper is built (H.264 at the highest quality; HEVC for HDR, which stays
    HDR); else ffmpeg (Lanczos, x264 CRF 17 — or 10-bit HEVC with the HDR curve kept for an HDR source)."""
    global problem
    st = os.stat(path)
    shown = size(path) or _ffprobe_size(path)          # (the helper can't read a WebM or an MKV; ffprobe can)
    if shown and min(shown) >= target:
        return "skipped"
    tool = available()
    if not tool:
        return "failed"
    final = out or path
    ext = os.path.splitext(final)[1].lower()
    ext = ext if ext in (".mp4", ".mov", ".m4v") else ".mp4"
    stem = os.path.join(os.path.dirname(final), f".{os.path.basename(final)}.upscaling")
    say = progress or (lambda _f: None)
    stopped = lambda: stop is not None and stop()      # noqa: E731
    for leftover in (stem + ".mov", stem + ".mp4", stem + ".m4v"):
        _remove(leftover)                              # (a run cut off by a crash or a power cut: gigabytes, hidden)

    def by_helper() -> tuple[str, str]:
        tmp = stem + ".mov"                            # AVFoundation writes QuickTime
        reached = [0.0]

        def line(text: str) -> None:
            if text.startswith("progress "):
                try:
                    reached[0] = max(0.0, min(1.0, float(text.split()[1])))
                    say(reached[0])
                except (ValueError, IndexError):
                    pass
        # 4K as HEVC: half the size of H.264 at the same quality, from the Mac's video hardware all the same; if
        # this Mac can't (it fails straight away), H.264 as before. A failure further in isn't the codec — never
        # start hours of work again for it.
        for codec in (["hevc", "h264"] if target >= 2160 else ["h264"]):
            reached[0] = 0.0
            _code, last = _stream([*helper(), "upscale", path, tmp, str(target), str(fps or 0), "progress", codec],
                                  line, stop, 8 * 3600)
            got = last if last in ("upscaled", "skipped", "failed") else "failed"
            if got != "failed" or stopped() or reached[0] > EARLY:
                break
            _remove(tmp)
        if got == "upscaled" and ext != ".mov" and ffmpeg() and not stopped():
            packed = stem + ext                        # a .mp4 name gets an MP4 inside: repacked, nothing re-encoded
            # (no "faststart": it writes the whole file a second time, for streaming over the web — not wanted here)
            r = _run([ffmpeg(), "-y", "-v", "error", "-i", tmp, "-map", "0", "-c", "copy", "-map_metadata", "0",
                      "-movflags", "+use_metadata_tags", packed], 3600)
            if r is not None and r.returncode == 0 and os.path.isfile(packed) and os.path.getsize(packed) > 0:
                _remove(tmp)
                tmp = packed
            else:
                _remove(packed)
        return got, tmp

    def by_ffmpeg() -> tuple[str, str]:
        tmp = stem + ext
        if shown is None or not ffmpeg():
            global said
            said = said or ("ffmpeg isn't installed" if not ffmpeg() else "it can't be read as a video")
            return "failed", tmp
        info = probe(path)
        total = info.get("duration") or 0
        hdr = info.get("transfer") in ("smpte2084", "arib-std-b67")
        scale = (f"scale={target}:-2" if shown[0] <= shown[1] else f"scale=-2:{target}") + ":flags=lanczos"
        vf = scale + (f",fps={int(fps)}" if fps else "")
        codecs = encoders(target, hdr, info.get("transfer") or "")
        sound = audio_codec(path)                      # Opus, Vorbis or PCM don't go into an MP4 as they are
        keep = not sound or sound in MP4_AUDIO or (ext == ".mov" and sound.startswith("pcm"))
        audio = ["-c:a", "copy"] if keep else ["-c:a", "aac", "-b:a", "192k"]

        reached = [0.0]

        def line(text: str) -> None:
            if total and text.startswith("out_time_ms="):
                try:
                    reached[0] = max(0.0, min(1.0, int(text.split("=", 1)[1]) / 1e6 / total))
                    say(reached[0])
                except ValueError:
                    pass
        decode = ["-hwaccel", "videotoolbox"] if IS_MAC else []    # the Mac's decoder too (falls back by itself)
        for codec in codecs:
            reached[0] = 0.0
            code, _last = _stream([ffmpeg(), "-y", "-v", "error", "-nostats", "-progress", "pipe:1", *decode,
                                   "-i", path, "-map", "0:v:0", "-map", "0:a?", "-vf", vf, *codec, *audio,
                                   "-map_metadata", "0", "-movflags", "+use_metadata_tags", tmp], line, stop, 12 * 3600)
            if code == 0 and os.path.isfile(tmp) and os.path.getsize(tmp) > 0:
                return "upscaled", tmp
            _remove(tmp)
            if stopped() or reached[0] > EARLY:
                break                                  # (failed well in: not the encoder — don't start over)
        return "failed", tmp

    outcome, tmp = by_helper() if tool == "helper" else by_ffmpeg()
    if outcome == "failed" and tool == "helper" and ffmpeg() and not stopped():
        _remove(tmp)                                   # what AVFoundation can't open (WebM, MKV, AVI), ffmpeg can
        outcome, tmp = by_ffmpeg()
    if stopped():
        outcome = "stopped"
    if outcome != "upscaled" or not os.path.isfile(tmp):
        for leftover in (stem + ".mov", stem + ext, tmp):
            _remove(leftover)
        if outcome not in ("skipped", "stopped") and said:
            problem = said                             # why, for the window
        return outcome if outcome in ("skipped", "stopped") else "failed"
    _keep_attributes(path, tmp)
    os.replace(tmp, final)
    _put_dates(final, st)
    say(1.0)
    return "upscaled"


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _put_dates(path: str, st: os.stat_result) -> None:
    """The original's created and modified dates onto what replaced it — together (clone_drive.put_dates): on a
    Mac a modified date set by itself afterwards drags the created date with it."""
    try:
        import clone_drive
        clone_drive.put_dates(path, st)
    except Exception:  # noqa: BLE001 — not a Mac, or the call isn't there: the modified date at least
        try:
            os.utime(path, (st.st_atime, st.st_mtime))
        except OSError:
            pass


def _ffprobe(path: str, *entries: str) -> dict:
    ff = ffmpeg()
    if not ff:
        return {}
    exe = os.path.join(os.path.dirname(ff), os.path.basename(ff).replace("ffmpeg", "ffprobe"))
    r = _run([exe, "-v", "error", *entries, "-of", "json", path], 120)
    try:
        return json.loads(r.stdout)
    except (AttributeError, ValueError):
        return {}


def _ffprobe_size(path: str) -> tuple[int, int] | None:
    """The size the video is shown at, by ffprobe — for what the helper can't read."""
    doc = _ffprobe(path, "-select_streams", "v:0", "-show_entries",
                   "stream=width,height:stream_side_data=rotation:stream_tags=rotate")
    try:
        s0 = doc["streams"][0]
        w, h = int(s0["width"]), int(s0["height"])
        rot = abs(int(float((s0.get("tags") or {}).get("rotate") or
                            next((d.get("rotation") for d in s0.get("side_data_list") or [] if "rotation" in d), 0))))
        return (h, w) if rot % 180 == 90 else (w, h)
    except (ValueError, KeyError, IndexError, TypeError):
        return None


def audio_codec(path: str) -> str:
    """The first sound track's codec ("aac", "opus", "pcm_s16le"…), "" when there's none or it can't be told."""
    doc = _ffprobe(path, "-select_streams", "a:0", "-show_entries", "stream=codec_name")
    try:
        return str(doc["streams"][0].get("codec_name") or "")
    except (KeyError, IndexError, TypeError):
        return ""


# ----------------------------------------------------------------------------- turning a video

def rotation(path: str) -> int | None:
    """How the video is turned for showing, counter-clockwise in degrees (ffprobe's sense): 0, 90, 180, -90.
    None when ffprobe isn't here or can't read it."""
    ff = ffmpeg()
    if not ff:
        return None
    exe = os.path.join(os.path.dirname(ff), os.path.basename(ff).replace("ffmpeg", "ffprobe"))
    r = _run([exe, "-v", "error", "-select_streams", "v:0", "-show_entries",
              "stream_side_data=rotation:stream_tags=rotate", "-of", "json", path], 120)
    try:
        st = (json.loads(r.stdout).get("streams") or [{}])[0]
        for d in st.get("side_data_list") or []:
            if "rotation" in d:
                return int(round(float(d["rotation"])))
        old = (st.get("tags") or {}).get("rotate")              # the older tag: clockwise
        return -int(round(float(old))) if old not in (None, "") else 0
    except (AttributeError, ValueError, KeyError, IndexError, TypeError):
        return None


def rotate(path: str, quarters: int) -> str:
    """Turns the video `quarters` quarter-turns clockwise (2 = upside down → upright), in place and **without
    re-encoding**: only the "show it turned" note in the file changes (what a phone writes when it's held
    sideways), so nothing is lost and it takes a moment. Its metadata, dates and attributes are kept.
    Returns "rotated", "unchanged" (a full turn), "no-tool" (needs ffmpeg), "unsupported" (a WebM/MKV has no
    such note) or "failed" (left as it was)."""
    q = quarters % 4
    if q == 0:
        return "unchanged"
    ff = ffmpeg()
    if not ff:
        return "no-tool"
    ext = os.path.splitext(path)[1].lower()
    if ext not in (".mp4", ".mov", ".m4v"):
        return "unsupported"
    now = rotation(path)
    if now is None:
        return "failed"
    new = (now - 90 * q) % 360
    if new > 180:
        new -= 360
    st = os.stat(path)
    folder, name = os.path.split(path)
    tmp = os.path.join(folder, f".{name}.turning{ext}")
    done = False
    for maps in (["-map", "0"], ["-map", "0:v", "-map", "0:a?"]):       # every track; else the picture and sound
        r = _run([ff, "-y", "-v", "error", "-display_rotation", str(new), "-i", path, *maps, "-c", "copy",
                  "-map_metadata", "0", "-movflags", "+faststart+use_metadata_tags", tmp], 3600)
        if r is not None and r.returncode == 0 and os.path.isfile(tmp) and os.path.getsize(tmp) > 0 \
                and rotation(tmp) == new:
            done = True
            break
        if os.path.exists(tmp):
            os.remove(tmp)
    if not done:
        return "failed"
    _keep_attributes(path, tmp)
    os.replace(tmp, path)
    os.utime(path, (st.st_atime, st.st_mtime))
    return "rotated"


# ----------------------------------------------------------------------------- WebM → MP4

def is_matroska(path: str) -> bool:
    """WebM/Matroska: the file starts with the EBML header."""
    try:
        with open(path, "rb") as f:
            return f.read(4) == b"\x1a\x45\xdf\xa3"
    except OSError:
        return False


def is_mp4(path: str) -> bool:
    """An MP4/QuickTime file (an `ftyp` box first) — a host can serve one under a .webm name."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
        return head[4:8] == b"ftyp"
    except OSError:
        return False


_H264 = (["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p"],
         ["-c:v", "h264_videotoolbox", "-q:v", "65", "-pix_fmt", "yuv420p"])     # no libx264: the Mac's encoder


def webm_to_mp4(src: str, out: str) -> str:
    """The WebM at `src` as an MP4 at `out` that the iPhone, Photos and QuickTime play: its VP8/VP9/AV1
    picture as H.264 (x264 CRF 18 — visually the same; the Mac's hardware encoder when ffmpeg has no
    x264), its Opus/Vorbis sound as AAC, at the same size and frame rate (an odd width or height made
    even — H.264 needs that), its metadata (a creation date) carried over. `src` is left as it is.
    Returns "converted", "renamed" (it was an MP4 all along, only named .webm — copied as it is),
    "no-tool" (no ffmpeg here) or "failed" (`out` is never left behind then)."""
    if is_mp4(src) and not is_matroska(src):
        try:
            shutil.copyfile(src, out)
            return "renamed"
        except OSError:
            return "failed"
    ff = ffmpeg()
    if not ff:
        return "no-tool"
    with _converting:
        for codec in _H264:
            r = _run([ff, "-y", "-v", "error", "-i", src, "-map", "0:v:0", "-map", "0:a:0?",
                      "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", *codec, "-c:a", "aac", "-b:a", "192k",
                      "-map_metadata", "0", "-movflags", "+faststart", "-f", "mp4", out], 4 * 3600)
            if r is not None and r.returncode == 0 and os.path.isfile(out) and os.path.getsize(out) > 1024:
                return "converted"
            if os.path.exists(out):
                os.remove(out)
    return "failed"
