import SwiftUI
import AVFoundation
import CoreImage
import PhotosUI
import UIKit

/// **Clip Video** — a stretch of a video saved as a new video beside it: any length, cropped freely, at a chosen
/// size and frame rate, with stickers and words on it. The original is never touched. Photo Browser for Mac has
/// the same editor (`mac/video_clip.py`, `mac/clip_window.py`); a clip is named "<name> (clip)" and tagged
/// "clipped" on both.
///
/// Three parts, all in this file:
/// - `VideoClip` — what a clip is (`Plan`: the stretch, the crop as fractions of the picture as shown, the shorter
///   side wanted, the frame rate, sound, HDR) and the export. `nonisolated`, and its async work `@concurrent`
///   (CLAUDE.md constraints 1 and 13): reading the video and exporting never run on the main actor.
/// - `ClipPlayback` — the preview's player: plays round the chosen stretch, and seeks exactly, one seek at a time
///   (a drag asks for hundreds; only the latest matters).
/// - `VideoClipEditor` — the screen: the video with the crop box or the stickers on it, the filmstrip with two
///   yellow ends, and five panels (Trim, Crop, Stickers, Text, Output).
///
/// **How the clip is made.** One `AVAssetExportSession` over an `AVMutableComposition` holding just the stretch
/// (and its sound, if wanted). Without stickers the picture is moved by a layer instruction (the track's own turn,
/// the crop's corner to the origin, the scale) — the path `MediaEditing.upscaleVideo` uses. With stickers each
/// frame goes through Core Image: cropped, scaled, and one ready-made picture of all the stickers laid over it.
/// That picture is made once, at the clip's own size, by the photo editor's own sticker stage
/// (`EditPipeline.stickerStage` over a clear picture) — so a sticker is drawn on a video exactly as on a photo.
///
/// **Stickers are the photo editor's**: the same `StickerItem` / `TextOverlayItem`, the same overlays to move,
/// size and turn them (`StickerOverlay`, `TextOverlay`), the same pickers and maker. They are placed as fractions
/// of the *cropped* picture, so the Stickers side shows the clip as it will be.
///
/// **HDR** (most iPhone video): kept when Keep HDR is on and nothing is drawn on the clip — BT.2020 with the
/// video's own curve, 10-bit HEVC. With stickers or words, or with Keep HDR off, the clip is BT.709
/// (`VideoClip.keepsHDR`, the Mac's rule).
///
/// Never compiled or run: written to the APIs the rest of the app already uses.
nonisolated enum VideoClip {
    static let tag = "clipped"
    static let minLength = 0.1
    /// The longer side an HEVC encoder takes; H.264's is half that.
    static let longest: CGFloat = 8192
    static let h264Longest: CGFloat = 4096
    /// The clip's shorter side: 0 = as cropped. Larger than the video is allowed (it is enlarged).
    static let sizes: [(short: Int, label: String)] = [(0, "As Cropped"), (720, "720p"), (1080, "1080p"),
                                                       (1440, "1440p"), (2160, "4K")]
    /// Frames a second: 0 = the video's own.
    static let rates: [Double] = [0, 24, 25, 30, 50, 60]

    struct Source: Sendable {
        let url: URL
        let duration: Double
        let size: CGSize            // as shown (the track's turn applied)
        let fps: Double
        let isPQ: Bool
        let isHLG: Bool
        let hasSound: Bool
        var isHDR: Bool { isPQ || isHLG }
    }

    struct Plan: Sendable, Equatable {
        var start = 0.0
        var end = 0.0
        var crop = CGRect(x: 0, y: 0, width: 1, height: 1)   // fractions of the picture as shown, top-left origin
        var shortSide = 0
        var fps = 0.0
        var sound = true
        var keepHDR = true
        var length: Double { max(0, end - start) }
    }

    enum Failure: Error, Sendable {
        case cancelled
        case failed(String)
    }

    // MARK: Reading

    @concurrent static func read(_ url: URL) async -> Source? {
        let asset = AVURLAsset(url: url, options: [AVURLAssetPreferPreciseDurationAndTimingKey: true])
        guard let track = try? await asset.loadTracks(withMediaType: .video).first else { return nil }
        let natural = (try? await track.load(.naturalSize)) ?? .zero
        let turn = (try? await track.load(.preferredTransform)) ?? .identity
        let duration = ((try? await asset.load(.duration)) ?? .zero).seconds
        let rate = Double((try? await track.load(.nominalFrameRate)) ?? 0)
        guard natural.width > 0, natural.height > 0, duration.isFinite, duration > 0 else { return nil }
        let shown = CGRect(origin: .zero, size: natural).applying(turn)
        let curve = await transfer(of: track)
        let sound = !((try? await asset.loadTracks(withMediaType: .audio)) ?? []).isEmpty
        return Source(url: url, duration: duration,
                      size: CGSize(width: abs(shown.width), height: abs(shown.height)),
                      fps: rate > 0 ? rate : 30, isPQ: curve.pq, isHLG: curve.hlg, hasSound: sound)
    }

    /// The track's HDR curve, from its format description (as `MediaEditing.upscaleVideo` reads it).
    private static func transfer(of track: AVAssetTrack) async -> (pq: Bool, hlg: Bool) {
        guard let fd = (try? await track.load(.formatDescriptions))?.first,
              let ext = CMFormatDescriptionGetExtensions(fd) as? [CFString: Any] else { return (false, false) }
        let tf = ext[kCMFormatDescriptionExtension_TransferFunction] as? String
        return (tf == (kCMFormatDescriptionTransferFunction_SMPTE_ST_2084_PQ as String),
                tf == (kCMFormatDescriptionTransferFunction_ITU_R_2100_HLG as String))
    }

    /// `count` pictures of the video between two moments, for the strip. Near enough is right for a strip of the
    /// whole video; a strip of a short stretch is held to its own spacing so the pictures differ.
    @concurrent static func strip(_ url: URL, from: Double, to: Double, count: Int) async -> [UIImage] {
        guard count > 0, to > from else { return [] }
        let gen = AVAssetImageGenerator(asset: AVURLAsset(url: url))
        gen.appliesPreferredTrackTransform = true
        gen.maximumSize = CGSize(width: 200, height: 200)
        let step = (to - from) / Double(count)
        let slack = CMTime(seconds: max(0.05, step / 2), preferredTimescale: 600)
        gen.requestedTimeToleranceBefore = slack
        gen.requestedTimeToleranceAfter = slack
        var out: [UIImage] = []
        for i in 0..<count {
            if Task.isCancelled { return out }
            let t = CMTime(seconds: from + (Double(i) + 0.5) * step, preferredTimescale: 600)
            if let cg = try? await gen.image(at: t).image { out.append(UIImage(cgImage: cg)) }
        }
        return out
    }

    // MARK: Arithmetic (the Mac's, `video_clip.py`: keep the two in step)

    static func even(_ v: CGFloat) -> CGFloat { max(2, (v / 2).rounded() * 2) }

    static func clamped(_ crop: CGRect) -> CGRect {
        let x = min(max(crop.minX, 0), 1), y = min(max(crop.minY, 0), 1)
        let w = min(max(crop.width, 0.02), 1 - x), h = min(max(crop.height, 0.02), 1 - y)
        return CGRect(x: x, y: y, width: max(w, 0.0001), height: max(h, 0.0001))
    }

    /// The crop in the video's own pixels (as shown): whole, even numbers, inside the picture.
    static func cropPixels(_ size: CGSize, _ crop: CGRect) -> CGRect {
        let c = clamped(crop)
        let fullW = max(2, floor(size.width / 2) * 2), fullH = max(2, floor(size.height / 2) * 2)
        let w = min(fullW, max(16, even(c.width * size.width)))
        let h = min(fullH, max(16, even(c.height * size.height)))
        let x = min(max(0, (c.minX * size.width).rounded()), max(0, size.width - w))
        let y = min(max(0, (c.minY * size.height).rounded()), max(0, size.height - h))
        return CGRect(x: x, y: y, width: w, height: h)
    }

    /// The clip's pixel size: the crop as it is, or brought to the shorter side asked for — by the shape as drawn
    /// (a 9:16 box on a 1080-line video is 607.5 wide, cut as 608; 1080p of it is 1080 × 1920, not × 1918).
    static func outSize(_ size: CGSize, _ plan: Plan) -> CGSize {
        let px = cropPixels(size, plan.crop)
        guard plan.shortSide > 0 else { return px.size }
        let c = clamped(plan.crop)
        var ratio = (c.width * size.width) / max(0.0001, c.height * size.height)
        if abs(ratio - px.width / px.height) > 0.02 { ratio = px.width / px.height }
        let side = even(CGFloat(plan.shortSide))
        var out = ratio <= 1 ? CGSize(width: side, height: even(side / ratio))
                             : CGSize(width: even(side * ratio), height: side)
        let long = max(out.width, out.height)
        if long > longest {                         // a thin strip at "4K" would be 38,400 wide: no encoder's
            out = CGSize(width: even(out.width * longest / long), height: even(out.height * longest / long))
        }
        return out
    }

    /// Does the clip stay HDR? Only an HDR video, asked to, with nothing drawn on it — the Mac's rule
    /// (`keeps_hdr`). A sticker is a standard-range picture; `MediaEditing.enhanceVideo` found Core Image brings
    /// HDR frames to standard range on this path, so a clip with stickers is made standard range on purpose
    /// rather than left to come out half one and half the other.
    static func keepsHDR(_ source: Source, _ plan: Plan, stickers: Bool) -> Bool {
        source.isHDR && plan.keepHDR && !stickers
    }

    static func outFPS(_ source: Source, _ plan: Plan) -> Double {
        plan.fps > 0 ? plan.fps : (source.fps > 0 ? source.fps : 30)
    }

    static func checked(_ plan: Plan, for source: Source) -> Plan {
        var p = plan
        p.end = min(max(p.end, minLength), source.duration)
        p.start = min(max(0, p.start), max(0, p.end - minLength))
        p.crop = clamped(p.crop)
        p.sound = p.sound && source.hasSound
        p.keepHDR = p.keepHDR && source.isHDR
        return p
    }

    /// 0:07.25 · 12:03.00 · 1:02:03.50
    static func clock(_ seconds: Double) -> String {
        guard seconds.isFinite, seconds >= 0 else { return "0:00.00" }
        let total = Int((seconds * 100).rounded())          // (in hundredths, so 7.996 is 0:08.00, not 0:07.00)
        let whole = total / 100, hundredths = total % 100
        let h = whole / 3600, m = (whole % 3600) / 60, s = whole % 60
        return h > 0 ? String(format: "%d:%02d:%02d.%02d", h, m, s, hundredths)
                     : String(format: "%d:%02d.%02d", m, s, hundredths)
    }

    /// 1/fps as a time (29.97 stays 29.97).
    static func frameDuration(_ fps: Double) -> CMTime {
        CMTime(value: 1000, timescale: CMTimeScale((max(1, fps) * 1000).rounded()))
    }

    /// "<name> (clip).<ext>" beside the video (mov / mp4 / m4v kept, anything else becomes mov); never over a file
    /// that's there.
    static func destination(for src: URL, ext: String) -> URL {
        let base = src.deletingPathExtension().lastPathComponent
        return DriveWriter.uniqueURL(for: "\(base) (clip).\(ext)", in: src.deletingLastPathComponent())
    }

    // MARK: Export

    /// Makes the clip. `overlay`: every sticker and word as one clear picture the clip's own size (nil for none).
    @concurrent static func export(_ source: Source, plan asked: Plan, overlay: CIImage?,
                                   progress: @escaping @Sendable (Double) -> Void,
                                   cancelled: @escaping @Sendable () -> Bool) async -> Result<URL, Failure> {
        let plan = checked(asked, for: source)
        let asset = AVURLAsset(url: source.url, options: [AVURLAssetPreferPreciseDurationAndTimingKey: true])
        guard let track = try? await asset.loadTracks(withMediaType: .video).first else {
            return .failure(.failed("The video couldn’t be read."))
        }
        let natural = (try? await track.load(.naturalSize)) ?? .zero
        let turn = (try? await track.load(.preferredTransform)) ?? .identity
        guard natural.width > 0, natural.height > 0 else { return .failure(.failed("The video couldn’t be read.")) }

        // The stretch, as its own short movie (with its sound, if wanted).
        var range = CMTimeRange(start: CMTime(seconds: plan.start, preferredTimescale: 90_000),
                                end: CMTime(seconds: plan.end, preferredTimescale: 90_000))
        if let whole = try? await track.load(.timeRange) { range = range.intersection(whole) }
        guard range.duration.seconds > 0 else { return .failure(.failed("That stretch has no video in it.")) }
        let movie = AVMutableComposition()
        guard let video = movie.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid)
        else { return .failure(.failed("The clip couldn’t be put together.")) }
        do { try video.insertTimeRange(range, of: track, at: .zero) } catch {
            return .failure(.failed(error.localizedDescription))
        }
        video.preferredTransform = turn
        if plan.sound, let voice = try? await asset.loadTracks(withMediaType: .audio).first,
           let sound = movie.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid) {
            try? sound.insertTimeRange(range, of: voice, at: .zero)
        }

        let shown = CGRect(origin: .zero, size: natural).applying(turn)
        let px = cropPixels(source.size, plan.crop)
        let out = outSize(source.size, plan)
        let frame = CGRect(origin: .zero, size: out)
        let keepHDR = keepsHDR(source, plan, stickers: overlay != nil)

        let picture: AVMutableVideoComposition
        if let overlay {
            // Stickers: drawn once, here, then laid over every frame.
            guard let cg = CIContext().createCGImage(overlay, from: frame, format: .RGBA8,
                                                     colorSpace: CGColorSpace(name: CGColorSpace.sRGB)) else {
                return .failure(.failed("The stickers couldn’t be drawn."))
            }
            let layer = CIImage(cgImage: cg)
            // The crop as fractions, bottom-left origin (Core Image's), so it holds whatever size the frame comes at.
            let fx = px.minX / source.size.width, fw = px.width / source.size.width
            let fh = px.height / source.size.height, fy = 1 - (px.maxY / source.size.height)
            picture = AVMutableVideoComposition(asset: movie, applyingCIFiltersWithHandler: { request in
                var img = request.sourceImage
                let e = img.extent
                let cut = CGRect(x: e.minX + fx * e.width, y: e.minY + fy * e.height,
                                 width: fw * e.width, height: fh * e.height)
                img = img.cropped(to: cut).transformed(by: CGAffineTransform(translationX: -cut.minX, y: -cut.minY))
                let sx = out.width / max(1, cut.width), sy = out.height / max(1, cut.height)
                if abs(sx - 1) > 0.0005 || abs(sy - 1) > 0.0005 {
                    img = img.clampedToExtent().applyingFilter("CILanczosScaleTransform", parameters: [
                        kCIInputScaleKey: sy, kCIInputAspectRatioKey: sx / sy])
                }
                img = layer.composited(over: img.cropped(to: frame)).cropped(to: frame)
                request.finish(with: img, context: nil)
            })
        } else {
            // No stickers: the frame is only moved — the track's turn, the crop's corner to the origin, the scale.
            let upright = turn.concatenating(CGAffineTransform(translationX: -shown.minX, y: -shown.minY))
            let placed = upright
                .concatenating(CGAffineTransform(translationX: -px.minX, y: -px.minY))
                .concatenating(CGAffineTransform(scaleX: out.width / px.width, y: out.height / px.height))
            picture = AVMutableVideoComposition()
            let whole = AVMutableVideoCompositionInstruction()
            whole.timeRange = CMTimeRange(start: .zero, duration: movie.duration)
            let layer = AVMutableVideoCompositionLayerInstruction(assetTrack: video)
            layer.setTransform(placed, at: .zero)
            whole.layerInstructions = [layer]
            picture.instructions = [whole]
        }
        picture.renderSize = out
        picture.frameDuration = frameDuration(outFPS(source, plan))
        if source.isHDR {
            if keepHDR {
                picture.colorPrimaries = AVVideoColorPrimaries_ITU_R_2020
                picture.colorTransferFunction = source.isPQ ? AVVideoTransferFunction_SMPTE_ST_2084_PQ
                                                            : AVVideoTransferFunction_ITU_R_2100_HLG
                picture.colorYCbCrMatrix = AVVideoYCbCrMatrix_ITU_R_2020
            } else {                                        // standard range (asked for, or stickers): said outright
                picture.colorPrimaries = AVVideoColorPrimaries_ITU_R_709_2
                picture.colorTransferFunction = AVVideoTransferFunction_ITU_R_709_2
                picture.colorYCbCrMatrix = AVVideoYCbCrMatrix_ITU_R_709_2
            }
        }

        // HEVC for HDR (10-bit), for anything over 1080p (H.264 at 4K is enormous) and for a side too long for
        // H.264; H.264 otherwise.
        let wantsHEVC = keepHDR || min(out.width, out.height) > 1080 || max(out.width, out.height) > h264Longest
        let session = (wantsHEVC ? AVAssetExportSession(asset: movie, presetName: AVAssetExportPresetHEVCHighestQuality) : nil)
            ?? AVAssetExportSession(asset: movie, presetName: AVAssetExportPresetHighestQuality)
        guard let session else { return .failure(.failed("This iPhone can’t make that kind of video.")) }
        var ext = ["mov", "mp4", "m4v"].contains(source.url.pathExtension.lowercased())
            ? source.url.pathExtension.lowercased() : "mov"
        var type: AVFileType = ext == "mp4" ? .mp4 : ext == "m4v" ? .m4v : .mov
        if !session.supportedFileTypes.contains(type) { type = .mov; ext = "mov" }
        let dest = destination(for: source.url, ext: ext)
        let temp = DriveWriter.tempURL(for: dest)
        session.videoComposition = picture
        session.outputURL = temp
        session.outputFileType = type

        // The video's own details go with the clip; a capture date that can be read is stamped again in both
        // places a reader looks, so it survives the encode (the idea of `MediaEditing.upscaleVideo`).
        var captured: Date?
        if let item = try? await asset.load(.creationDate) {
            captured = try? await item.load(.dateValue)
            if captured == nil, let text = try? await item.load(.stringValue) {
                captured = ISO8601DateFormatter().date(from: text)
            }
        }
        var meta = ((try? await asset.load(.metadata)) ?? [])
            + ((try? await asset.loadMetadata(for: .quickTimeMetadata)) ?? [])
        if let captured {                                   // (a date that couldn't be read is left as it is)
            meta = meta.filter { $0.commonKey != .commonKeyCreationDate
                && $0.identifier != .quickTimeMetadataCreationDate && $0.identifier != .commonIdentifierCreationDate }
            let iso = ISO8601DateFormatter().string(from: captured)
            for id in [AVMetadataIdentifier.commonIdentifierCreationDate, .quickTimeMetadataCreationDate] {
                let item = AVMutableMetadataItem()
                item.identifier = id
                item.value = iso as NSString
                meta.append(item)
            }
        }
        session.metadata = meta
        let fileDate: Date? = {
            let a = try? FileManager.default.attributesOfItem(atPath: source.url.path)
            return (a?[.creationDate] as? Date) ?? (a?[.modificationDate] as? Date)
        }()

        let watch = Task {
            while !Task.isCancelled {
                if cancelled() { session.cancelExport() }
                progress(Double(session.progress))
                try? await Task.sleep(nanoseconds: 200_000_000)
            }
        }
        await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
            session.exportAsynchronously { cont.resume() }
        }
        watch.cancel()
        guard session.status == .completed else {
            try? FileManager.default.removeItem(at: temp)
            if session.status == .cancelled || cancelled() { return .failure(.cancelled) }
            return .failure(.failed(session.error?.localizedDescription ?? "The clip couldn’t be made."))
        }
        progress(1)
        do { try await DriveWriter.shared.commit(temp, to: dest) } catch {
            try? FileManager.default.removeItem(at: temp)
            return .failure(.failed(error.localizedDescription))
        }
        // Dated like the video it came from — never "today".
        if let date = captured ?? fileDate {
            try? FileManager.default.setAttributes([.creationDate: date, .modificationDate: date], ofItemAtPath: dest.path)
        }
        return .success(dest)
    }
}

