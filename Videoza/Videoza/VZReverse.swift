import Foundation
import AVFoundation
import CoreMedia
import CoreVideo
import VideoToolbox
import UIKit

/// **Playing a clip backwards.** AVFoundation cannot run a video track in reverse — a player item, a composition
/// and an export all read forwards — so, like every editor that offers this, Videoza makes a **reversed copy**
/// of the video once: its frames written out in the opposite order (`VZReverser`). The copy is kept with the
/// project (`media/derived/<id>.reversed.mp4`, named in `VEMediaSource.derived.reversed`); a clip with
/// `reversed` set is played from it (`VECompositionBuilder`), its stretch counted from the copy's other end.
/// The original is only read.
///
/// What it costs and what it leaves out:
/// - making the copy takes time — the whole video is decoded and encoded again, so reckon on about as long as
///   the video plays, more for 4K — once per video, whichever of its clips asks. After that a clip turns
///   round at once, and turning it back costs nothing. (The whole video, not the clip's stretch: a clip can
///   be trimmed wider again afterwards, and split clips share the one copy.)
/// - the copy is the **picture only**: a clip playing backwards has no sound (reversed speech and music are
///   rarely wanted, and a clip's own sound can be put under it from Audio if it is);
/// - the copy is a second encoding of the picture, at a generous rate (it is the source for the export, which
///   encodes once more). HDR video stays HDR (10-bit HEVC, its colour description carried over).
nonisolated enum VZReverser {
    /// Said when an export is asked for while a reversed copy is missing.
    static let waitingMessage = "A clip that plays backwards is still waiting for its reversed copy. Open the project and let Reversing finish — or turn the clip forwards — then export."

    /// The whole job for one video: the copy written beside the project's renders, synced, then moved to
    /// its place. Off the main thread (`@concurrent`); stops with the task that awaits it.
    @concurrent static func make(from url: URL, partial: URL, dest: URL, store: VEDriveStore,
                                 progress: @escaping @Sendable (Double) -> Void) async -> Bool {
        try? DriveWriter.createDirectory(at: partial.deletingLastPathComponent())
        try? DriveWriter.createDirectory(at: dest.deletingLastPathComponent())
        guard await reverse(url, to: partial, progress: progress), !Task.isCancelled else {
            try? FileManager.default.removeItem(at: partial)
            return false
        }
        DriveWriter.fullSync(partial)
        do {
            try? FileManager.default.removeItem(at: dest)
            try store.coordinatedMove(from: partial, to: dest)
            return true
        } catch {
            try? FileManager.default.removeItem(at: partial)
            return false
        }
    }

    /// Writes `url`'s picture backwards into `out`. False when it couldn't, or was stopped (nothing is left behind).
    @concurrent static func reverse(_ url: URL, to out: URL, progress: @escaping @Sendable (Double) -> Void) async -> Bool {
        let asset = AVURLAsset(url: url, options: [AVURLAssetPreferPreciseDurationAndTimingKey: true])
        guard let track = try? await asset.loadTracks(withMediaType: .video).first,
              let duration = try? await asset.load(.duration), duration.seconds > 0.05,
              let size = try? await track.load(.naturalSize), size.width >= 2, size.height >= 2,
              let turn = try? await track.load(.preferredTransform) else { return false }
        let stated = Double((try? await track.load(.nominalFrameRate)) ?? 30)
        let rate = stated >= 1 ? stated : 30             // (a file that gives none)
        let dataRate = Double((try? await track.load(.estimatedDataRate)) ?? 0)
        let format = (try? await track.load(.formatDescriptions))?.first

        // The video's own colour description, so the copy is read back exactly as the original is.
        func tag(_ key: CFString) -> String? {
            format.flatMap { CMFormatDescriptionGetExtension($0, extensionKey: key) as? String }
        }
        let primaries = tag(kCMFormatDescriptionExtension_ColorPrimaries)
        let transfer = tag(kCMFormatDescriptionExtension_TransferFunction)
        let matrix = tag(kCMFormatDescriptionExtension_YCbCrMatrix)
        let hdr = transfer == (kCMFormatDescriptionTransferFunction_ITU_R_2100_HLG as String)
            || transfer == (kCMFormatDescriptionTransferFunction_SMPTE_ST_2084_PQ as String)
        let pixels: OSType = hdr ? kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange

        let width = Int(size.width.rounded()), height = Int(size.height.rounded())
        // Generous: the copy stands in for the original. At least what the original had, and a floor by size.
        let floor = Double(width * height) * (hdr ? 6.0 : 4.5)
        let bitrate = Int(min(120_000_000, max(dataRate * 1.25, floor)))
        var compression: [String: Any] = [
            AVVideoAverageBitRateKey: bitrate,
            AVVideoMaxKeyFrameIntervalDurationKey: 1,
            AVVideoAllowFrameReorderingKey: false,
        ]
        if hdr { compression[AVVideoProfileLevelKey] = kVTProfileLevel_HEVC_Main10_AutoLevel as String }
        var settings: [String: Any] = [
            AVVideoCodecKey: AVVideoCodecType.hevc, AVVideoWidthKey: width, AVVideoHeightKey: height,
            AVVideoCompressionPropertiesKey: compression,
        ]
        if let primaries, let transfer, let matrix {
            settings[AVVideoColorPropertiesKey] = [AVVideoColorPrimariesKey: primaries, AVVideoTransferFunctionKey: transfer,
                                                   AVVideoYCbCrMatrixKey: matrix]
        }

        // Frames are decoded forwards a small run at a time, from the end of the video toward its start, and
        // each run is written out backwards. A run is as many frames as fit in about 320 MB (a dozen of 4K HDR).
        let frameBytes = Double(width * height) * 1.5 * (hdr ? 2 : 1)
        let perRun = max(2, min(60, Int(320_000_000 / max(1, frameBytes))))
        let run = CMTime(seconds: Double(perRun) / max(1, rate), preferredTimescale: 600)

        // (On a queue of its own: the loop below waits on the reader and the writer, which must not hold up a
        // thread of the shared pool.)
        nonisolated(unsafe) let source = asset
        nonisolated(unsafe) let video = track
        nonisolated(unsafe) let output = settings
        let stopped = VZStop()
        return await withTaskCancellationHandler {
            await withCheckedContinuation { (done: CheckedContinuation<Bool, Never>) in
                DispatchQueue(label: "Videoza.reverse", qos: .userInitiated).async {
                    let ok = write(asset: source, track: video, to: out, settings: output, pixels: pixels, turn: turn,
                                   duration: duration, run: run, most: perRun * 2,
                                   frame: CMTime(seconds: 1 / max(1, rate), preferredTimescale: 600),
                                   stopped: stopped, progress: progress)
                    if !ok { try? FileManager.default.removeItem(at: out) }
                    done.resume(returning: ok)
                }
            }
        } onCancel: { stopped.stop() }
    }

    private static func write(asset: AVURLAsset, track: AVAssetTrack, to out: URL, settings: [String: Any], pixels: OSType,
                              turn: CGAffineTransform, duration: CMTime, run: CMTime, most: Int, frame: CMTime, stopped: VZStop,
                              progress: @escaping @Sendable (Double) -> Void) -> Bool {
        try? FileManager.default.removeItem(at: out)
        guard let writer = try? AVAssetWriter(outputURL: out, fileType: .mp4) else { return false }
        // (A video with a colour description the writer won't take is written without one rather than not at all.)
        var settings = settings
        if !writer.canApply(outputSettings: settings, forMediaType: .video) {
            settings[AVVideoColorPropertiesKey] = nil
            guard writer.canApply(outputSettings: settings, forMediaType: .video) else { return false }
        }
        let input = AVAssetWriterInput(mediaType: .video, outputSettings: settings)
        input.expectsMediaDataInRealTime = false
        input.transform = turn                           // (shown the same way up as the original)
        let adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: [
            kCVPixelBufferPixelFormatTypeKey as String: pixels,
        ])
        guard writer.canAdd(input) else { return false }
        writer.add(input)
        writer.shouldOptimizeForNetworkUse = false
        guard writer.startWriting() else { return false }
        writer.startSession(atSourceTime: .zero)

        var ceiling = duration                           // frames at or after this are already written
        var lastWritten = CMTime(value: -1, timescale: 600)
        var failed = false
        var run = run
        while ceiling > .zero, !failed {
            if stopped.isStopped { failed = true; break }
            var from = max(.zero, ceiling - run)
            var tooMany = false
            autoreleasepool {
                // One run, decoded forwards…
                guard let reader = try? AVAssetReader(asset: asset) else { failed = true; return }
                let reading = AVAssetReaderTrackOutput(track: track, outputSettings: [kCVPixelBufferPixelFormatTypeKey as String: pixels])
                guard reader.canAdd(reading) else { failed = true; return }
                reader.add(reading)
                reader.timeRange = CMTimeRange(start: from, end: ceiling)
                guard reader.startReading() else { failed = true; return }
                var frames: [(buffer: CVPixelBuffer, at: CMTime, length: CMTime)] = []
                while let sample = reading.copyNextSampleBuffer() {
                    guard let buffer = CMSampleBufferGetImageBuffer(sample) else { continue }
                    let at = CMSampleBufferGetPresentationTimeStamp(sample)
                    // (Only what belongs to this run: a reader can hand back a frame from just outside it.)
                    guard at >= from, at < ceiling else { continue }
                    let length = CMSampleBufferGetDuration(sample)
                    frames.append((buffer, at, length.isValid && length > .zero ? length : frame))
                    // (More frames in the run than were reckoned on — a frame rate the file understated: the
                    // run is read again, half as long, rather than held in memory whole.)
                    if frames.count > most, run > frame + frame { tooMany = true; break }
                }
                if tooMany { reader.cancelReading(); return }
                if reader.status == .failed { failed = true; return }
                reader.cancelReading()
                // …and written backwards: a frame that ran from `at` for `length` is shown from (end − at − length).
                frames.sort { $0.at < $1.at }
                for f in frames.reversed() {
                    if stopped.isStopped { failed = true; return }
                    var when = duration - f.at - f.length
                    if when < .zero { when = .zero }
                    if when <= lastWritten { when = lastWritten + CMTime(value: 1, timescale: 600) }
                    var waited = 0
                    while !input.isReadyForMoreMediaData, waited < 5000 { usleep(2000); waited += 1 }
                    guard input.isReadyForMoreMediaData, adaptor.append(f.buffer, withPresentationTime: when) else { failed = true; return }
                    lastWritten = when
                }
            }
            if tooMany {
                run = CMTimeMultiplyByFloat64(run, multiplier: 0.5)
                from = ceiling                               // (nothing of this run was written)
                continue
            }
            ceiling = from
            progress(min(1, max(0, 1 - ceiling.seconds / max(0.001, duration.seconds))))
        }
        if failed {
            input.markAsFinished()
            writer.cancelWriting()
            return false
        }
        input.markAsFinished()
        writer.endSession(atSourceTime: duration)
        let finished = DispatchSemaphore(value: 0)
        writer.finishWriting { finished.signal() }
        finished.wait()
        return writer.status == .completed
    }
}

