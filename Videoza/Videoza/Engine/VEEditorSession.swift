import SwiftUI
import UIKit
import AVFoundation

/// Everything the editor screen needs for one open project: the document, the preview player, the
/// thumbnail store, drive monitoring, derived-asset scheduling and every edit command (TL-3 to
/// TL-11). Views call these methods; nothing here touches the document except through `VEDocument`.
@MainActor @Observable final class VEEditorSession: VETimelineDelegate {
    let store: VEDriveStore
    let document: VEDocument
    let monitor: VEDriveMonitor
    let playback = VEPlayback()
    let thumbs: VEThumbStore
    var settings: VEEditorSettings

    var selectedClipID: String?
    /// Videoza: the text or sticker being worked on (its frame shows on the canvas and takes the gestures).
    var selectedOverlayID: String?
    var useProxies: Bool
    var driveLost = false
    var toast: String? { didSet { toastStamp &+= 1 } }
    /// Counts every message posted, so one repeated while it is still up gets its full time again.
    private(set) var toastStamp = 0
    var error: VEError?
    var importProgress: VEImportProgress?
    var importSkipped: [VEMediaService.ImportSkip] = []
    var relinkSearching = false

    @ObservationIgnored private var derivedJobs: [VEDerivedJob] = []
    @ObservationIgnored private var derivedRunning: Set<String> = []
    @ObservationIgnored private var derivedActive = 0
    @ObservationIgnored var coverDirty = false
    @ObservationIgnored var vzGestureOwnsStep = false
    /// Videoza: the next sound brought in takes the place of the videos' own (Audio ▸ Replace the Sound): it
    /// starts at the beginning, runs the length of the video, and the clips' own sound is muted.
    @ObservationIgnored var replaceSoundWithNext = false
    /// Videoza: the painted-out region the Remove panel is working on (its frame is the one on the preview).
    var selectedEraseID: String?
    /// Following a region through the clip: how far along (nil: not under way).
    var followProgress: Double?
    @ObservationIgnored var followTask: Task<Void, Never>?
    @ObservationIgnored var followRun = 0
    @ObservationIgnored var eraseGestureBase: (region: VZEraseRegion, scale: Double)?
    /// Videoza: a clip's reversed copy is being made (how far along; nil: not under way).
    var reverseProgress: Double?
    @ObservationIgnored var reverseTask: Task<Void, Never>?
    @ObservationIgnored var reverseGrace: UIBackgroundTaskIdentifier = .invalid
    /// Videoza: the Compare button is held — the selected clip is shown without its effects (nothing is changed).
    var comparing = false { didSet { if comparing != oldValue { rebuildPreview() } } }
    @ObservationIgnored private var rebuildTask: Task<Void, Never>?
    @ObservationIgnored private var trimOriginal: VEClip?
    @ObservationIgnored private var lifecycleObservers: [NSObjectProtocol] = []
    @ObservationIgnored var closed = false
    @ObservationIgnored private var started = false

    var project: VEProject { document.project }
    var selectedClip: VEClip? { selectedClipID.flatMap { document.project.mainClip($0) } }
    var selectedIndex: Int? { selectedClipID.flatMap { document.project.mainIndex(of: $0) } }

    init(document: VEDocument, store: VEDriveStore, settings: VEEditorSettings) {
        self.document = document
        self.store = store
        self.settings = settings
        self.monitor = VEDriveMonitor(store: store)
        self.thumbs = VEThumbStore(package: document.packageURL, store: store)
        self.useProxies = settings.proxyPlayback == .always
        VELog.diagnosticsRoot = settings.diagnostics ? store.editorRoot : nil
    }

    // MARK: Lifecycle

