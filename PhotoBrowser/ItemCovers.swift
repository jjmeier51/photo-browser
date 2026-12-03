import Foundation

/// A photo's or video's own thumbnail ("Set as Thumbnail") shared with Photo Browser for Mac — where it's
/// a video's cover (viewer ⋯ ▸ Use as Video Cover) — so one chosen on either shows on both.
///
/// Here such a thumbnail is an image in the app's own `itemThumbs` directory, named in
/// `Library.itemThumbnails` (file path → image name). For the drive that's open, the same choice is
/// also kept **on the drive**: the image in `<drive>/.Photo Browser Metadata/itemThumbs/<name>` (the
/// folder the metadata backup already copies them into) and the choice in
/// `<drive>/.Photo Browser Metadata/item-covers.json`:
///
///     {"format": "photobrowser-item-covers", "version": 1,
///      "covers": {"<file, drive-relative>": {"file": "<name in itemThumbs/>", "at": stamp}}}
///
/// Photo Browser for Mac reads and writes the same file (`mac/item_covers.py`). It is `folder-covers.json`
/// for single files, and merges the same way (`FolderCovers.swift`): `at` is when the choice was made
/// and **the later one wins**; `"file": ""` means the thumbnail was *removed* then.
///
/// `Library.itemCoverStamps` holds this phone's `at`s: a positive stamp = set then, a negative one =
/// removed then (the convention of `videosFirst`). A thumbnail set before stamps existed counts as
/// chosen long ago (`unstamped`), so anything chosen since — on either side — replaces it.
/// **Any new code that sets or removes an item thumbnail must go through `noteItemThumbnailChanged`.**
///
/// `Library.syncItemCovers` does one merge, off the main actor, with the tag sync.
nonisolated enum ItemCovers {
    static let fileName = "item-covers.json"
    static let format = "photobrowser-item-covers"
    static let stampsKey = "photoBrowser.itemCoverStamps"
    static let unstamped: Double = 1

    typealias Choice = FolderCovers.Choice

    static func file(root: URL) -> URL {
        MetadataBackup.driveBackupDirectory(root: root).appendingPathComponent(fileName)
    }

    static func picturesDirectory(root: URL) -> URL {
        MetadataBackup.driveBackupDirectory(root: root)
            .appendingPathComponent(MetadataBackup.thumbsSubfolder, isDirectory: true)
    }

    /// What the drive's file says: file (drive-relative) → choice.
    static func read(root: URL) -> [String: Choice] {
        guard let data = try? Data(contentsOf: file(root: root)),
              let doc = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              doc["format"] as? String == format,
              let raw = doc["covers"] as? [String: Any] else { return [:] }
        var out: [String: Choice] = [:]
        for (item, value) in raw {
            guard let entry = value as? [String: Any], let name = entry["file"] as? String,
                  let at = entry["at"] as? NSNumber, name.isEmpty || FolderCovers.safeName(name) else { continue }
            out[item] = Choice(file: name, at: at.doubleValue)
        }
        return out
    }

    /// Best-effort: a drive that's gone or read-only just keeps the file it had.
    static func write(_ entries: [String: Choice], root: URL) {
        var covers: [String: Any] = [:]
        for (item, choice) in entries { covers[item] = ["file": choice.file, "at": choice.at] }
        let doc: [String: Any] = ["format": format, "version": 1, "by": "Photo Browser",
                                  "updated": Date().timeIntervalSince1970, "covers": covers]
        guard let data = try? JSONSerialization.data(withJSONObject: doc, options: [.sortedKeys]) else { return }
        let dest = file(root: root)
        let dir = dest.deletingLastPathComponent()
        if !FileManager.default.fileExists(atPath: dir.path) { try? DriveWriter.createDirectory(at: dir) }
        try? DriveWriter.writeDataSync(data, to: dest)
    }

    /// Merges `mine` (this phone's thumbnails and removals for the drive) with the drive's file:
    /// copies the images each side lacks, writes the file when it gained anything, and returns what
    /// to take up here — file (drive-relative) → a thumbnail whose image is now in `appPictures`, or
    /// a removal.
    static func merge(mine: [String: Choice], root: URL, appPictures: URL) -> [String: Choice] {
        let fm = FileManager.default
        let theirs = read(root: root)
        let drivePictures = picturesDirectory(root: root)
        var out = theirs
        var adopt: [String: Choice] = [:]
        var madeDirectory = fm.fileExists(atPath: drivePictures.path)

        func there(_ item: String) -> Bool {
            var isDirectory: ObjCBool = false
            return fm.fileExists(atPath: root.appendingPathComponent(item).path, isDirectory: &isDirectory)
                && !isDirectory.boolValue
        }

        for (item, my) in mine {
            if let their = theirs[item], their.at > my.at || their == my { continue }     // theirs stands
            guard there(item) else { continue }                 // a file that's gone: nothing to say about it
            if !my.file.isEmpty, !fm.fileExists(atPath: drivePictures.appendingPathComponent(my.file).path) {
                if !madeDirectory {
                    try? DriveWriter.createDirectory(at: drivePictures)
                    madeDirectory = true
                }
                guard (try? DriveWriter.copyItem(at: appPictures.appendingPathComponent(my.file),
                                                 to: drivePictures.appendingPathComponent(my.file))) != nil else { continue }
            }
            out[item] = my
        }
        for (item, their) in theirs {
            if let my = mine[item], my.at >= their.at { continue }
            guard there(item) else {
                out[item] = nil                                 // renamed or deleted: forgotten
                continue
            }
            if !their.file.isEmpty {
                let local = appPictures.appendingPathComponent(their.file)
                if !fm.fileExists(atPath: local.path) {
                    guard (try? fm.copyItem(at: drivePictures.appendingPathComponent(their.file), to: local)) != nil
                    else { continue }
                }
            }
            adopt[item] = their
        }
        if out != theirs { write(out, root: root) }
        return adopt
    }
}

