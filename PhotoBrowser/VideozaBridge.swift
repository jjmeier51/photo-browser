import SwiftUI
import UIKit

/// Photo Browser's side of the hand-over with **Videoza**, the separate video-editing app (`Videoza/`; the
/// format both speak is `VideozaLink.swift`).
///
/// **Send to Videoza** (the viewer's ⋯ menu, a video's long-press, the selection bar ▸ More): the videos are
/// described — where each is on the drive, its dates, **its tags** — and Videoza is opened. When Videoza works
/// on this same drive folder it reads them where they are; nothing is copied. When it doesn't (a folder kept
/// on the iPhone, or Videoza not yet given the drive) the person is asked first, and copies are put in the
/// folder the two apps share. **Nothing here ever writes to a video that is sent**: no rename, no metadata, no
/// tag change — sending is reading.
///
/// **Several at once are put in order first** (`VideozaOrderSheet`): the order they are sent in is the order
/// they arrive on Videoza's timeline, so the person drags them into it (or takes a quick order — oldest first,
/// by name…) before anything is handed over. Ordering is reading too: the list is the only thing that changes.
///
/// **Create AI Video** (the selection bar ▸ More, a photo's or video's long-press, the viewer's ⋯ menu): the
/// same hand-over with `purpose` "ai" — photos and videos together, as *references* for a new video made in
/// Videoza's AI Director. Photo Browser itself sends nothing to anyone: it names (or copies) the files for
/// Videoza exactly as Send to Videoza does, and everything about the generation — trimming the reference
/// videos, the words, the model, the cost, the request — happens there, where the person sees what is sent
/// before it is. The new video comes back the way any Videoza video does.
///
/// **A finished video coming back** (`photobrowser://videoza/receive?id=…`, or found waiting when the app
/// comes forward): a sheet shows it and asks which folder it goes in — the folder its clips came from is
/// offered first. It is then placed through `DriveWriter` (a move when both apps are on this drive, a copy
/// from the shared folder otherwise), given the tags Videoza listed (every source's, joined, plus any added
/// there), its dates put back, and its cover set as its thumbnail. On that sheet the video can also be **made
/// like another file** before it is filed (`MimicOptions`, `MediaMimic.swift`): **Mimic All Metadata** — a file
/// picked from the drive gives it its dates, place, tags and every other detail but its name — and **Make HDR**
/// — the same file, when it is an HDR video, gives it its HDR colours and brightness.
@MainActor enum VideozaBridge {
    /// Results whose sheet is up, so one arriving twice (the address, then the foreground check) shows once.
    static var showing: Set<String> = []
}

/// What a send comes to, worked out off the main actor.
nonisolated struct VideozaSendPlan: Sendable {
    var handoff: VideozaLink.Handoff
    var urls: [URL]
    /// Videoza works on this same drive folder: the videos are only named.
    var shared: Bool
    var bytes: Int64
    /// Room left on this iPhone for copies (nil: unknown).
    var free: Int64?
}

