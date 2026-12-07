/// Media types — the Photos app's list (Selfies, Live Photos, Portraits, Panoramas, Slo-Mo, Bursts, Screenshots,
/// Screen Recordings, RAW), told from each file by what the camera wrote into it.
///
/// Photos keeps these as flags in its own library; a file on the drive has only what's inside it, so each type
/// is read from the marks an iPhone leaves:
///
///   selfie      the lens is the front camera — Exif LensModel says "front", Apple's maker note says camera 6,
///               or a video's `com.apple.quicktime.camera.lens_model` / `.camera.identifier` does
///   live        the still of a Live Photo: a same-named movie beside it carrying its identifier
///   portrait    Exif CustomRendered 7 / 8 (Apple's Portrait / Portrait HDR), or the maker note's capture type 2
///   panorama    Exif CustomRendered 6, or a camera's photo at least twice as wide as tall (or tall as wide)
///               and 4,000 pixels along
///   slomo       a video recorded at 100 frames a second or more
///   burst       Apple's maker note carries a burst identifier
///   screenshot  Exif UserComment "Screenshot" (what iOS writes), macOS's screen-capture attribute, a name that
///               says so, or a PNG with no camera and exactly an iPhone's or iPad's screen size
///   screenrec   a video named as iOS / macOS name their screen recordings, or of exactly an iPhone's or iPad's
///               screen size with no camera named in it
///   raw         a RAW file, by its extension
///
/// **Photo Browser for Mac reads the same marks by the same rules (`mac/media_types.py`) — keep the two in step.**
/// A file whose marks were stripped (a re-encode, a messaging app) is simply none of these: nothing is ever
/// guessed from how a picture looks.
///
/// Reading is ImageIO / AVFoundation per file, so — like capture dates and media specs — what's found is kept
/// between launches (Application Support/`mediaTypes.json`, keyed `path|mtime|size` like the thumbnail cache, so
/// an in-place edit is read again), every read is off the main actor, time-boxed and at most eight abreast.
/// Nothing is read until a media type is chosen.

import AVFoundation
import Foundation
import ImageIO

/// One of the Photos app's media types. The raw values are the keys Photo Browser for Mac uses.
nonisolated enum MediaType: String, CaseIterable, Identifiable, Codable, Sendable, Hashable {
    case selfie, live, portrait, panorama, slomo, burst, screenshot
    case screenRecording = "screenrec"
    case raw

    var id: String { rawValue }

    var title: String {
        switch self {
        case .selfie:          return "Selfies"
        case .live:            return "Live Photos"
        case .portrait:        return "Portraits"
        case .panorama:        return "Panoramas"
        case .slomo:           return "Slo-Mo"
        case .burst:           return "Bursts"
        case .screenshot:      return "Screenshots"
        case .screenRecording: return "Screen Recordings"
        case .raw:             return "RAW"
        }
    }

    /// The SF Symbol the Photos app shows beside each.
    var symbol: String {
        switch self {
        case .selfie:          return "person.crop.square"
        case .live:            return "livephoto"
        case .portrait:        return "cube"
        case .panorama:        return "pano"
        case .slomo:           return "slowmo"
        case .burst:           return "square.stack.3d.down.right"
        case .screenshot:      return "camera.viewfinder"
        case .screenRecording: return "record.circle"
        case .raw:             return "camera.aperture"
        }
    }
}

