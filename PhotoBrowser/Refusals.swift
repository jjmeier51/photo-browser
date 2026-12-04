import SwiftUI
import CryptoKit

/// Not Her — a photo taken out of a person's folder and **remembered** as not that person. The iPhone's
/// half of Photo Browser for Mac's `mac/refusals.py`; the two share one record on the drive, so what
/// either remembers both know:
///
///     <drive>/.Photo Browser Metadata/refusals.json
///     {"format": "photobrowser-refusals", "version": 1,
///      "who": {"player:harper-murray": {"label": "Harper Murray", "tags": ["harper", "harper murray"],
///                                       "photos": {"<picture key>": {"len": 123456, "name": "m1.jpg",
///                                                                    "at": stamp, "from": "<folder>"}}}}}
///
/// **By the picture, not the file.** `pictureKey` is a SHA-256 of the picture data — a JPEG without
/// its metadata segments (APPn, comments), a PNG's own image chunks, any other file whole — so a copy
/// is the same picture under any name, in any folder, and after its caption, date or tags were edited.
/// `pictureLength` is how long that data is, found by stepping over the file's segments without reading
/// them: only a file whose length matches a remembered one is read through for its key. **Both must
/// stay byte for byte what `refusals.picture_key` / `picture_len` compute** — it is the same key in the
/// same file.
///
/// **Whose folder** (`person`): the nearest folder above a photo named for a player on the rosters
/// (`RosterNames`, generated from the Mac's) → "player:<slug>", which is what Identify Players and Find
/// Jersey Number ask on the Mac; else a folder whose name is a tag in use *and* reads like a person's
/// (two words or more — never "Trip") → "tag:<name>".
///
/// What it does here (`Library.notHer`): the photos go to Recently Deleted; her tag — every way it is
/// written — comes off them and off every copy that carries it (a copy in another folder of hers goes
/// too); and the pictures are remembered. The record is then also read when a tag is put on "a folder
/// and the items inside" (`Library.folderTagQuestion`: remembered photos are left untagged) and when a
/// tag is put on by hand (`Library.tagPutOnByHand`: that takes the memory back — the later word wins).
///
/// Everything in the enum is file work and runs off the main actor (`Task.detached` at the callers).
nonisolated enum Refusals {
    static let fileName = "refusals.json"
    static let format = "photobrowser-refusals"

    // MARK: - The picture itself

    private static func bytes(_ handle: FileHandle, at offset: UInt64, count: Int) -> [UInt8]? {
        do {
            try handle.seek(toOffset: offset)
            guard let data = try handle.read(upToCount: count) else { return nil }
            return [UInt8](data)
        } catch {
            return nil
        }
    }

    /// The stretches of a JPEG that are its picture: every segment but the metadata ones, then
    /// everything from the scan on. Nil when it isn't laid out like a JPEG.
    private static func jpegParts(_ handle: FileHandle, size: UInt64) -> [(at: UInt64, length: UInt64)]? {
        guard let start = bytes(handle, at: 0, count: 2), start == [0xFF, 0xD8] else { return nil }
        var parts: [(at: UInt64, length: UInt64)] = []
        var at: UInt64 = 2
        while at + 4 <= size {
            guard let head = bytes(handle, at: at, count: 4), head.count == 4, head[0] == 0xFF else { return nil }
            let marker = head[1]
            if marker == 0xFF { at += 1; continue }                       // padding
            if marker == 0xDA {                                           // the scan: the rest is picture
                parts.append((at, size - at))
                return parts
            }
            if marker == 0xD8 || marker == 0x01 || (0xD0...0xD7).contains(marker) { at += 2; continue }
            let length = UInt64(head[2]) << 8 | UInt64(head[3])
            guard length >= 2 else { return nil }
            if !((0xE0...0xEF).contains(marker) || marker == 0xFE) {      // APPn and comments are metadata
                parts.append((at, 2 + length))
            }
            at += 2 + length
        }
        return nil
    }

    private static func pngParts(_ handle: FileHandle, size: UInt64) -> [(at: UInt64, length: UInt64)]? {
        guard let start = bytes(handle, at: 0, count: 8),
              start == [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A] else { return nil }
        let kept: Set<String> = ["IHDR", "PLTE", "tRNS", "IDAT"]
        var parts: [(at: UInt64, length: UInt64)] = []
        var at: UInt64 = 8
        while at + 12 <= size {
            guard let head = bytes(handle, at: at, count: 8), head.count == 8 else { return nil }
            let length = UInt64(head[0]) << 24 | UInt64(head[1]) << 16 | UInt64(head[2]) << 8 | UInt64(head[3])
            let kind = String(bytes: head[4..<8], encoding: .isoLatin1) ?? ""
            if kept.contains(kind) { parts.append((at + 8, length)) }
            at += 12 + length
            if kind == "IEND" { return parts }
        }
        return nil
    }

    private static func parts(of url: URL, _ handle: FileHandle, size: UInt64) -> [(at: UInt64, length: UInt64)] {
        let ext = url.pathExtension.lowercased()
        var found: [(at: UInt64, length: UInt64)]? = nil
        if ext == "jpg" || ext == "jpeg" {
            found = jpegParts(handle, size: size)
        } else if ext == "png" {
            found = pngParts(handle, size: size)
        }
        if let found, !found.isEmpty { return found }
        return [(0, size)]                                                // any other file: the whole of it
    }

    private static func reader(for url: URL) -> (handle: FileHandle, size: UInt64)? {
        guard let handle = try? FileHandle(forReadingFrom: url) else { return nil }
        guard let size = try? handle.seekToEnd() else {
            try? handle.close()
            return nil
        }
        return (handle, size)
    }

    /// The length of the file's picture data in bytes (0: the file can't be read).
    static func pictureLength(_ url: URL) -> Int {
        guard let (handle, size) = reader(for: url) else { return 0 }
        defer { try? handle.close() }
        return Int(parts(of: url, handle, size: size).reduce(UInt64(0)) { $0 + $1.length })
    }

    /// The picture's identity: the SHA-256 of its picture data, in hex. Nil when the file can't be read.
    static func pictureKey(_ url: URL) -> String? {
        guard let (handle, size) = reader(for: url) else { return nil }
        defer { try? handle.close() }
        var hasher = SHA256()
        for part in parts(of: url, handle, size: size) {
            do { try handle.seek(toOffset: part.at) } catch { return nil }
            var left = part.length
            while left > 0 {
                let want = Int(min(UInt64(1 << 20), left))
                guard let chunk = try? handle.read(upToCount: want), !chunk.isEmpty else { break }
                hasher.update(data: chunk)
                left -= UInt64(chunk.count)
            }
        }
        return hasher.finalize().map { String(format: "%02x", $0) }.joined()
    }

    // MARK: - Whose folder

    /// A tag or a name as the record compares them: composed, trimmed, no leading "#", lower case.
    static func fold(_ text: String) -> String {
        var t = text.precomposedStringWithCanonicalMapping.trimmingCharacters(in: .whitespacesAndNewlines)
        while t.hasPrefix("#") { t.removeFirst() }
        return t.lowercased()
    }

    nonisolated struct Person: Sendable, Equatable {
        let label: String               // "Harper Murray"
        let who: String                 // "player:harper-murray" or "tag:aunt may" — the record's key
        let tags: Set<String>           // her tag, every way it's written — folded
        let folder: URL                 // the folder named for her
        let isPlayer: Bool

        /// What she's called on a button: a player's first name; anyone else's name whole.
        var first: String {
            guard isPlayer, let word = label.split(separator: " ").first else { return label }
            return String(word)
        }

        func hasTag(_ tag: String) -> Bool { tags.contains(Refusals.fold(tag)) }
    }

    /// The rosters' players by every way a folder may be named for them (folded).
    private static let playersByName: [String: (slug: String, name: String, knownAs: String)] = {
        var out: [String: (slug: String, name: String, knownAs: String)] = [:]
        for p in RosterNames.players {
            out[fold(p.name)] = p
            out[fold(p.knownAs)] = p
        }
        return out
    }()

    /// The person `folder` itself is named for.
    static func person(ofFolder folder: URL, tagsInUse: Set<String>) -> Person? {
        let name = folder.lastPathComponent
        guard !name.isEmpty, !name.hasPrefix(".") else { return nil }
        let key = fold(name)
        if let p = playersByName[key] {
            let firstName = p.knownAs.split(separator: " ").first.map { String($0).lowercased() } ?? fold(p.knownAs)
            return Person(label: p.name, who: "player:\(p.slug)",
                          tags: [firstName, fold(p.knownAs), fold(p.name), key], folder: folder, isPlayer: true)
        }
        // Not on a roster: a person's folder only when its name is a tag in use *and* reads like a name.
        let words = name.split(whereSeparator: \.isWhitespace)
        if words.count >= 2, tagsInUse.contains(key) {
            return Person(label: name, who: "tag:\(key)", tags: [key], folder: folder, isPlayer: false)
        }
        return nil
    }

    /// The person whose folder `folder` is, or is inside: the nearest one going up — not above the drive.
    /// Walks the path as a string (see `Library.birthdayForFile` for why).
    static func person(forFolder folder: URL, root: URL, tagsInUse: Set<String>) -> Person? {
        let base = Library.canonicalPath(root.path)
        var path = Library.canonicalPath(folder.path)
        while path == base || path.hasPrefix(base + "/") {
            if let found = person(ofFolder: URL(fileURLWithPath: path, isDirectory: true), tagsInUse: tagsInUse) {
                return found
            }
            guard path != base, let slash = path.lastIndex(of: "/"), slash != path.startIndex else { return nil }
            path = String(path[..<slash])
        }
        return nil
    }

    // MARK: - The record

    /// One picture, as the record keeps it.
    nonisolated struct Photo: Sendable {
        let key: String
        let length: Int
        let name: String
        let from: String                // the folder it was removed from, under the drive
    }

    static func file(root: URL) -> URL {
        MetadataBackup.driveBackupDirectory(root: root).appendingPathComponent(fileName)
    }

    private static func document(root: URL) -> [String: Any] {
        guard let data = try? Data(contentsOf: file(root: root)),
              let doc = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              doc["who"] is [String: Any] else { return [:] }
        return doc
    }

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
        do {
            try DriveWriter.writeDataSync(data, to: dest)
            return true
        } catch {
            return false
        }
    }

    /// {who: her folded tags} for everyone something is remembered about.
    static func tagsRefused(root: URL) -> [String: Set<String>] {
        guard let who = document(root: root)["who"] as? [String: Any] else { return [:] }
        var out: [String: Set<String>] = [:]
        for (key, value) in who {
            guard let rec = value as? [String: Any], let photos = rec["photos"] as? [String: Any], !photos.isEmpty
            else { continue }
            out[key] = Set(((rec["tags"] as? [String]) ?? []).map(fold))
        }
        return out
    }

    private static func photos(_ who: String, in doc: [String: Any]) -> [String: Any] {
        ((doc["who"] as? [String: Any])?[who] as? [String: Any])?["photos"] as? [String: Any] ?? [:]
    }

    private static func lengths(_ photos: [String: Any]) -> Set<Int> {
        Set(photos.values.compactMap { (($0 as? [String: Any])?["len"] as? NSNumber)?.intValue })
    }

    /// What a photo is, for the record. Nil when it can't be read.
    static func photo(of url: URL, root: URL) -> Photo? {
        guard let key = pictureKey(url) else { return nil }
        let from = FolderLinks.relative(url.deletingLastPathComponent(), root: root) ?? ""
        return Photo(key: key, length: pictureLength(url), name: url.lastPathComponent, from: from)
    }

    /// Remembers these pictures as not `person` — into the file as it is *now*, so what the Mac wrote
    /// meanwhile stays. False when the drive couldn't be written.
    static func add(_ entries: [Photo], person: Person, root: URL) -> Bool {
        var doc = document(root: root)
        var who = (doc["who"] as? [String: Any]) ?? [:]
        var rec = (who[person.who] as? [String: Any]) ?? [:]
        var photos = (rec["photos"] as? [String: Any]) ?? [:]
        let now = Date().timeIntervalSince1970
        for e in entries {
            photos[e.key] = ["len": e.length, "name": e.name, "at": now, "from": e.from] as [String: Any]
        }
        rec["label"] = person.label
        rec["tags"] = Set(((rec["tags"] as? [String]) ?? []).map(fold)).union(person.tags).sorted()
        rec["photos"] = photos
        who[person.who] = rec
        doc["who"] = who
        return store(doc, root: root)
    }

    /// The candidates that are one of these pictures (the same picture data).
    static func copies(of entries: [Photo], among candidates: [URL]) -> [URL] {
        let keys = Set(entries.map(\.key)), wanted = Set(entries.map(\.length))
        var out: [URL] = []
        for url in candidates where wanted.contains(pictureLength(url)) {
            if let key = pictureKey(url), keys.contains(key) { out.append(url) }
        }
        return out
    }

    /// The whos a tag names, among those something is remembered about.
    private static func whos(for tag: String, in doc: [String: Any]) -> [String] {
        guard let who = doc["who"] as? [String: Any] else { return [] }
        let want = fold(tag)
        return who.compactMap { key, value -> String? in
            guard let rec = value as? [String: Any], let photos = rec["photos"] as? [String: Any], !photos.isEmpty,
                  ((rec["tags"] as? [String]) ?? []).contains(where: { fold($0) == want }) else { return nil }
            return key
        }
    }

    /// `urls` without the ones remembered as not the person `tag` names — what a tag put on "a folder
    /// and the items inside" leaves alone.
    static func withoutRefused(_ urls: [URL], tag: String, root: URL) -> [URL] {
        let doc = document(root: root)
        let named = whos(for: tag, in: doc)
        guard !named.isEmpty else { return urls }
        let sets = named.map { photos($0, in: doc) }
        let wanted = sets.reduce(into: Set<Int>()) { $0.formUnion(lengths($1)) }
        return urls.filter { url in
            guard wanted.contains(pictureLength(url)), let key = pictureKey(url) else { return true }
            return !sets.contains { $0[key] != nil }
        }
    }

    /// The person put `tag` on these files themselves: any of them remembered as not the person the
    /// tag names is taken out of the record again. Returns how many were.
    @discardableResult
    static func allow(tag: String, urls: [URL], root: URL) -> Int {
        var doc = document(root: root)
        let named = whos(for: tag, in: doc)
        guard !named.isEmpty, var who = doc["who"] as? [String: Any] else { return 0 }
        var taken = 0
        for name in named {
            guard var rec = who[name] as? [String: Any], var photos = rec["photos"] as? [String: Any] else { continue }
            let wanted = lengths(photos)
            for url in urls where wanted.contains(pictureLength(url)) {
                if let key = pictureKey(url), photos.removeValue(forKey: key) != nil { taken += 1 }
            }
            rec["photos"] = photos
            who[name] = rec
        }
        guard taken > 0 else { return 0 }
        doc["who"] = who
        return store(doc, root: root) ? taken : 0
    }
}