nonisolated enum VideozaSend {
    /// `url` under `root`, as the drive-relative path both apps use — told by path components, so two spellings
    /// of the same place (`/var/…`, `/private/var/…`) still agree.
    static func rel(_ url: URL, root: URL) -> String? {
        let r = parts(root), p = parts(url)
        guard p.count > r.count, Array(p.prefix(r.count)) == r else { return nil }
        return p[r.count...].joined(separator: "/")
    }

    /// The same place, however each is spelled (a trailing slash, `/var` for `/private/var`).
    static func same(_ a: URL, _ b: URL) -> Bool { parts(a) == parts(b) }

    private static func parts(_ u: URL) -> [String] {
        // (A folder's URL can end in a slash, which shows as a last component of its own.)
        var list = u.standardizedFileURL.resolvingSymlinksInPath().pathComponents
        while list.count > 1, list.last == "/" { list.removeLast() }
        return list
    }

    static func plan(_ urls: [URL], root: URL, local: Bool, tags: [String: [String]], purpose: String? = nil) -> VideozaSendPlan {
        let marker = local ? nil : VideozaLink.marker(atRoot: root)
        let shared = marker != nil && VideozaLink.state(of: "videoza")?.marker == marker
        var items: [VideozaLink.Item] = []
        var bytes: Int64 = 0
        var names = Set<String>()
        for url in urls {
            let rv = try? url.resourceValues(forKeys: [.fileSizeKey, .creationDateKey, .contentModificationDateKey])
            let size = Int64(rv?.fileSize ?? 0)
            bytes += size
            // A copy's name in the hand-off's folder: the file's own, numbered if two share one.
            var file = url.lastPathComponent
            var n = 2
            while !names.insert(file.lowercased()).inserted {
                file = "\(n) \(url.lastPathComponent)"
                n += 1
            }
            items.append(VideozaLink.Item(name: url.lastPathComponent, rel: local ? nil : rel(url, root: root),
                                          file: shared ? nil : file, size: size, created: rv?.creationDate,
                                          modified: rv?.contentModificationDate, tags: tags[url.path] ?? []))
        }
        let folder = urls.first.map { $0.deletingLastPathComponent() }
        let folderRel = local ? nil : folder.flatMap { same($0, root) ? "" : rel($0, root: root) }
        let handoff = VideozaLink.Handoff(id: VideozaLink.newID(), sent: Date(), mode: shared ? "reference" : "copy",
                                          marker: marker, folderRel: folderRel, items: items, purpose: purpose)
        var free: Int64?
        if let container = VideozaLink.container?.deletingLastPathComponent(),
           let v = try? container.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey]) {
            free = v.volumeAvailableCapacityForImportantUsage
        }
        return VideozaSendPlan(handoff: handoff, urls: urls, shared: shared, bytes: bytes, free: free)
    }

    // MARK: The order of a send

    /// The quick orders the order screen offers.
    nonisolated enum Order: Sendable { case oldestFirst, newestFirst, byName, reverse }

    /// A file's size and dates as the file system has them — read, never set.
    nonisolated struct Stat: Sendable, Equatable {
        var size: Int64
        var created: Date?
        var modified: Date?
        /// What a video with no capture date of its own is ordered by: the earlier of the file's two dates (a
        /// copy is "created" the day it was copied, and brings its modification date with it).
        var date: Date? {
            guard let created, let modified else { return created ?? modified }
            return min(created, modified)
        }
    }

    static func stat(_ url: URL) -> Stat {
        let rv = try? url.resourceValues(forKeys: [.fileSizeKey, .creationDateKey, .contentModificationDateKey])
        return Stat(size: Int64(rv?.fileSize ?? 0), created: rv?.creationDate, modified: rv?.contentModificationDate)
    }

    /// The videos as they stand now — `names[i]`, `dates[i]` — put in `order`: which of them comes first, second…
    /// (positions into the lists given; always every one of them, once).
    ///
    /// Names compare the way Files lists them ("clip 2" before "clip 10"). By date, a video with no date at all
    /// goes after the dated ones whichever way the order runs, and videos that tie keep the order they were in.
    static func arrange(_ order: Order, names: [String], dates: [Date?]) -> [Int] {
        let all = Array(names.indices)
        func date(_ i: Int) -> Date? { i < dates.count ? dates[i] : nil }
        switch order {
        case .reverse:
            return all.reversed()
        case .byName:
            return all.sorted { a, b in
                let c = names[a].localizedStandardCompare(names[b])
                return c == .orderedSame ? a < b : c == .orderedAscending
            }
        case .oldestFirst, .newestFirst:
            let dated = all.filter { date($0) != nil }.sorted { a, b in
                guard let da = date(a), let db = date(b), da != db else { return a < b }
                return order == .oldestFirst ? da < db : da > db
            }
            return dated + all.filter { date($0) == nil }
        }
    }

    /// Copies the videos into the hand-off's folder (on this iPhone, in the apps' shared folder). The originals
    /// are opened for reading only.
    static func copy(_ plan: VideozaSendPlan, progress: @Sendable (Double) -> Void, stop: @Sendable () -> Bool) throws {
        guard let dir = VideozaLink.inbox(plan.handoff.id) else { throw CocoaError(.fileNoSuchFile) }
        let fm = FileManager.default
        try fm.createDirectory(at: dir, withIntermediateDirectories: true)
        var done: Int64 = 0
        for (url, item) in zip(plan.urls, plan.handoff.items) {
            if stop() { throw CancellationError() }
            guard let file = item.file else { continue }
            try fm.copyItem(at: url, to: dir.appendingPathComponent(file))
            done += item.size
            progress(plan.bytes > 0 ? Double(done) / Double(plan.bytes) : 1)
        }
    }
}

extension Library {
    // MARK: Sending

    /// Send these videos (and photos) to Videoza. Nothing about them is changed.
    ///
    /// Several: the order they go in is the order of Videoza's timeline, so it is asked first
    /// (`VideozaOrderSheet`, which carries on with `sendToVideozaInOrder`). One has no order to ask about.
    func sendToVideoza(_ urls: [URL]) {
        guard rootURL != nil, !urls.isEmpty else { return }
        guard urls.count > 1 else { sendToVideozaInOrder(urls); return }
        ModalPresenter.present(VideozaOrderSheet(urls: urls).environment(self))
    }

