import Foundation
import AVFoundation
import CoreImage
import CoreImage.CIFilterBuiltins
import Metal
import ImageIO
import UIKit

/// The one renderer behind preview, export and thumbnails (ARC-3): a Core Image graph on a
/// Metal-backed `CIContext`. For each request it fetches the source frame per layer, orients and
/// crops it, applies the clip's filter, places it on the canvas (fit → scale → rotate → flip →
/// position), applies opacity and composites over the clip's background. Runs on AVFoundation's
/// rendering queue; reads only the immutable `VEInstruction` and never touches the document.
///
/// The SDR class renders 8-bit BGRA in sRGB. `VECompositorHDR` (chosen by the builder for HDR
/// projects, CAN-7) is the same graph with HDR plumbing: it accepts 10-bit source frames, keeps a
/// 16-bit float working format so highlights above SDR white survive the graph, and writes
/// 64-bit RGBA half frames in the BT.2020 / HLG colour space that the composition declares.
nonisolated class VECompositor: NSObject, AVVideoCompositing, @unchecked Sendable {
    /// Overridden by the HDR subclass. AVFoundation only ever calls `init()`, so this is how the
    /// instance learns which pipeline it is.
    class var isHDR: Bool { false }

    private let renderQueue = DispatchQueue(label: "VideoEditor.compositor", qos: .userInteractive)
    private var renderContext: AVVideoCompositionRenderContext?
    private let ciContext: CIContext
    private let colorSpace: CGColorSpace
    private let hdr: Bool
    /// Videoza: bumped when AVFoundation drops what it has asked for (a scrub, a redraw for a slider). Requests
    /// still waiting on the queue from before are answered "cancelled" rather than drawn — they used to be
    /// drawn one after another, each already out of date, which is most of what made a drag trail the finger.
    private let epochLock = NSLock()
    private var epoch = 0

    /// Videoza: one context per pipeline for the life of the app, not one per compositor. AVFoundation makes a
    /// new compositor whenever a player item is given a composition — and the preview now gives its item one
    /// for every redraw (`VEPlayback.redraw`) — and a new context means compiling its kernels again.
    private static let sharedSDR = makeContext(hdr: false)
    private static let sharedHDR = makeContext(hdr: true)

    /// The same two drawn on the processor: for an export that iOS lets run on in the background *without*
    /// the graphics chip (`VZRenderMode`). Made only if ever wanted.
    private static let softSDR = makeContext(hdr: false, software: true)
    private static let softHDR = makeContext(hdr: true, software: true)

    private static func makeContext(hdr: Bool, software: Bool = false) -> CIContext {
        var options: [CIContextOption: Any] = [.cacheIntermediates: false, .name: hdr ? "VideoEditor.HDR" : "VideoEditor"]
        if software { options[.useSoftwareRenderer] = true }
        if hdr {
            // Linear, extended-range working space: values above 1.0 are the HDR highlights.
            options[.workingFormat] = CIFormat.RGBAh
            if let linear = CGColorSpace(name: CGColorSpace.extendedLinearSRGB) { options[.workingColorSpace] = linear }
        }
        if !software, let device = MTLCreateSystemDefaultDevice() { return CIContext(mtlDevice: device, options: options) }
        return CIContext(options: options)
    }

    override required init() {
        let hdr = Self.isHDR
        self.hdr = hdr
        colorSpace = (hdr ? CGColorSpace(name: CGColorSpace.itur_2100_HLG) : nil) ?? CGColorSpace(name: CGColorSpace.sRGB)!
        ciContext = hdr ? Self.sharedHDR : Self.sharedSDR
        super.init()
    }

    var sourcePixelBufferAttributes: [String: any Sendable]? {
        var formats: [OSType] = [kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange,
                                 kCVPixelFormatType_420YpCbCr8BiPlanarFullRange,
                                 kCVPixelFormatType_32BGRA]
        if hdr {
            formats = [kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange,
                       kCVPixelFormatType_420YpCbCr10BiPlanarFullRange,
                       kCVPixelFormatType_64RGBAHalf] + formats
        }
        return [kCVPixelBufferPixelFormatTypeKey as String: formats,
                kCVPixelBufferMetalCompatibilityKey as String: true]
    }

    var requiredPixelBufferAttributesForRenderContext: [String: any Sendable] {
        [kCVPixelBufferPixelFormatTypeKey as String: [hdr ? kCVPixelFormatType_64RGBAHalf : kCVPixelFormatType_32BGRA],
         kCVPixelBufferMetalCompatibilityKey as String: true]
    }

    /// Without these AVFoundation tone-maps HDR sources to SDR before handing frames over (which
    /// is exactly right for the SDR class).
    var supportsWideColorSourceFrames: Bool { hdr }
    var supportsHDRSourceFrames: Bool { hdr }

    func renderContextChanged(_ newRenderContext: AVVideoCompositionRenderContext) {
        renderQueue.sync { renderContext = newRenderContext }
    }

    /// Videoza: every preview request in the app goes through this one queue, whichever compositor it was made
    /// for. The preview is given a new compositor for each redraw, and each has a queue of its own — on those,
    /// redraws that overtook one another would be drawn side by side, each looking at the same frame afresh.
    private static let previewQueue = DispatchQueue(label: "VideoEditor.compositor.preview", qos: .userInteractive)

    func startRequest(_ request: AVAsynchronousVideoCompositionRequest) {
        epochLock.lock(); let asked = epoch; epochLock.unlock()
        let preview = (request.videoCompositionInstruction as? VEInstruction)?.fast ?? false
        if preview { VZLive.shared.noteDrawn() }          // (the player has asked: `VEPlayback.redraw`'s check)
        (preview ? Self.previewQueue : renderQueue).async { [weak self] in
            guard let self else { request.finishCancelledRequest(); return }
            self.epochLock.lock(); let now = self.epoch; self.epochLock.unlock()
            if now != asked { request.finishCancelledRequest(); return }
            autoreleasepool { self.render(request) }
        }
    }

    func cancelAllPendingVideoCompositionRequests() {
        epochLock.lock(); epoch &+= 1; epochLock.unlock()
    }

    // MARK: Frame pipeline

    private func render(_ request: AVAsynchronousVideoCompositionRequest) {
        let ctx = request.renderContext
        guard let out = ctx.newPixelBuffer() else {
            request.finish(with: NSError(domain: "VideoEditor", code: 1, userInfo: [NSLocalizedDescriptionKey: "No render context"]))
            return
        }
        let renderSize = CGSize(width: CVPixelBufferGetWidth(out), height: CVPixelBufferGetHeight(out))
        let bounds = CGRect(origin: .zero, size: renderSize)
        guard let instruction = request.videoCompositionInstruction as? VEInstruction else {
            // Not ours (shouldn't happen): black frame.
            ciContext.render(CIImage(color: .black).cropped(to: bounds), to: out, bounds: bounds, colorSpace: colorSpace)
            request.finish(withComposedVideoFrame: out)
            return
        }
        let image = Self.compose(instruction: instruction, at: request.compositionTime, renderSize: renderSize) { trackID in
            request.sourceFrame(byTrackID: trackID).map { CIImage(cvPixelBuffer: $0) }
        }
        // (An export with the app away and no chip to draw on: the processor's context. Never the preview.)
        let context = VZRenderMode.isSoftware && !instruction.fast ? (hdr ? Self.softHDR : Self.softSDR) : ciContext
        context.render(image, to: out, bounds: bounds, colorSpace: colorSpace)
        request.finish(withComposedVideoFrame: out)
    }

    /// Pure composition of one frame (also used by the cover generator). `frame(trackID)` supplies
    /// decoded source frames; stills come from `VEImageCache`.
    static func compose(instruction: VEInstruction, at time: CMTime, renderSize: CGSize,
                        frame: (CMPersistentTrackID) -> CIImage?) -> CIImage {
        let canvas = instruction.canvasSize
        let scale = renderSize.width / max(1, canvas.width)
        let bounds = CGRect(origin: .zero, size: renderSize)
        var result = CIImage(color: .black).cropped(to: bounds)
        // Videoza: the preview draws each clip as the document has it *now* (`VZLive`), so a slider or a finger
        // on the picture shows at once without the composition being rebuilt. Exports and covers never do.
        let live = instruction.fast ? VZLive.shared.snapshot() : nil
        // Standard-range pictures drawn into an HDR frame — photos, text, stickers — at the video's own white.
        let lift = instruction.hdr ? instruction.sdrLift : 1

        for built in instruction.layers {
            var layer = built
            if let now = live?.looks[layer.clipID] {
                layer.fx = now.fx; layer.filter = now.filter; layer.opacity = now.opacity
                layer.transform = now.transform; layer.crop = now.crop
                if let b = now.background { layer.background = b }
            }
            // Background under this clip (CAN-4).
            result = background(for: layer, source: nil, canvas: canvas, scale: scale, bounds: bounds, lift: lift, over: result)
            var source: CIImage?
            if layer.trackID != kCMPersistentTrackID_Invalid, let f = frame(layer.trackID) {
                source = VELayerMath.orient(f, rotation: layer.rotation)
            } else if let url = layer.imageURL {
                let sourceTime = sourceTime(for: layer, at: time)
                source = VEImageCache.shared.image(url, maxPixel: Int(max(canvas.width, canvas.height) * 2), kind: layer.kind, sourceTime: sourceTime,
                                                   loopDuration: layer.loopDuration)
                if lift != 1, let still = source { source = VZHDR.lifted(still, by: lift) }
            }
            guard var img = source else { continue }
            if layer.background.kind == "blur" {
                result = background(for: layer, source: img, canvas: canvas, scale: scale, bounds: bounds, lift: lift, over: result)
            }
            // The frame may be a proxy or downsampled still: scale it to the recorded source size so
            // crop fractions and placement stay independent of the decode resolution.
            let e = img.extent
            if e.width > 0, e.height > 0, abs(e.width - layer.sourceSize.width) > 1 || abs(e.height - layer.sourceSize.height) > 1 {
                img = img.transformed(by: CGAffineTransform(scaleX: layer.sourceSize.width / e.width, y: layer.sourceSize.height / e.height))
            }
            img = img.transformed(by: CGAffineTransform(translationX: -img.extent.origin.x, y: -img.extent.origin.y))
            // Videoza: lens correction, retouch and contort, on the whole frame before it is cropped.
            if let fx = layer.fx {
                img = VZFX.shape(fx, image: img.cropped(to: CGRect(origin: .zero, size: layer.sourceSize)),
                                 // (What was found in a clip's frames is remembered by its id and the time: a
                                 // clip turned round shows other frames at the same times.)
                                 key: layer.reversed ? layer.clipID + "<" : layer.clipID,
                                 // (A still is one picture however long it is shown: looked at once.)
                                 time: layer.trackID == kCMPersistentTrackID_Invalid && layer.loopDuration == 0 ? 0 : sourceTime(for: layer, at: time),
                                 shotTime: layer.trackID == kCMPersistentTrackID_Invalid && layer.loopDuration == 0 ? 0 : shotTime(for: layer, at: time),
                                 fast: instruction.fast, hdr: instruction.hdr, rough: live?.dragging ?? false,
                                 // (The retouch is worked as large as the preview draws — see `VZFX.side`.)
                                 shown: max(renderSize.width, renderSize.height), playing: live?.playing ?? false)
            }
            // Crop + straighten (TL-8).
            let cropRect = VELayerMath.cropRect(sourceSize: layer.sourceSize, crop: layer.crop)
            if layer.crop.straighten != 0 {
                let s = VELayerMath.coverScale(width: cropRect.width, height: cropRect.height, degrees: layer.crop.straighten)
                var t = CGAffineTransform(translationX: cropRect.midX, y: cropRect.midY)
                t = t.rotated(by: CGFloat(-layer.crop.straighten) * .pi / 180).scaledBy(x: s, y: s)
                t = t.translatedBy(x: -cropRect.midX, y: -cropRect.midY)
                img = img.transformed(by: t)
            }
            img = img.cropped(to: cropRect).transformed(by: CGAffineTransform(translationX: -cropRect.origin.x, y: -cropRect.origin.y))
            // The clip's look, in source pixels so preview and export agree exactly.
            if let f = layer.filter, f.isActive { img = VEFilterCatalog.apply(f, to: img) }
            if let fx = layer.fx { img = VZFX.colour(fx, image: img) }
            // Place on the canvas, then into render pixels.
            var place = VELayerMath.placement(cropSize: cropRect.size, canvasSize: canvas, transform: layer.transform)
            place = place.concatenating(CGAffineTransform(scaleX: scale, y: scale))
            img = img.transformed(by: place, highQualityDownsample: true)
            // Videoza: a clip enlarged on its way to the frame (an upscaling export) gets back some of the edge
            // that enlarging softens — more the further it is stretched. Nothing is invented: it is sharpening.
            if instruction.sharpen > 0 {
                let fit = min(canvas.width / max(1, cropRect.width), canvas.height / max(1, cropRect.height))
                let grown = Double(fit * CGFloat(max(0.0001, layer.transform.scale)) * scale)
                if grown > 1.05 {
                    let amount = instruction.sharpen * min(1, grown - 1)
                    img = img.applyingFilter("CIUnsharpMask", parameters: [kCIInputRadiusKey: 1.2 * grown, kCIInputIntensityKey: 0.5 * amount])
                        .applyingFilter("CISharpenLuminance", parameters: [kCIInputSharpnessKey: 0.5 * amount])
                }
            }
            if layer.opacity < 0.999 {
                let matrix = CIFilter.colorMatrix()
                matrix.inputImage = img
                matrix.aVector = CIVector(x: 0, y: 0, z: 0, w: CGFloat(max(0, layer.opacity)))
                if let faded = matrix.outputImage { img = faded }
            }
            result = img.cropped(to: bounds).composited(over: result)
        }
        result = VZOverlayRender.draw(live?.overlays ?? instruction.overlays, at: time, canvas: canvas, scale: scale, bounds: bounds,
                                      lift: lift, over: result)
        return result.cropped(to: bounds)
    }

    /// The time in the clip's own video — as it was shot — of the frame shown at `t`: the same as
    /// `sourceTime` for a clip playing forwards, and counted back from the end of its stretch for one playing
    /// backwards. (What was marked on the video by its own time — a followed region — is looked up by this.)
    static func shotTime(for layer: VELayerSpec, at t: CMTime) -> VETime {
        guard layer.reversed else { return sourceTime(for: layer, at: t) }
        let offset = max(0, VETimeUtil.us(t - layer.compositionStart))
        let length = VETime(Double(VETimeUtil.us(layer.compositionDuration)) * layer.rate)
        return max(layer.sourceStart, layer.sourceStart + length - VETime(Double(offset) * layer.rate))
    }

    /// Source time for a still/GIF layer at composition time `t` (GIFs loop at their natural length).
    static func sourceTime(for layer: VELayerSpec, at t: CMTime) -> VETime {
        let offset = max(0, VETimeUtil.us(t - layer.compositionStart))
        var s = layer.sourceStart + VETime(Double(offset) * layer.rate)
        if layer.loopDuration > 0 { s = s % layer.loopDuration }
        return s
    }

    private static func background(for layer: VELayerSpec, source: CIImage?, canvas: CGSize, scale: CGFloat, bounds: CGRect,
                                   lift: Double = 1, over: CIImage) -> CIImage {
        switch layer.background.kind {
        case "none":
            return over
        case "blur":
            guard let src = source else { return over }
            let e = src.extent
            guard e.width > 0, e.height > 0 else { return over }
            let cover = max(bounds.width / e.width, bounds.height / e.height)
            var img = src.transformed(by: CGAffineTransform(translationX: -e.origin.x, y: -e.origin.y))
            img = img.transformed(by: CGAffineTransform(scaleX: cover, y: cover))
            img = img.transformed(by: CGAffineTransform(translationX: (bounds.width - e.width * cover) / 2, y: (bounds.height - e.height * cover) / 2))
            let sigmaPct: [Int: CGFloat] = [1: 0.01, 2: 0.02, 3: 0.04, 4: 0.08]
            let sigma = (sigmaPct[layer.background.blurLevel] ?? 0.02) * min(bounds.width, bounds.height)
            let blurred = img.clampedToExtent().applyingGaussianBlur(sigma: Double(sigma)).cropped(to: bounds)
            return blurred.composited(over: over)
        case "image":
            guard let p = layer.background.path else { return over }
            // Background images resolve to absolute paths at build time (stored in `path`).
            let url = URL(fileURLWithPath: p)
            guard let img0 = VEImageCache.shared.image(url, maxPixel: Int(max(canvas.width, canvas.height)), kind: .image, sourceTime: 0, loopDuration: 0) else { return over }
            let e = img0.extent
            let cover = max(bounds.width / e.width, bounds.height / e.height)
            var img = img0.transformed(by: CGAffineTransform(scaleX: cover, y: cover))
            img = img.transformed(by: CGAffineTransform(translationX: (bounds.width - e.width * cover) / 2, y: (bounds.height - e.height * cover) / 2))
            return VZHDR.lifted(img, by: lift).cropped(to: bounds).composited(over: over)
        default:
            return VZHDR.lifted(CIImage(color: VEColor.ciColor(layer.background.color)), by: lift).cropped(to: bounds).composited(over: over)
        }
    }
}

