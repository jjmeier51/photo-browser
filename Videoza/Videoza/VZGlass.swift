import SwiftUI

/// Liquid Glass for Videoza's floating controls — the system's glass on iOS 26 and later, the translucent
/// material the control had before on iOS 17–25. (Photo Browser's `Glass.swift`, which has been built and run,
/// is the model: the same calls, under Videoza's own names so the two apps don't share the file.)
///
/// **Where it goes** (Apple's guidance, and `docs/videoza-design-research.md`): on the few controls that float
/// over content — the editor's top bar buttons, the badges and the magnifier over the preview, a tool bar's back
/// button, toasts. **Not** on the content itself: project tiles, the timeline, the rows of a list, a panel's
/// sliders. Glass is never laid on glass. Over the video the *clear* kind is used, with a dark tint so white
/// symbols stay legible on a bright frame; elsewhere the regular kind. Tint is kept for the one primary action.
struct VZGlassSurface<S: Shape>: ViewModifier {
    let shape: S
    var overMedia = false
    var tint: Color? = nil
    var interactive = false
    var fallback: AnyShapeStyle = AnyShapeStyle(.ultraThinMaterial)

    func body(content: Content) -> some View {
        if #available(iOS 26.0, *) {
            content.glassEffect(glass, in: shape)
        } else {
            content.background(fallback, in: shape)
        }
    }

    @available(iOS 26.0, *)
    private var glass: Glass {
        var g: Glass = overMedia ? .clear : .regular
        if let tint = tint ?? (overMedia ? Color.black.opacity(0.28) : nil) { g = g.tint(tint) }
        if interactive { g = g.interactive() }
        return g
    }
}

extension View {
    /// A floating glass surface in `shape` (see `VZGlassSurface`). `interactive` for a control.
    func vzGlass<S: Shape>(_ shape: S, interactive: Bool = false, tint: Color? = nil,
                           fallback: AnyShapeStyle = AnyShapeStyle(.ultraThinMaterial)) -> some View {
        modifier(VZGlassSurface(shape: shape, tint: tint, interactive: interactive, fallback: fallback))
    }

    /// The same over the video: clear glass with a dark tint (a dark capsule before iOS 26).
    func vzGlassOverMedia<S: Shape>(_ shape: S, interactive: Bool = false) -> some View {
        modifier(VZGlassSurface(shape: shape, overMedia: true, interactive: interactive,
                                fallback: AnyShapeStyle(Color.black.opacity(0.5))))
    }
}

/// Glass surfaces that sit together, drawn (and, on iOS 26, blended) as one.
struct VZGlassGroup<Content: View>: View {
    var spacing: CGFloat = 6
    @ViewBuilder var content: Content

    var body: some View {
        if #available(iOS 26.0, *) {
            GlassEffectContainer(spacing: spacing) { content }
        } else {
            content
        }
    }
}

/// A round glass button with one symbol — the editor's Close, a tool bar's Back.
struct VZRoundButton: View {
    let symbol: String
    var size: CGFloat = 38
    var label: String
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol).font(.system(size: size * 0.42, weight: .semibold))
                .frame(width: size, height: size)
                .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .foregroundStyle(.white)
        .vzGlass(Circle(), interactive: true, fallback: AnyShapeStyle(VZTheme.raised))
        .accessibilityLabel(label)
    }
}

/// The one primary action on a screen: the accent's gradient in a capsule (Export, Send, Save).
struct VZPrimaryCapsule: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.subheadline.weight(.bold))
            .foregroundStyle(.white)
            .padding(.horizontal, 16).frame(height: 36)
            .background(VZTheme.gradient, in: Capsule())
            .opacity(enabled ? (configuration.isPressed ? 0.75 : 1) : 0.35)
            .scaleEffect(configuration.isPressed ? 0.97 : 1)
            .animation(.spring(duration: 0.2), value: configuration.isPressed)
    }
}

/// A tool bar button's answer to a touch: it dips and dims, and comes back on a spring.
struct VZToolPress: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .opacity(enabled ? (configuration.isPressed ? 0.55 : 1) : 0.3)
            .scaleEffect(configuration.isPressed ? 0.92 : 1)
            .animation(.spring(duration: 0.18), value: configuration.isPressed)
    }
}