/// A flag one thread sets and another reads.
nonisolated final class VZStop: @unchecked Sendable {
    private let lock = NSLock()
    private var flag = false
    var isStopped: Bool { lock.lock(); defer { lock.unlock() }; return flag }
    func stop() { lock.lock(); flag = true; lock.unlock() }
}

extension VEEditorSession {
    private func reversedCopyExists(_ source: VEMediaSource) -> Bool {
        guard let made = source.derived.reversed else { return false }
        return FileManager.default.fileExists(atPath: store.resolve(made, package: document.packageURL).path)
    }

    private func reversedCopyPlace(_ sourceID: String) -> (rel: String, url: URL) {
        ("media/derived/\(sourceID).reversed.mp4",
         VEDriveLayout.derived(document.packageURL).appendingPathComponent("\(sourceID).reversed.mp4"))
    }

    /// True when `source` has its reversed copy — including one that is in its place but no longer noted on
    /// the media (an undo past the first Reverse takes the note back, not the file), which is noted again
    /// rather than made again.
    private func adoptReversedCopy(of source: VEMediaSource) -> Bool {
        if reversedCopyExists(source) { return true }
        let place = reversedCopyPlace(source.id)
        guard FileManager.default.fileExists(atPath: place.url.path) else { return false }
        let id = source.id
        document.updateMedia { m in if let i = m.firstIndex(where: { $0.id == id }) { m[i].derived.reversed = place.rel } }
        playback.forgetBuild()
        return true
    }