/// The HDR pipeline (see `VECompositor`). A separate class rather than a flag because
/// `AVMutableVideoComposition.customVideoCompositorClass` is the only way the builder can tell
/// AVFoundation which pixel formats to deliver and expect.
nonisolated final class VECompositorHDR: VECompositor {
    override class var isHDR: Bool { true }
}

/// Decoded stills (and GIF frame sets) for the compositor, keyed by path and size, capped at
/// 64 MB of RAM (NFR-2). GIFs keep their per-frame delays so a layer can pick the frame for a time.
nonisolated final class VEImageCache: @unchecked Sendable {
    static let shared = VEImageCache()

    private let cache: NSCache<NSString, VEImageCacheEntry> = {
        let c = NSCache<NSString, VEImageCacheEntry>()
        c.totalCostLimit = 64 * 1024 * 1024
        return c
    }()

    func image(_ url: URL, maxPixel: Int, kind: VEClipKind, sourceTime: VETime, loopDuration: VETime) -> CIImage? {
        let key = "\(url.path)|\(maxPixel)" as NSString
        let entry: VEImageCacheEntry
        if let e = cache.object(forKey: key) {
            entry = e
        } else {
            guard let e = Self.load(url, maxPixel: maxPixel, animated: kind == .gif) else { return nil }
            cache.setObject(e, forKey: key, cost: e.cost)
            entry = e
        }
        guard entry.frames.count > 1, let total = entry.cumulative.last, total > 0 else { return entry.frames.first }
        let t = VETimeUtil.seconds(sourceTime).truncatingRemainder(dividingBy: total)
        let idx = entry.cumulative.firstIndex { t < $0 } ?? entry.frames.count - 1
        return entry.frames[idx]
    }

    func removeAll() { cache.removeAllObjects() }

    private static func load(_ url: URL, maxPixel: Int, animated: Bool) -> VEImageCacheEntry? {
        guard let src = CGImageSourceCreateWithURL(url as CFURL, [kCGImageSourceShouldCache: false] as CFDictionary) else { return nil }
        let count = animated ? min(CGImageSourceGetCount(src), 600) : 1
        // GIF frame sets are capped smaller so a long animation doesn't swallow the cache.
        let px = animated && count > 1 ? min(maxPixel, 720) : maxPixel
        let opts: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true,
                                     kCGImageSourceCreateThumbnailWithTransform: true,
                                     kCGImageSourceShouldCacheImmediately: true,
                                     kCGImageSourceThumbnailMaxPixelSize: px]
        var frames: [CIImage] = []
        var delays: [Double] = []
        for i in 0..<max(1, count) {
            guard let cg = CGImageSourceCreateThumbnailAtIndex(src, i, opts as CFDictionary) else { continue }
            frames.append(CIImage(cgImage: cg))
            var d = 0.1
            if let fp = CGImageSourceCopyPropertiesAtIndex(src, i, nil) as? [CFString: Any],
               let gif = fp[kCGImagePropertyGIFDictionary] as? [CFString: Any] {
                d = (gif[kCGImagePropertyGIFUnclampedDelayTime] as? NSNumber)?.doubleValue
                    ?? (gif[kCGImagePropertyGIFDelayTime] as? NSNumber)?.doubleValue ?? 0.1
            }
            delays.append(max(0.02, d))
        }
        guard !frames.isEmpty else { return nil }
        return VEImageCacheEntry(frames: frames, delays: delays)
    }
}

