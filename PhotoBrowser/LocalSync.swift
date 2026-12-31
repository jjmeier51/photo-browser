import Foundation
import UIKit

/// **Local Folders and Sync Now** — a folder of the drive kept on the iPhone itself, so
/// it can be looked through, tagged, favorited, edited, added to and cleaned up with no SSD plugged in, and the
/// two brought back into step afterwards.
///
/// **Where the local copy lives.** `Documents/Local Folders` in the app's own container is a second, small
/// "drive": a synced folder sits there under the same path it has on the SSD (`People/Harper Murray` →
/// `Local Folders/People/Harper Murray`), and the app opens `Local Folders` as its root exactly as it opens the
/// SSD (`Library.openLocalFolders`). Everything that works on the drive therefore works there unchanged — the
/// trash (`Local Folders/.Trash`), tags, Not Her (`Local Folders/.Photo Browser Metadata/refusals.json`), the
/// downloaders — because none of it knows the difference. The same relative path on both sides is what lets the
/// records that are kept by drive-relative path (folder links, the tags a file carries) mean the same thing.
///
/// **What "in step" is measured against.** Each pair keeps, beside the local copy
/// (`Local Folders/.Photo Browser Sync/<id>/`), what both sides looked like when they last agreed:
/// - `manifest.json` — every file and folder under the pair, with size and modification time;
/// - `base-local.json`, `base-drive.json` — the app's own metadata for each side then (a `MetadataSnapshot`
///   relative to the folder: Favorites, To AI, tags, captions, birthdays, highlights, hidden items, the
///   downloaders' records, AI and edit marks, People, Clean Up progress…).
/// A change is whatever differs from that on one side. Without it "missing here" couldn't be told from
/// "new there", and a deletion could never travel.
///
/// **Sync Now** — the one command, both ways, and only ever when its button is pressed (nothing here runs by
/// itself: the owner's choice). The two sides are compared with what they last agreed on and the same rules
/// are applied in both directions (`plan`): what is new on either side goes to the other; an edit replaces the
/// other side's older version; a move or a rename — of a file or of a whole folder — is done as a move; a file
/// changed on *both* sides is kept twice (this side's as "name (local copy)"); and **a deletion only ever
/// travels to a file the other side left exactly as it was** — delete it here and edit it there (or the other
/// way round), and the edit is what survives, on both. Then the notes: what changed on each side since the
/// last agreement is laid over the other's (`merged`, a three-way merge of the snapshots as JSON — the local
/// word wins where both changed), and the drive's own records the app keeps no copy of (`refusals.json` — Not
/// Her — and `folder-info.json`) are merged the same way. The app's ordinary sync with the drive
/// (`syncDriveTags`) then writes tags, labels, covers, birthdays and folder options into the files Photo
/// Browser for Mac reads — which is how a favorite or a "not her" decided on the phone, offline, reaches the
/// Mac. A "not her" also reaches the *other copies* of that picture on the drive, as it would have had it been
/// decided there (`newRefusals`, `adding`).
///
/// **The files are `execute`'s** — a function of the plan and a few hooks, with no app in it — so the whole of
/// the file work can be run and checked away from the iPhone (it is: against real folders, and through
/// hundreds of rounds of random changes to both sides, which must always end with the two the same and
/// nothing new or edited lost). The app's side (`performLocalSync`) adds what only it can: the drive's Recently
/// Deleted, the notes, the records, the caches.
///
/// **Thumbnails** need no copying: a thumbnail is cached under parent folder + file name + modification time +
/// size (`URL.thumbCacheID`), all of which a copy keeps — so the local copy shows the drive's cached
/// thumbnails, and the other way round. (`Thumbnailer.duplicateThumbnails` covers the copies whose time
/// drifted.) Capture dates and media specs are duplicated for the same reason.
///
/// **Nothing is removed from the drive — or from this iPhone — without being shown and agreed to.** A run that
/// would take anything off either side — a file deleted on the other, a folder, the older version of a file
/// edited on the other — first shows `LocalSyncReview`: every such item, one row each, with the reason
/// (`explain`, `explainLocal`), each with a tick. Only the ticked ones go, and only to that side's Recently
/// Deleted; `performLocalSync(_:removing:removingHere:)` removes nothing that isn't in the sets it is handed,
/// so there is no way to it that skips the sheet. What is left unticked stays and is asked about again next
/// time. A run that would take **most of the folder** off one side says so first and starts with nothing ticked
/// (`alarm`) — that is what a drive that came up without its files looks like. A run that removes nothing asks
/// nothing: it just runs.
///
/// **What is deliberately careful.** A side that can't be read in full stops the run before anything is
/// changed (a half-listed folder would look like deletions). A pair whose local copy has vanished is treated
/// as new, not as "everything was deleted". Nothing is ever replaced or removed on either side except through
/// its Recently Deleted. The drive is asked whether it still answers before anything is taken as "gone" — on a
/// pulled drive every file reads as missing — and a drive lost mid-run ends the run with nothing written down
/// as agreed (`Outcome.lostDrive`). An operation that fails keeps its place in the old manifest, so the next
/// run tries again rather than misreading the leftover; a run cut short anywhere is simply finished by the
/// next one. Every copy is checked for size and given both its dates.
///
/// **Not carried**: a chosen folder cover's *removal*, Messages archives, and the Access Kardashian state
/// (kept by name, not by path). A folder renamed or moved **on the drive** after it was paired is no longer
/// found (the run stops, changing nothing): take the local copy off the iPhone and sync the folder again.
/// The local root is kept out of iCloud/iTunes backups (`ensureRoot`). Everything here is `nonisolated`: it
/// runs on detached tasks.
nonisolated enum LocalSync {
    static let folderName = "Local Folders"
    static let recordsName = ".Photo Browser Sync"
    static let localRootID = "photoBrowser.localFolders"
    static let rootPathsKey = "photoBrowser.rootPathsByID"
    static let driveBookmarkKey = "photoBrowser.driveBookmark"
    /// Stores the snapshot merge leaves alone: image tables have their own, stamp-led sync (`syncChosenPictures`),
    /// Access Kardashian is kept by name, and the rest say when and where a snapshot was made.
    static let unmergedKeys = ["folderCovers", "itemThumbnails", "textMessageArchives", "accessKardashian",
                               "createdAt", "rootName", "version"]

    // MARK: Where things are

    /// `Documents/Local Folders`, as the system names it now.
    static var defaultRoot: URL {
        FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
            .appendingPathComponent(folderName, isDirectory: true)
    }

    static func isLocalRoot(_ path: String) -> Bool {
        path.hasSuffix("/Documents/" + folderName)
    }

    /// What a root's path-keyed data is carried by when its path changes: the drive-relative path for a drive
    /// (`stableCacheID`), one fixed name for the local root — whose container path changes with a reinstall.
    static func rootID(_ path: String) -> String {
        isLocalRoot(path) ? localRootID : URL(fileURLWithPath: path).stableCacheID
    }

    /// The local root under the path the app's path-keyed data knows it by (the one it was last opened under —
    /// the system may spell the container `/private/var/…` or `/var/…`), else as the system names it now.
    static var root: URL {
        let byID = (UserDefaults.standard.dictionary(forKey: rootPathsKey) as? [String: String]) ?? [:]
        if let known = byID[localRootID], FileManager.default.fileExists(atPath: known) {
            return URL(fileURLWithPath: known, isDirectory: true)
        }
        return defaultRoot
    }

    static var records: URL { root.appendingPathComponent(recordsName, isDirectory: true) }

    /// Makes the local root if it isn't there, and keeps it out of the iPhone's backups: the copies can be
    /// had again from the drive, and gigabytes of them would otherwise go into every iCloud backup.
    static func ensureRoot() {
        var url = root
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? url.setResourceValues(values)
    }

    // MARK: Pairs

    /// One folder kept on both sides.
    struct Pair: Codable, Sendable, Identifiable, Hashable {
        var id: String
        var relative: String            // the folder's path under the drive — and under Local Folders
        var driveName: String
        var created: Double
        var lastSync: Double = 0        // both ways
        var lastRetrieve: Double = 0    // local → drive only
        var files: Int = 0
        var bytes: Int64 = 0

        var name: String { (relative as NSString).lastPathComponent }
        var localFolder: URL { LocalSync.root.appendingPathComponent(relative, isDirectory: true) }
        var lastTouched: Double { max(lastSync, lastRetrieve) }
    }

    /// One file or folder as a scan saw it.
    struct Stat: Codable, Sendable, Equatable {
        var size: Int64
        var modified: Double
        var folder: Bool
    }

    private static func directory(of id: String) -> URL {
        records.appendingPathComponent(id, isDirectory: true)
    }

    static func pairs() -> [Pair] {
        let fm = FileManager.default
        let dirs = (try? fm.contentsOfDirectory(at: records, includingPropertiesForKeys: nil)) ?? []
        var out: [Pair] = []
        for dir in dirs {
            guard let data = try? Data(contentsOf: dir.appendingPathComponent("pair.json")),
                  let pair = try? JSONDecoder().decode(Pair.self, from: data) else { continue }
            out.append(pair)
        }
        return out.sorted { $0.relative.localizedStandardCompare($1.relative) == .orderedAscending }
    }

    @discardableResult
    static func save(_ pair: Pair) -> Bool {
        let dir = directory(of: pair.id)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        guard let data = try? JSONEncoder().encode(pair) else { return false }
        return (try? data.write(to: dir.appendingPathComponent("pair.json"), options: .atomic)) != nil
    }

    static func manifest(of id: String) -> [String: Stat] {
        guard let data = try? Data(contentsOf: directory(of: id).appendingPathComponent("manifest.json")),
              let m = try? JSONDecoder().decode([String: Stat].self, from: data) else { return [:] }
        return m
    }

    @discardableResult
    static func saveManifest(_ manifest: [String: Stat], of id: String) -> Bool {
        let dir = directory(of: id)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        guard let data = try? JSONEncoder().encode(manifest) else { return false }
        // The one before is kept beside it: what the two sides agreed on is the one thing that can't be had
        // again from the files, and a record written wrong once (the empty ones of Dec 2026) is then not the end.
        let file = dir.appendingPathComponent("manifest.json"), before = dir.appendingPathComponent("manifest-before.json")
        if FileManager.default.fileExists(atPath: file.path) {
            try? FileManager.default.removeItem(at: before)
            try? FileManager.default.copyItem(at: file, to: before)
        }
        return (try? data.write(to: file, options: .atomic)) != nil
    }

    /// The metadata one side had when the two last agreed ("local" / "drive"); nil when there is none (a new
    /// pair, or one written by a version whose snapshot had other fields).
    static func baseSnapshot(of id: String, side: String) -> MetadataSnapshot? {
        guard let data = try? Data(contentsOf: directory(of: id).appendingPathComponent("base-\(side).json")) else { return nil }
        return try? JSONDecoder().decode(MetadataSnapshot.self, from: data)
    }

    static func saveBaseSnapshot(_ snapshot: MetadataSnapshot, of id: String, side: String) {
        let dir = directory(of: id)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        guard let data = try? JSONEncoder().encode(snapshot) else { return }
        try? data.write(to: dir.appendingPathComponent("base-\(side).json"), options: .atomic)
    }

    /// Forgets a pair: its record, and — `withFiles` — the local copy itself (never anything on the drive).
    /// What changed in a pair's local copy since the two sides last agreed — what a de-sync would lose, because it
    /// hasn't reached the drive yet. Worked out from the copy and its manifest alone, so it needs no drive.
    struct Unsent: Sendable {
        var new = 0, edited = 0, deleted = 0
        var total: Int { new + edited + deleted }
        var words: String {
            var parts: [String] = []
            if new > 0 { parts.append("\(new) new") }
            if edited > 0 { parts.append("\(edited) edited") }
            if deleted > 0 { parts.append("\(deleted) deleted") }
            return parts.joined(separator: ", ")
        }
    }

    /// `Unsent` for a pair (nil when its copy can't be read — then nothing is known, and the person is told so).
    static func unsent(_ pair: Pair) -> Unsent? {
        guard FileManager.default.fileExists(atPath: pair.localFolder.path),
              let local = try? scan(pair.localFolder) else { return nil }
        let base = manifest(of: pair.id)
        var out = Unsent()
        for (rel, here) in local where !here.folder {
            if let was = base[rel] { if !same(here, was) { out.edited += 1 } } else { out.new += 1 }
        }
        for (rel, was) in base where !was.folder && local[rel] == nil { out.deleted += 1 }
        return out
    }

    /// Where a kept folder stands, for its row and its bar: what it takes on this iPhone (measured from the
    /// files — nil when they can't be read, which is shown as "unknown", never as 0), and what Sync Now would do.
    struct Standing: Sendable, Equatable {
        /// `driveAway`: worked out from this iPhone's copy alone (the drive wasn't open to compare with).
        enum State: Sendable { case inStep, waiting, review, driveAway, unreadable }
        var state: State
        var words: String
        var files: Int?
        var bytes: Int64?

        var symbol: String {
            switch state {
            case .inStep: return "checkmark.circle.fill"
            case .waiting: return "arrow.triangle.2.circlepath.circle.fill"
            case .review: return "exclamationmark.circle.fill"
            case .driveAway: return "iphone"
            case .unreadable: return "questionmark.circle"
            }
        }
    }

    /// `Standing` for a pair. With `driveFolder` (the drive is open and is this pair's) the two sides are
    /// compared exactly as Sync Now would compare them — nothing is changed; without it, the iPhone's copy alone
    /// says what is waiting to go.
    static func standing(of pair: Pair, driveFolder: URL?) -> Standing {
        let size = measure(pair.localFolder)
        guard let local = try? scan(pair.localFolder) else {
            return Standing(state: .unreadable, words: "This iPhone's copy can't be read", files: size?.files, bytes: size?.bytes)
        }
        let base = manifest(of: pair.id)
        guard let driveFolder else {
            var new = 0, edited = 0, deleted = 0
            for (rel, here) in local where !here.folder {
                if let was = base[rel] { if !same(here, was) { edited += 1 } } else { new += 1 }
            }
            for (rel, was) in base where !was.folder && local[rel] == nil { deleted += 1 }
            let waiting = new + edited + deleted
            let words = waiting == 0 ? "Nothing here waiting for the drive"
                : "\(waiting) change\(waiting == 1 ? "" : "s") here waiting for the drive"
            return Standing(state: .driveAway, words: words, files: size?.files, bytes: size?.bytes)
        }
        guard let drive = try? scan(driveFolder) else {
            return Standing(state: .unreadable, words: "The drive's folder can't be read", files: size?.files, bytes: size?.bytes)
        }
        let fresh = local.isEmpty
        var p = plan(pair: pair, isNew: fresh, mode: .both, localFolder: pair.localFolder, driveFolder: driveFolder,
                     base: fresh ? [:] : base, local: local, drive: drive)
        p.removals = explain(p, trashedHere: [:], refused: [:])
        let state: Standing.State = p.needsReview ? .review : (p.hasFileChanges ? .waiting : .inStep)
        return Standing(state: state, words: p.standing, files: size?.files, bytes: size?.bytes)
    }

    static func remove(_ pair: Pair, withFiles: Bool) {
        let fm = FileManager.default
        if withFiles { try? fm.removeItem(at: pair.localFolder) }
        try? fm.removeItem(at: directory(of: pair.id))
    }

    // MARK: Scanning

    private static let skippedNames: Set<String> = [
        ".DS_Store", ".Trash", ".Trashes", ".Spare Folders", MetadataBackup.driveFolderName, recordsName,
        ".Photo Browser Staging", ".fseventsd", ".Spotlight-V100", ".TemporaryItems", ".DocumentRevisions-V100",
    ]

    /// Names that are never content: the systems' own litter, the app's trash and records, and files still
    /// being written (`DriveWriter`'s temporary names).
    static func skips(_ name: String) -> Bool {
        skippedNames.contains(name) || name.hasPrefix("._") || name.hasPrefix(".pbtmp_") || name.hasPrefix(".pbcopy_")
    }

    struct Failure: Error, Sendable {
        let message: String
    }

    /// Everything under `folder` by its path relative to it — hidden records (`.instagram.json`…) included,
    /// since they are the downloaders' memory. **Throws when any part can't be read**: a listing that stopped
    /// half-way must never be mistaken for files having been deleted.
    ///
    /// **Each path is built from the names walked through, never by cutting the folder's path off an item's.**
    /// The first version walked with `FileManager.enumerator(at:)` and kept an item only when its path began
    /// with the folder's. On an iPhone the same container is spelled two ways — `/var/mobile/…` and
    /// `/private/var/mobile/…` — and the enumerator's items needn't be spelled the way the folder was: then not
    /// one path began with the folder's, every file was left out, and a full local copy read as *empty*. An
    /// empty local copy is treated as a folder never synced, so the second sync of a folder tried to copy all
    /// of it again over itself, every copy was refused, and the folder was written down as holding 0 files and
    /// 0 KB (Dec 30 — what "some folders show 0 KB" was). Names can't be spelled two ways.
    static func scan(_ folder: URL) throws -> [String: Stat] {
        try scanSpelled(folder).stats
    }

    /// A copy's hidden temporary name (`DriveWriter.copyItem`) — a copy still going, or one cut off by a pulled
    /// cable or a closed app and left behind, gigabytes of it perhaps.
    static func isPartial(_ name: String) -> Bool { name.hasPrefix(".pbcopy_") }

    /// `scan`, and — for the names a side stores in another Unicode form than the one paths are compared in —
    /// how that side really spells them (`spelled`: compared path → stored path).
    ///
    /// **Paths are kept precomposed (NFC), and each side's own spelling beside them.** "é" can be stored as one
    /// character or as "e" + an accent, and which a side holds depends on what wrote it (a Mac's older disks
    /// decompose). Swift calls the two the same String, so the tables always met — but the *bytes* of a path
    /// handed to the file system were whichever side's happened to be in hand: on a volume that tells the two
    /// apart (exFAT may; APFS doesn't) a file was then looked for under a name it isn't stored under, and a new
    /// file could land in a second folder beside the first. `actual` gives a path as the side stores it.
    static func scanSpelled(_ folder: URL) throws -> (stats: [String: Stat], spelled: [String: String], partials: [URL]) {
        let fm = FileManager.default
        var isDir: ObjCBool = false
        guard fm.fileExists(atPath: folder.path, isDirectory: &isDir), isDir.boolValue else {
            throw Failure(message: "“\(folder.lastPathComponent)” can't be opened.")
        }
        var out: [String: Stat] = [:]
        var spelled: [String: String] = [:]
        var partials: [URL] = []
        let keys: [URLResourceKey] = [.isDirectoryKey, .isSymbolicLinkKey, .fileSizeKey, .contentModificationDateKey]
        let wanted = Set(keys)
        var waiting: [(url: URL, rel: String, stored: String)] = [(folder, "", "")]
        while let (dir, above, aboveStored) = waiting.popLast() {
            let items: [URL]
            do {
                items = try fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: keys, options: [])
            } catch {
                throw Failure(message: "“\(dir.lastPathComponent)” can't be read.")
            }
            for url in items {
                let name = url.lastPathComponent
                if isPartial(name) { partials.append(url) }
                if name.isEmpty || skips(name) { continue }
                guard let values = try? url.resourceValues(forKeys: wanted) else {
                    throw Failure(message: "“\(name)” can't be read.")
                }
                if values.isSymbolicLink == true { continue }       // (a link is neither side's file to carry)
                let composed = name.precomposedStringWithCanonicalMapping
                let rel = above.isEmpty ? composed : above + "/" + composed
                let stored = aboveStored.isEmpty ? name : aboveStored + "/" + name
                if out[rel] != nil { continue }                     // (two spellings of one name on one side: the first stands)
                // (Compared byte by byte: to Swift "é" spelled either way is the same String — which is also why
                // the two sides' tables meet under one key whichever spelling each holds.)
                if !stored.utf8.elementsEqual(rel.utf8) { spelled[rel] = stored }
                let folderItem = values.isDirectory ?? false
                out[rel] = Stat(size: folderItem ? 0 : Int64(values.fileSize ?? 0),
                                modified: folderItem ? 0 : (values.contentModificationDate?.timeIntervalSince1970 ?? 0),
                                folder: folderItem)
                if folderItem { waiting.append((url, rel, stored)) }
            }
        }
        return (out, spelled, partials)
    }

    /// Takes away the cut-off copies a run left behind (`isPartial`) — those begun more than an hour ago, by the
    /// time the temporary file was made (its modification time is its original's, and says nothing). One begun
    /// since may be a copy another part of the app is still making, and is left. Returns how many went.
    @discardableResult
    static func sweep(_ partials: [URL], olderThan age: Double = 3600) -> Int {
        let fm = FileManager.default
        var gone = 0
        for url in partials where isPartial(url.lastPathComponent) {
            guard let made = (try? url.resourceValues(forKeys: [.creationDateKey]))?.creationDate,
                  Date().timeIntervalSince(made) > age else { continue }
            if (try? fm.removeItem(at: url)) != nil { gone += 1 }
        }
        return gone
    }

    /// A compared path as a side really stores it (`scanSpelled`): its own stored spelling, else that of the
    /// nearest folder above it with the rest as given (a new file in an old folder), else as given.
    static func actual(_ rel: String, _ spelled: [String: String]) -> String {
        if spelled.isEmpty { return rel }
        if let stored = spelled[rel] { return stored }
        var parent = (rel as NSString).deletingLastPathComponent
        var tail = (rel as NSString).lastPathComponent
        while !parent.isEmpty {
            if let stored = spelled[parent] { return stored + "/" + tail }
            tail = (parent as NSString).lastPathComponent + "/" + tail
            parent = (parent as NSString).deletingLastPathComponent
        }
        return rel
    }

    /// The same file: same kind, and for a file the same size and time (to within what exFAT keeps: 2 s).
    static func same(_ a: Stat, _ b: Stat) -> Bool {
        if a.folder != b.folder { return false }
        return a.folder || (a.size == b.size && abs(a.modified - b.modified) < 2.5)
    }

    /// What a folder really takes on this iPhone — its files counted and their space on disk added up, read from
    /// the files themselves (never from what a sync wrote down). Nil when it can't be read.
    static func measure(_ folder: URL) -> (files: Int, bytes: Int64)? {
        let fm = FileManager.default
        var isDir: ObjCBool = false
        guard fm.fileExists(atPath: folder.path, isDirectory: &isDir), isDir.boolValue else { return nil }
        let keys: [URLResourceKey] = [.isDirectoryKey, .isSymbolicLinkKey, .totalFileAllocatedSizeKey,
                                      .fileAllocatedSizeKey, .fileSizeKey]
        let wanted = Set(keys)
        var files = 0
        var bytes: Int64 = 0
        var waiting = [folder]
        while let dir = waiting.popLast() {
            guard let items = try? fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: keys, options: []) else {
                if dir == folder { return nil }
                continue
            }
            for url in items {
                let name = url.lastPathComponent
                if name == ".Trash" || name == recordsName { continue }
                guard let values = try? url.resourceValues(forKeys: wanted), values.isSymbolicLink != true else { continue }
                if values.isDirectory == true {
                    waiting.append(url)
                } else {
                    if !skips(name) { files += 1 }
                    bytes += Int64(values.totalFileAllocatedSize ?? values.fileAllocatedSize ?? values.fileSize ?? 0)
                }
            }
        }
        return (files, bytes)
    }

    /// Whether two files hold the same bytes — asked only of two files of one size whose times differ, before
    /// they're called a conflict. Up to `wholeLimit` they are read whole; a larger one (a video) is compared by
    /// its first, middle and last megabytes — which two different files of exactly one size and one name don't
    /// share. (Saying "the same" only ever spares a duplicate: nothing is removed or replaced on the strength
    /// of it.)
    static func sameContent(_ a: URL, _ b: URL, size: Int64, wholeLimit: Int64 = 48 << 20) -> Bool {
        guard let x = try? FileHandle(forReadingFrom: a), let y = try? FileHandle(forReadingFrom: b) else { return false }
        defer {
            try? x.close()
            try? y.close()
        }
        func alike(from offset: UInt64, length: Int) -> Bool {
            guard (try? x.seek(toOffset: offset)) != nil, (try? y.seek(toOffset: offset)) != nil else { return false }
            var left = length
            while left > 0 {
                let want = min(left, 1 << 20)
                let p = (try? x.read(upToCount: want)) ?? nil, q = (try? y.read(upToCount: want)) ?? nil
                guard let p, let q, p == q, !p.isEmpty else { return (p?.isEmpty ?? true) && (q?.isEmpty ?? true) && left == 0 }
                left -= p.count
            }
            return true
        }
        if size <= wholeLimit { return alike(from: 0, length: Int(size)) }
        let edge = 4 << 20
        return alike(from: 0, length: edge) && alike(from: UInt64(size / 2), length: edge)
            && alike(from: UInt64(size) - UInt64(edge), length: edge)
    }

    /// The files both sides have under one name and one size but different times, that turn out to be the same
    /// bytes (`sameContent`) — the same file, not a conflict. Their times are made alike by the run (`retimes`).
    static func identicalPairs(local: [String: Stat], drive: [String: Stat], base: [String: Stat],
                               here: (String) -> URL, there: (String) -> URL) -> Set<String> {
        var out = Set<String>()
        for (rel, mine) in local where !mine.folder {
            guard let theirs = drive[rel], !theirs.folder, mine.size == theirs.size, mine.size > 0, !same(mine, theirs) else { continue }
            // (one side unchanged since the last sync is an edit that kept its size: the newer goes across as ever)
            if let was = base[rel], same(mine, was) || same(theirs, was) { continue }
            if sameContent(here(rel), there(rel), size: mine.size) {
                out.insert(rel)
            }
        }
        return out
    }

    // MARK: The plan

    enum Mode: String, Sendable {
        case both           // Sync Now: both ways
        case retrieve       // only what changed here, onto the drive (no longer offered; kept for what calls it)
    }

    struct Rename: Sendable, Hashable {
        let from: String
        let to: String
    }

    /// One thing a run would take away — off the drive (into its Recently Deleted) or, `here`, off this iPhone
    /// (into the iPhone's own Recently Deleted) — and **why**: what the review sheet lists, one row each, before
    /// anything is removed. Nothing leaves either side that isn't one of these, shown and agreed to
    /// (`performLocalSync(_:removing:removingHere:)`).
    struct Removal: Sendable, Identifiable, Hashable {
        let rel: String                 // its path inside the synced folder
        let folder: Bool
        let replaced: Bool              // an older version making way for the one edited on the other side (not a deletion)
        let size: Int64
        let reason: String              // in the person's words
        let contents: [String]          // a folder's files, each by its path inside the synced folder
        /// Set for a file **outside** the synced folder (a copy of a photo marked "not her", sitting in another
        /// of her folders): where it is on the drive. `rel` is then "/" + its path under the drive.
        var outside: String? = nil
        /// It would leave this iPhone's copy, not the drive.
        var here = false
        var id: String { (here ? "here:" : "") + rel }
        var name: String { (rel as NSString).lastPathComponent }
        /// Where it is, as the row shows it: inside the synced folder, or (outside it) under the drive.
        var shownPath: String { outside == nil ? rel : String(rel.dropFirst()) }
    }

    /// A "not her" decided in the local root that the drive hasn't heard of yet (`newRefusals`).
    struct NewRefusal: Sendable {
        let who: String                 // the record's key ("player:harper-murray")
        let label: String               // "Harper Murray"
        let tags: Set<String>           // her tag, every way it's written — folded
        let photos: [Refusals.Photo]
    }

    /// A file on the drive that is the same picture as one marked "not her" locally and still carries her tag.
    /// Her tag comes off it when the decision reaches the drive; one that sits in another of her folders would
    /// also be removed — which, like every removal, is listed and agreed to first.
    struct RefusedCopy: Sendable, Hashable {
        let path: String
        let label: String
        let tags: [String]              // folded
        let inHerFolder: Bool
    }

    /// What a run will do, worked out before anything is touched (and shown to the person first).
    struct Plan: Sendable, Identifiable {
        let id = UUID()
        var pair: Pair
        var isNew: Bool
        var mode: Mode
        var localFolder: URL
        var driveFolder: URL
        var base: [String: Stat]
        var local: [String: Stat]
        var drive: [String: Stat]
        /// How each side stores the names it doesn't store precomposed (`scanSpelled`, `actual`).
        var localSpelled: [String: String] = [:]
        var driveSpelled: [String: String] = [:]
        /// Cut-off copies either side was found holding (`scanSpelled`): the old ones are swept as the run begins.
        var partials: [URL] = []
        func localURL(_ rel: String) -> URL { localFolder.appendingPathComponent(LocalSync.actual(rel, localSpelled)) }
        func driveURL(_ rel: String) -> URL { driveFolder.appendingPathComponent(LocalSync.actual(rel, driveSpelled)) }

        // Onto the drive
        var driveFolders: [String] = []         // new folders
        var driveCopies: [String] = []          // new files
        var driveReplaces: [String] = []        // edited here: the drive's goes to Recently Deleted, this one takes its place
        var driveTrash: [String] = []           // deleted here (files, and whole folders)
        var conflicts: [Rename] = []            // changed on both sides: this side's is kept under a second name
        var driveMoves: [Rename] = []           // moved or renamed here: moved the same way on the drive (nothing leaves it)
        var recordJoins: [String] = []          // a downloader's record both sides wrote to: made one (`joinedRecord`)
        var restoredToDrive: [String] = []      // of `driveCopies`: edited here after the drive deleted them — the edit is kept

        // Onto this side (mode `.both`)
        var localFolders: [String] = []
        var localCopies: [String] = []
        var localReplaces: [String] = []        // edited on the drive: this side's older version goes to this iPhone's Recently Deleted
        var localDeletes: [String] = []         // gone from the drive (files, and whole folders): to this iPhone's Recently Deleted
        var localHusks: [String] = []           // of `localDeletes`: folders the run leaves empty here (nothing in them goes)
        var localMoves: [Rename] = []           // moved or renamed on the drive: moved the same way here
        var restoredToLocal: [String] = []      // of `localCopies`: edited on the drive after being deleted here — the edit is kept
        var retimes: [String] = []              // the same bytes under two times: this side's time is set to the drive's

        var bytesToDrive: Int64 = 0
        var bytesToLocal: Int64 = 0
        var mismatched: [String] = []           // a file on one side, a folder on the other: left alone
        /// New here, but the drive (which doesn't tell capitals apart) has that name in other capitals — or two
        /// new ones differ only so: left on this iPhone, and said (`caseClashes(_:)`).
        var caseClashes: [String] = []
        /// Everything `driveTrash` and `driveReplaces` would take off the drive, each with its reason (`explain`)
        /// — and the copies of "not her" photos in her other folders (`adding(_:to:driveRoot:)`).
        var removals: [Removal] = []
        /// Everything `localDeletes` would take off this iPhone (empty husks aside), each with its reason.
        var localRemovals: [Removal] = []
        /// Copies, elsewhere on the drive, of photos marked "not her" locally: her tag comes off these.
        var refusedCopies: [RefusedCopy] = []
        /// Set when the run would remove most of the folder from one side — said first in the review, whose
        /// ticks then start *off* (`alarm(for:)`).
        var alarm: String? = nil

        var changesDrive: Bool {
            !(driveFolders.isEmpty && driveCopies.isEmpty && driveReplaces.isEmpty && driveTrash.isEmpty && conflicts.isEmpty
              && recordJoins.isEmpty && removals.isEmpty && driveMoves.isEmpty)
        }
        var changesLocal: Bool {
            !(localFolders.isEmpty && localCopies.isEmpty && localReplaces.isEmpty && localDeletes.isEmpty && localMoves.isEmpty)
        }
        var hasFileChanges: Bool { changesDrive || changesLocal }
        /// Something would leave the drive or this iPhone: the run goes through the review sheet, never straight.
        var needsReview: Bool {
            !(removals.isEmpty && driveTrash.isEmpty && driveReplaces.isEmpty && localRemovals.isEmpty)
        }
        /// Every drive-side removal's id / every iPhone-side one's — what "agree to all" hands the run.
        var everyRemoval: Set<String> { Set(removals.map(\.rel)) }
        var everyLocalRemoval: Set<String> { Set(localRemovals.map(\.rel)) }

        /// What it will do, in the person's words — the text of the confirmation.
        var summary: String { describe(removals: true) }

        /// The same, with or without what would leave either side — the review sheet lists those itself, one by
        /// one, and says only the rest in a sentence.
        func describe(removals: Bool) -> String {
            func count(_ n: Int, _ one: String, _ many: String) -> String { "\(n) \(n == 1 ? one : many)" }
            var drive: [String] = []
            if !driveFolders.isEmpty { drive.append("add \(count(driveFolders.count, "new folder", "new folders"))") }
            if !driveMoves.isEmpty {
                drive.append("move \(count(driveMoves.count, "item", "items")) to where you moved or renamed \(driveMoves.count == 1 ? "it" : "them") here")
            }
            let added = driveCopies.count + conflicts.count
            if added > 0 { drive.append("add \(count(added, "new file", "new files")) (\(bytesToDrive.sizeString))") }
            if !restoredToDrive.isEmpty {
                drive.append("put back \(count(restoredToDrive.count, "file", "files")) deleted there but changed here since")
            }
            if removals, !driveReplaces.isEmpty {
                drive.append("replace \(count(driveReplaces.count, "file", "files")) edited here (the drive's versions go to Recently Deleted)")
            }
            if removals, !driveTrash.isEmpty {
                drive.append("move \(count(driveTrash.count, "item", "items")) deleted here to the drive's Recently Deleted")
            }
            if !conflicts.isEmpty {
                drive.append("keep both versions of \(count(conflicts.count, "file", "files")) changed on both sides")
            }
            if !recordJoins.isEmpty {
                drive.append("bring \(count(recordJoins.count, "downloader record", "downloader records")) both sides added to into one")
            }
            if !refusedCopies.isEmpty {
                let who = Set(refusedCopies.map(\.label)).sorted().joined(separator: ", ")
                drive.append("take the tag off \(count(refusedCopies.count, "other copy", "other copies")) of photos you marked not \(who)")
            }
            var local: [String] = []
            if !localCopies.isEmpty { local.append("copy \(count(localCopies.count, "file", "files")) (\(bytesToLocal.sizeString)) to this iPhone") }
            if !restoredToLocal.isEmpty {
                local.append("bring back \(count(restoredToLocal.count, "file", "files")) deleted here but changed on the drive since")
            }
            if !localReplaces.isEmpty {
                local.append("update \(count(localReplaces.count, "file", "files")) changed on the drive (this iPhone's older versions go to its Recently Deleted)")
            }
            if !localMoves.isEmpty { local.append("move \(count(localMoves.count, "item", "items")) as \(localMoves.count == 1 ? "it was" : "they were") moved on the drive") }
            let going = localDeletes.count - localHusks.count
            if removals, going > 0 {
                local.append("remove \(count(going, "item", "items")) the drive no longer has (to this iPhone's Recently Deleted)")
            }
            var lines: [String] = []
            if !drive.isEmpty { lines.append("On the drive: " + drive.joined(separator: "; ") + ".") }
            if !local.isEmpty { lines.append("On this iPhone: " + local.joined(separator: "; ") + ".") }
            if lines.isEmpty { lines.append("The files are already the same on both sides.") }
            lines.append("Tags, Favorites, captions and the other notes follow the same way.")
            return lines.joined(separator: "\n\n")
        }

        /// A pair's standing, in a few words, for its row ("3 to the drive · 1 to this iPhone · 2 to review").
        var standing: String {
            let up = driveFolders.count + driveCopies.count + conflicts.count + driveMoves.count + recordJoins.count
            let down = localFolders.count + localCopies.count + localReplaces.count + localMoves.count
            let review = removals.count + localRemovals.count
            var parts: [String] = []
            if up > 0 { parts.append("\(up) to the drive") }
            if down > 0 { parts.append("\(down) to this iPhone") }
            if review > 0 { parts.append("\(review) to review") }
            return parts.isEmpty ? "In step" : parts.joined(separator: " · ")
        }
    }

    /// Most of a folder about to leave one side is the mark of something gone wrong — a folder emptied by
    /// accident, a drive that mounted without its files — far more often than of a clear-out. Half the files the
    /// two sides agreed on (and at least `floor`) is where the review says so in so many words and starts with
    /// nothing ticked, so that going ahead is a decision and never a reflex.
    static func alarm(for plan: Plan, floor: Int = 10) -> String? {
        let agreed = plan.base.values.reduce(0) { $0 + ($1.folder ? 0 : 1) }
        guard agreed >= floor else { return nil }
        func files(_ items: [Removal]) -> Int {
            items.reduce(0) { $0 + ($1.replaced || $1.outside != nil ? 0 : ($1.folder ? $1.contents.count : 1)) }
        }
        let fromDrive = files(plan.removals), fromHere = files(plan.localRemovals)
        if fromDrive * 2 > agreed {
            return "This would take \(fromDrive) of the folder's \(agreed) files off the drive — most of it. If you didn't delete them on this iPhone on purpose, press Cancel."
        }
        if fromHere * 2 > agreed {
            let none = !plan.drive.values.contains { !$0.folder }
            return (none ? "The drive's folder has no files in it. " : "")
                + "This would take \(fromHere) of the folder's \(agreed) files off this iPhone — most of it. If they weren't deleted from the drive on purpose, press Cancel."
        }
        return nil
    }

    /// Why each thing in `plan.driveTrash` / `plan.driveReplaces` would leave the drive — worked out from what
    /// is known: the iPhone's own Recently Deleted (`trashedHere`: path inside the folder → when), a Not Her
    /// decision (`refused`: path under the drive → whose folder), a file that turns up again under another
    /// name, an edit. Where none of those says, it says only what is certain: it's no longer in the local copy.
    static func explain(_ plan: Plan, trashedHere: [String: Double], refused: [String: String]) -> [Removal] {
        func day(_ stamp: Double) -> String {
            Date(timeIntervalSince1970: stamp).formatted(date: .abbreviated, time: .shortened)
        }
        let since = plan.pair.lastTouched > 0 ? " since the last sync (\(day(plan.pair.lastTouched)))" : ""
        // A file that left one name and arrived at another: same size, same time, among the files new here.
        var arrivals: [String: String] = [:]
        for rel in plan.driveCopies {
            guard let stat = plan.local[rel] else { continue }
            let key = "\(stat.size)|\(Int(stat.modified))"
            if arrivals[key] == nil { arrivals[key] = rel }
        }
        var out: [Removal] = []
        for rel in plan.driveTrash {
            guard let stat = plan.drive[rel] else { continue }
            let underDrive = plan.pair.relative + "/" + rel
            if stat.folder {
                let prefix = rel + "/"
                let movedAway = Set(plan.driveMoves.map(\.from))
                let inside = plan.drive.filter { $0.key.hasPrefix(prefix) && !$0.value.folder && !movedAway.contains($0.key) }
                let bytes = inside.values.reduce(Int64(0)) { $0 + $1.size }
                var why: String
                if let when = trashedHere[rel] {
                    why = "You deleted this folder on this iPhone on \(day(when))."
                } else {
                    why = "This folder is no longer in the local copy — it was deleted, moved or renamed on this iPhone\(since)."
                }
                if inside.isEmpty {
                    why += " Everything in it was moved elsewhere on this iPhone (and is moved the same way on the drive), so only the empty folder would go."
                } else {
                    why += " Nothing inside it has changed on the drive since then, so the whole folder (\(inside.count) file\(inside.count == 1 ? "" : "s")) would go."
                }
                out.append(Removal(rel: rel, folder: true, replaced: false, size: bytes, reason: why,
                                   contents: inside.keys.sorted()))
                continue
            }
            let why: String
            let was = plan.base[rel] ?? stat
            if let who = refused[underDrive] {
                why = "You marked it “Not \(who)” on this iPhone, which takes it out of her folder."
            } else if let when = trashedHere[rel] {
                why = "You deleted it on this iPhone on \(day(when)) — it is in this iPhone's Recently Deleted."
            } else if let to = arrivals["\(was.size)|\(Int(was.modified))"] {
                why = "It was moved or renamed on this iPhone to “\(to)”. That copy goes to the drive under its new name; this one, under the old name, would go."
            } else {
                why = "It is no longer in the local copy — it was deleted, moved or renamed on this iPhone\(since)."
            }
            out.append(Removal(rel: rel, folder: false, replaced: false, size: stat.size, reason: why, contents: []))
        }
        for rel in plan.driveReplaces {
            guard let stat = plan.drive[rel] else { continue }
            var why = "You changed it on this iPhone"
            if let mine = plan.local[rel], mine.modified > 0 { why += " (\(day(mine.modified)))" }
            why += ". The drive still has the version from before; that older version would go, and the changed one takes its place."
            out.append(Removal(rel: rel, folder: false, replaced: true, size: stat.size, reason: why, contents: []))
        }
        return out
    }

    /// Why each thing in `plan.localDeletes` would leave **this iPhone** — the drive no longer has it. (Folders
    /// the run merely leaves empty aren't listed: nothing is in them.) They go to the iPhone's Recently Deleted.
    static func explainLocal(_ plan: Plan) -> [Removal] {
        func day(_ stamp: Double) -> String {
            Date(timeIntervalSince1970: stamp).formatted(date: .abbreviated, time: .shortened)
        }
        let since = plan.pair.lastTouched > 0 ? " since the last sync (\(day(plan.pair.lastTouched)))" : ""
        let husks = Set(plan.localHusks)
        var out: [Removal] = []
        for rel in plan.localDeletes where !husks.contains(rel) {
            guard let stat = plan.local[rel] else { continue }
            if stat.folder {
                let prefix = rel + "/"
                let movedAway = Set(plan.localMoves.map(\.from))
                let inside = plan.local.filter { $0.key.hasPrefix(prefix) && !$0.value.folder && !movedAway.contains($0.key) }
                guard !inside.isEmpty else { continue }
                let bytes = inside.values.reduce(Int64(0)) { $0 + $1.size }
                let why = "This folder is no longer on the drive — it was deleted, moved or renamed there\(since). Nothing in it was changed on this iPhone, so the whole folder (\(inside.count) file\(inside.count == 1 ? "" : "s")) would go from this iPhone too."
                out.append(Removal(rel: rel, folder: true, replaced: false, size: bytes, reason: why,
                                   contents: inside.keys.sorted(), here: true))
            } else {
                let why = "It is no longer on the drive — it was deleted, moved or renamed there\(since) — and it hasn't been changed on this iPhone, so it would go from this iPhone too."
                out.append(Removal(rel: rel, folder: false, replaced: false, size: stat.size, reason: why, contents: [], here: true))
            }
        }
        return out
    }

    /// The "not her" decisions made in the local root since the two roots' `refusals.json` last agreed — the
    /// ones the drive (and so the Mac) hasn't heard of. One the drive's own file already has is left out.
    static func newRefusals(localRoot: URL, driveRoot: URL) -> [NewRefusal] {
        func people(_ url: URL) -> [String: Any] {
            guard let data = try? Data(contentsOf: url),
                  let doc = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { return [:] }
            return (doc["who"] as? [String: Any]) ?? [:]
        }
        func photos(_ who: [String: Any], _ key: String) -> [String: Any] {
            ((who[key] as? [String: Any])?["photos"] as? [String: Any]) ?? [:]
        }
        let name = Refusals.fileName
        let here = people(MetadataBackup.driveBackupDirectory(root: localRoot).appendingPathComponent(name))
        guard !here.isEmpty else { return [] }
        let was = people(records.appendingPathComponent("base-" + name))
        let there = people(MetadataBackup.driveBackupDirectory(root: driveRoot).appendingPathComponent(name))
        var out: [NewRefusal] = []
        for (key, value) in here {
            guard let record = value as? [String: Any] else { continue }
            let known = Set(photos(was, key).keys).union(photos(there, key).keys)
            var fresh: [Refusals.Photo] = []
            for (picture, entry) in photos(here, key) where !known.contains(picture) {
                let e = (entry as? [String: Any]) ?? [:]
                fresh.append(Refusals.Photo(key: picture, length: (e["len"] as? NSNumber)?.intValue ?? 0,
                                            name: (e["name"] as? String) ?? "", from: (e["from"] as? String) ?? ""))
            }
            guard !fresh.isEmpty else { continue }
            let tags = Set(((record["tags"] as? [String]) ?? []).map { Refusals.fold($0) })
            out.append(NewRefusal(who: key, label: (record["label"] as? String) ?? key, tags: tags, photos: fresh))
        }
        return out
    }

    /// Puts the copies found on the drive into a plan: all of them to have her tag taken off, and those in
    /// another of her folders into `removals` — listed, with why, to be agreed to like any other removal. A
    /// copy the plan is already removing (the photo in the synced folder itself) isn't listed twice.
    static func adding(_ copies: [RefusedCopy], to plan: Plan, driveRoot: URL) -> Plan {
        var p = plan
        let folder = plan.driveFolder.path
        let going = plan.driveTrash.map { folder + "/" + $0 }
        func alreadyGoing(_ path: String) -> Bool {
            going.contains { path == $0 || path.hasPrefix($0 + "/") }
        }
        let rootPrefix = driveRoot.path + "/"
        var seen = Set<String>()
        for copy in copies where seen.insert(copy.path).inserted {
            p.refusedCopies.append(copy)
            guard copy.inHerFolder, !alreadyGoing(copy.path), copy.path.hasPrefix(rootPrefix) else { continue }
            let rel = "/" + String(copy.path.dropFirst(rootPrefix.count))
            let size = ((try? FileManager.default.attributesOfItem(atPath: copy.path))?[.size] as? NSNumber)?.int64Value ?? 0
            let home = ((copy.path as NSString).deletingLastPathComponent as NSString).lastPathComponent
            let why = "It is the same picture as one you marked “Not \(copy.label)” on this iPhone, and it sits in another of her folders (“\(home)”) — so it would be removed too, as it is when you decide this on the drive itself. Her tag comes off it either way."
            p.removals.append(Removal(rel: rel, folder: false, replaced: false, size: size, reason: why, contents: [],
                                      outside: copy.path))
        }
        return p
    }

    /// Photos remembered as "not her" in a root's `refusals.json`, by where each was removed from (its path
    /// under the root) → whose folder that was. Only for telling the person why a file is gone.
    static func refusedPhotos(root: URL) -> [String: String] {
        let file = MetadataBackup.driveBackupDirectory(root: root).appendingPathComponent(Refusals.fileName)
        guard let data = try? Data(contentsOf: file),
              let doc = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              let who = doc["who"] as? [String: Any] else { return [:] }
        var out: [String: String] = [:]
        for (key, value) in who {
            guard let record = value as? [String: Any], let photos = record["photos"] as? [String: Any] else { continue }
            let label = (record["label"] as? String) ?? key
            for (_, photo) in photos {
                guard let entry = photo as? [String: Any], let name = entry["name"] as? String else { continue }
                let from = (entry["from"] as? String) ?? ""
                out[from.isEmpty ? name : from + "/" + name] = label
            }
        }
        return out
    }

    /// Compares the two sides with what they were when they last agreed (`base`) and decides, file by file,
    /// which side changed — **the same rules both ways**:
    ///
    /// | this iPhone | the drive | what happens |
    /// |---|---|---|
    /// | new | — | copied to the drive |
    /// | — | new | copied to this iPhone |
    /// | changed | as it was | replaces the drive's (the older version to the drive's Recently Deleted — asked first) |
    /// | as it was | changed | replaces this iPhone's (the older version to the iPhone's Recently Deleted) |
    /// | changed | changed | the same bytes: nothing (`identical`). A downloader's record: joined. Else **both kept** |
    /// | deleted | as it was | to the drive's Recently Deleted — asked first |
    /// | as it was | deleted | to this iPhone's Recently Deleted — shown first |
    /// | deleted | changed | the change wins: it comes back |
    /// | changed | deleted | the change wins: it goes back |
    /// | moved / renamed | as it was | moved the same way there (and the other way round) |
    ///
    /// A deletion only ever travels to a file the other side left exactly as it was; anything else that differs
    /// is kept. `identical`: files of one name and size that were read and found to be the same bytes under
    /// different times (`identicalPairs`).
    static func plan(pair: Pair, isNew: Bool, mode: Mode, localFolder: URL, driveFolder: URL,
                     base: [String: Stat], local: [String: Stat], drive: [String: Stat],
                     identical: Set<String> = [], driveFoldsCase: Bool = false) -> Plan {
        var p = Plan(pair: pair, isNew: isNew, mode: mode, localFolder: localFolder, driveFolder: driveFolder,
                     base: base, local: local, drive: drive)
        let both = mode == .both
        let every = Set(base.keys).union(local.keys).union(drive.keys).sorted()     // parents sort before their contents

        /// Nothing under `dir` on `side` differs from the last agreement.
        func untouched(under dir: String, on side: [String: Stat]) -> Bool {
            let prefix = dir + "/"
            for (rel, stat) in side where rel.hasPrefix(prefix) {
                guard let was = base[rel], same(stat, was) else { return false }
            }
            return true
        }

        // A whole folder removed on one side, with nothing changed in it on the other, goes as one item.
        var goneHere: [String] = []         // deleted locally → the drive's folder to Recently Deleted
        var goneThere: [String] = []        // deleted on the drive → the local folder removed
        func inside(_ rel: String, _ dirs: [String]) -> Bool {
            dirs.contains { rel == $0 || rel.hasPrefix($0 + "/") }
        }
        for rel in every {
            guard let was = base[rel], was.folder, !inside(rel, goneHere), !inside(rel, goneThere) else { continue }
            if local[rel] == nil, let there = drive[rel], there.folder, untouched(under: rel, on: drive) {
                goneHere.append(rel)
            } else if both, drive[rel] == nil, let here = local[rel], here.folder, untouched(under: rel, on: local) {
                goneThere.append(rel)
            }
        }
        p.driveTrash = goneHere
        p.localDeletes = goneThere

        var taken = Set(local.keys).union(drive.keys)
        for rel in every where !inside(rel, goneHere) && !inside(rel, goneThere) {
            let here = local[rel], there = drive[rel], was = base[rel]
            if let here, let there {
                if here.folder != there.folder { p.mismatched.append(rel); continue }
                if here.folder || same(here, there) { continue }
                if identical.contains(rel) {
                    if both { p.retimes.append(rel) }               // the same file: only its time is made alike
                    continue
                }
                if let was, same(there, was) {
                    p.driveReplaces.append(rel)                     // edited here
                    p.bytesToDrive += here.size
                } else if let was, same(here, was) {
                    if both { p.localReplaces.append(rel); p.bytesToLocal += there.size }     // edited on the drive
                } else if isRecord(rel) {
                    p.recordJoins.append(rel)                       // a downloader's record: the two are made one
                } else {
                    // Changed on both sides (or never agreed on): both are kept — this side's under a second name.
                    let second = secondName(for: rel, taken: taken)
                    taken.insert(second)
                    p.conflicts.append(Rename(from: rel, to: second))
                    p.bytesToDrive += here.size
                    if both { p.localCopies.append(rel); p.bytesToLocal += there.size }
                }
            } else if let here {
                if here.folder {
                    if was == nil { p.driveFolders.append(rel) }    // (one the drive lost: its files decide, below)
                } else if was == nil {
                    p.driveCopies.append(rel); p.bytesToDrive += here.size          // new here
                } else if let was, both {
                    if same(here, was) {
                        p.localDeletes.append(rel)                  // gone from the drive, untouched here: it goes here too
                    } else {
                        // Gone from the drive but changed here since: the change is kept, and goes back.
                        p.driveCopies.append(rel); p.restoredToDrive.append(rel); p.bytesToDrive += here.size
                    }
                }
                // (Retrieve alone leaves it be: it never sends back what the drive no longer has.)
            } else if let there {
                if there.folder {
                    if was == nil, both { p.localFolders.append(rel) }
                } else if was == nil {
                    if both { p.localCopies.append(rel); p.bytesToLocal += there.size }     // new on the drive
                } else if let was, same(there, was) {
                    p.driveTrash.append(rel)                                         // deleted here
                } else if both {
                    // Deleted here but changed on the drive since: the change is kept, and comes back.
                    p.localCopies.append(rel); p.restoredToLocal.append(rel); p.bytesToLocal += there.size
                }
            }
        }
        matchMoves(&p, base: base, goneHere: goneHere, goneThere: goneThere, both: both)
        if driveFoldsCase { setAsideCaseClashes(&p) }
        foldFolderMoves(&p.driveMoves, gone: goneHere, on: p.drive, trash: &p.driveTrash)
        if both {
            foldFolderMoves(&p.localMoves, gone: goneThere, on: p.local, trash: &p.localDeletes)
            removeEmptied(&p, base: base, goneThere: goneThere)
            // A folder gone from the drive that holds no file here (it was empty, or everything in it was moved)
            // is a husk like the others: nothing to list, nothing to ask — it is simply taken away.
            let movedAway = Set(p.localMoves.map(\.from))
            for dir in p.localDeletes where local[dir]?.folder == true && !p.localHusks.contains(dir) {
                let prefix = dir + "/"
                if !local.contains(where: { $0.key.hasPrefix(prefix) && !$0.value.folder && !movedAway.contains($0.key) }) {
                    p.localHusks.append(dir)
                }
            }
            p.localRemovals = explainLocal(p)
        }
        return p
    }

    /// This iPhone tells "a.jpg" from "A.jpg"; most drives don't. Something new here whose name the drive already
    /// has in other capitals (or two new things that differ only so) can't both stand on the drive: the copy would
    /// be refused, at every sync. They are set aside — left here, named in the result — instead.
    static func setAsideCaseClashes(_ p: inout Plan) {
        var held = Set(p.drive.keys.map { $0.lowercased() })
        for move in p.driveMoves { held.insert(move.to.lowercased()) }
        var clashes: [String] = []
        for rel in (p.driveFolders + p.driveCopies).sorted() {
            let folded = rel.lowercased()
            if held.contains(folded), p.drive[rel] == nil { clashes.append(rel) } else { held.insert(folded) }
        }
        guard !clashes.isEmpty else { return }
        func clashing(_ rel: String) -> Bool { clashes.contains { rel == $0 || rel.hasPrefix($0 + "/") } }
        for rel in p.driveCopies where clashing(rel) { p.bytesToDrive -= p.local[rel]?.size ?? 0 }
        p.driveCopies.removeAll(where: clashing)
        p.driveFolders.removeAll(where: clashing)
        p.restoredToDrive.removeAll(where: clashing)
        p.caseClashes = clashes
    }

    /// Folders the drive no longer has that would be left empty here once this run's removals and moves are
    /// done — or already are: removed too (deepest first, after their files), so the local copy keeps no
    /// husk of a folder that went from the drive. A folder that still holds something new here stays.
    static func removeEmptied(_ p: inout Plan, base: [String: Stat], goneThere: [String]) {
        func inside(_ rel: String, _ dirs: [String]) -> Bool { dirs.contains { rel == $0 || rel.hasPrefix($0 + "/") } }
        let movedDirs = p.localMoves.filter { p.local[$0.from]?.folder == true }.map(\.from)
        var leaving = Set(p.localDeletes).union(p.localMoves.map(\.from))
        let candidates = p.local.filter { rel, stat in
            stat.folder && base[rel]?.folder == true && p.drive[rel] == nil && !inside(rel, goneThere)
                && !inside(rel, movedDirs) && !leaving.contains(rel)
        }.keys.sorted { $0.split(separator: "/").count > $1.split(separator: "/").count }      // deepest first
        var emptied: [String] = []
        for dir in candidates {
            let prefix = dir + "/"
            let left = p.local.keys.contains { $0.hasPrefix(prefix) && !leaving.contains($0) && !inside($0, goneThere) }
            if !left {
                emptied.append(dir)
                leaving.insert(dir)
            }
        }
        p.localDeletes += emptied
        p.localHusks = emptied
    }

    /// Files that left one place and arrived at another — the same size and time, the name too where that
    /// decides it — are **moves**, done as moves on the other side. Made a subfolder here and moved photos into it:
    /// the drive's are moved into its new subfolder (tags with them), where the plan used to be "copy them anew,
    /// and take the old ones off the drive" — which waits for a review, and so held back the whole run, new
    /// folders and all. A match must be the only one of its kind on both sides; anything doubtful stays a copy
    /// plus a removal, shown first as ever.
    static func matchMoves(_ p: inout Plan, base: [String: Stat], goneHere: [String], goneThere: [String], both: Bool) {
        func key(_ s: Stat) -> String { "\(s.size)|\(Int((s.modified / 2).rounded()))" }
        func pairUp(gone: [String: Stat], arrived: [String: Stat]) -> [Rename] {
            var byKey: [String: [String]] = [:], arrivedByKey: [String: [String]] = [:]
            for (rel, s) in gone where s.size > 0 { byKey[key(s), default: []].append(rel) }
            for (rel, s) in arrived where s.size > 0 { arrivedByKey[key(s), default: []].append(rel) }
            var out: [Rename] = []
            for (k, froms) in byKey {
                guard let tos = arrivedByKey[k] else { continue }
                if froms.count == 1, tos.count == 1 {
                    out.append(Rename(from: froms[0], to: tos[0]))
                    continue
                }
                // several of the same size and time: only those whose name is unique on both sides
                var fromsByName: [String: [String]] = [:], tosByName: [String: [String]] = [:]
                for r in froms { fromsByName[(r as NSString).lastPathComponent, default: []].append(r) }
                for r in tos { tosByName[(r as NSString).lastPathComponent, default: []].append(r) }
                for (name, f) in fromsByName where f.count == 1 {
                    if let t = tosByName[name], t.count == 1 { out.append(Rename(from: f[0], to: t[0])) }
                }
            }
            return out.sorted { $0.to < $1.to }
        }
        func filesUnder(_ dirs: [String], in side: [String: Stat]) -> [String: Stat] {
            var out: [String: Stat] = [:]
            for dir in dirs {
                let prefix = dir + "/"
                for (rel, s) in side where rel.hasPrefix(prefix) && !s.folder { out[rel] = s }
            }
            return out
        }

        // here → the drive: gone here (a file deleted here, or one inside a folder deleted here) and new here
        var goneDrive = filesUnder(goneHere, in: p.drive)
        for rel in p.driveTrash { if let s = p.drive[rel], !s.folder { goneDrive[rel] = s } }
        var newHere: [String: Stat] = [:]
        for rel in p.driveCopies where base[rel] == nil { if let s = p.local[rel] { newHere[rel] = s } }
        let toDrive = pairUp(gone: goneDrive, arrived: newHere)
        if !toDrive.isEmpty {
            let froms = Set(toDrive.map(\.from)), tos = Set(toDrive.map(\.to))
            p.driveMoves = toDrive
            p.driveTrash.removeAll { froms.contains($0) }
            p.driveCopies.removeAll { tos.contains($0) }
            p.bytesToDrive -= toDrive.reduce(Int64(0)) { $0 + (p.local[$1.to]?.size ?? 0) }
        }

        // the drive → here (Sync only): gone on the drive and new on the drive
        guard both else { return }
        var goneLocal = filesUnder(goneThere, in: p.local)
        for rel in p.localDeletes { if let s = p.local[rel], !s.folder { goneLocal[rel] = s } }
        var newThere: [String: Stat] = [:]
        for rel in p.localCopies where base[rel] == nil { if let s = p.drive[rel] { newThere[rel] = s } }
        let toLocal = pairUp(gone: goneLocal, arrived: newThere)
        if !toLocal.isEmpty {
            let froms = Set(toLocal.map(\.from)), tos = Set(toLocal.map(\.to))
            p.localMoves = toLocal
            p.localDeletes.removeAll { froms.contains($0) }
            p.localCopies.removeAll { tos.contains($0) }
            p.bytesToLocal -= toLocal.reduce(Int64(0)) { $0 + (p.drive[$1.to]?.size ?? 0) }
        }
    }

    /// **A folder renamed or moved is one move, not a folder's worth.** When every file `side` (the side the
    /// moves are to be done on) has under a folder that is gone on the other side was matched as a move — each to
    /// the same place under one new folder `side` doesn't have yet — those moves are replaced by the folder's own:
    /// one rename, its subfolders and their notes with it, and no emptied folder left behind to be asked about
    /// (on the drive an empty husk is still "something leaving the drive", and used to hold a rename up at the
    /// review). `trash` loses the folder: it isn't going anywhere but to its new name.
    static func foldFolderMoves(_ moves: inout [Rename], gone: [String], on side: [String: Stat], trash: inout [String]) {
        guard !moves.isEmpty, !gone.isEmpty else { return }
        var target: [String: String] = [:]
        for m in moves { target[m.from] = m.to }
        for dir in gone.sorted() {
            let prefix = dir + "/"
            let files = side.keys.filter { $0.hasPrefix(prefix) && side[$0]?.folder == false }
            guard let first = files.first, let firstTo = target[first] else { continue }
            let tail = String(first.dropFirst(dir.count))               // "/sub/name.jpg"
            guard firstTo.hasSuffix(tail) else { continue }
            let to = String(firstTo.dropLast(tail.count))
            guard !to.isEmpty, to != dir, !to.hasPrefix(prefix), !dir.hasPrefix(to + "/"), side[to] == nil,
                  files.allSatisfy({ target[$0] == to + $0.dropFirst(dir.count) }) else { continue }
            let folded = Set(files)
            moves.removeAll { folded.contains($0.from) }
            moves.insert(Rename(from: dir, to: to), at: 0)
            trash.removeAll { $0 == dir }
        }
    }

    /// A downloader's hidden record (`.instagram.json`, `.simpcity.json`, `.threads.json`…).
    static func isRecord(_ rel: String) -> Bool {
        let name = (rel as NSString).lastPathComponent
        return name.hasPrefix(".") && name.lowercased().hasSuffix(".json")
    }

    /// Makes one record of the two sides' copies and writes it to both. Returns what now stands on each side,
    /// or nil when it couldn't be written to both.
    static func joinRecord(here: URL, there: URL) -> (local: Stat, drive: Stat)? {
        guard let a = try? Data(contentsOf: here), let b = try? Data(contentsOf: there) else { return nil }
        func modified(_ url: URL) -> Double {
            ((try? url.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate ?? .distantPast)
                .timeIntervalSince1970
        }
        let localIsNewer = modified(here) >= modified(there)
        let one = joinedRecord(newer: localIsNewer ? a : b, older: localIsNewer ? b : a) ?? (localIsNewer ? a : b)
        let stamp = Date()
        guard (try? DriveWriter.writeDataSync(one, to: there, dates: (created: nil, modified: stamp))) != nil,
              (try? one.write(to: here, options: .atomic)) != nil else { return nil }
        try? FileManager.default.setAttributes([.modificationDate: stamp], ofItemAtPath: here.path)
        func stat(_ url: URL) -> Stat {
            let v = try? url.resourceValues(forKeys: [.fileSizeKey, .contentModificationDateKey])
            return Stat(size: Int64(v?.fileSize ?? one.count),
                        modified: v?.contentModificationDate?.timeIntervalSince1970 ?? stamp.timeIntervalSince1970, folder: false)
        }
        return (stat(here), stat(there))
    }

    /// "name (local copy).jpg", "name (local copy 2).jpg"… — the first that neither side has.
    static func secondName(for rel: String, taken: Set<String>) -> String {
        let ns = rel as NSString
        let dir = ns.deletingLastPathComponent
        let file = ns.lastPathComponent as NSString
        let ext = file.pathExtension, stem = file.deletingPathExtension
        var n = 1
        while true {
            let name = stem + (n == 1 ? " (local copy)" : " (local copy \(n))") + (ext.isEmpty ? "" : "." + ext)
            let candidate = dir.isEmpty ? name : dir + "/" + name
            if !taken.contains(candidate) { return candidate }
            n += 1
        }
    }

    // MARK: Moving files

    /// Lets the window stop a run between files.
    final class Signal: @unchecked Sendable {
        private let lock = NSLock()
        private var flag = false
        var stopped: Bool {
            lock.lock()
            defer { lock.unlock() }
            return flag
        }
        func stop() {
            lock.lock()
            flag = true
            lock.unlock()
        }
    }

    struct Moved: Sendable {
        var done: [String: Stat] = [:]          // what now stands at each path on the receiving side
        var failed: [String: String] = [:]      // path → why
        var stopped = false
    }

    /// Copies `rels` from under `source` to under `destination` — each whole or not at all (a hidden temporary
    /// name first, `DriveWriter.copyItem`), never over a file that's there, with its dates, **and checked**: a
    /// copy that doesn't come out the size of its original is taken away again and counted as failed. Stops
    /// between files when `signal` says so.
    static func copy(_ rels: [String], from source: (String) -> URL, to destination: (String) -> URL, sizes: [String: Stat],
                     total: Int64, startingAt: Int64, signal: Signal,
                     progress: @Sendable (Double, String) -> Void) -> Moved {
        let fm = FileManager.default
        var out = Moved()
        var bytes = startingAt
        var lastReport = Date.distantPast
        for rel in rels {
            if signal.stopped { out.stopped = true; break }
            let from = source(rel), to = destination(rel)
            do {
                try DriveWriter.createDirectory(at: to.deletingLastPathComponent())
                try DriveWriter.copyItem(at: from, to: to)
                // Both dates, put on by hand. A copy from one volume to another carries the modification date
                // but not the creation date (the system's copy sets only modified and accessed) — and a
                // modification date earlier than "created just now" then drags the creation date back to
                // itself. So: the modification date first (the thumbnail and the next comparison go by it),
                // then the creation date, which stays where it is put.
                let attrs = try fm.attributesOfItem(atPath: from.path)
                if let modified = attrs[.modificationDate] as? Date {
                    try? fm.setAttributes([.modificationDate: modified], ofItemAtPath: to.path)
                }
                if let created = attrs[.creationDate] as? Date {
                    try? fm.setAttributes([.creationDate: created], ofItemAtPath: to.path)
                }
                let values = try to.resourceValues(forKeys: [.fileSizeKey, .contentModificationDateKey])
                let size = Int64(values.fileSize ?? -1)
                if let original = (attrs[.size] as? NSNumber)?.int64Value, original != size {
                    try? fm.removeItem(at: to)
                    throw Failure(message: "the copy came out a different size")
                }
                out.done[rel] = Stat(size: size, modified: values.contentModificationDate?.timeIntervalSince1970 ?? 0, folder: false)
            } catch let failure as Failure {
                out.failed[rel] = failure.message
            } catch {
                out.failed[rel] = error.localizedDescription
            }
            bytes += sizes[rel]?.size ?? 0
            if Date().timeIntervalSince(lastReport) > 0.25 {
                lastReport = Date()
                progress(total > 0 ? min(1, Double(bytes) / Double(total)) : 0, (rel as NSString).lastPathComponent)
            }
        }
        return out
    }

    /// Moves files — and whole folders — within one side (`root`): each one's folder made first if it's new,
    /// never onto something already there. Returns the moves done.
    static func move(_ moves: [Rename], at place: (String) -> URL) -> Set<Rename> {
        var done = Set<Rename>()
        let fm = FileManager.default
        for m in moves {
            let from = place(m.from), to = place(m.to)
            if m.from != m.to, m.from.lowercased() == m.to.lowercased(), fm.fileExists(atPath: from.path) {
                // Only the capitals changed. On a volume that doesn't tell capitals apart the new name "is
                // there already" — it is this very file — so it goes by way of a third name.
                let between = from.deletingLastPathComponent().appendingPathComponent(".pbtmp_" + UUID().uuidString)
                if (try? fm.moveItem(at: from, to: between)) != nil {
                    if !fm.fileExists(atPath: to.path), (try? fm.moveItem(at: between, to: to)) != nil {
                        done.insert(m)
                    } else {
                        try? fm.moveItem(at: between, to: from)
                    }
                }
                continue
            }
            guard fm.fileExists(atPath: from.path), !fm.fileExists(atPath: to.path) else { continue }
            let parent = to.deletingLastPathComponent()
            if !fm.fileExists(atPath: parent.path) { try? DriveWriter.createDirectory(at: parent) }
            if (try? DriveWriter.moveItem(at: from, to: to)) != nil { done.insert(m) }
        }
        return done
    }

    /// One item moved into the local Recently Deleted — made into the app's `TrashEntry` on the main actor.
    struct Trashed: Sendable {
        let trashedPath: String
        let originalPath: String
        let deletedAt: Double
        let isFolder: Bool
        let name: String
    }

    /// The local copies' own Recently Deleted — `.Trash` in the local root, which is where it is when that root is
    /// open, and so where its Recently Deleted restores from. (The drive's is on the drive: not for these.)
    static var trash: URL { root.appendingPathComponent(".Trash", isDirectory: true) }

    /// Moves what the drive no longer has out of the local copy into its Recently Deleted (`into`, by default
    /// `trash`): restorable for 30 days like anything deleted, never erased on the spot. Folders after their
    /// files; a folder whose files already went is moved as it stands. Returns each moved path → where it went.
    static func toRecentlyDeleted(_ rels: [String], at place: (String) -> URL, into bin: URL? = nil) -> [String: Trashed] {
        let fm = FileManager.default
        let trash = bin ?? self.trash
        try? fm.createDirectory(at: trash, withIntermediateDirectories: true)
        var out: [String: Trashed] = [:]
        let now = Date().timeIntervalSince1970
        for rel in rels {
            let url = place(rel)
            var isDir: ObjCBool = false
            guard fm.fileExists(atPath: url.path, isDirectory: &isDir) else { continue }
            let name = url.lastPathComponent
            var dest = trash.appendingPathComponent(name)
            let stem = dest.deletingPathExtension().lastPathComponent, ext = dest.pathExtension
            var n = 1
            while fm.fileExists(atPath: dest.path) {
                dest = trash.appendingPathComponent(ext.isEmpty ? "\(stem) \(n)" : "\(stem) \(n).\(ext)")
                n += 1
            }
            if (try? fm.moveItem(at: url, to: dest)) != nil {
                out[rel] = Trashed(trashedPath: dest.path, originalPath: url.path, deletedAt: now,
                                   isFolder: isDir.boolValue, name: name)
            }
        }
        return out
    }

    /// Nothing but folders (and the systems' litter) is under `folder` — so taking it away takes no file with it.
    /// False when any part can't be read.
    static func holdsNoFiles(_ folder: URL) -> Bool {
        let fm = FileManager.default
        var waiting = [folder]
        while let dir = waiting.popLast() {
            guard let items = try? fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: [.isDirectoryKey], options: []) else { return false }
            for url in items {
                if (try? url.resourceValues(forKeys: [.isDirectoryKey]))?.isDirectory == true {
                    waiting.append(url)
                } else if !skips(url.lastPathComponent) {
                    return false
                }
            }
        }
        return true
    }

    /// Makes folders (empty ones — a folder a file goes into is made as the file is copied). Returns those made.
    static func makeFolders(_ rels: [String], at place: (String) -> URL) -> [String] {
        var made: [String] = []
        for rel in rels.sorted() {
            if (try? DriveWriter.createDirectory(at: place(rel))) != nil {
                made.append(rel)
            }
        }
        return made
    }

    // MARK: The run

    /// Something the run asks the app to take off the drive (through its Recently Deleted).
    struct Leaving: Sendable {
        let rel: String
        let url: URL
        let stat: Stat
    }

    /// The few things only the app can do for a run, and what it is told as the run goes. Everything else — every
    /// file read, compared, copied, moved — is `execute`'s own, which is what lets the whole of it be run and
    /// checked away from the app.
    struct MovedItem: Sendable {
        var from: URL
        var to: URL
    }

    struct Hooks: Sendable {
        /// Takes these off the drive **into its Recently Deleted** (the app's `trashItems`), nothing else.
        var trashOnDrive: @Sendable ([Leaving]) async -> Void = { _ in }
        /// Files or folders were moved or renamed (`from` → `to`): the notes kept by their paths go with them.
        /// (All of one step's at once — re-keying the app's stores once for five hundred moves, not five hundred times.)
        var moved: @Sendable ([MovedItem]) async -> Void = { _ in }
        /// These went into this iPhone's Recently Deleted: they're listed there.
        var trashedHere: @Sendable ([Trashed]) async -> Void = { _ in }
        var status: @Sendable (String) -> Void = { _ in }
        var progress: @Sendable (Double, String) -> Void = { _, _ in }
        /// Where this iPhone's Recently Deleted is (nil: `LocalSync.trash`).
        var localBin: URL? = nil
    }

    /// What a run did, and what the two sides now hold.
    struct Outcome: Sendable {
        var local: [String: Stat]
        var drive: [String: Stat]
        var manifest: [String: Stat] = [:]      // what the two now agree on (what wasn't done keeps its old place)
        var sent = 0                            // files that went to the drive
        var received = 0                        // files that came to this iPhone
        var trashedOnDrive = 0                  // deleted here → the drive's Recently Deleted
        var replacedOnDrive = 0                 // older versions on the drive that made way
        var removedHere = 0                     // gone from the drive → this iPhone's Recently Deleted
        var moved = 0                           // moves done, either side
        var bothKept = 0                        // files changed on both sides, both kept
        var copiesRemoved = 0                   // "not her" copies in her other folders that went
        var copiesKept = 0
        var declined = 0                        // removals shown and not agreed to (left as they are)
        var problems: [String] = []
        var stopped = false
        /// The drive stopped answering part-way. What was done stays done; nothing is written down as agreed, so
        /// the next run sees the two sides as they really are and carries on.
        var lostDrive = false
    }

    /// **Carries out a plan** — files only (the notes and the records are the app's, afterwards).
    ///
    /// **Nothing leaves the drive unless it is in `approved`, nothing leaves this iPhone unless it is in
    /// `approvedHere`** — the paths the person agreed to in the review, where each was listed with its reason.
    /// There is no default. What wasn't agreed to is left exactly as it is and keeps its place in the old
    /// manifest, so it is asked about again next time rather than quietly dropped or quietly done.
    ///
    /// The order is what makes it safe to stop anywhere — a pulled cable, Stop, the app closed: moves first
    /// (nothing can be lost by a move), then what leaves (only ever into a Recently Deleted), then copies (each
    /// whole or not at all). A run that ends early has simply done part of the list: the two sides are looked at
    /// afresh next time and the rest follows.
    @concurrent
    static func execute(_ plan: Plan, removing approved: Set<String>, removingHere approvedHere: Set<String>,
                        signal: Signal, hooks: Hooks) async -> Outcome {
        let fm = FileManager.default
        let both = plan.mode == .both
        let driveFolder = plan.driveFolder
        let here: (String) -> URL = { plan.localURL($0) }, there: (String) -> URL = { plan.driveURL($0) }
        var out = Outcome(local: plan.local, drive: plan.drive)
        var undone = Set<String>()                  // planned but not done: their place in the old manifest is kept

        func forget(_ rel: String, in side: inout [String: Stat]) {
            side[rel] = nil
            let prefix = rel + "/"
            for key in Array(side.keys) where key.hasPrefix(prefix) { side[key] = nil }
        }
        func rekey(_ from: String, to: String, in side: inout [String: Stat]) {
            let prefix = from + "/"
            var carried: [String: Stat] = [:]
            for (key, stat) in side where key == from || key.hasPrefix(prefix) {
                carried[to + key.dropFirst(from.count)] = stat
            }
            forget(from, in: &side)
            for (key, stat) in carried { side[key] = stat }
        }
        /// The drive's folder still answers. Asked before anything is taken as "gone": on a drive that has been
        /// pulled out *every* file reads as missing, which must never be mistaken for having been removed.
        func driveAnswers() -> Bool {
            var isDir: ObjCBool = false
            return fm.fileExists(atPath: driveFolder.path, isDirectory: &isDir) && isDir.boolValue
        }
        func lost() -> Outcome {
            out.lostDrive = true
            out.manifest = plan.base
            return out
        }
        let total = max(1, plan.bytesToDrive + (both ? plan.bytesToLocal : 0))
        guard driveAnswers() else { return lost() }
        sweep(plan.partials)

        // 0. The same file under two times: this side's time is set to the drive's, so they read alike from now on.
        for rel in plan.retimes {
            guard let theirs = plan.drive[rel] else { continue }
            let url = here(rel)
            if (try? fm.setAttributes([.modificationDate: Date(timeIntervalSince1970: theirs.modified)],
                                      ofItemAtPath: url.path)) != nil {
                let stamp = (try? url.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate
                out.local[rel] = Stat(size: theirs.size, modified: stamp?.timeIntervalSince1970 ?? theirs.modified, folder: false)
            }
        }

        // 1. A file changed on both sides: this side's takes a second name, and goes to the drive as a new file.
        var toDrive = plan.driveCopies
        for conflict in plan.conflicts {
            let from = here(conflict.from), to = here(conflict.to)
            if !fm.fileExists(atPath: to.path), (try? fm.moveItem(at: from, to: to)) != nil {
                out.local[conflict.to] = out.local[conflict.from]
                out.local[conflict.from] = nil
                await hooks.moved([MovedItem(from: from, to: to)])      // its tags and notes go with it
                toDrive.append(conflict.to)
                out.bothKept += 1
            } else {
                undone.insert(conflict.from)
                out.problems.append(conflict.from)
            }
        }

        // A downloader's record both sides added to: one record, written to both.
        for rel in plan.recordJoins {
            if let pair = joinRecord(here: here(rel), there: there(rel)), same(pair.local, pair.drive) {
                out.local[rel] = pair.local
                out.drive[rel] = pair.local
            } else {
                undone.insert(rel)
            }
        }

        // 2. Moved or renamed on one side: moved the same way on the other — before anything is removed, so a
        //    folder everything moved out of is empty by then. Nothing leaves either side; the notes go with each.
        if !plan.driveMoves.isEmpty {
            hooks.status("Moving \(plan.driveMoves.count) item\(plan.driveMoves.count == 1 ? "" : "s") on the drive…")
            let done = move(plan.driveMoves, at: there)
            await hooks.moved(plan.driveMoves.filter { done.contains($0) }.map { MovedItem(from: there($0.from), to: there($0.to)) })
            for m in plan.driveMoves {
                if done.contains(m) {
                    rekey(m.from, to: m.to, in: &out.drive)
                    out.moved += 1
                } else {
                    undone.insert(m.from)
                    undone.insert(m.to)
                    out.problems.append(m.to)
                }
            }
            if !driveAnswers() { return lost() }
        }
        if both, !plan.localMoves.isEmpty {
            let done = move(plan.localMoves, at: here)
            await hooks.moved(plan.localMoves.filter { done.contains($0) }.map { MovedItem(from: here($0.from), to: here($0.to)) })
            for m in plan.localMoves {
                if done.contains(m) {
                    rekey(m.from, to: m.to, in: &out.local)
                    out.moved += 1
                } else {
                    undone.insert(m.from)
                    undone.insert(m.to)
                    out.problems.append(m.to)
                }
            }
        }

        // 3. What leaves the drive goes to its Recently Deleted: files deleted here, and the old versions of
        //    files edited here — the ones agreed to, and no others.
        let wouldLeave = plan.driveTrash + plan.driveReplaces
        let leaving = wouldLeave.filter { approved.contains($0) }
        for rel in wouldLeave where !approved.contains(rel) {
            undone.insert(rel)                              // not agreed to: left exactly as it is on the drive
            out.declined += 1
        }
        var replaceable: [String] = []
        if !leaving.isEmpty {
            hooks.status("Moving \(leaving.count) item\(leaving.count == 1 ? "" : "s") to the drive's Recently Deleted…")
            let items: [Leaving] = leaving.compactMap { rel in
                guard let stat = plan.drive[rel] else { return nil }
                return Leaving(rel: rel, url: there(rel), stat: stat)
            }
            await hooks.trashOnDrive(items)
            if !driveAnswers() { return lost() }
            let replaces = Set(plan.driveReplaces)
            for rel in leaving {
                if fm.fileExists(atPath: there(rel).path) {
                    undone.insert(rel)
                    out.problems.append(rel)
                } else {
                    forget(rel, in: &out.drive)
                    if replaces.contains(rel) {
                        replaceable.append(rel)
                        out.replacedOnDrive += 1
                    } else {
                        out.trashedOnDrive += 1
                    }
                }
            }
        }
        // Copies of photos marked "not her" that sit in another of her folders: the ones agreed to go to the
        // drive's Recently Deleted too (the rest stay where they are — only her tag comes off, afterwards).
        let outside = plan.removals.filter { $0.outside != nil }
        let outsideAgreed = outside.filter { approved.contains($0.rel) }
        if !outsideAgreed.isEmpty {
            let items: [Leaving] = outsideAgreed.compactMap { item in
                guard let path = item.outside else { return nil }
                return Leaving(rel: item.rel, url: URL(fileURLWithPath: path),
                               stat: Stat(size: item.size, modified: 0, folder: false))
            }
            await hooks.trashOnDrive(items)
            if !driveAnswers() { return lost() }
            out.copiesRemoved = items.filter { !fm.fileExists(atPath: $0.url.path) }.count
        }
        out.copiesKept = outside.count - outsideAgreed.count

        // 4. Onto the drive: new folders, new files, and the edited files whose old versions made way.
        let sendList = toDrive + replaceable
        for rel in makeFolders(plan.driveFolders, at: there) {
            out.drive[rel] = Stat(size: 0, modified: 0, folder: true)
        }
        for rel in plan.driveFolders where out.drive[rel] == nil { undone.insert(rel) }
        let sent = copy(sendList, from: here, to: there, sizes: out.local, total: total, startingAt: 0,
                        signal: signal, progress: hooks.progress)
        for (rel, stat) in sent.done { out.drive[rel] = stat }
        out.sent = sent.done.count
        for rel in sendList where sent.done[rel] == nil {
            undone.insert(rel)
            if sent.failed[rel] != nil { out.problems.append(rel) }
        }
        out.stopped = sent.stopped
        if !driveAnswers() { return lost() }

        // 5. Onto this side: what is new or changed on the drive comes, what the drive no longer has goes.
        if both && !out.stopped {
            for rel in makeFolders(plan.localFolders, at: here) {
                out.local[rel] = Stat(size: 0, modified: 0, folder: true)
            }
            let fresh = copy(plan.localCopies, from: there, to: here, sizes: out.drive, total: total,
                             startingAt: plan.bytesToDrive, signal: signal, progress: hooks.progress)
            for (rel, stat) in fresh.done { out.local[rel] = stat }
            var bytes = plan.bytesToDrive
            for rel in plan.localCopies { bytes += out.drive[rel]?.size ?? 0 }
            // Changed on the drive: this side's older version goes to this iPhone's Recently Deleted (never
            // erased on the spot), and the drive's takes its place.
            var replaced = Moved(stopped: fresh.stopped)
            if !fresh.stopped, !plan.localReplaces.isEmpty {
                let olds = toRecentlyDeleted(plan.localReplaces, at: here, into: hooks.localBin)
                await hooks.trashedHere(olds.values.sorted { $0.originalPath < $1.originalPath })
                for rel in olds.keys { out.local[rel] = nil }
                let ready = plan.localReplaces.filter { olds[$0] != nil }
                replaced = copy(ready, from: there, to: here, sizes: out.drive, total: total,
                                startingAt: bytes, signal: signal, progress: hooks.progress)
                for (rel, stat) in replaced.done { out.local[rel] = stat }
            }
            out.received = fresh.done.count + replaced.done.count
            for rel in plan.localCopies + plan.localReplaces where fresh.done[rel] == nil && replaced.done[rel] == nil {
                undone.insert(rel)
                if fresh.failed[rel] != nil || replaced.failed[rel] != nil { out.problems.append(rel) }
            }
            out.stopped = fresh.stopped || replaced.stopped
            if !driveAnswers() { return lost() }

            // What the drive no longer has: the ones agreed to go to this iPhone's Recently Deleted (restorable
            // for 30 days), files first; a folder the run has left empty is simply taken away.
            if !out.stopped {
                let husks = Set(plan.localHusks)
                let agreed = plan.localDeletes.filter { approvedHere.contains($0) && !husks.contains($0) }
                for rel in plan.localDeletes where !approvedHere.contains(rel) && !husks.contains(rel) {
                    undone.insert(rel)
                    out.declined += 1
                }
                let goneFiles = agreed.filter { !(plan.local[$0]?.folder ?? false) }
                let goneFolders = agreed.filter { plan.local[$0]?.folder ?? false }
                    .sorted { $0.split(separator: "/").count > $1.split(separator: "/").count }
                var removed = toRecentlyDeleted(goneFiles, at: here, into: hooks.localBin)
                for (rel, item) in toRecentlyDeleted(goneFolders, at: here, into: hooks.localBin) { removed[rel] = item }
                await hooks.trashedHere(removed.values.sorted { $0.originalPath < $1.originalPath })
                for rel in removed.keys { forget(rel, in: &out.local) }
                out.removedHere = removed.count
                for rel in agreed where removed[rel] == nil && out.local[rel] != nil { undone.insert(rel) }
                for rel in plan.localHusks.sorted(by: { $0.split(separator: "/").count > $1.split(separator: "/").count }) {
                    let url = here(rel)
                    if holdsNoFiles(url), (try? fm.removeItem(at: url)) != nil { forget(rel, in: &out.local) }
                }
            }
        }

        // 6. What the two sides now agree on. Anything not done keeps its old place, so the next run tries it
        //    again instead of misreading what was left.
        var agreed: [String: Stat] = [:]
        if both {
            for (rel, here) in out.local {
                if let there = out.drive[rel], same(here, there) { agreed[rel] = here }
            }
        } else {
            agreed = out.local              // what changed here has been taken; what the drive changed is still to come
        }
        for rel in undone {
            if let was = plan.base[rel] { agreed[rel] = was } else { agreed[rel] = nil }
        }
        out.manifest = agreed
        return out
    }

    // MARK: Merging

    /// Two JSON values alike (`JSONSerialization`'s objects compare deeply).
    static func alike(_ a: Any?, _ b: Any?) -> Bool {
        if a == nil && b == nil { return true }
        guard let a, let b else { return false }
        guard let x = a as? NSObject, let y = b as? NSObject else { return false }
        return x.isEqual(y)
    }

    /// `theirs` with whatever changed from `base` to `mine` laid over it — a three-way merge of JSON values.
    /// Objects merge key by key; lists of text merge as sets (what I added comes, what I removed goes); for
    /// anything else that both changed, mine wins — and nil means "I removed it".
    static func merged(base: Any?, mine: Any?, theirs: Any?) -> Any? {
        if alike(mine, base) { return theirs }                              // nothing changed on my side
        if alike(theirs, base) || alike(mine, theirs) { return mine }       // only I changed, or both alike
        if let m = mine as? [String: Any], let t = theirs as? [String: Any] {
            let b = (base as? [String: Any]) ?? [:]
            var out: [String: Any] = [:]
            for key in Set(m.keys).union(t.keys).union(b.keys) {
                if let value = merged(base: b[key], mine: m[key], theirs: t[key]) { out[key] = value }
            }
            return out
        }
        if let m = mine as? [String], let t = theirs as? [String] {
            let was = Set((base as? [String]) ?? [])
            let mineNow = Set(m)
            var out = t.filter { !(was.contains($0) && !mineNow.contains($0)) }
            let have = Set(out)
            out.append(contentsOf: m.filter { !was.contains($0) && !have.contains($0) })
            return out
        }
        return mine
    }

    /// Two copies of a downloader's record (`.instagram.json`, `.simpcity.json`…) made one: objects key by key,
    /// lists of plain values joined (ids are only ever added), anything else from `newer`. For a record both
    /// sides wrote to since they agreed. Nil when either isn't a JSON object.
    static func joinedRecord(newer: Data, older: Data) -> Data? {
        guard let a = (try? JSONSerialization.jsonObject(with: newer)) as? [String: Any],
              let b = (try? JSONSerialization.jsonObject(with: older)) as? [String: Any] else { return nil }
        func join(_ x: Any, _ y: Any) -> Any {
            if let dx = x as? [String: Any], let dy = y as? [String: Any] {
                var out = dy
                for (key, value) in dx { out[key] = dy[key].map { join(value, $0) } ?? value }
                return out
            }
            if let ax = x as? [Any], let ay = y as? [Any] {
                var out = ax
                for item in ay where !out.contains(where: { alike($0, item) }) { out.append(item) }
                return out
            }
            return x
        }
        guard let out = join(a, b) as? [String: Any] else { return nil }
        return try? JSONSerialization.data(withJSONObject: out, options: [.sortedKeys])
    }

    /// One of the drive's own records the app keeps no copy of (`refusals.json`, `folder-info.json`), which
    /// each root has in its `.Photo Browser Metadata`: what changed in the local root's since the two agreed
    /// is laid over the drive's; with `both`, the local root's then becomes the same. Returns whether the
    /// drive's file was written.
    @discardableResult
    static func mergeRootRecord(named name: String, localRoot: URL, driveRoot: URL, both: Bool) -> Bool {
        let fm = FileManager.default
        let localFile = MetadataBackup.driveBackupDirectory(root: localRoot).appendingPathComponent(name)
        let driveFile = MetadataBackup.driveBackupDirectory(root: driveRoot).appendingPathComponent(name)
        let baseFile = records.appendingPathComponent("base-" + name)
        func read(_ url: URL) -> [String: Any]? {
            guard let data = try? Data(contentsOf: url) else { return nil }
            return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
        }
        func encode(_ doc: [String: Any]) -> Data? {
            try? JSONSerialization.data(withJSONObject: doc, options: [.sortedKeys])
        }
        let here = read(localFile), there = read(driveFile), was = read(baseFile)
        guard here != nil || there != nil else { return false }
        // No local file is "nothing was changed here" — never "everything was removed here".
        var out = there
        if let here { out = (merged(base: was, mine: here, theirs: there) as? [String: Any]) ?? there ?? here }
        var wrote = false
        if let out, !alike(out, there), let bytes = encode(out) {
            let dir = driveFile.deletingLastPathComponent()
            if !fm.fileExists(atPath: dir.path) { try? DriveWriter.createDirectory(at: dir) }
            wrote = (try? DriveWriter.writeDataSync(bytes, to: driveFile)) != nil
        }
        try? fm.createDirectory(at: records, withIntermediateDirectories: true)
        if both, let out, let bytes = encode(out) {
            try? fm.createDirectory(at: localFile.deletingLastPathComponent(), withIntermediateDirectories: true)
            try? bytes.write(to: localFile, options: .atomic)
            try? bytes.write(to: baseFile, options: .atomic)
        } else if let here, let bytes = encode(here) {
            try? bytes.write(to: baseFile, options: .atomic)       // what was changed here has been taken
        }
        return wrote
    }

    /// The free space on the iPhone, for a copy that mustn't fill it.
    static func freeSpace() -> Int64 {
        let values = try? defaultRoot.deletingLastPathComponent()
            .resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey])
        return values?.volumeAvailableCapacityForImportantUsage ?? 0
    }

    /// What a compare read of the room on each side, handed from its thread to the main actor's.
    final class Room: @unchecked Sendable {
        private let lock = NSLock()
        private var here: Int64?, drive: Int64?
        func set(here: Int64?, drive: Int64?) { lock.lock(); self.here = here; self.drive = drive; lock.unlock() }
        func read() -> (here: Int64?, drive: Int64?) { lock.lock(); defer { lock.unlock() }; return (here, drive) }
    }

    /// Room left on the volume `folder` is on — nil when the volume won't say (which is not "none").
    static func freeSpace(onVolumeOf folder: URL) -> Int64? {
        (try? folder.resourceValues(forKeys: [.volumeAvailableCapacityKey]))?.volumeAvailableCapacity.map(Int64.init)
    }

    /// Room left on this iPhone for the copies — nil when it can't be read.
    static func freeSpaceHere() -> Int64? {
        (try? defaultRoot.deletingLastPathComponent()
            .resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey]))?.volumeAvailableCapacityForImportantUsage
    }
}

