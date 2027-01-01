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
    // Body — Videoza's own (`VZShapeExtra` draws them; the photo editor has no such sliders): up is narrower /
    // flatter / slimmer.
    var shoulders = 0.0, tummy = 0.0, thighs = 0.0, calves = 0.0
    // Face
    var head = 0.0, forehead = 0.0, eyes = 0.0, nose = 0.0, ears = 0.0, chin = 0.0, lips = 0.0, smile = 0.0
    /// Videoza's own: the lower face drawn in (up) or let out — "slim face".
    var jaw = 0.0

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
        ("shoulders", \.shoulders), ("tummy", \.tummy), ("thighs", \.thighs), ("calves", \.calves), ("jaw", \.jaw),
    ]
    var hasBody: Bool {
        [slim, waist, hips, butt, legs, height, arms, breasts, ankles, feet, neck, torso,
         shoulders, tummy, thighs, calves].contains { $0 != 0 }
    }
    var hasFace: Bool { [head, forehead, eyes, nose, ears, chin, lips, smile, jaw].contains { $0 != 0 } }
    /// Whether any of Videoza's own shaping values is set (the ones the photo editor's warp doesn't know).
    var hasExtra: Bool { shoulders != 0 || tummy != 0 || thighs != 0 || calves != 0 || jaw != 0 }

    /// A ready-made body, to start from: every body value is replaced (the face is left alone).
    nonisolated struct Preset: Identifiable, Sendable {
        let id: String
        let title: String
        let values: [String: Double]
    }

    static let presets: [Preset] = [
        Preset(id: "none", title: "As shot", values: [:]),
        Preset(id: "slim", title: "Slimmer", values: ["slim": 0.35, "waist": 0.3, "tummy": 0.3, "arms": 0.25, "thighs": 0.25, "legs": 0.2]),
        Preset(id: "hourglass", title: "Hourglass", values: ["waist": 0.55, "tummy": 0.25, "hips": -0.3, "butt": 0.25, "breasts": 0.25, "shoulders": 0.1]),
        Preset(id: "tall", title: "Taller", values: ["height": 0.45, "legs": 0.2, "neck": 0.2, "calves": 0.15]),
        Preset(id: "athletic", title: "Athletic", values: ["waist": 0.3, "tummy": 0.4, "shoulders": -0.25, "arms": -0.1, "thighs": 0.15]),
        Preset(id: "curvy", title: "Curvier", values: ["waist": 0.35, "hips": -0.45, "butt": 0.45, "breasts": 0.4, "thighs": -0.15]),
        Preset(id: "petite", title: "Petite", values: ["slim": 0.25, "shoulders": 0.3, "arms": 0.3, "thighs": 0.3, "calves": 0.25, "ankles": 0.3]),
    ]

    /// `preset` put on at `strength` (0…1.5): every body value set, the face's kept.
    func applying(_ preset: Preset, strength: Double = 1) -> VZShape {
        var out = self
        for k in Self.body { out[keyPath: k.keyPath] = 0 }
        out.feet = 0
        for (name, path) in Self.fields { if let v = preset.values[name] { out[keyPath: path] = max(-1, min(1, v * strength)) } }
        return out
    }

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
        VZKnob(id: "tummy", title: "Tummy", symbol: "circle.bottomhalf.filled.inverse", keyPath: \.tummy, low: "fuller", high: "flatter"),
        VZKnob(id: "shoulders", title: "Shoulders", symbol: "arrow.left.and.right", keyPath: \.shoulders, low: "wider", high: "narrower"),
        VZKnob(id: "thighs", title: "Thighs", symbol: "figure.walk.motion", keyPath: \.thighs, low: "thicker", high: "slimmer"),
        VZKnob(id: "calves", title: "Calves", symbol: "figure.run", keyPath: \.calves, low: "thicker", high: "slimmer"),
        VZKnob(id: "feet", title: "Feet", symbol: "shoeprints.fill", keyPath: \.feet, low: "smaller", high: "bigger"),
        VZKnob(id: "head", title: "Head", symbol: "face.smiling", keyPath: \.head, low: "smaller", high: "bigger"),
    ]

    static let face: [VZKnob<VZShape>] = [
        VZKnob(id: "jaw", title: "Slim face", symbol: "face.dashed", keyPath: \.jaw, low: "fuller", high: "slimmer"),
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
    // Videoza's own (drawn by `VZMakeupExtra`), each 0…1:
    /// Foundation: the skin's patchiness evened out (its texture kept).
    var foundation = 0.0
    /// Contour: shade under the cheekbones and along the jaw.
    var contour = 0.0
    /// Highlighter: light on the cheekbones, the bridge of the nose and the cupid's bow.
    var highlight = 0.0
    /// Gloss: a shine on the lips.
    var gloss = 0.0
    /// Brighter eyes: the whites cleared, the iris given a little life.
    var eyeBright = 0.0

    init() {}

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: VEDynamicKey.self)
        let d = VZMakeup()
        lips = VECoding.get(c, "lips", 0.0); lipsColor = VECoding.get(c, "lipsColor", d.lipsColor)
        blush = VECoding.get(c, "blush", 0.0); blushColor = VECoding.get(c, "blushColor", d.blushColor)
        eyeshadow = VECoding.get(c, "eyeshadow", 0.0); eyeshadowColor = VECoding.get(c, "eyeshadowColor", d.eyeshadowColor)
        eyeliner = VECoding.get(c, "eyeliner", 0.0); lashes = VECoding.get(c, "lashes", 0.0); brows = VECoding.get(c, "brows", 0.0)
        freckles = VECoding.get(c, "freckles", 0); strength = VECoding.get(c, "strength", 1.0)
        foundation = VECoding.get(c, "foundation", 0.0); contour = VECoding.get(c, "contour", 0.0)
        highlight = VECoding.get(c, "highlight", 0.0); gloss = VECoding.get(c, "gloss", 0.0); eyeBright = VECoding.get(c, "eyeBright", 0.0)
    }

    /// Nothing of the photo editor's makeup is on.
    var classicIsZero: Bool {
        lips == 0 && blush == 0 && eyeshadow == 0 && eyeliner == 0 && lashes == 0 && brows == 0 && freckles == 0
    }
    var extraIsZero: Bool { foundation == 0 && contour == 0 && highlight == 0 && gloss == 0 && eyeBright == 0 }
    var isZero: Bool { classicIsZero && extraIsZero }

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
        look("glam", "Glam") { $0.foundation = 0.5; $0.contour = 0.5; $0.highlight = 0.55; $0.lips = 0.7; $0.lipsColor = VZColor(0.74, 0.16, 0.26); $0.gloss = 0.5; $0.eyeshadow = 0.5; $0.eyeshadowColor = VZColor(0.46, 0.30, 0.22); $0.eyeliner = 0.6; $0.lashes = 0.7; $0.brows = 0.35; $0.eyeBright = 0.4 },
        look("dewy", "Dewy") { $0.foundation = 0.4; $0.highlight = 0.7; $0.blush = 0.3; $0.lips = 0.3; $0.lipsColor = VZColor(0.86, 0.46, 0.50); $0.gloss = 0.7; $0.eyeBright = 0.3 },
        look("sculpted", "Sculpted") { $0.foundation = 0.45; $0.contour = 0.75; $0.highlight = 0.4; $0.brows = 0.4; $0.lips = 0.4; $0.lipsColor = VZColor(0.66, 0.34, 0.32); $0.lashes = 0.4 },
        look("nomakeup", "No-makeup") { $0.foundation = 0.35; $0.eyeBright = 0.35; $0.lashes = 0.2; $0.brows = 0.15; $0.lips = 0.2; $0.lipsColor = VZColor(0.80, 0.45, 0.45); $0.gloss = 0.2 },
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
    /// Highlights: a second colour laid in toward the ends of the hair (an ombré), 0…1.
    var streak = 0.0
    var streakColor = VZColor(0.92, 0.80, 0.52)
    /// Shine: the hair's own light parts lifted, 0…1.
    var shine = 0.0
    /// Under-eye: the shadow below the eyes lightened, 0…1.
    var underEye = 0.0

    var isZero: Bool { smooth == 0 && tone == 0 && teeth == 0 && hair == 0 && streak == 0 && shine == 0 && underEye == 0 }
    var touchesHair: Bool { hair > 0 || streak > 0 || shine > 0 }

    init() {}

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: VEDynamicKey.self)
        smooth = VECoding.get(c, "smooth", 0.0); tone = VECoding.get(c, "tone", 0.0); teeth = VECoding.get(c, "teeth", 0.0)
        hair = VECoding.get(c, "hair", 0.0); hairColor = VECoding.get(c, "hairColor", VZColor(0.55, 0.27, 0.07))
        streak = VECoding.get(c, "streak", 0.0); streakColor = VECoding.get(c, "streakColor", VZColor(0.92, 0.80, 0.52))
        shine = VECoding.get(c, "shine", 0.0); underEye = VECoding.get(c, "underEye", 0.0)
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
    /// How blurred, 0.01…1. On the fine scale (`blurCurve` 2) the low end is *barely* out of focus — the
    /// softness of a lens a stop or two open — and each step up is a little more; the top is as blurred as ever.
    var blur = 0.5
    /// Which scale `blur` is on: 2, the fine one (Jan 2027), or 1, the first one (a straight line with a floor,
    /// whose lowest setting was already plainly blurred). A clip saved before the fine scale keeps 1, so it
    /// looks as it did, until its slider is next moved.
    var blurCurve = 2
    var color = VZColor(0, 0.7, 0.25)
    /// With `kind == "filter"`: the look (a `VEFilterCatalog` id) put on what is behind the people — they stay
    /// as shot — and how much of it (0…1).
    var filter = "mono"
    var filterAmount = 1.0
    var isOff: Bool { kind == "none" }

    /// The blur's radius (a Gaussian's sigma) in pixels of a picture whose longer side is `side` — a part of
    /// the picture's size, so the preview's small copy and the export's full frame look alike.
    func blurSigma(side: Double) -> Double {
        let b = max(0, min(1, blur))
        if blurCurve < 2 { return 2 + b * 0.045 * side }
        // A curve, not a line: most of the slider's travel is spent on the gentle end.
        return side * 0.05 * pow(b, 2.2)
    }

    /// Named places on the fine scale.
    static let blurSteps: [(name: String, blur: Double)] = [
        ("Barely", 0.12), ("Soft", 0.28), ("Medium", 0.5), ("Strong", 0.75), ("Most", 1.0),
    ]

    init() {}

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: VEDynamicKey.self)
        kind = VECoding.get(c, "kind", "none"); blur = VECoding.get(c, "blur", 0.5)
        blurCurve = VECoding.get(c, "blurCurve", 1)
        if kind != "blur" { blurCurve = 2 }            // (no blur was in use: nothing to keep the old scale for)
        color = VECoding.get(c, "color", VZColor(0, 0.7, 0.25))
        filter = VECoding.get(c, "filter", "mono"); filterAmount = VECoding.get(c, "filterAmount", 1.0)
    }
}

