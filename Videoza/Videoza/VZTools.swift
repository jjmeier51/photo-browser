import SwiftUI

/// Videoza's tool panels for a clip. Each opens in the editor's tool sheet (`VEToolSheet`), which gives it the
/// ✕ / ✓ row: everything done inside one panel is one undo step, and ✕ takes all of it back. So every control
/// here changes the document with `commit: false` and leaves the ending to the sheet.
enum VZTool: Equatable {
    case adjust, face, body, makeup, skin, contort, lens, backdrop, fade, overlay, camera, erase

    var title: String {
        switch self {
        case .adjust: return "Adjust"
        case .face: return "Face"
        case .body: return "Body"
        case .makeup: return "Makeup"
        case .skin: return "Skin & Hair"
        case .contort: return "Contort"
        case .lens: return "Lens Correction"
        case .backdrop: return "Background"
        case .fade: return "Fade"
        case .overlay: return "Text & Sticker"
        case .camera: return "Camera Angle"
        case .erase: return "Remove"
        }
    }

    /// The tools whose panel gets a Compare button: they change how the clip looks, not what is laid over it.
    var changesLook: Bool { self != .overlay && self != .fade }
}

struct VZToolPanel: View {
    let session: VEEditorSession
    let tool: VZTool

    var body: some View {
        Group {
            switch tool {
            case .adjust: VZAdjustPanel(session: session)
            case .face: VZShapePanel(session: session, knobs: VZShape.face, first: "eyes",
                                     note: "Eyes, nose and lips can each be made bigger or smaller. Follows the face found in each frame.")
            case .body: VZShapePanel(session: session, knobs: VZShape.body, first: "slim", looksFor: "body",
                                     note: "Arms, neck, ankles, legs and waist can each be slimmed. Follows the body found in each frame; the background stays still.")
            case .makeup: VZMakeupPanel(session: session)
            case .skin: VZSkinPanel(session: session)
            case .contort: VZContortPanel(session: session)
            case .lens: VZLensPanel(session: session)
            case .backdrop: VZBackdropPanel(session: session)
            case .fade: VZFadePanel(session: session)
            case .overlay: VZOverlayPanel(session: session)
            case .camera: VZCameraPanel(session: session)
            case .erase: VZErasePanel(session: session)
            }
        }
        .foregroundStyle(.white)
        .tint(VZTheme.accent)
    }
}

// MARK: - Building blocks

/// A row of named sliders, CapCut's way: chips to choose one, a single slider underneath for the one chosen.
/// A chip whose value isn't at rest carries a dot.
struct VZKnobs<Root>: View {
    let knobs: [VZKnob<Root>]
    let value: Root
    @Binding var picked: String
    let set: (WritableKeyPath<Root, Double>, Double) -> Void

    private var current: VZKnob<Root>? { knobs.first { $0.id == picked } ?? knobs.first }

    var body: some View {
        VStack(spacing: 8) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(knobs) { k in
                        let on = k.id == current?.id
                        let moved = abs(value[keyPath: k.keyPath]) > 0.0001
                        Button { picked = k.id } label: {
                            VStack(spacing: 4) {
                                Image(systemName: k.symbol).font(.system(size: 17))
                                    .frame(width: 42, height: 42)
                                    .background(on ? VZTheme.accent : VZTheme.raised, in: Circle())
                                    .overlay(alignment: .topTrailing) {
                                        if moved { Circle().fill(VZTheme.accent2).frame(width: 8, height: 8) }
                                    }
                                Text(k.title).font(.caption2).lineLimit(1)
                            }
                            .frame(width: 64)
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(.horizontal, 12)
            }
            if let k = current {
                VZSlider(value: value[keyPath: k.keyPath], range: k.range) { set(k.keyPath, $0) }
                    .padding(.horizontal, 16)
                // Which way is which, under the slider's two ends.
                if !k.low.isEmpty || !k.high.isEmpty {
                    HStack {
                        Text(k.low)
                        Spacer()
                        Text(k.high)
                    }
                    .font(.caption2).foregroundStyle(.secondary)
                    .padding(.leading, 64).padding(.trailing, 18)
                }
            }
        }
    }
}

/// One slider with its number (shown ×100, as CapCut does); a two-way slider settles on its middle.
struct VZSlider: View {
    let value: Double
    var range: ClosedRange<Double> = -1...1
    var label: String? = nil
    let onChange: (Double) -> Void