    /// **Create AI Video**: these photos and videos go to Videoza as the references for a new AI video.
    /// Nothing about them is changed, and nothing leaves the iPhone from here — Videoza shows what would be
    /// sent to Astria, and sends it only when asked there.
    ///
    /// Several: they are listed first (`VideozaOrderSheet`) — the order is the order they are numbered in
    /// there (@Video1, @Video2…), and one picked by mistake can be left out.
    func createAIVideo(_ urls: [URL]) {
        guard rootURL != nil, !urls.isEmpty else { return }
        guard urls.count > 1 else { sendToVideozaInOrder(urls, purpose: VideozaLink.purposeAI); return }
        ModalPresenter.present(VideozaOrderSheet(urls: urls, purpose: VideozaLink.purposeAI).environment(self))
    }

    /// The send itself, with `urls` in the order they are to arrive on the timeline (or, for an AI video, be
    /// numbered as references).
    func sendToVideozaInOrder(_ urls: [URL], purpose: String? = nil) {
        guard let root = rootURL, !urls.isEmpty else { return }
        let title = purpose == VideozaLink.purposeAI ? "Create AI Video" : "Send to Videoza"
        var carried: [String: [String]] = [:]
        for url in urls { carried[url.path] = tags[url.path] ?? [] }
        let local = isLocalRoot
        Task {
            let plan = await Task.detached(priority: .userInitiated) {
                VideozaSend.plan(urls, root: root, local: local, tags: carried, purpose: purpose)
            }.value
            guard VideozaLink.container != nil else {
                postNotice(title, "Photo Browser and Videoza have no shared folder on this iPhone. Both apps must be built with the same App Group (group.jayymei.PhotoBrowser).")
                return
            }
            if plan.shared {
                await handOver(plan)
            } else {
                // Copies take room on the iPhone: asked first, with the way to avoid them.
                ModalPresenter.present(VideozaCopySheet(plan: plan).environment(self))
            }
        }
    }

    /// Writes the hand-off and opens Videoza.
    func handOver(_ plan: VideozaSendPlan) async {
        let handoff = plan.handoff
        let written = await Task.detached(priority: .userInitiated) { (try? VideozaLink.send(handoff)) != nil }.value
        let title = handoff.purpose == VideozaLink.purposeAI ? "Create AI Video" : "Send to Videoza"
        guard written, let url = VideozaLink.handoffURL(handoff.id) else {
            postNotice(title, "The \(handoff.purpose == VideozaLink.purposeAI ? "photos and videos" : "videos") couldn't be handed over.")
            return
        }
        if await UIApplication.shared.open(url) { return }
        await Task.detached(priority: .utility) { VideozaLink.finish(inbox: handoff.id) }.value
        postNotice(title, "Videoza isn't on this iPhone yet. Build and run the Videoza project (Videoza/Videoza.xcodeproj), then send again.")
    }

    // MARK: Receiving

    /// `photobrowser://videoza/receive?id=…`. False for any other address.
    func handleVideozaURL(_ url: URL) -> Bool {
        guard url.scheme?.lowercased() == VideozaLink.browserScheme, url.host?.lowercased() == "videoza" else { return false }
        if let id = VideozaLink.id(in: url, scheme: VideozaLink.browserScheme, host: "videoza", path: "/receive") {
            offerVideozaResult(id)
        }
        return true
    }

    /// The app came forward: Videoza is told which drive folder is open here, and a finished video still
    /// waiting (its address was missed, or it was put off) is offered.
    func videozaCameForward() {
        let root = rootURL
        let local = isLocalRoot
        Task {
            let waiting = await Task.detached(priority: .utility) { () -> String? in
                let marker = (root != nil && !local) ? VideozaLink.marker(atRoot: root!) : nil
                if VideozaLink.container != nil {
                    VideozaLink.noteState(VideozaLink.State(marker: marker, rootName: root?.lastPathComponent, at: Date()), of: "photobrowser")
                }
                return VideozaLink.waitingResults().first?.id
            }.value
            if let waiting { offerVideozaResult(waiting, quiet: true) }
        }
    }

    /// `quiet`: asked by the foreground check, not by Videoza just now — with no folder open it simply waits
    /// (said once, when Videoza hands it over; not on every return to the app).
    func offerVideozaResult(_ id: String, quiet: Bool = false) {
        guard !VideozaBridge.showing.contains(id) else { return }
        VideozaBridge.showing.insert(id)
        Task {
            let result = await Task.detached(priority: .userInitiated) { VideozaLink.result(id) }.value
            guard let result else { VideozaBridge.showing.remove(id); return }
            guard rootURL != nil else {
                VideozaBridge.showing.remove(id)
                if quiet { return }
                postNotice("From Videoza", "Open a folder in Photo Browser first; “\(result.name)” is waiting and will be offered then.")
                return
            }
            ModalPresenter.present(VideozaReceiveSheet(result: result).environment(self), modalInPresentation: true)
        }
    }

