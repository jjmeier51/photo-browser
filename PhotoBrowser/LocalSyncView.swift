import SwiftUI

/// The screens of the folders kept on this iPhone (`LocalSync.swift` has the work): **Sync Now** — one button for
/// each kept folder, shown when its drive is connected, and nothing that runs by itself — the review a sync
/// shows before anything is removed from either side, where each folder stands, and taking a copy off the phone.
///
/// How a press goes: the two sides are compared; when nothing would be removed the sync simply runs (no
/// question — pressing the button was the asking), with its progress in the folder's row and bar and what it did
/// said at the end; when anything would leave the drive or this iPhone, `LocalSyncReview` lists every item with
/// its reason first, and only what stays ticked goes — to that side's Recently Deleted.

/// What the review was answered with: the items agreed to, by side. (Nothing else is removed.)
struct LocalSyncApproval {
    var drive: Set<String> = []
    var here: Set<String> = []
}

/// Puts a waiting plan to the person: a folder not kept here yet gets one question (what it will take); a sync
/// that would remove anything — from the drive or from this iPhone — gets `LocalSyncReview`, which lists every
/// such item with the reason and removes only the ones left ticked. Either way the next folder waiting for the
/// same Sync Now follows once this one is answered (`localSyncAnswered`).
struct LocalSyncPrompt: ViewModifier {
    @Environment(Library.self) private var library
    @Binding var plan: LocalSync.Plan?

    /// The plan, when nothing in it is removed anywhere (a question will do)…
    private var harmless: LocalSync.Plan? {
        guard let plan, !plan.needsReview else { return nil }
        return plan
    }
    /// …and when something is (the review).
    private var needsReview: Binding<LocalSync.Plan?> {
        Binding(get: {
            guard let plan, plan.needsReview else { return nil }
            return plan
        }, set: { if $0 == nil { plan = nil } })
    }

    private func title(_ chosen: LocalSync.Plan) -> String {
        chosen.isNew ? "Keep “\(chosen.pair.name)” on This iPhone?" : "Sync “\(chosen.pair.name)”?"
    }

    func body(content: Content) -> some View {
        content
            // (What is being asked right now is noted, so a sync whose question vanished can be told from one
            // still waiting on its answer — `releaseLocalSyncIfIdle`.)
            .onChange(of: plan?.id) { old, new in
                if let new { library.localSyncAsking = new } else if library.localSyncAsking == old { library.localSyncAsking = nil }
            }
            .alert(harmless.map(title) ?? "", isPresented: Binding(get: { harmless != nil }, set: { if !$0 { plan = nil } }),
                   presenting: harmless) { chosen in
                Button(chosen.isNew ? "Keep on This iPhone" : "Sync Now") {
                    plan = nil
                    Task {
                        await library.performLocalSync(chosen, removing: [], removingHere: [])
                        library.localSyncAnswered()
                    }
                }
                Button("Cancel", role: .cancel) {
                    plan = nil
                    library.localSyncAnswered()
                }
            } message: { chosen in
                Text(chosen.summary)
            }
            .sheet(item: needsReview) { chosen in
                LocalSyncReview(plan: chosen) { approved in
                    plan = nil
                    Task {
                        if let approved {
                            await library.performLocalSync(chosen, removing: approved.drive, removingHere: approved.here)
                        }
                        library.localSyncAnswered()
                    }
                }
            }
    }
}

/// **Before anything is removed — from the drive or from this iPhone**: every item a sync would take away, each
/// with why, each with a tick that can be taken off. Nothing here has happened yet. The choices are: remove the
/// ticked ones (to that side's Recently Deleted, never further) and sync; sync and remove nothing; or cancel.
/// `done` gets what was agreed to — empty sets for "remove nothing" — or nil for Cancel.
///
/// When the sync would take **most of the folder** off one side (`plan.alarm`) that is said first, in so many
/// words, and nothing starts ticked: it is what a drive that came up without its files looks like.
struct LocalSyncReview: View {
    let plan: LocalSync.Plan
    let done: (LocalSyncApproval?) -> Void