    var body: some View {
        HStack(spacing: 10) {
            if let label { Text(label).font(.caption).frame(width: 74, alignment: .leading) }
            Text("\(Int((value * 100).rounded()))").font(.caption.monospacedDigit()).frame(width: 38, alignment: .trailing)
            Slider(value: Binding(get: { min(range.upperBound, max(range.lowerBound, value)) },
                                  set: { v in
                                      // A two-way slider settles on its middle.
                                      onChange(range.lowerBound < 0 && abs(v) < 0.02 ? 0 : v)
                                  }), in: range, onEditingChanged: { held in
                // While it is held the preview may draw rougher to keep up (`VZFX.side`); let go, and the
                // frame is drawn once more, properly.
                VZLive.shared.setDragging(held)
                if !held { onChange(value) }
            })
        }
    }
}

/// The line under a panel's sliders: its usual note — or, when the sliders are in use and the frame on screen
/// has no face (or body) for them to work on, that. Without it a slider that did nothing looked broken.
/// (What was found is asked of `VZAnalyzer` a moment after the frame or a value changes, once it has been drawn.)
struct VZFoundNote: View {
    let session: VEEditorSession
    let looksFor: String
    let otherwise: String
    @State private var missing = false

    var body: some View {
        let clip = session.selectedClipID ?? ""
        Group {
            if missing {
                Label(looksFor == "body" ? "No body found in this frame — the sliders have nothing to move here."
                                         : "No face found in this frame — the sliders have nothing to move here.",
                      systemImage: "exclamationmark.triangle.fill")
                    .foregroundStyle(.yellow)
            } else {
                Text(otherwise).foregroundStyle(.secondary)
            }
        }
        .font(.caption2).padding(.horizontal, 16)
        .task(id: "\(clip)|\(session.playback.currentTime / 100_000)|\(session.selectedFX.shape.isZero)|\(session.selectedFX.makeup.isZero)") {
            try? await Task.sleep(nanoseconds: 450_000_000)
            guard !Task.isCancelled, !clip.isEmpty, let look = VZAnalyzer.shared.latest(for: clip) else { missing = false; return }
            missing = looksFor == "body" ? (look.askedBody && look.body == nil) : (look.askedFace && look.face == nil)
        }
    }
}

struct VZChip: View {
    let title: String
    let on: Bool
    let action: () -> Void
    var body: some View {
        Button(action: action) {
            Text(title).font(.caption.bold()).lineLimit(1)
                .padding(.horizontal, 12).padding(.vertical, 8)
                .background(on ? VZTheme.accent : VZTheme.raised, in: Capsule())
        }
        .buttonStyle(.plain)
    }
}

private func vzColor(_ c: VZColor) -> Color { Color(red: c.r, green: c.g, blue: c.b) }

private func vzColor(_ c: Color) -> VZColor {
    var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
    UIColor(c).getRed(&r, green: &g, blue: &b, alpha: &a)
    return VZColor(Double(min(1, max(0, r))), Double(min(1, max(0, g))), Double(min(1, max(0, b))))
}

/// The foot of a panel: what it can do to everything at once.
struct VZPanelFoot: View {
    var reset: (() -> Void)?
    var applyAll: (() -> Void)?
    var extra: (title: String, action: () -> Void)?
    var body: some View {
        HStack(spacing: 14) {
            if let extra { Button(extra.title, action: extra.action).font(.caption.bold()) }
            if let reset { Button("Reset", action: reset).font(.caption) }
            Spacer()
            if let applyAll { Button("Apply to all clips", action: applyAll).font(.caption) }
        }
        .padding(.horizontal, 16)
    }
}

// MARK: - Adjust

struct VZAdjustPanel: View {
    let session: VEEditorSession
    @State private var picked = "brightness"

    var body: some View {
        VStack(spacing: 8) {
            VZKnobs(knobs: VZAdjust.sliders, value: session.selectedFX.adjust, picked: $picked) { path, v in
                session.setFX("Adjust") { $0.adjust[keyPath: path] = v }
            }
            VZPanelFoot(reset: { session.setFX("Adjust") { $0.adjust = VZAdjust() } },
                        applyAll: { session.applyFXToAll("Adjust all clips") { from, to in to.adjust = from.adjust } },
                        extra: ("Enhance", { session.setFX("Enhance") { $0.adjust = VZAdjustRender.enhanced } }))
        }
    }
}

// MARK: - Face and body

