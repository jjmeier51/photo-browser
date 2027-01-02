import SwiftUI

/// How the editor is opened.
enum VZLaunch: Identifiable {
    case open(URL)                  // a project
    case new(items: [URL])          // a new project, with these files (none: the picker opens)
    case handoff(String)            // videos sent over by Photo Browser (`VideozaLink.Handoff`)
    case ai(String)                 // a video AI Director made (the job's id), in a project of its own, to be edited
    case aiNew                      // AI Director from the first screen: a new project, with AI Director up

    var id: String {
        switch self {
        case .open(let u): return "open:" + u.path
        case .new(let items): return "new:" + items.map(\.path).joined(separator: "|")
        case .handoff(let id): return "handoff:" + id
        case .ai(let id): return "ai:" + id
        case .aiNew: return "ai-new"
        }
    }
}

/// Turns a launch into an open editor: makes or reads the project, brings the media in behind a progress
/// screen (so the editor never opens on a black canvas), and — for videos from Photo Browser — writes down
/// each one's tags and place before anything else happens to them.
struct VZEditorHost: View {
    let launch: VZLaunch
    @Environment(\.dismiss) private var dismiss
    @State private var session: VEEditorSession?
    @State private var error: VEError?
    @State private var problem: String?
    @State private var corruptPackage: URL?
    @State private var progress = VEOpenProgress(fraction: 0.02, label: "Getting ready…")
    /// This launch made the project (New Project, or videos sent over) — so if it is left with nothing in
    /// it, it is taken away again rather than kept as an empty tile on Home.
    @State private var madeHere = false
    /// The editor opens with AI Director up: what came is references for a new AI video (Photo Browser's
    /// Create AI Video), or a project made that way that still has nothing on its timeline.
    @State private var opensAI: VZAIStart?
    private let workspace = VZWorkspace.shared

    var body: some View {
        Group {
            if let session {
                VEEditorView(session: session, onClose: { closed(session) }, onShowInBrowser: nil, opensAI: opensAI)
            } else {
                ZStack {
                    VZTheme.background.ignoresSafeArea()
                    if let error {
                        failure(error.title, error.message)
                    } else if let problem {
                        failure("Couldn't open what was sent", problem)
                    } else {
                        VStack(spacing: 6) {
                            VEOpenProgressView(progress: progress)
                            // A long copy needn't be sat through: leaving stops it (the work is this view's
                            // task, cancelled when the view goes) and clears up what it had made.
                            Button("Cancel") { dismiss() }.buttonStyle(.bordered)
                        }
                    }
                }
                .preferredColorScheme(.dark)
            }
        }
        .task { await resolve() }
    }

    private func failure(_ title: String, _ message: String) -> some View {
        VStack(spacing: 14) {
            Image(systemName: "exclamationmark.triangle.fill").font(.system(size: 36)).foregroundStyle(.yellow)
            Text(title).font(.title3.bold()).multilineTextAlignment(.center)
            Text(message).foregroundStyle(.secondary).multilineTextAlignment(.center)
            if let pkg = corruptPackage {
                Button("Rebuild from Media") { Task { await rebuild(pkg) } }.buttonStyle(.borderedProminent)
            }
            Button("Close") { dismiss() }.buttonStyle(.bordered)
        }
        .padding(32)
    }

    private func report(_ fraction: Double, _ label: String, _ detail: String? = nil) {
        progress = VEOpenProgress(fraction: max(progress.fraction, fraction), label: label, detail: detail)
    }

    private func resolve() async {
        guard session == nil, error == nil, problem == nil else { return }
        // (At launch the remembered drive is still being looked for: wait, or the project lands on the iPhone.)
        while !workspace.ready {
            if Task.isCancelled { return }
            try? await Task.sleep(nanoseconds: 50_000_000)
        }
        let store = workspace.store
        do { try await Task.detached { try store.ensureLayout() }.value } catch {
            self.error = store.isReadOnly ? .readOnlyVolume : .driveUnavailable
            return
        }
        switch launch {
        case .open(let pkg): await open(pkg)
        case .new(let items): await create(named: VENames.defaultProjectName(), items: items, store: store)
        case .handoff(let id): await receive(id, store: store)
        case .ai(let id): await editResult(id, store: store)
        case .aiNew: await startAI(store: store)
        }
    }

