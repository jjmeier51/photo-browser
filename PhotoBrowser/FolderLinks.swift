import SwiftUI

/// A folder's links — its person's Instagram, TikTok and Facebook profiles, SimpCity thread, LinkedIn,
/// and a free "More" note — shown and edited in Get Info (`FolderLinksSection`) and shared with
/// Photo Browser for Mac, whose Folder Info panel is the same thing (`mac/folder_info.py`).
///
/// They live **on the drive**, not in the app:
///
///     <drive>/.Photo Browser Metadata/folder-info.json
///     {"format": "photobrowser-folder-info", "version": 1,
///      "folders": {"<folder, drive-relative>": {"instagram": {"value": "…", "at": stamp, "auto": true}, …}}}
///
/// One entry per field, each with when it was set; **the later one wins, field by field**. `"auto"`
/// marks a value Photo Browser for Mac filled in by itself from the downloaders' records (its `at` is 0, so
/// anything typed on either side replaces it); an empty value with a time is a field cleared on purpose.
///
/// There is no copy in `Library` and no sync step: the section reads the file when Get Info opens and
/// `write` re-reads it, changes just the fields that were edited, and writes it back — so a value the
/// Mac wrote meanwhile for another field (or another folder) is kept. Everything here is file work and
/// runs off the main actor (`Task.detached` in the section).
nonisolated enum FolderLinks {
    static let fileName = "folder-info.json"
    static let format = "photobrowser-folder-info"
    /// The fields, in the order they're shown (the Mac's `folder_info.FIELDS` — keep the two in step).
    static let fields: [Item] = [
        Item(key: "instagram", title: "Instagram", prompt: "instagram.com/name or @name"),
        Item(key: "tiktok", title: "TikTok", prompt: "tiktok.com/@name or @name"),
        Item(key: "facebook", title: "Facebook", prompt: "facebook.com/name"),
        Item(key: "simpcity", title: "SimpCity thread", prompt: "https://simpcity.cr/threads/…"),
        Item(key: "linkedin", title: "LinkedIn", prompt: "linkedin.com/in/name"),
    ]
    static let moreKey = "more"

    nonisolated struct Item: Identifiable, Sendable {
        let key: String
        let title: String
        let prompt: String
        var id: String { key }
    }

    nonisolated struct Field: Equatable, Sendable {
        var value: String
        var at: Double
        var auto: Bool
    }

    static func file(root: URL) -> URL {
        MetadataBackup.driveBackupDirectory(root: root).appendingPathComponent(fileName)
    }

    /// `folder` as the file keys it: drive-relative, NFC, "" for the drive itself. Nil off the drive.
    static func relative(_ folder: URL, root: URL) -> String? {
        let base = Library.canonicalPath(root.path), path = Library.canonicalPath(folder.path)
        if path == base { return "" }
        guard path.hasPrefix(base + "/") else { return nil }
        return String(path.dropFirst(base.count + 1)).precomposedStringWithCanonicalMapping
    }

    private static func document(root: URL) -> [String: Any] {
        guard let data = try? Data(contentsOf: file(root: root)),
              let doc = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              doc["format"] as? String == format else { return [:] }
        return doc
    }

    /// The folder's fields as the drive has them.
    static func read(folder rel: String, root: URL) -> [String: Field] {
        guard let folders = document(root: root)["folders"] as? [String: Any],
              let raw = folders[rel] as? [String: Any] else { return [:] }
        var out: [String: Field] = [:]
        for (key, value) in raw {
            guard let entry = value as? [String: Any], let text = entry["value"] as? String,
                  let at = entry["at"] as? NSNumber else { continue }
            out[key] = Field(value: text, at: at.doubleValue, auto: (entry["auto"] as? Bool) ?? false)
        }
        return out
    }

    /// Sets `values` (field → text) on the folder, dated now — into the file as it is *now*, so what
    /// else it holds stays. Best-effort: false when the drive couldn't be written.
    @discardableResult
    static func write(_ values: [String: String], folder rel: String, root: URL) -> Bool {
        var doc = document(root: root)
        var folders = (doc["folders"] as? [String: Any]) ?? [:]
        var entry = (folders[rel] as? [String: Any]) ?? [:]
        let now = Date().timeIntervalSince1970
        for (key, text) in values {
            entry[key] = ["value": text.trimmingCharacters(in: .whitespacesAndNewlines), "at": now]
        }
        folders[rel] = entry
        doc["folders"] = folders
        return store(doc, root: root)
    }

    private static func store(_ document: [String: Any], root: URL) -> Bool {
        var doc = document
        doc["format"] = format
        doc["version"] = 1
        doc["by"] = "Photo Browser"
        doc["updated"] = Date().timeIntervalSince1970
        guard let data = try? JSONSerialization.data(withJSONObject: doc, options: [.sortedKeys]) else { return false }
        let dest = file(root: root)
        let dir = dest.deletingLastPathComponent()
        if !FileManager.default.fileExists(atPath: dir.path) { try? DriveWriter.createDirectory(at: dir) }
        do {
            try DriveWriter.writeDataSync(data, to: dest)
            return true
        } catch {
            return false
        }
    }

    /// Folders renamed or moved on the drive (old, new — drive-relative): their links, and those of
    /// the folders inside them, follow. Nothing is written when none of them had any.
    static func moved(_ pairs: [(String, String)], root: URL) {
        var doc = document(root: root)
        guard var folders = doc["folders"] as? [String: Any], !folders.isEmpty else { return }
        var changed = false
        for (old, new) in pairs where !old.isEmpty && old != new {
            for key in Array(folders.keys) where key == old || key.hasPrefix(old + "/") {
                let target = new + key.dropFirst(old.count)
                if folders[target] == nil { folders[target] = folders[key] }
                folders[key] = nil
                changed = true
            }
        }
        guard changed else { return }
        doc["folders"] = folders
        _ = store(doc, root: root)
    }

    /// The addresses a field's text stands for: full addresses as they are, `site.com/…` with
    /// https:// in front, and — for the profile fields — a bare `name` or `@name` as that site's
    /// profile. Several may be separated by commas or spaces. (The Mac's `folder_info.links`.)
    static func urls(for key: String, value: String) -> [URL] {
        let sites = ["instagram": "https://www.instagram.com/%@/", "tiktok": "https://www.tiktok.com/@%@",
                     "facebook": "https://www.facebook.com/%@", "linkedin": "https://www.linkedin.com/in/%@/"]
        var out: [URL] = []
        let separators = CharacterSet.whitespacesAndNewlines.union(CharacterSet(charactersIn: ","))
        for token in value.components(separatedBy: separators) where !token.isEmpty {
            let low = token.lowercased()
            var address: String?
            if low.hasPrefix("http://") || low.hasPrefix("https://") {
                address = token
            } else if low.contains("."), low.contains("/"), !low.hasPrefix("@") {
                address = "https://" + token
            } else if let site = sites[key] {
                let name = token.hasPrefix("@") ? String(token.dropFirst()) : token
                let allowed = CharacterSet.alphanumerics.union(CharacterSet(charactersIn: "._-"))
                if !name.isEmpty, name.count <= 100, name.unicodeScalars.allSatisfy({ $0.value < 128 && allowed.contains($0) }) {
                    address = String(format: site, name)
                }
            }
            if let address, let url = URL(string: address), !out.contains(url) { out.append(url) }
        }
        return out
    }
}

