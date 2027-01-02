import SwiftUI
import AVFoundation
import ImageIO
import UniformTypeIdentifiers
import UIKit

/// **Mimic All Metadata** — what a video new to the drive can be given from a video that is already there (a
/// video that came from Videoza; a video downloaded in the Astria.ai Browser).
///
/// The person picks a video in one of the folders and the new one takes its details — everything written inside
/// it (its capture date in the clock it was taken by, its place, the camera, and every other item its container
/// holds), its file dates, its tags and its caption. Everything but its name. The reference is **only read**.
/// What is deliberately *not* copied: what ties a video to one particular other file (a Live Photo's pairing —
/// `MimicMath.drops`), and Favorite / To AI, which are the person's marks on *that* file rather than facts
/// about it. **It never re-encodes**: the video's own picture and sound are carried across untouched.
///
/// (There was a second option, **Make HDR** — the reference's HDR colours and brightness put on the new video.
/// The owner tried it on the iPhone on Jan 2, 2027, found it didn't work well, and had it taken out. Don't put
/// it back without being asked.)
///
/// **How it is written.** The video is already in its folder. A new version is made beside it as a hidden
/// temporary file (`DriveWriter.tempURL`) and swapped in, the tags it carries kept — or, when its container has
/// to change (an MP4 mimicking a QuickTime movie becomes one, so that every item has somewhere to go), renamed
/// in under the new ending and the first copy removed. If anything fails the video stays exactly as it arrived,
/// and the reason is said.
///
/// Everything here that reads or writes a file is `nonisolated` and `@concurrent`; the arithmetic is
/// `MimicMath` (tested on Linux).
nonisolated struct MimicChoice: Sendable, Equatable {
    var reference: URL?
    var mimic = false
    var isActive: Bool { reference != nil && mimic }
}

