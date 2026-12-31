"""Cases made by the Mac's own code: the iPhone's Swift must give the same answers."""
import json, os, sys, tempfile, time, shutil
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import simpcity as sc, simpcity_threads as st
out = {}
texts = ["Red Dress at the BEACH!", "café-crème déjà vu", "naïve_façade", "gym 2024 #legs", "日本語 テスト", "ß straße", "",
         "  spaced   out  ", "under_score and-hyphen", "emoji 🙂 here", "ＦＵＬＬ width", "A.B.C", "①②③ numbers", "Ünïcödé"]
out["words"] = [[t, sc._words(t)] for t in texts]
lines = ["beach, gym; red dress\nBeach,  GYM ", "", " , ; ", "Café, cafe, CAFÉ", "one", "a b  c,d"]
out["tagWords"] = [[l, sc.tag_words(l)] for l in lines]
tags = ["beach", "red dress", "gym", "café", "27"]
hay = [["At the beach today"], ["a Red-Dress moment", "nothing"], ["beaches"], ["GYM time; cafe after"], [], ["number 27!", "red  dress"], ["reddress"]]
out["tagsIn"] = [[h, tags, sc.tags_in(h, tags)] for h in hay]
A, B, C, D = "https://goonbox.cr/a", "https://goonbox.cr/b", "https://turbo.cr/c", "https://bunkr.cr/v/d"
long = "x" * 400 + " tail words"
parts = [
    ["Beach day", {"u": A}, {"u": B}],
    ["Beach:", {"u": A}, "Gym:", {"u": B, "l": "gym clip"}, "caption under the last"],
    [{"u": A}, "after the first", {"u": B}],
    [{"u": A, "l": "see https://x.com/abc here"}, {"u": B, "l": "site.com/path label"}],
    ["  ", {"u": A}, "", {"u": B}],
    [long, {"u": A}, long, {"u": B}, long],
    ["one", "two", {"u": A}, {"u": A}, "three", {"u": C, "l": "Red Dress"}, {"u": D}],
    [], None, [{"l": "no address"}, "only text"],
    ["Intro\nline two", {"u": A}, "Middle", {"u": B}, "End", {"u": C}],
]
out["nearTexts"] = [[p, sc.near_texts(p)] for p in parts]
out["megabytes"] = [[n, sc.megabytes(n)] for n in (0, 1, 999_999, 1_000_000, 5_500_000, 9_999_999, 10_000_000, 123_456_789)]
out["isBusy"] = [[w, sc.is_busy(w)] for w in ("HTTP 503", "HTTP 429 slow", "HTTP 404", "timed out", "HTTP 502", "HTTP 504", "")]

# the shared list: a document written by the Mac, and what the Mac makes of the same steps
top = tempfile.mkdtemp(prefix="scx-")
drive = os.path.join(top, "SSD"); os.makedirs(os.path.join(drive, st.METADATA))
for who in ("People/Helen", "People/Anna", "Stars/Bea"): os.makedirs(os.path.join(drive, who))
store = st.Threads(os.path.join(top, "mac"))
U1, U2, U3 = "https://simpcity.cr/threads/helen.1/", "https://simpcity.cr/threads/helen-b.2/", "https://simpcity.cr/threads/anna.3/"
h, a, b = (os.path.join(drive, x) for x in ("People/Helen", "People/Anna", "Stars/Bea"))
store.note(h, U1, "Helen one", 41, read=True); time.sleep(0.01)
store.note(h, U2, "Helen two", 3); time.sleep(0.01)
store.note(a, U3, "Anna", 7, read=True); time.sleep(0.01)
store.set_tags(h, "beach,  gym"); time.sleep(0.01)
store.remove(h, U2)
out["macDoc"] = json.load(open(st.Threads.drive_file(drive)))
out["macRows"] = [list(r) for r in store.rows(drive)]
out["macLast"] = {"People/Helen": store.last(h), "People/Anna": store.last(a), "Stars/Bea": store.last(b)}
out["macTags"] = {"People/Helen": store.tags(h), "People/Anna": store.tags(a)}
out["drive"] = drive
out["macHome"] = os.path.join(top, "mac")
json.dump(out, open(sys.argv[1] if len(sys.argv) > 1 else "cases.json", "w"), ensure_ascii=False)
print("cases written:", {k: (len(v) if hasattr(v, "__len__") else v) for k, v in out.items() if k not in ("macDoc",)})
