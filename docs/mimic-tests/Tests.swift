import Foundation

@main struct Tests {
    static func main() {
        var passed = 0, failed = 0
        func check(_ ok: Bool, _ what: String) {
            if ok { passed += 1 } else { failed += 1; print("FAIL: \(what)") }
        }
        func near(_ a: Double, _ b: Double, _ e: Double = 1e-9) -> Bool { abs(a - b) <= e }

        // --- the tone curve ---
        let tone = MimicMath.tone(peak: 3.6, white: 1.2)
        check(near(tone.lift, 1.2) && near(tone.gain, 3) && near(tone.knee, 0.5), "lift is the reference's white; gain is its peak over its white")
        check(near(tone.factor(at: 0), 1.2) && near(tone.factor(at: 0.18), 1.2) && near(tone.factor(at: 0.5), 1.2),
              "everything up to the knee — shadows, faces — is only placed at the reference's white")
        check(near(tone.factor(at: 1), 3.6), "standard-range white reaches the reference's peak")
        check(near(tone.factor(at: 0.75), 1.2 * 2), "half way from the knee to white, half the stretch")
        var rising = true, smooth = true
        var last = 0.0, lastFactor = tone.factor(at: 0)
        for i in 0...1000 {
            let y = Double(i) / 1000
            let out = y * tone.factor(at: y)
            if out + 1e-12 < last { rising = false }
            if abs(tone.factor(at: y) - lastFactor) > 0.02 { smooth = false }
            last = out; lastFactor = tone.factor(at: y)
        }
        check(rising, "a brighter part of the picture never comes out darker than a dimmer one")
        check(smooth, "the stretch comes in gradually — no step at the knee or at white")
        check(near(tone.factor(at: 1.4), 3.6) && near(tone.factor(at: -0.2), 1.2), "light outside 0…1 is held to the ends of the curve")
        // the polynomial Core Image is handed is the same curve
        let p = tone.polynomial
        var same = true
        for i in 0...100 {
            let t = Double(i) / 100
            let y = tone.knee + t * (1 - tone.knee)
            if !near(p.a0 + p.a1 * t + p.a2 * t * t + p.a3 * t * t * t, tone.factor(at: y), 1e-9) { same = false }
        }
        check(same, "the polynomial handed to Core Image is the curve, point for point")
        // references at the edges
        let dim = MimicMath.tone(peak: 0.8, white: 1.0)
        check(near(dim.gain, 1) && dim.isFlat && near(dim.factor(at: 1), 1), "a reference that never goes above its white stretches nothing")
        check(near(MimicMath.tone(peak: 100, white: 1).gain, MimicMath.mostGain), "a wild reading is held to the most a highlight is ever stretched")
        check(near(MimicMath.tone(peak: .nan, white: .nan).lift, 1) && MimicMath.tone(peak: .nan, white: .nan).isFlat, "a reading that isn't a number changes nothing")
        check(near(MimicMath.tone(peak: 2, white: 0.2).lift, 1) && near(MimicMath.tone(peak: 30, white: 9).lift, 6), "the white is never taken below 1 or above 6")

        // --- percentiles ---
        let values: [Float] = (0...100).map { Float($0) }
        check(near(MimicMath.percentile(values, 0), 0) && near(MimicMath.percentile(values, 1), 100) && near(MimicMath.percentile(values, 0.5), 50)
              && near(MimicMath.percentile(values, 0.999), 99.9, 1e-4), "percentiles of a simple run")
        check(near(MimicMath.percentile([], 0.5), 0) && near(MimicMath.percentile([7], 0.999), 7), "nothing, and one value")

        // --- what is and isn't copied ---
        check(MimicMath.drops(key: "mdta/com.apple.quicktime.content.identifier") && MimicMath.drops(key: "mdta/com.apple.quicktime.live-photo.auto")
              && MimicMath.drops(key: "com.apple.quicktime.still-image-time"), "a Live Photo's pairing is never copied")
        check(!MimicMath.drops(key: "mdta/com.apple.quicktime.creationdate") && !MimicMath.drops(key: "mdta/com.apple.quicktime.location.ISO6709")
              && !MimicMath.drops(key: "mdta/com.apple.quicktime.make") && !MimicMath.drops(key: "uiso/dscp"), "dates, places, the camera and the rest are")

        // --- the ending afterwards ---
        check(MimicMath.ending(video: "mp4", reference: "MOV", referenceIsVideo: true, mimic: true, hdr: false) == "mov", "mimicking a QuickTime movie, the video becomes one (every detail has somewhere to go)")
        check(MimicMath.ending(video: "mp4", reference: "mp4", referenceIsVideo: true, mimic: true, hdr: false) == "mp4", "mimicking an MP4 it stays one")
        check(MimicMath.ending(video: "mp4", reference: "heic", referenceIsVideo: false, mimic: true, hdr: false) == "mp4", "mimicking a photo it keeps its own ending")
        check(MimicMath.ending(video: "mp4", reference: "mov", referenceIsVideo: true, mimic: false, hdr: false) == "mp4", "not mimicking, its own")
        check(MimicMath.ending(video: "mp4", reference: "mp4", referenceIsVideo: true, mimic: true, hdr: true) == "mov", "made HDR it is a QuickTime movie")
        check(MimicMath.ending(video: "webm", reference: nil, referenceIsVideo: false, mimic: false, hdr: false) == "mp4", "an ending that can't be written falls back to mp4")

        // --- places ---
        check(MimicMath.iso6709(latitude: 40.6892, longitude: -74.0445) == "+40.68920-074.04450/", "a place, north and west")
        check(MimicMath.iso6709(latitude: -33.8568, longitude: 151.2153, altitude: 12.5) == "-33.85680+151.21530+12.500/", "south and east, with its height")
        check(MimicMath.iso6709(latitude: 0, longitude: 0) == nil && MimicMath.iso6709(latitude: 91, longitude: 0) == nil
              && MimicMath.iso6709(latitude: .nan, longitude: 3) == nil, "no place is made of 0,0 or of nonsense")

        // --- dates ---
        check(MimicMath.zoneMinutes("-05:00") == -300 && MimicMath.zoneMinutes("+0530") == 330 && MimicMath.zoneMinutes("Z") == 0
              && MimicMath.zoneMinutes("+02") == 120 && MimicMath.zoneMinutes("five") == nil && MimicMath.zoneMinutes("+25:00") == nil, "a clock's distance from UTC")
        if let d = MimicMath.exifDate("2024:06:01 14:03:22", offset: "-05:00") {
            check(d.minutes == -300 && near(d.date.timeIntervalSince1970, 1_717_268_602), "a photo's date with its zone is the moment it names: \(d.date.timeIntervalSince1970)")
            check(MimicMath.videoDate(d.date, minutes: d.minutes) == "2024-06-01T14:03:22-0500", "…and is written for a video in the clock it was taken by: \(MimicMath.videoDate(d.date, minutes: d.minutes))")
        } else { check(false, "a photo's date is read") }
        check(MimicMath.exifDate("2024:06:01 14:03:22", offset: nil)?.minutes == nil, "a camera that gave no zone is not given one")
        check(MimicMath.exifDate("0000:00:00 00:00:00", offset: nil) == nil && MimicMath.exifDate("tomorrow", offset: nil) == nil
              && MimicMath.exifDate("2024:13:01 10:00:00", offset: nil) == nil, "an empty or impossible date is no date")
        check(MimicMath.exifDate("2024-06-01T14:03:22", offset: "+01:00")?.minutes == 60, "a date written with dashes and a T is read too")

        print("\(passed) passed, \(failed) failed")
        if failed > 0 { exit(1) }
    }
}
