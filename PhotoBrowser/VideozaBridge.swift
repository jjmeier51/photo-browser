import SwiftUI
import UIKit

/// Photo Browser's side of the hand-over with **Videoza**, the separate video-editing app (`Videoza/`; the
/// format both speak is `VideozaLink.swift`).
///
/// **Send to Videoza** (the viewer's ⋯ menu, a video's long-press, the selection bar ▸ More): the videos are
/// described — where each is on the drive, its dates, **its tags** — and Videoza is opened. When Videoza works
/// on this same drive folder it reads them where they are; nothing is copied. When it doesn't (a folder kept
/// on the iPhone, or Videoza not yet given the drive) the person is asked first, and copies are put in the
/// folder the two apps share. **Nothing here ever writes to a video that is sent**: no rename, no metadata, no
/// tag change — sending is reading.
///
/// **A finished video coming back** (`photobrowser://videoza/receive?id=…`, or found waiting when the app
/// comes forward): a sheet shows it and asks which folder it goes in — the folder its clips came from is
/// offered first. It is then placed through `DriveWriter` (a move when both apps are on this drive, a copy
/// from the shared folder otherwise), given the tags Videoza listed (every source's, joined, plus any added
/// there), its dates put back, and its cover set as its thumbnail.
@MainActor enum VideozaBridge {
    /// Results whose sheet is up, so one arriving twice (the address, then the foreground check) shows once.
    static var showing: Set<String> = []
}

/// What a send comes to, worked out off the main actor.
nonisolated struct VideozaSendPlan: Sendable {
    var handoff: VideozaLink.Handoff
    var urls: [URL]
    /// Videoza works on this same drive folder: the videos are only named.
    var shared: Bool
    var bytes: Int64
    /// Room left on this iPhone for copies (nil: unknown).
    var free: Int64?
}

nonisolated enum VideozaSend {
    /// `url` under `root`, as the drive-relative path both apps use — told by path components, so two spellings
    /// of the same place (`/var/…`, `/private/var/…`) still agree.
    static func rel(_ url: URL, root: URL) -> String? {
        let r = parts(root), p = parts(url)
        guard p.count > r.count, Array(p.prefix(r.count)) == r else { return nil }
        return p[r.count...].joined(separator: "/")
    }

    /// The same place, however each is spelled (a trailing slash, `/var` for `/private/var`).
    static func same(_ a: URL, _ b: URL) -> Bool { parts(a) == parts(b) }

    private static func parts(_ u: URL) -> [String] {
        // (A folder's URL can end in a slash, which shows as a last component of its own.)
        var list = u.standardizedFileURL.resolvingSymlinksInPath().pathComponents
        while list.count > 1, list.last == "/" { list.removeLast() }
        return list
    }

    static func plan(_ urls: [URL], root: URL, local: Bool, tags: [String: [String]]) -> VideozaSendPlan {
        let marker = local ? nil : VideozaLink.marker(atRoot: root)
        let shared = marker != nil && VideozaLink.state(of: "videoza")?.marker == marker
        var items: [VideozaLink.Item] = []
        var bytes: Int64 = 0
        var names = Set<String>()
        for url in urls {
            let rv = try? url.resourceValues(forKeys: [.fileSizeKey, .creationDateKey, .contentModificationDateKey])
            let size = Int64(rv?.fileSize ?? 0)
            bytes += size
            // A copy's name in the hand-off's folder: the file's own, numbered if two share one.
            var file = url.lastPathComponent
            var n = 2
            while !names.insert(file.lowercased()).inserted {
                file = "\(n) \(url.lastPathComponent)"
                n += 1
            }
            items.append(VideozaLink.Item(name: url.lastPathComponent, rel: local ? nil : rel(url, root: root),
                                          file: shared ? nil : file, size: size, created: rv?.creationDate,
                                          modified: rv?.contentModificationDate, tags: tags[url.path] ?? []))
        }
        let folder = urls.first.map { $0.deletingLastPathComponent() }
        let folderRel = local ? nil : folder.flatMap { same($0, root) ? "" : rel($0, root: root) }
        let handoff = VideozaLink.Handoff(id: VideozaLink.newID(), sent: Date(), mode: shared ? "reference" : "copy",
                                          marker: marker, folderRel: folderRel, items: items)
        var free: Int64?
        if let container = VideozaLink.container?.deletingLastPathComponent(),
           let v = try? container.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey]) {
            free = v.volumeAvailableCapacityForImportantUsage
        }
        return VideozaSendPlan(handoff: handoff, urls: urls, shared: shared, bytes: bytes, free: free)
    }

    /// Copies the videos into the hand-off's folder (on this iPhone, in the apps' shared folder). The originals
    /// are opened for reading only.
    static func copy(_ plan: VideozaSendPlan, progress: @Sendable (Double) -> Void, stop: @Sendable () -> Bool) throws {
        guard let dir = VideozaLink.inbox(plan.handoff.id) else { throw CocoaError(.fileNoSuchFile) }
        let fm = FileManager.default
        try fm.createDirectory(at: dir, withIntermediateDirectories: true)
        var done: Int64 = 0
        for (url, item) in zip(plan.urls, plan.handoff.items) {
            if stop() { throw CancellationError() }
            guard let file = item.file else { continue }
            try fm.copyItem(at: url, to: dir.appendingPathComponent(file))
            done += item.size
            progress(plan.bytes > 0 ? Double(done) / Double(plan.bytes) : 1)
        }
    }
}

