import SwiftUI
import UniformTypeIdentifiers

/// Videoza's first screen: start a project, pick up what Photo Browser sent, or open one of the projects in
/// the workspace (`VZWorkspace`: the drive, or this iPhone).
struct VZHome: View {
    private let workspace = VZWorkspace.shared

    @State private var projects: [VEProjectSummary] = []
    @State private var waiting: [VideozaLink.Handoff] = []
    @State private var loaded = false
    @State private var launch: VZLaunch?
    @State private var search = ""
    @State private var pickDrive = false
    @State private var showSettings = false
    /// AI Director's queue, opened from this screen (no project behind it).
    @State private var showAIQueue = false
    @State private var renameTarget: VEProjectSummary?
    @State private var renameDraft = ""
    @State private var deleteTarget: VEProjectSummary?
    @State private var message: String?
    /// An export opened from the list here (its progress, or — finished — its three ways out).
    @State private var shownExport: VZExportCenter.Item?

    private let columns = [GridItem(.adaptive(minimum: 150), spacing: 14)]

    private var visible: [VEProjectSummary] {
        let list = projects.sorted { $0.modifiedAt > $1.modifiedAt }
        return search.isEmpty ? list : list.filter { $0.name.localizedCaseInsensitiveContains(search) }
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 22) {
                    hero
                    aiDirector
                    if workspace.driveMissing { missingDrive }
                    if !waiting.isEmpty { inbox }
                    exports
                    projectsSection
                }
                .padding(16)
            }
            .background(VZTheme.background.ignoresSafeArea())
            .navigationTitle("Videoza")
            .toolbar {
                ToolbarItem(placement: .topBarLeading) { workspaceMenu }
                ToolbarItem(placement: .topBarTrailing) {
                    Button { showSettings = true } label: { Image(systemName: "gearshape") }
                }
            }
            .searchable(text: $search, prompt: "Search projects")
            .refreshable { await reload() }
        }
        .task(id: workspace.revision) { await reload() }
        .onChange(of: workspace.pendingHandoff) { _, id in openPending(id) }
        .onAppear { openPending(workspace.pendingHandoff) }
        .onChange(of: workspace.pendingAIEdit) { _, id in openPendingAI(id) }
        // (An editor that closed itself so that a result can be opened on its own: that comes next.)
        .fullScreenCover(item: $launch, onDismiss: { Task { await reload() }; openPendingAI(workspace.pendingAIEdit) }) { l in
            VZEditorHost(launch: l)
        }
        .sheet(isPresented: $showSettings) { VZSettingsView() }
        .sheet(isPresented: $showAIQueue) {
            NavigationStack {
                // (`leave`: a result is to be edited in a project of its own — this sheet goes, and it opens.)
                VZAIQueueView(session: nil, hooks: VZAIReviewHooks(close: { showAIQueue = false }, leave: { showAIQueue = false }))
                    .navigationTitle("AI Director")
                    .navigationBarTitleDisplayMode(.inline)
                    .toolbar {
                        ToolbarItem(placement: .cancellationAction) { Button("Close") { showAIQueue = false } }
                    }
            }
            .preferredColorScheme(.dark)
            .tint(VZTheme.accent)
        }
        .fullScreenCover(item: $shownExport) { item in
            VEExportProgressView(job: item.job, project: item.project, package: item.package, store: item.store, tags: item.tags,
                                 onHide: { shownExport = nil }) { _ in
                shownExport = nil
            } onDone: {
                VZExportCenter.shared.clear(item.id)
                shownExport = nil
            }
        }
        // One importer for the whole screen (a second one on the same view would never show).
        .fileImporter(isPresented: $pickDrive, allowedContentTypes: [.folder]) { result in
            if case .success(let url) = result { workspace.useDrive(url) }
        }
        .alert("Rename Project", isPresented: Binding(get: { renameTarget != nil }, set: { if !$0 { renameTarget = nil } })) {
            TextField("Name", text: $renameDraft)
            Button("Rename") { if let t = renameTarget { rename(t, to: renameDraft) } }
            Button("Cancel", role: .cancel) { renameTarget = nil }
        }
        .confirmationDialog("Delete “\(deleteTarget?.name ?? "")”?",
                            isPresented: Binding(get: { deleteTarget != nil }, set: { if !$0 { deleteTarget = nil } }),
                            titleVisibility: .visible) {
            Button("Delete Project", role: .destructive) { if let t = deleteTarget { delete(t) } }
            Button("Cancel", role: .cancel) { deleteTarget = nil }
        } message: {
            Text("The project and the copies it made of imported files are removed. Videos you exported, and the original videos on the drive, are not touched.")
        }
        .alert("Videoza", isPresented: Binding(get: { message != nil }, set: { if !$0 { message = nil } })) {
            Button("OK") { message = nil }
        } message: { Text(message ?? "") }
    }

    // MARK: Parts

    private var hero: some View {
        Button { launch = .new(items: []) } label: {
            HStack(spacing: 14) {
                Image(systemName: "plus").font(.system(size: 24, weight: .bold))
                    .frame(width: 52, height: 52).background(.white.opacity(0.18), in: Circle())
                VStack(alignment: .leading, spacing: 3) {
                    Text("New Project").font(.title3.bold())
                    Text("Pick videos and photos, or send them over from Photo Browser")
                        .font(.footnote).opacity(0.85).multilineTextAlignment(.leading)
                }
                Spacer()
            }
            .foregroundStyle(.white)
            .padding(18)
            .frame(maxWidth: .infinity)
            .background(VZTheme.gradient, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
        }
        .buttonStyle(.plain)
    }

    /// **AI Director, from the first screen**: a new video from words, pictures or clips — it opens a project
    /// for it with AI Director up (a project left with nothing in it and nothing being made is taken away again,
    /// like any other) — and, once anything has been generated, the queue: what is under way, what is ready to
    /// look at, what came before. A green dot says a result is waiting.
    private var aiDirector: some View {
        let director = VZAIDirector.shared
        let ready = director.waitingForReview.count, working = director.working.count
        return HStack(spacing: 10) {
            Button { launch = .aiNew } label: {
                HStack(spacing: 12) {
                    Image(systemName: "sparkles").font(.system(size: 20, weight: .bold))
                        .frame(width: 44, height: 44).background(VZTheme.gradient, in: Circle())
                    VStack(alignment: .leading, spacing: 2) {
                        Text("AI Director").font(.headline)
                        Text("Make a video from words, pictures or clips")
                            .font(.caption).foregroundStyle(.secondary).multilineTextAlignment(.leading)
                    }
                    Spacer(minLength: 0)
                }
                .foregroundStyle(.white)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityHint("Opens a new project with AI Director")
            if !director.jobs.isEmpty {
                Button { showAIQueue = true } label: {
                    VStack(spacing: 2) {
                        Text("Queue").font(.subheadline.bold())
                        Text(ready > 0 ? "\(ready) ready" : (working > 0 ? "\(working) working" : "\(director.jobs.count) made"))
                            .font(.caption2).foregroundStyle(ready > 0 ? Color.green : Color.secondary)
                    }
                    .foregroundStyle(.white)
                    .padding(.horizontal, 14).frame(minHeight: 44)
                    .background(VZTheme.raised, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                    .overlay(alignment: .topTrailing) {
                        if ready > 0 {
                            Circle().fill(Color.green).frame(width: 10, height: 10).overlay(Circle().stroke(Color.black, lineWidth: 1.5)).offset(x: 3, y: -3)
                        }
                    }
                }
                .buttonStyle(.plain)
                .accessibilityLabel("AI Director's queue")
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity)
        .background(VZTheme.surface, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
    }

    private var missingDrive: some View {
        Label("The drive isn't connected, so its projects aren't shown. Projects made now are kept on this iPhone.",
              systemImage: "externaldrive.badge.xmark")
            .font(.footnote).foregroundStyle(.secondary)
            .padding(12).frame(maxWidth: .infinity, alignment: .leading)
            .background(VZTheme.surface, in: RoundedRectangle(cornerRadius: 14))
    }

    /// The exports under way, waiting, or finished and not yet cleared (`VZExportCenter`): an export no longer
    /// needs its project open, so this is where it is watched and — when done — sent on.
    @ViewBuilder private var exports: some View {
        let center = VZExportCenter.shared
        if !center.items.isEmpty {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Text("Exports").font(.title3.bold())
                    Spacer()
                    if center.items.contains(where: { !$0.job.isRunning && !$0.job.isQueued }) {
                        Button("Clear Finished") { center.clearFinished() }.font(.footnote)
                    }
                }
                ForEach(center.items) { item in
                    Button { shownExport = item } label: { exportRow(item) }
                        .buttonStyle(.plain)
                }
            }
        }
    }

    private func exportRow(_ item: VZExportCenter.Item) -> some View {
        let job = item.job
        let going = job.isRunning || job.isQueued
        let line: String = {
            if job.isQueued { return "Waiting its turn" }
            switch job.status {
            case .done: return "Finished — tap to save or share"
            case .failed(let e): return e.title
            case .cancelled: return "Cancelled"
            case .paused: return "Paused at \(Int(job.fraction * 100))% — carries on while Videoza is open"
            case .finishing: return "Finishing…"
            default: return "\(Int(job.fraction * 100))%" + (job.remaining.map { " · " + VZExportGuess.words($0) + " left" } ?? "")
            }
        }()
        return HStack(spacing: 12) {
            Group {
                if case .done = job.status { Image(systemName: "checkmark.circle.fill").foregroundStyle(.green) }
                else if going { Image(systemName: "square.and.arrow.up.circle.fill").foregroundStyle(VZTheme.accent) }
                else { Image(systemName: "exclamationmark.circle.fill").foregroundStyle(.yellow) }
            }
            .font(.title2)
            VStack(alignment: .leading, spacing: 4) {
                Text(item.name).font(.subheadline.weight(.semibold)).lineLimit(1)
                Text(line).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                if going, !job.isQueued { ProgressView(value: job.fraction).tint(VZTheme.accent) }
            }
            Spacer(minLength: 0)
            Image(systemName: "chevron.right").font(.footnote.weight(.semibold)).foregroundStyle(.tertiary)
        }
        .padding(12)
        .background(VZTheme.surface, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
        .contentShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
    }

    private var inbox: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("From Photo Browser").font(.headline)
            ForEach(waiting, id: \.id) { h in
                Button { launch = .handoff(h.id) } label: {
                    HStack(spacing: 12) {
                        // (Sent by Create AI Video: references for a new AI video, not clips to edit.)
                        let forAI = h.purpose == VideozaLink.purposeAI
                        Image(systemName: forAI ? "sparkles" : "tray.and.arrow.down.fill").font(.title3).foregroundStyle(VZTheme.accent)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(h.items.count == 1 ? (h.items.first?.name ?? "1 item") : "\(h.items.count) \(forAI ? "photos and videos" : "videos")")
                                .font(.subheadline.bold()).lineLimit(1)
                            Text((forAI ? "For an AI video · sent " : "Sent ") + h.sent.formatted(.relative(presentation: .named)))
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer()
                        Text(forAI ? "Create" : "Edit").font(.subheadline.bold()).padding(.horizontal, 14).padding(.vertical, 7)
                            .background(VZTheme.accent, in: Capsule()).foregroundStyle(.white)
                    }
                    .padding(12)
                    .background(VZTheme.surface, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
                }
                .buttonStyle(.plain)
                .contextMenu {
                    Button(role: .destructive) { dismissHandoff(h) } label: { Label("Remove", systemImage: "trash") }
                }
            }
        }
    }

    private var projectsSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("Projects").font(.headline)
                Spacer()
                Text(workspace.title).font(.caption).foregroundStyle(.secondary)
            }
            if loaded && projects.isEmpty {
                VStack(spacing: 8) {
                    Image(systemName: "film.stack").font(.system(size: 34)).foregroundStyle(.secondary)
                    Text("No projects yet").font(.subheadline.bold())
                    Text("In Photo Browser, open or select videos and choose Send to Videoza.")
                        .font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
                }
                .frame(maxWidth: .infinity).padding(.vertical, 36)
            }
            LazyVGrid(columns: columns, spacing: 14) {
                ForEach(visible) { p in
                    Button { launch = .open(p.packageURL) } label: { card(p) }
                        .buttonStyle(.plain)
                        .contextMenu {
                            Button { launch = .open(p.packageURL) } label: { Label("Open", systemImage: "play.rectangle") }
                            Button { renameTarget = p; renameDraft = p.name } label: { Label("Rename", systemImage: "pencil") }
                            Button { duplicate(p) } label: { Label("Duplicate", systemImage: "plus.square.on.square") }
                            Button(role: .destructive) { deleteTarget = p } label: { Label("Delete", systemImage: "trash") }
                        }
                }
            }
        }
    }

    /// A project: its cover filling a 3:4 tile, with its length, name and age over a shade at the foot.
    private func card(_ p: VEProjectSummary) -> some View {
        VECoverThumb(url: p.coverURL, aspect: p.canvas?.aspect ?? (16.0 / 9.0), radius: 18)
            .aspectRatio(3.0 / 4.0, contentMode: .fit)
            .overlay(alignment: .bottom) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(p.name).font(.subheadline.weight(.semibold)).lineLimit(1)
                    Text("\(p.clipCount) clip\(p.clipCount == 1 ? "" : "s") · \(p.modifiedAt.formatted(.relative(presentation: .named)))")
                        .font(.caption2).foregroundStyle(.white.opacity(0.75)).lineLimit(1)
                    if p.unreadable {
                        Label("Needs recovery", systemImage: "exclamationmark.triangle.fill").font(.caption2).foregroundStyle(.yellow)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 10).padding(.top, 26).padding(.bottom, 10)
                .background(LinearGradient(colors: [.clear, .black.opacity(0.85)], startPoint: .top, endPoint: .bottom))
            }
            .overlay(alignment: .topTrailing) {
                Text(VETimeUtil.format(p.duration, fps: 30)).font(.caption2.monospacedDigit().weight(.semibold))
                    .padding(.horizontal, 7).padding(.vertical, 3)
                    .background(.black.opacity(0.55), in: Capsule()).padding(8)
            }
            .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 18, style: .continuous).stroke(Color.white.opacity(0.07), lineWidth: 1))
            .foregroundStyle(.white)
    }

    private var workspaceMenu: some View {
        Menu {
            Section("Projects are kept") {
                if workspace.kind == .drive {
                    Label("On \(workspace.title)", systemImage: "checkmark")
                } else {
                    Label("On This iPhone", systemImage: "checkmark")
                }
            }
            // Deferred a tick: a sheet presented straight from a menu's button can be swallowed.
            Button { DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { pickDrive = true } } label: {
                Label(workspace.kind == .drive ? "Choose Another Drive Folder…" : "Use the Drive…", systemImage: "externaldrive")
            }
            if workspace.kind == .drive || workspace.hasDriveBookmark {
                Button { workspace.usePhone() } label: { Label("Use This iPhone", systemImage: "iphone") }
            }
        } label: {
            Image(systemName: workspace.kind == .drive ? "externaldrive.fill" : "iphone")
        }
    }

    // MARK: Work

    private func openPending(_ id: String?) {
        guard let id else { return }
        workspace.pendingHandoff = nil
        // A project already open is closed by its own screen; the hand-off waits in the list until then.
        if launch == nil { launch = .handoff(id) } else { Task { await reload() } }
    }

    /// A video AI Director made is to be edited in a project of its own. Waits for whatever is open to go
    /// (Settings is closed here; an editor closes itself, and this is asked again when it has).
    private func openPendingAI(_ id: String?) {
        guard let id, launch == nil else { return }
        showSettings = false
        showAIQueue = false
        // (Still asked for, and still nothing open, once Settings has gone: taken up then — not before, or a
        // project opened in between would swallow it. Asked twice, it is taken up once.)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) {
            guard workspace.pendingAIEdit == id, launch == nil else { return }
            workspace.pendingAIEdit = nil
            launch = .ai(id)
        }
    }

    private func reload() async {
        guard workspace.ready else { return }       // (comes round again when the workspace is known)
        let store = workspace.store
        let list = await Task.detached(priority: .userInitiated) { () -> ([VEProjectSummary], [VideozaLink.Handoff]) in
            try? store.ensureLayout()
            return (VEProjectCatalog.list(store: store), VideozaLink.waitingHandoffs())
        }.value
        projects = list.0
        waiting = list.1
        loaded = true
    }

    private func dismissHandoff(_ h: VideozaLink.Handoff) {
        Task {
            await Task.detached { VideozaLink.finish(inbox: h.id) }.value
            await reload()
        }
    }

    private func rename(_ p: VEProjectSummary, to name: String) {
        renameTarget = nil
        let n = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !n.isEmpty else { return }
        let store = workspace.store
        Task {
            do { _ = try await Task.detached { try VEProjectCatalog.rename(p.packageURL, to: n, store: store) }.value }
            catch { message = "The project couldn't be renamed." }
            await reload()
        }
    }

    private func duplicate(_ p: VEProjectSummary) {
        let store = workspace.store
        Task {
            do { _ = try await Task.detached { try VEProjectCatalog.duplicate(p.packageURL, store: store) }.value }
            catch { message = "The project couldn't be duplicated." }
            await reload()
        }
    }

    private func delete(_ p: VEProjectSummary) {
        deleteTarget = nil
        guard !VZExportCenter.shared.isBusy(p.packageURL) else {
            message = "“\(p.name)” is being exported. Wait for it to finish, or cancel the export, before deleting the project."
            return
        }
        let store = workspace.store
        Task {
            do { try await Task.detached { try VEProjectCatalog.delete(p.packageURL, store: store) }.value }
            catch { message = "The project couldn't be deleted." }
            await reload()
        }
    }
}

