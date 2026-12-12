import SwiftUI

/// Liquid Glass where the system has it (iOS 26 and later), and the translucent materials the app drew before
/// everywhere else — so one modifier gives a surface its glass without dropping iOS 17–25.
///
/// Where it goes (Dec 12, the owner: "more Liquid Glass and transparency"): the controls that float over content —
/// the viewer's round buttons and bars, the chip bar's capsules, the selection bar, the activity pill, toasts,
/// banners and progress cards. **Not** on every grid tile: each glass surface is its own rendering pass, and a grid
/// draws hundreds of tiles (Apple's guidance: glass on the few most important controls; §14.1). Bars and toolbars
/// get the system's glass on their own — don't give them an opaque `toolbarBackground`.
///
/// Over photos and video (`overMedia`) the glass is the **clear** kind with a dark tint, Apple's variant for
/// media-rich backgrounds, so white symbols stay legible on a bright photo; elsewhere the regular kind. Reduce
/// Transparency and Increase Contrast are honoured by the system's glass itself, and by the materials before it.
struct GlassSurface<S: Shape>: ViewModifier {
    let shape: S
    var overMedia = false
    var tint: Color? = nil
    var interactive = false
    /// What the surface was drawn with before glass (kept as it was on iOS 17–25).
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
    /// A floating surface of glass in `shape` (a material before iOS 26 — see `GlassSurface`). `interactive` for a
    /// control: the glass answers a touch. `fallback` is what the surface used to be, kept for older systems.
    func glassSurface<S: Shape>(_ shape: S, interactive: Bool = false, tint: Color? = nil,
                                fallback: AnyShapeStyle = AnyShapeStyle(.ultraThinMaterial)) -> some View {
        modifier(GlassSurface(shape: shape, tint: tint, interactive: interactive, fallback: fallback))
    }

    /// The same over a photo or a video: clear glass with a dark tint (before iOS 26, the dark capsule it was).
    func glassOverMedia<S: Shape>(_ shape: S, interactive: Bool = false,
                                  fallback: AnyShapeStyle = AnyShapeStyle(Color.black.opacity(0.45))) -> some View {
        modifier(GlassSurface(shape: shape, overMedia: true, interactive: interactive, fallback: fallback))
    }
}

extension View {
    /// A sheet over a photo that lets the photo show through: its list's opaque background hidden, then the
    /// system's glass sheet (iOS 26) or an ultra-thin material behind it (before). Put it on the sheet's root view.
    @ViewBuilder func translucentSheet() -> some View {
        if #available(iOS 26.0, *) {
            self.scrollContentBackground(.hidden)
        } else {
            self.scrollContentBackground(.hidden).presentationBackground(.ultraThinMaterial)
        }
    }
}

/// Glass surfaces drawn together — the system blends and morphs them as one (`GlassEffectContainer`, iOS 26), and
/// draws them in one pass. Before iOS 26 it is only its content. `spacing`: how close two surfaces come before they
/// flow into each other — kept under the layout's own gaps so separate buttons stay separate.
struct GlassGroup<Content: View>: View {
    var spacing: CGFloat = 4
    @ViewBuilder var content: Content

    var body: some View {
        if #available(iOS 26.0, *) {
            GlassEffectContainer(spacing: spacing) { content }
        } else {
            content
        }
    }
}
