import SwiftUI
import UIKit

/// The app's look, as chosen in Settings ▸ Appearance: the background behind the browsing
/// surfaces (a solid colour or a gradient), the accent colour (chips, buttons, selection),
/// the typeface, whether the chrome is dark or light, and a wallpaper — a pattern of Santas, snowflakes, candy canes,
/// trees… over the background (`Wallpapers.swift`, drawn from the same shapes as Photo Browser for Mac's). Ready-made
/// themes — everyday, nature, vivid, Halloween, Thanksgiving, Christmas and Holiday sets, kept in step with
/// `mac/themes.py` — are just values of this; "Custom" is whatever the pickers say. Stored by `Library` (`photoBrowser.theme`, JSON) so it's one app-wide value.
///
/// How it reaches the screen: `AppGradient` (the background every browsing screen sits on)
/// draws `background`; the root applies `.tint`, `.preferredColorScheme`, `.fontDesign` and
/// the default `Font`; the chip bar and headers ask `font(_:)` for theirs; navigation-bar
/// titles take the family through `applyNavigationBarFont()` (UIKit appearance — new bars
/// pick it up, the one already on screen after a relaunch).
struct AppTheme: Codable, Equatable, Sendable {
    /// A colour that survives JSON — `Color` itself doesn't.
    struct RGB: Codable, Equatable, Sendable {
        var r: Double, g: Double, b: Double
        init(_ r: Double, _ g: Double, _ b: Double) { self.r = r; self.g = g; self.b = b }
        init(hex: UInt32) {
            r = Double((hex >> 16) & 0xFF) / 255; g = Double((hex >> 8) & 0xFF) / 255; b = Double(hex & 0xFF) / 255
        }
        init(_ color: Color) {
            var red: CGFloat = 0, green: CGFloat = 0, blue: CGFloat = 0, alpha: CGFloat = 0
            UIColor(color).getRed(&red, green: &green, blue: &blue, alpha: &alpha)
            r = Double(red); g = Double(green); b = Double(blue)
        }
        var color: Color { Color(red: r, green: g, blue: b) }
        /// Perceived brightness 0…1, to keep text readable on a custom background.
        var luminance: Double { 0.2126 * r + 0.7152 * g + 0.0722 * b }
    }

    enum Direction: String, Codable, CaseIterable, Sendable {
        case down, diagonal, across
        var title: String {
            switch self { case .down: return "Top to bottom"; case .diagonal: return "Diagonal"; case .across: return "Left to right" }
        }
        var points: (UnitPoint, UnitPoint) {
            switch self {
            case .down: return (.top, .bottom)
            case .diagonal: return (.topLeading, .bottomTrailing)
            case .across: return (.leading, .trailing)
            }
        }
    }

    enum Background: Codable, Equatable, Sendable {
        case solid(RGB)
        case gradient([RGB], Direction)

        var colors: [RGB] {
            switch self { case .solid(let c): return [c]; case .gradient(let cs, _): return cs }
        }
        var isGradient: Bool { if case .gradient = self { return true }; return false }
        /// Brightness of the whole background (its colours averaged).
        var luminance: Double { colors.map(\.luminance).reduce(0, +) / Double(max(colors.count, 1)) }
    }

    /// The typeface. The first four are the system font's designs, which every system-font
    /// text in the app follows; the rest are families built into iOS, applied where the
    /// theme is asked for a font and to navigation titles.
    enum FontChoice: String, Codable, CaseIterable, Sendable {
        case system, rounded, serif, mono
        case avenir, georgia, futura, chalkboard, markerFelt, noteworthy, copperplate, bradleyHand, snellRoundhand
        case baskerville, didot, gillSans, optima, americanTypewriter, palatino, cochin, bodoni, charter, trebuchet
        case avenirCondensed, chalkduster, partyLET, savoye

