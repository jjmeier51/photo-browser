import Foundation
import CoreImage
import CoreGraphics
import CoreVideo
import Vision
import Metal
import UIKit

/// Drawing Videoza's clip effects (`VZClipFX`) — called by the compositor (`VECompositor.compose`) for every
/// frame of the preview, the export and the cover, on its render queue. Two stages:
///
/// 1. `VZFX.shape` — before the crop, on the whole oriented frame: lens correction, then the retouch (backdrop,
///    skin, hair, makeup, body and face shape), then the contort points;
/// 2. `VZFX.colour` — after the clip's filter: the Adjust sliders.
///
/// The retouch is the photo editor's own, a frame at a time: Photo Browser's `BodyPose` / `FaceDetect` find
/// the landmarks, `BodyWarp.field` makes the mesh, `MakeupRenderer` draws the makeup, `SkinRecolor` tones the
/// skin — the very files Photo Browser builds (they are referenced by this project, not copied). Those types
/// are main-actor by default there; they are called from the render queue here, which the compiler notes as
/// warnings in this file and which is sound: none of them touches shared state.
///
/// **Speed.** What costs time is looking at a frame (faces, the body, the person's outline — Vision) and the
/// mesh warp. The warp runs on the graphics chip (`VZKernels.mesh`, checked against a known picture before it
/// is trusted — `meshWorks`); the photo editor's own warp (Core Graphics, on the processor, with the frame
/// read back from the chip and sent up again) is what is left when that check fails or the person turns it
/// off, and is many times slower. A frame is drawn small once for all three lookers (`VZAnalyzer`), looks
/// are kept per frame so a paused frame redraws at once while a slider moves, and they are smoothed from
/// frame to frame so a shape doesn't shimmer. The preview works on a smaller copy (`side`); the export does
/// every frame at full size.
nonisolated enum VZFX {
    /// The least the retouch works at in the preview (the longer side, in pixels), and all it works at when
    /// bodies and faces are shaped the slow way (off the graphics chip).
    static let previewSide: CGFloat = 960
    /// …and the most while the video is playing.
    static let playingSide: CGFloat = 1440

    /// The longer side a retouched frame is worked at in the preview. **As large as it is shown** (`shown`: the
    /// longer side of what the preview is drawing, which follows the screen and the preview's zoom, up to
    /// 1920) — a retouched clip used to be worked at 960 whatever the screen, and then enlarged to fit it: on an
    /// iPhone's screen that is a soft, low-quality picture, which is how every clip with a retouch, a
    /// background or makeup on it looked. Three cases stay smaller, each for speed: playing (`playingSide`);
    /// shaping the slow way (`previewSide`); and a control being dragged with only the slow warp to draw it
    /// (600 — let go, and the frame is drawn again properly).
    static func side(rough: Bool, shown: CGFloat = 0, playing: Bool = false, shapes: Bool = false) -> CGFloat {
        let slow = shapes && !VZRetouchRender.warpsOnChip
        if rough && slow { return 600 }
        if slow { return previewSide }
        let wanted = max(previewSide, min(1920, shown))
        return playing ? min(wanted, playingSide) : wanted
    }

    /// Stage 1 (see above). `image` is the oriented frame with its origin at (0,0).
    /// `time` runs forwards as the clip plays (it is what the looks of consecutive frames are leaned on);
    /// `shotTime` is the frame's time in the video as shot, which differs for a clip playing backwards.
    /// `shown`: the longer side the preview is drawing at (0: not known), and `playing`: whether it is playing
    /// — what the preview's working size is decided by (`side`).
    static func shape(_ fx: VZClipFX, image: CIImage, key: String, time: VETime, shotTime: VETime? = nil, fast: Bool, hdr: Bool,
                      rough: Bool = false, shown: CGFloat = 0, playing: Bool = false) -> CIImage {
        var img = image
        // Things painted out go first, on the frame as it was shot: their places are fractions of that frame
        // (and of the frames a followed region was tracked through).
        if !fx.erase.isEmpty { img = VZEraseRender.apply(fx.erase, to: img, time: shotTime ?? time) }
        if !fx.lens.isOff { img = VZLensRender.apply(fx.lens, to: img) }
        if fx.needsAnalysis {
            // What is found in a frame is found in the frame as the lens correction left it, so the looks kept
            // for a clip are kept per correction: changing it must not leave faces where they used to be.
            let looked = fx.lens.isOff ? key : "\(key)|\(fx.lens.amount)|\(fx.lens.zoom)"
            img = VZRetouchRender.apply(fx, to: img, key: looked, time: time, frame: shotTime ?? time, fast: fast, hdr: hdr, rough: rough,
                                        shown: shown, playing: playing)
        }
        if !fx.warps.isEmpty { img = VZWarpRender.apply(fx.warps, to: img) }
        // The camera's angle last: it turns the finished picture, retouch and all.
        if !fx.camera.isOff { img = VZCameraRender.apply(fx.camera, to: img) }
        return img
    }

    /// Stage 2 (see above).
    static func colour(_ fx: VZClipFX, image: CIImage) -> CIImage {
        fx.adjust.isIdentity ? image : VZAdjustRender.apply(fx.adjust, to: image)
    }
}

// MARK: - Adjust

/// The Adjust sliders — the photo editor's arithmetic (`EditPipeline.toneColor` / `detail` / `effects`), so a
/// value means on a video what it means on a photo.
nonisolated enum VZAdjustRender {
    static func apply(_ a: VZAdjust, to image: CIImage) -> CIImage {
        let e = image.extent
        guard !e.isInfinite, !e.isNull, e.width >= 2, e.height >= 2 else { return image }
        var img = image
        if a.denoise > 0 {
            img = img.applyingFilter("CINoiseReduction", parameters: ["inputNoiseLevel": 0.01 + a.denoise * 0.05,
                                                                       "inputSharpness": 0.4])
        }
        if a.exposure != 0 {
            img = img.applyingFilter("CIExposureAdjust", parameters: [kCIInputEVKey: a.exposure * 1.5])
        }
        if a.contrast != 0 || a.saturation != 0 || a.brightness != 0 {
            img = img.applyingFilter("CIColorControls", parameters: [
                kCIInputContrastKey: 1 + a.contrast * 0.5,
                kCIInputSaturationKey: 1 + a.saturation,
                kCIInputBrightnessKey: a.brightness * 0.35,
            ])
        }
        if a.highlights != 0 || a.shadows != 0 {
            let s = a.shadows * 0.18, h = a.highlights * 0.18
            func y(_ v: Double) -> CGFloat { CGFloat(min(1, max(0, v))) }
            img = img.applyingFilter("CIToneCurve", parameters: [
                "inputPoint0": CIVector(x: 0, y: y(max(0, s * 0.5))),
                "inputPoint1": CIVector(x: 0.25, y: y(0.25 + s)),
                "inputPoint2": CIVector(x: 0.5, y: y(0.5 + (s + h) * 0.25)),
                "inputPoint3": CIVector(x: 0.75, y: y(0.75 + h)),
                "inputPoint4": CIVector(x: 1, y: 1),
            ])
        }
        if a.vibrance != 0 {
            img = img.applyingFilter("CIVibrance", parameters: ["inputAmount": a.vibrance])
        }
        if a.temperature != 0 || a.tint != 0 {
            img = img.applyingFilter("CITemperatureAndTint", parameters: [
                "inputNeutral": CIVector(x: 6500, y: 0),
                "inputTargetNeutral": CIVector(x: 6500 - a.temperature * 2500, y: -a.tint * 80),
            ])
        }
        if a.hue != 0 {
            img = img.applyingFilter("CIHueAdjust", parameters: [kCIInputAngleKey: a.hue * Double.pi])
        }
        if a.sharpen > 0 {
            img = img.applyingFilter("CISharpenLuminance", parameters: [kCIInputSharpnessKey: a.sharpen * 1.5])
        }
        if a.fade > 0 {
            let f = CGFloat(a.fade)
            img = img.applyingFilter("CIToneCurve", parameters: [
                "inputPoint0": CIVector(x: 0, y: f * 0.2),
                "inputPoint1": CIVector(x: 0.25, y: 0.25 + f * 0.12),
                "inputPoint2": CIVector(x: 0.5, y: 0.5),
                "inputPoint3": CIVector(x: 0.75, y: 0.75 - f * 0.05),
                "inputPoint4": CIVector(x: 1, y: 1 - f * 0.06),
            ])
        }
        if a.vignette > 0 {
            img = img.applyingFilter("CIVignetteEffect", parameters: [
                kCIInputCenterKey: CIVector(x: e.midX, y: e.midY),
                kCIInputRadiusKey: max(e.width, e.height) * 0.65,
                kCIInputIntensityKey: a.vignette,
                "inputFalloff": 0.5,
            ])
        }
        return img.cropped(to: e)
    }

    /// "Enhance": a mild, fixed lift — a little contrast, vibrance, sharpening and noise reduction. (Not a
    /// reading of the picture: the same on every clip, and every slider stays the person's to move.)
    static var enhanced: VZAdjust {
        var a = VZAdjust()
        a.contrast = 0.12; a.vibrance = 0.25; a.sharpen = 0.35; a.shadows = 0.15; a.highlights = -0.1; a.denoise = 0.2
        return a
    }
}