    func start() {
        guard !started else { return }
        started = true
        document.onIOError = { [weak self] e in self?.monitor.report(e) }
        monitor.onLost = { [weak self] in
            guard let self else { return }
            self.playback.pause()
            self.driveLost = true
        }
        monitor.onRestored = { [weak self] in
            guard let self else { return }
            self.driveLost = false
            // What was built while the drive was away may be missing its clips: build again.
            self.playback.forgetBuild()
            self.rebuildPreview()
            Task { await self.document.saveNow() }
        }
        monitor.start()
        playback.onStall = { [weak self] in
            guard let self, self.settings.proxyPlayback != .never else { return }
            self.useProxies = true
            self.toast = "Playback is struggling from this drive — switching the preview to proxies."
            self.scheduleProxiesIfNeeded(force: true)
            self.rebuildPreview()
        }
        playback.onRedrawFailed = { [weak self] in self?.rebuildPreview() }
        thumbs.onChanged = { [weak self] in self?.thumbsRevision &+= 1 }
        let nc = NotificationCenter.default
        lifecycleObservers.append(nc.addObserver(forName: UIApplication.didEnterBackgroundNotification, object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor [weak self] in await self?.document.saveNow() }
        })
        lifecycleObservers.append(nc.addObserver(forName: UIApplication.willTerminateNotification, object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor [weak self] in await self?.document.saveNow() }
        })
        lifecycleObservers.append(nc.addObserver(forName: UIApplication.didReceiveMemoryWarningNotification, object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor [weak self] in self?.thumbs.flush(); VEImageCache.shared.removeAll() }
        })
        if document.recoveredFromBackup { toast = "The last save couldn't be read, so the previous good save was restored." }
        if let reason = document.readOnlyReason { toast = reason }
        // Projects saved before HDR existed carry `hdr: false` with the default "Auto" mode; resolve
        // it from the media now so an HLG project opens in HDR without an undo entry.
        if !document.readOnly { document.refreshDerivedState { $0.refreshHDR() } }
        validateReferences()
        scheduleDerivedAssets()
        rebuildPreview()
        remakeReversedCopies()
    }

    /// Save, cover, locks, player — then the editor can go away.
    func close() async {
        guard !closed else { return }
        closed = true
        reverseTask?.cancel()
        playback.shutdown()
        VZLive.shared.clear()
        monitor.stop()
        lifecycleObservers.forEach { NotificationCenter.default.removeObserver($0) }
        lifecycleObservers.removeAll()
        if coverDirty || !FileManager.default.fileExists(atPath: VEDriveLayout.cover(document.packageURL).path) { await regenerateCover() }
        await document.close()
        store.saveSettings(settings)
    }

    /// Videoza: leave without saving — the way out when the drive has gone and isn't coming back. Nothing is
    /// written (there is nowhere to write it); what was saved last stays as it is on the drive.
    func abandon() {
        guard !closed else { return }
        closed = true
        reverseTask?.cancel()
        playback.shutdown()
        VZLive.shared.clear()
        monitor.stop()
        lifecycleObservers.forEach { NotificationCenter.default.removeObserver($0) }
        lifecycleObservers.removeAll()
    }

    /// Bumped whenever a thumbnail strip lands so the timeline redraws.
    private(set) var thumbsRevision = 0

    // MARK: Preview

    /// Show the document as it now is. (The name is from when every change rebuilt the composition.)
    /// Videoza: the looks go to the preview's compositor at once (`VZLive`), and when nothing but looks has
    /// changed since the player's item was built, the current frame is simply drawn again — that is what
    /// makes a retouch slider, a filter's strength or a sticker under a finger follow without a lag. Only a
    /// change to the timeline itself is rebuilt.
    func rebuildPreview() {
        guard !closed else { return }                 // (a late callback mustn't publish over the next project)
        let now = document.project
        var looks = now.vzLooks
        // "Compare" held down: the selected clip as it was shot.
        if comparing, let id = selectedClipID { looks[id]?.fx = nil; looks[id]?.filter = nil }
        VZLive.shared.publish(looks: looks, overlays: VZOverlayImages.layers(for: now, package: document.packageURL, store: store))
        if playback.canRedraw, playback.builtKey == playback.buildKey(for: now, proxies: previewUsesProxies) {
            rebuildTask?.cancel()
            playback.redraw()
            return
        }
        rebuildTask?.cancel()
        let delay: UInt64 = document.inTransaction ? 120_000_000 : 0
        rebuildTask = Task { [weak self] in
            if delay > 0 { try? await Task.sleep(nanoseconds: delay) }
            guard !Task.isCancelled, let self else { return }
            self.playback.rebuild(document: self.document, useProxies: self.previewUsesProxies)
        }
    }

    private var previewUsesProxies: Bool {
        switch settings.proxyPlayback {
        case .never: return false
        case .always: return true
        case .auto: return useProxies
        }
    }

    var timelineModel: VETimelineModel {
        let p = document.project
        let starts = p.mainStarts()
        let missing = Set(playback.missingClipIDs)
        let clips = p.tracks.main.enumerated().map { i, c -> VETimelineClipModel in
            let src = p.source(c.mediaId)
            let size = src?.displaySize ?? VESize(width: 16, height: 9)
            let aspect = CGFloat(max(0.3, min(3, Double(size.width) / Double(max(1, size.height)) * (c.crop.rect.w / max(0.01, c.crop.rect.h)))))
            return VETimelineClipModel(id: c.id, mediaID: c.mediaId, kind: c.kind, start: starts[i], duration: c.timelineDuration,
                                       sourceStart: c.sourceRange.start, sourceDuration: c.hasSpeed ? (src?.duration ?? 0) : 0,
                                       rate: c.rate, reversed: c.reversed, muted: c.audioMuted || p.settings.muteOriginalAudio,
                                       hasAudio: ((src?.hasAudio ?? false) && !c.audioExtracted || c.aiSound != nil) && !c.reversed, name: src?.displayName ?? "Missing",
                                       aspect: aspect, missing: missing.contains(c.id) || src == nil)
        }
        return VETimelineModel(clips: clips, duration: p.duration, frameRate: p.settings.frameRate, selectedID: selectedClipID,
                               snapping: settings.snapping, haptics: settings.haptics)
    }

    // MARK: Edits

    func edit(_ label: String, _ mutate: (inout VEProject) -> Void) {
        document.perform(label, mutate)
        coverDirty = true
        rebuildPreview()
    }

    var canSplit: Bool {
        guard let hit = project.mainClip(at: playback.currentTime) else { return false }
        // Videoza: with a clip selected, Split is for that clip — not for whichever one the playhead is over
        // (it used to cut the one that wasn't highlighted).
        if let selected = selectedClipID, selected != hit.clip.id { return false }
        let f = VETimeUtil.frame(project.settings.frameRate)
        let off = playback.currentTime - hit.start
        return off >= f && off <= hit.clip.timelineDuration - f
    }

    /// TL-3: cut the clip under the playhead; both halves keep every attribute.
    func split() {
        let t = playback.currentTime
        guard let hit = project.mainClip(at: t), canSplit else { return }
        let offset = t - hit.start
        edit("Split") { p in
            var left = hit.clip
            var right = hit.clip
            right.id = VEIDs.new()
            if left.hasSpeed, left.reversed {
                // Videoza: a clip playing backwards shows the *end* of its range first, so the half before
                // the cut is the later part of the video and the half after it the earlier.
                let srcOffset = min(hit.clip.sourceRange.duration - 1, max(1, VETime((Double(offset) * left.rate).rounded())))
                left.sourceRange.start = hit.clip.sourceRange.end - srcOffset
                left.sourceRange.duration = srcOffset
                right.sourceRange.duration = max(1, hit.clip.sourceRange.duration - srcOffset)
            } else if left.hasSpeed {
                let srcOffset = VETime((Double(offset) * left.rate).rounded())
                left.sourceRange.duration = srcOffset
                right.sourceRange.start += srcOffset
                right.sourceRange.duration = max(1, hit.clip.sourceRange.duration - srcOffset)
                // Keyframes stay with the half that contains their source time (one at the cut is duplicated).
                let cut = right.sourceRange.start
                left.keyframes = hit.clip.keyframes.filter { Self.keyframeTime($0).map { $0 <= cut } ?? true }
                right.keyframes = hit.clip.keyframes.filter { Self.keyframeTime($0).map { $0 >= cut } ?? true }
            } else {
                left.sourceRange.duration = offset
                right.sourceRange.duration = max(1, hit.clip.sourceRange.duration - offset)
            }
            p.tracks.main[hit.index] = left
            p.tracks.main.insert(right, at: hit.index + 1)
            // The transition that followed the clip stays with the right half; the new cut has none.
            for i in p.transitions.indices where p.transitions[i].afterMainClip == hit.clip.id { p.transitions[i].afterMainClip = right.id }
        }
        selectedClipID = hit.clip.id
    }

    private static func keyframeTime(_ v: JSONValue) -> VETime? {
        if case .object(let o) = v, case .number(let n)? = o["sourceTime"] { return VETime(n) }
        return nil
    }

    /// TL-5: remove; the gap closes and transitions on either side go with it.
    func deleteSelected() {
        guard let id = selectedClipID, let idx = project.mainIndex(of: id) else { return }
        edit("Delete") { p in
            let prev = idx > 0 ? p.tracks.main[idx - 1].id : nil
            p.tracks.main.remove(at: idx)
            p.transitions.removeAll { $0.afterMainClip == id || $0.afterMainClip == prev }
        }
        selectedClipID = nil
    }

    /// TL-6: identical clip right after the original.
    func duplicateSelected() {
        guard let c = selectedClip, let idx = selectedIndex else { return }
        var copy = c
        copy.id = VEIDs.new()
        edit("Copy") { p in p.tracks.main.insert(copy, at: idx + 1) }
        selectedClipID = copy.id
    }

    func setSpeed(_ rate: Double, keepPitch: Bool, commit: Bool) {
        applyToSelected("Speed", commit: commit) { c in
            c.speed.mode = "constant"; c.speed.rate = max(0.1, min(100, rate)); c.speed.keepPitch = keepPitch
        }
    }

    func setVolume(_ volume: Double, commit: Bool) {
        applyToSelected("Volume", commit: commit) { c in c.volume = max(0, min(10, volume)) }
    }

    func toggleMuteSelected() {
        guard let c = selectedClip else { return }
        let m = !c.audioMuted
        applyToSelected(m ? "Mute" : "Unmute", commit: true) { $0.audioMuted = m }
    }

    func setOpacity(_ opacity: Double, commit: Bool) {
        applyToSelected("Opacity", commit: commit) { c in c.opacity = max(0, min(1, opacity)) }
    }

    /// Photo clips: timeline duration (0.5–30 s) — the main track ripples (TL-2 Duration).
    func setStillDuration(_ seconds: Double, commit: Bool) {
        applyToSelected("Duration", commit: commit) { c in
            guard !c.hasSpeed else { return }
            c.sourceRange.duration = VETimeUtil.fromSeconds(max(0.5, min(30, seconds)))
        }
    }

    func rotateSelected90() {
        applyToSelected("Rotate", commit: true) { c in c.transform.rotation = (c.transform.rotation + 90).truncatingRemainder(dividingBy: 360) }
    }

    func mirrorSelected() {
        applyToSelected("Mirror", commit: true) { c in c.transform.flipH.toggle() }
    }

    func setCrop(_ crop: VECrop) {
        applyToSelected("Crop", commit: true) { c in c.crop = crop }
    }

    func resetTransformSelected() {
        applyToSelected("Reset", commit: true) { c in c.transform = VETransform() }
    }

    /// TL-9 Fit / Fill.
    func fitSelected(fill: Bool) {
        guard let c = selectedClip, let src = project.source(c.mediaId) else { return }
        let cr = VELayerMath.cropRect(sourceSize: src.displaySize.cgSize, crop: c.crop)
        let canvas = project.settings.canvas.size
        let fit = min(canvas.width / cr.width, canvas.height / cr.height)
        let cover = max(canvas.width / cr.width, canvas.height / cr.height)
        applyToSelected(fill ? "Fill" : "Fit", commit: true) { c in
            c.transform.scale = fill ? Double(cover / fit) : 1
            c.transform.x = 0; c.transform.y = 0
        }
    }

    /// Canvas gestures (TL-9): one undo step per gesture.
    func canvasTransform(_ t: VETransform, phase: VEGesturePhase) {
        guard let id = selectedClipID else { return }
        switch phase {
        case .began:
            // Videoza: with the Edit panel open the move joins the panel's undo step rather than ending it.
            vzGestureOwnsStep = !document.inTransaction
            document.beginTransaction("Move")
        case .changed:
            document.updateTransaction { p in
                if let i = p.mainIndex(of: id) { p.tracks.main[i].transform = t }
            }
            rebuildPreview()
        case .ended:
            document.updateTransaction { p in
                if let i = p.mainIndex(of: id) { p.tracks.main[i].transform = t }
            }
            if vzGestureOwnsStep { document.commitTransaction(); coverDirty = true }
            vzGestureOwnsStep = false
            rebuildPreview()
        }
    }

    /// Tool-sheet edits: `commit == false` updates a live transaction (one undo step on confirm).
    func applyToSelected(_ label: String, commit: Bool, _ mutate: (inout VEClip) -> Void) {
        guard let id = selectedClipID else { return }
        if commit {
            if document.inTransaction {
                // Videoza: a one-tap action inside an open panel (Rotate, Mirror, Fit, a crop, Mute) joins the
                // panel's undo step. It used to end the step there and then, so the panel's ✕ no longer
                // took it — or anything done before it — back.
                document.updateTransaction { p in if let i = p.mainIndex(of: id) { mutate(&p.tracks.main[i]) } }
                rebuildPreview()
            } else {
                edit(label) { p in if let i = p.mainIndex(of: id) { mutate(&p.tracks.main[i]) } }
            }
        } else {
            if !document.inTransaction { document.beginTransaction(label) }
            document.updateTransaction { p in if let i = p.mainIndex(of: id) { mutate(&p.tracks.main[i]) } }
            rebuildPreview()
        }
    }

    /// Tool sheets: X restores the pre-sheet state in one step (TL-2).
    func beginTool(_ label: String) { document.beginTransaction(label) }
    func confirmTool() { document.commitTransaction(); coverDirty = true; rebuildPreview() }
    func cancelTool() { document.cancelTransaction(); rebuildPreview() }

    func setRatio(_ ratio: VERatio) {
        edit("Ratio") { p in
            p.settings.canvas.ratio = ratio
            p.refreshCanvas()
        }
    }

    func setProjectSettings(frameRate: Int, resolution: VEResolution, photoDuration: VETime, freeze: VETime, layer: VETime, proxy: VEProxyMode,
                            hdr: VEHDRMode) {
        edit("Project settings") { p in
            p.settings.frameRate = frameRate
            p.settings.resolution = resolution
            p.settings.defaultPhotoDuration = photoDuration
            p.settings.defaultFreezeDuration = freeze
            p.settings.defaultLayerDuration = layer
            p.settings.proxyPlayback = proxy
            p.settings.hdrMode = hdr
            p.refreshCanvas()
            p.refreshHDR()
        }
        settings.proxyPlayback = proxy
        store.saveSettings(settings)
    }

    func toggleMuteOriginalAudio() {
        edit(project.settings.muteOriginalAudio ? "Unmute original audio" : "Mute original audio") { p in p.settings.muteOriginalAudio.toggle() }
    }

    func rename(_ name: String) {
        let n = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !n.isEmpty else { return }
        edit("Rename") { p in p.name = n }
    }

    func undo() { document.undo(); coverDirty = true; rebuildPreview(); ensureSelectionValid() }
    func redo() { document.redo(); coverDirty = true; rebuildPreview(); ensureSelectionValid() }
    private func ensureSelectionValid() {
        if let id = selectedClipID, project.mainIndex(of: id) == nil { selectedClipID = nil }
        if let id = selectedOverlayID, !project.tracks.vzOverlays.contains(where: { $0.id == id }) { selectedOverlayID = nil }
    }

    // MARK: Timeline delegate

    func timelineDidScrub(to time: VETime, final: Bool) {
        playback.seek(to: time, scrubbing: !final)
        if final { playback.endScrub() }
    }

    func timelineDidSelect(_ clipID: String?) {
        // Videoza: with a tool panel open (its undo step is the open transaction) a tap on the timeline
        // leaves the selection alone — the panel's sliders would otherwise go on working on nothing, or on
        // another clip with the first one's numbers showing.
        guard !document.inTransaction else { return }
        selectedClipID = clipID
        if clipID != nil { selectedOverlayID = nil }
        if settings.haptics { Haptics.light() }
    }

    func timelineTrim(_ clipID: String, side: VETrimSide, delta: VETime, phase: VEGesturePhase) {
        switch phase {
        case .began:
            trimOriginal = project.mainClip(clipID)
            document.beginTransaction("Trim")
        case .changed, .ended:
            guard let o = trimOriginal else { return }
            let frame = VETimeUtil.frame(project.settings.frameRate)
            var c = o
            if o.reversed, c.hasSpeed {
                // Videoza: playing backwards, the clip's left edge is the *end* of its range and its right
                // edge the start — so each handle trims the end of the video it is drawn at.
                let d = VETime((Double(delta) * c.rate).rounded())
                if side == .left {
                    // (Never past the end of the video: what lies beyond isn't there to show.)
                    let length = project.source(o.mediaId)?.duration ?? 0
                    let most = length > 0 ? max(frame, length - o.sourceRange.start) : VETime.max
                    c.sourceRange.duration = max(frame, min(most, o.sourceRange.duration - d))
                } else {
                    let start = max(0, min(o.sourceRange.end - frame, o.sourceRange.start - d))
                    c.sourceRange.start = start
                    c.sourceRange.duration = max(frame, o.sourceRange.end - start)
                }
            } else if side == .left {
                if c.hasSpeed {
                    let d = VETime((Double(delta) * c.rate).rounded())
                    c.sourceRange.start = max(0, o.sourceRange.start + d)
                    c.sourceRange.duration = max(frame, o.sourceRange.duration - (c.sourceRange.start - o.sourceRange.start))
                } else {
                    c.sourceRange.duration = max(frame, o.sourceRange.duration - delta)
                }
            } else {
                if c.hasSpeed {
                    let d = VETime((Double(delta) * c.rate).rounded())
                    c.sourceRange.duration = max(frame, o.sourceRange.duration + d)
                } else {
                    c.sourceRange.duration = max(frame, o.sourceRange.duration + delta)
                }
            }
            let newClip = c
            document.updateTransaction { p in if let i = p.mainIndex(of: clipID) { p.tracks.main[i] = newClip } }
            if phase == .ended {
                // Transitions adjacent to a clip that got too short are shortened or dropped (TL-4).
                document.updateTransaction { p in Self.conformTransitions(&p) }
                document.commitTransaction()
                trimOriginal = nil
                coverDirty = true
            }
            rebuildPreview()
        }
    }

    static func conformTransitions(_ p: inout VEProject) {
        p.transitions = p.transitions.compactMap { t in
            guard let i = p.mainIndex(of: t.afterMainClip), i + 1 < p.tracks.main.count else { return nil }
            let shorter = min(p.tracks.main[i].timelineDuration, p.tracks.main[i + 1].timelineDuration)
            if shorter < VETimeUtil.fromSeconds(0.2) { return nil }
            var t2 = t
            t2.duration = min(t.duration, shorter / 2)
            return t2
        }
    }

    func timelineReorder(from: Int, to: Int) {
        guard from != to, from < project.tracks.main.count else { return }
        edit("Reorder") { p in
            let c = p.tracks.main.remove(at: from)
            let dest = min(to, p.tracks.main.count)
            p.tracks.main.insert(c, at: dest)
            // Transitions at the boundaries the clip left and the one it entered are removed.
            let touched: Set<String> = [c.id, dest > 0 ? p.tracks.main[dest - 1].id : "", from > 0 ? p.tracks.main[min(from - 1, p.tracks.main.count - 1)].id : ""]
            p.transitions.removeAll { touched.contains($0.afterMainClip) }
        }
    }

    var showImport: VEImportRequest?
    func timelineAdd(atPlayhead: Bool) { showImport = VEImportRequest(insertAtPlayhead: atPlayhead) }
    var showCoverSheet = false
    func timelineCover() { showCoverSheet = true }
    func timelineCut(at index: Int) { toast = "Transitions aren't in Videoza yet." }

    // MARK: Import (IMP-5)

    /// Each import gets a generation number so only *its* progress ticks reach the overlay and
    /// only it may clear the overlay. Progress arrives as separately enqueued main-actor tasks, so
    /// without this a tick enqueued just before the import finished could land *after* the overlay
    /// was cleared and leave "Importing…" on screen for good.
    @ObservationIgnored private var importGeneration = 0

    /// Import picked URLs and place them on the main track (end, or the cut nearest the playhead),
    /// showing the editor's own progress overlay.
    func importURLs(_ urls: [URL], insertAtPlayhead: Bool) {
        Task { await importAndWait(urls, insertAtPlayhead: insertAtPlayhead, progress: nil) }
    }

    /// The import itself. With `progress` nil the editor's overlay shows; a caller with its own
    /// progress UI (the host's opening screen) passes a handler instead. Returns once the clips are
    /// on the timeline.
    func importAndWait(_ urls: [URL], insertAtPlayhead: Bool, progress: (@MainActor (Double, String) -> Void)?) async {
        guard !urls.isEmpty, !document.readOnly else { return }
        let package = document.packageURL
        let store = self.store
        let existing = project.media
        importGeneration += 1
        let gen = importGeneration
        let overlay = progress == nil
        if overlay { importProgress = VEImportProgress(fraction: 0, name: "") }
        let result = await VEMediaService.shared.importFiles(urls, into: package, existing: existing, store: store) { f, name in
            Task { @MainActor [weak self] in
                guard let self, self.importGeneration == gen else { return }
                if let progress {
                    progress(f, name)
                } else if self.importProgress != nil {
                    self.importProgress = VEImportProgress(fraction: f, name: name)
                }
            }
        }
        if overlay, importGeneration == gen { importProgress = nil }
        if result.driveLost { driveLost = true; monitor.report(NSError(domain: NSPOSIXErrorDomain, code: Int(ENODEV))) }
        importSkipped = result.skipped
        appendSources(result.sources, insertAtPlayhead: insertAtPlayhead)
    }

    func appendSources(_ sources: [VEMediaSource], insertAtPlayhead: Bool) {
        // (Read and put down before anything else: an import that brings nothing must not leave it set for the next.)
        let asked = replaceSoundWithNext
        replaceSoundWithNext = false
        guard !sources.isEmpty else { return }
        let photoDuration = project.settings.defaultPhotoDuration
        let playhead = playback.currentTime
        var firstNewID: String?
        let replacing = asked && sources.contains { $0.kind == .audio }
        var replaced = false
        edit(replacing ? "Replace sound" : "Add media") { p in
            var insertIndex = p.tracks.main.count
            if insertAtPlayhead {
                // Nearest cut to the playhead; never splits a clip.
                let cuts = p.mainCuts()
                if let nearest = cuts.enumerated().min(by: { abs($0.element - playhead) < abs($1.element - playhead) }) { insertIndex = nearest.offset }
            }
            for s in sources {
                if p.source(s.id) == nil { p.media.append(s) }
                let clip: VEClip
                switch s.kind {
                case .image:
                    clip = VEClip(mediaId: s.id, kind: .image, sourceRange: VERange(start: 0, duration: photoDuration))
                case .gif:
                    // Natural loop length repeated to reach at least 3 s (IMP-4).
                    var d = max(1, s.duration)
                    while d < photoDuration { d += max(1, s.duration) }
                    clip = VEClip(mediaId: s.id, kind: .gif, sourceRange: VERange(start: 0, duration: d))
                case .video:
                    clip = VEClip(mediaId: s.id, kind: .video, sourceRange: VERange(start: 0, duration: max(1, s.duration)))
                case .audio:
                    if p.tracks.audio.isEmpty { p.tracks.audio.append([]) }
                    let lane = 0
                    if replacing {
                        // One sound takes the place: the first of what was brought in, and instead of any
                        // that an earlier Replace put there (two would play on top of each other).
                        if replaced { continue }
                        replaced = true
                        p.tracks.audio[lane].removeAll { $0.extra["replaces"] == .bool(true) }
                        var sound = VEAudioClip(mediaId: s.id, sourceRange: VERange(start: 0, duration: max(1, s.duration)), timelineStart: 0)
                        sound.extra["replaces"] = .bool(true)
                        sound.loops = true
                        sound.fadeOut = VETimeUtil.fromSeconds(1.5)
                        p.tracks.audio[lane].append(sound)
                        p.settings.muteOriginalAudio = true
                        continue
                    }
                    // Videoza: at the playhead, alongside whatever else is playing there (each sound has its
                    // own track now; they used to be queued one after another).
                    p.tracks.audio[lane].append(VEAudioClip(mediaId: s.id, sourceRange: VERange(start: 0, duration: max(1, s.duration)), timelineStart: playhead))
                    continue
                }
                if firstNewID == nil { firstNewID = clip.id }
                p.tracks.main.insert(clip, at: min(insertIndex, p.tracks.main.count))
                insertIndex += 1
            }
            p.refreshCanvas()
            p.refreshHDR()        // CAN-7: an HLG/PQ clip flips an "Auto" project to HDR
        }
        if let id = firstNewID { selectedClipID = id }
        scheduleDerivedAssets()
    }

    // MARK: Filters

    /// Filters tool: `commit == false` while the strip/slider are live, one undo step on ✓.
    func setFilter(_ filter: VEFilter?, commit: Bool) {
        applyToSelected("Filter", commit: commit) { c in c.filter = filter }
    }

    /// The selected clip's look (or none) onto every main-track clip, inside the open tool
    /// transaction when there is one.
    func applyFilterToAllClips() {
        let f = selectedClip?.filter
        if document.inTransaction {
            document.updateTransaction { p in for i in p.tracks.main.indices { p.tracks.main[i].filter = f } }
            rebuildPreview()
        } else {
            edit("Filter all clips") { p in for i in p.tracks.main.indices { p.tracks.main[i].filter = f } }
        }
    }

    // MARK: HDR (CAN-7)

    func setHDRMode(_ mode: VEHDRMode) {
        edit("HDR") { p in
            p.settings.hdrMode = mode
            p.refreshHDR()
        }
    }

    // MARK: Derived assets (IMP-7: thumbnails first, then waveforms, then proxies)

    func scheduleDerivedAssets() {
        let package = document.packageURL
        let store = self.store
        for s in project.media {
            if s.kind != .audio, s.derived.thumbs == nil {
                enqueue("thumbs:" + s.id) { [weak self] in
                    if let rel = await VEMediaService.shared.generateThumbnails(for: s, package: package, store: store) {
                        await MainActor.run {
                            self?.document.updateMedia { m in if let i = m.firstIndex(where: { $0.id == s.id }) { m[i].derived.thumbs = rel } }
                            self?.thumbs.invalidate(mediaID: s.id)
                        }
                    }
                }
            }
            if (s.hasAudio || s.kind == .audio), s.derived.waveform == nil {
                enqueue("wave:" + s.id) { [weak self] in
                    if let rel = await VEMediaService.shared.generateWaveform(for: s, package: package, store: store) {
                        await MainActor.run {
                            self?.document.updateMedia { m in if let i = m.firstIndex(where: { $0.id == s.id }) { m[i].derived.waveform = rel } }
                            self?.thumbs.invalidate(mediaID: s.id)
                        }
                    }
                }
            }
        }
        scheduleProxiesIfNeeded(force: false)
    }

    /// Videoza: stand-ins made before they were 1080p (720p, for standard-range video) are let go of, so the
    /// preview stops playing from them; one is made again at 1080p only if the drive turns out to need it.
    private func dropSmallProxies() {
        let small = project.media.filter { s in
            guard s.kind == .video, let p = s.derived.proxy else { return false }
            return (p as NSString).lastPathComponent != VEMediaService.proxyName(for: s)
        }
        guard !small.isEmpty, !document.readOnly else { return }
        let package = document.packageURL
        let store = self.store
        let files = small.compactMap { $0.derived.proxy }.map { store.resolve($0, package: package) }
        let ids = Set(small.map(\.id))
        document.updateMedia { m in for i in m.indices where ids.contains(m[i].id) { m[i].derived.proxy = nil } }
        playback.forgetBuild()
        Task.detached(priority: .utility) { for f in files { try? FileManager.default.removeItem(at: f) } }
    }

    func scheduleProxiesIfNeeded(force: Bool) {
        dropSmallProxies()
        guard settings.proxyPlayback != .never, !ProcessInfo.processInfo.isLowPowerModeEnabled || force else { return }
        let package = document.packageURL
        let store = self.store
        let sample = project.media.first { $0.kind == .video }.map { store.resolve($0.path, package: package) }
        Task.detached(priority: .utility) { [weak self] in
            let mbps = VEMediaService.shared.throughput(sample: sample)
            await MainActor.run {
                guard let self else { return }
                // (Only when some video here needs more than this drive gives — see `needsProxy`.)
                if self.settings.proxyPlayback == .auto,
                   self.project.media.contains(where: { VEMediaService.shared.needsProxy($0, throughputMBps: mbps) }) { self.useProxies = true }
                for s in self.project.media where s.kind == .video && s.derived.proxy == nil
                    && (force || self.settings.proxyPlayback == .always || VEMediaService.shared.needsProxy(s, throughputMBps: mbps)) {
                    self.enqueue("proxy:" + s.id) { [weak self] in
                        if let rel = await VEMediaService.shared.generateProxy(for: s, package: package, store: store) {
                            await MainActor.run {
                                guard let self else { return }
                                self.document.updateMedia { m in if let i = m.firstIndex(where: { $0.id == s.id }) { m[i].derived.proxy = rel } }
                                if self.previewUsesProxies { self.rebuildPreview() }
                            }
                        }
                    }
                }
            }
        }
    }

    private func enqueue(_ key: String, _ run: @escaping () async -> Void) {
        guard !derivedRunning.contains(key), !derivedJobs.contains(where: { $0.key == key }) else { return }
        derivedJobs.append(VEDerivedJob(key: key, run: run))
        pumpDerived()
    }

    private func pumpDerived() {
        let limit = ProcessInfo.processInfo.thermalState == .serious || ProcessInfo.processInfo.thermalState == .critical ? 1 : 2
        while derivedActive < limit, !derivedJobs.isEmpty, !closed {
            let job = derivedJobs.removeFirst()
            derivedRunning.insert(job.key)
            derivedActive += 1
            Task.detached(priority: .utility) { [weak self] in
                await job.run()
                await MainActor.run {
                    guard let self else { return }
                    self.derivedActive -= 1
                    self.derivedRunning.remove(job.key)
                    self.pumpDerived()
                }
            }
        }
    }

    // MARK: Missing media (STO-10)

    /// Validate every reference; a missing file triggers a background identity search and a silent
    /// relink on a match.
    func validateReferences() {
        let package = document.packageURL
        let store = self.store
        let media = project.media
        let missing = media.filter { !FileManager.default.fileExists(atPath: store.resolve($0.path, package: package).path) }
        guard !missing.isEmpty else { return }
        relinkSearching = true
        Task.detached(priority: .utility) { [weak self] in
            var found: [(String, String)] = []
            for s in missing {
                if let url = VEMediaService.shared.findByIdentity(s.identity, under: store.driveRoot, preferredName: s.originalName),
                   let ref = store.reference(for: url, package: package) {
                    found.append((s.id, ref))
                }
            }
            let relinked = found
            await MainActor.run {
                guard let self else { return }
                self.relinkSearching = false
                if !relinked.isEmpty {
                    self.document.updateMedia { m in
                        // (The same file, found where it was moved to: its reversed copy is still its own.)
                        for (id, ref) in relinked {
                            if let i = m.firstIndex(where: { $0.id == id }) {
                                let reversed = m[i].derived.reversed
                                m[i].path = ref; m[i].derived = VEDerived(); m[i].derived.reversed = reversed
                            }
                        }
                    }
                    self.toast = "Relinked \(relinked.count) moved file\(relinked.count == 1 ? "" : "s")."
                    self.scheduleDerivedAssets()
                    self.rebuildPreview()
                    self.remakeReversedCopies()
                }
            }
        }
    }

    /// Manual relink from the picker: the chosen file replaces the source's path if its kind matches.
    func relink(sourceID: String, to url: URL) {
        guard let s = project.source(sourceID), let ref = store.reference(for: url, package: document.packageURL) else { return }
        let kind = s.kind
        Task {
            guard let probe = try? await VEMediaService.shared.probe(url), probe.kind == kind || (kind == .image && probe.kind == .gif) else {
                toast = "That file isn't the same kind of media."
                return
            }
            let ident = (try? VEMediaService.shared.identity(of: url)) ?? s.identity
            forgetReversedCopy(of: sourceID)            // (it is of the file this one replaces)
            document.updateMedia { m in
                if let i = m.firstIndex(where: { $0.id == sourceID }) {
                    m[i].path = ref; m[i].identity = ident; m[i].derived = VEDerived()
                    m[i].duration = probe.duration > 0 ? probe.duration : m[i].duration
                    m[i].width = probe.width; m[i].height = probe.height; m[i].transform = probe.transform
                    m[i].colorTransfer = probe.colorTransfer; m[i].bitDepth = probe.bitDepth; m[i].createdAt = probe.createdAt ?? m[i].createdAt
                }
            }
            scheduleDerivedAssets()
            rebuildPreview()
            remakeReversedCopies()
        }
    }

    var missingSources: [VEMediaSource] {
        let used = project.usedMediaIDs
        return project.media.filter { used.contains($0.id) && !FileManager.default.fileExists(atPath: store.resolve($0.path, package: document.packageURL).path) }
    }

    // MARK: Cover (PRJ-7)

    func setCoverToPlayhead() {
        let t = playback.currentTime
        edit("Cover") { p in p.cover = VECover(); p.cover.time = t; p.cover.kind = "frame"; p.cover.path = "cover.jpg" }
        Task { await regenerateCover() }
    }

    func regenerateCover() async {
        let p = document.project
        guard p.duration > 0 else { return }
        let package = document.packageURL
        let store = self.store
        let t = min(p.cover.time ?? 0, max(0, p.duration - 1))
        let dest = VEDriveLayout.cover(package)
        await Task.detached(priority: .utility) {
            guard let built = try? await VECompositionBuilder.build(p, package: package, store: store),
                  let img = await VEFrameRenderer.image(of: built, at: t, maxPixel: 1280),
                  let data = img.jpegData(compressionQuality: 0.85) else { return }
            try? store.writeData(data, to: dest)
        }.value
        coverDirty = false
    }
}

