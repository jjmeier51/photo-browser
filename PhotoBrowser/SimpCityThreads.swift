import Foundation

/// **SimpCity threads** — which thread goes with which person's folder, shared with Photo Browser for Mac.
///
/// The downloader's own record (`<person>/simpcity/.simpcity.json`, `SimpCityRecord.swift`) knows the threads
/// a folder was downloaded from, but only there: nothing lists them, a folder that hasn't been downloaded yet
/// has no record to hold an address, and a thread one app was given reaches the other only when that folder
/// is opened. This is the list — every person folder with its thread addresses, how far each was read, and
/// the folder's Tags line — and it lives **on the drive**:
///
///     <drive>/.Photo Browser Metadata/simpcity-threads.json
///     {"format": "photobrowser-simpcity-threads", "version": 1,
///      "folders": {"<person folder, drive-relative>": {
///          "threads": {"https://simpcity.cr/threads/name.123/": {"title": "…", "pages": 41, "read": 1766…,
///                                                               "at": 1766…, "gone": true}},
///          "tags": {"value": "beach, gym", "at": 1766…}}}}
///
/// Photo Browser for Mac reads and writes the same file (`mac/simpcity_threads.py`) and keeps a copy of its
/// own on the Mac, merged with the drive's whenever it looks. **The later one wins, thread by thread**: each
/// carries when it was last changed (`at`) — added, read further, or taken off the list (`"gone": true`, kept
/// so the removal crosses too) — and so does the Tags line.
///
/// Like `FolderLinks`, there is no copy in `Library`: each change re-reads the file, changes one entry and
/// writes it back, so what the Mac wrote meanwhile for another folder stays. A file that is there and can't
/// be read is never written over as if it were empty. Only addresses, titles, page counts and the Tags line
/// are kept — nothing from a page, no login. Everything here is file work: call it off the main actor.
///
/// The changes themselves (`noting`, `removing`, `settingTags`, `moving`, `joining`) are plain functions of
/// the document — run on Linux against the Mac's Python, each reading what the other wrote.
nonisolated enum SimpCityThreads {
    static let fileName = "simpcity-threads.json"
    static let format = "photobrowser-simpcity-threads"

    nonisolated struct Row: Identifiable, Sendable, Equatable {
        /// The person folder, drive-relative.
        var folder: String
        var url: String
        var title: String
        /// The last page read.
        var pages: Int
        /// When a run last read it (0: listed, never read).
        var read: Double
        var at: Double
        var id: String { folder + "\n" + url }
        var name: String { folder.isEmpty ? "The Drive" : (folder as NSString).lastPathComponent }
    }

    // MARK: - The document (no files here)

    static func num(_ value: Any?) -> Double {
        if value is Bool { return 0 }
        if let n = value as? NSNumber { return n.doubleValue }
        return 0
    }

    private static func gone(_ thread: [String: Any]) -> Bool { (thread["gone"] as? Bool) == true }

    private static func folders(_ doc: [String: Any]) -> [String: [String: Any]] {
        var out: [String: [String: Any]] = [:]
        for (key, value) in (doc["folders"] as? [String: Any]) ?? [:] {
            if let entry = value as? [String: Any] { out[key] = entry }
        }
        return out
    }

    private static func threads(_ entry: [String: Any]?) -> [String: [String: Any]] {
        var out: [String: [String: Any]] = [:]
        for (url, value) in (entry?["threads"] as? [String: Any]) ?? [:] where url.hasPrefix("http") {
            if let thread = value as? [String: Any] { out[url] = thread }
        }
        return out
    }

    /// Every thread on the list (not the removed ones), by person folder, the one read last first.
    static func rows(in doc: [String: Any]) -> [Row] {
        var out: [Row] = []
        for (folder, entry) in folders(doc) {
            for (url, t) in threads(entry) where !gone(t) {
                out.append(Row(folder: folder, url: url, title: (t["title"] as? String) ?? "",
                               pages: Int(num(t["pages"])), read: num(t["read"]), at: num(t["at"])))
            }
        }
        out.sort { a, b in
            let fa = a.folder.lowercased(), fb = b.folder.lowercased()
            if fa != fb { return fa < fb }
            let wa = a.read > 0 ? a.read : a.at, wb = b.read > 0 ? b.read : b.at
            return wa != wb ? wa > wb : a.url < b.url
        }
        return out
    }

    /// The thread to offer for a folder: the one read (or added) last.
    static func last(in doc: [String: Any], folder: String) -> String? {
        rows(in: doc).filter { $0.folder == folder }
            .max { a, b in (a.read > 0 ? a.read : a.at, a.at) < (b.read > 0 ? b.read : b.at, b.at) }?.url
    }

    /// The folder's Tags line as either app last left it — nil when neither has set one.
    static func tags(in doc: [String: Any], folder: String) -> String? {
        (folders(doc)[folder]?["tags"] as? [String: Any])?["value"] as? String
    }

    private static func putting(_ doc: [String: Any], folder: String, _ change: (inout [String: Any]) -> Void) -> [String: Any] {
        var doc = doc
        var all = (doc["folders"] as? [String: Any]) ?? [:]
        var entry = (all[folder] as? [String: Any]) ?? [:]
        change(&entry)
        all[folder] = entry.isEmpty ? nil : entry
        doc["folders"] = all
        return doc
    }

    /// Of two entries for one thread, the one changed later — keeping the furthest page, the latest read and
    /// the title either has (a removal keeps none of that). The Mac's `_newer`.
    static func newer(_ mine: [String: Any], _ theirs: [String: Any]) -> [String: Any] {
        let (first, second) = num(mine["at"]) >= num(theirs["at"]) ? (mine, theirs) : (theirs, mine)
        var out = first
        if !gone(out) {
            out["pages"] = max(Int(num(first["pages"])), gone(second) ? 0 : Int(num(second["pages"])))
            let read = max(num(first["read"]), num(second["read"]))
            if read > 0 { out["read"] = read }
            if ((out["title"] as? String) ?? "").isEmpty { out["title"] = (second["title"] as? String) ?? "" }
        }
        return out
    }

    /// A thread for a folder: added, or brought up to date (its title, the last page read, that it was read
    /// now). Adding one that was removed puts it back.
    static func noting(_ doc: [String: Any], folder: String, url: String, title: String = "", pages: Int = 0,
                       read: Bool = false, now: Double = Date().timeIntervalSince1970) -> [String: Any] {
        guard url.hasPrefix("http") else { return doc }
        return putting(doc, folder: folder) { entry in
            var all = (entry["threads"] as? [String: Any]) ?? [:]
            let old = (all[url] as? [String: Any]) ?? [:]
            let was = gone(old) ? [:] : old
            var one: [String: Any] = ["title": title.isEmpty ? ((was["title"] as? String) ?? "") : title,
                                      "pages": max(pages, Int(num(was["pages"]))), "at": now]
            let seen = read ? now : num(was["read"])
            if seen > 0 { one["read"] = seen }
            all[url] = one
            entry["threads"] = all
        }
    }

    /// A folder's own download record (`SimpCity.Record.threads`: address → title, pages, checked): what it
    /// knows joins the list, dated as the record dates it — so it never overrides something changed since.
    static func joining(_ doc: [String: Any], folder: String, record: [String: [String: Any]]) -> [String: Any] {
        guard !record.isEmpty else { return doc }
        return putting(doc, folder: folder) { entry in
            var all = (entry["threads"] as? [String: Any]) ?? [:]
            for (url, t) in record where url.hasPrefix("http") {
                let when = num(t["checked"])
                var one: [String: Any] = ["title": (t["title"] as? String) ?? "", "pages": Int(num(t["pages"])), "at": when]
                if when > 0 { one["read"] = when }
                if let mine = all[url] as? [String: Any] { all[url] = newer(mine, one) } else { all[url] = one }
            }
            if !all.isEmpty { entry["threads"] = all }
        }
    }

    /// Off the list (on both apps). Nothing is deleted: the folder, its files and its record stay.
    static func removing(_ doc: [String: Any], folder: String, url: String,
                         now: Double = Date().timeIntervalSince1970) -> [String: Any] {
        putting(doc, folder: folder) { entry in
            var all = (entry["threads"] as? [String: Any]) ?? [:]
            let title = ((all[url] as? [String: Any])?["title"] as? String) ?? ""
            all[url] = ["title": title, "pages": 0, "at": now, "gone": true] as [String: Any]
            entry["threads"] = all
        }
    }

    /// The folder's Tags line. Nil when there is nothing to change (the same words, or none where none was set).
    static func settingTags(_ doc: [String: Any], folder: String, text raw: String,
                            now: Double = Date().timeIntervalSince1970) -> [String: Any]? {
        let text = raw.split(whereSeparator: { $0 == " " || $0 == "\n" || $0 == "\t" }).joined(separator: " ")
        let have = tags(in: doc, folder: folder)
        if have == nil && text.isEmpty { return nil }
        if have == text { return nil }
        return putting(doc, folder: folder) { entry in
            entry["tags"] = ["value": text, "at": now] as [String: Any]
        }
    }

    /// Folders renamed or moved (old, new — drive-relative): their threads, and those of the folders inside
    /// them, follow; the old place keeps a note that they left, so the Mac's own copy lets go of them too.
    /// Nil when none of them had any.
    static func moving(_ doc: [String: Any], pairs: [(String, String)],
                       now: Double = Date().timeIntervalSince1970) -> [String: Any]? {
        var all = (doc["folders"] as? [String: Any]) ?? [:]
        var changed = false
        for (old, new) in pairs where !old.isEmpty && old != new {
            for key in Array(all.keys) where key == old || key.hasPrefix(old + "/") {
                guard let entry = all[key] as? [String: Any] else { continue }
                let target = new + key.dropFirst(old.count)
                var left: [String: Any] = [:], carried: [String: Any] = [:]
                for (url, t) in threads(entry) {
                    left[url] = ["title": "", "pages": 0, "at": now, "gone": true] as [String: Any]
                    var moved = t
                    moved["at"] = now
                    carried[url] = moved
                }
                var arriving: [String: Any] = [:]
                var there = (all[target] as? [String: Any]) ?? [:]
                var theirs = (there["threads"] as? [String: Any]) ?? [:]
                for (url, t) in carried {
                    if let mine = theirs[url] as? [String: Any], let moved = t as? [String: Any] {
                        theirs[url] = newer(moved, mine)
                    } else {
                        theirs[url] = t
                    }
                }
                if !theirs.isEmpty { arriving["threads"] = theirs }
                if var tagLine = entry["tags"] as? [String: Any] {
                    tagLine["at"] = now
                    arriving["tags"] = tagLine
                } else if let kept = there["tags"] {
                    arriving["tags"] = kept
                }
                there = arriving
                all[key] = left.isEmpty ? nil : (["threads": left] as [String: Any])
                all[target] = there.isEmpty ? nil : there
                changed = true
            }
        }
        guard changed else { return nil }
        var out = doc
        out["folders"] = all
        return out
    }

    // MARK: - The drive's file

    static func file(root: URL) -> URL {
        MetadataBackup.driveBackupDirectory(root: root).appendingPathComponent(fileName)
    }

    /// The document as the drive has it: empty when there is none yet — and nil when a file is there that
    /// can't be read, which is then left exactly as it is (never written over as if it held nothing).
    static func load(root: URL) -> [String: Any]? {
        let url = file(root: root)
        guard FileManager.default.fileExists(atPath: url.path) else { return [:] }
        guard let data = try? Data(contentsOf: url),
              let doc = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        return doc["format"] as? String == format ? doc : nil
    }

    @discardableResult
    private static func store(_ document: [String: Any], root: URL) -> Bool {
        var doc = document
        doc["format"] = format
        doc["version"] = 1
        doc["by"] = "Photo Browser"
        doc["updated"] = Date().timeIntervalSince1970
        guard let data = try? JSONSerialization.data(withJSONObject: doc, options: [.sortedKeys]) else { return false }
        let dest = file(root: root)
        let dir = dest.deletingLastPathComponent()
        if !FileManager.default.fileExists(atPath: dir.path) { try? DriveWriter.createDirectory(at: dir) }
        return (try? DriveWriter.writeDataSync(data, to: dest)) != nil
    }

    /// Runs `change` on the document as it is *now* and writes the result. False when the drive's file
    /// couldn't be read or written (nothing is changed then).
    @discardableResult
    private static func update(root: URL, _ change: ([String: Any]) -> [String: Any]?) -> Bool {
        guard let doc = load(root: root) else { return false }
        guard let out = change(doc) else { return true }
        return store(out, root: root)
    }

    static func rows(root: URL) -> [Row] { rows(in: load(root: root) ?? [:]) }

    @discardableResult
    static func note(_ url: String, folder: String, root: URL, title: String = "", pages: Int = 0, read: Bool = false) -> Bool {
        update(root: root) { noting($0, folder: folder, url: url, title: title, pages: pages, read: read) }
    }

    @discardableResult
    static func remove(_ url: String, folder: String, root: URL) -> Bool {
        update(root: root) { removing($0, folder: folder, url: url) }
    }

    @discardableResult
    static func setTags(_ text: String, folder: String, root: URL) -> Bool {
        update(root: root) { settingTags($0, folder: folder, text: text) }
    }

    static func moved(_ pairs: [(String, String)], root: URL) {
        guard FileManager.default.fileExists(atPath: file(root: root).path) else { return }
        update(root: root) { moving($0, pairs: pairs) }
    }

    /// What the downloader's screen opens with for a person folder: its record's threads joined to the list
    /// (so a folder downloaded before the list existed is on it from now on), then the folder's threads, the
    /// one to offer, and its Tags line.
    static func opening(person: URL, root: URL) -> (rows: [Row], last: String?, tags: String?) {
        guard let folder = FolderLinks.relative(person, root: root) else { return ([], nil, nil) }
        let recordFolder = person.appendingPathComponent(SimpCity.folderName, isDirectory: true)
        var record: [String: [String: Any]] = [:]
        if FileManager.default.fileExists(atPath: recordFolder.appendingPathComponent(SimpCity.recordName).path) {
            record = SimpCity.Record(folder: recordFolder).threads
        }
        guard var doc = load(root: root) else { return ([], nil, nil) }
        if !record.isEmpty {
            let joined = joining(doc, folder: folder, record: record)
            if rows(in: joined) != rows(in: doc), store(joined, root: root) { doc = joined }
        }
        return (rows(in: doc).filter { $0.folder == folder }, last(in: doc, folder: folder), tags(in: doc, folder: folder))
    }

    /// Reads these download folders' records (`…/simpcity`, found by the caller) into the list. Returns how
    /// many threads were new to it. Only those small files are read.
    static func gather(recordFolders: [URL], root: URL) -> Int {
        guard var doc = load(root: root) else { return 0 }
        let before = Set(rows(in: doc).map(\.id))
        for folder in recordFolders {
            guard FileManager.default.fileExists(atPath: folder.appendingPathComponent(SimpCity.recordName).path),
                  let rel = FolderLinks.relative(folder.deletingLastPathComponent(), root: root) else { continue }
            doc = joining(doc, folder: rel, record: SimpCity.Record(folder: folder).threads)
        }
        let after = Set(rows(in: doc).map(\.id))
        let new = after.subtracting(before).count
        if new > 0 { store(doc, root: root) }
        return new
    }
}
