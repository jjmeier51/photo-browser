import SwiftUI
import UIKit
import AVFoundation
import Combine

/// The preview player (PRV-1/2/5/7): one `AVPlayer` whose item is rebuilt from the document after
/// each committed edit (keeping the playhead), with coalesced zero-tolerance seeks for scrubbing,
/// frame stepping, and a stall counter that flips the preview onto proxies.
@MainActor @Observable final class VEPlayback {
    let player = AVPlayer()
    private(set) var currentTime: VETime = 0
    private(set) var isPlaying = false
    private(set) var duration: VETime = 0
    private(set) var usesProxy = false
    private(set) var missingClipIDs: [String] = []
    private(set) var isBuilding = false
    var frameRate = 30
    /// Pixel size of the preview view; the composition renders at this size, capped at 1920 (PRV-3).
    var previewPixelSize: CGSize = .zero
    /// Called when original-media playback stalled twice within 10 s (PRV-7).
    @ObservationIgnored var onStall: (() -> Void)?

    @ObservationIgnored private var timeObserver: Any?
    @ObservationIgnored private var endObserver: NSObjectProtocol?
    @ObservationIgnored private var keepUpObservation: NSKeyValueObservation?
    private var stallTimes: [Date] = []
    @ObservationIgnored private var buildTask: Task<Void, Never>?
    /// Videoza: what the item now playing — or the one being built — was built from (`VZLive`).
    @ObservationIgnored private(set) var builtKey: VZBuildKey?
    /// Whether asking for the current frame again (`redraw`) has been seen to work: nil until tried. false
    /// sends every change back through a full rebuild, as before.
    @ObservationIgnored private(set) var redrawWorks: Bool?
    /// The frame is asked for again by a seek to where it already is (found to work when the other way didn't).
    @ObservationIgnored private var redrawBySeek = false
    @ObservationIgnored private var redrawQueued = false
    @ObservationIgnored private var lastRedraw = Date.distantPast
    @ObservationIgnored private var redrawCheck: Task<Void, Never>?
    private var pendingSeek: VETime?
    private var seekInFlight = false
    private var lastSeekAt = Date.distantPast
    private var scrubMuted = false

    init() {
        player.actionAtItemEnd = .pause
        player.automaticallyWaitsToMinimizeStalling = false
        timeObserver = player.addPeriodicTimeObserver(forInterval: CMTime(value: 1, timescale: 60), queue: .main) { [weak self] t in
            Task { @MainActor [weak self] in
                guard let self, self.isPlaying else { return }
                self.currentTime = VETimeUtil.us(t)
            }
        }
        endObserver = NotificationCenter.default.addObserver(forName: .AVPlayerItemDidPlayToEndTime, object: nil, queue: .main) { [weak self] n in
            Task { @MainActor [weak self] in
                guard let self, let item = n.object as? AVPlayerItem, item === self.player.currentItem else { return }
                self.isPlaying = false
                VZLive.shared.setPlaying(false)
                self.currentTime = max(0, self.duration - VETimeUtil.frame(self.frameRate))
            }
        }
    }

    /// Rebuild the composition from the document (PRV-5). Builds are coalesced: a newer request
    /// cancels one still in flight. The new item lands at the same time position.
    func rebuild(document: VEDocument, useProxies: Bool) {
        buildTask?.cancel()
        let project = document.project
        let package = document.packageURL
        let store = document.store
        var opts = VECompositionBuilder.Options()
        opts.useProxies = useProxies
        opts.renderSize = previewPixelSize
        frameRate = project.settings.frameRate
        isBuilding = true
        let key = buildKey(for: project, proxies: useProxies)
        builtKey = key
        buildTask = Task { [weak self] in
            let built = try? await VECompositionBuilder.build(project, package: package, store: store, options: opts)
            guard !Task.isCancelled, let self else { return }
            self.isBuilding = false
            guard let built else {
                if self.builtKey == key { self.builtKey = nil }     // (so the next change tries again)
                return
            }
            self.install(built)
        }
    }

