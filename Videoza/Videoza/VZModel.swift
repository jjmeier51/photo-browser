import Foundation
import CoreGraphics

/// What Videoza adds to the editor's document (the engine in `Engine/` is the one from Photo Browser's
/// built-in video editor — `PhotoBrowser/VideoEditor`, forked Dec 31, 2026 — and its `project.json` is still
/// that format). Everything here is **additive**:
///
/// - a clip's looks and corrections are one object, `VEClip.fx` (`"vz"` in the file): colour adjustments,
///   retouch (face, body, makeup, skin, hair), contort points, lens correction, background;
/// - text and stickers are `VETracks.vzOverlays`: items with a start, a length and a place on the canvas.
///
/// Videoza keeps its projects in its own folder (`Videoza/Projects`), apart from Photo Browser's built-in
/// editor's; the two read the same format but never the same files.
///
/// All of these are plain values (`nonisolated`, `Sendable`): the compositor reads them on its render queue.

/// One slider of a tool: its name, its symbol, the value it moves and how far.
nonisolated struct VZKnob<Root>: Identifiable, @unchecked Sendable {
    let id: String
    let title: String
    let symbol: String
    let keyPath: WritableKeyPath<Root, Double>
    var range: ClosedRange<Double> = -1...1
    /// What each end of the slider does, in a word ("smaller" / "bigger") — shown under it, so nobody has to
    /// try a slider to learn which way is which. Empty: nothing shown.
    var low = ""
    var high = ""
}

// MARK: - Colour

/// The Adjust tool's sliders. Every one is −1…1 with 0 = untouched (sharpen, vignette and fade are 0…1).
nonisolated struct VZAdjust: Codable, Equatable, Sendable {
    var exposure = 0.0
    var brightness = 0.0
    var contrast = 0.0
    var saturation = 0.0
    var vibrance = 0.0
    var highlights = 0.0
    var shadows = 0.0
    var temperature = 0.0
    var tint = 0.0
    var hue = 0.0
    var sharpen = 0.0
    var vignette = 0.0
    var fade = 0.0
    /// Noise reduction, 0…1 ("Enhance" turns a little on).
    var denoise = 0.0

    var isIdentity: Bool { self == VZAdjust() }

    init() {}

    /// Lenient, like every type in this file: a value this build doesn't know is passed over and one it
    /// expects but doesn't find is at rest — so a document from an older or a newer build opens with
    /// everything else intact. (A synthesized decoder would refuse the whole struct for one missing key.)
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: VEDynamicKey.self)
        for (name, path) in Self.fields { self[keyPath: path] = VECoding.get(c, name, 0.0) }
    }

    /// Every value by the name it is saved under (the property's own).
    nonisolated(unsafe) static let fields: [(String, WritableKeyPath<VZAdjust, Double>)] = [
        ("exposure", \.exposure), ("brightness", \.brightness), ("contrast", \.contrast), ("saturation", \.saturation),
        ("vibrance", \.vibrance), ("highlights", \.highlights), ("shadows", \.shadows), ("temperature", \.temperature),
        ("tint", \.tint), ("hue", \.hue), ("sharpen", \.sharpen), ("vignette", \.vignette), ("fade", \.fade), ("denoise", \.denoise),
    ]

    /// The sliders, in the order the tool shows them (CapCut's Adjust order, near enough).
    static let sliders: [VZKnob<VZAdjust>] = [
        VZKnob(id: "brightness", title: "Brightness", symbol: "sun.max", keyPath: \.brightness, range: -1...1),
        VZKnob(id: "contrast", title: "Contrast", symbol: "circle.lefthalf.filled", keyPath: \.contrast, range: -1...1),
        VZKnob(id: "saturation", title: "Saturation", symbol: "drop", keyPath: \.saturation, range: -1...1),
        VZKnob(id: "exposure", title: "Exposure", symbol: "plusminus.circle", keyPath: \.exposure, range: -1...1),
        VZKnob(id: "sharpen", title: "Sharpen", symbol: "triangle", keyPath: \.sharpen, range: 0...1),
        VZKnob(id: "highlights", title: "Highlights", symbol: "sun.max.fill", keyPath: \.highlights, range: -1...1),
        VZKnob(id: "shadows", title: "Shadows", symbol: "moon", keyPath: \.shadows, range: -1...1),
        VZKnob(id: "temperature", title: "Temp", symbol: "thermometer.medium", keyPath: \.temperature, range: -1...1),
        VZKnob(id: "tint", title: "Tint", symbol: "eyedropper", keyPath: \.tint, range: -1...1),
        VZKnob(id: "vibrance", title: "Vibrance", symbol: "sparkles", keyPath: \.vibrance, range: -1...1),
        VZKnob(id: "hue", title: "Hue", symbol: "paintpalette", keyPath: \.hue, range: -1...1),
        VZKnob(id: "fade", title: "Fade", symbol: "cloud.fog", keyPath: \.fade, range: 0...1),
        VZKnob(id: "vignette", title: "Vignette", symbol: "circle.dashed", keyPath: \.vignette, range: 0...1),
        VZKnob(id: "denoise", title: "Denoise", symbol: "waveform.path", keyPath: \.denoise, range: 0...1),
    ]
}

