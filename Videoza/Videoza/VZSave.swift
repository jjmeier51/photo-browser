import SwiftUI
import UIKit
import Photos

/// Where a finished video goes. The export itself always lands in the workspace's `Videoza/Exports`; from the
/// finish screen the person sends it on:
///
/// - **Save to Photo Browser** — a note in the folder the two apps share (`VideozaLink.Result`: the file, its
///   tags, its cover, where its sources were), then Photo Browser is opened; *it* asks where the video goes and
///   files it with its own drive writer and tag store. On the same drive folder the file is only named (Photo
///   Browser moves it); otherwise a copy is put in the shared folder for it to take.
/// - **Save to Photos** — a copy into the Photos library (add-only access).
/// - **Save to Files** — the system's exporter, anywhere the Files app reaches.
///
/// The tags also go **inside the file** as Photo Browser's private attribute (`com.photobrowser.tags` — the
/// same one Photo Browser writes), so a copy that reaches the drive by any road is recognised and tagged there.
@MainActor @Observable final class VZSaver {
    var busy = false
    var note: String?
    /// Destinations that have taken the video: not offered a second time (a second press made a second copy).
    var sentToPhotoBrowser = false
    var savedToPhotos = false

    // MARK: Photo Browser

    /// (By the project as it was exported and its folder — not the editor, which may have been closed since:
    /// an export is reached from Home too.)
    func toPhotoBrowser(_ url: URL, project: VEProject, package: URL, tags: [String]) {
        guard !busy else { return }
        busy = true
        note = nil
        let workspace = VZWorkspace.shared
        let root = workspace.root
        let marker = workspace.kind == .drive ? workspace.marker : nil
        Task {
            let made: Result<String, VZSaveProblem> = await Task.detached(priority: .userInitiated) {
                Self.prepare(url, project: project, package: package, root: root, marker: marker, tags: tags)
            }.value
            busy = false
            switch made {
            case .failure(let problem):
                note = problem.message
            case .success(let id):
                guard let open = VideozaLink.receiveURL(id) else { return }
                let opened = await UIApplication.shared.open(open)
                sentToPhotoBrowser = true        // (handed over either way: it waits there if the app didn't open)
                note = opened
                    ? "Handed to Photo Browser — choose the folder there."
                    : "Photo Browser didn't open. The video is waiting for it: open Photo Browser and it will offer to save it."
            }
        }
    }

    /// A file handed to Photo Browser **as it is** — a video AI Director made, which was never an export and has
    /// no project cover. Always a copy into the shared folder (the file is in Videoza's own working folder,
    /// which Photo Browser can't read), under `name`. `sent`: it is there for Photo Browser, opened or not.
    static func handOver(_ url: URL, name: String, tags: [String], sources: [String], folderRel: String?) async -> (sent: Bool, words: String) {
        let made: Result<String, VZSaveProblem> = await Task.detached(priority: .userInitiated) { () -> Result<String, VZSaveProblem> in
            let fm = FileManager.default
            guard fm.fileExists(atPath: url.path) else { return .failure(.other("the file is no longer there.")) }
            let id = VideozaLink.newID()
            guard let dir = VideozaLink.outbox(id) else { return .failure(.noSharedFolder) }
            do {
                try fm.createDirectory(at: dir, withIntermediateDirectories: true)
                try fm.copyItem(at: url, to: dir.appendingPathComponent(name))
                try VideozaLink.send(VideozaLink.Result(id: id, made: Date(), name: name, drivePath: nil, marker: nil, file: name,
                                                        cover: nil, tags: tags, sources: sources, folderRel: folderRel))
                return .success(id)
            } catch {
                try? fm.removeItem(at: dir)
                let cocoa = error as NSError
                if cocoa.domain == NSCocoaErrorDomain, cocoa.code == NSFileWriteOutOfSpaceError { return .failure(.noRoom) }
                return .failure(.other(error.localizedDescription))
            }
        }.value
        switch made {
        case .failure(let problem):
            return (false, problem.message)
        case .success(let id):
            guard let open = VideozaLink.receiveURL(id) else { return (true, "It is waiting for Photo Browser.") }
            let opened = await UIApplication.shared.open(open)
            return (true, opened ? "Handed to Photo Browser — choose the folder there."
                                 : "Photo Browser didn't open. It is waiting there: open Photo Browser and it will offer to save it.")
        }
    }

