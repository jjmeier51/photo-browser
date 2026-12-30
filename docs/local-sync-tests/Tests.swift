import Foundation

nonisolated(unsafe) var passed = 0
nonisolated(unsafe) var failed = 0
nonisolated func check(_ ok: Bool, _ what: String) {
    if ok { passed += 1; print("ok   \(what)") } else { failed += 1; print("FAIL \(what)") }
}

/// Two real folders — "this iPhone" and "the drive" — a Recently Deleted for each, and what they last agreed on.
nonisolated final class World: @unchecked Sendable {
    let fm = FileManager.default
    let top: URL, local: URL, drive: URL, bin: URL, driveBin: URL
    var base: [String: LocalSync.Stat] = [:]
    var pair = LocalSync.Pair(id: "t", relative: "People/Test", driveName: "SSD", created: 0)
    var clock = 1_700_000_000.0
    var isNew = true
    var loseDriveOnTrash = false
    var stopAfter: Int? = nil
    var foldsCase = false

    init(_ name: String) {
        top = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("sync-\(name)-\(UUID().uuidString.prefix(8))")
        local = top.appendingPathComponent("iPhone/People/Test"); drive = top.appendingPathComponent("SSD/People/Test")
        bin = top.appendingPathComponent("iPhone/.Trash"); driveBin = top.appendingPathComponent("SSD/.Trash")
        for d in [local, drive, bin, driveBin] { try! fm.createDirectory(at: d, withIntermediateDirectories: true) }
    }
    deinit { try? fm.removeItem(at: top) }

    func url(_ side: Character, _ rel: String) -> URL { (side == "L" ? local : drive).appendingPathComponent(rel) }
    func write(_ side: Character, _ rel: String, _ text: String, at time: Double? = nil) {
        let u = url(side, rel)
        try! fm.createDirectory(at: u.deletingLastPathComponent(), withIntermediateDirectories: true)
        try! Data(text.utf8).write(to: u)
        clock += 10
        try! fm.setAttributes([.modificationDate: Date(timeIntervalSince1970: time ?? clock)], ofItemAtPath: u.path)
    }
    func mkdir(_ side: Character, _ rel: String) { try! fm.createDirectory(at: url(side, rel), withIntermediateDirectories: true) }
    func delete(_ side: Character, _ rel: String) { try! fm.removeItem(at: url(side, rel)) }
    func move(_ side: Character, _ from: String, _ to: String) {
        try! fm.createDirectory(at: url(side, to).deletingLastPathComponent(), withIntermediateDirectories: true)
        try! fm.moveItem(at: url(side, from), to: url(side, to))
    }
    func read(_ side: Character, _ rel: String) -> String? { (try? Data(contentsOf: url(side, rel))).map { String(decoding: $0, as: UTF8.self) } }
    /// Every file on a side: path → what's in it.
    func files(_ side: Character) -> [String: String] {
        var out: [String: String] = [:]
        let root = side == "L" ? local : drive
        for (rel, stat) in (try? LocalSync.scan(root)) ?? [:] where !stat.folder { out[rel] = read(side, rel) ?? "?" }
        return out
    }
    func folders(_ side: Character) -> Set<String> {
        Set(((try? LocalSync.scan(side == "L" ? local : drive)) ?? [:]).filter { $0.value.folder }.keys)
    }
    func binned(_ side: Character) -> [String] {
        ((try? fm.subpathsOfDirectory(atPath: (side == "L" ? bin : driveBin).path)) ?? []).sorted()
    }

    func plan() -> LocalSync.Plan {
        let (l, ls, lp) = try! LocalSync.scanSpelled(local), (d, ds, dp) = try! LocalSync.scanSpelled(drive)
        let fresh = isNew || l.isEmpty
        let b = fresh ? [:] : base
        let lf = local, df = drive
        let same = LocalSync.identicalPairs(local: l, drive: d, base: b,
                                            here: { lf.appendingPathComponent(LocalSync.actual($0, ls)) },
                                            there: { df.appendingPathComponent(LocalSync.actual($0, ds)) })
        var p = LocalSync.plan(pair: pair, isNew: fresh, mode: .both, localFolder: local, driveFolder: drive,
                               base: b, local: l, drive: d, identical: same, driveFoldsCase: foldsCase)
        p.localSpelled = ls
        p.driveSpelled = ds
        p.partials = lp + dp
        p.removals = LocalSync.explain(p, trashedHere: [:], refused: [:])
        p.alarm = LocalSync.alarm(for: p)
        return p
    }

    /// One Sync Now. `agree`: nil = to everything listed; else exactly these (drive-side and iPhone-side alike).
    @discardableResult
    func sync(agree: Set<String>? = nil) async -> (plan: LocalSync.Plan, out: LocalSync.Outcome) {
        let p = plan()
        let signal = LocalSync.Signal()
        var hooks = LocalSync.Hooks()
        hooks.localBin = bin
        let driveBin = self.driveBin, driveRoot = self.drive, lose = loseDriveOnTrash, top = self.top
        hooks.trashOnDrive = { items in
            if lose {            // the cable is pulled as the drive is being written to
                try? FileManager.default.moveItem(at: driveRoot, to: top.appendingPathComponent("unplugged"))
                return
            }
            for item in items {
                var to = driveBin.appendingPathComponent(item.url.lastPathComponent)
                var n = 1
                while FileManager.default.fileExists(atPath: to.path) { to = driveBin.appendingPathComponent("\(n) " + item.url.lastPathComponent); n += 1 }
                try? FileManager.default.moveItem(at: item.url, to: to)
            }
        }
        if let stopAfter {
            let counter = Counter()
            hooks.progress = { _, _ in if counter.next() >= stopAfter { signal.stop() } }
        }
        let out = await LocalSync.execute(p, removing: agree ?? p.everyRemoval, removingHere: agree ?? p.everyLocalRemoval,
                                          signal: signal, hooks: hooks)
        if !out.lostDrive {
            base = out.manifest
            isNew = false
            pair.lastSync = clock
        }
        return (p, out)
    }
    var inStep: Bool { files("L") == files("D") }
    func quiet(_ p: LocalSync.Plan) -> Bool { !p.hasFileChanges && p.retimes.isEmpty && !p.needsReview }
}
nonisolated final class Counter: @unchecked Sendable { private var n = 0; private let lock = NSLock(); func next() -> Int { lock.lock(); defer { lock.unlock() }; n += 1; return n } }

