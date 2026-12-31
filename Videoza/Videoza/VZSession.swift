import SwiftUI
import AVFoundation

/// Videoza's commands on the editor session: a clip's effects, fades, freeze frames, and the text and sticker
/// overlays. Like the engine's own commands they go through the document (one undo step each, or one per tool
/// panel when the panel is open — `applyToSelected(commit:)`).
extension VEEditorSession {
    // MARK: A clip's effects

    var selectedFX: VZClipFX { selectedClip?.fx ?? VZClipFX() }

    /// Changes the selected clip's effects. `commit == false` while a slider moves inside an open panel.
    func setFX(_ label: String, commit: Bool = false, _ mutate: (inout VZClipFX) -> Void) {
        applyToSelected(label, commit: commit) { c in
            var fx = c.fx ?? VZClipFX()
            mutate(&fx)
            c.fx = fx.isIdentity ? nil : fx
        }
    }

    /// One part of the selected clip's effects onto every clip (inside the open panel's undo step when
    /// there is one).
    func applyFXToAll(_ label: String, _ copy: @escaping (VZClipFX, inout VZClipFX) -> Void) {
        let from = selectedFX
        let change: (inout VEProject) -> Void = { p in
            for i in p.tracks.main.indices {
                var fx = p.tracks.main[i].fx ?? VZClipFX()
                copy(from, &fx)
                p.tracks.main[i].fx = fx.isIdentity ? nil : fx
            }
        }
        if document.inTransaction {
            document.updateTransaction(change)
            rebuildPreview()
        } else {
            edit(label, change)
        }
        toast = "Applied to every clip"
    }

    func setFades(fadeIn: Double, fadeOut: Double, commit: Bool) {
        applyToSelected("Fade", commit: commit) { c in
            let most = Double(c.timelineDuration) / 2
            c.fadeIn = VETime(min(most, max(0, fadeIn) * Double(VETimeUtil.second)))
            c.fadeOut = VETime(min(most, max(0, fadeOut) * Double(VETimeUtil.second)))
        }
    }

    /// The frame under the playhead as a still clip of its own (3 s), placed after the clip it came from.
    func freezeFrame() {
        let t = playback.currentTime
        guard let hit = project.mainClip(at: t), hit.clip.kind == .video, let source = project.source(hit.clip.mediaId) else {
            toast = "Put the playhead on a video clip to freeze its frame."
            return
        }
        // (Like Split: with a clip selected, it is that clip's frame that is frozen.)
        if let selected = selectedClipID, selected != hit.clip.id {
            toast = "Move the playhead onto the selected clip to freeze its frame."
            return
        }
        let url = store.resolve(source.path, package: document.packageURL)
        let at = hit.clip.sourceTime(atOffset: t - hit.start)
        let name = "\((source.displayName as NSString).deletingPathExtension) freeze"
        let package = document.packageURL
        let store = self.store
        let index = hit.index
        Task {
            guard let image = await VEMediaService.shared.frame(of: url, at: at),
                  let data = image.jpegData(compressionQuality: 0.95) else {
                toast = "That frame couldn't be read."
                return
            }
            // The still is the project's own file (in its media folder) — the video is only read.
            let made: URL? = await Task.detached(priority: .userInitiated) {
                let dir = VEDriveLayout.media(package)
                try? DriveWriter.createDirectory(at: dir)
                let file = VENames.unique(VENames.sanitize(name, fallback: "freeze"), ext: "jpg", in: dir)
                let dst = dir.appendingPathComponent(file)
                do { try store.writeData(data, to: dst) } catch { return nil }
                return dst
            }.value
            guard let made else { toast = "The still couldn't be saved."; return }
            let result = await VEMediaService.shared.importFiles([made], into: package, existing: project.media, store: store) { _, _ in }
            guard let still = result.sources.first else { toast = "The still couldn't be added."; return }
            let length = project.settings.defaultPhotoDuration
            var newID: String?
            edit("Freeze") { p in
                if p.source(still.id) == nil { p.media.append(still) }
                var clip = VEClip(mediaId: still.id, kind: .image, sourceRange: VERange(start: 0, duration: length))
                if index < p.tracks.main.count {
                    let from = p.tracks.main[index]
                    clip.crop = from.crop; clip.transform = from.transform; clip.filter = from.filter
                    clip.background = from.background
                    // The look goes with it; what was read from the moving picture (retouch) can be read from the still.
                    clip.fx = from.fx
                }
                p.tracks.main.insert(clip, at: min(index + 1, p.tracks.main.count))
                newID = clip.id
            }
            if let newID { selectedClipID = newID }
            scheduleDerivedAssets()
        }
    }

    // MARK: Text and stickers

    var overlays: [VZOverlay] { project.tracks.vzOverlays }
    var selectedOverlay: VZOverlay? { selectedOverlayID.flatMap { id in overlays.first { $0.id == id } } }

    private func place(_ overlay: VZOverlay) -> VZOverlay {
        var o = overlay
        let total = max(project.duration, VETimeUtil.second)
        o.start = min(max(0, playback.currentTime), max(0, total - VETimeUtil.second / 2))
        o.duration = max(VETimeUtil.second / 2, min(3 * VETimeUtil.second, total - o.start))
        return o
    }

