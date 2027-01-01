import Foundation
import AVFoundation
import Photos
import UIKit

/// Where a result goes on the timeline.
enum VZAIPlacement: Equatable {
    /// In place of the stretch it was made from (`fit`: in exactly that stretch's time).
    case replace(fit: Bool)
    /// A clip of its own at the cut nearest the playhead.
    case insertAtPlayhead
    /// A clip of its own straight after clip `id` (a transition, an extension at the end).
    case insertAfter(String)
    /// …or straight before it (an extension at the start).
    case insertBefore(String)
    /// Over the picture from the playhead, with the sound of what is there carrying on (B-roll).
    case cutaway
    /// In the place of clip `id`, whole (new footage instead of a clip).
    case swap(String)
}

/// **AI Director's hand on the editor.** A result becomes media of the project — copied into the project's own
/// `media` folder, so the project never depends on AI Director's working files — and then one ordinary,
/// undoable edit puts it on the timeline (`VZAITimeline` does the arithmetic). Nothing is ever applied by
/// itself: a generation that finishes while the project is being edited waits in the queue until this is asked
/// for, and is then checked against the project **as it is now**.
extension VEEditorSession {
    /// Why `job`'s result can't take the place of what it was made from, in this project as it stands (nil: it can).
    func aiReplaceRefusal(_ job: VZAIJob) -> String? {
        guard job.projectID == project.id.uuidString else { return "This was made in another project. It can be inserted here instead." }
        return VZAITimeline.refusal(in: project, clipID: job.clipID, mediaID: job.mediaID,
                                    start: job.sourceStart.map { VETimeUtil.fromSeconds($0) },
                                    length: job.sourceSeconds.map { VETimeUtil.fromSeconds($0) })?.message
    }

    /// Copies `job`'s result into the project and returns it as media. nil when it couldn't be.
    private func aiImport(_ job: VZAIJob) async -> VEMediaSource? {
        let package = document.packageURL
        let store = self.store
        // (Put on the timeline before, in this project: the copy made then is used again — not a second one.)
        if let have = project.media.first(where: { $0.extra["aiJob"] == .string(job.id) }),
           FileManager.default.fileExists(atPath: store.resolve(have.path, package: package).path) { return have }
        guard let file = VZAIDirector.shared.resultURL(of: job), FileManager.default.fileExists(atPath: file.path) else { return nil }
        let words = String(job.title.prefix(40))
        let copied: URL? = await Task.detached(priority: .userInitiated) {
            let dir = VEDriveLayout.media(package)
            try? DriveWriter.createDirectory(at: dir)
            let name = VENames.unique(VENames.sanitize("AI " + words, fallback: "AI"), ext: file.pathExtension.isEmpty ? "mp4" : file.pathExtension, in: dir)
            let dst = dir.appendingPathComponent(name)
            do { try store.coordinatedCopy(from: file, to: dst) } catch { return nil }
            return dst
        }.value
        guard let copied else { return nil }
        let result = await VEMediaService.shared.importFiles([copied], into: package, existing: project.media, store: store) { _, _ in }
        guard var source = result.sources.first else { return nil }
        source.extra["aiJob"] = .string(job.id)
        return source
    }

    /// Brings files into the project's media **without putting them on the timeline**: the photos and videos
    /// Photo Browser sent as references for a new AI video. (Not an undo step — they are what the project was
    /// made from, and an undo must not take them away.) A file on this drive is only named, as any import
    /// names it; none is ever written to. Returns the media they became, in order.
    func aiImportReferences(_ urls: [URL], progress: (@MainActor (Double, String) -> Void)?) async -> [VEMediaSource] {
        guard !urls.isEmpty, !document.readOnly else { return [] }
        let package = document.packageURL
        let store = self.store
        let result = await VEMediaService.shared.importFiles(urls, into: package, existing: project.media, store: store) { f, name in
            Task { @MainActor in progress?(f, name) }
        }
        if result.driveLost { driveLost = true; monitor.report(NSError(domain: NSPOSIXErrorDomain, code: Int(ENODEV))) }
        importSkipped = result.skipped
        let sources = result.sources
        document.updateMedia { media in
            for s in sources where !media.contains(where: { $0.id == s.id }) { media.append(s) }
        }
        return sources
    }

