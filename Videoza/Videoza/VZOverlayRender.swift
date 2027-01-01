import Foundation
import CoreImage
import CoreMedia
import UIKit

/// One overlay ready to draw: what it is and its picture.
nonisolated struct VZOverlayLayer: @unchecked Sendable {
    let overlay: VZOverlay
    let image: CIImage
}

/// The pictures of text and stickers. They are made when a composition is built — on the main actor, where the
/// photo editor's text and sticker drawing lives (`TextRender`, `SnapCaption`, `ChristmasArt`, `StickerMaker`:
/// Photo Browser's own files) — and handed to the compositor inside its instructions, so the render queue only
/// places finished pictures. Kept by what each one depends on (`VZOverlay.imageKey`): moving, timing or fading
/// an overlay rebuilds nothing.
@MainActor enum VZOverlayImages {
    private static var kept: [String: CIImage] = [:]
    private static var order: [String] = []

    static func layers(for project: VEProject, package: URL, store: VEDriveStore) -> [VZOverlayLayer] {
        let canvas = project.settings.canvas.size
        return project.tracks.vzOverlays.compactMap { o in
            let key = o.imageKey + (o.snap ? "|\(Int(canvas.width))" : "")
            if let hit = kept[key] { return VZOverlayLayer(overlay: o, image: hit) }
            guard let ui = picture(of: o, canvasWidth: canvas.width, package: package, store: store),
                  let cg = ui.cgImage else { return nil }
            let image = CIImage(cgImage: cg)
            kept[key] = image
            order.append(key)
            if order.count > 60 { kept[order.removeFirst()] = nil }
            return VZOverlayLayer(overlay: o, image: image)
        }
    }

    /// The size of an overlay's picture (for its frame on the canvas) — from what was last drawn when it's
    /// there, drawing it otherwise.
    static func size(of o: VZOverlay, project: VEProject, package: URL, store: VEDriveStore) -> CGSize? {
        let canvas = project.settings.canvas.size
        let key = o.imageKey + (o.snap ? "|\(Int(canvas.width))" : "")
        if let hit = kept[key] { return hit.extent.size }
        var single = VEProject(name: "")
        single.settings = project.settings
        single.tracks.vzOverlays = [o]
        return layers(for: single, package: package, store: store).first?.image.extent.size
    }

    /// The overlay's picture as the editor's lists show it too.
    static func picture(of o: VZOverlay, canvasWidth: CGFloat, package: URL?, store: VEDriveStore?) -> UIImage? {
        switch o.kind {
        case .text:
            if o.snap { return SnapCaption.image(text: o.text, width: max(320, canvasWidth)) }
            _ = TextRender.festiveReady
            let c = VEColor.components(o.color)
            return TextRender.image(string: o.text, fontName: o.font,
                                    color: UIColor(red: c.r, green: c.g, blue: c.b, alpha: 1),
                                    bold: o.bold, italic: o.italic, effect: TextEffect(rawValue: o.effect) ?? .plain)
        case .sticker:
            if let key = o.stickerKey, let sticker = ChristmasArt.sticker(key) {
                return ChristmasArt.image(sticker, side: 900, effects: o.effects)
            }
            if let json = o.recipe, let data = json.data(using: .utf8),
               let recipe = try? JSONDecoder().decode(StickerRecipe.self, from: data) {
                return StickerMaker.render(recipe, width: 1400, effects: o.effects)
            }
            if let path = o.imagePath, let package, let store {
                return UIImage(contentsOfFile: store.resolve(path, package: package).path)
            }
            return nil
        }
    }
}

/// Placing the overlays on a frame (render queue).
nonisolated enum VZOverlayRender {
    static func draw(_ layers: [VZOverlayLayer], at time: CMTime, canvas: CGSize, scale: CGFloat, bounds: CGRect,
                     lift: Double = 1, over base: CIImage) -> CIImage {
        guard !layers.isEmpty else { return base }
        let t = VETimeUtil.us(time)
        var result = base
        for layer in layers {
            let o = layer.overlay
            let alpha = o.opacity(at: t)
            guard alpha > 0.001 else { continue }
            let e = layer.image.extent
            guard e.width > 0, e.height > 0 else { continue }
            var place = o.transform
            let motion = o.motion(at: t)
            place.scale *= motion.scale
            place.y += motion.dy * 2                    // `y` counts in half canvases
            var m = VELayerMath.placement(cropSize: e.size, canvasSize: canvas, transform: place)
            m = m.concatenating(CGAffineTransform(scaleX: scale, y: scale))
            var img = layer.image.transformed(by: CGAffineTransform(translationX: -e.minX, y: -e.minY))
                .transformed(by: m, highQualityDownsample: true)
            // On HDR video: raised to the video's white first (they were drawn at a quarter of it, and looked faded).
            if lift != 1 { img = VZHDR.lifted(img, by: lift) }
            if alpha < 0.999 {
                img = img.applyingFilter("CIColorMatrix", parameters: ["inputAVector": CIVector(x: 0, y: 0, z: 0, w: CGFloat(alpha))])
            }
            result = img.cropped(to: bounds).composited(over: result)
        }
        return result
    }

    /// The corners of an overlay's picture on the canvas (canvas pixels, y up) — for the selection frame.
    static func corners(imageSize: CGSize, canvas: CGSize, transform: VETransform) -> [CGPoint] {
        let m = VELayerMath.placement(cropSize: imageSize, canvasSize: canvas, transform: transform)
        return [CGPoint(x: 0, y: 0), CGPoint(x: imageSize.width, y: 0), CGPoint(x: imageSize.width, y: imageSize.height),
                CGPoint(x: 0, y: imageSize.height)].map { $0.applying(m) }
    }
}