nonisolated enum MediaMimic {
    /// What was read of the file to copy from.
    nonisolated struct Reference: Sendable, Equatable {
        var url: URL
        var isVideo: Bool
        var created: Date?
        var modified: Date?
    }

    /// Details written into a video that has none of its own to keep (a download): when it was made, and what
    /// made it. Only used when nothing is being mimicked.
    nonisolated struct Stamp: Sendable, Equatable {
        var date: Date?
        var comment: String?
        var software: String?
    }

    nonisolated enum Problem: Error, Sendable, Equatable {
        case unreadable, referenceUnreadable, cancelled, failed(String)
        var message: String {
            switch self {
            case .unreadable: return "The video couldn't be read, so it was left as it arrived."
            case .referenceUnreadable: return "The file to copy from couldn't be read, so the video was left as it arrived."
            case .cancelled: return "Stopped. The video was left as it arrived."
            case .failed(let why): return "The video was left as it arrived" + (why.isEmpty ? "." : ": \(why)")
            }
        }
    }

    /// The new version, still a temporary file beside the video.
    nonisolated struct Made: Sendable {
        var temp: URL
        var ending: String
        /// Only its date and place could be written (the container refused something else of the reference's).
        var reduced = false
    }

    // MARK: Reading the reference

    static func isPicture(_ url: URL) -> Bool {
        UTType(filenameExtension: url.pathExtension.lowercased())?.conforms(to: .image) ?? false
    }

    @concurrent static func inspect(_ url: URL) async -> Reference? {
        guard FileManager.default.fileExists(atPath: url.path) else { return nil }
        let values = try? url.resourceValues(forKeys: [.creationDateKey, .contentModificationDateKey])
        var reference = Reference(url: url, isVideo: false, created: values?.creationDate,
                                  modified: values?.contentModificationDate)
        if isPicture(url) {
            guard let source = CGImageSourceCreateWithURL(url as CFURL, nil), CGImageSourceGetCount(source) > 0 else { return nil }
            return reference
        }
        guard (try? await AVURLAsset(url: url).loadTracks(withMediaType: .video).first) != nil else { return nil }
        reference.isVideo = true
        return reference
    }

    // MARK: The details that go across

    private static func item(_ id: AVMetadataIdentifier, _ value: String) -> AVMetadataItem {
        let item = AVMutableMetadataItem()
        item.identifier = id
        item.value = value as NSString
        return item
    }

    private static func name(of item: AVMetadataItem) -> String {
        item.identifier?.rawValue ?? (item.key as? String) ?? ""
    }

    private static func isDate(_ item: AVMetadataItem) -> Bool {
        item.commonKey == .commonKeyCreationDate || item.identifier == .quickTimeMetadataCreationDate
            || item.identifier == .commonIdentifierCreationDate
    }

    private static func isPlace(_ item: AVMetadataItem) -> Bool {
        item.commonKey == .commonKeyLocation || item.identifier == .quickTimeMetadataLocationISO6709
            || item.identifier == .commonIdentifierLocation
    }

    /// Everything a reference **video** carries, as it carries it — its date and its place written again under
    /// both names a reader looks for (so they survive whichever container the new video is in).
    private static func carried(fromVideo url: URL) async -> [AVMetadataItem] {
        let asset = AVURLAsset(url: url)
        var items: [AVMetadataItem] = []
        for format in (try? await asset.load(.availableMetadataFormats)) ?? [] {
            items += (try? await asset.loadMetadata(for: format)) ?? []
        }
        items = items.filter { !MimicMath.drops(key: name(of: $0)) }
        var date: String?, place: String?
        for item in items {
            if date == nil, isDate(item) {
                // (As it is written — "2024-06-01T14:03:22-0500" — so the clock it was taken by is kept.)
                date = try? await item.load(.stringValue)
                if date == nil, let moment = try? await item.load(.dateValue) { date = MimicMath.videoDate(moment, minutes: nil) }
            }
            if place == nil, isPlace(item) { place = try? await item.load(.stringValue) }
        }
        if let date {
            items.removeAll(where: isDate)
            items += [item(.commonIdentifierCreationDate, date), item(.quickTimeMetadataCreationDate, date)]
        }
        if let place {
            items.removeAll(where: isPlace)
            items += [item(.quickTimeMetadataLocationISO6709, place), item(.commonIdentifierLocation, place)]
        }
        return items
    }

    /// What a reference **photo** says of itself, as a video writes the same things: when, where, and the camera.
    private static func carried(fromPhoto url: URL) -> [AVMetadataItem] {
        guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
              let props = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any] else { return [] }
        let exif = (props[kCGImagePropertyExifDictionary] as? [CFString: Any]) ?? [:]
        let tiff = (props[kCGImagePropertyTIFFDictionary] as? [CFString: Any]) ?? [:]
        var items: [AVMetadataItem] = []
        let written = (exif[kCGImagePropertyExifDateTimeOriginal] as? String) ?? (exif[kCGImagePropertyExifDateTimeDigitized] as? String)
            ?? (tiff[kCGImagePropertyTIFFDateTime] as? String)
        if let written, let read = MimicMath.exifDate(written, offset: exif[kCGImagePropertyExifOffsetTimeOriginal] as? String) {
            let date = MimicMath.videoDate(read.date, minutes: read.minutes)
            items += [item(.commonIdentifierCreationDate, date), item(.quickTimeMetadataCreationDate, date)]
        }
        if let gps = props[kCGImagePropertyGPSDictionary] as? [CFString: Any],
           let lat = gps[kCGImagePropertyGPSLatitude] as? Double, let lon = gps[kCGImagePropertyGPSLongitude] as? Double {
            let south = (gps[kCGImagePropertyGPSLatitudeRef] as? String)?.uppercased() == "S"
            let west = (gps[kCGImagePropertyGPSLongitudeRef] as? String)?.uppercased() == "W"
            var height = gps[kCGImagePropertyGPSAltitude] as? Double
            if let h = height, (gps[kCGImagePropertyGPSAltitudeRef] as? Int) == 1 { height = -h }
            if let place = MimicMath.iso6709(latitude: south ? -abs(lat) : abs(lat), longitude: west ? -abs(lon) : abs(lon), altitude: height) {
                items += [item(.quickTimeMetadataLocationISO6709, place), item(.commonIdentifierLocation, place)]
            }
        }
        if let make = tiff[kCGImagePropertyTIFFMake] as? String, !make.isEmpty {
            items += [item(.quickTimeMetadataMake, make), item(.commonIdentifierMake, make)]
        }
        if let model = tiff[kCGImagePropertyTIFFModel] as? String, !model.isEmpty {
            items += [item(.quickTimeMetadataModel, model), item(.commonIdentifierModel, model)]
        }
        if let software = tiff[kCGImagePropertyTIFFSoftware] as? String, !software.isEmpty {
            items += [item(.quickTimeMetadataSoftware, software), item(.commonIdentifierSoftware, software)]
        }
        return items
    }

    /// The video's own details, with what a download is stamped with added where the video says nothing itself.
    private static func own(of asset: AVURLAsset, stamp: Stamp?) async -> [AVMetadataItem] {
        var items = (try? await asset.load(.metadata)) ?? []
        guard let stamp else { return items }
        if let date = stamp.date, !items.contains(where: isDate) {
            let text = MimicMath.videoDate(date, minutes: nil)
            items += [item(.commonIdentifierCreationDate, text), item(.quickTimeMetadataCreationDate, text)]
        }
        if let comment = stamp.comment, !comment.isEmpty,
           !items.contains(where: { $0.commonKey == .commonKeyDescription || $0.identifier == .quickTimeMetadataDescription }) {
            items += [item(.commonIdentifierDescription, comment), item(.quickTimeMetadataDescription, comment)]
        }
        if let software = stamp.software, !software.isEmpty,
           !items.contains(where: { $0.commonKey == .commonKeySoftware || $0.identifier == .quickTimeMetadataSoftware }) {
            items += [item(.commonIdentifierSoftware, software), item(.quickTimeMetadataSoftware, software)]
        }
        return items
    }

    // MARK: Making the new version

    /// A new version of `video` beside it (a hidden temporary file): carrying the reference's details
    /// (`choice.mimic`) or — not asked — stamped with `stamp`. A pass-through: the video's own data is carried
    /// across untouched. `video` itself is only read here.
    @concurrent static func make(_ video: URL, choice: MimicChoice, stamp: Stamp?,
                                 progress: @escaping @Sendable (Double) -> Void,
                                 cancelled: @escaping @Sendable () -> Bool) async -> Result<Made, Problem> {
        let asset = AVURLAsset(url: video)
        guard (try? await asset.loadTracks(withMediaType: .video).first) != nil else { return .failure(.unreadable) }
        var reference: Reference?
        if choice.isActive, let url = choice.reference {
            reference = await inspect(url)
            if reference == nil { return .failure(.referenceUnreadable) }
        }
        let mimics = choice.mimic && reference != nil
        var items: [AVMetadataItem]
        if mimics, let reference {
            if reference.isVideo { items = await carried(fromVideo: reference.url) } else { items = carried(fromPhoto: reference.url) }
        } else {
            items = await own(of: asset, stamp: stamp)
        }
        // Tried with everything first. A container that refuses some item of another file's is tried once more
        // with the two that matter most — when and where — which are written fresh here and always fit.
        var lists = [items]
        if mimics { lists.append(items.filter { isDate($0) || isPlace($0) }) }

        let ending = MimicMath.ending(video: video.pathExtension, reference: reference?.url.pathExtension,
                                      referenceIsVideo: reference?.isVideo ?? false, mimic: mimics)
        let type: AVFileType = ending == "mp4" ? .mp4 : (ending == "m4v" ? .m4v : .mov)
        let temp = DriveWriter.tempURL(for: video.deletingPathExtension().appendingPathExtension(ending))
        var reduced = false
        var why = ""
        var written = false
        for (n, list) in lists.enumerated() {
            // The video's own data, untouched: only what is written about it changes.
            guard let session = AVAssetExportSession(asset: asset, presetName: AVAssetExportPresetPassthrough) else {
                return .failure(.failed("this iPhone can't write that kind of video."))
            }
            guard session.supportedFileTypes.contains(type) else { return .failure(.failed("it can't be written as a .\(ending) file.")) }
            try? FileManager.default.removeItem(at: temp)
            session.outputURL = temp
            session.outputFileType = type
            session.metadata = list

            let watch = Task {
                while !Task.isCancelled {
                    if cancelled() { session.cancelExport() }
                    progress(Double(session.progress))
                    try? await Task.sleep(nanoseconds: 250_000_000)
                }
            }
            await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
                session.exportAsynchronously { done.resume() }
            }
            watch.cancel()
            if session.status == .completed {
                written = true
                reduced = n > 0
                break
            }
            why = session.error?.localizedDescription ?? ""
            try? FileManager.default.removeItem(at: temp)
            if session.status == .cancelled || cancelled() { return .failure(.cancelled) }
        }
        guard written else { return .failure(.failed(why)) }
        progress(1)
        return .success(Made(temp: temp, ending: ending, reduced: reduced))
    }

    /// Puts the new version where the video is. Under the same name it is swapped in; under a new ending it is
    /// renamed in beside it and the first copy — the one that had just been placed — goes. Returns where the
    /// video now is (nil: it couldn't be done, and the video is as it was).
    ///
    /// The video is never put at risk: it is replaced in one step or not at all (no "remove, then move" — by now
    /// it may be the only copy there is), and if it has been moved or deleted while the new version was being
    /// made, nothing is put back in its old place.
    static func place(_ made: Made, over video: URL) -> URL? {
        let fm = FileManager.default
        guard fm.fileExists(atPath: video.path) else {
            try? fm.removeItem(at: made.temp)
            return nil
        }
        let carried = SharedTags.carriedAttributes(of: video)   // the tags the file carries stay with it
        if made.ending == video.pathExtension.lowercased() {
            guard (try? fm.replaceItemAt(video, withItemAt: made.temp)) != nil else {
                try? fm.removeItem(at: made.temp)
                return nil
            }
            SharedTags.restoreAttributes(carried, to: video)
            DriveWriter.fullSyncFileAndParent(video)
            return video
        }
        let folder = video.deletingLastPathComponent()
        let base = video.deletingPathExtension().lastPathComponent
        let target = FileActions.uniqueDestination(for: base + "." + made.ending, in: folder)
        do { try DriveWriter.moveItem(at: made.temp, to: target) } catch {
            try? fm.removeItem(at: made.temp)
            return nil
        }
        SharedTags.restoreAttributes(carried, to: target)
        try? fm.removeItem(at: video)
        DriveWriter.fullSyncFileAndParent(target)
        return target
    }

    /// A file's two dates, as the file system has them.
    static func fileDates(of url: URL) -> (created: Date?, modified: Date?) {
        let had = try? url.resourceValues(forKeys: [.creationDateKey, .contentModificationDateKey])
        return (had?.creationDate, had?.contentModificationDate)
    }

    static func setFileDates(_ dates: (created: Date?, modified: Date?), on video: URL) {
        var set: [FileAttributeKey: Any] = [:]
        if let created = dates.created { set[.creationDate] = created }
        if let modified = dates.modified { set[.modificationDate] = modified }
        if !set.isEmpty { try? FileManager.default.setAttributes(set, ofItemAtPath: video.path) }
    }
}

