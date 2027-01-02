import SwiftUI
import ImageIO
import CryptoKit
import AVFoundation
import AVKit
import UIKit

/// The **Astria.ai Browser**: every image the account has ever generated (across Edit, Create,
/// Extend and the Astria web UI), newest first, grouped by prompt. Tap to preview at full size;
/// tap Select to pick many. Any image can be saved into any folder on the drive — the last
/// destination is remembered and offered as a one-tap "Save to <folder>" next time. Read-only over
/// the network: it only lists and downloads; nothing is uploaded.
///
/// **Videos too** (those made in Videoza's AI Director, or on Astria's own site): a video is a tile with a
/// play mark, opens in a player, and is downloaded into a folder — named for what the file is by its own first
/// bytes (`AIExtend.videoEnding`), never by its address. On the way in it can be **made like another file**
/// (`MimicOptions`, `MediaMimic.swift`): Mimic All Metadata, and Make HDR.
///
/// Thumbnails are the full result images downsampled once and cached on disk
/// (`AstriaImageCache`), so a second visit is instant and scrolling never re-downloads.
struct AstriaBrowserView: View {
    @Environment(Library.self) private var library
    @Environment(\.dismiss) private var dismiss
    /// The folder the browser was opened from — the default destination when nothing is remembered.
    let currentFolder: URL

    @State private var prompts: [AIExtend.AstriaPrompt] = []
    @State private var tunes: [AIExtend.AstriaTune] = []
    @State private var loading = true
    @State private var note: String?
    @State private var selecting = false
    @State private var selected: Set<String> = []          // AstriaImageRef ids
    @State private var preview: AstriaImageRef?
    /// A video being looked at — the player, where it goes, and the two options for it.
    @State private var video: AstriaImageRef?
    @State private var pendingSave: [AstriaImageRef] = []   // waiting on the folder picker
    @State private var showFolderPicker = false
    @State private var saving: String?                      // progress line while saving
    @State private var savedNote: String?                   // completion alert
    @State private var showSettings = false
    /// Free-text search over past prompts: every word typed must appear in the prompt text or the
    /// model/tune name (case-insensitive, any order), so "beach sunset" finds "sunset on the beach".
    @State private var search = ""

    private let columns = [GridItem(.adaptive(minimum: 110), spacing: 3)]

    private var filteredPrompts: [AIExtend.AstriaPrompt] {
        let terms = search.lowercased().split(whereSeparator: { $0.isWhitespace }).map(String.init)
        guard !terms.isEmpty else { return prompts }
        return prompts.filter { p in
            let haystack = (p.text + " " + modelName(for: p)).lowercased()
            return terms.allSatisfy { haystack.contains($0) }
        }
    }

    /// Flat list of every image shown, in display order.
    private var refs: [AstriaImageRef] {
        filteredPrompts.flatMap { p in p.images.indices.map { AstriaImageRef(prompt: p, index: $0) } }
    }