    /// Files a finished video into `folder`: placed through the drive writer, tagged, dated, its cover set —
    /// and then, when asked (`mimic`), made like another file (`applyMimic`: that file's details, its HDR).
    /// Returns what went wrong, or nil. A video that was saved but couldn't be made like the other file **is
    /// saved** — as it arrived — and a notice says which part wasn't done.
    func fileVideozaResult(_ result: VideozaLink.Result, into folder: URL, mimic: MimicChoice = MimicChoice()) async -> String? {
        guard let root = rootURL else { return "No folder is open." }
        let hold = BackgroundTaskHolder()
        hold.begin(name: "Save from Videoza")
        defer { hold.end() }
        let activity = beginActivity("Saving “\(result.name)”", indeterminate: true)
        let placed: Result<URL, VideozaFileProblem> = await Task.detached(priority: .userInitiated) {
            VideozaReceive.place(result, root: root, folder: folder)
        }.value
        switch placed {
        case .failure(let problem):
            endActivity(activity)
            return problem.message
        case .success(let dest):
            for tag in result.tags { addTag(tag, to: dest) }
            if let cover = result.cover, let dir = VideozaLink.outbox(result.id),
               let image = UIImage(contentsOfFile: dir.appendingPathComponent(cover).path) {
                setItemThumbnail(image, for: dest)
            }
            let id = result.id
            await Task.detached(priority: .utility) { VideozaLink.finish(outbox: id) }.value
            contentDidChange(under: folder)
            endActivity(activity)
            guard mimic.isActive else {
                showToast("Saved “\(dest.lastPathComponent)” from Videoza")
                return nil
            }
            // It is saved, and the sheet can go. Now it is made like the file that was chosen — an encode, for
            // HDR — as an activity of its own, which says how it went.
            showToast("Saved “\(dest.lastPathComponent)” from Videoza")
            Task {
                let outcome = await applyMimic(mimic, to: dest)
                if let problem = outcome.problem {
                    postNotice("Saved, but Not Changed", "“\(dest.lastPathComponent)” is saved. " + problem)
                } else {
                    var done: [String] = []
                    if mimic.mimic { done.append("its details copied") }
                    if outcome.madeHDR { done.append("made HDR") }
                    showToast("“\(outcome.file.lastPathComponent)”: " + done.joined(separator: ", "))
                    if let note = outcome.note { postNotice("Saved", note) }
                }
            }
            return nil
        }
    }
}

nonisolated enum VideozaFileProblem: Error, Sendable {
    case missing, otherDrive, failed(String)
    var message: String {
        switch self {
        case .missing: return "The video is no longer where Videoza left it. Open Videoza and choose Save to Photo Browser again."
        case .otherDrive: return "Videoza made this video on another drive folder than the one open here. Open that folder here, or in Videoza choose Save to Photo Browser again."
        case .failed(let why): return "It couldn't be saved here: \(why)"
        }
    }
}

nonisolated enum VideozaReceive {
    /// Where the finished video is now.
    static func source(_ result: VideozaLink.Result, root: URL) -> Result<URL, VideozaFileProblem> {
        if let drivePath = result.drivePath {
            guard let marker = result.marker, VideozaLink.marker(atRoot: root) == marker else { return .failure(.otherDrive) }
            let url = root.appendingPathComponent(drivePath)
            return FileManager.default.fileExists(atPath: url.path) ? .success(url) : .failure(.missing)
        }
        guard let file = result.file, let dir = VideozaLink.outbox(result.id) else { return .failure(.missing) }
        let url = dir.appendingPathComponent(file)
        return FileManager.default.fileExists(atPath: url.path) ? .success(url) : .failure(.missing)
    }

    static func place(_ result: VideozaLink.Result, root: URL, folder: URL) -> Result<URL, VideozaFileProblem> {
        let src: URL
        switch source(result, root: root) {
        case .success(let u): src = u
        case .failure(let p): return .failure(p)
        }
        // The dates Videoza gave the file (its oldest clip's) are kept through a copy across volumes.
        let had = try? src.resourceValues(forKeys: [.creationDateKey, .contentModificationDateKey])
        do {
            try DriveWriter.createDirectory(at: folder)
            let dest = FileActions.uniqueDestination(for: result.name, in: folder)
            try DriveWriter.moveItem(at: src, to: dest)
            var dates: [FileAttributeKey: Any] = [:]
            if let c = had?.creationDate { dates[.creationDate] = c }
            if let m = had?.contentModificationDate { dates[.modificationDate] = m }
            if !dates.isEmpty { try? FileManager.default.setAttributes(dates, ofItemAtPath: dest.path) }
            DriveWriter.fullSyncFileAndParent(dest)
            return .success(dest)
        } catch {
            return .failure(.failed(error.localizedDescription))
        }
    }
}

