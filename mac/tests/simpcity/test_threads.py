import json, os, sys, tempfile, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import simpcity_threads as st
ok = bad = 0
def check(c, what):
    global ok, bad
    if c: ok += 1; print("ok  ", what)
    else: bad += 1; print("FAIL", what)
top = tempfile.mkdtemp(prefix="sct-")
drive = os.path.join(top, "Extreme SSD"); os.makedirs(os.path.join(drive, st.METADATA))
helen = os.path.join(drive, "People", "Helen Owen"); os.makedirs(os.path.join(helen, "simpcity"))
anna = os.path.join(drive, "People", "Anna"); os.makedirs(anna)
mac = st.Threads(os.path.join(top, "mac"))
U1, U2 = "https://simpcity.cr/threads/helen-owen.64622/", "https://simpcity.cr/threads/helen-two.777/"
mac.note(helen, U1)
check(mac.last(helen) == U1 and mac.for_folder(helen)[0].pages == 0, "a thread noted for a folder is offered for it")
d = json.load(open(st.Threads.drive_file(drive))); m = json.load(open(mac.mac_file))
check(d["format"] == st.FORMAT and U1 in d["folders"]["People/Helen Owen"]["threads"], "it is on the drive, by the drive-relative folder")
check(U1 in m["drives"]["Extreme SSD"]["folders"]["People/Helen Owen"]["threads"], "…and on the Mac, by the drive's name")
mac.note(helen, U1, "Helen Owen (IG)", 41, read=True)
r = mac.for_folder(helen)[0]
check(r.title == "Helen Owen (IG)" and r.pages == 41 and r.read > 0, "a run's title, last page and time are kept")
mac.note(helen, U1, "", 12, read=True)
check(mac.for_folder(helen)[0].pages == 41 and mac.for_folder(helen)[0].title == "Helen Owen (IG)", "a shorter read never takes pages or the title back")
# the iPhone writes the drive's file: a new thread for Anna, and Tags for Helen
doc = json.load(open(st.Threads.drive_file(drive)))
doc["by"] = "Photo Browser"
doc["folders"]["People/Anna"] = {"threads": {U2: {"title": "Anna", "pages": 3, "at": time.time(), "read": time.time()}}}
doc["folders"]["People/Helen Owen"]["tags"] = {"value": "beach, gym", "at": time.time()}
json.dump(doc, open(st.Threads.drive_file(drive), "w"))
check(mac.last(anna) == U2 and mac.tags(helen) == "beach, gym", "what the iPhone wrote on the drive is read by the Mac")
m = json.load(open(mac.mac_file))
check(U2 in m["drives"]["Extreme SSD"]["folders"]["People/Anna"]["threads"], "…and reaches the Mac's own copy")
# the drive loses its file: the Mac's copy puts it back
os.remove(st.Threads.drive_file(drive))
rows = mac.rows(drive)
check(len(rows) == 2 and os.path.isfile(st.Threads.drive_file(drive)), "a drive that lost its file gets the list back from the Mac")
# a second Mac (no copy) learns it from the drive
other = st.Threads(os.path.join(top, "mac2"))
check(len(other.rows(drive)) == 2 and other.tags(helen) == "beach, gym", "another Mac learns the list from the drive")
# removal crosses
other.remove(anna, U2)
check(mac.last(anna) == "" and len(mac.rows(drive)) == 1, "a thread taken off the list on one side is off on the other")
mac.note(anna, U2)
check(other.last(anna) == U2, "…and added again later, it is back on both")
# tags: later wins, clearing counts
mac.set_tags(helen, "red dress")
check(other.tags(helen) == "red dress", "the Tags line set later wins")
other.set_tags(helen, "")
check(mac.tags(helen) == "", "a Tags line cleared on purpose is cleared for both (not 'never set')")
check(mac.tags(anna) is None, "a folder with no Tags line says so")
# a record joins, dated as the record dates it — never over something newer
mac.remove(helen, U1)
mac.note_record(helen, {U1: {"title": "old", "pages": 99, "checked": time.time() - 3600}})
check(mac.last(helen) == "", "a record's older word doesn't undo a later removal")
mac.note_record(anna, {"https://simpcity.cr/threads/third.9/": {"title": "Third", "pages": 7, "checked": 1700000000}})
check(any(r.url.endswith("third.9/") and r.pages == 7 and r.read == 1700000000 for r in mac.for_folder(anna)), "a record's threads join the list with its own date")
# rename: threads follow, on both copies
new = os.path.join(drive, "People", "Anna K"); os.rename(anna, new)
mac.renamed([(anna, new)])
check(mac.last(anna) == "" and len(mac.for_folder(new)) == 2, "a renamed folder keeps its threads")
check(len(other.for_folder(new)) == 2 and not other.for_folder(anna), "…and the other copy follows (the old place lets go)")
# gather: every record on the drive
for who, url in (("Bea", "https://simpcity.cr/threads/bea.1/"), ("Cy", "https://simpcity.cr/threads/cy.2/")):
    f = os.path.join(drive, "Stars", who, "simpcity"); os.makedirs(f)
    json.dump({"format": "x", "threads": {url: {"title": who, "pages": 5, "checked": 1750000000}}}, open(os.path.join(f, ".simpcity.json"), "w"))
os.makedirs(os.path.join(drive, ".Trash", "Zed", "simpcity"))
json.dump({"threads": {"https://simpcity.cr/threads/zed.3/": {"checked": 1}}}, open(os.path.join(drive, ".Trash", "Zed", "simpcity", ".simpcity.json"), "w"))
n = mac.gather(drive)
check(n == 2 and mac.last(os.path.join(drive, "Stars", "Bea")).endswith("bea.1/"), f"Find on the Drive reads every record into the list ({n} new), hidden folders left alone")
check(mac.gather(drive) == 0, "…and a second look finds nothing new")
# off a drive: the Mac alone
loose = os.path.join(top, "Loose", "Dee"); os.makedirs(loose)
mac.note(loose, "https://simpcity.cr/threads/dee.4/")
check(mac.last(loose).endswith("dee.4/") and not os.path.exists(os.path.join(top, "Loose", st.METADATA)), "a folder on no drive is remembered on the Mac alone")
# a damaged drive file is never written over as if empty
open(st.Threads.drive_file(drive), "w").write("{not json")
bak = str(st.Threads.drive_file(drive)) + ".bak"
if os.path.exists(bak): os.remove(bak)
rows = mac.rows(drive)
check(len(rows) >= 4 and os.path.exists(str(st.Threads.drive_file(drive)) + ".damaged") and json.load(open(st.Threads.drive_file(drive)))["format"] == st.FORMAT, "a damaged file on the drive is kept aside and rebuilt from the Mac's copy")
check(mac.known_drives() == ["Extreme SSD"] and len(mac.remembered("Extreme SSD")) == len(rows), "the Mac's copy can be read with the drive unplugged")
print(f"\n{ok} passed, {bad} failed")
