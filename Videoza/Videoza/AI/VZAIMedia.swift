import Foundation
import AVFoundation
import CoreMedia
import CoreGraphics
import ImageIO
import UniformTypeIdentifiers
import UIKit

/// **AI Director's file work** — what is cut out of a video to be sent, what is read off a video that came
/// back. All of it AVFoundation, all of it off the main thread (`@concurrent`), and nothing here ever writes to
/// a source: a stretch is *copied out* to a file of its own.
///
/// **What is sent is the original, never a proxy.** The three ways a stretch leaves the phone:
/// - **as it is** — the file's own data, not decoded or encoded (`AVAssetExportPresetPassthrough`) — when the
///   whole video is wanted, it is standard range, and it is within the size the person allows;
/// - **cut exactly** — decoded and encoded once at the highest quality the system offers, at the video's own
///   size, the right way up — when only part of the video is wanted. (A stretch taken *without* re-encoding begins at the key
///   frame before the cut, up to a second or two early, with a note in the file saying where to start; not
///   every server honours that note, and an edit that begins on the wrong frame cannot be laid back over the
///   original. The person can ask for untouched data instead — `Cut.untouched`.)
/// - **made standard range** — an HDR video (HLG / PQ, as an iPhone shoots) is tone-mapped to BT.709 on the way
///   out. The video models are standard range: given HDR they read it as flat and grey, and what comes back is
///   standard range whatever was sent. The screen says so before anything is sent.
nonisolated enum VZAIMedia {
    /// What a video file is, as far as AI Director needs to know.
    struct Facts: Codable, Equatable, Sendable {
        var width = 0                      // as shown (after the file's rotation)
        var height = 0
        var fps = 0.0
        var seconds = 0.0
        var hdr = false
        var hasSound = false
        var bytes: Int64 = 0
        var longSide: Int { max(width, height) }
        var aspect: Double { height > 0 ? Double(width) / Double(height) : 1 }
    }

    enum Cut: String, Codable, Sendable, CaseIterable {
        /// Begins and ends on the frames asked for; encoded once, at the highest quality.
        case exact
        /// The file's own data for that stretch: nothing re-encoded, but it may begin up to a key frame early.
        case untouched
    }

    enum Failure: Error, Equatable, Sendable {
        case unreadable, noPicture, cannotExport(String), stopped
        var message: String {
            switch self {
            case .unreadable: return "That video couldn't be read."
            case .noPicture: return "That file has no picture in it."
            case .cannotExport(let why): return why.isEmpty ? "The stretch couldn't be cut out of the video." : why
            case .stopped: return "Stopped."
            }
        }
    }

    // MARK: Reading

    @concurrent static func facts(of url: URL) async -> Facts? {
        let asset = AVURLAsset(url: url)
        guard let track = try? await asset.loadTracks(withMediaType: .video).first,
              let size = try? await track.load(.naturalSize),
              let turn = try? await track.load(.preferredTransform),
              let duration = try? await asset.load(.duration) else { return nil }
        var f = Facts()
        let shown = CGRect(origin: .zero, size: size).applying(turn)
        f.width = Int(abs(shown.width).rounded()); f.height = Int(abs(shown.height).rounded())
        f.fps = Double((try? await track.load(.nominalFrameRate)) ?? 0)
        f.seconds = duration.seconds.isFinite ? max(0, duration.seconds) : 0
        if let format = (try? await track.load(.formatDescriptions))?.first,
           let transfer = CMFormatDescriptionGetExtension(format, extensionKey: kCMFormatDescriptionExtension_TransferFunction) as? String {
            f.hdr = transfer == (kCMFormatDescriptionTransferFunction_ITU_R_2100_HLG as String)
                || transfer == (kCMFormatDescriptionTransferFunction_SMPTE_ST_2084_PQ as String)
        }
        f.hasSound = !((try? await asset.loadTracks(withMediaType: .audio)) ?? []).isEmpty
        f.bytes = Int64((try? url.resourceValues(forKeys: [.fileSizeKey]))?.fileSize ?? 0)
        return f
    }

    // MARK: Cutting a stretch out

    /// `seconds` of `url` from `start`, written to `dest` (replaced if there). `keepSound` false leaves the
    /// sound behind — a picture-only edit has no use for it, and it is the original's sound that is kept on
    /// the timeline. `maxSide`: the longer side is brought down to this when the video is larger (nil: as it
    /// is). Returns what was written.
    /// `base`: where to write, without an ending — the file is `.mp4` when the video can be one and `.mov`
    /// otherwise (ProRes, say), and the place it was written is returned with what it is.
    @concurrent static func extract(from url: URL, start: Double, seconds: Double, keepSound: Bool, cut: Cut, maxSide: Int?,
                                    to base: URL, progress: (@Sendable (Double) -> Void)? = nil) async throws -> (file: URL, facts: Facts) {
        let asset = AVURLAsset(url: url, options: [AVURLAssetPreferPreciseDurationAndTimingKey: true])
        guard let source = await facts(of: url) else { throw Failure.unreadable }
        guard let video = try? await asset.loadTracks(withMediaType: .video).first else { throw Failure.noPicture }
        let whole = (try? await asset.load(.duration)) ?? .zero
        let from = CMTime(seconds: max(0, start), preferredTimescale: 600)
        var length = CMTime(seconds: max(0.05, seconds), preferredTimescale: 600)
        if from + length > whole { length = whole - from }
        guard length > .zero else { throw Failure.cannotExport("That stretch is outside the video.") }
        let range = CMTimeRange(start: from, duration: length)

        // The stretch as a composition of its own: the picture, and the sound only when it is wanted.
        let composition = AVMutableComposition()
        guard let picture = composition.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid) else {
            throw Failure.cannotExport("")
        }
        do { try picture.insertTimeRange(range, of: video, at: .zero) } catch { throw Failure.cannotExport("") }
        if let turn = try? await video.load(.preferredTransform) { picture.preferredTransform = turn }
        if keepSound, let sound = try? await asset.loadTracks(withMediaType: .audio).first,
           let track = composition.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid) {
            try? track.insertTimeRange(range, of: sound, at: .zero)
        }

        let isWhole = start < 0.02 && abs((from + length).seconds - whole.seconds) < 0.05
        let tooLarge = maxSide.map { source.longSide > $0 } ?? false
        let asItIs = !source.hdr && !tooLarge && (isWhole || cut == .untouched)
        guard let session = AVAssetExportSession(asset: composition, presetName: asItIs ? AVAssetExportPresetPassthrough : AVAssetExportPresetHighestQuality) else {
            throw Failure.cannotExport("")
        }
        if !asItIs {
            // Encoded once, at the highest quality the system offers, **at a size said outright**: the picture
            // the right way up, at its own size (or `maxSide`). (The presets that are named for a size fit the
            // picture into a *landscape* box of that size — an upright phone video would come out a third of its
            // width.) The same instruction says which colours to write, which is what brings HDR down to
            // standard range.
            let natural = (try? await video.load(.naturalSize)) ?? CGSize(width: source.width, height: source.height)
            let turn = (try? await video.load(.preferredTransform)) ?? .identity
            let shown = CGRect(origin: .zero, size: natural).applying(turn)
            let k = min(1, maxSide.map { CGFloat($0) / max(1, max(abs(shown.width), abs(shown.height))) } ?? 1)
            func even(_ v: CGFloat) -> CGFloat { max(2, (v / 2).rounded(.down) * 2) }
            let look = AVMutableVideoComposition()
            look.renderSize = CGSize(width: even(abs(shown.width) * k), height: even(abs(shown.height) * k))
            let each = (try? await video.load(.minFrameDuration)) ?? .invalid
            look.frameDuration = each.isValid && each.seconds > 0.001 && each.seconds < 1
                ? each : CMTime(value: 1, timescale: CMTimeScale(max(1, min(120, (source.fps > 1 ? source.fps : 30).rounded()))))
            let instruction = AVMutableVideoCompositionInstruction()
            instruction.timeRange = CMTimeRange(start: .zero, duration: length)
            let layer = AVMutableVideoCompositionLayerInstruction(assetTrack: picture)
            // (Turned upright, moved so its corner is at the corner, then brought to size.)
            layer.setTransform(turn.concatenating(CGAffineTransform(translationX: -shown.minX, y: -shown.minY))
                .concatenating(CGAffineTransform(scaleX: k, y: k)), at: .zero)
            instruction.layerInstructions = [layer]
            look.instructions = [instruction]
            if source.hdr {
                look.colorPrimaries = AVVideoColorPrimaries_ITU_R_709_2
                look.colorTransferFunction = AVVideoTransferFunction_ITU_R_709_2
                look.colorYCbCrMatrix = AVVideoYCbCrMatrix_ITU_R_709_2
            }
            session.videoComposition = look
        }
        let asMP4 = session.supportedFileTypes.contains(.mp4)
        let dest = base.appendingPathExtension(asMP4 ? "mp4" : "mov")
        try? FileManager.default.removeItem(at: dest)
        try? FileManager.default.createDirectory(at: dest.deletingLastPathComponent(), withIntermediateDirectories: true)
        session.outputURL = dest
        session.outputFileType = asMP4 ? .mp4 : .mov
        session.shouldOptimizeForNetworkUse = true
        nonisolated(unsafe) let exporting = session
        let poll = Task.detached(priority: .utility) {
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 250_000_000)
                progress?(Double(exporting.progress))
            }
        }
        defer { poll.cancel() }
        await withTaskCancellationHandler {
            await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
                exporting.exportAsynchronously { done.resume() }
            }
        } onCancel: { exporting.cancelExport() }
        guard session.status == .completed else {
            try? FileManager.default.removeItem(at: dest)
            if session.status == .cancelled { throw Failure.stopped }
            throw Failure.cannotExport("")
        }
        guard let made = await facts(of: dest) else { throw Failure.cannotExport("") }
        return (dest, made)
    }

    // MARK: Frames

    /// The frame at `seconds`, the right way up, at the video's own size (or `maxSide`), in standard range.
    @concurrent static func frame(of url: URL, at seconds: Double, maxSide: Int = 0) async -> CGImage? {
        let asset = AVURLAsset(url: url)
        let maker = AVAssetImageGenerator(asset: asset)
        maker.appliesPreferredTrackTransform = true
        maker.requestedTimeToleranceBefore = .zero
        maker.requestedTimeToleranceAfter = .zero
        if maxSide > 0 { maker.maximumSize = CGSize(width: maxSide, height: maxSide) }
        let whole = ((try? await asset.load(.duration)) ?? .zero).seconds
        // (The very end of a file has no frame *at* it: the last one is a frame before.)
        let at = CMTime(seconds: max(0, min(seconds, max(0, whole - 0.04))), preferredTimescale: 600)
        if let got = try? await maker.image(at: at) { return got.image }
        // (A video whose last frames can't be cut exactly: the nearest it will give.)
        maker.requestedTimeToleranceBefore = CMTime(seconds: 0.5, preferredTimescale: 600)
        maker.requestedTimeToleranceAfter = CMTime(seconds: 0.5, preferredTimescale: 600)
        return (try? await maker.image(at: at))?.image
    }

    /// `image` as a JPEG file at `dest` (quality 0.95, standard-range sRGB).
    static func writeJPEG(_ image: CGImage, to dest: URL) -> Bool {
        try? FileManager.default.createDirectory(at: dest.deletingLastPathComponent(), withIntermediateDirectories: true)
        guard let out = CGImageDestinationCreateWithURL(dest as CFURL, UTType.jpeg.identifier as CFString, 1, nil) else { return false }
        CGImageDestinationAddImage(out, image, [kCGImageDestinationLossyCompressionQuality: 0.95] as CFDictionary)
        return CGImageDestinationFinalize(out)
    }

    // MARK: Where the shots change

    /// The moments in `url` between `start` and `start + seconds` where one shot gives way to another, in
    /// seconds from the start of the file. Found by comparing small copies of frames a third of a second
    /// apart: a cut is a frame unlike the one before it *and* unlike what the footage had been doing (so a
    /// fast pan, which changes steadily, is not a cut). Used to break a long stretch at natural places
    /// (`VZAIPlan.segments`). Nothing found is an honest answer: the stretch is then divided evenly.
    @concurrent static func sceneCuts(in url: URL, start: Double, seconds: Double) async -> [Double] {
        let asset = AVURLAsset(url: url)
        let maker = AVAssetImageGenerator(asset: asset)
        maker.appliesPreferredTrackTransform = true
        maker.maximumSize = CGSize(width: 48, height: 48)
        maker.requestedTimeToleranceBefore = CMTime(seconds: 0.15, preferredTimescale: 600)
        maker.requestedTimeToleranceAfter = CMTime(seconds: 0.15, preferredTimescale: 600)
        let step = 1.0 / 3
        var times: [Double] = []
        var t = start
        while t <= start + seconds, times.count < 2400 { times.append(t); t += step }
        guard times.count > 4 else { return [] }
        var before: [UInt8]?
        var changes: [(at: Double, by: Double)] = []
        for at in times {
            if Task.isCancelled { return [] }
            guard let image = try? await maker.image(at: CMTime(seconds: at, preferredTimescale: 600)).image,
                  let now = small(image) else { continue }
            if let before, before.count == now.count {
                var sum = 0
                for i in 0..<now.count { sum += abs(Int(now[i]) - Int(before[i])) }
                changes.append((at, Double(sum) / Double(now.count) / 255))
            }
            before = now
        }
        return VZAIPlan.cuts(among: changes)
    }

    /// A 16 × 16 grey copy of a frame, as bytes.
    private static func small(_ image: CGImage) -> [UInt8]? {
        let side = 16
        var bytes = [UInt8](repeating: 0, count: side * side)
        let drawn: Bool = bytes.withUnsafeMutableBytes { raw in
            guard let context = CGContext(data: raw.baseAddress, width: side, height: side, bitsPerComponent: 8, bytesPerRow: side,
                                          space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return false }
            context.interpolationQuality = .low
            context.draw(image, in: CGRect(x: 0, y: 0, width: side, height: side))
            return true
        }
        return drawn ? bytes : nil
    }
}