struct VZShapePanel: View {
    let session: VEEditorSession
    let knobs: [VZKnob<VZShape>]
    let first: String
    /// What the sliders need found in the frame ("face" or "body"), for the line that says when it isn't.
    var looksFor = "face"
    let note: String
    @State private var picked = ""

    var body: some View {
        VStack(spacing: 8) {
            if looksFor == "body" {
                // A whole figure to start from; the sliders below fine-tune it. (The face is left as it is.)
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        ForEach(VZShape.presets) { p in
                            VZChip(title: p.title, on: session.selectedFX.shape == session.selectedFX.shape.applying(p)) {
                                session.setFX("Reshape") { $0.shape = $0.shape.applying(p) }
                            }
                        }
                    }
                    .padding(.horizontal, 12)
                }
            }
            VZKnobs(knobs: knobs, value: session.selectedFX.shape,
                    picked: Binding(get: { picked.isEmpty ? first : picked }, set: { picked = $0 })) { path, v in
                session.setFX("Reshape") { $0.shape[keyPath: path] = v }
            }
            VZFoundNote(session: session, looksFor: looksFor, otherwise: note)
            VZPanelFoot(reset: {
                session.setFX("Reshape") { fx in for k in knobs { fx.shape[keyPath: k.keyPath] = 0 } }
            }, applyAll: {
                let paths = knobs.map(\.keyPath)
                session.applyFXToAll("Reshape all clips") { from, to in
                    for p in paths { to.shape[keyPath: p] = from.shape[keyPath: p] }
                }
            })
        }
    }
}

// MARK: - Makeup

struct VZMakeupPanel: View {
    let session: VEEditorSession
    @State private var part = "lips"

    private var makeup: VZMakeup { session.selectedFX.makeup }
    private func set(_ change: @escaping (inout VZMakeup) -> Void) { session.setFX("Makeup") { change(&$0.makeup) } }

    private let parts: [(id: String, title: String, symbol: String)] = [
        ("lips", "Lipstick", "mouth"), ("blush", "Blush", "circle.circle"), ("eyeshadow", "Eye shadow", "eye"),
        ("eyeliner", "Eyeliner", "pencil.tip"), ("lashes", "Lashes", "eyebrow"), ("brows", "Brows", "line.diagonal"),
        ("freckles", "Freckles", "circle.grid.3x3"),
        ("foundation", "Foundation", "circle.fill"), ("contour", "Contour", "moonphase.waning.crescent"),
        ("highlight", "Highlighter", "sun.min"), ("gloss", "Gloss", "drop.fill"), ("eyeBright", "Bright eyes", "eye.fill"),
        ("strength", "Overall", "dial.medium"),
    ]

    var body: some View {
        VStack(spacing: 8) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(VZMakeup.looks) { look in
                        VZChip(title: look.title, on: makeup == look.makeup) { set { $0 = look.makeup } }
                    }
                }
                .padding(.horizontal, 12)
            }
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(parts, id: \.id) { p in
                        Button { part = p.id } label: {
                            VStack(spacing: 3) {
                                Image(systemName: p.symbol).font(.system(size: 15)).frame(width: 36, height: 36)
                                    .background(part == p.id ? VZTheme.accent : VZTheme.raised, in: Circle())
                                Text(p.title).font(.caption2).lineLimit(1)
                            }
                            .frame(width: 62)
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(.horizontal, 12)
            }
            HStack(spacing: 10) {
                switch part {
                case "lips":
                    VZSlider(value: makeup.lips, range: 0...1) { v in set { $0.lips = v } }
                    ColorPicker("", selection: Binding(get: { vzColor(makeup.lipsColor) }, set: { c in set { $0.lipsColor = vzColor(c) } }), supportsOpacity: false).labelsHidden()
                case "blush":
                    VZSlider(value: makeup.blush, range: 0...1) { v in set { $0.blush = v } }
                    ColorPicker("", selection: Binding(get: { vzColor(makeup.blushColor) }, set: { c in set { $0.blushColor = vzColor(c) } }), supportsOpacity: false).labelsHidden()
                case "eyeshadow":
                    VZSlider(value: makeup.eyeshadow, range: 0...1) { v in set { $0.eyeshadow = v } }
                    ColorPicker("", selection: Binding(get: { vzColor(makeup.eyeshadowColor) }, set: { c in set { $0.eyeshadowColor = vzColor(c) } }), supportsOpacity: false).labelsHidden()
                case "eyeliner": VZSlider(value: makeup.eyeliner, range: 0...1) { v in set { $0.eyeliner = v } }
                case "lashes": VZSlider(value: makeup.lashes, range: 0...1) { v in set { $0.lashes = v } }
                case "brows": VZSlider(value: makeup.brows, range: 0...1) { v in set { $0.brows = v } }
                case "freckles":
                    Stepper("Freckles: \(makeup.freckles)", value: Binding(get: { makeup.freckles }, set: { n in set { $0.freckles = n } }), in: 0...5)
                        .font(.caption)
                case "foundation": VZSlider(value: makeup.foundation, range: 0...1) { v in set { $0.foundation = v } }
                case "contour": VZSlider(value: makeup.contour, range: 0...1) { v in set { $0.contour = v } }
                case "highlight": VZSlider(value: makeup.highlight, range: 0...1) { v in set { $0.highlight = v } }
                case "gloss": VZSlider(value: makeup.gloss, range: 0...1) { v in set { $0.gloss = v } }
                case "eyeBright": VZSlider(value: makeup.eyeBright, range: 0...1) { v in set { $0.eyeBright = v } }
                default: VZSlider(value: makeup.strength, range: 0...1) { v in set { $0.strength = v } }
                }
            }
            .padding(.horizontal, 16)
            VZPanelFoot(reset: { set { $0 = VZMakeup() } },
                        applyAll: { session.applyFXToAll("Makeup on all clips") { from, to in to.makeup = from.makeup } })
        }
    }
}