/// What `Library.refusalPerson` has worked out, kept while the tags don't change (a long-press menu
/// asks for every tile).
final class RefusalPeopleCache {
    var version = -1
    var tagsInUse: Set<String> = []
    var byFolder: [String: Refusals.Person?] = [:]
}

/// Photos about to be removed from a person's folder as "not her", waiting on the question.
struct NotHerQuestion: Identifiable {
    let id = UUID()
    let person: Refusals.Person
    let entries: [Entry]

    var title: String { "Not \(person.label)" }

    var message: String {
        let n = entries.count
        let what = n == 1 ? "“\(entries[0].name)”" : "these \(n) photos"
        return "Remove \(what) from \(person.label)? \(n == 1 ? "It goes" : "They go") to Recently Deleted, "
            + "her tag comes off \(n == 1 ? "it" : "them") and off any copies in other folders, and "
            + "\(n == 1 ? "it is" : "they are") remembered as not \(person.first) — on the Mac too."
    }
}

extension Library {
    /// The person whose folder `folder` is, or is inside (`Refusals.person`) — nil on most folders.
    func refusalPerson(forFolder folder: URL) -> Refusals.Person? {
        guard let root = rootURL else { return nil }
        let cache = refusalPeople
        if cache.version != labelsVersion {
            cache.version = labelsVersion
            cache.byFolder = [:]
            cache.tagsInUse = Set(allTags.map { Refusals.fold($0) })
        }
        if let known = cache.byFolder[folder.path] { return known }
        let found = Refusals.person(forFolder: folder, root: root, tagsInUse: cache.tagsInUse)
        cache.byFolder[folder.path] = .some(found)
        return found
    }