    var body: some View {
        NavigationStack {
            Group {
                if !AIExtend.isConfigured {
                    ContentUnavailableView {
                        Label("No Astria API key", systemImage: "key")
                    } description: {
                        Text("Add your Astria API key in Settings to browse your past generations.")
                    } actions: {
                        Button("Open Settings") { showSettings = true }.buttonStyle(.borderedProminent)
                    }
                } else if loading && prompts.isEmpty {
                    ProgressView("Loading your Astria generations…")
                } else if prompts.isEmpty {
                    ContentUnavailableView {
                        Label("Nothing generated yet", systemImage: "wand.and.stars")
                    } description: {
                        Text(note ?? "Images you generate with Edit, Create or Extend with AI will show up here.")
                    } actions: {
                        Button("Reload") { Task { await load(force: true) } }.buttonStyle(.bordered)
                    }
                } else {
                    grid
                }
            }
            .navigationTitle(selecting ? "\(selected.count) selected" : "Astria.ai Browser")
            .navigationBarTitleDisplayMode(.inline)
            .searchable(text: $search, placement: .navigationBarDrawer(displayMode: .always), prompt: "Search prompts")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Done") { dismiss() }.disabled(saving != nil)
                }
                ToolbarItemGroup(placement: .primaryAction) {
                    if !prompts.isEmpty {
                        Button(selecting ? "Cancel" : "Select") {
                            selecting.toggle()
                            if !selecting { selected = [] }
                        }
                    }
                    Button { Task { await load(force: true) } } label: { Image(systemName: "arrow.clockwise") }
                        .disabled(loading)
                }
            }
            .safeAreaInset(edge: .bottom) { if selecting && !selected.isEmpty { selectionBar } }
            .overlay { if let saving { savingOverlay(saving) } }
            .sheet(item: $preview) { ref in
                AstriaImagePreview(ref: ref, modelName: modelName(for: ref.prompt),
                                   saved: library.astriaSavedImages[ref.url.absoluteString] != nil,
                                   lastFolder: library.astriaSaveFolder) { destination in
                    switch destination {
                    case .pick:
                        // The preview sheet is still dismissing; presenting the picker during that
                        // gets swallowed — defer past the transition.
                        pendingSave = [ref]
                        DispatchQueue.main.asyncAfter(deadline: .now() + 0.55) { showFolderPicker = true }
                    case .folder(let folder):
                        save([ref], to: folder)
                    }
                }
                .environment(library)
            }
            .sheet(item: $video) { ref in
                AstriaVideoSheet(ref: ref, modelName: modelName(for: ref.prompt),
                                 saved: library.astriaSavedImages[ref.url.absoluteString] != nil,
                                 folder: library.astriaSaveFolder ?? currentFolder) { folder, choice in
                    download(ref, to: folder, choice: choice)
                }
                .environment(library)
            }
            .sheet(isPresented: $showFolderPicker) {
                if let root = library.rootURL {
                    FolderPicker(root: root, confirmTitle: "Save Here",
                                 startAt: library.astriaSaveFolder ?? currentFolder) { dest in
                        let refs = pendingSave; pendingSave = []
                        save(refs, to: dest)
                    }
                    .environment(library)
                }
            }
            .sheet(isPresented: $showSettings, onDismiss: { Task { await load(force: true) } }) { SettingsView() }
            .alert("Saved", isPresented: Binding(get: { savedNote != nil }, set: { if !$0 { savedNote = nil } })) {
                Button("OK", role: .cancel) {}
            } message: { Text(savedNote ?? "") }
            .task { await load(force: false) }
        }
        .preferredColorScheme(.dark)
    }

    // MARK: - Grid

    private var grid: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 18, pinnedViews: []) {
                if let note {
                    Text(note).font(.footnote).foregroundStyle(.secondary).padding(.horizontal)
                }
                if !search.isEmpty {
                    let n = filteredPrompts.count
                    Text(n == 0 ? "No prompts match “\(search)”." : "\(n) prompt\(n == 1 ? "" : "s") match · \(refs.count) image\(refs.count == 1 ? "" : "s")")
                        .font(.footnote).foregroundStyle(.secondary).padding(.horizontal)
                }
                ForEach(filteredPrompts) { p in
                    if !p.images.isEmpty {
                        VStack(alignment: .leading, spacing: 6) {
                            promptHeader(p)
                            LazyVGrid(columns: columns, spacing: 3) {
                                ForEach(p.images.indices, id: \.self) { i in
                                    let ref = AstriaImageRef(prompt: p, index: i)
                                    AstriaThumbCell(ref: ref,
                                                    selecting: selecting,
                                                    selected: selected.contains(ref.id),
                                                    saved: library.astriaSavedImages[ref.url.absoluteString] != nil)
                                        .onTapGesture { tap(ref) }
                                        .contextMenu { contextMenu(for: ref) }
                                }
                            }
                        }
                    }
                }
                if loading { HStack { Spacer(); ProgressView(); Spacer() }.padding() }
            }
            .padding(.vertical, 8)
        }
    }

    private func promptHeader(_ p: AIExtend.AstriaPrompt) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 8) {
                Text(modelName(for: p)).font(.caption.weight(.semibold))
                if let d = p.createdAt {
                    Text(d.formatted(date: .abbreviated, time: .shortened)).font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                if selecting {
                    Button(allSelected(p) ? "Deselect All" : "Select All") { toggleAll(p) }
                        .font(.caption).buttonStyle(.bordered).controlSize(.mini)
                }
            }
            if !p.text.isEmpty {
                Text(p.text).font(.footnote).foregroundStyle(.secondary).lineLimit(2)
            }
        }
        .padding(.horizontal, 12)
    }

    @ViewBuilder
    private func contextMenu(for ref: AstriaImageRef) -> some View {
        if ref.isVideo {
            // (Where it goes, and the two options, are on the video's own sheet.)
            Button { DispatchQueue.main.async { video = ref } } label: {
                Label("Download Video…", systemImage: "square.and.arrow.down")
            }
        }
        if let last = library.astriaSaveFolder {
            Button { save([ref], to: last) } label: {
                Label("Save to “\(last.lastPathComponent)”", systemImage: "square.and.arrow.down")
            }
        }
        Button { pendingSave = [ref]; showFolderPicker = true } label: {
            Label("Save to Folder…", systemImage: "folder")
        }
        Button { UIPasteboard.general.string = ref.prompt.text } label: {
            Label("Copy Prompt", systemImage: "doc.on.doc")
        }
    }

    private var selectionBar: some View {
        HStack(spacing: 10) {
            if let last = library.astriaSaveFolder {
                Button { save(selectedRefs, to: last) } label: {
                    Label("Save to “\(last.lastPathComponent)”", systemImage: "square.and.arrow.down")
                        .lineLimit(1).frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent)
            }
            pickFolderButton(prominent: library.astriaSaveFolder == nil) {
                pendingSave = selectedRefs; showFolderPicker = true
            }
        }
        .padding(.horizontal, 12).padding(.vertical, 10)
        .background(.ultraThinMaterial)
        .disabled(saving != nil)
    }

    /// "Save to Folder…" — prominent only when there's no remembered folder to be the primary action.
    /// (A ternary between two button styles doesn't type-check, hence the branch.)
    @ViewBuilder
    private func pickFolderButton(prominent: Bool, action: @escaping () -> Void) -> some View {
        if prominent {
            Button(action: action) { Label("Save to Folder…", systemImage: "folder").frame(maxWidth: .infinity) }
                .buttonStyle(.borderedProminent)
        } else {
            Button(action: action) { Label("Save to Folder…", systemImage: "folder").frame(maxWidth: .infinity) }
                .buttonStyle(.bordered)
        }
    }

    private func savingOverlay(_ line: String) -> some View {
        VStack(spacing: 12) {
            ProgressView().tint(.white)
            Text(line).font(.callout.weight(.medium)).foregroundStyle(.white)
        }
        .padding(24)
        .background(.black.opacity(0.75), in: RoundedRectangle(cornerRadius: 16))
    }

    // MARK: - Selection

    private var selectedRefs: [AstriaImageRef] { refs.filter { selected.contains($0.id) } }
    private func allSelected(_ p: AIExtend.AstriaPrompt) -> Bool {
        p.images.indices.allSatisfy { selected.contains(AstriaImageRef(prompt: p, index: $0).id) }
    }
    private func toggleAll(_ p: AIExtend.AstriaPrompt) {
        let ids = p.images.indices.map { AstriaImageRef(prompt: p, index: $0).id }
        if allSelected(p) { ids.forEach { selected.remove($0) } } else { ids.forEach { selected.insert($0) } }
    }
    private func tap(_ ref: AstriaImageRef) {
        if selecting {
            if selected.contains(ref.id) { selected.remove(ref.id) } else { selected.insert(ref.id) }
        } else if ref.isVideo {
            video = ref
        } else {
            preview = ref
        }
    }

    private func modelName(for p: AIExtend.AstriaPrompt) -> String {
        AIExtend.modelName(forTune: p.tuneID, tunes: tunes)
    }

    // MARK: - Loading

    private func load(force: Bool) async {
        guard AIExtend.isConfigured else { loading = false; return }
        loading = true; note = nil
        tunes = await library.loadAITunes(force: force)      // cached ~2 min; names the tune each prompt ran on
        let p = await AIExtend.listPrompts()
        prompts = p
        loading = false
        if p.isEmpty {
            note = "Nothing came back from Astria. Check your API key in Settings, or pull to reload once you're back online."
        }
    }

    // MARK: - Saving

    /// Downloads each image (full size, validated) and writes it into `folder` with the prompt's
    /// date and provenance. Runs the downloads + file writes off the main actor; the folder is
    /// remembered as the next default. Images already saved are saved again only if the user
    /// explicitly picked them (the badge tells them).
    private func save(_ refs: [AstriaImageRef], to folder: URL) {
        guard !refs.isEmpty, saving == nil else { return }
        library.setAstriaSaveFolder(folder)
        let lib = library
        Task {
            var savedCount = 0, failed = 0
            for (n, ref) in refs.enumerated() {
                saving = "Saving \(n + 1) of \(refs.count) to “\(folder.lastPathComponent)”…"
                let url = ref.url, text = ref.prompt.text, date = ref.prompt.createdAt
                let model = modelName(for: ref.prompt)
                let isVideo = ref.isVideo
                let dest: URL? = await Task.detached(priority: .userInitiated) { () -> URL? in
                    if isVideo {
                        // (As Astria made it. One at a time, from its own sheet, it can be made like another file.)
                        guard let temp = await AIExtend.downloadVideo(url) else { return nil }
                        return AIExtend.placeVideo(temp, in: folder, prompt: text)
                    }
                    guard let data = await AstriaImageCache.fullImage(for: url) else {
                        // (Not a picture after all: a video whose entry didn't say so is saved as the video it is.)
                        guard await AstriaImageCache.looksLikeVideo(url) == true, let temp = await AIExtend.downloadVideo(url) else { return nil }
                        return AIExtend.placeVideo(temp, in: folder, prompt: text)
                    }
                    return await AIExtend.saveGeneratedToFolder(data, in: folder, model: model, prompt: text,
                                                          date: date, intoAISubfolder: false)
                }.value
                if let dest {
                    savedCount += 1
                    lib.markAIGenerated(dest, model: model, prompt: text)
                    lib.markAstriaImageSaved(url, as: dest)
                    lib.copyTagsFromAstriaPrompt(ref.prompt.id, to: dest)   // an edit started here: the photo's tags
                } else {
                    failed += 1
                }
            }
            saving = nil
            if savedCount > 0 { lib.contentDidChange(under: folder) }
            selected = []; selecting = false
            savedNote = failed == 0
                ? "\(savedCount) item\(savedCount == 1 ? "" : "s") saved to “\(folder.lastPathComponent)”."
                : "\(savedCount) saved to “\(folder.lastPathComponent)”; \(failed) couldn’t be downloaded — try again in a moment."
        }
    }

    /// Downloads one video into `folder` and, when asked, makes it like another file (`choice`). The video is
    /// in its folder first — as Astria made it — and the rest is done to it there, as an activity that says how
    /// it went; whatever can't be done leaves it as it arrived.
    private func download(_ ref: AstriaImageRef, to folder: URL, choice: MimicChoice) {
        guard saving == nil else {
            library.showToast("Another save is under way — download the video when it has finished.")
            return
        }
        library.setAstriaSaveFolder(folder)
        let lib = library
        let url = ref.url, text = ref.prompt.text, date = ref.prompt.createdAt, promptID = ref.prompt.id
        let model = modelName(for: ref.prompt)
        Task {
            saving = "Downloading the video to “\(folder.lastPathComponent)”…"
            let hold = BackgroundTaskHolder()
            hold.begin(name: "Astria video")
            let placed: URL? = await Task.detached(priority: .userInitiated) { () -> URL? in
                guard let temp = await AIExtend.downloadVideo(url) else { return nil }
                return AIExtend.placeVideo(temp, in: folder, prompt: text)
            }.value
            hold.end()
            saving = nil
            guard let placed else {
                lib.postNotice("Astria.ai Browser", "The video couldn’t be downloaded. What Astria lists there may not be a video an iPhone opens, or the connection dropped — try again in a moment.")
                return
            }
            lib.markAIGenerated(placed, model: model, prompt: text)
            lib.markAstriaImageSaved(url, as: placed)
            lib.copyTagsFromAstriaPrompt(promptID, to: placed)
            lib.contentDidChange(under: folder)
            // What is written inside it: the other file's details when mimicking; otherwise when it was made
            // and that it is AI-made, as a saved picture is marked (the video's own data is not touched).
            let words = text.trimmingCharacters(in: .whitespacesAndNewlines)
            let stamp = MediaMimic.Stamp(date: date, comment: words.isEmpty ? "AI-generated" : "AI-generated · Prompt: \(words)",
                                         software: model.isEmpty ? "PhotoBrowser AI" : "PhotoBrowser AI — \(model)")
            let outcome = await lib.applyMimic(choice, stamp: stamp, to: placed)
            if outcome.file.path != placed.path { lib.markAstriaImageSaved(url, as: outcome.file) }
            if choice.isActive, let problem = outcome.problem {
                lib.postNotice("Saved, but Not Changed", "“\(placed.lastPathComponent)” is saved. " + problem)
            } else {
                var done = "Saved “\(outcome.file.lastPathComponent)” to “\(folder.lastPathComponent)”"
                if choice.isActive, choice.mimic { done += " — its details copied" }
                if outcome.madeHDR { done += choice.mimic ? ", made HDR" : " — made HDR" }
                lib.showToast(done)
                if let note = outcome.note { lib.postNotice("Saved", note) }
            }
        }
    }
}

