import Foundation
import os
import AVFoundation
import CoreImage
import ImageIO
import UIKit
import Photos
import UserNotifications
import VideoToolbox

// MARK: - Settings

nonisolated enum VEExportQuality: String, CaseIterable, Sendable {
    case lower, recommended, higher, custom
    var label: String {
        switch self {
        case .lower: return "Lower"
        case .recommended: return "Recommended"
        case .higher: return "Higher"
        case .custom: return "Custom"
        }
    }
}

nonisolated enum VEExportCodec: String, CaseIterable, Sendable {
    case h264, hevc
    var label: String { self == .h264 ? "H.264" : "HEVC" }
}

nonisolated struct VEExportSettings: Sendable, Equatable {
    var resolution: VEResolution
    var frameRate: Int
    var quality: VEExportQuality
    var customMbps: Double
    var codec: VEExportCodec
    var fileName: String
    var saveToPhotos: Bool
    /// 10-bit HEVC in BT.2020 / HLG (CAN-7). Off exports an HDR project tone-mapped to SDR.
    var hdr: Bool
    /// Videoza: a clip that the export enlarges (a 1080p clip in a 4K export) is sharpened to match.
    var sharpenUpscale: Bool = true

    /// HDR is only expressible in HEVC Main 10; the codec picker is overridden when HDR is on.
    var effectiveCodec: VEExportCodec { hdr ? .hevc : codec }

    /// EXP-3 Recommended table (Mb/s): [resolution: (30 fps, 60 fps)].
    static func recommendedMbps(resolution: VEResolution, frameRate: Int, codec: VEExportCodec) -> Double {
        let h264: [VEResolution: (Double, Double)] = [.p480: (2.5, 3.75), .p720: (6, 9), .p1080: (12, 18), .p1440: (24, 36), .p2160: (45, 70)]
        let hevc: [VEResolution: (Double, Double)] = [.p480: (1.8, 2.7), .p720: (4, 6), .p1080: (8, 12), .p1440: (16, 24), .p2160: (30, 45)]
        let row = (codec == .h264 ? h264 : hevc)[resolution] ?? (12, 18)
        // Nearest row scaled by frame rate.
        if frameRate <= 30 { return row.0 * Double(frameRate) / 30 }
        return row.1 * Double(frameRate) / 60
    }

    var videoBitrateBps: Int {
        let rec = Self.recommendedMbps(resolution: resolution, frameRate: frameRate, codec: effectiveCodec)
        let mbps: Double
        switch quality {
        case .lower: mbps = rec * 0.6
        case .recommended: mbps = rec
        case .higher: mbps = rec * 1.6
        case .custom: mbps = max(1, min(120, customMbps))
        }
        return Int((mbps * 1_000_000).rounded())
    }

    var audioBitrateBps: Int {
        switch quality {
        case .lower: return 192_000
        case .higher, .custom: return 320_000
        case .recommended: return 256_000
        }
    }

    /// Estimated output size: bitrate × duration plus 3 % container overhead (EXP-1).
    func estimatedBytes(duration: VETime) -> Int64 {
        let secs = VETimeUtil.seconds(duration)
        return Int64(Double(videoBitrateBps + audioBitrateBps) / 8 * secs * 1.03)
    }

    static func codecDefault(for resolution: VEResolution) -> VEExportCodec {
        resolution == .p1440 || resolution == .p2160 ? .hevc : .h264
    }
}

// MARK: - Pre-flight (EXP-2)

nonisolated struct VEPreflightReport: Sendable, Equatable {
    var blockers: [VEError] = []
    var warnings: [String] = []
    var estimatedBytes: Int64 = 0
    var freeBytes: Int64?
    var ok: Bool { blockers.isEmpty }
}

nonisolated enum VEExportPreflight {
    static func check(project: VEProject, settings: VEExportSettings, store: VEDriveStore, package: URL) -> VEPreflightReport {
        var r = VEPreflightReport()
        let dur = project.duration
        r.estimatedBytes = settings.estimatedBytes(duration: dur)
        if !store.isReachable() { r.blockers.append(.driveUnavailable); return r }
        if store.isReadOnly { r.blockers.append(.readOnlyVolume) }
        if dur <= 0 { r.warnings.append("The project is empty.") }
        // Missing media blocks export (STO-10).
        let missing = project.allClips.filter { c in
            guard let s = project.source(c.mediaId) else { return true }
            return !FileManager.default.fileExists(atPath: store.resolve(s.path, package: package).path)
        }
        if !missing.isEmpty { r.blockers.append(.missingMedia(missing.map(\.id))) }
        // Videoza: a clip that plays backwards is exported from its reversed copy — without it the clip
        // would come out playing forwards, so the export waits for it instead.
        let unreversed = project.reversedSources.filter { id in
            guard let made = project.source(id)?.derived.reversed else { return true }
            return !FileManager.default.fileExists(atPath: store.resolve(made, package: package).path)
        }
        if !unreversed.isEmpty { r.blockers.append(.exportFailed(VZReverser.waitingMessage)) }
        if let free = store.freeSpace() {
            r.freeBytes = free
            let needed = Int64(Double(r.estimatedBytes) * 1.5)
            if free < needed { r.blockers.append(.insufficientSpace(neededBytes: needed - free)) }
        }
        if let limit = store.maxFileSize, r.estimatedBytes > limit { r.blockers.append(.fileTooLargeForVolume(limitBytes: limit)) }
        if dur > 30 * 60 * VETimeUtil.second { r.warnings.append("Projects over 30 minutes take a while to export. Keep the app open.") }
        // Audio past the main track's end is not exported (AUD-12 / TL-18).
        let overhang = project.tracks.audio.flatMap { $0 }.filter { $0.timelineEnd > dur }
        if !overhang.isEmpty { r.warnings.append("\(overhang.count) audio clip\(overhang.count == 1 ? "" : "s") extend\(overhang.count == 1 ? "s" : "") past the end of the video and will be cut off.") }
        return r
    }
}

// MARK: - Job state (observed by the progress sheet)

