import SwiftUI

/// The screens of **Sync to Local Folder / Retrieve from Local Folder** (`LocalSync.swift` has the work):
/// the confirmation shown before a run changes any file, and the Local Folders sheet — what's kept on this
/// iPhone, switching between the drive and the local copies, and taking a copy off the phone.

extension Library {
    /// Compares the two sides of `folder` (a folder of the open drive), then either hands the plan to `ask`
    /// for a yes — when files would be copied, replaced or removed — or, when only the notes differ, brings
    /// them into step at once (no file is touched then, so nothing can leave the drive: `removing: []`).
    func startLocalSync(of folder: URL, mode: LocalSync.Mode, ask: @escaping (LocalSync.Plan) -> Void) {
        Task {
            guard let plan = await prepareLocalSync(of: folder, mode: mode) else { return }
            if plan.hasFileChanges {
                ask(plan)
            } else {
                await performLocalSync(plan, removing: [])
            }
        }
    }
}

extension Library {
    /// **The Sync button** (a kept folder's toolbar, Local Folders ▸ Sync All Now): the folders in `pairs` brought
    /// into step both ways, now. From the iPhone's own copies the drive is reopened first (it must be plugged in).
    /// One folder: its plan is shown as ever (a yes for copies, the review for anything leaving the drive).
    /// Several: those that take nothing off the drive are done at once — Sync was pressed — and the first that
    /// would is put up for review (the others say so, and wait for the next press). Plans go out through
    /// `localSyncPending`, which every folder screen picks up — the screen that pressed Sync may be gone once the
    /// drive has been reopened.
    func syncLocalNow(_ pairs: [LocalSync.Pair]) {
        Task {
            if isLocalRoot {
                guard reopenDrive() else { return }
                for _ in 0..<40 where rootURL == nil || isLocalRoot || waitingForDrive {
                    try? await Task.sleep(nanoseconds: 250_000_000)
                }
            }
            guard let root = rootURL, !isLocalRoot, !waitingForDrive else {
                postNotice("Sync", "The drive isn't connected. Plug it in, then press Sync again.")
                return
            }
            let driveName = root.lastPathComponent
            let mine = pairs.filter { $0.driveName == driveName }
            guard !mine.isEmpty else {
                postNotice("Sync", "None of these folders is kept from “\(driveName)”. Open that drive, then press Sync again.")
                return
            }
            var toReview = 0
            for pair in mine {
                let folder = root.appendingPathComponent(pair.relative, isDirectory: true)
                guard let plan = await prepareLocalSync(of: folder, mode: .both) else { continue }
                let leaves = !(plan.removals.isEmpty && plan.driveTrash.isEmpty && plan.driveReplaces.isEmpty)
                if mine.count == 1, plan.hasFileChanges {
                    localSyncPending = plan                         // the usual question, or the review
                } else if leaves {
                    if toReview == 0 { localSyncPending = plan }
                    toReview += 1
                } else {
                    await performLocalSync(plan, removing: [])
                }
            }
            if toReview > 1 {
                showToast("\(toReview - 1) more kept folder\(toReview == 2 ? " has" : "s have") something to review — press Sync again after this one.")
            }
        }
    }
}

/// Says what a sync is about to do — in files and sizes — and does it on a yes. **A run that would take
/// anything off the drive never gets the short question**: it gets `LocalSyncReview`, which lists every such
/// item with the reason and removes only the ones left ticked.
struct LocalSyncPrompt: ViewModifier {
    @Environment(Library.self) private var library
    @Binding var plan: LocalSync.Plan?

    private var title: String {
        guard let plan else { return "" }
        if plan.mode == .retrieve { return "Retrieve from “\(plan.pair.name)”?" }
        return plan.isNew ? "Keep “\(plan.pair.name)” on This iPhone?" : "Sync “\(plan.pair.name)”?"
    }

