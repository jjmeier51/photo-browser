import json, os, sys, tempfile, time
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from PySide6.QtWidgets import QApplication
app = QApplication([])
import simpcity_threads as st, simpcity_threads_window as sw
ok = bad = 0
def check(c, what):
    global ok, bad
    if c: ok += 1; print("ok  ", what)
    else: bad += 1; print("FAIL", what)
top = tempfile.mkdtemp(prefix="scw-")
drive = os.path.join(top, "Extreme SSD"); os.makedirs(os.path.join(drive, st.METADATA))
store = st.Threads(os.path.join(top, "mac"))
people = {}
for who in ("Helen Owen", "Anna", "Bea"):
    p = os.path.join(drive, "People", who); os.makedirs(p); people[who] = p
store.note(people["Helen Owen"], "https://simpcity.cr/threads/helen-owen.64622/", "Helen Owen — IG", 41, read=True)
store.note(people["Anna"], "https://simpcity.cr/threads/anna.5/")
# a drive not connected, remembered by the Mac
gone = os.path.join(top, "Old SSD"); os.makedirs(os.path.join(gone, st.METADATA)); os.makedirs(os.path.join(gone, "X"))
store.note(os.path.join(gone, "X"), "https://simpcity.cr/threads/x.9/", "Ex")
import shutil; shutil.rmtree(gone)
said, opened, shown = [], [], []
win = sw.ThreadsWindow(None, store, lambda: [drive], lambda f, u: opened.append((f, u)), shown.append, lambda: drive,
                       lambda t, l, u: said.append((t, l, u)))
win.show()
def rows(): return [(win.list.topLevelItem(i).text(0), win.list.topLevelItem(i).text(1), win.list.topLevelItem(i).text(4)) for i in range(win.list.topLevelItemCount())]
r = rows()
check(len(r) == 3 and ("Helen Owen", "Helen Owen — IG", "People") in r, f"the list shows each folder with its thread's title: {r}")
check(any("not connected" in x[2] for x in r), "a drive that isn't plugged in is still listed, marked so")
win.search.setText("helen ig"); check(len(rows()) == 1, "search narrows by folder, title and address")
win.search.setText("zzz"); check(win.list.isHidden() and "Nothing matches" in win.empty.text(), "nothing found says so")
win.search.setText("")
for i in range(win.list.topLevelItemCount()):
    if win.list.topLevelItem(i).text(0) == "Helen Owen": win.list.setCurrentItem(win.list.topLevelItem(i))
check(win.get_btn.isEnabled() and win.remove_btn.isEnabled(), "a connected folder can be downloaded from and removed")
win._get_new(); check(opened == [(people["Helen Owen"], "https://simpcity.cr/threads/helen-owen.64622/")], "Get New… opens the downloader on that folder with its thread")
win._show(); check(shown == [people["Helen Owen"]], "Show Folder goes there")
win._copy(); check(QApplication.clipboard().text().endswith("64622/"), "Copy Address copies it")
win._remove()
check(len(rows()) == 2 and said[-1][1] == "Undo" and os.path.isdir(people["Helen Owen"]), "Remove takes it off the list (the folder stays), with Undo")
back = said[-1][2](); check(len(rows()) == 3 and "back" in back, "Undo puts it back")
for i in range(win.list.topLevelItemCount()):
    if "not connected" in win.list.topLevelItem(i).text(4): win.list.setCurrentItem(win.list.topLevelItem(i))
check(not win.get_btn.isEnabled() and not win.remove_btn.isEnabled() and win.copy_btn.isEnabled(), "an unplugged drive's thread can be copied, not downloaded into")
f = os.path.join(drive, "Stars", "Cy", "simpcity"); os.makedirs(f)
json.dump({"threads": {"https://simpcity.cr/threads/cy.2/": {"title": "Cy", "pages": 5, "checked": 1750000000}}}, open(os.path.join(f, ".simpcity.json"), "w"))
win._find()
t0 = time.time()
while win.finding and time.time() - t0 < 10: app.processEvents(); time.sleep(0.01)
check(any(x[0] == "Cy" for x in rows()) and not win.finding and win.find_btn.text().startswith("Find"), f"Find Threads on the Drive lists a folder downloaded before ({win.status.text()})")
check(not hasattr(sw.ThreadsWindow, "done") or sw.ThreadsWindow.done is sw.QDialog.done, "the dialog's own done() is left alone")
win.close()
print(f"\n{ok} passed, {bad} failed")