// MARK: - The app's side

/// What came of it: where the video now is, what to say if it had to be left as it arrived (`problem`), and
/// anything worth saying although it was done (`note`).
nonisolated struct MimicOutcome: Sendable {
    var file: URL
    var problem: String?
    var note: String?
}

/// A flag the export's watcher reads from its own thread, set from the main actor when Stop is pressed.
nonisolated final class MimicStop: @unchecked Sendable {
    private let lock = NSLock()
    private var value = false
    var isSet: Bool { lock.lock(); defer { lock.unlock() }; return value }
    func set() { lock.lock(); value = true; lock.unlock() }
}

extension Library {
    /// `video` has just been placed on the drive. It is given what was asked for — the reference's details, or
    /// (not asked) a download's stamp — and the reference's file dates, tags and caption. When something
    /// couldn't be done the video is as it arrived, and `problem` says why.
    func applyMimic(_ choice: MimicChoice, stamp: MediaMimic.Stamp? = nil, to video: URL) async -> MimicOutcome {
        guard choice.isActive || stamp != nil else { return MimicOutcome(file: video) }
        let hold = BackgroundTaskHolder()
        hold.begin(name: "Video details")
        defer { hold.end() }
        let name = video.lastPathComponent
        let activity = beginActivity("Writing “\(name)”’s details")
        // (Its own dates, as it was filed: a new version is a new file, and they are put back on it — unless it is
        // to have another file's.)
        let ownDates = await Task.detached(priority: .utility) { MediaMimic.fileDates(of: video) }.value
        let stop = MimicStop()
        let watching = Task { [weak self] in
            while !Task.isCancelled {
                if self?.isActivityCancelled(activity) ?? true { stop.set() }
                try? await Task.sleep(nanoseconds: 300_000_000)
            }
        }
        let made = await MediaMimic.make(video, choice: choice, stamp: stamp, progress: { fraction in
            Task { @MainActor in self.setActivity(activity, fraction: fraction) }
        }, cancelled: { stop.isSet })
        watching.cancel()
        switch made {
        case .failure(let problem):
            endActivity(activity)
            return MimicOutcome(file: video, problem: problem.message)
        case .success(let made):
            let placed: URL? = await Task.detached(priority: .userInitiated) { MediaMimic.place(made, over: video) }.value
            guard let placed else {
                endActivity(activity)
                return MimicOutcome(file: video, problem: "The new version couldn't be put in place, so the video was left as it arrived.")
            }
            // (Under a new ending it is a new path: everything kept by path goes with it.)
            if placed.path != video.path { itemMoved(from: video, to: placed) }
            if choice.isActive, choice.mimic, let reference = choice.reference {
                await Task.detached(priority: .utility) { MediaMimic.setFileDates(MediaMimic.fileDates(of: reference), on: placed) }.value
                copyTags([(from: reference, to: placed)])
                if let words = captions[reference.path], !words.isEmpty, (captions[placed.path] ?? "").isEmpty {
                    setCaption(words, for: placed)
                }
            } else {
                await Task.detached(priority: .utility) { MediaMimic.setFileDates(ownDates, on: placed) }.value
            }
            endActivity(activity)
            contentDidChange(under: placed.deletingLastPathComponent())
            return MimicOutcome(file: placed, note: made.reduced
                                ? "Only its date and place could be written inside the video; this kind of file wouldn't take the other details."
                                : nil)
        }
    }
}

