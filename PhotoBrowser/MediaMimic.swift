import SwiftUI
import AVFoundation
import CoreImage
import ImageIO
import UniformTypeIdentifiers
import UIKit

/// **Mimic All Metadata** and **Make HDR** — two things a video new to the drive can be given from a file that
/// is already there (a video that came from Videoza; a video downloaded in the Astria.ai Browser).
///
/// - **Mimic All Metadata**: the person picks a file in one of the folders and the new video takes its details —
///   everything written inside it (its capture date in the clock it was taken by, its place, the camera, and
///   every other item its container holds), its file dates, its tags and its caption. Everything but its name.
///   The reference is **only read**. What is deliberately *not* copied: what ties a video to one particular other
///   file (a Live Photo's pairing — `MimicMath.drops`), and Favorite / To AI, which are the person's marks on
///   *that* file rather than facts about it.
/// - **Make HDR**: the same file, when it is an HDR video, gives the new one its HDR — its colours (BT.2020 with
///   the reference's own curve, HLG or PQ) and its **tone**: how bright its white sits and how bright it ever
///   gets, measured from its frames (`HDRMaker.tone`), so the new video's highlights are stretched to the
///   reference's and nothing else is brightened (`MimicMath.Tone`). This one re-encodes the picture (10-bit
///   HEVC); mimicking alone never does — the video's own data is carried across untouched.
///
/// What cannot be copied, and isn't pretended: Dolby Vision's frame-by-frame data belongs to the reference's
/// own frames; the result is HLG (or PQ) HDR, which is what every HDR screen shows.
///
/// **How it is written.** The video is already in its folder. A new version is made beside it as a hidden
/// temporary file (`DriveWriter.tempURL`) and swapped in (`MediaEditing.replaceInPlace`, the tags it carries
/// kept) — or, when its container has to change (an MP4 mimicking a QuickTime movie becomes one, so that every
/// item has somewhere to go; an HDR result is always a `.mov`), renamed in under the new ending and the first
/// copy removed. If anything fails the video stays exactly as it arrived, and the reason is said.
///
/// Everything here that reads or writes a file is `nonisolated` and `@concurrent`; the arithmetic is
/// `MimicMath` (tested on Linux). **None of this file has been compiled or run.**
nonisolated struct MimicChoice: Sendable, Equatable {
    var reference: URL?
    var mimic = false
    var makeHDR = false
    var isActive: Bool { reference != nil && (mimic || makeHDR) }
}

