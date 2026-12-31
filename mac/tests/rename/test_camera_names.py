"""Rename as IMG_ and MOV_ by Date — the plan and the renames, on real files in a temporary folder."""
import hashlib, os, sys, tempfile, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import rename_tools as rt
from PIL import Image

ok = bad = 0
def check(c, what):
    global ok, bad
    if c: ok += 1; print("ok  ", what)
    else: bad += 1; print("FAIL", what)

def photo(path, taken=None, mtime=None, colour=(120, 30, 30)):
    im = Image.new("RGB", (64, 48), colour)
    exif = Image.Exif()
    if taken:
        exif[0x0110] = "Test Camera"
        ifd = exif.get_ifd(0x8769)
        ifd[0x9003] = taken                       # DateTimeOriginal
        exif[0x0132] = taken
    im.save(path, exif=exif) if path.lower().endswith((".jpg", ".jpeg")) else im.save(path)
    if mtime: os.utime(path, (mtime, mtime))

def blob(path, size, mtime):
    with open(path, "wb") as f: f.write(os.urandom(size))
    os.utime(path, (mtime, mtime))

def state(folder):
    out = {}
    for n in sorted(os.listdir(folder)):
        p = os.path.join(folder, n)
        if os.path.isfile(p):
            st = os.stat(p)
            out[hashlib.sha256(open(p, "rb").read()).hexdigest()] = (n, st.st_mtime_ns, getattr(st, "st_birthtime", 0), st.st_size)
    return out

DAY = 86400
T0 = time.mktime((2021, 5, 1, 12, 0, 0, 0, 0, -1))
top = tempfile.mkdtemp(prefix="cam-")
d = os.path.join(top, "Trip"); os.makedirs(d)
photo(os.path.join(d, "zebra.jpg"), "2019:03:01 10:00:00", T0 + 9 * DAY)        # oldest by EXIF, newest by file date
photo(os.path.join(d, "apple.jpg"), "2022:07:04 09:30:00", T0)                   # newest by EXIF, oldest by file date
photo(os.path.join(d, "IMG_0002.jpg"), "2020:01:01 08:00:00", T0 + DAY)          # already a camera name — and it must move
photo(os.path.join(d, "no-date.png"), None, time.mktime((2020, 6, 1, 0, 0, 0, 0, 0, -1)))   # no EXIF: its file date
photo(os.path.join(d, "raw-pair.jpg"), "2021:02:02 02:02:02", T0)
blob(os.path.join(d, "raw-pair.CR2"), 3000, time.mktime((2015, 1, 1, 0, 0, 0, 0, 0, -1)))     # (a RAW that can't be read, with an old file date)
photo(os.path.join(d, "live.jpg"), "2021:09:09 09:09:09", T0)
blob(os.path.join(d, "live.MOV"), 5000, T0 + 2 * DAY)                              # its Live Photo movie
blob(os.path.join(d, "live.AAE"), 300, T0)
blob(os.path.join(d, "zebra.jpg.xmp"), 200, T0)
blob(os.path.join(d, "clip-b.mp4"), 4000, time.mktime((2022, 1, 1, 0, 0, 0, 0, 0, -1)))
blob(os.path.join(d, "clip-a.mov"), 4100, time.mktime((2018, 1, 1, 0, 0, 0, 0, 0, -1)))
photo(os.path.join(d, "clip-a-Cover.jpg"), "2018:01:01 00:00:05", T0)
blob(os.path.join(d, "notes.txt"), 50, T0)
blob(os.path.join(d, ".simpcity.json"), 20, T0)
os.makedirs(os.path.join(d, "Sub"))
photo(os.path.join(d, "Sub", "inner.jpg"), "2017:01:01 00:00:00", T0)
live = lambda image, names: os.path.join(os.path.dirname(image), "live.MOV") if os.path.basename(image) == "live.jpg" else ""
before = state(d)
plan = rt.camera_plan(d, live=live)
new = {os.path.basename(r.path): r.new for r in plan.rows}
check(not plan.problems and plan.photos == 6 and plan.videos == 2, f"six photos and two videos are numbered ({plan.photos}, {plan.videos}) — a Live Photo's movie and a video's cover aren't counted")
check([new[n] for n in ("zebra.jpg", "IMG_0002.jpg", "no-date.png", "raw-pair.jpg", "live.jpg", "apple.jpg")] ==
      ["IMG_0001.jpg", "IMG_0002.jpg", "IMG_0003.png", "IMG_0004.jpg", "IMG_0005.jpg", "IMG_0006.jpg"],
      f"photos are IMG_0001… the oldest first by the date inside each (not the file's date, not the name): {new}")