    /// What a preview of `project` would be built from (the size is the one it would be drawn at, so a view
    /// that grows past the cap doesn't count as a change).
    func buildKey(for project: VEProject, proxies: Bool) -> VZBuildKey {
        VZBuildKey(structure: project.vzStructure, proxies: proxies,
                   size: VECompositionBuilder.renderSize(canvas: project.settings.canvas.size, requested: previewPixelSize))
    }

    /// Whether the item in the player can simply be asked for its frame again: it is there, it hasn't failed,
    /// and nothing was missing when it was built (then the next change should build it afresh, as it always did).
    var canRedraw: Bool {
        redrawWorks != false && missingClipIDs.isEmpty && player.currentItem?.status != .failed
    }

    /// The drive is back, or something else outside the document has changed: the next change rebuilds.
    func forgetBuild() { builtKey = nil }

    /// Videoza: draw the frame under the playhead again, as the document now has it (`VZLive`) — the same
    /// item, no seek, no rebuild. Apple's way to have a paused frame drawn again is to hand the item a new
    /// instance of its video composition (QA1966); done for every step of a drag it chokes the player, so
    /// at most thirty a second are asked for and the last one always lands.
    ///
    /// The first few times, it is checked that a frame really was drawn afterwards (some have found it
    /// isn't): if not, a seek to the same place is tried, and if that draws nothing either `redrawWorks`
    /// goes false and the editor goes back to rebuilding, which is slow but known to work.
    func redraw() {
        guard !isPlaying, !redrawQueued else { return }       // (while playing, the next frame shows it anyway)
        redrawQueued = true
        let wait = max(0, 1.0 / 30 - Date().timeIntervalSince(lastRedraw))
        Task { @MainActor [weak self] in
            if wait > 0 { try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000)) }
            guard let self else { return }
            self.redrawQueued = false
            self.lastRedraw = Date()
            guard !self.isPlaying, let item = self.player.currentItem, let now = item.videoComposition else { return }
            let before = VZLive.shared.drawnCount
            if self.redrawBySeek {
                self.player.seek(to: VETimeUtil.cm(self.currentTime), toleranceBefore: .zero, toleranceAfter: .zero) { _ in }
            } else {
                item.videoComposition = (now.mutableCopy() as? AVVideoComposition) ?? now
            }
            if self.redrawWorks == nil, item.status == .readyToPlay { self.checkRedraw(since: before) }
        }
    }

    private func checkRedraw(since before: Int) {
        guard redrawCheck == nil else { return }
        redrawCheck = Task { @MainActor [weak self] in
            defer { self?.redrawCheck = nil }
            // (What is counted is the player *asking* for a frame, not the frame being finished: the first frame
            // of a retouch can take a long moment while Vision starts up, and that must not read as "didn't work".)
            try? await Task.sleep(nanoseconds: 700_000_000)
            guard let self, !self.isPlaying, self.player.currentItem != nil else { return }
            if VZLive.shared.drawnCount != before { self.redrawWorks = true; return }
            // Nothing was asked for. Does a seek to where the playhead already is make the player ask again?
            _ = await self.player.seek(to: VETimeUtil.cm(self.currentTime), toleranceBefore: .zero, toleranceAfter: .zero)
            try? await Task.sleep(nanoseconds: 700_000_000)
            guard !self.isPlaying, self.player.currentItem != nil else { return }
            if VZLive.shared.drawnCount != before {
                self.redrawBySeek = true
                self.redrawWorks = true
            } else {
                self.redrawWorks = false
                self.onRedrawFailed?()
            }
        }
    }

    /// Called once if `redraw` turns out not to draw: the editor rebuilds instead.
    @ObservationIgnored var onRedrawFailed: (() -> Void)?

    private func install(_ built: VEBuiltComposition) {
        let wasPlaying = isPlaying
        let t = min(currentTime, max(0, VETimeUtil.us(built.duration) - 1))
        duration = VETimeUtil.us(built.duration)
        usesProxy = built.usesProxy
        missingClipIDs = built.missingClipIDs
        let item = built.playerItem()
        keepUpObservation?.invalidate()
        keepUpObservation = item.observe(\.isPlaybackLikelyToKeepUp, options: [.new]) { [weak self] _, change in
            guard change.newValue == false else { return }
            Task { @MainActor [weak self] in self?.noteStall() }
        }
        player.replaceCurrentItem(with: item)
        currentTime = t
        player.seek(to: VETimeUtil.cm(t), toleranceBefore: .zero, toleranceAfter: .zero) { [weak self] _ in
            Task { @MainActor [weak self] in
                guard let self, wasPlaying else { return }
                self.player.play()
            }
        }
    }

    private func noteStall() {
        guard isPlaying, !usesProxy else { return }
        let now = Date()
        stallTimes = stallTimes.filter { now.timeIntervalSince($0) < 10 } + [now]
        if stallTimes.count >= 2 {
            stallTimes.removeAll()
            onStall?()
        }
    }

    // MARK: Transport

    func play() {
        guard player.currentItem != nil else { return }
        if currentTime >= duration - 1 { currentTime = 0; player.seek(to: .zero, toleranceBefore: .zero, toleranceAfter: .zero) }
        restoreAudio()
        isPlaying = true
        VZLive.shared.setPlaying(true)
        player.play()
    }

    func pause() {
        let was = isPlaying
        isPlaying = false
        VZLive.shared.setPlaying(false)
        player.pause()
        if let t = player.currentItem?.currentTime(), t.isNumeric { currentTime = VETimeUtil.us(t) }
        // Videoza: the frame it stopped on was drawn for playing; held still, it is drawn again at full size.
        if was { redraw() }
    }

    func togglePlay() { isPlaying ? pause() : play() }

    /// Move the playhead. `scrubbing` keeps audio silent (PRV-2) and coalesces at ≤ 60 seeks/s.
    func seek(to time: VETime, scrubbing: Bool = false) {
        let clamped = max(0, min(time, max(0, duration - 1)))
        currentTime = clamped
        if isPlaying { pause() }
        if scrubbing && !scrubMuted { scrubMuted = true; player.isMuted = true }
        pendingSeek = clamped
        pumpSeek()
    }

    func endScrub() { restoreAudio() }

    private func restoreAudio() {
        if scrubMuted { scrubMuted = false; player.isMuted = false }
    }

    private func pumpSeek() {
        guard !seekInFlight, let target = pendingSeek else { return }
        let since = Date().timeIntervalSince(lastSeekAt)
        if since < 1.0 / 60 {
            seekInFlight = true
            Task { [weak self] in
                try? await Task.sleep(nanoseconds: UInt64((1.0 / 60 - since) * 1_000_000_000))
                await MainActor.run { self?.seekInFlight = false; self?.pumpSeek() }
            }
            return
        }
        pendingSeek = nil
        seekInFlight = true
        lastSeekAt = Date()
        player.seek(to: VETimeUtil.cm(target), toleranceBefore: .zero, toleranceAfter: .zero) { [weak self] _ in
            Task { @MainActor [weak self] in
                self?.seekInFlight = false
                self?.pumpSeek()      // the newest position always lands
            }
        }
    }

    /// Exactly one project frame forward or back (PRV-1).
    func step(_ frames: Int) {
        let f = VETimeUtil.frame(frameRate)
        let snapped = VETimeUtil.snapToFrame(currentTime, fps: frameRate)
        seek(to: snapped + VETime(frames) * f)
    }

    /// Re-render the current frame (after a live parameter change) without moving.
    func refreshFrame() { seek(to: currentTime) }

    func shutdown() {
        buildTask?.cancel()
        pause()
        if let timeObserver { player.removeTimeObserver(timeObserver) }
        timeObserver = nil
        if let endObserver { NotificationCenter.default.removeObserver(endObserver) }
        endObserver = nil
        keepUpObservation?.invalidate()
        player.replaceCurrentItem(with: nil)
    }
}

