import Foundation
import UIKit

/// **Sync to Local Folder / Retrieve from Local Folder** — a folder of the drive kept on the iPhone itself, so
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
/// **Retrieve** (local → drive) applies only what changed locally: new folders and files are copied to the
/// drive; a photo edited locally replaces the drive's (whose old version goes to the drive's Recently Deleted
/// first); a file deleted locally goes to the drive's Recently Deleted — never straight to nothing; a file
/// changed on *both* sides is kept twice (this side's as "name (local copy)"). Then the metadata: what changed
/// locally since the last agreement is laid over the drive's (`merged`, a three-way merge of the snapshots as
/// JSON — the local word wins where both changed), and the drive's own records the app keeps no copy of
/// (`refusals.json` — Not Her — and `folder-info.json`) are merged the same way. The app's ordinary sync with
/// the drive (`syncDriveTags`) then writes tags, labels, covers, birthdays and folder options into the files
/// Photo Browser for Mac reads — which is how a favorite or a "not her" decided on the phone, offline, reaches
/// the Mac. A "not her" also reaches the *other copies* of that picture on the drive, as it would have had it
/// been decided there (`newRefusals`, `adding`): her tag comes off each one that carries it, and a copy sitting
/// in another of her folders is listed for removal with the rest.
///
/// **Sync** does a Retrieve first — so nothing done locally is ever overwritten — and then makes the local copy
/// match the drive: new and changed files come over, files deleted on the drive are removed locally, the
/// drive's metadata changes are laid over the local side's.
///
/// **Thumbnails** need no copying: a thumbnail is cached under parent folder + file name + modification time +
/// size (`URL.thumbCacheID`), all of which a copy keeps — so the local copy shows the drive's cached
/// thumbnails, and the other way round. (`Thumbnailer.duplicateThumbnails` covers the copies whose time
/// drifted.) Capture dates and media specs are duplicated for the same reason.
///
/// **Nothing is removed from the drive without being shown and agreed to.** A run that would take anything
/// off the drive — a file deleted here, a folder, the older version of a file edited here — first shows
/// `LocalSyncReview`: every such item, one row each, with the reason (`explain`: deleted here on a date, marked
/// "Not Her", moved or renamed to another name, edited here…), each with a tick. Only the ticked ones go, and
/// only to Recently Deleted; `performLocalSync(_:removing:)` removes nothing that isn't in the set it is
/// handed, so there is no way to it that skips the sheet. What is left unticked stays on the drive and is
/// asked about again next time.
///
/// **What is deliberately careful.** A side that can't be read in full stops the run before anything is
/// changed (a half-listed folder would look like deletions). A pair whose local copy has vanished is treated
/// as new, not as "everything was deleted". Nothing is ever replaced or removed on the drive except through
/// Recently Deleted. An operation that fails keeps its place in the old manifest, so the next run tries again
/// rather than misreading the leftover.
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
    /// Whether pairs keep in step by themselves. A new key (Dec 10): syncing is now the person's to start — the Sync
    /// button — so everyone begins with it off, whatever the old switch said.
    static let autoKey = "photoBrowser.localAutoSyncChosen"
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
        return (try? data.write(to: dir.appendingPathComponent("manifest.json"), options: .atomic)) != nil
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
    static func scan(_ folder: URL) throws -> [String: Stat] {
        let fm = FileManager.default
        var isDir: ObjCBool = false
        guard fm.fileExists(atPath: folder.path, isDirectory: &isDir), isDir.boolValue else {
            throw Failure(message: "“\(folder.lastPathComponent)” can't be opened.")
        }
        var out: [String: Stat] = [:]
        var unread: String?
        let keys: [URLResourceKey] = [.isDirectoryKey, .fileSizeKey, .contentModificationDateKey]
        guard let walker = fm.enumerator(at: folder, includingPropertiesForKeys: keys, options: [],
                                         errorHandler: { url, _ in
                                             unread = url.lastPathComponent
                                             return false
                                         }) else {
            throw Failure(message: "“\(folder.lastPathComponent)” can't be read.")
        }
        let base = folder.path
        for case let url as URL in walker {
            if skips(url.lastPathComponent) {
                walker.skipDescendants()
                continue
            }
            let path = url.path
            guard path.hasPrefix(base + "/") else { continue }
            let rel = String(path.dropFirst(base.count + 1))
            guard let values = try? url.resourceValues(forKeys: Set(keys)) else {
                throw Failure(message: "“\(url.lastPathComponent)” can't be read.")
            }
            let folderItem = values.isDirectory ?? false
            out[rel] = Stat(size: folderItem ? 0 : Int64(values.fileSize ?? 0),
                            modified: folderItem ? 0 : (values.contentModificationDate?.timeIntervalSince1970 ?? 0),
                            folder: folderItem)
        }
        if let unread { throw Failure(message: "“\(unread)” in “\(folder.lastPathComponent)” can't be read.") }
        return out
    }

    /// The same file: same kind, and for a file the same size and time (to within what exFAT keeps: 2 s).
    static func same(_ a: Stat, _ b: Stat) -> Bool {
        if a.folder != b.folder { return false }
        return a.folder || (a.size == b.size && abs(a.modified - b.modified) < 2.5)
    }

    // MARK: The plan

    enum Mode: String, Sendable {
        case both           // Sync to Local Folder: retrieve, then make this side match the drive
        case retrieve       // Retrieve from Local Folder: only what changed here, onto the drive
    }

    struct Rename: Sendable, Hashable {
        let from: String
        let to: String
    }

    /// One thing a run would take off the drive (into its Recently Deleted), and **why** — what the review
    /// sheet lists, one row each, before anything is removed. Nothing leaves the drive that isn't one of
    /// these, shown and agreed to (`performLocalSync(_:removing:)`).
    struct Removal: Sendable, Identifiable, Hashable {
        let rel: String                 // its path inside the synced folder
        let folder: Bool
        let replaced: Bool              // an older version making way for the one edited here (not a deletion)
        let size: Int64
        let reason: String              // in the person's words
        let contents: [String]          // a folder's files, each by its path inside the synced folder
        /// Set for a file **outside** the synced folder (a copy of a photo marked "not her", sitting in another
        /// of her folders): where it is on the drive. `rel` is then "/" + its path under the drive.
        var outside: String? = nil
        var id: String { rel }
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

        // Onto the drive
        var driveFolders: [String] = []         // new folders
        var driveCopies: [String] = []          // new files
        var driveReplaces: [String] = []        // edited here: the drive's goes to Recently Deleted, this one takes its place
        var driveTrash: [String] = []           // deleted here (files, and whole folders)
        var conflicts: [Rename] = []            // changed on both sides: this side's is kept under a second name
        var driveMoves: [Rename] = []           // moved or renamed here: moved the same way on the drive (nothing leaves it)
        var recordJoins: [String] = []          // a downloader's record both sides wrote to: made one (`joinedRecord`)

        // Onto this side (mode `.both`)
        var localFolders: [String] = []
        var localCopies: [String] = []
        var localReplaces: [String] = []
        var localDeletes: [String] = []         // gone from the drive (files, and whole folders): to this iPhone's Recently Deleted
        var localDeletesEdited: [String] = []   // …of those, ones edited here since the last sync (the drive's deletion wins)
        var localMoves: [Rename] = []           // moved or renamed on the drive: moved the same way here

        var bytesToDrive: Int64 = 0
        var bytesToLocal: Int64 = 0
        var mismatched: [String] = []           // a file on one side, a folder on the other: left alone
        /// Everything `driveTrash` and `driveReplaces` would take off the drive, each with its reason (`explain`)
        /// — and the copies of "not her" photos in her other folders (`adding(_:to:driveRoot:)`).
        var removals: [Removal] = []
        /// Copies, elsewhere on the drive, of photos marked "not her" locally: her tag comes off these.
        var refusedCopies: [RefusedCopy] = []

        var changesDrive: Bool {
            !(driveFolders.isEmpty && driveCopies.isEmpty && driveReplaces.isEmpty && driveTrash.isEmpty && conflicts.isEmpty
              && recordJoins.isEmpty && removals.isEmpty && driveMoves.isEmpty)
        }
        var changesLocal: Bool {
            !(localFolders.isEmpty && localCopies.isEmpty && localReplaces.isEmpty && localDeletes.isEmpty && localMoves.isEmpty)
        }
        var hasFileChanges: Bool { changesDrive || changesLocal }

        /// What it will do, in the person's words — the text of the confirmation.
        var summary: String { describe(removals: true) }

        /// The same, with or without what would leave the drive — the review sheet lists those itself, one by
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
            let incoming = localCopies.count + localReplaces.count
            if incoming > 0 { local.append("copy \(count(incoming, "file", "files")) (\(bytesToLocal.sizeString)) to this iPhone") }
            if !localMoves.isEmpty { local.append("move \(count(localMoves.count, "item", "items")) as \(localMoves.count == 1 ? "it was" : "they were") moved on the drive") }
            if !localDeletes.isEmpty {
                var line = "remove \(count(localDeletes.count, "item", "items")) the drive no longer has (to this iPhone's Recently Deleted)"
                if !localDeletesEdited.isEmpty {
                    line += " — \(localDeletesEdited.count) of them edited here since the last sync"
                }
                local.append(line)
            }
            var lines: [String] = []
            if !drive.isEmpty { lines.append("On the drive: " + drive.joined(separator: "; ") + ".") }
            if !local.isEmpty { lines.append("On this iPhone: " + local.joined(separator: "; ") + ".") }
            lines.append("Tags, Favorites, captions and the other notes follow the same way.")
            return lines.joined(separator: "\n\n")
        }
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
    /// which side changed. See the type's notes for the rules.
    static func plan(pair: Pair, isNew: Bool, mode: Mode, localFolder: URL, driveFolder: URL,
                     base: [String: Stat], local: [String: Stat], drive: [String: Stat]) -> Plan {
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
        /// Nothing under `dir` on `side` is new since the last agreement (edits don't count: the drive's
        /// deletion wins over an edit made here — the old copy goes to this iPhone's Recently Deleted).
        func nothingNew(under dir: String, on side: [String: Stat]) -> Bool {
            let prefix = dir + "/"
            return !side.keys.contains { $0.hasPrefix(prefix) && base[$0] == nil }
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
            } else if both, drive[rel] == nil, let here = local[rel], here.folder, nothingNew(under: rel, on: local) {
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
                } else if both {
                    // Gone from the drive (deleted, or moved out of the folder): it goes here too — even when it
                    // was edited here since. The drive decides; the copy here goes to this iPhone's Recently Deleted.
                    p.localDeletes.append(rel)
                    if let was, !same(here, was) { p.localDeletesEdited.append(rel) }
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
                    p.localCopies.append(rel); p.bytesToLocal += there.size         // changed on the drive after deleted here
                }
            }
        }
        matchMoves(&p, base: base, goneHere: goneHere, goneThere: goneThere, both: both)
        if both { removeEmptied(&p, base: base, goneThere: goneThere) }
        let removing = Set(p.localDeletes)
        p.localDeletesEdited.removeAll { !removing.contains($0) }          // (one found to be a move isn't removed)
        return p
    }

    /// Folders the drive no longer has that would be left empty here once this run's removals and moves are
    /// done — or already are: removed too (deepest first, after their files), so the local copy keeps no
    /// husk of a folder that went from the drive. A folder that still holds something new here stays.
    static func removeEmptied(_ p: inout Plan, base: [String: Stat], goneThere: [String]) {
        func inside(_ rel: String, _ dirs: [String]) -> Bool { dirs.contains { rel == $0 || rel.hasPrefix($0 + "/") } }
        var leaving = Set(p.localDeletes).union(p.localMoves.map(\.from))
        let candidates = p.local.filter { rel, stat in
            stat.folder && base[rel]?.folder == true && p.drive[rel] == nil && !inside(rel, goneThere) && !leaving.contains(rel)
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

    /// A downloader's hidden record (`.instagram.json`, `.simpcity.json`, `.threads.json`…).
    static func isRecord(_ rel: String) -> Bool {
        let name = (rel as NSString).lastPathComponent
        return name.hasPrefix(".") && name.lowercased().hasSuffix(".json")
    }

    /// Makes one record of the two sides' copies and writes it to both. Returns what now stands on each side,
    /// or nil when it couldn't be written to both.
    static func joinRecord(_ rel: String, localFolder: URL, driveFolder: URL) -> (local: Stat, drive: Stat)? {
        let here = localFolder.appendingPathComponent(rel), there = driveFolder.appendingPathComponent(rel)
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
    /// name first, `DriveWriter.copyItem`), never over a file that's there, with its dates. `replacing` first
    /// takes away what stands at the destination (only used for this side, where the old version is one the
    /// drive still has). Stops between files when `signal` says so.
    static func copy(_ rels: [String], from source: URL, to destination: URL, sizes: [String: Stat],
                     replacing: Bool, total: Int64, startingAt: Int64, signal: Signal,
                     progress: @Sendable (Double, String) -> Void) -> Moved {
        let fm = FileManager.default
        var out = Moved()
        var bytes = startingAt
        var lastReport = Date.distantPast
        for rel in rels {
            if signal.stopped { out.stopped = true; break }
            let from = source.appendingPathComponent(rel), to = destination.appendingPathComponent(rel)
            do {
                try DriveWriter.createDirectory(at: to.deletingLastPathComponent())
                if replacing, fm.fileExists(atPath: to.path) { try fm.removeItem(at: to) }
                try DriveWriter.copyItem(at: from, to: to)
                // A copy keeps the modification date; make sure of it (the thumbnail and the next comparison
                // both go by it) and of the creation date.
                let attrs = try fm.attributesOfItem(atPath: from.path)
                let wanted = attrs[.modificationDate] as? Date
                let got = (try? fm.attributesOfItem(atPath: to.path))?[.modificationDate] as? Date
                if let wanted, got == nil || abs((got ?? wanted).timeIntervalSince(wanted)) > 1 {
                    var put: [FileAttributeKey: Any] = [.modificationDate: wanted]
                    if let created = attrs[.creationDate] as? Date { put[.creationDate] = created }
                    try? fm.setAttributes(put, ofItemAtPath: to.path)
                }
                let values = try to.resourceValues(forKeys: [.fileSizeKey, .contentModificationDateKey])
                out.done[rel] = Stat(size: Int64(values.fileSize ?? 0),
                                     modified: values.contentModificationDate?.timeIntervalSince1970 ?? 0, folder: false)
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

    /// Moves files within one side (`root`): each one's folder made first if it's new, never onto something
    /// already there. Returns the moves done.
    static func move(_ moves: [Rename], in root: URL) -> Set<Rename> {
        var done = Set<Rename>()
        let fm = FileManager.default
        for m in moves {
            let from = root.appendingPathComponent(m.from), to = root.appendingPathComponent(m.to)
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

    /// Moves what the drive no longer has out of the local copy into its Recently Deleted (`trash`): restorable
    /// for 30 days like anything deleted, never erased on the spot. Folders after their files; a folder whose
    /// files already went is moved as it stands. Returns each moved path → where it went (`Trashed`).
    static func toRecentlyDeleted(_ rels: [String], in folder: URL) -> [String: Trashed] {
        let fm = FileManager.default
        try? fm.createDirectory(at: trash, withIntermediateDirectories: true)
        var out: [String: Trashed] = [:]
        let now = Date().timeIntervalSince1970
        for rel in rels {
            let url = folder.appendingPathComponent(rel)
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

    /// Makes folders (empty ones — a folder a file goes into is made as the file is copied). Returns those made.
    static func makeFolders(_ rels: [String], under root: URL) -> [String] {
        var made: [String] = []
        for rel in rels.sorted() {
            if (try? DriveWriter.createDirectory(at: root.appendingPathComponent(rel, isDirectory: true))) != nil {
                made.append(rel)
            }
        }
        return made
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
        let title = mode == .both ? "Sync to Local Folder" : "Retrieve from Local Folder"
        // (a run that started by itself says nothing when it can't go ahead: it will try again)
        func say(_ message: String) { if !quiet { say(message) } }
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
        var trashedHere: [String: Double] = [:]
        let localPrefix = localFolder.path + "/"
        for item in trash where item.originalPath.hasPrefix(localPrefix) {
            trashedHere[String(item.originalPath.dropFirst(localPrefix.count))] = item.deletedAt
        }
        let deletedHere = trashedHere
        let localRoot = LocalSync.root
        let activity = beginActivity("Comparing “\(folder.lastPathComponent)”", indeterminate: true)
        let outcome = await Task.detached(priority: .userInitiated) { () -> Result<LocalSync.Plan, LocalSync.Failure> in
            do {
                let drive = try LocalSync.scan(folder)
                var local: [String: LocalSync.Stat] = [:]
                if FileManager.default.fileExists(atPath: localFolder.path) { local = try LocalSync.scan(localFolder) }
                // A local copy that has vanished is a new pair — not "everything was deleted here".
                let base = (isNew || local.isEmpty) ? [:] : LocalSync.manifest(of: pair.id)
                var plan = LocalSync.plan(pair: pair, isNew: isNew || local.isEmpty, mode: mode, localFolder: localFolder,
                                          driveFolder: folder, base: base, local: local, drive: drive)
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
        endActivity(activity)
        if plan.bytesToLocal > 0 {
            let free = LocalSync.freeSpace()
            if free > 0, plan.bytesToLocal + 500_000_000 > free {
                say("This needs \(plan.bytesToLocal.sizeString) on the iPhone and only \(free.sizeString) is free. Nothing was changed.")
                return nil
            }
        }
        return plan
    }

    /// Carries out a plan: files first (the drive's side through Recently Deleted and `DriveWriter`), then the
    /// metadata, then the drive's shared records; and writes down what the two sides now agree on.
    ///
    /// **Nothing leaves the drive unless it is in `approved`** — the paths the person agreed to in the review
    /// sheet, where every one was listed with its reason (`LocalSyncReview`). There is no default: a caller
    /// that hasn't shown that sheet passes an empty set, and then nothing is removed or replaced on the drive.
    /// What wasn't agreed to stays on the drive and keeps its place in the old manifest, so it is asked about
    /// again next time rather than quietly dropped or quietly done.
    func performLocalSync(_ plan: LocalSync.Plan, removing approved: Set<String>, quiet: Bool = false) async {
        guard let root = rootURL, !isLocalRoot, !waitingForDrive else { return }
        let both = plan.mode == .both
        let name = plan.pair.name
        let activity = beginActivity(both ? "Syncing “\(name)”" : "Retrieving “\(name)”", cancellable: true)
        let background = BackgroundTaskHolder()
        background.begin(name: "Local Folder Sync")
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
        }
        LocalSync.ensureRoot()
        let localFolder = plan.localFolder, driveFolder = plan.driveFolder
        var local = plan.local, drive = plan.drive
        var undone = Set<String>()                  // planned but not done: their place in the old manifest is kept
        var localRemoved = 0                        // gone from the drive, so taken out of the local copy
        var problems: [String] = []
        func forget(_ rel: String, in side: inout [String: LocalSync.Stat]) {
            side[rel] = nil
            let prefix = rel + "/"
            for key in Array(side.keys) where key.hasPrefix(prefix) { side[key] = nil }
        }
        let progress: @Sendable (Double, String) -> Void = { [weak self] fraction, file in
            Task { @MainActor in self?.setActivity(activity, status: file, fraction: fraction) }
        }
        let total = max(1, plan.bytesToDrive + (both ? plan.bytesToLocal : 0))

        // 1. A file changed on both sides: this side's takes a second name, and goes to the drive as a new file.
        var toDrive = plan.driveCopies
        for conflict in plan.conflicts {
            let from = localFolder.appendingPathComponent(conflict.from), to = localFolder.appendingPathComponent(conflict.to)
            if (try? FileManager.default.moveItem(at: from, to: to)) != nil {
                local[conflict.to] = local[conflict.from]
                local[conflict.from] = nil
                itemMoved(from: from, to: to)               // its tags and notes go with it
                toDrive.append(conflict.to)
            } else {
                undone.insert(conflict.from)
                problems.append(conflict.from)
            }
        }

        // A downloader's record both sides added to: one record, written to both.
        if !plan.recordJoins.isEmpty {
            let records = plan.recordJoins
            let joined = await Task.detached(priority: .userInitiated) { () -> [String: LocalSync.Stat] in
                var out: [String: LocalSync.Stat] = [:]
                for rel in records {
                    if let pair = LocalSync.joinRecord(rel, localFolder: localFolder, driveFolder: driveFolder),
                       LocalSync.same(pair.local, pair.drive) {
                        out[rel] = pair.local
                    }
                }
                return out
            }.value
            for rel in records {
                if let stat = joined[rel] {
                    local[rel] = stat
                    drive[rel] = stat
                } else {
                    undone.insert(rel)
                }
            }
        }

        // 1b. Moved or renamed here: moved the same way on the drive — before anything is trashed, so a folder
        //     everything moved out of is empty by then. Nothing leaves the drive; the tags go with each file.
        if !plan.driveMoves.isEmpty {
            setActivity(activity, status: "Moving \(plan.driveMoves.count) item\(plan.driveMoves.count == 1 ? "" : "s") on the drive…")
            let moves = plan.driveMoves
            let done = await Task.detached(priority: .userInitiated) { LocalSync.move(moves, in: driveFolder) }.value
            for move in moves {
                if done.contains(move) {
                    drive[move.to] = drive[move.from]
                    forget(move.from, in: &drive)
                    itemMoved(from: driveFolder.appendingPathComponent(move.from), to: driveFolder.appendingPathComponent(move.to))
                } else {
                    undone.insert(move.from)
                    undone.insert(move.to)
                    problems.append(move.to)
                }
            }
        }

        // 2. What leaves the drive goes to its Recently Deleted: files deleted here, and the old versions of
        //    files edited here.
        let wouldLeave = plan.driveTrash + plan.driveReplaces
        let leaving = wouldLeave.filter { approved.contains($0) }
        let declined = wouldLeave.filter { !approved.contains($0) }
        for rel in declined { undone.insert(rel) }          // not agreed to: left exactly as it is on the drive
        var replaceable: [String] = []
        if !leaving.isEmpty {
            setActivity(activity, status: "Moving \(leaving.count) item\(leaving.count == 1 ? "" : "s") to Recently Deleted…")
            let entries: [Entry] = leaving.compactMap { rel in
                guard let stat = plan.drive[rel] else { return nil }
                let url = driveFolder.appendingPathComponent(rel, isDirectory: stat.folder)
                return Entry(url: url, name: url.lastPathComponent,
                             kind: stat.folder ? .folder : classify(url: url, isDirectory: false),
                             size: stat.size, modified: Date(timeIntervalSince1970: stat.modified))
            }
            var index = 0
            while index < entries.count {
                trashItems(Array(entries[index..<min(entries.count, index + 100)]), notify: false)
                index += 100
                await Task.yield()
            }
            let still = await Task.detached(priority: .userInitiated) { () -> Set<String> in
                Set(leaving.filter { FileManager.default.fileExists(atPath: driveFolder.appendingPathComponent($0).path) })
            }.value
            let replaces = Set(plan.driveReplaces)
            for rel in leaving {
                if still.contains(rel) {
                    undone.insert(rel)
                    problems.append(rel)
                } else {
                    forget(rel, in: &drive)
                    if replaces.contains(rel) { replaceable.append(rel) }
                }
            }
        }

        // Copies of photos marked "not her" that sit in another of her folders: the ones agreed to go to the
        // drive's Recently Deleted too (the rest stay where they are — only her tag comes off, in step 5).
        let outside = plan.removals.filter { $0.outside != nil }
        let outsideAgreed = outside.filter { approved.contains($0.rel) }
        var copiesRemoved = 0
        if !outsideAgreed.isEmpty {
            let entries: [Entry] = outsideAgreed.compactMap { item in
                guard let path = item.outside else { return nil }
                let url = URL(fileURLWithPath: path)
                return Entry(url: url, name: url.lastPathComponent, kind: classify(url: url, isDirectory: false),
                             size: item.size, modified: .distantPast)
            }
            copiesRemoved = trashItems(entries, notify: false)
        }
        let copiesKept = outside.count - outsideAgreed.count

        // 3. Onto the drive: new folders, new files, and the edited files whose old versions made way.
        let newDriveFolders = plan.driveFolders
        let sendList = toDrive + replaceable
        let sizes = local
        let sent = await Task.detached(priority: .userInitiated) { () -> (folders: [String], files: LocalSync.Moved) in
            let made = LocalSync.makeFolders(newDriveFolders, under: driveFolder)
            let files = LocalSync.copy(sendList, from: localFolder, to: driveFolder, sizes: sizes, replacing: false,
                                       total: total, startingAt: 0, signal: signal, progress: progress)
            return (made, files)
        }.value
        for rel in sent.folders { drive[rel] = LocalSync.Stat(size: 0, modified: 0, folder: true) }
        for rel in newDriveFolders where drive[rel] == nil { undone.insert(rel) }
        for (rel, stat) in sent.files.done { drive[rel] = stat }
        for rel in sendList where sent.files.done[rel] == nil {
            undone.insert(rel)
            if sent.files.failed[rel] != nil { problems.append(rel) }
        }
        var stopped = sent.files.stopped

        // 4. Onto this side (Sync only): what is new or changed on the drive comes, what the drive deleted goes.
        if both && !stopped && !plan.localMoves.isEmpty {
            // moved or renamed on the drive: moved the same way here first (no copying), tags with them
            let moves = plan.localMoves
            let done = await Task.detached(priority: .userInitiated) { LocalSync.move(moves, in: localFolder) }.value
            for move in moves {
                if done.contains(move) {
                    local[move.to] = local[move.from]
                    forget(move.from, in: &local)
                    itemMoved(from: localFolder.appendingPathComponent(move.from), to: localFolder.appendingPathComponent(move.to))
                } else {
                    undone.insert(move.from)
                    undone.insert(move.to)
                    problems.append(move.to)
                }
            }
        }
        if both && !stopped {
            let folders = plan.localFolders, copies = plan.localCopies, replaces = plan.localReplaces, deletes = plan.localDeletes
            let driveSizes = drive
            let planLocal = plan.local
            let startAt = plan.bytesToDrive
            let got = await Task.detached(priority: .userInitiated) { () -> (folders: [String], fresh: LocalSync.Moved, replaced: LocalSync.Moved, removed: [String: LocalSync.Trashed]) in
                let made = LocalSync.makeFolders(folders, under: localFolder)
                let fresh = LocalSync.copy(copies, from: driveFolder, to: localFolder, sizes: driveSizes, replacing: false,
                                           total: total, startingAt: startAt, signal: signal, progress: progress)
                var bytes = startAt
                for rel in copies { bytes += driveSizes[rel]?.size ?? 0 }
                let replaced = fresh.stopped ? LocalSync.Moved(stopped: true)
                    : LocalSync.copy(replaces, from: driveFolder, to: localFolder, sizes: driveSizes, replacing: true,
                                     total: total, startingAt: bytes, signal: signal, progress: progress)
                // What the drive no longer has: to this iPhone's Recently Deleted (restorable 30 days), files first.
                var removed: [String: LocalSync.Trashed] = [:]
                if !replaced.stopped {
                    let goneFiles = deletes.filter { !(planLocal[$0]?.folder ?? false) }
                    let goneFolders = deletes.filter { planLocal[$0]?.folder ?? false }
                        .sorted { $0.split(separator: "/").count > $1.split(separator: "/").count }
                    removed = LocalSync.toRecentlyDeleted(goneFiles, in: localFolder)
                    // a folder: moved whole when its files are gone (or it was gone from the drive as one)
                    for (rel, item) in LocalSync.toRecentlyDeleted(goneFolders, in: localFolder) { removed[rel] = item }
                }
                return (made, fresh, replaced, removed)
            }.value
            for rel in got.folders { local[rel] = LocalSync.Stat(size: 0, modified: 0, folder: true) }
            for (rel, stat) in got.fresh.done { local[rel] = stat }
            for (rel, stat) in got.replaced.done { local[rel] = stat }
            for rel in got.removed.keys { forget(rel, in: &local) }
            recordTrashed(got.removed.values.sorted { $0.originalPath < $1.originalPath }.map {
                TrashEntry(trashedPath: $0.trashedPath, originalPath: $0.originalPath, deletedAt: $0.deletedAt,
                           isFolder: $0.isFolder, name: $0.name)
            })
            localRemoved = got.removed.count
            for rel in copies + replaces where got.fresh.done[rel] == nil && got.replaced.done[rel] == nil {
                undone.insert(rel)
                if got.fresh.failed[rel] != nil || got.replaced.failed[rel] != nil { problems.append(rel) }
            }
            for rel in deletes where got.removed[rel] == nil && local[rel] != nil { undone.insert(rel) }
            stopped = got.fresh.stopped || got.replaced.stopped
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

        // 6. The drive's own records the app keeps no copy of: Not Her, and folders' links.
        let localRoot = LocalSync.root
        await Task.detached(priority: .utility) {
            LocalSync.mergeRootRecord(named: Refusals.fileName, localRoot: localRoot, driveRoot: root, both: both)
            LocalSync.mergeRootRecord(named: FolderLinks.fileName, localRoot: localRoot, driveRoot: root, both: both)
        }.value

        // 7. What the two sides now agree on. Anything not done keeps its old place, so the next run tries it
        //    again instead of misreading what was left.
        var agreed: [String: LocalSync.Stat] = [:]
        if both {
            for (rel, here) in local {
                if let there = drive[rel], LocalSync.same(here, there) { agreed[rel] = here }
            }
        } else {
            agreed = local              // what changed here has been taken; what the drive changed is still to come
        }
        for rel in undone {
            if let was = plan.base[rel] { agreed[rel] = was } else { agreed[rel] = nil }
        }
        var pair = plan.pair
        let now = Date().timeIntervalSince1970
        if both { pair.lastSync = now } else { pair.lastRetrieve = now }
        pair.files = local.values.reduce(0) { $0 + ($1.folder ? 0 : 1) }
        pair.bytes = local.values.reduce(0) { $0 + $1.size }
        let manifest = agreed
        let saved = pair
        await Task.detached(priority: .utility) {
            LocalSync.save(saved)
            LocalSync.saveManifest(manifest, of: saved.id)
        }.value
        refreshLocalPairs()

        // 8. The caches that make the copy show at once, and the drive's shared files for the Mac.
        if both {
            _ = await Thumbnailer.shared.duplicateThumbnails(from: driveFolder, to: localFolder)
            MetadataLoader.duplicateStores(fromStablePrefix: driveFolder.stableCacheID, toStablePrefix: localFolder.stableCacheID)
        }
        if plan.changesDrive || untagged > 0 { contentDidChange() } else if !quiet || plan.changesLocal { contentDidChange(under: driveFolder) }
        await syncDriveTags()

        var line: String
        let sentCount = sent.files.done.count, trashed = leaving.count - leaving.filter { undone.contains($0) }.count - replaceable.count
        if both {
            line = plan.isNew ? "“\(name)” is now on this iPhone (\(pair.files) file\(pair.files == 1 ? "" : "s"), \(pair.bytes.sizeString))."
                              : "“\(name)” is in step with its local copy."
        } else {
            line = "Retrieved from the local copy of “\(name)”."
        }
        if sentCount > 0 { line += " \(sentCount) file\(sentCount == 1 ? "" : "s") went to the drive." }
        if trashed > 0 { line += " \(trashed) deleted here went to the drive's Recently Deleted." }
        if localRemoved > 0 {
            line += " \(localRemoved) item\(localRemoved == 1 ? "" : "s") the drive no longer has went to this iPhone's Recently Deleted."
        }
        if untagged > 0 { line += " Her tag came off \(untagged) other cop\(untagged == 1 ? "y" : "ies") of photos marked not her." }
        if copiesRemoved > 0 { line += " \(copiesRemoved) of those, in her other folders, went to Recently Deleted." }
        let kept = declined.count + copiesKept
        if kept > 0 { line += " \(kept) item\(kept == 1 ? " was" : "s were") left on the drive, as you chose." }
        if stopped { line += " Stopped — the rest will go next time." }
        if !problems.isEmpty {
            let shown = problems.prefix(3).map { ($0 as NSString).lastPathComponent }.joined(separator: ", ")
            postNotice(both ? "Sync to Local Folder" : "Retrieve from Local Folder",
                       line + " \(problems.count) item\(problems.count == 1 ? "" : "s") couldn't be done (\(shown)\(problems.count > 3 ? "…" : "")) — they'll be tried again next time.")
            endActivity(activity)
        } else if quiet && !plan.hasFileChanges && untagged == 0 {
            endActivity(activity)               // a run by itself that found the two sides in step: nothing to say
        } else {
            endActivity(activity, result: line)
        }
    }

    // MARK: Keeping pairs in step by themselves

    /// Whether folders kept on the iPhone are brought into step without being asked (off unless switched on in
    /// Local Folders — the owner's choice, Dec 10: a sync is started with the Sync button).
    var localAutoSyncOn: Bool {
        get { UserDefaults.standard.object(forKey: LocalSync.autoKey) as? Bool ?? false }
        set { UserDefaults.standard.set(newValue, forKey: LocalSync.autoKey) }
    }

    /// Something changed under these folders: when one is — or holds, or is inside — a folder kept on the
    /// iPhone too, its local copy follows in a moment.
    func noteLocalPairsTouched(_ folders: [URL]) {
        guard !localPairs.isEmpty, !localAutoSyncRunning, !isLocalRoot, let root = rootURL else { return }
        let kept = localPairs.map { root.appendingPathComponent($0.relative, isDirectory: true).path }
        let touched = folders.contains { folder in
            let path = folder.path
            return kept.contains { path == $0 || path.hasPrefix($0 + "/") || $0.hasPrefix(path + "/") }
        }
        if touched { scheduleLocalAutoSync() }
    }

    /// Asks for a run of `autoSyncLocalPairs` shortly (a later ask puts it off again, so a burst of changes is
    /// one run). Runs by themselves keep half a minute apart unless `evenIfRecent` — the app coming to the
    /// front, when the drive may just have been plugged in. Asks made *during* a run are dropped: a run's own
    /// writes must not start the next one.
    func scheduleLocalAutoSync(after delay: Double = 10, evenIfRecent: Bool = false) {
        guard localAutoSyncOn, !localPairs.isEmpty, !isLocalRoot, !localAutoSyncRunning, !pureTransferMode else { return }
        let sinceLast = Date().timeIntervalSince1970 - localAutoSyncEnded
        let wait = evenIfRecent ? delay : max(delay, 30 - sinceLast)
        localAutoSyncTask?.cancel()
        localAutoSyncTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(max(0.5, wait) * 1_000_000_000))
            guard !Task.isCancelled, let self else { return }
            self.localAutoSyncTask = nil
            await self.autoSyncLocalPairs()
        }
    }

    /// Every folder of this drive that is kept on the iPhone, brought into step both ways — what changed
    /// locally goes onto the drive, what changed on the drive comes to the local copy — without being asked.
    /// **With one exception that is never automatic: taking something off the drive.** A pair whose run would
    /// do that is not run here at all; its plan waits in `localSyncPending` for the review sheet, which lists
    /// every item and its reason (`LocalSyncReview`). Once the person has seen a pair's removals in this
    /// session they aren't put up again by themselves: the rest of that pair is done (`removing: []`) and the
    /// removals stay for the next Sync / Retrieve they start.
    func autoSyncLocalPairs() async {
        guard localAutoSyncOn, let root = rootURL, !isLocalRoot, !waitingForDrive, !pureTransferMode, !localPairs.isEmpty,
              !localAutoSyncRunning else { return }
        localAutoSyncRunning = true
        defer {
            localAutoSyncRunning = false
            localAutoSyncEnded = Date().timeIntervalSince1970
        }
        let driveName = root.lastPathComponent
        for pair in localPairs where pair.driveName == driveName {
            guard rootURL?.path == root.path, !waitingForDrive else { return }
            let folder = root.appendingPathComponent(pair.relative, isDirectory: true)
            guard let plan = await prepareLocalSync(of: folder, mode: .both, quiet: true) else { continue }
            let removals = Set(plan.removals.map(\.rel))
            if removals.isEmpty || removals.isSubset(of: localAutoAsked[pair.id] ?? []) {
                await performLocalSync(plan, removing: [], quiet: true)
            } else if localSyncPending == nil {
                localAutoAsked[pair.id, default: []].formUnion(removals)
                localSyncPending = plan
            }
        }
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
        let gone = pairs
        await Task.detached(priority: .userInitiated) {
            for pair in gone { LocalSync.remove(pair, withFiles: true) }
        }.value
        var bytes: Int64 = 0
        for pair in pairs {
            let base = pair.localFolder.path, prefix = base + "/"
            forgetMetadata { $0 == base || $0.hasPrefix(prefix) }
            path.removeAll { $0.path == base || $0.path.hasPrefix(prefix) }
            bytes += pair.bytes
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
