import SwiftUI

/// **Videoza** — a video editor that works hand in hand with Photo Browser.
///
/// A separate app with its own project (`Videoza/Videoza.xcodeproj`): Photo Browser's project is not touched
/// by it. What the two share is deliberate and small — see `VZShims.swift` for the files built from Photo
/// Browser's folder, and `PhotoBrowser/VideozaLink.swift` for what they say to each other.
///
/// The editor itself (`Engine/`) is Photo Browser's built-in video editor, forked Dec 31, 2026: the document,
/// the composition builder, the one Core Image compositor behind preview, export and covers, the timeline.
/// Videoza adds the looks and corrections (`VZModel` / `VZRender`), text and stickers (`VZOverlay…`), the
/// tool panels (`VZTools…`), its own home screen and the ways out (`VZSave`).
@main
struct VideozaApp: App {
    @Environment(\.scenePhase) private var phase
    private let workspace = VZWorkspace.shared

    var body: some Scene {
        WindowGroup {
            VZHome()
                .tint(VZTheme.accent)
                .preferredColorScheme(.dark)
                .onOpenURL { url in
                    // `videoza://handoff?id=…` from Photo Browser.
                    if let id = VideozaLink.id(in: url, scheme: VideozaLink.videozaScheme, host: "handoff") {
                        workspace.pendingHandoff = id
                    }
                }
                .onChange(of: phase) { _, now in
                    if now == .active { workspace.refresh() }
                }
        }
    }
}

/// Videoza's look: near-black surfaces, one electric accent, rounded cards.
enum VZTheme {
    static let accent = Color(red: 0.42, green: 0.36, blue: 1.0)
    static let accent2 = Color(red: 0.98, green: 0.30, blue: 0.62)
    static let background = Color(red: 0.035, green: 0.035, blue: 0.05)
    static let surface = Color(white: 0.11)
    static let raised = Color(white: 0.17)
    /// The editor's own chrome — the rows under the picture — a step up from the picture's black.
    static let chrome = Color(red: 0.055, green: 0.055, blue: 0.07)
    static var gradient: LinearGradient {
        LinearGradient(colors: [accent, accent2], startPoint: .topLeading, endPoint: .bottomTrailing)
    }
}