// MARK: - Retouch

/// Face and body shaping — the photo editor's `BodyShape`, field for field (each −1…1; 0 = untouched), kept as
/// Videoza's own value so the document's coding never leans on a main-actor type. `VZRetouchRender` hands it to
/// the photo editor's own warp (`BodyWarp.field`), frame by frame.
///
/// Which way is which (the sliders say so under themselves, `VZKnob.low` / `.high`): for the **sizes** — eyes,
/// nose, lips, ears, head, chest, butt — up is bigger and down is smaller; for the **slimming** ones — slim,
/// waist, hips, legs, arms, neck, ankles — up is slimmer. One value differs from the photo editor's: there a
/// positive `nose` makes the nose *smaller*; here `nose` is its size like the others, and `VZRetouchRender`
/// turns it round when it hands the shape over.
nonisolated struct VZShape: Codable, Equatable, Sendable {
    // Body
    var slim = 0.0, waist = 0.0, hips = 0.0, butt = 0.0, legs = 0.0, height = 0.0, arms = 0.0
    var breasts = 0.0, ankles = 0.0, feet = 0.0, neck = 0.0, torso = 0.0
    // Face
    var head = 0.0, forehead = 0.0, eyes = 0.0, nose = 0.0, ears = 0.0, chin = 0.0, lips = 0.0, smile = 0.0

    var isZero: Bool { self == VZShape() }

    init() {}

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: VEDynamicKey.self)
        for (name, path) in Self.fields { self[keyPath: path] = VECoding.get(c, name, 0.0) }
    }

    nonisolated(unsafe) static let fields: [(String, WritableKeyPath<VZShape, Double>)] = [
        ("slim", \.slim), ("waist", \.waist), ("hips", \.hips), ("butt", \.butt), ("legs", \.legs), ("height", \.height),
        ("arms", \.arms), ("breasts", \.breasts), ("ankles", \.ankles), ("feet", \.feet), ("neck", \.neck), ("torso", \.torso),
        ("head", \.head), ("forehead", \.forehead), ("eyes", \.eyes), ("nose", \.nose), ("ears", \.ears), ("chin", \.chin),
        ("lips", \.lips), ("smile", \.smile),
    ]
    var hasBody: Bool {
        [slim, waist, hips, butt, legs, height, arms, breasts, ankles, feet, neck, torso].contains { $0 != 0 }
    }
    var hasFace: Bool { [head, forehead, eyes, nose, ears, chin, lips, smile].contains { $0 != 0 } }

    static let body: [VZKnob<VZShape>] = [
        VZKnob(id: "slim", title: "Slim", symbol: "figure.stand", keyPath: \.slim, low: "wider", high: "slimmer"),
        VZKnob(id: "waist", title: "Waist", symbol: "arrow.right.and.line.vertical.and.arrow.left", keyPath: \.waist, low: "wider", high: "narrower"),
        VZKnob(id: "legs", title: "Long legs", symbol: "arrow.up.and.down", keyPath: \.height, low: "shorter", high: "longer"),
        VZKnob(id: "slimlegs", title: "Slim legs", symbol: "figure.walk", keyPath: \.legs, low: "thicker", high: "slimmer"),
        VZKnob(id: "arms", title: "Slim arms", symbol: "figure.arms.open", keyPath: \.arms, low: "thicker", high: "slimmer"),
        VZKnob(id: "neck", title: "Slim neck", symbol: "person.bust", keyPath: \.neck, range: 0...1, high: "slimmer"),
        VZKnob(id: "ankles", title: "Slim ankles", symbol: "shoe", keyPath: \.ankles, range: 0...1, high: "slimmer"),
        VZKnob(id: "hips", title: "Hips", symbol: "oval", keyPath: \.hips, low: "wider", high: "narrower"),
        VZKnob(id: "butt", title: "Butt", symbol: "circle.bottomhalf.filled", keyPath: \.butt, low: "smaller", high: "bigger"),
        VZKnob(id: "breasts", title: "Chest", symbol: "circle.grid.2x1", keyPath: \.breasts, low: "smaller", high: "bigger"),
        VZKnob(id: "torso", title: "Torso", symbol: "rectangle.portrait", keyPath: \.torso, range: 0...1, high: "shorter"),
        VZKnob(id: "head", title: "Head", symbol: "face.smiling", keyPath: \.head, low: "smaller", high: "bigger"),
    ]

    static let face: [VZKnob<VZShape>] = [
        VZKnob(id: "eyes", title: "Eye size", symbol: "eye", keyPath: \.eyes, low: "smaller", high: "bigger"),
        VZKnob(id: "nose", title: "Nose size", symbol: "nose", keyPath: \.nose, low: "smaller", high: "bigger"),
        VZKnob(id: "lips", title: "Lip size", symbol: "mouth", keyPath: \.lips, low: "smaller", high: "bigger"),
        VZKnob(id: "smile", title: "Smile", symbol: "face.smiling", keyPath: \.smile, low: "less", high: "more"),
        VZKnob(id: "chin", title: "Chin", symbol: "arrow.down.to.line", keyPath: \.chin, low: "shorter", high: "longer"),
        VZKnob(id: "forehead", title: "Forehead", symbol: "arrow.up.to.line", keyPath: \.forehead, low: "lower", high: "higher"),
        VZKnob(id: "ears", title: "Ears", symbol: "ear", keyPath: \.ears, low: "smaller", high: "bigger"),
    ]
}

