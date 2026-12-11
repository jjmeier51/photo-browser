import UIKit
import CoreImage
import CoreText

/// On-device text rendering for the editor's Text tool. A `TextRender.image(...)` call rasterizes a string
/// with a chosen font, color, bold/italic style and one of 20 styled effects (glow, fire, gold, … and five
/// Christmas ones: candy cane, red & green, holly, snowy, Noel) into a
/// transparent UIImage. The image is then placed/scaled/rotated like a sticker and composited by the
/// pipeline, so text inherits the same metadata-preserving, HDR-aware save path.
enum TextEffect: String, CaseIterable, Identifiable {
    case plain, shadow, glow, outline, neon, fire, ice, gold, chrome, rainbow, threeD, sticker, retro, bubble, emboss
    case candyCane, christmas, holly, snowy, noel
    var id: String { rawValue }
    var label: String {
        switch self {
        case .plain: return "Plain";   case .shadow: return "Shadow"; case .glow: return "Glow"
        case .outline: return "Outline"; case .neon: return "Neon";   case .fire: return "Fire"
        case .ice: return "Ice";       case .gold: return "Gold";     case .chrome: return "Chrome"
        case .rainbow: return "Rainbow"; case .threeD: return "3D";   case .sticker: return "Sticker"
        case .retro: return "Retro";   case .bubble: return "Bubble"; case .emboss: return "Emboss"
        case .candyCane: return "Candy Cane"; case .christmas: return "Red & Green"; case .holly: return "Holly"
        case .snowy: return "Snowy";   case .noel: return "Noel"
        }
    }
    /// The five Christmas effects, for the festive row of the Text panel.
    static let festive: [TextEffect] = [.candyCane, .christmas, .holly, .snowy, .noel]
}

/// Snapchat's classic caption: white words, centred, in Public Sans (the open face that stands in for Snapchat's own
/// caption font — bundled in `Fonts/`, registered with the festive fonts), on a see-through black bar right across the
/// photo. Everything is a part of the photo's **width**, as Snapchat's is of the screen's: words about 18 pt on a
/// 390-pt screen, the bar a line of them plus 8 pt above and below, black at 60 %. Long words wrap and the bar grows a
/// line at a time. The same numbers draw it on the Mac (`mac/photo_text.py`, `SNAP_*`) — keep the two in step.
enum SnapCaption {
    static let textSize: CGFloat = 0.046     // the words' size
    static let pad: CGFloat = 0.021          // bar above and below the words
    static let margin: CGFloat = 0.035       // space kept at each side before a line wraps
    static let bar: CGFloat = 0.6            // the bar's black, how solid
    static let fontName = "PublicSans-Regular"

    static func font(width: CGFloat) -> UIFont {
        _ = TextRender.festiveReady                          // Public Sans is registered with the festive fonts
        let size = max(2, textSize * width)
        return UIFont(name: fontName, size: size) ?? UIFont(name: "HelveticaNeue", size: size)
            ?? UIFont.systemFont(ofSize: size)
    }

    /// The caption's bar for a photo `width` pixels wide, `width` × its own height (nil for no width). An empty
    /// caption is a bar one line high (so it shows while the words are being typed); the save leaves those out.
    /// Standard range, like the pack stickers: on an HDR photo its white is ordinary white.
    static func image(text: String, width: CGFloat) -> UIImage? {
        guard width >= 10 else { return nil }
        let para = NSMutableParagraphStyle()
        para.alignment = .center
        para.lineBreakMode = .byWordWrapping
        let words = NSAttributedString(string: text.isEmpty ? " " : text,
                                       attributes: [.font: font(width: width), .foregroundColor: UIColor.white,
                                                    .paragraphStyle: para])
        let room = width * (1 - 2 * margin)
        let options: NSStringDrawingOptions = [.usesLineFragmentOrigin, .usesFontLeading]
        let textHeight = ceil(words.boundingRect(with: CGSize(width: room, height: .greatestFiniteMagnitude),
                                                 options: options, context: nil).height)
        let height = ceil(textHeight + 2 * pad * width)
        let format = UIGraphicsImageRendererFormat.default()
        format.opaque = false
        format.scale = 1
        format.preferredRange = .standard
        return UIGraphicsImageRenderer(size: CGSize(width: width, height: height), format: format).image { ctx in
            UIColor.black.withAlphaComponent(bar).setFill()
            ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
            words.draw(with: CGRect(x: width * margin, y: pad * width, width: room, height: textHeight),
                       options: options, context: nil)
        }
    }
}