extension Library {
    // MARK: Sending

    /// Send these videos (and photos) to Videoza. Nothing about them is changed.
    func sendToVideoza(_ urls: [URL]) {
        guard let root = rootURL, !urls.isEmpty else { return }
        var carried: [String: [String]] = [:]
        for url in urls { carried[url.path] = tags[url.path] ?? [] }
        let local = isLocalRoot
        Task {
            let plan = await Task.detached(priority: .userInitiated) {
                VideozaSend.plan(urls, root: root, local: local, tags: carried)
            }.value
            guard VideozaLink.container != nil else {
                postNotice("Send to Videoza", "Photo Browser and Videoza have no shared folder on this iPhone. Both apps must be built with the same App Group (group.jayymei.PhotoBrowser).")
                return
            }
            if plan.shared {
                await handOver(plan)
            } else {
                // Copies take room on the iPhone: asked first, with the way to avoid them.
                ModalPresenter.present(VideozaCopySheet(plan: plan).environment(self))
            }
        }
    }

    /// Writes the hand-off and opens Videoza.
    func handOver(_ plan: VideozaSendPlan) async {
        let handoff = plan.handoff
        let written = await Task.detached(priority: .userInitiated) { (try? VideozaLink.send(handoff)) != nil }.value
        guard written, let url = VideozaLink.handoffURL(handoff.id) else {
            postNotice("Send to Videoza", "The videos couldn't be handed over.")
            return
        }
        if await UIApplication.shared.open(url) { return }
        await Task.detached(priority: .utility) { VideozaLink.finish(inbox: handoff.id) }.value
        postNotice("Send to Videoza", "Videoza isn't on this iPhone yet. Build and run the Videoza project (Videoza/Videoza.xcodeproj), then send again.")
    }

    // MARK: Receiving

    /// `photobrowser://videoza/receive?id=…`. False for any other address.
    func handleVideozaURL(_ url: URL) -> Bool {
        guard url.scheme?.lowercased() == VideozaLink.browserScheme, url.host?.lowercased() == "videoza" else { return false }
        if let id = VideozaLink.id(in: url, scheme: VideozaLink.browserScheme, host: "videoza", path: "/receive") {
            offerVideozaResult(id)
        }
        return true
    }

    /// The app came forward: Videoza is told which drive folder is open here, and a finished video still
    /// waiting (its address was missed, or it was put off) is offered.
    func videozaCameForward() {
        let root = rootURL
        let local = isLocalRoot
        Task {
            let waiting = await Task.detached(priority: .utility) { () -> String? in
                let marker = (root != nil && !local) ? VideozaLink.marker(atRoot: root!) : nil
                if VideozaLink.container != nil {
                    VideozaLink.noteState(VideozaLink.State(marker: marker, rootName: root?.lastPathComponent, at: Date()), of: "photobrowser")
                }
                return VideozaLink.waitingResults().first?.id
            }.value
            if let waiting { offerVideozaResult(waiting, quiet: true) }
        }
    }