/// A colour, 0…1 each.
nonisolated struct VZColor: Codable, Equatable, Sendable, Hashable {
    var r: Double, g: Double, b: Double
    init(_ r: Double, _ g: Double, _ b: Double) { self.r = r; self.g = g; self.b = b }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: VEDynamicKey.self)
        r = VECoding.get(c, "r", 0.0); g = VECoding.get(c, "g", 0.0); b = VECoding.get(c, "b", 0.0)
    }
    var hex: String { String(format: "#%02X%02X%02X", Int(r * 255), Int(g * 255), Int(b * 255)) }
}

/// Makeup — the photo editor's `MakeupRecipe` (lips, blush, eyeshadow, liner, lashes, brows, freckles), drawn
/// from the face's landmarks on every frame.
nonisolated struct VZMakeup: Codable, Equatable, Sendable {
    var lips = 0.0
    var lipsColor = VZColor(0.80, 0.12, 0.24)
    var blush = 0.0
    var blushColor = VZColor(0.94, 0.42, 0.46)
    var eyeshadow = 0.0
    var eyeshadowColor = VZColor(0.52, 0.30, 0.42)
    var eyeliner = 0.0
    var lashes = 0.0
    var brows = 0.0
    var freckles = 0
    var strength = 1.0

    init() {}

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: VEDynamicKey.self)
        let d = VZMakeup()
        lips = VECoding.get(c, "lips", 0.0); lipsColor = VECoding.get(c, "lipsColor", d.lipsColor)
        blush = VECoding.get(c, "blush", 0.0); blushColor = VECoding.get(c, "blushColor", d.blushColor)
        eyeshadow = VECoding.get(c, "eyeshadow", 0.0); eyeshadowColor = VECoding.get(c, "eyeshadowColor", d.eyeshadowColor)
        eyeliner = VECoding.get(c, "eyeliner", 0.0); lashes = VECoding.get(c, "lashes", 0.0); brows = VECoding.get(c, "brows", 0.0)
        freckles = VECoding.get(c, "freckles", 0); strength = VECoding.get(c, "strength", 1.0)
    }

    var isZero: Bool {
        lips == 0 && blush == 0 && eyeshadow == 0 && eyeliner == 0 && lashes == 0 && brows == 0 && freckles == 0
    }

    nonisolated struct Look: Identifiable, Sendable {
        let id: String
        let title: String
        let makeup: VZMakeup
    }

    private static func look(_ id: String, _ title: String, _ edit: (inout VZMakeup) -> Void) -> Look {
        var m = VZMakeup()
        edit(&m)
        return Look(id: id, title: title, makeup: m)
    }

    /// Ready-made looks; the sliders fine-tune from there.
    static let looks: [Look] = [
        look("none", "None") { _ in },
        look("natural", "Natural") { $0.lips = 0.35; $0.lipsColor = VZColor(0.78, 0.36, 0.40); $0.blush = 0.3; $0.lashes = 0.3; $0.brows = 0.2 },
        look("rosy", "Rosy") { $0.lips = 0.55; $0.lipsColor = VZColor(0.86, 0.32, 0.46); $0.blush = 0.55; $0.eyeshadow = 0.25; $0.eyeshadowColor = VZColor(0.80, 0.50, 0.58); $0.lashes = 0.4 },
        look("classic", "Classic red") { $0.lips = 0.8; $0.lipsColor = VZColor(0.80, 0.10, 0.18); $0.eyeliner = 0.5; $0.lashes = 0.6; $0.brows = 0.3; $0.blush = 0.2 },
        look("smoky", "Smoky") { $0.eyeshadow = 0.7; $0.eyeshadowColor = VZColor(0.20, 0.18, 0.22); $0.eyeliner = 0.8; $0.lashes = 0.8; $0.lips = 0.45; $0.lipsColor = VZColor(0.62, 0.28, 0.30); $0.brows = 0.4 },
        look("berry", "Berry") { $0.lips = 0.75; $0.lipsColor = VZColor(0.52, 0.10, 0.30); $0.eyeshadow = 0.4; $0.eyeshadowColor = VZColor(0.46, 0.26, 0.42); $0.blush = 0.35; $0.lashes = 0.5 },
        look("peach", "Peach") { $0.lips = 0.5; $0.lipsColor = VZColor(0.92, 0.50, 0.40); $0.blush = 0.5; $0.blushColor = VZColor(0.98, 0.62, 0.48); $0.eyeshadow = 0.3; $0.eyeshadowColor = VZColor(0.85, 0.60, 0.45); $0.lashes = 0.3 },
        look("freckled", "Freckles") { $0.freckles = 3; $0.lips = 0.3; $0.lipsColor = VZColor(0.80, 0.42, 0.42); $0.blush = 0.35 },
    ]
}

