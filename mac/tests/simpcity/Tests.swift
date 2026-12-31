import Foundation

nonisolated(unsafe) var passed = 0, failedCount = 0
func check(_ ok: Bool, _ what: String) {
    if ok { passed += 1; print("ok   \(what)") } else { failedCount += 1; print("FAIL \(what)") }
}
func run(_ tool: String, _ args: [String]) -> String {
    let p = Process(); p.executableURL = URL(fileURLWithPath: tool); p.arguments = args
    let pipe = Pipe(); p.standardOutput = pipe; p.standardError = pipe
    try! p.run(); p.waitUntilExit()
    return String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
}

@main struct Main {
    static func main() async {
        // Arguments: the cases the Mac's Python made (make_cases.py), and the repo's mac/ folder.
        let args = CommandLine.arguments
        let cases = try! JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: args.count > 1 ? args[1] : "cases.json"))) as! [String: Any]
        let macFolder = args.count > 2 ? args[2] : "mac"
        // -- the words, as the Mac reads them
        var off: [String] = []
        for c in cases["words"] as! [[Any]] { let s = c[0] as! String; if SimpCity.words(s) != c[1] as! String { off.append("“\(s)” → “\(SimpCity.words(s))” (Mac “\(c[1])”)") } }
        check(off.isEmpty, "words() matches the Mac on \((cases["words"] as! [[Any]]).count) texts \(off)")
        off = []
        for c in cases["tagWords"] as! [[Any]] { let s = c[0] as! String; if SimpCity.tagWords(s) != c[1] as! [String] { off.append("“\(s)” → \(SimpCity.tagWords(s))") } }
        check(off.isEmpty, "the Tags line is split as the Mac splits it \(off)")
        off = []
        for c in cases["tagsIn"] as! [[Any]] { let got = SimpCity.tagsIn(c[0] as! [String], tags: c[1] as! [String]); if got != c[2] as! [String] { off.append("\(c[0]) → \(got) (Mac \(c[2]))") } }
        check(off.isEmpty, "the tags found in a post's words are the Mac's \(off)")
        off = []
        for (n, c) in (cases["nearTexts"] as! [[Any]]).enumerated() {
            let got = SimpCity.nearTexts(c[0] as? [Any]), want = c[1] as! [String: [String]]
            if got != want { off.append("#\(n): \(got) (Mac \(want))") }
        }
        check(off.isEmpty, "the words beside each link are the Mac's, in \((cases["nearTexts"] as! [[Any]]).count) posts \(off)")
        off = []
        for c in cases["megabytes"] as! [[Any]] { let n = (c[0] as! NSNumber).int64Value; if SimpCity.megabytes(n) != (c[1] as! String).replacingOccurrences(of: ",", with: "") { off.append("\(n) → \(SimpCity.megabytes(n)) (Mac \(c[1]))") } }
        check(off.isEmpty, "sizes are said in Finder's megabytes, as on the Mac \(off)")
        check((cases["isBusy"] as! [[Any]]).allSatisfy { SimpCity.isBusy($0[0] as! String) == ($0[1] as! Bool) }, "a busy answer is told as the Mac tells it")

        // -- the shared list: what the Mac wrote, read here
        let drive = URL(fileURLWithPath: cases["drive"] as! String)
        let rows = SimpCityThreads.rows(root: drive)
        let macRows = cases["macRows"] as! [[Any]]
        check(rows.count == macRows.count && zip(rows, macRows).allSatisfy { r, m in
            r.folder == m[0] as! String && r.url == m[1] as! String && r.title == m[2] as! String && r.pages == (m[3] as! NSNumber).intValue
                && abs(r.read - (m[4] as! NSNumber).doubleValue) < 0.001 }, "the list the Mac wrote reads the same here (\(rows.count) threads, in the same order)")
        let doc = SimpCityThreads.load(root: drive)!
        let macLast = cases["macLast"] as! [String: String], macTags = cases["macTags"] as! [String: Any]
        check(macLast.allSatisfy { (SimpCityThreads.last(in: doc, folder: $0.key) ?? "") == $0.value }, "the thread offered for each folder is the Mac's choice")
        check(SimpCityThreads.tags(in: doc, folder: "People/Helen") == macTags["People/Helen"] as? String && SimpCityThreads.tags(in: doc, folder: "People/Anna") == nil, "the Tags line the Mac set is read; a folder without one says so")
        check(!rows.contains { $0.url.hasSuffix("helen-b.2/") }, "a thread the Mac took off the list is off here")

        // -- changed here, read by the Mac
        let helen = "People/Helen", bea = "Stars/Bea"
        check(SimpCityThreads.note("https://simpcity.cr/threads/bea.9/", folder: bea, root: drive, title: "Bea", pages: 12, read: true), "a thread noted on the iPhone is written to the drive")
        SimpCityThreads.note("https://simpcity.cr/threads/helen-b.2/", folder: helen, root: drive)          // put back
        SimpCityThreads.remove("https://simpcity.cr/threads/anna.3/", folder: "People/Anna", root: drive)
        SimpCityThreads.setTags("red dress,  beach", folder: helen, root: drive)
        let py = """
        import json, sys
        sys.path.insert(0, sys.argv[3])
        import simpcity_threads as st
        s = st.Threads(sys.argv[2]); d = sys.argv[1]
        rows = s.rows(d)
        print(json.dumps({"rows": [list(r) for r in rows], "tags": s.tags(d + "/People/Helen"), "bea": s.last(d + "/Stars/Bea"), "anna": s.last(d + "/People/Anna"),
                          "mac": json.load(open(s.mac_file))["drives"]["SSD"]["folders"].get("Stars/Bea", {})}))
        """
        let answer = run("/usr/bin/env", ["python3", "-c", py, drive.path, cases["macHome"] as! String, macFolder])
        let seen = (try? JSONSerialization.jsonObject(with: Data(answer.utf8))) as? [String: Any] ?? [:]
        let seenRows = seen["rows"] as? [[Any]] ?? []
        check(seen["bea"] as? String == "https://simpcity.cr/threads/bea.9/" && seenRows.contains { $0[1] as? String == "https://simpcity.cr/threads/bea.9/" && $0[2] as? String == "Bea" && ($0[3] as? NSNumber)?.intValue == 12 }, "the Mac reads the thread the iPhone added, with its title and pages \(seen.isEmpty ? answer : "")")
        check(seenRows.contains { ($0[1] as? String)?.hasSuffix("helen-b.2/") == true }, "a thread put back on the iPhone is back on the Mac")
        check(seen["anna"] as? String == "", "a thread taken off on the iPhone is off on the Mac")
        check(seen["tags"] as? String == "red dress, beach", "the Tags line set on the iPhone is the Mac's")
        check(!((seen["mac"] as? [String: Any])?.isEmpty ?? true), "…and all of it reached the Mac's own copy")

        // -- a record joins; a rename carries; a damaged file is left alone
        let recFolder = drive.appendingPathComponent("Stars/Cy/simpcity"); try! FileManager.default.createDirectory(at: recFolder, withIntermediateDirectories: true)
        try! JSONSerialization.data(withJSONObject: ["threads": ["https://simpcity.cr/threads/cy.4/": ["title": "Cy", "pages": 5, "checked": 1_750_000_000]]])
            .write(to: recFolder.appendingPathComponent(".simpcity.json"))
        let open1 = SimpCityThreads.opening(person: drive.appendingPathComponent("Stars/Cy"), root: drive)
        check(open1.last == "https://simpcity.cr/threads/cy.4/" && open1.rows.first?.pages == 5 && open1.rows.first?.read == 1_750_000_000, "a folder's own record joins the list when its screen opens, dated as the record dates it")
        check(SimpCityThreads.gather(recordFolders: [recFolder], root: drive) == 0, "…and Find on the Drive then has nothing new for it")
        var d2 = SimpCityThreads.load(root: drive)!
        d2 = SimpCityThreads.removing(d2, folder: "Stars/Cy", url: "https://simpcity.cr/threads/cy.4/")
        d2 = SimpCityThreads.joining(d2, folder: "Stars/Cy", record: ["https://simpcity.cr/threads/cy.4/": ["title": "Cy", "pages": 99, "checked": 1_750_000_000]])
        check(SimpCityThreads.last(in: d2, folder: "Stars/Cy") == nil, "a record's older word doesn't undo a later removal")
        SimpCityThreads.moved([("Stars/Bea", "Stars/Bea B")], root: drive)
        let after = SimpCityThreads.rows(root: drive)
        check(after.contains { $0.folder == "Stars/Bea B" && $0.pages == 12 } && !after.contains { $0.folder == "Stars/Bea" }, "a renamed folder keeps its threads")
        let answer2 = run("/usr/bin/env", ["python3", "-c", py.replacingOccurrences(of: "/Stars/Bea\")", with: "/Stars/Bea B\")"), drive.path, cases["macHome"] as! String, macFolder])
        let seen2 = (try? JSONSerialization.jsonObject(with: Data(answer2.utf8))) as? [String: Any] ?? [:]
        check(seen2["bea"] as? String == "https://simpcity.cr/threads/bea.9/" && !((seen2["rows"] as? [[Any]] ?? []).contains { $0[0] as? String == "Stars/Bea" }), "…and the Mac follows the rename (its own copy lets go of the old place) \(seen2.isEmpty ? answer2 : "")")
        let file = SimpCityThreads.file(root: drive)
        let good = try! Data(contentsOf: file)
        try! Data("{torn".utf8).write(to: file)
        check(SimpCityThreads.load(root: drive) == nil && !SimpCityThreads.note("https://simpcity.cr/threads/x.1/", folder: helen, root: drive) && (try! Data(contentsOf: file)) == Data("{torn".utf8), "a file that can't be read is left exactly as it is — never written over as if empty")
        try! good.write(to: file)
        check(SimpCityThreads.settingTags(SimpCityThreads.load(root: drive)!, folder: helen, text: " red dress,   beach ") == nil, "the same Tags line again changes nothing")

        // -- videos already in the folder
        let person = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("fv-\(UUID().uuidString.prefix(6))")
        let fm = FileManager.default
        for sub in ["instagram", "simpcity", ".hidden", "tiktok/@x"] { try! fm.createDirectory(at: person.appendingPathComponent(sub), withIntermediateDirectories: true) }
        func put(_ rel: String, _ bytes: Int) { fm.createFile(atPath: person.appendingPathComponent(rel).path, contents: Data(count: bytes)) }
        put("instagram/a.mp4", 2_000_000); put("tiktok/@x/b.mov", 3_000_000); put("simpcity/own.mp4", 4_000_000)
        put(".hidden/h.mp4", 5_000_000); put("instagram/photo.jpg", 2_500_000); put("instagram/tiny.mp4", 500_000)
        let lengths: [String: Double] = ["a.mp4": 12.0, "b.mov": 30.0, "new-near.mp4": 30.05, "new-far.mp4": 31.0, "new-nolen.mp4": -1]
        let shape: @Sendable (URL) async -> SimpCity.FolderVideos.Shape = { url in
            let l = lengths[url.lastPathComponent] ?? -1
            return (l < 0 ? nil : l, url.lastPathComponent == "new-sides.mp4" ? [720, 1280] : [1080, 1920])
        }
        let known: Set<String> = [person.appendingPathComponent("simpcity/own.mp4").path]
        let found = SimpCity.FolderVideos.scan(root: person, known: known)
        let videos = SimpCity.FolderVideos(root: person, files: found, shape: shape)
        check(videos.count == 3, "the person's folder is searched through every subfolder — videos only, hidden folders and the record's own files left out (\(videos.count))")
        check(videos.exact(2_000_000) == "instagram/a.mp4" && videos.exact(2_000_001) == nil && videos.exact(500_000) == nil, "a download of exactly a video's size is that video (from 1 MB up)")
        put("new-near.mp4", 3_010_000); put("new-far.mp4", 3_010_000); put("new-nolen.mp4", 3_010_000); put("new-big.mp4", 3_100_000)
        let near = await videos.same(person.appendingPathComponent("new-near.mp4"), size: 3_010_000)
        check(near?.rel == "tiktok/@x/b.mov" && near?.how == "the same length, 30.1 s, and nearly the same size", "nearly the same size and the same length is the same video (\(near?.how ?? "nil"))")
        let far = await videos.same(person.appendingPathComponent("new-far.mp4"), size: 3_010_000)
        let nolen = await videos.same(person.appendingPathComponent("new-nolen.mp4"), size: 3_010_000)
        let big = await videos.same(person.appendingPathComponent("new-big.mp4"), size: 3_100_000)
        check(far == nil && nolen == nil && big == nil, "a different length, a length that can't be read, or a size too far off is never taken for the same")
        videos.add(person.appendingPathComponent("new-big.mp4"))
        check(videos.exact(3_100_000) == "new-big.mp4", "a video just saved joins, so two downloads of one run are compared too")

        // -- each site at its own pace
        let pacer = SimpCity.SitePacer()
        var now = 100.0
        check(pacer.wait("gofile", now: now) == 0, "a site with room may start now")
        pacer.started("gofile", now: now)
        check(pacer.wait("gofile", now: now) == 0.25, "gofile gets one download at a time")
        pacer.finished("gofile", ok: true, busy: false, now: now + 0.5)
        check(abs(pacer.wait("gofile", now: now + 0.5) - 1.5) < 0.001, "…and two seconds between starts")
        for _ in 0..<2 { pacer.started("bunkr", now: now) }
        check(pacer.wait("bunkr", now: now + 5) == 0.25 && pacer.limit("bunkr") == 2, "bunkr starts at two at once")
        let note = pacer.finished("bunkr", ok: false, busy: true, now: now + 5)
        check(pacer.limit("bunkr") == 1 && abs(pacer.wait("bunkr", now: now + 6) - 9) < 0.001 && note?.contains("slow down") == true, "a busy answer halves it, after a pause (\(note ?? ""))")
        check(pacer.finished("bunkr", ok: false, busy: true, now: now + 6) == nil && pacer.limit("bunkr") == 1, "the same burst halves it once")
        now += 30
        var grew: String?
        for _ in 0..<3 { pacer.started("bunkr", now: now); grew = pacer.finished("bunkr", ok: true, busy: false, now: now + 1) ?? grew; now += 2 }
        check(pacer.limit("bunkr") == 2 && grew?.contains("going well") == true, "a site that keeps delivering gets one more at a time")
        for _ in 0..<40 { pacer.started("goonbox", now: now); pacer.finished("goonbox", ok: true, busy: false, now: now); now += 1 }
        check(pacer.limit("goonbox") == 4, "…never past its most")
        for _ in 0..<3 { pacer.started("turbo", now: now); pacer.finished("turbo", ok: false, busy: false, now: now) }
        check(pacer.limit("turbo") == 1, "several plain failures in a row take one off")
        check(pacer.limit("somewhere-new") == 2, "a site not on the list gets the default")
        print("\n\(passed) passed, \(failedCount) failed")
        exit(failedCount == 0 ? 0 : 1)
    }
}