// MARK: - Camera angle

/// **The camera turned after the fact.** A camera that only *turns* — up or down, left or right, or rolls — sees
/// the same scene through a different window, and what it would have seen can be worked out exactly from the
/// frame alone: no guessing, nothing made up (it is the one change of viewpoint a flat picture allows; moving
/// the camera *sideways* would need to know how far away everything is). So a clip shot looking down at someone
/// can be levelled, verticals that lean can be stood up, a horizon straightened.
///
/// The picture's middle is kept where it is, so what changes is the perspective: which lines lean, what looks
/// nearer. The turned picture no longer fills its frame — its corners swing in — so it is enlarged just enough
/// to cover (`cover`), plus or minus the person's own `zoom`.
nonisolated struct VZCamera: Codable, Equatable, Sendable {
    /// Degrees. `tilt` up (+) / down (−); `pan` right (+) / left (−); `roll` clockwise (+).
    var tilt = 0.0, pan = 0.0, roll = 0.0
    /// −0.3…0.6: further in (+) or out (−, showing the empty corners) than just covering the frame.
    var zoom = 0.0
    var isOff: Bool { tilt == 0 && pan == 0 && roll == 0 && zoom == 0 }

    static let most = 25.0          // degrees either way for tilt and pan
    static let mostRoll = 20.0

    init() {}

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: VEDynamicKey.self)
        tilt = VECoding.get(c, "tilt", 0.0); pan = VECoding.get(c, "pan", 0.0); roll = VECoding.get(c, "roll", 0.0)
        zoom = VECoding.get(c, "zoom", 0.0)
    }

    static let presets: [(name: String, tilt: Double, pan: Double)] = [
        ("As shot", 0, 0), ("Level (shot from above)", 10, 0), ("From below", -8, 0), ("Turn left", 0, -10), ("Turn right", 0, 10),
    ]

    /// Where the frame's four corners go — top left, top right, bottom right, bottom left, as points with the
    /// frame's centre at (0, 0), x to the right and **y up**, in the frame's own pixels (`width` × `height`).
    /// The lens is taken to be an ordinary one (about 63° across the longer side).
    func corners(width w: Double, height h: Double) -> [CGPoint] {
        let f = 0.82 * max(w, h)
        let t = tilt * .pi / 180, p = pan * .pi / 180, r = -roll * .pi / 180
        func turned(_ x: Double, _ y: Double) -> CGPoint {
            // Ry(pan) then Rx(tilt) then Rz(roll), on the ray (x, y, f) through the corner.
            let x1 = x * cos(p) - f * sin(p), z1 = x * sin(p) + f * cos(p)
            let y2 = y * cos(t) - z1 * sin(t), z2 = y * sin(t) + z1 * cos(t)
            let x3 = x1 * cos(r) - y2 * sin(r), y3 = x1 * sin(r) + y2 * cos(r)
            let z = max(0.05 * f, z2)                       // (never behind the camera at these angles)
            return CGPoint(x: f * x3 / z, y: f * y3 / z)
        }
        // The middle of the picture is kept in the middle of the frame (a turn alone slides the whole picture
        // away — a 12° tilt by a third of its height — which would leave little of it to show): what is left is
        // the change of *perspective*, which is what the tool is for.
        let mid = turned(0, 0)
        return [turned(-w / 2, h / 2), turned(w / 2, h / 2), turned(w / 2, -h / 2), turned(-w / 2, -h / 2)]
            .map { CGPoint(x: $0.x - mid.x, y: $0.y - mid.y) }
    }

    /// How much of its own size the frame keeps inside the turned picture, 0…1: the largest copy of the frame
    /// (same shape, same centre) that the quadrilateral `corners` still covers. Enlarging the turned picture by
    /// 1 / this fills the frame.
    static func cover(_ quad: [CGPoint], width w: Double, height h: Double) -> Double {
        guard quad.count == 4 else { return 1 }
        func inside(_ p: CGPoint) -> Bool {
            // The corners run clockwise with y up (top left → top right → bottom right → bottom left): a point
            // inside is on the right of every side.
            for i in 0..<4 {
                let a = quad[i], b = quad[(i + 1) % 4]
                let cross = Double(b.x - a.x) * Double(p.y - a.y) - Double(b.y - a.y) * Double(p.x - a.x)
                if cross > 1e-9 { return false }
            }
            return true
        }
        func fits(_ k: Double) -> Bool {
            let x = k * w / 2, y = k * h / 2
            return inside(CGPoint(x: -x, y: y)) && inside(CGPoint(x: x, y: y)) && inside(CGPoint(x: x, y: -y)) && inside(CGPoint(x: -x, y: -y))
        }
        if fits(1) { return 1 }
        var low = 0.05, high = 1.0
        guard fits(low) else { return low }
        for _ in 0..<24 { let mid = (low + high) / 2; if fits(mid) { low = mid } else { high = mid } }
        return low
    }

    /// The enlargement that goes with the turn: just enough to cover, then the person's zoom.
    func scale(width w: Double, height h: Double) -> Double {
        (1 / VZCamera.cover(corners(width: w, height: h), width: w, height: h)) * (1 + max(-0.3, min(0.6, zoom)))
    }
}