/// Skin and hair: smoothing and tone for the skin, a colour for the hair.
nonisolated struct VZSkin: Codable, Equatable, Sendable {
    /// Skin smoothing, 0…1.
    var smooth = 0.0
    /// Pale ↔ tan, −1…1 (the photo editor's Skin tone).
    var tone = 0.0
    /// Teeth whitening, 0…1.
    var teeth = 0.0
    /// Hair colour: how much of `hairColor` is laid in, 0…1.
    var hair = 0.0
    var hairColor = VZColor(0.55, 0.27, 0.07)

    var isZero: Bool { smooth == 0 && tone == 0 && teeth == 0 && hair == 0 }

    init() {}

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: VEDynamicKey.self)
        smooth = VECoding.get(c, "smooth", 0.0); tone = VECoding.get(c, "tone", 0.0); teeth = VECoding.get(c, "teeth", 0.0)
        hair = VECoding.get(c, "hair", 0.0); hairColor = VECoding.get(c, "hairColor", VZColor(0.55, 0.27, 0.07))
    }

    static let hairColors: [(name: String, color: VZColor)] = [
        ("Black", VZColor(0.05, 0.05, 0.06)), ("Dark brown", VZColor(0.24, 0.15, 0.10)), ("Brown", VZColor(0.42, 0.26, 0.15)),
        ("Chestnut", VZColor(0.55, 0.27, 0.07)), ("Auburn", VZColor(0.60, 0.20, 0.10)), ("Red", VZColor(0.78, 0.16, 0.10)),
        ("Copper", VZColor(0.80, 0.42, 0.16)), ("Blonde", VZColor(0.92, 0.80, 0.52)), ("Platinum", VZColor(0.93, 0.91, 0.84)),
        ("Silver", VZColor(0.72, 0.74, 0.78)), ("Pink", VZColor(0.95, 0.50, 0.70)), ("Purple", VZColor(0.52, 0.30, 0.78)),
        ("Blue", VZColor(0.20, 0.42, 0.88)), ("Teal", VZColor(0.10, 0.62, 0.62)), ("Green", VZColor(0.24, 0.66, 0.34)),
    ]
}