/// Stop, asked from the screen and read by the export (which runs off the main actor).
nonisolated final class ClipStop: @unchecked Sendable {
    private let lock = NSLock()
    private var asked = false
    func ask() { lock.lock(); asked = true; lock.unlock() }
    var isAsked: Bool { lock.lock(); defer { lock.unlock() }; return asked }
}

// MARK: - The preview's player

/// The preview: plays round the chosen stretch and seeks exactly. A drag on the strip asks for a seek at every
/// point of the finger; the player is given one at a time, always the latest.
@Observable final class ClipPlayback {
    let player = AVPlayer()
    private(set) var position = 0.0
    private(set) var playing = false
    var muted = false { didSet { player.isMuted = muted } }
    var exported = 0.0                          // the export's progress, 0…1

    @ObservationIgnored var start = 0.0
    @ObservationIgnored var end = 0.0
    @ObservationIgnored private var token: Any?
    @ObservationIgnored private var ended: NSObjectProtocol?
    @ObservationIgnored private var wanted: Double?
    @ObservationIgnored private var seeking = false
    @ObservationIgnored private var rewinding = false

    func load(_ url: URL, at: Double, start: Double, end: Double) {
        self.start = start
        self.end = end
        player.actionAtItemEnd = .pause
        let item = AVPlayerItem(url: url)
        player.replaceCurrentItem(with: item)
        // A stretch that goes to the video's last frame never passes its own end: the video running out is told
        // by its own notice (not by the player standing still — iOS pauses a player for other reasons too).
        if let ended { NotificationCenter.default.removeObserver(ended) }
        ended = NotificationCenter.default.addObserver(forName: .AVPlayerItemDidPlayToEndTime, object: item,
                                                       queue: .main) { [weak self] _ in
            guard let self else { return }
            MainActor.assumeIsolated { if self.playing { self.rewind() } }
        }
        if token == nil {
            token = player.addPeriodicTimeObserver(forInterval: CMTime(value: 1, timescale: 30), queue: .main) { [weak self] time in
                guard let self else { return }
                let seconds = time.seconds
                MainActor.assumeIsolated { self.tick(seconds) }         // (the observer runs on the main queue)
            }
        }
        seek(at)
    }