// MARK: - Standard-range pictures on HDR video

/// **Why text and stickers looked faded on HDR video.** An HDR project's frames are worked on in linear light
/// with the video's highlights above 1.0, and written out as HLG. A sticker is a standard-range picture: its
/// white is 1.0. But where the *video's* white sits on that scale is decided by how Core Image reads HLG. If it
/// reads it on HLG's own 0…12 scale (as Apple has described), HLG's reference white — signal 0.75, what a white
/// sheet of paper is filmed at — comes out near 3.2, with 1.0 down at signal 0.5: a mid-grey. A white sticker
/// is then drawn as grey next to the video, about a quarter of the light of anything white in the shot, and its
/// colours go dull with it. That is the fault as reported ("white becomes grey" on HLG output).
///
/// The cure is to raise standard-range pictures to the video's own white before they are laid on. How far is
/// **measured on the device, not assumed** (`referenceWhite`): Apple's own descriptions of the HLG scale differ
/// (0…12 in one place, reference white at 1.0 in another), so a patch of HLG reference white is put through the
/// same conversion the frames go through and read back. If that comes out at 1.0, nothing is raised and this
/// does nothing; if the reading can't be made, likewise.
///
/// The same goes for photos and colour backgrounds in an HDR project — they were dim for the same reason.
nonisolated enum VZHDR {
    /// Settings ▸ Text and stickers on HDR video: "match" (the video's white — the default), "bright" (half as
    /// bright again, for stickers that should stand out against bright scenes), "off" (as before).
    static let settingKey = "videoza.hdrOverlays"

    /// How far a standard-range picture is raised in an HDR frame (read when a composition is built).
    static var lift: Double {
        switch UserDefaults.standard.string(forKey: settingKey) ?? "match" {
        case "off": return 1
        case "bright": return referenceWhite * 1.5
        default: return referenceWhite
        }
    }

    /// Where HLG reference white (signal 0.75) lands in the HDR compositor's working space, measured once.
    /// Never below 1 (that would dim pictures) and never taken above 6 (a reading that far out is a mistake).
    static let referenceWhite: Double = {
        guard let hlg = CGColorSpace(name: CGColorSpace.itur_2100_HLG),
              let linear = CGColorSpace(name: CGColorSpace.extendedLinearSRGB),
              let patch = CIColor(red: 0.75, green: 0.75, blue: 0.75, colorSpace: hlg) else { return 1 }
        let context = CIContext(options: [.workingFormat: CIFormat.RGBAh, .workingColorSpace: linear, .cacheIntermediates: false])
        var pixel = [Float](repeating: 0, count: 4)
        let image = CIImage(color: patch).cropped(to: CGRect(x: 0, y: 0, width: 1, height: 1))
        pixel.withUnsafeMutableBytes { raw in
            context.render(image, toBitmap: raw.baseAddress!, rowBytes: 16, bounds: CGRect(x: 0, y: 0, width: 1, height: 1),
                           format: .RGBAf, colorSpace: linear)
        }
        let level = Double(0.2126 * pixel[0] + 0.7152 * pixel[1] + 0.0722 * pixel[2])
        guard level.isFinite, level >= 0.5, level <= 12 else { return 1 }
        return min(6, max(1, level))
    }()

    /// The picture with its light multiplied (its transparency left alone).
    static func lifted(_ image: CIImage, by k: Double) -> CIImage {
        guard k != 1, k > 0 else { return image }
        let v = CGFloat(k)
        return image.applyingFilter("CIColorMatrix", parameters: [
            "inputRVector": CIVector(x: v, y: 0, z: 0, w: 0), "inputGVector": CIVector(x: 0, y: v, z: 0, w: 0),
            "inputBVector": CIVector(x: 0, y: 0, z: v, w: 0), "inputAVector": CIVector(x: 0, y: 0, z: 0, w: 1),
        ])
    }
}