    /// The plan, when nothing in it leaves the drive (the short question will do)…
    private var harmless: LocalSync.Plan? {
        guard let plan, plan.removals.isEmpty, plan.driveTrash.isEmpty, plan.driveReplaces.isEmpty else { return nil }
        return plan
    }
    /// …and when something does (the review).
    private var needsReview: Binding<LocalSync.Plan?> {
        Binding(get: {
            guard let plan, harmless == nil else { return nil }
            return plan
        }, set: { if $0 == nil { plan = nil } })
    }

    func body(content: Content) -> some View {
        content
            .alert(title, isPresented: Binding(get: { harmless != nil }, set: { if !$0 { plan = nil } }),
                   presenting: harmless) { chosen in
                Button(chosen.mode == .retrieve ? "Retrieve" : "Sync") {
                    plan = nil
                    Task { await library.performLocalSync(chosen, removing: []) }
                }
                Button("Cancel", role: .cancel) { plan = nil }
            } message: { chosen in
                Text(chosen.summary)
            }
            .sheet(item: needsReview) { chosen in
                LocalSyncReview(plan: chosen) { approved in
                    plan = nil
                    if let approved {
                        Task { await library.performLocalSync(chosen, removing: approved) }
                    }
                }
            }
    }
}

/// **Before anything is removed from the drive**: every item a sync would take off it, each with why, each
/// with a tick that can be taken off. Nothing here has happened yet. The choices are: remove the ticked ones
/// (to the drive's Recently Deleted, never further) and carry on; carry on and remove nothing; or cancel the
/// whole sync. `done` gets the paths agreed to — an empty set for "remove nothing" — or nil for Cancel.
struct LocalSyncReview: View {
    let plan: LocalSync.Plan
    let done: (Set<String>?) -> Void

    @State private var ticked: Set<String>
    @State private var answered = false

    init(plan: LocalSync.Plan, done: @escaping (Set<String>?) -> Void) {
        self.plan = plan
        self.done = done
        _ticked = State(initialValue: Set(plan.removals.map(\.rel)))
    }

    private var deletions: [LocalSync.Removal] { plan.removals.filter { !$0.replaced } }
    private var replacements: [LocalSync.Removal] { plan.removals.filter { $0.replaced } }
    private var tickedBytes: Int64 { plan.removals.filter { ticked.contains($0.rel) }.reduce(Int64(0)) { $0 + $1.size } }