    /// The person whose folder every one of these files is in — nil when there's a folder among them,
    /// or they aren't all in one person's folder.
    func refusalPerson(for entries: [Entry]) -> Refusals.Person? {
        guard !entries.isEmpty, entries.allSatisfy({ !$0.isFolder }) else { return nil }
        var found: Refusals.Person?
        for folder in Set(entries.map { $0.url.deletingLastPathComponent() }) {
            guard let person = refusalPerson(forFolder: folder) else { return nil }
            if let found, found.who != person.who { return nil }
            found = person
        }
        return found
    }

    /// The folded tags of everyone something is remembered about on this drive, read again
    /// (`syncDriveTags` does at every sync) — what lets `tagPutOnByHand` cost nothing otherwise.
    func refreshRefusedTags() async {
        guard let root = rootURL else { refusedTags = []; return }
        let found = await Task.detached(priority: .utility) { () -> Set<String> in
            Refusals.tagsRefused(root: root).values.reduce(into: Set<String>()) { $0.formUnion($1) }
        }.value
        guard rootURL?.path == root.path else { return }
        refusedTags = found
    }

    /// A tag was put on these files by hand. If any of them is remembered as not the person the tag
    /// names, that is taken back — the later word wins. Nothing is read unless something is remembered
    /// for that tag.
    func tagPutOnByHand(_ tag: String, _ urls: [URL]) {
        guard let root = rootURL, !urls.isEmpty, refusedTags.contains(Refusals.fold(tag)) else { return }
        Task.detached(priority: .utility) { Refusals.allow(tag: tag, urls: urls, root: root) }
    }