    /// The editor has closed. A project this launch made and that holds nothing — New Project, then the picker
    /// cancelled — is removed, so Home doesn't fill with empty tiles.
    private func closed(_ s: VEEditorSession) {
        let p = s.project
        let empty = p.media.isEmpty && p.tracks.main.isEmpty && p.tracks.vzOverlays.isEmpty && p.tracks.audio.allSatisfy(\.isEmpty)
        // (Nothing in it yet, but AI Director is making something for it, or has: it is kept — the result comes
        // back to this project.)
        let projectID = p.id.uuidString
        let hasGenerations = VZAIDirector.shared.jobs.contains { $0.projectID == projectID }
        guard madeHere, empty, !hasGenerations else { dismiss(); return }
        let pkg = s.document.packageURL
        let store = s.store
        Task {
            await Task.detached(priority: .utility) { try? VEProjectCatalog.delete(pkg, store: store) }.value
            dismiss()
        }
    }

    // MARK: From Photo Browser

    private func receive(_ id: String, store: VEDriveStore) async {
        report(0.06, "Reading what Photo Browser sent…")
        let root = workspace.root
        let onDrive = workspace.kind == .drive
        let marker = workspace.marker
        let found: VZFoundHandoff? = await Task.detached(priority: .userInitiated) { () -> VZFoundHandoff? in
            guard let h = VideozaLink.handoff(id) else { return nil }
            var urls: [URL] = [], items: [VideozaLink.Item] = []
            for item in h.items {
                var url: URL?
                // Named, not copied: only when this is the very drive folder Photo Browser saw (the same marker) —
                // a file of the same name under another folder is another video.
                if h.mode == "reference", onDrive, h.marker != nil, h.marker == marker, let rel = item.rel { url = root.appendingPathComponent(rel) }
                else if let file = item.file, let dir = VideozaLink.inbox(id) { url = dir.appendingPathComponent(file) }
                if let url, FileManager.default.fileExists(atPath: url.path) { urls.append(url); items.append(item) }
            }
            return VZFoundHandoff(handoff: h, urls: urls, items: items)
        }.value
        guard let found else {
            problem = "What Photo Browser sent is no longer there. Send the videos again from Photo Browser."
            return
        }
        guard !found.urls.isEmpty else {
            problem = found.handoff.mode == "reference"
                ? "Photo Browser sent these as files on the drive, and Videoza can't see them there. Check that Videoza is using the same drive folder (the drive button at the top left of Videoza's first screen), then send them again."
                : "The copies Photo Browser made are no longer there. Send the videos again from Photo Browser."
            return
        }
        let first = (found.items.first?.name as NSString?)?.deletingPathExtension ?? "Project"
        let name = found.items.count == 1 ? first : "\(first) + \(found.items.count - 1)"
        if found.handoff.purpose == VideozaLink.purposeAI {
            await receiveReferences(found, named: VENames.sanitize("AI Video " + name, fallback: "AI Video"), store: store)
            return
        }
        guard let s = await create(named: VENames.sanitize(name, fallback: "Project"), items: found.urls, store: store, present: false) else { return }

        // Each video's tags and place, written down beside the edit.
        let package = s.document.packageURL
        let notes = VZNotes.sources(for: found.items, refs: found.urls.map { store.reference(for: $0, package: package) },
                                    names: found.urls.map(\.lastPathComponent), media: s.project.media,
                                    timeline: s.importSkipped.isEmpty ? s.project.tracks.main.map(\.mediaId) : [])
        let handoff = found.handoff
        s.document.updateExtra { VZNotes.note(notes, folderRel: handoff.folderRel, marker: handoff.marker, in: &$0) }
        await s.document.saveNow()
        // The hand-off has been taken in: its note (and, when the videos were copied across, those copies —
        // the project has its own now) goes. A video that didn't come in keeps the hand-off for another try.
        if s.importSkipped.isEmpty {
            await Task.detached(priority: .utility) { VideozaLink.finish(inbox: id) }.value
        }
        report(0.97, "Building the preview…")
        session = s
    }

