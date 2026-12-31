import SwiftUI
import Observation
import CryptoKit

/// One item in the Recently Deleted trash: where it now sits inside the drive's `.Trash`, where it
/// came from, when it was deleted (for the 30-day auto-purge), and enough to display + restore it.
/// Folders are trashed whole. `id` is the trashed path (unique within `.Trash`).
struct TrashEntry: Codable, Sendable, Identifiable {
    var id: String { trashedPath }
    var trashedPath: String
    var originalPath: String
    var deletedAt: Double
    var isFolder: Bool
    var name: String
}

/// One year's worth of "On This Day" media (`Library.onThisDay`). A named struct rather than a tuple
/// so it's `Identifiable` for `ForEach` (Swift can't key-path a tuple element).
struct MemorySection: Identifiable, Sendable {
    var id: Int { year }
    let year: Int
    let items: [Entry]
}

/// A saved photo-editor "look" preset: a name plus a recipe. Only the recipe's look fields are used
/// when the preset is applied (see `EditRecipe.applyingLook`).
struct EditPreset: Codable, Sendable, Identifiable {
    var id: String
    var name: String
    var look: EditRecipe
}

/// App-wide state: the chosen root folder (with persistent access), the
/// navigation path, and the current sort. Uses the Observation framework so
/// view updates are reliable under Xcode's default-MainActor isolation.
@Observable
@MainActor
final class Library {
    var rootURL: URL?
    var rootName = ""
    /// True when a saved bookmark exists but the drive it points at isn't reachable
    /// right now (unplugged at launch, or yanked mid-session). Views show a
    /// "waiting for drive" state instead of the first-run empty state, and
    /// `reconnectIfNeeded()` keeps retrying until the volume returns — previously a
    /// launch without the drive silently dropped the library ("forgot" the drive).
    var waitingForDrive = false
    var hasSavedBookmark: Bool { UserDefaults.standard.data(forKey: bookmarkKey) != nil }
    var path: [URL] = []
    /// A folder the user asked to jump to from deep inside the viewer (e.g. "Open Stories"
    /// in the info panel). The info sheet and the viewer cover tear themselves down, then the
    /// folder view performs the push once they're gone — set while presented, consumed on the
    /// viewer's dismissal. Needed because changing `path` under a full-screen cover is hidden.
    var pendingFolderNavigation: URL?
    var sort: SortKey = .smart

    // MARK: - Appearance

    /// The look chosen in Settings ▸ Appearance (see `AppTheme`); one value for the whole app.
    var theme: AppTheme = AppTheme.load()
    func setTheme(_ t: AppTheme) {
        theme = t
        t.save()
        t.applyNavigationBarFont()
    }

    // MARK: - Pure File Transfer mode

    /// **Pure File Transfer**: the app as a plain conduit for moving files from this phone onto the
    /// exFAT SSD — chosen on the first screen, before a drive is plugged in. On, it keeps every
    /// file-management tool (browse, select, move/copy with duplicate detection, rename, delete,
    /// metadata/captions/labels, import from the Photos library) and drops everything else: no
    /// thumbnail library is written to the phone (tiles are memory-only), the downloaders and the
    /// pixel editors (crop/rotate, Photo Studio, resize, AI) are hidden, and the launch/foreground
    /// background jobs (AI recovery, TikTok filing, share-extension pickup) don't run.
    private static let pureTransferKey = "photoBrowser.pureTransfer"
    var pureTransferMode: Bool = UserDefaults.standard.bool(forKey: Library.pureTransferKey)
    func setPureTransferMode(_ on: Bool) {
        pureTransferMode = on
        UserDefaults.standard.set(on, forKey: Self.pureTransferKey)
        applyPureTransferMode()
    }
    /// Pushes the mode into the engines that aren't observing `Library`. Call at launch too.
    func applyPureTransferMode() {
        Thumbnailer.shared.diskCacheEnabled = !pureTransferMode
    }
    var favorites: Set<String> = Library.migrateBulk("favorites", legacyKey: "photoBrowser.favorites") {
        Set(UserDefaults.standard.stringArray(forKey: $0) ?? [])
    }
    var aiLabels: Set<String> = Library.migrateBulk("ai", legacyKey: "photoBrowser.ai") {
        Set(UserDefaults.standard.stringArray(forKey: $0) ?? [])
    }
    /// Items in the Recently Deleted trash (see the Trash section). Persisted in the bulk store,
    /// keyed by the item's current `.Trash` path.
    var trash: [TrashEntry] = Library.loadBulk("trash", as: [TrashEntry].self) ?? []
    /// Custom labels offered inside the "Taylor Swift" / Kardashian folders, keyed
    /// labelName → set of file paths (an item may carry several). Persisted as one
    /// file **per label** (see `persistCustomLabels`): at 100k+ labeled photos the
    /// old single-file store meant every label tap re-encoded ~20MB of JSON.
    var customLabels: [String: Set<String>] = Library.loadCustomLabels()
    /// People library: person name → set of face IDs ("path#index"). Built by the
    /// approximate on-device "Find People" pass, then renamed/merged by the user.
    var people: [String: Set<String>] = Library.migrateBulk("people", legacyKey: "photoBrowser.people") {
        (UserDefaults.standard.dictionary(forKey: $0) as? [String: [String]] ?? [:]).mapValues(Set.init)
    }
    /// Bumps on any label change (toggle or move) so views re-query even when the
    /// label count is unchanged (e.g. a move rewrites a path without adding one).
    var labelsVersion = 0
    /// Bumps when files are added/edited from outside the folder view (e.g. the
    /// editor saving a cropped copy) so the current folder reloads.
    var changeToken = 0
    /// Items handed off from the Share Extension (a shared Instagram story link, or a
    /// photo/video). Non-empty presents the import sheet (pick folder + upscale options).
    var pendingShares: [StorySharing.PendingShare] = []
    /// Re-reads what the Share Extension left in the App Group. Called on launch/open-URL/foreground.
    /// Archives and other plain files shared that way aren't stories: they move into the Received
    /// staging and go to the Received sheet instead.
    func refreshPendingShares() {
        let all = StorySharing.load()
        let archives = all.filter { $0.kind == .archive }
        guard !archives.isEmpty, let container = StorySharing.containerURL else { pendingShares = all; return }
        let rest = all.filter { $0.kind != .archive }
        StorySharing.save(rest)
        pendingShares = rest
        for a in archives { receiveArchive(container.appendingPathComponent(a.value)) }
    }

    // MARK: - Received files (AirDrop "Open with", Files ▸ Open in, shared files)

    /// Files that reached the app as files — archives to unpack, anything else to place as is — and
    /// wait for a drive folder; see `ArchiveIntake`. Several can arrive at once (one AirDrop of a
    /// star's galleries, a handful of documents).
    var pendingArchives: [ArchiveIntake.Received] = []
    /// Presents `ReceivedArchivesView`. Set when an archive arrives; cleared when the sheet closes.
    /// Archives left waiting stay in `pendingArchives` (and in staging); the sheet comes back for
    /// the next arrival, or from Settings ▸ Received Files.
    var receivedSheetShown = false

    /// A file handed to the app (`onOpenURL` with a file URL, or an extension-shared file): stage it
    /// and show the Received sheet. Off-main — a move, possibly a copy, on the app container.
    func receiveArchive(_ url: URL) {
        Task {
            let (staged, all) = await Task.detached(priority: .userInitiated) {
                (ArchiveIntake.stage(url), ArchiveIntake.pending())
            }.value
            pendingArchives = all
            if staged != nil { receivedSheetShown = true }
        }
    }

    /// Sweeps iOS's Inbox and re-lists staging. Shows the sheet only for archives not seen before, so
    /// ones the user set aside don't pop back up on every foreground.
    func refreshPendingArchives() {
        Task {
            let all = await Task.detached(priority: .utility) { () -> [ArchiveIntake.Received] in
                _ = ArchiveIntake.sweepInbox()
                return ArchiveIntake.pending()
            }.value
            let known = Set(pendingArchives.map(\.id))
            pendingArchives = all
            if all.contains(where: { !known.contains($0.id) }) { receivedSheetShown = true }
        }
    }

    /// Drops a staged item — after it reached the drive, or to discard it unopened.
    func discardArchive(_ item: ArchiveIntake.Received) {
        pendingArchives.removeAll { $0.id == item.id }
        Task.detached(priority: .utility) { ArchiveIntake.discard(item) }
    }

    /// The last folder received archives were unpacked into, so the sheet defaults there next time.
    var lastArchiveDestination: URL? = UserDefaults.standard.string(forKey: "photoBrowser.lastArchiveDest")
        .map { URL(fileURLWithPath: $0) }
    func setLastArchiveDestination(_ url: URL) {
        lastArchiveDestination = url
        UserDefaults.standard.set(url.path, forKey: "photoBrowser.lastArchiveDest")
    }
    /// Signals a content change. Pass the folder the change happened under to evict
    /// only that subtree's cached listings/years — a global clear forces every folder
    /// (and the year/age passes) to recompute, which made one saved edit or one
    /// finished download re-scan the whole drive. Omit it for genuinely global events.
    func contentDidChange(under folder: URL? = nil) {
        guard let folder else {
            keptFoldersMayHaveChanged()     // (what the kept folders' rows say is worked out again — nothing is synced)
            changeToken += 1
            ViewerPageCache.shared.clear()   // pages are path-keyed; an in-place edit must not re-show old pixels
            noteIndexChangeAnywhere()
            folderYearsCache.removeAll()
            placeLabelsCache.removeAll()
            listingCache.removeAll()
            listingOrder.removeAll()
            return
        }
        contentDidChange(underFolders: [folder])
    }

    /// `contentDidChange(under:)` for several folders at once: one reload, each subtree evicted.
    func contentDidChange(underFolders folders: [URL]) {
        guard !folders.isEmpty else { return }
        noteLocalPairsTouched(folders)       // a folder kept on the iPhone too: its row says so (nothing is synced)
        changeToken += 1
        ViewerPageCache.shared.clear()   // pages are path-keyed; an in-place edit must not re-show old pixels
        for folder in Set(folders) {
            noteIndexChange(under: folder)
            // Ancestors matter too: their listings show this folder, and their year sets
            // aggregate the whole subtree.
            let p = folder.path
            func related(_ key: String) -> Bool { key == p || key.hasPrefix(p + "/") || p.hasPrefix(key + "/") }
            for key in Array(listingCache.keys) where related(key) { listingCache.removeValue(forKey: key) }
            for key in Array(folderYearsCache.keys) where related(key) { folderYearsCache.removeValue(forKey: key) }
            for key in Array(placeLabelsCache.keys) where related(key) { placeLabelsCache.removeValue(forKey: key) }
        }
        listingOrder.removeAll { listingCache[$0] == nil }
    }

    // MARK: - Bulk store (file-backed)

    /// Large per-photo collections (labels/captions/etc.) are stored in JSON files,
    /// NOT UserDefaults: a Kardashian/Instagram download adds tens of thousands of
    /// path keys, and UserDefaults rejects any single value ≥ 4 MB ("invalid"), which
    /// corrupted the prefs and crashed the app. Files have no such limit.
    @ObservationIgnored nonisolated static let bulkDir: URL = {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let dir = base.appendingPathComponent("bulkStore", isDirectory: true)
        try? DriveWriter.createDirectory(at: dir)
        return dir
    }()
    nonisolated static func loadBulk<T: Decodable>(_ name: String, as type: T.Type = T.self) -> T? {
        guard let data = try? Data(contentsOf: bulkDir.appendingPathComponent(name + ".json")) else { return nil }
        return try? JSONDecoder().decode(T.self, from: data)
    }
    nonisolated static func saveBulk<T: Encodable>(_ value: T, _ name: String) {
        guard let data = try? JSONEncoder().encode(value) else { return }
        try? data.write(to: bulkDir.appendingPathComponent(name + ".json"), options: .atomic)
    }
    // MARK: Deferred saves

    /// Bulk stores changed by a single tap (a tag, a caption, a favorite, a Clean Up decision) are
    /// written about a second later on the serial persist queue instead of synchronously on the
    /// main thread: encoding a 50,000-path store per tap was a visible stall, and a run of taps
    /// now coalesces into one write of the latest value. `flushBulkSaves` writes everything still
    /// pending — when the app backgrounds and before a full persist.
    @ObservationIgnored private var pendingBulkSaves: [String: @Sendable () -> Void] = [:]
    @ObservationIgnored private var bulkSaveTask: Task<Void, Never>?