    private nonisolated static func prepare(_ url: URL, project: VEProject, package: URL, root: URL, marker: String?,
                                            tags: [String]) -> Result<String, VZSaveProblem> {
        let fm = FileManager.default
        guard fm.fileExists(atPath: url.path) else { return .failure(.gone) }
        let id = VideozaLink.newID()
        guard let dir = VideozaLink.outbox(id) else { return .failure(.noSharedFolder) }
        do {
            try fm.createDirectory(at: dir, withIntermediateDirectories: true)
            var result = VideozaLink.Result(id: id, made: Date(), name: url.lastPathComponent, drivePath: nil, marker: nil,
                                            file: nil, cover: nil, tags: tags, sources: VZNotes.origins(of: project),
                                            folderRel: VZNotes.folderRel(of: project))
            let cover = VEDriveLayout.cover(package)
            if fm.fileExists(atPath: cover.path), (try? fm.copyItem(at: cover, to: dir.appendingPathComponent("cover.jpg"))) != nil {
                result.cover = "cover.jpg"
            }
            // Photo Browser on this very drive folder: the file is named, and moved by Photo Browser.
            let rootPath = root.standardizedFileURL.path, path = url.standardizedFileURL.path
            if let marker, VideozaLink.state(of: "photobrowser")?.marker == marker, path.hasPrefix(rootPath + "/") {
                result.drivePath = String(path.dropFirst(rootPath.count + 1))
                result.marker = marker
            } else {
                try fm.copyItem(at: url, to: dir.appendingPathComponent(url.lastPathComponent))
                result.file = url.lastPathComponent
            }
            try VideozaLink.send(result)
            return .success(id)
        } catch {
            try? fm.removeItem(at: dir)
            let cocoa = error as NSError
            if cocoa.domain == NSCocoaErrorDomain, cocoa.code == NSFileWriteOutOfSpaceError { return .failure(.noRoom) }
            return .failure(.other(error.localizedDescription))
        }
    }

    // MARK: Photos

    func toPhotos(_ url: URL) {
        guard !busy else { return }
        busy = true
        note = nil
        Task {
            let status = await PHPhotoLibrary.requestAuthorization(for: .addOnly)
            guard status == .authorized || status == .limited else {
                busy = false
                note = "Videoza isn't allowed to add to Photos. Allow it in Settings ▸ Privacy ▸ Photos."
                return
            }
            do {
                try await PHPhotoLibrary.shared().performChanges {
                    let options = PHAssetResourceCreationOptions()
                    options.shouldMoveFile = false
                    PHAssetCreationRequest.forAsset().addResource(with: .video, fileURL: url, options: options)
                }
                savedToPhotos = true
                note = "Saved to Photos. (Photos keeps the video's date and place, not its tags.)"
            } catch {
                note = "Photos didn't take the video: \(error.localizedDescription)"
            }
            busy = false
        }
    }

    // MARK: Tags inside the file

    /// Photo Browser's tag attribute on the exported file (see `SharedTags` there): the path it was written at
    /// and its tags. Left off exFAT and FAT, where an attribute becomes a stray `._` file.
    @concurrent nonisolated static func mark(_ url: URL, tags: [String], store: VEDriveStore) async {
        guard !tags.isEmpty else { return }
        var s = statfs()
        guard statfs(url.path, &s) == 0 else { return }
        let type = withUnsafeBytes(of: &s.f_fstypename) { raw -> String in
            String(cString: raw.bindMemory(to: CChar.self).baseAddress!)
        }
        guard type == "apfs" || type == "hfs" else { return }
        let root = store.driveRoot.standardizedFileURL.path, path = url.standardizedFileURL.path
        let key = path.hasPrefix(root + "/") ? String(path.dropFirst(root.count + 1)) : url.lastPathComponent
        guard let data = try? JSONEncoder().encode(VZTagMarker(path: key, tags: tags)) else { return }
        _ = data.withUnsafeBytes { setxattr(url.path, "com.photobrowser.tags", $0.baseAddress, data.count, 0, XATTR_NOFOLLOW) }
    }
}

/// `com.photobrowser.tags` — the same two fields Photo Browser's `SharedTags.Marker` has.
nonisolated struct VZTagMarker: Codable, Sendable {
    var path: String
    var tags: [String]
}

nonisolated enum VZSaveProblem: Error, Sendable {
    case gone, noSharedFolder, noRoom, other(String)

    var message: String {
        switch self {
        case .gone: return "The exported video is no longer in Videoza/Exports."
        case .noSharedFolder: return "Videoza and Photo Browser have no shared folder on this iPhone. Both apps must be built with the same App Group (group.jayymei.PhotoBrowser). Use Save to Files meanwhile."
        case .noRoom: return "There isn't room on this iPhone to hand the video over. Put Videoza on the same drive folder as Photo Browser (the drive button at the top left of Videoza's first screen) — then nothing is copied."
        case .other(let why): return "The video couldn't be handed to Photo Browser: \(why)"
        }
    }
}

/// Save to Files: the system's exporter with a copy of the video.
struct VZFilesExporter: UIViewControllerRepresentable {
    let url: URL
    var onDone: (Bool) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(onDone: onDone) }

    func makeUIViewController(context: Context) -> UIDocumentPickerViewController {
        let picker = UIDocumentPickerViewController(forExporting: [url], asCopy: true)
        picker.delegate = context.coordinator
        return picker
    }

    func updateUIViewController(_ controller: UIDocumentPickerViewController, context: Context) {}

    final class Coordinator: NSObject, UIDocumentPickerDelegate {
        let onDone: (Bool) -> Void
        init(onDone: @escaping (Bool) -> Void) { self.onDone = onDone }
        func documentPicker(_ controller: UIDocumentPickerViewController, didPickDocumentsAt urls: [URL]) { onDone(true) }
        func documentPickerWasCancelled(_ controller: UIDocumentPickerViewController) { onDone(false) }
    }
}