    /// **Create AI Video**: what Photo Browser sent is the *references* for a new video, not clips. A project is
    /// made to hold them — they become its media, and its timeline is left empty — and the editor opens with AI
    /// Director up and those references in it. Nothing is sent anywhere by arriving here: the person trims the
    /// videos, says what they want and presses Generate there, seeing what goes first.
    private func receiveReferences(_ found: VZFoundHandoff, named name: String, store: VEDriveStore) async {
        guard let s = await create(named: name, items: [], store: store, present: false, bare: true) else { return }
        let package = s.document.packageURL
        report(0.3, "Bringing the photos and videos in…")
        let brought = await s.aiImportReferences(found.urls) { f, name in
            report(0.3 + 0.62 * f, "Bringing the photos and videos in…", name.isEmpty ? nil : name)
        }
        // Cancelled part-way, or nothing of it could be read: the project made for it goes again. (What Photo
        // Browser sent is untouched, and stays for another try.)
        if Task.isCancelled || brought.isEmpty {
            // (Why, as the import said it: no room, a drive that can't be written to, a file it couldn't read.)
            let why = s.importSkipped.prefix(3).map { "\($0.name): \($0.reason)" }.joined(separator: "\n")
            s.abandon()
            await Task.detached(priority: .utility) { try? VEProjectCatalog.delete(package, store: store) }.value
            if !Task.isCancelled {
                problem = "What Photo Browser sent couldn't be brought in." + (why.isEmpty ? "" : "\n" + why) + "\nIt is still waiting, and can be opened again from Videoza's first screen."
            }
            return
        }
        // Each one's tags and place, and which media are the references (in the order they were sent).
        let notes = VZNotes.sources(for: found.items, refs: found.urls.map { store.reference(for: $0, package: package) },
                                    names: found.urls.map(\.lastPathComponent), media: s.project.media, timeline: [])
        var ids: [String] = []
        for source in brought where !ids.contains(source.id) { ids.append(source.id) }
        let handoff = found.handoff
        s.document.updateExtra {
            VZNotes.note(notes, folderRel: handoff.folderRel, marker: handoff.marker, in: &$0)
            VZNotes.setAIReferences(ids, in: &$0)
        }
        await s.document.saveNow()
        if s.importSkipped.isEmpty {
            let id = handoff.id
            await Task.detached(priority: .utility) { VideozaLink.finish(inbox: id) }.value
        }
        report(0.97, "Opening AI Director…")
        // (On its Create screen — not on the queue, whatever else is waiting there: these references are why it opens.)
        opensAI = .new
        session = s
    }

    /// **AI Director from the first screen**: a project for the new video, opened with AI Director on its Create
    /// screen. Nothing is sent by opening it; a project left empty with nothing generated is taken away on closing.
    private func startAI(store: VEDriveStore) async {
        let name = VENames.defaultProjectName().replacingOccurrences(of: "Project", with: "AI Video")
        guard let s = await create(named: name, items: [], store: store, present: false, bare: true) else { return }
        report(0.97, "Opening AI Director…")
        opensAI = .new
        session = s
    }

    /// **Edit It First**: a video AI Director made becomes the one clip of a new project — so that it can be
    /// trimmed, retouched, made larger or given another frame rate (Export has the size and the frame rate)
    /// before it goes anywhere. The result itself stays in the queue as it is; the project has its own copy,
    /// noted with what it was made from, so the export carries those tags to Photo Browser.
    private func editResult(_ id: String, store: VEDriveStore) async {
        let director = VZAIDirector.shared
        guard let job = director.job(id), job.isVideo, let file = director.resultURL(of: job),
              FileManager.default.fileExists(atPath: file.path) else {
            problem = "That video is no longer in AI Director's queue on this iPhone."
            return
        }
        let name = VENames.sanitize("AI " + String(job.title.prefix(40)), fallback: "AI Video")
        guard let s = await create(named: name, items: [], store: store, present: false, bare: true) else { return }
        report(0.4, "Bringing the video in…")
        if let why = await s.aiApply(job, .insertAtPlayhead, audio: .generated) {
            let package = s.document.packageURL
            s.abandon()
            await Task.detached(priority: .utility) { try? VEProjectCatalog.delete(package, store: store) }.value
            problem = why
            return
        }
        // (Cancel while it was coming in: the project made for it goes again; the result is in the queue as it was.)
        if Task.isCancelled {
            let package = s.document.packageURL
            s.abandon()
            await Task.detached(priority: .utility) { try? VEProjectCatalog.delete(package, store: store) }.value
            return
        }
        await s.document.saveNow()
        s.toast = "Edit it, then Export: the size and the frame rate are chosen there, and Save to Photo Browser is on the last screen."
        report(0.97, "Building the preview…")
        session = s
    }

    // MARK: Projects

    /// `bare`: the project alone — nothing brought in, and the picker not opened (the caller brings its own).
    @discardableResult
    private func create(named name: String, items: [URL], store: VEDriveStore, present: Bool = true, bare: Bool = false) async -> VEEditorSession? {
        let settings = store.loadSettings()
        var ps = VEProjectSettings()
        ps.defaultPhotoDuration = settings.defaultPhotoDuration
        ps.proxyPlayback = settings.proxyPlayback
        ps.canvas.ratio = .original
        report(0.15, "Creating the project…")
        do {
            let doc = try await VEDocument.create(name: name, settings: ps, store: store)
            let s = VEEditorSession(document: doc, store: store, settings: settings)
            madeHere = true
            if !items.isEmpty {
                report(0.3, "Bringing the videos in…")
                await s.importAndWait(items, insertAtPlayhead: false) { f, name in
                    report(0.3 + 0.62 * f, "Bringing the videos in…", name.isEmpty ? nil : name)
                }
                // Cancelled part-way: the half-made project goes, with the copies it had taken. (The videos
                // themselves, and what Photo Browser sent, are untouched — it can be opened again.)
                if Task.isCancelled {
                    s.abandon()
                    let pkg = doc.packageURL
                    await Task.detached(priority: .utility) { try? VEProjectCatalog.delete(pkg, store: store) }.value
                    return nil
                }
            } else if !bare {
                s.showImport = VEImportRequest(insertAtPlayhead: false)
            }
            if present { report(0.97, "Building the preview…"); session = s }
            return s
        } catch let e as VEError {
            error = e
        } catch {
            self.error = store.isReachable() ? .exportFailed("The project couldn't be created.") : .driveUnavailable
        }
        return nil
    }