// MARK: - The option, on a screen

/// What the switch and the chosen video come to.
@MainActor @Observable final class MimicModel {
    var mimic = false
    private(set) var reference: URL?
    private(set) var facts: MediaMimic.Reference?
    private(set) var reading = false

    var wants: Bool { mimic }

    /// Why it can't go ahead yet (nil: it can).
    var waitingFor: String? {
        guard wants else { return nil }
        if reference == nil { return "Choose the video to copy from." }
        if reading { return "Reading that video…" }
        if facts == nil { return "That video couldn't be read. Choose another." }
        return nil
    }

    var choice: MimicChoice { MimicChoice(reference: wants ? reference : nil, mimic: mimic) }

    func choose(_ url: URL) {
        reference = url
        facts = nil
        reading = true
        Task {
            let read = await MediaMimic.inspect(url)
            guard reference == url else { return }
            facts = read
            reading = false
        }
    }
}

/// The section a Form shows for it: the switch, and the video it copies from.
struct MimicOptions: View {
    @Bindable var model: MimicModel
    /// Where the picker opens (the folder the video is going into).
    var startAt: URL?
    @Environment(Library.self) private var library
    @State private var choosing = false

    var body: some View {
        Section {
            Toggle(isOn: $model.mimic) { Label("Mimic All Metadata", systemImage: "doc.on.doc") }
            if model.wants {
                Button { choosing = true } label: { chosen }
                    .sheet(isPresented: $choosing) {
                        if let root = library.rootURL {
                            MimicFilePicker(root: root, startAt: model.reference?.deletingLastPathComponent() ?? startAt) { url in
                                model.choose(url)
                            }
                            .environment(library)
                        }
                    }
                if model.reference != nil, let waiting = model.waitingFor {
                    Text(waiting).font(.footnote).foregroundStyle(.orange)
                }
            }
        } header: {
            Text("Make it like another video")
        } footer: {
            Text("Gives the video everything another video says of itself — its dates, its place, the camera, its tags and caption; all but its name. Its picture and sound are not touched, and the video you choose is only read.")
        }
    }

