import Foundation
import CoreImage
import CoreGraphics

/// Drawing the tools added on Jan 1, 2027: the camera's angle, things painted out, and Videoza's own additions to
/// body shaping and makeup. Everything here is Core Image's own filters on the graphics chip, in whatever light the
/// frame is in — nothing is read back to the processor and nothing is clamped to standard range, so an HDR clip
/// stays HDR through all of it.

// MARK: - Camera angle

nonisolated enum VZCameraRender {
    /// The frame as a camera turned by `camera` would have seen it (`VZCamera` for the arithmetic): a perspective
    /// change about the frame's middle, enlarged to fill the frame again.
    static func apply(_ camera: VZCamera, to image: CIImage) -> CIImage {
        let e = image.extent
        guard !camera.isOff, !e.isInfinite, !e.isNull, e.width >= 8, e.height >= 8 else { return image }
        let w = Double(e.width), h = Double(e.height)
        let s = camera.scale(width: w, height: h)
        let q = camera.corners(width: w, height: h).map {
            CIVector(x: e.midX + CGFloat($0.x * s), y: e.midY + CGFloat($0.y * s))
        }
        let turned = image.applyingFilter("CIPerspectiveTransform", parameters: [
            "inputTopLeft": q[0], "inputTopRight": q[1], "inputBottomRight": q[2], "inputBottomLeft": q[3],
        ])
        return turned.cropped(to: e)
    }
}

// MARK: - Painting something out