struct VEImportRequest: Identifiable {
    var insertAtPlayhead: Bool
    /// Videoza: only music and sounds are being asked for.
    var audioOnly = false
    /// Videoza: what is picked takes the place of the videos' own sound (Audio ▸ Replace the Sound).
    var replaceSound = false
    var id: String { (insertAtPlayhead ? "playhead" : "end") + (audioOnly ? "-audio" : "") + (replaceSound ? "-replace" : "") }
}

struct VEImportProgress {
    var fraction: Double
    var name: String
}

/// One queued derived-asset job (thumbnails, waveform or proxy for a source).
struct VEDerivedJob {
    let key: String
    let run: () async -> Void
}

// MARK: - Thumbnail store (PRV-9)

/// Filmstrip frames and waveform peaks read from the package caches, with grey placeholders until a
/// strip arrives. Strips load off-main; cropped frames are cached up to 64 MB (NFR-2).
@MainActor final class VEThumbStore: VEThumbProviding {
    var onChanged: (() -> Void)?
    private let package: URL
    private let store: VEDriveStore
    private var indexes: [String: VEMediaService.StripIndex] = [:]
    private var indexCheckedAt: [String: Date] = [:]
    private var loading: Set<String> = []
    private var waveforms: [String: (peaks: [(Float, Float)], intervalMs: Int)] = [:]
    private var waveformMissing: Set<String> = []
    private let strips: NSCache<NSString, UIImage> = { let c = NSCache<NSString, UIImage>(); c.totalCostLimit = 48 * 1024 * 1024; return c }()
    private let frames: NSCache<NSString, UIImage> = { let c = NSCache<NSString, UIImage>(); c.totalCostLimit = 64 * 1024 * 1024; return c }()