    @ViewBuilder private var chosen: some View {
        if let reference = model.reference {
            HStack(spacing: 10) {
                Image(systemName: "film").foregroundStyle(.secondary)
                VStack(alignment: .leading, spacing: 2) {
                    Text(reference.lastPathComponent).lineLimit(1).truncationMode(.middle).foregroundStyle(.primary)
                    Text(line).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
                Spacer(minLength: 0)
                Text("Change").font(.footnote)
            }
        } else {
            Label("Choose the Video to Copy From…", systemImage: "folder")
        }
    }

    private var line: String {
        if model.reading { return "Reading…" }
        guard let facts = model.facts else { return "Couldn't be read" }
        var parts = [facts.url.deletingLastPathComponent().lastPathComponent]
        if let made = facts.created ?? facts.modified { parts.append(made.formatted(date: .abbreviated, time: .shortened)) }
        return parts.joined(separator: " · ")
    }
}

/// Picks one **video** from the drive — the one to copy from. Folders are browsed as in the reference-photo
/// picker; a folder's videos are shown **newest first** (by the date each was taken, where that is already
/// known, else its file's date), each with **its length** on the tile and its date under it — two takes of the
/// same scene are told apart by those. A tap chooses and closes. Only videos: a photo has no place here.
struct MimicFilePicker: View {
    @Environment(Library.self) private var library
    @Environment(\.dismiss) private var dismiss
    let root: URL
    let onPick: (URL) -> Void
    @State private var here: URL
    @State private var folders: [Entry] = []
    @State private var videos: [Entry] = []
    /// The date each video is ordered and labelled by.
    @State private var dates: [URL: Date] = [:]
    @State private var loading = true