// MARK: - The library's side

extension Library {
    /// The app is looking at the iPhone's own Local Folders, not at a drive.
    var isLocalRoot: Bool { rootURL.map { LocalSync.isLocalRoot($0.path) } ?? false }

    /// A drive was open before Local Folders was (so "Reopen the Drive" has somewhere to go).
    var hasDriveBookmark: Bool { UserDefaults.standard.data(forKey: LocalSync.driveBookmarkKey) != nil }

    /// The pair a folder of the open drive belongs to — itself, not one above or below it.
    func localPair(forDriveFolder folder: URL) -> LocalSync.Pair? {
        guard let root = rootURL, !localPairs.isEmpty, !isLocalRoot else { return nil }
        // (Asked for every folder tile drawn: the name is compared first, the path only when it matches.)
        let name = folder.lastPathComponent.precomposedStringWithCanonicalMapping
        guard localPairs.contains(where: { $0.name == name }),
              let rel = FolderLinks.relative(folder, root: root), !rel.isEmpty else { return nil }
        return localPairs.first { $0.relative == rel }
    }

    func refreshLocalPairs() { localPairs = LocalSync.pairs() }

    /// Opens the iPhone's Local Folders as the root — what there is to look at with no drive plugged in.
    /// The drive's bookmark is put aside first, so it can be reopened from there.
    func openLocalFolders() {
        let local = LocalSync.root
        try? FileManager.default.createDirectory(at: local, withIntermediateDirectories: true)
        if !isLocalRoot, let data = UserDefaults.standard.data(forKey: "photoBrowser.folderBookmark") {
            UserDefaults.standard.set(data, forKey: LocalSync.driveBookmarkKey)
        }
        chooseFolder(local)
    }