    init(package: URL, store: VEDriveStore) { self.package = package; self.store = store }

    private func dir(_ mediaID: String) -> URL { VEDriveLayout.thumbs(package).appendingPathComponent(mediaID, isDirectory: true) }

    func invalidate(mediaID: String) {
        indexes[mediaID] = nil
        indexCheckedAt[mediaID] = nil
        waveforms[mediaID] = nil
        waveformMissing.remove(mediaID)
        onChanged?()
    }

    func flush() {
        strips.removeAllObjects()
        frames.removeAllObjects()
    }

    private func index(for mediaID: String, needFrame: Int) -> VEMediaService.StripIndex? {
        if let i = indexes[mediaID], needFrame < i.count { return i }
        // Re-read at most every 2 s while generation is in progress (index.partial.json grows).
        if let at = indexCheckedAt[mediaID], Date().timeIntervalSince(at) < 2 { return indexes[mediaID] }
        indexCheckedAt[mediaID] = Date()
        let d = dir(mediaID)
        for name in ["index.json", "index.partial.json"] {
            if let data = try? Data(contentsOf: d.appendingPathComponent(name)),
               let idx = try? VEJSON.decoder.decode(VEMediaService.StripIndex.self, from: data) {
                indexes[mediaID] = idx
                return idx
            }
        }
        return indexes[mediaID]
    }