    private let columns = [GridItem(.adaptive(minimum: 104, maximum: 104), spacing: 6, alignment: .top)]

    init(root: URL, startAt: URL?, onPick: @escaping (URL) -> Void) {
        self.root = root
        self.onPick = onPick
        var start = root
        if let startAt, FileManager.default.fileExists(atPath: startAt.path) {
            let top = root.standardizedFileURL.pathComponents, there = startAt.standardizedFileURL.pathComponents
            if there.count >= top.count, Array(there.prefix(top.count)) == top { start = startAt }
        }
        _here = State(initialValue: start)
    }

    private var atTop: Bool { here.standardizedFileURL.path == root.standardizedFileURL.path }

    var body: some View {
        NavigationStack {
            ScrollView {
                if loading {
                    ProgressView().padding(.top, 40)
                } else {
                    if !folders.isEmpty {
                        VStack(spacing: 0) {
                            ForEach(folders) { folder in
                                Button { here = folder.url } label: {
                                    HStack {
                                        Label(folder.name, systemImage: "folder").foregroundStyle(.primary)
                                        Spacer()
                                        Image(systemName: "chevron.right").font(.caption).foregroundStyle(.secondary)
                                    }
                                    .padding(.horizontal, 12).padding(.vertical, 9)
                                }
                                Divider().padding(.leading, 12)
                            }
                        }
                    }
                    if videos.isEmpty {
                        ContentUnavailableView("No Videos Here", systemImage: "film",
                                               description: Text(folders.isEmpty ? "Go Up to choose from another folder." : "Open a folder, or go Up."))
                    } else {
                        LazyVGrid(columns: columns, spacing: 10) {
                            ForEach(videos) { entry in
                                MimicVideoTile(entry: entry, date: dates[entry.url])
                                    .contentShape(Rectangle())
                                    .onTapGesture { onPick(entry.url); dismiss() }
                            }
                        }
                        .padding(8)
                    }
                }
            }
            .navigationTitle("Copy From")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            }
            .safeAreaInset(edge: .top, spacing: 0) {
                HStack(spacing: 10) {
                    Button { here = here.deletingLastPathComponent() } label: { Label("Up", systemImage: "chevron.up") }
                        .disabled(atTop)
                    Label(atTop ? (library.rootName.isEmpty ? "Drive" : library.rootName) : here.lastPathComponent, systemImage: "folder")
                        .lineLimit(1).truncationMode(.middle).font(.subheadline.weight(.medium))
                    Spacer()
                    if !videos.isEmpty { Text("Newest first").font(.caption).foregroundStyle(.secondary) }
                }
                .padding(.horizontal, 12).padding(.vertical, 8)
                .background(.bar)
            }
            .task(id: here) {
                loading = true
                let all = await library.listing(of: here, sort: .nameAsc)
                if Task.isCancelled { return }
                folders = all.filter { $0.isFolder && !library.isUnderHiddenFolder($0.url.path) }
                let found = all.filter { $0.kind == .video && !isWebVideo($0.url) && !library.isHiddenFile($0.url) }
                // The date each was taken, where the app already knows it (no file is opened for this); else
                // the file's own. Settled once, here — the order doesn't move under the finger afterwards.
                let known = MetadataLoader.cachedCaptureDates(for: found).known
                var when: [URL: Date] = [:]
                for entry in found { when[entry.url] = known[entry.url] ?? entry.modified }
                dates = when
                videos = found.sorted { a, b in
                    let da = when[a.url] ?? .distantPast, db = when[b.url] ?? .distantPast
                    return da == db ? a.name.localizedStandardCompare(b.name) == .orderedAscending : da > db
                }
                loading = false
            }
        }
    }
}

