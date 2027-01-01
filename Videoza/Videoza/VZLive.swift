import Foundation
import CoreGraphics

/// **The preview's short cut.** A slider in a tool panel, a finger moving a sticker, a filter's strength: none of
/// these changes *when* anything plays, yet each used to rebuild the whole composition and give the player a new
/// item — a tenth of a second's wait and then a reload, for every step of a drag. That is why body and face
/// shaping looked laggy.
///
/// Now the editor publishes the document's current looks here (`VEEditorSession.rebuildPreview`), the preview's
/// compositor reads them for every frame in place of the ones its instructions were built with, and a change
/// that is a look only asks the player to draw its current frame again (`VEPlayback.redraw`). The composition
/// is rebuilt only when its *structure* changes (`VEProject.vzStructure`, in `VZModel.swift`): clips, order,
/// lengths, speed, sound, the canvas.
///
/// What is here is always the newest document, so it can't be stale; an export or a cover is not a preview
/// (`VEInstruction.fast` is false) and never reads it.
nonisolated final class VZLive: @unchecked Sendable {
    static let shared = VZLive()

    nonisolated struct Snapshot: @unchecked Sendable {
        var looks: [String: VZLiveLook]
        var overlays: [VZOverlayLayer]
        /// A control is being dragged: the retouch may work smaller still, to keep up with the finger.
        var dragging: Bool
        /// The video is playing (`VEPlayback`): a retouched frame may be worked a little smaller than when it
        /// is held still to be looked at.
        var playing = false
    }

    private let lock = NSLock()
    private var current: Snapshot?
    private var dragging = false
    private var playing = false
    private var drawn = 0

    /// The editor's document as it stands (main actor).
    func publish(looks: [String: VZLiveLook], overlays: [VZOverlayLayer]) {
        lock.lock(); current = Snapshot(looks: looks, overlays: overlays, dragging: dragging, playing: playing); lock.unlock()
    }

    /// A slider has been taken hold of / let go (`VZSlider`).
    func setDragging(_ on: Bool) {
        lock.lock(); dragging = on; current?.dragging = on; lock.unlock()
    }

    /// Playback has started / stopped (`VEPlayback.play` / `pause`).
    func setPlaying(_ on: Bool) {
        lock.lock(); playing = on; current?.playing = on; lock.unlock()
    }

    /// The editor has closed.
    func clear() { lock.lock(); current = nil; dragging = false; playing = false; lock.unlock() }

    /// For the render queue.
    func snapshot() -> Snapshot? { lock.lock(); defer { lock.unlock() }; return current }

    /// The player has asked the preview's compositor for a frame — how `VEPlayback.redraw` knows that asking worked.
    func noteDrawn() { lock.lock(); drawn &+= 1; lock.unlock() }
    var drawnCount: Int { lock.lock(); defer { lock.unlock() }; return drawn }
}