    /// `quiet`: asked by the foreground check, not by Videoza just now — with no folder open it simply waits
    /// (said once, when Videoza hands it over; not on every return to the app).
    func offerVideozaResult(_ id: String, quiet: Bool = false) {
        guard !VideozaBridge.showing.contains(id) else { return }
        VideozaBridge.showing.insert(id)
        Task {
            let result = await Task.detached(priority: .userInitiated) { VideozaLink.result(id) }.value
            guard let result else { VideozaBridge.showing.remove(id); return }
            guard rootURL != nil else {
                VideozaBridge.showing.remove(id)
                if quiet { return }
                postNotice("From Videoza", "Open a folder in Photo Browser first; “\(result.name)” is waiting and will be offered then.")
                return
            }
            ModalPresenter.present(VideozaReceiveSheet(result: result).environment(self), modalInPresentation: true)
        }
    }

    /// Files a finished video into `folder`: placed through the drive writer, tagged, dated, its cover set.
    /// Returns what went wrong, or nil.
    func fileVideozaResult(_ result: VideozaLink.Result, into folder: URL) async -> String? {
        guard let root = rootURL else { return "No folder is open." }
        let hold = BackgroundTaskHolder()
        hold.begin(name: "Save from Videoza")
        defer { hold.end() }
        let activity = beginActivity("Saving “\(result.name)”", indeterminate: true)
        let placed: Result<URL, VideozaFileProblem> = await Task.detached(priority: .userInitiated) {
            VideozaReceive.place(result, root: root, folder: folder)
        }.value
        switch placed {
        case .failure(let problem):
            endActivity(activity)
            return problem.message
        case .success(let dest):
            for tag in result.tags { addTag(tag, to: dest) }
            if let cover = result.cover, let dir = VideozaLink.outbox(result.id),
               let image = UIImage(contentsOfFile: dir.appendingPathComponent(cover).path) {
                setItemThumbnail(image, for: dest)
            }
            let id = result.id
            await Task.detached(priority: .utility) { VideozaLink.finish(outbox: id) }.value
            contentDidChange(under: folder)
            endActivity(activity)
            showToast("Saved “\(dest.lastPathComponent)” from Videoza")
            return nil
        }
    }
}

nonisolated enum VideozaFileProblem: Error, Sendable {
    case missing, otherDrive, failed(String)
    var message: String {
        switch self {
        case .missing: return "The video is no longer where Videoza left it. Open Videoza and choose Save to Photo Browser again."
        case .otherDrive: return "Videoza made this video on another drive folder than the one open here. Open that folder here, or in Videoza choose Save to Photo Browser again."
        case .failed(let why): return "It couldn't be saved here: \(why)"
        }
    }
}

nonisolated enum VideozaReceive {
    /// Where the finished video is now.
    static func source(_ result: VideozaLink.Result, root: URL) -> Result<URL, VideozaFileProblem> {
        if let drivePath = result.drivePath {
            guard let marker = result.marker, VideozaLink.marker(atRoot: root) == marker else { return .failure(.otherDrive) }
            let url = root.appendingPathComponent(drivePath)
            return FileManager.default.fileExists(atPath: url.path) ? .success(url) : .failure(.missing)
        }
        guard let file = result.file, let dir = VideozaLink.outbox(result.id) else { return .failure(.missing) }
        let url = dir.appendingPathComponent(file)
        return FileManager.default.fileExists(atPath: url.path) ? .success(url) : .failure(.missing)
    }

    static func place(_ result: VideozaLink.Result, root: URL, folder: URL) -> Result<URL, VideozaFileProblem> {
        let src: URL
        switch source(result, root: root) {
        case .success(let u): src = u
        case .failure(let p): return .failure(p)
        }
        // The dates Videoza gave the file (its oldest clip's) are kept through a copy across volumes.
        let had = try? src.resourceValues(forKeys: [.creationDateKey, .contentModificationDateKey])
        do {
            try DriveWriter.createDirectory(at: folder)
            let dest = FileActions.uniqueDestination(for: result.name, in: folder)
            try DriveWriter.moveItem(at: src, to: dest)
            var dates: [FileAttributeKey: Any] = [:]
            if let c = had?.creationDate { dates[.creationDate] = c }
            if let m = had?.contentModificationDate { dates[.modificationDate] = m }
            if !dates.isEmpty { try? FileManager.default.setAttributes(dates, ofItemAtPath: dest.path) }
            DriveWriter.fullSyncFileAndParent(dest)
            return .success(dest)
        } catch {
            return .failure(.failed(error.localizedDescription))
        }
    }
}