// MARK: - Screens

/// Asked before several videos are sent: the order they will arrive in on Videoza's timeline.
///
/// A list that is always in its reordering state (the handles are there without an Edit button): drag a row,
/// take a video out of this send with its red button, or take a quick order from the menu. **Send** closes the
/// sheet and carries on with `Library.sendToVideozaInOrder` — the same send as before, with this order.
/// Nothing here writes to a video: sizes, dates and lengths are read (off the main actor), nothing else.
struct VideozaOrderSheet: View {
    @Environment(Library.self) private var library
    @Environment(\.dismiss) private var dismiss
    @State private var model: VideozaOrderModel
    /// `VideozaLink.purposeAI`: these are references for a new AI video, not clips for a timeline.
    let purpose: String?
    private var forAI: Bool { purpose == VideozaLink.purposeAI }

    init(urls: [URL], purpose: String? = nil) {
        _model = State(initialValue: VideozaOrderModel(urls))
        self.purpose = purpose
    }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    ForEach(Array(model.rows.enumerated()), id: \.element.id) { index, row in
                        HStack(spacing: 12) {
                            Text("\(index + 1)")
                                .font(.callout.monospacedDigit().weight(.semibold))
                                .foregroundStyle(.secondary).frame(minWidth: 22)
                            VideozaOrderThumb(entry: model.facts[row.id]?.entry)
                                .frame(width: 52, height: 52)
                                .clipShape(RoundedRectangle(cornerRadius: 8))
                            VStack(alignment: .leading, spacing: 2) {
                                Text(row.url.lastPathComponent).lineLimit(1).truncationMode(.middle)
                                // (Nothing until it has been read — no stand-in that then changes.)
                                if let line = model.line(for: row.id) {
                                    Text(line).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                                }
                            }
                            Spacer(minLength: 0)
                        }
                    }
                    .onMove { from, to in model.move(from, to) }
                    .onDelete(perform: removal)
                } header: {
                    Text(forAI ? "What the AI video is made from" : "Drag to set the order")
                } footer: {
                    Text(forAI
                         ? "These go to Videoza as references for a new video. There you trim the videos if they are too long, say what you want, and see the model and what is sent before anything goes to Astria. Videos are numbered in this order (@Video1, @Video2…). Nothing about the photos and videos themselves is changed."
                         : "The first one starts the timeline, and the rest follow top to bottom. The order can still be changed in Videoza (Reorder Clips). Nothing about the videos themselves is changed.")
                }
            }
            .environment(\.editMode, .constant(.active))     // handles always visible; drag to reorder
            .navigationTitle(forAI ? "Create AI Video" : "Order for Videoza")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .primaryAction) {
                    Menu {
                        Button { arrange(.oldestFirst) } label: { Label("Oldest First", systemImage: "arrow.up.to.line") }
                        Button { arrange(.newestFirst) } label: { Label("Newest First", systemImage: "arrow.down.to.line") }
                        Button { arrange(.byName) } label: { Label("By Name", systemImage: "textformat") }
                        Button { arrange(.reverse) } label: { Label("Reverse", systemImage: "arrow.up.arrow.down") }
                    } label: {
                        Label("Order", systemImage: "arrow.up.arrow.down.circle")
                    }
                }
            }
            .safeAreaInset(edge: .bottom) {
                Button { send() } label: {
                    Text(forAI ? "Continue in Videoza" : (model.rows.count == 1 ? "Send to Videoza" : "Send \(model.rows.count) to Videoza")).frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent)
                .padding().background(.bar)
            }
        }
        .task { await model.read() }
    }

    /// Taking a video out of this send — not offered for the last one left (Cancel sends nothing).
    private var removal: ((IndexSet) -> Void)? {
        model.rows.count > 1 ? { model.remove($0) } : nil
    }

    private func arrange(_ order: VideozaSend.Order) {
        Haptics.selection()
        withAnimation { model.arrange(order) }
    }

    private func send() {
        let urls = model.rows.map(\.url)
        let library = self.library
        let purpose = self.purpose
        Haptics.medium()
        dismiss()
        // The copy question may follow as a sheet of its own, and this one has to be gone first (one modal
        // at a time — presented while this is still closing, it would be taken down with it).
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.45) { library.sendToVideozaInOrder(urls, purpose: purpose) }
    }
}