check(new["clip-a.mov"] == "MOV_0001.mov" and new["clip-b.mp4"] == "MOV_0002.mp4", "videos are MOV_0001… the oldest first, extensions kept")
check(new["raw-pair.CR2"] == "IMG_0004.CR2", "a RAW and its JPEG share a number — placed by the date inside the JPEG, not the unreadable RAW's file date")
check(new["live.MOV"] == "IMG_0005.MOV" and new["live.AAE"] == "IMG_0005.AAE", "a Live Photo's movie and its edit sidecar take the photo's name")
check(new["zebra.jpg.xmp"] == "IMG_0001.jpg.xmp", "a “name.jpg.xmp” sidecar follows its photo")
check(new["clip-a-Cover.jpg"] == "MOV_0001-Cover.jpg", "a video's cover picture follows the video")
check("notes.txt" not in new and "inner.jpg" not in new and ".simpcity.json" not in new, "documents, hidden files and folders inside are left alone")
check(plan.no_capture == 4 and plan.records == [".simpcity.json"], f"files with no date inside are counted ({plan.no_capture}), and a downloader's record is noticed")
check(all(os.path.basename(r.old) != "IMG_0002.jpg" for r in plan.renames) and len(plan.renames) == len(plan.rows) - 1, "a file already rightly named isn't touched")
res = rt.apply_bulk(plan.renames, None)
after = state(d)
check(not res.failed and len(res.done) == len(plan.renames), f"every rename is made ({len(res.done)})")
check(set(after) == set(before) and all(after[h][1:] == before[h][1:] for h in before), "every file's bytes, modified date, created date and size are exactly as they were")
check(sorted(n for n, *_ in after.values()) == sorted([".simpcity.json", "IMG_0001.jpg", "IMG_0001.jpg.xmp", "IMG_0002.jpg", "IMG_0003.png", "IMG_0004.CR2", "IMG_0004.jpg", "IMG_0005.AAE", "IMG_0005.MOV", "IMG_0005.jpg", "IMG_0006.jpg", "MOV_0001-Cover.jpg", "MOV_0001.mov", "MOV_0002.mp4", "notes.txt"]), "the folder holds exactly the new names")
ex = Image.open(os.path.join(d, "IMG_0001.jpg")).getexif()
check(ex.get_ifd(0x8769).get(0x9003) == "2019:03:01 10:00:00" and ex.get(0x0110) == "Test Camera", "the EXIF inside is untouched (date taken, camera)")
again = rt.camera_plan(d, live=lambda image, names: os.path.join(os.path.dirname(image), "IMG_0005.MOV") if os.path.basename(image) == "IMG_0005.jpg" else "")
check(not again.renames and not again.problems, "running it again changes nothing")
# Undo: the same renames the other way round
back = rt.apply_bulk([rt.Rename(r.new, r.old, False) for r in reversed(res.done)], None)
check(not back.failed and {v[0] for v in state(d).values()} == {v[0] for v in before.values()}, "Undo puts every name back")

# names that trade places: old camera names in the wrong order
s = os.path.join(top, "Swap"); os.makedirs(s)
photo(os.path.join(s, "IMG_0001.jpg"), "2022:01:01 00:00:00", T0, (1, 2, 3))
photo(os.path.join(s, "IMG_0002.jpg"), "2020:01:01 00:00:00", T0, (4, 5, 6))
photo(os.path.join(s, "IMG_0003.jpg"), "2021:01:01 00:00:00", T0, (7, 8, 9))
h = {n: hashlib.sha256(open(os.path.join(s, n), "rb").read()).hexdigest() for n in os.listdir(s)}
p2 = rt.camera_plan(s)
r2 = rt.apply_bulk(p2.renames, None)
now = {n: hashlib.sha256(open(os.path.join(s, n), "rb").read()).hexdigest() for n in os.listdir(s)}
check(not r2.failed and now == {"IMG_0001.jpg": h["IMG_0002.jpg"], "IMG_0002.jpg": h["IMG_0003.jpg"], "IMG_0003.jpg": h["IMG_0001.jpg"]}, "names that trade places are traded — nothing written over, nothing left under a passing name")

# a new name held by something that isn't a photo or video stops the plan
c = os.path.join(top, "Clash"); os.makedirs(c)
blob(os.path.join(c, "clip.mp4"), 100, T0); blob(os.path.join(c, "clip.aae"), 10, T0); blob(os.path.join(c, "MOV_0001.aae"), 10, T0)
p3 = rt.camera_plan(c)
check(p3.problems and not p3.renames, f"a new name taken by another file stops it before anything is renamed ({p3.problems})")
# many files: five digits when there are more than 9,999 isn't needed here; four hold
m = os.path.join(top, "Many"); os.makedirs(m)
for i in range(12): blob(os.path.join(m, f"v{i}.mp4"), 10, T0 + i)
p4 = rt.camera_plan(m)
check([r.new for r in p4.rows][:3] == ["MOV_0001.mp4", "MOV_0002.mp4", "MOV_0003.mp4"] and p4.rows[-1].new == "MOV_0012.mp4", "numbers are four digits, in the order of the dates")
e = rt.camera_plan(os.path.join(top, "nowhere"))
check(e.problems and not e.rows, "a folder that can't be read says so")
print(f"\n{ok} passed, {bad} failed")
sys.exit(0 if bad == 0 else 1)