nonisolated enum VZEraseRender {
    /// Every region of `regions` filled in (`VZEraseRegion` says with what). `time`: the frame's time in its
    /// source, for regions that follow something.
    static func apply(_ regions: [VZEraseRegion], to image: CIImage, time: VETime) -> CIImage {
        let e = image.extent
        guard !regions.isEmpty, !e.isInfinite, !e.isNull, e.width >= 16, e.height >= 16 else { return image }
        var img = image
        for r in regions where r.w > 0.004 && r.h > 0.004 { img = fill(r, in: img, extent: e, time: time) }
        return img.cropped(to: e)
    }

    private static func fill(_ r: VZEraseRegion, in image: CIImage, extent e: CGRect, time: VETime) -> CIImage {
        let at = r.center(at: time)
        let cx = e.minX + CGFloat(at.x) * e.width
        let cy = e.minY + CGFloat(1 - at.y) * e.height                 // (the region counts from the top)
        let rw = max(4, CGFloat(r.w) * e.width), rh = max(4, CGFloat(r.h) * e.height)
        let soft = CGFloat(max(0.05, min(0.6, r.feather))) * min(rw, rh) * 0.5
        let round = r.shape != "box"

        // Where the new picture is laid in: all of the region, fading out over `soft` beyond it — and the hole
        // itself, a little larger still, so nothing of what is being removed is ever part of what fills it.
        let blend = shape(cx, cy, rw + soft, rh + soft, round: round, extent: e)
            .clampedToExtent().applyingGaussianBlur(sigma: Double(soft) * 0.5).cropped(to: e)
        let hole = shape(cx, cy, rw + soft * 2.2, rh + soft * 2.2, round: round, extent: e)

        // Only a window round the region is worked on.
        let reach = max(rw, rh) * 3.2 + soft * 3
        let window = CGRect(x: cx - rw / 2 - reach, y: cy - rh / 2 - reach, width: rw + reach * 2, height: rh + reach * 2)
            .intersection(e).integral
        guard window.width >= 8, window.height >= 8 else { return image }
        let part = image.cropped(to: window)

        let flowed = flow(part, hole: hole.cropped(to: window), window: window, size: max(rw, rh))
        var fillIn = flowed
        if r.fill != "smooth" {
            // The picture from beside the region, moved over it…
            let where_ = r.anchor
            let way = r.direction(centerX: where_.x, centerY: where_.y)
            let step = CGFloat(max(1.0, r.reach))
            let dx = CGFloat(way.dx) * (rw + soft * 2.2) * step, dy = CGFloat(-way.dy) * (rh + soft * 2.2) * step
            let beside = image.clampedToExtent().transformed(by: CGAffineTransform(translationX: -dx, y: -dy)).cropped(to: window)
            // …with its light and colour eased to what surrounds the hole: each is smoothed right down, and
            // the moved picture is multiplied by how the two differ. (A multiplication, not a difference: it
            // is how light changes across a scene, and it never goes below black.)
            let sigma = Double(min(rw, rh)) * 0.45
            let lowFlow = flowed.clampedToExtent().applyingGaussianBlur(sigma: sigma).cropped(to: window)
            let lowBeside = beside.clampedToExtent().applyingGaussianBlur(sigma: sigma).cropped(to: window)
            let gain = lowBeside.applyingFilter("CIDivideBlendMode", parameters: [kCIInputBackgroundImageKey: lowFlow])
                .applyingFilter("CIColorClamp", parameters: ["inputMinComponents": CIVector(x: 0.3, y: 0.3, z: 0.3, w: 1),
                                                             "inputMaxComponents": CIVector(x: 3.5, y: 3.5, z: 3.5, w: 1)])
                .cropped(to: window)
            fillIn = beside.applyingFilter("CIMultiplyCompositing", parameters: [kCIInputBackgroundImageKey: gain]).cropped(to: window)
        }
        return fillIn.applyingFilter("CIBlendWithMask", parameters: [
            kCIInputBackgroundImageKey: image, kCIInputMaskImageKey: blend,
        ]).cropped(to: e)
    }

    /// The hole filled by letting its surroundings flow in: the picture with the hole cut out of it is blurred
    /// at several widths — each blur spreads only what is *there*, since the hole carries no weight — and the
    /// sharper ones are laid over the wider ones, so the fill is detailed at its rim and smooth in its middle.
    private static func flow(_ part: CIImage, hole: CIImage, window: CGRect, size: CGFloat) -> CIImage {
        let clear = CIImage(color: CIColor(red: 0, green: 0, blue: 0, alpha: 0)).cropped(to: window)
        let cut = clear.applyingFilter("CIBlendWithMask", parameters: [
            kCIInputBackgroundImageKey: part, kCIInputMaskImageKey: hole,
        ]).cropped(to: window)
        // Under everything: the window's own average colour, so no pixel is ever left empty.
        var result = solid(cut.applyingFilter("CIAreaAverage", parameters: [kCIInputExtentKey: CIVector(cgRect: window)]))
            .cropped(to: window)
        let spread = cut.clampedToExtent()
        for k in [1.1, 0.5, 0.22, 0.09, 0.035] {
            let layer = spread.applyingGaussianBlur(sigma: Double(size) * k).cropped(to: window)
            result = layer.composited(over: result)
        }
        return cut.composited(over: result).cropped(to: window)
    }

    /// A one-pixel picture's colour, made opaque and spread everywhere.
    private static func solid(_ pixel: CIImage) -> CIImage {
        pixel.applyingFilter("CIColorMatrix", parameters: [
            "inputAVector": CIVector(x: 0, y: 0, z: 0, w: 0), "inputBiasVector": CIVector(x: 0, y: 0, z: 0, w: 1),
        ]).clampedToExtent()
    }

    /// White in an ellipse (or a rounded box) `w` × `h` about (cx, cy), black elsewhere.
    static func shape(_ cx: CGFloat, _ cy: CGFloat, _ w: CGFloat, _ h: CGFloat, round: Bool, extent e: CGRect) -> CIImage {
        let black = CIImage(color: CIColor(red: 0, green: 0, blue: 0)).cropped(to: e)
        if round {
            let unit: CGFloat = 100
            let disc = CIFilter(name: "CIRadialGradient", parameters: [
                kCIInputCenterKey: CIVector(x: 0, y: 0), "inputRadius0": unit - 1, "inputRadius1": unit,
                "inputColor0": CIColor.white, "inputColor1": CIColor.black,
            ])?.outputImage ?? black
            let m = CGAffineTransform(translationX: cx, y: cy).scaledBy(x: max(1, w / 2) / unit, y: max(1, h / 2) / unit)
            return disc.transformed(by: m).cropped(to: e)
        }
        let box = CGRect(x: cx - w / 2, y: cy - h / 2, width: w, height: h)
        let white = CIImage(color: CIColor.white).cropped(to: box.intersection(e))
        return white.composited(over: black).cropped(to: e)
    }
}

