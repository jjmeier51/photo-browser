import Foundation

nonisolated(unsafe) var passed = 0, failed = 0
nonisolated func check(_ ok: Bool, _ what: String) {
    if ok { passed += 1 } else { failed += 1; print("FAIL: \(what)") }
}
nonisolated func write(_ text: String, _ url: URL, date: Date? = nil) throws {
    try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
    try Data(text.utf8).write(to: url)
    if let date { try FileManager.default.setAttributes([.modificationDate: date], ofItemAtPath: url.path) }
}
nonisolated func bytes(_ url: URL) -> String? { (try? Data(contentsOf: url)).flatMap { String(data: $0, encoding: .utf8) } }
nonisolated func mtime(_ url: URL) -> Date? { (try? FileManager.default.attributesOfItem(atPath: url.path))?[.modificationDate] as? Date }

@main struct Tests {
    static func main() throws {
        let fm = FileManager.default
        let base = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("vzhand-\(UUID().uuidString)")
        defer { try? fm.removeItem(at: base); try? fm.removeItem(at: testContainer) }
        let drive = base.appendingPathComponent("Drive")
        let old = Date(timeIntervalSince1970: 1_600_000_000)
        let a = drive.appendingPathComponent("People/Ana/a.mov"), b = drive.appendingPathComponent("People/Ana/b.mov")
        let c = drive.appendingPathComponent("Trips/a.mov")
        try write("AAAA", a, date: old); try write("BBBBBB", b, date: old.addingTimeInterval(60)); try write("CC", c, date: old)
        let tags = [a.path: ["beach", "Ana"], b.path: ["ana", "2026"]]

        // --- where a file is, under the folder the app has open ---
        check(VideozaSend.rel(a, root: drive) == "People/Ana/a.mov", "a file's place under the drive")
        check(VideozaSend.rel(drive, root: drive) == nil && VideozaSend.rel(base, root: drive) == nil, "the folder itself, or one outside it, has no place under it")
        check(VideozaSend.rel(base.appendingPathComponent("Drive2/x.mov"), root: drive) == nil, "a folder whose name merely starts the same is not inside")

        // --- Videoza not on this drive: copies, asked about first ---
        var plan = VideozaSend.plan([a, b, c], root: drive, local: false, tags: tags)
        check(!plan.shared && plan.handoff.mode == "copy", "with no marker the videos are to be copied")
        check(plan.bytes == 12, "the size asked about is the files' own")
        check(plan.handoff.items.map(\.tags) == [["beach", "Ana"], ["ana", "2026"], []], "each item carries its own tags")
        check(plan.handoff.items.map(\.rel) == ["People/Ana/a.mov", "People/Ana/b.mov", "Trips/a.mov"], "each item says where it is")
        check(plan.handoff.items.map(\.file) == ["a.mov", "b.mov", "2 a.mov"], "two files of one name get different names as copies")
        check(plan.handoff.folderRel == "People/Ana", "the folder of the first is where the result is offered")
        check(plan.handoff.items[0].modified == old, "an item's date is the file's")
        try VideozaSend.copy(plan, progress: { _ in }, stop: { false })
        try VideozaLink.send(plan.handoff)
        let inbox = VideozaLink.inbox(plan.handoff.id)!
        check(bytes(inbox.appendingPathComponent("a.mov")) == "AAAA" && bytes(inbox.appendingPathComponent("2 a.mov")) == "CC", "the copies hold the files' bytes")
        check(bytes(a) == "AAAA" && mtime(a) == old && bytes(c) == "CC" && mtime(c) == old, "the originals are as they were, bytes and dates")
        check(VideozaLink.handoff(plan.handoff.id)?.items.count == 3, "Videoza can read the hand-off")
        check(plan.handoff.purpose == nil && VideozaLink.handoff(plan.handoff.id)?.purpose == nil, "an ordinary send has no purpose: clips for a timeline")
        // --- Create AI Video: the same hand-off, its items references for a new AI video ---
        let photo = drive.appendingPathComponent("People/Ana/p.jpg")
        try write("JPEG", photo, date: old)
        let forAI = VideozaSend.plan([photo, a, b], root: drive, local: false, tags: tags, purpose: VideozaLink.purposeAI)
        check(forAI.handoff.purpose == "ai" && forAI.handoff.items.map(\.name) == ["p.jpg", "a.mov", "b.mov"], "photos and videos go together, in the order chosen")
        check(forAI.handoff.items[1].tags == ["beach", "Ana"] && forAI.handoff.folderRel == "People/Ana", "each still carries its tags, and the folder they came from")
        try VideozaSend.copy(forAI, progress: { _ in }, stop: { false })
        try VideozaLink.send(forAI.handoff)
        let readAI = VideozaLink.handoff(forAI.handoff.id)
        check(readAI?.purpose == VideozaLink.purposeAI && readAI?.items.map(\.file) == forAI.handoff.items.map(\.file) && readAI?.items.map(\.tags) == forAI.handoff.items.map(\.tags), "written down and read back, it is still for an AI video")
        check(bytes(VideozaLink.inbox(forAI.handoff.id)!.appendingPathComponent("p.jpg")) == "JPEG" && bytes(photo) == "JPEG" && mtime(photo) == old, "a photo is copied like a video, and left as it was")
        VideozaLink.finish(inbox: forAI.handoff.id)
        // a hand-off written before there was a purpose (an older Photo Browser) still reads — as clips
        let older = #"{"id":"OLD-1","sent":"2026-12-31T10:00:00Z","mode":"copy","items":[{"name":"a.mov","file":"a.mov","size":4,"tags":[]}]}"#
        let olderDir = VideozaLink.inbox("OLD-1")!
        try FileManager.default.createDirectory(at: olderDir, withIntermediateDirectories: true)
        try Data(older.utf8).write(to: olderDir.appendingPathComponent("handoff.json"))
        check(VideozaLink.handoff("OLD-1")?.purpose == nil && VideozaLink.handoff("OLD-1")?.items.count == 1, "a hand-off from before Create AI Video is read as it always was")
        VideozaLink.finish(inbox: "OLD-1")
        // a copy that is stopped leaves nothing half-done to be taken for whole
        let stopped = VideozaSend.plan([a, b], root: drive, local: false, tags: tags)
        var threw = false
        do { try VideozaSend.copy(stopped, progress: { _ in }, stop: { true }) } catch is CancellationError { threw = true }
        check(threw && VideozaLink.handoff(stopped.handoff.id) == nil, "a stopped copy sends nothing")

        // --- several at once: the order chosen is the order handed over ---
        let turned = VideozaSend.plan([c, b, a], root: drive, local: false, tags: tags)
        check(turned.urls == [c, b, a], "a plan keeps the videos in the order it was given")
        check(turned.handoff.items.map(\.rel) == ["Trips/a.mov", "People/Ana/b.mov", "People/Ana/a.mov"], "the hand-off lists them in that order")
        check(turned.handoff.items.map(\.tags) == [[], ["ana", "2026"], ["beach", "Ana"]], "each still with its own tags")
        check(turned.handoff.folderRel == "Trips", "the folder offered for the result is the first one's, in the order chosen")
        try VideozaLink.send(turned.handoff)
        check(VideozaLink.handoff(turned.handoff.id)?.items.map(\.rel) == turned.handoff.items.map(\.rel), "written down and read back, the order is the same")
        VideozaLink.finish(inbox: turned.handoff.id)

        // --- the quick orders of the order screen ---
        let d1 = old, d2 = old.addingTimeInterval(3600), d3 = old.addingTimeInterval(7200)
        let names = ["clip 10.mov", "clip 2.mov", "Clip 1.mov", "b.mov"]
        check(VideozaSend.arrange(.byName, names: names, dates: []) == [3, 2, 1, 0], "by name, numbers count as numbers and case doesn't: \(VideozaSend.arrange(.byName, names: names, dates: []))")
        check(VideozaSend.arrange(.byName, names: ["a.mov", "a.mov", "A.mov"], dates: []).sorted() == [0, 1, 2], "the same name twice is still two videos")
        check(VideozaSend.arrange(.byName, names: ["a.mov", "b.mov", "a.mov"], dates: []) == [0, 2, 1], "videos of one name keep the order they were in")
        check(VideozaSend.arrange(.oldestFirst, names: names, dates: [d3, nil, d1, d2]) == [2, 3, 0, 1], "oldest first, the undated one last")
        check(VideozaSend.arrange(.newestFirst, names: names, dates: [d3, nil, d1, d2]) == [0, 3, 2, 1], "newest first, the undated one still last")
        check(VideozaSend.arrange(.oldestFirst, names: names, dates: [d2, d1, d2, d1]) == [1, 3, 0, 2]
              && VideozaSend.arrange(.newestFirst, names: names, dates: [d2, d1, d2, d1]) == [0, 2, 1, 3], "videos of one date keep the order they were in")
        check(VideozaSend.arrange(.oldestFirst, names: names, dates: [d2]) == [0, 1, 2, 3], "dates not read yet count as none")
        check(VideozaSend.arrange(.reverse, names: names, dates: []) == [3, 2, 1, 0], "reversed")
        check(VideozaSend.arrange(.reverse, names: [], dates: []).isEmpty && VideozaSend.arrange(.oldestFirst, names: ["x"], dates: [nil]) == [0], "none, and one")
        let orders: [VideozaSend.Order] = [.oldestFirst, .newestFirst, .byName, .reverse]
        check(orders.allSatisfy { VideozaSend.arrange($0, names: names, dates: [d2, nil, d1, d2]).sorted() == [0, 1, 2, 3] }, "every order is every video, once")
        // what a file says of itself, read only
        let said = VideozaSend.stat(b)
        check(said.size == 6 && said.modified == old.addingTimeInterval(60), "a file's size and date are read from it")
        check(said.date == old.addingTimeInterval(60), "with no capture date a video goes by the earlier of its file dates")
        check(VideozaSend.Stat(size: 0, created: d1, modified: d2).date == d1 && VideozaSend.Stat(size: 0, created: nil, modified: d2).date == d2
              && VideozaSend.Stat(size: 0, created: nil, modified: nil).date == nil, "the earlier date, the only date, or none")
        let gone = VideozaSend.stat(drive.appendingPathComponent("gone.mov"))
        check(gone.size == 0 && gone.date == nil, "a file that isn't there has no size or date (and isn't made)")
        check(!fm.fileExists(atPath: drive.appendingPathComponent("gone.mov").path) && mtime(b) == old.addingTimeInterval(60), "reading changed nothing")

        // --- a folder kept on the iPhone: copies, and no drive paths ---
        let local = VideozaSend.plan([a], root: drive, local: true, tags: tags)
        check(local.handoff.mode == "copy" && local.handoff.items[0].rel == nil && local.handoff.folderRel == nil && local.handoff.marker == nil,
              "a local folder's items are copies with no place on a drive")

        // --- Videoza on this very drive folder: named, not copied ---
        try VideozaLink.write(VideozaLink.Marker(id: "M1"), to: drive.appendingPathComponent(VideozaLink.markerRel))
        VideozaLink.noteState(VideozaLink.State(marker: "OTHER", rootName: "x", at: Date()), of: "videoza")
        plan = VideozaSend.plan([a, b], root: drive, local: false, tags: tags)
        check(!plan.shared, "Videoza on another drive folder: still copies")
        VideozaLink.noteState(VideozaLink.State(marker: "M1", rootName: "Drive", at: Date()), of: "videoza")
        plan = VideozaSend.plan([a, b], root: drive, local: false, tags: tags)
        check(plan.shared && plan.handoff.mode == "reference" && plan.handoff.marker == "M1", "the same marker on both sides: by reference")
        check(plan.handoff.items.allSatisfy { $0.file == nil && $0.rel != nil }, "referenced items have places, no copies")
        let top = VideozaSend.plan([drive.appendingPathComponent("top.mov")], root: drive, local: false, tags: [:])
        check(top.handoff.folderRel == "", "an item at the top of the drive offers the top")

        // --- a finished video coming back, both apps on the drive: moved, dated, never overwriting ---
        let made = Date(timeIntervalSince1970: 1_600_000_000)
        let export = drive.appendingPathComponent("Videoza/Exports/Out.mp4")
        try write("EXPORT", export, date: made)
        var result = VideozaLink.Result(id: VideozaLink.newID(), made: Date(), name: "Out.mp4", drivePath: "Videoza/Exports/Out.mp4",
                                        marker: "M1", file: nil, cover: nil, tags: ["beach", "Ana", "2026"],
                                        sources: ["People/Ana/a.mov", "People/Ana/b.mov"], folderRel: "People/Ana")
        let folder = drive.appendingPathComponent("People/Ana")
        try write("already here", folder.appendingPathComponent("Out.mp4"))
        switch VideozaReceive.place(result, root: drive, folder: folder) {
        case .success(let dest):
            check(dest.lastPathComponent == "Out 1.mp4", "a name already taken is not overwritten: \(dest.lastPathComponent)")
            check(bytes(dest) == "EXPORT" && !fm.fileExists(atPath: export.path), "on one drive the video is moved")
            check(mtime(dest) == made, "its date is the one Videoza gave it")
            check(bytes(folder.appendingPathComponent("Out.mp4")) == "already here", "the file that was there is untouched")
        case .failure(let p): check(false, "placing on the drive: \(p.message)")
        }
        // the drive open here is not the one Videoza made it on
        result.marker = "ELSEWHERE"
        if case .failure(.otherDrive) = VideozaReceive.place(result, root: drive, folder: folder) { check(true, "") } else { check(false, "another drive's video is refused, not guessed at") }
        // it has gone from Exports
        result.marker = "M1"
        if case .failure(.missing) = VideozaReceive.place(result, root: drive, folder: folder) { check(true, "") } else { check(false, "a missing video is reported") }

        // --- a finished video coming back as a copy in the shared folder ---
        var copied = VideozaLink.Result(id: VideozaLink.newID(), made: Date(), name: "Clip.mp4", drivePath: nil, marker: nil,
                                        file: "Clip.mp4", cover: "cover.jpg", tags: ["x"], sources: [], folderRel: nil)
        let out = VideozaLink.outbox(copied.id)!
        try write("COPY", out.appendingPathComponent("Clip.mp4"), date: made)
        try write("JPEG", out.appendingPathComponent("cover.jpg"))
        try VideozaLink.send(copied)
        let fresh = drive.appendingPathComponent("New Folder")
        switch VideozaReceive.place(copied, root: drive, folder: fresh) {
        case .success(let dest):
            check(dest.path == fresh.appendingPathComponent("Clip.mp4").path && bytes(dest) == "COPY", "a copy is placed in the folder chosen (made if need be)")
            check(mtime(dest) == made, "a copy keeps the date it was given")
            check(fm.fileExists(atPath: out.appendingPathComponent("cover.jpg").path), "the cover is still there for the thumbnail")
        case .failure(let p): check(false, "placing a copy: \(p.message)")
        }
        VideozaLink.finish(outbox: copied.id)
        check(!fm.fileExists(atPath: out.path), "a filed result leaves nothing in the shared folder")
        copied.file = "../../escape.mp4"
        if case .failure(.missing) = VideozaReceive.place(copied, root: drive, folder: fresh) { check(true, "") } else { check(false, "a result naming a file that isn't there is refused") }

        // through all of it, the sources
        check(bytes(a) == "AAAA" && bytes(b) == "BBBBBB" && mtime(a) == old && mtime(b) == old.addingTimeInterval(60), "the sources were never changed")
        print("\(passed) passed, \(failed) failed")
        if failed > 0 { exit(1) }
    }
}
