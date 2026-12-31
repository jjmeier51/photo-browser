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
                     over base: CIImage) -> CIImage {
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