    @State private var ticked: Set<String>
    @State private var answered = false

    init(plan: LocalSync.Plan, done: @escaping (LocalSyncApproval?) -> Void) {
        self.plan = plan
        self.done = done
        let all = Set((plan.removals + plan.localRemovals).map(\.id))
        _ticked = State(initialValue: plan.alarm == nil ? all : [])
    }

    private var everything: [LocalSync.Removal] { plan.removals + plan.localRemovals }
    private var deletions: [LocalSync.Removal] { plan.removals.filter { !$0.replaced } }
    private var replacements: [LocalSync.Removal] { plan.removals.filter { $0.replaced } }
    private var tickedBytes: Int64 { everything.filter { ticked.contains($0.id) }.reduce(Int64(0)) { $0 + $1.size } }

    private func answer(_ agreed: Bool?) {
        guard !answered else { return }
        answered = true
        guard let agreed else { return done(nil) }
        guard agreed else { return done(LocalSyncApproval()) }
        done(LocalSyncApproval(drive: Set(plan.removals.filter { ticked.contains($0.id) }.map(\.rel)),
                               here: Set(plan.localRemovals.filter { ticked.contains($0.id) }.map(\.rel))))
    }

    var body: some View {
        NavigationStack {
            List {
                if let alarm = plan.alarm {
                    Section {
                        Label(alarm, systemImage: "exclamationmark.triangle.fill")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(.orange)
                        Text("Nothing is ticked. Tick only what you mean to remove — or sync without removing anything.")
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                }
                Section {
                    Text("This sync would remove the items below. Nothing has been removed yet. Each says why; untick any you want to keep.")
                        .font(.subheadline)
                    Text("Whatever is removed goes to Recently Deleted — the drive's for the drive, this iPhone's for this iPhone — where it can be put back for 30 days. Never straight to nothing.")
                        .font(.footnote).foregroundStyle(.secondary)
                }
                if !deletions.isEmpty {
                    Section("Would be removed from the drive (\(deletions.count))") {
                        ForEach(deletions) { rows($0) }
                    }
                }
                if !replacements.isEmpty {
                    Section("Older versions on the drive that would be replaced (\(replacements.count))") {
                        ForEach(replacements) { rows($0) }
                    }
                }
                if !plan.localRemovals.isEmpty {
                    Section("Would be removed from this iPhone (\(plan.localRemovals.count))") {
                        ForEach(plan.localRemovals) { rows($0) }
                    }
                }
                Section("The rest of this sync") {
                    Text(plan.describe(removals: false))
                        .font(.footnote).foregroundStyle(.secondary)
                }
                Section {
                    Button(role: .destructive) {
                        answer(true)
                    } label: {
                        Label(ticked.isEmpty ? "Nothing Is Ticked"
                              : "Remove \(ticked.count) (\(tickedBytes.sizeString)) and Sync",
                              systemImage: "trash")
                    }
                    .disabled(ticked.isEmpty)
                    Button {
                        answer(false)
                    } label: {
                        Label("Sync Without Removing Anything", systemImage: "arrow.triangle.2.circlepath")
                    }
                } footer: {
                    Text("Anything left unticked stays exactly as it is, and you'll be asked about it again at the next sync.")
                }
            }
            .navigationTitle("Before Syncing “\(plan.pair.name)”")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { answer(nil) }
                }
                ToolbarItem(placement: .primaryAction) {
                    Button(ticked.count == everything.count ? "Untick All" : "Tick All") {
                        ticked = ticked.count == everything.count ? [] : Set(everything.map(\.id))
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
        let on = ticked.contains(item.id)
        let kept = item.here ? "Will be kept on this iPhone."
            : (item.outside == nil ? "Will be kept on the drive." : "Will be kept on the drive (without her tag).")
        return VStack(alignment: .leading, spacing: 6) {
            Button {
                if on { ticked.remove(item.id) } else { ticked.insert(item.id) }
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
                        Text(on ? (item.replaced ? "Will be replaced." : "Will be removed.") : kept)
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
    /// Puts a waiting local-folder sync to the person — see `LocalSyncPrompt`.
    func localSyncPrompt(_ plan: Binding<LocalSync.Plan?>) -> some View {
        modifier(LocalSyncPrompt(plan: plan))
    }

    /// The Sync Now bar of a kept folder — see `KeptFolderBar`.
    func keptFolderBar(_ pairs: [LocalSync.Pair]) -> some View {
        modifier(KeptFolderBar(pairs: pairs))
    }
}

/// **The Sync Now bar** at the foot of a folder that is kept on this iPhone (seen from the drive or from the
/// iPhone's own copies): where it stands, in a few words and a mark that isn't only a colour, and — when its
/// drive is connected — the button. While it syncs, how far it has got. At the top of the iPhone's copies it
/// speaks for all of them ("Sync All Now").
struct KeptFolderBar: ViewModifier {
    @Environment(Library.self) private var library
    let pairs: [LocalSync.Pair]

    private var running: Bool { pairs.contains { $0.id == library.localSyncRunning } }
    private var one: LocalSync.Pair? { pairs.count == 1 ? pairs[0] : nil }
    private var standing: LocalSync.Standing? { one.flatMap { library.localStanding[$0.id] } }
    private var connected: Bool { library.keptDriveConnected }

    private var words: String {
        if running { return "Syncing… \(Int((library.localSyncFraction * 100).rounded())) %" }
        if library.localSyncBusy { return "Comparing with the drive…" }
        if let standing { return connected ? standing.words : standing.words + " · drive not connected" }
        if !connected { return "Connect the drive to sync" }
        return one == nil ? "\(pairs.count) folders kept on this iPhone" : "Kept on this iPhone"
    }
    private var symbol: String {
        if running || library.localSyncBusy { return "arrow.triangle.2.circlepath" }
        if !connected { return "externaldrive.badge.xmark" }
        return standing?.symbol ?? "iphone"
    }

    func body(content: Content) -> some View {
        content.safeAreaInset(edge: .bottom, spacing: 0) {
            if !pairs.isEmpty {
                HStack(spacing: 10) {
                    Image(systemName: symbol)
                        .font(.body)
                        .foregroundStyle(.secondary)
                        .accessibilityHidden(true)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(words).font(.footnote.weight(.medium)).lineLimit(2)
                        if running {
                            ProgressView(value: min(1, max(0, library.localSyncFraction)))
                        }
                    }
                    Spacer(minLength: 6)
                    if !running && !library.localSyncBusy && connected {
                        Button {
                            library.syncLocalNow(pairs)
                        } label: {
                            Label(one == nil ? "Sync All Now" : "Sync Now", systemImage: "arrow.triangle.2.circlepath")
                                .font(.subheadline.weight(.semibold))
                        }
                        .buttonStyle(.borderedProminent)
                        .controlSize(.small)
                        .accessibilityHint("Brings this folder and its copy on the drive into step, both ways")
                    }
                }
                .padding(.horizontal, 14).padding(.vertical, 9)
                .background(.bar)
                .overlay(alignment: .top) { Divider() }
                .task(id: "\(pairs.map(\.id).joined())|\(library.localStandingAsked)|\(library.rootURL?.path ?? "")|\(library.waitingForDrive)") {
                    await library.refreshLocalStanding(pairs)
                }
                .task { await library.watchKeptDrive() }       // the button comes and goes with the drive
            }
        }
    }
}

/// A de-sync asked for: the kept folders to stop keeping on this iPhone.
struct DesyncRequest: Identifiable {
    let id = UUID()
    let pairs: [LocalSync.Pair]
}

/// De-sync, asked once: what goes (the iPhone's copies, their size), that the drive is untouched, and — worked out
/// before any button does anything — what changed here and hasn't reached the drive (`LocalSync.unsent`), with
/// **Sync First** when the drive is open. Nothing is deleted until De-sync is pressed.
struct DesyncSheet: View {
    @Environment(Library.self) private var library
    @Environment(\.dismiss) private var dismiss
    let request: DesyncRequest
    @State private var unsent: [String: LocalSync.Unsent?] = [:]       // pair id → its unsent changes (nil = unreadable)
    @State private var checked = false

    private var pairs: [LocalSync.Pair] { request.pairs }
    /// What the copies take on this iPhone — as measured (`LocalSync.Standing`), else as last written down.
    private var bytes: Int64 { pairs.reduce(0) { $0 + (library.localStanding[$1.id]?.bytes ?? $1.bytes) } }
    private var pending: Int { unsent.values.reduce(0) { $0 + ($1?.total ?? 0) } }
    private var unreadable: [LocalSync.Pair] { pairs.filter { unsent[$0.id].map { $0 == nil } ?? false } }
    private var title: String { pairs.count == 1 ? "De-sync “\(pairs[0].name)”?" : "De-sync \(pairs.count) Folders?" }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Text(pairs.count == 1
                         ? "The copy kept on this iPhone is deleted (\(bytes.sizeString)) and the folder is no longer synced. The drive's folder isn't touched."
                         : "The copies kept on this iPhone are deleted (\(bytes.sizeString)) and the folders are no longer synced. The drive's folders aren't touched.")
                }
                Section("Not on the Drive Yet") {
                    if !checked {
                        HStack { ProgressView(); Text("Checking for changes made here…").foregroundStyle(.secondary) }
                    } else if pending == 0 && unreadable.isEmpty {
                        Label("Everything here is already on the drive.", systemImage: "checkmark.circle")
                            .foregroundStyle(.green)
                    } else {
                        ForEach(pairs) { pair in
                            if let found = unsent[pair.id] {
                                if let found, found.total > 0 {
                                    Label("\(pair.name): \(found.words) since the last sync — lost if you de-sync now.",
                                          systemImage: "exclamationmark.triangle.fill")
                                        .foregroundStyle(.orange)
                                } else if found == nil {
                                    Label("\(pair.name): its copy couldn't be read, so changes made here can't be checked.",
                                          systemImage: "questionmark.circle")
                                        .foregroundStyle(.orange)
                                }
                            }
                        }
                        Text("Tags, Favorites and captions changed here since the last sync are lost with it too.")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
                Section {
                    if checked && (pending > 0 || !unreadable.isEmpty) {
                        Button {
                            library.syncLocalNow(pairs)
                            dismiss()
                        } label: {
                            Label("Sync First", systemImage: "arrow.triangle.2.circlepath")
                        }
                        .disabled(library.localSyncBusy || (library.isLocalRoot && !library.hasDriveBookmark))   // (it reopens the drive itself)
                    }
                    Button(role: .destructive) {
                        let gone = pairs
                        dismiss()
                        Task { await library.desync(gone) }
                    } label: {
                        Label(checked && pending > 0 ? "De-sync Anyway" : "De-sync", systemImage: "iphone.slash")
                    }
                    .disabled(!checked || library.localSyncBusy)
                } footer: {
                    if checked && pending > 0 {
                        Text("Sync First carries the changes made here to the drive (anything that would be removed is shown to you first). Then de-sync.")
                    }
                }
            }
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            }
            .task {
                let all = pairs
                let found = await Task.detached(priority: .userInitiated) { () -> [String: LocalSync.Unsent?] in
                    var out: [String: LocalSync.Unsent?] = [:]
                    for pair in all { out[pair.id] = .some(LocalSync.unsent(pair)) }
                    return out
                }.value
                unsent = found
                checked = true
                await library.refreshLocalStanding(all)     // what the copies really take, for the figure above
            }
        }
        .presentationDetents([.medium, .large])
    }
}

extension View {
    /// Shows `DesyncSheet` for a de-sync asked for (`DesyncRequest`).
    func desyncPrompt(_ request: Binding<DesyncRequest?>) -> some View {
        sheet(item: request) { DesyncSheet(request: $0) }
    }
}

/// **Local Folders**: the folders kept on this iPhone. Each row says what the folder really takes here (measured
/// from its files), where it stands against the drive, and — when its drive is connected — has its own **Sync
/// Now**. Also: opening the copies (no drive needed) or going back to the drive, and taking a copy off the phone.
struct LocalFoldersView: View {
    @Environment(Library.self) private var library
    @Environment(\.dismiss) private var dismiss
    @State private var plan: LocalSync.Plan?
    @State private var desync: DesyncRequest?
    @State private var closing = false          // on its way out: a waiting review is the next screen's to show

    private var busy: Bool { library.localSyncBusy }

    /// Sync Now from here. Among the iPhone's own copies the drive has to be opened for it, which takes these
    /// screens away — so the sheet closes first, and the review (if there is one) is shown by the drive's screen.
    private func sync(_ pairs: [LocalSync.Pair]) {
        if library.isLocalRoot {
            closing = true
            dismiss()
        }
        library.syncLocalNow(pairs)
    }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    if library.localPairs.isEmpty {
                        Text("No folders yet.").foregroundStyle(.secondary)
                    }
                    ForEach(library.localPairs) { pair in
                        row(pair)
                    }
                } header: {
                    Text("On This iPhone")
                } footer: {
                    Text(library.keptDriveConnected
                         ? "Sync Now brings a folder and its copy on the drive into step, both ways: new files, edits, moves, renames, deletions, tags and the rest. It only runs when you press it. Nothing is removed — from the drive or from this iPhone — without being shown to you first."
                         : "The drive isn't connected. Plug it in and each folder gets its Sync Now button. What you change here meanwhile waits, and goes to the drive at the next sync.")
                }
                if library.localPairs.count > 1 {
                    Section {
                        Button {
                            sync(library.localPairs)
                        } label: {
                            Label("Sync All Now", systemImage: "arrow.triangle.2.circlepath")
                        }
                        .disabled(!library.keptDriveConnected || busy)
                        Button(role: .destructive) {
                            desync = DesyncRequest(pairs: library.localPairs)
                        } label: {
                            Label("De-sync All…", systemImage: "iphone.slash")
                        }
                        .disabled(busy)
                    } footer: {
                        Text("De-sync deletes a folder's copy on this iPhone and stops syncing it. The drive's folder is never touched.")
                    }
                }
                Section {
                    if library.isLocalRoot {
                        Button {
                            closing = true
                            if library.reopenDrive() { dismiss() } else { closing = false }
                        } label: {
                            Label("Reopen the Drive", systemImage: "externaldrive")
                        }
                        .disabled(!library.hasDriveBookmark || busy)
                    } else {
                        Button {
                            closing = true
                            library.openLocalFolders()
                            dismiss()
                        } label: {
                            Label("Open Local Folders", systemImage: "iphone")
                        }
                        .disabled(library.localPairs.isEmpty || busy)     // (a sync needs the drive to stay open)
                    }
                } footer: {
                    Text(library.isLocalRoot
                         ? "You're looking at the copies kept on this iPhone. What you change here — tags, Favorites, edits, new downloads, deletions, Not Her — goes to the drive when you press Sync Now."
                         : "A folder kept here can be opened with no drive plugged in. To add one, long-press a folder on the drive and choose Sync to Local Folder.")
                }
            }
            .navigationTitle("Local Folders")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") {
                        closing = true
                        dismiss()
                    }
                }
            }
        }
        .localSyncPrompt($plan)
        .desyncPrompt($desync)
        .presentationDetents([.medium, .large])
        .onAppear {
            closing = false
            library.refreshLocalPairs()
            library.localFoldersSheetOpen = true
            take()
        }
        .onDisappear { library.localFoldersSheetOpen = false }     // (the folder screen behind takes over a waiting review)
        // A sync waiting for its review is shown here while this sheet is in front (the folder screen behind
        // can't put one up over it).
        .onChange(of: library.localSyncPending?.id) { _, _ in take() }
        .onChange(of: library.localSyncNudge) { _, _ in take() }
        .task(id: "\(library.localPairs.map(\.id).joined())|\(library.localStandingAsked)|\(library.rootURL?.path ?? "")|\(library.waitingForDrive)") {
            await library.refreshLocalStanding(library.localPairs)
        }
        .task { await library.watchKeptDrive() }       // each row's Sync Now comes and goes with the drive
    }

    private func take() {
        guard !closing, library.localFoldersSheetOpen, plan == nil, let waiting = library.localSyncPending else { return }
        library.localSyncPending = nil
        plan = waiting
    }

    private func when(_ stamp: Double) -> String {
        stamp > 0 ? Date(timeIntervalSince1970: stamp).formatted(date: .abbreviated, time: .shortened) : "never"
    }

    private func row(_ pair: LocalSync.Pair) -> some View {
        let standing = library.localStanding[pair.id]
        let running = library.localSyncRunning == pair.id
        // What it takes here: measured from the files. Not yet measured → the last figure written down; a copy
        // that can't be read → "size unknown" (never a made-up 0).
        let size: String = {
            if let standing {
                guard let files = standing.files, let bytes = standing.bytes else { return "size unknown" }
                return "\(files) file\(files == 1 ? "" : "s") · \(bytes.sizeString) on this iPhone"
            }
            return "\(pair.files) file\(pair.files == 1 ? "" : "s") · \(pair.bytes.sizeString)"
        }()
        let canSync = library.keptDriveConnected && !busy
            && (library.isLocalRoot || pair.driveName == library.rootURL?.lastPathComponent)
        return VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top, spacing: 12) {
                Image(systemName: "folder.fill").foregroundStyle(.tint)
                VStack(alignment: .leading, spacing: 3) {
                    Text(pair.name).font(.subheadline.weight(.semibold))
                    Text(pair.relative).font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                    Text(size + " · synced " + when(pair.lastSync)).font(.caption2).foregroundStyle(.secondary)
                }
                Spacer(minLength: 0)
                Menu {
                    Button(role: .destructive) {
                        desync = DesyncRequest(pairs: [pair])
                    } label: {
                        Label("De-sync from This iPhone…", systemImage: "iphone.slash")
                    }
                } label: {
                    Image(systemName: "ellipsis.circle").font(.title3)
                }
                .disabled(busy)
            }
            HStack(spacing: 8) {
                if running {
                    ProgressView(value: min(1, max(0, library.localSyncFraction)))
                    Text("\(Int((library.localSyncFraction * 100).rounded())) %").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                } else {
                    if let standing {
                        Label(library.keptDriveConnected ? standing.words : standing.words + " · drive not connected",
                              systemImage: library.keptDriveConnected ? standing.symbol : "externaldrive.badge.xmark")
                            .font(.caption).foregroundStyle(.secondary)
                    } else {
                        ProgressView().controlSize(.mini)
                        Text("Checking…").font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer(minLength: 4)
                    if canSync {
                        Button {
                            sync([pair])
                        } label: {
                            Text("Sync Now").font(.subheadline.weight(.semibold))
                        }
                        .buttonStyle(.borderedProminent)
                        .controlSize(.small)
                        .accessibilityLabel("Sync \(pair.name) now")
                    }
                }
            }
        }
        .padding(.vertical, 3)
    }
}
