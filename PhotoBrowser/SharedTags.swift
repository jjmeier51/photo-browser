import Foundation

/// Tags shared with Photo Browser for Mac on the Mac (`mac/shared_tags.py`): the drive's
/// `.Photo Browser Metadata/shared-tags.json`, keyed by each file's path inside the drive — the same
/// key for a file on the Mac (`/Volumes/SSD/…`) and here (`…/SSD/…`).
///
/// The drive is plugged into one device at a time. Photo Browser for Mac edits the drive's file directly; the
/// app keeps its own `tags` store and, whenever the drive is here — opened, reconnected, back in the
/// foreground, a couple of seconds after a tag changes, on the way to the background — merges the two
/// **three ways** against what they agreed on at the last sync (`Base`): a tag added or removed on one
/// side wins over one left alone, and both sides' additions are kept. The result goes back to the drive
/// (through `DriveWriter`) and into the store.
///
/// The base is kept per drive file, by the file's `id` — not by the root path, which changes every
/// time the drive is replugged. A file the app has no base for (new, started afresh by Photo Browser for Mac
/// after damage, or a drive it has never synced) shares no history with the store, so nothing is taken
/// as removed: the two are combined. A lost or damaged file can therefore never wipe tags. Hidden paths
/// (`.Trash`, …) are never shared.
///
/// **Tags travel with the file.** The tables are keyed by path, so on their own a file moved or copied
/// by anything else (Finder, the Files app, `cp`) would leave its tags behind. So each file also
/// *carries* its tags in a private extended attribute, `com.photobrowser.tags` (the drive-relative path
/// and tags it had when last written), which those tools keep through a copy or move. Not on exFAT,
/// where macOS would scatter `._` files. Private on purpose: Finder doesn't show it, and Finder's own
/// tags are left alone — they aren't Photo Browser tags. A sync writes it for every file whose tags
/// changed (all of them, once, the first time — `Base.markers`); a file new to the index
/// (`Library.adoptCarriedTags`) is squared with the store by `reconcile`: a marker naming another path
/// means the file arrived from elsewhere, so its tags are adopted here (and dropped from the old path
/// when nothing is there any more — a move); a marker for this very path on a file the store has nothing
/// for means it came back (put back from a Trash) and its tags are restored; otherwise the store is the
/// record and the marker follows it (every removal clears it at the next sync). An earlier build (Oct 26,
/// 2026) briefly wrote Finder tags too; they come off wherever they're exactly what it wrote
/// (`isOursInFinder`). Photo Browser for Mac does the same for every folder it opens (`mac/shared_tags.py`).
///
/// **Favorites and To AI ride along** in the same file, in `labels` (path → ["favorite", "ai"]), merged three
/// ways against the same base exactly as tags are — so a heart added or taken off in Photo Browser for Mac or here reaches
/// the other. They are the app's `favorites` / `aiLabels`, not tags: no tag list shows them, copies don't get
/// them (`copyTags`), and they aren't carried inside files. A base from before labels were shared has none, so
/// the first sync combines the two sides' labels and removes nothing.
///
/// Everything here runs off the main actor; reading and applying the store is `Library.syncDriveTags`.
nonisolated enum SharedTags {
    static let fileName = "shared-tags.json"
    static let format = "Photo Browser shared tags"

    /// The file on the drive (Photo Browser for Mac writes the same shape).
    nonisolated struct File: Codable, Sendable {
        var format: String?
        var version: Int?
        var id: String?
        var updated: Double?
        var by: String?
        var files: [String: [String]]
        var labels: [String: [String]]?        // Favorites and To AI: path → ["favorite", "ai"]
    }

    /// What the app and one drive's file agreed on at the last sync.
    nonisolated struct Base: Codable, Sendable {
        var files: [String: [String]]
        var date: Double
        var markers: Bool?          // every file's marker was written at that sync (nil: not yet)
        var labels: [String: [String]]?     // the labels agreed on (nil: from before labels were shared)
    }

    /// `com.photobrowser.tags` on a file: where it was, and what it carried, when last written.
    nonisolated struct Marker: Codable, Sendable {
        var path: String
        var tags: [String]
    }

    /// What a file carries: the marker, and Finder's tag entries as stored ("Name\nColour") — read only
    /// to take off what an earlier build wrote.
    nonisolated struct Carried: Sendable {
        var finder: [String]?
        var marker: Marker?
    }

    /// What files new to the index brought (store-key spelled): new tags per path, and old paths of
    /// files that moved (nothing left there).
    nonisolated struct Adoption: Sendable {
        var updates: [String: [String]] = [:]
        var forget: [String] = []
    }

    /// How the last sync went — for Drive Health.
    nonisolated struct Status: Sendable, Equatable {
        var date: Date
        var files: Int                  // tagged files in the drive's file
        var error: String?
    }

    nonisolated enum Outcome: Sendable {
        /// `adopted`: drive-relative keys whose files carried tags the store lacked; `movedAway`: keys
        /// whose files moved elsewhere (their tags went with them).
        case synced(merged: [String: [String]], labels: [String: [String]], id: String, by: String?, markers: Bool,
                    adopted: [String: [String]], movedAway: [String])
        case failed(String)
    }

    /// The labels the shared file holds — `Library.favorites` and `Library.aiLabels`.
    static let labelNames = ["favorite", "ai"]

    /// A file's labels as stored: only the known ones, each once, in `labelNames`' order.
    static func cleanLabels(_ labels: [String]) -> [String] {
        let have = Set(labels.map { $0.lowercased() })
        return labelNames.filter { have.contains($0) }
    }

    static let markerName = "com.photobrowser.tags"
    static let finderTagsName = "com.apple.metadata:_kMDItemUserTags"
    /// In a `.pbgallery` from the Mac (`mac/airdrop_to_iphone.py`), beside the files: their tags.
    static let archiveSidecar = ".photobrowser-tags.json"

    static func fileURL(root: URL) -> URL {
        MetadataBackup.driveBackupDirectory(root: root).appendingPathComponent(fileName)
    }

    /// A drive-relative path the file may hold: not empty, nothing hidden along it.
    static func isShared(_ rel: String) -> Bool {
        !rel.isEmpty && !rel.split(separator: "/").contains { $0.hasPrefix(".") }
    }

    /// Tags as stored: normalized like `Library.normalizedTag`, empty ones dropped, each once
    /// whatever its case (first spelling wins), in order.
    static func clean(_ tags: [String]) -> [String] {
        var seen = Set<String>()
        var out: [String] = []
        for raw in tags {
            let t = Library.normalizedTag(raw)
            if !t.isEmpty, seen.insert(t.lowercased()).inserted { out.append(t) }
        }
        return out
    }

    /// One file's tags, three ways: a side that left the base alone takes the other side's; when
    /// both changed, every tag either side removed goes and every tag either side added stays.
    static func merge(local l: [String], base b: [String], remote r: [String]) -> [String] {
        if l == b { return r }
        if r == b { return l }
        let inBase = Set(b.map { $0.lowercased() })
        let removed = inBase.subtracting(l.map { $0.lowercased() })
            .union(inBase.subtracting(r.map { $0.lowercased() }))
        return clean((l + r).filter { !removed.contains($0.lowercased()) })
    }

    /// The whole table. `base` nil: no shared history — combine, remove nothing.
    static func merge(local: [String: [String]], base: [String: [String]]?,
                      remote: [String: [String]]) -> [String: [String]] {
        var out: [String: [String]] = [:]
        for key in Set(local.keys).union(remote.keys) {
            let l = local[key] ?? [], r = remote[key] ?? []
            let m = base.map { merge(local: l, base: $0[key] ?? [], remote: r) } ?? clean(l + r)
            if !m.isEmpty { out[key] = m }
        }
        return out
    }

    // MARK: Tags carried by the file

    static func getAttribute(_ path: String, _ name: String) -> Data? {
        let length = getxattr(path, name, nil, 0, 0, XATTR_NOFOLLOW)
        guard length > 0, length < 1_048_576 else { return nil }
        var buffer = [UInt8](repeating: 0, count: length)
        let read = getxattr(path, name, &buffer, length, 0, XATTR_NOFOLLOW)
        guard read > 0 else { return nil }
        return Data(buffer.prefix(read))
    }

    static func setAttribute(_ path: String, _ name: String, _ data: Data) -> Bool {
        data.withUnsafeBytes { setxattr(path, name, $0.baseAddress, data.count, 0, XATTR_NOFOLLOW) == 0 }
    }

    /// Finder's "Name\nColour" entries → the names.
    static func finderNames(_ entries: [String]) -> [String] {
        clean(entries.map { String($0.split(separator: "\n", maxSplits: 1, omittingEmptySubsequences: false).first ?? "") })
    }

    static func readCarried(_ path: String) -> Carried {
        var carried = Carried()
        if let data = getAttribute(path, finderTagsName),
           let list = try? PropertyListSerialization.propertyList(from: data, options: [], format: nil) as? [Any] {
            carried.finder = list.compactMap { $0 as? String }
        }
        if let data = getAttribute(path, markerName) {
            carried.marker = try? JSONDecoder().decode(Marker.self, from: data)
        }
        return carried
    }

    /// Puts `tags` on the file (the marker, at `key`), or takes it off when there are none.
    @discardableResult
    static func writeCarried(_ path: String, key: String, tags: [String]) -> Bool {
        if tags.isEmpty {
            removexattr(path, markerName, XATTR_NOFOLLOW)
            return true
        }
        guard let marker = try? JSONEncoder().encode(Marker(path: key, tags: tags)) else { return false }
        return setAttribute(path, markerName, marker)
    }

    /// Finder tags an earlier build wrote: exactly the marker's tags, none of them coloured.
    static func isOursInFinder(_ carried: Carried) -> Bool {
        guard let finder = carried.finder, !finder.isEmpty, let marker = carried.marker else { return false }
        return finderNames(finder) == clean(marker.tags) && finder.allSatisfy { $0.hasSuffix("\n0") }
    }

    /// The tag marker a file carries — and its Finder tags, which are the user's — raw, kept across an
    /// in-place rewrite that replaces the file (a crop, a rotate, a capture-date write), which would
    /// otherwise drop them.
    static func carriedAttributes(of url: URL) -> [(String, Data)] {
        [finderTagsName, markerName].compactMap { name in getAttribute(url.path, name).map { (name, $0) } }
    }

    static func restoreAttributes(_ attributes: [(String, Data)], to url: URL) {
        for (name, data) in attributes { _ = setAttribute(url.path, name, data) }
    }

    /// Squares a file's carried tags with what the store has for it (`have`), at drive-relative `key`.
    /// Returns the tags the file should have, whether its attributes need rewriting, and — when its
    /// marker names another path — that path (a move if nothing is there any more). `arrived`: the file
    /// is new here (not a sync writing out the store's own changes, where an empty `have` is a removal).
    static func reconcile(have: [String], carried: Carried, key: String,
                          arrived: Bool) -> (tags: [String], write: Bool, movedFrom: String?) {
        let markTags = carried.marker.map { clean($0.tags) }
        var movedFrom: String?
        let new: [String]
        if let marker = carried.marker, marker.path != key || (arrived && have.isEmpty) {
            new = clean(have + (markTags ?? []))       // arrived from elsewhere — or back (put back from a Trash)
            if marker.path != key { movedFrom = marker.path }
        } else {
            new = have                                 // the store is the record
        }
        let write = new.isEmpty ? carried.marker != nil : (carried.marker?.path != key || markTags != new)
        return (new, write, movedFrom)
    }

    /// Reads, reconciles and (if needed) rewrites one file's carried tags. Blocking.
    static func settle(path: String, key: String, have: [String]) -> (tags: [String], movedFrom: String?) {
        let carried = readCarried(path)
        let r = reconcile(have: have, carried: carried, key: key, arrived: false)
        if r.write { writeCarried(path, key: key, tags: r.tags) }
        if isOursInFinder(carried) { removexattr(path, finderTagsName, XATTR_NOFOLLOW) }
        return (r.tags, r.movedFrom)
    }

    /// Files and folders that turned up in the index since the last walk — moved or copied in by Finder
    /// or the Files app — bring the tags they carry. `store` is the store's tags (keys spelled under `root.path`).
    static func adoptCarried(newFiles: [String], root: URL, store: [String: [String]]) -> Adoption {
        var out = Adoption()
        let fm = FileManager.default
        let rootPath = root.path, prefix = rootPath + "/"
        for path in newFiles where path.hasPrefix(prefix) {
            let key = String(path.dropFirst(prefix.count))
            guard isShared(key) else { continue }
            let carried = readCarried(path)
            guard carried.marker != nil else { continue }
            let have = store[path] ?? []
            let r = reconcile(have: have, carried: carried, key: key, arrived: true)
            if r.write { writeCarried(path, key: key, tags: r.tags) }
            if isOursInFinder(carried) { removexattr(path, finderTagsName, XATTR_NOFOLLOW) }
            if r.tags != have { out.updates[path] = r.tags }
            if let from = r.movedFrom, !from.hasPrefix("/"), isShared(from), from != key,
               !fm.fileExists(atPath: prefix + from) {
                out.forget.append(prefix + from)       // moved here, not copied: nothing left at the old path
            }
        }
        return out
    }

    /// The file read loosely, for one the strict decode refuses (a value of an unexpected type somewhere in
    /// it): every entry that is a list keeps its strings, anything else is dropped. nil when it isn't the
    /// file at all. One odd entry must not make the whole file count as unreadable.
    static func lenientFile(_ data: Data) -> File? {
        guard let doc = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              let rawFiles = doc["files"] as? [String: Any] else { return nil }
        func table(_ raw: [String: Any]) -> [String: [String]] {
            var out: [String: [String]] = [:]
            for (key, value) in raw {
                if let list = value as? [Any] { out[key] = list.compactMap { $0 as? String } }
            }
            return out
        }
        return File(format: doc["format"] as? String, version: (doc["version"] as? NSNumber)?.intValue,
                    id: doc["id"] as? String, updated: (doc["updated"] as? NSNumber)?.doubleValue,
                    by: doc["by"] as? String, files: table(rawFiles),
                    labels: (doc["labels"] as? [String: Any]).map(table))
    }

    /// Reads the drive's file, merges it with `local` (drive-relative) against the base its `id`
    /// has in `bases`, and writes the result back when the drive's copy differs. With `carry`, every
    /// file whose tags changed (every tagged file, the first time) gets its own attributes written too.
    /// Blocking file I/O.
    static func sync(root: URL, local: [String: [String]], labels localLabels: [String: [String]],
                     bases: [String: Base], carry: Bool) -> Outcome {
        let fm = FileManager.default
        let url = fileURL(root: root)
        guard fm.fileExists(atPath: root.path) else { return .failed("The drive isn't connected.") }
        var remote: File?
        if Library.existsOrDamaged(url) {
            // It's there, so it has to be read. A file that couldn't be read *this time* (an external drive
            // that's busy or just woke) used to count as "no file yet": this phone's copy was written over it
            // under a new id, and whatever the Mac had added since the last sync — tags, Favorites, To AI —
            // was gone. Now the sync waits for the next try instead.
            var data = try? Data(contentsOf: url)
            if data == nil {
                Thread.sleep(forTimeInterval: 0.3)
                data = try? Data(contentsOf: url)
            }
            guard let data else {
                return .failed("The drive's tag file couldn't be read just now — it will be tried again.")
            }
            remote = (try? JSONDecoder().decode(File.self, from: data)) ?? lenientFile(data)
            if remote == nil, !data.isEmpty {
                // Not the file at all (torn by a pulled drive): kept beside it, then started afresh.
                let aside = url.deletingLastPathComponent().appendingPathComponent("shared-tags unreadable.json")
                try? DriveWriter.writeDataSync(data, to: aside)
            }
        }
        var theirs: [String: [String]] = [:]
        for (key, list) in remote?.files ?? [:] where isShared(key) {
            let tags = clean((theirs[key] ?? []) + list)
            if !tags.isEmpty { theirs[key] = tags }
        }
        var theirLabels: [String: [String]] = [:]
        for (key, list) in remote?.labels ?? [:] where isShared(key) {
            let labels = cleanLabels((theirLabels[key] ?? []) + list)
            if !labels.isEmpty { theirLabels[key] = labels }
        }
        let base = remote?.id.flatMap { bases[$0] }
        let merged = merge(local: local, base: base?.files, remote: theirs)
        var mergedLabels = merge(local: localLabels, base: base?.labels, remote: theirLabels)
        for (key, list) in mergedLabels { mergedLabels[key] = cleanLabels(list) }
        let id = remote?.id ?? UUID().uuidString
        if remote == nil || merged != theirs || mergedLabels != theirLabels {
            let out = File(format: format, version: 1, id: id, updated: Date().timeIntervalSince1970,
                           by: "Photo Browser", files: merged, labels: mergedLabels.isEmpty ? nil : mergedLabels)
            let enc = JSONEncoder()
            enc.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
            do {
                // Through DriveWriter (temp → flush → rename): never a half-written file under its name.
                try DriveWriter.writeDataSync(try enc.encode(out), to: url)
            } catch {
                return .failed(error.localizedDescription)
            }
        }
        // The files' own copies: what changed since the last sync (everything, the first time).
        var adopted: [String: [String]] = [:]
        var movedAway: [String] = []
        if carry {
            let prior = base?.markers == true ? base?.files : nil
            let keys = prior.map { p in Set(merged.keys).union(p.keys).filter { merged[$0] != p[$0] } } ?? Set(merged.keys)
            let prefix = root.path + "/"
            for key in keys {
                let path = prefix + key
                guard fm.fileExists(atPath: path) else { continue }
                let r = settle(path: path, key: key, have: merged[key] ?? [])
                if r.tags != (merged[key] ?? []) { adopted[key] = r.tags }
                if let from = r.movedFrom, !from.hasPrefix("/"), isShared(from), from != key,
                   !fm.fileExists(atPath: prefix + from) {
                    movedAway.append(from)
                }
            }
        }
        return .synced(merged: merged, labels: mergedLabels, id: id, by: remote?.by, markers: carry,
                       adopted: adopted, movedAway: movedAway)
    }
}