    func frame(mediaID: String, sourceTime: VETime) -> UIImage? {
        let guess = Int(max(0, sourceTime) / max(1, VETimeUtil.second))
        guard let idx = index(for: mediaID, needFrame: guess), idx.count > 0 else { return nil }
        let frameNo = min(idx.count - 1, Int(max(0, sourceTime) / max(1, idx.interval)))
        let frameKey = "\(mediaID)|\(frameNo)" as NSString
        if let f = frames.object(forKey: frameKey) { return f }
        let stripNo = frameNo / idx.framesPerStrip
        let stripKey = "\(mediaID)|s\(stripNo)" as NSString
        guard let strip = strips.object(forKey: stripKey) else {
            requestStrip(mediaID: mediaID, stripNo: stripNo, key: stripKey)
            return nil
        }
        let col = frameNo % idx.framesPerStrip
        let rect = CGRect(x: col * idx.frameWidth, y: 0, width: idx.frameWidth, height: idx.frameHeight)
        guard let cg = strip.cgImage?.cropping(to: rect) else { return nil }
        let img = UIImage(cgImage: cg)
        frames.setObject(img, forKey: frameKey, cost: idx.frameWidth * idx.frameHeight * 4)
        return img
    }

    private func requestStrip(mediaID: String, stripNo: Int, key: NSString) {
        let k = key as String
        guard !loading.contains(k) else { return }
        loading.insert(k)
        let url = dir(mediaID).appendingPathComponent(String(format: "strip_%03d.jpg", stripNo))
        Task.detached(priority: .userInitiated) { [weak self] in
            let img = UIImage(contentsOfFile: url.path)
            await MainActor.run {
                guard let self else { return }
                self.loading.remove(k)
                if let img {
                    self.strips.setObject(img, forKey: key, cost: Int(img.size.width * img.size.height * 4))
                    self.onChanged?()
                }
            }
        }
    }

    func waveform(mediaID: String) -> (peaks: [(Float, Float)], intervalMs: Int)? {
        if let w = waveforms[mediaID] { return w }
        guard !waveformMissing.contains(mediaID) else { return nil }
        let k = "wave|\(mediaID)"
        guard !loading.contains(k) else { return nil }
        loading.insert(k)
        let url = VEDriveLayout.waveforms(package).appendingPathComponent("\(mediaID).pk")
        Task.detached(priority: .utility) { [weak self] in
            let w = VEMediaService.readWaveform(url)
            await MainActor.run {
                guard let self else { return }
                self.loading.remove(k)
                if let w { self.waveforms[mediaID] = w; self.onChanged?() } else { self.waveformMissing.insert(mediaID) }
            }
        }
        return nil
    }
}