    /// Back from Local Folders to the drive that was open before. False (with a notice) when it isn't plugged in.
    @discardableResult
    func reopenDrive() -> Bool {
        guard let data = UserDefaults.standard.data(forKey: LocalSync.driveBookmarkKey) else { return false }
        var stale = false
        guard let url = try? URL(resolvingBookmarkData: data, options: [], relativeTo: nil, bookmarkDataIsStale: &stale) else {
            postNotice("Drive Not Found", "Plug in the drive, then try again — or open it with Open Folder….")
            return false
        }
        let scoped = url.startAccessingSecurityScopedResource()
        guard FileManager.default.fileExists(atPath: url.path) else {
            if scoped { url.stopAccessingSecurityScopedResource() }
            postNotice("Drive Not Found", "Plug in the drive, then try again — or open it with Open Folder….")
            return false
        }
        chooseFolder(url)
        return true
    }

    /// Looks at both sides of `folder` (a folder of the open drive) and works out what a run would do. Nothing
    /// is changed. Nil — with a notice saying why — when it can't go ahead.
    func prepareLocalSync(of folder: URL, mode: LocalSync.Mode, quiet: Bool = false) async -> LocalSync.Plan? {
        let title = "Sync Now"
        func say(_ message: String) { if !quiet { postNotice(title, message) } }
        guard let root = rootURL, !waitingForDrive else {
            say("The drive isn't connected.")
            return nil
        }
        guard !isLocalRoot else {
            say("Open the drive first (Local Folders ▸ Reopen the Drive): this is done from the drive's own folder.")
            return nil
        }
        guard let rel = FolderLinks.relative(folder, root: root), !rel.isEmpty else {
            say("Choose a folder inside the drive — the whole drive can't be kept on the iPhone.")
            return nil
        }
        let existing = localPairs.first { $0.relative == rel }
        if existing == nil {
            if mode == .retrieve {
                say("“\(folder.lastPathComponent)” isn't kept on this iPhone yet. Use Sync to Local Folder first.")
                return nil
            }
            if let other = localPairs.first(where: { rel.hasPrefix($0.relative + "/") || $0.relative.hasPrefix(rel + "/") }) {
                say("“\(other.name)” is already kept on this iPhone and holds — or is inside — this folder. A folder can't be synced twice.")
                return nil
            }
        }
        let pair = existing ?? LocalSync.Pair(id: UUID().uuidString, relative: rel, driveName: root.lastPathComponent,
                                              created: Date().timeIntervalSince1970)
        let localFolder = pair.localFolder
        let isNew = existing == nil
        // What this iPhone's own Recently Deleted holds from the folder: path inside it → when it was deleted.
        // (Found by the folder's own relative path, not by how its container happens to be spelled.)
        var trashedHere: [String: Double] = [:]
        let marker = "/" + LocalSync.folderName + "/" + pair.relative + "/"
        for item in trash {
            guard let at = item.originalPath.range(of: marker) else { continue }
            trashedHere[String(item.originalPath[at.upperBound...])] = item.deletedAt
        }
        let deletedHere = trashedHere
        let localRoot = LocalSync.root
        let room = LocalSync.Room()
        let activity = beginActivity("Comparing “\(folder.lastPathComponent)”", indeterminate: true)
        let outcome = await Task.detached(priority: .userInitiated) { () -> Result<LocalSync.Plan, LocalSync.Failure> in
            defer { room.set(here: LocalSync.freeSpaceHere(), drive: LocalSync.freeSpace(onVolumeOf: folder)) }
            do {
                let (drive, driveSpelled, drivePartials) = try LocalSync.scanSpelled(folder)
                var local: [String: LocalSync.Stat] = [:], localSpelled: [String: String] = [:], localPartials: [URL] = []
                if FileManager.default.fileExists(atPath: localFolder.path) {
                    (local, localSpelled, localPartials) = try LocalSync.scanSpelled(localFolder)
                }
                // A local copy that has vanished is a new pair — not "everything was deleted here".
                let fresh = isNew || local.isEmpty
                let base = fresh ? [:] : LocalSync.manifest(of: pair.id)
                let here: (String) -> URL = { localFolder.appendingPathComponent(LocalSync.actual($0, localSpelled)) }
                let there: (String) -> URL = { folder.appendingPathComponent(LocalSync.actual($0, driveSpelled)) }
                // Files of one name and size under different times: read, and when they are the same bytes,
                // the same file — not a conflict.
                let identical = LocalSync.identicalPairs(local: local, drive: drive, base: base, here: here, there: there)
                let sensitive = (try? folder.resourceValues(forKeys: [.volumeSupportsCaseSensitiveNamesKey]))?
                    .volumeSupportsCaseSensitiveNames ?? false
                var plan = LocalSync.plan(pair: pair, isNew: fresh, mode: mode, localFolder: localFolder,
                                          driveFolder: folder, base: base, local: local, drive: drive,
                                          identical: identical, driveFoldsCase: !sensitive)
                plan.localSpelled = localSpelled
                plan.driveSpelled = driveSpelled
                plan.partials = localPartials + drivePartials
                if !(plan.driveTrash.isEmpty && plan.driveReplaces.isEmpty) {
                    plan.removals = LocalSync.explain(plan, trashedHere: deletedHere,
                                                      refused: LocalSync.refusedPhotos(root: localRoot))
                }
                return .success(plan)
            } catch let failure as LocalSync.Failure {
                return .failure(failure)
            } catch {
                return .failure(LocalSync.Failure(message: error.localizedDescription))
            }
        }.value
        guard case .success(var plan) = outcome else {
            endActivity(activity)
            if case .failure(let failure) = outcome { say(failure.message + " Nothing was changed.") }
            return nil
        }
        // "Not her" decided locally and not yet known to the drive: the same pictures elsewhere on the drive,
        // still carrying her tag. (Looked for among the files that carry it, as `notHer` does on the drive.)
        let fresh = await Task.detached(priority: .userInitiated) {
            LocalSync.newRefusals(localRoot: localRoot, driveRoot: root)
        }.value
        if !fresh.isEmpty {
            setActivity(activity, status: "Looking for other copies of photos marked not her…")
            let rootPrefix = root.path + "/"
            var found: [LocalSync.RefusedCopy] = []
            for refusal in fresh {
                let wanted = refusal.tags
                let candidates: [URL] = tags.compactMap { path, list in
                    guard path.hasPrefix(rootPrefix), list.contains(where: { wanted.contains(Refusals.fold($0)) }) else { return nil }
                    return URL(fileURLWithPath: path)
                }
                guard !candidates.isEmpty else { continue }
                let photos = refusal.photos
                let copies = await Task.detached(priority: .userInitiated) {
                    Refusals.copies(of: photos, among: candidates)
                }.value
                for url in copies {
                    let hers = refusalPerson(forFolder: url.deletingLastPathComponent())?.who == refusal.who
                    found.append(LocalSync.RefusedCopy(path: url.path, label: refusal.label, tags: wanted.sorted(), inHerFolder: hers))
                }
            }
            if !found.isEmpty { plan = LocalSync.adding(found, to: plan, driveRoot: root) }
        }
        plan.alarm = LocalSync.alarm(for: plan)
        endActivity(activity)
        // Room on both sides (read with the scan, off the main actor). A volume that won't say isn't taken as full.
        let free = room.read()
        if plan.bytesToLocal > 0, let here = free.here, plan.bytesToLocal + 500_000_000 > here {
            say("This needs \(plan.bytesToLocal.sizeString) on the iPhone and only \(here.sizeString) is free. Nothing was changed.")
            return nil
        }
        if plan.bytesToDrive > 0, let there = free.drive, plan.bytesToDrive + 200_000_000 > there {
            say("This needs \(plan.bytesToDrive.sizeString) on the drive and only \(there.sizeString) is free. Nothing was changed.")
            return nil
        }
        return plan
    }

