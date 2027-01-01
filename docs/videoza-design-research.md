# Videoza: layout and design — CapCut's patterns and Liquid Glass (Jan 1, 2027)

Follows [`videoza-ux-research.md`](videoza-ux-research.md) (behaviour); this adds sizes and the glass API. **CapCut's layout is documented only in words**: sources agree on what sits where and none publishes a measurement, so every number below is a recommended convention unless cited. **Every Liquid Glass call checked exists in Apple's reference except `containerConcentric`**, which the WWDC25 video shows and the shipped reference spells `.concentric`. **The top bar jumbles because iOS 26 puts toolbar items in shared glass capsules and gives a long centred title no guaranteed room**; the fix is a bar of our own. Nothing here was checked on a device or in CapCut itself.

## CapCut's layout, piece by piece

| Piece | What sources say | Build as (recommended unless cited) |
|---|---|---|
| Top bar | ✕ left; resolution label ("1080P") beside Export, top right; no title listed [1][2]. Export is blue [3]. | 52 pt row on black. ✕ in a 44 pt glass circle; pill 32 pt high in a 44 pt hit area; Export a 36 pt accent capsule, alone. |
| Preview | "Upper half" [2]; "top third" in 2023 [5]. No figure published. | Takes all spare height (about 45–50 % on a 6.1-inch iPhone); pure black. |
| Transport | One row: Play · `00:05 / 00:32` · Undo · Redo · Full screen [2]; undo/redo at the right [3]. | 44 pt row: time left (12 pt monospaced digits), Play centred (28 pt glyph), undo/redo/full screen right (22 pt glyphs, 44 pt targets). |
| Timeline | Fixed white playhead at centre; "Mute clip audio" and "Cover" left of the main track; "+" at its right end; text, audio, stickers as coloured strips above or below; pinch zooms [2][3]. | Ruler 18 pt; main track 56–60 pt; strips 24–28 pt, 4 pt apart; clips 6 pt corners; selection a 2 pt white frame with handles whose hit area is over twice their width [6]. |
| Tool bar, level 1 | Edit · Audio · Text · Stickers · Overlay · Effects · Filters · Adjust · Ratio · Canvas; scrolls sideways; order shifts between versions [2]. | 68 pt row; items ≥ 60 pt wide; 22–24 pt icon over an 11 pt label (Apple's minimum text size [7]); fade the cut-off edge. |
| Tool bar, level 2 | The same row swaps to the selection's tools; back arrow at its left end; a tap on empty timeline also returns [2]. | Back chevron pinned left in a 44 pt glass circle; the row cross-fades in 0.2 s. |
| Export | Resolution label opens 720P / 1080P / 2K / 4K [1]; 480p–4K and 24/25/30/50/60 fps, file size "mentioned at the bottom" [4]; bitrate as named levels with "Recommended" [8]. | Stepped sliders; one live line above the button: "≈ 84 MB · about 40 s". |
| Home | Large "New project" / "New Video" button, tool tiles, then projects saved as drafts [2][3]; ⋯ or long-press on a project [1]. | Gradient New Project card; two-column grid of equal tiles, cover cut to the tile; name and length under or at the foot; visible ⋯. |

**Elsewhere** (search summaries only): Premiere on iPhone and InShot show an estimated size before export, InShot's reportedly well off; Edits added project folders and toolbar reordering in 2026. Nothing reliable on VN or LumaFusion.

**Colour and motion (conventions).** Three dark levels: preview `#000`, chrome about `#0E0E12`, raised `#2B2B2B`. Labels white at 92 %, secondary 60 %; at least 4.5:1, and 7:1 for small custom text [9]. Accent only on Export, the selected item and slider fills. Springs of 0.18–0.25 s; a haptic tick on snap, split and a slider crossing zero.

## Liquid Glass: where it goes in a video editor and where it doesn't

Glass is "best reserved for the navigation layer that floats above the content"; "always avoid glass on glass"; a list made of glass would "muddy the hierarchy" [10]. "Don't use Liquid Glass in the content layer" [11]. So **glass** goes on the top bar's buttons, the tool bar's back button, badges and zoom controls over the video, toasts. **None** on project tiles, the timeline, clip thumbnails, panels or sliders; panels keep a solid raised colour.

- **Clear** only over media, with a dimming layer and bold, bright symbols; Apple suggests 35 % black under bright content, and its example is `.glassEffect(.clear).background(.black.opacity(0.3))` [10][11][14]. Regular and clear "should never be mixed" [10].
- **Tint** only the primary action: colour the background, not the label, and not on several controls [10][12].
- **Performance**: no numeric limit is published. Put neighbouring glass in one `GlassEffectContainer`: it renders them together, and "glass can not sample other glass" [13][14].
- **Accessibility**: Reduce Transparency, Increase Contrast and Reduce Motion reach glass automatically [10].
- **Sheets**: partial-height sheets are inset glass by default; Apple says to drop `presentationBackground` [13].

### Verified in Apple's reference (all iOS 26.0 unless noted) [14]

| API | Signature or values | Example |
|---|---|---|
| `glassEffect(_:in:)` | `(_ glass: Glass = .regular, in shape: some Shape = DefaultGlassEffectShape())`; default shape is a capsule | `.glassEffect(.regular.interactive(), in: .rect(cornerRadius: 16))` |
| `Glass` | `.regular`, `.clear`, `.identity`; `tint(_ color: Color?)`; `interactive(_ isEnabled: Bool = true)` | `.glassEffect(.regular.tint(accent).interactive())` |
| `GlassEffectContainer` | `init(spacing: CGFloat? = nil, content:)` | `GlassEffectContainer(spacing: 8) { … }` |
| `glassEffectID(_:in:)` | `(_ id: (some Hashable & Sendable)?, in: Namespace.ID)` | `.glassEffectID("back", in: ns)` |
| `glassEffectUnion(id:namespace:)` | same parameter types | `.glassEffectUnion(id: "bar", namespace: ns)` |
| `glassEffectTransition(_:)` | `.matchedGeometry`, `.materialize`, `.identity` | `.glassEffectTransition(.materialize)` |
| Button styles | `.glass`, `.glassProminent`, `.glass(_ glass: Glass)` | `.buttonStyle(.glassProminent).tint(accent)` |
| `ToolbarSpacer` | `init(_ sizing: SpacerSizing = .flexible, placement: ToolbarItemPlacement = .automatic)`; `.fixed`, `.flexible` | `ToolbarSpacer(.fixed, placement: .topBarTrailing)` |
| `sharedBackgroundVisibility(_:)` | on `ToolbarContent`, takes `Visibility`; hiding puts the item in its own group | `ToolbarItem { … }.sharedBackgroundVisibility(.hidden)` |
| `scrollEdgeEffectStyle(_:for:)` | `(_ style: ScrollEdgeEffectStyle?, for: Edge.Set)`; `.automatic`, `.soft`, `.hard`; also `scrollEdgeEffectHidden(_:for:)` | `.scrollEdgeEffectStyle(.soft, for: .top)` |
| `safeAreaBar(edge:alignment:spacing:content:)` | `VerticalEdge` and `HorizontalEdge` forms; extends the scroll edge effect | `.safeAreaBar(edge: .bottom) { ToolRow() }` |
| Not needed here | `backgroundExtensionEffect()`; `tabBarMinimizeBehavior(_:)` (`.automatic`, `.never`, `.onScrollDown`, `.onScrollUp`); `tabViewBottomAccessory(content:)` — its `(isEnabled:content:)` form is **iOS 26.1** | `.tabBarMinimizeBehavior(.onScrollDown)` |
| `ConcentricRectangle` | `init(corners: Edge.Corner.Style, isUniform: Bool = false)`; styles `.concentric`, `.concentric(minimum:)`, `.fixed(_:)`; container set by `containerShape(_:)` | `.background(.tint, in: .rect(corners: .concentric(minimum: 12)))` |
| `ButtonRole` | `.close`, `.confirm` | `Button(role: .close) { close() }` |

### Not verified, or different from the list

- **`containerConcentric`**: the WWDC25 video shows `.rect(corner: .containerConcentric)` [13]; no such symbol is in today's reference. Use `.rect(corners: .concentric)`.
- That an `HStack` inside one `ToolbarItem` becomes one capsule: implied, not stated.
- A title hidden by a long trailing button on iOS 26: a forum report with no reply from Apple [16].
- No Apple source says a media editor should hide the navigation bar. That is inference.
- CapCut: proportions, track heights, colours, a help icon, a keyframe button, its size line's wording, list versus grid on Home.

## The top bar bug

**Cause.** On iOS 26 toolbar items are "automatically grouped" on glass [13], and items in one group share a background. The pill and the word "Export" therefore read as one button — a symbol grouped with text "could be perceived as a single button" [15]. The principal item is placed at the centre, and nothing documents how a long one is squeezed; Apple asks for titles "under 15 characters" to leave room for other controls [17].

**Fix.** Keep the editor's bar out of the navigation bar: `.toolbar(.hidden, for: .navigationBar)` and a plain `HStack` — ✕, the name (`lineLimit(1)`, `truncationMode(.middle)`, `frame(maxWidth: .infinity)`, so it can only shrink), the pill, Export. Put ✕ and the pill in one `GlassEffectContainer`; leave Export a solid tinted capsule. It behaves the same on iOS 17–26. With the system bar instead: `navigationTitle` for the name, the pill in its own `ToolbarItem`, `ToolbarSpacer(.fixed, placement: .topBarTrailing)`, then Export in `.confirmationAction` with `.buttonStyle(.glassProminent)`.

## Ranked changes

**Status: all twelve are built** (1, 3, 5, 6 and part of 7 on Jan 1, 2027; the rest the day after — `docs/videoza.md` §7 and §8). One was built differently from how it reads: for 4 and 8, the editor's own rows (top bar, transport, tools, panels) are opaque, so their buttons are **solid**, and the only glass on the editor's screen is the clear kind over the video — which satisfies "never both on one screen" more simply than mixing them carefully. None of it has been seen on a device.

1. **Own top bar, four separate pieces** — ends the overlap [13][17].
2. **Export is the only tinted control in the editor**, since "when every element is tinted, nothing stands out" [10].
3. **Home: equal tiles with the cover cut to the tile, and no glass on them** — tiles are content [11].
4. **Every glass neighbour inside one `GlassEffectContainer`** — correct sampling and fewer passes [13][14].
5. **Tool buttons: 22–24 pt icon over an 11 pt label, at least 60 pt wide** — CapCut's labels are criticised as too small [5][7].
6. **Back chevron pinned at the row's left** — CapCut's place for it [2].
7. **Export sheet: stepped Resolution, Frame rate and Quality with a live size-and-time line** — CapCut shows size at the bottom [4].
8. **Chips over the video in clear glass with a dark layer beneath; regular glass elsewhere; never both on one screen** [10][11].
9. **Panels solid; sheets left to the system's glass** — no custom sheet backgrounds [13].
10. **Overlay strips above and a music strip below the main track, one colour per kind** — CapCut's timeline [2].
11. **Transport row in CapCut's order with the time at the left** [2].
12. **Three dark levels, one accent, text at 4.5:1 or better; springs under 0.25 s** [9].

## Sources

1. CapCut Help: https://www.capcut.com/help/export-videos-in-capcut · https://www.capcut.com/help/delete-history-task (summary only)
2. Creators College, Dec 2026: https://www.creatorscollege.in/blog/capcut-interface-explained
3. Storyblocks (Android), Aug 2026: https://www.storyblocks.com/resources/tutorials/how-to-use-capcut
4. CapCut, Dec 2025: https://www.capcut.com/resource/video-compressor-app
5. TechRadar, Dec 2023: https://www.techradar.com/pro/software-services/capcut-review
6. IMG.LY: https://img.ly/blog/designing-a-timeline-for-mobile-video-editing/
7. HIG Typography: https://developer.apple.com/design/human-interface-guidelines/typography
8. Hollyland: https://www.hollyland.com/blog/topics/capcut-video-editing · https://shinelstudios.in/export-settings/capcut-mobile/youtube
9. HIG Dark Mode: https://developer.apple.com/design/human-interface-guidelines/dark-mode
10. WWDC25 219: https://developer.apple.com/videos/play/wwdc2025/219/
11. HIG Materials: https://developer.apple.com/design/human-interface-guidelines/materials
12. HIG Color: https://developer.apple.com/design/human-interface-guidelines/color
13. WWDC25 323: https://developer.apple.com/videos/play/wwdc2025/323/
14. SwiftUI reference (each symbol's page): https://developer.apple.com/documentation/swiftui/ · https://developer.apple.com/documentation/swiftui/applying-liquid-glass-to-custom-views
15. WWDC25 356: https://developer.apple.com/videos/play/wwdc2025/356/
16. Apple forums: https://developer.apple.com/forums/thread/806043 · https://developer.apple.com/forums/thread/788446
17. HIG Toolbars: https://developer.apple.com/design/human-interface-guidelines/toolbars · https://developer.apple.com/documentation/technologyoverviews/adopting-liquid-glass