extension Library {
    /// Notes that `url`'s own thumbnail was just set (or removed), so the choice wins over an older
    /// one made in Photo Browser for Mac — and goes to the drive shortly.
    func noteItemThumbnailChanged(for url: URL, removed: Bool) {
        let now = Date().timeIntervalSince1970
        itemCoverStamps[url.path] = removed ? -now : now
        FilePrefs.shared.set(itemCoverStamps, forKey: ItemCovers.stampsKey)
        scheduleTagSync(after: 1)          // `syncDriveTags` runs `syncItemCovers`
    }

    /// One merge with the drive's `item-covers.json`: video covers chosen in Photo Browser for Mac come in,
    /// thumbnails set (or reset) here go out.
    func syncItemCovers() async {
        guard let root = rootURL, !waitingForDrive, !pureTransferMode else { return }
        let rootPath = root.path
        let canonicalRoot = Self.canonicalPath(rootPath)

        func relative(_ path: String) -> String? {
            let canonical = Self.canonicalPath(path)
            guard canonical.hasPrefix(canonicalRoot + "/") else { return nil }      // another drive's file
            return String(canonical.dropFirst(canonicalRoot.count + 1)).precomposedStringWithCanonicalMapping
        }

        var mine: [String: ItemCovers.Choice] = [:]         // drive-relative file (NFC) → choice
        var stored: [String: String] = [:]                  // drive-relative file → the key it's kept under here
        for (path, name) in itemThumbnails {
            guard let rel = relative(path), FolderCovers.safeName(name) else { continue }
            let stamp = itemCoverStamps[path] ?? 0
            mine[rel] = ItemCovers.Choice(file: name, at: stamp > 0 ? stamp : ItemCovers.unstamped)
            stored[rel] = path
        }
        for (path, stamp) in itemCoverStamps where stamp < 0 && itemThumbnails[path] == nil {
            guard let rel = relative(path) else { continue }
            mine[rel] = ItemCovers.Choice(file: "", at: -stamp)                     // reset here, then
            stored[rel] = path
        }
        let appPictures = itemThumbnailImagesDirectory
        let snapshot = mine
        let adopt = await Task.detached(priority: .utility) {
            ItemCovers.merge(mine: snapshot, root: root, appPictures: appPictures)
        }.value
        guard rootURL?.path == rootPath, !adopt.isEmpty else { return }     // another drive was opened meanwhile
        var thumbnails = itemThumbnails
        var stamps = itemCoverStamps
        var dropped: [String] = []
        for (rel, choice) in adopt {
            let key = stored[rel] ?? (rootPath + "/" + rel)
            let had = thumbnails[key]
            if choice.file.isEmpty {
                if let had { dropped.append(had) }
                thumbnails[key] = nil
                stamps[key] = -choice.at
            } else {
                if let had, had != choice.file { dropped.append(had) }
                thumbnails[key] = choice.file
                stamps[key] = choice.at
            }
        }
        if thumbnails != itemThumbnails {
            itemThumbnails = thumbnails
            FilePrefs.shared.set(itemThumbnails, forKey: "photoBrowser.itemThumbnails")
        }
        if stamps != itemCoverStamps {
            itemCoverStamps = stamps
            FilePrefs.shared.set(itemCoverStamps, forKey: ItemCovers.stampsKey)
        }
        let inUse = Set(itemThumbnails.values)
        let gone = dropped.filter { !inUse.contains($0) }
        if !gone.isEmpty {
            Task.detached(priority: .utility) {
                for name in gone { try? FileManager.default.removeItem(at: appPictures.appendingPathComponent(name)) }
            }
        }
    }
}