/// One contort point: a place on the picture that bulges, pinches or twirls.
nonisolated struct VZWarpPoint: Codable, Equatable, Sendable, Identifiable {
    var id: String = UUID().uuidString
    /// "bulge" | "pinch" | "twirl"
    var kind = "bulge"
    /// Centre, as fractions of the picture (0…1, from the top left).
    var x = 0.5, y = 0.5
    /// Radius, as a fraction of the picture's shorter side.
    var radius = 0.25
    /// 0…1.
    var strength = 0.5

    init() {}

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: VEDynamicKey.self)
        id = VECoding.get(c, "id", UUID().uuidString); kind = VECoding.get(c, "kind", "bulge")
        x = VECoding.get(c, "x", 0.5); y = VECoding.get(c, "y", 0.5)
        radius = VECoding.get(c, "radius", 0.25); strength = VECoding.get(c, "strength", 0.5)
    }
}

/// Lens correction (de-fisheye): how strongly the barrel distortion of an action camera or an ultra-wide lens
/// is straightened, and how far the picture is zoomed in to hide the curved edges that straightening leaves.
nonisolated struct VZLens: Codable, Equatable, Sendable {
    /// 0 = off … 1 = a full fisheye straightened.
    var amount = 0.0
    /// Zoom: above 0 crops further in; below 0 (to −0.5) shows more of the edges, where empty corners can appear.
    var zoom = 0.0
    var isOff: Bool { amount == 0 }

    init() {}

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: VEDynamicKey.self)
        amount = VECoding.get(c, "amount", 0.0); zoom = VECoding.get(c, "zoom", 0.0)
    }

    static let presets: [(name: String, amount: Double)] = [
        ("Off", 0), ("Phone 0.5×", 0.18), ("Action wide", 0.42), ("Action superview", 0.6), ("Fisheye", 0.85),
    ]
}

/// What stands behind the people in a clip: untouched, blurred, replaced by a colour, or given a look of its
/// own (a filter on the background only). The people are found in every frame (Vision's person segmentation).
nonisolated struct VZBackdrop: Codable, Equatable, Sendable {
    /// "none" | "blur" | "color" | "filter"
    var kind = "none"
    var blur = 0.5
    var color = VZColor(0, 0.7, 0.25)
    /// With `kind == "filter"`: the look (a `VEFilterCatalog` id) put on what is behind the people — they stay
    /// as shot — and how much of it (0…1).
    var filter = "mono"
    var filterAmount = 1.0
    var isOff: Bool { kind == "none" }

    init() {}

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: VEDynamicKey.self)
        kind = VECoding.get(c, "kind", "none"); blur = VECoding.get(c, "blur", 0.5)
        color = VECoding.get(c, "color", VZColor(0, 0.7, 0.25))
        filter = VECoding.get(c, "filter", "mono"); filterAmount = VECoding.get(c, "filterAmount", 1.0)
    }
}

/// Everything Videoza adds to one clip (`VEClip.fx`, `"vz"` in the document).
nonisolated struct VZClipFX: Codable, Equatable, Sendable {
    var adjust = VZAdjust()
    var shape = VZShape()
    var makeup = VZMakeup()
    var skin = VZSkin()
    var warps: [VZWarpPoint] = []
    var lens = VZLens()
    var backdrop = VZBackdrop()

    init() {}

    /// Lenient: a document written by a later build (a field this one lacks) or an earlier one (a field missing)
    /// still opens.
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: VEDynamicKey.self)
        adjust = VECoding.get(c, "adjust", VZAdjust())
        shape = VECoding.get(c, "shape", VZShape())
        makeup = VECoding.get(c, "makeup", VZMakeup())
        skin = VECoding.get(c, "skin", VZSkin())
        warps = VECoding.get(c, "warps", [])
        lens = VECoding.get(c, "lens", VZLens())
        backdrop = VECoding.get(c, "backdrop", VZBackdrop())
    }

    var isIdentity: Bool { self == VZClipFX() }
    /// Whether a frame has to be looked at (faces, bodies, the person's outline) before it can be drawn.
    var needsAnalysis: Bool { !shape.isZero || !makeup.isZero || !skin.isZero || !backdrop.isOff }
    /// (A slimmer neck is measured from the chin, which the face gives.)
    var needsFace: Bool { shape.hasFace || shape.neck != 0 || !makeup.isZero || skin.smooth > 0 || skin.teeth > 0 || skin.hair > 0 }
    var needsBody: Bool { shape.hasBody }
    var needsPerson: Bool { !backdrop.isOff || skin.hair > 0 || skin.tone != 0 }
}