extension Library {
    /// Merges the tags with the drive's shared file a moment from now — coalesced, so a run of tag
    /// edits syncs once. Called after a tag change, when the drive is opened or comes back, and on
    /// return to the foreground (the drive may have been on the Mac meanwhile).
    func scheduleTagSync(after delay: Double = 2) {
        tagSyncTask?.cancel()
        tagSyncTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000))
            guard !Task.isCancelled, let self else { return }
            self.tagSyncTask = nil
            await self.syncDriveTags()
        }
    }

    /// A tag was added or removed, or moved with its file: the drive's copy follows shortly.
    func noteTagsEdited() {
        tagEditGeneration &+= 1
        scheduleTagSync()
        scheduleLocalAutoSync(after: 15)    // tags and labels of a folder kept on the iPhone go to its copy too
    }

    /// On the way to the background: a sync still waiting runs now, under a background-task window,
    /// and its results are saved before the window closes — so the drive's copy is current if the
    /// drive goes to the Mac next.
    func flushTagSync() {
        guard tagSyncTask != nil else { return }
        tagSyncTask?.cancel()
        tagSyncTask = nil
        let holder = BackgroundTaskHolder()
        holder.begin(name: "Sync tags to the drive")
        Task {
            await syncDriveTags()
            flushBulkSaves(wait: true)
            holder.end()
        }
    }

    /// One sync with the drive's shared tag file (see `SharedTags`). `announce`: say so even when
    /// nothing changed (the Sync button in Drive Health).
    func syncDriveTags(announce: Bool = false) async {
        guard let root = rootURL, !waitingForDrive else { return }
        if tagSyncRunning { tagSyncAgain = true; return }
        tagSyncRunning = true
        // Renames Photo Browser for Mac made while the drive was on the Mac: everything kept by path here
        // follows them first, so the merge below sees the tags under their new names.
        await applyMacRenames()
        guard rootURL?.path == root.path, !waitingForDrive else { tagSyncRunning = false; return }
        // Each folder's own choices ("Videos at the Top"), shared with Photo Browser for Mac the same way.
        await syncFolderOptions()
        await syncBirthdays()
        await refreshRefusedTags()                  // Not Her: what the Mac has remembered since (`Refusals.swift`)
        guard rootURL?.path == root.path, !waitingForDrive else { tagSyncRunning = false; return }
        // Folder covers, likewise: Photo Browser for Mac's choices in, this phone's out (`FolderCovers.swift`).
        await syncFolderCovers()
        // …and single files' own thumbnails — a video's cover in Photo Browser for Mac (`ItemCovers.swift`).
        await syncItemCovers()
        guard rootURL?.path == root.path, !waitingForDrive else { tagSyncRunning = false; return }
        let rootPath = root.path
        let prefix = Self.canonicalPath(rootPath) + "/"
        // The store's tags under this drive, drive-relative — remembering the key each is stored
        // under here, so a change is written back to that same entry.
        var local: [String: [String]] = [:]
        var stored: [String: String] = [:]
        for (path, list) in tags where !list.isEmpty {
            let canonical = Self.canonicalPath(path)
            guard canonical.hasPrefix(prefix) else { continue }
            let rel = String(canonical.dropFirst(prefix.count))
            guard SharedTags.isShared(rel) else { continue }
            local[rel] = list
            stored[rel] = path
        }
        // Favorites and To AI under this drive, the same way — they ride in the same file (`labels`).
        var localLabels: [String: [String]] = [:]
        var labelStored: [String: String] = [:]
        for (name, set) in [("favorite", favorites), ("ai", aiLabels)] {
            for path in set {
                let canonical = Self.canonicalPath(path)
                guard canonical.hasPrefix(prefix) else { continue }
                let rel = String(canonical.dropFirst(prefix.count))
                guard SharedTags.isShared(rel) else { continue }
                localLabels[rel, default: []].append(name)
                labelStored[rel] = path
            }
        }
        let mine = local, myLabels = localLabels, bases = tagSyncBases
        let generation = tagEditGeneration
        let carry = DriveWriter.syncMode != .full           // exFAT: no attributes (macOS would make `._` files)
        let outcome = await Task.detached(priority: .utility) {
            SharedTags.sync(root: root, local: mine, labels: myLabels, bases: bases, carry: carry)
        }.value
        tagSyncRunning = false
        defer {
            if tagSyncAgain { tagSyncAgain = false; scheduleTagSync(after: 0.5) }
        }
        guard rootURL?.path == rootPath else { return }          // another drive was opened meanwhile
        switch outcome {
        case .failed(let why):
            tagSyncStatus = SharedTags.Status(date: Date(), files: local.count, error: why)
            if announce { postNotice("Couldn't Sync Tags", why) }
        case .synced(let merged, let mergedLabels, let id, let by, let markers, let adopted, let movedAway):
            var changed = 0
            // Favorites and To AI from the other side (an item edited here during the sync waits for the next).
            var labelChanges = 0
            for rel in Set(localLabels.keys).union(mergedLabels.keys) {
                let new = Set(mergedLabels[rel] ?? []), old = Set(localLabels[rel] ?? [])
                guard new != old else { continue }
                let key = labelStored[rel] ?? rootPath + "/" + rel
                guard favorites.contains(key) == old.contains("favorite"),
                      aiLabels.contains(key) == old.contains("ai") else { continue }
                if new.contains("favorite") { favorites.insert(key) } else { favorites.remove(key) }
                if new.contains("ai") { aiLabels.insert(key) } else { aiLabels.remove(key) }
                labelChanges += 1
            }
            if labelChanges > 0 {
                scheduleBulkSave(favorites, "favorites")
                scheduleBulkSave(aiLabels, "ai")
                labelsVersion += 1
            }
            for rel in Set(local.keys).union(merged.keys) {
                let new = merged[rel] ?? [], old = local[rel] ?? []
                guard new != old else { continue }
                let key = stored[rel] ?? rootPath + "/" + rel
                guard (tags[key] ?? []) == old else { continue }   // edited during the sync: the next one merges it
                if new.isEmpty { tags.removeValue(forKey: key) } else { tags[key] = new }
                changed += 1
            }
            // Tags the files themselves brought (moved or copied in by something else) — they reach
            // the drive's file at the next sync, which `noteTagsEdited` schedules.
            var carriedIn = 0
            for (rel, new) in adopted {
                let key = stored[rel] ?? rootPath + "/" + rel
                guard (tags[key] ?? []) == (merged[rel] ?? []) else { continue }
                if new.isEmpty { tags.removeValue(forKey: key) } else { tags[key] = new }
                carriedIn += 1
            }
            for rel in movedAway {
                let key = stored[rel] ?? rootPath + "/" + rel
                if tags.removeValue(forKey: key) != nil { carriedIn += 1 }
            }
            tagSyncBases[id] = SharedTags.Base(files: merged, date: Date().timeIntervalSince1970,
                                               markers: markers ? true : tagSyncBases[id]?.markers,
                                               labels: mergedLabels)
            scheduleBulkSave(tagSyncBases, "tagSyncBase")
            if carriedIn > 0 {
                scheduleBulkSave(tags, "tags")
                noteTagsEdited()
                labelsVersion += 1
            }
            tagSyncStatus = SharedTags.Status(date: Date(), files: merged.count, error: nil)
            if changed > 0 || labelChanges > 0 {
                if changed > 0 {
                    scheduleBulkSave(tags, "tags")
                    labelsVersion += 1
                }
                // "Safe Finder" is what the Mac app was called (and wrote here) until November 2026.
                let from = (by == "Photo Browser for Mac" || by == "Safe Finder") ? "Photo Browser for Mac" : "the drive"
                let what = changed > 0 && labelChanges > 0 ? "Tags and favorites"
                    : changed > 0 ? "Tags" : "Favorites and To AI"
                let n = changed + labelChanges
                showToast("\(what) from \(from): \(n) item\(n == 1 ? "" : "s") updated")
            } else if announce {
                showToast("Tags are in step with the drive (\(merged.count) tagged file\(merged.count == 1 ? "" : "s"))")
            }
            if tagEditGeneration != generation { tagSyncAgain = true }
        }
    }

    /// After a walk or a patch of the index: files new to it — moved or copied in by Finder, the Files
    /// app or anything else — bring the tags they carry (see `SharedTags.adoptCarried`). `within`: only
    /// what's under these folders changed (a patch). Skipped on exFAT (nothing is carried there) and
    /// when there's no earlier index to compare with.
    func adoptCarriedTags(before: [Entry], after: [Entry], within folders: Set<String>? = nil) {
        guard let root = rootURL, DriveWriter.syncMode != .full, !before.isEmpty else { return }
        let store = tags
        Task {
            let found = await Task.detached(priority: .utility) { () -> SharedTags.Adoption in
                func inScope(_ e: Entry) -> Bool {          // files and folders: a folder carries its own tags
                    guard let folders else { return true }
                    let p = e.url.path
                    return folders.contains { p.hasPrefix($0 + "/") }
                }
                let known = Set(before.lazy.filter(inScope).map(\.url.path))
                let fresh = after.lazy.filter { inScope($0) && !known.contains($0.url.path) }.map(\.url.path)
                return SharedTags.adoptCarried(newFiles: Array(fresh), root: root, store: store)
            }.value
            guard rootURL == root else { return }
            var changed = 0
            for (path, new) in found.updates where tags[path] == store[path] {   // untouched meanwhile
                if new.isEmpty { tags.removeValue(forKey: path) } else { tags[path] = new }
                changed += 1
            }
            for path in found.forget where tags[path] == store[path] && tags[path] != nil {
                tags.removeValue(forKey: path)
                changed += 1
            }
            guard changed > 0 else { return }
            scheduleBulkSave(tags, "tags")
            noteTagsEdited()
            labelsVersion += 1
        }
    }

    /// An archive AirDropped from the Mac unpacked into `folder`: the tags its files had there (the
    /// hidden `.photobrowser-tags.json` it carries) go onto them, and the sidecar is removed.
    func applyArchiveTags(in folder: URL) async {
        let found = await Task.detached(priority: .utility) { () -> [String: [String]] in
            let fm = FileManager.default
            let sidecar = folder.appendingPathComponent(SharedTags.archiveSidecar)
            guard let data = try? Data(contentsOf: sidecar) else { return [:] }
            try? fm.removeItem(at: sidecar)
            guard let doc = try? JSONDecoder().decode(SharedTags.File.self, from: data) else { return [:] }
            var out: [String: [String]] = [:]
            for (rel, list) in doc.files where SharedTags.isShared(rel) {
                let path = folder.appendingPathComponent(rel).path
                let tags = SharedTags.clean(list)
                if !tags.isEmpty, fm.fileExists(atPath: path) { out[path] = tags }
            }
            return out
        }.value
        var added = 0
        for (path, list) in found {
            let merged = SharedTags.clean((tags[path] ?? []) + list)
            if merged != (tags[path] ?? []) { tags[path] = merged; added += 1 }
        }
        guard added > 0 else { return }
        scheduleBulkSave(tags, "tags")
        noteTagsEdited()
        labelsVersion += 1
    }

    /// A copy made in the app gets its original's tags — a copied folder's files theirs. Tags are the
    /// label that travels with copies; favorites, captions and the rest stay with the original.
    func copyTags(_ pairs: [(from: URL, to: URL)]) {
        var map: [String: String] = [:]
        for pair in pairs { map[pair.from.path] = pair.to.path }
        guard !map.isEmpty else { return }
        var adds: [(String, [String])] = []
        for (path, list) in tags where !list.isEmpty {
            var probe = path
            while true {                                   // the file itself, or a copied folder above it
                if let dst = map[probe] { adds.append((dst + path.dropFirst(probe.count), list)); break }
                guard let slash = probe.lastIndex(of: "/"), slash > probe.startIndex else { break }
                probe = String(probe[..<slash])
            }
        }
        var added = 0
        for (target, list) in adds {
            let merged = SharedTags.clean((tags[target] ?? []) + list)
            if merged != (tags[target] ?? []) { tags[target] = merged; added += 1 }
        }
        guard added > 0 else { return }
        scheduleBulkSave(tags, "tags")
        noteTagsEdited()
        labelsVersion += 1
    }
}
