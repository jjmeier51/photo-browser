"""The downloader window and the shared thread list — with every page load held back: nothing here asks SimpCity
for anything."""
import json, os, sys, tempfile, time
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox --disable-gpu")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
app = QApplication([])
import simpcity_downloader as sd, simpcity_threads as st
loads = []
sd.QWebEngineView.load = lambda self, url: loads.append(url.toString())        # nothing is asked of any website here
sd.QWebEnginePage.load = lambda self, url: loads.append(url.toString())
ok = bad = 0
def check(c, what):
    global ok, bad
    if c: ok += 1; print("ok  ", what)
    else: bad += 1; print("FAIL", what)
top = tempfile.mkdtemp(prefix="scd-")
drive = os.path.join(top, "SSD"); os.makedirs(os.path.join(drive, st.METADATA))
person = os.path.join(drive, "People", "Helen"); os.makedirs(person)
store = st.Threads(os.path.join(top, "mac")); st._default = store
U1, U2 = "https://simpcity.cr/threads/helen.1/", "https://simpcity.cr/threads/helen-b.2/"
# the iPhone gave this folder two threads and a Tags line (written straight to the drive's file)
json.dump({"format": st.FORMAT, "version": 1, "by": "Photo Browser", "folders": {"People/Helen": {
    "threads": {U1: {"title": "Helen", "pages": 4, "at": 100.0, "read": 100.0}, U2: {"title": "Helen B", "pages": 0, "at": 200.0}},
    "tags": {"value": "beach, gym", "at": 150.0}}}}, open(st.Threads.drive_file(drive), "w"))
win = sd.SimpCityWindow(person)
check(win.address.text() == U2, f"a folder with no record opens with the thread the iPhone gave it last ({win.address.text()})")
check(win.tag_edit.text() == "beach, gym", "…and with the Tags line the iPhone set")
check(win.address.completer() is not None and win.address.completer().model().rowCount() == 2, "its several threads are offered as the address is typed")
win.tag_edit.setText("red dress"); win._share_tags()
check(store.tags(person) == "red dress", "a Tags line changed on the Mac goes into the shared list")
win._list_thread(U1, "Helen (new title)", 9, read=True)
r = [x for x in store.for_folder(person) if x.url == U1][0]
check(r.title == "Helen (new title)" and r.pages == 9 and r.read > 100, "a run's title and last page go into the shared list")
win.close()
# a folder with a record: the record's threads join the list, and the record's last thread is what opens
rec_dir = os.path.join(drive, "People", "Anna", "simpcity"); os.makedirs(rec_dir)
import simpcity as sc
rec = sc.Record.load(rec_dir); rec.note_thread("https://simpcity.cr/threads/anna.3/", "Anna", 7); rec.save()
win2 = sd.SimpCityWindow(os.path.dirname(rec_dir))
check(win2.address.text() == "https://simpcity.cr/threads/anna.3/" and store.last(os.path.dirname(rec_dir)) == "https://simpcity.cr/threads/anna.3/", "opening a folder downloaded before puts its record's thread on the list")
win3 = sd.SimpCityWindow(person, thread="https://simpcity.cr/threads/asked.5/")
check(win3.address.text() == "https://simpcity.cr/threads/asked.5/", "a thread asked for (from SimpCity Threads…) is what opens")
check(all("simpcity.cr" in u or u == "" for u in loads) and len(loads) >= 3, f"(page loads were held back: {len(loads)})")
win2.close(); win3.close()
print(f"\n{ok} passed, {bad} failed")
os._exit(0 if bad == 0 else 1)
