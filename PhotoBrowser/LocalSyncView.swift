import SwiftUI

/// The screens of **Sync to Local Folder / Retrieve from Local Folder** (`LocalSync.swift` has the work):
/// the confirmation shown before a run changes any file, and the Local Folders sheet — what's kept on this
/// iPhone, switching between the drive and the local copies, and taking a copy off the phone.

extension Library {
    /// Compares the two sides of `folder` (a folder of the open drive), then either hands the plan to `ask`
    /// for a yes — when files would be copied, replaced or removed — or, when only the notes differ, brings
    /// them into step at once.
    func startLocalSync(of folder: URL, mode: LocalSync.Mode, ask: @escaping (LocalSync.Plan) -> Void) {
        Task {
            guard let plan = await prepareLocalSync(of: folder, mode: mode) else { return }
            if plan.hasFileChanges {
                ask(plan)
            } else {
                await performLocalSync(plan)
            }
        }
    }
}

/// Says what a sync is about to do — in files and sizes — and does it on a yes.
struct LocalSyncPrompt: ViewModifier {
    @Environment(Library.self) private var library
    @Binding var plan: LocalSync.Plan?

    private var title: String {
        guard let plan else { return "" }
        if plan.mode == .retrieve { return "Retrieve from “\(plan.pair.name)”?" }
        return plan.isNew ? "Keep “\(plan.pair.name)” on This iPhone?" : "Sync “\(plan.pair.name)”?"
    }

    func body(content: Content) -> some View {
        content.alert(title, isPresented: Binding(get: { plan != nil }, set: { if !$0 { plan = nil } }),
                      presenting: plan) { chosen in
            Button(chosen.mode == .retrieve ? "Retrieve" : "Sync") {
                plan = nil
                Task { await library.performLocalSync(chosen) }
            }
            Button("Cancel", role: .cancel) { plan = nil }
        } message: { chosen in
            Text(chosen.summary)
        }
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

    private var driveIsOpen: Bool { library.rootURL != nil && !library.isLocalRoot && !library.waitingForDrive }

    var body: some View {
        NavigationStack {
            List {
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