enum TextRender {
    /// 50 fonts offered in the picker. `font(...)` falls back to the system font if a name is unavailable.
    static let fonts: [String] = [
        "Helvetica Neue", "Avenir Next", "Avenir", "Futura", "Gill Sans", "Georgia", "Times New Roman",
        "Palatino", "Baskerville", "Didot", "Bodoni 72", "Cochin", "Hoefler Text", "Optima", "Marker Felt",
        "Chalkboard SE", "Chalkduster", "Noteworthy", "Bradley Hand", "Snell Roundhand", "Zapfino",
        "Savoye LET", "American Typewriter", "Courier New", "Menlo", "Copperplate", "Papyrus", "Trattatello",
        "Party LET", "Academy Engraved LET", "Arial", "Arial Rounded MT Bold", "Verdana", "Trebuchet MS",
        "Charter", "Iowan Old Style", "Seravek", "Superclarendon", "Rockwell", "Phosphate", "SignPainter",
        "Avenir Next Condensed", "Helvetica", "Courier", "Damascus", "Kefa", "Euphemia UCAS",
        "Khmer Sangam MN", "Tamil Sangam MN", "PingFang SC",
    ]

    /// Festive fonts that come with the app (`PhotoBrowser/Fonts/*.ttf`, open-licensed — the licences are
    /// beside them): the name the picker shows → the font's own (PostScript) name. iOS has no Christmas
    /// typefaces of its own, so these are registered with the system when the Text tool is first used.
    struct FestiveFont: Identifiable {
        let label: String
        let name: String
        var id: String { label }
    }

    static let festiveFonts: [FestiveFont] = [
        FestiveFont(label: "Mountains of Christmas", name: "MountainsofChristmas-Regular"),
        FestiveFont(label: "Festive", name: "Festive-Regular"),
        FestiveFont(label: "Great Vibes", name: "GreatVibes-Regular"),
        FestiveFont(label: "Berkshire Swash", name: "BerkshireSwash-Regular"),
        FestiveFont(label: "Emilys Candy", name: "EmilysCandy-Regular"),
        FestiveFont(label: "Snowburst One", name: "SnowburstOne-Regular"),
        FestiveFont(label: "Fredericka the Great", name: "FrederickatheGreat-Regular"),
        FestiveFont(label: "Henny Penny", name: "HennyPenny-Regular"),
        FestiveFont(label: "Cinzel Decorative", name: "CinzelDecorative-Regular"),
        FestiveFont(label: "Spicy Rice", name: "SpicyRice-Regular"),
        FestiveFont(label: "Sacramento", name: "Sacramento-Regular"),
        FestiveFont(label: "Kaushan Script", name: "KaushanScript-Regular"),
        FestiveFont(label: "Codystar", name: "Codystar"),
        FestiveFont(label: "Rye", name: "Rye-Regular"),
        FestiveFont(label: "UnifrakturMaguntia", name: "UnifrakturMaguntia"),
        FestiveFont(label: "Pacifico", name: "Pacifico-Regular"),
        FestiveFont(label: "Lobster", name: "Lobster-Regular"),
        FestiveFont(label: "Parisienne", name: "Parisienne-Regular"),
        FestiveFont(label: "Pinyon Script", name: "PinyonScript-Regular"),
        FestiveFont(label: "Almendra Display", name: "AlmendraDisplay-Regular"),
        FestiveFont(label: "Eagle Lake", name: "EagleLake-Regular"),
        FestiveFont(label: "Mystery Quest", name: "MysteryQuest"),
    ]

    /// Registers the bundled fonts with the system, once (reading this is what does it). True when at least
    /// one was found — the festive names fall back to the system font otherwise.
    static let festiveReady: Bool = {
        var urls: [URL] = Bundle.main.urls(forResourcesWithExtension: "ttf", subdirectory: nil) ?? []
        urls += Bundle.main.urls(forResourcesWithExtension: "ttf", subdirectory: "Fonts") ?? []
        for url in urls {
            _ = CTFontManagerRegisterFontsForURL(url as CFURL, .process, nil)   // (already registered: a harmless error)
        }
        return !urls.isEmpty
    }()

    /// The name to hand `UIFont(name:)` / `Font.custom` for a name the picker shows.
    static func fontName(for label: String) -> String {
        festiveFonts.first { $0.label == label }?.name ?? label
    }

