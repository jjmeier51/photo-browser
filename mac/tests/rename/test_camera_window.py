"""Rename as IMG_ and MOV_ by Date — the window, headless."""
import os, sys, tempfile, time
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from PySide6.QtWidgets import QApplication
app = QApplication([])
import rename_tools as rt, rename_window as rw
ok = bad = 0
def check(c, what):
    global ok, bad
    if c: ok += 1; print("ok  ", what)
    else: bad += 1; print("FAIL", what)
def blob(path, mtime):
    with open(path, "wb") as f: f.write(os.urandom(64))
    os.utime(path, (mtime, mtime))
def wait(cond, seconds=10):
    t0 = time.time()
    while not cond() and time.time() - t0 < seconds: app.processEvents(); time.sleep(0.01)
    return cond()
T0 = time.mktime((2021, 5, 1, 12, 0, 0, 0, 0, -1))
top = tempfile.mkdtemp(prefix="camw-")
d = os.path.join(top, "Trip"); os.makedirs(os.path.join(d, "Day 2"))
blob(os.path.join(d, "b.png"), T0 + 100); blob(os.path.join(d, "a.png"), T0 + 200); blob(os.path.join(d, "v.mp4"), T0)
blob(os.path.join(d, "Day 2", "x.jpg"), T0); blob(os.path.join(d, ".instagram.json"), T0)
got = []
class Tags:
    def __init__(self): self.moved = []
    def renamed(self, pairs, *a, **k): self.moved += list(pairs)
    def __getattr__(self, name): return lambda *a, **k: None
tags = Tags()
dlg = rw.CameraRenameDialog(None, d, tags, got.append)
check(wait(lambda: dlg.go.isEnabled()), "the dates are read in the background and the button comes on")
text = dlg.list.toPlainText()
check("IMG_0001.png" in text and "“b.png”" in text.split("IMG_0001.png")[1].split("\n")[0] and "MOV_0001.mp4" in text, "every new name is listed beside the name it replaces, with its date")
check("2 photos and 1 video" in dlg.head.text() and dlg.go.text() == "Rename 3 Files", f"the count is said: {dlg.head.text()} / {dlg.go.text()}")
check(dlg.caution.isVisibleTo(dlg) and "no capture date" in dlg.caution.text() and ".instagram.json" in dlg.caution.text(), "files with no date inside and a download folder are both said")
dlg.sub.setChecked(True)
check(wait(lambda: dlg.go.isEnabled() and dlg.go.text() == "Rename 4 Files") and "Day 2/" in dlg.list.toPlainText(), "with folders inside, each is numbered by itself")
dlg.sub.setChecked(False)
wait(lambda: dlg.go.isEnabled() and dlg.go.text() == "Rename 3 Files")
dlg._apply()
check(wait(lambda: bool(got)) and not got[0].failed and len(got[0].done) == 3, "Rename renames and reports back")
check(sorted(n for n in os.listdir(d) if not n.startswith(".") and os.path.isfile(os.path.join(d, n))) == ["IMG_0001.png", "IMG_0002.png", "MOV_0001.mp4"] and os.listdir(os.path.join(d, "Day 2")) == ["x.jpg"], "the folder's files have their camera names; the folder inside was left alone")
check(not hasattr(rw.CameraRenameDialog, "done") or rw.CameraRenameDialog.done is rw.QDialog.done, "the dialog's own done() is left alone")
e = os.path.join(top, "Empty"); os.makedirs(e)
dlg2 = rw.CameraRenameDialog(None, e, tags, got.append)
check(wait(lambda: "no photos or videos" in dlg2.head.text()) and not dlg2.go.isEnabled(), "a folder with none says so and offers nothing")
print(f"\n{ok} passed, {bad} failed")
os._exit(0 if bad == 0 else 1)