/// What the order screen holds: the videos in the order they stand, and what has been read of each.
@MainActor @Observable final class VideozaOrderModel {
    /// `id` is the video's place in the list as it was given — two rows never share one, whatever they name.
    struct Row: Identifiable {
        let id: Int
        let url: URL
    }

    struct Facts {
        /// The file as a folder listing would describe it (its real size and date), so its thumbnail and its
        /// cached date and length are the ones the grid already made.
        var entry: Entry
        var fileDate: Date?
        /// The capture date inside the file, and its length — once `read`.
        var captured: Date?
        var seconds: Double = 0
        var read = false
        var date: Date? { captured ?? fileDate }
    }

    var rows: [Row]
    var facts: [Int: Facts] = [:]
    /// Every capture date is in.
    private var allRead = false
    /// A by-date order taken while capture dates were still being read: done again once they are all in,
    /// unless the person has moved something since.
    private var again: VideozaSend.Order?
    private var started = false

    init(_ urls: [URL]) {
        rows = urls.enumerated().map { Row(id: $0.offset, url: $0.element) }
    }

    func move(_ from: IndexSet, _ to: Int) {
        rows.move(fromOffsets: from, toOffset: to)
        again = nil
    }

    func remove(_ offsets: IndexSet) {
        guard rows.count - offsets.count >= 1 else { return }
        rows.remove(atOffsets: offsets)
        again = nil
    }

    func arrange(_ order: VideozaSend.Order) {
        let now = rows
        let places = VideozaSend.arrange(order, names: now.map { $0.url.lastPathComponent },
                                         dates: now.map { facts[$0.id]?.date })
        rows = places.map { now[$0] }
        again = (order == .oldestFirst || order == .newestFirst) && !allRead ? order : nil
    }

    /// A row's second line — its length and its date — from what has been read so far (nil: nothing yet).
    func line(for id: Int) -> String? {
        guard let f = facts[id], f.read else { return nil }
        var parts: [String] = []
        if f.seconds.isFinite, f.seconds > 0 {
            let t = Int(f.seconds.rounded())
            parts.append(String(format: "%d:%02d", t / 60, t % 60))
        }
        if let date = f.date { parts.append(date.formatted(date: .abbreviated, time: .shortened)) }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    /// Reads each file's size and dates, then — a few at a time, each read time-boxed by `MetadataLoader` —
    /// its capture date and length. All of it off the main actor: a slow drive must not hold the list.
    func read() async {
        guard !started else { return }
        started = true
        let start = rows
        let urls = start.map(\.url)
        let stats = await Task.detached(priority: .userInitiated) { urls.map { VideozaSend.stat($0) } }.value
        var work: [(id: Int, entry: Entry)] = []
        for (row, stat) in zip(start, stats) {
            let entry = Entry(url: row.url, name: row.url.lastPathComponent, kind: classify(url: row.url, isDirectory: false),
                              size: stat.size, modified: stat.modified ?? .distantPast)
            facts[row.id] = Facts(entry: entry, fileDate: stat.date)
            work.append((row.id, entry))
        }
        let batch = work
        let reader = Task.detached(priority: .utility) { [weak self] in
            guard let self else { return }
            await withTaskGroup(of: Void.self) { group in
                var idx = 0
                let maxConcurrent = 4
                func next() {
                    guard idx < batch.count, !Task.isCancelled else { return }
                    let item = batch[idx]; idx += 1
                    group.addTask {
                        guard !Task.isCancelled else { return }
                        let captured = await MetadataLoader.captureDate(for: item.entry)
                        let seconds = item.entry.kind == .video ? await MetadataLoader.mediaSpec(for: item.entry).duration : 0
                        await self.note(item.id, captured: captured, seconds: seconds)
                    }
                }
                for _ in 0..<min(maxConcurrent, batch.count) { next() }
                while await group.next() != nil { next() }
            }
        }
        await withTaskCancellationHandler {
            await reader.value
        } onCancel: {
            reader.cancel()
        }
        guard !Task.isCancelled else { return }
        allRead = true
        if let again { withAnimation { arrange(again) } }
    }

    private func note(_ id: Int, captured: Date?, seconds: Double) {
        facts[id]?.captured = captured
        facts[id]?.seconds = seconds
        facts[id]?.read = true
    }
}

/// A square, lazily-loaded thumbnail for one row of the order list — the grid's own, from `Thumbnailer`.
private struct VideozaOrderThumb: View {
    /// Nil until the file's size and date have been read (they are part of the thumbnail's cache key).
    let entry: Entry?
    @State private var image: UIImage?