    func scheduleBulkSave<T: Encodable & Sendable>(_ value: T, _ name: String) {
        pendingBulkSaves[name] = { Library.saveBulk(value, name) }
        guard bulkSaveTask == nil else { return }
        bulkSaveTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 1_000_000_000)
            guard !Task.isCancelled else { return }
            self?.flushBulkSaves()
        }
    }

    /// Writes every pending deferred save now, in order on the persist queue. `wait` blocks until
    /// they're on disk (the app going to the background, where a queued write could be cut off).
    func flushBulkSaves(wait: Bool = false) {
        bulkSaveTask?.cancel()
        bulkSaveTask = nil
        let jobs = Array(pendingBulkSaves.values)
        pendingBulkSaves.removeAll()
        if !jobs.isEmpty {
            Self.persistQueue.async { for job in jobs { job() } }
        }
        if wait { Self.persistQueue.sync {} }
    }

    /// Loads from the bulk file, else migrates the legacy UserDefaults value once
    /// (then drops the oversized/corrupt UserDefaults key).
    nonisolated static func migrateBulk<T: Codable>(_ name: String, legacyKey: String, legacy: (String) -> T) -> T {
        if let v: T = loadBulk(name) { return v }
        let v = legacy(legacyKey)
        saveBulk(v, name)
        UserDefaults.standard.removeObject(forKey: legacyKey)
        return v
    }

    /// In-memory cache of recent folder listings so re-opening a folder paints
    /// instantly (then refreshes) — a big win on a slow external drive. Cleared on
    /// any content change; bounded to the most-recent folders.
    @ObservationIgnored private var listingCache: [String: [Entry]] = [:]
    @ObservationIgnored private var listingOrder: [String] = []
    func cachedListing(of folder: URL) -> [Entry]? { listingCache[folder.path] }
    func cacheListing(_ entries: [Entry], for folder: URL) {
        if listingCache[folder.path] == nil { listingOrder.append(folder.path) }
        listingCache[folder.path] = entries
        while listingOrder.count > 60 { listingCache.removeValue(forKey: listingOrder.removeFirst()) }
        Self.persistListing(entries, for: folder)
    }

    /// Persisted per-folder listing snapshots, so a cold launch paints **every**
    /// folder instantly (then refreshes from disk) — previously only the root had
    /// this, and each subfolder's first open waited on a live directory read.
    /// One small JSON per folder, named by the drive-relative path so snapshots
    /// survive the drive remounting under a new mount UUID.
    private struct ListingSnapshot: Codable { let folderStable: String; let folderPath: String; let entries: [Entry] }
    @ObservationIgnored nonisolated private static let listingsDir: URL = {
        let base = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
        let dir = base.appendingPathComponent("listings", isDirectory: true)
        try? DriveWriter.createDirectory(at: dir)
        return dir
    }()
    nonisolated private static func listingFile(for folder: URL) -> URL {
        let digest = SHA256.hash(data: Data(folder.stableCacheID.utf8))
        let name = digest.map { String(format: "%02x", $0) }.joined()
        return listingsDir.appendingPathComponent(name).appendingPathExtension("json")
    }
    nonisolated private static func persistListing(_ entries: [Entry], for folder: URL) {
        let snapshot = ListingSnapshot(folderStable: folder.stableCacheID, folderPath: folder.path, entries: entries)
        Task.detached(priority: .utility) {
            if let data = try? JSONEncoder().encode(snapshot) {
                try? data.write(to: listingFile(for: folder), options: .atomic)
            }
        }
    }
    /// The saved snapshot for `folder`, remapped if the drive reconnected under a
    /// new mount path. Reads off the main actor — call before the live listing.
    nonisolated func persistedListing(of folder: URL) async -> [Entry]? {
        await Task.detached(priority: .userInitiated) { () -> [Entry]? in
            guard let data = try? Data(contentsOf: Self.listingFile(for: folder)),
                  let snapshot = try? JSONDecoder().decode(ListingSnapshot.self, from: data),
                  snapshot.folderStable == folder.stableCacheID else { return nil }
            if snapshot.folderPath == folder.path { return snapshot.entries }
            // Reconnected under a new mount path — remap the entries onto the current folder.
            let old = snapshot.folderPath, new = folder.path
            return snapshot.entries.map { e in
                let p = e.url.path
                guard p.hasPrefix(old) else { return e }
                return Entry(url: URL(fileURLWithPath: new + p.dropFirst(old.count)),
                             name: e.name, kind: e.kind, size: e.size, modified: e.modified)
            }
        }.value
    }

    /// The last folder a Move/Copy sent items to, so the picker can default there.
    var lastTransferDestination: URL? = UserDefaults.standard.string(forKey: "photoBrowser.lastTransferDest")
        .map { URL(fileURLWithPath: $0) }
    func setLastTransferDestination(_ url: URL) {
        lastTransferDestination = url
        UserDefaults.standard.set(url.path, forKey: "photoBrowser.lastTransferDest")
    }

    /// The last folder a web-browser download was sent to via "Download to Another Folder…", so that
    /// picker defaults there next time. Kept separate from Move/Copy's destination on purpose.
    var lastWebDownloadDestination: URL? = UserDefaults.standard.string(forKey: "photoBrowser.lastWebDownloadDest")
        .map { URL(fileURLWithPath: $0) }
    func setLastWebDownloadDestination(_ url: URL) {
        lastWebDownloadDestination = url
        UserDefaults.standard.set(url.path, forKey: "photoBrowser.lastWebDownloadDest")
    }

    /// The last folder a shared Instagram story/post was saved to (from the Share Extension), so
    /// the import sheet defaults there next time.
    var lastStoryDestination: URL? = UserDefaults.standard.string(forKey: "photoBrowser.lastStoryDest")
        .map { URL(fileURLWithPath: $0) }
    func setLastStoryDestination(_ url: URL) {
        lastStoryDestination = url
        UserDefaults.standard.set(url.path, forKey: "photoBrowser.lastStoryDest")
    }

    // MARK: - Facebook profile folders

    /// Folder path → the Facebook profile downloaded into it (drives "Get New",
    /// the blue-ringed bubble, the subtitle, and dedup).
    var facebookFolders: [String: FBFolderInfo] = {
        guard let data = FilePrefs.shared.data(forKey: "photoBrowser.facebookFolders"),
              let m = try? JSONDecoder().decode([String: FBFolderInfo].self, from: data) else { return [:] }
        return m
    }()
    func facebookInfo(for folder: URL) -> FBFolderInfo? { facebookFolders[folder.path] }
    func isFacebookFolder(_ folder: URL) -> Bool { facebookFolders[folder.path] != nil }
    func setFacebookInfo(_ info: FBFolderInfo, for folder: URL) {
        facebookFolders[folder.path] = info
        persistFacebookFolders()
        changeToken += 1
    }
    private func persistFacebookFolders() {
        if let data = try? JSONEncoder().encode(facebookFolders) {
            FilePrefs.shared.set(data, forKey: "photoBrowser.facebookFolders")
        }
    }
    var lastFacebookURLByFolder: [String: String] = (FilePrefs.shared.dictionary(forKey: "photoBrowser.lastFacebookURL") as? [String: String]) ?? [:]
    func lastFacebookURL(for folder: URL) -> String? { lastFacebookURLByFolder[folder.path] }
    func setLastFacebookURL(_ url: String, for folder: URL) {
        lastFacebookURLByFolder[folder.path] = url
        FilePrefs.shared.set(lastFacebookURLByFolder, forKey: "photoBrowser.lastFacebookURL")
    }

    // MARK: - OF creator folders

    /// Folder path → the OF creator downloaded into it (drives "Get New",
    /// the blue-ringed bubble, the subtitle, and dedup). Mirrors `facebookFolders`.
    var ofFolders: [String: OFFolderInfo] = {
        // Legacy defaults key kept verbatim — renaming it would orphan existing folder mappings.
        guard let data = FilePrefs.shared.data(forKey: "photoBrowser.onlyfansFolders"),
              let m = try? JSONDecoder().decode([String: OFFolderInfo].self, from: data) else { return [:] }
        return m
    }()
    func ofInfo(for folder: URL) -> OFFolderInfo? { ofFolders[folder.path] }
    func isOFFolder(_ folder: URL) -> Bool { ofFolders[folder.path] != nil }
    func setOFInfo(_ info: OFFolderInfo, for folder: URL) {
        ofFolders[folder.path] = info
        persistOFFolders()
        changeToken += 1
    }
    private func persistOFFolders() {
        if let data = try? JSONEncoder().encode(ofFolders) {
            FilePrefs.shared.set(data, forKey: "photoBrowser.onlyfansFolders")
        }
    }
    /// Person-folder path → the OF username last downloaded under it, so reruns
    /// prefill the username and resume the same folder.
    var lastOFUsernameByFolder: [String: String] = (FilePrefs.shared.dictionary(forKey: "photoBrowser.lastOFUsername") as? [String: String]) ?? [:]
    func lastOFUsername(for folder: URL) -> String? { lastOFUsernameByFolder[folder.path] }
    func setLastOFUsername(_ username: String, for folder: URL) {
        lastOFUsernameByFolder[folder.path] = username
        FilePrefs.shared.set(lastOFUsernameByFolder, forKey: "photoBrowser.lastOFUsername")
    }

    // MARK: - TikTok profile folders

    /// `@handle` folder path → the TikTok profile downloaded into it (drives "Get New
    /// videos", the pinned highlight bubble, and dedup). Mirrors `facebookFolders`.
    var tiktokFolders: [String: TTFolderInfo] = {
        guard let data = FilePrefs.shared.data(forKey: "photoBrowser.tiktokFolders"),
              let m = try? JSONDecoder().decode([String: TTFolderInfo].self, from: data) else { return [:] }
        return m
    }()
    func tiktokInfo(for folder: URL) -> TTFolderInfo? { tiktokFolders[folder.path] }

    /// Where `handle`'s TikTok videos go from `folder`: `folder` itself when it is that profile's
    /// folder; else the child already registered to the handle (any name, any case — a renamed or
    /// reconnected folder); else a new `@handle` folder. So "Get New" never starts a second folder
    /// (and a second full download) for a profile that's already here.
    func tiktokDestination(in folder: URL, handle: String) -> URL {
        func same(_ info: TTFolderInfo) -> Bool { info.handle.caseInsensitiveCompare(handle) == .orderedSame }
        if let own = tiktokFolders[folder.path], same(own) { return folder }
        let prefix = folder.path + "/"
        let children = tiktokFolders.filter { $0.key.hasPrefix(prefix) && !$0.key.dropFirst(prefix.count).contains("/") && same($0.value) }
        if let path = children.keys.sorted().first { return URL(fileURLWithPath: path, isDirectory: true) }
        return folder.appendingPathComponent("@\(handle)", isDirectory: true)
    }

    /// Adds post ids found on disk to a TikTok folder's record (no-op without a record), so its dedup
    /// set and count cover everything that's really there.
    func addKnownTikTokIDs(_ ids: Set<String>, for folder: URL) {
        guard var info = tiktokFolders[folder.path] else { return }
        let missing = ids.subtracting(info.downloaded)
        guard !missing.isEmpty else { return }
        info.downloaded += missing.sorted()
        info.videos += missing.count
        setTikTokInfo(info, for: folder)
    }
    func isTikTokFolder(_ folder: URL) -> Bool { tiktokFolders[folder.path] != nil }
    func setTikTokInfo(_ info: TTFolderInfo, for folder: URL) {
        tiktokFolders[folder.path] = info
        persistTikTokFolders()
        changeToken += 1
    }
    private func persistTikTokFolders() {
        if let data = try? JSONEncoder().encode(tiktokFolders) {
            FilePrefs.shared.set(data, forKey: "photoBrowser.tiktokFolders")
        }
    }
    /// Video file path → its TikTok like count (shown in the info panel).
    var tiktokLikes: [String: Int] = (FilePrefs.shared.dictionary(forKey: "photoBrowser.tiktokLikes") as? [String: Int]) ?? [:]
    func tiktokLikeCount(for url: URL) -> Int? { tiktokLikes[url.path] }
    private func persistTikTokLikes() { FilePrefs.shared.set(tiktokLikes, forKey: "photoBrowser.tiktokLikes") }

    /// Refreshes the like counts of already-downloaded videos in `folder` from a fresh `id → likes`
    /// map (a "Get New" run), so existing videos' counts update too. Persists + reloads once.
    func applyTikTokLikes(_ statsByID: [String: Int], in folder: URL) {
        guard !statsByID.isEmpty else { return }
        let fm = FileManager.default
        var changed = false
        for (id, likes) in statsByID where likes > 0 {
            let path = folder.appendingPathComponent("\(id).mp4").path
            guard fm.fileExists(atPath: path) else { continue }
            if tiktokLikes[path] != likes { tiktokLikes[path] = likes; changed = true }
        }
        if changed { persistTikTokLikes(); contentDidChange() }
    }

    /// Person-folder path → the TikTok handle last downloaded under it, so re-opening the
    /// downloader from that folder prefills the handle and resumes the same `@handle` folder.
    var lastTikTokHandleByFolder: [String: String] = (FilePrefs.shared.dictionary(forKey: "photoBrowser.lastTikTokHandle") as? [String: String]) ?? [:]
    func lastTikTokHandle(for folder: URL) -> String? { lastTikTokHandleByFolder[folder.path] }
    func setLastTikTokHandle(_ handle: String, for folder: URL) {
        lastTikTokHandleByFolder[folder.path] = handle
        FilePrefs.shared.set(lastTikTokHandleByFolder, forKey: "photoBrowser.lastTikTokHandle")
    }

    // MARK: - VSCO profile folders

    /// Profile folder path → the VSCO profile downloaded into it (drives "Get New VSCO
    /// Photos" and dedup).
    var vscoFolders: [String: VSCOFolderInfo] = {
        guard let data = FilePrefs.shared.data(forKey: "photoBrowser.vscoFolders"),
              let m = try? JSONDecoder().decode([String: VSCOFolderInfo].self, from: data) else { return [:] }
        return m
    }()
    func vscoInfo(for folder: URL) -> VSCOFolderInfo? { vscoFolders[folder.path] }
    func isVSCOFolder(_ folder: URL) -> Bool { vscoFolders[folder.path] != nil }
    func setVSCOInfo(_ info: VSCOFolderInfo, for folder: URL) {
        vscoFolders[folder.path] = info
        persistVSCOFolders()
    }
    private func persistVSCOFolders() {
        if let data = try? JSONEncoder().encode(vscoFolders) {
            FilePrefs.shared.set(data, forKey: "photoBrowser.vscoFolders")
        }
    }
    /// Person-folder path → the VSCO username last downloaded under it (prefills the sheet).
    var lastVSCOUsernameByFolder: [String: String] = (FilePrefs.shared.dictionary(forKey: "photoBrowser.lastVSCOUsername") as? [String: String]) ?? [:]
    func lastVSCOUsername(for folder: URL) -> String? { lastVSCOUsernameByFolder[folder.path] }
    func setLastVSCOUsername(_ handle: String, for folder: URL) {
        lastVSCOUsernameByFolder[folder.path] = handle
        FilePrefs.shared.set(lastVSCOUsernameByFolder, forKey: "photoBrowser.lastVSCOUsername")
    }

    /// One finished download waiting in the inbox, as `BackgroundDownloader` recorded it.
    nonisolated struct TikTokRecord: Sendable {
        let inbox: String, dest: String, createTime: Double, caption: String, folder: String, id: String, likes: Int
        init?(_ rec: [String: Any]) {
            guard let inbox = rec["inbox"] as? String, let dest = rec["dest"] as? String else { return nil }
            self.inbox = inbox; self.dest = dest
            createTime = rec["createTime"] as? Double ?? 0
            caption = rec["caption"] as? String ?? ""
            folder = rec["folder"] as? String ?? ""
            id = rec["id"] as? String ?? ""
            likes = rec["likes"] as? Int ?? 0
        }
        var dictionary: [String: Any] {
            ["inbox": inbox, "dest": dest, "createTime": createTime, "caption": caption, "folder": folder, "id": id, "likes": likes]
        }
    }

    private var filingTikTok = false

    /// Files TikTok videos that finished downloading (in the app inbox) onto the actual drive
    /// folder: moves each into place, stamps its capture date, attaches its caption, and updates
    /// the profile record's count/dedup set. Needs the foreground (drive mounted, security scope
    /// active). The moves run off the main actor — with the fast download lane files land while
    /// the app is in use, and copying a video onto the drive must not stall the UI. Safe to call
    /// repeatedly: it consumes the pending queue, one pass at a time, and runs again if more
    /// landed meanwhile.
    func processPendingTikTok() {
        guard rootURL != nil, !filingTikTok else { return }
        let raw = BackgroundDownloader.loadPending()
        guard !raw.isEmpty else { return }
        BackgroundDownloader.shared.removeProcessed(raw.count)
        let pending = raw.compactMap(TikTokRecord.init)
        filingTikTok = true
        Task {
            let outcome = await Task.detached(priority: .userInitiated) { Self.fileTikTokRecords(pending) }.value
            BackgroundDownloader.shared.requeue(outcome.requeue.map(\.dictionary))
            applyFiledTikTok(outcome.filed)
            filingTikTok = false
            if !BackgroundDownloader.loadPending().isEmpty { processPendingTikTok() }
        }
    }

    /// The file moves (inbox → drive, dates stamped), off the main actor: what landed, and what
    /// has to wait for another pass (drive busy or gone).
    nonisolated private static func fileTikTokRecords(_ pending: [TikTokRecord]) -> (filed: [TikTokRecord], requeue: [TikTokRecord]) {
        let fm = FileManager.default
        var filed: [TikTokRecord] = [], requeue: [TikTokRecord] = []
        for rec in pending {
            guard fm.fileExists(atPath: rec.inbox) else { continue }     // inbox file gone (already filed) — drop
            let inboxURL = URL(fileURLWithPath: rec.inbox), destURL = URL(fileURLWithPath: rec.dest)
            try? DriveWriter.createDirectory(at: destURL.deletingLastPathComponent())
            if fm.fileExists(atPath: rec.dest) {
                try? fm.removeItem(at: inboxURL)                     // already have it — drop the dupe
            } else if (try? fm.moveItem(at: inboxURL, to: destURL)) == nil {
                _ = try? fm.copyItem(at: inboxURL, to: destURL)
                if fm.fileExists(atPath: rec.dest) { try? fm.removeItem(at: inboxURL) }
            }
            if fm.fileExists(atPath: rec.dest) { DriveWriter.fullSyncFileAndParent(destURL) }   // entry durable before the next
            guard fm.fileExists(atPath: rec.dest) else { requeue.append(rec); continue }   // couldn't file — keep for retry
            if rec.createTime > 0 {
                let date = Date(timeIntervalSince1970: rec.createTime)
                try? fm.setAttributes([.creationDate: date, .modificationDate: date], ofItemAtPath: rec.dest)
            }
            filed.append(rec)
        }
        return (filed, requeue)
    }

    /// Attach what the filed videos carry — captions, likes, the profile record's dedup set and
    /// incremental cutoff — and refresh the folder.
    private func applyFiledTikTok(_ filed: [TikTokRecord]) {
        guard !filed.isEmpty else { return }
        var captionUpdates: [String: String] = [:]
        var idsByFolder: [String: [String]] = [:]
        var newestByFolder: [String: Double] = [:]   // newest post date actually filed, per profile folder
        for rec in filed {
            if !rec.caption.isEmpty { captionUpdates[rec.dest] = rec.caption }
            if rec.likes > 0 { tiktokLikes[rec.dest] = rec.likes }
            if !rec.folder.isEmpty, !rec.id.isEmpty {
                idsByFolder[rec.folder, default: []].append(rec.id)
                if rec.createTime > 0 { newestByFolder[rec.folder] = max(newestByFolder[rec.folder] ?? 0, rec.createTime) }
            }
        }
        persistTikTokLikes()
        setCaptions(captionUpdates)
        for (folder, ids) in idsByFolder {
            guard var info = tiktokFolders[folder] else { continue }
            // Dedup within the batch: a photo/slideshow post files several images that all
            // carry the same post id, so it must count (and be recorded) once, not per file.
            var seenFresh = Set<String>()
            let fresh = ids.filter { !info.downloaded.contains($0) && seenFresh.insert($0).inserted }
            info.downloaded.append(contentsOf: fresh)
            info.videos += fresh.count
            info.lastUpdated = Date().timeIntervalSince1970
            // Advance the incremental "Get New" cutoff only now that these videos are
            // actually on the drive. Advancing at link-resolution time permanently
            // skipped any queued download that later failed — it fell behind the
            // cutoff, so the next run stopped paging before re-listing it and the
            // id-dedup never got a chance to re-fetch it.
            if let newest = newestByFolder[folder], newest > (info.newestDate ?? 0) {
                info.newestDate = newest
            }
            tiktokFolders[folder] = info
            // The folder's shared record (`.tiktok.json`, Photo Browser for Mac's too): these ids and their likes.
            let folderURL = URL(fileURLWithPath: folder, isDirectory: true)
            let doneIDs = Set(fresh), handle = info.handle, added = fresh.count
            let likes = Dictionary(filed.filter { $0.folder == folder && $0.likes > 0 }.map { ($0.id, $0.likes) },
                                   uniquingKeysWith: { first, _ in first })
            Task.detached(priority: .utility) {
                SocialRecord.save(.tiktok, in: folderURL, done: doneIDs, photos: 0, videos: added,
                                  info: ["handle": handle], likes: likes)
            }
        }
        if !idsByFolder.isEmpty { persistTikTokFolders() }
        // Tagged "tiktok", as Photo Browser for Mac tags its TikTok downloads.
        _ = addTag(SocialRecord.Kind.tiktok.tag, to: filed.map { URL(fileURLWithPath: $0.dest) })
        contentDidChange()
    }

    /// Grid thumbnail minimum size (points); pinch-to-zoom adjusts it ±30%.
    var thumbSize: Double = (UserDefaults.standard.object(forKey: "photoBrowser.thumbSize") as? Double) ?? 110
    func setThumbSize(_ value: Double) {
        thumbSize = min(max(value, 70), 260)
        UserDefaults.standard.set(thumbSize, forKey: "photoBrowser.thumbSize")
    }
    /// App-stored caption overrides keyed by file path ("" = explicitly cleared).
    var captions: [String: String] = Library.migrateBulk("captions", legacyKey: "photoBrowser.captions") {
        (UserDefaults.standard.dictionary(forKey: $0) as? [String: String]) ?? [:]
    }
    /// User tags per file ("portrait", "beach", …), keyed by path — edited in the info panel below the
    /// caption, filtered on in FolderView across a folder and its subfolders. Bulk-stored like captions.
    var tags: [String: [String]] = Library.loadBulk("tags") ?? [:]
    /// Not Her (`Refusals.swift`): the folded tags of everyone something is remembered about on this
    /// drive (read at each drive sync), and which folders are a person's — neither is state a view draws.
    @ObservationIgnored var refusedTags: Set<String> = []
    /// The folders kept on the iPhone as well as on the drive (`LocalSync.swift`) — read once at launch
    /// (a few small files in the app's own container), refreshed after every sync.
    var localPairs: [LocalSync.Pair] = LocalSync.pairs()
    /// A Sync Now whose folder would lose something — off the drive or off this iPhone: its plan waits here to
    /// be shown and agreed to (the screen in front puts up the review). Nothing leaves either side unasked.
    var localSyncPending: LocalSync.Plan?
    /// The kept folder being synced right now (its id), and how far its copying has got — for its row and bar.
    var localSyncRunning: String?
    var localSyncFraction = 0.0
    /// Where each kept folder stands (`LocalSync.Standing`), by its id — worked out when a row or a bar asks
    /// (`refreshLocalStanding`), dropped whenever something may have changed (`keptFoldersMayHaveChanged`).
    var localStanding: [String: LocalSync.Standing] = [:]
    var localStandingAsked = 0                                          // bumped to have them worked out again
    /// The drive the kept folders belong to can be reached right now (`refreshKeptDriveConnected`).
    var keptDriveConnected = false
    /// The Local Folders sheet is in front: it shows a waiting review itself (the folder screen behind can't).
    var localFoldersSheetOpen = false
    /// A Sync Now is under way — from the press until its last folder is done and every review answered. One at
    /// a time: the buttons stand down while it is set.
    var localSyncBusy = false
    var localSyncNudge = 0                                              // bumped to have a waiting review shown
    @ObservationIgnored var localSyncComparing = false                  // the two sides of a folder are being compared
    @ObservationIgnored var localSyncAsking: UUID?                      // the plan a screen is putting to the person now
    @ObservationIgnored var localStandingTask: Task<Void, Never>?       // the next looking-again, a moment after the last change
    @ObservationIgnored var localStandingWork: Task<Void, Never>?       // the standing being worked out (one at a time)
    @ObservationIgnored var localStandingStamp: [String: String] = [:]  // pair → the asking its standing answers
    @ObservationIgnored var localSyncReturnPath: [URL] = []             // where, among the iPhone's copies, Sync Now was pressed
    @ObservationIgnored var localSyncQueue: [LocalSync.Pair] = []       // folders still waiting for this Sync Now
    @ObservationIgnored var localSyncReturnsToLocal = false             // Sync Now was pressed among the iPhone's copies
    @ObservationIgnored let refusalPeople = RefusalPeopleCache()
    /// Shared with Photo Browser for Mac through the drive (see `SharedTags`): what the store and each drive's
    /// shared tag file agreed on at the last sync, by the file's id.
    @ObservationIgnored var tagSyncBases: [String: SharedTags.Base] = Library.loadBulk("tagSyncBase") ?? [:]
    @ObservationIgnored var tagSyncTask: Task<Void, Never>?
    @ObservationIgnored var tagSyncRunning = false
    @ObservationIgnored var tagSyncAgain = false
    @ObservationIgnored var tagEditGeneration = 0
    /// How the last sync with the drive's shared tag file went (Drive Health shows it).
    var tagSyncStatus: SharedTags.Status?
    /// Folder path → cover-image filename (stored under Application Support/folderCovers).
    var folderCovers: [String: String] = (FilePrefs.shared.dictionary(forKey: "photoBrowser.folderCovers") as? [String: String]) ?? [:]
    /// Folder path → when its cover was chosen (Unix time). A folder with a cover but no stamp has an
    /// automatic one (`ensureRandomCover`). Shared with Photo Browser for Mac through the drive's
    /// `folder-covers.json`, where the later choice wins — see `FolderCovers.swift`.
    var coverStamps: [String: Double] = (FilePrefs.shared.dictionary(forKey: "photoBrowser.coverStamps") as? [String: Double]) ?? [:]
    /// Item file path → custom-thumbnail filename (stored under Application Support/itemThumbs).
    /// A per-item override of the auto-generated grid thumbnail — the item equivalent of a folder cover.
    var itemThumbnails: [String: String] = (FilePrefs.shared.dictionary(forKey: "photoBrowser.itemThumbnails") as? [String: String]) ?? [:]
    /// Item file path → when its thumbnail was set (positive) or reset (negative), Unix time. Shared with
    /// Photo Browser for Mac — where it's a video's cover — through the drive's `item-covers.json`, where the
    /// later choice wins; see `ItemCovers.swift`.
    var itemCoverStamps: [String: Double] = (FilePrefs.shared.dictionary(forKey: "photoBrowser.itemCoverStamps") as? [String: Double]) ?? [:]
    /// Drive file path → originating Photos-library asset identifier (for imports).
    var photoOrigins: [String: String] = Library.migrateBulk("photoOrigins", legacyKey: "photoBrowser.photoOrigins") {
        (UserDefaults.standard.dictionary(forKey: $0) as? [String: String]) ?? [:]
    }
    /// Folder path → birthday (stored as a Unix timestamp). Files in the folder and
    /// its subfolders get an "Age" computed from this and their EXIF capture date.
    var folderBirthdays: [String: Double] = (FilePrefs.shared.dictionary(forKey: "photoBrowser.birthdays") as? [String: Double]) ?? [:]
    /// When each folder's birthday was last set or removed (path → Unix time) — what decides, folder by folder,
    /// between this phone and Photo Browser for Mac (`SharedBirthdays.swift`). None = set before sharing (time 0).
    var birthdayStamps: [String: Double] = (FilePrefs.shared.dictionary(forKey: SharedBirthdays.stampsKey) as? [String: Double]) ?? [:]
    /// Full recursive index of everything under the root — built once for fast
    /// search and the Library view.
    var index: [Entry] = []
    var indexing = false

    @ObservationIgnored private var activeRoot: URL?
    @ObservationIgnored private let bookmarkKey = "photoBrowser.folderBookmark"
    @ObservationIgnored private lazy var coversDirectory: URL = {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let dir = base.appendingPathComponent("folderCovers", isDirectory: true)
        try? DriveWriter.createDirectory(at: dir)
        return dir
    }()
    @ObservationIgnored private lazy var itemThumbsDirectory: URL = {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let dir = base.appendingPathComponent("itemThumbs", isDirectory: true)
        try? DriveWriter.createDirectory(at: dir)
        return dir
    }()
    @ObservationIgnored private lazy var textMessagesDirectory: URL = {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let dir = base.appendingPathComponent("textMessages", isDirectory: true)
        try? DriveWriter.createDirectory(at: dir)
        return dir
    }()

    // MARK: - Text-message archives (imported Messages HTML)

    /// Folder path → filename of an imported text-message HTML archive (kept in Application Support),
    /// so the in-app Messages viewer reopens the last import for a folder instead of re-importing.
    var textMessageArchives: [String: String] = (FilePrefs.shared.dictionary(forKey: "photoBrowser.textMessageArchives") as? [String: String]) ?? [:]
    func textMessageArchiveURL(for folder: URL) -> URL? {
        guard let name = textMessageArchives[folder.path] else { return nil }
        let url = textMessagesDirectory.appendingPathComponent(name)
        return FileManager.default.fileExists(atPath: url.path) ? url : nil
    }
    @discardableResult
    func saveTextMessageArchive(_ data: Data, for folder: URL) -> URL? {
        if let old = textMessageArchives[folder.path] {
            try? FileManager.default.removeItem(at: textMessagesDirectory.appendingPathComponent(old))
        }
        let name = UUID().uuidString + ".html"
        let url = textMessagesDirectory.appendingPathComponent(name)
        guard (try? data.write(to: url, options: .atomic)) != nil else { return nil }
        textMessageArchives[folder.path] = name
        FilePrefs.shared.set(textMessageArchives, forKey: "photoBrowser.textMessageArchives")
        return url
    }
    func clearTextMessageArchive(for folder: URL) {
        if let old = textMessageArchives.removeValue(forKey: folder.path) {
            try? FileManager.default.removeItem(at: textMessagesDirectory.appendingPathComponent(old))
            FilePrefs.shared.set(textMessageArchives, forKey: "photoBrowser.textMessageArchives")
        }
    }

    // MARK: - Folder covers (custom album icons)

    /// File URL of a folder's custom cover image, or nil if it has none.
    func coverURL(for folder: URL) -> URL? {
        guard let name = folderCovers[folder.path] else { return nil }
        return coversDirectory.appendingPathComponent(name)
    }

    /// Saves a cropped image as `folder`'s cover (replacing any existing one).
    func setCover(_ image: UIImage, for folder: URL) {
        if let old = folderCovers[folder.path] {
            try? FileManager.default.removeItem(at: coversDirectory.appendingPathComponent(old))
        }
        guard let data = image.jpegData(compressionQuality: 0.9) else { return }
        let name = UUID().uuidString + ".jpg"
        do {
            try data.write(to: coversDirectory.appendingPathComponent(name))
            folderCovers[folder.path] = name
            FilePrefs.shared.set(folderCovers, forKey: "photoBrowser.folderCovers")
            noteCoverChosen(for: folder)
        } catch {}
    }

    /// Saves a pre-encoded 10-bit HDR HEIC as `folder`'s cover (see `HDRCover`) — same store
    /// and keying as the JPEG path, just a different container so the headroom survives.
    func setCover(hdrHEIC data: Data, for folder: URL) {
        if let old = folderCovers[folder.path] {
            try? FileManager.default.removeItem(at: coversDirectory.appendingPathComponent(old))
        }
        let name = UUID().uuidString + ".heic"
        do {
            try data.write(to: coversDirectory.appendingPathComponent(name))
            folderCovers[folder.path] = name
            FilePrefs.shared.set(folderCovers, forKey: "photoBrowser.folderCovers")
            noteCoverChosen(for: folder)
        } catch {}
    }

    /// Saves an animated GIF as `folder`'s cover — a moving cover (see `GIFCover`). Same store and
    /// keying as the stills; the `.gif` name is what tells a tile to play it, here and (through
    /// `folder-covers.json`) in Photo Browser for Mac.
    func setCover(gif data: Data, for folder: URL) {
        if let old = folderCovers[folder.path] {
            try? FileManager.default.removeItem(at: coversDirectory.appendingPathComponent(old))
        }
        let name = UUID().uuidString + ".gif"
        do {
            try data.write(to: coversDirectory.appendingPathComponent(name))
            folderCovers[folder.path] = name
            FilePrefs.shared.set(folderCovers, forKey: "photoBrowser.folderCovers")
            noteCoverChosen(for: folder)
        } catch {}
    }

    // MARK: - Custom item thumbnails (per-photo/video grid tile override)

    /// File URL of a custom thumbnail set on this item, or nil if it uses its auto-generated one.
    func itemThumbnailURL(for url: URL) -> URL? {
        guard let name = itemThumbnails[url.path] else { return nil }
        return itemThumbsDirectory.appendingPathComponent(name)
    }

    func hasItemThumbnail(for url: URL) -> Bool { itemThumbnails[url.path] != nil }

    /// Sets a cropped image as this item's grid thumbnail (replacing any existing one). Works like
    /// `setCover` but keyed to the item itself rather than a folder.
    func setItemThumbnail(_ image: UIImage, for url: URL) {
        if let old = itemThumbnails[url.path] {
            try? FileManager.default.removeItem(at: itemThumbsDirectory.appendingPathComponent(old))
        }
        guard let data = image.jpegData(compressionQuality: 0.9) else { return }
        let name = UUID().uuidString + ".jpg"
        do {
            try data.write(to: itemThumbsDirectory.appendingPathComponent(name))
            itemThumbnails[url.path] = name
            FilePrefs.shared.set(itemThumbnails, forKey: "photoBrowser.itemThumbnails")
            noteItemThumbnailChanged(for: url, removed: false)
        } catch {}
    }

    /// Removes the custom thumbnail, reverting to the auto-generated one.
    func removeItemThumbnail(for url: URL) {
        if let old = itemThumbnails[url.path] {
            try? FileManager.default.removeItem(at: itemThumbsDirectory.appendingPathComponent(old))
        }
        itemThumbnails[url.path] = nil
        FilePrefs.shared.set(itemThumbnails, forKey: "photoBrowser.itemThumbnails")
        noteItemThumbnailChanged(for: url, removed: true)
    }

    // MARK: - Photos-library origin tracking (for imports)

    func setOrigin(_ assetID: String, for url: URL) {
        photoOrigins[url.path] = assetID
        Self.saveBulk(photoOrigins, "photoOrigins")
    }

    func origin(for url: URL) -> String? { photoOrigins[url.path] }

    func clearOrigins(_ urls: [URL]) {
        for u in urls { photoOrigins.removeValue(forKey: u.path) }
        Self.saveBulk(photoOrigins, "photoOrigins")
    }

    // MARK: - Folder birthday / Age

    /// The birthday set directly on `folder`, if any.
    func birthday(for folder: URL) -> Date? {
        folderBirthdays[folder.path].map { Date(timeIntervalSince1970: $0) }
    }

    func setBirthday(_ date: Date?, for folder: URL) {
        setBirthdays([folder: date])
    }

    /// Applies many birthday changes at once (nil clears) — one write and one change
    /// notification, so the Folder Birthdays mapping screen doesn't reload every folder view
    /// once per row.
    func setBirthdays(_ changes: [URL: Date?]) {
        guard !changes.isEmpty else { return }
        let now = Date().timeIntervalSince1970
        for (folder, date) in changes {
            if let date { folderBirthdays[folder.path] = date.timeIntervalSince1970 }
            else { folderBirthdays.removeValue(forKey: folder.path) }
            birthdayStamps[folder.path] = now           // removals too: Photo Browser for Mac's copy follows
        }
        FilePrefs.shared.set(folderBirthdays, forKey: "photoBrowser.birthdays")
        FilePrefs.shared.set(birthdayStamps, forKey: SharedBirthdays.stampsKey)
        labelsVersion += 1
        changeToken += 1
        scheduleTagSync(after: 1)                       // `syncDriveTags` runs `syncBirthdays`
    }

    /// The nearest birthday on `file`'s folder or any ancestor folder.
    func birthdayForFile(_ file: URL) -> Date? {
        Self.birthdayForFile(file, in: folderBirthdays)
    }

    /// Whether anything under (or above) `folder` carries a birthday — i.e. the
    /// Age filter/search is meaningful here.
    func hasBirthdayContext(_ folder: URL) -> Bool {
        let p = folder.path
        return folderBirthdays.keys.contains { $0 == p || $0.hasPrefix(p + "/") || p.hasPrefix($0 + "/") }
    }

    /// The nearest birthday on `file`'s folder or any ancestor folder.
    ///
    /// Walks the path as a **string** rather than calling
    /// `URL.deletingLastPathComponent()` in a loop: for some URLs that call never
    /// reaches a fixed point (it keeps prepending `../`), which spun this loop
    /// forever on the main thread and got the app watchdog-killed while rendering
    /// the info panel's "Age" row. Trimming the string strictly shrinks it each
    /// step, so this always terminates.
    nonisolated static func birthdayForFile(_ file: URL, in birthdays: [String: Double]) -> Date? {
        guard !birthdays.isEmpty else { return nil }
        var path = file.path
        while let slash = path.lastIndex(of: "/"), slash != path.startIndex {
            path = String(path[..<slash])              // drop the last component → parent dir
            if let ts = birthdays[path] { return Date(timeIntervalSince1970: ts) }
        }
        return nil
    }

    /// Age in whole years between a birthday and a capture date (nil if negative).
    nonisolated static func ageBetween(_ birthday: Date, _ date: Date) -> Int? {
        let comps = Calendar.current.dateComponents([.year], from: birthday, to: date)
        guard let y = comps.year, y >= 0 else { return nil }
        return y
    }

    /// Age for `file` given its capture date, using the nearest ancestor birthday.
    func age(forFile file: URL, captureDate: Date) -> Int? {
        guard let bd = birthdayForFile(file) else { return nil }
        return Self.ageBetween(bd, captureDate)
    }

    /// Every media file under `folder` (recursively) that has a computable age,
    /// paired with that age. Loads EXIF capture dates, so it's used lazily.
    @concurrent nonisolated func agedMedia(under folder: URL, birthdays: [String: Double], sort: SortKey) async -> [(entry: Entry, age: Int)] {
        guard !birthdays.isEmpty else { return [] }
        return await Task.detached(priority: .userInitiated) { () -> [(entry: Entry, age: Int)] in
            let keys: Set<URLResourceKey> = [.isDirectoryKey, .fileSizeKey, .contentModificationDateKey]
            guard let walker = FileManager.default.enumerator(
                at: folder, includingPropertiesForKeys: Array(keys), options: [.skipsHiddenFiles]) else { return [] }
            var media: [Entry] = []
            for case let url as URL in walker {
                let rv = try? url.resourceValues(forKeys: keys)
                if rv?.isDirectory == true { continue }
                let kind = classify(url: url, isDirectory: false)
                guard kind == .image || kind == .video else { continue }
                // Only files actually under a birthday folder can have an age — skip
                // the rest so we don't read EXIF for the whole drive.
                guard Self.birthdayForFile(url, in: birthdays) != nil else { continue }
                media.append(Entry(url: url, name: url.lastPathComponent, kind: kind,
                                   size: Int64(rv?.fileSize ?? 0),
                                   modified: rv?.contentModificationDate ?? .distantPast))
            }
            guard !media.isEmpty else { return [] }

            var ageByURL: [URL: Int] = [:]
            var index = 0
            await withTaskGroup(of: (Entry, Date?).self) { group in
                let maxConcurrent = 8
                func addNext() {
                    guard index < media.count else { return }
                    let e = media[index]; index += 1
                    group.addTask { (e, await MetadataLoader.captureDate(for: e)) }
                }
                for _ in 0..<min(maxConcurrent, media.count) { addNext() }
                while let (e, date) = await group.next() {
                    if let bd = Self.birthdayForFile(e.url, in: birthdays), let date,
                       let age = Self.ageBetween(bd, date) {
                        ageByURL[e.url] = age
                    }
                    addNext()
                }
            }
            MetadataLoader.scheduleDateStoreFlush()    // persist any newly-read dates (debounced)
            let order = Self.sortEntries(media.filter { ageByURL[$0.url] != nil }, by: sort)
            return order.map { (entry: $0, age: ageByURL[$0.url] ?? 0) }
        }.value
    }

    // MARK: - Captions

    func setCaption(_ text: String, for url: URL) {
        captions[url.path] = text.trimmingCharacters(in: .whitespacesAndNewlines)
        scheduleBulkSave(captions, "captions")
    }

    /// Batch caption set (persists once) — avoids O(n²) UserDefaults writes when a
    /// bulk import applies hundreds of captions at once.
    func setCaptions(_ map: [String: String]) {
        guard !map.isEmpty else { return }
        for (k, v) in map { captions[k] = v.trimmingCharacters(in: .whitespacesAndNewlines) }
        scheduleBulkSave(captions, "captions")
    }

    // MARK: - Tags

    /// One tag of one file with how many files under a folder carry it (the Tags menu).
    struct TagCount: Identifiable, Sendable {
        let tag: String
        let count: Int
        var id: String { tag.lowercased() }
    }

    /// A tag as stored: trimmed, inner whitespace collapsed, no leading "#".
    nonisolated static func normalizedTag(_ raw: String) -> String {
        var t = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        while t.hasPrefix("#") { t.removeFirst() }
        return t.split(whereSeparator: \.isWhitespace).joined(separator: " ")
    }

    func tags(for url: URL) -> [String] { tags[url.path] ?? [] }

    /// Every file that carries at least one tag — what the "No Tags" filter leaves out.
    var taggedPathSet: Set<String> { Set(tags.filter { !$0.value.isEmpty }.keys) }

    /// Adds a tag to a file — once, whatever its case. Bumps `labelsVersion` so tag views re-query.
    func addTag(_ raw: String, to url: URL) {
        let tag = Self.normalizedTag(raw)
        guard !tag.isEmpty else { return }
        var list = tags[url.path] ?? []
        guard !list.contains(where: { $0.caseInsensitiveCompare(tag) == .orderedSame }) else { return }
        list.append(tag)
        tags[url.path] = list
        scheduleBulkSave(tags, "tags")
        noteTagsEdited()
        labelsVersion += 1
        tagPutOnByHand(tag, [url])
    }

    func removeTag(_ tag: String, from url: URL) {
        var list = tags[url.path] ?? []
        list.removeAll { $0.caseInsensitiveCompare(tag) == .orderedSame }
        if list.isEmpty { tags.removeValue(forKey: url.path) } else { tags[url.path] = list }
        scheduleBulkSave(tags, "tags")
        noteTagsEdited()
        labelsVersion += 1
    }

    /// Adds a tag to many items at once (a selection), skipping ones that already carry it; one
    /// save for the whole batch. Returns how many gained it.
    @discardableResult
    func addTag(_ raw: String, to urls: [URL]) -> Int {
        let tag = Self.normalizedTag(raw)
        guard !tag.isEmpty, !urls.isEmpty else { return 0 }
        var added = 0
        var gained: [URL] = []
        for url in urls {
            var list = tags[url.path] ?? []
            if list.contains(where: { $0.caseInsensitiveCompare(tag) == .orderedSame }) { continue }
            list.append(tag)
            tags[url.path] = list
            added += 1
            gained.append(url)
        }
        if added > 0 { scheduleBulkSave(tags, "tags"); noteTagsEdited(); labelsVersion += 1 }
        tagPutOnByHand(tag, gained)                 // (a photo remembered as "not her": the later word wins)
        return added
    }

    /// Removes a tag from many items at once; one save. Returns how many lost it.
    @discardableResult
    func removeTag(_ tag: String, from urls: [URL]) -> Int {
        var removed = 0
        for url in urls {
            guard var list = tags[url.path] else { continue }
            let before = list.count
            list.removeAll { $0.caseInsensitiveCompare(tag) == .orderedSame }
            guard list.count != before else { continue }
            if list.isEmpty { tags.removeValue(forKey: url.path) } else { tags[url.path] = list }
            removed += 1
        }
        if removed > 0 { scheduleBulkSave(tags, "tags"); noteTagsEdited(); labelsVersion += 1 }
        return removed
    }

    func hasTag(_ tag: String, _ url: URL) -> Bool {
        tags[url.path]?.contains { $0.caseInsensitiveCompare(tag) == .orderedSame } ?? false
    }

    /// Every tag under `folder` (its files and its subfolders'), most used first. Spellings that
    /// differ only in case count as one tag, shown as first written.
    func tagCounts(under folder: URL) -> [TagCount] {
        let root = folder.path, prefix = root + "/"
        var counts: [String: Int] = [:], shown: [String: String] = [:]
        for (path, list) in tags where path == root || path.hasPrefix(prefix) {
            for tag in list {
                let key = tag.lowercased()
                counts[key, default: 0] += 1
                if shown[key] == nil { shown[key] = tag }
            }
        }
        return counts.map { TagCount(tag: shown[$0.key] ?? $0.key, count: $0.value) }
            .sorted { $0.count != $1.count ? $0.count > $1.count : $0.tag.localizedStandardCompare($1.tag) == .orderedAscending }
    }

    /// Every tag in use anywhere, for the editor's suggestions.
    var allTags: [String] {
        var seen: [String: String] = [:]
        for list in tags.values { for tag in list where seen[tag.lowercased()] == nil { seen[tag.lowercased()] = tag } }
        return seen.values.sorted { $0.localizedStandardCompare($1) == .orderedAscending }
    }

    /// Paths under `folder` whose files carry `tag` (any case) — feed `labeledEntries` for the grid.
    func taggedPaths(under folder: URL, tag: String) -> Set<String> {
        taggedPaths(under: folder, tags: [tag])
    }

    /// Files under `folder` carrying **every** tag in `wanted` — or, with `any`, **at least one** of
    /// them (case-insensitive); empty when nothing is wanted.
    func taggedPaths(under folder: URL, tags wanted: Set<String>, any: Bool = false) -> Set<String> {
        guard !wanted.isEmpty else { return [] }
        let root = folder.path, prefix = root + "/"
        let keys = Set(wanted.map { $0.lowercased() })
        return Set(tags.filter { entry in
            guard entry.key == root || entry.key.hasPrefix(prefix) else { return false }
            let have = Set(entry.value.map { $0.lowercased() })
            return any ? !keys.isDisjoint(with: have) : keys.isSubset(of: have)
        }.keys)
    }

    /// Like `tagCounts(under:)`, but counting only the files that already carry every tag in `having`
    /// — what each further tag would narrow the current selection to. The selected tags themselves
    /// stay listed (their count is the selection's size).
    func tagCounts(under folder: URL, having selected: Set<String>) -> [TagCount] {
        guard !selected.isEmpty else { return tagCounts(under: folder) }
        let root = folder.path, prefix = root + "/"
        let keys = Set(selected.map { $0.lowercased() })
        var counts: [String: Int] = [:], shown: [String: String] = [:]
        for (path, list) in tags where path == root || path.hasPrefix(prefix) {
            let lower = list.map { $0.lowercased() }
            guard keys.isSubset(of: Set(lower)) else { continue }
            for (tag, key) in zip(list, lower) {
                counts[key, default: 0] += 1
                if shown[key] == nil { shown[key] = tag }
            }
        }
        for key in keys where counts[key] == nil { counts[key] = 0 }
        return counts.map { entry in
                TagCount(tag: shown[entry.key] ?? selected.first { $0.lowercased() == entry.key } ?? entry.key, count: entry.value)
            }
            .sorted { $0.count != $1.count ? $0.count > $1.count : $0.tag.localizedStandardCompare($1.tag) == .orderedAscending }
    }

    /// Reads existing captions embedded in the files (pull-in), bounded concurrency.
    @concurrent nonisolated func fileCaptions(for entries: [Entry]) async -> [URL: String] {
        let files = entries.filter { !$0.isFolder }
        guard !files.isEmpty else { return [:] }
        var result: [URL: String] = [:]
        var index = 0
        let maxConcurrent = 8
        await withTaskGroup(of: (URL, String?).self) { group in
            func addNext() {
                guard index < files.count else { return }
                let e = files[index]; index += 1
                group.addTask { (e.url, await MetadataLoader.existingCaption(for: e)) }
            }
            for _ in 0..<min(maxConcurrent, files.count) { addNext() }
            while let (url, cap) = await group.next() {
                if let cap, !cap.isEmpty { result[url] = cap }
                addNext()
            }
        }
        return result
    }

    // MARK: - Favorites / To AI labels

    func isFavorite(_ url: URL) -> Bool { favorites.contains(url.path) }

    func toggleFavorite(_ url: URL) {
        if favorites.contains(url.path) { favorites.remove(url.path) } else { favorites.insert(url.path) }
        scheduleBulkSave(favorites, "favorites")
        labelsVersion += 1
        noteTagsEdited()                    // the drive's shared file carries Favorites and To AI too
    }

    /// Favorites (or un-favorites) many items as one change: one store update, one save, one
    /// `labelsVersion` bump — a bulk favorite used to re-save the whole store once per item.
    func setFavorite(_ on: Bool, for urls: [URL]) {
        guard !urls.isEmpty else { return }
        let paths = urls.map(\.path)
        if on { favorites.formUnion(paths) } else { favorites.subtract(paths) }
        scheduleBulkSave(favorites, "favorites")
        labelsVersion += 1
        noteTagsEdited()
    }

    func isAI(_ url: URL) -> Bool { aiLabels.contains(url.path) }

    /// `setFavorite(_:for:)` for To AI.
    func setAI(_ on: Bool, for urls: [URL]) {
        guard !urls.isEmpty else { return }
        let paths = urls.map(\.path)
        if on { aiLabels.formUnion(paths) } else { aiLabels.subtract(paths) }
        scheduleBulkSave(aiLabels, "ai")
        labelsVersion += 1
        noteTagsEdited()
    }

    func toggleAI(_ url: URL) {
        if aiLabels.contains(url.path) { aiLabels.remove(url.path) } else { aiLabels.insert(url.path) }
        scheduleBulkSave(aiLabels, "ai")
        labelsVersion += 1
        noteTagsEdited()
    }

    // MARK: - Trash (Recently Deleted)

    /// The drive's hidden trash folder, or nil until a root is chosen. Lives on the same volume as
    /// the media so trashing is a fast same-volume rename (no cross-drive copy), and the dot prefix
    /// keeps it out of the normal folder listing.
    var trashFolder: URL? { rootURL?.appendingPathComponent(".Trash", isDirectory: true) }

    /// Records freshly-trashed items and persists. Labels/captions are intentionally left keyed to
    /// the original path so a restore reconnects them automatically (see `FileActions.moveToTrash`).
    func recordTrashed(_ entries: [TrashEntry]) {
        guard !entries.isEmpty else { return }
        trash.append(contentsOf: entries)
        Self.saveBulk(trash, "trash")
        labelsVersion += 1
    }

    /// Moves items to the drive's Recently Deleted, where they stay restorable for 30 days. This is
    /// the one Delete every screen uses (grid, viewer, Find Duplicates, Compare PNGs, Clean Up), so a
    /// mistaken tap is never final. Labels stay keyed to the original path so a restore reconnects
    /// them, and the iOS Photos original of an imported file is left alone. Only with no root to hold
    /// a trash does it fall back to a permanent delete. Returns how many items it removed.
    /// `notify: false` skips the content change, for a screen that deletes one item per swipe and
    /// posts a single change when it closes (Clean Up) — otherwise each swipe re-lists the folder.
    @discardableResult
    func trashItems(_ entries: [Entry], notify: Bool = true) -> Int {
        guard !entries.isEmpty else { return 0 }
        let parents = entries.map { $0.url.deletingLastPathComponent() }
        guard let trashFolder else {
            FileActions.delete(entries)
            clearOrigins(entries.map(\.url))
            if notify { contentDidChange(underFolders: parents) }
            return entries.count
        }
        let records = FileActions.moveToTrash(entries, trashFolder: trashFolder)
        recordTrashed(records)
        if notify { contentDidChange(underFolders: parents) }
        return records.count
    }

    /// Puts trashed items back. When something new has taken an item's old name it comes back under
    /// a unique one, and its labels (still keyed to the old path) are copied onto the new name so it
    /// keeps its favorite, tags and caption. Returns the restored items' URLs.
    @discardableResult
    func restoreTrashed(_ items: [TrashEntry]) -> [URL] {
        var restored: [URL] = []
        var done: [String] = []
        for item in items {
            guard let dest = FileActions.restoreFromTrash(item) else { continue }
            restored.append(dest)
            done.append(item.id)
            let original = URL(fileURLWithPath: item.originalPath, isDirectory: item.isFolder)
            if dest.path != original.path { _ = duplicateMetadata(from: original, to: dest) }
        }
        removeTrashRecords(done)
        if !restored.isEmpty { contentDidChange(underFolders: restored.map { $0.deletingLastPathComponent() }) }
        return restored
    }

    /// Drops trash records by id (after a restore or permanent delete).
    func removeTrashRecords(_ ids: [String]) {
        guard !ids.isEmpty else { return }
        let set = Set(ids)
        trash.removeAll { set.contains($0.id) }
        Self.saveBulk(trash, "trash")
        labelsVersion += 1
    }

    /// Removes trash records — and their files, in the background — older than 30 days. Best-effort;
    /// call when a root opens so the trash self-empties without any user action.
    func purgeExpiredTrash() {
        let cutoff = Date().timeIntervalSince1970 - 30 * 86_400
        let expired = trash.filter { $0.deletedAt < cutoff }
        guard !expired.isEmpty else { return }
        let paths = expired.map(\.trashedPath)
        Task.detached(priority: .utility) {
            for p in paths { try? FileManager.default.removeItem(atPath: p) }
        }
        removeTrashRecords(expired.map(\.id))
        forgetPurgedMetadata(expired)
    }

    /// Forgets the metadata of trashed items that are now gone for good. Their entries were kept under
    /// the original path so a restore could reconnect them (see `recordTrashed`); once purged, nothing
    /// ever will — they were piling up as Drive Health's "metadata pointing at missing items". Skipped
    /// for an original place something new has since taken (those entries belong to the new item).
    func forgetPurgedMetadata(_ items: [TrashEntry]) {
        let originals = items.map { (path: $0.originalPath, isFolder: $0.isFolder) }
        guard !originals.isEmpty else { return }
        Task {
            let free = await Task.detached(priority: .utility) {
                originals.filter { !FileManager.default.fileExists(atPath: $0.path) }
            }.value
            guard !free.isEmpty else { return }
            let exact = Set(free.map { $0.path })
            let prefixes = free.filter { $0.isFolder }.map { $0.path + "/" }
            forgetMetadata { p in exact.contains(p) || prefixes.contains { p.hasPrefix($0) } }
        }
    }

    // MARK: - On This Day (Memories)

    /// Viewable media captured on today's month/day in previous years, grouped by year (newest year
    /// first, items name-sorted within a year). Capture dates come from the cached `captureDates`
    /// path, so a repeat visit is cheap. Nonisolated: the recursive walk stays off the main actor.
    @concurrent nonisolated func onThisDay(under folder: URL) async -> [MemorySection] {
        let cal = Calendar.current
        let now = Date()
        let month = cal.component(.month, from: now)
        let day = cal.component(.day, from: now)
        let thisYear = cal.component(.year, from: now)
        let media = await Self.enumerateAll(folder).filter { $0.isViewable && ($0.kind == .image || $0.kind == .video) }
        guard !media.isEmpty else { return [] }
        let dates = await captureDates(for: media)
        var byYear: [Int: [Entry]] = [:]
        for e in media {
            guard let d = dates[e.url] else { continue }
            let c = cal.dateComponents([.year, .month, .day], from: d)
            guard c.month == month, c.day == day, let y = c.year, y < thisYear else { continue }
            byYear[y, default: []].append(e)
        }
        return byYear.keys.sorted(by: >).map { y in
            MemorySection(year: y, items: byYear[y]!.sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending })
        }
    }

    // MARK: - Photo-editor look clipboard + presets

    /// The last "Copy Edits" look, applied by "Paste Edits" (editor) and "Paste Edits to Selection".
    var copiedLook: EditRecipe? = Library.loadBulk("copiedLook", as: EditRecipe.self)
    /// User-saved editor look presets (name-sorted).
    var editPresets: [EditPreset] = Library.loadBulk("editPresets", as: [EditPreset].self) ?? []

    func copyLook(_ recipe: EditRecipe) { copiedLook = recipe; Self.saveBulk(recipe, "copiedLook") }

    func addEditPreset(name: String, from recipe: EditRecipe) {
        let clean = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty else { return }
        editPresets.removeAll { $0.name.caseInsensitiveCompare(clean) == .orderedSame }   // replace same-named
        editPresets.append(EditPreset(id: UUID().uuidString, name: clean, look: recipe))
        editPresets.sort { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        Self.saveBulk(editPresets, "editPresets")
    }

    func deleteEditPreset(_ id: String) {
        editPresets.removeAll { $0.id == id }
        Self.saveBulk(editPresets, "editPresets")
    }

    // MARK: - Last crop (batch crop)

    /// The last crop saved from the Crop screen, the Edit screen or the photo editor — "Last Crop" in
    /// the Crop screen puts it on other photos (see BatchCrop.swift).
    var lastCrop: CropSpec? = Library.loadBulk("lastCrop", as: CropSpec.self)

    func rememberCrop(_ spec: CropSpec) { lastCrop = spec; Self.saveBulk(spec, "lastCrop") }

    // MARK: - HTML checkbox state (viewable .html files remember their ticked boxes)

    /// Checked checkbox indices for a viewable `.html` file, keyed by its path. Boxes are identified
    /// by document order (the nth `input[type=checkbox]`) because these files' checkboxes carry no
    /// stable ids. Persisted in the bulk store.
    func htmlChecks(for url: URL) -> [Int] {
        (Self.loadBulk("htmlChecks", as: [String: [Int]].self) ?? [:])[url.path] ?? []
    }

    func setHtmlCheck(_ index: Int, checked: Bool, for url: URL) {
        var dict = Self.loadBulk("htmlChecks", as: [String: [Int]].self) ?? [:]
        var set = Set(dict[url.path] ?? [])
        if checked { set.insert(index) } else { set.remove(index) }
        if set.isEmpty { dict[url.path] = nil } else { dict[url.path] = set.sorted() }
        Self.saveBulk(dict, "htmlChecks")
    }

    // MARK: - Taylor Swift custom labels

    /// The fixed set of labels offered inside the "Taylor Swift" folder.
    static let taylorSwiftLabels = ["The Eras Tour", "Lover Bodysuit", "Grammys",
                                    "Midnights Bodysuit", "Reputation Bodysuit",
                                    "Movie", "AI", "The Life of a Showgirl", "Beach"]

    // MARK: - Custom-label persistence (per-label files, debounced, off-main)

    /// One label's paths, with the (user-facing) name embedded so the hashed
    /// filename never needs to round-trip back to a label name.
    private struct LabelFile: Codable { let name: String; let paths: [String] }

    nonisolated private static var labelsDir: URL {
        let dir = bulkDir.appendingPathComponent("customLabels", isDirectory: true)
        try? DriveWriter.createDirectory(at: dir)
        return dir
    }
    nonisolated private static func labelFileURL(_ name: String) -> URL {
        let digest = SHA256.hash(data: Data(name.utf8)).prefix(8).map { String(format: "%02x", $0) }.joined()
        return labelsDir.appendingPathComponent(digest).appendingPathExtension("json")
    }
    nonisolated private static func saveLabelFile(_ name: String, _ paths: Set<String>) {
        let url = labelFileURL(name)
        guard !paths.isEmpty else { try? FileManager.default.removeItem(at: url); return }
        if let data = try? JSONEncoder().encode(LabelFile(name: name, paths: Array(paths))) {
            try? data.write(to: url, options: .atomic)
        }
    }

    /// Loads the per-label files; on first run after the update, migrates the old
    /// monolithic store (bulk file or legacy UserDefaults) into them once.
    nonisolated static func loadCustomLabels() -> [String: Set<String>] {
        if let files = try? FileManager.default.contentsOfDirectory(at: labelsDir, includingPropertiesForKeys: nil,
                                                                    options: [.skipsHiddenFiles]), !files.isEmpty {
            var out: [String: Set<String>] = [:]
            for f in files where f.pathExtension == "json" {
                if let data = try? Data(contentsOf: f),
                   let lf = try? JSONDecoder().decode(LabelFile.self, from: data) {
                    out[lf.name] = Set(lf.paths)
                }
            }
            if !out.isEmpty { return out }
        }
        let legacy: [String: Set<String>] = migrateBulk("customLabels", legacyKey: "photoBrowser.customLabels") {
            (UserDefaults.standard.dictionary(forKey: $0) as? [String: [String]] ?? [:]).mapValues(Set.init)
        }
        for (name, paths) in legacy { saveLabelFile(name, paths) }
        try? FileManager.default.removeItem(at: bulkDir.appendingPathComponent("customLabels.json"))
        return legacy
    }

    @ObservationIgnored private var dirtyLabels: Set<String> = []
    @ObservationIgnored private var labelFlushScheduled = false

    /// Marks `names` changed and coalesces their per-label writes onto a detached
    /// task shortly after — a label tap must never encode 100k+ paths on the main
    /// actor (each tap used to rewrite the entire store synchronously).
    private func persistCustomLabels(_ names: some Sequence<String>) {
        dirtyLabels.formUnion(names)
        guard !labelFlushScheduled else { return }
        labelFlushScheduled = true
        Task { [weak self] in
            try? await Task.sleep(nanoseconds: 800_000_000)
            guard let self else { return }
            self.labelFlushScheduled = false
            let toWrite = self.dirtyLabels
            self.dirtyLabels = []
            let snapshot = self.customLabels
            Task.detached(priority: .utility) {
                for name in toWrite { Self.saveLabelFile(name, snapshot[name] ?? []) }
            }
        }
    }

    /// Persist every label (used by the rare whole-store rewrites: moves, remounts,
    /// backup duplication, deletions).
    private func persistCustomLabels() {
        persistCustomLabels(customLabels.keys)
    }

    // MARK: - People (faces)

    /// People scan runs on the Library so it keeps going when the People view is
    /// dismissed; detections are flushed periodically so it resumes after an exit.
    var peopleScanRunning = false
    var peopleScanProgress = 0.0
    @ObservationIgnored private var peopleScanBG = BackgroundTaskHolder()

    func startFindPeople(under folder: URL) {
        guard !peopleScanRunning else { return }
        peopleScanRunning = true; peopleScanProgress = 0
        peopleScanBG.begin(name: "Find People")
        let existing = people
        Task { [weak self] in
            guard let self else { return }
            let result = await self.findPeople(under: folder, existing: existing) { done, total in
                Task { @MainActor in self.peopleScanProgress = total > 0 ? Double(done) / Double(total) : 1 }
            }
            self.setPeople(result)
            self.peopleScanProgress = 1
            self.peopleScanRunning = false
            self.peopleScanBG.end()
        }
    }

    private func persistPeople() {
        scheduleBulkSave(people, "people")
        labelsVersion += 1
    }
    func setPeople(_ p: [String: Set<String>]) { people = p.filter { !$0.value.isEmpty }; persistPeople() }
    func renamePerson(_ old: String, to new: String) {
        let name = new.trimmingCharacters(in: .whitespaces)
        guard !name.isEmpty, name != old, let faces = people[old] else { return }
        people[old] = nil
        people[name, default: []].formUnion(faces)   // merge if the new name exists
        persistPeople()
    }
    func mergePeople(_ names: [String], into target: String) {
        guard people[target] != nil else { return }
        for n in names where n != target { if let f = people[n] { people[target, default: []].formUnion(f); people[n] = nil } }
        persistPeople()
    }
    func deletePerson(_ name: String) { people[name] = nil; persistPeople() }

    // MARK: - AI prompt history

    /// Recent "Edit with AI" prompts, newest first — shown in the AI edit screen so
    /// a past prompt can be dropped back into the prompt box with a tap. Deduped
    /// case-insensitively (reusing a prompt moves it to the top), capped at 50.
    var aiPromptHistory: [String] = UserDefaults.standard.stringArray(forKey: "photoBrowser.aiPromptHistory") ?? []
    /// Hearted prompts — a subset of the history the user wants to find again. Never evicted by
    /// the 50-prompt cap (the oldest *unhearted* ones go first), and listed under their own filter.
    var favoriteAIPrompts: Set<String> = Set(UserDefaults.standard.stringArray(forKey: "photoBrowser.aiPromptFavorites") ?? [])
    func isFavoriteAIPrompt(_ text: String) -> Bool { favoriteAIPrompts.contains(text) }
    func toggleFavoriteAIPrompt(_ text: String) {
        if favoriteAIPrompts.contains(text) { favoriteAIPrompts.remove(text) } else { favoriteAIPrompts.insert(text) }
        UserDefaults.standard.set(Array(favoriteAIPrompts), forKey: "photoBrowser.aiPromptFavorites")
    }
    func recordAIPrompt(_ text: String) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        // Reusing a hearted prompt under different casing keeps the heart on the new spelling.
        let wasFavorite = aiPromptHistory.contains { $0.caseInsensitiveCompare(trimmed) == .orderedSame && favoriteAIPrompts.contains($0) }
        for old in aiPromptHistory where old.caseInsensitiveCompare(trimmed) == .orderedSame { favoriteAIPrompts.remove(old) }
        aiPromptHistory.removeAll { $0.caseInsensitiveCompare(trimmed) == .orderedSame }
        aiPromptHistory.insert(trimmed, at: 0)
        if wasFavorite { favoriteAIPrompts.insert(trimmed) }
        // Cap at 50, dropping the oldest prompts that aren't hearted; hearted ones always stay.
        var excess = aiPromptHistory.count - 50
        if excess > 0 {
            for i in aiPromptHistory.indices.reversed() where excess > 0 && !favoriteAIPrompts.contains(aiPromptHistory[i]) {
                aiPromptHistory.remove(at: i); excess -= 1
            }
        }
        UserDefaults.standard.set(aiPromptHistory, forKey: "photoBrowser.aiPromptHistory")
        UserDefaults.standard.set(Array(favoriteAIPrompts), forKey: "photoBrowser.aiPromptFavorites")
    }
    func deleteAIPrompt(_ text: String) {
        aiPromptHistory.removeAll { $0 == text }
        favoriteAIPrompts.remove(text)
        UserDefaults.standard.set(aiPromptHistory, forKey: "photoBrowser.aiPromptHistory")
        UserDefaults.standard.set(Array(favoriteAIPrompts), forKey: "photoBrowser.aiPromptFavorites")
    }
    func deleteAIPrompts(at offsets: IndexSet) {
        for i in offsets { favoriteAIPrompts.remove(aiPromptHistory[i]) }
        aiPromptHistory.remove(atOffsets: offsets)
        UserDefaults.standard.set(aiPromptHistory, forKey: "photoBrowser.aiPromptHistory")
        UserDefaults.standard.set(Array(favoriteAIPrompts), forKey: "photoBrowser.aiPromptFavorites")
    }

    // MARK: - AI-generated images

    var aiGeneratedPaths: Set<String> = Library.migrateBulk("aiGenerated", legacyKey: "photoBrowser.aiGenerated") {
        Set(UserDefaults.standard.stringArray(forKey: $0) ?? [])
    }
    /// What produced an AI image — the model and the exact prompt — so the info panel can
    /// show them and search can match on them. Path-keyed like captions; JSON in UserDefaults.
    struct AIGenInfo: Codable, Sendable, Hashable { var model: String; var prompt: String }
    var aiGenerations: [String: AIGenInfo] = {
        guard let data = FilePrefs.shared.data(forKey: "photoBrowser.aiGenerations"),
              let m = try? JSONDecoder().decode([String: AIGenInfo].self, from: data) else { return [:] }
        return m
    }()
    private func persistAIGenerations() {
        if let data = try? JSONEncoder().encode(aiGenerations) {
            FilePrefs.shared.set(data, forKey: "photoBrowser.aiGenerations")
        }
    }
    func aiGeneration(for url: URL) -> AIGenInfo? { aiGenerations[url.path] }

    func markAIGenerated(_ url: URL, model: String? = nil, prompt: String? = nil) {
        aiGeneratedPaths.insert(url.path)
        scheduleBulkSave(aiGeneratedPaths, "aiGenerated")
        if let model, let prompt {
            let p = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
            if !model.isEmpty || !p.isEmpty {
                aiGenerations[url.path] = AIGenInfo(model: model, prompt: p)
                persistAIGenerations()
            }
        }
        labelsVersion += 1
    }
    func isAIGenerated(_ url: URL) -> Bool { aiGeneratedPaths.contains(url.path) }

    // MARK: - Edited in-app

    /// Paths of files produced by the in-app photo editor, so a folder can filter to "Edited" items.
    var editedInAppPaths: Set<String> = Library.migrateBulk("editedInApp", legacyKey: "photoBrowser.editedInApp") {
        Set(UserDefaults.standard.stringArray(forKey: $0) ?? [])
    }
    func markEditedInApp(_ url: URL) {
        editedInAppPaths.insert(url.path)
        // Off-main: this set grows with every edit, and re-encoding it inline on
        // each save eventually hitched the UI.
        let snapshot = editedInAppPaths
        Self.persistQueue.async { Self.saveBulk(snapshot, "editedInApp") }
        labelsVersion += 1
    }
    func isEditedInApp(_ url: URL) -> Bool { editedInAppPaths.contains(url.path) }

    // MARK: - taylorpictures.net downloaded albums

    /// Coppermine album ids already downloaded, so the browser can mark them.
    var downloadedTaylorAlbums: Set<Int> = Set((UserDefaults.standard.array(forKey: "photoBrowser.tpDownloaded") as? [Int]) ?? [])
    func markTaylorAlbumDownloaded(_ id: Int) {
        guard downloadedTaylorAlbums.insert(id).inserted else { return }
        UserDefaults.standard.set(Array(downloadedTaylorAlbums), forKey: "photoBrowser.tpDownloaded")
    }
    /// Several at once — the albums the folder's shared record (`TaylorRecord`) lists.
    func markTaylorAlbumsDownloaded(_ ids: Set<Int>) {
        let fresh = ids.subtracting(downloadedTaylorAlbums)
        guard !fresh.isEmpty else { return }
        downloadedTaylorAlbums.formUnion(fresh)
        UserDefaults.standard.set(Array(downloadedTaylorAlbums), forKey: "photoBrowser.tpDownloaded")
    }
    func isTaylorAlbumDownloaded(_ id: Int) -> Bool { downloadedTaylorAlbums.contains(id) }

    // MARK: - Frame folders + Tinder-style clean up

    /// Folders produced by "Export All Frames" — "Start Clean Up" appears only here.
    var framesFolders: Set<String> = Set(FilePrefs.shared.stringArray(forKey: "photoBrowser.framesFolders") ?? [])
    func markFramesFolder(_ url: URL) {
        guard framesFolders.insert(url.path).inserted else { return }
        FilePrefs.shared.set(Array(framesFolders), forKey: "photoBrowser.framesFolders")
    }
    func isFramesFolder(_ url: URL) -> Bool { framesFolders.contains(url.path) }

    // MARK: - Background activities (long jobs the user can navigate away from)

    /// A running background job — shown as a progress pill app-wide (see ContentView) so the user
    /// can keep browsing while frame exports / Instagram downloads run. Multiple can run at once.
    struct Activity: Identifiable, Sendable {
        let id = UUID()
        var title: String
        var status: String = ""
        var fraction: Double = 0          // 0…1, or <0 for indeterminate (spinner only)
        var cancellable = false           // shows Stop in the activities sheet (see `cancelActivity`)
        var stopping = false
    }
    var activities: [Activity] = []

    /// Something that needs reading: a failed or partly failed job, or a result the user must act on.
    /// Shown one at a time as an alert titled with what it's about. Successes are toasts instead —
    /// they don't need an OK.
    struct Notice: Identifiable, Sendable {
        let id = UUID()
        let title: String
        let message: String
        var opensSettings = false         // offer "Open Settings" (a permission is off)
    }
    var notices: [Notice] = []
    func postNotice(_ title: String, _ message: String, opensSettings: Bool = false) {
        notices.append(Notice(title: title, message: message, opensSettings: opensSettings))
    }
    func dismissNotice() { if !notices.isEmpty { notices.removeFirst() } }

    /// A short confirmation at the bottom of the screen that goes away by itself.
    struct Toast: Identifiable, Equatable, Sendable {
        let id = UUID()
        let text: String
    }
    var toast: Toast?
    func showToast(_ text: String) {
        let t = Toast(text: text)
        toast = t
        UIAccessibility.post(notification: .announcement, argument: text)   // VoiceOver hears it too
        let seconds = min(6, 2.2 + Double(text.count) * 0.03)     // longer messages stay a little longer
        Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
            if self?.toast?.id == t.id { self?.toast = nil }
        }
    }

    /// Whether a finished job's message reports a problem (then it's a notice, else a toast).
    nonisolated static func readsAsFailure(_ text: String) -> Bool {
        let t = text.lowercased()
        return ["failed", "couldn’t", "couldn't", "can’t", "can't", "error", "not enough", "denied"]
            .contains { t.contains($0) }
    }

    /// Queued upscales (see `UpscaleQueue.swift`): one batch runs at a time, as an activity.
    @ObservationIgnored var upscaleJobs: [UpscaleJob] = []
    @ObservationIgnored var upscaleRunning = false

    @discardableResult
    func beginActivity(_ title: String, indeterminate: Bool = false, cancellable: Bool = false) -> UUID {
        let a = Activity(title: title, fraction: indeterminate ? -1 : 0, cancellable: cancellable)
        activities.append(a)
        return a.id
    }

    @ObservationIgnored private var cancelledActivities: Set<UUID> = []
    /// Asks a cancellable activity to stop; the job checks `isActivityCancelled` between items and
    /// finishes the one in hand.
    func cancelActivity(_ id: UUID) {
        guard let i = activities.firstIndex(where: { $0.id == id }), activities[i].cancellable else { return }
        cancelledActivities.insert(id)
        activities[i].stopping = true
        activities[i].status = "Stopping after this item…"
    }
    func isActivityCancelled(_ id: UUID) -> Bool { cancelledActivities.contains(id) }
    func setActivity(_ id: UUID, status: String? = nil, fraction: Double? = nil) {
        guard let i = activities.firstIndex(where: { $0.id == id }) else { return }
        if let status { activities[i].status = status }
        if let fraction { activities[i].fraction = fraction }
    }
    /// Ends an activity. Its result is a toast, or — when it reports a problem — a notice titled
    /// with the job's name, so it says what didn't finish.
    func endActivity(_ id: UUID, result: String? = nil) {
        let title = activities.first(where: { $0.id == id })?.title
        activities.removeAll { $0.id == id }
        cancelledActivities.remove(id)
        guard let result else { return }
        if Self.readsAsFailure(result) { postNotice(title ?? "Didn’t Finish", result) }
        else { showToast(result) }
    }

    /// Exports every (or every Nth) frame of `entry` into a folder beside it, app-wide so the user
    /// can navigate around while it runs. `fps` of 0 means every frame.
    func startFrameExport(of entry: Entry, name: String, fps: Double, standardRange: Bool = FileActions.framesStandardRange) {
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        let label = trimmed.isEmpty ? (entry.url.deletingPathExtension().lastPathComponent + " Frames") : trimmed
        let id = beginActivity("Exporting frames")
        setActivity(id, status: label)
        let bg = BackgroundTaskHolder(); bg.begin(name: "Export All Frames")
        Task {
            let (folder, count, firstFrame, note) = await FileActions.exportAllFrames(
                of: entry.url, folderName: name, requestedFPS: fps, standardRange: standardRange) { p in
                Task { @MainActor in self.setActivity(id, fraction: p) }
            }
            if count > 0, let folder {
                markFramesFolder(folder)
                if let firstFrame, let cover = UIImage(contentsOfFile: firstFrame.path) { setCover(cover, for: folder) }
            }
            endActivity(id, result: count > 0
                ? "Exported \(count) frame\(count == 1 ? "" : "s") to “\(folder?.lastPathComponent ?? "Frames")”."
                : "Couldn’t export frames — " + (note ?? "unknown reason."))
            contentDidChange()
            bg.end()
        }
    }

    // MARK: - Edit with AI (app-wide, background)

    /// One "Edit with AI" job. Held app-wide so generation runs in the background while the user
    /// browses; a completed job's results are shown when the user taps the completion notification,
    /// which reopens the Edit-with-AI UI on the original photo.
    struct AIEditJob: Identifiable {
        let id = UUID()
        let target: AISaveTarget   // where kept results save: over a source photo (edit) or into a folder (create)
        let folder: URL            // folder the completion notification navigates back to
        let entry: Entry?          // the source photo (edit); nil for Create with AI
        let prompt: String
        let modelLabel: String     // built-in model name or tune title, for result metadata
        var results: [Data] = []
    }

    /// Shared tune list for the AI pickers, cached briefly so opening the sheets doesn't refetch.
    @ObservationIgnored private var aiTunesCache: [AIExtend.AstriaTune]?
    @ObservationIgnored private var aiTunesFetchedAt: Date?
    var creatingTune = false

    /// The account's Astria tunes for the Edit/Create pickers (cached ~2 min; `force` refetches).
    func loadAITunes(force: Bool = false) async -> [AIExtend.AstriaTune] {
        if !force, let cache = aiTunesCache, let at = aiTunesFetchedAt, Date().timeIntervalSince(at) < 120 {
            return cache
        }
        // Instant reference tunes the app makes for Edit/Create references aren't subjects to pick.
        let tunes = await AIExtend.listTunes().filter { !$0.title.hasPrefix(AIExtend.referenceTitlePrefix) }
        aiTunesCache = tunes; aiTunesFetchedAt = Date()
        return tunes
    }

    /// Completed jobs by id — a tapped notification looks its results up here. In-memory for the
    /// session; if the app is killed before the user reviews, `resumePendingAIEdits` recovers the
    /// finished images from Astria on the next launch (see `PendingAstriaJob`).
    @ObservationIgnored private var completedAIEdits: [UUID: AIEditJob] = [:]

    /// Shows a finished job's results for review, presented with UIKit on whatever is top-most.
    /// The previous SwiftUI `.sheet` on the root view silently failed to appear whenever the viewer's
    /// full-screen cover (or any other modal) was up — which is exactly when most edits are started
    /// and finish — leaving finished images stranded in memory: a major "nothing came back" cause.
    private func showAIResults(_ job: AIEditJob, note: String? = nil) {
        let jobID = job.id.uuidString
        guard aiJobsUnderReview.insert(jobID).inserted else { return }   // already on screen
        ModalPresenter.present(
            AIResultsView(target: job.target, results: job.results, model: job.modelLabel, prompt: job.prompt,
                          note: note, jobID: jobID)
                .environment(self),
            modalInPresentation: true)
    }

    /// Job ids whose results sheet is currently on screen (a notification tap must not stack a
    /// second copy, and a foreground recovery pass must not re-save what's being reviewed).
    @ObservationIgnored private var aiJobsUnderReview: Set<String> = []

    /// The review (Keep/Delete) of a job's results is over — only now is its recovery record
    /// dropped. Until then the record stays, so if the app is killed with the results still on
    /// screen (or before they were ever shown), the next pass re-fetches them from Astria and
    /// saves them to the "AI" folder instead of losing them with the process.
    func aiReviewFinished(jobID: String) {
        aiJobsUnderReview.remove(jobID)
        activeAIJobIDs.remove(jobID)
        removePendingAstria(jobID: jobID)
        if let uuid = UUID(uuidString: jobID) { completedAIEdits.removeValue(forKey: uuid) }
    }

    /// After AI results are reviewed (kept or discarded), reopen the creator that produced them,
    /// pre-filled from its saved run settings, so the user can immediately run again. Same top-most
    /// presentation as the results (a root sheet would fail under the viewer for the same reason).
    func reopenCreator(after target: AISaveTarget) {
        switch target {
        case .create(let folder):
            ModalPresenter.present(AICreateView(folder: folder).environment(self))
        case .edit(let original):
            let vals = try? original.resourceValues(forKeys: [.fileSizeKey, .contentModificationDateKey])
            let entry = Entry(url: original, name: original.lastPathComponent,
                              kind: classify(url: original, isDirectory: false),
                              size: Int64(vals?.fileSize ?? 0), modified: vals?.contentModificationDate ?? Date())
            ModalPresenter.present(AIEditView(entry: entry).environment(self))
        }
    }

    /// A durable record of an in-flight Astria prompt, persisted the moment Astria accepts it. Astria
    /// keeps the finished images server-side, so even if iOS kills the app mid-generation (the job is
    /// minutes long and the user navigates away), a later pass re-polls this prompt id and saves the
    /// result — the fix for "Astria completed the images but the app never got them". Covers both
    /// Edit (`originalPath` set) and Create (`isCreate`); the optional fields are absent on records
    /// written by older builds and default sensibly.
    private struct PendingAstriaJob: Codable {
        var jobID: String
        var promptID: Int
        var tune: Int
        var originalPath: String
        var folderPath: String
        var prompt: String
        var model: String
        var startedAt: Double
        var count: Int?          // images requested — lets recovery wait for the whole batch
        var isCreate: Bool?      // Create with AI (save into the folder) vs Edit (beside the original)
        var attempts: Int?       // recovery passes spent on this job so far (every pass counts)
        var lastAttemptAt: Double?   // when the last recovery pass ran — passes are rate-limited per job
    }
    private static let pendingAstriaKey = "photoBrowser.pendingAstria"
    private func loadPendingAstria() -> [PendingAstriaJob] {
        guard let d = UserDefaults.standard.data(forKey: Self.pendingAstriaKey),
              let list = try? JSONDecoder().decode([PendingAstriaJob].self, from: d) else { return [] }
        return list
    }
    private func savePendingAstria(_ list: [PendingAstriaJob]) {
        UserDefaults.standard.set((try? JSONEncoder().encode(list)) ?? Data(), forKey: Self.pendingAstriaKey)
        pendingAIJobCount = list.count
    }

    /// How many Astria jobs the app is still waiting to finish (Settings shows it, with a way to
    /// stop waiting). Mirrors the persisted record list.
    var pendingAIJobCount: Int = 0

    /// Settings → "Stop Waiting": forget every unfinished Astria job. Nothing is deleted on
    /// Astria's side — the images, if they ever finish, stay in the account and can be saved from
    /// the Astria.ai Browser. This is the user's off switch for a job they've stopped caring about.
    func cancelPendingAIJobs() {
        for p in loadPendingAstria() { AINotifications.cancelFallback(jobID: p.jobID) }
        savePendingAstria([])
    }
    private func addPendingAstria(_ job: PendingAstriaJob) {
        var l = loadPendingAstria(); l.removeAll { $0.jobID == job.jobID }; l.append(job); savePendingAstria(l)
    }
    private func removePendingAstria(jobID: String) {
        var l = loadPendingAstria(); l.removeAll { $0.jobID == jobID }; savePendingAstria(l)
    }
    private func hasPendingAstria(jobID: String) -> Bool {
        loadPendingAstria().contains { $0.jobID == jobID }
    }

    /// Jobs whose generation is being polled by *this* process, by job id. A recovery pass skips them
    /// (their own Task finishes and clears the record), so the launch/foreground passes can never
    /// double-poll — or double-save — a live job.
    @ObservationIgnored private var activeAIJobIDs: Set<String> = []
    /// Job ids a recovery pass is currently finishing, so overlapping passes don't collide.
    @ObservationIgnored private var recoveringAIJobIDs: Set<String> = []
    @ObservationIgnored private var aiRecoveryRetryScheduled = false
    /// Recovery passes spent on one job before it's abandoned. Every pass counts — a timeout, a
    /// lost network, images that came back but couldn't be written (drive unplugged) — so no
    /// failure mode can loop. The old code only counted timeouts: a job whose drive was away
    /// re-downloaded its images and failed to save them every two minutes, for six hours.
    private static let maxAIRecoveryAttempts = 4
    /// A job still unfinished this long after it started is stuck (Astria generations take minutes,
    /// not hours). Abandoned quietly: anything Astria did produce is still in the account and shows
    /// up in the Astria.ai Browser, so nothing is lost by letting go.
    private static let maxAIJobAge: TimeInterval = 2 * 3600
    /// Minimum gap between two recovery passes on the same job. A pass happens on launch/foreground,
    /// so without this every quick app switch re-polled every pending job.
    private static let aiRecoveryCooldown: TimeInterval = 10 * 60
    /// How many polls a recovery pass spends before giving the job back (≈90 s at the adaptive
    /// cadence). A recovery pass is housekeeping: if the prompt isn't done yet it checks again
    /// later rather than keeping a "Finishing AI images" pill up for 25 minutes.
    private static let aiRecoveryPollTicks = 30

    /// Routes a tapped AI notification back into the app (see `presentAIResult`). Call once at launch.
    func configureAINotificationRouting() {
        AINotifications.tapHandler = { [weak self] jobID, folderPath in
            self?.presentAIResult(jobID: jobID, folderPath: folderPath)
        }
    }

    /// The `onPrompt` callback for a job: persists its recovery record the moment Astria accepts the
    /// prompt. Only Sendable primitives cross into the callback; the record is built on the main actor.
    private func pendingRecorder(for job: AIEditJob, tune: Int, count: Int) -> @Sendable (Int) -> Void {
        let jobID = job.id.uuidString, isCreate = job.entry == nil
        let originalPath = job.entry?.url.path ?? "", folderPath = job.folder.path
        let promptText = job.prompt, model = job.modelLabel
        let startedAt = Date().timeIntervalSince1970
        return { [weak self] promptID in
            Task { @MainActor in
                if !isCreate { self?.noteAstriaPromptSource(promptID, original: originalPath) }
                self?.addPendingAstria(PendingAstriaJob(jobID: jobID, promptID: promptID, tune: tune,
                                                        originalPath: originalPath, folderPath: folderPath,
                                                        prompt: promptText, model: model, startedAt: startedAt,
                                                        count: count, isCreate: isCreate, attempts: 0))
            }
        }
    }

    /// The poll-tick callback for a job: keeps the suspended-app fallback alert pushed out (it only
    /// fires if this process stops ticking) and shows real progress on the pill.
    private func heartbeatRelay(_ live: AIProgressActivity, activityID: UUID, count: Int) -> @Sendable (Int, Int?) -> Void {
        return { [weak self] ready, expected in
            Task { @MainActor in
                live.heartbeat()
                let total = expected ?? count
                let status = ready > 0
                    ? "\(ready) of \(total) image\(total == 1 ? "" : "s") ready — downloading…"
                    : "Generating \(total) image\(total == 1 ? "" : "s") with Astria…"
                self?.setActivity(activityID, status: status)
            }
        }
    }

    /// Runs `resumePendingAIEdits` once, a little later (coalesced) — only after an in-process wait
    /// gave up while Astria kept working. Recovery passes never schedule themselves again: the
    /// next one happens when the user next opens the app, subject to the per-job cooldown.
    private func scheduleAIRecoveryRetry(after seconds: TimeInterval) {
        guard !aiRecoveryRetryScheduled else { return }
        aiRecoveryRetryScheduled = true
        Task {
            try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
            aiRecoveryRetryScheduled = false
            resumePendingAIEdits()
        }
    }

    /// Finishes Astria jobs this process isn't polling: ones whose app was killed mid-generation, and
    /// ones whose in-process wait gave up (poll budget / lost network) while Astria kept working.
    /// Astria keeps the finished images, so each record is re-polled and the images saved straight
    /// into the "AI" folder (no live review session survives a relaunch), then the ready alert fires
    /// — tapping it lands in that folder.
    ///
    /// Idempotent and free when nothing is pending, so it runs at launch, on **every return to the
    /// foreground** (a suspended app's job resumes exactly when the user comes back, not only after
    /// a relaunch — the old launch-only pass left "timed out" jobs stranded until the next cold
    /// start), on a notification tap, and once shortly after an in-process failure.
    ///
    /// **It is quiet and it is bounded.** The one thing it may announce is success (images saved).
    /// Everything else — the prompt isn't done yet, no network, the drive isn't plugged in, Astria
    /// failed the prompt, the job is abandoned — happens silently: no alert, no pop-up. Each job
    /// gets at most one pass per `aiRecoveryCooldown`, at most `maxAIRecoveryAttempts` passes in
    /// total, each pass polls for ~90 s at most, and a job older than `maxAIJobAge` is dropped
    /// unexamined. A pass never schedules another pass. (The previous version re-polled every job
    /// on every foreground, retried every two minutes within a session, never counted a failed
    /// save as an attempt, and posted an alert and a pop-up on every failure — the "it keeps
    /// retrying hours later and the pop-up is annoying" report.) Settings shows the pending count
    /// with a "Stop Waiting" button (`cancelPendingAIJobs`) for a job the user has given up on.
    func resumePendingAIEdits() {
        let now = Date().timeIntervalSince1970
        var list = loadPendingAstria()
        // Age out stuck jobs and drop ones that have used up their passes — silently.
        let dropped = list.filter { now - $0.startedAt >= Self.maxAIJobAge || ($0.attempts ?? 0) >= Self.maxAIRecoveryAttempts }
        if !dropped.isEmpty {
            for p in dropped { AINotifications.cancelFallback(jobID: p.jobID) }
            list.removeAll { p in dropped.contains { $0.jobID == p.jobID } }
        }
        savePendingAstria(list)     // also refreshes `pendingAIJobCount`

        let fm = FileManager.default
        for p in list {
            let jobID = p.jobID
            guard !activeAIJobIDs.contains(jobID), !recoveringAIJobIDs.contains(jobID) else { continue }
            // Rate limit per job: a quick app switch must not re-poll everything.
            if let last = p.lastAttemptAt, now - last < Self.aiRecoveryCooldown { continue }
            // Nowhere to save to (drive unplugged / folder gone): don't spend a pass, don't show a
            // pill — wait for a foreground when the folder is reachable. The age limit still applies.
            guard fm.fileExists(atPath: p.folderPath) else { continue }

            // The pass is counted before it runs, so a kill mid-pass still counts.
            var l = loadPendingAstria()
            if let i = l.firstIndex(where: { $0.jobID == jobID }) {
                l[i].attempts = (l[i].attempts ?? 0) + 1
                l[i].lastAttemptAt = now
                savePendingAstria(l)
            }
            recoveringAIJobIDs.insert(jobID)

            let folderURL = URL(fileURLWithPath: p.folderPath)
            let originalURL: URL? = (p.isCreate == true || p.originalPath.isEmpty) ? nil : URL(fileURLWithPath: p.originalPath)
            let modelRaw = p.model, promptText = p.prompt
            let promptID = p.promptID, tune = p.tune, count = p.count
            let activityID = beginActivity("Finishing AI images", indeterminate: true)
            setActivity(activityID, status: "Checking Astria for “\(folderURL.lastPathComponent)”…")
            let bg = BackgroundTaskHolder(); bg.begin(name: "AI Recovery")
            // No "paused" reminder for a recovery pass: the user didn't just start this job.
            let live = AIProgressActivity()
            Task {
                let result = await AIExtend.resumePrompt(promptID: promptID, tune: tune, expected: count,
                                                         maxTicks: Self.aiRecoveryPollTicks,
                                                         heartbeat: heartbeatRelay(live, activityID: activityID, count: count ?? 1))
                recoveringAIJobIDs.remove(jobID)
                endActivity(activityID)
                // The background window stays open until the images are *on the drive*. Ending it
                // before the saves (as this used to) let iOS suspend the app mid-write into a freshly
                // created "AI" folder — on exFAT that is a torn directory the next fsck has to repair.
                defer { bg.end() }
                switch result {
                case .success(let data):
                    let savedURLs = await Task.detached(priority: .utility) { () -> [URL] in
                        var urls: [URL] = []
                        for d in data {
                            let url: URL?
                            if let originalURL {
                                url = await AIExtend.saveToAIFolder(d, basedOn: originalURL, model: modelRaw, prompt: promptText)
                            } else {
                                url = await AIExtend.saveGeneratedToFolder(d, in: folderURL, model: modelRaw, prompt: promptText)
                            }
                            if let url { urls.append(url) }
                        }
                        return urls
                    }.value
                    let saved = savedURLs.count
                    // Like a result kept from the review: marked as AI (badge, model and prompt) and,
                    // for an edit, carrying the original photo's tags.
                    for url in savedURLs { markAIGenerated(url, model: modelRaw, prompt: promptText) }
                    if let originalURL { copyTags(savedURLs.map { (from: originalURL, to: $0) }) }
                    if saved > 0 {
                        removePendingAstria(jobID: jobID)
                        contentDidChange(under: folderURL)
                        var msg = "\(saved) AI image\(saved == 1 ? "" : "s") saved to the “AI” folder in “\(folderURL.lastPathComponent)”."
                        if let count, saved < count { msg += " (Astria returned \(saved) of \(count).)" }
                        live.finish(success: true, message: msg, jobID: jobID, folderPath: folderURL.path)
                        showToast(msg)
                    } else {
                        // Images came back but none could be written. The pass is already counted;
                        // the record stays for a later foreground (up to the attempt/age limits).
                        live.finish(success: false, message: "", notify: false)
                    }
                case .failure(let err) where isRetryableAIError(err):
                    // Astria may still be working, or we were offline. Nothing to say; the next
                    // foreground after the cooldown checks again, until the attempts run out.
                    live.finish(success: false, message: "", notify: false)
                case .failure:
                    // Astria reported the prompt failed (moderation etc.) or rejected the request:
                    // terminal. Dropped quietly — the user saw the failure when it happened, or the
                    // job is long stale; a fresh pop-up about it helps nobody.
                    removePendingAstria(jobID: jobID)
                    live.finish(success: false, message: "", notify: false)
                }
            }
        }
    }

    /// Starts an "Edit with AI" generation app-wide so the user can navigate away while it runs — a
    /// progress pill shows it working, and on completion the results are shown for review (and a
    /// notification fires; tap → the results). Mirrors the frame-export pattern (activity pill +
    /// best-effort background window).
    /// `negativePrompt`, when given, is appended to the prompt as free text ("Negative Prompt: …",
    /// see `AIExtend.composePrompt`). The history keeps the bare prompt; the job (and the saved
    /// files' provenance) carry the full text Astria saw.
    /// `referenceURLs` are extra photos (from the drive) the model should draw on — encoded to
    /// JPEG off the main actor like the source and sent as reference images.
    func startAIEdit(entry: Entry, prompt: String, negativePrompt: String? = nil, referenceURLs: [URL] = [],
                     promptPrefix: String = "",
                     count: Int, tune: Int, modelLabel: String, token: String?, supportsResolution: Bool = true,
                     resolution: AIExtend.OutputResolution, aspect: AIExtend.OutputAspect) {
        recordAIPrompt(prompt)      // history, newest first (the raw prompt, not any <lora:…> prefix)
        let userPrompt = AIExtend.composePrompt(prompt, negative: negativePrompt)
        let composedPrompt = promptPrefix.isEmpty ? userPrompt : promptPrefix + userPrompt
        let job = AIEditJob(target: .edit(original: entry.url), folder: entry.url.deletingLastPathComponent(),
                            entry: entry, prompt: userPrompt, modelLabel: modelLabel)
        let (activityID, bg, live) = beginAIJob(job: job, title: "Editing with AI", label: "AI Edit", count: count)
        let url = entry.url
        Task {
            // `.utility` (not `.userInitiated`): the tone-map + JPEG re-encode is CPU-heavy, and when
            // several AI edits are kicked off at once it must yield to scrolling/thumbnailing. The
            // generation that follows is all async network waiting anyway, so a slightly later start
            // costs nothing perceptible.
            guard let prep = await Task.detached(priority: .utility, operation: {
                AIExtend.uploadJPEG(of: url, maxPixel: resolution.uploadLongSide)
            }).value else {
                deliverAIResult(.failure(.badImage), job: job, count: count,
                                activityID: activityID, bg: bg, live: live, label: "AI edit")
                return
            }
            let references = await Self.encodeReferences(referenceURLs)
            setActivity(activityID, status: "Uploading the photo to Astria…")
            let notes = AINoteBox()
            let result = await AIExtend.generate(tune: tune, token: token, prompt: composedPrompt, imageData: prep.data,
                                                 references: references,
                                                 referenceNote: { notes.text = $0 },
                                                 count: count, width: prep.width, height: prep.height,
                                                 aspect: aspect.ratio,
                                                 resolutionTier: supportsResolution ? resolution.tier : nil,
                                                 onPrompt: pendingRecorder(for: job, tune: tune, count: count),
                                                 heartbeat: heartbeatRelay(live, activityID: activityID, count: count))
            deliverAIResult(result, job: job, count: count, activityID: activityID, bg: bg, live: live,
                            label: "AI edit", extraNote: notes.text)
        }
    }

    /// Creates a brand-new image from a text prompt (no source photo) — "Create with AI". Runs
    /// app-wide like Edit; kept results save into an "AI" subfolder of `folder`. Persisted for
    /// recovery exactly like Edit (it used not to be — a Create job killed mid-generation was lost).
    func startAICreate(folder: URL, prompt: String, negativePrompt: String? = nil, referenceURLs: [URL] = [],
                       promptPrefix: String = "",
                       count: Int, tune: Int, modelLabel: String, token: String?, supportsResolution: Bool = true,
                       resolution: AIExtend.OutputResolution, aspect: AIExtend.OutputAspect) {
        recordAIPrompt(prompt)
        let userPrompt = AIExtend.composePrompt(prompt, negative: negativePrompt)
        let composedPrompt = promptPrefix.isEmpty ? userPrompt : promptPrefix + userPrompt
        let job = AIEditJob(target: .create(folder: folder), folder: folder, entry: nil,
                            prompt: userPrompt, modelLabel: modelLabel)
        let (activityID, bg, live) = beginAIJob(job: job, title: "Creating with AI", label: "AI Create", count: count)
        // Text2img needs a concrete shape (there's no source to keep) — "Original"/nil defaults to 1:1.
        let ratio = aspect.ratio ?? "1:1"
        Task {
            let references = await Self.encodeReferences(referenceURLs)
            if !references.isEmpty { setActivity(activityID, status: "Preparing \(references.count) reference image\(references.count == 1 ? "" : "s") on Astria…") }
            let notes = AINoteBox()
            let result = await AIExtend.generate(tune: tune, token: token, prompt: composedPrompt, imageData: nil,
                                                 references: references,
                                                 referenceNote: { notes.text = $0 },
                                                 count: count, width: nil, height: nil,
                                                 aspect: ratio,
                                                 resolutionTier: supportsResolution ? resolution.tier : nil,
                                                 onPrompt: pendingRecorder(for: job, tune: tune, count: count),
                                                 heartbeat: heartbeatRelay(live, activityID: activityID, count: count))
            deliverAIResult(result, job: job, count: count, activityID: activityID, bg: bg, live: live,
                            label: "AI create", extraNote: notes.text)
        }
    }

    /// Carries a note out of `AIExtend.generate`'s background callback (e.g. "references were left
    /// out") to the results screen.
    nonisolated final class AINoteBox: @unchecked Sendable {
        private let lock = NSLock()
        private var value: String?
        var text: String? {
            get { lock.withLock { value } }
            set { lock.withLock { value = newValue } }
        }
    }

    /// Reference photos → upload JPEGs (≤ 2048 px, EXIF orientation baked in), off the main actor,
    /// a few at a time, each keyed by `path|mtime|size` so the Astria reference tune made from it is
    /// reused next time (an edited photo gets a fresh one). A file that can't be read is left out.
    private static func encodeReferences(_ urls: [URL]) async -> [AIExtend.ReferenceImage] {
        guard !urls.isEmpty else { return [] }
        return await Task.detached(priority: .utility) { () -> [AIExtend.ReferenceImage] in
            @Sendable func encode(_ u: URL) -> AIExtend.ReferenceImage? {
                guard let data = AIExtend.uploadJPEG(of: u, maxPixel: 2048)?.data else { return nil }
                let rv = try? u.resourceValues(forKeys: [.contentModificationDateKey, .fileSizeKey])
                let mtime = Int(rv?.contentModificationDate?.timeIntervalSince1970 ?? 0)
                return AIExtend.ReferenceImage(data: data, key: "\(u.path)|\(mtime)|\(rv?.fileSize ?? 0)",
                                               title: u.lastPathComponent)
            }
            var out = [AIExtend.ReferenceImage?](repeating: nil, count: urls.count)
            await withTaskGroup(of: (Int, AIExtend.ReferenceImage?).self) { group in
                var it = urls.enumerated().makeIterator()
                for _ in 0..<4 { if let (i, u) = it.next() { group.addTask { (i, encode(u)) } } }
                for await (i, r) in group {
                    out[i] = r
                    if let (j, u) = it.next() { group.addTask { (j, encode(u)) } }
                }
            }
            return out.compactMap { $0 }
        }.value
    }

    /// Trains a new Astria LoRA tune from `imageURLs` (drive photos), app-wide. The tune shows up in
    /// the Edit/Create pickers once training finishes (polled here; it also lands on its own later).
    func startCreateTune(title: String, subject: String, token: String, branch: String?, baseTuneID: Int?,
                         modelType: String, imageURLs: [URL]) {
        guard !creatingTune, !imageURLs.isEmpty else { return }
        creatingTune = true
        let id = beginActivity("Training AI Tune", indeterminate: true)
        setActivity(id, status: "Uploading \(imageURLs.count) training image\(imageURLs.count == 1 ? "" : "s")…")
        let bg = BackgroundTaskHolder(); bg.begin(name: "AI Tune Training")
        Task {
            defer { creatingTune = false; bg.end() }
            let images: [Data] = await Task.detached(priority: .utility) {
                imageURLs.compactMap { AIExtend.uploadJPEG(of: $0, maxPixel: 1024)?.data }
            }.value
            guard !images.isEmpty else { endActivity(id, result: "Couldn’t read the training images."); return }
            setActivity(id, status: "Submitting to Astria…")
            switch await AIExtend.createTune(title: title, name: subject, token: token,
                                             branch: branch, baseTuneID: baseTuneID,
                                             modelType: modelType, images: images) {
            case .failure(let err):
                endActivity(id, result: "Tune training failed — \(aiErrorMessage(err))")
            case .success(let tuneID):
                setActivity(id, status: "Training “\(title)” — this can take several minutes…")
                let ready = await AIExtend.waitForTune(id: tuneID, minutes: 30)
                aiTunesCache = nil       // refresh the pickers so the new tune appears
                endActivity(id, result: ready
                    ? "AI tune “\(title)” is ready — pick it in Edit or Create with AI."
                    : "AI tune “\(title)” is still training on Astria; it'll appear in the tune list once done.")
            }
        }
    }

    /// Shared setup for an app-wide AI generation job: the activity pill + background window + live
    /// activity + the suspended-app fallback alert, and the job marked live in this process so a
    /// recovery pass leaves it alone. Returns the handles the caller finishes with `deliverAIResult`.
    private func beginAIJob(job: AIEditJob, title: String, label: String, count: Int)
        -> (activityID: UUID, bg: BackgroundTaskHolder, live: AIProgressActivity) {
        let activityID = beginActivity(title, indeterminate: true)
        setActivity(activityID, status: "Generating \(count) image\(count == 1 ? "" : "s") with Astria…")
        let bg = BackgroundTaskHolder(); bg.begin(name: label)
        let live = AIProgressActivity(); live.begin(title: label, detail: "Generating with Astria…")
        live.armFallback(jobID: job.id.uuidString, folderPath: job.folder.path)
        activeAIJobIDs.insert(job.id.uuidString)
        return (activityID, bg, live)
    }

    /// Common completion for Edit/Create: show the results for review (and fire the "ready"
    /// notification), or surface the failure. A wait that gave up while Astria may still finish keeps
    /// the recovery record and hands the job to `resumePendingAIEdits`, so the images still arrive.
    private func deliverAIResult(_ result: Result<[Data], AIExtend.AIError>, job: AIEditJob, count: Int,
                                 activityID: UUID, bg: BackgroundTaskHolder, live: AIProgressActivity, label: String,
                                 extraNote: String? = nil) {
        let jobID = job.id.uuidString
        endActivity(activityID); bg.end()
        switch result {
        case .success(let data):
            // The job stays "active" and its recovery record stays put until the review finishes
            // (`aiReviewFinished`) — results held only in memory are otherwise lost with the process.
            var done = job; done.results = data
            completedAIEdits[job.id] = done
            live.finish(success: true,
                        message: "\(data.count) AI image\(data.count == 1 ? "" : "s") ready to review. Tap to see them.",
                        jobID: jobID, folderPath: job.folder.path)
            // Surface the results in-app immediately — never depend on the notification banner.
            let shortfall = data.count < count ? "Astria returned \(data.count) of \(count) images." : nil
            let note = [shortfall, extraNote].compactMap { $0 }.joined(separator: " ")
            showAIResults(done, note: note.isEmpty ? nil : note)
        case .failure(let err):
            activeAIJobIDs.remove(jobID)
            let msg = aiErrorMessage(err)
            if isRetryableAIError(err), hasPendingAstria(jobID: jobID) {
                // The prompt exists on Astria; only our wait ended. Recovery finishes it — the
                // images land in the "AI" folder — so tell the user that instead of "failed"
                // (no alert: recovery posts the real "ready" one when the images arrive). This
                // is the one message about it: recovery itself stays silent until it succeeds.
                live.finish(success: false, message: msg, notify: false)
                postNotice("\(label) Is Still Running", "\(msg) The app will check once more in a minute and again the next few times you open it, and save the images to the “AI” folder if they finish. Anything Astria completes is also in the Astria.ai Browser.")
                scheduleAIRecoveryRetry(after: 60)
                return
            }
            removePendingAstria(jobID: jobID)
            live.finish(success: false, message: msg)
            postNotice("\(label) Failed", msg)
        }
    }

    /// Failures after which Astria may still deliver (our wait ended; the prompt didn't fail).
    private func isRetryableAIError(_ err: AIExtend.AIError) -> Bool {
        switch err {
        case .timedOut, .network: return true
        default:                  return false
        }
    }

    private func aiErrorMessage(_ err: AIExtend.AIError) -> String {
        switch err {
        case .notConfigured:            return "Add your Astria API key in Settings."
        case .network:                  return "Couldn’t reach the provider."
        case .timedOut:                 return "Astria is taking longer than expected."
        case .badImage, .badResult:     return "The image couldn’t be processed."
        case .generationFailed(let m):  return "Astria couldn’t generate this — \(m)"
        case .server(let m):            return m
        }
    }

    /// Handles a tapped AI notification. A job still in memory reopens its results (navigating to
    /// the original's folder first). Otherwise — the app was relaunched, so recovery saved (or is
    /// saving) the images straight into the folder's "AI" subfolder, or the job is still pending —
    /// land in that folder and make sure a recovery pass is running. Previously an unknown job id
    /// did nothing at all, which read as "the notification is broken".
    func presentAIResult(jobID: String?, folderPath: String?) {
        if let jobID, let uuid = UUID(uuidString: jobID), let job = completedAIEdits[uuid] {
            guard !aiJobsUnderReview.contains(jobID) else { return }   // already being reviewed
            navigate(toFolder: job.folder)
            showAIResults(job)
            return
        }
        if let folderPath {
            let folder = URL(fileURLWithPath: folderPath)
            let ai = folder.appendingPathComponent("AI", isDirectory: true)
            navigate(toFolder: FileManager.default.fileExists(atPath: ai.path) ? ai : folder)
        }
        resumePendingAIEdits()
    }

    // MARK: - Astria.ai Browser (past generations)

    private static let astriaSaveFolderKey = "photoBrowser.astriaBrowser.lastFolder"
    private static let astriaSavedKey = "photoBrowser.astriaBrowser.saved"

    /// Where the Astria browser last saved to — offered as a one-tap destination next time.
    var astriaSaveFolder: URL? = UserDefaults.standard.string(forKey: Library.astriaSaveFolderKey)
        .map { URL(fileURLWithPath: $0, isDirectory: true) }
    func setAstriaSaveFolder(_ url: URL) {
        astriaSaveFolder = url
        UserDefaults.standard.set(url.path, forKey: Self.astriaSaveFolderKey)
    }

    /// Astria image URL → the file it was saved as, so the browser can badge what's already on the
    /// drive across sessions (and so a re-save is a deliberate choice, not an accident).
    var astriaSavedImages: [String: String] =
        (UserDefaults.standard.dictionary(forKey: Library.astriaSavedKey) as? [String: String]) ?? [:]
    func markAstriaImageSaved(_ imageURL: URL, as file: URL) {
        astriaSavedImages[imageURL.absoluteString] = file.path
        UserDefaults.standard.set(astriaSavedImages, forKey: Self.astriaSavedKey)
    }

    /// Astria prompt id → the photo an Edit with AI started from, so an image saved later from the
    /// Astria.ai Browser gets that photo's tags (`copyTagsFromAstriaPrompt`). The paths follow moves
    /// (`applyRemap`).
    @ObservationIgnored var astriaPromptSources: [String: String] =
        (FilePrefs.shared.dictionary(forKey: "photoBrowser.astriaPromptSources") as? [String: String]) ?? [:]
    func noteAstriaPromptSource(_ promptID: Int, original: String) {
        guard !original.isEmpty else { return }
        astriaPromptSources[String(promptID)] = original
        FilePrefs.shared.set(astriaPromptSources, forKey: "photoBrowser.astriaPromptSources")
    }

    /// An image saved from the Astria.ai Browser: when its prompt was an Edit with AI started here, it
    /// gets the original photo's tags.
    func copyTagsFromAstriaPrompt(_ promptID: Int, to file: URL) {
        guard let original = astriaPromptSources[String(promptID)] else { return }
        copyTags([(from: URL(fileURLWithPath: original), to: file)])
    }

    private func navigate(toFolder folder: URL) {
        if let root = rootURL, folder.standardizedFileURL == root.standardizedFileURL {
            path = []                       // it's the root
        } else {
            path = [folder]                 // push straight to it
        }
    }

    /// Backup companion to `duplicateMetadata`: duplicates the cached thumbnails onto the
    /// backup subtree's cache keys in the background, so browsing the backup shows instant
    /// tiles instead of re-thumbnailing the whole drive. Cheap local file copies only.
    func startThumbnailBackup(from oldRoot: URL, to newRoot: URL) {
        let id = beginActivity("Backing Up Thumbnails", indeterminate: true)
        let bg = BackgroundTaskHolder(); bg.begin(name: "Thumbnail Backup")
        Task {
            let n = await Thumbnailer.shared.duplicateThumbnails(from: oldRoot, to: newRoot)
            endActivity(id, result: n > 0 ? "Copied \(n) cached thumbnail\(n == 1 ? "" : "s") for the backup." : nil)
            bg.end()
        }
    }

    // MARK: - Cache All Thumbnails (full-drive background pass)

    /// The running "Cache All Thumbnails" pass — non-nil while it runs. Drives the Maintenance
    /// menu's Cache/Stop toggle.
    private(set) var thumbnailCacheTask: Task<Void, Never>?
    var thumbnailCacheRunning: Bool { thumbnailCacheTask != nil }

    /// Walks the whole drive and generates a disk thumbnail for every photo/video/PDF that doesn't
    /// have one yet (already-cached files are skipped — see `Thumbnailer.precache`). Runs as an
    /// app-wide activity pill so the user can keep browsing; the pill shows a fraction and the
    /// folder currently being worked through — deliberately no file counts. Stoppable from the
    /// Maintenance menu.
    func startThumbnailCaching() {
        guard thumbnailCacheTask == nil, let root = rootURL else { return }
        let id = beginActivity("Caching In Progress", indeterminate: true)
        setActivity(id, status: "Scanning drive…")
        let bg = BackgroundTaskHolder(); bg.begin(name: "Cache All Thumbnails")
        UIApplication.shared.isIdleTimerDisabled = true       // long run — keep the screen alive
        // How many there are to do, from the drive index when it's built — what the pill's fraction is
        // measured against. (The walk feeds the work as it goes, so it only knows the total at the very
        // end: the pill used to spin with no fraction for the whole run and jump to 100% as it finished.)
        let expected = index.reduce(into: 0) { n, e in
            if e.kind == .image || e.kind == .video || e.kind == .pdf { n += 1 }
        }
        thumbnailCacheTask = Task {
            let outcome = await Self.cacheAllThumbnails(under: root, expected: expected) { fraction, folder in
                Task { @MainActor in self.setActivity(id, status: folder, fraction: fraction) }
            }
            let result: String?
            if outcome.cancelled { result = nil }
            else if outcome.skipped == 0 { result = "All thumbnails are cached." }
            else {
                result = "Thumbnails are cached. \(outcome.skipped) file\(outcome.skipped == 1 ? " was" : "s were") "
                    + "skipped — unreadable, or a kind with no preview."
            }
            endActivity(id, result: result)
            thumbnailCacheTask = nil
            UIApplication.shared.isIdleTimerDisabled = false
            bg.end()
        }
    }

    func stopThumbnailCaching() {
        thumbnailCacheTask?.cancel()
    }

    /// The worker: walk the drive and thumbnail as it goes, bounded-concurrent. Returns whether the
    /// pass was cancelled and how many files ended without a thumbnail.
    ///
    /// `expected` (the index's count, 0 when there's no index yet) gives the fraction something to be
    /// measured against while the walk is still going; without it the fraction is -1 until the end.
    /// Files that fail are tried once more at the end, one at a time — QuickLook drops requests when
    /// many videos are asked for at once, and those are the ones that succeed alone.
    ///
    /// Discovery is INTERLEAVED with the thumbnail work — files feed the task group straight off
    /// the enumerator — so caching starts within seconds. (The first version scanned the whole
    /// drive up front to learn the total; enumerating a huge external drive — any filesystem,
    /// the per-file round-trips dominate — meant minutes of "Scanning drive…" with nothing
    /// visibly happening.) While the walk is still going the
    /// reported fraction is -1 (indeterminate spinner + folder name); when it finishes, the real
    /// fraction takes over. `classify` is memoized per extension — it's a UTType lookup, and one
    /// per file made the old scan CPU-bound on top of the drive I/O.
    ///
    /// The body MUST run in `Task.detached` (hard-won constraint #1): a `nonisolated` async
    /// function still runs on the *caller's* actor here, and the caller is the main actor — the
    /// synchronous drive walk froze the whole UI without it. A detached task doesn't inherit the
    /// caller's cancellation, so the Stop button's cancel is forwarded explicitly.
    private nonisolated static func cacheAllThumbnails(under root: URL, expected: Int,
                                                       progress: @escaping @Sendable (Double, String) -> Void) async -> (cancelled: Bool, skipped: Int) {
        let worker = Task.detached(priority: .utility) { () -> (cancelled: Bool, skipped: Int) in
            let fm = FileManager.default
            guard let walker = fm.enumerator(at: root, includingPropertiesForKeys: [.isRegularFileKey],
                                             options: [.skipsHiddenFiles]) else { return (Task.isCancelled, 0) }
            var kindByExt: [String: FileKind] = [:]
            func nextMedia() -> (url: URL, kind: FileKind)? {
                while !Task.isCancelled, let url = walker.nextObject() as? URL {
                    let ext = url.pathExtension.lowercased()
                    let kind: FileKind
                    if let known = kindByExt[ext] {
                        kind = known
                    } else {
                        kind = classify(url: url, isDirectory: false)
                        kindByExt[ext] = kind
                    }
                    if kind == .image || kind == .video || kind == .pdf { return (url, kind) }
                }
                return nil
            }
            var done = 0
            var discovered = 0
            var scanDone = false
            var lastFolder = ""
            var failed: [(url: URL, kind: FileKind)] = []      // for the second try (capped)
            var failedCount = 0
            // The fraction shown: against the walk's own total once it has one, against the index's
            // count before that (held just short of full — the index can be behind the drive), and
            // none at all (-1, the spinner) when there's neither.
            func fraction() -> Double {
                if scanDone { return Double(done) / Double(max(discovered, 1)) }
                guard expected > 0 else { return -1 }
                return min(0.99, Double(done) / Double(max(expected, discovered)))
            }
            await withTaskGroup(of: (folder: String, url: URL, kind: FileKind, failed: Bool).self) { group in
                let maxConcurrent = max(2, min(ProcessInfo.processInfo.activeProcessorCount, 8))
                func addNext() {
                    guard !Task.isCancelled else { return }
                    guard let file = nextMedia() else { scanDone = true; return }
                    discovered += 1
                    group.addTask {
                        guard !Task.isCancelled else { return ("", file.url, file.kind, false) }
                        let outcome = await Thumbnailer.shared.precache(fileAt: file.url, kind: file.kind)
                        return (file.url.deletingLastPathComponent().lastPathComponent, file.url, file.kind,
                                outcome == .failed)
                    }
                }
                for _ in 0..<maxConcurrent { addNext() }
                while let finished = await group.next() {
                    done += 1
                    if finished.failed {
                        failedCount += 1
                        if failed.count < 3000 { failed.append((finished.url, finished.kind)) }
                    }
                    let folder = finished.folder
                    // Surface the folder currently being worked through (the walk is depth-first,
                    // so consecutive files share a folder) — promptly on a folder change, and on
                    // a steady cadence inside big folders. Still no file counts, by design.
                    if (!folder.isEmpty && folder != lastFolder) || done % 20 == 0 || (scanDone && done == discovered) {
                        if !folder.isEmpty { lastFolder = folder }
                        progress(fraction(), lastFolder)
                    }
                    addNext()
                }
            }
            // The second try, one at a time.
            if !failed.isEmpty, !Task.isCancelled {
                progress(1, "Trying the ones that didn’t work again…")
                for file in failed {
                    if Task.isCancelled { break }
                    if await Thumbnailer.shared.precache(fileAt: file.url, kind: file.kind) != .failed { failedCount -= 1 }
                }
            }
            return (Task.isCancelled, max(0, failedCount))
        }
        return await withTaskCancellationHandler {
            await worker.value
        } onCancel: {
            worker.cancel()
        }
    }

    // MARK: - Google Drive download (app-wide, navigable while it runs)

    func startGoogleDriveDownload(link: String, into folder: URL) {
        runDriveDownload(into: folder) { report in
            await GoogleDrive.importLink(link, into: folder, progress: report)
        }
    }
    func startGoogleDriveDownload(items: [GoogleDrive.Item], into folder: URL) {
        guard !items.isEmpty else { return }
        runDriveDownload(into: folder) { report in
            await GoogleDrive.importItems(items, into: folder, progress: report)
        }
    }
    /// Download from the built-in browser's signed-in session (cookies) — the file IDs scraped from the page.
    func startGoogleDriveCookieDownload(fileIDs: [String], cookieHeader: String, into folder: URL) {
        runDriveDownload(into: folder) { report in
            await GoogleDrive.downloadViaCookies(fileIDs: fileIDs, cookieHeader: cookieHeader, into: folder, progress: report)
        }
    }
    private func runDriveDownload(into folder: URL,
                                 op: @escaping @Sendable (@escaping @Sendable (GoogleDrive.Progress) -> Void) async -> GoogleDrive.Result) {
        let id = beginActivity("Google Drive")
        setActivity(id, status: "Preparing…")
        let bg = BackgroundTaskHolder(); bg.begin(name: "Google Drive Download")
        Task {
            let r = await op { p in
                Task { @MainActor in
                    let line = p.total > 0
                        ? "Downloading \(p.done)/\(p.total)" + (p.currentName.isEmpty ? "…" : " — \(p.currentName)")
                        : "Downloading…"
                    self.setActivity(id, status: line, fraction: p.fraction)
                }
            }
            endActivity(id, result: driveResultMessage(r))
            if r.downloaded > 0 { contentDidChange() }
            bg.end()
        }
    }
    private func driveResultMessage(_ r: GoogleDrive.Result) -> String {
        if r.downloaded == 0, let note = r.note { return note }
        let base = "Downloaded \(r.downloaded) item\(r.downloaded == 1 ? "" : "s")" + (r.folderName.map { " to “\($0)”" } ?? "")
        return r.failed > 0 ? base + "; \(r.failed) failed." : base + "."
    }

    // MARK: - MEGA import (app-wide)

    /// Downloads a MEGA folder link as an app-wide **activity** (progress pill), so the user can keep
    /// browsing / navigating while it runs instead of being pinned to the import sheet. Best-effort
    /// background window; on completion the folder view refreshes via `contentDidChange`.
    func startMegaImport(link: String, into folder: URL) {
        let trimmed = link.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        let id = beginActivity("MEGA")
        setActivity(id, status: "Reading folder…")
        let bg = BackgroundTaskHolder(); bg.begin(name: "MEGA Import")
        Task {
            let r = await MegaDownloader.importFolder(link: trimmed, into: folder) { p in
                Task { @MainActor in
                    let line = p.total > 0 ? "Downloading \(p.done)/\(p.total)…"
                                           : (p.currentName.isEmpty ? "Downloading…" : p.currentName)
                    self.setActivity(id, status: line, fraction: p.fraction)
                }
            }
            endActivity(id, result: megaResultMessage(r))
            if r.imported > 0 { contentDidChange() }
            bg.end()
        }
    }
    private func megaResultMessage(_ r: MegaImportResult) -> String {
        if r.imported == 0 && r.failed == 0 && r.skipped > 0 {
            return "MEGA: already up to date — \(r.skipped) file(s) present."
        }
        if r.imported == 0 { return "MEGA: " + (r.note ?? "nothing downloaded.") }
        var base = "MEGA: downloaded \(r.imported) item\(r.imported == 1 ? "" : "s")" + (r.folderName.map { " to “\($0)”" } ?? "")
        if r.skipped > 0 { base += ", \(r.skipped) already there" }
        return r.failed > 0 ? base + "; \(r.failed) failed." : base + "."
    }

    // MARK: - Bulk Instagram download (app-wide)

    /// One mapped profile for the bulk downloader.
    struct BulkIGJob: Sendable { let folder: URL; let name: String; let handle: String }

    var bulkIGRunning = false

    /// Downloads/updates every mapped profile as an app-wide activity (progress
    /// pill, navigable, best-effort background window), replacing the old in-sheet
    /// run that died if the sheet was left. Already-downloaded profiles are no
    /// longer skipped — they get an incremental "new posts only" pass (the id-dedup
    /// in `InstagramService.run` stops paging a dozen posts past the newest one we
    /// have, so a no-news profile costs a couple of requests).
    func startBulkInstagramDownload(jobs: [BulkIGJob], root: URL, skipTagged: Bool, upscale1080: Bool) {
        guard !bulkIGRunning, !jobs.isEmpty else { return }
        bulkIGRunning = true
        let id = beginActivity("Instagram")
        setActivity(id, status: "Starting…")
        let bg = BackgroundTaskHolder(); bg.begin(name: "Bulk Instagram Download")
        UIApplication.shared.isIdleTimerDisabled = true       // long run — keep the screen alive
        Task {
            defer {
                bulkIGRunning = false
                UIApplication.shared.isIdleTimerDisabled = false
                bg.end()
            }
            guard let creds = await InstagramAuth.credentials() else {
                endActivity(id, result: "Not logged in to Instagram — open “Bulk Download Instagram Profiles…” and log in.")
                return
            }
            // Shared rolling temp folder (append within 24h, replace across days).
            let tempFolder = prepareTodaysStoriesFolder(root: root)
            var totalPhotos = 0, totalVideos = 0, totalStories = 0, profilesWithNew = 0
            var firstNote: String?
            for (i, job) in jobs.enumerated() {
                setLastIGHandle(job.handle, for: job.folder)      // remember the mapping
                let dest = resolveIGDestination(person: job.folder, handle: job.handle)
                try? DriveWriter.createDirectory(at: dest)
                let shared = await Task.detached(priority: .utility) { SocialRecord.snapshot(.instagram, in: dest) }.value
                let prior = instagramInfo(for: dest) ?? shared.instagramInfo
                // The record's ids, the shared record's (Photo Browser for Mac's too), and what's in the folder (a
                // record from an older backup mustn't make it fetch what's already there).
                let onDisk = await Task.detached(priority: .utility) { Self.postIDsOnDisk(in: dest, tiktok: false) }.value
                let already = Set(prior?.downloaded ?? []).union(onDisk).union(shared.ids)
                setActivity(id, status: "@\(job.handle) — \(already.isEmpty ? "downloading" : "checking for new posts") (\(i + 1) of \(jobs.count))",
                            fraction: Double(i) / Double(jobs.count))
                let r = await InstagramService.run(handle: job.handle, into: dest, alreadyDownloaded: already,
                                                   creds: creds, includeTagged: !skipTagged,
                                                   knownUserID: prior?.userID, since: prior?.lastUpdated ?? 0) { p in
                    Task { @MainActor in
                        self.setActivity(id, fraction: (Double(i) + p.fraction) / Double(jobs.count))
                    }
                }
                await InstagramApply.apply(r, to: dest, already: already, prior: prior,
                                           forceFull: false, library: self)
                if upscale1080 {
                    await InstagramApply.upscaleVideosTo1080(r.files) { done, total in
                        Task { @MainActor in
                            self.setActivity(id, status: "@\(job.handle) — upscaling videos \(done) of \(total)")
                        }
                    }
                }
                // Any stories pulled this run are today's — collect them into the shared folder.
                let storiesFolder = dest.appendingPathComponent("Stories", isDirectory: true)
                let storyFiles = r.files.filter { $0.hasPrefix(storiesFolder.path + "/") }
                if !storyFiles.isEmpty {
                    let copied = await InstagramService.copyToTemp(storyFiles, handle: job.handle, into: tempFolder)
                    setStoryLinks(copied, to: storiesFolder)        // metadata link → person's Stories
                }
                totalPhotos += r.photos; totalVideos += r.videos; totalStories += storyFiles.count
                if r.photos + r.videos > 0 { profilesWithNew += 1 }
                if firstNote == nil, r.photos + r.videos == 0, let note = r.note { firstNote = "@\(job.handle): \(note)" }
            }
            // Drop the shared folder if this run added nothing to it.
            if let contents = try? FileManager.default.contentsOfDirectory(atPath: tempFolder.path), contents.isEmpty {
                try? FileManager.default.removeItem(at: tempFolder)
            }
            let total = totalPhotos + totalVideos
            var msg = total > 0
                ? "Instagram: \(total) new item\(total == 1 ? "" : "s") across \(profilesWithNew) of \(jobs.count) profile\(jobs.count == 1 ? "" : "s")"
                : "Instagram: no new posts across \(jobs.count) profile\(jobs.count == 1 ? "" : "s")"
            if totalStories > 0 { msg += "; \(totalStories) stor\(totalStories == 1 ? "y" : "ies") collected" }
            msg += "."
            if total == 0, let firstNote { msg += " \(firstNote)" }
            endActivity(id, result: msg)
            contentDidChange(under: root)
        }
    }

    /// The folder to download `@handle` into for a person folder: the
    /// already-registered Instagram folder when one exists (the `<handle>`
    /// subfolder, any registered immediate subfolder with that handle, or the
    /// person folder itself from the old flat layout), else a fresh `<handle>`
    /// subfolder. Reusing the registered folder is what turns a bulk re-run into an
    /// incremental "new posts only" pass — a parallel folder would have an empty
    /// dedup record and re-download the entire profile.
    /// Where `handle`'s Instagram downloads go from `person`: the child folder registered to the handle
    /// (any name, any case — a renamed or reconnected folder), `person` itself when it is that profile's
    /// folder, else a new folder named after the handle. From the records alone (no drive I/O), so a
    /// profile that's already here is never started again in a second folder.
    func resolveIGDestination(person: URL, handle: String) -> URL {
        func same(_ info: IGFolderInfo) -> Bool { info.handle.caseInsensitiveCompare(handle) == .orderedSame }
        let direct = person.appendingPathComponent(handle, isDirectory: true)
        if instagramInfo(for: direct) != nil { return direct }
        let prefix = person.path + "/"
        let children = instagramFolders.filter { $0.key.hasPrefix(prefix) && !$0.key.dropFirst(prefix.count).contains("/") && same($0.value) }
        if let path = children.keys.sorted().first { return URL(fileURLWithPath: path, isDirectory: true) }
        if let own = instagramFolders[person.path], same(own) { return person }
        return direct
    }

    // MARK: - accessKardashian downloads (app-wide, pausable)

    /// Live per-member download state, so the accessKardashian screens can show
    /// progress and offer Pause from anywhere while the run continues app-wide —
    /// the run used to live inside the member screen's own state, so leaving it
    /// orphaned the download.
    var akRunning: Set<String> = []
    var akProgress: [String: AccessKardashian.Progress] = [:]
    /// Captions awaiting Portuguese→English translation. Hosted on `ContentView`'s
    /// translation modifier so translation still happens after the download screen
    /// (which used to host it) is closed.
    var akPendingCaptions: [String: String] = [:]
    @ObservationIgnored private var akCancelFlags: [String: CancelFlag] = [:]
    /// When each member's *download phase* started — drives the live photos/min in
    /// the pill, the first thing to look at when a run feels slow.
    @ObservationIgnored private var akDownloadPhaseStart: [String: Date] = [:]

    func isAKDownloadRunning(_ memberName: String) -> Bool { akRunning.contains(memberName) }
    /// Lets in-flight photo downloads finish, then stops — Resume picks up from here.
    func pauseAKDownload(_ memberName: String) { akCancelFlags[memberName]?.set() }

    /// Crawls + downloads `member`'s gallery as an app-wide background activity
    /// (progress pill, navigable, best-effort background window), pausable at any
    /// time via `pauseAKDownload`. State/labels/captions/covers persist exactly as
    /// the old in-view run did.
    func startAKDownload(member: AccessKardashian.Member, into parentFolder: URL,
                         overwrite: Bool, refreshIndex: Bool) {
        guard !akRunning.contains(member.name) else { return }
        let folder = parentFolder.appendingPathComponent(member.name, isDirectory: true)
        try? DriveWriter.createDirectory(at: folder)
        markKardashianFolder(folder)
        if let d = AccessKardashian.birthdayDate(member) { setBirthday(d, for: folder) }

        let flag = CancelFlag()
        akCancelFlags[member.name] = flag
        akRunning.insert(member.name)
        akProgress[member.name] = AccessKardashian.Progress(phase: "Starting…", fraction: 0, done: 0, total: 0)
        let id = beginActivity("accessKardashian", indeterminate: true)
        setActivity(id, status: member.name)
        let bg = BackgroundTaskHolder(); bg.begin(name: "accessKardashian \(member.name)")
        Task {
            let r = await AccessKardashian.run(
                member: member, into: folder, overwrite: overwrite, refreshIndex: refreshIndex,
                progress: { p in
                    Task { @MainActor in
                        self.akProgress[member.name] = p
                        let line: String
                        if p.phase == "Downloading" {
                            let started = self.akDownloadPhaseStart[member.name] ?? {
                                let now = Date(); self.akDownloadPhaseStart[member.name] = now; return now
                            }()
                            let mins = Date().timeIntervalSince(started) / 60
                            let rate = mins > 0.3 ? " · ~\(Int(Double(p.done) / mins))/min" : ""
                            line = "\(member.name) — \(p.done) of \(p.total)\(rate)"
                        } else {
                            line = "\(member.name) — \(p.phase)"
                        }
                        self.setActivity(id, status: line, fraction: p.phase == "Downloading" ? p.fraction : -1)
                    }
                },
                isCancelled: { flag.isSet })

            // Tag every downloaded photo with its category label, and store captions
            // (Portuguese now; translated to English app-wide on iOS 18+).
            addLabels(r.labelsByCategory)
            if !r.captions.isEmpty {
                setCaptions(r.captions)
                akPendingCaptions.merge(r.captions) { _, new in new }
            }
            // Clear Coppermine file-info tooltips an earlier version wrongly stored as captions.
            let stale = captions.filter { $0.key.hasPrefix(folder.path + "/") && AccessKardashian.isInfoBlock($0.value) }
            if !stale.isEmpty { setCaptions(stale.mapValues { _ in "" }) }

            let present = r.downloaded + r.skipped
            setAKMember(member.name, .init(folderPath: folder.path, completed: !r.cancelled,
                                           total: max(r.total, present), downloaded: present,
                                           updated: Date().timeIntervalSince1970))
            akRunning.remove(member.name)
            akCancelFlags[member.name] = nil
            akProgress[member.name] = nil
            akDownloadPhaseStart[member.name] = nil
            endActivity(id, result: akResultMessage(member: member, r: r, present: present))
            if present > 0 { contentDidChange(under: folder) }
            bg.end()
        }
    }

    private func akResultMessage(member: AccessKardashian.Member, r: AccessKardashian.Result, present: Int) -> String {
        if r.cancelled {
            // A drive-failure abort also lands here (paused, resumable) — surface its note.
            return "Paused \(member.name) at \(present) of \(max(r.total, present))."
                + (r.note.map { " \($0)" } ?? " Resume anytime from “Download from accessKardashian…”.")
        }
        guard r.downloaded > 0 || r.skipped > 0 else { return r.note ?? "Nothing downloaded for \(member.name)." }
        var s = "Downloaded \(r.downloaded) new photo\(r.downloaded == 1 ? "" : "s") for \(member.name)"
        if r.skipped > 0 { s += " (\(r.skipped) already had)" }
        s += "."
        // Diagnostics: the rate plus what dragged on it (retries = the gallery
        // stalling/throttling; reduced size = originals missing on the server).
        if r.downloaded > 0, r.perMinute > 0 { s += " ~\(r.perMinute)/min." }
        if r.retried > 0 { s += " \(r.retried) retr\(r.retried == 1 ? "y" : "ies")." }
        if r.reducedSize > 0 { s += " \(r.reducedSize) at reduced size." }
        if let note = r.note { s += " \(note)" }
        return s
    }

    /// Clean-up review state per folder: the set of item paths already decided on
    /// (kept or deleted). The queue on (re-)open is simply "viewable items not in
    /// this set", so it resumes correctly every run regardless of order.
    var cleanupReviewed: [String: [String]] = Library.migrateBulk("cleanupReviewed", legacyKey: "photoBrowser.cleanupReviewed") {
        (UserDefaults.standard.dictionary(forKey: $0) as? [String: [String]]) ?? [:]
    }
    func reviewedInCleanup(_ folder: URL) -> Set<String> { Set(cleanupReviewed[folder.path] ?? []) }
    func markCleanupReviewed(_ url: URL, in folder: URL) {
        var s = Set(cleanupReviewed[folder.path] ?? [])
        guard s.insert(url.path).inserted else { return }
        cleanupReviewed[folder.path] = Array(s)
        scheduleBulkSave(cleanupReviewed, "cleanupReviewed")
    }
    func resetCleanup(_ folder: URL) {
        guard cleanupReviewed[folder.path] != nil else { return }
        cleanupReviewed.removeValue(forKey: folder.path)
        scheduleBulkSave(cleanupReviewed, "cleanupReviewed")
    }

    // MARK: - Instagram profile folders

    /// Folder path → the Instagram profile downloaded into it (handle, last-updated,
    /// downloaded post ids for incremental "Get New", and photo/video counts).
    var instagramFolders: [String: IGFolderInfo] = {
        guard let data = FilePrefs.shared.data(forKey: "photoBrowser.instagramFolders"),
              let m = try? JSONDecoder().decode([String: IGFolderInfo].self, from: data) else { return [:] }
        return m
    }()
    func instagramInfo(for folder: URL) -> IGFolderInfo? { instagramFolders[folder.path] }
    func isInstagramFolder(_ folder: URL) -> Bool { instagramFolders[folder.path] != nil }
    func setInstagramInfo(_ info: IGFolderInfo, for folder: URL) {
        instagramFolders[folder.path] = info
        persistInstagramFolders()
        changeToken += 1
    }
    private func persistInstagramFolders() {
        if let data = try? JSONEncoder().encode(instagramFolders) {
            FilePrefs.shared.set(data, forKey: "photoBrowser.instagramFolders")
        }
    }

    /// One-time fix for an earlier model where bulk "Set Handles" / download registered
    /// the *person* folder itself as the Instagram folder (so it showed as a bubble on the
    /// home screen). For each such person folder it creates a `@handle` subfolder, moves
    /// the folder's **Instagram** content into it — known IG post files (tracked in
    /// `igPostedBy`) plus its highlight / "Stories" subfolders — re-keys that content's
    /// metadata, and moves the registration down (copying the profile-photo cover so both the
    /// person folder and the nested bubble keep a thumbnail). The person folder stays a
    /// regular folder with the Instagram folder nested inside. Only files known to be from
    /// Instagram are moved, so the user's own files are never touched. Folders already named
    /// exactly the handle are left alone (never nested into themselves).
    func migrateInstagramPersonFolders() {
        // v2 key — re-runs even if the earlier, empty-only migration already ran.
        guard !UserDefaults.standard.bool(forKey: "photoBrowser.didMigrateIGPersonFolders2") else { return }
        UserDefaults.standard.set(true, forKey: "photoBrowser.didMigrateIGPersonFolders2")
        let fm = FileManager.default
        var moves: [(from: URL, to: URL)] = []
        var newStoryHighlights: [String] = []
        var changed = false

        for (path, info) in Array(instagramFolders) {           // snapshot — we mutate the dict below
            guard !info.handle.isEmpty else { continue }
            let person = URL(fileURLWithPath: path)
            guard person.lastPathComponent.caseInsensitiveCompare(info.handle) != .orderedSame else { continue }
            let igFolder = person.appendingPathComponent(info.handle, isDirectory: true)

            if instagramFolders[igFolder.path] == nil {
                try? DriveWriter.createDirectory(at: igFolder)
                // Move only this folder's *Instagram* content down into the @handle folder:
                // its highlight/Stories subfolders, and files we know came from Instagram.
                let children = (try? fm.contentsOfDirectory(
                    at: person, includingPropertiesForKeys: [.isDirectoryKey], options: [.skipsHiddenFiles])) ?? []
                for child in children where child.path != igFolder.path {
                    let isDir = (try? child.resourceValues(forKeys: [.isDirectoryKey]))?.isDirectory ?? false
                    let isStories = isDir && child.lastPathComponent == "Stories"
                    let isIGContent = isDir
                        ? (instagramHighlights.contains(child.path) || isStories)
                        : (igPostedBy[child.path] != nil)
                    guard isIGContent else { continue }
                    let target = igFolder.appendingPathComponent(child.lastPathComponent)
                    guard !fm.fileExists(atPath: target.path) else { continue }     // never overwrite
                    if (try? fm.moveItem(at: child, to: target)) != nil {
                        moves.append((child, target))
                        if isStories { newStoryHighlights.append(target.path) }     // pinned Stories bubble
                    }
                }
                instagramFolders[igFolder.path] = info
                // Give the @handle bubble its *own copy* of the profile-photo cover, and
                // leave the person folder's cover in place — don't strip its thumbnail to a
                // bare folder icon.
                if let coverName = folderCovers[path] {
                    let newName = UUID().uuidString + ".jpg"
                    if (try? fm.copyItem(at: coversDirectory.appendingPathComponent(coverName),
                                         to: coversDirectory.appendingPathComponent(newName))) != nil {
                        folderCovers[igFolder.path] = newName
                    }
                }
            }
            instagramFolders.removeValue(forKey: path)          // person folder is no longer the Instagram folder
            igLastHandle[person.path] = info.handle              // re-mapping still prefills the handle
            changed = true
        }

        guard changed else { return }
        for s in newStoryHighlights { instagramHighlights.insert(s) }   // ensure "Stories" is a highlight bubble
        if moves.isEmpty {
            persistInstagramFolders()
            FilePrefs.shared.set(folderCovers, forKey: "photoBrowser.folderCovers")
            FilePrefs.shared.set(igLastHandle, forKey: "photoBrowser.igLastHandle")
            FilePrefs.shared.set(Array(instagramHighlights), forKey: "photoBrowser.instagramHighlights")
        } else {
            itemsMoved(moves)     // re-keys all moved content + persists every path-keyed collection
        }
        changeToken += 1
    }

    /// Corrective for installs where the first nesting migration *moved* (rather than copied)
    /// each person folder's profile-photo cover down into its `@handle` subfolder, leaving the
    /// person folder a bare folder icon. Gives every such person folder its own copy of the
    /// nested Instagram folder's cover back, so its thumbnail returns. One-time, idempotent.
    func restorePersonFolderCovers() {
        guard !UserDefaults.standard.bool(forKey: "photoBrowser.didRestorePersonCovers") else { return }
        UserDefaults.standard.set(true, forKey: "photoBrowser.didRestorePersonCovers")
        let fm = FileManager.default
        let rootPath = activeRoot?.path ?? rootURL?.path
        var changed = false
        for igPath in instagramFolders.keys {
            let person = URL(fileURLWithPath: igPath).deletingLastPathComponent()
            guard person.path != rootPath else { continue }          // @handle sits directly at the root — no person folder
            guard instagramFolders[person.path] == nil else { continue }   // parent isn't itself an Instagram folder
            guard folderCovers[person.path] == nil, let name = folderCovers[igPath] else { continue }
            let newName = UUID().uuidString + ".jpg"
            if (try? fm.copyItem(at: coversDirectory.appendingPathComponent(name),
                                 to: coversDirectory.appendingPathComponent(newName))) != nil {
                folderCovers[person.path] = newName
                changed = true
            }
        }
        if changed {
            FilePrefs.shared.set(folderCovers, forKey: "photoBrowser.folderCovers")
            changeToken += 1
        }
    }

    /// Highlight subfolders (shown as bubbles inside an Instagram profile folder).
    var instagramHighlights: Set<String> = Set(FilePrefs.shared.stringArray(forKey: "photoBrowser.instagramHighlights") ?? [])
    func isInstagramHighlight(_ folder: URL) -> Bool { instagramHighlights.contains(folder.path) }
    func markInstagramHighlight(_ folder: URL) {
        guard instagramHighlights.insert(folder.path).inserted else { return }
        FilePrefs.shared.set(Array(instagramHighlights), forKey: "photoBrowser.instagramHighlights")
    }

    /// Folders hidden from browsing — no grid tile, no bubble, and (with their
    /// contents) no search hits — without touching anything on the drive. The
    /// "Show Hidden Folders" toggle in the ⋯ menu reveals them for unhiding.
    var hiddenFolders: Set<String> = Set(FilePrefs.shared.stringArray(forKey: "photoBrowser.hiddenFolders") ?? [])
    func isHiddenFolder(_ url: URL) -> Bool { hiddenFolders.contains(url.path) }
    /// Whether `path` is a hidden folder or lives inside one.
    func isUnderHiddenFolder(_ path: String) -> Bool {
        hiddenFolders.contains { path == $0 || path.hasPrefix($0 + "/") }
    }
    func setFolderHidden(_ hidden: Bool, for url: URL) {
        if hidden { hiddenFolders.insert(url.path) } else { hiddenFolders.remove(url.path) }
        FilePrefs.shared.set(Array(hiddenFolders), forKey: "photoBrowser.hiddenFolders")
        labelsVersion += 1
        contentDidChange(under: url.deletingLastPathComponent())
    }

    /// Folder path → when "Videos at the Top" was last switched there (positive: on, negative: off).
    /// Shared with Photo Browser for Mac through the drive's `folder-options.json` — see `FolderOptions.swift`.
    var videosFirst: [String: Double] = (FilePrefs.shared.dictionary(forKey: "photoBrowser.videosFirst") as? [String: Double]) ?? [:]

    /// Individual files hidden from browsing — same idea as `hiddenFolders`, but per file (nothing on
    /// the drive is touched). Revealed by the same "Show Hidden Items" toggle.
    var hiddenFiles: Set<String> = Set(FilePrefs.shared.stringArray(forKey: "photoBrowser.hiddenFiles") ?? [])
    func isHiddenFile(_ url: URL) -> Bool { hiddenFiles.contains(url.path) }
    func setFileHidden(_ hidden: Bool, for url: URL) {
        if hidden { hiddenFiles.insert(url.path) } else { hiddenFiles.remove(url.path) }
        FilePrefs.shared.set(Array(hiddenFiles), forKey: "photoBrowser.hiddenFiles")
        labelsVersion += 1
        contentDidChange(under: url.deletingLastPathComponent())
    }

    /// Folders the user turned into "album highlights" — shown as bubbles like the
    /// Instagram ones (but for any folder).
    var albumHighlights: Set<String> = Set(FilePrefs.shared.stringArray(forKey: "photoBrowser.albumHighlights") ?? [])
    func isAlbumHighlight(_ folder: URL) -> Bool { albumHighlights.contains(folder.path) }
    func setAlbumHighlight(_ on: Bool, for folder: URL) { setAlbumHighlights(on, for: [folder]) }
    /// Several folders at once (the selection bar): one change to each store, one save, one sync with the drive.
    func setAlbumHighlights(_ on: Bool, for folders: [URL]) {
        guard !folders.isEmpty else { return }
        let now = Date().timeIntervalSince1970
        for folder in folders {
            if on { albumHighlights.insert(folder.path) } else { albumHighlights.remove(folder.path) }
            albumHighlightStamps[folder.path] = on ? now : -now  // Photo Browser for Mac follows (`syncFolderOptions`)
        }
        FilePrefs.shared.set(Array(albumHighlights), forKey: "photoBrowser.albumHighlights")
        FilePrefs.shared.set(albumHighlightStamps, forKey: FolderOptions.highlightStampsKey)
        scheduleTagSync(after: 1)
    }
    /// When each album highlight / Reviews folder was last turned on (positive) or off (negative) — what
    /// the merge with the drive's `folder-options.json` goes by (`FolderOptions`, `syncFolderOptions`).
    var albumHighlightStamps: [String: Double] = (FilePrefs.shared.dictionary(forKey: FolderOptions.highlightStampsKey) as? [String: Double]) ?? [:]
    var reviewsStamps: [String: Double] = (FilePrefs.shared.dictionary(forKey: FolderOptions.reviewsStampsKey) as? [String: Double]) ?? [:]

    /// Folders the user created as a "Reviews" folder — a container that holds *only*
    /// highlight folders. A Reviews folder gets a special cleared-out presentation
    /// (`FolderView`): every subfolder is shown as a large highlight bubble, and the
    /// normal photo grid / filters are hidden. Marked by path (like `albumHighlights`),
    /// so it is remapped on move/rename and duplicated to a backup drive.
    var reviewsFolders: Set<String> = Set(FilePrefs.shared.stringArray(forKey: "photoBrowser.reviewsFolders") ?? [])
    func isReviewsFolder(_ folder: URL) -> Bool { reviewsFolders.contains(folder.path) }
    func setReviewsFolder(_ on: Bool, for folder: URL) {
        if on { reviewsFolders.insert(folder.path) } else { reviewsFolders.remove(folder.path) }
        FilePrefs.shared.set(Array(reviewsFolders), forKey: "photoBrowser.reviewsFolders")
        let now = Date().timeIntervalSince1970
        reviewsStamps[folder.path] = on ? now : -now
        FilePrefs.shared.set(reviewsStamps, forKey: FolderOptions.reviewsStampsKey)
        scheduleTagSync(after: 1)
        labelsVersion += 1
    }

    /// User-chosen order of the highlight bubbles within a folder (parent path →
    /// ordered child bubble paths). The Instagram bubble is always pinned first by
    /// the view regardless of this order; everything else follows it.
    var bubbleOrders: [String: [String]] = (FilePrefs.shared.dictionary(forKey: "photoBrowser.bubbleOrder") as? [String: [String]]) ?? [:]
    func bubbleOrder(for parent: URL) -> [String] { bubbleOrders[parent.path] ?? [] }
    func setBubbleOrder(_ paths: [String], for parent: URL) {
        bubbleOrders[parent.path] = paths
        FilePrefs.shared.set(bubbleOrders, forKey: "photoBrowser.bubbleOrder")
    }

    /// File path → posting Instagram handle ("Posted by"); presence also marks the
    /// item as coming from Instagram.
    var igPostedBy: [String: String] = Library.migrateBulk("igPostedBy", legacyKey: "photoBrowser.igPostedBy") {
        (UserDefaults.standard.dictionary(forKey: $0) as? [String: String]) ?? [:]
    }
    func postedBy(for url: URL) -> String? { igPostedBy[url.path] }
    func setPostedBy(_ handle: String, for url: URL) {
        igPostedBy[url.path] = handle
        scheduleBulkSave(igPostedBy, "igPostedBy")
    }
    /// Batch "posted by" set (persists once) — avoids O(n²) writes on bulk imports.
    func setPostedBy(_ map: [String: String]) {
        guard !map.isEmpty else { return }
        for (k, v) in map { igPostedBy[k] = v }
        scheduleBulkSave(igPostedBy, "igPostedBy")
    }

    /// When the shared "Today's Instagram Stories" temp folder was last (re)started.
    /// The homepage stories sweep appends to it while it's under 24h old, and clears +
    /// replaces it once it ages past that. 0 = never created.
    var igStoriesTempStart: Double = UserDefaults.standard.double(forKey: "photoBrowser.igStoriesTempStart")
    func setIGStoriesTempStart(_ when: Double) {
        igStoriesTempStart = when
        UserDefaults.standard.set(when, forKey: "photoBrowser.igStoriesTempStart")
    }

    /// "Today's Instagram Stories" file path → that person's own Stories folder path, so
    /// a collected story can link back to where the rest of that person's stories live
    /// (surfaced as an "Open Stories" action in the info panel).
    var storyLinks: [String: String] = (FilePrefs.shared.dictionary(forKey: "photoBrowser.storyLinks") as? [String: String]) ?? [:]
    func storyLink(for url: URL) -> URL? {
        storyLinks[url.path].map { URL(fileURLWithPath: $0) }
    }
    func setStoryLinks(_ paths: [String], to storiesFolder: URL) {
        guard !paths.isEmpty else { return }
        for p in paths { storyLinks[p] = storiesFolder.path }
        FilePrefs.shared.set(storyLinks, forKey: "photoBrowser.storyLinks")
    }

    /// Returns the shared "Today's Instagram Stories" folder under `root`, clearing it
    /// first when it has aged past 24h (so same-day runs append and a new day replaces).
    /// Both the homepage stories sweep and the bulk profile download collect into it.
    func prepareTodaysStoriesFolder(root: URL) -> URL {
        let folder = root.appendingPathComponent("Today's Instagram Stories", isDirectory: true)
        let now = Date().timeIntervalSince1970
        let fm = FileManager.default
        if igStoriesTempStart == 0 || now - igStoriesTempStart > 24 * 3600 {
            // Clear by an atomic *rename* to a hidden trash name, then delete that in the background. Deleting
            // in place risks leaving a half-removed, un-listable folder if iOS kills the app mid-delete (an
            // external drive is slow) — which corrupts the directory entry so the folder can't even be
            // re-created, moved or deleted afterward.
            if fm.fileExists(atPath: folder.path) {
                let trash = root.appendingPathComponent(".pb-oldstories-\(UUID().uuidString)", isDirectory: true)
                if (try? fm.moveItem(at: folder, to: trash)) != nil {
                    Task.detached(priority: .background) { try? FileManager.default.removeItem(at: trash) }
                } else {
                    try? fm.removeItem(at: folder)
                }
            }
            setIGStoriesTempStart(now)
            storyLinks = [:]                                  // the linked temp files are gone now
            FilePrefs.shared.set(storyLinks, forKey: "photoBrowser.storyLinks")
        }
        try? DriveWriter.createDirectory(at: folder)
        flattenStoriesSubfolders(in: folder)
        return folder
    }

    /// Transition cleanup: earlier builds organized today's stories into per-handle
    /// subfolders; the collection is flat again (handle-prefixed names), so pull any
    /// leftover subfolder's files up and remove it. No-op once none remain.
    private func flattenStoriesSubfolders(in folder: URL) {
        let fm = FileManager.default
        let children = (try? fm.contentsOfDirectory(at: folder, includingPropertiesForKeys: [.isDirectoryKey],
                                                    options: [.skipsHiddenFiles])) ?? []
        var moves: [(from: URL, to: URL)] = []
        for sub in children where (try? sub.resourceValues(forKeys: [.isDirectoryKey]))?.isDirectory == true {
            let handle = sub.lastPathComponent
            let files = (try? fm.contentsOfDirectory(at: sub, includingPropertiesForKeys: nil,
                                                     options: [.skipsHiddenFiles])) ?? []
            var movedAll = true
            for f in files {
                let dest = folder.appendingPathComponent("\(handle)_\(f.lastPathComponent)")
                if fm.fileExists(atPath: dest.path) { try? fm.removeItem(at: f); continue }   // already flat — drop the dupe
                if (try? fm.moveItem(at: f, to: dest)) != nil { moves.append((f, dest)) } else { movedAll = false }
            }
            if movedAll { try? fm.removeItem(at: sub) }
        }
        if !moves.isEmpty { itemsMoved(moves) }   // story links / labels follow the files up
    }

    /// Last Instagram handle downloaded from a folder, so reruns prefill it.
    var igLastHandle: [String: String] = (FilePrefs.shared.dictionary(forKey: "photoBrowser.igLastHandle") as? [String: String]) ?? [:]
    func lastIGHandle(for folder: URL) -> String? { igLastHandle[folder.path] }
    func setLastIGHandle(_ handle: String, for folder: URL) {
        igLastHandle[folder.path] = handle
        FilePrefs.shared.set(igLastHandle, forKey: "photoBrowser.igLastHandle")
    }

    // MARK: - accessKardashian per-member downloads

    /// The fixed Kardashian category labels, used like the Taylor Swift ones inside
    /// a member's folder (downloaded photos are tagged with one of these).
    static let kardashianLabels = ["Public Appearances", "Photoshoots", "Candids",
                                   "Brand Photos", "Fashion Shows", "Social Media", "Others"]

    /// Per-member download state: where the photos live, whether the gallery was
    /// fully crawled, and the last counts — so the UI can offer Resume vs. Fetch New
    /// vs. Re-download and remember it across launches. Keyed by member name.
    struct AKMember: Codable, Sendable {
        var folderPath: String
        var completed: Bool       // the whole gallery was crawled+downloaded (not paused)
        var total: Int            // images the last crawl found
        var downloaded: Int       // images present after the last run
        var updated: Double       // last-run timestamp
    }
    var accessKardashian: [String: AKMember] = {
        guard let data = FilePrefs.shared.data(forKey: "photoBrowser.accessKardashian"),
              let m = try? JSONDecoder().decode([String: AKMember].self, from: data) else { return [:] }
        return m
    }()
    func akMember(_ name: String) -> AKMember? { accessKardashian[name] }
    func setAKMember(_ name: String, _ state: AKMember?) {
        if let state { accessKardashian[name] = state } else { accessKardashian.removeValue(forKey: name) }
        if let data = try? JSONEncoder().encode(accessKardashian) {
            FilePrefs.shared.set(data, forKey: "photoBrowser.accessKardashian")
        }
        changeToken += 1
    }

    /// Member folder paths (so the folder view knows to show the Kardashian filter
    /// chips inside them or any subfolder).
    var kardashianFolders: Set<String> = Set(FilePrefs.shared.stringArray(forKey: "photoBrowser.kardashianFolders") ?? [])
    func markKardashianFolder(_ folder: URL) {
        guard kardashianFolders.insert(folder.path).inserted else { return }
        FilePrefs.shared.set(Array(kardashianFolders), forKey: "photoBrowser.kardashianFolders")
    }
    /// Whether `folder` is a member folder or nested inside one.
    func inKardashianContext(_ folder: URL) -> Bool {
        let p = folder.path
        return kardashianFolders.contains { p == $0 || p.hasPrefix($0 + "/") }
    }

    /// Batch-applies custom labels (labelName → paths) in one persist — used by the
    /// Kardashian importer to tag thousands of downloaded photos by category.
    func addLabels(_ pathsByLabel: [String: [String]]) {
        var changed: Set<String> = []
        for (name, paths) in pathsByLabel where !paths.isEmpty {
            customLabels[name, default: []].formUnion(paths); changed.insert(name)
        }
        guard !changed.isEmpty else { return }
        persistCustomLabels(changed)
        labelsVersion += 1
    }

    // MARK: - "Not duplicates" (user-confirmed non-duplicate pairs)

    /// Pairs the user marked as NOT duplicates, as "pathA\npathB" (sorted), so a
    /// future Find-Duplicates run hides groups whose every pair is dismissed.
    var notDuplicatePairs: Set<String> = Library.migrateBulk("notDuplicates", legacyKey: "photoBrowser.notDuplicates") {
        Set(UserDefaults.standard.stringArray(forKey: $0) ?? [])
    }

    private static func pairKey(_ a: String, _ b: String) -> String { a < b ? "\(a)\n\(b)" : "\(b)\n\(a)" }
    func areNotDuplicates(_ a: String, _ b: String) -> Bool { notDuplicatePairs.contains(Self.pairKey(a, b)) }
    /// Records every pair among `paths` as not-duplicates.
    func markNotDuplicates(_ paths: [String]) {
        guard paths.count >= 2 else { return }
        for i in 0..<paths.count { for j in (i + 1)..<paths.count { notDuplicatePairs.insert(Self.pairKey(paths[i], paths[j])) } }
        scheduleBulkSave(notDuplicatePairs, "notDuplicates")
    }
    /// The distinct photo paths a person appears in (face IDs are "path#index").
    func photoPaths(forPerson name: String) -> Set<String> {
        Set((people[name] ?? []).map(Self.pathOfFaceID))
    }
    /// Splits a face ID ("path#index") at its last "#" (paths rarely contain one).
    static func pathOfFaceID(_ id: String) -> String {
        guard let h = id.lastIndex(of: "#") else { return id }
        return String(id[..<h])
    }
    /// The photo path + normalized face rect for a face ID, for rendering a crop.
    nonisolated func faceRect(for faceID: String) -> (path: String, rect: [CGFloat])? {
        guard let h = faceID.lastIndex(of: "#"), let idx = Int(faceID[faceID.index(after: h)...]) else { return nil }
        let path = String(faceID[..<h])
        guard let faces = FaceStore.shared.faces(path), idx < faces.count else { return nil }
        return (path, faces[idx].rect)
    }

    /// Every path carrying at least one custom label (union across all labels).
    func allLabeledPaths() -> Set<String> {
        customLabels.values.reduce(into: Set<String>()) { $0.formUnion($1) }
    }

    /// All photos/videos under `folder` (recursively) that carry *no* custom
    /// label yet — backs the "No Label" filter. Derived from the in-memory index
    /// (an in-memory filter) — the old version re-walked the whole 100k-file
    /// subtree on the drive every time it ran. Falls back to the walk only before
    /// the first index build.
    func unlabeledMedia(under folder: URL, labeled: Set<String>, sort: SortKey) async -> [Entry] {
        let rootPath = folder.path
        let idx = index                                    // snapshot on the main actor
        if !idx.isEmpty {
            return await Task.detached(priority: .userInitiated) {
                // Compared in one spelling, so a `/private/var` vs `/var` difference between the index
                // and the stores can't make a tagged file look untagged.
                let labeledKeys = Set(labeled.map(Self.canonicalPath))
                let result = idx.filter { e in
                    (e.kind == .image || e.kind == .video)
                        && !labeledKeys.contains(Self.canonicalPath(e.url.path))
                        && (e.url.path == rootPath || e.url.path.hasPrefix(rootPath + "/"))
                }
                return Self.sortEntriesByCapture(result, by: sort)
            }.value
        }
        return await Self.walkUnlabeled(under: folder, labeled: labeled, sort: sort)
    }

    nonisolated private static func walkUnlabeled(under folder: URL, labeled: Set<String>, sort: SortKey) async -> [Entry] {
        await Task.detached(priority: .userInitiated) {
            let keys: Set<URLResourceKey> = [.isDirectoryKey, .fileSizeKey, .contentModificationDateKey]
            guard let walker = FileManager.default.enumerator(
                at: folder, includingPropertiesForKeys: Array(keys), options: [.skipsHiddenFiles]) else { return [] }
            var result: [Entry] = []
            for case let url as URL in walker {
                let rv = try? url.resourceValues(forKeys: keys)
                if rv?.isDirectory == true { continue }
                let kind = classify(url: url, isDirectory: false)
                guard kind == .image || kind == .video, !labeled.contains(url.path),
                      !labeled.contains(Self.canonicalPath(url.path)) else { continue }
                result.append(Entry(url: url, name: url.lastPathComponent, kind: kind,
                                    size: Int64(rv?.fileSize ?? 0),
                                    modified: rv?.contentModificationDate ?? .distantPast))
            }
            return Self.sortEntriesByCapture(result, by: sort)
        }.value
    }

    /// One spelling for paths under `/var`, which iOS also reaches as `/private/var` (a symlink): the
    /// directory enumerator can return either, so comparisons between the index and the stores go
    /// through this.
    nonisolated static func canonicalPath(_ p: String) -> String {
        p.hasPrefix("/private/var/") ? String(p.dropFirst("/private".count)) : p
    }

    /// Every custom label currently attached to `url`.
    func labels(for url: URL) -> Set<String> {
        var names: Set<String> = []
        for (name, paths) in customLabels where paths.contains(url.path) { names.insert(name) }
        return names
    }

    func hasLabel(_ name: String, _ url: URL) -> Bool { customLabels[name]?.contains(url.path) ?? false }

    func toggleLabel(_ name: String, on url: URL) { setLabel(name, on: url, !hasLabel(name, url)) }

    func setLabel(_ name: String, on url: URL, _ on: Bool) {
        setLabels(name, on: [url], on)
    }

    /// Applies one label to many items in a single mutation + one (debounced)
    /// persist. Looping `setLabel` per item re-encoded the whole store per item —
    /// O(selection × store size) — which froze the app on large selections.
    func setLabels(_ name: String, on urls: [URL], _ on: Bool) {
        guard !urls.isEmpty else { return }
        var paths = customLabels[name] ?? []
        if on { for u in urls { paths.insert(u.path) } }
        else { for u in urls { paths.remove(u.path) } }
        customLabels[name] = paths
        persistCustomLabels([name])
        labelsVersion += 1
    }

    /// Paths carrying *every* one of `names` (AND semantics); empty `names` → empty.
    func pathsMatchingAll(_ names: Set<String>) -> Set<String> {
        guard !names.isEmpty else { return [] }
        var result: Set<String>?
        for name in names {
            let paths = customLabels[name] ?? []
            result = result.map { $0.intersection(paths) } ?? paths
        }
        return result ?? []
    }

    /// Drops the given items from every custom label (used after deletion).
    func clearLabels(_ urls: [URL]) {
        let paths = Set(urls.map(\.path))
        for name in Array(customLabels.keys) { customLabels[name]?.subtract(paths) }
        persistCustomLabels()
        labelsVersion += 1
    }

    /// Keeps labels, captions, covers, etc. attached to an item after it's moved or
    /// renamed within the app, by rewriting the stored path (and, for a folder, every
    /// path underneath it).
    func itemMoved(from oldURL: URL, to newURL: URL) {
        itemsMoved([(from: oldURL, to: newURL)])
    }

    /// Batch version: re-keys all moved items in a single pass with one persist.
    /// The remap is O(1) per stored path — an exact-match table for files, prefix
    /// pairs only for folders (subtree re-key). Comparing every stored path against
    /// every moved item (with a string concat per check) stalled the main thread
    /// for seconds at 100k-photo scale, so a big move froze on the last progress
    /// frame and the watchdog killed the app before the success message.
    func itemsMoved(_ moves: [(from: URL, to: URL)]) {
        guard !moves.isEmpty else { return }
        if let root = rootURL {                         // a renamed folder keeps its links (`FolderLinks.swift`)
            let pairs = moves.compactMap { m -> (String, String)? in
                guard let old = FolderLinks.relative(m.from, root: root),
                      let new = FolderLinks.relative(m.to, root: root) else { return nil }
                return (old, new)
            }
            if !pairs.isEmpty {
                Task.detached(priority: .utility) {
                    FolderLinks.moved(pairs, root: root)
                    SimpCityThreads.moved(pairs, root: root)        // …and its SimpCity threads (`SimpCityThreads.swift`)
                }
            }
        }
        var exact: [String: String] = [:]
        var folders: [(old: String, oldSlash: String, new: String)] = []
        for m in moves {
            let old = m.from.path, new = m.to.path
            exact[old] = new
            // Directory-ness: trust the URL flag when set, else ask the filesystem —
            // the just-moved destination is hot in the attribute cache, and a folder
            // misread as a file (e.g. a dotted name off an unmarked URL) would orphan
            // every label underneath it.
            var isDir: ObjCBool = false
            if m.from.hasDirectoryPath
                || (FileManager.default.fileExists(atPath: new, isDirectory: &isDir) && isDir.boolValue) {
                folders.append((old, old + "/", new))
            }
        }
        applyRemap { p in
            if let n = exact[p] { return n }
            for f in folders where p.hasPrefix(f.oldSlash) { return f.new + p.dropFirst(f.old.count) }
            return p
        }
        remapIndex(exact: exact, folders: folders.map { IndexMove(old: $0.old, oldSlash: $0.oldSlash, new: $0.new) })
    }

    /// Applies `remap` to every path-keyed collection, then persists once.
    private func applyRemap(_ remap: (String) -> String) {
        // AI jobs still awaiting recovery, and the Astria browser's save folder, hold absolute paths
        // too. Left un-remapped, a drive replug (new mount UUID) or a folder rename mid-generation made
        // recovery skip the job forever ("folder gone") and its images never reached an AI folder.
        var pending = loadPendingAstria()
        var pendingChanged = false
        for i in pending.indices {
            let o = remap(pending[i].originalPath), f = remap(pending[i].folderPath)
            if o != pending[i].originalPath || f != pending[i].folderPath {
                pending[i].originalPath = o; pending[i].folderPath = f; pendingChanged = true
            }
        }
        if pendingChanged { savePendingAstria(pending) }
        if let saveFolder = astriaSaveFolder, remap(saveFolder.path) != saveFolder.path {
            setAstriaSaveFolder(URL(fileURLWithPath: remap(saveFolder.path), isDirectory: true))
        }
        favorites = Set(favorites.map(remap))
        aiLabels = Set(aiLabels.map(remap))
        editedInAppPaths = Set(editedInAppPaths.map(remap))
        framesFolders = Set(framesFolders.map(remap))
        kardashianFolders = Set(kardashianFolders.map(remap))
        instagramHighlights = Set(instagramHighlights.map(remap))
        albumHighlights = Set(albumHighlights.map(remap))
        reviewsFolders = Set(reviewsFolders.map(remap))
        hiddenFolders = Set(hiddenFolders.map(remap))
        hiddenFiles = Set(hiddenFiles.map(remap))
        let movedVideosFirst = remapKeys(videosFirst, remap)
        if movedVideosFirst != videosFirst {            // a renamed folder keeps its "Videos at the Top"
            videosFirst = movedVideosFirst
            FilePrefs.shared.set(videosFirst, forKey: FolderOptions.prefsKey)
        }
        customLabels = customLabels.mapValues { Set($0.map(remap)) }
        captions = remapKeys(captions, remap)
        tags = remapKeys(tags, remap)
        folderCovers = remapKeys(folderCovers, remap)
        let movedCoverStamps = remapKeys(coverStamps, remap)
        if movedCoverStamps != coverStamps {            // a renamed folder's cover is still a chosen one
            coverStamps = movedCoverStamps
            FilePrefs.shared.set(coverStamps, forKey: FolderCovers.stampsKey)
        }
        itemThumbnails = remapKeys(itemThumbnails, remap)
        let movedItemStamps = remapKeys(itemCoverStamps, remap)
        if movedItemStamps != itemCoverStamps {         // a renamed file's thumbnail is still the one chosen then
            itemCoverStamps = movedItemStamps
            FilePrefs.shared.set(itemCoverStamps, forKey: ItemCovers.stampsKey)
        }
        photoOrigins = remapKeys(photoOrigins, remap)
        igPostedBy = remapKeys(igPostedBy, remap)
        igLastHandle = remapKeys(igLastHandle, remap)
        storyLinks = Dictionary(storyLinks.map { (remap($0.key), remap($0.value)) }, uniquingKeysWith: { a, _ in a })
        folderBirthdays = remapKeys(folderBirthdays, remap)
        let movedHighlightStamps = remapKeys(albumHighlightStamps, remap), movedReviewsStamps = remapKeys(reviewsStamps, remap)
        if movedHighlightStamps != albumHighlightStamps || movedReviewsStamps != reviewsStamps {
            albumHighlightStamps = movedHighlightStamps     // a renamed highlight keeps when it was made one
            reviewsStamps = movedReviewsStamps
            FilePrefs.shared.set(albumHighlightStamps, forKey: FolderOptions.highlightStampsKey)
            FilePrefs.shared.set(reviewsStamps, forKey: FolderOptions.reviewsStampsKey)
        }
        let movedBirthdayStamps = remapKeys(birthdayStamps, remap)
        if movedBirthdayStamps != birthdayStamps {      // a renamed folder's birthday keeps when it was set
            birthdayStamps = movedBirthdayStamps
            FilePrefs.shared.set(birthdayStamps, forKey: SharedBirthdays.stampsKey)
        }
        instagramFolders = remapKeys(instagramFolders, remap)
        facebookFolders = remapKeys(facebookFolders, remap)
        tiktokFolders = remapKeys(tiktokFolders, remap)
        tiktokLikes = remapKeys(tiktokLikes, remap)
        lastTikTokHandleByFolder = remapKeys(lastTikTokHandleByFolder, remap)
        vscoFolders = remapKeys(vscoFolders, remap)
        lastVSCOUsernameByFolder = remapKeys(lastVSCOUsernameByFolder, remap)
        // These four were missing until the Drive Health audit: a rename of a person folder
        // silently dropped its OF profile record, OF/Facebook prefill and Messages archive.
        ofFolders = remapKeys(ofFolders, remap)
        lastOFUsernameByFolder = remapKeys(lastOFUsernameByFolder, remap)
        lastFacebookURLByFolder = remapKeys(lastFacebookURLByFolder, remap)
        textMessageArchives = remapKeys(textMessageArchives, remap)
        bubbleOrders = Dictionary(bubbleOrders.map { (remap($0.key), $0.value.map(remap)) }, uniquingKeysWith: { a, _ in a })
        for (name, var state) in accessKardashian {
            let nf = remap(state.folderPath)
            if nf != state.folderPath { state.folderPath = nf; accessKardashian[name] = state }
        }
        aiGeneratedPaths = Set(aiGeneratedPaths.map(remap))
        aiGenerations = remapKeys(aiGenerations, remap)
        cleanupReviewed = Dictionary(cleanupReviewed.map { (remap($0.key), $0.value.map(remap)) }, uniquingKeysWith: { a, _ in a })
        notDuplicatePairs = Set(notDuplicatePairs.map { pair in
            let parts = pair.split(separator: "\n", maxSplits: 1).map(String.init)
            guard parts.count == 2 else { return pair }
            return Self.pairKey(remap(parts[0]), remap(parts[1]))
        })
        // People reference faces as "path#index"; the face detections themselves are
        // keyed by raw path in the FaceStore. Both must follow, or the whole People
        // library silently orphans on a move/rename or a drive remount.
        people = people.mapValues { ids in
            Set(ids.map { id in
                let path = Self.pathOfFaceID(id)
                let np = remap(path)
                return np == path ? id : np + id.dropFirst(path.count)
            })
        }
        FaceStore.shared.remap(remap)
        astriaPromptSources = astriaPromptSources.mapValues(remap)
        FilePrefs.shared.set(astriaPromptSources, forKey: "photoBrowser.astriaPromptSources")

        persistCustomLabels()          // already coalesced onto a later turn
        persistAllPathKeyed()
        labelsVersion += 1
    }

    /// Serial background queue for persisting the path-keyed collections. Encoding
    /// hundreds of thousands of paths to JSON inline on the main thread (the other
    /// half of the post-move freeze) blocked the UI long enough for the watchdog to
    /// kill the app; FIFO ordering keeps a rapid second remap from being overwritten
    /// by a stale earlier snapshot.
    nonisolated private static let persistQueue = DispatchQueue(label: "photoBrowser.persistPathKeyed", qos: .utility)

    /// Snapshots every path-keyed collection (cheap — copy-on-write) and writes them
    /// on the persist queue. `saveBulk` and `UserDefaults` are both thread-safe.
    private func persistAllPathKeyed() {
        noteTagsEdited()      // a move, prune or restore may have changed tags: the drive's shared copy follows
        // This writes the current value of every store, so older pending copies must not land after it.
        for name in ["favorites", "ai", "editedInApp", "aiGenerated", "cleanupReviewed", "notDuplicates",
                     "people", "captions", "tags", "photoOrigins", "igPostedBy"] {
            pendingBulkSaves[name] = nil
        }
        let favorites = self.favorites, aiLabels = self.aiLabels
        let editedInAppPaths = self.editedInAppPaths, aiGeneratedPaths = self.aiGeneratedPaths
        let cleanupReviewed = self.cleanupReviewed, notDuplicatePairs = self.notDuplicatePairs
        let people = self.people
        let framesFolders = self.framesFolders, kardashianFolders = self.kardashianFolders
        let instagramHighlights = self.instagramHighlights, albumHighlights = self.albumHighlights
        let reviewsFolders = self.reviewsFolders
        let hiddenFolders = self.hiddenFolders, hiddenFiles = self.hiddenFiles
        let captions = self.captions, folderCovers = self.folderCovers, photoOrigins = self.photoOrigins
        let itemThumbnails = self.itemThumbnails, tags = self.tags
        let igPostedBy = self.igPostedBy, igLastHandle = self.igLastHandle, storyLinks = self.storyLinks
        let folderBirthdays = self.folderBirthdays, bubbleOrders = self.bubbleOrders
        let birthdayStamps = self.birthdayStamps
        let albumHighlightStamps = self.albumHighlightStamps, reviewsStamps = self.reviewsStamps
        let lastTikTokHandleByFolder = self.lastTikTokHandleByFolder
        let instagramFolders = self.instagramFolders, facebookFolders = self.facebookFolders
        let tiktokFolders = self.tiktokFolders, tiktokLikes = self.tiktokLikes
        let accessKardashian = self.accessKardashian
        let aiGenerations = self.aiGenerations
        let vscoFolders = self.vscoFolders, lastVSCOUsernameByFolder = self.lastVSCOUsernameByFolder
        let ofFolders = self.ofFolders, lastOFUsernameByFolder = self.lastOFUsernameByFolder
        let lastFacebookURLByFolder = self.lastFacebookURLByFolder, textMessageArchives = self.textMessageArchives
        Self.persistQueue.async {
            Self.saveBulk(favorites, "favorites")
            Self.saveBulk(aiLabels, "ai")
            Self.saveBulk(editedInAppPaths, "editedInApp")
            Self.saveBulk(aiGeneratedPaths, "aiGenerated")
            Self.saveBulk(cleanupReviewed, "cleanupReviewed")
            Self.saveBulk(notDuplicatePairs, "notDuplicates")
            Self.saveBulk(people, "people")
            Self.saveBulk(captions, "captions")
            Self.saveBulk(tags, "tags")
            Self.saveBulk(photoOrigins, "photoOrigins")
            Self.saveBulk(igPostedBy, "igPostedBy")
            let ud = FilePrefs.shared            // these used to be UserDefaults keys (see `FilePrefs`)
            ud.set(Array(framesFolders), forKey: "photoBrowser.framesFolders")
            ud.set(Array(kardashianFolders), forKey: "photoBrowser.kardashianFolders")
            ud.set(Array(instagramHighlights), forKey: "photoBrowser.instagramHighlights")
            ud.set(Array(albumHighlights), forKey: "photoBrowser.albumHighlights")
            ud.set(Array(reviewsFolders), forKey: "photoBrowser.reviewsFolders")
            ud.set(Array(hiddenFolders), forKey: "photoBrowser.hiddenFolders")
            ud.set(Array(hiddenFiles), forKey: "photoBrowser.hiddenFiles")
            ud.set(folderCovers, forKey: "photoBrowser.folderCovers")
            ud.set(itemThumbnails, forKey: "photoBrowser.itemThumbnails")
            ud.set(igLastHandle, forKey: "photoBrowser.igLastHandle")
            ud.set(storyLinks, forKey: "photoBrowser.storyLinks")
            ud.set(folderBirthdays, forKey: "photoBrowser.birthdays")
            ud.set(birthdayStamps, forKey: SharedBirthdays.stampsKey)
            ud.set(albumHighlightStamps, forKey: FolderOptions.highlightStampsKey)
            ud.set(reviewsStamps, forKey: FolderOptions.reviewsStampsKey)
            ud.set(bubbleOrders, forKey: "photoBrowser.bubbleOrder")
            ud.set(lastTikTokHandleByFolder, forKey: "photoBrowser.lastTikTokHandle")
            ud.set(tiktokLikes, forKey: "photoBrowser.tiktokLikes")
            if let data = try? JSONEncoder().encode(instagramFolders) { ud.set(data, forKey: "photoBrowser.instagramFolders") }
            if let data = try? JSONEncoder().encode(facebookFolders) { ud.set(data, forKey: "photoBrowser.facebookFolders") }
            if let data = try? JSONEncoder().encode(tiktokFolders) { ud.set(data, forKey: "photoBrowser.tiktokFolders") }
            if let data = try? JSONEncoder().encode(accessKardashian) { ud.set(data, forKey: "photoBrowser.accessKardashian") }
            if let data = try? JSONEncoder().encode(aiGenerations) { ud.set(data, forKey: "photoBrowser.aiGenerations") }
            if let data = try? JSONEncoder().encode(vscoFolders) { ud.set(data, forKey: "photoBrowser.vscoFolders") }
            ud.set(lastVSCOUsernameByFolder, forKey: "photoBrowser.lastVSCOUsername")
            if let data = try? JSONEncoder().encode(ofFolders) { ud.set(data, forKey: "photoBrowser.onlyfansFolders") }
            ud.set(lastOFUsernameByFolder, forKey: "photoBrowser.lastOFUsername")
            ud.set(lastFacebookURLByFolder, forKey: "photoBrowser.lastFacebookURL")
            ud.set(textMessageArchives, forKey: "photoBrowser.textMessageArchives")
        }
    }

    /// Writes every path-keyed store to disk now (all of them, including the ones with their own
    /// persisters) — for callers outside this file that have just rewritten the stores wholesale,
    /// such as a metadata restore. The bulk stores go through the serial persist queue as usual.
    func persistAllMetadataNow() {
        persistCustomLabels()
        persistPeople()
        persistAIGenerations()
        persistInstagramFolders()
        persistFacebookFolders()
        persistOFFolders()
        persistTikTokFolders()
        persistTikTokLikes()
        persistVSCOFolders()
        persistAllPathKeyed()
        labelsVersion += 1
        changeToken += 1
    }

    /// The Not-Duplicates pair key, for code outside this file that rebuilds the set (restore).
    static func notDuplicatePairKey(_ a: String, _ b: String) -> String { pairKey(a, b) }
    /// The two paths of a stored Not-Duplicates pair key.
    static func notDuplicatePairPaths(_ key: String) -> (String, String)? {
        let parts = key.split(separator: "\n", maxSplits: 1).map(String.init)
        return parts.count == 2 ? (parts[0], parts[1]) : nil
    }
    /// Where folder-cover and custom-item-thumbnail images live (for backup/restore).
    var coverImagesDirectory: URL { coversDirectory }
    var itemThumbnailImagesDirectory: URL { itemThumbsDirectory }
    var textMessageArchivesDirectory: URL { textMessagesDirectory }

    private func remapKeys<V>(_ dict: [String: V], _ remap: (String) -> String) -> [String: V] {
        Dictionary(dict.map { (remap($0.key), $0.value) }, uniquingKeysWith: { a, _ in a })
    }

    /// Re-keys **every** piece of path-keyed data from items under `fromRoot` to the matching
    /// paths under `toRoot` — used to carry labels across drives (the drive-to-drive move) and by
    /// "Re-link Favorites from a Drive…". `removeSource` removes the originals (a move);
    /// `verifyExists` only migrates keys whose target actually exists at the new location (the
    /// re-link tool). Until the Drive Health audit this carried only Favorites, To AI, custom
    /// labels, captions, origins, covers and birthdays — a cross-drive move quietly dropped
    /// Instagram/Facebook/TikTok/VSCO/OF profile records, highlights, hidden items, People, AI
    /// provenance and the rest. It now shares one transfer with `duplicateMetadata`.
    func migrateMetadata(fromRoot: URL, toRoot: URL, removeSource: Bool, verifyExists: Bool) {
        _ = transferMetadata(from: fromRoot, to: toRoot, removeSource: removeSource, verifyExists: verifyExists)
        changeToken += 1
    }

    /// Duplicates every piece of path-keyed data under `oldRoot` — Favorites, To AI,
    /// custom labels, captions, covers, birthdays, edited/AI badges, frames folders,
    /// Instagram/Facebook/TikTok/VSCO/OF records, highlights, bubble order, story links,
    /// likes, Clean Up progress, not-duplicate pairs, People faces — onto the same
    /// relative paths under `newRoot`, **keeping the originals**. For a backup drive
    /// holding a copy of the library: browsing the backup then shows everything the
    /// primary shows. The persistent per-file caches (capture dates, media specs,
    /// OCR text) are duplicated too, so the backup browses warm. Deliberately blind
    /// (no per-file existence checks): stat-ing tens of thousands of keys on an
    /// external drive would take minutes, and an entry for a file the backup lacks
    /// is inert. Returns the number of entries added.
    func duplicateMetadata(from oldRoot: URL, to newRoot: URL) -> Int {
        transferMetadata(from: oldRoot, to: newRoot, removeSource: false, verifyExists: false)
    }

    /// The one transfer behind `duplicateMetadata` (copy) and `migrateMetadata` (move / re-link):
    /// maps each key under `oldRoot` to the same relative path under `newRoot`, in every store.
    /// Existing entries at the destination are kept (a copy never clobbers what the other side
    /// already has). Returns the number of entries added.
    private func transferMetadata(from oldRoot: URL, to newRoot: URL, removeSource: Bool, verifyExists: Bool) -> Int {
        let from = oldRoot.path, to = newRoot.path
        guard from != to, !to.hasPrefix(from + "/"), !from.hasPrefix(to + "/") else { return 0 }
        let fm = FileManager.default
        var added = 0
        func mapped(_ p: String) -> String? {
            guard p == from || p.hasPrefix(from + "/") else { return nil }
            let np = to + p.dropFirst(from.count)
            if verifyExists, !fm.fileExists(atPath: np) { return nil }
            return np
        }
        func moveSet(_ set: inout Set<String>) {
            for p in Array(set) {
                guard let np = mapped(p) else { continue }
                if set.insert(np).inserted { added += 1 }
                if removeSource { set.remove(p) }
            }
        }
        func moveDict<V>(_ dict: inout [String: V], value: (V) -> V = { $0 }) {
            for (k, v) in dict {
                guard let nk = mapped(k) else { continue }
                if dict[nk] == nil { dict[nk] = value(v); added += 1 }
                if removeSource { dict.removeValue(forKey: k) }
            }
        }

        moveSet(&favorites); moveSet(&aiLabels); moveSet(&editedInAppPaths); moveSet(&aiGeneratedPaths)
        moveSet(&framesFolders); moveSet(&kardashianFolders); moveSet(&instagramHighlights); moveSet(&albumHighlights)
        moveSet(&reviewsFolders); moveSet(&hiddenFolders); moveSet(&hiddenFiles)
        customLabels = customLabels.mapValues { paths in var s = paths; moveSet(&s); return s }
        moveDict(&captions); moveDict(&tags); moveDict(&photoOrigins); moveDict(&igPostedBy); moveDict(&igLastHandle)
        moveDict(&lastTikTokHandleByFolder); moveDict(&tiktokLikes); moveDict(&folderBirthdays)
        moveDict(&birthdayStamps)
        moveDict(&albumHighlightStamps); moveDict(&reviewsStamps)
        moveDict(&instagramFolders); moveDict(&facebookFolders); moveDict(&tiktokFolders)
        moveDict(&vscoFolders); moveDict(&lastVSCOUsernameByFolder)
        moveDict(&ofFolders); moveDict(&lastOFUsernameByFolder); moveDict(&lastFacebookURLByFolder)
        moveDict(&textMessageArchives); moveDict(&aiGenerations)
        moveDict(&cleanupReviewed, value: { $0.map { mapped($0) ?? $0 } })
        moveDict(&bubbleOrders, value: { $0.map { mapped($0) ?? $0 } })
        for (k, v) in storyLinks {
            guard let nk = mapped(k) else { continue }
            if storyLinks[nk] == nil { storyLinks[nk] = mapped(v) ?? v; added += 1 }
            if removeSource { storyLinks.removeValue(forKey: k) }
        }
        for pair in Array(notDuplicatePairs) {
            let parts = pair.split(separator: "\n", maxSplits: 1).map(String.init)
            guard parts.count == 2, let a = mapped(parts[0]), let b = mapped(parts[1]) else { continue }
            if notDuplicatePairs.insert(Self.pairKey(a, b)).inserted { added += 1 }
            if removeSource { notDuplicatePairs.remove(pair) }
        }
        for (name, var state) in accessKardashian {
            guard let nf = mapped(state.folderPath) else { continue }
            state.folderPath = nf; accessKardashian[name] = state; added += 1
        }
        // People: each person gains the destination-side face references (same groups).
        for (name, ids) in people {
            var set = ids
            for id in ids {
                let path = Self.pathOfFaceID(id)
                guard let np = mapped(path) else { continue }
                if set.insert(np + id.dropFirst(path.count)).inserted { added += 1 }
                if removeSource { set.remove(id) }
            }
            people[name] = set
        }
        if removeSource {
            FaceStore.shared.remap { p in mapped(p) ?? p }
        } else {
            FaceStore.shared.duplicatePrefix(from: from, to: to)
        }
        // Covers and custom item thumbnails: the destination key gets its own copy of the image
        // file, so deleting either side later can't strip the other's.
        func moveImages(_ table: inout [String: String], in dir: URL) {
            var out = table
            for (key, filename) in table {
                guard let nk = mapped(key) else { continue }
                if out[nk] == nil {
                    let newName = UUID().uuidString + "." + ((filename as NSString).pathExtension.isEmpty ? "jpg" : (filename as NSString).pathExtension)
                    if (try? fm.copyItem(at: dir.appendingPathComponent(filename), to: dir.appendingPathComponent(newName))) != nil {
                        out[nk] = newName; added += 1
                    }
                }
                if removeSource {
                    try? fm.removeItem(at: dir.appendingPathComponent(filename))
                    out.removeValue(forKey: key)
                }
            }
            table = out
        }
        moveImages(&folderCovers, in: coversDirectory)
        moveImages(&itemThumbnails, in: itemThumbsDirectory)
        // Per-file caches are keyed drive-relative — a no-op when the destination's
        // in-volume layout matches the source (they already hit as-is).
        MetadataLoader.duplicateStores(fromStablePrefix: oldRoot.stableCacheID,
                                       toStablePrefix: newRoot.stableCacheID)

        guard added > 0 || removeSource else { return 0 }
        persistCustomLabels()
        persistPeople()
        persistAIGenerations()
        persistInstagramFolders()
        persistFacebookFolders()
        persistOFFolders()
        persistTikTokFolders()
        persistTikTokLikes()
        persistVSCOFolders()
        persistAllPathKeyed()
        labelsVersion += 1
        return added
    }

    /// Removes every path-keyed entry whose path `drop` selects — for metadata whose file or folder is
    /// gone for good: Drive Health's "Forget" and items purged from Recently Deleted (whose entries were
    /// deliberately kept under their original path so a restore could reconnect them, and then were
    /// never cleaned up — the bulk of the "metadata pointing at missing items" Drive Health reported).
    /// Covers every store `metadataPaths(under:)` audits, plus Clean Up progress and Not-Duplicates
    /// pairs; cover and custom-thumbnail images are deleted with their last entry. Returns the number
    /// of entries removed.
    @discardableResult
    func forgetMetadata(where drop: @escaping (String) -> Bool) -> Int {
        var removed = 0
        func prune(_ set: inout Set<String>) {
            let kept = set.filter { !drop($0) }
            removed += set.count - kept.count
            set = kept
        }
        func pruneKeys<V>(_ dict: inout [String: V]) {
            let kept = dict.filter { !drop($0.key) }
            removed += dict.count - kept.count
            dict = kept
        }
        prune(&favorites); prune(&aiLabels); prune(&editedInAppPaths); prune(&aiGeneratedPaths)
        prune(&framesFolders); prune(&kardashianFolders); prune(&instagramHighlights); prune(&albumHighlights)
        prune(&reviewsFolders); prune(&hiddenFolders); prune(&hiddenFiles)
        customLabels = customLabels.mapValues { paths in var s = paths; prune(&s); return s }
        pruneKeys(&captions); pruneKeys(&tags); pruneKeys(&photoOrigins); pruneKeys(&igPostedBy); pruneKeys(&igLastHandle)
        pruneKeys(&lastTikTokHandleByFolder); pruneKeys(&tiktokLikes); pruneKeys(&folderBirthdays)
        pruneKeys(&birthdayStamps)
        pruneKeys(&albumHighlightStamps); pruneKeys(&reviewsStamps)
        pruneKeys(&instagramFolders); pruneKeys(&facebookFolders); pruneKeys(&tiktokFolders)
        pruneKeys(&vscoFolders); pruneKeys(&lastVSCOUsernameByFolder)
        pruneKeys(&ofFolders); pruneKeys(&lastOFUsernameByFolder); pruneKeys(&lastFacebookURLByFolder)
        pruneKeys(&textMessageArchives); pruneKeys(&aiGenerations); pruneKeys(&cleanupReviewed)
        pruneKeys(&bubbleOrders); pruneKeys(&storyLinks)
        notDuplicatePairs = notDuplicatePairs.filter { pair in
            !pair.split(separator: "\n", maxSplits: 1).contains { drop(String($0)) }
        }
        for (name, state) in accessKardashian where drop(state.folderPath) {
            accessKardashian.removeValue(forKey: name); removed += 1
        }
        people = people.mapValues { ids in
            let kept = ids.filter { !drop(Self.pathOfFaceID($0)) }
            removed += ids.count - kept.count
            return kept
        }
        FaceStore.shared.remove(where: drop)
        // Cover / custom-thumbnail images: each entry owns its file (see `transferMetadata`), but only
        // delete a file no remaining entry still names.
        func pruneImages(_ table: inout [String: String], in dir: URL) {
            let gone = table.filter { drop($0.key) }
            guard !gone.isEmpty else { return }
            table = table.filter { !drop($0.key) }
            removed += gone.count
            let stillUsed = Set(table.values)
            for filename in Set(gone.values) where !stillUsed.contains(filename) {
                try? FileManager.default.removeItem(at: dir.appendingPathComponent(filename))
            }
        }
        pruneImages(&folderCovers, in: coversDirectory)
        pruneImages(&itemThumbnails, in: itemThumbsDirectory)

        guard removed > 0 else { return 0 }
        persistCustomLabels()
        persistPeople()
        persistAIGenerations()
        persistInstagramFolders()
        persistFacebookFolders()
        persistOFFolders()
        persistTikTokFolders()
        persistTikTokLikes()
        persistVSCOFolders()
        persistAllPathKeyed()
        labelsVersion += 1
        return removed
    }

    /// Labeled items (favorites / To AI / custom labels) at or below `folder`,
    /// including folders. Resolves against the in-memory index — a dictionary join,
    /// no drive I/O — and only stats paths the index doesn't know yet (fresh files,
    /// or before the first build), bounded-concurrent. The old version stat'ed
    /// every labeled path serially: tens of seconds over a 100k-photo label set.
    func labeledEntries(under folder: URL, paths: Set<String>, sort: SortKey) async -> [Entry] {
        guard !paths.isEmpty else { return [] }
        let rootPath = folder.path
        let idx = index                                    // snapshot on the main actor
        return await Task.detached(priority: .userInitiated) { () -> [Entry] in
            let inScope = paths.filter { $0 == rootPath || $0.hasPrefix(rootPath + "/") }
            guard !inScope.isEmpty else { return [] }
            var byPath: [String: Entry] = [:]
            byPath.reserveCapacity(idx.count)
            for e in idx { byPath[Self.canonicalPath(e.url.path)] = e }
            var result: [Entry] = []
            var missing: [String] = []
            for path in inScope {
                guard let e = byPath[Self.canonicalPath(path)] else { missing.append(path); continue }
                // Hand back the stores' spelling, so the tile's heart, labels and tags look up right.
                if e.url.path == path { result.append(e) }
                else {
                    result.append(Entry(url: URL(fileURLWithPath: path, isDirectory: e.isFolder), name: e.name,
                                        kind: e.kind, size: e.size, modified: e.modified, unreadable: e.unreadable))
                }
            }
            if !missing.isEmpty {
                let keys: Set<URLResourceKey> = [.isDirectoryKey, .fileSizeKey, .contentModificationDateKey]
                var slots = [Entry?](repeating: nil, count: missing.count)
                await withTaskGroup(of: (Int, Entry?).self) { group in
                    var i = 0
                    let maxConcurrent = 32
                    func addNext() {
                        guard i < missing.count else { return }
                        let n = i; let url = URL(fileURLWithPath: missing[n]); i += 1
                        group.addTask {
                            guard let rv = try? url.resourceValues(forKeys: keys) else { return (n, nil) }
                            return (n, Entry(url: url, name: url.lastPathComponent,
                                             kind: classify(url: url, isDirectory: rv.isDirectory ?? false),
                                             size: Int64(rv.fileSize ?? 0),
                                             modified: rv.contentModificationDate ?? .distantPast))
                        }
                    }
                    for _ in 0..<min(maxConcurrent, missing.count) { addNext() }
                    while let (n, e) = await group.next() { slots[n] = e; addNext() }
                }
                result.append(contentsOf: slots.compactMap { $0 })
            }
            return Self.sortEntriesByCapture(result, by: sort)
        }.value
    }

    /// Recursive search by filename (and app caption) from `folder` downward.
    @concurrent nonisolated func search(in folder: URL, query: String, captions: [String: String], sort: SortKey) async -> [Entry] {
        let q = query.lowercased()
        guard !q.isEmpty else { return [] }
        return await Task.detached(priority: .userInitiated) {
            let keys: Set<URLResourceKey> = [.isDirectoryKey, .fileSizeKey, .contentModificationDateKey]
            guard let walker = FileManager.default.enumerator(
                at: folder, includingPropertiesForKeys: Array(keys), options: [.skipsHiddenFiles]) else { return [] }
            var result: [Entry] = []
            for case let url as URL in walker {
                let rv = try? url.resourceValues(forKeys: keys)
                let (isDir, unreadable) = Library.directoryStatus(of: url, statted: rv?.isDirectory)
                let entry = Entry(url: url, name: url.lastPathComponent,
                                  kind: classify(url: url, isDirectory: isDir),
                                  size: Int64(rv?.fileSize ?? 0),
                                  modified: rv?.contentModificationDate ?? .distantPast,
                                  unreadable: unreadable ? true : nil)
                let nameMatch = entry.name.lowercased().contains(q)
                let capMatch = captions[url.path]?.lowercased().contains(q) ?? false
                let ocrMatch = !nameMatch && !capMatch && (MetadataLoader.ocrTextCached(for: entry)?.contains(q) ?? false)
                let placeMatch = !nameMatch && !capMatch && !ocrMatch
                    && (MetadataLoader.placeTextCached(for: entry)?.contains(q) ?? false)
                guard nameMatch || capMatch || ocrMatch || placeMatch else { continue }
                result.append(entry)
            }
            return Self.sortEntriesByCapture(result, by: sort)
        }.value
    }

    /// Runs on-device OCR over every photo under `folder` (recursively, 8 at a time)
    /// and caches the recognized text so search can match words printed in photos.
    /// Already-indexed photos are skipped by the per-file cache. Returns the count.
    nonisolated func buildTextIndex(under folder: URL, progress: @escaping @Sendable (Int, Int) -> Void) async -> Int {
        let images = await Self.enumerateAll(folder).filter { $0.kind == .image }
        let total = images.count
        guard total > 0 else { return 0 }
        var index = 0, done = 0
        await withTaskGroup(of: Void.self) { group in
            func addNext() {
                guard index < total else { return }
                let e = images[index]; index += 1
                group.addTask { _ = await MetadataLoader.ocrText(for: e) }
            }
            for _ in 0..<min(8, total) { addNext() }
            while await group.next() != nil { done += 1; progress(done, total); addNext() }
        }
        MetadataLoader.flushOCRStore()
        return total
    }

    /// Detects faces under `folder` (cached), then groups still-unassigned faces by
    /// feature-print similarity, attaching each cluster to the closest existing
    /// person or naming a new "Person N". Existing assignments (incl. manual edits)
    /// are never disturbed. Returns the new people map; the caller persists it.
    nonisolated func findPeople(under folder: URL, existing: [String: Set<String>],
                                progress: @escaping @Sendable (Int, Int) -> Void) async -> [String: Set<String>] {
        let images = await Self.enumerateAll(folder).filter { $0.kind == .image }
        let total = images.count
        guard total > 0 else { return existing }

        var index = 0, done = 0
        await withTaskGroup(of: Void.self) { group in
            func addNext() {
                guard index < total else { return }
                let path = images[index].url.path; index += 1
                group.addTask {
                    if FaceStore.shared.faces(path) == nil {
                        FaceStore.shared.store(path, await FaceAnalysis.analyze(URL(fileURLWithPath: path)))
                    }
                }
            }
            for _ in 0..<min(12, total) { addNext() }          // wider fan-out for speed
            while await group.next() != nil {
                done += 1; progress(done, total)
                if done % 20 == 0 { FaceStore.shared.flush() }  // persist progress so a mid-scan exit resumes
                addNext()
            }
        }
        FaceStore.shared.flush()

        // Collect every face's vector, keyed faceID = "path#index".
        var vec: [String: [Float]] = [:]
        for e in images {
            for (i, f) in (FaceStore.shared.faces(e.url.path) ?? []).enumerated() where !f.print.isEmpty {
                vec["\(e.url.path)#\(i)"] = f.print
            }
        }
        let assigned = Set(existing.values.flatMap { $0 })
        let unassigned = vec.keys.filter { !assigned.contains($0) }
        let t = FaceAnalysis.sameFaceThreshold

        // Greedy-cluster the unassigned faces.
        var clusters: [[String]] = []
        var reps: [[Float]] = []
        for id in unassigned {
            guard let v = vec[id] else { continue }
            var best = -1, i = 0; var bestD = Float.greatestFiniteMagnitude
            for r in reps { let d = FaceAnalysis.distance(v, r); if d < bestD { bestD = d; best = i }; i += 1 }
            if best >= 0, bestD < t { clusters[best].append(id) } else { clusters.append([id]); reps.append(v) }
        }

        // Attach each cluster to the closest existing person, else a new "Person N".
        var people = existing
        var personRep: [String: [Float]] = [:]
        for (name, ids) in existing { if let id = ids.first(where: { vec[$0] != nil }) { personRep[name] = vec[id] } }
        var counter = 1
        for (ci, cluster) in clusters.enumerated() {
            let rep = reps[ci]
            var match: String?; var matchD = Float.greatestFiniteMagnitude
            for (name, pr) in personRep { let d = FaceAnalysis.distance(rep, pr); if d < matchD { matchD = d; match = name } }
            if let match, matchD < t {
                people[match, default: []].formUnion(cluster)
            } else {
                var name = "Person \(counter)"
                while people[name] != nil { counter += 1; name = "Person \(counter)" }
                people[name] = Set(cluster); personRep[name] = rep; counter += 1
            }
        }
        return people
    }

    // MARK: - Full index (fast search / Library)

    /// Defers the whole-drive index build (used by search / Library) a moment so it doesn't
    /// contend for drive I/O with the homepage's first listing + thumbnail prefetch on launch.
    /// A persisted snapshot of the previous index loads first, so search and the Library view
    /// are usable immediately instead of waiting out a full drive walk on every launch.
    func scheduleIndexBuild() {
        guard let root = rootURL else { return }
        indexing = true                 // show index-dependent views a loading state during the wait
        indexBuildInFlight = true       // changes noted before the walk starts wait for it, not a second walk
        Task {
            if index.isEmpty, let saved = await Self.loadIndexSnapshot(for: root), !saved.isEmpty {
                if index.isEmpty && rootURL == root {   // nothing newer arrived while we read
                    replaceIndex(saved)
                    indexing = false
                }
            }
            try? await Task.sleep(nanoseconds: 1_800_000_000)
            buildIndex()
        }
    }

    /// Walks the drive into `index`. With a loaded snapshot of this root, only folders whose
    /// modification date moved are re-read (`incrementalWalk`). The whole drive is re-read when there
    /// is no snapshot, on the old exFAT drive (whose folder dates iOS doesn't keep reliably), every
    /// sixth walk or after three days, and when `full` asks for it — a file edited in place keeps its
    /// folder's date, so only a full walk refreshes its size and date.
    func buildIndex(full: Bool = false) {
        guard let root = rootURL else { indexBuildInFlight = false; return }
        if index.isEmpty { indexing = true }    // a snapshot already loaded → refresh silently
        let rootPrefix = root.path + "/"
        let reusable = index.filter { $0.url.path.hasPrefix(rootPrefix) }
        let walks = UserDefaults.standard.integer(forKey: "photoBrowser.indexWalks") + 1
        UserDefaults.standard.set(walks, forKey: "photoBrowser.indexWalks")
        let lastFull = UserDefaults.standard.double(forKey: "photoBrowser.lastFullIndexWalk")
        let fullDue = full || reusable.isEmpty || DriveWriter.syncMode == .full
            || walks % 6 == 0 || Date().timeIntervalSince1970 - lastFull > 3 * 86_400
        indexBuildInFlight = true
        Task {
            let all: [Entry]
            if fullDue { all = await Self.enumerateAll(root) }
            else { all = await Self.incrementalWalk(root, reusing: reusable) }
            indexBuildInFlight = false
            guard rootURL == root else { return }
            if fullDue { UserDefaults.standard.set(Date().timeIntervalSince1970, forKey: "photoBrowser.lastFullIndexWalk") }
            adoptCarriedTags(before: reusable, after: all)   // files moved or copied in elsewhere bring their tags
            replaceIndex(all)
            self.indexing = false
            Self.saveIndexSnapshot(all, for: root)
            self.prewarmCaptureDates()
            // Changes noted while the walk ran may have landed behind it — patch them in now.
            if !pendingIndexFolders.isEmpty || pendingIndexRewalk { scheduleIndexPatch() }
        }
    }

    // MARK: - Keeping the index current

    /// Bumped whenever `index` is replaced or patched. Views whose results come from the index (the
    /// label modes, No Tags, Home's filters) key their reloads on it, and a background patch computed
    /// from an older snapshot checks it so it never lands on top of a newer index.
    private(set) var indexRevision = 0
    @ObservationIgnored private var indexBuildInFlight = false
    @ObservationIgnored private var pendingIndexFolders: Set<String> = []
    @ObservationIgnored private var pendingIndexRewalk = false
    @ObservationIgnored private var indexPatchTask: Task<Void, Never>?
    @ObservationIgnored private var indexSaveTask: Task<Void, Never>?

    private func replaceIndex(_ entries: [Entry]) {
        index = entries
        indexRevision += 1
    }

    /// Queues `folder` for a re-read into the index: its direct children are listed again and merged
    /// (a new subfolder is walked whole, a vanished one leaves with everything under it), so a move,
    /// import, download, save or delete shows up in search, Home's filters and the label modes at
    /// once instead of at the next launch. Called from `contentDidChange(under:)`; bursts coalesce.
    func noteIndexChange(under folder: URL) {
        guard let root = rootURL else { return }
        let p = folder.path
        guard p == root.path || p.hasPrefix(root.path + "/") else { return }
        pendingIndexFolders.insert(p)
        scheduleIndexPatch()
    }

    /// A change somewhere unnamed (a download batch, a restore): re-walk the drive, re-reading only
    /// folders whose modification date moved.
    func noteIndexChangeAnywhere() {
        guard rootURL != nil else { return }
        pendingIndexRewalk = true
        scheduleIndexPatch(after: 1_500_000_000)
    }

    private func scheduleIndexPatch(after delay: UInt64 = 700_000_000) {
        guard indexPatchTask == nil else { return }
        indexPatchTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: delay)
            await self?.runIndexPatch()
        }
    }

    private func runIndexPatch() async {
        indexPatchTask = nil
        // A walk in flight replaces the index when it ends and re-schedules what's still pending.
        guard let root = rootURL, !indexBuildInFlight else { return }
        guard !index.isEmpty else { pendingIndexFolders.removeAll(); pendingIndexRewalk = false; return }
        let folders = pendingIndexFolders, rewalk = pendingIndexRewalk
        pendingIndexFolders.removeAll(); pendingIndexRewalk = false
        let snapshot = index, generation = indexRevision
        let patched: [Entry]
        if rewalk { patched = await Self.incrementalWalk(root, reusing: snapshot) }
        else { patched = await Self.patchIndex(snapshot, refreshing: folders, root: root) }
        guard rootURL == root else { return }
        guard generation == indexRevision else {
            // The index changed while this ran — redo it against the newer one.
            pendingIndexFolders.formUnion(folders)
            if rewalk { pendingIndexRewalk = true }
            scheduleIndexPatch(after: 200_000_000)
            return
        }
        adoptCarriedTags(before: snapshot, after: patched, within: rewalk ? nil : folders)
        replaceIndex(patched)
        scheduleIndexSnapshotSave(for: root)
    }

    /// Persists the patched index a few seconds after the last change (a download lands one file
    /// at a time; writing the whole snapshot per file would be wasted work).
    private func scheduleIndexSnapshotSave(for root: URL) {
        indexSaveTask?.cancel()
        indexSaveTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 5_000_000_000)
            guard !Task.isCancelled, let self, self.rootURL == root else { return }
            Self.saveIndexSnapshot(self.index, for: root)
        }
    }

    /// Moves index entries along with a move or rename (the same exact/prefix tables `itemsMoved`
    /// builds), off the main thread; the folder re-reads that follow then only confirm it.
    nonisolated private struct IndexMove: Sendable { let old: String; let oldSlash: String; let new: String }

    private func remapIndex(exact: [String: String], folders: [IndexMove]) {
        guard !index.isEmpty, !exact.isEmpty else { return }
        let snapshot = index, generation = indexRevision
        Task {
            let moved = await Task.detached(priority: .userInitiated) { () -> [Entry] in
                snapshot.map { e in
                    let p = e.url.path
                    var np = exact[p]
                    if np == nil {
                        for f in folders where p.hasPrefix(f.oldSlash) { np = f.new + p.dropFirst(f.old.count); break }
                    }
                    guard let np, np != p else { return e }
                    let u = URL(fileURLWithPath: np, isDirectory: e.isFolder)
                    return Entry(url: u, name: u.lastPathComponent, kind: e.kind, size: e.size,
                                 modified: e.modified, unreadable: e.unreadable)
                }
            }.value
            if generation == indexRevision { replaceIndex(moved) }
            else { remapIndex(exact: exact, folders: folders) }     // the index moved on; redo on the new one
        }
    }

    /// One folder's direct children for the index, with the same exclusions and classification as
    /// the full walk and spelled under `folder`'s own path (so they match the keys the stores use).
    /// Nil when the folder is gone.
    nonisolated static func indexChildren(of folder: URL) -> [Entry]? {
        var isDir: ObjCBool = false
        guard FileManager.default.fileExists(atPath: folder.path, isDirectory: &isDir), isDir.boolValue else { return nil }
        let keys: [URLResourceKey] = [.isDirectoryKey, .fileSizeKey, .contentModificationDateKey]
        let keySet = Set(keys)
        var out: [Entry] = []
        for u in coordinatedContents(of: folder, keys: keys) {
            let name = u.lastPathComponent
            if name.hasPrefix(".") { continue }
            let rv = try? u.resourceValues(forKeys: keySet)
            let (dir, unreadable) = directoryStatus(of: u, statted: rv?.isDirectory)
            let url = folder.appendingPathComponent(name, isDirectory: dir)
            out.append(Entry(url: url, name: name, kind: classify(url: url, isDirectory: dir),
                             size: Int64(rv?.fileSize ?? 0), modified: rv?.contentModificationDate ?? .distantPast,
                             unreadable: unreadable ? true : nil))
        }
        return out
    }

    /// Re-reads `folders` (direct children only) into a copy of `snapshot`. New subfolders are walked
    /// whole; folders that vanished leave with everything under them. An empty read of a folder the
    /// index knew to hold things is treated as a drive hiccup, not an emptying, so a bad read can't
    /// wipe a subtree out of search.
    nonisolated static func patchIndex(_ snapshot: [Entry], refreshing folders: Set<String>, root: URL) async -> [Entry] {
        await Task.detached(priority: .utility) { () -> [Entry] in
            let rootPath = root.path
            let ordered = folders.filter { $0 == rootPath || $0.hasPrefix(rootPath + "/") }.sorted { $0.count < $1.count }
            guard !ordered.isEmpty else { return snapshot }
            let wanted = Set(ordered)
            var childrenOf: [String: [Entry]] = [:]
            for e in snapshot {
                let parent = (e.url.path as NSString).deletingLastPathComponent
                if wanted.contains(parent) { childrenOf[parent, default: []].append(e) }
            }
            var removed = Set<String>()
            var removedTrees: [String] = []       // "…/" prefixes dropped with everything under them
            var walkedTrees: [String] = []        // "…/" prefixes just walked whole
            var replacements: [String: Entry] = [:]
            var additions: [Entry] = []
            for folderPath in ordered {
                let under = folderPath + "/"
                if walkedTrees.contains(where: { under.hasPrefix($0) }) || removedTrees.contains(where: { under.hasPrefix($0) }) { continue }
                let old = childrenOf[folderPath] ?? []
                guard let fresh = indexChildren(of: URL(fileURLWithPath: folderPath, isDirectory: true)) else {
                    if folderPath != rootPath { removed.insert(folderPath); removedTrees.append(under) }
                    continue
                }
                if fresh.isEmpty && !old.isEmpty { continue }
                var oldByPath: [String: Entry] = [:]
                for e in old { oldByPath[e.url.path] = e }
                let freshPaths = Set(fresh.map { $0.url.path })
                for (p, e) in oldByPath where !freshPaths.contains(p) {
                    removed.insert(p)
                    if e.isFolder { removedTrees.append(p + "/") }
                }
                for e in fresh {
                    let p = e.url.path
                    if let prior = oldByPath[p] {
                        if prior.size != e.size || prior.modified != e.modified || prior.kind != e.kind
                            || prior.unreadable != e.unreadable { replacements[p] = e }
                    } else {
                        additions.append(e)
                        if e.isFolder && !e.isUnreadable {
                            additions.append(contentsOf: walkIndex(e.url))
                            walkedTrees.append(p + "/")
                        }
                    }
                }
            }
            if removed.isEmpty && replacements.isEmpty && additions.isEmpty { return snapshot }
            var result: [Entry] = []
            result.reserveCapacity(snapshot.count + additions.count)
            for e in snapshot {
                let p = e.url.path
                if removed.contains(p) { continue }
                if !removedTrees.isEmpty, removedTrees.contains(where: { p.hasPrefix($0) }) { continue }
                result.append(replacements[p] ?? e)
            }
            var present = Set(result.map { $0.url.path })
            for e in additions where present.insert(e.url.path).inserted { result.append(e) }
            return result
        }.value
    }

    /// The drive walk behind the index, reusing `snapshot` for every folder whose modification date
    /// hasn't moved: adding, removing or renaming an item changes its folder's date, so an unchanged
    /// folder's children are already known. Every folder is still visited (one stat each), because a
    /// change deep down doesn't touch its ancestors; only changed folders are re-listed.
    nonisolated static func incrementalWalk(_ root: URL, reusing snapshot: [Entry]) async -> [Entry] {
        await Task.detached(priority: .utility) { () -> [Entry] in
            var childrenOf: [String: [Entry]] = [:]
            var folderDates: [String: Date] = [:]
            for e in snapshot {
                childrenOf[(e.url.path as NSString).deletingLastPathComponent, default: []].append(e)
                if e.isFolder { folderDates[e.url.path] = e.modified }
            }
            let known = childrenOf, dates = folderDates, rootPath = root.path
            var result: [Entry] = []
            result.reserveCapacity(snapshot.count)
            var slotOf: [String: Int] = [:]          // folder path → its entry in `result`
            var level: [URL] = [root]
            while !level.isEmpty {
                let current = level
                var outcomes = [IndexLevelOutcome](repeating: IndexLevelOutcome(entries: [], date: nil), count: current.count)
                await withTaskGroup(of: (Int, IndexLevelOutcome).self) { group in
                    var next = 0
                    func addNext() {
                        guard next < current.count else { return }
                        let i = next, folder = current[i]
                        next += 1
                        group.addTask {
                            let p = folder.path
                            let now = (try? folder.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate
                            let kids = known[p]
                            if p != rootPath, let kids, let was = dates[p], let now,
                               abs(now.timeIntervalSince(was)) < 0.0005 {
                                return (i, IndexLevelOutcome(entries: kids, date: now))
                            }
                            let fresh = indexChildren(of: folder) ?? []
                            // An empty read where we knew children: keep them (a drive hiccup, not an emptying).
                            if fresh.isEmpty, let kids, !kids.isEmpty { return (i, IndexLevelOutcome(entries: kids, date: now)) }
                            return (i, IndexLevelOutcome(entries: fresh, date: now))
                        }
                    }
                    for _ in 0..<min(8, current.count) { addNext() }
                    while let (i, outcome) = await group.next() { outcomes[i] = outcome; addNext() }
                }
                var nextLevel: [URL] = []
                for (i, folder) in current.enumerated() {
                    let outcome = outcomes[i]
                    // Keep the folder's own entry on its current date, so the next walk compares right.
                    if let date = outcome.date, let slot = slotOf[folder.path], result[slot].modified != date {
                        let e = result[slot]
                        result[slot] = Entry(url: e.url, name: e.name, kind: e.kind, size: e.size,
                                             modified: date, unreadable: e.unreadable)
                    }
                    for e in outcome.entries {
                        if e.isFolder {
                            slotOf[e.url.path] = result.count
                            if !e.isUnreadable { nextLevel.append(e.url) }
                        }
                        result.append(e)
                    }
                }
                level = nextLevel
            }
            return result
        }.value
    }

    /// Persisted whole-drive index (same remount-tolerant scheme as the listing
    /// snapshots), so launch #2+ has instant search/Library while the fresh walk runs.
    private struct IndexSnapshot: Codable { let rootStable: String; let rootPath: String; let entries: [Entry] }
    /// In Application Support, not Caches: iOS purges Caches under storage pressure, and losing the
    /// snapshot means a full drive walk and an empty search until it ends.
    @ObservationIgnored nonisolated private static let indexFile: URL = {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        return base.appendingPathComponent("libraryIndex.json")
    }()
    @ObservationIgnored nonisolated private static let legacyIndexFile: URL = {
        let base = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
        return base.appendingPathComponent("libraryIndex.json")
    }()
    nonisolated private static func saveIndexSnapshot(_ entries: [Entry], for root: URL) {
        let snapshot = IndexSnapshot(rootStable: root.stableCacheID, rootPath: root.path, entries: entries)
        Task.detached(priority: .utility) {
            if let data = try? JSONEncoder().encode(snapshot) {
                try? data.write(to: indexFile, options: .atomic)
            }
        }
    }
    nonisolated private static func loadIndexSnapshot(for root: URL) async -> [Entry]? {
        await Task.detached(priority: .userInitiated) { () -> [Entry]? in
            guard let data = (try? Data(contentsOf: indexFile)) ?? (try? Data(contentsOf: legacyIndexFile)),
                  let snapshot = try? JSONDecoder().decode(IndexSnapshot.self, from: data),
                  snapshot.rootStable == root.stableCacheID else { return nil }
            if snapshot.rootPath == root.path { return snapshot.entries }
            let old = snapshot.rootPath, new = root.path
            return snapshot.entries.map { e in
                let p = e.url.path
                guard p.hasPrefix(old) else { return e }
                return Entry(url: URL(fileURLWithPath: new + p.dropFirst(old.count)),
                             name: e.name, kind: e.kind, size: e.size, modified: e.modified)
            }
        }.value
    }

    /// Fills the persistent capture-date store for the whole library in the
    /// background, so the first visit to any folder finds its dates already cached
    /// instead of paying a full EXIF/AVAsset pass (the default sort wants dates).
    /// Files already in the store short-circuit to a dictionary lookup, so on a
    /// warmed library this whole pass costs almost nothing. Runs once per launch,
    /// at background priority so it never contends with browsing.
    @ObservationIgnored private var didPrewarmDates = false
    private func prewarmCaptureDates() {
        guard !didPrewarmDates else { return }
        didPrewarmDates = true
        let media = index.filter { $0.kind == .image || $0.kind == .video }
        guard !media.isEmpty else { return }
        Task.detached(priority: .background) {
            var next = 0
            var done = 0
            await withTaskGroup(of: Void.self) { group in
                let maxConcurrent = 4       // gentle — browsing keeps priority on the drive
                func addNext() {
                    guard next < media.count else { return }
                    let e = media[next]; next += 1
                    group.addTask { _ = await MetadataLoader.captureDate(for: e) }
                }
                for _ in 0..<min(maxConcurrent, media.count) { addNext() }
                while await group.next() != nil {
                    done += 1
                    if done % 500 == 0 { MetadataLoader.scheduleDateStoreFlush() }   // debounced; survive an early exit
                    addNext()
                }
            }
            MetadataLoader.flushDateStore()   // final: persist everything from the full index walk
        }
    }

    /// Ensures `folder` has a cover thumbnail, picking a **random** photo/video from inside it
    /// (descending into subfolders when it holds only folders). Called lazily as folder cells
    /// appear, so covers fill in as you browse without waiting on the whole-drive index. A
    /// no-op if the folder already has a cover or contains no media. Off-main directory scan;
    /// the cover is set on the main actor.
    func ensureRandomCover(for folder: URL) async {
        guard folderCovers[folder.path] == nil else { return }
        // Profile folders show their avatar (set on download), not a random item.
        guard instagramInfo(for: folder) == nil, tiktokInfo(for: folder) == nil,
              ofInfo(for: folder) == nil else { return }
        guard let pick = await Self.randomMedia(in: folder) else { return }
        let entry = Entry(url: pick, name: pick.lastPathComponent,
                          kind: classify(url: pick, isDirectory: false), size: 0, modified: Date())
        guard let img = await Thumbnailer.shared.thumbnail(
                  for: entry, size: CGSize(width: 240, height: 240), scale: 2) else { return }
        guard folderCovers[folder.path] == nil, pendingAutoCovers[folder.path] == nil else { return }
        // Encode and write off the main thread (the covers folder is in the app's container, not on
        // the drive), then publish in a batch: scrolling Home assigns dozens of covers, and each
        // assignment redrew the grid and re-saved the whole cover store on the main thread.
        let dir = coversDirectory
        let name: String? = await Task.detached(priority: .utility) { () -> String? in
            guard let data = img.jpegData(compressionQuality: 0.9) else { return nil }
            let name = UUID().uuidString + ".jpg"
            return (try? data.write(to: dir.appendingPathComponent(name))) != nil ? name : nil
        }.value
        guard let name else { return }
        guard folderCovers[folder.path] == nil, pendingAutoCovers[folder.path] == nil else {
            try? FileManager.default.removeItem(at: dir.appendingPathComponent(name))   // set meanwhile
            return
        }
        pendingAutoCovers[folder.path] = name
        guard autoCoverFlush == nil else { return }
        autoCoverFlush = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 300_000_000)
            self?.publishAutoCovers()
        }
    }

    @ObservationIgnored private var pendingAutoCovers: [String: String] = [:]
    @ObservationIgnored private var autoCoverFlush: Task<Void, Never>?

    /// Applies the auto-picked covers gathered in the last moment as one change and one save. A
    /// cover set by hand in the meantime wins; its auto pick is discarded.
    private func publishAutoCovers() {
        autoCoverFlush = nil
        let picks = pendingAutoCovers
        pendingAutoCovers.removeAll()
        guard !picks.isEmpty else { return }
        var updated = folderCovers
        for (path, name) in picks {
            if updated[path] == nil { updated[path] = name }
            else { try? FileManager.default.removeItem(at: coversDirectory.appendingPathComponent(name)) }
        }
        folderCovers = updated
        FilePrefs.shared.set(folderCovers, forKey: "photoBrowser.folderCovers")
    }

    /// A random photo/video somewhere under `folder`: prefers a direct child, otherwise
    /// descends breadth-first (bounded) into subfolders for a representative item. Reads only
    /// the folders it needs, off the main actor.
    nonisolated static func randomMedia(in folder: URL) async -> URL? {
        await Task.detached(priority: .utility) {
            let fm = FileManager.default
            var level = [folder]
            var depth = 0
            while !level.isEmpty, depth < 8 {
                var media: [URL] = []
                var subdirs: [URL] = []
                for dir in level {
                    let items = (try? fm.contentsOfDirectory(
                        at: dir, includingPropertiesForKeys: [.isDirectoryKey], options: [.skipsHiddenFiles])) ?? []
                    for u in items {
                        if (try? u.resourceValues(forKeys: [.isDirectoryKey]))?.isDirectory == true { subdirs.append(u) }
                        else if [.image, .video].contains(classify(url: u, isDirectory: false)) { media.append(u) }
                    }
                }
                if let pick = media.randomElement() { return pick }   // prefer the shallowest media
                level = subdirs
                depth += 1
            }
            return nil
        }.value
    }

    nonisolated static func enumerateAll(_ root: URL) async -> [Entry] {
        await Task.detached(priority: .utility) { walkIndex(root) }.value
    }

    /// Recursive walk of `folder` for the index (synchronous; callers run it off the main actor).
    /// Every entry is spelled under `folder`'s own path: the directory enumerator can hand back the
    /// symlink-resolved spelling (`/private/var/…` for `/var/…`), and an index whose paths differ
    /// from the keys the stores were written under shows tagged files as untagged in No Tags and
    /// drops their hearts and labels.
    nonisolated static func walkIndex(_ folder: URL) -> [Entry] {
        let keys: Set<URLResourceKey> = [.isDirectoryKey, .fileSizeKey, .contentModificationDateKey]
        guard let walker = FileManager.default.enumerator(
            at: folder, includingPropertiesForKeys: Array(keys), options: [.skipsHiddenFiles]) else { return [] }
        let base = folder.path
        // Each spelling the walker might use for `folder`, longest first.
        var spellings = [base]
        let resolved = folder.resolvingSymlinksInPath().path
        if resolved != base { spellings.append(resolved) }
        if base.hasPrefix("/private/") { spellings.append(String(base.dropFirst("/private".count))) }
        else if base.hasPrefix("/var/") { spellings.append("/private" + base) }
        spellings.sort { $0.count > $1.count }
        var result: [Entry] = []
        for case let raw as URL in walker {
            let rawPath = raw.path
            var relative: Substring?
            for s in spellings where rawPath.hasPrefix(s + "/") { relative = rawPath.dropFirst(s.count + 1); break }
            guard let relative else { continue }
            // Never surface app-internal dot-directories (e.g. `.Trash`) or dot-files: the
            // file-provider drive can ignore `.skipsHiddenFiles`, which would otherwise leak
            // trashed items into search / Places / the indexes. Checked below the walked folder
            // only, so a root that itself lives under a dot-path isn't wholesale excluded.
            if relative.split(separator: "/").contains(where: { $0.hasPrefix(".") }) { continue }
            let rv = try? raw.resourceValues(forKeys: keys)
            // Same classification as the grid (`directoryStatus`): an entry iOS can't stat is not
            // a 0 KB file to be hidden, it's usually a damaged folder.
            let (isDir, unreadable) = Library.directoryStatus(of: raw, statted: rv?.isDirectory)
            let url = URL(fileURLWithPath: base + "/" + relative, isDirectory: isDir)
            result.append(Entry(url: url, name: url.lastPathComponent,
                                kind: classify(url: url, isDirectory: isDir),
                                size: Int64(rv?.fileSize ?? 0),
                                modified: rv?.contentModificationDate ?? .distantPast,
                                unreadable: unreadable ? true : nil))
        }
        return result
    }

    /// One folder's re-read result inside `incrementalWalk`.
    nonisolated private struct IndexLevelOutcome: Sendable { let entries: [Entry]; let date: Date? }

    /// In-memory search over the prebuilt index (instant once the index exists).
    /// Matches folder names, file names, app captions, OCR'd photo text, and
    /// indexed place names — deduped by URL (a folder can be found both as an
    /// index entry and via parent expansion, and duplicate ids broke the grid).
    func searchIndex(under folder: URL, query: String, captions: [String: String], sort: SortKey) -> [Entry] {
        let q = query.lowercased()
        let base = folder.path
        var matches: [Entry] = []
        var seen = Set<String>()                           // dedup across both match phases
        var parents = Set<String>()                        // folders holding indexed entries (for folder-name search)
        for e in index {
            let p = e.url.path
            guard p == base || p.hasPrefix(base + "/") else { continue }
            if e.name.lowercased().contains(q) || (captions[p]?.lowercased().contains(q) ?? false)
                || (tags[p]?.contains { $0.lowercased().contains(q) } ?? false)
                || (MetadataLoader.ocrTextCached(for: e)?.contains(q) ?? false)       // text inside photos
                || (MetadataLoader.placeTextCached(for: e)?.contains(q) ?? false)     // indexed place names
                || (aiGenerations[p].map { $0.model.lowercased().contains(q) || $0.prompt.lowercased().contains(q) } ?? false) {  // AI model / prompt
                if seen.insert(p).inserted { matches.append(e) }
            }
            parents.insert((p as NSString).deletingLastPathComponent)
        }
        // Safety net for folders the index snapshot may lack (created after the last
        // build): expand every matched entry's ancestor folders and match their names.
        var folders = Set<String>()
        for parent in parents {
            var dir = parent
            while dir.count > base.count, dir.hasPrefix(base), folders.insert(dir).inserted {
                dir = (dir as NSString).deletingLastPathComponent
            }
        }
        for fp in folders where ((fp as NSString).lastPathComponent).lowercased().contains(q) && !seen.contains(fp) {
            seen.insert(fp)
            let u = URL(fileURLWithPath: fp, isDirectory: true)
            matches.append(Entry(url: u, name: u.lastPathComponent, kind: .folder, size: 0, modified: .distantPast))
        }
        return Self.sortEntriesByCapture(matches, by: sort)
    }

    /// Scans every photo's GPS under `folder` (cached per file, ImageIO only) and
    /// reverse-geocodes each distinct ~1km location once, so search can match
    /// place names ("paris", "brooklyn", …). The geocoding pass is capped per run
    /// (CLGeocoder is rate-limited) — re-running continues where it left off.
    nonisolated func buildLocationIndex(under folder: URL,
                                        progress: @escaping @Sendable (Double) -> Void) async -> (photos: Int, places: Int) {
        let images = await Self.enumerateAll(folder).filter { $0.kind == .image || $0.kind == .video }
        let total = images.count
        guard total > 0 else { return (0, 0) }
        var index = 0, done = 0
        await withTaskGroup(of: Void.self) { group in
            func addNext() {
                guard index < total else { return }
                let e = images[index]; index += 1
                group.addTask { _ = await MetadataLoader.gpsBin(for: e) }
            }
            for _ in 0..<min(8, total) { addNext() }
            while await group.next() != nil {
                done += 1
                if done % 25 == 0 || done == total { progress(0.5 * Double(done) / Double(total)) }
                addNext()
            }
        }
        MetadataLoader.flushPlaceStore()
        let named = await MetadataLoader.geocodeUnnamedBins { d, t in
            progress(0.5 + 0.5 * Double(d) / Double(max(t, 1)))
        }
        return (total, named)
    }

    // MARK: - Choosing / restoring the root folder

    func chooseFolder(_ url: URL) {
        if let prev = activeRoot { prev.stopAccessingSecurityScopedResource() }
        _ = url.startAccessingSecurityScopedResource()   // best-effort; keep for session
        waitingForDrive = false
        activeRoot = url
        rootURL = url
        rootName = url.lastPathComponent
        DriveWriter.configureForVolume(at: url)   // tune write durability to the drive's filesystem
        path = []
        if let data = try? url.bookmarkData(options: [], includingResourceValuesForKeys: nil, relativeTo: nil) {
            UserDefaults.standard.set(data, forKey: bookmarkKey)
        }
        rekeyRootIfRemounted(to: url.path)   // carry labels/captions across a drive reconnect (new mount UUID)
        migrateInstagramPersonFolders()   // reshape before indexing so the index is current
        restorePersonFolderCovers()       // re-seed person-folder thumbnails lost to the first migration
        BackgroundDownloader.shared.activate()   // reconnect to the background session
        processPendingTikTok()            // file anything that finished while we were closed
        purgeExpiredTrash()               // drop trashed items past their 30-day window
        scheduleIndexBuild()
        scheduleTagSync(after: 1)         // pick up tags added in Photo Browser for Mac while the drive was on the Mac
    }

    func restoreLastFolder() {
        guard let data = UserDefaults.standard.data(forKey: bookmarkKey) else { return }
        var stale = false
        guard let url = try? URL(resolvingBookmarkData: data, options: [],
                                 relativeTo: nil, bookmarkDataIsStale: &stale) else {
            // The bookmark exists but won't resolve — the drive isn't plugged in
            // (yet). Don't drop the library; wait and retry (reconnectIfNeeded).
            waitingForDrive = true
            return
        }
        _ = url.startAccessingSecurityScopedResource()
        // Resolution can also succeed against a volume that isn't actually mounted;
        // treat an unreachable root the same as a failed resolve.
        guard FileManager.default.fileExists(atPath: url.path) else {
            url.stopAccessingSecurityScopedResource()
            waitingForDrive = true
            return
        }
        if stale, let fresh = try? url.bookmarkData(options: [], includingResourceValuesForKeys: nil, relativeTo: nil) {
            UserDefaults.standard.set(fresh, forKey: bookmarkKey)   // refresh the bookmark after a remount
        }
        waitingForDrive = false
        activeRoot = url
        rootURL = url
        rootName = url.lastPathComponent
        DriveWriter.configureForVolume(at: url)   // tune write durability to the drive's filesystem
        rekeyRootIfRemounted(to: url.path)   // carry labels/captions across a drive reconnect (new mount UUID)
        migrateInstagramPersonFolders()   // reshape before indexing so the index is current
        restorePersonFolderCovers()       // re-seed person-folder thumbnails lost to the first migration
        BackgroundDownloader.shared.activate()   // reconnect to the background session
        processPendingTikTok()            // file anything that finished while we were closed
        purgeExpiredTrash()               // drop trashed items past their 30-day window
        scheduleIndexBuild()
        scheduleTagSync(after: 1)         // pick up tags added in Photo Browser for Mac while the drive was on the Mac
    }

    /// Re-checks drive availability. Cheap when everything is fine, so it's safe to
    /// call on every foreground and from the waiting screen's retry loop. Covers:
    /// a failed launch restore (drive plugged in later), and a root that vanished
    /// mid-session because the drive was unplugged — including coming back under a
    /// **new** mount path, which the bookmark re-resolves to.
    func reconnectIfNeeded() {
        if rootURL == nil {
            if hasSavedBookmark { restoreLastFolder() }
            return
        }
        guard let root = rootURL else { return }
        if FileManager.default.fileExists(atPath: root.path) {
            waitingForDrive = false
            return
        }
        guard let data = UserDefaults.standard.data(forKey: bookmarkKey) else { waitingForDrive = true; return }
        var stale = false
        guard let fresh = try? URL(resolvingBookmarkData: data, options: [],
                                   relativeTo: nil, bookmarkDataIsStale: &stale),
              fresh.path != root.path,
              FileManager.default.fileExists(atPath: fresh.path) else {
            waitingForDrive = true          // still gone — keep the session, keep retrying
            return
        }
        // The drive is back under a new mount path: swap the root over, re-key all
        // path-keyed metadata, and drop the (now dead-pathed) navigation stack.
        root.stopAccessingSecurityScopedResource()
        _ = fresh.startAccessingSecurityScopedResource()
        if stale, let d = try? fresh.bookmarkData(options: [], includingResourceValuesForKeys: nil, relativeTo: nil) {
            UserDefaults.standard.set(d, forKey: bookmarkKey)
        }
        waitingForDrive = false
        activeRoot = fresh
        rootURL = fresh
        rootName = fresh.lastPathComponent
        DriveWriter.configureForVolume(at: fresh)   // tune write durability to the drive's filesystem
        path = []
        rekeyRootIfRemounted(to: fresh.path)
        processPendingTikTok()
        scheduleIndexBuild()
        scheduleTagSync(after: 1)
        contentDidChange()
    }

    /// When an external drive is replugged it remounts under a new `…/userfsd/<UUID>/…` path, so
    /// every absolute-path key (Favorites, To AI, captions, folder covers, Instagram/TikTok records,
    /// birthdays, likes, …) would silently orphan. Detect a remount of the *same* drive folder —
    /// identical drive-relative path, different mount UUID — and re-key all of that data from the
    /// old root prefix to the new one, once. A genuinely different folder is left untouched.
    ///
    /// The last path is remembered **per root** (`LocalSync.rootID`: a drive's drive-relative id, one fixed
    /// name for the iPhone's Local Folders), not just for the root opened last: with Local Folders to switch
    /// to and back from, the drive may well have remounted while the other root was the open one — and the
    /// local root's own container path changes with a reinstall.
    func rekeyRootIfRemounted(to newRoot: String) {
        let key = "photoBrowser.lastRootPath"
        let ud = UserDefaults.standard
        let id = LocalSync.rootID(newRoot)
        var byID = (ud.dictionary(forKey: LocalSync.rootPathsKey) as? [String: String]) ?? [:]
        var oldRoot = byID[id]
        if oldRoot == nil, let last = ud.string(forKey: key), LocalSync.rootID(last) == id { oldRoot = last }
        ud.set(newRoot, forKey: key)
        byID[id] = newRoot
        ud.set(byID, forKey: LocalSync.rootPathsKey)
        guard let oldRoot, oldRoot != newRoot else { return }
        applyRemap { p in (p == oldRoot || p.hasPrefix(oldRoot + "/")) ? newRoot + p.dropFirst(oldRoot.count) : p }
    }

    func goHome() { path.removeAll() }

    /// Notices a drive unplugged while the app sits idle (a reload would notice too, but nothing
    /// reloads while you're just looking), so the "Drive disconnected" banner shows at once instead
    /// of a grid whose taps do nothing. One `stat` of the root, off the main thread.
    func checkDrivePresence() async {
        guard let root = rootURL, !waitingForDrive else { return }
        let path = root.path
        let present = await Task.detached(priority: .utility) { FileManager.default.fileExists(atPath: path) }.value
        if !present, rootURL == root, !waitingForDrive { waitingForDrive = true }
    }

    /// Reads capture dates (EXIF/creation) for the given files, bounded to a few
    /// concurrent reads so big folders don't stall.
    @concurrent nonisolated func captureDates(for entries: [Entry]) async -> [URL: Date] {
        // Known dates in one locked pass; read tasks only for files never read before.
        let (known, files) = MetadataLoader.cachedCaptureDates(for: entries)
        guard !files.isEmpty else { return known }
        var result = known
        var index = 0
        let maxConcurrent = 12
        await withTaskGroup(of: (URL, Date?).self) { group in
            func addNext() {
                guard index < files.count else { return }
                let e = files[index]; index += 1
                group.addTask { (e.url, await MetadataLoader.captureDate(for: e)) }
            }
            for _ in 0..<min(maxConcurrent, files.count) { addNext() }
            while let (url, date) = await group.next() {
                if let date { result[url] = date }
                addNext()
            }
        }
        MetadataLoader.scheduleDateStoreFlush()    // persist any newly-read dates (debounced)
        return result
    }

    /// A folder's finished Location-menu result, so reopening the menu is instant: kept while the
    /// folder holds the same files (cleared with the listing on any content change) and only once
    /// every located file has a name — a partial result (offline, geocoder throttled) is recomputed
    /// next time so the missing names get another go. The per-file GPS and per-place names are
    /// persisted anyway (the place index); this just skips re-deriving the folder's view of them.
    @ObservationIgnored private var placeLabelsCache: [String: (urls: Set<URL>, labels: [URL: String])] = [:]

    /// `placeLabels(for:)` with the per-folder cache in front of it.
    func placeLabels(in folder: URL, for entries: [Entry],
                     progress: @escaping @Sendable (String) -> Void) async -> [URL: String] {
        let urls = Set(entries.map(\.url))
        if let hit = placeLabelsCache[folder.path], hit.urls == urls { return hit.labels }
        let labels = await placeLabels(for: entries, progress: progress)
        let media = entries.filter { $0.kind == .image || $0.kind == .video }.count
        if labels.count == media { placeLabelsCache[folder.path] = (urls, labels) }   // complete: every file resolved
        return labels
    }

    /// Place labels ("Hauppauge, NY") for the Location filter: each file's GPS bin is read (cached on
    /// disk, like capture dates), then every distinct bin without a label is named through the
    /// rate-limited geocoder — at most `geocodeLimit` per call, so a never-indexed, well-travelled
    /// folder shows what it can now and names the rest next time. Files with no location map to "";
    /// a file whose bin isn't named yet is left out. `progress` gets a short status line.
    @concurrent nonisolated func placeLabels(for entries: [Entry], geocodeLimit: Int = 60,
                                 progress: @escaping @Sendable (String) -> Void) async -> [URL: String] {
        let files = entries.filter { $0.kind == .image || $0.kind == .video }
        guard !files.isEmpty else { return [:] }
        var bins: [URL: String] = [:]
        var index = 0, done = 0
        let maxConcurrent = 12
        await withTaskGroup(of: (URL, String).self) { group in
            func addNext() {
                guard index < files.count else { return }
                let e = files[index]; index += 1
                group.addTask { (e.url, await MetadataLoader.gpsBin(for: e)) }
            }
            for _ in 0..<min(maxConcurrent, files.count) { addNext() }
            while let (url, bin) = await group.next() {
                bins[url] = bin
                done += 1
                if done % 50 == 0 { progress("Reading locations… \(done) of \(files.count)") }
                addNext()
            }
        }
        let unnamed = Set(bins.values.filter { !$0.isEmpty && MetadataLoader.placeLabel(forBin: $0) == nil }).sorted()
        if !unnamed.isEmpty {
            progress("Naming places…")
            _ = await MetadataLoader.geocodeBins(Array(unnamed.prefix(geocodeLimit))) { d, t in
                progress("Naming places… \(d) of \(t)")
            }
        }
        MetadataLoader.flushPlaceStore()
        var labels: [URL: String] = [:]
        for (url, bin) in bins {
            if bin.isEmpty { labels[url] = "" }
            else if let label = MetadataLoader.placeLabel(forBin: bin) { labels[url] = label.isEmpty ? "Unnamed place" : label }
        }
        return labels
    }

    /// Reads dimensions + HDR for media files (for resolution/HDR filters).
    @concurrent nonisolated func mediaSpecs(for entries: [Entry]) async -> [URL: MediaSpec] {
        let (known, media) = MetadataLoader.cachedMediaSpecs(for: entries)
        guard !media.isEmpty else { return known }
        var result = known
        var index = 0
        let maxConcurrent = 8
        await withTaskGroup(of: (URL, MediaSpec).self) { group in
            func addNext() {
                guard index < media.count else { return }
                let e = media[index]; index += 1
                group.addTask { (e.url, await MetadataLoader.mediaSpec(for: e)) }
            }
            for _ in 0..<min(maxConcurrent, media.count) { addNext() }
            while let (url, spec) = await group.next() {
                result[url] = spec
                addNext()
            }
        }
        MetadataLoader.flushSpecStore()    // persist any newly-read specs
        return result
    }

    // MARK: - Folder year index (for hiding folders under a year filter)

    /// Years present anywhere under a folder (capture date, else file modified).
    /// Cached per folder path and cleared on `contentDidChange`; computed lazily
    /// off the main thread, reusing the per-file capture-date cache.
    @ObservationIgnored private var folderYearsCache: [String: Set<Int>] = [:]

    func folderYears(of folder: URL) async -> Set<Int> {
        if let cached = folderYearsCache[folder.path] { return cached }
        let (media, modified) = await Self.walkMedia(of: folder)
        let dates = await captureDates(for: media)
        let cal = Calendar.current
        var years = Set<Int>()
        for (i, e) in media.enumerated() {
            years.insert(cal.component(.year, from: dates[e.url] ?? modified[i]))
        }
        folderYearsCache[folder.path] = years
        return years
    }

    /// Every media file under `folder` (recursively) with its file modified date.
    private nonisolated static func walkMedia(of folder: URL) async -> (media: [Entry], modified: [Date]) {
        await Task.detached(priority: .utility) { () -> ([Entry], [Date]) in
            var media: [Entry] = []
            var modified: [Date] = []
            let keys: Set<URLResourceKey> = [.isDirectoryKey, .contentModificationDateKey]
            guard let walker = FileManager.default.enumerator(at: folder, includingPropertiesForKeys: Array(keys),
                                                              options: [.skipsHiddenFiles]) else { return ([], []) }
            for case let url as URL in walker {
                let rv = try? url.resourceValues(forKeys: keys)
                if rv?.isDirectory == true { continue }
                let kind = classify(url: url, isDirectory: false)
                guard kind == .image || kind == .video else { continue }
                media.append(Entry(url: url, name: url.lastPathComponent, kind: kind, size: 0, modified: .distantPast))
                modified.append(rv?.contentModificationDate ?? .distantPast)
            }
            return (media, modified)
        }.value
    }

    // MARK: - Folder statistics (Get Info)

    @concurrent nonisolated func folderStats(of folder: URL) async -> FolderStats {
        // 1) Walk the tree: counts, size, and the media list (off the main thread).
        let base = await Task.detached(priority: .userInitiated) { () -> FolderStats in
            var stats = FolderStats()
            let fm = FileManager.default
            if let rv = try? folder.resourceValues(forKeys: [.creationDateKey, .contentModificationDateKey]) {
                stats.created = rv.creationDate
                stats.modified = rv.contentModificationDate
            }
            let keys: Set<URLResourceKey> = [.isDirectoryKey, .fileSizeKey, .contentModificationDateKey]
            guard let walker = fm.enumerator(at: folder, includingPropertiesForKeys: Array(keys),
                                             options: [.skipsHiddenFiles]) else { return stats }
            for case let url as URL in walker {
                let rv = try? url.resourceValues(forKeys: keys)
                if rv?.isDirectory == true { stats.subfolders += 1; continue }
                stats.size += Int64(rv?.fileSize ?? 0)
                let kind = classify(url: url, isDirectory: false)
                if kind == .image { stats.photos += 1 }
                else if kind == .video { stats.videos += 1 }
                if kind == .image || kind == .video {
                    stats.mediaURLs.append(url)
                    stats.mediaModified.append(rv?.contentModificationDate ?? .distantPast)
                }
            }
            return stats
        }.value

        // 2) Date span from capture dates (fallback to modified) for the media found.
        var stats = base
        let mediaEntries = base.mediaURLs.map {
            Entry(url: $0, name: $0.lastPathComponent, kind: classify(url: $0, isDirectory: false), size: 0, modified: .distantPast)
        }
        let dates = await captureDates(for: mediaEntries)
        for (i, url) in base.mediaURLs.enumerated() {
            let d = dates[url] ?? base.mediaModified[i]
            if stats.minDate == nil || d < stats.minDate! { stats.minDate = d }
            if stats.maxDate == nil || d > stats.maxDate! { stats.maxDate = d }
        }
        stats.mediaURLs = []; stats.mediaModified = []   // don't retain
        return stats
    }

    // MARK: - Listing a single directory (non-recursive, off the main thread)

    /// Just the immediate **subfolders** of `folder`, A–Z — for the Move/Copy/Cover pickers.
    /// Reuses an already-loaded full listing when we have one; otherwise it enumerates with the
    /// directory flag prefetched and *skips statting files entirely* (size/date/type), which is
    /// the slow part on an external drive — so the picker shows folder names near-instantly.
    func subfolders(of folder: URL) async -> [Entry] {
        if let cached = cachedListing(of: folder) { return cached.filter(\.isFolder) }
        return await Self.scanSubfolders(of: folder)
    }

    nonisolated static func scanSubfolders(of folder: URL) async -> [Entry] {
        await Task.detached(priority: .userInitiated) {
            let urls = coordinatedContents(of: folder, keys: [.isDirectoryKey])
            return urls.filter { (try? $0.resourceValues(forKeys: [.isDirectoryKey]))?.isDirectory == true }
                .map { Entry(url: $0, name: $0.lastPathComponent, kind: .folder, size: 0, modified: .distantPast) }
                .sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        }.value
    }

    /// Lists a directory's immediate contents **through `NSFileCoordinator`**. On an exFAT /
    /// external drive surfaced by iOS's file provider, an uncoordinated `contentsOfDirectory`
    /// can return the provider's *stale* cached enumeration — so folders another app (e.g.
    /// Finder copying from the Mac) added to the volume sometimes never appear in the grid.
    /// A coordinated read makes the system reconcile those outside changes before enumerating.
    /// Falls back to a direct read if coordination is unavailable (never worse than before).
    nonisolated static func coordinatedContents(of folder: URL, keys: [URLResourceKey]) -> [URL] {
        let fm = FileManager.default
        func fmRead(_ u: URL, _ prefetch: [URLResourceKey]) -> [URL] {
            (try? fm.contentsOfDirectory(at: u, includingPropertiesForKeys: prefetch, options: [.skipsHiddenFiles])) ?? []
        }
        var result: [URL] = []
        var coordErr: NSError?
        NSFileCoordinator().coordinate(readingItemAt: folder, options: [], error: &coordErr) { u in
            result = fmRead(u, keys)
        }
        if result.isEmpty { result = fmRead(folder, keys) }   // coordination unavailable → plain read
        // Some exFAT/file-provider folders (large directories especially) fail FileManager's
        // resource-value prefetch — retry with no prefetch.
        if result.isEmpty { result = fmRead(folder, []) }
        // Streaming enumerator: a shallow, lazy walk that can survive very large exFAT directories
        // (thousands of entries) where contentsOfDirectory — which materializes the whole listing and
        // prefetches through the file provider — times out with NSCocoaErrorDomain 256.
        if result.isEmpty, let en = fm.enumerator(at: folder, includingPropertiesForKeys: [.isDirectoryKey],
                                                  options: [.skipsHiddenFiles, .skipsSubdirectoryDescendants]) {
            var urls: [URL] = []
            for case let u as URL in en { urls.append(u) }
            result = urls
        }
        // Last resort: a raw POSIX readdir (rarely works on the iOS file provider, but harmless).
        if result.isEmpty, let posix = posixContents(of: folder) { result = posix }
        return result
    }

    /// Every way of reading `folder`, **merged** — for "Force Refresh from Drive". The normal
    /// reader stops at the first strategy that returns anything, so when iOS's external-drive layer
    /// hands the coordinated read a stale cached enumeration (folders made in Finder on a Mac never
    /// appear), the fresher answer another path might give is never consulted. Here each URL's
    /// cached resource values are dropped and the coordinated, URL, path-based, enumerator and POSIX
    /// listings are unioned by name. (It used to `F_FULLFSYNC` the folder first — flushing a folder is
    /// what makes iOS unable to open it, see `DriveWriter.fullSync`.) Returns the merged URLs and how many names only the extra
    /// reads saw. Slower than `coordinatedContents`; only for the explicit refresh.
    nonisolated static func thoroughContents(of folder: URL) -> (urls: [URL], extra: Int) {
        let fm = FileManager.default
        var dir = URL(fileURLWithPath: folder.path, isDirectory: true)
        dir.removeAllCachedResourceValues()
        let primary = coordinatedContents(of: dir, keys: [.isDirectoryKey])
        var byName: [String: URL] = [:]
        for u in primary { byName[u.lastPathComponent] = u }
        let baseline = byName.count
        // Names only the extra reads report must not be stale-cache ghosts (see `existsOrDamaged`).
        func add(_ urls: [URL]) {
            for u in urls where byName[u.lastPathComponent] == nil && existsOrDamaged(u) {
                byName[u.lastPathComponent] = u
            }
        }
        add((try? fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil, options: [])) ?? [])
        add(((try? fm.contentsOfDirectory(atPath: dir.path)) ?? []).map { dir.appendingPathComponent($0) })
        if let en = fm.enumerator(at: dir, includingPropertiesForKeys: nil,
                                  options: [.skipsSubdirectoryDescendants, .skipsPackageDescendants]) {
            var urls: [URL] = []
            for case let u as URL in en { urls.append(u) }
            add(urls)
        }
        add(posixContents(of: dir) ?? [])
        let urls = Array(byName.values)
        for var u in urls { u.removeAllCachedResourceValues() }
        return (urls, byName.count - baseline)
    }

    /// Prepares an explicit "Force Refresh from Drive": re-checks the drive (it may have come back
    /// under a new mount path after a trip to the Mac), re-opens the security-scoped bookmark so the
    /// file provider re-materializes it, and drops this folder's cached listings so nothing stale is
    /// painted first. The caller then lists with `thorough: true`.
    func prepareForceRefresh(of folder: URL) {
        reconnectIfNeeded()
        if let data = UserDefaults.standard.data(forKey: bookmarkKey) {
            var stale = false
            if let fresh = try? URL(resolvingBookmarkData: data, options: [], relativeTo: nil, bookmarkDataIsStale: &stale),
               fresh.startAccessingSecurityScopedResource() {
                fresh.stopAccessingSecurityScopedResource()   // balanced: the root's own access stays open
            }
        }
        // Drop the cached listing WITHOUT bumping `changeToken`: a bump makes every FolderView queue a
        // normal reload behind the thorough one, and that stale re-list then overwrote the merged
        // result — which is why Force Refresh appeared to do nothing.
        evictListing(of: folder)
    }

    /// Forgets the in-memory listing of `folder` (and its year set) without signalling a change.
    func evictListing(of folder: URL) {
        listingCache.removeValue(forKey: folder.path)
        listingOrder.removeAll { $0 == folder.path }
        folderYearsCache.removeValue(forKey: folder.path)
        placeLabelsCache.removeValue(forKey: folder.path)
    }

    /// Raw POSIX `opendir`/`readdir` listing (non-recursive), skipping dot-files. Returns nil only if
    /// the directory can't be opened at all. This succeeds on some large/awkward exFAT directories
    /// that `FileManager.contentsOfDirectory` fails on, because it neither prefetches attributes nor
    /// materializes the whole listing up front.
    nonisolated static func posixContents(of folder: URL) -> [URL]? {
        guard let dirp = opendir(folder.path) else { return nil }
        defer { closedir(dirp) }
        var urls: [URL] = []
        while let entry = readdir(dirp) {
            var d = entry.pointee
            let cap = MemoryLayout.size(ofValue: d.d_name)   // compute before borrowing d.d_name exclusively
            let name = withUnsafePointer(to: &d.d_name) {
                $0.withMemoryRebound(to: CChar.self, capacity: cap) { String(cString: $0) }
            }
            if name == "." || name == ".." || name.hasPrefix(".") { continue }
            urls.append(folder.appendingPathComponent(name))
        }
        return urls
    }

    @concurrent nonisolated func listing(of folder: URL, sort: SortKey, thorough: Bool = false) async -> [Entry] {
        // Enumerate names only (fast), then read each file's size/date/type concurrently.
        // On a slow external/file-provider drive each stat blocks, so overlapping them is
        // the difference between a folder opening instantly and taking 5–30s; on a local
        // SSD it's neutral. The directory read itself stays on a detached task.
        let urls: [URL] = await Task.detached(priority: .userInitiated) {
            let fm = FileManager.default
            // Coordinated read so folders added on the exFAT/external drive by another app are
            // reconciled before enumeration (see `coordinatedContents`). Retry once if the drive
            // hands back nothing while the folder plainly exists — the provider can still be
            // materializing right after a remount, which is the intermittent "empty grid" case.
            // Prefetch `.isDirectoryKey` so the returned URLs already know folder-vs-file (and carry a
            // trailing slash) — that lets the huge-folder path below classify each entry with zero
            // extra stats.
            // `thorough` (Force Refresh): merge every reading strategy instead of trusting the first.
            var all = thorough ? Self.thoroughContents(of: folder).urls
                               : Self.mergedContents(of: folder)
            if all.isEmpty, fm.fileExists(atPath: folder.path) {
                try? await Task.sleep(nanoseconds: 400_000_000)
                all = Self.coordinatedContents(of: folder, keys: [.isDirectoryKey])
            }
            // The Files / exFAT file-provider often ignores `.skipsHiddenFiles`, so dot-files leak
            // into the grid: our own `.pbtmp_*` transients, and macOS's `.sb-*` atomic-write temps.
            // Hide every dot-file — and sweep away STALE `.sb-*` orphans (a brown-out interrupted the
            // download's atomic write, so the temp never got renamed to the real photo). Only delete
            // ones older than 2 minutes so an in-flight write is never yanked out from under itself.
            var visible: [URL] = []
            for u in all {
                let name = u.lastPathComponent
                if name.hasPrefix(".") {
                    if (name.hasPrefix(".sb-") || name.hasPrefix(".pbtmp_")),
                       let mod = try? u.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate,
                       Date().timeIntervalSince(mod) > 120 {
                        try? fm.removeItem(at: u)
                    }
                    continue
                }
                // pornpics downloader sidecars (gallery.json / pornstar.json) are data for the
                // Categories filter, not something to browse.
                if GalleryCategories.isSidecar(u) { continue }
                visible.append(u)
            }
            return visible
        }.value
        guard !urls.isEmpty else { return [] }

        // Very large folders: DON'T stat every entry up front. A folder with tens of thousands of
        // files would otherwise fire that many file-provider round-trips before the grid could paint,
        // which is what made huge folders (e.g. 90k items) appear to "never open" while the Files app
        // — which is lazy — shows them instantly. Here we classify folder-vs-file from the directory
        // flag the enumeration already prefetched (a trailing-slash URL / cached `.isDirectoryKey`,
        // no new stat) and defer size/date; those load lazily only when a size/date sort needs them.
        let huge = urls.count > 8000
        if huge {
            let entries = urls.map { url -> Entry in
                let isDir = url.hasDirectoryPath || ((try? url.resourceValues(forKeys: [.isDirectoryKey]).isDirectory) ?? false)
                return Entry(url: url, name: url.lastPathComponent,
                             kind: classify(url: url, isDirectory: isDir), size: 0, modified: .distantPast)
            }
            return Self.sortEntriesByCapture(entries, by: sort)
        }

        var slots = [Entry?](repeating: nil, count: urls.count)
        await withTaskGroup(of: (Int, Entry).self) { group in
            var index = 0
            let maxConcurrent = 32
            func addNext() {
                guard index < urls.count else { return }
                let i = index; let url = urls[i]; index += 1
                group.addTask {
                    let keys: Set<URLResourceKey> = [.isDirectoryKey, .fileSizeKey, .contentModificationDateKey]
                    var url = url
                    var rv = try? url.resourceValues(forKeys: keys)
                    if rv?.isDirectory == nil {       // one retry: a busy external drive can fail a stat transiently
                        var fresh = url; fresh.removeAllCachedResourceValues()
                        rv = try? fresh.resourceValues(forKeys: keys)
                    }
                    // A name listed by the directory but not found when looked up is usually a Unicode
                    // normalization mismatch (Finder can write accented names decomposed); the other
                    // form often resolves.
                    if rv?.isDirectory == nil, let alt = Self.normalizationVariant(of: url) {
                        url = alt
                        rv = try? alt.resourceValues(forKeys: keys)
                    }
                    let (isDirectory, unreadable) = Self.directoryStatus(of: url, statted: rv?.isDirectory)
                    return (i, Entry(url: url,
                                     name: url.lastPathComponent,
                                     kind: classify(url: url, isDirectory: isDirectory),
                                     size: Int64(rv?.fileSize ?? 0),
                                     modified: rv?.contentModificationDate ?? .distantPast,
                                     unreadable: unreadable ? true : nil))
                }
            }
            for _ in 0..<min(maxConcurrent, urls.count) { addNext() }
            while let (i, e) = await group.next() { slots[i] = e; addNext() }
        }
        return Self.sortEntriesByCapture(slots.compactMap { $0 }, by: sort)
    }

    /// The normal grid read: the coordinated listing **plus** one plain uncoordinated read, merged by
    /// name. Each can be stale in its own way on the external-drive file provider — the coordinated
    /// read could miss a folder the app itself just created with a plain `createDirectory` (a new
    /// "AI" / "Screenshots" folder didn't show), the plain one misses things another app (Finder)
    /// added. A name only the plain read reports is kept only if it really exists, so a stale cache
    /// can't add ghosts. Huge folders (> 8000) skip the second read — it's the expensive case and the
    /// coordinated read is authoritative there (`listing`'s lazy path).
    nonisolated static func mergedContents(of folder: URL) -> [URL] {
        let primary = coordinatedContents(of: folder, keys: [.isDirectoryKey])
        guard primary.count <= 8000 else { return primary }
        let fm = FileManager.default
        let secondary = (try? fm.contentsOfDirectory(at: folder, includingPropertiesForKeys: [.isDirectoryKey],
                                                     options: [.skipsHiddenFiles])) ?? []
        var names = Set(primary.map(\.lastPathComponent))
        var merged = primary
        for u in secondary where !names.contains(u.lastPathComponent) && existsOrDamaged(u) {
            names.insert(u.lastPathComponent)
            merged.append(u)
        }
        return merged
    }

    /// Whether a name only a secondary read reported is real: it exists, or it's there but iOS can't
    /// stat it (a damaged entry — kept so it can be shown flagged). Only "no such file" (ENOENT) — a
    /// stale cache remembering something deleted — is dropped.
    nonisolated static func existsOrDamaged(_ url: URL) -> Bool {
        if FileManager.default.fileExists(atPath: url.path) { return true }
        var st = stat()
        if lstat(url.path, &st) == 0 { return true }
        return errno != ENOENT
    }

    /// The same item under the other Unicode normalization of its name (precomposed ↔ decomposed),
    /// if only that one can be looked up — nil otherwise.
    nonisolated static func normalizationVariant(of url: URL) -> URL? {
        let name = url.lastPathComponent
        let parent = url.deletingLastPathComponent()
        // Swift's `==` treats canonically-equivalent strings as equal, so compare the actual bytes.
        for variant in [name.precomposedStringWithCanonicalMapping, name.decomposedStringWithCanonicalMapping]
        where !variant.utf8.elementsEqual(name.utf8) {
            let candidate = parent.appendingPathComponent(variant)
            var st = stat()
            if lstat(candidate.path, &st) == 0 { return candidate }
        }
        return nil
    }

    /// Why iOS can't read `folder`, or nil if it reads fine (an empty folder is fine). Used to tell a
    /// genuinely empty folder from one iOS's exFAT driver rejects. Off-main (it touches the drive).
    nonisolated static func unreadableReason(for folder: URL) -> String? {
        var dir = folder; dir.removeAllCachedResourceValues()
        if (try? dir.resourceValues(forKeys: [.isDirectoryKey]))?.isDirectory == nil {
            var st = stat()
            if lstat(dir.path, &st) != 0 { return "stat failed: \(String(cString: strerror(errno)))" }
        }
        do {
            _ = try FileManager.default.contentsOfDirectory(atPath: dir.path)
            return nil
        } catch {
            let ns = error as NSError
            if ns.domain == NSCocoaErrorDomain, ns.code == NSFileReadNoSuchFileError { return nil }   // gone (unplugged) — handled elsewhere
            let underlying = (ns.userInfo[NSUnderlyingErrorKey] as? NSError).map { " (\($0.domain) \($0.code))" } ?? ""
            return "\(ns.domain) \(ns.code)\(underlying)"
        }
    }

    /// Folder-or-file for a listed item, from every signal available — and whether iOS could read
    /// it at all. Previously a failed stat fell through to "file", and a "file" of 0 bytes is hidden
    /// as a broken download: so a **folder iOS can't stat** (a damaged exFAT directory entry that
    /// macOS still shows) silently vanished from the grid, and saving into a same-named folder then
    /// failed too. Order: the resource-value stat → `fileExists` (both mean "readable") → POSIX
    /// `lstat` → the enumeration's own directory flag (trailing-slash URL). If nothing can tell, an
    /// extension-less name (or one that isn't a known file type) is taken to be a folder. Anything
    /// past the first two is flagged `unreadable`.
    nonisolated static func directoryStatus(of url: URL, statted: Bool?) -> (isDirectory: Bool, unreadable: Bool) {
        if let statted { return (statted, false) }
        var d: ObjCBool = false
        if FileManager.default.fileExists(atPath: url.path, isDirectory: &d) { return (d.boolValue, false) }
        var st = stat()
        if lstat(url.path, &st) == 0 { return ((st.st_mode & S_IFMT) == S_IFDIR, true) }
        if url.hasDirectoryPath { return (true, true) }
        return (classify(url: url, isDirectory: false) == .other, true)
    }

    /// Whether `sort` orders files by date — Default, Newest first, Oldest first.
    nonisolated static func isDateSort(_ sort: SortKey) -> Bool { sort == .smart || sort == .dateDesc || sort == .dateAsc }

    /// `sortEntries`, with the date sorts on each file's **capture date** wherever one is already
    /// known — in memory, or in the persisted store the index build fills for the whole drive — and
    /// its modified date (when it landed on the drive) otherwise. Reads no file, so every list can
    /// use it: Favorites, Tags, No Tags, search and a folder's first paint used to be in "date
    /// added" order. `FolderView` still reads a folder's never-seen files and re-orders after.
    nonisolated static func sortEntriesByCapture(_ entries: [Entry], by sort: SortKey) -> [Entry] {
        guard isDateSort(sort) else { return sortEntries(entries, by: sort) }
        return sortedByCaptureDate(entries, dates: MetadataLoader.cachedCaptureDates(for: entries).known, sort: sort)
    }

    /// Folders first — A–Z for Default, by modified date for Newest/Oldest — then files by capture
    /// date (`dates`, else their modified date), newest first unless Oldest first; ties by name.
    nonisolated static func sortedByCaptureDate(_ list: [Entry], dates: [URL: Date], sort: SortKey) -> [Entry] {
        let ascending = (sort == .dateAsc)
        let smart = (sort == .smart)
        func key(_ e: Entry) -> Date { dates[e.url] ?? e.modified }
        return list.sorted { a, b in
            if a.isFolder != b.isFolder { return a.isFolder }
            if a.isFolder {
                return smart ? a.name.localizedStandardCompare(b.name) == .orderedAscending
                             : (ascending ? a.modified < b.modified : a.modified > b.modified)
            }
            let ka = key(a), kb = key(b)
            if ka != kb { return ascending ? ka < kb : ka > kb }
            return a.name.localizedStandardCompare(b.name) == .orderedAscending
        }
    }

    /// Capture dates already in the store for files listed without their size and date (a folder
    /// over 8,000 items, read lazily): the store is keyed on size and date, so they're looked up
    /// through the drive index, which has both. Reads no file.
    func knownCaptureDates(forUnstattedEntries entries: [Entry]) async -> [URL: Date] {
        let idx = index
        guard !idx.isEmpty, !entries.isEmpty else { return [:] }
        return await Task.detached(priority: .userInitiated) { () -> [URL: Date] in
            var listed: [String: URL] = [:]
            for e in entries where !e.isFolder { listed[Self.canonicalPath(e.url.path)] = e.url }
            var indexed: [Entry] = []
            for e in idx where !e.isFolder && listed[Self.canonicalPath(e.url.path)] != nil { indexed.append(e) }
            var result: [URL: Date] = [:]
            for (url, date) in MetadataLoader.cachedCaptureDates(for: indexed).known {
                if let mine = listed[Self.canonicalPath(url.path)] { result[mine] = date }
            }
            return result
        }.value
    }

    nonisolated static func sortEntries(_ entries: [Entry], by sort: SortKey) -> [Entry] {
        let nameAsc: (Entry, Entry) -> Bool = {
            $0.name.localizedStandardCompare($1.name) == .orderedAscending
        }
        if sort == .kind {
            return entries.sorted { a, b in
                a.kind.sortRank != b.kind.sortRank ? a.kind.sortRank < b.kind.sortRank : nameAsc(a, b)
            }
        }
        if sort == .smart {
            // The default: folders alphabetical, then photos/videos newest-first.
            return entries.sorted { a, b in
                if a.isFolder != b.isFolder { return a.isFolder }
                if a.isFolder { return nameAsc(a, b) }
                return a.modified != b.modified ? a.modified > b.modified : nameAsc(a, b)
            }
        }
        return entries.sorted { a, b in
            if a.isFolder != b.isFolder { return a.isFolder }   // folders always first
            switch sort {
            case .nameAsc:  return nameAsc(a, b)
            case .nameDesc: return a.name.localizedStandardCompare(b.name) == .orderedDescending
            case .dateDesc: return a.modified > b.modified
            case .dateAsc:  return a.modified < b.modified
            case .sizeDesc: return a.size > b.size
            case .sizeAsc:  return a.size < b.size
            case .smart, .kind, .ageAsc, .ageDesc, .likesDesc, .durationDesc, .durationAsc, .reactionsDesc:
                return nameAsc(a, b)   // handled above / in the view
            }
        }
    }
}
