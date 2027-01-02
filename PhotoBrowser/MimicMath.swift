import Foundation

/// The arithmetic behind **Mimic All Metadata** and **Make HDR** (`MediaMimic.swift`) — plain values, Foundation
/// only, so it is compiled and run on Linux (`sh docs/mimic-tests/run.sh`) though the rest can only be run on an
/// iPhone.
///
/// **The tone curve.** A standard-range video is made HDR *like a reference*: the reference says how bright its
/// own white is in the frame (`white` — where an HDR video's "paper white" sits, measured on the device) and how
/// bright it ever gets (`peak` — the brightest it is, measured from its frames). The new video's light is
/// multiplied by `lift` everywhere, so that its white sits on the reference's white, and its highlights — only
/// those above `knee` — are stretched further, smoothly, until its own white reaches the reference's peak. Faces
/// and everything else in the middle keep the brightness they had; only what was already the brightest part of
/// the picture goes brighter. A reference that never goes above its white gives a curve that stretches nothing.
nonisolated enum MimicMath {
    nonisolated struct Tone: Sendable, Equatable {
        /// What the whole picture is multiplied by (the reference's white over standard-range white).
        var lift: Double
        /// What standard-range white is multiplied by on top of that (≥ 1): the reference's peak over its white.
        var gain: Double
        /// The light (0…1, linear) above which the stretch begins.
        var knee: Double

        /// What light `y` (linear; 1 = standard-range white) is multiplied by.
        func factor(at y: Double) -> Double {
            let t = min(1, max(0, (y - knee) / max(0.0001, 1 - knee)))
            return lift * (1 + (gain - 1) * (3 * t * t - 2 * t * t * t))
        }

        /// The same curve as the polynomial Core Image is handed, in `t` = how far `y` is from the knee to white
        /// (0…1): `a0 + a1·t + a2·t² + a3·t³`.
        var polynomial: (a0: Double, a1: Double, a2: Double, a3: Double) {
            let a = lift * (gain - 1)
            return (lift, 0, 3 * a, -2 * a)
        }

        /// Nothing is stretched: the picture is only placed at the reference's white.
        var isFlat: Bool { gain <= 1.001 }
    }

    /// The most a highlight is ever stretched, whatever a reference measures (a reading far beyond it is a
    /// mistake, and a picture stretched that far falls apart).
    static let mostGain = 6.0
    static let knee = 0.5

    /// The curve for a reference whose white is at `white` and whose brightest is `peak` (both in the same
    /// linear units, 1 = standard-range white).
    static func tone(peak: Double, white: Double) -> Tone {
        let w = white.isFinite ? min(6, max(1, white)) : 1
        let p = peak.isFinite ? peak : w
        return Tone(lift: w, gain: min(mostGain, max(1, p / w)), knee: knee)
    }

    /// The value below which `p` (0…1) of `sorted` lies. `sorted` must be in rising order.
    static func percentile(_ sorted: [Float], _ p: Double) -> Double {
        guard !sorted.isEmpty else { return 0 }
        let at = min(Double(sorted.count - 1), max(0, p * Double(sorted.count - 1)))
        let low = Int(at.rounded(.down)), high = min(sorted.count - 1, low + 1)
        let part = at - Double(low)
        return Double(sorted[low]) * (1 - part) + Double(sorted[high]) * part
    }

    // MARK: Which details go across

    /// A metadata key that must **not** be copied from the reference: what ties a video to one particular
    /// other file (a Live Photo's pairing — copied, the new video would claim to be that photo's moving half).
    static func drops(key: String) -> Bool {
        let k = key.lowercased()
        return k.contains("content.identifier") || k.contains("live-photo") || k.contains("still-image-time")
            || k.contains("livephoto")
    }

    /// The ending the new video has afterwards: made HDR it is a QuickTime movie (`mov`); mimicking a video it
    /// takes that video's container, so that every detail the reference carries has somewhere to go; otherwise
    /// its own.
    static func ending(video: String, reference: String?, referenceIsVideo: Bool, mimic: Bool, hdr: Bool) -> String {
        let known = ["mov", "mp4", "m4v"]
        let own = known.contains(video.lowercased()) ? video.lowercased() : "mp4"
        if hdr { return "mov" }
        if mimic, referenceIsVideo, let r = reference?.lowercased(), known.contains(r) { return r }
        return own
    }

    // MARK: Dates and places, as a video's metadata writes them

    /// A place as ISO 6709 ("+40.68920-074.04450/", with the height when it is known).
    static func iso6709(latitude: Double, longitude: Double, altitude: Double? = nil) -> String? {
        guard latitude.isFinite, longitude.isFinite, abs(latitude) <= 90, abs(longitude) <= 180,
              !(latitude == 0 && longitude == 0) else { return nil }
        var s = String(format: "%+09.5f%+010.5f", latitude, longitude)
        if let altitude, altitude.isFinite { s += String(format: "%+.3f", altitude) }
        return s + "/"
    }

    /// A photo's own date ("2024:06:01 14:03:22", with its "-05:00" when the camera wrote one) as the moment
    /// it names and the minutes its clock was from UTC (nil: the camera didn't say — the phone's own zone).
    static func exifDate(_ text: String, offset: String?) -> (date: Date, minutes: Int?)? {
        let parts = text.trimmingCharacters(in: .whitespaces).split(whereSeparator: { $0 == ":" || $0 == " " || $0 == "-" || $0 == "T" })
            .compactMap { Int($0.prefix { $0.isNumber }) }
        guard parts.count >= 6, parts[0] > 1900, (1...12).contains(parts[1]), (1...31).contains(parts[2]),
              (0...23).contains(parts[3]), (0...59).contains(parts[4]), (0...60).contains(parts[5]) else { return nil }
        let minutes = offset.flatMap(zoneMinutes)
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = minutes.flatMap { TimeZone(secondsFromGMT: $0 * 60) } ?? .current
        var c = DateComponents()
        c.year = parts[0]; c.month = parts[1]; c.day = parts[2]; c.hour = parts[3]; c.minute = parts[4]; c.second = min(59, parts[5])
        guard let date = calendar.date(from: c) else { return nil }
        return (date, minutes)
    }

    /// "+05:30" / "-0500" / "Z" as minutes from UTC.
    static func zoneMinutes(_ text: String) -> Int? {
        let t = text.trimmingCharacters(in: .whitespaces)
        if t == "Z" || t == "z" { return 0 }
        guard let sign = t.first, sign == "+" || sign == "-" else { return nil }
        let digits = t.dropFirst().filter(\.isNumber)
        guard digits.count == 4 || digits.count == 2, let hours = Int(digits.prefix(2)), hours <= 14 else { return nil }
        let mins = digits.count == 4 ? (Int(digits.suffix(2)) ?? 0) : 0
        guard mins < 60 else { return nil }
        return (sign == "-" ? -1 : 1) * (hours * 60 + mins)
    }

    /// A moment as a video's creation date is written, in the clock it was taken by ("2024-06-01T14:03:22-0500").
    static func videoDate(_ date: Date, minutes: Int?) -> String {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.calendar = Calendar(identifier: .gregorian)
        f.timeZone = minutes.flatMap { TimeZone(secondsFromGMT: $0 * 60) } ?? .current
        f.dateFormat = "yyyy-MM-dd'T'HH:mm:ssZ"
        return f.string(from: date)
    }
}