// MARK: - Preview view (player layer + on-canvas transform gizmo)

/// Hosts the `AVPlayerLayer` letterboxed at the project ratio and, when a clip is selected, the
/// bounding box with pinch / drag / twist gestures (TL-9, CAN-5). Transform values are reported in
/// canvas-normalized units so the compositor and the gizmo agree.
struct VEPreviewView: UIViewRepresentable {
    let player: AVPlayer
    let canvasSize: CGSize
    var gizmo: VEGizmoState?
    var onPixelSize: (CGSize) -> Void
    var onTransform: (VETransform, VEGesturePhase) -> Void
    var onTapCanvas: () -> Void
    /// Videoza: looking closer (see `VEPreviewUIView.zoom`). `zoomLocked`: pinches zoom the view even with a
    /// clip or sticker selected; `zoomReset`: bumped to go back to the whole picture.
    var zoomLocked = false
    var zoomReset = 0
    var onZoom: (CGFloat) -> Void = { _ in }

    func makeUIView(context: Context) -> VEPreviewUIView {
        let v = VEPreviewUIView()
        v.playerLayer.player = player
        v.onTransform = onTransform
        v.onPixelSize = onPixelSize
        v.onTapCanvas = onTapCanvas
        v.onZoom = onZoom
        v.zoomLocked = zoomLocked
        v.resetSeen = zoomReset
        return v
    }