// MARK: - Kernels

/// The two Metal kernels in `VZKernels.metal`, loaded once from the app's Metal library; nil when the library
/// or a kernel isn't there (then the built-in fallbacks are used).
nonisolated enum VZKernels {
    private static let library: Data? = {
        guard let url = Bundle.main.url(forResource: "default", withExtension: "metallib") else { return nil }
        return try? Data(contentsOf: url)
    }()

    nonisolated(unsafe) static let lens: CIWarpKernel? = {
        guard let library else { return nil }
        return try? CIWarpKernel(functionName: "vzLens", fromMetalLibraryData: library)
    }()

    nonisolated(unsafe) static let mesh: CIKernel? = {
        guard let library else { return nil }
        return try? CIKernel(functionName: "vzMesh", fromMetalLibraryData: library)
    }()

    /// Whether the mesh kernel is there **and does what it should**. It has never been run on a device, so
    /// before any frame is trusted to it, it is given a small picture with a known mesh and the answer is
    /// read back: the part that should have moved right and down must have. A kernel that didn't build, or
    /// moves things the wrong way, fails here and the photo editor's own warp is used instead.
    /// `rowsFromBottom` is found by the same trial: which way up the mesh's picture has to be handed over.
    static let meshCheck: (works: Bool, rowsFromBottom: Bool) = {
        guard mesh != nil else { return (false, false) }
        for flipped in [false, true] where trial(rowsFromBottom: flipped) { return (true, flipped) }
        return (false, false)
    }()
    static var meshWorks: Bool { meshCheck.works }

    /// A 32 × 32 picture: red on its right half, green in its top eighth. A 5 × 5 mesh moves the row a quarter
    /// of the way down from the top a quarter of the picture right and a quarter down, and nothing else. At
    /// (20, 24) — on that row — the picture was red, not green; after the warp it is what was at (12, 32):
    /// not red, green. Anything else (no move, a move the other way, the mesh upside down) reads otherwise.
    private static func trial(rowsFromBottom: Bool) -> Bool {
        let n = 32
        var pixels = [Float](repeating: 0, count: n * n * 4)
        for row in 0..<n {                                   // row 0 is the top
            for x in 0..<n {
                let i = (row * n + x) * 4
                pixels[i] = x >= 16 ? 1 : 0
                pixels[i + 1] = row < 4 ? 1 : 0
                pixels[i + 3] = 1
            }
        }
        let picture = CIImage(bitmapData: pixels.withUnsafeBufferPointer { Data(buffer: $0) }, bytesPerRow: n * 16,
                              size: CGSize(width: n, height: n), format: .RGBAf, colorSpace: nil)
        var field = ReshapeField(cols: 5, rows: 5)
        for i in 1...3 { field.dx[1 * 5 + i] = 0.25; field.dy[1 * 5 + i] = 0.25 }
        guard let out = VZRetouchRender.meshOnChip(picture, field: field, mask: nil, rowsFromBottom: rowsFromBottom) else { return false }
        var back = [Float](repeating: 0, count: n * n * 4)
        let context = CIContext(options: [.workingColorSpace: NSNull(), .cacheIntermediates: false])
        back.withUnsafeMutableBytes { raw in
            context.render(out, toBitmap: raw.baseAddress!, rowBytes: n * 16, bounds: CGRect(x: 0, y: 0, width: n, height: n),
                           format: .RGBAf, colorSpace: nil)
        }
        // (20, 24) counted from the bottom is row 7 from the top; the three pixels round it must agree.
        var red: Float = 0, green: Float = 0
        for row in 6...8 { for x in 19...21 { red += back[(row * n + x) * 4]; green += back[(row * n + x) * 4 + 1] } }
        return red / 9 < 0.25 && green / 9 > 0.75
    }
}

// MARK: - Lens

/// De-fisheye. The straightened picture keeps the centre's size and loses some of the edges (which a fisheye
/// squeezes in), so nothing empty shows unless the person zooms out.
nonisolated enum VZLensRender {
    static func apply(_ lens: VZLens, to image: CIImage) -> CIImage {
        let e = image.extent
        guard lens.amount > 0, !e.isInfinite, e.width >= 8, e.height >= 8 else { return image }
        let center = CIVector(x: e.midX, y: e.midY)
        let halfDiag = Double(hypot(e.width, e.height)) / 2
        let t = lens.amount * 1.7                       // 1 / focal length, in half diagonals
        let scale = 1 / (1 + max(-0.5, min(1, lens.zoom)) * 0.6)
        let clamped = image.clampedToExtent()
        if let kernel = VZKernels.lens,
           let out = kernel.apply(extent: e, roiCallback: { _, _ in e }, image: lens.zoom < 0 ? image : clamped,
                                  arguments: [center, halfDiag, t, scale]) {
            return out.cropped(to: e)
        }
        // Without the kernel: a pinch over the whole frame — the same direction (the middle drawn in, the edges
        // out), not the same curve — then the zoom that hides the frame's own edges.
        let pinched = clamped.applyingFilter("CIBumpDistortion", parameters: [
            kCIInputCenterKey: center, kCIInputRadiusKey: halfDiag * 1.15, kCIInputScaleKey: -0.55 * lens.amount,
        ])
        let grow = CGFloat(1 + 0.35 * lens.amount) / CGFloat(scale)
        var m = CGAffineTransform(translationX: e.midX, y: e.midY).scaledBy(x: grow, y: grow)
        m = m.translatedBy(x: -e.midX, y: -e.midY)
        return pinched.transformed(by: m).cropped(to: e)
    }
}

// MARK: - Contort