    /// A ready-made piece of Christmas text: the words, and the font, colour and effect they're set in.
    struct Festive: Identifiable {
        let phrase: String
        let font: String
        let red: Double, green: Double, blue: Double
        let effect: TextEffect
        var bold = false
        var id: String { phrase }
    }

    static let festiveTexts: [Festive] = [
        Festive(phrase: "Merry Christmas", font: "Mountains of Christmas", red: 0.84, green: 0.16, blue: 0.22, effect: .sticker, bold: true),
        Festive(phrase: "Happy Holidays", font: "Great Vibes", red: 0.95, green: 0.76, blue: 0.31, effect: .gold),
        Festive(phrase: "Ho Ho Ho!", font: "Spicy Rice", red: 0.84, green: 0.16, blue: 0.22, effect: .candyCane),
        Festive(phrase: "Let It Snow", font: "Snowburst One", red: 1, green: 1, blue: 1, effect: .snowy),
        Festive(phrase: "Joy to the World", font: "Berkshire Swash", red: 0.12, green: 0.54, blue: 0.30, effect: .holly),
        Festive(phrase: "Season's Greetings", font: "Cinzel Decorative", red: 0.95, green: 0.76, blue: 0.31, effect: .noel),
        Festive(phrase: "Merry & Bright", font: "Emilys Candy", red: 0.84, green: 0.16, blue: 0.22, effect: .christmas),
        Festive(phrase: "Feliz Navidad", font: "Pacifico", red: 0.84, green: 0.16, blue: 0.22, effect: .sticker),
        Festive(phrase: "Noël", font: "Pinyon Script", red: 0.95, green: 0.76, blue: 0.31, effect: .noel),
        Festive(phrase: "Peace on Earth", font: "Parisienne", red: 1, green: 1, blue: 1, effect: .glow),
        Festive(phrase: "Believe", font: "Festive", red: 0.95, green: 0.76, blue: 0.31, effect: .gold),
        Festive(phrase: "Naughty or Nice?", font: "Henny Penny", red: 0.12, green: 0.54, blue: 0.30, effect: .christmas),
        Festive(phrase: "Baby It's Cold Outside", font: "Fredericka the Great", red: 0.75, green: 0.90, blue: 0.98, effect: .ice),
        Festive(phrase: "Santa's Favorite", font: "Lobster", red: 0.84, green: 0.16, blue: 0.22, effect: .bubble),
        Festive(phrase: "Dear Santa…", font: "Sacramento", red: 0.84, green: 0.16, blue: 0.22, effect: .shadow),
        Festive(phrase: "Winter Wonderland", font: "Kaushan Script", red: 1, green: 1, blue: 1, effect: .snowy),
        Festive(phrase: "Fa La La La La", font: "Mystery Quest", red: 0.12, green: 0.54, blue: 0.30, effect: .holly),
        Festive(phrase: "Jingle All the Way", font: "Rye", red: 0.95, green: 0.76, blue: 0.31, effect: .noel),
        Festive(phrase: "'Tis the Season", font: "Eagle Lake", red: 0.84, green: 0.16, blue: 0.22, effect: .sticker),
        Festive(phrase: "Silent Night", font: "UnifrakturMaguntia", red: 1, green: 1, blue: 1, effect: .glow),
        Festive(phrase: "Under the Mistletoe", font: "Almendra Display", red: 0.12, green: 0.54, blue: 0.30, effect: .outline),
        Festive(phrase: "Twinkle Twinkle", font: "Codystar", red: 1, green: 0.91, blue: 0.54, effect: .neon),
        Festive(phrase: "Christmas 2026", font: "Mountains of Christmas", red: 0.84, green: 0.16, blue: 0.22, effect: .candyCane, bold: true),
        Festive(phrase: "Happy New Year", font: "Great Vibes", red: 0.95, green: 0.76, blue: 0.31, effect: .noel),
    ]

    static func font(name: String, size: CGFloat, bold: Bool, italic: Bool) -> UIFont {
        _ = festiveReady
        let base = UIFont(name: fontName(for: name), size: size) ?? UIFont(name: name, size: size)
            ?? UIFont.systemFont(ofSize: size)
        var traits: UIFontDescriptor.SymbolicTraits = []
        if bold { traits.insert(.traitBold) }
        if italic { traits.insert(.traitItalic) }
        if traits.isEmpty { return base }
        if let d = base.fontDescriptor.withSymbolicTraits(traits) { return UIFont(descriptor: d, size: size) }
        return base
    }