// MARK: - More body shaping

/// Videoza's own shaping values — shoulders, tummy, thighs, calves, a slimmer face — added to the mesh the photo
/// editor's `BodyWarp` makes (or to an empty one when only these are set). The mesh's conventions are that
/// code's: `u`, `v` across and down the picture (0…1), each point's move as a fraction of the picture's width and
/// height, and a positive value here always draws *in* toward the part's own middle.
nonisolated enum VZShapeExtra {
    static func add(_ s: VZShape, to field: inout ReshapeField, body: BodyLandmarks?, face: FaceLandmarks?, aspect: Double) {
        guard s.hasExtra else { return }
        let cols = field.cols, rows = field.rows
        guard cols >= 3, rows >= 3, field.dx.count == cols * rows, field.dy.count == cols * rows else { return }
        let asp = aspect > 0 ? aspect : 1

        // The body's middle line and the heights of its shoulders and hips.
        func x(_ p: CGPoint?) -> Double? { p.map { Double($0.x) } }
        func y(_ p: CGPoint?) -> Double? { p.map { Double($0.y) } }
        func mean(_ list: [Double?]) -> Double? {
            let found = list.compactMap { $0 }
            return found.isEmpty ? nil : found.reduce(0, +) / Double(found.count)
        }
        let middle = mean([x(body?.shoulderL), x(body?.shoulderR), x(body?.hipL), x(body?.hipR)])
        let shoulderY = mean([y(body?.shoulderL), y(body?.shoulderR)])
        let hipY = mean([y(body?.hipL), y(body?.hipR)])
        let shoulderHalf: Double? = {
            guard let l = x(body?.shoulderL), let r = x(body?.shoulderR) else { return nil }
            return abs(l - r) / 2
        }()
        let hipHalf: Double? = {
            guard let l = x(body?.hipL), let r = x(body?.hipR) else { return nil }
            return abs(l - r) / 2
        }()

        // The two halves of each leg, as lines from joint to joint.
        typealias Line = (ax: Double, ay: Double, bx: Double, by: Double)
        func line(_ a: CGPoint?, _ b: CGPoint?, from: Double = 0, to: Double = 1) -> Line? {
            guard let a, let b else { return nil }
            let ax = Double(a.x), ay = Double(a.y), bx = Double(b.x), by = Double(b.y)
            return (ax + (bx - ax) * from, ay + (by - ay) * from, ax + (bx - ax) * to, ay + (by - ay) * to)
        }
        // (Started a little way down from the hip, and stopped short of the knee and the ankle, so the joints
        // themselves — and the hips above — are left alone.)
        let thighs = [line(body?.hipL, body?.kneeL, from: 0.18, to: 0.92), line(body?.hipR, body?.kneeR, from: 0.18, to: 0.92)].compactMap { $0 }
        let calves = [line(body?.kneeL, body?.ankleL, from: 0.1, to: 0.85), line(body?.kneeR, body?.ankleR, from: 0.1, to: 0.85)].compactMap { $0 }
        let legWidth = max(0.05, (hipHalf ?? shoulderHalf ?? 0.12) * 0.95)

        func smooth(_ t: Double) -> Double { let c = min(1, max(0, t)); return c * c * (3 - 2 * c) }
        func bell(_ v: Double, _ center: Double, _ sigma: Double) -> Double {
            let d = (v - center) / max(0.0001, sigma)
            return exp(-0.5 * d * d)
        }
        /// The pull of a point toward the nearest place on `l`: (dx, dy, weight), with `reach` the limb's
        /// half-width in picture widths. The picture's shape is allowed for, so the tube is round on screen.
        func toward(_ u: Double, _ v: Double, _ l: Line, reach: Double) -> (Double, Double, Double) {
            let px = u, py = v / asp, ax = l.ax, ay = l.ay / asp, bx = l.bx, by = l.by / asp
            let vx = bx - ax, vy = by - ay
            let len2 = max(1e-9, vx * vx + vy * vy)
            let t = min(1, max(0, ((px - ax) * vx + (py - ay) * vy) / len2))
            let nx = ax + vx * t, ny = ay + vy * t
            let dist = ((px - nx) * (px - nx) + (py - ny) * (py - ny)).squareRoot()
            guard dist < reach else { return (0, 0, 0) }
            // Strongest a little way out from the limb's middle line (where its edge is), nothing at the line
            // itself or at the tube's rim; eased off toward each end of the limb.
            let across = smooth(dist / (reach * 0.45)) * smooth((reach - dist) / (reach * 0.5))
            let along = smooth(t / 0.15) * smooth((1 - t) / 0.15)
            return (nx - px, (ny - py) * asp, across * along)
        }

        // The face's middle line and the band from the cheekbones to just under the chin.
        let faceX = face?.center.map { Double($0.x) }
        let faceW = face.map { max(0.04, $0.width) }
        let jawTop = face?.nose.map { Double($0.y) } ?? face?.center.map { Double($0.y) }
        let jawFoot = face?.chin.map { Double($0.y) }

        for j in 1..<(rows - 1) {
            for i in 1..<(cols - 1) {
                let u = Double(i) / Double(cols - 1), v = Double(j) / Double(rows - 1)
                var dx = 0.0, dy = 0.0

                if s.shoulders != 0, let m = middle, let sy = shoulderY, let half = shoulderHalf {
                    // A band at the shoulders' height, reaching a little past them; not the arms hanging below.
                    let wide = smooth((half * 1.7 - abs(u - m)) / (half * 0.5))
                    dx -= s.shoulders * 0.22 * (u - m) * bell(v, sy + 0.01, max(0.03, half * 0.32)) * wide
                }
                if s.tummy != 0, let m = middle, let sy = shoulderY, let hy = hipY, hy > sy {
                    // Between the ribs and the hips, inside the torso's own width.
                    let torso = hy - sy
                    let half = max(0.06, max(shoulderHalf ?? 0.12, hipHalf ?? 0.12))
                    let inside = smooth((half * 1.15 - abs(u - m)) / (half * 0.35))
                    dx -= s.tummy * 0.24 * (u - m) * bell(v, sy + torso * 0.82, torso * 0.16) * inside
                }
                if s.thighs != 0 {
                    for l in thighs {
                        let (tx, ty, w) = toward(u, v, l, reach: legWidth)
                        dx += s.thighs * 0.42 * tx * w; dy += s.thighs * 0.42 * ty * w
                    }
                }
                if s.calves != 0 {
                    for l in calves {
                        let (tx, ty, w) = toward(u, v, l, reach: legWidth * 0.8)
                        dx += s.calves * 0.42 * tx * w; dy += s.calves * 0.42 * ty * w
                    }
                }
                if s.jaw != 0, let fx = faceX, let fw = faceW, let top = jawTop, let foot = jawFoot, foot > top {
                    // From the nose down to just past the chin; strongest at the jaw's own corners, and gone by
                    // one face-width out so the hair, the neck and the shoulders stay where they are.
                    let band = smooth((v - (top - (foot - top) * 0.35)) / ((foot - top) * 0.5)) * smooth(((foot + (foot - top) * 0.45) - v) / ((foot - top) * 0.45))
                    let out = smooth((fw * 0.95 - abs(u - fx)) / (fw * 0.45))
                    dx -= s.jaw * 0.2 * (u - fx) * band * out
                    // (and the chin's corners lifted a touch, so a slimmer jaw is a V and not only a narrower U)
                    dy -= s.jaw * 0.05 * (v - top) * band * out * smooth(abs(u - fx) / (fw * 0.3))
                }

                guard dx != 0 || dy != 0 else { continue }
                let n = j * cols + i
                field.dx[n] += max(-0.12, min(0.12, dx))
                field.dy[n] += max(-0.12, min(0.12, dy))
            }
        }
    }
}