        var title: String {
            switch self {
            case .system: return "System"
            case .rounded: return "Rounded"
            case .serif: return "Serif"
            case .mono: return "Monospaced"
            case .avenir: return "Avenir Next"
            case .georgia: return "Georgia"
            case .futura: return "Futura"
            case .chalkboard: return "Chalkboard"
            case .markerFelt: return "Marker Felt"
            case .noteworthy: return "Noteworthy"
            case .copperplate: return "Copperplate"
            case .bradleyHand: return "Bradley Hand"
            case .snellRoundhand: return "Snell Roundhand"
            case .baskerville: return "Baskerville"
            case .didot: return "Didot"
            case .gillSans: return "Gill Sans"
            case .optima: return "Optima"
            case .americanTypewriter: return "American Typewriter"
            case .palatino: return "Palatino"
            case .cochin: return "Cochin"
            case .bodoni: return "Bodoni 72"
            case .charter: return "Charter"
            case .trebuchet: return "Trebuchet"
            case .avenirCondensed: return "Avenir Next Condensed"
            case .chalkduster: return "Chalkduster"
            case .partyLET: return "Party LET"
            case .savoye: return "Savoye LET"
            }
        }
        /// The system design, for the four design choices.
        var design: Font.Design? {
            switch self {
            case .system: return .default
            case .rounded: return .rounded
            case .serif: return .serif
            case .mono: return .monospaced
            default: return nil
            }
        }
        /// The PostScript name of the family's regular face, for the custom families.
        var postScriptName: String? {
            switch self {
            case .avenir: return "AvenirNext-Regular"
            case .georgia: return "Georgia"
            case .futura: return "Futura-Medium"
            case .chalkboard: return "ChalkboardSE-Regular"
            case .markerFelt: return "MarkerFelt-Thin"
            case .noteworthy: return "Noteworthy-Light"
            case .copperplate: return "Copperplate"
            case .bradleyHand: return "BradleyHandITCTT-Bold"
            case .snellRoundhand: return "SnellRoundhand-Bold"
            case .baskerville: return "Baskerville"
            case .didot: return "Didot"
            case .gillSans: return "GillSans"
            case .optima: return "Optima-Regular"
            case .americanTypewriter: return "AmericanTypewriter"
            case .palatino: return "Palatino-Roman"
            case .cochin: return "Cochin"
            case .bodoni: return "BodoniSvtyTwoITCTT-Book"
            case .charter: return "Charter-Roman"
            case .trebuchet: return "TrebuchetMS"
            case .avenirCondensed: return "AvenirNextCondensed-Regular"
            case .chalkduster: return "Chalkduster"
            case .partyLET: return "PartyLetPlain"
            case .savoye: return "SavoyeLetPlain"
            default: return nil
            }
        }
        /// The family's heavier face, for titles.
        var boldPostScriptName: String? {
            switch self {
            case .avenir: return "AvenirNext-Bold"
            case .georgia: return "Georgia-Bold"
            case .futura: return "Futura-Bold"
            case .chalkboard: return "ChalkboardSE-Bold"
            case .markerFelt: return "MarkerFelt-Wide"
            case .noteworthy: return "Noteworthy-Bold"
            case .copperplate: return "Copperplate-Bold"
            case .bradleyHand: return "BradleyHandITCTT-Bold"
            case .snellRoundhand: return "SnellRoundhand-Black"
            case .baskerville: return "Baskerville-Bold"
            case .didot: return "Didot-Bold"
            case .gillSans: return "GillSans-SemiBold"
            case .optima: return "Optima-Bold"
            case .americanTypewriter: return "AmericanTypewriter-Bold"
            case .palatino: return "Palatino-Bold"
            case .cochin: return "Cochin-Bold"
            case .bodoni: return "BodoniSvtyTwoITCTT-Bold"
            case .charter: return "Charter-Bold"
            case .trebuchet: return "TrebuchetMS-Bold"
            case .avenirCondensed: return "AvenirNextCondensed-DemiBold"
            case .chalkduster: return "Chalkduster"
            case .partyLET: return "PartyLetPlain"
            case .savoye: return "SavoyeLetPlain"
            default: return nil
            }
        }
    }

    var name: String
    var background: Background
    var accent: RGB
    var typeface: FontChoice
    var light: Bool
    /// A pattern over the background (`Wallpapers`: "santa", "snowflakes", "candyCanes", "trees"…), nil for none —
    /// the same drawings Photo Browser for Mac lays behind its files.
    var wallpaper: String? = nil

    // MARK: - What the views ask for

    var accentColor: Color { accent.color }
    var colorScheme: ColorScheme { light ? .light : .dark }
    var fontDesign: Font.Design? { typeface.design }