    func updateUIView(_ v: VEPreviewUIView, context: Context) {
        v.canvasSize = canvasSize
        v.gizmo = gizmo
        v.onTransform = onTransform
        v.onPixelSize = onPixelSize
        v.onTapCanvas = onTapCanvas
        v.onZoom = onZoom
        v.zoomLocked = zoomLocked
        if v.resetSeen != zoomReset { v.resetSeen = zoomReset; v.setZoom(1, animated: true) }
        v.setNeedsLayout()
        v.gizmoLayer.setNeedsDisplay()
    }
}

enum VEGesturePhase { case began, changed, ended }

/// What the gizmo needs about the selected clip.
struct VEGizmoState: Equatable {
    var clipID: String
    var sourceSize: CGSize
    var crop: VECrop
    var transform: VETransform
    var snapping: Bool
    var haptics: Bool
    /// The smallest a pinch may make it (Videoza's painted-out regions go far smaller than a clip may).
    var minScale = 0.05
}

final class VEPreviewUIView: UIView {
    let playerLayer = AVPlayerLayer()
    let gizmoLayer = CAShapeLayer()
    let guideLayer = CAShapeLayer()
    var canvasSize = CGSize(width: 1080, height: 1920) { didSet { if canvasSize != oldValue { setZoom(1, animated: false); setNeedsLayout() } } }
    var gizmo: VEGizmoState? { didSet { if gizmo != oldValue { gizmoLayer.setNeedsDisplay(); drawGizmo() } } }
    var onTransform: ((VETransform, VEGesturePhase) -> Void)?
    var onPixelSize: ((CGSize) -> Void)?
    var onTapCanvas: (() -> Void)?

    // MARK: Looking closer (Videoza)
    //
    // A zoom of the *view*, for seeing what a retouch is doing to a face or where a sticker's edge falls. It
    // is nothing to do with the video: no crop, no change of shape, nothing saved, nothing in the export —
    // the whole stage (picture, selection frame, guides) is simply shown larger, like a photo in a viewer.
    //
    // Two fingers zoom about the point between them and carry the picture along; one finger moves it once
    // it is zoomed; two taps put it back. With a clip or a sticker selected a pinch still resizes *that* —
    // unless the magnifier button has locked the gestures to the view (`zoomLocked`).

    /// Holds the three layers; the zoom is its transform.
    let stage = UIView()
    private(set) var zoom: CGFloat = 1
    private var offset = CGPoint.zero            // where the stage's centre has been moved to, in points
    var zoomLocked = false
    var resetSeen = 0
    var onZoom: ((CGFloat) -> Void)?
    static let mostZoom: CGFloat = 8
    private var pinchAt = CGPoint.zero
    /// The zoom the preview was last asked to be drawn for (so a closer look is drawn with more pixels).
    private var drawnForZoom: CGFloat = 1

    /// Gestures belong to the view, not to what is selected.
    private var zoomsView: Bool { gizmo == nil || zoomLocked }

    func setZoom(_ z: CGFloat, animated: Bool) {
        zoom = max(1, min(Self.mostZoom, z))
        if zoom <= 1.001 { zoom = 1; offset = .zero }
        if animated { UIView.animate(withDuration: 0.22) { self.placeStage() } } else { placeStage() }
        zoomSettled()
    }