// MARK: - Skin and hair

struct VZSkinPanel: View {
    let session: VEEditorSession
    @State private var part = "smooth"

    private var skin: VZSkin { session.selectedFX.skin }
    private func set(_ change: @escaping (inout VZSkin) -> Void) { session.setFX("Skin & hair") { change(&$0.skin) } }

    var body: some View {
        VStack(spacing: 8) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    VZChip(title: "Smooth", on: part == "smooth") { part = "smooth" }
                    VZChip(title: "Skin tone", on: part == "tone") { part = "tone" }
                    VZChip(title: "Under-eye", on: part == "underEye") { part = "underEye" }
                    VZChip(title: "Teeth", on: part == "teeth") { part = "teeth" }
                    VZChip(title: "Hair colour", on: part == "hair") { part = "hair" }
                    VZChip(title: "Highlights", on: part == "streak") { part = "streak" }
                    VZChip(title: "Shine", on: part == "shine") { part = "shine" }
                }
                .padding(.horizontal, 12)
            }
            switch part {
            case "tone":
                VZSlider(value: skin.tone, range: -1...1) { v in set { $0.tone = v } }.padding(.horizontal, 16)
                Text("Left is paler, right more tanned.").font(.caption2).foregroundStyle(.secondary)
            case "teeth":
                VZSlider(value: skin.teeth, range: 0...1) { v in set { $0.teeth = v } }.padding(.horizontal, 16)
            case "underEye":
                VZSlider(value: skin.underEye, range: 0...1) { v in set { $0.underEye = v } }.padding(.horizontal, 16)
                Text("Lightens the shadow under each eye.").font(.caption2).foregroundStyle(.secondary)
            case "shine":
                VZSlider(value: skin.shine, range: 0...1) { v in set { $0.shine = v } }.padding(.horizontal, 16)
                Text("Lifts the hair's own lighter strands, like a gloss.").font(.caption2).foregroundStyle(.secondary)
            case "streak":
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(VZSkin.hairColors, id: \.name) { c in
                            Button {
                                set { s in s.streakColor = c.color; if s.streak == 0 { s.streak = 0.6 } }
                            } label: {
                                Circle().fill(vzColor(c.color)).frame(width: 30, height: 30)
                                    .overlay(Circle().stroke(skin.streakColor == c.color && skin.streak > 0 ? Color.white : Color.white.opacity(0.2),
                                                             lineWidth: skin.streakColor == c.color && skin.streak > 0 ? 2.5 : 1))
                            }
                            .buttonStyle(.plain)
                            .accessibilityLabel(c.name)
                        }
                        ColorPicker("", selection: Binding(get: { vzColor(skin.streakColor) },
                                                           set: { c in set { s in s.streakColor = vzColor(c); if s.streak == 0 { s.streak = 0.6 } } }),
                                    supportsOpacity: false).labelsHidden()
                    }
                    .padding(.horizontal, 12)
                }
                VZSlider(value: skin.streak, range: 0...1) { v in set { $0.streak = v } }.padding(.horizontal, 16)
                Text("A second colour toward the ends of the hair — an ombré over the hair colour, or over the hair as it is.")
                    .font(.caption2).foregroundStyle(.secondary).multilineTextAlignment(.center).padding(.horizontal, 16)
            case "hair":
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(VZSkin.hairColors, id: \.name) { c in
                            Button {
                                set { s in s.hairColor = c.color; if s.hair == 0 { s.hair = 0.7 } }
                            } label: {
                                VStack(spacing: 3) {
                                    Circle().fill(vzColor(c.color)).frame(width: 34, height: 34)
                                        .overlay(Circle().stroke(skin.hairColor == c.color && skin.hair > 0 ? Color.white : Color.white.opacity(0.2),
                                                                 lineWidth: skin.hairColor == c.color && skin.hair > 0 ? 2.5 : 1))
                                    Text(c.name).font(.caption2).lineLimit(1)
                                }
                                .frame(width: 60)
                            }
                            .buttonStyle(.plain)
                        }
                        ColorPicker("", selection: Binding(get: { vzColor(skin.hairColor) },
                                                           set: { c in set { s in s.hairColor = vzColor(c); if s.hair == 0 { s.hair = 0.7 } } }),
                                    supportsOpacity: false).labelsHidden()
                    }
                    .padding(.horizontal, 12)
                }
                VZSlider(value: skin.hair, range: 0...1) { v in set { $0.hair = v } }.padding(.horizontal, 16)
                Text("The hair is found by its own colour, read from above the forehead, within the person's outline. Clothes of the same colour as the hair can take some of it.")
                    .font(.caption2).foregroundStyle(.secondary).multilineTextAlignment(.center).padding(.horizontal, 16)
            default:
                VZSlider(value: skin.smooth, range: 0...1) { v in set { $0.smooth = v } }.padding(.horizontal, 16)
            }
            VZPanelFoot(reset: { set { $0 = VZSkin() } },
                        applyAll: { session.applyFXToAll("Skin & hair on all clips") { from, to in to.skin = from.skin } })
        }
    }
}