    private func open(_ pkg: URL) async {
        let store = workspace.store
        report(0.15, "Reading the project…")
        do {
            let doc = try await VEDocument.open(packageURL: pkg, store: store)
            let s = VEEditorSession(document: doc, store: store, settings: store.loadSettings())
            await warm(doc, store: store)
            report(0.97, "Building the preview…")
            // (A project made by Create AI Video whose video hasn't been put on its timeline yet: back to AI
            // Director — its queue, when the result is waiting there.)
            // Its own result waiting → the queue. Nothing made from it yet → the Create screen. Anything else
            // (the video was made and handed on, or thrown away) → just the editor.
            // (A project started from AI Director on the first screen has no references: it too goes back to
            // the queue while its video is being made or is waiting.)
            if doc.project.tracks.main.isEmpty {
                let projectID = doc.project.id.uuidString
                let mine = VZAIDirector.shared.jobs.filter { $0.projectID == projectID }
                if mine.contains(where: { ($0.state == .ready && $0.handed != true) || $0.isWorking }) { opensAI = .queue }
                else if mine.isEmpty, !VZNotes.aiReferences(of: doc.project).isEmpty { opensAI = .new }
            }
            session = s
        } catch let e as VEError {
            error = e
            if case .documentCorrupt = e { corruptPackage = pkg }
        } catch {
            self.error = store.isReachable() ? .documentCorrupt(recovered: false) : .driveUnavailable
            corruptPackage = pkg
        }
    }

    private func rebuild(_ pkg: URL) async {
        let store = workspace.store
        error = nil
        corruptPackage = nil
        report(0.15, "Rebuilding from media…")
        do {
            let doc = try await VEDocument.rebuild(packageURL: pkg, store: store)
            let s = VEEditorSession(document: doc, store: store, settings: store.loadSettings())
            await warm(doc, store: store)
            session = s
        } catch {
            self.error = .exportFailed("The project couldn't be rebuilt from its media.")
        }
    }

    /// Reads the project's video files now, with the bar moving per file, so the first preview is instant.
    private func warm(_ doc: VEDocument, store: VEDriveStore) async {
        let p = doc.project
        let used = p.usedMediaIDs
        let videos = p.media.filter { used.contains($0.id) && $0.kind == .video }
        guard !videos.isEmpty else { return }
        let package = doc.packageURL
        for (i, s) in videos.enumerated() {
            report(0.3 + 0.6 * Double(i) / Double(videos.count), "Loading media…", s.displayName)
            let url = store.resolve(s.path, package: package)
            guard FileManager.default.fileExists(atPath: url.path) else { continue }
            _ = try? await VEAssetCache.shared.asset(for: url)
        }
    }
}

/// A hand-off with the files that could be reached.
nonisolated struct VZFoundHandoff: Sendable {
    var handoff: VideozaLink.Handoff
    var urls: [URL]
    var items: [VideozaLink.Item]
}

/// What the opening screen shows while the editor is being prepared.
struct VEOpenProgress: Equatable {
    var fraction: Double
    var label: String
    var detail: String? = nil
}

struct VEOpenProgressView: View {
    let progress: VEOpenProgress

    var body: some View {
        VStack(spacing: 14) {
            Image(systemName: "film.stack").font(.system(size: 40)).foregroundStyle(VZTheme.accent)
            Text(progress.label).font(.headline)
            ProgressView(value: min(1, max(0, progress.fraction)))
                .tint(VZTheme.accent)
                .frame(maxWidth: 320)
            Text(progress.detail ?? " ")
                .font(.footnote).foregroundStyle(.secondary).lineLimit(1)
                .frame(maxWidth: 320)
            Text("\(Int((min(1, max(0, progress.fraction)) * 100).rounded()))%")
                .font(.caption.monospacedDigit()).foregroundStyle(.secondary)
        }
        .padding(32)
        .animation(.easeInOut(duration: 0.2), value: progress.fraction)
    }
}