/// A decoded still or GIF frame set held by `VEImageCache`.
nonisolated final class VEImageCacheEntry: @unchecked Sendable {
    let frames: [CIImage]
    let cumulative: [Double]      // seconds at the end of each frame
    let cost: Int
    init(frames: [CIImage], delays: [Double]) {
        self.frames = frames
        var acc = 0.0
        cumulative = delays.map { acc += $0; return acc }
        cost = frames.reduce(0) { $0 + Int($1.extent.width * $1.extent.height * 4) }
    }
}

// MARK: - Cover / single-frame rendering

nonisolated enum VEFrameRenderer {
    /// Renders one composed frame of a built composition (project cover, export completion
    /// thumbnail) through the same compositor as playback.
    @concurrent static func image(of built: VEBuiltComposition, at time: VETime, maxPixel: CGFloat) async -> UIImage? {
        let gen = AVAssetImageGenerator(asset: built.composition)
        gen.videoComposition = built.videoComposition
        gen.appliesPreferredTrackTransform = false
        gen.requestedTimeToleranceBefore = .zero
        gen.requestedTimeToleranceAfter = .zero
        gen.maximumSize = CGSize(width: maxPixel, height: maxPixel)
        let t = min(max(0, time), max(0, VETimeUtil.us(built.duration) - 1))
        guard let cg = try? await gen.image(at: VETimeUtil.cm(t)).image else { return nil }
        return UIImage(cgImage: cg)
    }
}