    private func tick(_ t: Double) {
        guard t.isFinite else { return }
        if wanted == nil, !seeking, !rewinding { position = t }
        guard playing, !rewinding else { return }
        // Round the stretch: back to its start once past its end.
        if t >= end - 0.03 || t < start - 0.3 { rewind() }
    }

    /// Back to the stretch's start, playing. One at a time: the player goes on reporting the old time until an
    /// exact seek lands, and asking again at every tick would keep cancelling the one under way.
    private func rewind() {
        guard !rewinding else { return }
        rewinding = true
        position = start
        player.seek(to: CMTime(seconds: start, preferredTimescale: 600), toleranceBefore: .zero, toleranceAfter: .zero) { [weak self] _ in
            guard let self else { return }
            Task { @MainActor in
                self.rewinding = false
                if self.playing { self.player.play() }
            }
        }
    }

    func toggle() {
        // (iOS can pause the player itself — Control Center, a call: then the button starts it again)
        if playing, player.rate == 0, !rewinding { player.play() } else if playing { pause() } else { play() }
    }

    func play() {
        playing = true
        if position < start - 0.01 || position >= end - 0.05 { rewind() } else { player.play() }
    }

    func pause() {
        playing = false
        player.pause()
    }

    /// Look at a moment, exactly.
    func seek(_ t: Double) {
        position = max(0, t)
        wanted = position
        if !seeking { next() }
    }

    private func next() {
        guard let t = wanted else { seeking = false; return }
        wanted = nil
        seeking = true
        player.seek(to: CMTime(seconds: t, preferredTimescale: 600), toleranceBefore: .zero, toleranceAfter: .zero) { [weak self] _ in
            guard let self else { return }
            Task { @MainActor in self.next() }
        }
    }

    func stop() {
        pause()
        if let token { player.removeTimeObserver(token) }
        token = nil
        if let ended { NotificationCenter.default.removeObserver(ended) }
        ended = nil
        player.replaceCurrentItem(with: nil)
    }
}

private struct ClipSurface: UIViewRepresentable {
    let player: AVPlayer

    func makeUIView(context: Context) -> ClipSurfaceView {
        let view = ClipSurfaceView()
        view.show(player)
        return view
    }

    func updateUIView(_ view: ClipSurfaceView, context: Context) { view.show(player) }
}

private final class ClipSurfaceView: UIView {
    override class var layerClass: AnyClass { AVPlayerLayer.self }

    func show(_ player: AVPlayer) {
        backgroundColor = .black
        guard let layer = layer as? AVPlayerLayer else { return }
        if layer.player !== player { layer.player = player }
        layer.videoGravity = .resizeAspect
    }
}

// MARK: - The strip