// MARK: - Text and stickers

/// A piece of text or a sticker on the canvas for a stretch of the video. Its place is a `VETransform` — the
/// same arithmetic as a clip's (fit the canvas, then scale, turn and move), so the on-canvas handles that move a
/// clip move an overlay too.
nonisolated struct VZOverlay: Codable, Equatable, Sendable, Identifiable {
    nonisolated enum Kind: String, Codable, Sendable { case text, sticker }

    var id: String = UUID().uuidString
    var kind: Kind
    var start: VETime = 0
    var duration: VETime = 3 * VETimeUtil.second
    var transform = VETransform()
    var opacity = 1.0
    /// "none" | "fade" | "pop" | "slide" — how it arrives and leaves.
    var animIn = "fade"
    var animOut = "fade"

    // Text
    var text = ""
    var font = "Helvetica Neue"
    var color = "#FFFFFF"
    var bold = true
    var italic = false
    /// A `TextEffect` raw value (the photo editor's text effects).
    var effect = "plain"
    /// A Snapchat-style caption: white words on a dark bar right across the picture.
    var snap = false

    // Sticker
    /// A pack sticker's key (`ChristmasArt.sticker`), or nil.
    var stickerKey: String?
    /// With its hearts / stars / sparkles (pack stickers that have them).
    var effects = true
    /// One of the person's own stickers (`StickerMaker`), as its recipe's JSON.
    var recipe: String?
    /// A picture of the person's own, package-relative (`media/…`).
    var imagePath: String?

    var end: VETime { start + duration }
    var label: String {
        switch kind {
        case .text: return text.isEmpty ? "Text" : text
        case .sticker: return stickerKey ?? (recipe != nil ? "My sticker" : "Picture")
        }
    }

    init(kind: Kind) { self.kind = kind }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: VEDynamicKey.self)
        id = VECoding.get(c, "id", UUID().uuidString)
        kind = VECoding.get(c, "kind", Kind.text)
        start = VECoding.get(c, "start", 0)
        duration = VECoding.get(c, "duration", 3 * VETimeUtil.second)
        transform = VECoding.get(c, "transform", VETransform())
        opacity = VECoding.get(c, "opacity", 1.0)
        animIn = VECoding.get(c, "animIn", "fade"); animOut = VECoding.get(c, "animOut", "fade")
        text = VECoding.get(c, "text", ""); font = VECoding.get(c, "font", "Helvetica Neue")
        color = VECoding.get(c, "color", "#FFFFFF")
        bold = VECoding.get(c, "bold", true); italic = VECoding.get(c, "italic", false)
        effect = VECoding.get(c, "effect", "plain"); snap = VECoding.get(c, "snap", false)
        stickerKey = VECoding.opt(c, "stickerKey"); effects = VECoding.get(c, "effects", true)
        recipe = VECoding.opt(c, "recipe"); imagePath = VECoding.opt(c, "imagePath")
    }

    /// What its picture depends on — the cache key of the rendered image.
    var imageKey: String {
        switch kind {
        case .text: return "t|\(text)|\(font)|\(color)|\(bold)|\(italic)|\(effect)|\(snap)"
        case .sticker: return "s|\(stickerKey ?? "")|\(effects)|\(recipe ?? "")|\(imagePath ?? "")"
        }
    }

    /// Which row of the strip under the timeline each overlay sits on, so that no two on the same row are on
    /// screen at once: taken in order of start, each goes on the first row that is free by then. With more
    /// overlapping at one moment than there are rows, the extra ones share the last row (and may cover one
    /// another there — the alternative is a strip that pushes the timeline off the screen).
    static func rows(_ overlays: [VZOverlay], most: Int = 4) -> [String: Int] {
        var ends: [VETime] = []
        var out: [String: Int] = [:]
        for o in overlays.sorted(by: { $0.start != $1.start ? $0.start < $1.start : $0.id < $1.id }) {
            if let free = ends.firstIndex(where: { $0 <= o.start }) {
                ends[free] = o.end
                out[o.id] = free
            } else if ends.count < max(1, most) {
                ends.append(o.end)
                out[o.id] = ends.count - 1
            } else {
                out[o.id] = ends.count - 1
                ends[ends.count - 1] = max(ends[ends.count - 1], o.end)
            }
        }
        return out
    }

    /// Opacity at `t` (composition time, microseconds): its own, shaped by the way it arrives and leaves.
    func opacity(at t: VETime) -> Double {
        guard t >= start, t < end else { return 0 }
        let ramp = min(VETime(0.35 * Double(VETimeUtil.second)), duration / 3)
        var k = 1.0
        if animIn != "none", ramp > 0, t - start < ramp { k = Double(t - start) / Double(ramp) }
        if animOut != "none", ramp > 0, end - t < ramp { k = min(k, Double(end - t) / Double(ramp)) }
        return opacity * max(0, min(1, k))
    }

    /// Scale and vertical offset (as a fraction of the canvas's height) the animation adds at `t`.
    func motion(at t: VETime) -> (scale: Double, dy: Double) {
        guard t >= start, t < end else { return (1, 0) }
        let ramp = min(VETime(0.35 * Double(VETimeUtil.second)), duration / 3)
        guard ramp > 0 else { return (1, 0) }
        var scale = 1.0, dy = 0.0
        if t - start < ramp {
            let k = 1 - Double(t - start) / Double(ramp)            // 1 → 0 as it arrives
            if animIn == "pop" { scale = 1 - 0.4 * k * k }
            if animIn == "slide" { dy = -0.12 * k * k }
        } else if end - t < ramp {
            let k = 1 - Double(end - t) / Double(ramp)              // 0 → 1 as it leaves
            if animOut == "pop" { scale = 1 - 0.4 * k * k }
            if animOut == "slide" { dy = -0.12 * k * k }
        }
        return (scale, dy)
    }
}