    /// Takes what a run asks for off the drive — through `trashItems`, so into the drive's Recently Deleted like
    /// anything deleted in the app, a hundred at a time so the screen keeps answering.
    private func trashForSync(_ items: [LocalSync.Leaving], root: URL) async {
        // `trashItems` puts things in the Recently Deleted of whatever is open. Should the drive no longer be
        // what's open, nothing is taken: `execute` counts what is still there as not done, and asks again next time.
        guard rootURL == root, !isLocalRoot, !waitingForDrive else { return }
        let entries: [Entry] = items.map { item in
            Entry(url: item.url, name: item.url.lastPathComponent,
                  kind: item.stat.folder ? .folder : classify(url: item.url, isDirectory: false),
                  size: item.stat.size, modified: Date(timeIntervalSince1970: item.stat.modified))
        }
        var index = 0
        while index < entries.count {
            guard rootURL == root, !waitingForDrive else { return }
            trashItems(Array(entries[index..<min(entries.count, index + 100)]), notify: false)
            index += 100
            await Task.yield()
        }
    }

    /// Carries out a plan: the files (`LocalSync.execute` — the drive's side through Recently Deleted and
    /// `DriveWriter`), then the notes, then the drive's shared records; and writes down what the two sides now
    /// agree on.
    ///
    /// **Nothing leaves the drive unless it is in `approved`, and nothing leaves this iPhone unless it is in
    /// `approvedHere`** — the items the person agreed to in the review sheet, where every one was listed with its
    /// reason (`LocalSyncReview`). There is no default: a caller that hasn't shown that sheet passes empty sets,
    /// and then nothing is removed or replaced. What wasn't agreed to stays where it is and keeps its place in
    /// the old manifest, so it is asked about again next time rather than quietly dropped or quietly done.
    func performLocalSync(_ plan: LocalSync.Plan, removing approved: Set<String>,
                          removingHere approvedHere: Set<String> = [], quiet: Bool = false) async {
        let name = plan.pair.name
        guard let root = rootURL, !isLocalRoot, !waitingForDrive else {
            postNotice("Sync Now", "The drive isn't connected any more, so “\(name)” wasn't synced. Nothing was changed.")
            return
        }
        guard localSyncRunning == nil else { return }       // (one at a time: `localSyncBusy` keeps the buttons from it)
        let both = plan.mode == .both
        let activity = beginActivity("Syncing “\(name)”", cancellable: true)
        localSyncRunning = plan.pair.id
        localSyncFraction = 0
        let background = BackgroundTaskHolder()
        background.begin(name: "Local Folder Sync")
        let stayedAwake = UIApplication.shared.isIdleTimerDisabled
        UIApplication.shared.isIdleTimerDisabled = true         // a long copy isn't cut short by the screen locking
        let signal = LocalSync.Signal()
        let watcher = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 300_000_000)
                if self?.isActivityCancelled(activity) == true { signal.stop(); return }
            }
        }
        defer {
            watcher.cancel()
            background.end()
            UIApplication.shared.isIdleTimerDisabled = stayedAwake
            localSyncRunning = nil
            localStandingAsked &+= 1            // where this folder stands is worked out afresh
        }
        LocalSync.ensureRoot()
        let localFolder = plan.localFolder, driveFolder = plan.driveFolder
        if plan.isNew {
            // Written down before the first file is copied: a first sync cut short (the cable, the app closed)
            // then leaves a folder with its row — to finish with Sync Now, or to take off — not gigabytes nothing
            // knows about. Its record of what was agreed is empty, so the next run only ever adds.
            let fresh = plan.pair
            await Task.detached(priority: .utility) {
                LocalSync.save(fresh)
                LocalSync.saveManifest([:], of: fresh.id)
            }.value
            refreshLocalPairs()
        }

        // 1–4. The files.
        var hooks = LocalSync.Hooks()
        hooks.trashOnDrive = { [weak self] items in await self?.trashForSync(items, root: root) }
        hooks.moved = { [weak self] moves in await self?.itemsMoved(moves.map { (from: $0.from, to: $0.to) }) }
        hooks.trashedHere = { [weak self] items in
            await self?.recordTrashed(items.map {
                TrashEntry(trashedPath: $0.trashedPath, originalPath: $0.originalPath, deletedAt: $0.deletedAt,
                           isFolder: $0.isFolder, name: $0.name)
            })
        }
        hooks.status = { [weak self] text in
            Task { @MainActor [weak self] in self?.setActivity(activity, status: text) }
        }
        hooks.progress = { [weak self] fraction, file in
            Task { @MainActor [weak self] in
                self?.setActivity(activity, status: file, fraction: fraction)
                self?.localSyncFraction = fraction
            }
        }
        let outcome = await LocalSync.execute(plan, removing: approved, removingHere: approvedHere, signal: signal, hooks: hooks)
        if outcome.lostDrive {
            // What was done stays done; nothing is written down as agreed, so the next Sync Now looks at the two
            // sides as they really are and carries on from there.
            endActivity(activity)
            postNotice("Sync Stopped", "The drive stopped answering part-way through “\(name)”. Nothing was lost and nothing was removed by mistake — plug it back in and press Sync Now again to finish.")
            localSyncQueue.removeAll()          // (the folders still waiting would only each say the drive is gone)
            return
        }
        guard rootURL == root, !waitingForDrive else {
            // Something else was opened while the files were going. They are where they were put; the notes and
            // the record of what was agreed are left for the next Sync Now, which starts from the two sides as
            // they are.
            endActivity(activity)
            postNotice("Sync Stopped", "Another folder was opened while “\(name)” was syncing. Its files are safe; press Sync Now again to finish.")
            localSyncQueue.removeAll()
            return
        }

        // 5. The notes: tags, Favorites, captions, birthdays, highlights, downloader records…
        setActivity(activity, status: "Tags, Favorites and notes…", fraction: 1)
        syncLocalMetadata(pair: plan.pair, isNew: plan.isNew, local: localFolder, drive: driveFolder, both: both)
        // "Not her", decided locally: her tag comes off every other copy of those pictures on the drive —
        // what `notHer` does on the spot when the decision is made on the drive itself. (From here it goes
        // into the drive's shared tag file, and so to the Mac.)
        var untagged = 0
        if !plan.refusedCopies.isEmpty {
            var carrying: [String: [URL]] = [:]         // the tag as it is written → the copies carrying it
            for copy in plan.refusedCopies {
                let url = URL(fileURLWithPath: copy.path)
                let hers = Set(copy.tags)
                for tag in tags(for: url) where hers.contains(Refusals.fold(tag)) {
                    carrying[tag, default: []].append(url)
                }
            }
            var touched = Set<String>()
            for (tag, urls) in carrying where removeTag(tag, from: urls) > 0 {
                touched.formUnion(urls.map(\.path))
            }
            untagged = touched.count
        }

        // 6. The drive's own records the app keeps no copy of: Not Her, folders' links, and the SimpCity threads.
        let localRoot = LocalSync.root
        await Task.detached(priority: .utility) {
            LocalSync.mergeRootRecord(named: Refusals.fileName, localRoot: localRoot, driveRoot: root, both: both)
            LocalSync.mergeRootRecord(named: FolderLinks.fileName, localRoot: localRoot, driveRoot: root, both: both)
            LocalSync.mergeRootRecord(named: SimpCityThreads.fileName, localRoot: localRoot, driveRoot: root, both: both)
        }.value

        // 7. What the two sides now agree on, and what the copy really takes on this iPhone — measured from the
        //    files, never added up from what the run believes it did.
        var pair = plan.pair
        let now = Date().timeIntervalSince1970
        if both { pair.lastSync = now } else { pair.lastRetrieve = now }
        let manifest = outcome.manifest
        let listed = outcome.local
        let saved = await Task.detached(priority: .utility) { () -> LocalSync.Pair in
            var p = pair
            if let size = LocalSync.measure(localFolder) {
                p.files = size.files
                p.bytes = size.bytes
            } else {
                p.files = listed.values.reduce(0) { $0 + ($1.folder ? 0 : 1) }
                p.bytes = listed.values.reduce(0) { $0 + $1.size }
            }
            LocalSync.save(p)
            LocalSync.saveManifest(manifest, of: p.id)
            return p
        }.value
        pair = saved
        refreshLocalPairs()

        // 8. The caches that make the copy show at once, and the drive's shared files for the Mac.
        if both {
            _ = await Thumbnailer.shared.duplicateThumbnails(from: driveFolder, to: localFolder)
            MetadataLoader.duplicateStores(fromStablePrefix: driveFolder.stableCacheID, toStablePrefix: localFolder.stableCacheID)
        }
        if plan.changesDrive || untagged > 0 { contentDidChange() } else if !quiet || plan.changesLocal { contentDidChange(under: driveFolder) }
        await syncDriveTags()

        func count(_ n: Int, _ one: String, _ many: String) -> String { "\(n) \(n == 1 ? one : many)" }
        let whole = !outcome.stopped && outcome.problems.isEmpty && outcome.declined + outcome.copiesKept == 0
        var line = plan.isNew ? "“\(name)” is now on this iPhone (\(count(pair.files, "file", "files")), \(pair.bytes.sizeString))."
                              : (whole ? "“\(name)” is in step." : "“\(name)” was synced in part.")
        var did: [String] = []
        if outcome.sent > 0 { did.append("\(count(outcome.sent, "file", "files")) to the drive") }
        if outcome.received > 0, !plan.isNew { did.append("\(count(outcome.received, "file", "files")) to this iPhone") }
        if outcome.moved > 0 { did.append("\(count(outcome.moved, "item", "items")) moved") }
        if !did.isEmpty { line += " " + did.joined(separator: ", ") + "." }
        if outcome.bothKept > 0 { line += " \(count(outcome.bothKept, "file was", "files were")) changed on both sides — both versions kept (yours as “… (local copy)”)." }
        if outcome.trashedOnDrive > 0 { line += " \(outcome.trashedOnDrive) deleted here went to the drive's Recently Deleted." }
        if outcome.replacedOnDrive > 0 { line += " \(count(outcome.replacedOnDrive, "older version", "older versions")) on the drive went to its Recently Deleted." }
        if outcome.removedHere > 0 {
            line += " \(count(outcome.removedHere, "item", "items")) the drive no longer has went to this iPhone's Recently Deleted."
        }
        if untagged > 0 { line += " Her tag came off \(untagged) other cop\(untagged == 1 ? "y" : "ies") of photos marked not her." }
        if outcome.copiesRemoved > 0 { line += " \(outcome.copiesRemoved) of those, in her other folders, went to Recently Deleted." }
        let kept = outcome.declined + outcome.copiesKept
        if kept > 0 { line += " \(count(kept, "item was", "items were")) left as \(kept == 1 ? "it is" : "they are"), as you chose." }
        if !plan.caseClashes.isEmpty {
            line += " \(count(plan.caseClashes.count, "item", "items")) stayed on this iPhone only: the drive already has \(plan.caseClashes.count == 1 ? "that name" : "those names") in other capital letters."
        }
        if outcome.stopped { line += " Stopped — the rest will go next time." }
        if !outcome.problems.isEmpty {
            let shown = outcome.problems.prefix(3).map { ($0 as NSString).lastPathComponent }.joined(separator: ", ")
            postNotice("Sync Now",
                       line + " \(count(outcome.problems.count, "item", "items")) couldn't be done (\(shown)\(outcome.problems.count > 3 ? "…" : "")) — \(outcome.problems.count == 1 ? "it" : "they")'ll be tried again next time.")
            endActivity(activity)
        } else if quiet && !plan.hasFileChanges && untagged == 0 {
            endActivity(activity)               // found the two sides in step: nothing to say
        } else {
            endActivity(activity, result: line)
        }
    }

    // MARK: Where each kept folder stands

    /// Something changed that may bear on a kept folder — the app came to the front (the drive may just have been
    /// plugged in), files changed under one, a tag was edited. **Nothing is synced by this**: a sync only ever
    /// starts from the Sync Now button (the owner's choice, said twice). It only has what the rows and the bar
    /// *say* about each folder worked out afresh the next time they are on screen. `now`: at once (the app came
    /// forward); otherwise a few seconds after the last of a burst of changes — a download writing file after
    /// file is one looking-again, since working a folder's standing out reads both sides of it.
    func keptFoldersMayHaveChanged(now: Bool = false) {
        guard !localPairs.isEmpty else { return }
        localStandingTask?.cancel()
        localStandingTask = nil
        if now {
            releaseLocalSyncIfIdle()
            localStandingAsked &+= 1
            return
        }
        localStandingTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 4_000_000_000)
            guard !Task.isCancelled, let self else { return }
            self.localStandingTask = nil
            self.localStandingAsked &+= 1
        }
    }

    /// Files changed under these folders: when one is — or holds, or is inside — a folder kept on the iPhone,
    /// what its row says is worked out again (`keptFoldersMayHaveChanged`). Nothing is synced.
    func noteLocalPairsTouched(_ folders: [URL]) {
        guard !localPairs.isEmpty, localSyncRunning == nil, let root = rootURL else { return }
        let roots = isLocalRoot ? localPairs.map { $0.localFolder.path }
                                : localPairs.map { root.appendingPathComponent($0.relative, isDirectory: true).path }
        let touched = folders.contains { folder in
            let path = folder.path
            return roots.contains { path == $0 || path.hasPrefix($0 + "/") || $0.hasPrefix(path + "/") }
        }
        if touched { keptFoldersMayHaveChanged() }
    }

    /// Whether the drive the kept folders belong to can be reached right now — the open drive, or (looking at
    /// the iPhone's own copies) the drive that was open before, found again through its bookmark. A drive that
    /// can't be reached is "not connected", never "empty".
    func refreshKeptDriveConnected() async {
        var connected = false
        if !isLocalRoot {
            connected = rootURL != nil && !waitingForDrive
        } else if let data = UserDefaults.standard.data(forKey: LocalSync.driveBookmarkKey) {
            connected = await Task.detached(priority: .utility) { () -> Bool in
                var stale = false
                guard let url = try? URL(resolvingBookmarkData: data, options: [], relativeTo: nil, bookmarkDataIsStale: &stale) else { return false }
                let scoped = url.startAccessingSecurityScopedResource()
                defer { if scoped { url.stopAccessingSecurityScopedResource() } }
                var isDir: ObjCBool = false
                return FileManager.default.fileExists(atPath: url.path, isDirectory: &isDir) && isDir.boolValue
            }.value
        }
        if keptDriveConnected != connected { keptDriveConnected = connected }
    }

    /// While a kept folder's bar or the Local Folders list is on screen: looks every few seconds for the drive
    /// (iOS says nothing when one is plugged in or pulled), so the Sync Now button appears when it can be used
    /// and goes when it can't. A look is a bookmark resolved and one `stat`, off the main actor; nothing is read.
    func watchKeptDrive() async {
        while !Task.isCancelled {
            try? await Task.sleep(nanoseconds: 4_000_000_000)
            guard !Task.isCancelled else { return }
            if localSyncRunning == nil { await refreshKeptDriveConnected() }
        }
    }

    /// Works out where these kept folders stand — what each takes on this iPhone (measured), and what Sync Now
    /// would do: with the drive open, by comparing the two sides (nothing is changed); without it, from the
    /// iPhone's copy alone (what's waiting to go). Each row fills in as its answer comes, and keeps what it said
    /// until the new answer is in.
    ///
    /// One folder at a time, whoever asks: the requests queue behind one another (`localStandingWork`), so two
    /// screens asking at once — or a change arriving mid-way — never set two readings of the drive going.
    func refreshLocalStanding(_ pairs: [LocalSync.Pair]) async {
        await refreshKeptDriveConnected()
        let before = localStandingWork
        let work = Task { [weak self] in
            await before?.value
            await self?.workOutStanding(pairs)
        }
        localStandingWork = work
        await work.value
    }

    private func workOutStanding(_ pairs: [LocalSync.Pair]) async {
        for pair in pairs {
            let driveRoot: URL? = (!isLocalRoot && !waitingForDrive) ? rootURL : nil
            // What an answer is good for: this asking, with this drive open (or none).
            let stamp = "\(localStandingAsked)|\(driveRoot?.path ?? "")"
            guard localStandingStamp[pair.id] != stamp, localSyncRunning != pair.id,
                  localPairs.contains(where: { $0.id == pair.id }) else { continue }
            let folder = pair.driveName == driveRoot?.lastPathComponent
                ? driveRoot?.appendingPathComponent(pair.relative, isDirectory: true) : nil
            let found = await Task.detached(priority: .utility) { LocalSync.standing(of: pair, driveFolder: folder) }.value
            guard localSyncRunning != pair.id, localPairs.contains(where: { $0.id == pair.id }) else { continue }
            if localStanding[pair.id] != found { localStanding[pair.id] = found }
            localStandingStamp[pair.id] = stamp     // (an asking that came meanwhile finds this out of date, and looks again)
        }
    }

    // MARK: The Sync Now button

    /// **Sync Now**: the folders in `pairs` brought into step with the drive, both ways, one after another. It
    /// runs because the button was pressed and for no other reason.
    ///
    /// One at a time (`localSyncBusy`, from the press until the last folder is done and every review answered).
    /// From the iPhone's own copies the drive is reopened first (it must be plugged in) — and the iPhone's copies
    /// are shown again, where they were, when everything is done. A folder whose sync removes nothing is done
    /// straight away, with no question. One that would take anything off the drive or off this iPhone waits for
    /// its review — every item listed with its reason — and the next folder follows when that is answered
    /// (`localSyncAnswered`).
    func syncLocalNow(_ pairs: [LocalSync.Pair]) {
        releaseLocalSyncIfIdle()
        guard !localSyncBusy else {
            if localSyncPending != nil { localSyncNudge &+= 1 }     // a review is waiting to be shown: have it shown
            showToast("A sync is already under way.")
            return
        }
        guard !pairs.isEmpty else { return }
        localSyncBusy = true
        Task {
            let cameFromLocal = isLocalRoot
            if cameFromLocal {
                let wasAt = path
                guard reopenDrive() else {
                    localSyncBusy = false
                    return
                }
                // The local root's screens — and any sheet over them — go with it; the review is the drive's screen's.
                localFoldersSheetOpen = false
                localSyncReturnPath = wasAt
                for _ in 0..<40 where rootURL == nil || isLocalRoot || waitingForDrive {
                    try? await Task.sleep(nanoseconds: 250_000_000)
                }
            }
            guard let root = rootURL, !isLocalRoot, !waitingForDrive else {
                postNotice("Sync Now", "The drive isn't connected. Plug it in, then press Sync Now again.")
                if cameFromLocal { returnToLocalFolders() }
                localSyncBusy = false
                return
            }
            let driveName = root.lastPathComponent
            let mine = pairs.filter { $0.driveName == driveName }
            guard !mine.isEmpty else {
                postNotice("Sync Now", "None of these folders is kept from “\(driveName)”. Open that drive, then press Sync Now again.")
                if cameFromLocal { returnToLocalFolders() }
                localSyncBusy = false
                return
            }
            localSyncReturnsToLocal = cameFromLocal
            localSyncQueue = mine
            await advanceLocalSyncQueue()
        }
    }

    /// **Sync to Local Folder**, for a folder of the drive that isn't kept here yet: compared, then put to the
    /// person — what it will take on this iPhone — and copied when they agree. (A folder already kept goes
    /// through `syncLocalNow`.)
    func startLocalSync(of folder: URL, mode: LocalSync.Mode) {
        releaseLocalSyncIfIdle()
        guard !localSyncBusy else {
            if localSyncPending != nil { localSyncNudge &+= 1 }
            showToast("A sync is already under way.")
            return
        }
        localSyncBusy = true
        Task {
            localSyncComparing = true
            let compared = await prepareLocalSync(of: folder, mode: mode)
            localSyncComparing = false
            guard let plan = compared else {
                localSyncBusy = false
                return
            }
            if plan.needsReview || (plan.isNew && plan.hasFileChanges) {
                localSyncPending = plan                 // asked by the screen in front; answered → `localSyncAnswered`
            } else {
                await performLocalSync(plan, removing: [], removingHere: [])
                localSyncBusy = false
            }
        }
    }

    /// The next folder waiting for Sync Now: compared, and either done at once (nothing would be removed) or
    /// put up for its review (`localSyncPending`), in which case the queue waits for `localSyncAnswered`.
    func advanceLocalSyncQueue() async {
        while !localSyncQueue.isEmpty {
            guard let root = rootURL, !isLocalRoot, !waitingForDrive else {
                localSyncQueue.removeAll()
                break
            }
            let pair = localSyncQueue.removeFirst()
            let folder = root.appendingPathComponent(pair.relative, isDirectory: true)
            localSyncComparing = true
            let compared = await prepareLocalSync(of: folder, mode: .both)
            localSyncComparing = false
            guard let plan = compared else { continue }
            if plan.needsReview {
                localSyncPending = plan             // shown by the screen in front; the queue waits (still busy)
                return
            }
            await performLocalSync(plan, removing: [], removingHere: [])
        }
        if localSyncReturnsToLocal { returnToLocalFolders() }
        localSyncBusy = false
    }

    /// A waiting plan was answered (its sync done, or cancelled): on to the next folder, or the end.
    func localSyncAnswered() {
        guard localSyncPending == nil, localSyncRunning == nil, !localSyncComparing else { return }
        Task { await advanceLocalSyncQueue() }
    }

    /// "Busy" with nothing behind it — nothing comparing, running, queued, waiting to be asked or being asked
    /// (a question that went away unanswered with its screen): let go, so the Sync Now buttons aren't held back
    /// until the app is next opened afresh. Looked at when the app comes forward and when Sync Now is asked for.
    func releaseLocalSyncIfIdle() {
        guard localSyncBusy, !localSyncComparing, localSyncRunning == nil, localSyncPending == nil,
              localSyncQueue.isEmpty, localSyncAsking == nil else { return }
        localSyncBusy = false
    }

    /// Back to the iPhone's copies after a Sync Now pressed among them — to the folder it was pressed in, as far
    /// as that still exists.
    private func returnToLocalFolders() {
        localSyncReturnsToLocal = false
        let back = localSyncReturnPath
        localSyncReturnPath = []
        openLocalFolders()
        let fm = FileManager.default
        let still = Array(back.prefix { fm.fileExists(atPath: $0.path) })   // (this iPhone's own storage: a few quick looks)
        if !still.isEmpty { path = still }
    }

    /// Takes a folder off the iPhone: the local copy, the app's notes about the local copy, and the pair's
    /// record. Nothing on the drive is touched — and what was changed locally and never retrieved is lost,
    /// which is why the screen asks first.
    func removeLocalCopy(_ pair: LocalSync.Pair) async {
        await desync([pair])
    }

    /// De-sync: the iPhone's copies of these kept folders deleted, and the folders no longer kept here. **The drive
    /// is never touched.** What changed here and hadn't reached the drive goes with the copy — `DesyncSheet` says so
    /// (`LocalSync.unsent`) and offers Sync First before anyone gets here. Their notes on the iPhone (tags,
    /// Favorites, captions under the local paths) are forgotten; the drive's own are untouched. Browsing one of these
    /// copies at the time steps back out of it.
    func desync(_ pairs: [LocalSync.Pair]) async {
        guard !pairs.isEmpty else { return }
        guard !localSyncBusy else {             // (a copy deleted under a sync would be written back half-made)
            showToast("A sync is under way — de-sync when it has finished.")
            return
        }
        let gone = pairs
        await Task.detached(priority: .userInitiated) {
            for pair in gone { LocalSync.remove(pair, withFiles: true) }
        }.value
        var bytes: Int64 = 0
        for pair in pairs {
            let base = pair.localFolder.path, prefix = base + "/"
            forgetMetadata { $0 == base || $0.hasPrefix(prefix) }
            path.removeAll { $0.path == base || $0.path.hasPrefix(prefix) }
            bytes += localStanding[pair.id]?.bytes ?? pair.bytes
            localStanding[pair.id] = nil
            localStandingStamp[pair.id] = nil
        }
        refreshLocalPairs()
        if isLocalRoot { contentDidChange() }
        let what = pairs.count == 1 ? "“\(pairs[0].name)” is" : "\(pairs.count) folders are"
        showToast("\(what) no longer kept on this iPhone (\(bytes.sizeString) freed). The drive's copy is untouched.")
    }

    /// The kept folder a folder is — from the drive (its drive path) or from the local copies (its local path).
    func keptPair(for folder: URL) -> LocalSync.Pair? {
        if isLocalRoot {
            let path = folder.standardizedFileURL.path
            return localPairs.first { $0.localFolder.standardizedFileURL.path == path }
        }
        return localPair(forDriveFolder: folder)
    }

    // MARK: Metadata

    /// The app's notes for both sides of a pair, brought into step: what changed locally since the last
    /// agreement goes onto the drive's; with `both`, what changed on the drive goes onto the local side's
    /// (the local word winning where both changed). See `LocalSync.merged`.
    private func syncLocalMetadata(pair: LocalSync.Pair, isNew: Bool, local: URL, drive: URL, both: Bool) {
        let empty = MetadataSnapshot(createdAt: 0, rootName: "")
        let here = makeMetadataSnapshot(root: local), there = makeMetadataSnapshot(root: drive)
        let hereWas = (isNew ? nil : LocalSync.baseSnapshot(of: pair.id, side: "local")) ?? empty
        let thereWas = (isNew ? nil : LocalSync.baseSnapshot(of: pair.id, side: "drive")) ?? empty

        func tree(_ snapshot: MetadataSnapshot) -> [String: Any] {
            guard let data = try? JSONEncoder().encode(snapshot),
                  let object = try? JSONSerialization.jsonObject(with: data) else { return [:] }
            return (object as? [String: Any]) ?? [:]
        }
        func merge(base: MetadataSnapshot, mine: MetadataSnapshot, theirs: MetadataSnapshot) -> MetadataSnapshot {
            var b = tree(base), m = tree(mine)
            let t = tree(theirs)
            for key in LocalSync.unmergedKeys {
                m[key] = t[key]
                b[key] = t[key]
            }
            guard let out = LocalSync.merged(base: b, mine: m, theirs: t) as? [String: Any],
                  let data = try? JSONSerialization.data(withJSONObject: out),
                  let snapshot = try? JSONDecoder().decode(MetadataSnapshot.self, from: data) else { return theirs }
            return snapshot
        }

        let forDrive = merge(base: hereWas, mine: here, theirs: there)
        replaceMetadata(under: drive, with: forDrive, was: there)
        if both {
            let viaDrive = merge(base: thereWas, mine: there, theirs: here)         // the drive's changes onto this side…
            let forLocal = merge(base: hereWas, mine: here, theirs: viaDrive)       // …and this side's own kept on top
            replaceMetadata(under: local, with: forLocal, was: here)
        }
        syncChosenPictures(local: local, drive: drive, both: both)
        FaceStore.shared.duplicatePrefix(from: local.path, to: drive.path)
        if both { FaceStore.shared.duplicatePrefix(from: drive.path, to: local.path) }
        persistAllMetadataNow()                 // (also tells the drive's shared tag file to follow)

        LocalSync.saveBaseSnapshot(makeMetadataSnapshot(root: local), of: pair.id, side: "local")
        if both {
            LocalSync.saveBaseSnapshot(makeMetadataSnapshot(root: drive), of: pair.id, side: "drive")
        } else {
            // The drive's side as it was, with what was just taken from here — so those changes aren't seen
            // again as the drive's own on the next Sync.
            LocalSync.saveBaseSnapshot(merge(base: hereWas, mine: here, theirs: thereWas), of: pair.id, side: "drive")
        }
    }

    /// Puts `snapshot` in place of everything the path-keyed stores hold under `root` (the image tables and
    /// Access Kardashian aside — see `LocalSync.unmergedKeys`). Where a store has a stamp beside it that the
    /// drive's shared files are merged by (birthdays, highlights, Reviews folders), what changed is stamped
    /// now, so the change wins there too. `was` is what stood under `root` before.
    private func replaceMetadata(under root: URL, with s: MetadataSnapshot, was: MetadataSnapshot) {
        let base = root.path, prefix = base + "/"
        func under(_ p: String) -> Bool { p == base || p.hasPrefix(prefix) }
        func full(_ r: String) -> String { r.isEmpty ? base : base + "/" + r }
        func putSet(_ set: inout Set<String>, _ rels: [String]) {
            set = set.filter { !under($0) }.union(rels.map(full))
        }
        func putDict<V>(_ dict: inout [String: V], _ rels: [String: V], value: (V) -> V = { $0 }) {
            dict = dict.filter { !under($0.key) }
            for (r, v) in rels { dict[full(r)] = value(v) }
        }
        let now = Date().timeIntervalSince1970
        for key in Set(was.folderBirthdays.keys).union(s.folderBirthdays.keys) where was.folderBirthdays[key] != s.folderBirthdays[key] {
            birthdayStamps[full(key)] = now
        }
        let highlightsWere = Set(was.albumHighlights), highlightsAre = Set(s.albumHighlights)
        for key in highlightsAre.subtracting(highlightsWere) { albumHighlightStamps[full(key)] = now }
        for key in highlightsWere.subtracting(highlightsAre) { albumHighlightStamps[full(key)] = -now }
        let reviewsWere = Set(was.reviewsFolders), reviewsAre = Set(s.reviewsFolders)
        for key in reviewsAre.subtracting(reviewsWere) { reviewsStamps[full(key)] = now }
        for key in reviewsWere.subtracting(reviewsAre) { reviewsStamps[full(key)] = -now }

        putSet(&favorites, s.favorites)
        putSet(&aiLabels, s.aiLabels)
        for name in Set(customLabels.keys).union(s.customLabels.keys) {
            var set = customLabels[name] ?? []
            putSet(&set, s.customLabels[name] ?? [])
            customLabels[name] = set
        }
        putDict(&captions, s.captions)
        putDict(&tags, s.tags ?? [:])
        putDict(&photoOrigins, s.photoOrigins)
        putDict(&folderBirthdays, s.folderBirthdays)
        putSet(&hiddenFolders, s.hiddenFolders)
        putSet(&hiddenFiles, s.hiddenFiles)
        putSet(&framesFolders, s.framesFolders)
        putSet(&kardashianFolders, s.kardashianFolders)
        putSet(&instagramHighlights, s.instagramHighlights)
        putSet(&albumHighlights, s.albumHighlights)
        putSet(&reviewsFolders, s.reviewsFolders)
        putDict(&bubbleOrders, s.bubbleOrders, value: { $0.map(full) })
        putDict(&igPostedBy, s.igPostedBy)
        putDict(&igLastHandle, s.igLastHandle)
        putDict(&storyLinks, s.storyLinks, value: full)
        putDict(&instagramFolders, s.instagramFolders)
        putDict(&facebookFolders, s.facebookFolders)
        putDict(&tiktokFolders, s.tiktokFolders)
        putDict(&tiktokLikes, s.tiktokLikes)
        putDict(&lastTikTokHandleByFolder, s.lastTikTokHandleByFolder)
        putDict(&vscoFolders, s.vscoFolders)
        putDict(&lastVSCOUsernameByFolder, s.lastVSCOUsernameByFolder)
        putDict(&ofFolders, s.ofFolders)
        putDict(&lastOFUsernameByFolder, s.lastOFUsernameByFolder)
        putDict(&lastFacebookURLByFolder, s.lastFacebookURLByFolder)
        putSet(&aiGeneratedPaths, s.aiGeneratedPaths)
        putDict(&aiGenerations, s.aiGenerations)
        putSet(&editedInAppPaths, s.editedInAppPaths)
        putDict(&cleanupReviewed, s.cleanupReviewed, value: { $0.map(full) })
        notDuplicatePairs = notDuplicatePairs.filter { key in
            guard let (a, b) = Library.notDuplicatePairPaths(key) else { return true }
            return !(under(a) && under(b))
        }
        for pair in s.notDuplicatePairs where pair.count == 2 {
            notDuplicatePairs.insert(Library.notDuplicatePairKey(full(pair[0]), full(pair[1])))
        }
        var folks = people
        for name in Set(folks.keys).union(s.people.keys) {
            var set = (folks[name] ?? []).filter { !under(Library.pathOfFaceID($0)) }
            for id in s.people[name] ?? [] {
                let r = Library.pathOfFaceID(id)
                set.insert(full(r) + id.dropFirst(r.count))
            }
            folks[name] = set
        }
        people = folks.filter { !$0.value.isEmpty }
    }

    /// Chosen pictures — a folder's cover, an item's own thumbnail — and "Videos at the Top" go by their
    /// stamps, as they do between the iPhone and the Mac: the side whose choice is later gives it to the
    /// other (each side keeps its own copy of the picture file). With `both`, a cover the local side simply
    /// lacks is filled in from the drive's, chosen or not.
    private func syncChosenPictures(local: URL, drive: URL, both: Bool) {
        let fm = FileManager.default
        let lp = local.path, dp = drive.path
        func rel(_ p: String) -> String? {
            for base in [lp, dp] {
                if p == base { return "" }
                if p.hasPrefix(base + "/") { return String(p.dropFirst(base.count + 1)) }
            }
            return nil
        }
        func key(_ r: String, _ base: String) -> String { r.isEmpty ? base : base + "/" + r }
        func copied(_ name: String, in dir: URL) -> String? {
            let ext = (name as NSString).pathExtension
            let fresh = UUID().uuidString + "." + (ext.isEmpty ? "jpg" : ext)
            let made = (try? fm.copyItem(at: dir.appendingPathComponent(name), to: dir.appendingPathComponent(fresh))) != nil
            return made ? fresh : nil
        }
        func drop(_ name: String?, from table: [String: String], in dir: URL) {
            guard let name, !table.values.contains(name) else { return }
            try? fm.removeItem(at: dir.appendingPathComponent(name))
        }

        // Folder covers.
        let covers = coverImagesDirectory
        var coverRels = Set<String>()
        for path in folderCovers.keys { if let r = rel(path) { coverRels.insert(r) } }
        for r in coverRels {
            let lk = key(r, lp), dk = key(r, dp)
            let ls = coverStamps[lk] ?? 0, ds = coverStamps[dk] ?? 0
            if ls > 0, ls > ds, let name = folderCovers[lk], let fresh = copied(name, in: covers) {
                let old = folderCovers[dk]
                folderCovers[dk] = fresh
                coverStamps[dk] = ls
                drop(old, from: folderCovers, in: covers)
            } else if both, let name = folderCovers[dk], (ds > ls || folderCovers[lk] == nil), let fresh = copied(name, in: covers) {
                let old = folderCovers[lk]
                folderCovers[lk] = fresh
                coverStamps[lk] = ds > 0 ? ds : nil
                drop(old, from: folderCovers, in: covers)
            }
        }
        FilePrefs.shared.set(folderCovers, forKey: "photoBrowser.folderCovers")
        FilePrefs.shared.set(coverStamps, forKey: FolderCovers.stampsKey)

        // Items' own thumbnails (a negative stamp is "taken off then").
        let thumbs = itemThumbnailImagesDirectory
        var itemRels = Set<String>()
        for path in itemThumbnails.keys { if let r = rel(path) { itemRels.insert(r) } }
        for path in itemCoverStamps.keys { if let r = rel(path) { itemRels.insert(r) } }
        func give(_ r: String, from: String, to: String, stamp: Double) {
            let fk = key(r, from), tk = key(r, to)
            let old = itemThumbnails[tk]
            if stamp < 0 || itemThumbnails[fk] == nil {
                itemThumbnails[tk] = nil
            } else if let name = itemThumbnails[fk], let fresh = copied(name, in: thumbs) {
                itemThumbnails[tk] = fresh
            } else {
                return
            }
            if stamp != 0 { itemCoverStamps[tk] = stamp }
            drop(old, from: itemThumbnails, in: thumbs)
        }
        for r in itemRels {
            let ls = itemCoverStamps[key(r, lp)] ?? 0, ds = itemCoverStamps[key(r, dp)] ?? 0
            if ls.magnitude > ds.magnitude {
                give(r, from: lp, to: dp, stamp: ls)
            } else if both, ds.magnitude > ls.magnitude {
                give(r, from: dp, to: lp, stamp: ds)
            } else if both, itemThumbnails[key(r, lp)] == nil, itemThumbnails[key(r, dp)] != nil {
                give(r, from: dp, to: lp, stamp: 0)             // set before stamps existed: filled in
            }
        }
        FilePrefs.shared.set(itemThumbnails, forKey: "photoBrowser.itemThumbnails")
        FilePrefs.shared.set(itemCoverStamps, forKey: ItemCovers.stampsKey)

        // "Videos at the Top" (the stamp is the choice: positive on, negative off).
        var folderRels = Set<String>()
        for path in videosFirst.keys { if let r = rel(path) { folderRels.insert(r) } }
        for r in folderRels {
            let lk = key(r, lp), dk = key(r, dp)
            let ls = videosFirst[lk] ?? 0, ds = videosFirst[dk] ?? 0
            if ls.magnitude > ds.magnitude {
                videosFirst[dk] = ls
            } else if both, ds.magnitude > ls.magnitude {
                videosFirst[lk] = ds
            }
        }
        FilePrefs.shared.set(videosFirst, forKey: FolderOptions.prefsKey)
    }
}