@MainActor @Observable final class VEExportJob {
    nonisolated enum Status: Equatable, Sendable {
        case preparing, exporting, paused, finishing, done(URL), failed(VEError), cancelled
    }
    private(set) var status: Status = .preparing
    private(set) var fraction: Double = 0
    private(set) var startedAt = Date()
    private(set) var framesWritten = 0
    private(set) var thumbnail: UIImage?
    private(set) var outputBytes: Int64 = 0
    /// Videoza: iOS has agreed to let this export run on with the app out of sight (a "continued processing"
    /// task — see `VZBackgroundExport`). Where it hasn't, the export waits instead.
    private(set) var runsInBackground = false
    /// …and with the graphics chip. Without it the frames are drawn on the processor while the app is away
    /// (`VZRenderMode`) — slower, and only for a project with no retouch to look for in each frame.
    private(set) var backgroundHasChip = false
    /// Waiting its turn behind another export (`VZExportCenter`).
    var isQueued = false
    /// Whether the project can only be drawn on the chip: a retouch that looks at every frame, or a lens
    /// correction (its own kernel is untried on the processor's renderer).
    private var needsChip = false
    @ObservationIgnored var onFinish: (() -> Void)?
    /// Time spent waiting (not in front), left out of "elapsed" and of the time-left guess.
    private var waited: TimeInterval = 0
    private var waitingSince: Date?
    let settings: VEExportSettings
    let duration: VETime
    @ObservationIgnored private let cancelFlag = VECancelFlag()
    @ObservationIgnored private let gate = VEExportGate()
    @ObservationIgnored private var backgroundTask: UIBackgroundTaskIdentifier = .invalid
    @ObservationIgnored private var observers: [NSObjectProtocol] = []
    @ObservationIgnored private var away = false
    /// The system's continued-processing task, when there is one (`BGContinuedProcessingTask`; kept untyped
    /// because the type only exists from iOS 26).
    @ObservationIgnored var systemTask: AnyObject?
    @ObservationIgnored var systemTitle = ""
    /// A task has been asked of iOS for this export and not yet ended (so it isn't asked for twice).
    @ObservationIgnored var askedForTask = false

    init(settings: VEExportSettings, duration: VETime) {
        self.settings = settings
        self.duration = duration
    }

    var elapsed: TimeInterval {
        Date().timeIntervalSince(startedAt) - waited - (waitingSince.map { Date().timeIntervalSince($0) } ?? 0)
    }
    var remaining: TimeInterval? {
        guard fraction > 0.02, status != .paused else { return nil }
        return elapsed / fraction - elapsed
    }
    var isRunning: Bool { status == .preparing || status == .exporting || status == .paused || status == .finishing }

    func cancel() {
        cancelFlag.cancel()
        gate.release()
        if status == .preparing || status == .paused { status = .cancelled }
        // (One that never started has nothing running to end it.)
        if isQueued { isQueued = false; onFinish?() }
    }

    /// True while the export can't go on where it is: the app is away and nothing lets it carry on there.
    var waitsForTheApp: Bool { status == .paused }