    /// The video behind `sourceID` is being replaced by another file: its reversed copy is of the old one.
    func forgetReversedCopy(of sourceID: String) {
        let url = reversedCopyPlace(sourceID).url
        VEAssetCache.shared.evict(url)
        // (Here and now — one small removal — so that what runs next can't find it and take it for the new file's.)
        try? FileManager.default.removeItem(at: url)
    }

    /// Whether the selected clip is set to play backwards (the tool bar's Reverse / Forwards).
    var selectedPlaysBackwards: Bool { selectedClip?.reversed ?? false }

    /// Turns the selected clip round — backwards if it plays forwards, forwards if backwards. The first time a
    /// video is asked to play backwards its reversed copy is made (`reverseProgress` while it is); after that,
    /// and always on the way back, it is one undoable step and nothing else.
    func toggleReverse() {
        guard reverseTask == nil, !document.inTransaction, let clip = selectedClip, clip.kind == .video,
              let source = project.source(clip.mediaId) else { return }
        if document.readOnly { toast = "This project is open read-only."; return }
        let sound = source.hasAudio && !clip.audioExtracted && !clip.audioMuted
        let done = sound ? "Plays backwards — without its sound." : "Plays backwards."
        if clip.reversed {
            // (Always possible, copy or no copy: it is the way out when a copy can't be made.)
            applyToSelected("Play forwards", commit: true) { $0.reversed = false }
            toast = "Plays forwards again."
            return
        }
        if adoptReversedCopy(of: source) {
            applyToSelected("Reverse", commit: true) { $0.reversed = true }
            toast = done
            return
        }
        let clipID = clip.id
        makeReversedCopy(of: source.id, saying: done) { session in
            session.edit("Reverse") { p in if let i = p.mainIndex(of: clipID) { p.tracks.main[i].reversed = true } }
        }
    }