// MARK: - Removing something from the picture

/// A place in a clip's picture that is painted out — a sign, a bin, a mark on a wall, a logo — on every frame.
///
/// What goes in its place (`VZEraseRender`, on the graphics chip, in the video's own light so HDR stays HDR):
/// - `"near"`: the picture from just beside it (`from`: which side; `reach`: how far), its brightness and colour
///   eased to match what surrounds the hole — real texture, steady from frame to frame;
/// - `"smooth"`: the surroundings flowed in — right for plain walls, sky, skin; soft on anything with detail.
///
/// Its place is in fractions of the clip's own frame (as shot, before crop), from the top left. With a `track`
/// it follows the thing it covers: the places it was found at, by the source's own time.
nonisolated struct VZEraseRegion: Codable, Equatable, Sendable, Identifiable {
    var id: String = UUID().uuidString
    /// Centre and size, fractions of the frame (0…1, y from the top).
    var x = 0.5, y = 0.5, w = 0.18, h = 0.18
    /// "round" | "box"
    var shape = "round"
    /// "near" | "smooth"
    var fill = "near"
    /// "auto" | "left" | "right" | "up" | "down"
    var from = "auto"
    /// How far away the fill is taken from, in the region's own sizes (1 = right beside it).
    var reach = 1.15
    /// The soft edge, as a part of the region's smaller side (0.05…0.6).
    var feather = 0.3
    /// Where the region was found, by source time (microseconds), in order. Empty: it stays where it is.
    var track: [VZTrackPoint] = []

    init() {}

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: VEDynamicKey.self)
        id = VECoding.get(c, "id", UUID().uuidString)
        x = VECoding.get(c, "x", 0.5); y = VECoding.get(c, "y", 0.5); w = VECoding.get(c, "w", 0.18); h = VECoding.get(c, "h", 0.18)
        shape = VECoding.get(c, "shape", "round"); fill = VECoding.get(c, "fill", "near"); from = VECoding.get(c, "from", "auto")
        reach = VECoding.get(c, "reach", 1.15); feather = VECoding.get(c, "feather", 0.3)
        track = VECoding.get(c, "track", [])
    }

    /// The centre at `time` of the source: along the track when there is one (held at its ends), else where
    /// the region was put.
    func center(at time: VETime) -> (x: Double, y: Double) {
        guard let first = track.first, let last = track.last else { return (x, y) }
        if time <= first.t { return (first.x, first.y) }
        if time >= last.t { return (last.x, last.y) }
        var low = 0, high = track.count - 1
        while high - low > 1 { let mid = (low + high) / 2; if track[mid].t <= time { low = mid } else { high = mid } }
        let a = track[low], b = track[high]
        let k = b.t > a.t ? Double(time - a.t) / Double(b.t - a.t) : 0
        return (a.x + (b.x - a.x) * k, a.y + (b.y - a.y) * k)
    }

    /// Where the region is on the whole: its own place, or the middle of where it goes. The side an "auto"
    /// fill comes from is chosen from this once — chosen frame by frame it would swap sides as a followed
    /// region crossed the middle of the picture, and the fill would jump.
    var anchor: (x: Double, y: Double) {
        guard !track.isEmpty else { return (x, y) }
        let n = Double(track.count)
        return (track.reduce(0) { $0 + $1.x } / n, track.reduce(0) { $0 + $1.y } / n)
    }

    /// Which way the fill is taken from, as a unit step (x right, y **down**): the side asked for, or — on
    /// "auto" — the side with the most picture beside the region (so the fill never comes from off the frame).
    func direction(centerX cx: Double, centerY cy: Double) -> (dx: Double, dy: Double) {
        switch from {
        case "left": return (-1, 0)
        case "right": return (1, 0)
        case "up": return (0, -1)
        case "down": return (0, 1)
        default:
            // Room on each side, in region sizes.
            let room = [(cx - w / 2) / max(0.001, w), (1 - cx - w / 2) / max(0.001, w), (cy - h / 2) / max(0.001, h), (1 - cy - h / 2) / max(0.001, h)]
            let best = room.enumerated().max { $0.element < $1.element }?.offset ?? 0
            return [(-1, 0), (1, 0), (0, -1), (0, 1)][best]
        }
    }
}