    /// Runs the export. Leaving the app no longer ends it (EXP-7 used to cancel it when the few minutes iOS
    /// allows ran out): see `VEExportService` and `resignedActive` below.
    func start(project: VEProject, package: URL, store: VEDriveStore) {
        startedAt = Date()
        isQueued = false
        UIApplication.shared.isIdleTimerDisabled = true
        watchTheApp()
        // Begun with the app already away (its turn came up in the queue there): it waits like any other.
        if UIApplication.shared.applicationState != .active { resignedActive() }
        VZRenderMode.softwareFailed = false
        let flag = cancelFlag
        let gate = self.gate
        let settings = self.settings
        // What this export has to get through, for the next one's time guess (`VZExportPace`).
        let canvas = project.settings.canvas.scaled(to: settings.resolution)
        let retouched = project.tracks.main.contains { $0.fx?.needsAnalysis == true }
        needsChip = project.tracks.main.contains { ($0.fx?.needsAnalysis ?? false) || !($0.fx?.lens.isOff ?? true) }
        systemTitle = "Exporting \(settings.fileName)"
        let work = Double(max(1, canvas.width * canvas.height)) / 1_000_000 * Double(max(1, settings.frameRate)) * VETimeUtil.seconds(project.duration)
        Task {
            // Asked before the export begins: the question itself takes the app out of "active" for a moment,
            // which would otherwise hold an export that had only just started.
            _ = try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound])
            VZBackgroundExport.begin(for: self, title: "Exporting \(settings.fileName)")
            let result = await VEExportService.run(project: project, package: package, store: store, settings: settings, cancel: flag,
                                                   gate: gate) { [weak self] update in
                Task { @MainActor in self?.apply(update) }
            }
            switch result {
            case .success(let url):
                outputBytes = store.fileSize(url)
                fraction = 1
                // (A very short export is mostly setting up, and says little about the pace.)
                if elapsed >= 5 { VZExportPace.note(work / max(0.5, elapsed - 2), retouched: retouched) }
                status = .done(url)
                if settings.saveToPhotos { Self.saveCopyToPhotos(url) }
                if away { Self.notify("Export finished", "\(settings.fileName) is ready in Videoza.") }
            case .failure(let e):
                status = flag.isCancelled ? .cancelled : .failed(e)
                if away, !flag.isCancelled { Self.notify("Export didn't finish", "Open Videoza to see what went wrong.") }
            }
            VZBackgroundExport.end(for: self, success: { if case .done = status { return true } else { return false } }())
            VZRenderMode.setSoftware(false)
            VZRenderMode.setAway(false)
            observers.forEach { NotificationCenter.default.removeObserver($0) }
            observers.removeAll()
            UIApplication.shared.isIdleTimerDisabled = false
            endBackgroundTask()
            onFinish?()
        }
    }

    // MARK: Leaving the app and coming back (Videoza)

    private func watchTheApp() {
        let nc = NotificationCenter.default
        observers.append(nc.addObserver(forName: UIApplication.willResignActiveNotification, object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor [weak self] in self?.resignedActive() }
        })
        observers.append(nc.addObserver(forName: UIApplication.didEnterBackgroundNotification, object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor [weak self] in self?.wentAway() }
        })
        observers.append(nc.addObserver(forName: UIApplication.didBecomeActiveNotification, object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor [weak self] in self?.cameBack() }
        })
    }

    /// The app is about to be out of front — the Home gesture, the app switcher, a lock, but also Control
    /// Centre or a call's banner. The export is held **now**, while the encoder can still close what it has
    /// written: a moment later, in the background, iOS has taken it away. (If the app doesn't go anywhere after
    /// all, the export carries straight on and the only cost is that the file is joined from two parts.)
    private func resignedActive() {
        guard isRunning else { return }
        if runsInBackground {
            // iOS lets it run on. With the chip, as it is; without, on the processor — unless a retouch needs
            // the chip to look at each frame, or the processor's way has already failed once in this export.
            if backgroundHasChip { VZRenderMode.setAway(true); return }
            if !needsChip, !VZRenderMode.softwareFailed { VZRenderMode.setSoftware(true); VZRenderMode.setAway(true); return }
        }
        VZRenderMode.setAway(true)
        gate.hold()
        if waitingSince == nil { waitingSince = Date() }
        // A little time to close the stretch under way, which iOS allows.
        if backgroundTask == .invalid {
            backgroundTask = UIApplication.shared.beginBackgroundTask(withName: "Videoza.export.hold") { [weak self] in
                Task { @MainActor [weak self] in self?.endBackgroundTask() }
            }
        }
    }

    private func wentAway() {
        away = true
        guard isRunning, gate.isHeld else { return }
        Self.notify("Export paused at \(Int(fraction * 100))%",
                    "iOS doesn't let Videoza make video in the background. Open it and the export carries on from where it stopped.")
    }

    private func cameBack() {
        away = false
        // (In this order: once "away" is off, nothing can take a new hold — `hold(if:)` — and then any hold
        // there is, is let go below.)
        VZRenderMode.setAway(false)
        VZRenderMode.setSoftware(false)
        // An export whose turn came while the app was away couldn't ask iOS for leave to run on; ask now.
        if isRunning, !isQueued, systemTask == nil { VZBackgroundExport.begin(for: self, title: systemTitle) }
        UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [Self.noticeID])
        if let since = waitingSince { waited += Date().timeIntervalSince(since); waitingSince = nil }
        gate.release()
        endBackgroundTask()
    }

    /// iOS has granted (true) or taken back (false) the right to run on out of sight.
    func systemTaskChanged(granted: Bool, chip: Bool = false) {
        runsInBackground = granted
        backgroundHasChip = granted && chip
        let gone = UIApplication.shared.applicationState != .active
        // Taken back with the app away: held *first*, and the processor's way left on until the app is back —
        // turned off first, a frame being drawn at that moment would go to the chip, which it may not use.
        if !granted, gone { gate.hold() } else if !granted { VZRenderMode.setSoftware(false) }
        // Granted while the export was being held for leaving the front: it needn't wait any longer — if
        // there is a way for it to draw where the app now is (the chip, or the processor for a plain project).
        if granted, gate.isHeld {
            let away = UIApplication.shared.applicationState != .active
            let onProcessor = away && !backgroundHasChip
            if !onProcessor || (!needsChip && !VZRenderMode.softwareFailed) {
                if onProcessor { VZRenderMode.setSoftware(true) }
                if let since = waitingSince { waited += Date().timeIntervalSince(since); waitingSince = nil }
                gate.release()
                UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [Self.noticeID])
            }
        }
        // Taken back while the app is away: hold, like any other time the app isn't in front.
        if !granted, isRunning, UIApplication.shared.applicationState != .active {
            gate.hold()
            if waitingSince == nil { waitingSince = Date() }
            Self.notify("Export paused at \(Int(fraction * 100))%", "Open Videoza and the export carries on from where it stopped.")
        }
    }

    private func apply(_ u: VEExportService.Update) {
        switch u {
        case .status(let s):
            if isRunning { status = s }
            // (A wait the export took by itself — the processor's way failing — is left out of the times too.)
            if s == .paused, waitingSince == nil { waitingSince = Date() }
            if s == .exporting, !gate.isHeld, let since = waitingSince { waited += Date().timeIntervalSince(since); waitingSince = nil }
        case .progress(let f, let frames):
            fraction = max(fraction, f)
            framesWritten = max(framesWritten, frames)
            VZBackgroundExport.progress(for: self, fraction: fraction, remaining: remaining)
        case .thumbnail(let img): thumbnail = img
        }
    }

    private func endBackgroundTask() {
        if backgroundTask != .invalid { UIApplication.shared.endBackgroundTask(backgroundTask); backgroundTask = .invalid }
    }

    private static let noticeID = "Videoza.export"

    private static func notify(_ title: String, _ body: String) {
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: noticeID, content: content, trigger: nil))
    }

    /// EXP-10: the optional Photos copy; a failure here never fails the export.
    private static func saveCopyToPhotos(_ url: URL) {
        PHPhotoLibrary.requestAuthorization(for: .addOnly) { status in
            guard status == .authorized || status == .limited else { return }
            PHPhotoLibrary.shared().performChanges({
                PHAssetChangeRequest.creationRequestForAssetFromVideo(atFileURL: url)
            }, completionHandler: { _, error in
                if let error { VELog.export.error("Photos copy failed: \(error.localizedDescription)") }
                else {
                    // (Said when it is done: a person who has left the app wants to know the video is in Photos.)
                    let content = UNMutableNotificationContent()
                    content.title = "Saved to Photos"
                    content.body = url.lastPathComponent
                    UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "Videoza.photos", content: content, trigger: nil))
                }
            })
        }
    }
}

// MARK: - Source metadata carried into the export