// MARK: - Contort

struct VZContortPanel: View {
    let session: VEEditorSession
    @State private var picked: String?

    private var points: [VZWarpPoint] { session.selectedFX.warps }
    private var current: VZWarpPoint? { points.first { $0.id == picked } ?? points.last }

    private func add(_ kind: String) {
        var p = VZWarpPoint()
        p.kind = kind
        session.setFX("Contort") { $0.warps.append(p) }
        picked = p.id
    }
    private func change(_ id: String, _ edit: @escaping (inout VZWarpPoint) -> Void) {
        session.setFX("Contort") { fx in
            if let i = fx.warps.firstIndex(where: { $0.id == id }) { edit(&fx.warps[i]) }
        }
    }
    private func name(_ kind: String) -> String {
        switch kind {
        case "pinch": return "Pinch"
        case "twirl": return "Twirl"
        case "twirlBack": return "Twirl back"
        default: return "Bulge"
        }
    }

    var body: some View {
        VStack(spacing: 8) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    Menu {
                        Button("Bulge") { add("bulge") }
                        Button("Pinch") { add("pinch") }
                        Button("Twirl") { add("twirl") }
                        Button("Twirl back") { add("twirlBack") }
                    } label: {
                        Label("Add", systemImage: "plus").font(.caption.bold())
                            .padding(.horizontal, 12).padding(.vertical, 8).background(VZTheme.accent, in: Capsule())
                    }
                    ForEach(Array(points.enumerated()), id: \.element.id) { i, p in
                        VZChip(title: "\(i + 1) · \(name(p.kind))", on: p.id == current?.id) { picked = p.id }
                    }
                }
                .padding(.horizontal, 12)
            }
            if let p = current {
                VStack(spacing: 2) {
                    VZSlider(value: p.x, range: 0...1, label: "Across") { v in change(p.id) { $0.x = v } }
                    VZSlider(value: p.y, range: 0...1, label: "Down") { v in change(p.id) { $0.y = v } }
                    VZSlider(value: p.radius, range: 0.03...0.8, label: "Size") { v in change(p.id) { $0.radius = v } }
                    VZSlider(value: p.strength, range: 0...1, label: "Strength") { v in change(p.id) { $0.strength = v } }
                }
                .padding(.horizontal, 16)
                HStack {
                    Button(role: .destructive) {
                        let id = p.id
                        session.setFX("Contort") { $0.warps.removeAll { $0.id == id } }
                        picked = nil
                    } label: { Label("Remove this point", systemImage: "trash").font(.caption) }
                    Spacer()
                    Button("Remove all") { session.setFX("Contort") { $0.warps = [] }; picked = nil }.font(.caption)
                }
                .padding(.horizontal, 16)
            } else {
                Text("Add a point, then place it and set how far it reaches. A point stays where it is on the picture for the whole clip.")
                    .font(.caption2).foregroundStyle(.secondary).multilineTextAlignment(.center).padding(.horizontal, 16)
            }
        }
    }
}