/// One image of one prompt — the unit the browser selects, previews and saves.
struct AstriaImageRef: Identifiable, Hashable {
    let prompt: AIExtend.AstriaPrompt
    let index: Int
    var url: URL { prompt.images[index] }
    var id: String { "\(prompt.id):\(index)" }
    /// What Astria says the entry is, or its address does ("video" / "image"; "" when neither tells).
    var kind: String { index < prompt.kinds.count ? prompt.kinds[index] : "" }
    /// Astria lists a prompt's video among its `images`: told by what it says of the entry, else its address —
    /// or, for an entry that says nothing, found out when its tile was drawn (`AstriaImageCache.noteVideo`).
    var isVideo: Bool { kind == "video" || (kind.isEmpty && AstriaImageCache.isKnownVideo(url)) }
}

/// Where the preview's Save should go.
enum AstriaSaveDestination {
    case pick                 // open the folder picker
    case folder(URL)          // the remembered folder
}

// MARK: - Cells

private struct AstriaThumbCell: View {
    let ref: AstriaImageRef
    let selecting: Bool
    let selected: Bool
    let saved: Bool
    @State private var image: UIImage?
    /// Looked for and not had (a video whose first frame couldn't be read): a mark instead of a spinner.
    @State private var failed = false
    @State private var isVideo = false