/// One video in the picker: its picture, **its length** on it, and the date it is ordered by under it.
private struct MimicVideoTile: View {
    let entry: Entry
    let date: Date?
    @State private var length: String?

    var body: some View {
        VStack(spacing: 3) {
            DuplicateThumb(entry: entry, side: 104)
                .overlay(alignment: .bottomTrailing) {
                    if let length {
                        Text(length)
                            .font(.caption2.weight(.semibold).monospacedDigit()).foregroundStyle(.white)
                            .padding(.horizontal, 5).padding(.vertical, 2)
                            .background(.black.opacity(0.65), in: Capsule())
                            .padding(4)
                    }
                }
            if let date {
                Text(date.formatted(date: .abbreviated, time: .shortened))
                    .font(.caption2).foregroundStyle(.secondary).lineLimit(1).minimumScaleFactor(0.8)
            }
        }
        .frame(width: 104)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel([entry.name, length.map { "length \($0)" }, date?.formatted(date: .abbreviated, time: .shortened)].compactMap { $0 }.joined(separator: ", "))
        .accessibilityAddTraits(.isButton)
        .task(id: entry.id) {
            // (From the app's own store of such things where it is there; else read once, off the main actor,
            // and kept — as a grid tile does.)
            let seconds = await MetadataLoader.mediaSpec(for: entry).duration
            guard seconds.isFinite, seconds > 0 else { return }
            let whole = Int(seconds.rounded())
            length = whole >= 3600 ? String(format: "%d:%02d:%02d", whole / 3600, whole % 3600 / 60, whole % 60)
                                   : String(format: "%d:%02d", whole / 60, whole % 60)
        }
    }
}