    /// The theme's font at a text style — a custom family sized like the style, or the system
    /// font in the theme's design.
    func font(_ style: Font.TextStyle, weight: Font.Weight = .regular) -> Font {
        if let name = typeface.postScriptName {
            let size = UIFont.preferredFont(forTextStyle: style.uiTextStyle).pointSize
            let face = (weight == .semibold || weight == .bold || weight == .heavy) ? (typeface.boldPostScriptName ?? name) : name
            return .custom(face, size: size, relativeTo: style)
        }
        return .system(style, design: typeface.design ?? .default).weight(weight)
    }

    /// The default font for text that sets none — only a custom family changes it (the
    /// designs reach everything through `.fontDesign`).
    var defaultFont: Font? { typeface.postScriptName == nil ? nil : font(.body) }

    @ViewBuilder var backgroundView: some View {
        ZStack {
            switch background {
            case .solid(let c):
                c.color
            case .gradient(let cs, let dir):
                LinearGradient(colors: cs.map(\.color), startPoint: dir.points.0, endPoint: dir.points.1)
            }
            if let wallpaper, Wallpapers.tile(wallpaper) != nil {
                WallpaperView(key: wallpaper)
            }
        }
    }

    /// Navigation-bar titles in the theme's family (the system designs are left to SwiftUI).
    /// Appearance proxies apply to bars created afterwards.
    func applyNavigationBarFont() {
        let bar = UINavigationBar.appearance()
        guard let regular = typeface.postScriptName, let bold = typeface.boldPostScriptName,
              let title = UIFont(name: bold, size: 17), let large = UIFont(name: bold, size: 34) ?? UIFont(name: regular, size: 34) else {
            bar.titleTextAttributes = nil
            bar.largeTitleTextAttributes = nil
            return
        }
        bar.titleTextAttributes = [.font: title]
        bar.largeTitleTextAttributes = [.font: large]
    }

    // MARK: - Presets

    static let standard = AppTheme(name: "Photo Browser",
                                   background: .gradient([RGB(0.05, 0.09, 0.20), RGB(0, 0, 0)], .down),
                                   accent: RGB(hex: 0x0A84FF), typeface: .system, light: false)

    struct ThemeGroup: Identifiable { let name: String; let themes: [AppTheme]; var id: String { name } }