    var body: some View {
        Color.clear
            .aspectRatio(1, contentMode: .fit)
            .overlay {
                if let image {
                    Image(uiImage: image).resizable().scaledToFill()
                } else if failed {
                    Rectangle().fill(.quaternary).overlay { Image(systemName: isVideo ? "film" : "photo").foregroundStyle(.secondary) }
                } else {
                    Rectangle().fill(.quaternary).overlay { ProgressView().controlSize(.small) }
                }
            }
            .clipped()
            .overlay(alignment: .bottomTrailing) {
                if isVideo {
                    Image(systemName: "play.fill")
                        .font(.caption2).foregroundStyle(.white)
                        .padding(5)
                        .background(.black.opacity(0.55), in: Circle())
                        .padding(4)
                        .accessibilityLabel("Video")
                }
            }
            .overlay(alignment: .topTrailing) {
                if selecting {
                    Image(systemName: selected ? "checkmark.circle.fill" : "circle")
                        .font(.title3)
                        .foregroundStyle(selected ? Color.accentColor : .white)
                        .shadow(radius: 2)
                        .padding(6)
                }
            }
            .overlay(alignment: .bottomLeading) {
                if saved {
                    Image(systemName: "checkmark.seal.fill")
                        .font(.caption).foregroundStyle(.green)
                        .padding(4)
                        .background(.black.opacity(0.45), in: Circle())
                        .padding(4)
                        .accessibilityLabel("Saved to the drive")
                }
            }
            .overlay { if selecting && selected { Color.accentColor.opacity(0.25) } }
            .contentShape(Rectangle())
            .task(id: ref.id) {
                isVideo = ref.isVideo
                guard image == nil else { return }
                // An entry that doesn't say what it is: its first bytes do (asked before anything is fetched —
                // a video taken for a picture would be downloaded whole, several times, to find that out).
                if !isVideo, ref.kind.isEmpty, await AstriaImageCache.looksLikeVideo(ref.url) == true { isVideo = true }
                if isVideo {
                    image = await AstriaImageCache.poster(for: ref.url)
                } else {
                    image = await AstriaImageCache.thumbnail(for: ref.url)
                    // Called a picture by its address, and isn't one: a video, if its first bytes say so.
                    if image == nil, !Task.isCancelled, await AstriaImageCache.looksLikeVideo(ref.url) == true {
                        isVideo = true
                        image = await AstriaImageCache.poster(for: ref.url)
                    }
                }
                if image == nil, !Task.isCancelled { failed = true }
            }
    }
}