    private func answer(_ approved: Set<String>?) {
        guard !answered else { return }
        answered = true
        done(approved)
    }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Text("This sync would take the items below off the drive. Nothing has been removed yet. Each says why; untick any you want to keep.")
                        .font(.subheadline)
                    Text("Whatever is removed goes to the drive's Recently Deleted, where it can be put back for 30 days — never straight to nothing.")
                        .font(.footnote).foregroundStyle(.secondary)
                }
                if !deletions.isEmpty {
                    Section("Would be removed from the drive (\(deletions.count))") {
                        ForEach(deletions) { rows($0) }
                    }
                }
                if !replacements.isEmpty {
                    Section("Older versions that would be replaced (\(replacements.count))") {
                        ForEach(replacements) { rows($0) }
                    }
                }
                Section("The rest of this sync") {
                    Text(plan.describe(removals: false))
                        .font(.footnote).foregroundStyle(.secondary)
                }
                Section {
                    Button(role: .destructive) {
                        answer(ticked)
                    } label: {
                        Label(ticked.isEmpty ? "Nothing Is Ticked"
                              : "Remove \(ticked.count) from the Drive (\(tickedBytes.sizeString)) and Continue",
                              systemImage: "trash")
                    }
                    .disabled(ticked.isEmpty)
                    Button {
                        answer([])
                    } label: {
                        Label("Continue Without Removing Anything", systemImage: "arrow.triangle.2.circlepath")
                    }
                } footer: {
                    Text("Anything left on the drive stays exactly as it is, and you'll be asked about it again at the next sync.")
                }
            }
            .navigationTitle(plan.mode == .retrieve ? "Before Retrieving" : "Before Syncing")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { answer(nil) }
                }
                ToolbarItem(placement: .primaryAction) {
                    Button(ticked.count == plan.removals.count ? "Untick All" : "Tick All") {
                        ticked = ticked.count == plan.removals.count ? [] : Set(plan.removals.map(\.rel))
                    }
                }
            }
        }
        .interactiveDismissDisabled()           // it is answered with a button, not by a stray swipe
        .onDisappear { answer(nil) }
    }

    /// An item's row — and, for a folder, a list that opens onto every file in it (rows of the list
    /// itself, so a folder of thousands costs nothing until it's opened, and then only what's on screen).
    @ViewBuilder
    private func rows(_ item: LocalSync.Removal) -> some View {
        row(item)
        if item.folder, !item.contents.isEmpty {
            DisclosureGroup("Everything in “\(item.name)” (\(item.contents.count))") {
                ForEach(item.contents, id: \.self) { inner in
                    Text(inner).font(.caption2).foregroundStyle(.secondary)
                }
            }
            .font(.caption)
        }
    }

    private func row(_ item: LocalSync.Removal) -> some View {
        let on = ticked.contains(item.rel)
        return VStack(alignment: .leading, spacing: 6) {
            Button {
                if on { ticked.remove(item.rel) } else { ticked.insert(item.rel) }
            } label: {
                HStack(alignment: .top, spacing: 10) {
                    Image(systemName: on ? "checkmark.circle.fill" : "circle")
                        .foregroundStyle(on ? Color.red : Color.secondary)
                        .font(.title3)
                    VStack(alignment: .leading, spacing: 3) {
                        Label(item.name, systemImage: item.folder ? "folder.fill" : "doc")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(.primary)
                        Text(item.shownPath + " · " + item.size.sizeString)
                            .font(.caption2).foregroundStyle(.secondary)
                        Text(item.reason)
                            .font(.footnote).foregroundStyle(.primary)
                            .fixedSize(horizontal: false, vertical: true)
                        Text(on ? (item.replaced ? "Will be replaced." : "Will be removed.")
                                : (item.outside == nil ? "Will be kept on the drive." : "Will be kept on the drive (without her tag)."))
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(on ? Color.red : Color.green)
                    }
                }
            }
            .buttonStyle(.plain)
            .accessibilityLabel("\(item.name). \(item.reason) \(on ? "Ticked: will be removed." : "Not ticked: will be kept.")")
        }
        .padding(.vertical, 3)
    }
}

extension View {
    /// Asks before a local-folder sync changes any file — see `LocalSync.Plan.summary`.
    func localSyncPrompt(_ plan: Binding<LocalSync.Plan?>) -> some View {
        modifier(LocalSyncPrompt(plan: plan))
    }
}

/// Local Folders: the folders kept on this iPhone, with when each was last brought into step; opening them
/// (no drive needed) or going back to the drive; and removing a copy from the phone.
struct LocalFoldersView: View {
    @Environment(Library.self) private var library
    @Environment(\.dismiss) private var dismiss
    @State private var plan: LocalSync.Plan?
    @State private var removing: LocalSync.Pair?
    @State private var keepInStep = false