    var body: some View {
        ZStack {
            Rectangle().fill(.quaternary)
            if let image {
                Image(uiImage: image).resizable().scaledToFill()
            } else {
                Image(systemName: entry?.kind.systemImage ?? "film").foregroundStyle(.secondary)
            }
        }
        .task(id: entry?.id) {
            guard let entry, entry.kind == .image || entry.kind == .video else { return }
            image = await Thumbnailer.shared.thumbnail(for: entry, size: CGSize(width: 120, height: 120), scale: 2)
        }
    }
}

/// Asked before videos are copied to Videoza (it can't read them where they are).
struct VideozaCopySheet: View {
    @Environment(Library.self) private var library
    @Environment(\.dismiss) private var dismiss
    let plan: VideozaSendPlan
    @State private var progress = VideozaCopyProgress()
    @State private var problem: String?
    @State private var stop = VideozaStop()
    private var fraction: Double? { progress.fraction }

    private var size: String { ByteCountFormatter.string(fromByteCount: plan.bytes, countStyle: .file) }
    private var forAI: Bool { plan.handoff.purpose == VideozaLink.purposeAI }
    /// "video" / "videos" — or, for an AI video's references (photos too), "item" / "items".
    private var things: String { forAI ? (plan.urls.count == 1 ? "item" : "items") : (plan.urls.count == 1 ? "video" : "videos") }
    private var tooBig: Bool { plan.free.map { $0 < plan.bytes + 300_000_000 } ?? false }

    var body: some View {
        NavigationStack {
            VStack(alignment: .leading, spacing: 16) {
                Label(plan.urls.count == 1 ? "Copy this \(things) to Videoza?" : "Copy these \(plan.urls.count) \(things) to Videoza?",
                      systemImage: "square.and.arrow.up.on.square")
                    .font(.title3.bold())
                Text(library.isLocalRoot
                     ? "These are in a folder kept on this iPhone, which Videoza can't read directly. Copies (\(size)) go into the folder the two apps share, and Videoza takes them from there."
                     : "Videoza isn't working on this drive folder yet, so it can't read these where they are. Copies (\(size)) would go onto this iPhone for it.")
                if !library.isLocalRoot {
                    Text("To edit without copying: open Videoza, tap the drive button at the top of its first screen, choose this same folder — then send again. It only has to be done once.")
                        .font(.footnote).foregroundStyle(.secondary)
                }
                Text("The originals aren't changed either way.").font(.footnote).foregroundStyle(.secondary)
                if tooBig {
                    Label("There isn't \(size) free on this iPhone.", systemImage: "exclamationmark.triangle.fill")
                        .font(.footnote).foregroundStyle(.yellow)
                }
                if let fraction {
                    ProgressView(value: fraction) { Text("Copying…").font(.footnote) }
                }
                if let problem { Text(problem).font(.footnote).foregroundStyle(.red) }
                Spacer()
                Button {
                    start()
                } label: { Text("Copy to Videoza").frame(maxWidth: .infinity) }
                    .buttonStyle(.borderedProminent)
                    .disabled(fraction != nil || tooBig)
            }
            .padding(20)
            .navigationTitle(forAI ? "Create AI Video" : "Send to Videoza")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { stop.set(); dismiss() }
                }
            }
        }
        .presentationDetents([.medium, .large])
    }

    private func start() {
        progress.fraction = 0
        problem = nil
        let plan = self.plan
        let stop = self.stop
        let progress = self.progress
        Task {
            let failed: String? = await Task.detached(priority: .userInitiated) {
                do {
                    try VideozaSend.copy(plan, progress: { f in Task { @MainActor in progress.fraction = f } }, stop: { stop.isSet })
                    return nil
                } catch is CancellationError {
                    VideozaLink.finish(inbox: plan.handoff.id)
                    return ""
                } catch {
                    VideozaLink.finish(inbox: plan.handoff.id)
                    return error.localizedDescription
                }
            }.value
            if let failed {
                progress.fraction = nil
                if !failed.isEmpty { problem = "The copy didn't finish: \(failed)" }
                return
            }
            await library.handOver(plan)
            dismiss()
        }
    }
}

/// How far a copy has got (nil: not copying).
@MainActor @Observable final class VideozaCopyProgress {
    var fraction: Double?
}

/// A flag a copy checks between files.
nonisolated final class VideozaStop: @unchecked Sendable {
    private let lock = NSLock()
    private var value = false
    var isSet: Bool { lock.lock(); defer { lock.unlock() }; return value }
    func set() { lock.lock(); value = true; lock.unlock() }
}