    static let groups: [ThemeGroup] = [
        ThemeGroup(name: "Everyday", themes: [
            standard,
            AppTheme(name: "Graphite", background: .solid(RGB(hex: 0x1C1C1E)), accent: RGB(hex: 0xC7C7CC), typeface: .system, light: false),
            AppTheme(name: "Midnight", background: .gradient([RGB(hex: 0x0B1026), RGB(hex: 0x1A0B2E)], .diagonal),
                     accent: RGB(hex: 0x8E7CFF), typeface: .rounded, light: false),
            AppTheme(name: "Ocean", background: .gradient([RGB(hex: 0x04263B), RGB(hex: 0x000814)], .down),
                     accent: RGB(hex: 0x2EC4B6), typeface: .rounded, light: false),
            AppTheme(name: "Rose", background: .gradient([RGB(hex: 0x2B0A1E), RGB(hex: 0x0D0208)], .down),
                     accent: RGB(hex: 0xFF6B9A), typeface: .serif, light: false),
            AppTheme(name: "Forest", background: .gradient([RGB(hex: 0x0B2A1A), RGB(hex: 0x02110A)], .down),
                     accent: RGB(hex: 0x7ED957), typeface: .rounded, light: false),
            AppTheme(name: "Sunset", background: .gradient([RGB(hex: 0x2D0A4E), RGB(hex: 0x7A1F3D), RGB(hex: 0xC2410C)], .diagonal),
                     accent: RGB(hex: 0xFFB703), typeface: .system, light: false),
            AppTheme(name: "Paper", background: .gradient([RGB(hex: 0xFFFFFF), RGB(hex: 0xEDEDF2)], .down),
                     accent: RGB(hex: 0x0A84FF), typeface: .serif, light: true),
            AppTheme(name: "Slate", background: .gradient([RGB(hex: 0x1E2A36), RGB(hex: 0x0F1720)], .down),
                     accent: RGB(hex: 0x7FB3D5), typeface: .avenir, light: false),
            AppTheme(name: "Espresso", background: .gradient([RGB(hex: 0x2B1D16), RGB(hex: 0x120B08)], .down),
                     accent: RGB(hex: 0xD9A066), typeface: .georgia, light: false),
            AppTheme(name: "Nordic", background: .gradient([RGB(hex: 0x2E3440), RGB(hex: 0x3B4252)], .down),
                     accent: RGB(hex: 0x88C0D0), typeface: .charter, light: false),
            AppTheme(name: "Charcoal and Gold", background: .gradient([RGB(hex: 0x141414), RGB(hex: 0x232323)], .down),
                     accent: RGB(hex: 0xD4AF37), typeface: .didot, light: false),
            AppTheme(name: "Lavender Mist", background: .gradient([RGB(hex: 0xF5F0FF), RGB(hex: 0xE4DAF7)], .down),
                     accent: RGB(hex: 0x6B4FBB), typeface: .optima, light: true),
            AppTheme(name: "Mint", background: .gradient([RGB(hex: 0xF0FBF6), RGB(hex: 0xD5F2E5)], .down),
                     accent: RGB(hex: 0x13866F), typeface: .gillSans, light: true),
            AppTheme(name: "Sand", background: .gradient([RGB(hex: 0xFBF6EC), RGB(hex: 0xEFE3CC)], .down),
                     accent: RGB(hex: 0xA0522D), typeface: .baskerville, light: true),
            AppTheme(name: "Typewriter", background: .solid(RGB(hex: 0xF2EFE6)),
                     accent: RGB(hex: 0x3A3A3A), typeface: .americanTypewriter, light: true),
        ]),
        ThemeGroup(name: "Nature", themes: [
            AppTheme(name: "Aurora", background: .gradient([RGB(hex: 0x0B1A2E), RGB(hex: 0x0E3B43), RGB(hex: 0x1D5C4A)], .diagonal),
                     accent: RGB(hex: 0x7CFFCB), typeface: .rounded, light: false),
            AppTheme(name: "Desert Dusk", background: .gradient([RGB(hex: 0x2A1424), RGB(hex: 0x5E2A24), RGB(hex: 0x7E4426)], .diagonal),
                     accent: RGB(hex: 0xFFE3B3), typeface: .palatino, light: false),
            AppTheme(name: "Deep Sea", background: .gradient([RGB(hex: 0x001219), RGB(hex: 0x003845), RGB(hex: 0x005F73)], .down),
                     accent: RGB(hex: 0x94D2BD), typeface: .avenirCondensed, light: false),
            AppTheme(name: "Mountain Lake", background: .gradient([RGB(hex: 0x14242D), RGB(hex: 0x22454A), RGB(hex: 0x33564C)], .down),
                     accent: RGB(hex: 0xE8F1E4), typeface: .gillSans, light: false),
            AppTheme(name: "Lavender Field", background: .gradient([RGB(hex: 0x2A1E4A), RGB(hex: 0x4B3A7A)], .diagonal),
                     accent: RGB(hex: 0xD7C6FF), typeface: .optima, light: false),
            AppTheme(name: "Cherry Blossom", background: .gradient([RGB(hex: 0xFFF0F5), RGB(hex: 0xFBD3E0)], .down),
                     accent: RGB(hex: 0xC2185B), typeface: .cochin, light: true),
        ]),
        ThemeGroup(name: "Vivid", themes: [
            AppTheme(name: "Neon Night", background: .gradient([RGB(hex: 0x0A0014), RGB(hex: 0x1A0033)], .down),
                     accent: RGB(hex: 0xFF2EC4), typeface: .futura, light: false),
            AppTheme(name: "Synthwave", background: .gradient([RGB(hex: 0x1A0B3B), RGB(hex: 0x5B1A6B), RGB(hex: 0x8E1450)], .diagonal),
                     accent: RGB(hex: 0x2DE2E6), typeface: .futura, light: false),
            AppTheme(name: "Citrus", background: .gradient([RGB(hex: 0x2B2A06), RGB(hex: 0x4A3B00)], .down),
                     accent: RGB(hex: 0xFFD60A), typeface: .rounded, light: false),
            AppTheme(name: "Electric Blue", background: .gradient([RGB(hex: 0x000B1F), RGB(hex: 0x00296B)], .down),
                     accent: RGB(hex: 0x00C2FF), typeface: .avenir, light: false),
            AppTheme(name: "Tropical", background: .gradient([RGB(hex: 0x002B27), RGB(hex: 0x004A42), RGB(hex: 0x005E54)], .diagonal),
                     accent: RGB(hex: 0xFFCA3A), typeface: .rounded, light: false),
            AppTheme(name: "Coral Reef", background: .gradient([RGB(hex: 0x2E0F1E), RGB(hex: 0x6B1F3A), RGB(hex: 0x9E2F40)], .down),
                     accent: RGB(hex: 0xFFD3B6), typeface: .trebuchet, light: false),
        ]),
        ThemeGroup(name: "Halloween", themes: [
            AppTheme(name: "Pumpkin Patch", background: .gradient([RGB(hex: 0x1A0A00), RGB(hex: 0x3D1A00), RGB(hex: 0x000000)], .down),
                     accent: RGB(hex: 0xFF7A00), typeface: .chalkboard, light: false),
            AppTheme(name: "Witching Hour", background: .gradient([RGB(hex: 0x120024), RGB(hex: 0x2A0A4A)], .diagonal),
                     accent: RGB(hex: 0x39D353), typeface: .chalkboard, light: false),
            AppTheme(name: "Haunted House", background: .solid(RGB(hex: 0x0E0E10)),
                     accent: RGB(hex: 0xC41E3A), typeface: .markerFelt, light: false),
            AppTheme(name: "Candy Corn", background: .gradient([RGB(hex: 0x3D1F00), RGB(hex: 0x7A3E00), RGB(hex: 0xB37400)], .down),
                     accent: RGB(hex: 0xFFF3B0), typeface: .noteworthy, light: false),
            AppTheme(name: "Ghost Story", background: .gradient([RGB(hex: 0x1B1F2A), RGB(hex: 0x0B0D12)], .down),
                     accent: RGB(hex: 0xB8C7E0), typeface: .bradleyHand, light: false),
        ]),
        ThemeGroup(name: "Thanksgiving", themes: [
            AppTheme(name: "Harvest Table", background: .gradient([RGB(hex: 0x3B1F0B), RGB(hex: 0x5E3210), RGB(hex: 0x1F1005)], .down),
                     accent: RGB(hex: 0xF2A541), typeface: .georgia, light: false),
            AppTheme(name: "Autumn Leaves", background: .gradient([RGB(hex: 0x4A1508), RGB(hex: 0x7A300C), RGB(hex: 0x8A4E12)], .diagonal),
                     accent: RGB(hex: 0xFFE8B0), typeface: .serif, light: false),
            AppTheme(name: "Pumpkin Pie", background: .gradient([RGB(hex: 0x4A2508), RGB(hex: 0x7A4212)], .down),
                     accent: RGB(hex: 0xFFD9A0), typeface: .noteworthy, light: false),
            AppTheme(name: "Cranberry", background: .gradient([RGB(hex: 0x3A0613), RGB(hex: 0x6E0F26)], .diagonal),
                     accent: RGB(hex: 0xFFC7A6), typeface: .serif, light: false),
            AppTheme(name: "Sage and Squash", background: .gradient([RGB(hex: 0x27301F), RGB(hex: 0x141A10)], .down),
                     accent: RGB(hex: 0xE9B44C), typeface: .avenir, light: false),
            AppTheme(name: "Maple", background: .gradient([RGB(hex: 0x2A1206), RGB(hex: 0x140A04)], .down),
                     accent: RGB(hex: 0xF59B4B), typeface: .rounded, light: false),
            AppTheme(name: "Cornucopia", background: .gradient([RGB(hex: 0xFFF6E3), RGB(hex: 0xF3DDB3)], .down),
                     accent: RGB(hex: 0xB5521B), typeface: .georgia, light: true),
        ]),
        ThemeGroup(name: "Christmas", themes: [
            AppTheme(name: "Candy Cane", background: .gradient([RGB(hex: 0x7A0000), RGB(hex: 0xB3001B)], .diagonal),
                     accent: RGB(hex: 0xFFFFFF), typeface: .rounded, light: false),
            AppTheme(name: "Evergreen", background: .gradient([RGB(hex: 0x0B3D20), RGB(hex: 0x06281A), RGB(hex: 0x021A10)], .down),
                     accent: RGB(hex: 0xFFD700), typeface: .serif, light: false),
            AppTheme(name: "Winter Night", background: .gradient([RGB(hex: 0x0A1931), RGB(hex: 0x185ADB)], .down),
                     accent: RGB(hex: 0xBFE9FF), typeface: .rounded, light: false),
            AppTheme(name: "Cozy Fireplace", background: .gradient([RGB(hex: 0x2B1105), RGB(hex: 0x4A1C0C), RGB(hex: 0x1A0A05)], .down),
                     accent: RGB(hex: 0xFF9F1C), typeface: .georgia, light: false),
            AppTheme(name: "Snow Day", background: .gradient([RGB(hex: 0xFFFFFF), RGB(hex: 0xDCEBFF)], .down),
                     accent: RGB(hex: 0xD7263D), typeface: .rounded, light: true),
            AppTheme(name: "Silver Bells", background: .gradient([RGB(hex: 0x2C2F36), RGB(hex: 0x0F1115)], .down),
                     accent: RGB(hex: 0xE6E6EB), typeface: .snellRoundhand, light: false),
            AppTheme(name: "Gingerbread", background: .gradient([RGB(hex: 0x3E2212), RGB(hex: 0x5C3317), RGB(hex: 0x2A160B)], .down),
                     accent: RGB(hex: 0xFFF1DC), typeface: .chalkboard, light: false),
            AppTheme(name: "Nutcracker", background: .gradient([RGB(hex: 0x101B45), RGB(hex: 0x5E0D1A)], .diagonal),
                     accent: RGB(hex: 0xFFD24A), typeface: .copperplate, light: false),
            AppTheme(name: "Mistletoe", background: .gradient([RGB(hex: 0x10361F), RGB(hex: 0x0A2415)], .down),
                     accent: RGB(hex: 0xFF8C94), typeface: .noteworthy, light: false),
            AppTheme(name: "Christmas Eve", background: .gradient([RGB(hex: 0x050B24), RGB(hex: 0x0E1B4D), RGB(hex: 0x1B0B33)], .down),
                     accent: RGB(hex: 0xFFE08A), typeface: .serif, light: false),
            AppTheme(name: "Santa's Workshop", background: .gradient([RGB(hex: 0x5A0A0A), RGB(hex: 0x2E0505)], .down),
                     accent: RGB(hex: 0xF4D35E), typeface: .markerFelt, light: false),
            AppTheme(name: "North Pole", background: .gradient([RGB(hex: 0xF4FBFF), RGB(hex: 0xCFE8F7)], .down),
                     accent: RGB(hex: 0xC1121F), typeface: .rounded, light: true),
            AppTheme(name: "Santa Claus", background: .gradient([RGB(hex: 0x8B0A0A), RGB(hex: 0x5A0505)], .down),
                     accent: RGB(hex: 0xFFE8A3), typeface: .partyLET, light: false, wallpaper: "santa"),
            AppTheme(name: "Let It Snow", background: .gradient([RGB(hex: 0x0B1F3A), RGB(hex: 0x16365E)], .down),
                     accent: RGB(hex: 0xDFF3FF), typeface: .rounded, light: false, wallpaper: "snowflakes"),
            AppTheme(name: "Snowfall", background: .gradient([RGB(hex: 0xFFFFFF), RGB(hex: 0xE6F2FF)], .down),
                     accent: RGB(hex: 0x1F5FAD), typeface: .baskerville, light: true, wallpaper: "snowflakesBlue"),
            AppTheme(name: "Candy Cane Lane", background: .gradient([RGB(hex: 0xFFF7F7), RGB(hex: 0xFFE6E6)], .down),
                     accent: RGB(hex: 0xC8102E), typeface: .rounded, light: true, wallpaper: "candyCanes"),
            AppTheme(name: "Christmas Tree Farm", background: .gradient([RGB(hex: 0x0B3D20), RGB(hex: 0x062615)], .down),
                     accent: RGB(hex: 0xFFD166), typeface: .charter, light: false, wallpaper: "trees"),
            AppTheme(name: "Deck the Halls", background: .gradient([RGB(hex: 0x1B1035), RGB(hex: 0x2E1050)], .down),
                     accent: RGB(hex: 0xFFC300), typeface: .didot, light: false, wallpaper: "ornaments"),
            AppTheme(name: "Wrapped Presents", background: .gradient([RGB(hex: 0x3A0A12), RGB(hex: 0x14324A)], .diagonal),
                     accent: RGB(hex: 0xFFE066), typeface: .americanTypewriter, light: false, wallpaper: "presents"),
            AppTheme(name: "Holly Jolly", background: .gradient([RGB(hex: 0x0F2E1C), RGB(hex: 0x1D4430)], .down),
                     accent: RGB(hex: 0xFF6B6B), typeface: .cochin, light: false, wallpaper: "holly"),
            AppTheme(name: "Gingerbread Village", background: .gradient([RGB(hex: 0x4A2A14), RGB(hex: 0x2E190B)], .down),
                     accent: RGB(hex: 0xFFF1DC), typeface: .chalkduster, light: false, wallpaper: "gingerbread"),
            AppTheme(name: "Starry Christmas", background: .gradient([RGB(hex: 0x050B24), RGB(hex: 0x101C4A)], .down),
                     accent: RGB(hex: 0xFFE08A), typeface: .palatino, light: false, wallpaper: "stars"),
            AppTheme(name: "Red Velvet", background: .gradient([RGB(hex: 0x4A0410), RGB(hex: 0x2A020A)], .down),
                     accent: RGB(hex: 0xF6D7A7), typeface: .bodoni, light: false),
            AppTheme(name: "Frosted Pine", background: .gradient([RGB(hex: 0xEEF6F1), RGB(hex: 0xD3E6DA)], .down),
                     accent: RGB(hex: 0x1E5C3A), typeface: .optima, light: true),
            AppTheme(name: "Golden Ornaments", background: .gradient([RGB(hex: 0x1A1206), RGB(hex: 0x2E2010)], .down),
                     accent: RGB(hex: 0xE9B949), typeface: .didot, light: false, wallpaper: "ornaments"),
            AppTheme(name: "Peppermint", background: .gradient([RGB(hex: 0xFFFFFF), RGB(hex: 0xFFEEF0)], .diagonal),
                     accent: RGB(hex: 0xC8102E), typeface: .rounded, light: true),
            AppTheme(name: "Tartan", background: .gradient([RGB(hex: 0x3B0A0F), RGB(hex: 0x0E2A1C)], .diagonal),
                     accent: RGB(hex: 0xF2D16B), typeface: .gillSans, light: false),
            AppTheme(name: "Silent Night", background: .gradient([RGB(hex: 0x02040F), RGB(hex: 0x0B1230)], .down),
                     accent: RGB(hex: 0xF8F4E3), typeface: .savoye, light: false, wallpaper: "stars"),
            AppTheme(name: "Reindeer Games", background: .gradient([RGB(hex: 0x3A2414), RGB(hex: 0x20130A)], .down),
                     accent: RGB(hex: 0xFF7B7F), typeface: .markerFelt, light: false),
            AppTheme(name: "Frosty", background: .gradient([RGB(hex: 0xE3F2FF), RGB(hex: 0xC4E1F7)], .down),
                     accent: RGB(hex: 0x0B3C6E), typeface: .chalkboard, light: true, wallpaper: "snowflakesBlue"),
            AppTheme(name: "Christmas Morning", background: .gradient([RGB(hex: 0xFFF8EC), RGB(hex: 0xFCE7CF)], .down),
                     accent: RGB(hex: 0x8F1E18), typeface: .georgia, light: true, wallpaper: "presents"),
            AppTheme(name: "Ice Palace", background: .gradient([RGB(hex: 0x0A1B2C), RGB(hex: 0x143A57)], .down),
                     accent: RGB(hex: 0xA8E6FF), typeface: .avenir, light: false, wallpaper: "snowflakes"),
            AppTheme(name: "Elf", background: .gradient([RGB(hex: 0x0E3B1E), RGB(hex: 0x145A2D)], .down),
                     accent: RGB(hex: 0xFFD23F), typeface: .partyLET, light: false),
            AppTheme(name: "Sleigh Ride", background: .gradient([RGB(hex: 0x1B0A2E), RGB(hex: 0x3A0F1E)], .diagonal),
                     accent: RGB(hex: 0xFFD98E), typeface: .futura, light: false, wallpaper: "santa"),
            AppTheme(name: "Yule Log", background: .gradient([RGB(hex: 0x1E0F07), RGB(hex: 0x3B1D0C)], .down),
                     accent: RGB(hex: 0xFFBB59), typeface: .cochin, light: false, wallpaper: "holly"),
            AppTheme(name: "Sugar Cookie", background: .gradient([RGB(hex: 0xFFF3E0), RGB(hex: 0xF6DDB8)], .down),
                     accent: RGB(hex: 0x7D3E11), typeface: .chalkduster, light: true, wallpaper: "gingerbread"),
        ]),
        ThemeGroup(name: "Holiday", themes: [
            AppTheme(name: "Holiday Lights", background: .gradient([RGB(hex: 0x0B0F1A), RGB(hex: 0x141B2D)], .down),
                     accent: RGB(hex: 0xFFC857), typeface: .rounded, light: false),
            AppTheme(name: "Festival of Lights", background: .gradient([RGB(hex: 0x0A2A66), RGB(hex: 0x061A40)], .down),
                     accent: RGB(hex: 0xE8EEF9), typeface: .serif, light: false),
            AppTheme(name: "Kwanzaa", background: .gradient([RGB(hex: 0x0E0E0E), RGB(hex: 0x3D0A0A), RGB(hex: 0x0B3317)], .diagonal),
                     accent: RGB(hex: 0xF2C037), typeface: .futura, light: false),
            AppTheme(name: "Winter Solstice", background: .gradient([RGB(hex: 0x0D1B2A), RGB(hex: 0x1B263B), RGB(hex: 0x33475F)], .down),
                     accent: RGB(hex: 0xE0E1DD), typeface: .avenir, light: false),
            AppTheme(name: "Sugar Plum", background: .gradient([RGB(hex: 0x2B0F3A), RGB(hex: 0x4E2460)], .diagonal),
                     accent: RGB(hex: 0xFFC2E2), typeface: .snellRoundhand, light: false),
            AppTheme(name: "Hot Cocoa", background: .gradient([RGB(hex: 0x3A2418), RGB(hex: 0x1E120C)], .down),
                     accent: RGB(hex: 0xF7D9C4), typeface: .noteworthy, light: false),
            AppTheme(name: "Midnight Toast", background: .gradient([RGB(hex: 0x0A0A0F), RGB(hex: 0x1C1530)], .down),
                     accent: RGB(hex: 0xF5D76E), typeface: .copperplate, light: false),
            AppTheme(name: "First Frost", background: .gradient([RGB(hex: 0xFFFFFF), RGB(hex: 0xE3EEF4)], .down),
                     accent: RGB(hex: 0x2A6FAB), typeface: .avenir, light: true),
        ]),
    ]

    static var presets: [AppTheme] { groups.flatMap(\.themes) }

    /// A preset this equals (by its looks, not its name), if any.
    var matchingPreset: AppTheme? {
        Self.presets.first { $0.background == background && $0.accent == accent && $0.typeface == typeface && $0.light == light
            && ($0.wallpaper ?? "") == (wallpaper ?? "") }
    }

    // MARK: - Storage

    static let key = "photoBrowser.theme"

    static func load() -> AppTheme {
        guard let data = UserDefaults.standard.data(forKey: key),
              let t = try? JSONDecoder().decode(AppTheme.self, from: data) else { return standard }
        return t
    }

    func save() {
        if let data = try? JSONEncoder().encode(self) { UserDefaults.standard.set(data, forKey: Self.key) }
    }
}

extension Font.TextStyle {
    var uiTextStyle: UIFont.TextStyle {
        switch self {
        case .largeTitle: return .largeTitle
        case .title: return .title1
        case .title2: return .title2
        case .title3: return .title3
        case .headline: return .headline
        case .subheadline: return .subheadline
        case .body: return .body
        case .callout: return .callout
        case .footnote: return .footnote
        case .caption: return .caption1
        case .caption2: return .caption2
        default: return .body
        }
    }
}