/// Settings: where projects are kept, and the two switches that trade speed against the tried path.
struct VZSettingsView: View {
    @Environment(\.dismiss) private var dismiss
    private let workspace = VZWorkspace.shared
    @AppStorage("videoza.fastWarp") private var fastWarp = true
    @AppStorage("videoza.fineOutline") private var fineOutline = false
    @AppStorage(VZHDR.settingKey) private var hdrOverlays = "match"

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    LabeledContent("Projects and exports", value: workspace.title)
                    LabeledContent("Folder", value: "Videoza")
                    LabeledContent("Photo Browser", value: workspace.sharedWithPhotoBrowser ? "Same drive folder" : "Not the same folder")
                } header: { Text("Workspace") } footer: {
                    Text("When Videoza and Photo Browser use the same drive folder, videos sent over are edited where they are — nothing is copied — and a finished video is moved, not copied, into the folder you choose in Photo Browser. Otherwise the videos are copied across. The originals are never changed either way.")
                }
                VZAISettingsSection()
                Section {
                    Toggle("Shape bodies and faces on the graphics chip", isOn: $fastWarp)
                        .onChange(of: fastWarp) { _, on in VZRetouchRender.fastWarp = on }
                    LabeledContent("In use", value: VZRetouchRender.warpsOnChip ? "Graphics chip" : "Photo editor's method")
                } header: { Text("Retouch") } footer: {
                    Text("Many times faster in the preview and the export, and what lets a slider be followed as it moves. It is tried on a test picture first and only used if it moves it correctly; otherwise — or with this off — the photo editor's own, slower method is used. Turn it off if a shaped body or face ever looks wrong.")
                }
                Section {
                    Toggle("Finer outline of people in exports", isOn: $fineOutline)
                        .onChange(of: fineOutline) { _, on in VZRetouchRender.fineOutline = on }
                } header: { Text("Background") } footer: {
                    Text("For a clip with a blurred, coloured or filtered background: the export cuts people out with the most careful outline the iPhone can make — hair, fingers, the gap between an arm and the body. Each frame takes several times longer, so such an export can take many times as long, and the time shown before exporting doesn't allow for it. The preview always uses the quicker outline.")
                }
                Section {
                    LabeledContent("With Videoza out of sight", value: {
                        switch VZBackgroundExport.support {
                        case .withChip: return "Carries on"
                        case .withoutChip: return "Carries on, slower"
                        case .needsNewerSystem: return "Waits for you"
                        }
                    }())
                } header: { Text("Exporting") } footer: {
                    Text({
                        switch VZBackgroundExport.support {
                        case .withChip:
                            return "This iPhone lets an export keep using its graphics chip while you use other apps: it carries on at full speed, with its progress on the Lock Screen and in the Dynamic Island. iOS can still pause it when the iPhone is short of resources — it then picks up where it stopped when you open Videoza. Force-quitting Videoza ends it."
                        case .withoutChip:
                            return "This iPhone doesn't offer its graphics chip to apps in the background, so an export carries on more slowly while Videoza is out of sight, and at full speed again when you come back. A project with a body, face, makeup or background retouch needs the chip for every frame: it waits instead, and carries on where it stopped."
                        case .needsNewerSystem:
                            return "Carrying on in the background needs iOS 26 or later. On this version an export waits when you leave Videoza and carries on where it stopped when you come back."
                        }
                    }())
                }
                Section {
                    Picker("Text and stickers on HDR video", selection: $hdrOverlays) {
                        Text("Match the video's white").tag("match")
                        Text("Brighter").tag("bright")
                        Text("Off (as before)").tag("off")
                    }
                } header: { Text("HDR") } footer: {
                    Text("A sticker's white used to be drawn well below the white of an HDR video, so text and stickers looked faded. They are now raised to match (photos and colour backgrounds too). Brighter makes them stand out more; Off draws them as before. Takes effect the next time a project is opened or exported.")
                }
                Section("About") {
                    LabeledContent("Stickers and fonts", value: "Photo Browser's")
                    Text("Videoza's stickers, sayings, text effects and fonts are the photo editor's own, built from Photo Browser's files. Stickers you make here are kept in Videoza; the ones made in Photo Browser stay there.")
                        .font(.footnote).foregroundStyle(.secondary)
                }
            }
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        }
        .preferredColorScheme(.dark)
    }
}