// MARK: - Screens

/// Asked before videos are copied to Videoza (it can't read them where they are).
struct VideozaCopySheet: View {
    @Environment(Library.self) private var library
    @Environment(\.dismiss) private var dismiss
    let plan: VideozaSendPlan
    @State private var progress = VideozaCopyProgress()
    @State private var problem: String?
    @State private var stop = VideozaStop()
    private var fraction: Double? { progress.fraction }

    private var size: String { ByteCountFormatter.string(fromByteCount: plan.bytes, countStyle: .file) }
    private var tooBig: Bool { plan.free.map { $0 < plan.bytes + 300_000_000 } ?? false }

    var body: some View {
        NavigationStack {
            VStack(alignment: .leading, spacing: 16) {
                Label(plan.urls.count == 1 ? "Copy this video to Videoza?" : "Copy these \(plan.urls.count) videos to Videoza?",
                      systemImage: "square.and.arrow.up.on.square")
                    .font(.title3.bold())
                Text(library.isLocalRoot
                     ? "These are in a folder kept on this iPhone, which Videoza can't read directly. Copies (\(size)) go into the folder the two apps share, and Videoza takes them from there."
                     : "Videoza isn't working on this drive folder yet, so it can't read these where they are. Copies (\(size)) would go onto this iPhone for it.")
                if !library.isLocalRoot {
                    Text("To edit without copying: open Videoza, tap the drive button at the top of its first screen, choose this same folder — then send again. It only has to be done once.")
                        .font(.footnote).foregroundStyle(.secondary)
                }
                Text("The originals aren't changed either way.").font(.footnote).foregroundStyle(.secondary)
                if tooBig {
                    Label("There isn't \(size) free on this iPhone.", systemImage: "exclamationmark.triangle.fill")
                        .font(.footnote).foregroundStyle(.yellow)
                }
                if let fraction {
                    ProgressView(value: fraction) { Text("Copying…").font(.footnote) }
                }
                if let problem { Text(problem).font(.footnote).foregroundStyle(.red) }
                Spacer()
                Button {
                    start()
                } label: { Text("Copy to Videoza").frame(maxWidth: .infinity) }
                    .buttonStyle(.borderedProminent)
                    .disabled(fraction != nil || tooBig)
            }
            .padding(20)
            .navigationTitle("Send to Videoza")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { stop.set(); dismiss() }
                }
            }
        }
        .presentationDetents([.medium, .large])
    }

    private func start() {
        progress.fraction = 0
        problem = nil
        let plan = self.plan
        let stop = self.stop
        let progress = self.progress
        Task {
            let failed: String? = await Task.detached(priority: .userInitiated) {
                do {
                    try VideozaSend.copy(plan, progress: { f in Task { @MainActor in progress.fraction = f } }, stop: { stop.isSet })
                    return nil
                } catch is CancellationError {
                    VideozaLink.finish(inbox: plan.handoff.id)
                    return ""
                } catch {
                    VideozaLink.finish(inbox: plan.handoff.id)
                    return error.localizedDescription
                }
            }.value
            if let failed {
                progress.fraction = nil
                if !failed.isEmpty { problem = "The copy didn't finish: \(failed)" }
                return
            }
            await library.handOver(plan)
            dismiss()
        }
    }
}

/// How far a copy has got (nil: not copying).
@MainActor @Observable final class VideozaCopyProgress {
    var fraction: Double?
}

/// A flag a copy checks between files.
nonisolated final class VideozaStop: @unchecked Sendable {
    private let lock = NSLock()
    private var value = false
    var isSet: Bool { lock.lock(); defer { lock.unlock() }; return value }
    func set() { lock.lock(); value = true; lock.unlock() }
}