/// The video as a filmstrip: two yellow ends to drag (the stretch), a white line where the video is, a touch
/// anywhere else to look there. `view` is the part of the video the strip covers — all of it, or, zoomed, the
/// stretch and a little each side. One gesture over the whole strip decides, as it begins, what it has hold of.
private struct ClipStrip: View {
    let thumbs: [UIImage]
    let view: ClosedRange<Double>
    let start: Double
    let end: Double
    let playback: ClipPlayback                      // (its position is read here, so only the strip follows it)
    let onStart: (Double) -> Void
    let onEnd: (Double) -> Void
    let onSeek: (Double) -> Void
    let onRelease: () -> Void

    private enum Hold { case start, end, seek }
    @State private var hold: Hold?
    @State private var slip: CGFloat = 0            // finger to the edge it took hold of, kept through the drag
    /// A finger is down. Unlike `hold` it resets by itself when a touch is cancelled (no `onEnded` then) — and
    /// that is when `hold` is let go, or the next touch would move whichever end the last one had.
    @GestureState private var touching = false

    private static let grip: CGFloat = 18
    static let height: CGFloat = 54

    var body: some View {
        GeometryReader { geo in
            let w = max(1, geo.size.width - 2 * Self.grip)
            let a = x(start, w), b = x(end, w), p = x(playback.position, w)
            ZStack(alignment: .topLeading) {
                ZStack(alignment: .topLeading) {
                    frames(width: w)
                    Rectangle().fill(Color.black.opacity(0.62))
                        .frame(width: max(0, a - Self.grip), height: Self.height)
                    Rectangle().fill(Color.black.opacity(0.62))
                        .frame(width: max(0, Self.grip + w - b), height: Self.height)
                        .offset(x: b - Self.grip)
                }
                .frame(width: w, height: Self.height, alignment: .topLeading)
                .clipShape(RoundedRectangle(cornerRadius: 6))
                .offset(x: Self.grip)

                Rectangle().stroke(Color.yellow, lineWidth: 3)
                    .frame(width: max(2, b - a), height: Self.height - 3)
                    .offset(x: a, y: 1.5)
                gripMark("chevron.compact.left").offset(x: a - Self.grip)
                gripMark("chevron.compact.right").offset(x: b)
                Capsule().fill(Color.white)
                    .frame(width: 3, height: Self.height + 10)
                    .shadow(color: .black.opacity(0.6), radius: 1)
                    .offset(x: p - 1.5, y: -5)
                    .allowsHitTesting(false)
            }
            .frame(width: geo.size.width, height: Self.height, alignment: .topLeading)
            .contentShape(Rectangle())
            .gesture(drag(width: w))
            .onChange(of: touching) { _, down in if !down { hold = nil } }
        }
        .frame(height: Self.height)
        .accessibilityElement()
        .accessibilityLabel("The stretch to keep")
        .accessibilityHint("Use the Start and End buttons below to change it")
    }

    private func frames(width w: CGFloat) -> some View {
        HStack(spacing: 0) {
            if thumbs.isEmpty {
                Rectangle().fill(Color.white.opacity(0.08))
            } else {
                ForEach(thumbs.indices, id: \.self) { i in
                    Image(uiImage: thumbs[i]).resizable().scaledToFill()
                        .frame(width: w / CGFloat(thumbs.count), height: Self.height).clipped()
                }
            }
        }
        .frame(width: w, height: Self.height)
    }

    private func gripMark(_ symbol: String) -> some View {
        RoundedRectangle(cornerRadius: 5).fill(Color.yellow)
            .frame(width: Self.grip, height: Self.height)
            .overlay(Image(systemName: symbol).font(.system(size: 20, weight: .bold)).foregroundStyle(.black))
            .allowsHitTesting(false)
    }

    private var span: Double { max(0.0001, view.upperBound - view.lowerBound) }

    private func x(_ t: Double, _ w: CGFloat) -> CGFloat {
        let f = (min(max(t, view.lowerBound), view.upperBound) - view.lowerBound) / span
        return Self.grip + CGFloat(f) * w
    }

    private func time(at x: CGFloat, _ w: CGFloat) -> Double {
        view.lowerBound + Double(min(max((x - Self.grip) / w, 0), 1)) * span
    }

    private func drag(width w: CGFloat) -> some Gesture {
        DragGesture(minimumDistance: 0, coordinateSpace: .local)
            .updating($touching) { _, down, _ in down = true }
            .onChanged { v in
                if hold == nil {
                    let a = x(start, w), b = x(end, w), at = v.startLocation.x
                    let onA = at >= a - Self.grip - 12 && at <= a + 10
                    let onB = at >= b - 10 && at <= b + Self.grip + 12
                    if onA && onB { hold = at < (a + b) / 2 ? .start : .end }
                    else if onA { hold = .start }
                    else if onB { hold = .end }
                    else { hold = .seek }
                    slip = hold == .start ? a - at : hold == .end ? b - at : 0
                    if hold != .seek { Haptics.selection() }
                }
                let t = time(at: v.location.x + slip, w)
                switch hold {
                case .start: onStart(t)
                case .end:   onEnd(t)
                default:     onSeek(t)
                }
            }
            .onEnded { _ in
                let was = hold
                hold = nil
                if was != .seek { onRelease() }
            }
    }
}

/// Where the video is, of how long — a view of its own, so that it (and the strip) are all that is drawn again as
/// the video plays, not the whole screen.
private struct ClipTime: View {
    let playback: ClipPlayback
    let duration: Double

    var body: some View {
        Text("\(VideoClip.clock(playback.position)) / \(VideoClip.clock(duration))")
            .font(.footnote.monospacedDigit()).foregroundStyle(.secondary)
    }
}

// MARK: - The screen

struct VideoClipEditor: View {
    @Environment(Library.self) private var library
    @Environment(\.dismiss) private var dismiss
    let url: URL
    var startAt = 0.0
    var onDone: () -> Void = {}

    private enum Pane: String, CaseIterable, Identifiable {
        case trim, crop, stickers, text, output
        var id: String { rawValue }
        var label: String {
            switch self {
            case .trim: return "Trim"
            case .crop: return "Crop"
            case .stickers: return "Stickers"
            case .text: return "Text"
            case .output: return "Output"
            }
        }
        var symbol: String {
            switch self {
            case .trim: return "scissors"
            case .crop: return "crop"
            case .stickers: return "face.smiling"
            case .text: return "textformat"
            case .output: return "slider.horizontal.3"
            }
        }
    }

    /// The crop box's kept shape (width ÷ height), or free.
    private enum CropShape: String, CaseIterable, Identifiable {
        case freeform, original, r1x1, r4x5, r9x16, r16x9, r3x4, r4x3
        var id: String { rawValue }
        var label: String {
            switch self {
            case .freeform: return "Freeform"
            case .original: return "Original"
            case .r1x1: return "1:1"
            case .r4x5: return "4:5"
            case .r9x16: return "9:16"
            case .r16x9: return "16:9"
            case .r3x4: return "3:4"
            case .r4x3: return "4:3"
            }
        }
        var ratio: CGFloat? {
            switch self {
            case .freeform, .original: return nil
            case .r1x1: return 1
            case .r4x5: return 4.0 / 5.0
            case .r9x16: return 9.0 / 16.0
            case .r16x9: return 16.0 / 9.0
            case .r3x4: return 3.0 / 4.0
            case .r4x3: return 4.0 / 3.0
            }
        }
    }

    @State private var playback = ClipPlayback()
    @State private var source: VideoClip.Source?
    @State private var unreadable = false
    @State private var plan = VideoClip.Plan()
    @State private var shape: CropShape = .freeform
    @State private var tab: Pane = .trim
    @State private var thumbs: [UIImage] = []
    @State private var stripView: ClosedRange<Double> = 0...1
    @State private var zoomed = false

    @State private var stickers: [PhotoEditorView.StickerItem] = []
    @State private var selectedSticker: UUID?
    @State private var texts: [PhotoEditorView.TextOverlayItem] = []
    @State private var selectedText: UUID?
    @State private var showChristmas = false
    @State private var showCheeky = false
    @State private var showMaker = false
    @State private var showPhotos = false
    @State private var pickedPhoto: PhotosPickerItem?

