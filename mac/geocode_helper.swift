// The geocoder for Photo Browser for Mac's Location filter (mac/places.py) — names places exactly as the Photo Browser app
// does on the iPhone (`MetadataLoader.geocodeBins` / `shortLabel` / `searchText`): CLGeocoder, one request every
// 1.2 s so a run never trips its limit, 4 s each at most; "Hauppauge, NY" in the US, "City, UK", otherwise
// "City, Country". Only coordinates go to Apple's geocoder (as from the iPhone), and only when the Location
// filter is opened. Its own helper, so nothing here can keep video_helper (frames, upscales) from building.
// Built once with `swiftc` into ~/Library/Caches/PhotoBrowser/.
//
//   geocode_helper     reads "<lat> <lng>" lines on stdin; for each prints "ok\t<label>\t<search>",
//                      "none" (the geocoder has no name for it) or "error <why>" (try again later)
//   geocode_helper streets
//                      the same, answering "ok\t<street>\t<neighbourhood>\t<landmarks; …>\t<postcode>\t<name>"
//                      — for the search's street names (mac/streets.py, run only by Read Street Names). The
//                      coordinates it is sent are already rounded to three decimals. No house number is given:
//                      a spot is a hundred metres across. <name> is the place's own name, left out when it is
//                      only the address again.
import CoreLocation
import Foundation

func say(_ line: String) {
    print(line)
    fflush(stdout)
}

/// "City, ST" in the US ("Hauppauge, NY"), "City, UK", otherwise "City, Country" — `MetadataLoader.shortLabel`.
func shortLabel(_ p: CLPlacemark) -> String {
    let city = p.locality ?? p.subAdministrativeArea ?? p.administrativeArea ?? p.country ?? ""
    let region: String
    switch p.isoCountryCode {
    case "US": region = p.administrativeArea ?? "USA"
    case "GB": region = "UK"
    case "AE": region = "UAE"
    default:   region = p.country ?? ""
    }
    if city.isEmpty { return region }
    if region.isEmpty || region == city { return city }
    return "\(city), \(region)"
}

/// Everything the placemark names, for search ("hauppauge, ny, united states") — `MetadataLoader.searchText`.
func searchText(_ p: CLPlacemark) -> String {
    [p.locality, p.administrativeArea, p.country].compactMap { $0 }.joined(separator: ", ")
}

/// One field of an answer line: no tabs or line breaks in it.
func field(_ text: String?) -> String {
    (text ?? "").replacingOccurrences(of: "\t", with: " ").replacingOccurrences(of: "\n", with: " ")
        .trimmingCharacters(in: .whitespaces)
}

/// The street-level names of a placemark, as one answer line (see the top of the file).
func streetLine(_ p: CLPlacemark) -> String {
    let street = field(p.thoroughfare)
    var sights: [String] = []
    for sight in (p.areasOfInterest ?? []) + [p.inlandWater, p.ocean].compactMap({ $0 }) {
        let s = field(sight).replacingOccurrences(of: ";", with: ",")
        if !s.isEmpty && !sights.contains(s) { sights.append(s) }
    }
    // The placemark's name is usually the address ("99 Rue de Rivoli") — said already by the street; kept only
    // when it is something else (a building, a park, a venue).
    var name = field(p.name)
    let number = field(p.subThoroughfare)
    if name.isEmpty || name == street || (!street.isEmpty && name.contains(street))
        || (!number.isEmpty && name.hasPrefix(number)) || name == field(p.locality) || name == field(p.postalCode) {
        name = ""
    }
    let parts = [street, field(p.subLocality), sights.joined(separator: "; "), field(p.postalCode), name]
    if parts.allSatisfy({ $0.isEmpty }) { return "none" }
    return "ok\t" + parts.joined(separator: "\t")
}

/// One place's names. Awaited, never waited for: the geocoder answers on the main queue, which the async main's
/// run loop only serves while this is suspended.
@MainActor
func reverseName(_ lat: Double, _ lng: Double, streets: Bool = false) async -> String {
    let c = CLLocationCoordinate2D(latitude: lat, longitude: lng)
    // An invalid coordinate crashes CoreLocation (CLAUDE.md #5): never ask about one.
    guard lat.isFinite, lng.isFinite, CLLocationCoordinate2DIsValid(c), !(lat == 0 && lng == 0) else { return "none" }
    let geocoder = CLGeocoder()
    let timer = Task { @MainActor in                       // 4 s at most, as the iPhone's withTimeout(4)
        try? await Task.sleep(nanoseconds: 4_000_000_000)
        if !Task.isCancelled { geocoder.cancelGeocode() }
    }
    defer { timer.cancel() }
    do {
        let marks = try await geocoder.reverseGeocodeLocation(CLLocation(latitude: lat, longitude: lng))
        guard let p = marks.first else { return "none" }
        if streets { return streetLine(p) }
        let label = shortLabel(p).replacingOccurrences(of: "\t", with: " ")
        return "ok\t\(label)\t\(searchText(p).lowercased().replacingOccurrences(of: "\t", with: " "))"
    } catch let e as CLError where e.code == .geocodeFoundNoResult || e.code == .geocodeFoundPartialResult {
        return "none"
    } catch let e as CLError where e.code == .geocodeCanceled {
        return "error timed out"
    } catch {
        return "error \(error.localizedDescription)"
    }
}

@MainActor
func geocodeLines(streets: Bool = false) async -> Int32 {
    var first = true
    while let line = readLine() {
        let parts = line.split(separator: " ")
        guard parts.count == 2, let lat = Double(parts[0]), let lng = Double(parts[1]) else {
            say("error not a place")
            continue
        }
        if !first {                                        // one every 1.2 s: under the geocoder's limit
            try? await Task.sleep(nanoseconds: 1_200_000_000)
        }
        first = false
        say(await reverseName(lat, lng, streets: streets))
    }
    return 0
}

@main
struct GeocodeHelper {
    static func main() async {
        exit(await geocodeLines(streets: CommandLine.arguments.dropFirst().contains("streets")))
    }
}