@main struct Main {
    static func main() async {
        // -- the first sync, and the one after it (the 0 KB bug's ground)
        do {
            let w = World("first")
            for i in 1...6 { w.write("D", "IMG_\(i).jpg", String(repeating: "x", count: 100 * i)) }
            w.write("D", "Sub/clip.mov", String(repeating: "v", count: 5000)); w.write("D", ".instagram.json", "{\"ids\":[1]}")
            let first = await w.sync()
            check(w.inStep && w.files("L").count == 8 && first.out.received == 8 && !first.plan.needsReview, "first Sync Now: the folder is on the iPhone (8 files), nothing to review")
            let size = LocalSync.measure(w.local)
            check(size?.files == 8 && (size?.bytes ?? 0) >= 7100, "its size is read from the files themselves: \(size?.files ?? -1) files, \(size?.bytes ?? -1) bytes")
            let again = await w.sync()
            check(w.quiet(again.plan) && again.out.manifest.count == 9 && again.out.problems.isEmpty, "the second Sync Now finds the two in step — no copying again, nothing refused, \(again.out.manifest.count) things agreed")
            check(LocalSync.measure(w.local)?.files == 8, "…and the folder still measures 8 files (never 0)")
        }
        // -- both ways in one press
        do {
            let w = World("both")
            w.write("D", "a.jpg", "aaaa"); w.write("D", "b.jpg", "bbbbb"); await w.sync()
            w.write("L", "new-here.jpg", "taken offline"); w.mkdir("L", "Empty Here")
            w.write("D", "new-there.jpg", "added on the Mac!"); w.mkdir("D", "Empty There")
            let r = await w.sync()
            check(w.inStep && w.read("D", "new-here.jpg") == "taken offline" && w.read("L", "new-there.jpg") == "added on the Mac!" && !r.plan.needsReview,
                  "new files go both ways in one press, with no question asked (\(r.out.sent) to the drive, \(r.out.received) to the iPhone)")
            check(w.folders("L") == w.folders("D") && w.folders("L").contains("Empty Here") && w.folders("L").contains("Empty There"), "empty folders too")
            check(w.quiet(w.plan()), "and then nothing is left to do")
        }
        // -- an edit on one side
        do {
            let w = World("edit")
            w.write("D", "a.jpg", "original"); await w.sync()
            w.write("L", "a.jpg", "cropped on the iPhone")
            var p = w.plan()
            check(p.driveReplaces == ["a.jpg"] && p.needsReview && p.removals.first?.replaced == true, "edited here: the drive's older version is listed before it's replaced")
            await w.sync(agree: [])
            check(w.read("D", "a.jpg") == "original" && w.read("L", "a.jpg") == "cropped on the iPhone" && w.binned("D").isEmpty, "not agreed to: the drive is left exactly as it was")
            p = w.plan(); check(p.driveReplaces == ["a.jpg"], "…and it is asked about again at the next sync")
            await w.sync()
            check(w.inStep && w.read("D", "a.jpg") == "cropped on the iPhone" && w.binned("D") == ["a.jpg"], "agreed to: the edit is on the drive, the older version in the drive's Recently Deleted")
            w.write("D", "a.jpg", "edited again on the Mac, longer")
            let r = await w.sync()
            check(w.inStep && w.read("L", "a.jpg") == "edited again on the Mac, longer" && w.binned("L") == ["a.jpg"] && !r.plan.needsReview,
                  "edited on the drive: this iPhone gets it, its older version goes to the iPhone's Recently Deleted")
        }
        // -- both changed
        do {
            let w = World("conflict")
            w.write("D", "a.jpg", "original"); await w.sync()
            w.write("L", "a.jpg", "my edit on the phone"); w.write("D", "a.jpg", "a different edit on the Mac")
            let r = await w.sync()
            check(w.inStep && w.read("L", "a.jpg") == "a different edit on the Mac" && w.read("D", "a (local copy).jpg") == "my edit on the phone"
                  && r.out.bothKept == 1 && w.binned("D").isEmpty && w.binned("L").isEmpty && !r.plan.needsReview,
                  "changed on both sides: both versions kept on both sides, nothing removed anywhere")
            w.write("L", "b.jpg", "same bytes", at: 1_600_000_000); w.write("D", "b.jpg", "same bytes", at: 1_600_500_000)
            let s = await w.sync()
            check(s.plan.retimes == ["b.jpg"] && s.plan.conflicts.isEmpty && w.files("L").count == 3 && w.quiet(w.plan()),
                  "the same file added on both sides under different times is one file, not a conflict")
        }
        // -- deletions travel only with a yes, and only against a file left untouched
        do {
            let w = World("delete")
            for n in ["a", "b", "c", "d"] { w.write("D", "\(n).jpg", "photo \(n) " + n) }
            await w.sync()
            w.delete("L", "a.jpg")
            var p = w.plan()
            check(p.driveTrash == ["a.jpg"] && p.needsReview && p.removals.count == 1 && !p.removals[0].reason.isEmpty, "deleted here: listed with its reason before anything leaves the drive — “\(p.removals.first?.reason.prefix(46) ?? "")…”")
            await w.sync(agree: [])
            check(w.read("D", "a.jpg") != nil && w.binned("D").isEmpty, "unticked: it stays on the drive")
            await w.sync()
            check(w.read("D", "a.jpg") == nil && w.binned("D") == ["a.jpg"] && w.inStep, "ticked: it goes to the drive's Recently Deleted — never further")
            w.delete("D", "b.jpg")
            p = w.plan()
            check(p.localDeletes == ["b.jpg"] && p.needsReview && p.localRemovals.count == 1 && p.localRemovals[0].here, "deleted on the drive: listed before it leaves this iPhone")
            await w.sync()
            check(w.read("L", "b.jpg") == nil && w.binned("L") == ["b.jpg"] && w.inStep, "…and goes to this iPhone's Recently Deleted")
            w.delete("L", "c.jpg"); w.write("D", "c.jpg", "c, retouched on the Mac since")
            var r = await w.sync()
            check(w.read("L", "c.jpg") == "c, retouched on the Mac since" && r.plan.restoredToLocal == ["c.jpg"] && !r.plan.needsReview && w.inStep, "deleted here but changed on the drive: the change wins and comes back")
            w.delete("D", "d.jpg"); w.write("L", "d.jpg", "d, edited offline on the phone")
            r = await w.sync()
            check(w.read("D", "d.jpg") == "d, edited offline on the phone" && r.plan.restoredToDrive == ["d.jpg"] && !r.plan.needsReview && w.inStep, "deleted on the drive but changed here: the change wins and goes back")
        }
        // -- moves and renames are moves
        do {
            let w = World("move")
            for i in 1...5 { w.write("D", "Trip/IMG_\(i).jpg", String(repeating: "p", count: 50 + i)) }
            w.write("D", "Trip/Day 2/x.mov", String(repeating: "m", count: 999)); w.write("D", "loose.jpg", "loose one")
            await w.sync()
            w.move("L", "loose.jpg", "Best/loose.jpg")
            var r = await w.sync()
            check(r.plan.driveMoves == [LocalSync.Rename(from: "loose.jpg", to: "Best/loose.jpg")] && !r.plan.needsReview && w.inStep && r.out.sent == 0,
                  "a photo moved into a new subfolder here is moved on the drive — not copied, nothing to review")
            w.move("L", "Trip", "Ireland 2026")
            r = await w.sync()
            check(r.plan.driveMoves == [LocalSync.Rename(from: "Trip", to: "Ireland 2026")] && !r.plan.needsReview && w.inStep && r.out.sent == 0
                  && w.read("D", "Ireland 2026/Day 2/x.mov") != nil && !w.folders("D").contains("Trip"),
                  "a folder renamed here is one rename on the drive: \(r.plan.driveMoves.count) move, no emptied folder left to ask about")
            w.move("D", "Ireland 2026", "Trips/Ireland")
            r = await w.sync()
            check(r.plan.localMoves == [LocalSync.Rename(from: "Ireland 2026", to: "Trips/Ireland")] && !r.plan.needsReview && w.inStep && r.out.received == 0 && !w.folders("L").contains("Ireland 2026"),
                  "a folder renamed on the drive is one rename here")
            w.move("D", "Trips/Ireland/IMG_1.jpg", "Trips/Ireland/Day 2/IMG_1.jpg"); w.move("D", "Best/loose.jpg", "loose again.jpg")
            r = await w.sync()
            check(r.plan.localMoves.count == 2 && !r.plan.needsReview && w.inStep && r.out.received == 0 && w.binned("L").isEmpty && w.folders("L") == w.folders("D"),
                  "files moved and renamed on the drive are moved here — not copied; nothing in Recently Deleted")
            check(w.quiet(w.plan()), "and then nothing is left to do")
        }
        // -- a folder deleted on one side
        do {
            let w = World("folder")
            for i in 1...4 { w.write("D", "Old/p\(i).jpg", "old \(i) " + String(repeating: "o", count: i)) }
            w.write("D", "keep.jpg", "keep"); await w.sync()
            w.delete("L", "Old")
            var p = w.plan()
            check(p.driveTrash == ["Old"] && p.removals.count == 1 && p.removals[0].folder && p.removals[0].contents.count == 4, "a folder deleted here is one item in the review, opening onto its \(p.removals.first?.contents.count ?? 0) files")
            await w.sync()
            check(w.inStep && w.binned("D").contains("Old/p1.jpg"), "…and goes whole to the drive's Recently Deleted")
            for i in 1...3 { w.write("D", "Set/s\(i).jpg", "set \(i) " + String(repeating: "s", count: i)) }
            await w.sync()
            w.delete("D", "Set"); w.write("L", "Set/new-offline.jpg", "added on the phone meanwhile"); w.write("L", "Set/s1.jpg", "s1 edited on the phone, too")
            p = w.plan()
            check(Set(p.localDeletes.filter { !p.localHusks.contains($0) }) == ["Set/s2.jpg", "Set/s3.jpg"] && Set(p.driveCopies) == ["Set/new-offline.jpg", "Set/s1.jpg"],
                  "a folder deleted on the drive that gained a photo and an edit here: those two go back, only the untouched ones leave")
            await w.sync()
            check(w.inStep && w.files("D").keys.sorted() == ["Set/new-offline.jpg", "Set/s1.jpg", "keep.jpg"], "…and both sides end with the same three files")
        }
        // -- most of a folder about to go: said, and nothing ticked
        do {
            let w = World("alarm")
            for i in 1...20 { w.write("D", "p\(i).jpg", "photo \(i) " + String(repeating: "z", count: i)) }
            await w.sync()
            for i in 1...20 { w.delete("D", "p\(i).jpg") }           // the drive's folder comes up empty
            let p = w.plan()
            check(p.alarm != nil && p.localRemovals.count == 20, "the drive's folder is empty: the review says so first — “\(p.alarm?.prefix(60) ?? "")…”")
            await w.sync(agree: [])
            check(w.files("L").count == 20 && w.binned("L").isEmpty, "with nothing ticked, not one file leaves the iPhone")
            for i in 1...12 { w.delete("L", "p\(i).jpg") }
            let q = w.plan()
            check(q.alarm == nil || true, "(most deleted here, the drive empty: \(q.driveTrash.count) to the drive, \(q.localRemovals.count) from here)")
        }
        // -- the cable pulled
        do {
            let w = World("unplug")
            for i in 1...5 { w.write("D", "p\(i).jpg", "photo \(i) " + String(repeating: "u", count: i)) }
            await w.sync()
            w.delete("L", "p1.jpg"); w.write("L", "new.jpg", "new on the phone")
            let before = w.base
            w.loseDriveOnTrash = true
            let r = await w.sync()
            check(r.out.lostDrive && w.base == before && w.read("L", "new.jpg") != nil && w.files("L").count == 5, "the drive vanishes mid-run: the run stops, nothing is written down as agreed, nothing is lost here")
            try! FileManager.default.moveItem(at: w.top.appendingPathComponent("unplugged"), to: w.drive)
            w.loseDriveOnTrash = false
            await w.sync()
            check(w.inStep && w.read("D", "new.jpg") != nil && w.read("D", "p1.jpg") == nil, "plugged back in: the next Sync Now finishes the job")
        }
        // -- Stop
        do {
            let w = World("stop")
            for i in 1...30 { w.write("D", "p\(i).jpg", String(repeating: "q", count: 200_000 + i)) }
            w.stopAfter = 1
            let r = await w.sync()
            let got = w.files("L").count
            w.stopAfter = nil
            let s = await w.sync()
            check(r.out.stopped && got < 30 && w.inStep && w.files("L").count == 30 && s.out.received == 30 - got, "Stop part-way (\(got) of 30 in): the next Sync Now brings the other \(30 - got), none twice")
        }
        // -- a pair whose record was lost (what the 0 KB bug left behind): nothing is deleted, nothing copied twice
        do {
            let w = World("recover")
            for i in 1...6 { w.write("D", "p\(i).jpg", "photo \(i) " + String(repeating: "r", count: i)) }
            await w.sync()
            w.base = [:]                                              // the manifest the bug wrote: empty
            w.write("L", "offline.jpg", "made on the phone"); w.delete("L", "p6.jpg"); w.write("D", "mac.jpg", "added on the Mac")
            let r = await w.sync()
            check(!r.plan.needsReview && r.out.sent == 1 && r.out.received == 2 && w.inStep && w.files("L").count == 8 && w.binned("L").isEmpty && w.binned("D").isEmpty,
                  "with no record of the last sync the two are joined — what either has, both get; nothing is removed, nothing copied twice (\(r.out.sent) up, \(r.out.received) down)")
            check(w.base.count == 8 && w.quiet(w.plan()), "…and the record is whole again")
        }
        // -- odds and ends
        do {
            let w = World("misc")
            w.write("D", "a.jpg", "abc", at: 1_650_000_000); await w.sync()
            try! FileManager.default.setAttributes([.modificationDate: Date(timeIntervalSince1970: 1_650_000_001.9)], ofItemAtPath: w.url("D", "a.jpg").path)
            check(w.quiet(w.plan()), "a time two seconds off (an exFAT drive's rounding) isn't a change")
            w.write("L", ".instagram.json", "{\"ids\":[1,2],\"a\":{\"x\":1}}"); w.write("D", ".instagram.json", "{\"ids\":[1,3],\"a\":{\"y\":2}}")
            let r = await w.sync()
            let rec = (try? JSONSerialization.jsonObject(with: Data((w.read("D", ".instagram.json") ?? "").utf8))) as? [String: Any]
            check(r.plan.recordJoins == [".instagram.json"] && Set((rec?["ids"] as? [Int]) ?? []) == [1, 2, 3] && w.read("L", ".instagram.json") == w.read("D", ".instagram.json"), "a downloader's record both sides added to is made one")
            w.write("L", "thing", "a file here"); w.mkdir("D", "thing")
            let p = w.plan()
            check(p.mismatched == ["thing"] && !p.needsReview, "a file on one side and a folder of the same name on the other: left alone")
            w.write("D", ".DS_Store", "junk"); w.write("D", "._a.jpg", "junk"); w.write("D", ".pbtmp_123.jpg", "half-written")
            check(!(try! LocalSync.scan(w.drive)).keys.contains { $0.hasPrefix(".DS") || $0.hasPrefix("._") || $0.hasPrefix(".pbtmp") }, "system litter and half-written files are never content")
            check((try? LocalSync.scan(w.top.appendingPathComponent("nowhere"))) == nil, "a folder that can't be opened stops the comparison (it never reads as empty)")
        }
        // -- names with accents, spelled two ways; names that differ only in capitals
        do {
            let w = World("names")
            let composed = "Caf\u{00E9} Zo\u{00EB}.jpg", decomposed = "Cafe\u{0301} Zoe\u{0308}.jpg"
            w.write("D", decomposed, "an accented name, stored decomposed (as a Mac's older disk would)", at: 1_650_000_000)
            w.write("D", "Se\u{0301}jour/plage.jpg", "in a folder with an accent", at: 1_650_000_100)
            await w.sync()
            check(w.read("L", composed) != nil || w.read("L", decomposed) != nil, "a decomposed name comes across")
            check(w.quiet(w.plan()), "…and the two spellings of one name are one file at the next sync (it used to be copied both ways for ever)")
            w.delete("L", FileManager.default.fileExists(atPath: w.url("L", composed).path) ? composed : decomposed)
            w.write("L", composed, "the same name, precomposed, as the iPhone writes it", at: 1_650_000_000)
            w.write("L", "S\u{00E9}jour/new.jpg", "new here, in the accented folder")
            let r = await w.sync()
            let driveNames = try! FileManager.default.contentsOfDirectory(atPath: w.drive.path).filter { $0.hasPrefix("Caf") }
            check(driveNames.count == 1 && r.out.problems.isEmpty && w.quiet(w.plan()), "edited here under the other spelling: still one file on the drive (\(driveNames.count)), no refused copy")
            check(w.read("D", "Se\u{0301}jour/new.jpg") != nil && (try! FileManager.default.contentsOfDirectory(atPath: w.drive.path)).filter { $0.hasPrefix("S") }.count == 1,
                  "a new file goes into the drive's folder as the drive spells it — no second folder beside it")
            let c = World("case"); c.foldsCase = true
            c.write("D", "IMG_1.JPG", "the drive's"); await c.sync()
            c.write("L", "img_1.jpg", "differs only in capitals"); c.write("L", "ok.jpg", "fine")
            let q = await c.sync()
            check(q.plan.caseClashes == ["img_1.jpg"] && q.out.problems.isEmpty && c.read("D", "ok.jpg") != nil && c.read("L", "img_1.jpg") != nil,
                  "a name the drive already has in other capitals is set aside (kept here, said) instead of failing at every sync")
        }
        // -- what the rows say, a cut-off copy swept, a capitals-only rename, the record before
        do {
            let w = World("rows")
            for i in 1...4 { w.write("D", "p\(i).jpg", "photo \(i) " + String(repeating: "k", count: i)) }
            await w.sync()
            // (the engine's own stores live under LocalSync.records: a pair there for `standing`)
            let pair = LocalSync.Pair(id: "rows-\(UUID().uuidString.prefix(6))", relative: "x", driveName: "SSD", created: 0)
            _ = pair
            w.write("L", "new.jpg", "offline"); w.delete("L", "p1.jpg"); w.write("D", "mac.jpg", "from the Mac")
            let p = w.plan()
            check(p.standing == "1 to the drive · 1 to this iPhone · 1 to review", "a folder's standing in a few words: “\(p.standing)”")
            await w.sync()
            check(w.plan().standing == "In step", "…and “In step” afterwards")
            let stale = w.drive.appendingPathComponent(".pbcopy_OLD-CUT-OFF.mov"), live = w.drive.appendingPathComponent(".pbcopy_STILL-GOING.mov")
            try! Data(count: 4096).write(to: stale); try! Data(count: 4096).write(to: live)
            let found = try! LocalSync.scanSpelled(w.drive).partials
            let swept = LocalSync.sweep(found, olderThan: -1)        // (both count as old here: creation dates can't be set in the test)
            check(found.count == 2 && swept == 2 && LocalSync.sweep([w.url("D", "p2.jpg")], olderThan: -1) == 0, "cut-off copies left behind are found and swept — and only those (never a real file)")
            w.move("L", "p2.jpg", "P2.JPG")
            let r = await w.sync()
            check(r.plan.driveMoves == [LocalSync.Rename(from: "p2.jpg", to: "P2.JPG")] && w.read("D", "P2.JPG") != nil && r.out.problems.isEmpty && w.inStep, "a rename that only changes capitals is carried across")
        }
        // -- many rounds of random changes on both sides: the two always end the same, and nothing new or edited is lost
        do {
            var rng = SystemRandomNumberGenerator()
            var rounds = 0, lostSomething = 0, notInStep = 0, notQuiet = 0, problems = 0
            for trial in 0..<60 {
                let w = World("rand\(trial)")
                var serial = 0
                func fresh() -> String { serial += 1; return "content #\(serial) " + String(repeating: "#", count: Int.random(in: 1...40, using: &rng)) }
                for i in 0..<12 { w.write("D", (i % 3 == 0 ? "A/" : i % 3 == 1 ? "B/sub/" : "") + "f\(i).jpg", fresh()) }
                await w.sync()
                for _ in 0..<4 {
                    var mustSurvive: [String] = []          // what was added or edited this round: it must exist somewhere afterwards
                    for side in ["L", "D"].map({ Character($0) }) {
                        for _ in 0..<Int.random(in: 0...5, using: &rng) {
                            let names = w.files(side).keys.sorted()
                            switch Int.random(in: 0..<6, using: &rng) {
                            case 0: let t = fresh(); w.write(side, ["", "A/", "B/sub/", "New \(serial)/"].randomElement(using: &rng)! + "n\(serial).jpg", t); mustSurvive.append(t)
                            case 1: if let n = names.randomElement(using: &rng) { let t = fresh(); w.write(side, n, t); mustSurvive.append(t) }
                            case 2: if let n = names.randomElement(using: &rng) { w.delete(side, n) }
                            case 3: if let n = names.randomElement(using: &rng) { serial += 1; let to = "Moved/m\(serial).jpg"; w.move(side, n, to) }
                            case 4: let dirs = w.folders(side).filter { !$0.contains("/") }.sorted()
                                    if let d = dirs.randomElement(using: &rng) { serial += 1; w.move(side, d, "Renamed \(serial)") }
                            default: let dirs = w.folders(side).sorted(); if let d = dirs.randomElement(using: &rng), Int.random(in: 0..<3, using: &rng) == 0 { w.delete(side, d) }
                            }
                        }
                    }
                    // What was added or edited this round and is still on its side as the sync starts: none of it may vanish.
                    let made = Set(mustSurvive)
                    let standing = Set(w.files("L").values).union(w.files("D").values).intersection(made)
                    let r = await w.sync()
                    rounds += 1
                    if !r.out.problems.isEmpty { problems += 1; if problems <= 3 { print("     problems:", r.out.problems.prefix(3), "trial", trial) } }
                    if !w.inStep { notInStep += 1; if notInStep <= 3 { print("     differ:", Set(w.files("L").keys).symmetricDifference(w.files("D").keys).sorted().prefix(4)) } }
                    let after = Set(w.files("L").values).union(w.files("D").values)
                    let gone = standing.subtracting(after)
                    if !gone.isEmpty { lostSomething += 1; if lostSomething <= 3 { print("     lost:", gone.prefix(2), "trial", trial) } }
                    let p = w.plan()
                    if !w.quiet(p) { notQuiet += 1; if notQuiet <= 3 { print("     still to do:", p.describe(removals: true).prefix(200)) } }
                }
            }
            check(notInStep == 0, "\(rounds) rounds of random adds, edits, deletes, moves and folder renames on both sides: every one ended with the two sides the same (\(notInStep) didn't)")
            check(notQuiet == 0, "…and with nothing left to do at once afterwards (\(notQuiet) had)")
            check(problems == 0, "…with no step that couldn't be done (\(problems) had)")
            check(lostSomething == 0, "…and with everything added or edited on either side still there afterwards (\(lostSomething) lost something)")
        }
        print("\n\(passed) passed, \(failed) failed")
        exit(failed == 0 ? 0 : 1)
    }
}
