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

    @ObservationIgnored private var scoped: URL?
    private static let bookmarkKey = "videoza.driveBookmark"

    static var phoneRoot: URL {
        FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
    }

    var store: VEDriveStore { VEDriveStore(driveRoot: root) }
    var title: String { kind == .drive ? root.lastPathComponent : "On This iPhone" }
    var hasDriveBookmark: Bool { UserDefaults.standard.data(forKey: Self.bookmarkKey) != nil }

    private init() { restore() }

    /// Opens the remembered drive if it's there, else this iPhone.
    func restore() {
        guard let data = UserDefaults.standard.data(forKey: Self.bookmarkKey) else { usePhoneNow(missing: false); return }
        var stale = false
        guard let url = try? URL(resolvingBookmarkData: data, bookmarkDataIsStale: &stale) else {
            usePhoneNow(missing: true); return
        }
        open(drive: url, remember: stale)
    }

    /// The folder the person picked (the drive's top folder — the one Photo Browser has open).
    func useDrive(_ url: URL) {
        open(drive: url, remember: true)
    }

    /// Back to this iPhone; the drive is forgotten.
    func usePhone() {
        UserDefaults.standard.removeObject(forKey: Self.bookmarkKey)
        usePhoneNow(missing: false)
    }

    /// The app came forward: a drive that went away is noticed, one that came back is opened again.
    func refresh() {
        if kind == .drive {
            if !FileManager.default.fileExists(atPath: root.path) { usePhoneNow(missing: true) }
        } else if hasDriveBookmark {
            restore()
        }
        noteState()
    }

    private func open(drive url: URL, remember: Bool) {
        scoped?.stopAccessingSecurityScopedResource()
        scoped = nil
        let granted = url.startAccessingSecurityScopedResource()
        guard FileManager.default.fileExists(atPath: url.path) else {
            if granted { url.stopAccessingSecurityScopedResource() }
            usePhoneNow(missing: true)
            return
        }
        if granted { scoped = url }
        if remember, let data = try? url.bookmarkData() {
            UserDefaults.standard.set(data, forKey: Self.bookmarkKey)
        }
        kind = .drive
        root = url
        DriveWriter.configureForVolume(at: url)     // the drive's format decides how writes are flushed
        driveMissing = false
        marker = VideozaLink.marker(atRoot: url)
        revision += 1
        noteState()
        // The folders and the marker are made off the main actor; the marker's id lands when they are.
        let store = self.store
        Task.detached(priority: .userInitiated) {
            let id = Self.ensureMarker(store: store)
            await MainActor.run {
                guard self.root == url else { return }
                self.marker = id
                self.noteState()
            }
        }
    }

    private func usePhoneNow(missing: Bool) {
        scoped?.stopAccessingSecurityScopedResource()
        scoped = nil
        kind = .phone
        root = Self.phoneRoot
        DriveWriter.configureForVolume(at: Self.phoneRoot)
        marker = nil
        driveMissing = missing
        revision += 1
        noteState()
        let store = self.store
        Task.detached(priority: .userInitiated) { try? store.ensureLayout() }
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