/// A finished video from Videoza: where should it go?
struct VideozaReceiveSheet: View {
    @Environment(Library.self) private var library
    @Environment(\.dismiss) private var dismiss
    let result: VideozaLink.Result
    @State private var folder: URL?
    @State private var choosing = false
    @State private var saving = false
    @State private var problem: String?
    @State private var cover: UIImage?
    @State private var confirmDiscard = false

    private var root: URL? { library.rootURL }

    /// Offered first: the folder its clips came from, else the folder on screen, else the top.
    private func firstChoice() -> URL? {
        guard let root else { return nil }
        if let rel = result.folderRel {
            let url = rel.isEmpty ? root : root.appendingPathComponent(rel, isDirectory: true)
            if FileManager.default.fileExists(atPath: url.path) { return url }
        }
        return library.path.last ?? root
    }

    private func name(_ url: URL) -> String {
        guard let root else { return url.lastPathComponent }
        if VideozaSend.same(url, root) { return root.lastPathComponent }
        return VideozaSend.rel(url, root: root) ?? url.lastPathComponent
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    HStack(spacing: 12) {
                        ZStack {
                            RoundedRectangle(cornerRadius: 10).fill(Color(white: 0.18))
                            if let cover { Image(uiImage: cover).resizable().scaledToFill() }
                            else { Image(systemName: "film").foregroundStyle(.secondary) }
                        }
                        .frame(width: 84, height: 84).clipShape(RoundedRectangle(cornerRadius: 10))
                        VStack(alignment: .leading, spacing: 4) {
                            Text(result.name).font(.headline).lineLimit(2)
                            Text("Made in Videoza \(result.made.formatted(.relative(presentation: .named)))")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
                Section {
                    if result.tags.isEmpty {
                        Text("No tags").foregroundStyle(.secondary)
                    } else {
                        Text(result.tags.joined(separator: " · "))
                    }
                } header: { Text("Tags it will have") } footer: {
                    Text("Every tag its clips had, joined, plus any added in Videoza. The clips themselves are as they were.")
                }
                Section("Save into") {
                    if let folder {
                        LabeledContent("Folder", value: name(folder))
                    }
                    Button { choosing = true } label: { Label("Choose Another Folder…", systemImage: "folder") }
                }
                if let problem {
                    Section { Text(problem).foregroundStyle(.red).font(.footnote) }
                }
                Section {
                    Button(role: .destructive) { confirmDiscard = true } label: { Label("Don't Save It Here", systemImage: "xmark.bin") }
                } footer: {
                    Text(result.drivePath != nil
                         ? "The video stays where Videoza keeps it (Videoza/Exports on this drive)."
                         : "The copy handed over is removed. Videoza still has the video in its Exports.")
                }
            }
            .navigationTitle("From Videoza")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Not Now") { close() }.disabled(saving)
                }
                ToolbarItem(placement: .confirmationAction) {
                    if saving { ProgressView() } else {
                        Button("Save Here") { save() }.disabled(folder == nil)
                    }
                }
            }
            .sheet(isPresented: $choosing) {
                if let root {
                    FolderPicker(root: root, confirmTitle: "Save Here", startAt: folder) { picked in
                        folder = picked
                        choosing = false
                    }
                }
            }
            .confirmationDialog("Don't save “\(result.name)” in Photo Browser?", isPresented: $confirmDiscard, titleVisibility: .visible) {
                Button("Don't Save It Here", role: .destructive) {
                    let id = result.id
                    Task {
                        await Task.detached(priority: .utility) { VideozaLink.finish(outbox: id) }.value
                        close()
                    }
                }
                Button("Cancel", role: .cancel) {}
            }
        }
        .task {
            if folder == nil { folder = firstChoice() }
            if cover == nil, let name = result.cover, let dir = VideozaLink.outbox(result.id) {
                let path = dir.appendingPathComponent(name).path
                cover = await Task.detached(priority: .utility) { UIImage(contentsOfFile: path) }.value
            }
        }
    }

    private func close() {
        VideozaBridge.showing.remove(result.id)
        dismiss()
    }

    private func save() {
        guard let folder else { return }
        saving = true
        problem = nil
        Task {
            let failed = await library.fileVideozaResult(result, into: folder)
            saving = false
            if let failed { problem = failed } else { close() }
        }
    }
}