    @State private var exporting = false
    @State private var stop: ClipStop?
    @State private var problem: String?

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()
            if let source {
                VStack(spacing: 0) {
                    topBar(source)
                    preview(source)
                    transport(source)
                    ClipStrip(thumbs: thumbs, view: stripView, start: plan.start, end: plan.end,
                              playback: playback,
                              onStart: { setStart($0, look: true) }, onEnd: { setEnd($0, look: true) },
                              onSeek: { playback.pause(); playback.seek($0) },
                              onRelease: { if zoomed { fitStrip() } })
                        .padding(.horizontal, 6).padding(.top, 8)
                    ends(source)
                    tabBar
                    ScrollView(.vertical, showsIndicators: false) {
                        panel(source).padding(.vertical, 10)
                    }
                    .frame(height: 172)
                }
                .disabled(exporting)
                if exporting { exportCard }
            } else if unreadable {
                VStack(spacing: 14) {
                    Image(systemName: "video.slash").font(.system(size: 40)).foregroundStyle(.secondary)
                    Text("This video can’t be opened here.").foregroundStyle(.white)
                    Button("Close") { dismiss() }.buttonStyle(.bordered).tint(.white)
                }
            } else {
                ProgressView().tint(.white)
            }
        }
        .preferredColorScheme(.dark)
        .tint(.white)
        .task { await load() }
        .task(id: stripKey) { await loadStrip() }
        .onChange(of: tab) { old, new in
            // To or from Crop the picture is a different view with a fresh player layer: a paused player is
            // asked for its frame again, so the layer isn't left black until the next seek.
            if (old == .crop) != (new == .crop), !playback.playing { playback.seek(playback.position) }
        }
        .onDisappear { playback.stop() }
        .photosPicker(isPresented: $showPhotos, selection: $pickedPhoto, matching: .images)
        .onChange(of: pickedPhoto) { _, item in
            guard let item else { return }
            Task {
                if let data = try? await item.loadTransferable(type: Data.self), let image = UIImage(data: data) {
                    stickers.append(PhotoEditorView.StickerItem(data: data, image: image, original: image))
                    selectedSticker = stickers.last?.id
                }
                pickedPhoto = nil
            }
        }
        .alert("Couldn’t Make the Clip", isPresented: Binding(get: { problem != nil }, set: { if !$0 { problem = nil } })) {
            Button("OK") { problem = nil }
        } message: { Text(problem ?? "") }
    }

    // MARK: Top bar

    private func topBar(_ source: VideoClip.Source) -> some View {
        HStack {
            Button("Cancel") { dismiss() }
            Spacer()
            VStack(spacing: 1) {
                Text("Clip Video").font(.headline)
                Text(summary(source)).font(.caption2.monospacedDigit()).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer()
            Button { save() } label: {
                Text("Save").font(.subheadline.weight(.semibold))
                    .padding(.horizontal, 16).padding(.vertical, 7)
                    .background(Color.yellow, in: Capsule())
                    .foregroundStyle(.black)
            }
            .disabled(plan.length < VideoClip.minLength)
            .accessibilityHint("Saves the clip as a new video beside the original")
        }
        .padding(.horizontal, 14).padding(.vertical, 8)
    }

    private func summary(_ source: VideoClip.Source) -> String {
        let out = VideoClip.outSize(source.size, plan)
        return "\(Int(out.width)) × \(Int(out.height)) · \(rateLabel(VideoClip.outFPS(source, plan))) fps · \(lengthLabel(plan.length))"
    }

    // MARK: The picture

    /// Crop: the whole picture with the box on it. Everything else: the clip as it will be — the crop filling
    /// the space, stickers and words on it (theirs to move on the Stickers and Text sides).
    private func preview(_ source: VideoClip.Source) -> some View {
        GeometryReader { geo in
            let room = CGSize(width: max(1, geo.size.width - 20), height: max(1, geo.size.height - 16))
            ZStack {
                if tab == .crop {
                    ClipSurface(player: playback.player)
                    CropOverlay(box: $plan.crop, imageSize: source.size, normalizedRatio: constraint(source),
                                onBegin: { })
                } else {
                    let px = VideoClip.cropPixels(source.size, plan.crop)
                    croppedPicture(source, px, in: room)
                        .onTapGesture { playback.toggle() }
                    StickerOverlay(stickers: $stickers,
                                   selected: tab == .stickers ? $selectedSticker : .constant(nil),
                                   imageSize: px.size)
                        .allowsHitTesting(tab == .stickers)
                    TextOverlay(texts: $texts,
                                selected: tab == .text ? $selectedText : .constant(nil),
                                imageSize: px.size)
                        .allowsHitTesting(tab == .text)
                }
            }
            .frame(width: room.width, height: room.height)
            .position(x: geo.size.width / 2, y: geo.size.height / 2)
        }
    }

    /// The player drawn so that only the crop shows: the whole picture sized to put the crop exactly over the
    /// space it gets, and the rest clipped away.
    private func croppedPicture(_ source: VideoClip.Source, _ px: CGRect, in room: CGSize) -> some View {
        let k = min(room.width / px.width, room.height / px.height)
        return ClipSurface(player: playback.player)
            .frame(width: source.size.width * k, height: source.size.height * k)
            .offset(x: -px.minX * k, y: -px.minY * k)
            .frame(width: px.width * k, height: px.height * k, alignment: .topLeading)
            .clipped()
            .contentShape(Rectangle())
    }

    private func constraint(_ source: VideoClip.Source) -> CGFloat? {
        switch shape {
        case .freeform: return nil
        case .original: return 1                    // (1 in fractions = the picture's own shape)
        default:        return (shape.ratio ?? 1) / (source.size.width / max(1, source.size.height))
        }
    }

    // MARK: Play, and the stretch's two ends

    private func transport(_ source: VideoClip.Source) -> some View {
        HStack(spacing: 18) {
            Button { step(-1, source) } label: { Image(systemName: "backward.frame.fill") }
                .buttonRepeatBehavior(.enabled)
                .accessibilityLabel("Back one frame")
            Button { playback.toggle() } label: {
                Image(systemName: playback.playing ? "pause.fill" : "play.fill")
                    .font(.system(size: 20)).frame(width: 44, height: 36)
            }
            .accessibilityLabel(playback.playing ? "Pause" : "Play the stretch")
            Button { step(1, source) } label: { Image(systemName: "forward.frame.fill") }
                .buttonRepeatBehavior(.enabled)
                .accessibilityLabel("Forward one frame")
            ClipTime(playback: playback, duration: source.duration)
            Spacer()
            if source.hasSound {
                Button { playback.muted.toggle() } label: {
                    Image(systemName: playback.muted ? "speaker.slash.fill" : "speaker.wave.2.fill")
                }
                .accessibilityLabel(playback.muted ? "Unmute the preview" : "Mute the preview")
            }
        }
        .padding(.horizontal, 16).padding(.top, 6)
    }

    private func ends(_ source: VideoClip.Source) -> some View {
        let frame = 1 / max(1, source.fps)
        return HStack(spacing: 6) {
            end("Start", plan.start, back: { setStart(plan.start - frame, look: true); settle() },
                on: { setStart(plan.start + frame, look: true); settle() })
            Spacer(minLength: 4)
            Text(lengthLabel(plan.length)).font(.footnote.weight(.semibold).monospacedDigit()).foregroundStyle(.yellow)
            Spacer(minLength: 4)
            end("End", plan.end, back: { setEnd(plan.end - frame, look: true); settle() },
                on: { setEnd(plan.end + frame, look: true); settle() })
        }
        .padding(.horizontal, 12).padding(.top, 8)
    }

    private func end(_ name: String, _ time: Double, back: @escaping () -> Void, on: @escaping () -> Void) -> some View {
        HStack(spacing: 2) {
            Button(action: back) { Image(systemName: "chevron.left").frame(width: 30, height: 30) }
                .buttonRepeatBehavior(.enabled)
                .accessibilityLabel("\(name) one frame earlier")
            VStack(spacing: 0) {
                Text(name).font(.caption2).foregroundStyle(.secondary)
                Text(clock(time)).font(.footnote.monospacedDigit())
            }
            .frame(minWidth: 62)
            Button(action: on) { Image(systemName: "chevron.right").frame(width: 30, height: 30) }
                .buttonRepeatBehavior(.enabled)
                .accessibilityLabel("\(name) one frame later")
        }
        .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 9))
    }

    // MARK: Tabs and panels

    private var tabBar: some View {
        HStack(spacing: 0) {
            ForEach(Pane.allCases) { t in
                Button {
                    if tab != t { Haptics.selection() }
                    tab = t
                    if t != .stickers { selectedSticker = nil }
                    if t != .text { selectedText = nil }
                } label: {
                    VStack(spacing: 3) {
                        Image(systemName: t.symbol).font(.system(size: 17))
                        Text(t.label).font(.caption2)
                    }
                    .frame(maxWidth: .infinity).padding(.vertical, 7)
                    .foregroundStyle(tab == t ? Color.yellow : Color.white.opacity(0.75))
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(tab == t ? .isSelected : [])
            }
        }
        .padding(.top, 8)
        .overlay(alignment: .bottom) { Rectangle().fill(Color.white.opacity(0.12)).frame(height: 0.5) }
    }

    @ViewBuilder
    private func panel(_ source: VideoClip.Source) -> some View {
        switch tab {
        case .trim: trimPanel(source)
        case .crop: cropPanel(source)
        case .stickers: stickerPanel
        case .text: textPanel
        case .output: outputPanel(source)
        }
    }

    private func chip(_ text: String, symbol: String? = nil, on: Bool = false, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 5) {
                if let symbol { Image(systemName: symbol).font(.caption) }
                Text(text).font(.caption.weight(.medium))
            }
            .padding(.horizontal, 12).padding(.vertical, 8)
            .background(on ? Color.yellow : Color.white.opacity(0.12), in: Capsule())
            .foregroundStyle(on ? Color.black : Color.white)
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(on ? .isSelected : [])
    }

    private func row<Content: View>(@ViewBuilder _ content: () -> Content) -> some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) { content() }.padding(.horizontal, 14)
        }
    }

    private func hint(_ text: String) -> some View {
        Text(text).font(.caption).foregroundStyle(.secondary)
            .multilineTextAlignment(.center).padding(.horizontal, 18)
    }

    private func trimPanel(_ source: VideoClip.Source) -> some View {
        VStack(spacing: 12) {
            row {
                chip("Start Here", symbol: "arrow.right.to.line") { startHere(source) }
                chip("End Here", symbol: "arrow.left.to.line") { endHere(source) }
                chip("Whole Video", symbol: "arrow.left.and.right") {
                    setStart(0, look: false); setEnd(source.duration, look: false); settle()
                }
                chip("Zoom Strip", symbol: "plus.magnifyingglass", on: zoomed) {
                    zoomed.toggle()
                    fitStrip()
                }
            }
            hint("Drag the yellow ends to choose the stretch — as long or as short as you like. Touch the strip to look somewhere; Start Here and End Here set an end where the video is. The arrows move an end a frame at a time.")
        }
    }

    private func cropPanel(_ source: VideoClip.Source) -> some View {
        VStack(spacing: 12) {
            row {
                ForEach(CropShape.allCases) { s in
                    chip(s.label, on: shape == s) { pick(s, source) }
                }
            }
            hint("Drag the box’s corners, sides or middle. Freeform is any shape; a ratio keeps the box that shape.")
        }
    }

    private func outputPanel(_ source: VideoClip.Source) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 0) {
                Text("Size").font(.caption).foregroundStyle(.secondary).frame(width: 64, alignment: .leading).padding(.leading, 14)
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(VideoClip.sizes, id: \.short) { s in
                            chip(s.label, on: plan.shortSide == s.short) { plan.shortSide = s.short }
                        }
                    }
                    .padding(.trailing, 14)
                }
            }
            HStack(spacing: 0) {
                Text("Frames").font(.caption).foregroundStyle(.secondary).frame(width: 64, alignment: .leading).padding(.leading, 14)
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(VideoClip.rates, id: \.self) { r in
                            chip(r == 0 ? "Same (\(rateLabel(source.fps)))" : "\(Int(r)) fps", on: plan.fps == r) { plan.fps = r }
                        }
                    }
                    .padding(.trailing, 14)
                }
            }
            HStack(spacing: 18) {
                if source.hasSound {
                    Toggle("Sound", isOn: $plan.sound).fixedSize()
                }
                if source.isHDR {
                    Toggle("Keep HDR", isOn: $plan.keepHDR).fixedSize()
                        .disabled(!(stickers.isEmpty && texts.isEmpty))
                }
                Spacer()
            }
            .font(.subheadline).tint(.yellow).padding(.horizontal, 14)
            if source.isHDR, !(stickers.isEmpty && texts.isEmpty) {
                Text("Stickers and words are standard range, so a clip with them on it is too.")
                    .font(.caption).foregroundStyle(.secondary).padding(.horizontal, 14)
            }
        }
    }

    // MARK: Stickers (the photo editor's)

    private var stickerPanel: some View {
        VStack(spacing: 12) {
            row {
                chip("Christmas", symbol: "snowflake") { showChristmas = true }
                    .sheet(isPresented: $showChristmas) {
                        ChristmasStickerPicker(onPickMine: { recipe, effects in addOwnSticker(recipe, effects: effects) },
                                               onMake: openMaker) { sticker, effects in
                            addPackSticker(sticker, effects: effects)
                        }
                    }
                chip("Cheeky", symbol: "heart.fill") { showCheeky = true }
                    .sheet(isPresented: $showCheeky) {
                        ChristmasStickerPicker(title: "Cheeky Stickers", stickers: ChristmasArt.cheeky,
                                               onPickMine: { recipe, effects in addOwnSticker(recipe, effects: effects) },
                                               onMake: openMaker) { sticker, effects in
                            addPackSticker(sticker, effects: effects)
                        }
                    }
                chip("Make a Sticker", symbol: "character.cursor.ibeam") { showMaker = true }
                    .sheet(isPresented: $showMaker) {
                        StickerMakerView { recipe in addOwnSticker(recipe, effects: true) }
                    }
                chip("From Photos", symbol: "photo.on.rectangle") { showPhotos = true }
            }
            if let sel = stickers.first(where: { $0.id == selectedSticker }) {
                HStack(spacing: 18) {
                    Toggle(isOn: Binding(get: { sel.cutout }, set: { setCutout(sel.id, $0) })) {
                        Label("Cut out", systemImage: "person.crop.circle.badge.checkmark").font(.subheadline)
                    }
                    .tint(.yellow).fixedSize()
                    Spacer()
                    Button { duplicate(sel.id) } label: { Image(systemName: "plus.square.on.square") }
                        .accessibilityLabel("Duplicate sticker")
                    Button { restack(sel.id, front: true) } label: { Image(systemName: "square.3.layers.3d.top.filled") }
                        .accessibilityLabel("Bring to front")
                    Button { restack(sel.id, front: false) } label: { Image(systemName: "square.3.layers.3d.bottom.filled") }
                        .accessibilityLabel("Send to back")
                    Button(role: .destructive) {
                        stickers.removeAll { $0.id == sel.id }
                        selectedSticker = nil
                    } label: { Image(systemName: "trash") }
                        .accessibilityLabel("Delete sticker")
                }
                .padding(.horizontal, 16)
                if sel.packKey.flatMap({ ChristmasArt.sticker($0)?.hasEffects }) == true
                    || (sel.recipe.map { $0.effect != .none } ?? false) {
                    Toggle(isOn: Binding(get: { sel.effects }, set: { setEffects(sel.id, $0) })) {
                        Label("Effects (hearts, stars, sparkles)", systemImage: "sparkles").font(.subheadline)
                    }
                    .tint(.yellow).padding(.horizontal, 16)
                }
                slider("Opacity", Binding(get: { sel.opacity }, set: { v in change(sel.id) { $0.opacity = v } }), 0.05...1)
                Picker("Effect", selection: Binding(get: { sel.effect }, set: { v in change(sel.id) { $0.effect = v } })) {
                    ForEach(StickerEffectKind.allCases) { Text($0.label).tag($0) }
                }
                .pickerStyle(.segmented).padding(.horizontal, 16)
                if sel.effect != .none {
                    slider(sel.effect == .glow ? "Glow" : "Shadow",
                           Binding(get: { sel.effectAmount }, set: { v in change(sel.id) { $0.effectAmount = v } }), 0...1)
                }
            } else {
                hint(stickers.isEmpty
                     ? "The same stickers as the photo editor. Add one, then drag it into place on the clip."
                     : "Touch a sticker to pick it up: drag to move, pinch to resize, twist to turn. Its ✕ deletes it; the corner handle resizes and turns with one finger.")
            }
        }
    }

    private func slider(_ title: String, _ value: Binding<CGFloat>, _ range: ClosedRange<CGFloat>) -> some View {
        HStack(spacing: 12) {
            Text(title).font(.subheadline).frame(width: 70, alignment: .leading)
            Slider(value: Binding(get: { Double(value.wrappedValue) }, set: { value.wrappedValue = CGFloat($0) }),
                   in: Double(range.lowerBound)...Double(range.upperBound))
                .tint(.yellow)
        }
        .padding(.horizontal, 16)
    }

    private func change(_ id: UUID, _ edit: (inout PhotoEditorView.StickerItem) -> Void) {
        guard let i = stickers.firstIndex(where: { $0.id == id }) else { return }
        edit(&stickers[i])
    }

    /// Not all on one spot.
    private var nextSpot: CGPoint {
        let n = CGFloat(stickers.count % 5)
        return CGPoint(x: 0.34 + 0.08 * n, y: 0.36 + 0.07 * n)
    }

    /// A pack sticker (Christmas, Cheeky), placed as the photo editor places it (`addChristmasSticker` there).
    private func addPackSticker(_ sticker: ChristmasArt.Sticker, effects: Bool) {
        let withEffects = effects || !sticker.hasEffects
        let image = ChristmasArt.image(sticker, side: sticker.image == nil ? 1024 : 2000, effects: withEffects)
        guard let data = ChristmasArt.pictureData(sticker, effects: withEffects) ?? image.pngData() else { return }
        var item = PhotoEditorView.StickerItem(data: data, image: image, original: image)
        item.packKey = sticker.key
        item.effects = withEffects
        item.scale = (image.size.width > image.size.height * 1.5 ? 0.5 : 0.28) * (withEffects ? 1 : CGFloat(sticker.plainRatio))
        item.center = nextSpot
        stickers.append(item)
        selectedSticker = item.id
        tab = .stickers
    }

    /// The picker has just closed itself, and a sheet can't open while another is still leaving the screen.
    private func openMaker() {
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.45) { showMaker = true }
    }

    /// One of the person's own stickers, drawn from its recipe off the main actor (`addOwnSticker` there).
    private func addOwnSticker(_ recipe: StickerRecipe, effects: Bool) {
        let withEffects = effects && recipe.effect != .none
        Task {
            let made = await Task.detached(priority: .userInitiated) { () -> (Data, CGFloat)? in
                guard let data = StickerMaker.render(recipe, effects: withEffects)?.pngData() else { return nil }
                return (data, withEffects ? 1 : StickerMaker.plainRatio(recipe))
            }.value
            guard let made, let image = UIImage(data: made.0) else {
                library.postNotice("Couldn’t Make the Sticker", "Those words couldn’t be drawn in that font.")
                return
            }
            var item = PhotoEditorView.StickerItem(data: made.0, image: image, original: image)
            item.recipe = recipe
            item.effects = withEffects
            item.scale = (image.size.width > image.size.height * 1.5 ? 0.5 : 0.32) * made.1
            item.center = nextSpot
            stickers.append(item)
            selectedSticker = item.id
            tab = .stickers
        }
    }

    /// A saying's or wordmark's hearts, stars and sparkles on or off: its other picture takes its place, and its
    /// width follows so the words stay the size they were (`setStickerEffects` there).
    private func setEffects(_ id: UUID, _ on: Bool) {
        guard let now = stickers.first(where: { $0.id == id }), now.effects != on else { return }
        if let recipe = now.recipe {
            guard recipe.effect != .none else { return }
            Task {
                let made = await Task.detached(priority: .userInitiated) { () -> (Data, CGFloat)? in
                    guard let data = StickerMaker.render(recipe, effects: on)?.pngData() else { return nil }
                    return (data, StickerMaker.plainRatio(recipe))
                }.value
                guard let made, let image = UIImage(data: made.0) else { return }
                change(id) {
                    guard $0.effects != on else { return }
                    $0.data = made.0
                    $0.image = image
                    $0.original = image
                    $0.cutout = false
                    $0.effects = on
                    $0.scale = min(2.5, max(0.05, on ? $0.scale / made.1 : $0.scale * made.1))
                }
            }
            return
        }
        guard let key = now.packKey, let sticker = ChristmasArt.sticker(key), sticker.hasEffects else { return }
        let image = ChristmasArt.image(sticker, side: 2000, effects: on)
        guard let data = ChristmasArt.pictureData(sticker, effects: on) ?? image.pngData() else { return }
        let ratio = CGFloat(max(0.05, sticker.plainRatio))
        change(id) {
            $0.data = data
            $0.image = image
            $0.original = image
            $0.cutout = false
            $0.effects = on
            $0.scale = min(2.5, max(0.05, on ? $0.scale / ratio : $0.scale * ratio))
        }
    }

    private func setCutout(_ id: UUID, _ on: Bool) {
        guard let i = stickers.firstIndex(where: { $0.id == id }) else { return }
        stickers[i].cutout = on
        if on {
            let original = stickers[i].original
            Task {
                let cut = await Task.detached(priority: .userInitiated) { StickerImaging.cutout(original) }.value
                if let cut { change(id) { if $0.cutout { $0.image = cut } } }
            }
        } else {
            stickers[i].image = stickers[i].original
        }
    }

    private func duplicate(_ id: UUID) {
        guard let from = stickers.first(where: { $0.id == id }) else { return }
        var copy = PhotoEditorView.StickerItem(data: from.data, image: from.image, original: from.original)
        copy.center = CGPoint(x: min(1, from.center.x + 0.06), y: min(1, from.center.y + 0.06))
        copy.scale = from.scale
        copy.rotation = from.rotation
        copy.cutout = from.cutout
        copy.effect = from.effect
        copy.effectAmount = from.effectAmount
        copy.packKey = from.packKey
        copy.recipe = from.recipe
        copy.effects = from.effects
        copy.opacity = from.opacity
        stickers.append(copy)
        selectedSticker = copy.id
    }

    /// Drawn (and saved) in list order: the last is on top.
    private func restack(_ id: UUID, front: Bool) {
        guard let i = stickers.firstIndex(where: { $0.id == id }) else { return }
        let item = stickers.remove(at: i)
        if front { stickers.append(item) } else { stickers.insert(item, at: 0) }
    }

    // MARK: Text

    private var textPanel: some View {
        VStack(spacing: 12) {
            row {
                chip("Add Text", symbol: "textformat") { addText() }
                chip("Snapchat Caption", symbol: "captions.bubble") { addCaption() }
            }
            if let sel = texts.first(where: { $0.id == selectedText }) {
                HStack(spacing: 10) {
                    TextField(sel.caption ? "Caption" : "Text",
                              text: Binding(get: { sel.string }, set: { v in changeText(sel.id) { $0.string = v } }),
                              axis: .vertical)
                        .lineLimit(1...3)
                        .textFieldStyle(.roundedBorder)
                    Button(role: .destructive) {
                        texts.removeAll { $0.id == sel.id }
                        selectedText = texts.last?.id
                    } label: { Image(systemName: "trash") }
                        .accessibilityLabel("Delete text")
                }
                .padding(.horizontal, 16)
                if !sel.caption {
                    HStack(spacing: 12) {
                        Menu {
                            ForEach(TextRender.fonts, id: \.self) { name in
                                Button(name) { changeText(sel.id) { $0.fontName = name } }
                            }
                        } label: {
                            Label(sel.fontName, systemImage: "textformat.size").font(.caption).lineLimit(1)
                                .padding(.horizontal, 10).padding(.vertical, 7)
                                .background(Color.white.opacity(0.12), in: Capsule())
                        }
                        Menu {
                            ForEach(TextEffect.allCases) { fx in
                                Button(fx.label) { changeText(sel.id) { $0.effect = fx } }
                            }
                        } label: {
                            Label(sel.effect.label, systemImage: "sparkles").font(.caption).lineLimit(1)
                                .padding(.horizontal, 10).padding(.vertical, 7)
                                .background(Color.white.opacity(0.12), in: Capsule())
                        }
                        Button { changeText(sel.id) { $0.bold.toggle() } } label: {
                            Image(systemName: "bold").frame(width: 32, height: 32)
                                .background(Circle().fill(Color.white.opacity(sel.bold ? 0.3 : 0.1)))
                        }
                        .accessibilityLabel("Bold")
                        Button { changeText(sel.id) { $0.italic.toggle() } } label: {
                            Image(systemName: "italic").frame(width: 32, height: 32)
                                .background(Circle().fill(Color.white.opacity(sel.italic ? 0.3 : 0.1)))
                        }
                        .accessibilityLabel("Italic")
                        ColorPicker("Colour", selection: Binding(get: { sel.color },
                                                                 set: { v in changeText(sel.id) { $0.color = v } }),
                                    supportsOpacity: false)
                            .labelsHidden()
                    }
                    .padding(.horizontal, 16)
                }
            } else {
                hint(texts.isEmpty
                     ? "Words on the clip, in the photo editor’s fonts and effects — or a Snapchat caption: white words on a dark bar right across."
                     : "Touch words to pick them up: drag to move, pinch to resize, twist to turn. A caption only slides up and down.")
            }
        }
    }

    private func textImage(_ t: PhotoEditorView.TextOverlayItem) -> UIImage? {
        if t.caption { return SnapCaption.image(text: t.string, width: 1170) }   // shown at a phone's width; saved at the clip's
        return TextRender.image(string: t.string, fontName: t.fontName, color: UIColor(t.color),
                                bold: t.bold, italic: t.italic, effect: t.effect)
    }

    private func addText() {
        var t = PhotoEditorView.TextOverlayItem()
        t.center = CGPoint(x: 0.5, y: 0.3 + 0.1 * CGFloat(texts.count % 4))
        t.image = textImage(t)
        texts.append(t)
        selectedText = t.id
    }

    private func addCaption() {
        var t = PhotoEditorView.TextOverlayItem()
        t.caption = true
        t.string = ""
        t.fontName = "Public Sans"
        t.scale = 1
        t.center = CGPoint(x: 0.5, y: 0.82)
        t.image = textImage(t)
        texts.append(t)
        selectedText = t.id
    }

    private func changeText(_ id: UUID, _ edit: (inout PhotoEditorView.TextOverlayItem) -> Void) {
        guard let i = texts.firstIndex(where: { $0.id == id }) else { return }
        edit(&texts[i])
        texts[i].image = textImage(texts[i])
    }

    // MARK: The stretch

    private func setStart(_ t: Double, look: Bool) {
        plan.start = min(max(0, t), max(0, plan.end - VideoClip.minLength))
        playback.start = plan.start
        if look { playback.pause(); playback.seek(plan.start) }
    }

    private func setEnd(_ t: Double, look: Bool) {
        let limit = source?.duration ?? plan.end
        plan.end = max(min(limit, t), plan.start + VideoClip.minLength)
        playback.end = plan.end
        if look {                                   // the last frame *in* the clip (the one at the end itself is left out)
            playback.pause()
            playback.seek(max(plan.start, plan.end - 1 / max(1, source?.fps ?? 30)))
        }
    }

    /// After a change made by a button (not a drag on the strip): a zoomed strip is fitted round the stretch again.
    private func settle() {
        if zoomed { fitStrip() }
    }

    private func startHere(_ source: VideoClip.Source) {
        let at = playback.position
        if at >= plan.end - VideoClip.minLength { setEnd(source.duration, look: false) }   // past the end: the end lets go
        setStart(at, look: false)
        Haptics.light()
        settle()
    }

    private func endHere(_ source: VideoClip.Source) {
        let at = playback.position
        if at <= plan.start + VideoClip.minLength { setStart(0, look: false) }
        setEnd(at, look: false)
        Haptics.light()
        settle()
    }

    private func step(_ frames: Double, _ source: VideoClip.Source) {
        playback.pause()
        playback.seek(min(source.duration, max(0, playback.position + frames / max(1, source.fps))))
    }

    /// What the strip covers: the whole video, or — zoomed — the stretch and a little each side.
    private func fitStrip() {
        guard let source else { return }
        if zoomed {
            let pad = max(1, plan.length * 0.15)
            stripView = max(0, plan.start - pad)...min(source.duration, plan.end + pad)
        } else {
            stripView = 0...max(0.1, source.duration)
        }
    }

    private var stripKey: String {
        "\(source != nil)|\(stripView.lowerBound)|\(stripView.upperBound)"
    }

    private func loadStrip() async {
        guard source != nil else { return }
        try? await Task.sleep(nanoseconds: 200_000_000)     // (a held arrow asks again and again: the last one counts)
        if Task.isCancelled { return }
        let got = await VideoClip.strip(url, from: stripView.lowerBound, to: stripView.upperBound, count: 12)
        if !Task.isCancelled, !got.isEmpty { thumbs = got }
    }

    private func pick(_ s: CropShape, _ source: VideoClip.Source) {
        shape = s
        Haptics.selection()
        switch s {
        case .freeform:
            break
        case .original:
            plan.crop = CGRect(x: 0, y: 0, width: 1, height: 1)
        default:
            // The largest box of that shape, in the middle.
            let nr = (s.ratio ?? 1) / (source.size.width / max(1, source.size.height))
            plan.crop = nr >= 1 ? CGRect(x: 0, y: (1 - 1 / nr) / 2, width: 1, height: 1 / nr)
                                : CGRect(x: (1 - nr) / 2, y: 0, width: nr, height: 1)
        }
    }

    private func load() async {
        guard source == nil, !unreadable else { return }
        guard let read = await VideoClip.read(url) else { unreadable = true; return }
        source = read
        plan.end = read.duration
        plan.sound = read.hasSound
        stripView = 0...max(0.1, read.duration)
        playback.load(url, at: min(max(0, startAt), read.duration), start: 0, end: read.duration)
    }

    // MARK: Saving

    /// Every sticker and word as one clear picture the clip's own size — drawn by the photo editor's own sticker
    /// stage, so each is placed, turned, faded and shadowed exactly as it is on a photo. nil when there are none.
    private func stickerLayer(size: CGSize) -> CIImage? {
        var placed: [EditSticker] = stickers.compactMap { s -> EditSticker? in
            guard var image = CIImage(data: s.data, options: [.applyOrientationProperty: true])
                    ?? CIImage(image: s.image) else { return nil }
            if s.cutout { image = StickerImaging.cutout(ci: image) ?? image }
            return EditSticker(image: image, center: s.center, scale: Double(s.scale), rotation: s.rotation.radians,
                               effect: s.effect, effectAmount: Double(s.effectAmount), opacity: Double(s.opacity))
        }
        placed += texts.compactMap { t -> EditSticker? in
            if t.caption {                              // drawn by the stage at the clip's own width
                guard !t.string.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
                return EditSticker(image: CIImage.empty(), center: CGPoint(x: 0.5, y: t.center.y), scale: 1,
                                   rotation: 0, caption: t.string)
            }
            guard let ui = t.image ?? textImage(t), let ci = CIImage(image: ui) else { return nil }
            return EditSticker(image: ci, center: t.center, scale: Double(t.scale), rotation: t.rotation.radians)
        }
        guard !placed.isEmpty else { return nil }
        let frame = CGRect(origin: .zero, size: size)
        let clear = CIImage(color: CIColor.clear).cropped(to: frame)
        return EditPipeline.stickerStage(clear, placed).cropped(to: frame)
    }

    private func save() {
        guard let source, !exporting else { return }
        playback.pause()
        let plan = VideoClip.checked(self.plan, for: source)
        let layer = stickerLayer(size: VideoClip.outSize(source.size, plan))
        let asker = ClipStop()
        let meter = playback
        let hold = BackgroundTaskHolder()           // a best-effort window if the app is left mid-way
        hold.begin(name: "Clip Video")
        stop = asker
        meter.exported = 0
        exporting = true
        Task {
            let result = await VideoClip.export(source, plan: plan, overlay: layer,
                                                progress: { f in Task { @MainActor in meter.exported = f } },
                                                cancelled: { asker.isAsked })
            hold.end()
            exporting = false
            stop = nil
            switch result {
            case .success(let dest):
                library.copyTags([(from: source.url, to: dest)])            // the video's tags go with its clip
                library.addTag(VideoClip.tag, to: dest)
                if CropSpec.isTrim(plan.crop) { library.addTag(CropSpec.croppedTag, to: dest) }
                library.markEditedInApp(dest)
                library.contentDidChange(under: dest.deletingLastPathComponent())
                library.showToast("Saved “\(dest.lastPathComponent)”")
                Haptics.success()
                onDone()
                dismiss()
            case .failure(.cancelled):
                break
            case .failure(.failed(let why)):
                Haptics.error()
                problem = why
            }
        }
    }

    private var exportCard: some View {
        VStack(spacing: 14) {
            ProgressView(value: min(1, max(0, playback.exported)))
                .frame(width: 190)
                .tint(.yellow)
            Text("Making the clip… \(Int((min(1, max(0, playback.exported)) * 100).rounded())) %")
                .font(.subheadline.monospacedDigit())
            Button("Stop") { stop?.ask() }
                .buttonStyle(.bordered)
        }
        .padding(26)
        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 16))
    }

    // MARK: Words for numbers

    private func clock(_ seconds: Double) -> String { VideoClip.clock(seconds) }

    private func lengthLabel(_ seconds: Double) -> String {
        seconds >= 60 ? clock(seconds) : String(format: "%.2f s", seconds)
    }

    private func rateLabel(_ fps: Double) -> String {
        abs(fps - fps.rounded()) < 0.01 ? "\(Int(fps.rounded()))" : String(format: "%.2f", fps)
    }
}