    /// Not Her: these photos, in `person`'s folder, aren't that person. Remembered on the drive, her tag
    /// off them and off every copy that carries it, then to Recently Deleted (with any copy sitting in
    /// another folder of hers). Returns the line to say — or "" when nothing was done (said as a notice).
    /// `notify: false` skips the folder reload, as for `trashItems` (Clean Up reloads once, on closing).
    func notHer(_ entries: [Entry], person: Refusals.Person, notify: Bool = true) async -> String {
        guard let root = rootURL, !entries.isEmpty else { return "" }
        let urls = entries.map(\.url)
        let mine = Set(urls.map(\.path))
        // Copies are looked for among the files that carry her tag: those are the ones to change.
        let tagged: [URL] = tags.compactMap { path, list in
            guard !mine.contains(path), list.contains(where: { person.hasTag($0) }) else { return nil }
            return URL(fileURLWithPath: path)
        }
        let done = await Task.detached(priority: .userInitiated) { () -> (kept: Bool, copies: [URL]) in
            let found = urls.compactMap { Refusals.photo(of: $0, root: root) }
            guard !found.isEmpty, Refusals.add(found, person: person, root: root) else { return (false, []) }
            return (true, Refusals.copies(of: found, among: tagged))
        }.value
        guard done.kept else {
            postNotice("Not \(person.label)", "The note couldn't be written to the drive, so nothing was removed.")
            return ""
        }
        refusedTags.formUnion(person.tags)
        // Her tag off the photos and their copies, however it's written.
        let copies = done.copies
        let all = urls + copies
        var written: [String: String] = [:]
        for url in all {
            for tag in tags(for: url) where person.hasTag(tag) { written[tag.lowercased()] = tag }
        }
        for tag in written.values { removeTag(tag, from: all) }
        // A copy in another folder of hers is the same mistake: it goes too.
        let hersToo = copies.filter { refusalPerson(forFolder: $0.deletingLastPathComponent())?.who == person.who }
        let extra = hersToo.map {
            Entry(url: $0, name: $0.lastPathComponent, kind: classify(url: $0, isDirectory: false),
                  size: 0, modified: .distantPast)
        }
        let n = trashItems(entries, notify: notify)
        if !extra.isEmpty { trashItems(extra, notify: notify) }
        let elsewhere = copies.count - hersToo.count
        var line = "Removed \(n) photo\(n == 1 ? "" : "s") from \(person.label) — remembered as not \(person.first)."
        if elsewhere > 0 { line += " Her tag came off \(elsewhere) cop\(elsewhere == 1 ? "y" : "ies") elsewhere." }
        return line
    }
}

/// Puts a `NotHerQuestion` as an alert and does it on a yes; `done` gets the question and the result
/// line ("" when nothing was done).
struct NotHerPrompt: ViewModifier {
    @Environment(Library.self) private var library
    @Binding var question: NotHerQuestion?
    let done: (NotHerQuestion, String) -> Void

    func body(content: Content) -> some View {
        content.alert(question?.title ?? "", isPresented: Binding(get: { question != nil },
                                                                 set: { if !$0 { question = nil } }),
                      presenting: question) { q in
            Button("Remove and Remember", role: .destructive) {
                question = nil
                Task {
                    let line = await library.notHer(q.entries, person: q.person)
                    done(q, line)
                }
            }
            Button("Cancel", role: .cancel) { question = nil }
        } message: { q in
            Text(q.message)
        }
    }
}

extension View {
    /// Asks before photos are removed from a person's folder as "not her" — see `NotHerQuestion`.
    func notHerPrompt(_ question: Binding<NotHerQuestion?>, done: @escaping (NotHerQuestion, String) -> Void) -> some View {
        modifier(NotHerPrompt(question: question, done: done))
    }
}