    /// Renders `string` to a transparent image. Drawn at a large fixed point size for crispness; the editor
    /// scales the result when placing it. Returns nil for an empty string.
    static func image(string: String, fontName: String, color: UIColor,
                      bold: Bool, italic: Bool, effect: TextEffect) -> UIImage? {
        let text = string.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return nil }
        let pt: CGFloat = 240
        let font = font(name: fontName, size: pt, bold: bold, italic: italic)
        let ns = text as NSString
        let textSize = ns.size(withAttributes: [.font: font])
        let pad = pt * 0.55                                  // room for glow / shadow / outline / 3D
        let canvas = CGSize(width: ceil(textSize.width + pad * 2),
                            height: ceil(textSize.height + pad * 2))
        guard canvas.width > 1, canvas.height > 1, canvas.width < 8000, canvas.height < 8000 else { return nil }
        let origin = CGPoint(x: (canvas.width - textSize.width) / 2, y: (canvas.height - textSize.height) / 2)
        let fmt = UIGraphicsImageRendererFormat.default(); fmt.opaque = false; fmt.scale = 1
        return UIGraphicsImageRenderer(size: canvas, format: fmt).image { rctx in
            draw(ns, font: font, color: color, effect: effect, origin: origin,
                 textSize: textSize, canvas: canvas, ctx: rctx.cgContext)
        }
    }

    // MARK: drawing

    private static func draw(_ ns: NSString, font: UIFont, color: UIColor, effect: TextEffect,
                             origin: CGPoint, textSize: CGSize, canvas: CGSize, ctx: CGContext) {
        func attrs(_ c: UIColor, stroke: (UIColor, CGFloat)? = nil) -> [NSAttributedString.Key: Any] {
            var a: [NSAttributedString.Key: Any] = [.font: font, .foregroundColor: c]
            if let (sc, w) = stroke { a[.strokeColor] = sc; a[.strokeWidth] = w }   // negative width = fill+stroke
            return a
        }
        func drawText(_ a: [NSAttributedString.Key: Any], at p: CGPoint) { ns.draw(at: p, withAttributes: a) }

        switch effect {
        case .plain:
            drawText(attrs(color), at: origin)

        case .shadow:
            ctx.saveGState()
            ctx.setShadow(offset: CGSize(width: font.pointSize * 0.05, height: font.pointSize * 0.05),
                          blur: font.pointSize * 0.10, color: UIColor.black.withAlphaComponent(0.6).cgColor)
            drawText(attrs(color), at: origin)
            ctx.restoreGState()

        case .glow:
            ctx.saveGState()
            for _ in 0..<2 {
                ctx.setShadow(offset: .zero, blur: font.pointSize * 0.22, color: color.cgColor)
                drawText(attrs(color), at: origin)
            }
            ctx.restoreGState()

        case .outline:
            drawText(attrs(color, stroke: (color.contrastingOutline, -6)), at: origin)

        case .neon:
            ctx.saveGState()
            for _ in 0..<3 {
                ctx.setShadow(offset: .zero, blur: font.pointSize * 0.28, color: color.cgColor)
                drawText(attrs(.white), at: origin)
            }
            ctx.restoreGState()
            drawText(attrs(.white), at: origin)

        case .fire:
            gradientText(ns, font: font, origin: origin, textSize: textSize, canvas: canvas, ctx: ctx,
                         colors: [UIColor(red: 1, green: 0.95, blue: 0.4, alpha: 1),
                                  UIColor(red: 1, green: 0.55, blue: 0.05, alpha: 1),
                                  UIColor(red: 0.8, green: 0.05, blue: 0.0, alpha: 1)],
                         vertical: true, glow: UIColor(red: 1, green: 0.4, blue: 0, alpha: 1))

        case .ice:
            gradientText(ns, font: font, origin: origin, textSize: textSize, canvas: canvas, ctx: ctx,
                         colors: [.white, UIColor(red: 0.7, green: 0.92, blue: 1, alpha: 1),
                                  UIColor(red: 0.2, green: 0.55, blue: 0.95, alpha: 1)],
                         vertical: true, glow: UIColor(red: 0.5, green: 0.8, blue: 1, alpha: 1))

        case .gold:
            gradientText(ns, font: font, origin: origin, textSize: textSize, canvas: canvas, ctx: ctx,
                         colors: [UIColor(red: 1, green: 0.92, blue: 0.55, alpha: 1),
                                  UIColor(red: 0.95, green: 0.74, blue: 0.25, alpha: 1),
                                  UIColor(red: 0.55, green: 0.40, blue: 0.05, alpha: 1)], vertical: true)

        case .chrome:
            gradientText(ns, font: font, origin: origin, textSize: textSize, canvas: canvas, ctx: ctx,
                         colors: [UIColor(white: 0.95, alpha: 1), UIColor(white: 0.55, alpha: 1),
                                  UIColor(white: 0.85, alpha: 1), UIColor(white: 0.35, alpha: 1)], vertical: true)

        case .rainbow:
            gradientText(ns, font: font, origin: origin, textSize: textSize, canvas: canvas, ctx: ctx,
                         colors: [.red, .orange, .yellow, .green, .blue, .purple], vertical: false)

        case .threeD:
            let depth = Int(font.pointSize * 0.06)
            let dark = color.darkened
            for i in stride(from: depth, through: 1, by: -1) {
                drawText(attrs(dark), at: CGPoint(x: origin.x + CGFloat(i), y: origin.y + CGFloat(i)))
            }
            drawText(attrs(color), at: origin)

        case .sticker:
            drawText(attrs(.white, stroke: (.white, 14)), at: origin)   // thick white halo
            drawText(attrs(color), at: origin)

        case .retro:
            drawText(attrs(UIColor.black), at: CGPoint(x: origin.x + font.pointSize * 0.06,
                                                       y: origin.y + font.pointSize * 0.06))
            drawText(attrs(color), at: origin)

        case .bubble:
            drawText(attrs(.white, stroke: (.black, 18)), at: origin)   // thick black outline (hollow)
            drawText(attrs(color, stroke: (.white, -7)), at: origin)    // colored fill + light edge

        case .emboss:
            drawText(attrs(UIColor.white.withAlphaComponent(0.7)),
                     at: CGPoint(x: origin.x - 1.5, y: origin.y - 1.5))
            drawText(attrs(UIColor.black.withAlphaComponent(0.5)),
                     at: CGPoint(x: origin.x + 1.5, y: origin.y + 1.5))
            drawText(attrs(color), at: origin)

        // The Christmas five. They bring their own colours (like Fire and Ice do).
        case .candyCane:
            stripedText(ns, font: font, origin: origin, textSize: textSize, canvas: canvas, ctx: ctx,
                        base: .white, stripe: Self.berry, outline: Self.darkBerry)

        case .christmas:
            drawText(attrs(.white, stroke: (.white, 14)), at: origin)               // a white halo, as on a sticker
            let letters = NSMutableAttributedString(string: ns as String, attributes: [.font: font])
            var index = 0, count = 0
            while index < ns.length {
                let r = ns.rangeOfComposedCharacterSequence(at: index)
                if !ns.substring(with: r).trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    letters.addAttribute(.foregroundColor, value: count % 2 == 0 ? Self.berry : Self.pine, range: r)
                    count += 1
                }
                index = r.location + max(1, r.length)
            }
            letters.draw(at: origin)

        case .holly:
            let depth = max(1, Int(font.pointSize * 0.05))
            for i in stride(from: depth, through: 1, by: -1) {
                drawText(attrs(Self.darkBerry), at: CGPoint(x: origin.x + CGFloat(i), y: origin.y + CGFloat(i)))
            }
            drawText(attrs(Self.pine, stroke: (.white, -3)), at: origin)

        case .snowy:
            let frost = UIColor(red: 0.45, green: 0.72, blue: 0.93, alpha: 1)
            ctx.saveGState()
            for _ in 0..<2 {
                ctx.setShadow(offset: .zero, blur: font.pointSize * 0.2, color: frost.cgColor)
                drawText(attrs(.white), at: origin)
            }
            ctx.restoreGState()
            drawText(attrs(.white, stroke: (frost, -3)), at: origin)

        case .noel:
            drawText(attrs(Self.darkBerry, stroke: (Self.darkBerry, 12)), at: origin)   // a deep red edge…
            gradientText(ns, font: font, origin: origin, textSize: textSize, canvas: canvas, ctx: ctx,   // …round gold
                         colors: [UIColor(red: 1, green: 0.94, blue: 0.62, alpha: 1),
                                  UIColor(red: 0.95, green: 0.76, blue: 0.31, alpha: 1),
                                  UIColor(red: 0.62, green: 0.45, blue: 0.08, alpha: 1)], vertical: true)
        }
    }

    private static let berry = UIColor(red: 0.84, green: 0.16, blue: 0.22, alpha: 1)
    private static let darkBerry = UIColor(red: 0.55, green: 0.08, blue: 0.12, alpha: 1)
    private static let pine = UIColor(red: 0.12, green: 0.54, blue: 0.30, alpha: 1)

    /// Letters in `base` with diagonal stripes of `stripe` — a candy cane — inside a thin `outline`. The
    /// glyphs are drawn into a sub-image and the stripes painted over them with `.sourceIn`, so they show
    /// only inside the letters (the way `gradientText` lays its gradient).
    private static func stripedText(_ ns: NSString, font: UIFont, origin: CGPoint, textSize: CGSize, canvas: CGSize,
                                    ctx: CGContext, base: UIColor, stripe: UIColor, outline: UIColor) {
        ns.draw(at: origin, withAttributes: [.font: font, .foregroundColor: outline,
                                             .strokeColor: outline, .strokeWidth: 9])
        let fmt = UIGraphicsImageRendererFormat.default(); fmt.opaque = false; fmt.scale = 1
        let striped = UIGraphicsImageRenderer(size: canvas, format: fmt).image { gc in
            let c = gc.cgContext
            ns.draw(at: origin, withAttributes: [.font: font, .foregroundColor: base])
            c.setBlendMode(.sourceIn)
            c.setFillColor(stripe.cgColor)
            let step = max(4, font.pointSize * 0.16)
            var x = origin.x - canvas.height
            while x < origin.x + textSize.width + canvas.height {
                c.move(to: CGPoint(x: x, y: canvas.height))
                c.addLine(to: CGPoint(x: x + step, y: canvas.height))
                c.addLine(to: CGPoint(x: x + step + canvas.height, y: 0))
                c.addLine(to: CGPoint(x: x + canvas.height, y: 0))
                c.closePath()
                c.fillPath()
                x += step * 2
            }
        }
        striped.draw(at: .zero)
    }

    /// Fills the text glyphs with a gradient. Draws the glyphs into a sub-image, then paints the gradient
    /// over them with `.sourceIn` so it only shows inside the letters — no manual masking/flipping. An
    /// optional soft glow is drawn behind first.
    private static func gradientText(_ ns: NSString, font: UIFont, origin: CGPoint, textSize: CGSize,
                                     canvas: CGSize, ctx: CGContext, colors: [UIColor],
                                     vertical: Bool, glow: UIColor? = nil) {
        if let glow {
            ctx.saveGState()
            ctx.setShadow(offset: .zero, blur: font.pointSize * 0.22, color: glow.cgColor)
            ns.draw(at: origin, withAttributes: [.font: font, .foregroundColor: glow])
            ctx.restoreGState()
        }
        guard let grad = CGGradient(colorsSpace: CGColorSpaceCreateDeviceRGB(),
                                    colors: colors.map { $0.cgColor } as CFArray, locations: nil) else {
            ns.draw(at: origin, withAttributes: [.font: font, .foregroundColor: colors.first ?? .white]); return
        }
        let fmt = UIGraphicsImageRendererFormat.default(); fmt.opaque = false; fmt.scale = 1
        let gimg = UIGraphicsImageRenderer(size: canvas, format: fmt).image { gc in
            let c = gc.cgContext
            ns.draw(at: origin, withAttributes: [.font: font, .foregroundColor: UIColor.white])
            c.setBlendMode(.sourceIn)
            let r = CGRect(x: origin.x, y: origin.y, width: textSize.width, height: textSize.height)
            if vertical {
                c.drawLinearGradient(grad, start: CGPoint(x: r.midX, y: r.minY), end: CGPoint(x: r.midX, y: r.maxY),
                                     options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
            } else {
                c.drawLinearGradient(grad, start: CGPoint(x: r.minX, y: r.midY), end: CGPoint(x: r.maxX, y: r.midY),
                                     options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
            }
        }
        gimg.draw(at: .zero)
    }
}

private extension UIColor {
    var darkened: UIColor {
        var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
        getRed(&r, green: &g, blue: &b, alpha: &a)
        return UIColor(red: r * 0.45, green: g * 0.45, blue: b * 0.45, alpha: a)
    }
    /// Black or white, whichever contrasts with this color (for outlines).
    var contrastingOutline: UIColor {
        var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
        getRed(&r, green: &g, blue: &b, alpha: &a)
        return (0.299 * r + 0.587 * g + 0.114 * b) > 0.6 ? .black : .white
    }
}