// MARK: - The preview's short cut (see `VZLive`)

/// What a clip looks like, apart from where it sits in time — everything the compositor can be handed afresh
/// for a frame it has already been asked for.
nonisolated struct VZLiveLook: Sendable, Equatable {
    var fx: VZClipFX?
    var filter: VEFilter?
    var opacity: Double
    var transform: VETransform
    var crop: VECrop
    /// nil: as the composition was built (a background picture's path is found at build time).
    var background: VEBackground?
}

/// What a preview composition was built from. While this is unchanged, nothing needs rebuilding.
nonisolated struct VZBuildKey: Equatable, Sendable {
    var structure: VEProject
    var proxies: Bool
    var size: CGSize
}

nonisolated extension VEProject {
    /// The project with every look taken out: two projects that are equal here differ only in things the
    /// preview can be shown without rebuilding its composition (see `VZLive`).
    var vzStructure: VEProject {
        var p = self
        p.modifiedAt = .distantPast
        p.name = ""
        p.cover = VECover()
        p.extra = [:]
        for i in p.tracks.main.indices {
            p.tracks.main[i].fx = nil
            p.tracks.main[i].filter = nil
            p.tracks.main[i].opacity = 1
            p.tracks.main[i].transform = VETransform()
            p.tracks.main[i].crop = VECrop()
            if p.tracks.main[i].background.kind != "image" { p.tracks.main[i].background = VEBackground() }
        }
        p.tracks.vzOverlays = []
        return p
    }

    /// Every main clip's look (see `VZLive`).
    var vzLooks: [String: VZLiveLook] {
        var out: [String: VZLiveLook] = [:]
        for c in tracks.main {
            let fx = c.fx.flatMap { $0.isIdentity ? nil : $0 }
            out[c.id] = VZLiveLook(fx: fx, filter: c.filter, opacity: c.opacity, transform: c.transform, crop: c.crop,
                                   background: c.background.kind == "image" ? nil : c.background)
        }
        return out
    }
}