    /// Clips set to play backwards whose reversed copies aren't there (a duplicated project starts without
    /// them; a relinked video's is of the old file): made again, one video after another. Until then those
    /// clips play forwards, and an export waits (`VEExportService`).
    func remakeReversedCopies() {
        guard reverseTask == nil, !closed, !document.readOnly else { return }
        let package = document.packageURL
        // (Those whose video is on the drive: a missing one has nothing to reverse, and mustn't hold up the rest.)
        let noted = project.media.map(\.derived.reversed)
        let waiting = project.reversedSources.compactMap { project.source($0) }.filter { source in
            !adoptReversedCopy(of: source) && FileManager.default.fileExists(atPath: store.resolve(source.path, package: package).path)
        }
        // (A copy found in its place changes what the project plays from.)
        if project.media.map(\.derived.reversed) != noted { rebuildPreview() }
        guard let next = waiting.first else { return }
        makeReversedCopy(of: next.id, saying: nil) { session in session.remakeReversedCopies() }
    }

    /// Makes `sourceID`'s reversed copy, notes it on the media, and then runs `then` (on success only).
    private func makeReversedCopy(of sourceID: String, saying: String?, then: @escaping (VEEditorSession) -> Void) {
        guard reverseTask == nil, let source = project.source(sourceID) else { return }
        let package = document.packageURL
        let store = self.store
        let url = store.resolve(source.path, package: package)
        guard FileManager.default.fileExists(atPath: url.path) else {
            toast = "This clip's video isn't on the drive, so it can't be reversed."
            return
        }
        // Room for the copy (it can be larger than the original), and to spare.
        let original = (try? url.resourceValues(forKeys: [.fileSizeKey]))?.fileSize.map(Int64.init) ?? 0
        if let free = store.freeSpace(), free < original * 3 + 500_000_000 {
            toast = "There isn't room on the drive to make the reversed copy of this video."
            return
        }
        playback.pause()
        let place = reversedCopyPlace(source.id)
        let rel = place.rel
        let dest = place.url
        // The screen stays awake while it works (nothing is touched meanwhile, so it would lock), and iOS is
        // asked for the little time it gives an app that is left — enough for a short video; a long one left
        // half-way fails cleanly and is made again when asked.
        let wasAwake = UIApplication.shared.isIdleTimerDisabled
        UIApplication.shared.isIdleTimerDisabled = true
        endReverseGrace()
        reverseGrace = UIApplication.shared.beginBackgroundTask(withName: "Videoza.reverse") { [weak self] in
            Task { @MainActor [weak self] in
                self?.reverseTask?.cancel()
                self?.endReverseGrace()
            }
        }
        let partial = VEDriveLayout.renders(package).appendingPathComponent("\(source.id).reversed.part.mp4")
        reverseProgress = 0
        reverseTask = Task { [weak self] in
            let ok = await VZReverser.make(from: url, partial: partial, dest: dest, store: store) { done in
                Task { @MainActor [weak self] in if self?.reverseProgress != nil { self?.reverseProgress = done } }
            }
            UIApplication.shared.isIdleTimerDisabled = wasAwake
            guard let self else { return }
            self.endReverseGrace()
            let stopped = Task.isCancelled
            self.reverseProgress = nil
            self.reverseTask = nil
            guard !self.closed else { return }
            guard ok, !stopped else {
                self.toast = stopped ? "Reversing was stopped." : "The video couldn't be reversed. Keep Videoza open while it works."
                return
            }
            VEAssetCache.shared.evict(dest)             // (a copy of another file may have been read from here)
            self.document.updateMedia { m in if let i = m.firstIndex(where: { $0.id == sourceID }) { m[i].derived.reversed = rel } }
            self.playback.forgetBuild()                 // (the same project, but a file it plays from is new)
            then(self)
            self.rebuildPreview()
            if let saying { self.toast = saying }
        }
    }

    private func endReverseGrace() {
        guard reverseGrace != .invalid else { return }
        UIApplication.shared.endBackgroundTask(reverseGrace)
        reverseGrace = .invalid
    }

    func cancelReverse() {
        reverseTask?.cancel()
    }
}