/// One place a followed region was found at.
nonisolated struct VZTrackPoint: Codable, Equatable, Sendable {
    var t: VETime
    var x: Double
    var y: Double
    init(t: VETime, x: Double, y: Double) { self.t = t; self.x = x; self.y = y }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: VEDynamicKey.self)
        t = VECoding.get(c, "t", 0); x = VECoding.get(c, "x", 0.5); y = VECoding.get(c, "y", 0.5)
    }
}

// MARK: - Sound

nonisolated extension VEAudioClip {
    /// Videoza: the sound starts again when it ends, for as long as the video lasts (kept in `extra`, so the
    /// built-in editor's documents and older builds are untouched by it).
    var loops: Bool {
        get { extra["loop"] == .bool(true) }
        set { if newValue { extra["loop"] = .bool(true) } else { extra["loop"] = nil } }
    }
}

/// How long an export is likely to take — a guess from how fast this iPhone has exported before
/// (`VZExportPace`), and from rules of thumb until it has.
nonisolated enum VZExportGuess {
    /// Seconds to export `seconds` of video: megapixels per frame × frames ÷ the megapixels this iPhone gets
    /// through each second.
    static func seconds(video seconds: Double, width: Int, height: Int, frameRate: Int, retouched: Bool, hdr: Bool,
                        measured: Double?) -> Double {
        let megapixels = Double(max(1, width * height)) / 1_000_000
        let work = megapixels * Double(max(1, frameRate)) * max(0, seconds)
        // Megapixels a second. Unmeasured: a recent iPhone manages roughly 1080p at three times real speed
        // plain (2.07 MP × 30 × 3), a third of that with a retouch looking at every frame, and a little less in HDR.
        var pace = measured ?? (retouched ? 60.0 : 185.0)
        if measured == nil, hdr { pace *= 0.8 }
        return work / max(1, pace) + 2          // (two seconds of setting up and finishing)
    }

    /// "about 40 seconds", "about 3 minutes" — rounded the way a person would say it.
    static func words(_ s: Double) -> String {
        if s < 10 { return "a few seconds" }
        if s < 90 { return "about \(Int((s / 5).rounded()) * 5) seconds" }
        let m = s / 60
        if m < 10 { return "about \(Int(m.rounded())) minute\(Int(m.rounded()) == 1 ? "" : "s")" }
        if m < 90 { return "about \(Int((m / 5).rounded()) * 5) minutes" }
        return "about \(String(format: "%.1f", m / 60)) hours"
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
    var camera = VZCamera()
    var erase: [VZEraseRegion] = []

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
        camera = VECoding.get(c, "camera", VZCamera())
        erase = VECoding.get(c, "erase", [])
    }

    var isIdentity: Bool { self == VZClipFX() }
    /// Whether a frame has to be looked at (faces, bodies, the person's outline) before it can be drawn.
    var needsAnalysis: Bool { !shape.isZero || !makeup.isZero || !skin.isZero || !backdrop.isOff }
    /// (A slimmer neck is measured from the chin, which the face gives.)
    var needsFace: Bool {
        shape.hasFace || shape.neck != 0 || !makeup.isZero || skin.smooth > 0 || skin.teeth > 0 || skin.touchesHair || skin.underEye > 0
    }
    var needsBody: Bool { shape.hasBody }
    var needsPerson: Bool { !backdrop.isOff || skin.touchesHair || skin.tone != 0 }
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
    /// The videos a clip plays backwards: each needs its reversed copy (`VZReverser`) — the ids of the
    /// media, each once, in the order their clips come.
    var reversedSources: [String] {
        var seen = Set<String>()
        return tracks.main.filter { $0.reversed && $0.kind == .video }.map(\.mediaId).filter { seen.insert($0).inserted }
    }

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