nonisolated enum MediaMimic {
    nonisolated enum HDRKind: String, Sendable {
        case hlg, pq
        var words: String { self == .hlg ? "HLG" : "PQ (HDR10)" }
    }

    /// What was read of the file to copy from.
    nonisolated struct Reference: Sendable, Equatable {
        var url: URL
        var isVideo: Bool
        var hdr: HDRKind?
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
        case unreadable, referenceUnreadable, notHDR, alreadyHDR, unmeasured, standardRange, cancelled, failed(String)
        var message: String {
            switch self {
            case .unreadable: return "The video couldn't be read, so it was left as it arrived."
            case .referenceUnreadable: return "The file to copy from couldn't be read, so the video was left as it arrived."
            case .notHDR: return "The file to copy from isn't an HDR video, so the video was left in standard range."
            case .alreadyHDR: return "The video is HDR already, so it was left as it is."
            case .unmeasured: return "The brightness of the file to copy from couldn't be measured, so the video was left in standard range."
            case .standardRange: return "This iPhone wrote the video in standard range instead of HDR, so it was left as it arrived."
            case .cancelled: return "Stopped. The video was left as it arrived."
            case .failed(let why): return "The video was left as it arrived" + (why.isEmpty ? "." : ": \(why)")
            }
        }
    }

    /// The new version, still a temporary file beside the video.
    nonisolated struct Made: Sendable {
        var temp: URL
        var ending: String
        var hdr: Bool
        /// Only its date and place could be written (the container refused something else of the reference's).
        var reduced = false
        /// Make HDR was asked of a video that is HDR already: that part was left alone.
        var wasHDR = false
        /// The reference never goes brighter than its own white: nothing was made brighter.
        var flat = false
    }

    // MARK: Reading the reference

    static func isPicture(_ url: URL) -> Bool {
        UTType(filenameExtension: url.pathExtension.lowercased())?.conforms(to: .image) ?? false
    }

    @concurrent static func inspect(_ url: URL) async -> Reference? {
        guard FileManager.default.fileExists(atPath: url.path) else { return nil }
        let values = try? url.resourceValues(forKeys: [.creationDateKey, .contentModificationDateKey])
        var reference = Reference(url: url, isVideo: false, hdr: nil, created: values?.creationDate,
                                  modified: values?.contentModificationDate)
        if isPicture(url) {
            guard let source = CGImageSourceCreateWithURL(url as CFURL, nil), CGImageSourceGetCount(source) > 0 else { return nil }
            return reference
        }
        guard let track = try? await AVURLAsset(url: url).loadTracks(withMediaType: .video).first else { return nil }
        reference.isVideo = true
        reference.hdr = await hdrKind(of: track)
        return reference
    }

    /// The HDR curve a video track says it is in (nil: standard range). A track that says it holds fewer than
    /// ten bits a colour is not HDR whatever curve it names.
    static func hdrKind(of track: AVAssetTrack) async -> HDRKind? {
        guard let description = (try? await track.load(.formatDescriptions))?.first,
              let ext = CMFormatDescriptionGetExtensions(description) as? [CFString: Any] else { return nil }
        if let bits = ext[kCMFormatDescriptionExtension_BitsPerComponent] as? Int, bits < 10 { return nil }
        let curve = ext[kCMFormatDescriptionExtension_TransferFunction] as? String
        if curve == (kCMFormatDescriptionTransferFunction_ITU_R_2100_HLG as String) { return .hlg }
        if curve == (kCMFormatDescriptionTransferFunction_SMPTE_ST_2084_PQ as String) { return .pq }
        return nil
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
    /// (`choice.mimic`), in the reference's HDR (`choice.makeHDR`), or — neither asked — stamped with `stamp`.
    /// `video` itself is only read here.
    @concurrent static func make(_ video: URL, choice: MimicChoice, stamp: Stamp?,
                                 progress: @escaping @Sendable (Double) -> Void,
                                 cancelled: @escaping @Sendable () -> Bool) async -> Result<Made, Problem> {
        let asset = AVURLAsset(url: video)
        guard let ownTrack = try? await asset.loadTracks(withMediaType: .video).first else { return .failure(.unreadable) }
        var reference: Reference?
        if choice.isActive, let url = choice.reference {
            reference = await inspect(url)
            if reference == nil { return .failure(.referenceUnreadable) }
        }
        let mimics = choice.mimic && reference != nil
        var kind: HDRKind?
        var wasHDR = false
        if choice.makeHDR {
            guard let found = reference?.hdr else { return .failure(.notHDR) }
            // A video that is HDR already is not made HDR again (its light would be raised twice): that part is
            // left alone, and anything else asked for is still done.
            if await hdrKind(of: ownTrack) != nil { wasHDR = true } else { kind = found }
        }
        if wasHDR, !mimics { return .failure(.alreadyHDR) }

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
                                      referenceIsVideo: reference?.isVideo ?? false, mimic: mimics, hdr: kind != nil)
        let type: AVFileType = ending == "mp4" ? .mp4 : (ending == "m4v" ? .m4v : .mov)
        let temp = DriveWriter.tempURL(for: video.deletingPathExtension().appendingPathExtension(ending))
        var tone: MimicMath.Tone?
        if let kind, let reference {
            // (A reference whose picture can't be measured isn't guessed at.)
            guard let measured = await HDRMaker.tone(like: reference.url, kind: kind) else { return .failure(.unmeasured) }
            tone = measured
        }

        var reduced = false
        var why = ""
        var written = false
        for (n, list) in lists.enumerated() {
            let session: AVAssetExportSession?
            if let kind, let tone {
                // The picture is drawn again, brighter where it was brightest, into the reference's HDR.
                let picture = AVMutableVideoComposition(asset: asset, applyingCIFiltersWithHandler: { request in
                    request.finish(with: HDRMaker.expanded(request.sourceImage, tone), context: HDRMaker.context)
                })
                picture.colorPrimaries = AVVideoColorPrimaries_ITU_R_2020
                picture.colorTransferFunction = kind == .pq ? AVVideoTransferFunction_SMPTE_ST_2084_PQ : AVVideoTransferFunction_ITU_R_2100_HLG
                picture.colorYCbCrMatrix = AVVideoYCbCrMatrix_ITU_R_2020
                session = AVAssetExportSession(asset: asset, presetName: AVAssetExportPresetHEVCHighestQuality)
                session?.videoComposition = picture
            } else {
                // The video's own data, untouched: only what is written about it changes.
                session = AVAssetExportSession(asset: asset, presetName: AVAssetExportPresetPassthrough)
            }
            guard let session else { return .failure(.failed("this iPhone can't write that kind of video.")) }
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
        if kind != nil {
            // Said to be HDR only if the file that was written says so itself.
            let track = try? await AVURLAsset(url: temp).loadTracks(withMediaType: .video).first
            var isHDR = false
            if let track { isHDR = await hdrKind(of: track) != nil }
            guard isHDR else {
                try? FileManager.default.removeItem(at: temp)
                return .failure(.standardRange)
            }
        }
        progress(1)
        return .success(Made(temp: temp, ending: ending, hdr: kind != nil, reduced: reduced, wasHDR: wasHDR, flat: tone?.isFlat ?? false))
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

// MARK: - Make HDR

/// The picture side of **Make HDR**: what a reference's HDR comes to in numbers, and a standard-range frame
/// drawn to match.
///
/// Core Image works in linear light where 1 is standard-range white and an HDR video goes above it. Where an
/// HDR curve's own "paper white" lands in that light is **measured on the device** (`white`), not assumed —
/// the same measurement Videoza makes for its stickers. How bright the reference ever gets is measured from a
/// dozen of its frames (`tone`).
nonisolated enum HDRMaker {
    private static let linear = CGColorSpace(name: CGColorSpace.extendedLinearSRGB) ?? CGColorSpaceCreateDeviceRGB()
    /// Half-float and unclamped, so that light above white survives from the first step to the last.
    static let context = CIContext(options: [.workingFormat: CIFormat.RGBAh, .workingColorSpace: linear, .cacheIntermediates: false])

    /// Where an HDR curve's reference white lands in Core Image's linear light (1…6; 1 when it can't be read).
    static func white(_ kind: MediaMimic.HDRKind) -> Double { kind == .pq ? whitePQ : whiteHLG }
    /// HLG's reference white is at 75 % signal; PQ's (203 nits) at 58 %.
    private static let whiteHLG = measured(CGColorSpace.itur_2100_HLG, signal: 0.75)
    private static let whitePQ = measured(CGColorSpace.itur_2100_PQ, signal: 0.58)

    private static func measured(_ name: CFString, signal: CGFloat) -> Double {
        guard let space = CGColorSpace(name: name),
              let patch = CIColor(red: signal, green: signal, blue: signal, colorSpace: space) else { return 1 }
        var pixel = [Float](repeating: 0, count: 4)
        let image = CIImage(color: patch).cropped(to: CGRect(x: 0, y: 0, width: 1, height: 1))
        pixel.withUnsafeMutableBytes { raw in
            guard let base = raw.baseAddress else { return }
            context.render(image, toBitmap: base, rowBytes: 16, bounds: CGRect(x: 0, y: 0, width: 1, height: 1),
                           format: .RGBAf, colorSpace: linear)
        }
        let level = Double(0.2126 * pixel[0] + 0.7152 * pixel[1] + 0.0722 * pixel[2])
        guard level.isFinite, level >= 0.5, level <= 12 else { return 1 }
        return min(6, max(1, level))
    }

    /// How bright each of a sample of the video's picture is, in that linear light: `frames` frames spread over
    /// its length, each looked at small. (Read with the system's decoder; the file is only read.)
    @concurrent static func luminances(of url: URL, frames: Int = 12) async -> [Float] {
        let asset = AVURLAsset(url: url)
        guard let track = try? await asset.loadTracks(withMediaType: .video).first,
              let length = try? await asset.load(.duration), length.seconds.isFinite, length.seconds > 0 else { return [] }
        var out: [Float] = []
        for n in 0..<max(1, frames) {
            guard let reader = try? AVAssetReader(asset: asset) else { break }
            let output = AVAssetReaderTrackOutput(track: track, outputSettings: [
                kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange])
            output.alwaysCopiesSampleData = false
            guard reader.canAdd(output) else { break }
            reader.add(output)
            let at = length.seconds * (Double(n) + 0.5) / Double(max(1, frames))
            reader.timeRange = CMTimeRange(start: CMTime(seconds: at, preferredTimescale: 600), duration: CMTime(seconds: 2, preferredTimescale: 600))
            guard reader.startReading() else { continue }
            defer { reader.cancelReading() }
            guard let sample = output.copyNextSampleBuffer(), let buffer = CMSampleBufferGetImageBuffer(sample) else { continue }
            // (Its colours are read from the frame itself — an HDR frame comes out above 1.)
            let full = CIImage(cvPixelBuffer: buffer)
            let side = max(full.extent.width, full.extent.height)
            guard side > 0 else { continue }
            let small = full.transformed(by: CGAffineTransform(scaleX: 72 / side, y: 72 / side))
            let w = max(1, Int(small.extent.width.rounded(.down))), h = max(1, Int(small.extent.height.rounded(.down)))
            var pixels = [Float](repeating: 0, count: w * h * 4)
            pixels.withUnsafeMutableBytes { raw in
                guard let base = raw.baseAddress else { return }
                context.render(small, toBitmap: base, rowBytes: w * 16,
                               bounds: CGRect(x: small.extent.minX.rounded(.down), y: small.extent.minY.rounded(.down), width: CGFloat(w), height: CGFloat(h)),
                               format: .RGBAf, colorSpace: linear)
            }
            for p in stride(from: 0, to: pixels.count, by: 4) {
                let y = 0.2126 * pixels[p] + 0.7152 * pixels[p + 1] + 0.0722 * pixels[p + 2]
                if y.isFinite { out.append(max(0, y)) }
            }
        }
        return out
    }

    /// The reference's tone: its white, and the brightest it gets (all but the brightest thousandth of what was
    /// sampled — a single glint isn't the picture). nil when its picture couldn't be sampled.
    @concurrent static func tone(like reference: URL, kind: MediaMimic.HDRKind) async -> MimicMath.Tone? {
        let white = white(kind)
        let levels = await luminances(of: reference).sorted()
        guard levels.count >= 200 else { return nil }
        return MimicMath.tone(peak: MimicMath.percentile(levels, 0.999), white: white)
    }

    /// A standard-range frame with the tone put on it: every colour multiplied by the curve's factor for the
    /// light there (so hue and saturation are as they were). Built from Core Image's own filters, in linear light.
    static func expanded(_ image: CIImage, _ tone: MimicMath.Tone) -> CIImage {
        func matrix(_ input: CIImage, scale: CGFloat, bias: CGFloat) -> CIImage {
            input.applyingFilter("CIColorMatrix", parameters: [
                "inputRVector": CIVector(x: scale, y: 0, z: 0, w: 0), "inputGVector": CIVector(x: 0, y: scale, z: 0, w: 0),
                "inputBVector": CIVector(x: 0, y: 0, z: scale, w: 0), "inputAVector": CIVector(x: 0, y: 0, z: 0, w: 1),
                "inputBiasVector": CIVector(x: bias, y: bias, z: bias, w: 0),
            ])
        }
        guard !tone.isFlat else { return matrix(image, scale: CGFloat(tone.lift), bias: 0) }
        // The light at each point, in all three channels.
        let light = CIVector(x: 0.2126, y: 0.7152, z: 0.0722, w: 0)
        let luminance = image.applyingFilter("CIColorMatrix", parameters: [
            "inputRVector": light, "inputGVector": light, "inputBVector": light,
            "inputAVector": CIVector(x: 0, y: 0, z: 0, w: 0), "inputBiasVector": CIVector(x: 0, y: 0, z: 0, w: 1),
        ])
        // How far it is from the knee to white, held to 0…1.
        let reach = CGFloat(1 / max(0.0001, 1 - tone.knee))
        let along = matrix(luminance, scale: reach, bias: -CGFloat(tone.knee) * reach).applyingFilter("CIColorClamp", parameters: [
            "inputMinComponents": CIVector(x: 0, y: 0, z: 0, w: 1), "inputMaxComponents": CIVector(x: 1, y: 1, z: 1, w: 1),
        ])
        // The factor there (`MimicMath.Tone.polynomial` — the same curve the tests check).
        let p = tone.polynomial
        let curve = CIVector(x: CGFloat(p.a0), y: CGFloat(p.a1), z: CGFloat(p.a2), w: CGFloat(p.a3))
        let factor = along.applyingFilter("CIColorPolynomial", parameters: [
            "inputRedCoefficients": curve, "inputGreenCoefficients": curve, "inputBlueCoefficients": curve,
            "inputAlphaCoefficients": CIVector(x: 1, y: 0, z: 0, w: 0),
        ])
        return image.applyingFilter("CIMultiplyCompositing", parameters: [kCIInputBackgroundImageKey: factor]).cropped(to: image.extent)
    }
}

// MARK: - The app's side

/// What came of it: where the video now is, what to say if it had to be left as it arrived (`problem`), and
/// anything worth saying although it was done (`note`).
nonisolated struct MimicOutcome: Sendable {
    var file: URL
    var problem: String?
    var note: String?
    /// The picture really was made HDR (not: asked for, and left alone because it was HDR already).
    var madeHDR = false
}

/// A flag the export's watcher reads from its own thread, set from the main actor when Stop is pressed.
nonisolated final class MimicStop: @unchecked Sendable {
    private let lock = NSLock()
    private var value = false
    var isSet: Bool { lock.lock(); defer { lock.unlock() }; return value }
    func set() { lock.lock(); value = true; lock.unlock() }
}

extension Library {
    /// `video` has just been placed on the drive. It is given what was asked for — the reference's details, its
    /// HDR, or (neither) a download's stamp — and the reference's file dates, tags and caption. When something
    /// couldn't be done the video is as it arrived, and `problem` says why.
    func applyMimic(_ choice: MimicChoice, stamp: MediaMimic.Stamp? = nil, to video: URL) async -> MimicOutcome {
        guard choice.isActive || stamp != nil else { return MimicOutcome(file: video) }
        let hold = BackgroundTaskHolder()
        hold.begin(name: "Video details")
        defer { hold.end() }
        let name = video.lastPathComponent
        let makesHDR = choice.isActive && choice.makeHDR
        let activity = beginActivity(makesHDR ? "Making “\(name)” HDR" : "Writing “\(name)”’s details", cancellable: makesHDR)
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
            var notes: [String] = []
            if made.reduced { notes.append("Only its date and place could be written inside the video; this kind of file wouldn't take the other details.") }
            if made.wasHDR { notes.append("It is HDR already, so Make HDR left its picture alone.") }
            if made.flat { notes.append("The file you chose never goes brighter than its own white, so nothing was made brighter: the video is in HDR's colours at the brightness it had.") }
            return MimicOutcome(file: placed, note: notes.isEmpty ? nil : notes.joined(separator: " "), madeHDR: made.hdr)
        }
    }
}

// MARK: - The two options, on a screen

/// What the two switches and the chosen file come to.
@MainActor @Observable final class MimicModel {
    var mimic = false
    var makeHDR = false
    private(set) var reference: URL?
    private(set) var facts: MediaMimic.Reference?
    private(set) var reading = false

    var wants: Bool { mimic || makeHDR }

    /// Why it can't go ahead yet (nil: it can).
    var waitingFor: String? {
        guard wants else { return nil }
        if reference == nil { return "Choose the file to copy from." }
        if reading { return "Reading that file…" }
        if facts == nil { return "That file couldn't be read. Choose another." }
        if makeHDR, facts?.hdr == nil {
            return "Make HDR needs an HDR video to copy from. Choose one, or turn Make HDR off."
        }
        return nil
    }

    var choice: MimicChoice { MimicChoice(reference: wants ? reference : nil, mimic: mimic, makeHDR: makeHDR) }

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

/// The section a Form shows for the two options: two switches and the file they copy from.
struct MimicOptions: View {
    @Bindable var model: MimicModel
    /// Where the picker opens (the folder the video is going into).
    var startAt: URL?
    @Environment(Library.self) private var library
    @State private var choosing = false

    var body: some View {
        Section {
            Toggle(isOn: $model.mimic) { Label("Mimic All Metadata", systemImage: "doc.on.doc") }
            // (Re-drawing the picture is a pixel editor's work: not offered in Pure File Transfer.)
            if !library.pureTransferMode {
                Toggle(isOn: $model.makeHDR) { Label("Make HDR", systemImage: "sun.max") }
            }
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
            Text("Make it like another file")
        } footer: {
            Text("Mimic All Metadata gives the video everything another file says of itself — its dates, its place, the camera, its tags and caption; all but its name. Make HDR gives it that file's HDR colours and brightness, when that file is an HDR video (the picture is encoded again for this; otherwise it never is). The file you choose is only read.")
        }
    }

    @ViewBuilder private var chosen: some View {
        if let reference = model.reference {
            HStack(spacing: 10) {
                Image(systemName: model.facts?.isVideo == false ? "photo" : "film").foregroundStyle(.secondary)
                VStack(alignment: .leading, spacing: 2) {
                    Text(reference.lastPathComponent).lineLimit(1).truncationMode(.middle).foregroundStyle(.primary)
                    Text(line).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
                Spacer(minLength: 0)
                Text("Change").font(.footnote)
            }
        } else {
            Label("Choose the File to Copy From…", systemImage: "folder")
        }
    }

    private var line: String {
        if model.reading { return "Reading…" }
        guard let facts = model.facts else { return "Couldn't be read" }
        let folder = facts.url.deletingLastPathComponent().lastPathComponent
        if !facts.isVideo { return "Photo · " + folder }
        return (facts.hdr.map { "HDR video (\($0.words))" } ?? "Standard-range video") + " · " + folder
    }
}

/// Picks one photo or video from the drive — the file to copy from. Browses folders like the reference-photo
/// picker; a tap chooses and closes.
struct MimicFilePicker: View {
    @Environment(Library.self) private var library
    @Environment(\.dismiss) private var dismiss
    let root: URL
    let onPick: (URL) -> Void
    @State private var here: URL
    @State private var folders: [Entry] = []
    @State private var files: [Entry] = []
    @State private var loading = true

    private let columns = [GridItem(.adaptive(minimum: 104, maximum: 104), spacing: 6)]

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
                    if files.isEmpty {
                        ContentUnavailableView("No Photos or Videos Here", systemImage: "photo.on.rectangle",
                                               description: Text(folders.isEmpty ? "Go Up to choose from another folder." : "Open a folder, or go Up."))
                    } else {
                        LazyVGrid(columns: columns, spacing: 6) {
                            ForEach(files) { entry in
                                DuplicateThumb(entry: entry, side: 104)
                                    .overlay(alignment: .bottomLeading) {
                                        if entry.kind == .video {
                                            Image(systemName: "video.fill").font(.caption2).foregroundStyle(.white)
                                                .padding(4).background(.black.opacity(0.55), in: Capsule()).padding(4)
                                        }
                                    }
                                    .contentShape(Rectangle())
                                    .onTapGesture { onPick(entry.url); dismiss() }
                                    .accessibilityLabel(entry.name)
                                    .accessibilityAddTraits(.isButton)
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
                }
                .padding(.horizontal, 12).padding(.vertical, 8)
                .background(.bar)
            }
            .task(id: here) {
                loading = true
                let all = await library.listing(of: here, sort: .nameAsc)
                if Task.isCancelled { return }
                folders = all.filter { $0.isFolder && !library.isUnderHiddenFolder($0.url.path) }
                files = all.filter { ($0.kind == .image || ($0.kind == .video && !isWebVideo($0.url))) && !library.isHiddenFile($0.url) }
                loading = false
            }
        }
    }
}