/// A finished video from Videoza: where should it go?
struct VideozaReceiveSheet: View {
    @Environment(Library.self) private var library
    @Environment(\.dismiss) private var dismiss
    let result: VideozaLink.Result
    @State private var folder: URL?
    @State private var choosing = false
    @State private var saving = false
    @State private var problem: String?
    @State private var cover: UIImage?
    @State private var confirmDiscard = false
    /// Mimic All Metadata / Make HDR, and the file they copy from.
    @State private var mimic = MimicModel()

    private var root: URL? { library.rootURL }
    /// (The two options are for a video: a picture from Videoza is filed as it is.)
    private var isVideo: Bool { ["mp4", "mov", "m4v"].contains((result.name as NSString).pathExtension.lowercased()) }

    /// Offered first: the folder its clips came from, else the folder on screen, else the top.
    private func firstChoice() -> URL? {
        guard let root else { return nil }
        if let rel = result.folderRel {
            let url = rel.isEmpty ? root : root.appendingPathComponent(rel, isDirectory: true)
            if FileManager.default.fileExists(atPath: url.path) { return url }
        }
        return library.path.last ?? root
    }

    private func name(_ url: URL) -> String {
        guard let root else { return url.lastPathComponent }
        if VideozaSend.same(url, root) { return root.lastPathComponent }
        return VideozaSend.rel(url, root: root) ?? url.lastPathComponent
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    HStack(spacing: 12) {
                        ZStack {
                            RoundedRectangle(cornerRadius: 10).fill(Color(white: 0.18))
                            if let cover { Image(uiImage: cover).resizable().scaledToFill() }
                            else { Image(systemName: "film").foregroundStyle(.secondary) }
                        }
                        .frame(width: 84, height: 84).clipShape(RoundedRectangle(cornerRadius: 10))
                        VStack(alignment: .leading, spacing: 4) {
                            Text(result.name).font(.headline).lineLimit(2)
                            Text("Made in Videoza \(result.made.formatted(.relative(presentation: .named)))")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
                Section {
                    if result.tags.isEmpty {
                        Text("No tags").foregroundStyle(.secondary)
                    } else {
                        Text(result.tags.joined(separator: " · "))
                    }
                } header: { Text("Tags it will have") } footer: {
                    Text("Every tag its clips had, joined, plus any added in Videoza. The clips themselves are as they were.")
                }
                Section("Save into") {
                    if let folder {
                        LabeledContent("Folder", value: name(folder))
                    }
                    Button { choosing = true } label: { Label("Choose Another Folder…", systemImage: "folder") }
                }
                if isVideo { MimicOptions(model: mimic, startAt: folder) }
                if let problem {
                    Section { Text(problem).foregroundStyle(.red).font(.footnote) }
                }
                Section {
                    Button(role: .destructive) { confirmDiscard = true } label: { Label("Don't Save It Here", systemImage: "xmark.bin") }
                } footer: {
                    Text(result.drivePath != nil
                         ? "The video stays where Videoza keeps it (Videoza/Exports on this drive)."
                         : "The copy handed over is removed. Videoza still has the video (in its Exports, or in AI Director's queue).")
                }
            }
            .navigationTitle("From Videoza")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Not Now") { close() }.disabled(saving)
                }
                ToolbarItem(placement: .confirmationAction) {
                    if saving { ProgressView() } else {
                        Button("Save Here") { save() }.disabled(folder == nil || (isVideo && mimic.waitingFor != nil))
                    }
                }
            }
            .sheet(isPresented: $choosing) {
                if let root {
                    FolderPicker(root: root, confirmTitle: "Save Here", startAt: folder) { picked in
                        folder = picked
                        choosing = false
                    }
                }
            }
            .confirmationDialog("Don't save “\(result.name)” in Photo Browser?", isPresented: $confirmDiscard, titleVisibility: .visible) {
                Button("Don't Save It Here", role: .destructive) {
                    let id = result.id
                    Task {
                        await Task.detached(priority: .utility) { VideozaLink.finish(outbox: id) }.value
                        close()
                    }
                }
                Button("Cancel", role: .cancel) {}
            }
        }
        .task {
            if folder == nil { folder = firstChoice() }
            if cover == nil, let name = result.cover, let dir = VideozaLink.outbox(result.id) {
                let path = dir.appendingPathComponent(name).path
                cover = await Task.detached(priority: .utility) { UIImage(contentsOfFile: path) }.value
            }
        }
    }

    private func close() {
        VideozaBridge.showing.remove(result.id)
        dismiss()
    }

    private func save() {
        guard let folder else { return }
        saving = true
        problem = nil
        let choice = isVideo ? mimic.choice : MimicChoice()
        Task {
            let failed = await library.fileVideozaResult(result, into: folder, mimic: choice)
            saving = false
            if let failed { problem = failed } else { close() }
        }
    }
}