// MARK: - More makeup

/// Foundation, contour, highlighter, gloss and brighter eyes — drawn from the face's landmarks as soft shapes of
/// light and shade over the skin. (The photo editor's makeup — lips, blush, shadow, liner, lashes, brows,
/// freckles — is drawn by its own `MakeupRenderer`, before these.)
nonisolated enum VZMakeupExtra {
    static func apply(_ m: VZMakeup, to image: CIImage, face: FaceLandmarks, skin: CIImage?, polygons: ([[CGPoint]], Double) -> CIImage?) -> CIImage {
        let e = image.extent
        guard !m.extraIsZero, let c = face.center, face.width > 0, face.height > 0 else { return image }
        let k = max(0, min(1.5, m.strength))
        let fw = CGFloat(face.width) * e.width, fh = CGFloat(face.height) * e.height
        func point(_ p: CGPoint) -> CGPoint { CGPoint(x: e.minX + p.x * e.width, y: e.minY + (1 - p.y) * e.height) }
        let centre = point(c)
        func onSkin(_ mask: CIImage) -> CIImage {
            guard let skin else { return mask }
            return mask.applyingFilter("CIMultiplyCompositing", parameters: [kCIInputBackgroundImageKey: skin]).cropped(to: e)
        }
        /// `shade` (> 0 lightens, < 0 darkens, in stops) laid on through `mask`.
        func light(_ img: CIImage, _ stops: Double, through mask: CIImage) -> CIImage {
            img.applyingFilter("CIExposureAdjust", parameters: [kCIInputEVKey: stops])
                .applyingFilter("CIBlendWithMask", parameters: [kCIInputBackgroundImageKey: img, kCIInputMaskImageKey: mask])
                .cropped(to: e)
        }
        var img = image

        if m.foundation > 0 {
            // The skin's patches of colour evened out: a wide blur of the face laid in thinly, under the skin's
            // own mask — the fine texture (pores, lines) is narrower than the blur and is left.
            let oval = soft(centre.x, centre.y - fh * 0.03, fw * 1.05, fh * 1.15, edge: 0.3, extent: e)
            let even = img.clampedToExtent().applyingGaussianBlur(sigma: Double(fw) * 0.035).cropped(to: e)
            img = even.applyingFilter("CIBlendWithMask", parameters: [
                kCIInputBackgroundImageKey: img, kCIInputMaskImageKey: dim(onSkin(oval), 0.55 * m.foundation * min(1, k)),
            ]).cropped(to: e)
        }
        if m.contour > 0 {
            // Shade under each cheekbone, angled toward the mouth's corner, and a little along the jaw.
            var shade: CIImage?
            for (cheek, side) in [(face.cheekL, -1.0), (face.cheekR, 1.0)] {
                guard let cheek else { continue }
                let p = point(cheek)
                let hollow = soft(p.x + CGFloat(side) * fw * 0.06, p.y - fh * 0.1, fw * 0.3, fh * 0.13, edge: 0.75, extent: e,
                                  turn: CGFloat(side) * 0.45)
                shade = shade.map { hollow.applyingFilter("CIMaximumCompositing", parameters: [kCIInputBackgroundImageKey: $0]) } ?? hollow
            }
            if let chin = face.chin {
                let p = point(chin)
                let under = soft(p.x, p.y - fh * 0.02, fw * 0.75, fh * 0.1, edge: 0.8, extent: e)
                shade = shade.map { dim(under, 0.5).applyingFilter("CIMaximumCompositing", parameters: [kCIInputBackgroundImageKey: $0]) } ?? dim(under, 0.5)
            }
            if let shade { img = light(img, -0.55 * m.contour * k, through: onSkin(shade.cropped(to: e))) }
        }
        if m.highlight > 0 {
            var glow: CIImage?
            func add(_ shape: CIImage) { glow = glow.map { shape.applyingFilter("CIMaximumCompositing", parameters: [kCIInputBackgroundImageKey: $0]) } ?? shape }
            for (cheek, side) in [(face.cheekL, -1.0), (face.cheekR, 1.0)] {
                guard let cheek else { continue }
                let p = point(cheek)
                add(soft(p.x + CGFloat(side) * fw * 0.02, p.y + fh * 0.07, fw * 0.24, fh * 0.09, edge: 0.8, extent: e, turn: CGFloat(side) * 0.35))
            }
            if let nose = face.nose, let l = face.leftEye, let r = face.rightEye {
                // The bridge of the nose: from between the eyes to just short of its tip.
                let tip = point(nose), between = point(CGPoint(x: (l.x + r.x) / 2, y: (l.y + r.y) / 2))
                add(soft((tip.x + between.x) / 2, (tip.y + between.y) / 2, fw * 0.07, abs(between.y - tip.y) * 0.8, edge: 0.8, extent: e))
            }
            if let mouth = face.mouth, let nose = face.nose {
                let a = point(mouth), b = point(nose)
                add(dim(soft(a.x, a.y + (b.y - a.y) * 0.28, fw * 0.08, fh * 0.03, edge: 0.8, extent: e), 0.7))
            }
            if let glow { img = light(img, 0.5 * m.highlight * k, through: onSkin(glow.cropped(to: e))) }
        }
        if m.gloss > 0, let lips = polygons([face.outerLips], Double(e.width) * 0.002) {
            // A band of light across the fullest part of each lip, inside the lips' own outline.
            if let mouth = face.mouth {
                let p = point(mouth)
                let band = soft(p.x, p.y - fh * 0.022, fw * 0.3, fh * 0.035, edge: 0.85, extent: e)
                    .applyingFilter("CIMaximumCompositing", parameters: [
                        kCIInputBackgroundImageKey: dim(soft(p.x, p.y + fh * 0.02, fw * 0.22, fh * 0.022, edge: 0.85, extent: e), 0.7)])
                let shine = band.applyingFilter("CIMultiplyCompositing", parameters: [kCIInputBackgroundImageKey: lips]).cropped(to: e)
                img = light(img, 0.85 * m.gloss * k, through: shine)
            }
            // (and the lips' colour a little richer, as a gloss makes it)
            let rich = img.applyingFilter("CIColorControls", parameters: [kCIInputSaturationKey: 1 + 0.25 * m.gloss, kCIInputBrightnessKey: 0, kCIInputContrastKey: 1])
            img = rich.applyingFilter("CIBlendWithMask", parameters: [kCIInputBackgroundImageKey: img, kCIInputMaskImageKey: lips]).cropped(to: e)
        }
        if m.eyeBright > 0, let eyes = polygons([face.leftEyePoly, face.rightEyePoly], Double(e.width) * 0.0015) {
            let bright = img.applyingFilter("CIExposureAdjust", parameters: [kCIInputEVKey: 0.32 * m.eyeBright * k])
                .applyingFilter("CIColorControls", parameters: [kCIInputSaturationKey: 1 + 0.15 * m.eyeBright, kCIInputBrightnessKey: 0,
                                                                kCIInputContrastKey: 1 + 0.12 * m.eyeBright])
            img = bright.applyingFilter("CIBlendWithMask", parameters: [kCIInputBackgroundImageKey: img, kCIInputMaskImageKey: eyes]).cropped(to: e)
        }
        return img.cropped(to: e)
    }

    /// White in an ellipse `w` × `h` about (cx, cy), fading out over its last `edge` part; `turn` in radians.
    static func soft(_ cx: CGFloat, _ cy: CGFloat, _ w: CGFloat, _ h: CGFloat, edge: CGFloat, extent e: CGRect, turn: CGFloat = 0) -> CIImage {
        let unit: CGFloat = 100
        let disc = CIFilter(name: "CIRadialGradient", parameters: [
            kCIInputCenterKey: CIVector(x: 0, y: 0), "inputRadius0": unit * (1 - edge), "inputRadius1": unit,
            "inputColor0": CIColor.white, "inputColor1": CIColor.black,
        ])?.outputImage ?? CIImage(color: .black)
        let m = CGAffineTransform(translationX: cx, y: cy).rotated(by: turn).scaledBy(x: max(1, w / 2) / unit, y: max(1, h / 2) / unit)
        return disc.transformed(by: m).cropped(to: e)
    }

    /// A mask made fainter.
    static func dim(_ mask: CIImage, _ amount: Double) -> CIImage {
        let a = CGFloat(max(0, min(1, amount)))
        return mask.applyingFilter("CIColorMatrix", parameters: [
            "inputRVector": CIVector(x: a, y: 0, z: 0, w: 0), "inputGVector": CIVector(x: 0, y: a, z: 0, w: 0),
            "inputBVector": CIVector(x: 0, y: 0, z: a, w: 0), "inputAVector": CIVector(x: 0, y: 0, z: 0, w: 1),
        ])
    }
}