nonisolated enum MediaTypes {

    // MARK: - The rules (the same list `mac/media_types.py` goes down)

    /// What was read of a photo that a media type is told by.
    nonisolated struct PhotoMarks: Sendable {
        var make = ""
        var lens = ""
        var comment = ""
        var customRendered: Int? = nil
        var burst = false
        var captureType: Int? = nil        // Apple's maker note 20: 1 ProRAW, 2 Portrait, 10 Photo …
        var cameraType: Int? = nil         // Apple's maker note 46: 0 back wide, 1 back, 6 front
        var width = 0
        var height = 0
    }

    /// What was read of a video.
    nonisolated struct VideoMarks: Sendable {
        var make = ""
        var lens = ""
        var cameraID = ""
        var fps = 0.0
        var width = 0
        var height = 0
    }

    static let rawExtensions: Set<String> = ["dng", "raw", "cr2", "cr3", "nef", "arw", "raf", "rw2", "orf", "srw",
                                             "pef", "sr2", "3fr", "erf", "nrw"]
    static let slomoFPS = 100.0            // 120 and 240 are what phones record; nothing ordinary reaches 100
    static let panoRatio = 2.0             // twice as long as it is high…
    static let panoLong = 4000             // …and this many pixels along: a camera's sweep, not a cropped banner

    /// The screens iPhones and iPads have had, in pixels (short side × 10,000 + long side) — what a screenshot
    /// or a screen recording measures when nothing else in the file says what it is. The two sizes any picture
    /// might have (768×1024, 1536×2048) and 1080×1920 are left out on purpose.
    static let screens: Set<Int> = {
        let sizes: [(Int, Int)] = [
            (640, 960), (640, 1136), (750, 1334), (1242, 2208), (1125, 2436), (828, 1792), (1242, 2688),
            (1170, 2532), (1284, 2778), (1080, 2340), (1179, 2556), (1290, 2796), (1206, 2622), (1320, 2868),
            (1260, 2736), (1668, 2224), (1668, 2388), (2048, 2732), (1620, 2160), (1640, 2360), (1488, 2266),
            (1668, 2420), (2064, 2752), (1032, 1376),
        ]
        return Set(sizes.map { $0.0 * 10_000 + $0.1 })
    }()

    /// A recording's sides are even numbers, so an odd screen size is met one pixel either way too.
    static let recordingScreens: Set<Int> = {
        var out = screens
        for code in screens where (code / 10_000) % 2 == 1 {
            out.insert(code - 10_000)
            out.insert(code + 10_000)
        }
        return out
    }()

    static func isScreenSize(_ width: Int, _ height: Int, recording: Bool = false) -> Bool {
        guard width > 0, height > 0 else { return false }
        let code = min(width, height) * 10_000 + max(width, height)
        return (recording ? recordingScreens : screens).contains(code)
    }

    static func isRAW(_ url: URL) -> Bool { rawExtensions.contains(url.pathExtension.lowercased()) }

    private static func isFront(_ lens: String) -> Bool {
        let low = lens.lowercased()
        return low.contains("front") || low.contains("truedepth")
    }

    private static func saysScreenshot(_ name: String) -> Bool {
        let low = name.lowercased()
        return low.contains("screenshot") || low.contains("screen shot")
    }

    private static func namedAsRecording(_ name: String) -> Bool {
        let low = name.lowercased()
        return ["screenrecording_", "screenrecording-", "screenrecording ", "rpreplay_", "rpreplay-",
                "screen recording "].contains { low.hasPrefix($0) }
    }

    /// A photo's types from what was read of it. `screenCapture`: macOS's own mark on the file.
    static func photoTypes(name: String, marks: PhotoMarks, live: Bool, screenCapture: Bool = false) -> Set<MediaType> {
        let ext = (name as NSString).pathExtension.lowercased()
        var out: Set<MediaType> = []
        if rawExtensions.contains(ext) { out.insert(.raw) }
        if live { out.insert(.live) }
        if marks.burst { out.insert(.burst) }
        let comment = marks.comment.trimmingCharacters(in: .whitespacesAndNewlines)
        var shot = comment.lowercased() == "screenshot" || saysScreenshot(name)
        if !shot, ext == "png", marks.make.isEmpty, !comment.hasPrefix("AI-generated"),
           screenCapture || isScreenSize(marks.width, marks.height) {
            shot = true
        }
        if shot {
            out.insert(.screenshot)
            return out                                   // a screenshot is nothing else a camera makes
        }
        if isFront(marks.lens) || marks.cameraType == 6 { out.insert(.selfie) }
        if marks.customRendered == 7 || marks.customRendered == 8 || marks.captureType == 2 { out.insert(.portrait) }
        if marks.customRendered == 6 {
            out.insert(.panorama)
        } else if !marks.make.isEmpty, !out.contains(.portrait), marks.width > 0, marks.height > 0 {
            let long = max(marks.width, marks.height), short = max(1, min(marks.width, marks.height))
            if long >= panoLong, Double(long) / Double(short) >= panoRatio { out.insert(.panorama) }
        }
        return out
    }

    /// A video's types from what was read of it.
    static func videoTypes(name: String, marks: VideoMarks) -> Set<MediaType> {
        if namedAsRecording(name)
            || (marks.make.isEmpty && marks.lens.isEmpty && isScreenSize(marks.width, marks.height, recording: true)) {
            return [.screenRecording]
        }
        var out: Set<MediaType> = []
        if marks.fps >= slomoFPS { out.insert(.slomo) }
        if isFront(marks.lens) || marks.cameraID.trimmingCharacters(in: .whitespaces).lowercased() == "front" {
            out.insert(.selfie)
        }
        return out
    }

    // MARK: - Reading a file

    /// The media types of one photo or video, read from the file. nil when it couldn't be opened at all (asked
    /// again another time, never kept).
    @concurrent static func read(_ entry: Entry) async -> Set<MediaType>? {
        switch entry.kind {
        case .image: return await readPhoto(entry.url)
        case .video: return await readVideo(entry.url)
        default:     return []
        }
    }

    @concurrent private static func readPhoto(_ url: URL) async -> Set<MediaType>? {
        let name = url.lastPathComponent
        guard let src = CGImageSourceCreateWithURL(url as CFURL, [kCGImageSourceShouldCache: false] as CFDictionary),
              let props = CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [CFString: Any] else {
            // Not a picture ImageIO can open: a RAW it doesn't know is still a RAW; anything else is unknown.
            return isRAW(url) ? [.raw] : (FileManager.default.isReadableFile(atPath: url.path) ? [] : nil)
        }
        var marks = PhotoMarks()
        marks.width = (props[kCGImagePropertyPixelWidth] as? Int) ?? 0
        marks.height = (props[kCGImagePropertyPixelHeight] as? Int) ?? 0
        if let tiff = props[kCGImagePropertyTIFFDictionary] as? [CFString: Any] {
            marks.make = (tiff[kCGImagePropertyTIFFMake] as? String) ?? ""
        }
        if let exif = props[kCGImagePropertyExifDictionary] as? [CFString: Any] {
            marks.lens = (exif[kCGImagePropertyExifLensModel] as? String) ?? ""
            marks.customRendered = exif[kCGImagePropertyExifCustomRendered] as? Int
            marks.comment = (exif[kCGImagePropertyExifUserComment] as? String) ?? ""
        }
        var liveID = ""
        if let maker = props[kCGImagePropertyMakerAppleDictionary] as? [String: Any] {
            if let burst = maker["11"] as? String, !burst.isEmpty { marks.burst = true }
            marks.captureType = maker["20"] as? Int
            marks.cameraType = maker["46"] as? Int
            liveID = (maker["17"] as? String) ?? ""
        }
        let ext = url.pathExtension.lowercased()
        var live = false
        if !liveID.isEmpty, ext != "png", !rawExtensions.contains(ext) {
            live = await hasMovie(beside: url, identifier: liveID)
        }
        let capture = ext == "png" && marks.make.isEmpty && hasScreenCaptureMark(url)
        return photoTypes(name: name, marks: marks, live: live, screenCapture: capture)
    }

    /// Whether a same-named movie beside the photo carries the photo's Live Photo identifier — names alone
    /// never make a pair (downloaded galleries reuse names).
    private static func hasMovie(beside url: URL, identifier: String) async -> Bool {
        let stem = url.deletingPathExtension()
        for ext in ["MOV", "mov", "MP4", "mp4"] {
            let movie = stem.appendingPathExtension(ext)
            guard FileManager.default.fileExists(atPath: movie.path) else { continue }
            let asset = AVURLAsset(url: movie)
            guard let items = try? await asset.load(.metadata) else { continue }
            for item in items where item.identifier == .quickTimeMetadataContentIdentifier {
                if let found = try? await item.load(.stringValue),
                   found.caseInsensitiveCompare(identifier) == .orderedSame { return true }
            }
        }
        return false
    }

    /// macOS marks its own screenshots with an attribute (kept through a copy onto APFS).
    private static func hasScreenCaptureMark(_ url: URL) -> Bool {
        getxattr(url.path, "com.apple.metadata:kMDItemIsScreenCapture", nil, 0, 0, 0) > 0
    }

    @concurrent private static func readVideo(_ url: URL) async -> Set<MediaType>? {
        let name = url.lastPathComponent
        if namedAsRecording(name) { return [.screenRecording] }          // told by the name: no need to open it
        var marks = VideoMarks()
        let asset = AVURLAsset(url: url)
        guard let tracks = try? await asset.loadTracks(withMediaType: .video) else {
            // AVFoundation can't open it (a WebM, a damaged file): none of the types, if it's there at all.
            return FileManager.default.isReadableFile(atPath: url.path) ? [] : nil
        }
        if let track = tracks.first {
            if let rate = try? await track.load(.nominalFrameRate) { marks.fps = Double(rate) }
            if let size = try? await track.load(.naturalSize) {
                marks.width = Int(abs(size.width).rounded())
                marks.height = Int(abs(size.height).rounded())
            }
        }
        if let items = try? await asset.load(.metadata) {
            for item in items {
                guard let key = item.identifier?.rawValue else { continue }
                if key.hasSuffix("com.apple.quicktime.make") {
                    marks.make = (try? await item.load(.stringValue)) ?? ""
                } else if key.hasSuffix("com.apple.quicktime.camera.lens_model") {
                    marks.lens = (try? await item.load(.stringValue)) ?? ""
                } else if key.hasSuffix("com.apple.quicktime.camera.identifier") {
                    marks.cameraID = (try? await item.load(.stringValue)) ?? ""
                }
            }
        }
        return videoTypes(name: name, marks: marks)
    }

    // MARK: - Kept between launches

    /// `path|mtime|size → the types' raw values` on disk, written a few seconds after a burst of reads.
    nonisolated private final class Store: @unchecked Sendable {
        private let lock = NSLock()
        private var map: [String: [String]]
        private var dirty = false
        private let fileURL: URL

        init() {
            let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            fileURL = dir.appendingPathComponent("mediaTypes.json")
            map = (try? Data(contentsOf: fileURL)).flatMap { try? JSONDecoder().decode([String: [String]].self, from: $0) } ?? [:]
        }

        func lookup(_ key: String) -> Set<MediaType>? {
            lock.lock(); defer { lock.unlock() }
            guard let raw = map[key] else { return nil }
            return Set(raw.compactMap { MediaType(rawValue: $0) })
        }

        func store(_ key: String, _ types: Set<MediaType>) {
            lock.lock(); map[key] = types.map(\.rawValue).sorted(); dirty = true; lock.unlock()
        }

        func flush() {
            lock.lock(); guard dirty else { lock.unlock(); return }
            let snapshot = map; dirty = false; lock.unlock()
            if let data = try? JSONEncoder().encode(snapshot) { try? data.write(to: fileURL, options: .atomic) }
        }
    }

    private static let store = Store()

    private static func key(for entry: Entry) -> String {
        "\(entry.url.stableCacheID)|\(Int(entry.modified.timeIntervalSince1970))|\(entry.size)"
    }

    /// The media types of every photo and video in `entries` — from what's kept, the rest read now (eight at a
    /// time, each time-boxed so one slow or damaged file can't stall the pass). A file that couldn't be read
    /// is left out of the answer, so it's asked again another time.
    @concurrent static func types(for entries: [Entry]) async -> [URL: Set<MediaType>] {
        var result: [URL: Set<MediaType>] = [:]
        var missing: [Entry] = []
        for e in entries where e.kind == .image || e.kind == .video {
            if let known = store.lookup(key(for: e)) { result[e.url] = known } else { missing.append(e) }
        }
        guard !missing.isEmpty else { return result }
        var index = 0
        let maxConcurrent = 8
        await withTaskGroup(of: (Entry, Set<MediaType>?).self) { group in
            func addNext() {
                guard index < missing.count else { return }
                let e = missing[index]; index += 1
                group.addTask {
                    let found = await MetadataLoader.withTimeout(10) { await read(e) }
                    return (e, found ?? nil)
                }
            }
            for _ in 0..<min(maxConcurrent, missing.count) { addNext() }
            while let (entry, found) = await group.next() {
                if let found {
                    result[entry.url] = found
                    store.store(key(for: entry), found)
                }
                addNext()
            }
        }
        store.flush()
        return result
    }
}
