import Foundation
import SwiftUI

/// Where Videoza keeps its projects and exports: a folder called `Videoza` at the top of **the drive** (the
/// same folder Photo Browser browses — chosen once, remembered by a security-scoped bookmark), or, with no
/// drive, in the app's own Documents on this iPhone ("On This iPhone", visible in the Files app).
///
/// Working on the drive is what makes the hand-over from Photo Browser free: a video sent over is only
/// *named*, and Videoza reads it where it lies — nothing is copied, and the original is never opened for
/// writing. Each drive workspace holds a marker (`VideozaLink.markerRel`); Photo Browser finding the same
/// marker in the folder it has open is how the two know they are looking at one place.
@MainActor @Observable final class VZWorkspace {
    static let shared = VZWorkspace()

    enum Kind: Equatable { case phone, drive }

    private(set) var kind: Kind = .phone
    private(set) var root: URL = VZWorkspace.phoneRoot
    /// The drive folder's marker id (nil on this iPhone).
    private(set) var marker: String?
    /// A drive was chosen before but can't be reached now (unplugged).
    private(set) var driveMissing = false
    /// Counts up whenever the workspace changes, so screens reload.
    private(set) var revision = 0
    /// A hand-off from Photo Browser waiting to be opened (set by `videoza://handoff?id=…`).
    var pendingHandoff: String?
    /// A video AI Director made, asked to be opened for editing in a project of its own (the job's id). Home
    /// opens it as soon as nothing else is open — an editor that is up closes itself first.
    var pendingAIEdit: String?

    @ObservationIgnored private var scoped: URL?
    private static let bookmarkKey = "videoza.driveBookmark"

    static var phoneRoot: URL {
        FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
    }

    var store: VEDriveStore { VEDriveStore(driveRoot: root) }
    var title: String { kind == .drive ? root.lastPathComponent : "On This iPhone" }
    var hasDriveBookmark: Bool { UserDefaults.standard.data(forKey: Self.bookmarkKey) != nil }

    /// False until the remembered drive has been looked for (off the main actor: a drive can be slow to answer).
    /// Whatever needs the right place — opening a hand-off, listing projects — waits for it.
    private(set) var ready = false
    @ObservationIgnored private var opening = 0

    private init() { restore() }

    /// Opens the remembered drive if it's there, else this iPhone.
    func restore() {
        guard let data = UserDefaults.standard.data(forKey: Self.bookmarkKey) else { usePhoneNow(missing: false); return }
        opening += 1
        let turn = opening
        Task {
            let opened = await Task.detached(priority: .userInitiated) { Self.resolve(data) }.value
            guard turn == opening else { opened?.release(); return }
            if let opened { apply(opened, remember: opened.stale) } else { usePhoneNow(missing: true) }
        }
    }

    /// The folder the person picked (the drive's top folder — the one Photo Browser has open).
    func useDrive(_ url: URL) {
        opening += 1
        let turn = opening
        Task {
            let opened = await Task.detached(priority: .userInitiated) { Self.probe(url, stale: false) }.value
            guard turn == opening else { opened?.release(); return }
            if let opened { apply(opened, remember: true) } else { usePhoneNow(missing: true) }
        }
    }

    /// Back to this iPhone; the drive is forgotten.
    func usePhone() {
        opening += 1
        UserDefaults.standard.removeObject(forKey: Self.bookmarkKey)
        usePhoneNow(missing: false)
    }

    /// The app came forward: a drive that went away is noticed, one that came back is opened again.
    func refresh() {
        if kind == .drive {
            let url = root
            Task {
                let there = await Task.detached(priority: .utility) { FileManager.default.fileExists(atPath: url.path) }.value
                if !there, kind == .drive, root == url { usePhoneNow(missing: true) } else { noteState() }
            }
        } else if hasDriveBookmark {
            restore()
        } else {
            noteState()
        }
    }

    private func apply(_ opened: VZOpenedDrive, remember: Bool) {
        scoped?.stopAccessingSecurityScopedResource()       // (each start is matched by one stop)
        scoped = opened.granted ? opened.url : nil
        if remember, let bookmark = opened.bookmark { UserDefaults.standard.set(bookmark, forKey: Self.bookmarkKey) }
        let changed = kind != .drive || root != opened.url || marker != opened.marker || driveMissing || !ready
        kind = .drive
        root = opened.url
        marker = opened.marker
        driveMissing = false
        ready = true
        if changed { revision += 1 }
        noteState()
    }

    private func usePhoneNow(missing: Bool) {
        let changed = kind != .phone || driveMissing != missing || !ready
        scoped?.stopAccessingSecurityScopedResource()
        scoped = nil
        kind = .phone
        root = Self.phoneRoot
        marker = nil
        driveMissing = missing
        ready = true
        noteState()
        guard changed else { return }
        revision += 1
        let store = self.store
        Task.detached(priority: .userInitiated) {
            DriveWriter.configureForVolume(at: store.driveRoot)
            try? store.ensureLayout()
        }
    }

    // MARK: Looking at a drive (off the main actor)

    private nonisolated static func resolve(_ bookmark: Data) -> VZOpenedDrive? {
        var stale = false
        guard let url = try? URL(resolvingBookmarkData: bookmark, bookmarkDataIsStale: &stale) else { return nil }
        return probe(url, stale: stale)
    }

    /// Access to the folder, its format noted for the drive writer, Videoza's folders and marker made if need be.
    private nonisolated static func probe(_ url: URL, stale: Bool) -> VZOpenedDrive? {
        let granted = url.startAccessingSecurityScopedResource()
        guard FileManager.default.fileExists(atPath: url.path) else {
            if granted { url.stopAccessingSecurityScopedResource() }
            return nil
        }
        DriveWriter.configureForVolume(at: url)     // the drive's format decides how writes are flushed
        let marker = ensureMarker(store: VEDriveStore(driveRoot: url))
        return VZOpenedDrive(url: url, granted: granted, stale: stale, marker: marker, bookmark: try? url.bookmarkData())
    }

    /// The drive folder's marker: read if it's there, written (once) if not.
    private nonisolated static func ensureMarker(store: VEDriveStore) -> String? {
        try? store.ensureLayout()
        if let id = VideozaLink.marker(atRoot: store.driveRoot) { return id }
        let marker = VideozaLink.Marker(id: UUID().uuidString)
        guard let data = try? JSONEncoder().encode(marker) else { return nil }
        let url = store.driveRoot.appendingPathComponent(VideozaLink.markerRel)
        do { try store.writeData(data, to: url) } catch { return nil }
        return marker.id
    }

    /// Tells Photo Browser (through the shared folder) which drive folder Videoza works in.
    private func noteState() {
        let state = VideozaLink.State(marker: kind == .drive ? marker : nil,
                                      rootName: kind == .drive ? root.lastPathComponent : nil, at: Date())
        Task.detached(priority: .utility) { VideozaLink.noteState(state, of: "videoza") }
    }

    /// Whether Photo Browser, when it last looked, had this same drive folder open.
    var sharedWithPhotoBrowser: Bool {
        guard kind == .drive, let marker else { return false }
        return VideozaLink.state(of: "photobrowser")?.marker == marker
    }
}

/// A drive folder that answered: what was learnt about it off the main actor.
nonisolated struct VZOpenedDrive: Sendable {
    var url: URL
    /// Security-scoped access was started (and is to be stopped when the workspace moves on).
    var granted: Bool
    var stale: Bool
    var marker: String?
    var bookmark: Data?

    /// Not used after all (a later choice overtook it): its access is given back.
    func release() { if granted { url.stopAccessingSecurityScopedResource() } }
}