    /// Puts `job`'s result on the timeline. Returns what went wrong, in words; nil when it is done.
    @discardableResult
    func aiApply(_ job: VZAIJob, _ how: VZAIPlacement, audio: VZAIAudioMode) async -> String? {
        if document.readOnly { return "This project is open read-only." }
        if document.inTransaction { return "Finish the tool that is open (✓ or ✕) first." }
        if case .replace = how, let refusal = aiReplaceRefusal(job) { return refusal }
        guard let source = await aiImport(job) else { return "The result couldn't be copied into the project — is the drive there, and is there room?" }
        // (The project may have changed while the file was being copied: everything is decided from it as it is now.)
        if document.readOnly || document.inTransaction { return "The project changed while the result was being added. Try again." }
        let playhead = playback.currentTime
        let joins = job.request.action == .transition || job.request.action == .extend
        let frame = VETimeUtil.frame(project.settings.frameRate)
        var problem: String?
        var newID: String?
        let label: String
        switch how {
        case .replace: label = "AI edit"
        case .cutaway: label = "AI B-roll"
        default: label = job.request.action == .transition ? "AI transition" : "Add AI clip"
        }
        edit(label) { p in
            switch how {
            case .replace(let fit):
                guard let clip = job.clipID, let media = job.mediaID, let start = job.sourceStart, let seconds = job.sourceSeconds else {
                    problem = VZAITimeline.Refusal.clipGone.message; return
                }
                switch VZAITimeline.replace(in: &p, clipID: clip, mediaID: media, start: VETimeUtil.fromSeconds(start), length: VETimeUtil.fromSeconds(seconds),
                                            with: source, fit: fit, audio: audio, job: job.id) {
                case .success(let id): newID = id
                case .failure(let why): problem = why.message
                }
            case .cutaway:
                switch VZAITimeline.cutaway(in: &p, at: playhead, result: source, job: job.id) {
                case .success(let id): newID = id
                case .failure(let why): problem = why == .clipGone ? "Put the playhead on a video clip to lay B-roll over it." : why.message
                }
            case .insertAtPlayhead:
                let cuts = p.mainCuts()
                let index = cuts.enumerated().min(by: { abs($0.element - playhead) < abs($1.element - playhead) })?.offset ?? p.tracks.main.count
                newID = VZAITimeline.insert(in: &p, result: source, at: index, audio: audio, job: job.id)
            case .insertAfter(let id):
                let index = p.mainIndex(of: id).map { $0 + 1 } ?? p.tracks.main.count
                // (A transition and an extension begin on the frame the clip before ends on — and a transition
                // ends on the frame the next clip begins on: those frames are left out, not shown twice.)
                newID = VZAITimeline.insert(in: &p, result: source, at: index, audio: audio, job: job.id,
                                            trimStart: joins ? frame : 0, trimEnd: job.request.action == .transition ? frame : 0)
            case .insertBefore(let id):
                newID = VZAITimeline.insert(in: &p, result: source, at: p.mainIndex(of: id) ?? 0, audio: audio, job: job.id,
                                            trimEnd: joins ? frame : 0)
            case .swap(let id):
                switch VZAITimeline.swap(in: &p, clipID: id, result: source, audio: audio, job: job.id) {
                case .success(let made): newID = made
                case .failure(let why): problem = why.message
                }
            }
        }
        if let problem { return problem }
        if let newID { selectedClipID = newID; selectedOverlayID = nil }
        // What this video was made from, noted on the media it has become — so that an export with it on the
        // timeline carries those tags (and "AI"), as it carries any source's.
        let carried = VZNotes.Source(tags: VideozaLink.union([job.carryTags ?? [], ["AI"]]), origin: job.carryOrigins?.first)
        let folder = job.carryFolder
        document.updateExtra { VZNotes.note([source.id: carried], folderRel: folder, marker: nil, in: &$0) }
        VZAIDirector.shared.markApplied(job.id)
        if source.isHDR == false, project.settings.hdr {
            toast = "Added. The AI video is standard range, in an HDR project — it is shown at ordinary brightness."
        } else {
            toast = "Added to the timeline. Undo takes it off again."
        }
        return nil
    }

    /// The selected AI clip goes back to the original it took the place of.
    func aiRevertSelected() {
        guard let clip = selectedClip, clip.aiOriginal != nil, !document.readOnly, !document.inTransaction else { return }
        let id = clip.id
        let job = clip.aiJob
        var done = false
        edit("Revert to original") { p in done = VZAITimeline.revert(in: &p, clipID: id) }
        if done {
            toast = "Back to the original."
            if let job { VZAIDirector.shared.markUnapplied(job) }
        } else {
            toast = "The original video is no longer in this project."
        }
    }

    /// The timeline as it looks at `time` — every look, crop and overlay drawn — as a JPEG in a temporary place
    /// (nil when it couldn't be drawn). A transition and an extension are made from these, so that what is
    /// generated joins what the viewer actually sees, not the untouched camera file.
    func aiTimelineFrame(at time: VETime) async -> URL? {
        let p = document.project
        guard p.duration > 0 else { return nil }
        let package = document.packageURL
        let store = self.store
        let t = max(0, min(time, p.duration - 1))
        return await Task.detached(priority: .userInitiated) { () -> URL? in
            guard let built = try? await VECompositionBuilder.build(p, package: package, store: store),
                  let image = await VEFrameRenderer.image(of: built, at: t, maxPixel: 2160),
                  let data = image.jpegData(compressionQuality: 0.95) else { return nil }
            let dir = FileManager.default.temporaryDirectory.appendingPathComponent("vzai-picks", isDirectory: true)
            try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            let file = dir.appendingPathComponent(UUID().uuidString + ".jpg")
            return (try? data.write(to: file)) != nil ? file : nil
        }.value
    }

    /// The selected clip's stretch of its video, in seconds of the file — what AI Director works on.
    var aiSelection: (clip: VEClip, source: VEMediaSource, url: URL)? {
        guard let clip = selectedClip, clip.kind == .video, let source = project.source(clip.mediaId) else { return nil }
        return (clip, source, store.resolve(source.path, package: document.packageURL))
    }
}

nonisolated enum VZAIPhotos {
    /// Saves a finished video or picture to the Photos library (add-only access).
    @concurrent static func save(_ file: URL, isVideo: Bool) async -> String? {
        let status = await PHPhotoLibrary.requestAuthorization(for: .addOnly)
        guard status == .authorized || status == .limited else { return "Allow Videoza to add to Photos in Settings." }
        do {
            try await PHPhotoLibrary.shared().performChanges {
                if isVideo { PHAssetChangeRequest.creationRequestForAssetFromVideo(atFileURL: file) }
                else { PHAssetChangeRequest.creationRequestForAssetFromImage(atFileURL: file) }
            }
            return nil
        } catch {
            return "Photos didn't take it."
        }
    }
}