// MARK: - Lens

struct VZLensPanel: View {
    let session: VEEditorSession
    private var lens: VZLens { session.selectedFX.lens }
    private func set(_ change: @escaping (inout VZLens) -> Void) { session.setFX("Lens correction") { change(&$0.lens) } }

    var body: some View {
        VStack(spacing: 8) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(VZLens.presets, id: \.name) { p in
                        VZChip(title: p.name, on: abs(lens.amount - p.amount) < 0.005) { set { $0.amount = p.amount } }
                    }
                }
                .padding(.horizontal, 12)
            }
            VStack(spacing: 2) {
                VZSlider(value: lens.amount, range: 0...1, label: "Straighten") { v in set { $0.amount = v } }
                VZSlider(value: lens.zoom, range: -0.5...1, label: "Zoom") { v in set { $0.zoom = v } }
            }
            .padding(.horizontal, 16)
            Text("Straightens the curve of an action camera or ultra-wide lens. Raise Straighten until lines that should be straight are; zoom out to see more of the edges.")
                .font(.caption2).foregroundStyle(.secondary).multilineTextAlignment(.center).padding(.horizontal, 16)
            VZPanelFoot(reset: { set { $0 = VZLens() } },
                        applyAll: { session.applyFXToAll("Lens correction on all clips") { from, to in to.lens = from.lens } })
        }
    }
}

// MARK: - Background

struct VZBackdropPanel: View {
    let session: VEEditorSession
    private var backdrop: VZBackdrop { session.selectedFX.backdrop }
    private func set(_ change: @escaping (inout VZBackdrop) -> Void) { session.setFX("Background") { change(&$0.backdrop) } }

    var body: some View {
        VStack(spacing: 8) {
            HStack(spacing: 6) {
                VZChip(title: "As it is", on: backdrop.kind == "none") { set { $0.kind = "none" } }
                VZChip(title: "Blur", on: backdrop.kind == "blur") { set { $0.kind = "blur" } }
                VZChip(title: "Colour", on: backdrop.kind == "color") { set { $0.kind = "color" } }
                VZChip(title: "Filter", on: backdrop.kind == "filter") { set { $0.kind = "filter" } }
            }
            if backdrop.kind == "filter" {
                // The clip's looks, on the background only.
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        ForEach(VEFilterCatalog.all) { look in
                            VZChip(title: look.name, on: backdrop.filter == look.id) { set { $0.filter = look.id } }
                        }
                    }
                    .padding(.horizontal, 12)
                }
                VZSlider(value: backdrop.filterAmount, range: 0...1) { v in set { $0.filterAmount = v } }.padding(.horizontal, 16)
            } else if backdrop.kind == "blur" {
                // Named steps, and a slider whose low end is only just out of focus (the fine scale).
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        ForEach(VZBackdrop.blurSteps, id: \.name) { step in
                            VZChip(title: step.name, on: backdrop.blurCurve >= 2 && abs(backdrop.blur - step.blur) < 0.005) {
                                set { $0.blur = step.blur; $0.blurCurve = 2 }
                            }
                        }
                    }
                    .padding(.horizontal, 12)
                }
                VZSlider(value: backdrop.blur, range: 0.01...1) { v in set { $0.blur = v; $0.blurCurve = 2 } }.padding(.horizontal, 16)
            } else if backdrop.kind == "color" {
                HStack(spacing: 10) {
                    ForEach([VZColor(0, 0.7, 0.25), VZColor(0.1, 0.3, 0.95), VZColor(1, 1, 1), VZColor(0, 0, 0), VZColor(0.98, 0.3, 0.62)], id: \.self) { c in
                        Button { set { $0.color = c } } label: {
                            Circle().fill(vzColor(c)).frame(width: 32, height: 32)
                                .overlay(Circle().stroke(Color.white.opacity(backdrop.color == c ? 1 : 0.25), lineWidth: backdrop.color == c ? 2.5 : 1))
                        }
                        .buttonStyle(.plain)
                    }
                    ColorPicker("", selection: Binding(get: { vzColor(backdrop.color) }, set: { c in set { $0.color = vzColor(c) } }),
                                supportsOpacity: false).labelsHidden()
                }
            }
            Text(backdrop.kind == "filter"
                 ? "The people stay as shot; the look goes on everything behind them. The clip's own Filter still covers the whole picture."
                 : "Keeps the people in the clip and changes what's behind them.")
                .font(.caption2).foregroundStyle(.secondary).multilineTextAlignment(.center).padding(.horizontal, 16)
            VZPanelFoot(reset: { set { $0 = VZBackdrop() } },
                        applyAll: { session.applyFXToAll("Background on all clips") { from, to in to.backdrop = from.backdrop } })
        }
    }
}

