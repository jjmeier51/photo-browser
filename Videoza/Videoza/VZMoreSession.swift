import Foundation
import AVFoundation
import CoreMedia
import CoreVideo
import ImageIO
import Vision
import CoreGraphics
import CoreImage

/// The editor's side of painting things out (`VZEraseRegion`): adding and changing regions, the frame on the
/// preview that places one, and following something through the clip.
extension VEEditorSession {
    // MARK: Regions

    func addErase() {
        var r = VZEraseRegion()
        // (A little off the middle each time, so a new one doesn't hide the last.)
        let n = Double(selectedFX.erase.count % 5)
        r.x = 0.5 + 0.06 * n; r.y = 0.5 + 0.05 * n
        setFX("Remove") { $0.erase.append(r) }
        selectedEraseID = r.id
    }

    func updateErase(_ id: String, _ change: (inout VZEraseRegion) -> Void) {
        setFX("Remove") { fx in
            guard let i = fx.erase.firstIndex(where: { $0.id == id }) else { return }
            change(&fx.erase[i])
            fx.erase[i].w = max(0.01, min(0.95, fx.erase[i].w)); fx.erase[i].h = max(0.01, min(0.95, fx.erase[i].h))
            fx.erase[i].x = max(0, min(1, fx.erase[i].x)); fx.erase[i].y = max(0, min(1, fx.erase[i].y))
        }
    }

    func deleteErase(_ id: String) {
        setFX("Remove") { $0.erase.removeAll { $0.id == id } }
        selectedEraseID = selectedFX.erase.first?.id
    }

    private var currentErase: VZEraseRegion? {
        let list = selectedFX.erase
        return list.first { $0.id == selectedEraseID } ?? list.first
    }

    // MARK: The region's frame on the preview

    /// How the selected clip's own frame sits on the canvas: the crop's corner, and crop-pixels → canvas.
    private func clipPlacement() -> (size: CGSize, crop: CGRect, onCanvas: CGAffineTransform)? {
        guard let c = selectedClip, let s = project.source(c.mediaId) else { return nil }
        let size = s.displaySize.cgSize
        guard size.width > 0, size.height > 0 else { return nil }
        let crop = VELayerMath.cropRect(sourceSize: size, crop: c.crop)
        return (size, crop, VELayerMath.placement(cropSize: crop.size, canvasSize: project.settings.canvas.size, transform: c.transform))
    }

    /// Where the region is at the playhead (its own place, or along its track).
    private func eraseCenterNow(_ r: VZEraseRegion) -> (x: Double, y: Double) {
        guard let c = selectedClip, let i = project.mainIndex(of: c.id) else { return (r.x, r.y) }
        let start = project.mainStarts()[i]
        let offset = max(0, playback.currentTime - start)
        return r.center(at: c.sourceRange.start + VETime(Double(offset) * c.rate))
    }

    /// The preview's selection frame, laid over the region being placed — so it is moved and sized with the
    /// same fingers as a clip or a sticker. (It is the region as the *uncorrected* clip shows it: with a lens
    /// correction or a camera angle on the clip, the frame and the patch can sit slightly apart.)
    func eraseGizmo() -> VEGizmoState? {
        guard let r = currentErase, let place = clipPlacement(), let clip = selectedClip else { return nil }
        let canvas = project.settings.canvas.size
        let at = eraseCenterNow(r)
        let inSource = CGPoint(x: CGFloat(at.x) * place.size.width, y: CGFloat(1 - at.y) * place.size.height)
        let onCanvas = CGPoint(x: inSource.x - place.crop.minX, y: inSource.y - place.crop.minY).applying(place.onCanvas)
        let box = CGSize(width: max(2, CGFloat(r.w) * place.size.width), height: max(2, CGFloat(r.h) * place.size.height))
        // The frame is drawn as a "picture" the size of the region, fitted to the canvas and then scaled: the
        // scale that makes it the size the clip's own pixels are drawn at.
        let fit = min(canvas.width / box.width, canvas.height / box.height)
        let clipScale = abs(place.onCanvas.a * place.onCanvas.d - place.onCanvas.b * place.onCanvas.c).squareRoot()
        var t = VETransform()
        t.x = Double((onCanvas.x - canvas.width / 2) / (canvas.width / 2))
        t.y = Double((onCanvas.y - canvas.height / 2) / (canvas.height / 2))
        t.scale = Double(clipScale / max(0.0001, fit))
        t.rotation = clip.transform.rotation
        return VEGizmoState(clipID: r.id, sourceSize: box, crop: VECrop(), transform: t, snapping: false, haptics: false, minScale: 0.004)
    }

    /// A drag or a pinch of that frame: back from the canvas to the clip's own frame.
    func eraseTransform(_ t: VETransform, phase: VEGesturePhase) {
        guard let r = currentErase, let place = clipPlacement() else { return }
        if phase == .began || eraseGestureBase == nil { eraseGestureBase = (r, eraseGizmo()?.transform.scale ?? t.scale) }
        guard let base = eraseGestureBase else { return }
        let canvas = project.settings.canvas.size
        let onCanvas = CGPoint(x: canvas.width / 2 + CGFloat(t.x) * canvas.width / 2, y: canvas.height / 2 + CGFloat(t.y) * canvas.height / 2)
        let local = onCanvas.applying(place.onCanvas.inverted())
        let x = Double((local.x + place.crop.minX) / place.size.width)
        let y = 1 - Double((local.y + place.crop.minY) / place.size.height)
        let grown = base.scale > 0 ? t.scale / base.scale : 1
        updateErase(r.id) { region in
            // A region that follows something is moved as a whole: its track goes with it.
            let now = eraseCenterNow(region)
            let dx = x - now.x, dy = y - now.y
            region.x += dx; region.y += dy
            for i in region.track.indices { region.track[i].x += dx; region.track[i].y += dy }
            region.w = base.region.w * grown; region.h = base.region.h * grown
        }
        if phase == .ended { eraseGestureBase = nil }
    }