/// Bulge, pinch and twirl points — Core Image's own distortions, one after another.
nonisolated enum VZWarpRender {
    static func apply(_ points: [VZWarpPoint], to image: CIImage) -> CIImage {
        let e = image.extent
        guard !e.isInfinite, e.width >= 8, e.height >= 8 else { return image }
        var img = image.clampedToExtent()
        let side = Double(min(e.width, e.height))
        for p in points where p.strength > 0 && p.radius > 0 {
            let center = CIVector(x: e.minX + CGFloat(p.x) * e.width, y: e.minY + CGFloat(1 - p.y) * e.height)
            let radius = max(4, p.radius * side)
            switch p.kind {
            case "pinch":
                img = img.applyingFilter("CIBumpDistortion", parameters: [
                    kCIInputCenterKey: center, kCIInputRadiusKey: radius, kCIInputScaleKey: -0.9 * p.strength])
            case "twirl":
                img = img.applyingFilter("CITwirlDistortion", parameters: [
                    kCIInputCenterKey: center, kCIInputRadiusKey: radius, kCIInputAngleKey: p.strength * Double.pi])
            case "twirlBack":
                img = img.applyingFilter("CITwirlDistortion", parameters: [
                    kCIInputCenterKey: center, kCIInputRadiusKey: radius, kCIInputAngleKey: -p.strength * Double.pi])
            default:
                img = img.applyingFilter("CIBumpDistortion", parameters: [
                    kCIInputCenterKey: center, kCIInputRadiusKey: radius, kCIInputScaleKey: 0.9 * p.strength])
            }
        }
        return img.cropped(to: e)
    }
}

// MARK: - Looking at a frame

/// What was found in one frame.
nonisolated struct VZLook: @unchecked Sendable {
    var body: BodyLandmarks?
    var face: FaceLandmarks?
    /// White where a person is (any size; stretched over the frame when used).
    var person: CIImage?
    /// Whether a face / a body was looked for in this frame (so "not found" can be told from "not asked").
    var askedFace = false
    var askedBody = false
    /// The source time at which the face / the body here was really found. When a frame's own search finds
    /// nothing, the last one found is kept for a moment (`VZAnalyzer.hold`) — these say how old it is.
    var faceSeen: VETime?
    var bodySeen: VETime?
    /// Joint by joint, for how many frames running it has been carried over from earlier frames (`VZBodyFinder`).
    var bodyCarried: [Int] = []
}