/// One generated **video**: played from Astria, and downloaded into a folder — as it is, or made like another
/// file on the way in (Mimic All Metadata, Make HDR). The download itself is the browser's (`onDownload`).
private struct AstriaVideoSheet: View {
    @Environment(Library.self) private var library
    @Environment(\.dismiss) private var dismiss
    let ref: AstriaImageRef
    let modelName: String
    let saved: Bool
    let onDownload: (URL, MimicChoice) -> Void
    @State private var folder: URL
    @State private var choosing = false
    @State private var player = AVPlayer()
    @State private var mimic = MimicModel()

    init(ref: AstriaImageRef, modelName: String, saved: Bool, folder: URL, onDownload: @escaping (URL, MimicChoice) -> Void) {
        self.ref = ref
        self.modelName = modelName
        self.saved = saved
        self.onDownload = onDownload
        _folder = State(initialValue: folder)
    }

    private func name(_ url: URL) -> String {
        guard let root = library.rootURL, url.standardizedFileURL.path != root.standardizedFileURL.path else {
            return library.rootName.isEmpty ? url.lastPathComponent : library.rootName
        }
        return url.lastPathComponent
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    VideoPlayer(player: player)
                        .frame(height: 300)
                        .listRowInsets(EdgeInsets())
                    HStack {
                        Text(modelName).font(.caption.weight(.semibold))
                        if let made = ref.prompt.createdAt {
                            Text(made.formatted(date: .abbreviated, time: .shortened)).font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer()
                        if saved { Label("On the drive", systemImage: "checkmark.seal.fill").font(.caption).foregroundStyle(.green) }
                    }
                    if !ref.prompt.text.isEmpty {
                        Text(ref.prompt.text).font(.footnote).foregroundStyle(.secondary).lineLimit(6).textSelection(.enabled)
                    }
                }
                Section("Download into") {
                    LabeledContent("Folder", value: name(folder))
                    Button { choosing = true } label: { Label("Choose Another Folder…", systemImage: "folder") }
                        .sheet(isPresented: $choosing) {
                            if let root = library.rootURL {
                                FolderPicker(root: root, confirmTitle: "Download Here", startAt: folder) { picked in
                                    folder = picked
                                    choosing = false
                                }
                                .environment(library)
                            }
                        }
                }
                MimicOptions(model: mimic, startAt: folder)
            }
            .navigationTitle("Astria Video")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Download") {
                        let choice = mimic.choice, into = folder
                        player.pause()
                        dismiss()
                        // (After this sheet has gone: the browser's own progress is shown over the grid.)
                        DispatchQueue.main.asyncAfter(deadline: .now() + 0.45) { onDownload(into, choice) }
                    }
                    .disabled(mimic.waitingFor != nil)
                }
            }
            .onAppear {
                // (Streamed for looking at; saying who is asking, as every fetch of a result does.)
                let asset = AVURLAsset(url: ref.url, options: [AVURLAssetHTTPUserAgentKey: "PhotoBrowser/1.0 (iOS; Astria client)"])
                player.replaceCurrentItem(with: AVPlayerItem(asset: asset))
            }
            .onDisappear { player.pause(); player.replaceCurrentItem(with: nil) }
        }
        .preferredColorScheme(.dark)
    }
}

