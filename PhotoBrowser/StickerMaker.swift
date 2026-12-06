import SwiftUI
import UIKit
import CoreText
import CoreImage

/// Stickers of one's own, made from free text (photo editor ▸ Stickers ▸ Make a Sticker).
///
/// A `StickerRecipe` is the words and how they are set: a font, one of the eight styles the pack's sayings come
/// in (pop, retro, gold, neon, candy, badge, script, outline), a colour or two, and an **effect** — hearts,
/// sparkles or stars strewn clear of the letters — or none. `StickerMaker.render` draws it: the words become
/// outlines through Core Text, so every style is plain path work (fill, stroke, offset copies, a gradient, a
/// glow), the effects are placed by the same kind of search the sayings' generator uses (a spot is taken only
/// if it touches neither the words nor another effect), and a white die-cut edge is grown round the whole with
/// Core Image. It is the Mac's `saying_image` (mac/christmas_art.py) done again with Apple's drawing, so the two
/// apps' stickers look alike without being pixel-for-pixel the same.
///
/// A sticker is a picture like the pack's (`StickerItem` keeps its PNG), standard-range sRGB so it sits at
/// ordinary white on an HDR photo. The recipes are kept in Application Support/`myStickers.json` — "My
/// Stickers", offered again by the sticker pickers and found by their search. Everything here is `nonisolated`:
/// drawing a sticker is real work, and the screens do it off the main actor.
nonisolated struct StickerRecipe: Codable, Identifiable, Equatable, Sendable {
    nonisolated enum Style: String, Codable, CaseIterable, Identifiable, Sendable {
        case pop, retro, gold, neon, candy, badge, script, outline
        var id: String { rawValue }
        var label: String {
            switch self {
            case .pop: return "Pop — white outline"
            case .retro: return "Retro — 3D"
            case .gold: return "Gold"
            case .neon: return "Neon glow"
            case .candy: return "Candy — two colours"
            case .badge: return "Badge — on a pill"
            case .script: return "Soft shadow"
            case .outline: return "Hollow letters"
            }
        }
        /// Whether the style has a second colour to choose (the other letters, the badge's words, the shadow).
        var usesSecondColour: Bool { self == .candy || self == .badge || self == .script }
    }

    nonisolated enum Effect: String, Codable, CaseIterable, Identifiable, Sendable {
        case none, hearts, sparkles, stars
        var id: String { rawValue }
        var label: String { rawValue.capitalized }
    }

    var id = UUID()
    var text = ""
    /// A font's PostScript name (`StickerMaker.fonts`).
    var font = "Pacifico-Regular"
    var style: Style = .pop
    var colour = "#E91E63"
    var colour2 = "#FF6FA8"
    var effect: Effect = .hearts
    var effectColour = "#E91E63"
    var made = Date()

    var hasWords: Bool { !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
}

nonisolated enum StickerMaker {
    struct FontChoice: Identifiable, Sendable {
        let label: String
        let name: String
        var id: String { name }
    }

    /// The fonts a sticker can be set in: the bundled festive ones, then a few of the system's.
    static let fonts: [FontChoice] = [
        FontChoice(label: "Pacifico", name: "Pacifico-Regular"),
        FontChoice(label: "Lobster", name: "Lobster-Regular"),
        FontChoice(label: "Kaushan Script", name: "KaushanScript-Regular"),
        FontChoice(label: "Spicy Rice", name: "SpicyRice-Regular"),
        FontChoice(label: "Berkshire Swash", name: "BerkshireSwash-Regular"),
        FontChoice(label: "Emilys Candy", name: "EmilysCandy-Regular"),
        FontChoice(label: "Henny Penny", name: "HennyPenny-Regular"),
        FontChoice(label: "Great Vibes", name: "GreatVibes-Regular"),
        FontChoice(label: "Parisienne", name: "Parisienne-Regular"),
        FontChoice(label: "Sacramento", name: "Sacramento-Regular"),
        FontChoice(label: "Pinyon Script", name: "PinyonScript-Regular"),
        FontChoice(label: "Rye", name: "Rye-Regular"),
        FontChoice(label: "Mountains of Christmas", name: "MountainsofChristmas-Bold"),
        FontChoice(label: "Cinzel Decorative", name: "CinzelDecorative-Bold"),
        FontChoice(label: "Festive", name: "Festive-Regular"),
        FontChoice(label: "Fredericka the Great", name: "FrederickatheGreat-Regular"),
        FontChoice(label: "Almendra Display", name: "AlmendraDisplay-Regular"),
        FontChoice(label: "Eagle Lake", name: "EagleLake-Regular"),
        FontChoice(label: "Mystery Quest", name: "MysteryQuest"),
        FontChoice(label: "Snowburst One", name: "SnowburstOne-Regular"),
        FontChoice(label: "Avenir Next Heavy", name: "AvenirNext-Heavy"),
        FontChoice(label: "Helvetica Neue Bold", name: "HelveticaNeue-Bold"),
        FontChoice(label: "Futura Bold", name: "Futura-Bold"),
        FontChoice(label: "Georgia Bold", name: "Georgia-Bold"),
        FontChoice(label: "Marker Felt", name: "MarkerFelt-Wide"),
        FontChoice(label: "Snell Roundhand", name: "SnellRoundhand-Bold"),
        FontChoice(label: "Chalkduster", name: "Chalkduster"),
    ]

    /// The bundled fonts, registered with the system once (reading this is what does it).
    private static let fontsReady: Bool = {
        var urls: [URL] = Bundle.main.urls(forResourcesWithExtension: "ttf", subdirectory: nil) ?? []
        urls += Bundle.main.urls(forResourcesWithExtension: "ttf", subdirectory: "Fonts") ?? []
        for url in urls {
            _ = CTFontManagerRegisterFontsForURL(url as CFURL, .process, nil)   // (already registered: a harmless error)
        }
        return true
    }()

    // MARK: Colours

    static func components(_ hex: String) -> (r: CGFloat, g: CGFloat, b: CGFloat) {
        var text = hex.trimmingCharacters(in: .whitespacesAndNewlines)
        if text.hasPrefix("#") { text.removeFirst() }
        guard text.count >= 6, let value = UInt32(text.prefix(6), radix: 16) else { return (0.91, 0.12, 0.39) }
        return (CGFloat((value >> 16) & 0xFF) / 255, CGFloat((value >> 8) & 0xFF) / 255, CGFloat(value & 0xFF) / 255)
    }

    static func uiColor(_ hex: String) -> UIColor {
        let c = components(hex)
        return UIColor(red: c.r, green: c.g, blue: c.b, alpha: 1)
    }

    static func hex(_ color: UIColor) -> String {
        var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
        color.getRed(&r, green: &g, blue: &b, alpha: &a)
        func part(_ v: CGFloat) -> Int { Int((min(1, max(0, v)) * 255).rounded()) }
        return String(format: "#%02X%02X%02X", part(r), part(g), part(b))
    }

    private static func cg(_ hex: String, alpha: CGFloat = 1) -> CGColor {
        let c = components(hex)
        return CGColor(srgbRed: c.r, green: c.g, blue: c.b, alpha: alpha)
    }

    /// The colour moved toward white (`by` of the way).
    private static func lighter(_ hex: String, by: CGFloat) -> CGColor {
        let c = components(hex)
        return CGColor(srgbRed: c.r + (1 - c.r) * by, green: c.g + (1 - c.g) * by, blue: c.b + (1 - c.b) * by, alpha: 1)
    }

    /// The colour moved toward black.
    private static func darker(_ hex: String, by: CGFloat = 0.38) -> CGColor {
        let c = components(hex)
        return CGColor(srgbRed: c.r * (1 - by), green: c.g * (1 - by), blue: c.b * (1 - by), alpha: 1)
    }

    private static let white = CGColor(srgbRed: 1, green: 1, blue: 1, alpha: 1)

    // MARK: The words as outlines

    private struct Words {
        var lines: [CGPath]         // each line's outline; y up, line i's baseline at −i × step, centred on x = 0
        var glyphs: [CGPath]        // every letter's outline, in reading order (the same space)
        var box: CGRect
    }

    private static func outlines(of text: String, font: CTFont) -> Words? {
        let rows = text.split(separator: "\n").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }.prefix(4)
        guard !rows.isEmpty else { return nil }
        let step = (CTFontGetAscent(font) + CTFontGetDescent(font)) * 0.9
        var lines: [CGPath] = []
        var glyphs: [CGPath] = []
        let all = CGMutablePath()
        for (i, row) in rows.enumerated() {
            let key = NSAttributedString.Key(kCTFontAttributeName as String)
            let line = CTLineCreateWithAttributedString(NSAttributedString(string: row, attributes: [key: font]))
            let width = CGFloat(CTLineGetTypographicBounds(line, nil, nil, nil))
            let linePath = CGMutablePath()
            for run in (CTLineGetGlyphRuns(line) as? [CTRun]) ?? [] {
                let count = CTRunGetGlyphCount(run)
                guard count > 0 else { continue }
                var runFont = font                      // (a letter the font lacks comes from another: use that one)
                if let other = (CTRunGetAttributes(run) as NSDictionary)[kCTFontAttributeName as String] {
                    runFont = other as! CTFont
                }
                var ids = [CGGlyph](repeating: 0, count: count)
                var places = [CGPoint](repeating: .zero, count: count)
                CTRunGetGlyphs(run, CFRange(location: 0, length: 0), &ids)
                CTRunGetPositions(run, CFRange(location: 0, length: 0), &places)
                for g in 0..<count {
                    var move = CGAffineTransform(translationX: places[g].x - width / 2, y: places[g].y - CGFloat(i) * step)
                    guard let outline = CTFontCreatePathForGlyph(runFont, ids[g], &move), !outline.isEmpty else { continue }
                    glyphs.append(outline)              // (a space, or an emoji, has no outline)
                    linePath.addPath(outline)
                }
            }
            lines.append(linePath)
            all.addPath(linePath)
        }
        let box = all.boundingBoxOfPath
        guard !box.isNull, box.width > 1, box.height > 1 else { return nil }
        return Words(lines: lines, glyphs: glyphs, box: box)
    }

    // MARK: Effects

    /// The generator's numbers (x → (x · 1103515245 + 12345) mod 2³¹), so a sticker's effects fall the same every time.
    private struct Rand {
        var x: UInt64
        init(seed: Int) { x = (UInt64(max(0, seed)) &* 2654435761 &+ 1) & 0x7FFF_FFFF }
        mutating func next() -> CGFloat {
            x = (x &* 1103515245 &+ 12345) & 0x7FFF_FFFF
            return CGFloat(Double(x) / Double(0x8000_0000))
        }
    }

    private static func heart(at c: CGPoint, r: CGFloat, turn: CGFloat) -> CGPath {
        let path = CGMutablePath()
        for i in 0..<40 {
            let t = 2 * CGFloat.pi * CGFloat(i) / 40
            let x = 16 * pow(sin(t), 3)
            let y = -(13 * cos(t) - 5 * cos(2 * t) - 2 * cos(3 * t) - cos(4 * t))
            let px = r * x / 18, py = r * (y / 18 - 0.06)
            let q = CGPoint(x: c.x + px * cos(turn) - py * sin(turn), y: c.y + px * sin(turn) + py * cos(turn))
            if i == 0 { path.move(to: q) } else { path.addLine(to: q) }
        }
        path.closeSubpath()
        return path
    }

    private static func star(at c: CGPoint, outer: CGFloat, inner: CGFloat, points: Int, turn: CGFloat) -> CGPath {
        let path = CGMutablePath()
        for i in 0..<(points * 2) {
            let r = i % 2 == 0 ? outer : inner
            let a = -CGFloat.pi / 2 + turn + CGFloat.pi * CGFloat(i) / CGFloat(points)
            let q = CGPoint(x: c.x + r * cos(a), y: c.y + r * sin(a))
            if i == 0 { path.move(to: q) } else { path.addLine(to: q) }
        }
        path.closeSubpath()
        return path
    }

    private struct Mark {
        let at: CGPoint
        let r: CGFloat
        let turn: CGFloat
    }

    /// Places for the effects: each clear of the words (`solid`, and `reach` round it) and of the others, spread
    /// over the four quarters before anywhere.
    private static func strewn(clearOf solid: CGPath, reach: CGFloat, in canvas: CGSize, width: CGFloat, seed: Int,
                               wide: Bool) -> [Mark] {
        var rng = Rand(seed: seed)
        var marks: [Mark] = []
        let edge = width * 0.012
        for (i, part) in [0.042, 0.037, 0.031, 0.026, 0.022, 0.018].enumerated() {
            var r = CGFloat(part) * width
            var near = solid.copy(strokingWithWidth: 2 * (r * 1.2 + edge * 1.5 + reach), lineCap: .round, lineJoin: .round,
                                  miterLimit: 1)
            for attempt in 0..<600 {
                if attempt == 250 || attempt == 450 {
                    r *= 0.85
                    near = solid.copy(strokingWithWidth: 2 * (r * 1.2 + edge * 1.5 + reach), lineCap: .round, lineJoin: .round,
                                      miterLimit: 1)
                }
                var x = rng.next(), y = rng.next()
                if attempt < 250 {
                    x = (CGFloat(i % 2) + x) / 2
                    y = (CGFloat((i / 2) % 2) + y) / 2
                }
                let p = CGPoint(x: x * canvas.width, y: y * canvas.height), room = r + edge
                guard p.x - room >= 0, p.x + room <= canvas.width, p.y - room >= 0, p.y + room <= canvas.height else { continue }
                if near.contains(p) || solid.contains(p) { continue }
                if marks.contains(where: { hypot($0.at.x - p.x, $0.at.y - p.y) < ($0.r + r) * 1.2 + edge * 2 }) { continue }
                marks.append(Mark(at: p, r: r, turn: (rng.next() - 0.5) * (wide ? 0.7 : 0.5)))
                break
            }
        }
        return marks
    }

    // MARK: Drawing

    private nonisolated(unsafe) static let context = CIContext()

    /// A rounded rectangle whose corners never ask for more than the rectangle has (Core Graphics traps on that).
    private static func rounded(_ rect: CGRect, radius: CGFloat) -> CGPath {
        let r = max(0, min(radius, rect.width / 2, rect.height / 2))
        return CGPath(roundedRect: rect, cornerWidth: r, cornerHeight: r, transform: nil)
    }

    /// The path filled in a colour — first stroked that much wider, when `grow` is given — moved by (dx, dy).
    private static func lay(_ path: CGPath, _ colour: CGColor, grow: CGFloat = 0, dx: CGFloat = 0, dy: CGFloat = 0,
                            in ctx: CGContext) {
        ctx.saveGState()
        ctx.translateBy(x: dx, y: dy)
        ctx.setFillColor(colour)
        if grow > 0 {
            ctx.setStrokeColor(colour)
            ctx.setLineWidth(grow * 2)
            ctx.setLineJoin(.round)
            ctx.setLineCap(.round)
            ctx.addPath(path)
            ctx.strokePath()
        }
        ctx.addPath(path)
        ctx.fillPath()
        ctx.restoreGState()
    }

    /// The sticker as a picture `width` pixels across (narrower when `effects` is off or it has none: then the
    /// canvas only just holds the words, which stay the same size). nil when there are no words to draw.
    static func render(_ recipe: StickerRecipe, width: CGFloat = 1400, effects: Bool = true) -> UIImage? {
        _ = fontsReady
        let base: CGFloat = 200
        let font = CTFontCreateWithName(recipe.font as CFString, base, nil)
        guard width >= 40, let words = outlines(of: recipe.text, font: font) else { return nil }
        let k = min(width * 0.7 / words.box.width, width * (words.lines.count == 1 ? 0.23 : 0.15) / base)
        let size = base * k
        let style = recipe.style
        let withEffects = effects && recipe.effect != .none
        let grow = max(2, size * 0.075)

        // How far the style reaches past the letters themselves.
        let reach: CGSize
        switch style {
        case .pop, .candy, .outline: reach = CGSize(width: grow + size * 0.06, height: grow + size * 0.06)
        case .retro: reach = CGSize(width: size * 0.11, height: size * 0.11)
        case .gold: reach = CGSize(width: size * 0.04, height: size * 0.04)
        case .neon: reach = CGSize(width: size * 0.36, height: size * 0.36)
        case .badge: reach = CGSize(width: size * 0.44, height: size * 0.32)
        case .script: reach = CGSize(width: size * 0.09, height: size * 0.09)
        }
        let wordsSize = CGSize(width: words.box.width * k + 2 * reach.width, height: words.box.height * k + 2 * reach.height)
        let pad = withEffects ? width * 0.11 : width * 0.03
        let canvas = CGSize(width: (withEffects ? max(width, wordsSize.width + 2 * pad) : wordsSize.width + 2 * pad).rounded(.up),
                            height: (wordsSize.height + 2 * pad).rounded(.up))
        var place = CGAffineTransform(a: k, b: 0, c: 0, d: -k,                      // text space (y up) → the canvas
                                      tx: canvas.width / 2 - k * words.box.midX, ty: canvas.height / 2 + k * words.box.midY)
        let lines = words.lines.compactMap { $0.copy(using: &place) }
        let glyphs = words.glyphs.compactMap { $0.copy(using: &place) }
        let all = CGMutablePath()
        for line in lines { all.addPath(line) }
        let box = all.boundingBoxOfPath
        let pill = rounded(box.insetBy(dx: -size * 0.42, dy: -size * 0.3), radius: size * 0.75)

        var marks: [Mark] = []
        if withEffects {
            let seed = recipe.text.unicodeScalars.enumerated().reduce(0) { ($0 + Int($1.element.value) * ($1.offset + 1)) % 100_000 }
            marks = strewn(clearOf: style == .badge ? pill : all, reach: style == .badge ? 0 : max(reach.width, reach.height) * 0.6,
                           in: canvas, width: width, seed: seed, wide: recipe.effect == .hearts)
        }

        let format = UIGraphicsImageRendererFormat.default()
        format.opaque = false
        format.scale = 1
        format.preferredRange = .standard       // plain 8-bit sRGB: nothing to glare on an HDR photo
        let art = UIGraphicsImageRenderer(size: canvas, format: format).image { renderer in
            let ctx = renderer.cgContext
            let c1 = recipe.colour, c2 = recipe.colour2
            switch style {
            case .pop:
                lay(all, darker(c1), grow: grow, dx: size * 0.05, dy: size * 0.06, in: ctx)
                lay(all, white, grow: grow, in: ctx)
                lay(all, cg(c1), in: ctx)
            case .retro:
                for depth in stride(from: 9, through: 1, by: -1) {
                    lay(all, darker(c1), dx: size * 0.011 * CGFloat(depth), dy: size * 0.011 * CGFloat(depth), in: ctx)
                }
                lay(all, cg(c1), in: ctx)
            case .gold:
                lay(all, cg("#6B4A12"), grow: max(2, size * 0.035), in: ctx)
                let space = CGColorSpace(name: CGColorSpace.sRGB) ?? CGColorSpaceCreateDeviceRGB()
                let shades = [cg("#FFF4C4"), cg("#F2C14E"), cg("#B07C14")] as CFArray
                if let ramp = CGGradient(colorsSpace: space, colors: shades, locations: [0, 0.5, 1]) {
                    for line in lines {
                        let b = line.boundingBoxOfPath
                        guard !b.isNull else { continue }
                        ctx.saveGState()
                        ctx.addPath(line)
                        ctx.clip()
                        ctx.drawLinearGradient(ramp, start: CGPoint(x: b.midX, y: b.minY), end: CGPoint(x: b.midX, y: b.maxY),
                                               options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
                        ctx.restoreGState()
                    }
                }
            case .neon:
                ctx.saveGState()
                ctx.setShadow(offset: .zero, blur: size * 0.22, color: cg(c1))
                lay(all, cg(c1), grow: max(2, size * 0.06), in: ctx)
                lay(all, cg(c1), grow: max(2, size * 0.06), in: ctx)
                ctx.restoreGState()
                lay(all, cg(c1), grow: max(2, size * 0.035), in: ctx)
                lay(all, lighter(c1, by: 0.88), in: ctx)
            case .candy:
                lay(all, darker(c1), grow: grow, dx: size * 0.04, dy: size * 0.05, in: ctx)
                lay(all, white, grow: grow, in: ctx)
                for (n, glyph) in glyphs.enumerated() {
                    lay(glyph, cg(n % 2 == 0 ? c1 : c2), in: ctx)
                }
            case .badge:
                lay(pill, cg(c1), in: ctx)
                ctx.saveGState()
                ctx.setStrokeColor(lighter(c1, by: 0.55))
                ctx.setLineWidth(max(2, size * 0.02))
                ctx.addPath(rounded(box.insetBy(dx: -size * 0.33, dy: -size * 0.21), radius: size * 0.66))
                ctx.strokePath()
                ctx.restoreGState()
                lay(all, cg(c2), in: ctx)
            case .script:
                let thick = max(1, size * 0.012)
                lay(all, cg(c2), grow: thick + max(2, size * 0.03), dx: size * 0.035, dy: size * 0.045, in: ctx)
                lay(all, cg(c1), grow: thick, in: ctx)
            case .outline:
                lay(all, darker(c1), grow: grow, dx: size * 0.045, dy: size * 0.055, in: ctx)
                lay(all, cg(c1), grow: grow, in: ctx)
                lay(all, white, in: ctx)
            }
            for (n, mark) in marks.enumerated() {
                let colour = n % 2 == 0 ? cg(recipe.effectColour) : lighter(recipe.effectColour, by: 0.4)
                switch recipe.effect {
                case .none:
                    break
                case .hearts:
                    lay(heart(at: mark.at, r: mark.r, turn: mark.turn), colour, in: ctx)
                    if mark.r > 20 {                    // a small shine, up and to the left
                        let shine = CGRect(x: mark.at.x - mark.r * 0.6, y: mark.at.y - mark.r * 0.58, width: mark.r * 0.4, height: mark.r * 0.26)
                        ctx.setFillColor(CGColor(srgbRed: 1, green: 1, blue: 1, alpha: 0.43))
                        ctx.fillEllipse(in: shine)
                    }
                case .sparkles:
                    lay(star(at: mark.at, outer: mark.r, inner: mark.r * 0.24, points: 4, turn: mark.turn), colour, in: ctx)
                    lay(star(at: mark.at, outer: mark.r * 0.46, inner: mark.r * 0.11, points: 4, turn: mark.turn),
                        lighter(recipe.effectColour, by: 0.75), in: ctx)
                case .stars:
                    lay(star(at: mark.at, outer: mark.r, inner: mark.r * 0.45, points: 5, turn: mark.turn), colour, in: ctx)
                    lay(star(at: mark.at, outer: mark.r * 0.45, inner: mark.r * 0.2, points: 5, turn: mark.turn),
                        lighter(recipe.effectColour, by: 0.6), in: ctx)
                }
            }
        }

        // The die-cut edge: everything drawn, as white, grown outward, under the drawing. (Not for neon — its
        // glow is its edge.)
        guard style != .neon, let drawn = art.cgImage else { return art }
        let source = CIImage(cgImage: drawn)
        let none = CIVector(x: 0, y: 0, z: 0, w: 0)
        let silhouette = source.applyingFilter("CIColorMatrix", parameters: [
            "inputRVector": none, "inputGVector": none, "inputBVector": none,
            "inputAVector": CIVector(x: 0, y: 0, z: 0, w: 1), "inputBiasVector": CIVector(x: 1, y: 1, z: 1, w: 0)])
        let grown = silhouette.applyingFilter("CIMorphologyMaximum", parameters: [kCIInputRadiusKey: Double(width * 0.011)])
        let whole = source.composited(over: grown).cropped(to: source.extent)
        guard let made = context.createCGImage(whole, from: source.extent, format: .RGBA8,
                                               colorSpace: CGColorSpace(name: CGColorSpace.sRGB)) else { return art }
        return UIImage(cgImage: made)
    }

    /// How much narrower (as a part of the photo's width) the sticker is placed without its effects, so that the
    /// words stay the size they were.
    static func plainRatio(_ recipe: StickerRecipe) -> CGFloat {
        guard recipe.effect != .none, let plain = render(recipe, width: 400, effects: false),
              let full = render(recipe, width: 400, effects: true), full.size.width > 0 else { return 1 }
        return min(1, max(0.05, plain.size.width / full.size.width))
    }

    // MARK: My Stickers

    private nonisolated(unsafe) static let small = NSCache<NSString, UIImage>()

    /// A small picture of a recipe for a picker's tile (kept once made).
    static func thumbnail(_ recipe: StickerRecipe, effects: Bool) -> UIImage {
        let key = "\(recipe.id.uuidString)|\(effects)" as NSString
        if let ready = small.object(forKey: key) { return ready }
        let made = render(recipe, width: 420, effects: effects) ?? UIImage()
        small.setObject(made, forKey: key)
        return made
    }

    private static var file: URL? {
        guard let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first else { return nil }
        try? FileManager.default.createDirectory(at: base, withIntermediateDirectories: true)
        return base.appendingPathComponent("myStickers.json")
    }

    /// The recipes kept, newest first.
    static func mine() -> [StickerRecipe] {
        guard let file, let data = try? Data(contentsOf: file) else { return [] }
        return (try? JSONDecoder().decode([StickerRecipe].self, from: data)) ?? []
    }

    private static func keep(_ recipes: [StickerRecipe]) {
        guard let file, let data = try? JSONEncoder().encode(recipes) else { return }
        try? data.write(to: file, options: .atomic)
    }

    /// Keeps a recipe as one of My Stickers (in place of one with the same id).
    static func save(_ recipe: StickerRecipe) {
        guard recipe.hasWords else { return }
        keep([recipe] + mine().filter { $0.id != recipe.id })
    }

    static func remove(_ id: UUID) {
        keep(mine().filter { $0.id != id })
    }

    /// Whether a recipe's words hold every word asked for (the pickers' search, read the same way as the packs').
    static func matches(_ recipe: StickerRecipe, _ query: String) -> Bool {
        func plain(_ text: String) -> String {
            let folded = text.folding(options: [.diacriticInsensitive, .caseInsensitive], locale: nil).lowercased()
            return String(folded.map { $0.isLetter || $0.isNumber ? $0 : " " })
        }
        let words = plain(recipe.text) + " " + plain(recipe.text.replacingOccurrences(of: "'", with: "")) + " my sticker own text"
        let asked = plain(query).split(separator: " ")
        return !asked.isEmpty && asked.allSatisfy { words.contains($0) }
    }
}

/// The sticker maker: type the words, choose how they look, and the sticker itself is the preview.
struct StickerMakerView: View {
    /// The finished recipe, to go on the photo.
    let onAdd: (StickerRecipe) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var recipe = StickerRecipe()
    @State private var preview: UIImage?
    @State private var keep = true
    @FocusState private var typing: Bool

    private func colour(_ path: WritableKeyPath<StickerRecipe, String>) -> Binding<Color> {
        Binding(get: { Color(uiColor: StickerMaker.uiColor(recipe[keyPath: path])) },
                set: { recipe[keyPath: path] = StickerMaker.hex(UIColor($0)) })
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    ZStack {
                        RoundedRectangle(cornerRadius: 14).fill(Color(white: 0.32))
                        if let preview {
                            Image(uiImage: preview).resizable().scaledToFit().padding(10)
                        } else {
                            Text(recipe.hasWords ? "…" : "Type your words below").foregroundStyle(.secondary)
                        }
                    }
                    .frame(height: 190)
                    .listRowInsets(EdgeInsets())
                }
                Section("Words") {
                    TextField("What it says", text: $recipe.text, axis: .vertical)
                        .lineLimit(1...4)
                        .focused($typing)
                }
                Section("Look") {
                    Picker("Font", selection: $recipe.font) {
                        ForEach(StickerMaker.fonts) { Text($0.label).tag($0.name) }
                    }
                    Picker("Style", selection: $recipe.style) {
                        ForEach(StickerRecipe.Style.allCases) { Text($0.label).tag($0) }
                    }
                    ColorPicker("Colour", selection: colour(\.colour), supportsOpacity: false)
                    if recipe.style.usesSecondColour {
                        ColorPicker("Second colour", selection: colour(\.colour2), supportsOpacity: false)
                    }
                }
                Section("Effects") {
                    Picker("Effects", selection: $recipe.effect) {
                        ForEach(StickerRecipe.Effect.allCases) { Text($0.label).tag($0) }
                    }
                    .pickerStyle(.segmented)
                    if recipe.effect != .none {
                        ColorPicker("Effects colour", selection: colour(\.effectColour), supportsOpacity: false)
                    }
                }
                Section {
                    Toggle("Keep in My Stickers", isOn: $keep)
                } footer: {
                    Text("Kept stickers are in the sticker pickers under Mine, and found by their search.")
                }
            }
            .navigationTitle("Make a Sticker")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Add") {
                        var made = recipe
                        made.made = Date()
                        if keep { StickerMaker.save(made) }
                        onAdd(made)
                        dismiss()
                    }
                    .disabled(!recipe.hasWords)
                }
            }
            .task(id: recipe) {
                // (a moment's wait, so typing doesn't draw a sticker per letter; a change cancels this task)
                try? await Task.sleep(for: .milliseconds(160))
                guard !Task.isCancelled else { return }
                let now = recipe
                let drawn = await Task.detached(priority: .userInitiated) {
                    StickerMaker.render(now, width: 720).flatMap { $0.pngData() }
                }.value
                guard !Task.isCancelled else { return }
                preview = drawn.flatMap { UIImage(data: $0) }
            }
            .onAppear { typing = true }
        }
    }
}