/// Finds the face, the body and the person's outline in frames, on the device (Vision), and remembers them.
nonisolated final class VZAnalyzer: @unchecked Sendable {
    static let shared = VZAnalyzer()

    private let lock = NSLock()
    private var kept: [String: VZLook] = [:]
    private var order: [String] = []
    /// The last look per clip, for smoothing: (source time, look).
    private var last: [String: (VETime, VZLook)] = [:]

    /// Draws the small copy the lookers are given (see `drawn`).
    private static let context: CIContext = {
        let options: [CIContextOption: Any] = [.cacheIntermediates: false, .name: "Videoza.look"]
        if let device = MTLCreateSystemDefaultDevice() { return CIContext(mtlDevice: device, options: options) }
        return CIContext(options: options)
    }()
    /// The person-outline request is kept from frame to frame while they follow one another: it is the kind
    /// that steadies itself over a run of frames, and making one anew for every frame costs time. A jump
    /// (a scrub, another clip) starts a fresh one so nothing of the old place is carried over.
    /// How long a face or body that is no longer found is still used (source time, microseconds).
    static let hold: VETime = 450_000
    /// …and a face for less: makeup is painted where the face was, and must not linger after it has gone.
    static let faceHold: VETime = 220_000
    private let visionLock = NSLock()
    private var personRequest: VNGeneratePersonSegmentationRequest?
    private var personAt: (key: String, time: VETime)?

    func forget() {
        lock.lock(); kept.removeAll(); order.removeAll(); last.removeAll(); lock.unlock()
        visionLock.lock(); personRequest = nil; personAt = nil; visionLock.unlock()
    }

    /// What was last found for a clip (`key` as the compositor gives it — the clip's id), for the panels'
    /// "no face in this frame" line. nil: nothing has been looked at yet.
    func latest(for clip: String) -> VZLook? {
        lock.lock(); defer { lock.unlock() }
        // (A clip playing backwards keeps its looks under its id and "<".)
        return last.first { $0.key == clip || $0.key.hasPrefix(clip + "|") || $0.key.hasPrefix(clip + "<") }?.value.1
    }

    /// The frame drawn once, small, into a buffer of its own. The three lookers used to be handed the frame's
    /// whole recipe — decode, turn, lens correction, shrink — and each drew it again for itself.
    static func drawn(_ image: CIImage) -> CVPixelBuffer? {
        let e = image.extent
        let w = Int(e.width.rounded(.down)), h = Int(e.height.rounded(.down))
        guard w >= 16, h >= 16 else { return nil }
        var made: CVPixelBuffer?
        let attributes: [CFString: Any] = [kCVPixelBufferIOSurfacePropertiesKey: [:] as CFDictionary,
                                           kCVPixelBufferMetalCompatibilityKey: true]
        guard CVPixelBufferCreate(nil, w, h, kCVPixelFormatType_32BGRA, attributes as CFDictionary, &made) == kCVReturnSuccess,
              let buffer = made else { return nil }
        let moved = image.transformed(by: CGAffineTransform(translationX: -e.minX, y: -e.minY))
        context.render(moved, to: buffer, bounds: CGRect(x: 0, y: 0, width: w, height: h),
                       colorSpace: CGColorSpace(name: CGColorSpace.sRGB))
        return buffer
    }

    /// `image`: the frame (any size, origin at 0,0). `key`: the clip. `time`: the frame's time in its source.
    /// `fine`: the person's outline at Vision's best (`fineOutline`; several times slower — exports only).
    /// `time` runs forwards as the clip plays — it is what consecutive frames are told by, for the steadying.
    /// `frame` is the frame's own time in the video, which is what a look is *remembered* under: for a clip
    /// playing backwards the two differ, and after a trim or a split the same `time` is another frame.
    func look(at image: CIImage, key: String, time: VETime, frame: VETime? = nil, face: Bool, body: Bool, person: Bool,
              fine: Bool = false) -> VZLook {
        let bucket = (frame ?? time) / 20_000           // 1/50 s: one entry per frame at any usual rate
        let id = "\(key)|\(bucket)|\(face ? 1 : 0)\(body ? 1 : 0)\(person ? 1 : 0)\(fine ? 1 : 0)"
        lock.lock()
        if let hit = kept[id] { lock.unlock(); return hit }
        let before = last[key]
        lock.unlock()

        // Vision scales its input anyway; a small copy keeps the hand-over cheap.
        let e = image.extent
        // (The outline is drawn at up to 960 × 540 by the usual looker and far larger by the fine one, so it is
        // given more to look at than the face and body lookers need.)
        let k = min(1, (person ? (fine ? 1600 : 960) : 720) / max(e.width, e.height, 1))
        let shrunk = k < 1 ? image.transformed(by: CGAffineTransform(scaleX: k, y: k)) : image
        let buffer = Self.drawn(shrunk)
        let small = buffer.map { CIImage(cvPixelBuffer: $0) } ?? shrunk
        var found = VZLook()
        found.askedFace = face; found.askedBody = body
        if body {
            // Videoza's own finder: the right person, looked at again close up, with joints it lost carried over.
            let near = before.flatMap { time > $0.0 && time - $0.0 < Self.hold ? $0.1 : nil }
            if let got = VZBodyFinder.find(in: small, whole: image, before: near?.body, carried: near?.bodyCarried ?? []) {
                found.body = got.marks
                found.bodyCarried = got.carried
            }
        }
        if face { found.face = FaceDetect.detect(in: small) }
        if person { found.person = personMask(small, buffer: buffer, key: key, time: time, fine: fine) }

        if found.body != nil { found.bodySeen = time }
        if found.face != nil { found.faceSeen = time }
        // Frames that follow one another: lean on the one before, so landmarks don't jump about.
        if let (t0, prev) = before, time > t0, time - t0 < 250_000 {
            let freshBody = found.body
            // A frame in which the face or the body is missed — a turn of the head, a blur, an arm across —
            // keeps the last one found, for up to `hold`. Without this the shaping snapped off for that one
            // frame and back on the next: the flicker that made a retouch look worst.
            if body, found.body == nil, let seen = prev.bodySeen, time - seen <= Self.hold {
                found.body = prev.body; found.bodySeen = seen; found.bodyCarried = prev.bodyCarried
            } else {
                // Steadied joint by joint: one that has barely moved leans on where it was (which is what
                // stops a still body from trembling), one that has really moved is followed at once (so a
                // fast arm or leg isn't left behind, as an even blend left it).
                found.body = VZBodyFinder.steadied(freshBody, on: prev.body)
            }
            if face, found.face == nil, let seen = prev.faceSeen, time - seen <= Self.faceHold {
                found.face = prev.face; found.faceSeen = seen
            } else {
                found.face = Self.mix(prev.face, found.face, 0.55)
            }
        }
        lock.lock()
        kept[id] = found
        order.append(id)
        // (Each holds a person mask — a large one at the fine size, and an export goes forwards only.)
        while order.count > (fine ? 6 : 60) { kept[order.removeFirst()] = nil }
        last[key] = (time, found)
        if last.count > 16 { last = [key: (time, found)] }
        lock.unlock()
        return found
    }

    private func personMask(_ image: CIImage, buffer: CVPixelBuffer?, key: String, time: VETime, fine: Bool) -> CIImage? {
        visionLock.lock(); defer { visionLock.unlock() }
        let follows = personAt.map { $0.key == key && time > $0.time && time - $0.time < 250_000 } ?? false
        let request: VNGeneratePersonSegmentationRequest
        if follows, let kept = personRequest, (kept.qualityLevel == .accurate) == fine {
            request = kept
        } else {
            request = VNGeneratePersonSegmentationRequest()
            request.qualityLevel = fine ? .accurate : .balanced
            request.outputPixelFormat = kCVPixelFormatType_OneComponent8
            personRequest = request
        }
        personAt = (key, time)
        let handler = buffer.map { VNImageRequestHandler(cvPixelBuffer: $0, options: [:]) }
            ?? VNImageRequestHandler(ciImage: image, options: [:])
        guard (try? handler.perform([request])) != nil, let mask = request.results?.first?.pixelBuffer else {
            personRequest = nil
            return nil
        }
        // **Made grey.** The outline comes as a one-channel picture, which Core Image reads as *red only*
        // (green and blue nothing). The things it is then used by — "blend with mask", multiplying with
        // other masks, the warp — are written for a grey one; given red alone, a mask can count for a
        // fraction of what it says or for nothing, and people are then left in with their background:
        // blurred with it, filtered with it. (Apple's own example uses the red-mask blend for this reason.)
        // The largest of the three channels is the outline whichever way it was read.
        return CIImage(cvPixelBuffer: mask).applyingFilter("CIMaximumComponent")
    }

    // MARK: Smoothing

    private static func mix(_ a: CGPoint?, _ b: CGPoint?, _ t: Double) -> CGPoint? {
        guard let b else { return nil }
        guard let a else { return b }
        return CGPoint(x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t)
    }
    private static func mix(_ a: Double, _ b: Double, _ t: Double) -> Double { a + (b - a) * t }
    private static func mix(_ a: Double?, _ b: Double?, _ t: Double) -> Double? {
        guard let b else { return nil }
        guard let a else { return b }
        return a + (b - a) * t
    }
    private static func mix(_ a: [CGPoint], _ b: [CGPoint], _ t: Double) -> [CGPoint] {
        guard a.count == b.count else { return b }
        return zip(a, b).map { CGPoint(x: $0.x + ($1.x - $0.x) * t, y: $0.y + ($1.y - $0.y) * t) }
    }

    private static func mix(_ a: BodyLandmarks?, _ b: BodyLandmarks?, _ t: Double) -> BodyLandmarks? {
        guard var out = b else { return nil }
        guard let a else { return out }
        out.nose = mix(a.nose, out.nose, t)
        out.shoulderL = mix(a.shoulderL, out.shoulderL, t); out.shoulderR = mix(a.shoulderR, out.shoulderR, t)
        out.elbowL = mix(a.elbowL, out.elbowL, t); out.elbowR = mix(a.elbowR, out.elbowR, t)
        out.wristL = mix(a.wristL, out.wristL, t); out.wristR = mix(a.wristR, out.wristR, t)
        out.hipL = mix(a.hipL, out.hipL, t); out.hipR = mix(a.hipR, out.hipR, t)
        out.kneeL = mix(a.kneeL, out.kneeL, t); out.kneeR = mix(a.kneeR, out.kneeR, t)
        out.ankleL = mix(a.ankleL, out.ankleL, t); out.ankleR = mix(a.ankleR, out.ankleR, t)
        return out
    }

    private static func mix(_ a: FaceLandmarks?, _ b: FaceLandmarks?, _ t: Double) -> FaceLandmarks? {
        guard var out = b else { return nil }
        guard let a else { return out }
        // Another face altogether (the camera cut, or someone else came nearer): no leaning on the old one.
        if let ca = a.center, let cb = out.center, hypot(ca.x - cb.x, ca.y - cb.y) > 0.12 { return out }
        out.leftEye = mix(a.leftEye, out.leftEye, t); out.rightEye = mix(a.rightEye, out.rightEye, t)
        out.eyeRadius = mix(a.eyeRadius, out.eyeRadius, t)
        out.nose = mix(a.nose, out.nose, t); out.noseRadius = mix(a.noseRadius, out.noseRadius, t)
        out.mouth = mix(a.mouth, out.mouth, t)
        out.mouthLeft = mix(a.mouthLeft, out.mouthLeft, t); out.mouthRight = mix(a.mouthRight, out.mouthRight, t)
        out.mouthRadius = mix(a.mouthRadius, out.mouthRadius, t)
        out.chin = mix(a.chin, out.chin, t)
        out.faceLeft = mix(a.faceLeft, out.faceLeft, t); out.faceRight = mix(a.faceRight, out.faceRight, t)
        out.browY = mix(a.browY, out.browY, t); out.faceTop = mix(a.faceTop, out.faceTop, t)
        out.center = mix(a.center, out.center, t)
        out.width = mix(a.width, out.width, t); out.height = mix(a.height, out.height, t)
        out.outerLips = mix(a.outerLips, out.outerLips, t); out.innerLips = mix(a.innerLips, out.innerLips, t)
        out.leftEyePoly = mix(a.leftEyePoly, out.leftEyePoly, t); out.rightEyePoly = mix(a.rightEyePoly, out.rightEyePoly, t)
        out.leftBrowPoly = mix(a.leftBrowPoly, out.leftBrowPoly, t); out.rightBrowPoly = mix(a.rightBrowPoly, out.rightBrowPoly, t)
        out.contour = mix(a.contour, out.contour, t)
        out.cheekL = mix(a.cheekL, out.cheekL, t); out.cheekR = mix(a.cheekR, out.cheekR, t)
        return out
    }
}