/// Full-size preview of one generated image, with its prompt and a Save action.
private struct AstriaImagePreview: View {
    @Environment(\.dismiss) private var dismiss
    let ref: AstriaImageRef
    let modelName: String
    let saved: Bool
    let lastFolder: URL?
    let onSave: (AstriaSaveDestination) -> Void
    @State private var image: UIImage?
    @State private var failed = false

    var body: some View {
        NavigationStack {
            VStack(spacing: 12) {
                ZStack {
                    if let image {
                        Image(uiImage: image).resizable().scaledToFit()
                    } else if failed {
                        ContentUnavailableView("Couldn’t load this image", systemImage: "exclamationmark.triangle")
                    } else {
                        ProgressView()
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                VStack(alignment: .leading, spacing: 4) {
                    HStack {
                        Text(modelName).font(.caption.weight(.semibold))
                        if let d = ref.prompt.createdAt {
                            Text(d.formatted(date: .abbreviated, time: .shortened)).font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer()
                        if saved { Label("On the drive", systemImage: "checkmark.seal.fill").font(.caption).foregroundStyle(.green) }
                    }
                    if !ref.prompt.text.isEmpty {
                        ScrollView { Text(ref.prompt.text).font(.footnote).foregroundStyle(.secondary) }
                            .frame(maxHeight: 90)
                    }
                }
                .padding(.horizontal)
                HStack(spacing: 10) {
                    if let lastFolder {
                        Button { onSave(.folder(lastFolder)); dismiss() } label: {
                            Label("Save to “\(lastFolder.lastPathComponent)”", systemImage: "square.and.arrow.down")
                                .lineLimit(1).frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.borderedProminent)
                        Button { onSave(.pick); dismiss() } label: {
                            Label("Save to Folder…", systemImage: "folder").frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.bordered)
                    } else {
                        Button { onSave(.pick); dismiss() } label: {
                            Label("Save to Folder…", systemImage: "folder").frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.borderedProminent)
                    }
                }
                .padding([.horizontal, .bottom])
            }
            .navigationTitle("Astria Image")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() } }
                ToolbarItem(placement: .primaryAction) {
                    Button { UIPasteboard.general.string = ref.prompt.text } label: { Image(systemName: "doc.on.doc") }
                        .disabled(ref.prompt.text.isEmpty)
                }
            }
            .task {
                let url = ref.url
                let ui = await Task.detached(priority: .userInitiated) { () -> UIImage? in
                    guard let data = await AstriaImageCache.fullImage(for: url) else { return nil }
                    return AstriaImageCache.decode(data, maxPixel: 2200)
                }.value
                if let ui { image = ui } else { failed = true }
            }
        }
        .preferredColorScheme(.dark)
    }
}

