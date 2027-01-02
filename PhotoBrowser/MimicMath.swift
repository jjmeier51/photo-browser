import Foundation

/// The arithmetic behind **Mimic All Metadata** (`MediaMimic.swift`) — plain values, Foundation only, so it is
/// compiled and run on Linux (`sh docs/mimic-tests/run.sh`) though the rest can only be run on an iPhone: which
/// details are never copied, which container the video ends up in, and how a date and a place are written for a
/// video.
nonisolated enum MimicMath {
    // MARK: Which details go across

    /// A metadata key that must **not** be copied from the reference: what ties a video to one particular
    /// other file (a Live Photo's pairing — copied, the new video would claim to be that photo's moving half).
    static func drops(key: String) -> Bool {
        let k = key.lowercased()
        return k.contains("content.identifier") || k.contains("live-photo") || k.contains("still-image-time")
            || k.contains("livephoto")
    }

    /// The ending the new video has afterwards: mimicking a video it takes that video's container, so that every
    /// detail the reference carries has somewhere to go; otherwise its own.
    static func ending(video: String, reference: String?, referenceIsVideo: Bool, mimic: Bool) -> String {
        let known = ["mov", "mp4", "m4v"]
        let own = known.contains(video.lowercased()) ? video.lowercased() : "mp4"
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
