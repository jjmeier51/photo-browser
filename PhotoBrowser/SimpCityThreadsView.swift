import SwiftUI
import UIKit

/// **SimpCity Threads** — the list shared with Photo Browser for Mac (`SimpCityThreads`): every person's folder
/// that has a thread, the thread's title, the last page read and when. Tap one to open the downloader on that
/// folder with the thread filled in ("Get New"); swipe one off the list (its folder, files and download record
/// are not touched — and it comes off on the Mac too); add a thread for the folder the list was opened from;
/// or **Find Threads on the Drive**, which reads every folder's own download record into the list — how
/// folders downloaded before the list existed get on it.
///
/// Opened from a folder's download menu. Everything read or written here is the drive's one small file, off
/// the main actor.
struct SimpCityThreadsView: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL
    @Environment(Library.self) private var library
    /// The folder the list was opened from — the one "Add Thread…" is for (nil at the top of the drive).
    let here: URL?

    @State private var rows: [SimpCityThreads.Row] = []
    @State private var loaded = false
    @State private var search = ""
    @State private var opened: Opened?
    @State private var adding = false
    @State private var newThread = ""
    @State private var finding = false
    @State private var note: String?

    private struct Opened: Identifiable {
        let folder: URL
        let thread: String
        var id: String { folder.path + "\n" + thread }
    }

    private var shown: [SimpCityThreads.Row] {
        let words = search.lowercased().split(separator: " ")
        guard !words.isEmpty else { return rows }
        return rows.filter { row in
            let hay = "\(row.folder) \(row.title) \(row.url)".lowercased()
            return words.allSatisfy { hay.contains($0) }
        }
    }

    /// The person folder "Add Thread…" is for: the folder the list was opened from (its parent, from inside a
    /// "simpcity" folder).
    private var person: URL? {
        guard let here, let root = library.rootURL, let rel = FolderLinks.relative(here, root: root), !rel.isEmpty else { return nil }
        return here.lastPathComponent.lowercased() == SimpCity.folderName ? here.deletingLastPathComponent() : here
    }

    var body: some View {
        NavigationStack {
            List {
                if let note {
                    Section { Text(note).font(.footnote).foregroundStyle(.secondary) }
                }
                if loaded, rows.isEmpty {
                    Section {
                        Text("No threads yet. Download from SimpCity on a person’s folder and its thread is listed here — or use Find Threads on the Drive for the folders downloaded before.")
                            .font(.subheadline).foregroundStyle(.secondary)
                    }
                } else if loaded, shown.isEmpty {
                    Section { Text("Nothing matches “\(search)”.").foregroundStyle(.secondary) }
                }
                Section {
                    ForEach(shown) { row in
                        Button { open(row) } label: { label(row) }
                            .buttonStyle(.plain)
                            .swipeActions(edge: .trailing) {
                                Button("Remove") { remove(row) }.tint(.orange)
                            }
                            .contextMenu {
                                Button { open(row) } label: { Label("Get New…", systemImage: "arrow.down.circle") }
                                Button { UIPasteboard.general.string = row.url; library.showToast("The thread’s address is copied.") } label: {
                                    Label("Copy Address", systemImage: "doc.on.doc")
                                }
                                if let url = URL(string: row.url) {
                                    Button { openURL(url) } label: { Label("Open in Safari", systemImage: "safari") }
                                }
                                Button { show(row) } label: { Label("Show Folder", systemImage: "folder") }
                                Button(role: .destructive) { remove(row) } label: { Label("Remove from List", systemImage: "minus.circle") }
                            }
                    }
                } footer: {
                    if loaded, !rows.isEmpty {
                        Text("Shared with Photo Browser for Mac through the drive: a thread added on either shows on both. Only addresses, titles and page counts are kept. Removing one takes it off the list — the folder and its files stay.")
                    }
                }
            }
            .overlay { if !loaded { ProgressView() } }
            .searchable(text: $search, prompt: "Folders, titles and addresses")
            .navigationTitle("SimpCity Threads")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Done") { dismiss() } }
                ToolbarItem(placement: .primaryAction) {
                    Menu {
                        if let person {
                            Button {
                                newThread = ""
                                // (a beat after the menu closes: presenting straight from a Menu button can be swallowed)
                                DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { adding = true }
                            } label: {
                                Label("Add Thread for “\(person.lastPathComponent)”…", systemImage: "plus")
                            }
                        }
                        Button { find() } label: { Label("Find Threads on the Drive", systemImage: "magnifyingglass") }
                            .disabled(finding)
                    } label: {
                        if finding { ProgressView() } else { Image(systemName: "ellipsis.circle") }
                    }
                }
            }
            .alert("Add Thread", isPresented: $adding) {
                TextField("https://simpcity.cr/threads/…", text: $newThread)
                    .textInputAutocapitalization(.never).autocorrectionDisabled().keyboardType(.URL)
                Button("Add") { add() }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text("The SimpCity thread for “\(person?.lastPathComponent ?? "")”. It’s offered the next time either app downloads into that folder.")
            }
            .fullScreenCover(item: $opened, onDismiss: { Task { await reload() } }) { target in
                SimpCityImportView(personFolder: target.folder, preset: target.thread) {}
            }
            .task { await reload() }
        }
    }

    private func label(_ row: SimpCityThreads.Row) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(row.name).font(.subheadline.weight(.semibold))
            Text(row.title.isEmpty ? row.url : row.title)
                .font(.footnote).foregroundStyle(.secondary).lineLimit(2)
            Text(detail(row)).font(.caption2).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
        .accessibilityHint("Opens the downloader on this folder")
    }

    private func detail(_ row: SimpCityThreads.Row) -> String {
        var parts: [String] = []
        if row.pages > 0 { parts.append("\(row.pages) page\(row.pages == 1 ? "" : "s") read") }
        parts.append(row.read > 0 ? "last read " + Date(timeIntervalSince1970: row.read).formatted(date: .abbreviated, time: .omitted)
                                  : "not read yet")
        let parent = (row.folder as NSString).deletingLastPathComponent
        if !parent.isEmpty { parts.append(parent) }
        return parts.joined(separator: " · ")
    }

    private func folderURL(_ row: SimpCityThreads.Row) -> URL? {
        guard let root = library.rootURL else { return nil }
        return row.folder.isEmpty ? root : root.appendingPathComponent(row.folder, isDirectory: true)
    }

    /// The folder as the drive spells it. The list keeps names composed (NFC); a folder made by older tools can
    /// be stored the other way, and tags, labels and listings go by the stored spelling — so the path is walked
    /// from the top, each part taken as its parent lists it. Nil when it isn't there. (File work: off the main actor.)
    nonisolated private static func stored(_ folder: String, root: URL) -> URL? {
        var url = root
        let fm = FileManager.default
        for part in folder.split(separator: "/") {
            let wanted = String(part).precomposedStringWithCanonicalMapping
            let direct = url.appendingPathComponent(String(part), isDirectory: true)
            if let names = try? fm.contentsOfDirectory(atPath: url.path),
               let name = names.first(where: { $0.precomposedStringWithCanonicalMapping == wanted }) {
                url = url.appendingPathComponent(name, isDirectory: true)
            } else {
                url = direct
            }
        }
        var isDir: ObjCBool = false
        return fm.fileExists(atPath: url.path, isDirectory: &isDir) && isDir.boolValue ? url : nil
    }

    private func reload() async {
        guard let root = library.rootURL else {
            loaded = true
            note = "Open the drive to see its SimpCity threads."
            return
        }
        let found = await Task.detached(priority: .userInitiated) { () -> [SimpCityThreads.Row]? in
            SimpCityThreads.load(root: root).map { SimpCityThreads.rows(in: $0) }
        }.value
        rows = found ?? []
        if found == nil { note = "The drive’s list of threads couldn’t be read. It is left as it is; nothing was changed." }
        loaded = true
    }

    private func open(_ row: SimpCityThreads.Row) {
        guard let root = library.rootURL else { return }
        Task {
            let there = await Task.detached(priority: .userInitiated) { Self.stored(row.folder, root: root) }.value
            if let there {
                opened = Opened(folder: there, thread: row.url)
            } else {
                library.postNotice("SimpCity Threads", "“\(row.folder)” isn’t on this drive any more. The thread is still on the list — remove it, or add it to the folder’s new place.")
            }
        }
    }

    private func show(_ row: SimpCityThreads.Row) {
        guard let root = library.rootURL else { return }
        Task {
            let there = await Task.detached(priority: .userInitiated) { Self.stored(row.folder, root: root) }.value
            guard let folder = there ?? folderURL(row) else { return }
            dismiss()
            library.path = folder.standardizedFileURL == root.standardizedFileURL ? [] : [folder]
        }
    }

    private func remove(_ row: SimpCityThreads.Row) {
        guard let root = library.rootURL else { return }
        Task {
            let ok = await Task.detached(priority: .userInitiated) {
                SimpCityThreads.remove(row.url, folder: row.folder, root: root)
            }.value
            if ok {
                library.showToast("Took “\(row.name)”’s thread off the list. Its folder and files are untouched.")
            } else {
                library.postNotice("SimpCity Threads", "The list on the drive couldn’t be changed.")
            }
            await reload()
        }
    }

    private func add() {
        guard let person, let root = library.rootURL, let folder = FolderLinks.relative(person, root: root) else { return }
        guard let base = SimpCity.threadBase(newThread) else {
            library.postNotice("Add Thread", "That isn’t a SimpCity thread address. It looks like https://simpcity.cr/threads/name.12345/")
            return
        }
        Task {
            let ok = await Task.detached(priority: .userInitiated) {
                SimpCityThreads.note(base, folder: folder, root: root)
            }.value
            if ok {
                library.showToast("“\(person.lastPathComponent)” has its thread — on the Mac too.")
            } else {
                library.postNotice("Add Thread", "The list on the drive couldn’t be changed.")
            }
            await reload()
        }
    }

    /// Find Threads on the Drive: every "simpcity" folder the drive's index knows, its record read into the list.
    private func find() {
        guard let root = library.rootURL, !finding else { return }
        finding = true
        let index = library.index
        Task {
            let new = await Task.detached(priority: .userInitiated) { () -> Int in
                var folders = Set<String>()
                let name = "/" + SimpCity.folderName
                for entry in index {
                    // A "simpcity" folder itself, or any file inside one (an index without folders still finds them).
                    let path = entry.url.path
                    if path.range(of: name, options: [.caseInsensitive, .backwards, .anchored]) != nil {
                        folders.insert(path)
                    } else if let inside = path.range(of: name + "/", options: [.caseInsensitive, .backwards]) {
                        folders.insert(String(path[..<inside.upperBound].dropLast()))
                    }
                }
                return SimpCityThreads.gather(recordFolders: folders.sorted().map { URL(fileURLWithPath: $0, isDirectory: true) }, root: root)
            }.value
            finding = false
            note = new > 0 ? "\(new) thread\(new == 1 ? "" : "s") new to the list, from the folders’ own download records."
                           : "Every download record’s thread was already on the list."
            await reload()
        }
    }
}
