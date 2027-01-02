import Foundation

@main struct Tests {
    static func main() {
        var passed = 0, failed = 0
        func check(_ ok: Bool, _ what: String) {
            if ok { passed += 1 } else { failed += 1; print("FAIL: \(what)") }
        }
        func near(_ a: Double, _ b: Double, _ e: Double = 1e-9) -> Bool { abs(a - b) <= e }

        // --- what is and isn't copied ---
        check(MimicMath.drops(key: "mdta/com.apple.quicktime.content.identifier") && MimicMath.drops(key: "mdta/com.apple.quicktime.live-photo.auto")
              && MimicMath.drops(key: "com.apple.quicktime.still-image-time"), "a Live Photo's pairing is never copied")
        check(!MimicMath.drops(key: "mdta/com.apple.quicktime.creationdate") && !MimicMath.drops(key: "mdta/com.apple.quicktime.location.ISO6709")
              && !MimicMath.drops(key: "mdta/com.apple.quicktime.make") && !MimicMath.drops(key: "uiso/dscp"), "dates, places, the camera and the rest are")

        // --- the ending afterwards ---
        check(MimicMath.ending(video: "mp4", reference: "MOV", referenceIsVideo: true, mimic: true) == "mov", "mimicking a QuickTime movie, the video becomes one (every detail has somewhere to go)")
        check(MimicMath.ending(video: "mp4", reference: "mp4", referenceIsVideo: true, mimic: true) == "mp4", "mimicking an MP4 it stays one")
        check(MimicMath.ending(video: "mp4", reference: "heic", referenceIsVideo: false, mimic: true) == "mp4", "mimicking a photo it keeps its own ending")
        check(MimicMath.ending(video: "mp4", reference: "mov", referenceIsVideo: true, mimic: false) == "mp4", "not mimicking, its own")
        check(MimicMath.ending(video: "webm", reference: nil, referenceIsVideo: false, mimic: false) == "mp4", "an ending that can't be written falls back to mp4")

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
