import Foundation

/// What Photo Browser and **Videoza** (the separate video-editing app, `Videoza/`) say to each other. This one
/// file is built into both apps, so the two can't drift apart.
///
/// They talk through the app group's shared folder (`group.jayymei.PhotoBrowser`) and by opening each other:
///
/// - **Photo Browser → Videoza** (`videoza://handoff?id=…`): a `Handoff` — the videos chosen, each with its
///   place on the drive, its dates and **its tags**. When Videoza works on the very same drive folder (told by
///   the marker file each can read, `markerRel`) the videos are only *named*: Videoza reads them where they
///   are, nothing is copied. Otherwise Photo Browser copies them into the shared folder first and Videoza takes
///   them from there. Either way the originals are never opened for writing by anyone. A hand-off whose
///   `purpose` is `"ai"` (**Create AI Video**) is the same thing with another end in view: its photos and videos
///   are *references* for a new video made in Videoza's AI Director, not clips for a timeline.
/// - **Videoza → Photo Browser** (`photobrowser://videoza/receive?id=…`): a `Result` — the finished video, the
///   tags it should carry (every source's, plus what the person added), its cover, and where its sources
///   were, so Photo Browser can offer that folder first. Photo Browser asks where to put it and files it
///   through its own `DriveWriter` and tag store.
///
/// Everything here is plain values and file reads in the shared folder (never the drive, apart from reading
/// the marker), `nonisolated`, Foundation only.
nonisolated enum VideozaLink {
    static let group = "group.jayymei.PhotoBrowser"
    static let videozaScheme = "videoza"
    static let browserScheme = "photobrowser"
    /// The file Videoza keeps in its folder on a drive; holding the same id proves two apps see one folder.
    static let markerRel = "Videoza/.videoza-workspace.json"

    // MARK: What is sent

    nonisolated struct Item: Codable, Sendable, Equatable {
        /// The file's name.
        var name: String
        /// Where it is under the drive's top folder ("People/Ana/clip.mov"); nil when it isn't on a drive Videoza
        /// could share (a folder kept on the iPhone).
        var rel: String?
        /// Its copy's name inside the hand-off's own folder, when the videos were copied across.
        var file: String?
        var size: Int64
        var created: Date?
        var modified: Date?
        var tags: [String]
    }

    nonisolated struct Handoff: Codable, Sendable, Equatable {
        var id: String
        var sent: Date
        /// "reference": the items are read where they are (`rel` under the shared drive folder).
        /// "copy": the items are in this hand-off's folder (`file`).
        var mode: String
        /// The marker id of the drive folder Photo Browser has open (nil: none / not shared).
        var marker: String?
        /// The folder the items were in, drive-relative ("" = the top) — where the result is offered first.
        var folderRel: String?
        var items: [Item]
        /// What the items are for. nil: clips for a timeline (every hand-off before Jan 2027, and Send to
        /// Videoza still). `purposeAI`: references for a new AI video. (Optional, and last: a build of either
        /// app from before it reads and writes hand-offs as it always did.)
        var purpose: String? = nil
    }

    static let purposeAI = "ai"

    nonisolated struct Result: Codable, Sendable, Equatable {
        var id: String
        var made: Date
        /// The file's name ("Beach day.mp4").
        var name: String
        /// Where it is under the shared drive folder ("Videoza/Exports/Beach day.mp4"), when both apps see it…
        var drivePath: String?
        var marker: String?
        /// …or its copy's name in this result's own folder in the shared container.
        var file: String?
        /// The cover picture's name in this result's folder (a JPEG), if the video has one.
        var cover: String?
        var tags: [String]
        /// The sources' drive-relative paths, oldest first.
        var sources: [String]
        var folderRel: String?
    }

    /// What each app last knew of its drive folder, for the other to read.
    nonisolated struct State: Codable, Sendable, Equatable {
        var marker: String?
        var rootName: String?
        var at: Date
    }

    nonisolated struct Marker: Codable, Sendable { var id: String }

    // MARK: Places

    static var container: URL? {
        FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: group)?
            .appendingPathComponent("Videoza", isDirectory: true)
    }
    static func inbox(_ id: String) -> URL? { folder("Inbox", id) }
    static func outbox(_ id: String) -> URL? { folder("Outbox", id) }

    private static func folder(_ kind: String, _ id: String) -> URL? {
        // An id is letters, digits and dashes only: nothing that could step out of the folder.
        guard !id.isEmpty, id.allSatisfy({ $0.isLetter || $0.isNumber || $0 == "-" }) else { return nil }
        return container?.appendingPathComponent(kind, isDirectory: true).appendingPathComponent(id, isDirectory: true)
    }

    static func newID() -> String { UUID().uuidString }

    // MARK: Reading and writing

    private static var encoder: JSONEncoder {
        let e = JSONEncoder()
        e.dateEncodingStrategy = .iso8601
        e.outputFormatting = [.prettyPrinted, .sortedKeys]
        return e
    }
    private static var decoder: JSONDecoder {
        let d = JSONDecoder()
        d.dateDecodingStrategy = .iso8601
        return d
    }

    static func write<T: Encodable>(_ value: T, to url: URL) throws {
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try encoder.encode(value).write(to: url, options: .atomic)
    }
    static func read<T: Decodable>(_ type: T.Type, from url: URL) -> T? {
        guard let data = try? Data(contentsOf: url) else { return nil }
        return try? decoder.decode(type, from: data)
    }

    static func handoff(_ id: String) -> Handoff? {
        inbox(id).flatMap { read(Handoff.self, from: $0.appendingPathComponent("handoff.json")) }
    }
    static func send(_ handoff: Handoff) throws {
        guard let dir = inbox(handoff.id) else { throw CocoaError(.fileNoSuchFile) }
        try write(handoff, to: dir.appendingPathComponent("handoff.json"))
    }
    static func result(_ id: String) -> Result? {
        outbox(id).flatMap { read(Result.self, from: $0.appendingPathComponent("result.json")) }
    }
    static func send(_ result: Result) throws {
        guard let dir = outbox(result.id) else { throw CocoaError(.fileNoSuchFile) }
        try write(result, to: dir.appendingPathComponent("result.json"))
    }
    /// A hand-off or result that has been dealt with: its folder (the manifest and any copies) goes.
    static func finish(inbox id: String) { if let d = inbox(id) { try? FileManager.default.removeItem(at: d) } }
    static func finish(outbox id: String) { if let d = outbox(id) { try? FileManager.default.removeItem(at: d) } }

    /// Hand-offs waiting in the shared folder, newest first (Videoza's home screen offers them — a hand-off
    /// whose `videoza://` opening was missed is still there).
    static func waitingHandoffs() -> [Handoff] {
        guard let dir = container?.appendingPathComponent("Inbox", isDirectory: true),
              let names = try? FileManager.default.contentsOfDirectory(atPath: dir.path) else { return [] }
        return names.compactMap { handoff($0) }.sorted { $0.sent > $1.sent }
    }
    static func waitingResults() -> [Result] {
        guard let dir = container?.appendingPathComponent("Outbox", isDirectory: true),
              let names = try? FileManager.default.contentsOfDirectory(atPath: dir.path) else { return [] }
        return names.compactMap { result($0) }.sorted { $0.made > $1.made }
    }

    // MARK: The same folder?

    /// The marker id in a drive folder, if Videoza has made one there.
    static func marker(atRoot root: URL) -> String? {
        read(Marker.self, from: root.appendingPathComponent(markerRel))?.id
    }

    static func state(of app: String) -> State? {
        container.flatMap { read(State.self, from: $0.appendingPathComponent("\(app)-state.json")) }
    }
    static func noteState(_ state: State, of app: String) {
        guard let url = container?.appendingPathComponent("\(app)-state.json") else { return }
        try? write(state, to: url)
    }

    // MARK: Addresses

    static func handoffURL(_ id: String) -> URL? { URL(string: "\(videozaScheme)://handoff?id=\(id)") }
    static func receiveURL(_ id: String) -> URL? { URL(string: "\(browserScheme)://videoza/receive?id=\(id)") }

    /// The id in one of the two addresses above (nil for any other address).
    static func id(in url: URL, scheme: String, host: String, path: String = "") -> String? {
        guard url.scheme?.lowercased() == scheme, url.host?.lowercased() == host,
              path.isEmpty || url.path == path,
              let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems else { return nil }
        return items.first { $0.name == "id" }?.value
    }

    /// Tags joined: each once, in first-seen order, compared without regard to case.
    static func union(_ lists: [[String]]) -> [String] {
        var seen = Set<String>()
        var out: [String] = []
        for tag in lists.joined() {
            let t = tag.trimmingCharacters(in: .whitespacesAndNewlines)
            if !t.isEmpty, seen.insert(t.lowercased()).inserted { out.append(t) }
        }
        return out
    }
}