    // MARK: Following

    /// Follows what is under the region from the playhead to the end of the clip, and keeps where it went.
    func followErase(_ id: String) {
        guard followTask == nil, let clip = selectedClip, let i = project.mainIndex(of: clip.id),
              let source = project.source(clip.mediaId), let region = selectedFX.erase.first(where: { $0.id == id }) else { return }
        guard clip.kind == .video, !clip.reversed else {
            toast = clip.kind == .video ? "Following isn't available on a reversed clip." : "A photo doesn't move: there is nothing to follow."
            return
        }
        let offset = max(0, playback.currentTime - project.mainStarts()[i])
        let from = clip.sourceRange.start + VETime(Double(offset) * clip.rate)
        let to = clip.sourceRange.start + clip.sourceRange.duration
        guard to - from > 200_000 else { toast = "Move the playhead back: there is too little of the clip left to follow."; return }
        let url = store.resolve(source.path, package: document.packageURL)
        let at = region.center(at: from)
        let box = CGRect(x: at.x - region.w / 2, y: at.y - region.h / 2, width: region.w, height: region.h)
        playback.pause()
        followProgress = 0
        followRun += 1
        let run = followRun
        followTask = Task { [weak self] in
            let points = await VZTracker.follow(url: url, from: from, to: to, box: box) { done in
                Task { @MainActor [weak self] in if let self, self.followRun == run, self.followProgress != nil { self.followProgress = done } }
            }
            // (A follow that was stopped and started again must not be ended by the old one finishing.)
            guard let self, self.followRun == run else { return }
            self.followProgress = nil
            self.followTask = nil
            guard !Task.isCancelled else { return }
            if points.count < 3 {
                self.toast = "It couldn't be followed from here. Try a tighter frame round something with clear edges."
                return
            }
            self.updateErase(id) { $0.track = points }
            let covered = Double((points.last?.t ?? from) - from) / Double(max(1, to - from))
            self.toast = covered > 0.97 ? "Followed to the end of the clip."
                                        : "Followed for \(String(format: "%.1f", VETimeUtil.seconds((points.last?.t ?? from) - from))) s, then lost it — it stays where it was last seen."
        }
    }

    func stopFollowing() {
        followRun += 1
        followTask?.cancel()
        followTask = nil
        followProgress = nil
    }
}

/// Following a thing through a video's frames (Vision's object tracker), for a painted-out region that has to
/// move with it. The frames are read in order from the file, once; nothing is written.
nonisolated enum VZTracker {
    /// `box`: the thing's place at `from`, in fractions of the frame as it is shown (y from the top). Returns
    /// its centre over time — at most about fifteen places a second — up to where it was lost or `to`.
    @concurrent static func follow(url: URL, from: VETime, to: VETime, box: CGRect,
                                   progress: @escaping @Sendable (Double) -> Void) async -> [VZTrackPoint] {
        let asset = AVURLAsset(url: url)
        guard let track = try? await asset.loadTracks(withMediaType: .video).first,
              let reader = try? AVAssetReader(asset: asset) else { return [] }
        let turn = ((try? await track.load(.preferredTransform)).map { VEMediaService.rotation(from: $0) }) ?? .none
        // The frames come as stored; Vision is told which way up they are shown, and answers that way up.
        let orientation: CGImagePropertyOrientation
        switch turn {
        case .rotate90: orientation = .right
        case .rotate180: orientation = .down
        case .rotate270: orientation = .left
        case .none: orientation = .up
        }
        let output = AVAssetReaderTrackOutput(track: track, outputSettings: [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA])
        output.alwaysCopiesSampleData = false
        guard reader.canAdd(output) else { return [] }
        reader.add(output)
        reader.timeRange = CMTimeRange(start: VETimeUtil.cm(from), end: VETimeUtil.cm(to))
        guard reader.startReading() else { return [] }

        let handler = VNSequenceRequestHandler()
        // Vision counts from the bottom left.
        var seen = VNDetectedObjectObservation(boundingBox: CGRect(x: box.minX, y: 1 - box.maxY, width: box.width, height: box.height)
            .intersection(CGRect(x: 0, y: 0, width: 1, height: 1)))
        var points: [VZTrackPoint] = [VZTrackPoint(t: from, x: Double(box.midX), y: Double(box.midY))]
        var lastKept = from
        let span = Double(max(1, to - from))
        var going = true
        while going {
            if Task.isCancelled { reader.cancelReading(); return [] }
            // (Each frame let go before the next is read: a long 4K clip would otherwise pile them up.)
            autoreleasepool {
                guard let sample = output.copyNextSampleBuffer() else { going = false; return }
                guard let frame = CMSampleBufferGetImageBuffer(sample) else { return }
                let t = VETimeUtil.us(CMSampleBufferGetPresentationTimeStamp(sample))
                if t <= from { return }                    // (the first frame is where the box was drawn)
                let request = VNTrackObjectRequest(detectedObjectObservation: seen)
                request.trackingLevel = .accurate
                guard (try? handler.perform([request], on: frame, orientation: orientation)) != nil,
                      let found = request.results?.first as? VNDetectedObjectObservation, found.confidence > 0.25 else { going = false; return }
                seen = found
                if t - lastKept >= 66_000 {
                    lastKept = t
                    let b = found.boundingBox
                    points.append(VZTrackPoint(t: t, x: Double(b.midX), y: 1 - Double(b.midY)))
                    progress(min(1, Double(t - from) / span))
                }
            }
        }
        reader.cancelReading()
        return points
    }
}
