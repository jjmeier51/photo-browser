import SwiftUI
import UIKit

/// "Download from SimpCity…" on a person's folder: paste a thread address and download its goonbox and
/// pixhost photos and — unless Photos only is chosen — its turbo videos and the videos its posts link on
/// pixeldrain, gofile, cyberdrop, bunkr, filester and fileditch, into the folder's "simpcity" subfolder (see
/// `SimpCityDownloader`). The screen shows the downloader's own browser — log in to SimpCity there once, and
/// answer a "you're human?" check there if a site asks. "Hide" leaves the run going in the background (its
/// progress is at the bottom of the app like any download); a person folder downloaded before offers
/// "Get New", which reads the thread from the last page it reached.
///
/// **Options** (what Photo Browser for Mac's downloader has): what to download — everything, photos only or
/// videos only; a smallest file size; and the Tags line — tags put on by the posts' words, with Get Tags for
/// what was downloaded before. The thread and the Tags line are the folder's, shared with the Mac through
/// the drive (`SimpCityThreads`): what either app was given for this folder is offered here.
struct SimpCityImportView: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(Library.self) private var library
    /// The person's folder (opened from inside its "simpcity" folder, that folder's parent).
    let personFolder: URL
    /// The thread to open with (from the SimpCity Threads list) — else the folder's last.
    var preset: String? = nil
    let onFinished: () -> Void

    @State private var thread = ""
    @State private var full = false
    @State private var readBefore = false
    /// The folder's threads on the shared list (several: each is offered in the address's menu).
    @State private var known: [SimpCityThreads.Row] = []
    @State private var tags = ""
    @State private var tagsAsRead = ""
    @State private var showOptions = false
    @AppStorage("photoBrowser.simpCityKinds") private var kindsRaw = ""
    @AppStorage("photoBrowser.simpCityVideos") private var videosBefore = true     // (the old "Download videos" switch)
    @AppStorage("photoBrowser.simpCityMinMB") private var minMB = 0

    private static let sizes = [0, 1, 2, 5, 10, 25, 50, 100, 250, 500, 1000]

    private var downloader: SimpCityDownloader { SimpCityDownloader.shared }
    private var base: String? { SimpCity.threadBase(thread) }
    /// (Compared by path: the same folder reached another way must not read as someone else's download.)
    private var mine: Bool { downloader.person?.standardizedFileURL.path == personFolder.standardizedFileURL.path }
    private var otherRun: Bool { downloader.running && !mine }
    private var kinds: SimpCity.Kinds { SimpCity.Kinds(rawValue: kindsRaw) ?? (videosBefore ? .all : .photos) }
    private var hasTags: Bool { !SimpCity.tagWords(tags).isEmpty }

    private var optionsLine: String {
        var parts = [kinds.title]
        if minMB > 0 { parts.append("\(minMB) MB and up") }
        let n = SimpCity.tagWords(tags).count
        if n > 0 { parts.append("\(n) tag\(n == 1 ? "" : "s") by words") }
        return parts.joined(separator: " · ")
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                VStack(alignment: .leading, spacing: 10) {
                    HStack(spacing: 8) {
                        TextField("https://simpcity.cr/threads/…", text: $thread)
                            .textInputAutocapitalization(.never).autocorrectionDisabled()
                            .keyboardType(.URL).textFieldStyle(.roundedBorder)
                            .disabled(downloader.running)
                        if known.count > 1 {
                            Menu {
                                ForEach(known) { row in
                                    Button(row.title.isEmpty ? row.url : row.title) { thread = row.url }
                                }
                            } label: {
                                Image(systemName: "chevron.down.circle")
                            }
                            .disabled(downloader.running)
                            .accessibilityLabel("This folder's threads")
                        }
                    }
                    DisclosureGroup(isExpanded: $showOptions) {
                        VStack(alignment: .leading, spacing: 10) {
                            Picker("Download", selection: Binding(get: { kinds }, set: { kindsRaw = $0.rawValue })) {
                                ForEach(SimpCity.Kinds.allCases) { Text($0.title).tag($0) }
                            }
                            .pickerStyle(.segmented)
                            HStack {
                                Text("Smallest file")
                                Spacer()
                                Picker("Smallest file", selection: $minMB) {
                                    ForEach(Self.sizes, id: \.self) { Text($0 == 0 ? "Any size" : "\($0) MB").tag($0) }
                                    if !Self.sizes.contains(minMB) { Text("\(minMB) MB").tag(minMB) }
                                }
                                .labelsHidden()
                            }
                            TextField("Tags by the posts’ words — beach, gym, red dress", text: $tags)
                                .textInputAutocapitalization(.never).autocorrectionDisabled()
                                .textFieldStyle(.roundedBorder)
                                .submitLabel(.done)
                                .onSubmit { shareTags() }
                            Text("Each tag is also the word looked for. A download gets the tag when its post says the word — in a post with several links, near that link. What’s left out by Photos only, Videos only or the smallest size is noted, and a later run gets it.")
                                .font(.caption2).foregroundStyle(.secondary)
                            Toggle("Read every page again", isOn: $full)
                                .disabled(!readBefore)
                        }
                        .font(.subheadline)
                        .padding(.top, 6)
                        .disabled(downloader.running)
                    } label: {
                        VStack(alignment: .leading, spacing: 1) {
                            Text("Options").font(.subheadline.weight(.semibold))
                            Text(optionsLine).font(.caption).foregroundStyle(.secondary)
                        }
                    }
                    if downloader.running, downloader.total > 0 {
                        ProgressView(value: Double(downloader.done), total: Double(downloader.total))
                    }
                    Text(statusLine)
                        .font(.footnote).foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .padding()
                Divider()
                SimpCityWebHost()
            }
            .navigationTitle("SimpCity")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(downloader.running ? "Hide" : "Close") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    if downloader.running {
                        Button("Stop", role: .destructive) { downloader.stop() }
                    } else {
                        Button(readBefore ? "Get New" : "Download") { start() }
                            .fontWeight(.semibold)
                            .disabled(base == nil)
                    }
                }
                ToolbarItemGroup(placement: .bottomBar) {
                    Button("Log In") { downloader.main.load(SimpCityDownloader.loginURL) }
                    Spacer()
                    Button("Get Tags") { start(tagsOnly: true) }
                        .disabled(base == nil || downloader.running || !readBefore || !hasTags)
                        .accessibilityHint("Tags what was downloaded before by the posts' words. Nothing is downloaded.")
                    Spacer()
                    Button("Thread") {
                        if let base, let url = URL(string: base) { downloader.main.load(url) }
                    }
                    .disabled(base == nil || downloader.running)
                }
            }
            .onAppear { downloader.showing = true }
            .onDisappear {
                downloader.showing = false
                shareTags()
            }
            .task {
                let person = personFolder, root = library.rootURL
                let (last, shared) = await Task.detached(priority: .userInitiated) {
                    (SimpCityDownloader.lastThread(in: person), root.map { SimpCityThreads.opening(person: person, root: $0) })
                }.value
                readBefore = last != nil
                known = shared?.rows ?? []
                // The thread asked for, else the one this folder's record read last, else the one the Mac was given.
                if thread.isEmpty { thread = preset ?? last ?? shared?.last ?? "" }
                if tags.isEmpty, let line = shared?.tags {
                    tags = line
                    tagsAsRead = line
                }
                if !downloader.running {
                    downloader.main.load(URL(string: base ?? "https://simpcity.cr/") ?? SimpCityDownloader.loginURL)
                }
            }
        }
    }

    private var statusLine: String {
        if otherRun { return "A SimpCity download for “\(downloader.person?.lastPathComponent ?? "")” is running — this one can start when it’s done." }
        if downloader.running || !downloader.status.isEmpty, mine { return downloader.status }
        return "Saves into “\(personFolder.lastPathComponent)/\(SimpCity.folderName)”, tagged “\(SimpCity.tag)”. Videos come from turbo and the posts’ pixeldrain, gofile, cyberdrop, bunkr, filester and fileditch links — each video once, wherever it’s posted, and not again if it’s already in this folder. Log in to SimpCity below if you haven’t; if a site asks whether you’re human, answer it below."
    }

    /// The Tags line into the list shared with the Mac, when it was changed here.
    private func shareTags() {
        guard tags != tagsAsRead, let root = library.rootURL, let folder = FolderLinks.relative(personFolder, root: root) else { return }
        let line = tags
        tagsAsRead = line
        Task.detached(priority: .utility) { SimpCityThreads.setTags(line, folder: folder, root: root) }
    }

    private func start(tagsOnly: Bool = false) {
        guard let base, !downloader.running else { return }
        thread = base
        tagsAsRead = tags                       // (`start` shares the line itself)
        downloader.start(person: personFolder, thread: base, full: full, kinds: kinds, minMB: minMB, tags: tags,
                         tagsOnly: tagsOnly, library: library)
        if !tagsOnly { readBefore = true }
        onFinished()
    }
}

/// Hosts the downloader's main web view while the screen is up; it goes back behind the app (and a
/// run carries on) when the screen closes.
private struct SimpCityWebHost: UIViewRepresentable {
    func makeUIView(context: Context) -> UIView {
        let host = UIView()
        host.backgroundColor = .systemBackground
        SimpCityDownloader.shared.main.present(in: host)
        return host
    }

    func updateUIView(_ uiView: UIView, context: Context) {}

    static func dismantleUIView(_ uiView: UIView, coordinator: ()) {
        SimpCityDownloader.shared.main.retire()
    }
}