// MARK: - Retouch

nonisolated enum VZRetouchRender {
    /// Whether the mesh warp may run on the graphics chip (`VZKernels.mesh`) rather than through the photo
    /// editor's own Core Graphics warp. On unless the person turns it off in Settings — and even then only
    /// used once the kernel has passed its trial (`VZKernels.meshWorks`).
    nonisolated(unsafe) static var fastWarp = (UserDefaults.standard.object(forKey: "videoza.fastWarp") as? Bool) ?? true
    /// Settings ▸ Retouch ▸ Finer outline of people in exports: Vision's most careful outline (hair, fingers,
    /// the gap between an arm and the body) in place of its usual one. Several times slower a frame, so it is
    /// for exports only — the preview keeps the usual one — and off unless asked for.
    nonisolated(unsafe) static var fineOutline = UserDefaults.standard.bool(forKey: "videoza.fineOutline")
    static var warpsOnChip: Bool { fastWarp && VZKernels.meshWorks }

    static func apply(_ fx: VZClipFX, to image: CIImage, key: String, time: VETime, frame: VETime? = nil, fast: Bool, hdr: Bool,
                      rough: Bool = false, shown: CGFloat = 0, playing: Bool = false) -> CIImage {
        let full = image.extent
        guard !full.isInfinite, !full.isNull, full.width >= 16, full.height >= 16 else { return image }

        // The preview works on a smaller copy; everything below is in that copy's pixels.
        let side = VZFX.side(rough: rough, shown: shown, playing: playing, shapes: !fx.shape.isZero)
        let k = fast ? min(1, side / max(full.width, full.height)) : 1
        var img = k < 1 ? image.transformed(by: CGAffineTransform(scaleX: k, y: k), highQualityDownsample: true) : image
        img = img.transformed(by: CGAffineTransform(translationX: -img.extent.minX, y: -img.extent.minY))
        let e = CGRect(x: 0, y: 0, width: img.extent.width.rounded(.down), height: img.extent.height.rounded(.down))
        img = img.cropped(to: e)

        let look = VZAnalyzer.shared.look(at: img, key: key, time: time, frame: frame,
                                          face: fx.needsFace, body: fx.needsBody, person: fx.needsPerson || !fx.shape.isZero,
                                          fine: !fast && fineOutline && !fx.backdrop.isOff)
        let person = look.person.map { stretch($0, over: e) }

        if !fx.backdrop.isOff, let raw = look.person { img = backdrop(fx.backdrop, image: img, person: edged(raw, over: e)) }
        if !fx.skin.isZero { img = skin(fx.skin, image: img, look: look, person: person) }
        if !fx.makeup.isZero, let face = look.face {
            // Foundation goes under the colour; contour, highlighter, gloss and the eyes over it.
            if !fx.makeup.extraIsZero {
                var under = VZMakeup(); under.foundation = fx.makeup.foundation; under.strength = fx.makeup.strength
                img = VZMakeupExtra.apply(under, to: img, face: face, skin: skinMask(img, person: person),
                                          polygons: { polygons($0, over: e, feather: $1) })
            }
            if !fx.makeup.classicIsZero {
                img = MakeupRenderer.apply(img, makeup: recipe(fx.makeup), face: face).cropped(to: e)
            }
            if !fx.makeup.extraIsZero {
                var over = fx.makeup; over.foundation = 0
                img = VZMakeupExtra.apply(over, to: img, face: face, skin: skinMask(img, person: person),
                                          polygons: { polygons($0, over: e, feather: $1) })
            }
        }
        if !fx.shape.isZero, look.body != nil || look.face != nil {
            img = reshape(fx.shape, image: img, look: look, person: person, fast: fast, hdr: hdr)
        }

        guard k < 1 else { return img.cropped(to: full) }
        let back = img.transformed(by: CGAffineTransform(scaleX: full.width / e.width, y: full.height / e.height))
        return back.cropped(to: full)
    }

    // MARK: Parts

    private static func backdrop(_ b: VZBackdrop, image: CIImage, person: CIImage) -> CIImage {
        let e = image.extent
        let behind: CIImage
        if b.kind == "color" {
            behind = CIImage(color: CIColor(red: b.color.r, green: b.color.g, blue: b.color.b)).cropped(to: e)
        } else if b.kind == "filter" {
            // A look on the background only: the whole frame is given it, and the people are laid back over
            // it as shot. (The clip's own Filter and Adjust come later and still cover everything.)
            let look = VEFilter(id: b.filter, intensity: max(0, min(1, b.filterAmount)))
            behind = (look.isActive ? VEFilterCatalog.apply(look, to: image) : image).cropped(to: e)
        } else {
            let radius = b.blurSigma(side: Double(max(e.width, e.height)))
            if radius < 0.05 {
                behind = image
            } else {
                // The background blurred **without the people in it**. Blurring the whole frame and laying
                // the people back over it smears their colours outward — a ghost of each person round their
                // edge, plainer the stronger the blur. So the people are cut out first (made clear), what is
                // left is blurred, and each pixel is then made solid again: Core Image blurs colour and
                // coverage together, and the colour matrix divides the one by the other as it sets coverage
                // to 1 — which is the blur of the background alone. Under that, the plain blur, for the
                // places so deep inside a person that no background reaches them (they are covered anyway).
                let plain = image.clampedToExtent().applyingGaussianBlur(sigma: radius).cropped(to: e)
                let clear = CIImage(color: CIColor(red: 0, green: 0, blue: 0, alpha: 0)).cropped(to: e)
                let alone = clear.applyingFilter("CIBlendWithMask", parameters: [
                    kCIInputBackgroundImageKey: image, kCIInputMaskImageKey: person,
                ]).cropped(to: e)
                let soft = alone.clampedToExtent().applyingGaussianBlur(sigma: radius)
                let solid = soft
                    .applyingFilter("CIColorMatrix", parameters: [
                        "inputAVector": CIVector(x: 0, y: 0, z: 0, w: 0), "inputBiasVector": CIVector(x: 0, y: 0, z: 0, w: 1),
                    ]).cropped(to: e)
                // (Only where enough background reached the pixel for the division to mean something.)
                let reached = soft
                    .applyingFilter("CIColorMatrix", parameters: [
                        "inputRVector": CIVector(x: 0, y: 0, z: 0, w: 12), "inputGVector": CIVector(x: 0, y: 0, z: 0, w: 12),
                        "inputBVector": CIVector(x: 0, y: 0, z: 0, w: 12), "inputAVector": CIVector(x: 0, y: 0, z: 0, w: 0),
                        "inputBiasVector": CIVector(x: 0, y: 0, z: 0, w: 1),
                    ])
                    .applyingFilter("CIColorClamp", parameters: [
                        "inputMinComponents": CIVector(x: 0, y: 0, z: 0, w: 1), "inputMaxComponents": CIVector(x: 1, y: 1, z: 1, w: 1),
                    ]).cropped(to: e)
                behind = solid.applyingFilter("CIBlendWithMask", parameters: [
                    kCIInputBackgroundImageKey: plain, kCIInputMaskImageKey: reached,
                ]).cropped(to: e)
            }
        }
        return image.applyingFilter("CIBlendWithMask", parameters: [
            kCIInputBackgroundImageKey: behind, kCIInputMaskImageKey: person,
        ]).cropped(to: e)
    }

    private static func skin(_ s: VZSkin, image: CIImage, look: VZLook, person: CIImage?) -> CIImage {
        let e = image.extent
        var img = image
        if s.tone != 0, let person {
            img = SkinRecolor.apply(img, amount: s.tone, subjectMask: person).cropped(to: e)
        }
        if s.smooth > 0, var mask = SkinRecolor.skinMaskImage(for: img) {
            if let person { mask = both(mask, person, e) }
            // Eyes, brows and lips keep their edges: they are cut out of the skin being smoothed.
            if let face = look.face {
                let keep = polygons([face.leftEyePoly, face.rightEyePoly, face.leftBrowPoly, face.rightBrowPoly, face.outerLips],
                                    over: e, feather: Double(e.width) * 0.004)
                if let keep { mask = both(mask, keep.applyingFilter("CIColorInvert"), e) }
            }
            let soft = img.clampedToExtent()
                .applyingGaussianBlur(sigma: max(1.5, Double(e.width) * 0.007 * (0.4 + s.smooth))).cropped(to: e)
            img = soft.applyingFilter("CIBlendWithMask", parameters: [
                kCIInputBackgroundImageKey: img, kCIInputMaskImageKey: scaled(mask, by: 0.8 * s.smooth),
            ]).cropped(to: e)
        }
        if s.teeth > 0, let face = look.face,
           let mouth = polygons([face.innerLips], over: e, feather: Double(e.width) * 0.002) {
            let white = img.applyingFilter("CIColorControls", parameters: [
                kCIInputSaturationKey: 1 - 0.75 * s.teeth, kCIInputBrightnessKey: 0.07 * s.teeth, kCIInputContrastKey: 1,
            ])
            img = white.applyingFilter("CIBlendWithMask", parameters: [
                kCIInputBackgroundImageKey: img, kCIInputMaskImageKey: mouth,
            ]).cropped(to: e)
        }
        if s.underEye > 0, let face = look.face {
            // The hollow under each eye lightened and warmed a little — a soft shape just below the eye, on skin only.
            var under: CIImage?
            for eye in [face.leftEye, face.rightEye] {
                guard let eye else { continue }
                let cx = e.minX + eye.x * e.width, cy = e.minY + (1 - eye.y) * e.height
                let fw = CGFloat(face.width) * e.width, fh = CGFloat(face.height) * e.height
                let patch = VZMakeupExtra.soft(cx, cy - fh * 0.085, fw * 0.24, fh * 0.1, edge: 0.8, extent: e)
                under = under.map { patch.applyingFilter("CIMaximumCompositing", parameters: [kCIInputBackgroundImageKey: $0]) } ?? patch
            }
            if var under {
                if let skin = skinMask(img, person: person) { under = both(under, skin, e) }
                let lifted = img.applyingFilter("CIExposureAdjust", parameters: [kCIInputEVKey: 0.35 * s.underEye])
                    .applyingFilter("CITemperatureAndTint", parameters: ["inputNeutral": CIVector(x: 6500, y: 0),
                                                                           "inputTargetNeutral": CIVector(x: 6500 - 300 * s.underEye, y: 0)])
                img = lifted.applyingFilter("CIBlendWithMask", parameters: [
                    kCIInputBackgroundImageKey: img, kCIInputMaskImageKey: under.cropped(to: e),
                ]).cropped(to: e)
            }
        }
        if s.touchesHair, let face = look.face, let person, let mask = hairMask(face: face, person: person, image: img) {
            if s.hair > 0 { img = recolour(img, mask: mask, to: s.hairColor, amount: s.hair) }
            if s.streak > 0, let c = face.center {
                // Highlights: the second colour, coming in from about the chin's height downward — the ends of the hair.
                let cy = e.minY + (1 - c.y) * e.height, fh = CGFloat(face.height) * e.height
                let lower = CIFilter(name: "CILinearGradient", parameters: [
                    "inputPoint0": CIVector(x: 0, y: cy + fh * 0.15), "inputPoint1": CIVector(x: 0, y: cy - fh * 0.85),
                    "inputColor0": CIColor.black, "inputColor1": CIColor.white,
                ])?.outputImage?.cropped(to: e)
                if let lower { img = recolour(img, mask: both(mask, lower, e), to: s.streakColor, amount: s.streak) }
            }
            if s.shine > 0 {
                // Shine: the hair's own lighter strands lifted (its shadows left), so it reads as gloss, not as grey.
                let glossy = img.applyingFilter("CIColorControls", parameters: [kCIInputContrastKey: 1 + 0.35 * s.shine, kCIInputSaturationKey: 1 + 0.1 * s.shine,
                                                                    kCIInputBrightnessKey: 0.03 * s.shine])
                img = glossy.applyingFilter("CIBlendWithMask", parameters: [
                    kCIInputBackgroundImageKey: img, kCIInputMaskImageKey: scaled(mask, by: s.shine),
                ]).cropped(to: e)
            }
        }
        return img
    }

    /// The skin, as a mask, inside the person's outline (nil when the skin can't be told).
    private static func skinMask(_ image: CIImage, person: CIImage?) -> CIImage? {
        guard var mask = SkinRecolor.skinMaskImage(for: image) else { return nil }
        if let person { mask = both(mask, person, image.extent) }
        return mask
    }

    /// Where the hair is, as nearly as it can be told without a hair matte (iOS gives one only for a photo as
    /// it is taken). Two things are put together:
    /// - **where hair can be**: inside the person's outline, round and below the head — well below, for long
    ///   hair — and not skin, and not the face's own middle;
    /// - **what this person's hair looks like**: its colour is read from the band just above the forehead
    ///   (always hair, unless the head is shaved or covered), and only what is near that colour is kept. So a
    ///   collar, a shoulder or a scarf that falls inside the first shape is left alone when it isn't the hair's
    ///   colour — which the shape alone could not tell.
    /// The reading is done on the graphics chip (an average, then how far each pixel is from it); nothing is
    /// read back.
    private static func hairMask(face: FaceLandmarks, person: CIImage, image: CIImage) -> CIImage? {
        let e = image.extent
        guard let c = face.center, face.width > 0, face.height > 0 else { return nil }
        let cx = e.minX + c.x * e.width
        let cy = e.minY + (1 - c.y) * e.height
        let w = CGFloat(face.width) * e.width, h = CGFloat(face.height) * e.height
        // Round the head, and down past the shoulders for hair that falls.
        let around = ellipse(center: CGPoint(x: cx, y: cy - 0.45 * h), rx: 1.3 * w, ry: 2.1 * h, soft: 0.25, over: e)
        // The face's own middle: eyes, nose, mouth — never hair.
        let core = ellipse(center: CGPoint(x: cx, y: cy - 0.05 * h), rx: 0.46 * w, ry: 0.56 * h, soft: 0.3, over: e)
        var mask = both(around, person, e)
        mask = both(mask, core.applyingFilter("CIColorInvert"), e)
        if let skin = SkinRecolor.skinMaskImage(for: image) {
            mask = both(mask, skin.applyingFilter("CIColorInvert"), e)
        }
        // The hair's own colour, from just above the forehead, weighted by the mask so far.
        let top = face.faceTop.map { e.minY + (1 - CGFloat($0)) * e.height } ?? (cy + 0.5 * h)
        let band = CGRect(x: cx - 0.32 * w, y: top + 0.02 * h, width: 0.64 * w, height: 0.3 * h).intersection(e)
        if band.width >= 2, band.height >= 2 {
            let clear = CIImage(color: CIColor(red: 0, green: 0, blue: 0, alpha: 0)).cropped(to: e)
            let sampled = image.applyingFilter("CIBlendWithMask", parameters: [kCIInputBackgroundImageKey: clear, kCIInputMaskImageKey: mask])
            let average = sampled.applyingFilter("CIAreaAverage", parameters: [kCIInputExtentKey: CIVector(cgRect: band)])
                .applyingFilter("CIColorMatrix", parameters: ["inputAVector": CIVector(x: 0, y: 0, z: 0, w: 0),
                                                              "inputBiasVector": CIVector(x: 0, y: 0, z: 0, w: 1)])
                .clampedToExtent().cropped(to: e)
            // How far each pixel is from that colour (the largest of the three differences), turned into a
            // mask: white when close, black by about a third of the range away.
            let far = image.applyingFilter("CIDifferenceBlendMode", parameters: [kCIInputBackgroundImageKey: average])
                .applyingFilter("CIMaximumComponent")
            let near = far.applyingFilter("CIColorMatrix", parameters: [
                "inputRVector": CIVector(x: -4.2, y: 0, z: 0, w: 0), "inputGVector": CIVector(x: 0, y: -4.2, z: 0, w: 0),
                "inputBVector": CIVector(x: 0, y: 0, z: -4.2, w: 0), "inputAVector": CIVector(x: 0, y: 0, z: 0, w: 0),
                "inputBiasVector": CIVector(x: 1.35, y: 1.35, z: 1.35, w: 1),
            ]).applyingFilter("CIColorClamp").cropped(to: e)
            // Close to the head the shape is trusted by itself (hair there can be lit very differently from
            // the band above the forehead); further away the colour has to agree.
            let close = ellipse(center: CGPoint(x: cx, y: cy + 0.05 * h), rx: 0.95 * w, ry: 1.0 * h, soft: 0.35, over: e)
            let agrees = near.applyingFilter("CIMaximumCompositing", parameters: [kCIInputBackgroundImageKey: close]).cropped(to: e)
            mask = both(mask, agrees, e)
        }
        return mask.applyingGaussianBlur(sigma: max(1, Double(e.width) * 0.003)).cropped(to: e)
    }

    /// The colour's hue and strength with the picture's own light and shade, nudged lighter or darker toward the
    /// colour asked for (colouring alone can't make dark hair blonde).
    private static func recolour(_ image: CIImage, mask: CIImage, to color: VZColor, amount: Double) -> CIImage {
        let e = image.extent
        let solid = CIImage(color: CIColor(red: color.r, green: color.g, blue: color.b)).cropped(to: e)
        var tinted = solid.applyingFilter("CIColorBlendMode", parameters: [kCIInputBackgroundImageKey: image])
        let light = 0.299 * color.r + 0.587 * color.g + 0.114 * color.b
        tinted = tinted.applyingFilter("CIExposureAdjust", parameters: [kCIInputEVKey: (light - 0.35) * 1.6])
        return tinted.applyingFilter("CIBlendWithMask", parameters: [
            kCIInputBackgroundImageKey: image, kCIInputMaskImageKey: scaled(mask, by: amount),
        ]).cropped(to: e)
    }

    private static func reshape(_ shape: VZShape, image: CIImage, look: VZLook, person: CIImage?, fast: Bool, hdr: Bool) -> CIImage {
        let e = image.extent
        var s = BodyShape()
        s.slim = shape.slim; s.waist = shape.waist; s.hips = shape.hips; s.butt = shape.butt; s.legs = shape.legs
        s.height = shape.height; s.arms = shape.arms; s.breasts = shape.breasts; s.ankles = shape.ankles
        // (`feet`, like `nose` below, runs the other way in the photo editor — up is smaller there.)
        s.feet = -shape.feet; s.neck = shape.neck; s.torso = shape.torso
        // (The photo editor's `nose` runs the other way — up is smaller; Videoza's is a size like eyes and lips.)
        s.head = shape.head; s.forehead = shape.forehead; s.eyes = shape.eyes; s.nose = -shape.nose
        s.ears = shape.ears; s.chin = shape.chin; s.lips = shape.lips; s.smile = shape.smile
        let marks = EditLandmarks(body: look.body, face: look.face)
        // The photo editor's mesh (nil when none of its own values is set), then Videoza's own values on it.
        var field = BodyWarp.field(for: s, landmarks: marks, imageAspect: e.width / e.height) ?? ReshapeField()
        VZShapeExtra.add(shape, to: &field, body: look.body, face: look.face, aspect: Double(e.width / e.height))
        guard !field.isZero else { return image }
        // On the graphics chip: the frame never leaves it, and only the person moves (the outline is applied
        // there too, softened to about a mesh square as the other way's is).
        if warpsOnChip {
            let soft = person.map { $0.clampedToExtent().applyingGaussianBlur(sigma: Double(e.width) / Double(max(8, field.cols)) * 0.5).cropped(to: e) }
            if let out = meshOnChip(image, field: field, mask: soft, rowsFromBottom: VZKernels.meshCheck.rowsFromBottom) { return out }
        }
        // The photo editor's own way. Only the person moves: the background stays where it is.
        var held = field
        if let person { held = BodyWarp.modulate(held, byMask: person, context: PhotoEditorIO.context) }
        return ReshapeWarp.apply(image, field: held, hdr: hdr, fast: fast).cropped(to: e)
    }

    /// The mesh as a displacement picture, warped by `VZKernels.mesh` (see the kernel for how the numbers
    /// are stored). `mask`: white where the picture may move (nil: everywhere).
    static func meshOnChip(_ image: CIImage, field: ReshapeField, mask: CIImage?, rowsFromBottom: Bool) -> CIImage? {
        guard let kernel = VZKernels.mesh else { return nil }
        let e = image.extent
        let cols = field.cols, rows = field.rows
        guard cols >= 3, rows >= 3, field.dx.count == cols * rows, field.dy.count == cols * rows else { return nil }
        // The outer ring stays put, as in the photo editor's warp.
        func pinned(_ i: Int, _ j: Int) -> Bool { i == 0 || j == 0 || i == cols - 1 || j == rows - 1 }
        var range = 0.0
        for j in 0..<rows { for i in 0..<cols where !pinned(i, j) {
            range = max(range, abs(field.dx[j * cols + i]), abs(field.dy[j * cols + i]))
        } }
        guard range > 0 else { return image }
        var values = [Float](repeating: 0.5, count: cols * rows * 4)
        for j in 0..<rows {
            // The field's rows run from the top; which end of the data is the picture's top was found by trial.
            let row = rowsFromBottom ? rows - 1 - j : j
            for i in 0..<cols {
                let n = j * cols + i, at = (row * cols + i) * 4
                if !pinned(i, j) {
                    values[at] = Float(0.5 + 0.5 * field.dx[n] / range)
                    values[at + 1] = Float(0.5 + 0.5 * field.dy[n] / range)
                }
                values[at + 2] = 0; values[at + 3] = 1
            }
        }
        let data = values.withUnsafeBufferPointer { Data(buffer: $0) }
        // Each value belongs at a mesh point, so the little picture's pixel centres are laid on those points.
        var small = CIImage(bitmapData: data, bytesPerRow: cols * 16, size: CGSize(width: cols, height: rows),
                            format: .RGBAf, colorSpace: nil)
        small = small.clampedToExtent()
        var m = CGAffineTransform(translationX: e.minX, y: e.minY)
        m = m.scaledBy(x: e.width / CGFloat(cols - 1), y: e.height / CGFloat(rows - 1))
        m = m.translatedBy(x: -0.5, y: -0.5)
        let stretched = small.transformed(by: m)
        let reach = CGFloat((range * Double(max(e.width, e.height))).rounded(.up)) + 2
        let everywhere = CIImage(color: CIColor(red: 1, green: 1, blue: 1))
        // (The picture and the outline are both read up to `reach` away from the pixel being drawn.)
        return kernel.apply(extent: e, roiCallback: { index, rect in index == 1 ? rect : rect.insetBy(dx: -reach, dy: -reach) },
                            arguments: [image.clampedToExtent(), stretched, mask?.clampedToExtent() ?? everywhere,
                                        CIVector(x: e.width, y: e.height), range, mask == nil ? 0.0 : 1.0])?.cropped(to: e)
    }

    private static func recipe(_ m: VZMakeup) -> MakeupRecipe {
        var r = MakeupRecipe()
        r.lips = m.lips; r.lipsColor = MakeupColor(m.lipsColor.r, m.lipsColor.g, m.lipsColor.b)
        r.blush = m.blush; r.blushColor = MakeupColor(m.blushColor.r, m.blushColor.g, m.blushColor.b)
        r.eyeshadow = m.eyeshadow; r.eyeshadowColor = MakeupColor(m.eyeshadowColor.r, m.eyeshadowColor.g, m.eyeshadowColor.b)
        r.eyeliner = m.eyeliner; r.lashes = m.lashes; r.brows = m.brows
        r.freckles = m.freckles; r.strength = m.strength
        return r
    }

    // MARK: Masks

    /// The person's outline for a **cut-out** (the background tools), laid over `e`: enlarged smoothly — the
    /// outline comes far smaller than the frame, and a plain enlargement left its edge in visible steps —
    /// and its edge **drawn in**. Vision's outline fades from person to background over a band several pixels
    /// of the *small* outline wide; stretched over a 4K frame that band was a soft fringe of unblurred
    /// background round everyone. The middle of the fade is kept where it is and the fade made about twice as
    /// quick, so the edge is where Vision put it and half as wide.
    static func edged(_ mask: CIImage, over e: CGRect) -> CIImage {
        let m = mask.extent
        guard m.width > 0, m.height > 0 else { return mask }
        let k = e.height / m.height
        var big = mask.transformed(by: CGAffineTransform(translationX: -m.minX, y: -m.minY))
        if k > 1.05 {
            // (A smooth enlargement — no ringing, which would put light and dark lines along the edge.)
            big = big.clampedToExtent().applyingFilter("CIBicubicScaleTransform", parameters: [
                kCIInputScaleKey: k, kCIInputAspectRatioKey: (e.width / m.width) / k, "inputB": 1.0, "inputC": 0.0,
            ])
        } else {
            big = big.transformed(by: CGAffineTransform(scaleX: e.width / m.width, y: k))
        }
        big = big.transformed(by: CGAffineTransform(translationX: e.minX, y: e.minY)).cropped(to: e)
        let gain: CGFloat = 1.9
        let bias = 0.5 - 0.5 * gain
        return big.applyingFilter("CIColorMatrix", parameters: [
            "inputRVector": CIVector(x: gain, y: 0, z: 0, w: 0), "inputGVector": CIVector(x: 0, y: gain, z: 0, w: 0),
            "inputBVector": CIVector(x: 0, y: 0, z: gain, w: 0), "inputBiasVector": CIVector(x: bias, y: bias, z: bias, w: 0),
        ]).applyingFilter("CIColorClamp", parameters: [
            "inputMinComponents": CIVector(x: 0, y: 0, z: 0, w: 1), "inputMaxComponents": CIVector(x: 1, y: 1, z: 1, w: 1),
        ]).cropped(to: e)
    }

    /// `mask` (any size) laid over `e`.
    static func stretch(_ mask: CIImage, over e: CGRect) -> CIImage {
        let m = mask.extent
        guard m.width > 0, m.height > 0 else { return mask }
        let scaledUp = mask.transformed(by: CGAffineTransform(translationX: -m.minX, y: -m.minY))
            .transformed(by: CGAffineTransform(scaleX: e.width / m.width, y: e.height / m.height))
        return scaledUp.transformed(by: CGAffineTransform(translationX: e.minX, y: e.minY)).cropped(to: e)
    }

    /// Where both masks are white.
    private static func both(_ a: CIImage, _ b: CIImage, _ e: CGRect) -> CIImage {
        a.applyingFilter("CIMultiplyCompositing", parameters: [kCIInputBackgroundImageKey: b]).cropped(to: e)
    }

    /// A mask made fainter (white × amount).
    private static func scaled(_ mask: CIImage, by amount: Double) -> CIImage {
        let a = CGFloat(max(0, min(1, amount)))
        return mask.applyingFilter("CIColorMatrix", parameters: [
            "inputRVector": CIVector(x: a, y: 0, z: 0, w: 0), "inputGVector": CIVector(x: 0, y: a, z: 0, w: 0),
            "inputBVector": CIVector(x: 0, y: 0, z: a, w: 0), "inputAVector": CIVector(x: 0, y: 0, z: 0, w: 1),
        ])
    }

    /// White inside an ellipse, fading out over its last `soft` part.
    private static func ellipse(center: CGPoint, rx: CGFloat, ry: CGFloat, soft: CGFloat, over e: CGRect) -> CIImage {
        let r: CGFloat = 100
        let circle = CIFilter(name: "CIRadialGradient", parameters: [
            kCIInputCenterKey: CIVector(x: 0, y: 0), "inputRadius0": r * (1 - soft), "inputRadius1": r,
            "inputColor0": CIColor.white, "inputColor1": CIColor.black,
        ])?.outputImage ?? CIImage(color: .black)
        let m = CGAffineTransform(translationX: center.x, y: center.y).scaledBy(x: max(1, rx) / r, y: max(1, ry) / r)
        return circle.transformed(by: m).cropped(to: e)
    }

    /// White inside the polygons (points as fractions of the picture, from the top left), black elsewhere.
    private static func polygons(_ list: [[CGPoint]], over e: CGRect, feather: Double) -> CIImage? {
        let shapes = list.filter { $0.count >= 3 }
        guard !shapes.isEmpty else { return nil }
        let w = 320, h = max(8, Int((320 * e.height / e.width).rounded()))
        guard let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                                  space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return nil }
        ctx.setFillColor(gray: 0, alpha: 1)
        ctx.fill(CGRect(x: 0, y: 0, width: w, height: h))
        ctx.setFillColor(gray: 1, alpha: 1)
        for shape in shapes {
            ctx.beginPath()
            for (i, p) in shape.enumerated() {
                // A bitmap context counts from the bottom; the points count from the top.
                let q = CGPoint(x: p.x * CGFloat(w), y: (1 - p.y) * CGFloat(h))
                if i == 0 { ctx.move(to: q) } else { ctx.addLine(to: q) }
            }
            ctx.closePath()
            ctx.fillPath()
        }
        guard let cg = ctx.makeImage() else { return nil }
        let mask = stretch(CIImage(cgImage: cg), over: e)
        return feather > 0 ? mask.clampedToExtent().applyingGaussianBlur(sigma: feather).cropped(to: e) : mask
    }
}