    private func placeStage() {
        // The picture may not be pulled away from the view's edges (or, where it is smaller than the view, off its centre).
        let r = videoRect
        let reachX = max(0, (r.width * zoom - bounds.width) / 2), reachY = max(0, (r.height * zoom - bounds.height) / 2)
        offset.x = max(-reachX, min(reachX, offset.x))
        offset.y = max(-reachY, min(reachY, offset.y))
        stage.transform = CGAffineTransform(translationX: offset.x, y: offset.y).scaledBy(x: zoom, y: zoom)
        gizmoLayer.lineWidth = 1.5 / zoom
        guideLayer.lineWidth = 1 / zoom
    }

    /// A zoom gesture has ended: tell the editor, and have the preview drawn with the pixels a closer look needs.
    private func zoomSettled() {
        drawGizmo()
        // (On the next turn of the run loop: this can be reached from SwiftUI's own update of the view, and
        // what it tells the editor changes SwiftUI's state.)
        DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            self.onZoom?(self.zoom)
            let wanted = min(self.zoom, 3)
            if abs(wanted - self.drawnForZoom) > 0.2 || (wanted == 1 && self.drawnForZoom != 1) {
                self.drawnForZoom = wanted
                self.reportPixelSize()
            }
        }
    }

    private func reportPixelSize() {
        let k = contentScaleFactor * drawnForZoom
        let px = CGSize(width: (videoRect.width * k).rounded(), height: (videoRect.height * k).rounded())
        if px != lastReportedPixelSize, px.width > 0 {
            lastReportedPixelSize = px
            onPixelSize?(px)
        }
    }

    private func zoomPinch(_ g: UIPinchGestureRecognizer) {
        let mid = CGPoint(x: bounds.midX, y: bounds.midY)
        switch g.state {
        case .began:
            pinchAt = g.location(in: self)
        case .changed:
            let at = g.location(in: self)
            // One finger lifted: the point between the fingers has jumped to the one left. Not a move.
            guard g.numberOfTouches >= 2 else { pinchAt = at; g.scale = 1; return }
            let next = max(1, min(Self.mostZoom, zoom * g.scale))
            let k = next / zoom
            // What is under the fingers stays under them: scaled about that point, and carried along as they move.
            let from = CGPoint(x: pinchAt.x - mid.x, y: pinchAt.y - mid.y)
            offset = CGPoint(x: from.x - (from.x - offset.x) * k + (at.x - pinchAt.x),
                             y: from.y - (from.y - offset.y) * k + (at.y - pinchAt.y))
            zoom = next
            pinchAt = at
            g.scale = 1
            placeStage()
            onZoom?(zoom)                 // (a gesture, not a view update: straight away)
        case .ended, .cancelled, .failed:
            if zoom < 1.05 { setZoom(1, animated: true) } else { zoomSettled() }
        default: break
        }
    }

    private func zoomPan(_ g: UIPanGestureRecognizer) {
        guard zoom > 1, g.state == .changed else { return }
        let d = g.translation(in: self)
        g.setTranslation(.zero, in: self)
        offset.x += d.x; offset.y += d.y
        placeStage()
    }

    @objc private func handleDoubleTap(_ g: UITapGestureRecognizer) { setZoom(1, animated: true) }

    private let doubleTap = UITapGestureRecognizer()

    private var working: VETransform?
    private var lastReportedPixelSize = CGSize.zero
    private var snappedX = false, snappedY = false, snappedRot = false

    override init(frame: CGRect) {
        super.init(frame: frame)
        backgroundColor = .black
        clipsToBounds = true
        stage.isUserInteractionEnabled = false           // (the gestures are this view's)
        addSubview(stage)
        let layer = stage.layer
        playerLayer.videoGravity = .resizeAspect
        playerLayer.backgroundColor = UIColor.black.cgColor
        layer.addSublayer(playerLayer)
        guideLayer.strokeColor = UIColor.systemYellow.withAlphaComponent(0.9).cgColor
        guideLayer.lineWidth = 1
        guideLayer.fillColor = nil
        layer.addSublayer(guideLayer)
        gizmoLayer.strokeColor = UIColor.white.cgColor
        gizmoLayer.fillColor = nil
        gizmoLayer.lineWidth = 1.5
        gizmoLayer.shadowColor = UIColor.black.cgColor
        gizmoLayer.shadowOpacity = 0.6
        gizmoLayer.shadowRadius = 1
        gizmoLayer.shadowOffset = .zero
        layer.addSublayer(gizmoLayer)

        let pan = UIPanGestureRecognizer(target: self, action: #selector(handlePan(_:)))
        pan.maximumNumberOfTouches = 1
        let pinch = UIPinchGestureRecognizer(target: self, action: #selector(handlePinch(_:)))
        let rot = UIRotationGestureRecognizer(target: self, action: #selector(handleRotate(_:)))
        let tap = UITapGestureRecognizer(target: self, action: #selector(handleTap(_:)))
        doubleTap.numberOfTapsRequired = 2
        doubleTap.addTarget(self, action: #selector(handleDoubleTap(_:)))
        for g in [pan, pinch, rot, tap, doubleTap] as [UIGestureRecognizer] { g.delegate = self; addGestureRecognizer(g) }
    }

    required init?(coder: NSCoder) { fatalError() }

    /// Letterboxed video rect in view points.
    var videoRect: CGRect {
        let b = bounds
        guard b.width > 0, b.height > 0, canvasSize.width > 0, canvasSize.height > 0 else { return b }
        let s = min(b.width / canvasSize.width, b.height / canvasSize.height)
        let w = canvasSize.width * s, h = canvasSize.height * s
        return CGRect(x: (b.width - w) / 2, y: (b.height - h) / 2, width: w, height: h)
    }

    override func layoutSubviews() {
        super.layoutSubviews()
        CATransaction.begin(); CATransaction.setDisableActions(true)
        // (A view with a transform is placed by its bounds and centre, never its frame.)
        stage.bounds = bounds
        stage.center = CGPoint(x: bounds.midX, y: bounds.midY)
        placeStage()
        playerLayer.frame = bounds
        gizmoLayer.frame = bounds
        guideLayer.frame = bounds
        CATransaction.commit()
        reportPixelSize()
        drawGizmo()
    }

    private func toView(_ p: CGPoint) -> CGPoint {
        let r = videoRect
        let s = r.width / max(1, canvasSize.width)
        return CGPoint(x: r.minX + p.x * s, y: r.maxY - p.y * s)
    }

    private func drawGizmo() {
        guard let g = gizmo else { gizmoLayer.path = nil; guideLayer.path = nil; return }
        let t = working ?? g.transform
        let corners = VELayerMath.corners(sourceSize: g.sourceSize, crop: g.crop, canvasSize: canvasSize, transform: t).map(toView)
        let path = UIBezierPath()
        path.move(to: corners[0])
        for c in corners.dropFirst() { path.addLine(to: c) }
        path.close()
        let knob = 5 / zoom                      // (the same size on screen however close the look)
        for c in corners {
            path.append(UIBezierPath(ovalIn: CGRect(x: c.x - knob, y: c.y - knob, width: knob * 2, height: knob * 2)))
        }
        gizmoLayer.path = path.cgPath
        // Guides while a gesture is live.
        let guides = UIBezierPath()
        let r = videoRect
        if working != nil {
            if snappedX { guides.move(to: CGPoint(x: r.midX, y: r.minY)); guides.addLine(to: CGPoint(x: r.midX, y: r.maxY)) }
            if snappedY { guides.move(to: CGPoint(x: r.minX, y: r.midY)); guides.addLine(to: CGPoint(x: r.maxX, y: r.midY)) }
        }
        guideLayer.path = guides.cgPath
    }

    // MARK: Gestures

    @objc private func handleTap(_ g: UITapGestureRecognizer) { onTapCanvas?() }

    private func begin() {
        guard let g = gizmo, working == nil else { return }
        working = g.transform
        snappedX = false; snappedY = false; snappedRot = false
        onTransform?(g.transform, .began)
    }

    private func finish() {
        guard let w = working else { return }
        working = nil
        onTransform?(w, .ended)
        drawGizmo()
    }

    private func report() {
        guard var w = working, let g = gizmo else { return }
        if g.snapping {
            // Centre lines (TL-9): snap within 1.5 % of the canvas, release past 3 %.
            let wasX = snappedX, wasY = snappedY
            if abs(w.x) < 0.015 { w.x = 0; snappedX = true } else if abs(w.x) > 0.03 { snappedX = false }
            if abs(w.y) < 0.015 { w.y = 0; snappedY = true } else if abs(w.y) > 0.03 { snappedY = false }
            // Right angles within 3°.
            let nearest = (w.rotation / 90).rounded() * 90
            let wasRot = snappedRot
            if abs(w.rotation - nearest) < 3 { w.rotation = nearest.truncatingRemainder(dividingBy: 360); snappedRot = true } else { snappedRot = false }
            if g.haptics, (snappedX && !wasX) || (snappedY && !wasY) || (snappedRot && !wasRot) { Haptics.selection() }
        }
        onTransform?(w, .changed)
        drawGizmo()
    }

    @objc private func handlePan(_ g: UIPanGestureRecognizer) {
        if zoomsView { zoomPan(g); return }
        guard gizmo != nil else { return }
        switch g.state {
        case .began: begin()
        case .changed:
            guard working != nil else { return }
            let d = g.translation(in: self)
            g.setTranslation(.zero, in: self)
            let r = videoRect
            // (A finger's travel covers less of the picture the closer the look.)
            working?.x += Double(d.x / zoom / max(1, r.width / 2))
            working?.y -= Double(d.y / zoom / max(1, r.height / 2))
            if snappedX { working?.x = 0 }
            if snappedY { working?.y = 0 }
            report()
        case .ended, .cancelled, .failed: finish()
        default: break
        }
    }

    @objc private func handlePinch(_ g: UIPinchGestureRecognizer) {
        if zoomsView { zoomPinch(g); return }
        guard gizmo != nil else { return }
        switch g.state {
        case .began: begin()
        case .changed:
            guard let w = working else { return }
            working?.scale = max(gizmo?.minScale ?? 0.05, min(10, w.scale * Double(g.scale)))
            g.scale = 1
            report()
        case .ended, .cancelled, .failed: finish()
        default: break
        }
    }

    @objc private func handleRotate(_ g: UIRotationGestureRecognizer) {
        guard gizmo != nil, !zoomsView else { return }
        switch g.state {
        case .began: begin()
        case .changed:
            guard let w = working else { return }
            working?.rotation = w.rotation + Double(g.rotation) * 180 / .pi
            g.rotation = 0
            report()
        case .ended, .cancelled, .failed: finish()
        default: break
        }
    }

    // UIView already declares `gestureRecognizerShouldBegin`, hence the override (kept in the class
    // body rather than the delegate extension, where overrides aren't allowed).
    // (Videoza: a tap always begins — it is how a text, a sticker or the clip is picked with nothing selected;
    // moving, pinching and turning still need something selected.)
    // (Videoza: the view's own zoom — a pinch always begins, for the view when nothing is selected or the
    // gestures are locked to it; one finger moves the picture only once it is zoomed; two taps only then too.)
    override func gestureRecognizerShouldBegin(_ gestureRecognizer: UIGestureRecognizer) -> Bool {
        if gestureRecognizer === doubleTap { return zoom > 1 }
        if gestureRecognizer is UITapGestureRecognizer || gestureRecognizer is UIPinchGestureRecognizer { return true }
        if zoomsView { return gestureRecognizer is UIPanGestureRecognizer && zoom > 1 }
        return gizmo != nil
    }
}

extension VEPreviewUIView: UIGestureRecognizerDelegate {
    func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool {
        // A tap and the two taps that undo the zoom are one or the other, never both.
        !(gestureRecognizer is UITapGestureRecognizer && other is UITapGestureRecognizer)
    }

    /// One tap waits to see whether it is the first of two — but only while zoomed, when two taps mean
    /// something, so a tap on the whole picture is as quick as ever.
    func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer, shouldRequireFailureOf other: UIGestureRecognizer) -> Bool {
        other === doubleTap && gestureRecognizer is UITapGestureRecognizer && gestureRecognizer !== doubleTap && zoom > 1
    }
}