/// What the exported file says about itself (EXP): the sources' own metadata rather than a fresh
/// "created now" stamp. The creation date is the **oldest capture date** across the media in use
/// (embedded QuickTime creation date or EXIF DateTimeOriginal; file dates only when no source has
/// one), written as both the common and QuickTime keys so Photos, the Files app and this browser
/// all agree. Location, device make/model and the rest ride along from the video that owns that
/// date (or the first video); a photo's GPS fills in location when no video has one.
nonisolated struct VEExportMetadata: @unchecked Sendable {
    var items: [AVMetadataItem] = []
    var date: Date?

    @concurrent static func collect(project: VEProject, package: URL, store: VEDriveStore) async -> VEExportMetadata {
        // Main-track order first so ties resolve to the first clip, then anything else in use.
        var ordered: [VEMediaSource] = []
        for c in project.tracks.main {
            if let s = project.source(c.mediaId), !ordered.contains(where: { $0.id == s.id }) { ordered.append(s) }
        }
        let used = project.usedMediaIDs
        for s in project.media where used.contains(s.id) && !ordered.contains(where: { $0.id == s.id }) { ordered.append(s) }

        var embedded: [(Date, VEMediaSource)] = []
        var fileDates: [Date] = []
        for s in ordered {
            let url = store.resolve(s.path, package: package)
            var d = s.createdAt
            if d == nil, s.kind == .video, let asset = try? await VEAssetCache.shared.asset(for: url),
               let item = try? await asset.load(.creationDate), let v = try? await item.load(.dateValue) {
                d = v
            }
            if let d { embedded.append((d, s)) }
            else if let c = (try? url.resourceValues(forKeys: [.creationDateKey]))?.creationDate { fileDates.append(c) }
        }
        let oldest = embedded.min { $0.0 < $1.0 }
        var result = VEExportMetadata()
        result.date = oldest?.0 ?? (embedded.isEmpty ? fileDates.min() : nil)

        // Donor for the rest of the metadata: the video that owns the oldest date, else the first video.
        let donor = (oldest?.1.kind == .video ? oldest?.1 : nil) ?? ordered.first { $0.kind == .video }
        if let donor, let asset = try? await VEAssetCache.shared.asset(for: store.resolve(donor.path, package: package)),
           let md = try? await asset.load(.metadata) {
            result.items = md.filter { $0.identifier != nil && !isCreationDate($0) }
        }
        if !result.items.contains(where: isLocation) {
            for s in ordered where s.kind == .image {
                if let iso = imageLocationISO6709(store.resolve(s.path, package: package)) {
                    result.items += locationItems(iso)
                    break
                }
            }
        }
        if let d = result.date { result.items += dateItems(d) }
        // Videoza: the project's cover goes into the file as its artwork (what Photo Browser for Mac shows on the
        // video's tile, and what Photo Browser on the iPhone is handed as the video's thumbnail).
        if let cover = try? Data(contentsOf: VEDriveLayout.cover(package)), !cover.isEmpty {
            result.items.removeAll { $0.commonKey == .commonKeyArtwork || $0.identifier == .commonIdentifierArtwork }
            let item = AVMutableMetadataItem()
            item.identifier = .commonIdentifierArtwork
            item.value = cover as NSData
            item.dataType = kCMMetadataBaseDataType_JPEG as String
            result.items.append(item)
        }
        return result
    }

    static func isCreationDate(_ item: AVMetadataItem) -> Bool {
        item.commonKey == .commonKeyCreationDate || item.identifier == .commonIdentifierCreationDate || item.identifier == .quickTimeMetadataCreationDate
    }
    static func isLocation(_ item: AVMetadataItem) -> Bool {
        item.commonKey == .commonKeyLocation || item.identifier == .commonIdentifierLocation || item.identifier == .quickTimeMetadataLocationISO6709
    }

    static func dateItems(_ date: Date) -> [AVMetadataItem] {
        let iso = ISO8601DateFormatter().string(from: date)
        return [AVMetadataIdentifier.commonIdentifierCreationDate, .quickTimeMetadataCreationDate].map { id in
            let item = AVMutableMetadataItem()
            item.identifier = id
            item.value = iso as NSString
            return item
        }
    }

    static func locationItems(_ iso6709: String) -> [AVMetadataItem] {
        [AVMetadataIdentifier.quickTimeMetadataLocationISO6709, .commonIdentifierLocation].map { id in
            let item = AVMutableMetadataItem()
            item.identifier = id
            item.value = iso6709 as NSString
            return item
        }
    }

    /// A photo's EXIF GPS as the `±DD.DDDDD±DDD.DDDDD/` string QuickTime stores.
    static func imageLocationISO6709(_ url: URL) -> String? {
        guard let src = CGImageSourceCreateWithURL(url as CFURL, [kCGImageSourceShouldCache: false] as CFDictionary),
              let props = CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [CFString: Any],
              let gps = props[kCGImagePropertyGPSDictionary] as? [CFString: Any],
              let lat = (gps[kCGImagePropertyGPSLatitude] as? NSNumber)?.doubleValue,
              let lng = (gps[kCGImagePropertyGPSLongitude] as? NSNumber)?.doubleValue else { return nil }
        let latSigned = (gps[kCGImagePropertyGPSLatitudeRef] as? String) == "S" ? -lat : lat
        let lngSigned = (gps[kCGImagePropertyGPSLongitudeRef] as? String) == "W" ? -lng : lng
        guard latSigned.isFinite, lngSigned.isFinite, abs(latSigned) <= 90, abs(lngSigned) <= 180, !(latSigned == 0 && lngSigned == 0) else { return nil }
        return String(format: "%+09.5f%+010.5f/", latSigned, lngSigned)
    }
}

nonisolated final class VECancelFlag: @unchecked Sendable {
    private let lock = NSLock()
    private var flag = false
    var isCancelled: Bool { lock.lock(); defer { lock.unlock() }; return flag }
    func cancel() { lock.lock(); flag = true; lock.unlock() }
}

// MARK: - Pausing (Videoza)

/// Lets the export be held where it is and carried on later. iOS takes the graphics chip and the video encoder
/// away from an app the moment it is no longer in front (on an iPhone there is no permission that keeps them),
/// so an export can't simply run on in the background: it used to be cancelled. Now it **stops at a frame**,
/// keeps what it has made, and goes on from that frame when the app is in front again (`VEExportService.run`).
nonisolated final class VEExportGate: @unchecked Sendable {
    private let condition = NSCondition()
    private var held = false

    var isHeld: Bool { condition.lock(); defer { condition.unlock() }; return held }
    func hold() { condition.lock(); held = true; condition.unlock() }
    /// Holds only if `still` is true at that moment — asked under the gate's own lock, so a `release` that
    /// arrives at the same time can't be followed by a hold nobody will ever undo. Returns whether it held.
    @discardableResult func hold(if still: () -> Bool) -> Bool {
        condition.lock(); defer { condition.unlock() }
        guard still() else { return false }
        held = true
        return true
    }
    func release() { condition.lock(); held = false; condition.broadcast(); condition.unlock() }
    /// Blocks while held. Returns early when `cancel` is set (whoever sets it calls `release` too).
    func waitWhileHeld(cancel: VECancelFlag) {
        condition.lock()
        while held && !cancel.isCancelled { condition.wait(until: Date().addingTimeInterval(0.5)) }
        condition.unlock()
    }
}

// MARK: - Export pipeline (EXP-3, EXP-5, EXP-6)