// MARK: - Fades

struct VZFadePanel: View {
    let session: VEEditorSession
    private var clip: VEClip? { session.selectedClip }
    private var fadeIn: Double { VETimeUtil.seconds(clip?.fadeIn ?? 0) }
    private var fadeOut: Double { VETimeUtil.seconds(clip?.fadeOut ?? 0) }

    var body: some View {
        VStack(spacing: 6) {
            row("Fade in", fadeIn) { session.setFades(fadeIn: $0, fadeOut: fadeOut, commit: false) }
            row("Fade out", fadeOut) { session.setFades(fadeIn: fadeIn, fadeOut: $0, commit: false) }
            Text("The clip's own sound comes up from, and goes down to, silence.")
                .font(.caption2).foregroundStyle(.secondary)
        }
        .padding(.horizontal, 16)
    }

    private func row(_ title: String, _ value: Double, _ set: @escaping (Double) -> Void) -> some View {
        HStack(spacing: 10) {
            Text(title).font(.caption).frame(width: 74, alignment: .leading)
            Text(String(format: "%.1f s", value)).font(.caption.monospacedDigit()).frame(width: 44, alignment: .trailing)
            Slider(value: Binding(get: { value }, set: { set($0) }), in: 0...5, step: 0.1)
        }
    }
}

// MARK: - Camera angle

struct VZCameraPanel: View {
    let session: VEEditorSession
    private var camera: VZCamera { session.selectedFX.camera }
    private func set(_ change: @escaping (inout VZCamera) -> Void) { session.setFX("Camera angle") { change(&$0.camera) } }

    var body: some View {
        VStack(spacing: 8) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(VZCamera.presets, id: \.name) { p in
                        VZChip(title: p.name, on: abs(camera.tilt - p.tilt) < 0.05 && abs(camera.pan - p.pan) < 0.05 && camera.roll == 0) {
                            set { $0.tilt = p.tilt; $0.pan = p.pan; $0.roll = 0 }
                        }
                    }
                }
                .padding(.horizontal, 12)
            }
            VStack(spacing: 2) {
                degrees("Up / down", camera.tilt, VZCamera.most) { v in set { $0.tilt = v } }
                degrees("Left / right", camera.pan, VZCamera.most) { v in set { $0.pan = v } }
                degrees("Level", camera.roll, VZCamera.mostRoll) { v in set { $0.roll = v } }
                VZSlider(value: camera.zoom, range: -0.3...0.6, label: "Zoom") { v in set { $0.zoom = v } }
            }
            .padding(.horizontal, 16)
            Text("Turns the camera after the fact: as if it had been pointed a little higher, lower or to one side, or held level. Nothing is made up — it is the same picture seen at another angle — so it can't show what the camera never saw: the picture is enlarged just enough to hide the corners a turn leaves empty.")
                .font(.caption2).foregroundStyle(.secondary).multilineTextAlignment(.center).padding(.horizontal, 16)
            VZPanelFoot(reset: { set { $0 = VZCamera() } },
                        applyAll: { session.applyFXToAll("Camera angle on all clips") { from, to in to.camera = from.camera } })
        }
    }

    private func degrees(_ title: String, _ value: Double, _ most: Double, _ change: @escaping (Double) -> Void) -> some View {
        HStack(spacing: 10) {
            Text(title).font(.caption).frame(width: 74, alignment: .leading)
            Text(String(format: "%+.0f°", value)).font(.caption.monospacedDigit()).frame(width: 38, alignment: .trailing)
            Slider(value: Binding(get: { value }, set: { v in change(abs(v) < most * 0.02 ? 0 : (v * 2).rounded() / 2) }), in: -most...most,
                   onEditingChanged: { held in VZLive.shared.setDragging(held); if !held { change(value) } })
        }
    }
}