    private var driveIsOpen: Bool { library.rootURL != nil && !library.isLocalRoot && !library.waitingForDrive }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Button {
                        library.syncLocalNow(library.localPairs)
                        dismiss()
                    } label: {
                        Label("Sync All Now", systemImage: "arrow.triangle.2.circlepath")
                    }
                    .disabled(library.localPairs.isEmpty)
                    Toggle("Also Sync by Itself", isOn: $keepInStep)
                        .onAppear { keepInStep = library.localAutoSyncOn }
                        .onChange(of: keepInStep) { _, on in
                            library.localAutoSyncOn = on
                            if on { library.scheduleLocalAutoSync(after: 2, evenIfRecent: true) }
                        }
                } footer: {
                    Text("Sync brings every folder kept here into step with the drive, both ways: new folders and files, moves, edits, tags and the rest. It runs when you press Sync — here, or the Sync button at the top of a kept folder. Nothing is ever removed from the drive without being shown to you first.")
                }
                Section {
                    if library.isLocalRoot {
                        Button {
                            if library.reopenDrive() { dismiss() }
                        } label: {
                            Label("Reopen the Drive", systemImage: "externaldrive")
                        }
                        .disabled(!library.hasDriveBookmark)
                    } else {
                        Button {
                            library.openLocalFolders()
                            dismiss()
                        } label: {
                            Label("Open Local Folders", systemImage: "iphone")
                        }
                        .disabled(library.localPairs.isEmpty)
                    }
                } footer: {
                    Text(library.isLocalRoot
                         ? "You're looking at the copies kept on this iPhone. What you change here — tags, Favorites, edits, new downloads, deletions, Not Her — goes to the drive when you reopen it and choose Retrieve from Local Folder (or Sync to Local Folder) on the folder."
                         : "A folder kept here can be opened with no drive plugged in. To add one, long-press a folder on the drive and choose Sync to Local Folder.")
                }
                Section("On This iPhone") {
                    if library.localPairs.isEmpty {
                        Text("No folders yet.").foregroundStyle(.secondary)
                    }
                    ForEach(library.localPairs) { pair in
                        row(pair)
                    }
                }
            }
            .navigationTitle("Local Folders")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
            .alert("Remove from This iPhone?", isPresented: Binding(get: { removing != nil }, set: { if !$0 { removing = nil } }),
                   presenting: removing) { pair in
                Button("Remove", role: .destructive) {
                    removing = nil
                    Task { await library.removeLocalCopy(pair) }
                }
                Button("Cancel", role: .cancel) { removing = nil }
            } message: { pair in
                Text("The copy of “\(pair.name)” on this iPhone is deleted (\(pair.bytes.sizeString)). The drive's copy isn't touched — but anything changed here since the last Retrieve is lost, so retrieve first if there is any.")
            }
        }
        .localSyncPrompt($plan)
        .presentationDetents([.medium, .large])
        .onAppear { library.refreshLocalPairs() }
    }

    private func when(_ stamp: Double) -> String {
        stamp > 0 ? Date(timeIntervalSince1970: stamp).formatted(date: .abbreviated, time: .shortened) : "never"
    }

    private func driveFolder(of pair: LocalSync.Pair) -> URL? {
        guard driveIsOpen, let root = library.rootURL else { return nil }
        return root.appendingPathComponent(pair.relative, isDirectory: true)
    }

    private func row(_ pair: LocalSync.Pair) -> some View {
        let folder = driveFolder(of: pair)
        var detail = "\(pair.files) file\(pair.files == 1 ? "" : "s") · \(pair.bytes.sizeString) · synced \(when(pair.lastSync))"
        if pair.lastRetrieve > pair.lastSync { detail += " · retrieved \(when(pair.lastRetrieve))" }
        let line = detail
        return HStack(alignment: .center, spacing: 12) {
            Image(systemName: "folder.fill").foregroundStyle(.tint)
            VStack(alignment: .leading, spacing: 3) {
                Text(pair.name).font(.subheadline.weight(.semibold))
                Text(pair.relative).font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                Text(line).font(.caption2).foregroundStyle(.secondary)
            }
            Spacer(minLength: 0)
            Menu {
                if let folder {
                    Button {
                        library.startLocalSync(of: folder, mode: .both) { plan = $0 }
                    } label: {
                        Label("Sync to Local Folder", systemImage: "arrow.triangle.2.circlepath")
                    }
                    Button {
                        library.startLocalSync(of: folder, mode: .retrieve) { plan = $0 }
                    } label: {
                        Label("Retrieve from Local Folder", systemImage: "arrow.up.doc")
                    }
                }
                Button(role: .destructive) {
                    removing = pair
                } label: {
                    Label("Remove from This iPhone…", systemImage: "trash")
                }
            } label: {
                Image(systemName: "ellipsis.circle").font(.title3)
            }
        }
        .padding(.vertical, 2)
    }
}