/// `AVAssetReaderVideoCompositionOutput` (same composition and compositor as preview) →
/// `AVAssetWriter` with explicit bitrate, profile and keyframe interval. Writes to the package's
/// `renders/` on the same volume and renames into `Exports/` on success; a cancel or failure
/// leaves no partial file.
///
/// **Videoza: in stretches, so it can be left and come back to.** The timeline is written a stretch at a time
/// (`stretch` of it, each its own small file, video only but for the first). A video no longer than one stretch
/// that is never held is written in one go, picture and sound together, straight to its final file — exactly as
/// before, with nothing added. Otherwise the stretches are joined at the end without being encoded again
/// (`join`), with the sound, which is encoded once for the whole timeline (it needs neither the graphics chip nor
/// the video encoder). When the export is held (`VEExportGate`) the stretch under way is closed at the frame it
/// has reached and kept; if closing it fails because iOS has already taken the encoder, only that stretch is
/// made again. So leaving the app costs at most one stretch, never the export.
nonisolated enum VEExportService {
    nonisolated enum Update: Sendable {
        case status(VEExportJob.Status)
        case progress(Double, Int)
        case thumbnail(UIImage)
    }

    /// How much of the timeline one stretch covers at most.
    static let stretch = CMTime(seconds: 120, preferredTimescale: 600)

    private nonisolated struct Piece: Sendable { let url: URL; let start: CMTime; let end: CMTime; let whole: Bool }

    private nonisolated enum Outcome: Sendable {
        case finished                       // the stretch asked for, all of it
        case held(CMTime)                   // closed early at this time; the file is good up to it
        case lost(String)                   // nothing usable was made of this stretch
        case failed(VEError)
    }

    /// `@concurrent`: started from the main actor by `VEExportJob`; the pre-flight file checks,
    /// the composition build and the metadata reads must not run there.
    @concurrent static func run(project: VEProject, package: URL, store: VEDriveStore, settings: VEExportSettings, cancel: VECancelFlag,
                                gate: VEExportGate = VEExportGate(),
                                update: @escaping @Sendable (Update) -> Void) async -> Result<URL, VEError> {
        let pre = VEExportPreflight.check(project: project, settings: settings, store: store, package: package)
        if let b = pre.blockers.first { return .failure(b) }
        guard project.duration > 0 else { return .failure(.exportFailed("The project has no clips.")) }

        // The export composition renders at the chosen resolution's canvas, at the chosen rate.
        let exportCanvas = project.settings.canvas.scaled(to: settings.resolution)
        var opts = VECompositionBuilder.Options()
        opts.useProxies = false
        opts.frameRate = settings.frameRate
        opts.hdr = settings.hdr
        opts.upscaleSharpen = settings.sharpenUpscale ? 0.6 : 0
        let built: VEBuiltComposition
        do {
            built = try await VECompositionBuilder.build(project, package: package, store: store, options: opts)
        } catch {
            return .failure(.exportFailed("The timeline couldn't be prepared."))
        }
        built.videoComposition.renderSize = exportCanvas.size
        if !built.missingClipIDs.isEmpty { return .failure(.missingMedia(built.missingClipIDs)) }
        if !built.unreversedClipIDs.isEmpty { return .failure(.exportFailed(VZReverser.waitingMessage)) }

        // What the file says about itself: the sources' metadata with the oldest capture date.
        let metadata = await VEExportMetadata.collect(project: project, package: package, store: store)

        let rendersDir = VEDriveLayout.renders(package)
        let exportsDir = VEDriveLayout.exports(store.editorRoot)
        try? DriveWriter.createDirectory(at: rendersDir)
        try? DriveWriter.createDirectory(at: exportsDir)
        let finalName = VENames.unique(VENames.sanitize(settings.fileName, fallback: "Export"), ext: "mp4", in: exportsDir)
        let partial = rendersDir.appendingPathComponent(".\(finalName).part.mp4")
        // Anything an earlier export left behind under this name (the app was closed part-way).
        func pieceURL(_ n: Int) -> URL { rendersDir.appendingPathComponent(".\(finalName).piece\(n).mp4") }
        let soundURL = rendersDir.appendingPathComponent(".\(finalName).sound.m4a")
        var made: [URL] = [partial, soundURL]
        func clearUp() { for u in made { try? FileManager.default.removeItem(at: u) } }
        clearUp()
        // …and the parts of any export that never finished (the app was closed part-way): nothing else makes
        // hidden files in `renders/`, and only one export of a project runs at a time.
        for name in (try? FileManager.default.contentsOfDirectory(atPath: rendersDir.path)) ?? []
        where name.hasPrefix(".") && (name.hasSuffix(".mp4") || name.hasSuffix(".m4a")) {
            try? FileManager.default.removeItem(at: rendersDir.appendingPathComponent(name))
        }
        store.assertUnderDrive(partial)

        let total = built.duration
        let queue = DispatchQueue(label: "VideoEditor.export", qos: .userInitiated)
        /// Waits out a hold (on the export's own queue — never a thread of the shared pool). False: cancelled.
        func front() async -> Bool {
            if gate.isHeld {
                update(.status(.paused))
                await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
                    queue.async { gate.waitWhileHeld(cancel: cancel); cont.resume() }
                }
            }
            return !cancel.isCancelled
        }
        var pieces: [Piece] = []
        var cursor = CMTime.zero
        var stumbles = 0
        var number = 0
        while cursor < total {
            guard await front() else { clearUp(); return .failure(.cancelled) }
            update(.status(.exporting))
            let end = min(total, cursor + stretch)
            // One go, picture and sound together, when the whole timeline fits in the first stretch.
            let whole = pieces.isEmpty && cursor == .zero && end == total
            let url = whole ? partial : pieceURL(number)
            number += 1
            if !whole { made.append(url) }
            try? FileManager.default.removeItem(at: url)
            let from = cursor
            // A dedicated serial queue (EXP-12): the pump blocks on the writer, which must not tie up a
            // cooperative-pool thread.
            let outcome: Outcome = await withCheckedContinuation { cont in
                queue.async {
                    cont.resume(returning: encode(built: built, to: url, from: from, until: end, withSound: whole, canvas: exportCanvas,
                                                  settings: settings, metadata: whole ? metadata : VEExportMetadata(),
                                                  cancel: cancel, gate: gate, update: update))
                }
            }
            switch outcome {
            case .finished:
                pieces.append(Piece(url: url, start: from, end: end, whole: whole))
                cursor = end
                stumbles = 0
            case .held(let at):
                if at > from {
                    // What was to be the whole file is now only its first part: out of the final file's place,
                    // which the join will write to.
                    var kept = url
                    if whole {
                        kept = pieceURL(number)
                        number += 1
                        made.append(kept)
                        try? FileManager.default.removeItem(at: kept)
                        do { try FileManager.default.moveItem(at: url, to: kept) } catch {
                            try? FileManager.default.removeItem(at: url)
                            continue                       // (couldn't be kept: made again from `from`)
                        }
                    }
                    pieces.append(Piece(url: kept, start: from, end: at, whole: false))
                    cursor = at
                } else {
                    try? FileManager.default.removeItem(at: url)
                }
                stumbles = 0
            case .lost(let why):
                try? FileManager.default.removeItem(at: url)
                // Lost while the frames were being drawn on the processor with the app away: iOS didn't let
                // that way work after all (most likely the encoder). It isn't tried again in this export;
                // the stretch is made again when the app is in front.
                let onProcessor = VZRenderMode.failSoftwareIfOn()
                // …and a stretch lost for any reason while the app is away waits for it to come back rather
                // than being counted as a fault. (Held only if the app is *still* away — see `hold(if:)`.)
                if gate.hold(if: { VZRenderMode.isAway }) || onProcessor { continue }
                // Held: iOS took the encoder before the stretch could be closed — it is made again on return.
                // Not held: a real fault; tried once more, then reported.
                if !gate.isHeld {
                    stumbles += 1
                    if stumbles > 1 { clearUp(); return .failure(.exportFailed(why)) }
                }
            case .failed(let e):
                clearUp()
                return .failure(e)
            }
        }
        if cancel.isCancelled { clearUp(); return .failure(.cancelled) }

        // One piece that is the whole video is already the file. Otherwise: the sound, then the join.
        if !(pieces.count == 1 && pieces[0].whole) {
            // Each of the two steps is tried again once if it fails — most likely because the app was left
            // while it ran — and a video whose sound couldn't be made is a failure, not a silent success.
            var sound: URL?
            if !built.composition.tracks(withMediaType: .audio).isEmpty {
                var ok = false
                for _ in 0..<2 where !ok {
                    guard await front() else { clearUp(); return .failure(.cancelled) }
                    update(.status(.finishing))
                    ok = await withCheckedContinuation { cont in
                        queue.async { cont.resume(returning: encodeSound(built: built, to: soundURL, settings: settings, cancel: cancel)) }
                    }
                    if cancel.isCancelled { clearUp(); return .failure(.cancelled) }
                }
                guard ok else { clearUp(); return .failure(.exportFailed("The video's sound couldn't be made.")) }
                sound = soundURL
            }
            var problem: String? = "The parts of the video couldn't be put together."
            for _ in 0..<2 where problem != nil {
                guard await front() else { clearUp(); return .failure(.cancelled) }
                update(.status(.finishing))
                problem = await join(pieces, sound: sound, to: partial, metadata: metadata, total: total)
            }
            if let problem {
                clearUp()
                return .failure(.exportFailed(problem))
            }
            for u in made where u != partial { try? FileManager.default.removeItem(at: u) }
            DriveWriter.fullSyncFileAndParent(partial)
        }

        update(.status(.finishing))
        let dest = exportsDir.appendingPathComponent(finalName)
        // File-system dates = the oldest source date too, so the browser's date sort, year
        // filter and Age treat the export like the footage it came from. Set on the temp so the
        // final directory entry is written once.
        if let d = metadata.date {
            try? FileManager.default.setAttributes([.creationDate: d, .modificationDate: d], ofItemAtPath: partial.path)
            DriveWriter.fullSync(partial)
        }
        do {
            try store.coordinatedMove(from: partial, to: dest)
            VELog.export.log("exported \(finalName)")
            VELog.file("export \(finalName) ok")
            update(.progress(1, 0))
            return .success(dest)
        } catch {
            try? FileManager.default.removeItem(at: partial)
            if VEDriveStore.isDriveLoss(error) { return .failure(.driveUnavailable) }
            return .failure(.exportFailed("The finished video couldn't be moved into Exports."))
        }
    }

    /// One stretch of the timeline, `from` up to `end`, into its own file.
    private static func encode(built: VEBuiltComposition, to url: URL, from: CMTime, until end: CMTime, withSound: Bool, canvas: VECanvas,
                               settings: VEExportSettings, metadata: VEExportMetadata,
                               cancel: VECancelFlag, gate: VEExportGate, update: @escaping @Sendable (Update) -> Void) -> Outcome {
        let composition = built.composition
        let hdr = built.isHDR
        let reader: AVAssetReader
        let writer: AVAssetWriter
        do {
            reader = try AVAssetReader(asset: composition)
            writer = try AVAssetWriter(outputURL: url, fileType: .mp4)
        } catch {
            return .lost("The encoder couldn't be started.")
        }
        reader.timeRange = CMTimeRange(start: from, end: end)

        // Reader outputs. HDR frames come out of the compositor as 64-bit RGBA half; the reader
        // hands them to the encoder as 10-bit 4:2:0 (the HEVC Main 10 native input).
        let videoTracks = composition.tracks(withMediaType: .video)
        let readerFormat: OSType = hdr ? kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange : kCVPixelFormatType_32BGRA
        let videoOut = AVAssetReaderVideoCompositionOutput(videoTracks: videoTracks,
                                                           videoSettings: [kCVPixelBufferPixelFormatTypeKey as String: readerFormat])
        videoOut.videoComposition = built.videoComposition
        videoOut.alwaysCopiesSampleData = false
        guard reader.canAdd(videoOut) else { return .failed(.exportFailed("The video track couldn't be read.")) }
        reader.add(videoOut)

        let audioTracks = composition.tracks(withMediaType: .audio)
        var audioOut: AVAssetReaderAudioMixOutput?
        if withSound, !audioTracks.isEmpty {
            let a = AVAssetReaderAudioMixOutput(audioTracks: audioTracks, audioSettings: pcmSettings)
            a.audioMix = built.audioMix
            a.audioTimePitchAlgorithm = .spectral
            a.alwaysCopiesSampleData = false
            if reader.canAdd(a) { reader.add(a); audioOut = a }
        }

        // Writer inputs (EXP-3). HDR is HEVC Main 10 tagged BT.2020 / HLG (CAN-7).
        let isHEVC = settings.effectiveCodec == .hevc || hdr
        var compression: [String: Any] = [
            AVVideoAverageBitRateKey: settings.videoBitrateBps,
            AVVideoMaxKeyFrameIntervalDurationKey: 2,
            AVVideoExpectedSourceFrameRateKey: settings.frameRate,
            AVVideoAllowFrameReorderingKey: true,
        ]
        if hdr {
            compression[AVVideoProfileLevelKey] = kVTProfileLevel_HEVC_Main10_AutoLevel as String
        } else {
            compression[AVVideoProfileLevelKey] = isHEVC ? (kVTProfileLevel_HEVC_Main_AutoLevel as String) : AVVideoProfileLevelH264HighAutoLevel
        }
        let color: [String: Any] = hdr
            ? [AVVideoColorPrimariesKey: AVVideoColorPrimaries_ITU_R_2020,
               AVVideoTransferFunctionKey: AVVideoTransferFunction_ITU_R_2100_HLG,
               AVVideoYCbCrMatrixKey: AVVideoYCbCrMatrix_ITU_R_2020]
            : [AVVideoColorPrimariesKey: AVVideoColorPrimaries_ITU_R_709_2,
               AVVideoTransferFunctionKey: AVVideoTransferFunction_ITU_R_709_2,
               AVVideoYCbCrMatrixKey: AVVideoYCbCrMatrix_ITU_R_709_2]
        let videoSettings: [String: Any] = [
            AVVideoCodecKey: isHEVC ? AVVideoCodecType.hevc : AVVideoCodecType.h264,
            AVVideoWidthKey: canvas.width,
            AVVideoHeightKey: canvas.height,
            AVVideoCompressionPropertiesKey: compression,
            AVVideoColorPropertiesKey: color,
        ]
        guard writer.canApply(outputSettings: videoSettings, forMediaType: .video) else {
            let what = hdr ? "10-bit HDR HEVC" : settings.effectiveCodec.label
            return .failed(.exportFailed("This device can't encode \(what) at \(settings.resolution.label)."))
        }
        let videoIn = AVAssetWriterInput(mediaType: .video, outputSettings: videoSettings)
        videoIn.expectsMediaDataInRealTime = false
        guard writer.canAdd(videoIn) else { return .failed(.exportFailed("The video encoder couldn't be configured.")) }
        writer.add(videoIn)

        var audioIn: AVAssetWriterInput?
        if audioOut != nil {
            let a = AVAssetWriterInput(mediaType: .audio, outputSettings: aacSettings(settings))
            a.expectsMediaDataInRealTime = false
            if writer.canAdd(a) { writer.add(a); audioIn = a }
        }
        // Videoza: not "optimised for network use". That made the finished file be written out a second time
        // with its index moved to the front — a full extra pass over a large file on the drive, for the sake
        // of playing while downloading from a web server, which these files never do.
        writer.shouldOptimizeForNetworkUse = false
        writer.metadata = metadata.items

        guard reader.startReading() else {
            return .lost("The timeline couldn't be read: \(reader.error?.localizedDescription ?? "unknown error").")
        }
        guard writer.startWriting() else {
            reader.cancelReading()
            if let e = writer.error, VEDriveStore.isDriveLoss(e) { return .failed(.driveUnavailable) }
            return .lost("The file couldn't be created on the drive.")
        }
        writer.startSession(atSourceTime: from)
        update(.status(.exporting))

        let total = max(0.001, built.duration.seconds)
        let frame = CMTime(value: 1, timescale: CMTimeScale(max(1, settings.frameRate)))
        let group = DispatchGroup()
        let videoQueue = DispatchQueue(label: "VideoEditor.export.video")
        let audioQueue = DispatchQueue(label: "VideoEditor.export.audio")
        let thumbContext = CIContext(options: [.cacheIntermediates: false])
        let state = ExportProgressState(start: from)

        group.enter()
        videoIn.requestMediaDataWhenReady(on: videoQueue) {
            while videoIn.isReadyForMoreMediaData {
                if cancel.isCancelled { videoIn.markAsFinished(); state.finishVideo(group); return }
                // Held: no more frames are asked for. What has been written is closed below. (Once either the
                // picture or the sound has stopped for a hold, the stretch ends there even if the hold has
                // already been let go — or it would finish as a whole file with its sound cut short.)
                if gate.isHeld || state.wasHeld { state.hold(); videoIn.markAsFinished(); state.finishVideo(group); return }
                guard let sb = videoOut.copyNextSampleBuffer() else {
                    videoIn.markAsFinished(); state.finishVideo(group); return
                }
                if !videoIn.append(sb) {
                    state.fail("The encoder rejected a frame: \(writer.error?.localizedDescription ?? "unknown error").")
                    videoIn.markAsFinished(); state.finishVideo(group); return
                }
                let stamp = CMSampleBufferGetPresentationTimeStamp(sb)
                let length = CMSampleBufferGetDuration(sb)
                state.reached(stamp + (length.isValid && length > .zero ? length : frame))
                let pts = stamp.seconds
                let frames = state.bumpFrames()
                if frames % 10 == 0 { update(.progress(min(0.99, pts / total), frames)) }
                // Live thumbnail about once a second (EXP-6).
                if frames % max(1, settings.frameRate) == 0, !VZRenderMode.isSoftware, let pb = CMSampleBufferGetImageBuffer(sb) {
                    let ci = CIImage(cvPixelBuffer: pb)
                    let scale = 240 / max(ci.extent.width, ci.extent.height)
                    let small = ci.transformed(by: CGAffineTransform(scaleX: scale, y: scale))
                    if let cg = thumbContext.createCGImage(small, from: small.extent) { update(.thumbnail(UIImage(cgImage: cg))) }
                }
            }
        }
        if let audioIn, let audioOut {
            group.enter()
            audioIn.requestMediaDataWhenReady(on: audioQueue) {
                while audioIn.isReadyForMoreMediaData {
                    if gate.isHeld || state.wasHeld { state.hold() }
                    if cancel.isCancelled || state.wasHeld { audioIn.markAsFinished(); state.finishAudio(group); return }
                    guard let sb = audioOut.copyNextSampleBuffer() else { audioIn.markAsFinished(); state.finishAudio(group); return }
                    if !audioIn.append(sb) { audioIn.markAsFinished(); state.finishAudio(group); return }
                }
            }
        }
        group.wait()

        if cancel.isCancelled {
            reader.cancelReading(); writer.cancelWriting()
            return .failed(.cancelled)
        }
        if let msg = state.failure {
            reader.cancelReading(); writer.cancelWriting()
            if let e = writer.error, VEDriveStore.isDriveLoss(e) { return .failed(.driveUnavailable) }
            return .lost(msg)
        }
        let heldAt: CMTime? = state.wasHeld ? state.end : nil
        if let heldAt {
            reader.cancelReading()
            guard heldAt > from else { writer.cancelWriting(); return .held(from) }
            writer.endSession(atSourceTime: heldAt)
        } else if reader.status == .failed {
            writer.cancelWriting()
            let e = reader.error
            if let e, VEDriveStore.isDriveLoss(e) { return .failed(.driveUnavailable) }
            return .lost("Reading the timeline failed: \(e?.localizedDescription ?? "unknown error").")
        }
        let done = DispatchSemaphore(value: 0)
        writer.finishWriting { done.signal() }
        done.wait()
        guard writer.status == .completed else {
            let e = writer.error
            if let e, VEDriveStore.isDriveLoss(e) { return .failed(.driveUnavailable) }
            return .lost("Writing the file failed: \(e?.localizedDescription ?? "unknown error").")
        }
        DriveWriter.fullSyncFileAndParent(url)
        if let heldAt { return .held(heldAt) }
        return .finished
    }

    private static let pcmSettings: [String: Any] = [AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: 48_000, AVNumberOfChannelsKey: 2,
                                                     AVLinearPCMBitDepthKey: 16, AVLinearPCMIsFloatKey: false, AVLinearPCMIsBigEndianKey: false,
                                                     AVLinearPCMIsNonInterleaved: false]

    private static func aacSettings(_ settings: VEExportSettings) -> [String: Any] {
        [AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: 48_000, AVNumberOfChannelsKey: 2, AVEncoderBitRateKey: settings.audioBitrateBps]
    }

    /// The whole timeline's sound, by itself (for an export made in stretches). No picture is drawn, so this
    /// needs nothing that iOS withholds in the background, and takes seconds.
    private static func encodeSound(built: VEBuiltComposition, to url: URL, settings: VEExportSettings, cancel: VECancelFlag) -> Bool {
        let tracks = built.composition.tracks(withMediaType: .audio)
        guard !tracks.isEmpty, let reader = try? AVAssetReader(asset: built.composition) else { return false }
        try? FileManager.default.removeItem(at: url)
        guard let writer = try? AVAssetWriter(outputURL: url, fileType: .m4a) else { return false }
        let out = AVAssetReaderAudioMixOutput(audioTracks: tracks, audioSettings: pcmSettings)
        out.audioMix = built.audioMix
        out.audioTimePitchAlgorithm = .spectral
        out.alwaysCopiesSampleData = false
        guard reader.canAdd(out) else { return false }
        reader.add(out)
        let input = AVAssetWriterInput(mediaType: .audio, outputSettings: aacSettings(settings))
        input.expectsMediaDataInRealTime = false
        guard writer.canAdd(input) else { return false }
        writer.add(input)
        guard reader.startReading(), writer.startWriting() else { reader.cancelReading(); return false }
        writer.startSession(atSourceTime: .zero)
        let finished = DispatchSemaphore(value: 0)
        input.requestMediaDataWhenReady(on: DispatchQueue(label: "VideoEditor.export.sound")) {
            while input.isReadyForMoreMediaData {
                guard !cancel.isCancelled, let sb = out.copyNextSampleBuffer(), input.append(sb) else {
                    input.markAsFinished(); finished.signal(); return
                }
            }
        }
        finished.wait()
        if cancel.isCancelled || reader.status == .failed { reader.cancelReading(); writer.cancelWriting(); return false }
        let done = DispatchSemaphore(value: 0)
        writer.finishWriting { done.signal() }
        done.wait()
        return writer.status == .completed
    }

    /// The stretches end to end, with the sound, into one file — the pictures and the sound are copied as they
    /// are, not encoded again. Returns what went wrong, or nil.
    @concurrent private static func join(_ pieces: [Piece], sound: URL?, to url: URL, metadata: VEExportMetadata, total: CMTime) async -> String? {
        let joined = AVMutableComposition()
        guard let video = joined.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid) else {
            return "The parts of the video couldn't be put together."
        }
        do {
            for piece in pieces {
                let asset = AVURLAsset(url: piece.url)
                guard let track = try await asset.loadTracks(withMediaType: .video).first else { return "A part of the video couldn't be read back." }
                let range = try await track.load(.timeRange)
                // Each goes on where the last one ended, so no gap can open between two of them.
                let take = CMTimeRange(start: range.start, duration: min(range.duration, piece.end - piece.start))
                try video.insertTimeRange(take, of: track, at: joined.duration)
            }
            if let sound {
                let asset = AVURLAsset(url: sound)
                if let track = try await asset.loadTracks(withMediaType: .audio).first,
                   let lane = joined.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid) {
                    let range = try await track.load(.timeRange)
                    try lane.insertTimeRange(CMTimeRange(start: range.start, duration: min(range.duration, joined.duration)), of: track, at: .zero)
                }
            }
        } catch {
            return "The parts of the video couldn't be put together: \(error.localizedDescription)"
        }
        guard let session = AVAssetExportSession(asset: joined, presetName: AVAssetExportPresetPassthrough) else {
            return "The parts of the video couldn't be put together."
        }
        try? FileManager.default.removeItem(at: url)
        session.outputURL = url
        session.outputFileType = .mp4
        session.metadata = metadata.items
        session.shouldOptimizeForNetworkUse = false
        nonisolated(unsafe) let running = session
        await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
            running.exportAsynchronously { cont.resume() }
        }
        guard running.status == .completed else {
            return "The parts of the video couldn't be put together: \(running.error?.localizedDescription ?? "unknown error")."
        }
        return nil
    }

    /// Mutable progress shared by the two writer callbacks.
    private nonisolated final class ExportProgressState: @unchecked Sendable {
        private let lock = NSLock()
        private(set) var frames = 0
        private(set) var failure: String?
        /// Where the last frame written ends (the stretch's start until one is).
        private var reachedEnd: CMTime
        private var heldFlag = false
        var end: CMTime { lock.lock(); defer { lock.unlock() }; return reachedEnd }
        var wasHeld: Bool { lock.lock(); defer { lock.unlock() }; return heldFlag }
        private var videoDone = false, audioDone = false
        init(start: CMTime) { reachedEnd = start }
        func bumpFrames() -> Int { lock.lock(); frames += 1; let f = frames; lock.unlock(); return f }
        func reached(_ t: CMTime) { lock.lock(); if t > reachedEnd { reachedEnd = t }; lock.unlock() }
        func hold() { lock.lock(); heldFlag = true; lock.unlock() }
        func fail(_ m: String) { lock.lock(); if failure == nil { failure = m }; lock.unlock() }
        func finishVideo(_ g: DispatchGroup) { lock.lock(); let was = videoDone; videoDone = true; lock.unlock(); if !was { g.leave() } }
        func finishAudio(_ g: DispatchGroup) { lock.lock(); let was = audioDone; audioDone = true; lock.unlock(); if !was { g.leave() } }
    }
}