// MARK: - Cache

/// Thumbnails and full images for the Astria browser. Everything is `nonisolated` — downloads,
/// ImageIO decodes and the disk cache must stay off the main actor. Thumbnails (≤ 480 px JPEG) are
/// kept in Caches/`astriaThumbs`, keyed by the SHA-256 of the image URL (result URLs are stable per
/// image), plus an in-memory `NSCache` so scrolling back is free. Full images are cached in memory
/// only (a handful, by cost) — saving pulls them once.
nonisolated enum AstriaImageCache {
    private static let memoryThumbs: NSCache<NSString, UIImage> = {
        let c = NSCache<NSString, UIImage>(); c.countLimit = 600; return c
    }()
    private static let memoryFull: NSCache<NSString, NSData> = {
        let c = NSCache<NSString, NSData>(); c.totalCostLimit = 160 * 1024 * 1024; return c
    }()
    static let thumbSide: CGFloat = 480

    static var directory: URL {
        let caches = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
        return caches.appendingPathComponent("astriaThumbs", isDirectory: true)
    }

    private static func key(_ url: URL) -> String {
        SHA256.hash(data: Data(url.absoluteString.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    /// A display thumbnail: memory → disk → download + downsample (then written back to disk).
    static func thumbnail(for url: URL) async -> UIImage? {
        let k = key(url)
        if let hit = memoryThumbs.object(forKey: k as NSString) { return hit }
        let file = directory.appendingPathComponent(k).appendingPathExtension("jpg")
        let fromDisk: UIImage? = await Task.detached(priority: .utility) {
            guard let d = try? Data(contentsOf: file), let ui = decode(d, maxPixel: thumbSide) else { return nil }
            return ui
        }.value
        if let fromDisk { memoryThumbs.setObject(fromDisk, forKey: k as NSString); return fromDisk }
        guard let data = await fullImage(for: url) else { return nil }
        let made: UIImage? = await Task.detached(priority: .utility) {
            guard let ui = decode(data, maxPixel: thumbSide) else { return nil }
            try? DriveWriter.createDirectory(at: directory)
            if let jpeg = ui.jpegData(compressionQuality: 0.82) { try? jpeg.write(to: file, options: .atomic) }
            return ui
        }.value
        if let made { memoryThumbs.setObject(made, forKey: k as NSString) }
        return made
    }

    /// Entries that didn't say what they are and turned out to be videos. Remembered across launches by the
    /// poster kept for them (a video's poster has its own file — never the file a picture's thumbnail uses, or
    /// a video found once would pass for a picture ever after).
    private static let knownVideos: NSCache<NSString, NSNumber> = {
        let c = NSCache<NSString, NSNumber>(); c.countLimit = 4000; return c
    }()
    private static func posterFile(_ url: URL) -> URL { directory.appendingPathComponent(key(url) + ".video.jpg") }
    static func noteVideo(_ url: URL) { knownVideos.setObject(1, forKey: url.absoluteString as NSString) }
    static func isKnownVideo(_ url: URL) -> Bool {
        let k = url.absoluteString as NSString
        if let known = knownVideos.object(forKey: k) { return known.boolValue }
        let found = FileManager.default.fileExists(atPath: posterFile(url).path)
        knownVideos.setObject(found ? 1 : 0, forKey: k)
        return found
    }

    /// Whether an entry is a video, found out **from its first bytes** (a few dozen of them — not the file).
    /// nil when it couldn't be asked.
    static func looksLikeVideo(_ url: URL) async -> Bool? {
        guard let head = await AIExtend.leadingBytes(of: url) else { return nil }
        let video = AIExtend.videoEnding(ofLeading: head) != nil
        if video { noteVideo(url) }
        return video
    }

    /// A **video's** first frame as a thumbnail: memory → disk → read from the video where it is (only as much
    /// of it as a frame needs) and written back to disk. nil when no frame could be read.
    static func poster(for url: URL) async -> UIImage? {
        let k = key(url) + ".video"
        if let hit = memoryThumbs.object(forKey: k as NSString) { return hit }
        let file = posterFile(url)
        let fromDisk: UIImage? = await Task.detached(priority: .utility) {
            guard let d = try? Data(contentsOf: file), let ui = decode(d, maxPixel: thumbSide) else { return nil }
            return ui
        }.value
        if let fromDisk { memoryThumbs.setObject(fromDisk, forKey: k as NSString); return fromDisk }
        let made: UIImage? = await Task.detached(priority: .utility) { () -> UIImage? in
            let asset = AVURLAsset(url: url, options: [AVURLAssetHTTPUserAgentKey: "PhotoBrowser/1.0 (iOS; Astria client)"])
            let generator = AVAssetImageGenerator(asset: asset)
            generator.appliesPreferredTrackTransform = true
            generator.maximumSize = CGSize(width: thumbSide, height: thumbSide)
            guard let frame = try? await generator.image(at: .zero).image else { return nil }
            let ui = UIImage(cgImage: frame)
            try? DriveWriter.createDirectory(at: directory)
            if let jpeg = ui.jpegData(compressionQuality: 0.82) { try? jpeg.write(to: file, options: .atomic) }
            return ui
        }.value
        if let made { memoryThumbs.setObject(made, forKey: k as NSString) }
        return made
    }

    /// The full result image bytes (validated by the shared downloader; retried on transient errors).
    static func fullImage(for url: URL) async -> Data? {
        let k = url.absoluteString as NSString
        if let hit = memoryFull.object(forKey: k) { return hit as Data }
        guard let data = await AIExtend.downloadImage(url) else { return nil }
        memoryFull.setObject(data as NSData, forKey: k, cost: data.count)
        return data
    }

    /// ImageIO downsample to `maxPixel` on the long side, fully decoded (no main-thread work at draw).
    static func decode(_ data: Data, maxPixel: CGFloat) -> UIImage? {
        guard let src = CGImageSourceCreateWithData(data as CFData, nil) else { return nil }
        let opts: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceShouldCacheImmediately: true,
            kCGImageSourceThumbnailMaxPixelSize: maxPixel]
        guard let cg = CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary) else { return nil }
        return UIImage(cgImage: cg)
    }
}