// MARK: - Removing something

struct VZErasePanel: View {
    let session: VEEditorSession
    private var regions: [VZEraseRegion] { session.selectedFX.erase }
    private var current: VZEraseRegion? { regions.first { $0.id == session.selectedEraseID } ?? regions.first }

    var body: some View {
        VStack(spacing: 8) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(Array(regions.enumerated()), id: \.element.id) { i, r in
                        VZChip(title: "Spot \(i + 1)" + (r.track.isEmpty ? "" : " · follows"), on: r.id == current?.id) { session.selectedEraseID = r.id }
                    }
                    Button { session.addErase() } label: {
                        Label("Add a spot", systemImage: "plus").font(.caption.bold())
                            .padding(.horizontal, 12).padding(.vertical, 8)
                            .background(VZTheme.raised, in: Capsule())
                    }
                    .buttonStyle(.plain)
                }
                .padding(.horizontal, 12)
            }
            if let r = current {
                HStack(spacing: 6) {
                    VZChip(title: "Round", on: r.shape != "box") { session.updateErase(r.id) { $0.shape = "round" } }
                    VZChip(title: "Box", on: r.shape == "box") { session.updateErase(r.id) { $0.shape = "box" } }
                    Divider().frame(height: 18)
                    VZChip(title: "From nearby", on: r.fill != "smooth") { session.updateErase(r.id) { $0.fill = "near" } }
                    VZChip(title: "Smooth", on: r.fill == "smooth") { session.updateErase(r.id) { $0.fill = "smooth" } }
                }
                if r.fill != "smooth" {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 6) {
                            Text("Take from").font(.caption2).foregroundStyle(.secondary)
                            ForEach([("auto", "Auto"), ("left", "Left"), ("right", "Right"), ("up", "Above"), ("down", "Below")], id: \.0) { id, title in
                                VZChip(title: title, on: r.from == id) { session.updateErase(r.id) { $0.from = id } }
                            }
                        }
                        .padding(.horizontal, 12)
                    }
                }
                VStack(spacing: 2) {
                    VZSlider(value: r.w, range: 0.02...0.9, label: "Width") { v in session.updateErase(r.id) { $0.w = v } }
                    VZSlider(value: r.h, range: 0.02...0.9, label: "Height") { v in session.updateErase(r.id) { $0.h = v } }
                    VZSlider(value: r.feather, range: 0.05...0.6, label: "Soft edge") { v in session.updateErase(r.id) { $0.feather = v } }
                    if r.fill != "smooth" {
                        VZSlider(value: r.reach, range: 1...3, label: "How far") { v in session.updateErase(r.id) { $0.reach = v } }
                    }
                }
                .padding(.horizontal, 16)
                if let p = session.followProgress {
                    HStack(spacing: 10) {
                        ProgressView(value: p).tint(VZTheme.accent)
                        Button("Stop") { session.stopFollowing() }.font(.caption.bold())
                    }
                    .padding(.horizontal, 16)
                }
                Text("Drag the frame on the video over what should go, and pinch to size it. It is filled on every frame with the picture from beside it, matched to its surroundings — best for something small against a fairly even background. If it moves, park the playhead where it first appears and use Follow.")
                    .font(.caption2).foregroundStyle(.secondary).multilineTextAlignment(.center).padding(.horizontal, 16)
            } else {
                Text("Add a spot, then drag its frame on the video over what should be removed.")
                    .font(.caption).foregroundStyle(.secondary).padding(.vertical, 10)
            }
            HStack(spacing: 14) {
                if let r = current {
                    Button(r.track.isEmpty ? "Follow from Here" : "Stop Following") {
                        if r.track.isEmpty { session.followErase(r.id) } else { session.updateErase(r.id) { $0.track = [] } }
                    }
                    .font(.caption.bold()).disabled(session.followProgress != nil)
                    Button("Delete Spot", role: .destructive) { session.deleteErase(r.id) }.font(.caption)
                }
                Spacer()
                if !regions.isEmpty { Button("Remove All") { session.setFX("Remove") { $0.erase = [] }; session.selectedEraseID = nil }.font(.caption) }
            }
            .padding(.horizontal, 16)
        }
        .onAppear { if session.selectedEraseID == nil { session.selectedEraseID = regions.first?.id } }
        .onDisappear { session.stopFollowing() }
    }
}