/// Get Info's "Links" section: one line per profile with a button that opens it, and "More".
/// Edits are saved when a line is submitted, with Save Links, and when Get Info is closed.
struct FolderLinksSection: View {
    @Environment(Library.self) private var library
    @Environment(\.openURL) private var openURL
    let folder: URL
    @State private var values: [String: String] = [:]
    @State private var kept: [String: String] = [:]
    @State private var found: Set<String> = []          // fields the Mac filled in from the downloads
    @State private var loaded = false
    @State private var note: String?

    var body: some View {
        Section {
            ForEach(FolderLinks.fields) { field in
                VStack(alignment: .leading, spacing: 2) {
                    Text(field.title).font(.caption).foregroundStyle(.secondary)
                    HStack {
                        TextField(field.prompt, text: binding(field.key))
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .keyboardType(.URL)
                            .submitLabel(.done)
                            .onSubmit { save() }
                        if let url = FolderLinks.urls(for: field.key, value: values[field.key] ?? "").first {
                            Button { openURL(url) } label: { Image(systemName: "arrow.up.right.square") }
                                .buttonStyle(.borderless)
                                .accessibilityLabel("Open \(field.title)")
                        }
                    }
                    if found.contains(field.key), (values[field.key] ?? "") == (kept[field.key] ?? "") {
                        Text("From the download").font(.caption2).foregroundStyle(.tertiary)
                    }
                }
            }
            VStack(alignment: .leading, spacing: 2) {
                Text("More").font(.caption).foregroundStyle(.secondary)
                TextField("Anything else — other profiles, notes…", text: binding(FolderLinks.moreKey), axis: .vertical)
                    .lineLimit(2...8)
            }
            if loaded, values != kept {
                Button("Save Links") { save() }
            }
        } header: {
            Text("Links")
        } footer: {
            Text(note ?? "Kept on the drive and shared with Photo Browser for Mac, which fills in the profiles "
                 + "it has downloaded from.")
        }
        .disabled(!loaded)
        .task { await load() }
        .onDisappear { save() }
    }

    private func binding(_ key: String) -> Binding<String> {
        Binding(get: { values[key] ?? "" }, set: { values[key] = $0 })
    }

    private func load() async {
        guard let root = library.rootURL, let rel = FolderLinks.relative(folder, root: root) else {
            note = "This folder isn't on the open drive."
            return
        }
        let fields = await Task.detached(priority: .userInitiated) {
            FolderLinks.read(folder: rel, root: root)
        }.value
        let text = fields.mapValues { $0.value }.filter { !$0.value.isEmpty }
        kept = text
        values = text
        found = Set(fields.filter { $0.value.auto && !$0.value.value.isEmpty }.keys)
        loaded = true
    }

    /// Writes the fields whose text changed (an emptied one is written as cleared).
    private func save() {
        guard loaded, let root = library.rootURL, let rel = FolderLinks.relative(folder, root: root) else { return }
        var changed: [String: String] = [:]
        for key in FolderLinks.fields.map(\.key) + [FolderLinks.moreKey] {
            let now = (values[key] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if now != (kept[key] ?? "") { changed[key] = now }
        }
        guard !changed.isEmpty else { return }
        for (key, text) in changed {
            kept[key] = text.isEmpty ? nil : text
            values[key] = text.isEmpty ? nil : text
            found.remove(key)
        }
        let holder = BackgroundTaskHolder()             // Get Info may be closing as the app is left
        holder.begin(name: "Save folder links")
        Task.detached(priority: .userInitiated) {
            let ok = FolderLinks.write(changed, folder: rel, root: root)
            await MainActor.run {
                holder.end()
                if !ok { library.postNotice("Links Not Saved", "The drive couldn't be written — the links weren't saved.") }
            }
        }
    }
}