    @discardableResult
    func addText(_ text: String = "Your text", snap: Bool = false) -> String {
        var o = VZOverlay(kind: .text)
        o.text = text
        o.snap = snap
        o.effect = snap ? "plain" : "shadow"
        o.transform.scale = snap ? 1 : 0.6
        if snap { o.animIn = "none"; o.animOut = "none" }
        return add(o, label: snap ? "Add caption" : "Add text")
    }

    @discardableResult
    func addSticker(key: String, effects: Bool) -> String {
        var o = VZOverlay(kind: .sticker)
        o.stickerKey = key
        o.effects = effects
        o.transform.scale = 0.35
        o.animIn = "pop"
        return add(o, label: "Add sticker")
    }

    @discardableResult
    func addSticker(recipe: StickerRecipe, effects: Bool) -> String {
        var o = VZOverlay(kind: .sticker)
        o.recipe = (try? JSONEncoder().encode(recipe)).flatMap { String(data: $0, encoding: .utf8) }
        o.effects = effects
        o.transform.scale = 0.5
        o.animIn = "pop"
        return add(o, label: "Add sticker")
    }

    /// Inside an open panel (Text and Caption open theirs first) the new overlay is part of the panel's step,
    /// so ✕ takes the text away again rather than leaving "Your text" on the video.
    private func add(_ overlay: VZOverlay, label: String) -> String {
        let o = place(overlay)
        if document.inTransaction {
            document.updateTransaction { p in p.tracks.vzOverlays.append(o) }
            rebuildPreview()
        } else {
            edit(label) { p in p.tracks.vzOverlays.append(o) }
        }
        selectedClipID = nil
        selectedOverlayID = o.id
        return o.id
    }

    /// Changes one overlay: inside an open tool panel it joins the panel's one undo step (✓ keeps it, ✕ takes
    /// it back); anywhere else it is an undo step of its own.
    func updateOverlay(_ id: String, _ label: String, _ mutate: @escaping (inout VZOverlay) -> Void) {
        let change: (inout VEProject) -> Void = { p in
            if let i = p.tracks.vzOverlays.firstIndex(where: { $0.id == id }) { mutate(&p.tracks.vzOverlays[i]) }
        }
        if document.inTransaction {
            document.updateTransaction(change)
            rebuildPreview()
        } else {
            edit(label, change)
        }
    }

    func deleteOverlay(_ id: String) {
        edit("Delete") { p in p.tracks.vzOverlays.removeAll { $0.id == id } }
        if selectedOverlayID == id { selectedOverlayID = nil }
    }

    func duplicateOverlay(_ id: String) {
        guard var copy = overlays.first(where: { $0.id == id }) else { return }
        copy.id = UUID().uuidString
        copy.transform.x += 0.08
        copy.transform.y -= 0.08
        edit("Copy") { p in p.tracks.vzOverlays.append(copy) }
        selectedOverlayID = copy.id
    }

    /// To the front (drawn last) or the back.
    func reorderOverlay(_ id: String, toFront: Bool) {
        edit(toFront ? "Bring to front" : "Send to back") { p in
            guard let i = p.tracks.vzOverlays.firstIndex(where: { $0.id == id }) else { return }
            let o = p.tracks.vzOverlays.remove(at: i)
            if toFront { p.tracks.vzOverlays.append(o) } else { p.tracks.vzOverlays.insert(o, at: 0) }
        }
    }

    /// The overlay's time on the video.
    func setOverlayTiming(_ id: String, start: VETime, duration: VETime) {
        let total = max(project.duration, VETimeUtil.second / 2)
        updateOverlay(id, "Timing") { o in
            o.start = min(max(0, start), max(0, total - VETimeUtil.second / 4))
            o.duration = max(VETimeUtil.second / 4, min(duration, total - o.start))
        }
    }

    /// Canvas gestures on the selected overlay: one undo step per gesture.
    func overlayTransform(_ t: VETransform, phase: VEGesturePhase) {
        guard let id = selectedOverlayID else { return }
        let change: (inout VEProject) -> Void = { p in
            if let i = p.tracks.vzOverlays.firstIndex(where: { $0.id == id }) {
                var next = t
                // A caption bar runs right across: it only moves up and down.
                if p.tracks.vzOverlays[i].snap { next.x = 0; next.scale = 1; next.rotation = 0 }
                p.tracks.vzOverlays[i].transform = next
            }
        }
        switch phase {
        case .began:
            // With a tool panel open the gesture joins the panel's undo step rather than ending it.
            vzGestureOwnsStep = !document.inTransaction
            document.beginTransaction("Move")
        case .changed:
            document.updateTransaction(change)
            rebuildPreview()
        case .ended:
            document.updateTransaction(change)
            if vzGestureOwnsStep { document.commitTransaction(); coverDirty = true }
            vzGestureOwnsStep = false
            rebuildPreview()
        }
    }

    /// The overlay under the playhead that was drawn last (the one on top), if any.
    func overlay(at time: VETime) -> VZOverlay? {
        overlays.last { time >= $0.start && time < $0.end }
    }
}
