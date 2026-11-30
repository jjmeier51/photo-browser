import SwiftUI
import UIKit
import AVFoundation
import ImageIO
import UniformTypeIdentifiers

/// GIF folder covers — a few seconds of a video as a folder's *moving* cover.
///
/// A cover is one file in the app's cover store (`Library.coverURL(for:)`); when that file is a
/// `.gif` the folder's tile plays it (`AnimatedCover`) instead of drawing a still. The store and
/// its syncing don't change: the GIF goes to the drive's `.Photo Browser Metadata/covers/` and
/// into `folder-covers.json` like any cover, so a GIF set here moves in Photo Browser for Mac
/// too, and one made there (`mac/gif_cover.py`) moves here.
///
/// Three parts:
/// - `GIFCover` — makes the GIF (`make`: frames from `AVAssetImageGenerator`, which tone-maps an
///   HDR video to standard range, written by ImageIO) and reads one back for a tile (`animation`).
///   All file work, so the type is `nonisolated` and its entry points run off the main actor
///   (`@concurrent` / `Task.detached` — CLAUDE.md constraints 1 and 13).
/// - `AnimatedCover` — the tile's view. Frames are decoded once at tile size (a 480 px GIF kept
///   whole would be ~25 MB decoded); only `AnimatedCoverSlots.most` covers move at a time — the
///   rest show their first frame — so a screen of GIF covers can't run the app out of memory.
/// - `GIFCoverEditor` — the Create GIF Cover sheet: the video looping over the chosen stretch,
///   a start slider, a 3 / 4 / 5 s length, and the folder it's for.
nonisolated enum GIFCover {
    static let shortest = 3.0
    static let longest = 5.0
    /// Past this the cover is made again smaller — both apps load a cover whole.
    static let mostBytes = 12 * 1024 * 1024

    static func isGIF(_ url: URL?) -> Bool { url?.pathExtension.lowercased() == "gif" }

    /// `start` and `length` kept inside the video and the 3–5 s a cover runs (a video shorter
    /// than 3 s gives all of itself) — the Mac's `gif_cover.clamp`.
    static func clamp(start: Double, length: Double, duration: Double) -> (start: Double, length: Double) {
        let total = duration.isFinite ? max(0, duration) : 0
        var n = min(longest, max(shortest, length))
        if total > 0, n > total { n = total }
        var s = max(0, start.isFinite ? start : 0)
        if total > 0 { s = min(s, max(0, total - n)) }
        return (s, n)
    }

    /// `length` seconds of `video` from `start` as a looping GIF: 480 px on the long side at
    /// 12 frames a second, or 360 px at 10 when that came out over `mostBytes`. Nil when the
    /// video's frames can't be read (or the task was cancelled).
    @concurrent static func makeCover(video: URL, start: Double, length: Double) async -> Data? {
        guard let data = await make(video: video, start: start, length: length, side: 480, fps: 12) else { return nil }
        if data.count <= mostBytes { return data }
        return await make(video: video, start: start, length: length, side: 360, fps: 10) ?? data
    }

    @concurrent static func make(video: URL, start: Double, length: Double, side: CGFloat, fps: Double) async -> Data? {
        let generator = AVAssetImageGenerator(asset: AVURLAsset(url: video))
        generator.appliesPreferredTrackTransform = true
        generator.maximumSize = CGSize(width: side, height: side)       // fits inside, shape kept
        // Half a frame either way: exact enough for a loop, and far quicker than zero tolerance
        // (which decodes from the previous keyframe for every frame).
        let slack = CMTime(seconds: 0.5 / fps, preferredTimescale: 600)
        generator.requestedTimeToleranceBefore = slack
        generator.requestedTimeToleranceAfter = slack
        let count = max(2, Int((length * fps).rounded()))
        var frames: [CGImage] = []
        frames.reserveCapacity(count)
        for i in 0..<count {
            if Task.isCancelled { return nil }
            let time = CMTime(seconds: start + Double(i) / fps, preferredTimescale: 600)
            guard let frame = try? await generator.image(at: time).image else {
                if frames.isEmpty { return nil }
                break                                               // past the video's end: what there is
            }
            frames.append(standardRange(frame))
        }
        guard frames.count >= 2 else { return nil }
        return encode(frames, delay: 1 / fps)
    }

    /// The frame redrawn as plain 8-bit sRGB — a wide-gamut or 10-bit frame goes to the GIF
    /// encoder as ordinary pixels rather than whatever it makes of the original's colour space.
    private static func standardRange(_ image: CGImage) -> CGImage {
        guard let space = CGColorSpace(name: CGColorSpace.sRGB),
              let context = CGContext(data: nil, width: image.width, height: image.height, bitsPerComponent: 8,
                                      bytesPerRow: 0, space: space,
                                      bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { return image }
        context.interpolationQuality = .high
        context.draw(image, in: CGRect(x: 0, y: 0, width: image.width, height: image.height))
        return context.makeImage() ?? image
    }

    /// `frames` as one endlessly looping GIF, each shown for `delay` seconds.
    static func encode(_ frames: [CGImage], delay: Double) -> Data? {
        let data = NSMutableData()
        guard let destination = CGImageDestinationCreateWithData(data, UTType.gif.identifier as CFString,
                                                                 frames.count, nil) else { return nil }
        let loop: [CFString: Any] = [kCGImagePropertyGIFLoopCount: 0]
        let file: [CFString: Any] = [kCGImagePropertyGIFDictionary: loop]
        CGImageDestinationSetProperties(destination, file as CFDictionary)
        let timing: [CFString: Any] = [kCGImagePropertyGIFDelayTime: delay,
                                       kCGImagePropertyGIFUnclampedDelayTime: delay]
        let each: [CFString: Any] = [kCGImagePropertyGIFDictionary: timing]
        for frame in frames { CGImageDestinationAddImage(destination, frame, each as CFDictionary) }
        guard CGImageDestinationFinalize(destination) else { return nil }
        return data as Data
    }

    // MARK: Reading one back for a tile

    /// Decoded tile-size animations, by cover file (a cover's name is a fresh UUID each time it's
    /// set, so an entry never goes stale). Small: the tiles on screen hold their own.
    private static let cache: NSCache<NSURL, UIImage> = {
        let cache = NSCache<NSURL, UIImage>()
        cache.countLimit = 12
        return cache
    }()

    /// The GIF at `url` as an animated image for a tile: every frame decoded at most `maxSide`
    /// px on its long side, at most `most` of them (a long GIF gives every second frame, and so
    /// on). Nil for a file that isn't a GIF that moves. Blocking — call it off the main actor.
    static func animation(at url: URL, maxSide: Int = 320, most: Int = 40) -> UIImage? {
        if let kept = cache.object(forKey: url as NSURL) { return kept }
        guard let source = CGImageSourceCreateWithURL(url as CFURL, nil) else { return nil }
        let count = CGImageSourceGetCount(source)
        guard count > 1 else { return nil }
        let step = max(1, Int((Double(count) / Double(most)).rounded(.up)))
        let options: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true,
                                        kCGImageSourceThumbnailMaxPixelSize: maxSide,
                                        kCGImageSourceShouldCacheImmediately: true]
        var frames: [UIImage] = []
        var seconds = 0.0
        for index in 0..<count {
            seconds += delay(source, index)
            guard index % step == 0,
                  let frame = CGImageSourceCreateThumbnailAtIndex(source, index, options as CFDictionary) else { continue }
            frames.append(UIImage(cgImage: frame))
        }
        guard frames.count > 1, seconds > 0,
              let animated = UIImage.animatedImage(with: frames, duration: seconds) else { return nil }
        cache.setObject(animated, forKey: url as NSURL)
        return animated
    }

    /// How long frame `index` is shown. A GIF that says "0" means "as fast as you can" in theory
    /// and a tenth of a second in every browser — so here too.
    private static func delay(_ source: CGImageSource, _ index: Int) -> Double {
        let properties = CGImageSourceCopyPropertiesAtIndex(source, index, nil) as? [CFString: Any]
        let gif = properties?[kCGImagePropertyGIFDictionary] as? [CFString: Any]
        let value = (gif?[kCGImagePropertyGIFUnclampedDelayTime] as? Double)
            ?? (gif?[kCGImagePropertyGIFDelayTime] as? Double) ?? 0.1
        return value < 0.011 ? 0.1 : value
    }
}

/// How many folder covers may move at once. Each holds its decoded frames while it's on screen
/// (about 10 MB), so the number is capped; a cover that finds no slot free shows its first frame.
enum AnimatedCoverSlots {
    static let most = 10
    private static var taken = 0

    static func take() -> Bool {
        guard taken < most else { return false }
        taken += 1
        return true
    }

    static func give() { taken = max(0, taken - 1) }
}

/// A folder's GIF cover, moving. `still` (the first frame, which the tile has already loaded) is
/// shown until the frames are in — and instead of them when every slot is taken.
struct AnimatedCover: View {
    let url: URL
    var still: UIImage?

    @State private var animation: UIImage?
    @State private var holdsSlot = false

    var body: some View {
        ZStack {
            if let animation {
                AnimatedImageView(image: animation)
                    .allowsHitTesting(false)
            } else if let still {
                Image(uiImage: still).resizable().scaledToFill()
            } else {
                Color(white: 0.10)
            }
        }
        .task(id: url) { await load() }
        .onDisappear { release() }
    }

    private func load() async {
        release()
        guard AnimatedCoverSlots.take() else { return }
        holdsSlot = true
        let url = url
        let image = await Task.detached(priority: .utility) { GIFCover.animation(at: url) }.value
        guard !Task.isCancelled, let image else { release(); return }
        animation = image
    }

    private func release() {
        animation = nil
        guard holdsSlot else { return }
        holdsSlot = false
        AnimatedCoverSlots.give()
    }
}

/// A `UIImageView` playing an animated `UIImage`, filling whatever room SwiftUI gives it. The
/// image view sits inside a plain container: on its own it reports the image's size as its
/// intrinsic size, and SwiftUI would lay the tile out to that.
private struct AnimatedImageView: UIViewRepresentable {
    let image: UIImage

    func makeUIView(context: Context) -> UIView {
        let container = UIView()
        container.clipsToBounds = true
        container.isUserInteractionEnabled = false
        let view = UIImageView(image: image)
        view.contentMode = .scaleAspectFill
        view.clipsToBounds = true
        view.frame = container.bounds
        view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        container.addSubview(view)
        return container
    }

    func updateUIView(_ container: UIView, context: Context) {
        guard let view = container.subviews.first as? UIImageView, view.image !== image else { return }
        view.image = image
    }
}

// MARK: - The Create GIF Cover sheet

/// Create GIF Cover: pick a few seconds of `video` by eye and make them a folder's moving cover.
/// The preview is the video itself, muted, looping over exactly the chosen stretch — so what
/// plays here is what the cover will show.
struct GIFCoverEditor: View {
    let video: URL

    @Environment(Library.self) private var library
    @Environment(\.dismiss) private var dismiss

    @State private var start: Double
    @State private var folder: URL
    @State private var length = 4.0
    @State private var duration = 0.0
    @State private var making = false
    @State private var problem: String?
    @State private var showFolderPicker = false
    @State private var work: Task<Void, Never>?

    init(video: URL, startAt: Double = 0) {
        self.video = video
        _start = State(initialValue: startAt.isFinite ? max(0, startAt) : 0)
        _folder = State(initialValue: video.deletingLastPathComponent())
    }

    private var range: (start: Double, length: Double) {
        GIFCover.clamp(start: start, length: length, duration: duration)
    }
    private var lastStart: Double { max(0, duration - range.length) }

    var body: some View {
        NavigationStack {
            VStack(spacing: 16) {
                ClipLoopPlayer(url: video, start: range.start, length: range.length, paused: making)
                    .aspectRatio(4.0 / 3.0, contentMode: .fit)
                    .frame(maxWidth: .infinity)
                    .background(.black)
                    .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                    .overlay {
                        if making {
                            ZStack {
                                Color.black.opacity(0.55)
                                VStack(spacing: 10) {
                                    ProgressView().tint(.white)
                                    Text("Making the GIF…").font(.footnote).foregroundStyle(.white)
                                }
                            }
                            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                        }
                    }

                VStack(spacing: 6) {
                    HStack {
                        Text("Start").font(.subheadline.weight(.semibold))
                        Spacer()
                        Text(span).font(.footnote.monospacedDigit()).foregroundStyle(.secondary)
                    }
                    HStack(spacing: 10) {
                        nudge("minus", by: -0.1)
                        Slider(value: $start, in: 0...max(lastStart, 0.1), step: 0.1)
                            .disabled(lastStart <= 0)
                        nudge("plus", by: 0.1)
                    }
                }

                HStack {
                    Text("Length").font(.subheadline.weight(.semibold))
                    Spacer()
                    Picker("Length", selection: $length) {
                        Text("3 s").tag(3.0)
                        Text("4 s").tag(4.0)
                        Text("5 s").tag(5.0)
                    }
                    .pickerStyle(.segmented)
                    .frame(maxWidth: 220)
                }

                Button { showFolderPicker = true } label: {
                    HStack {
                        Image(systemName: "folder")
                        Text("Cover for").foregroundStyle(.secondary)
                        Text(folder.lastPathComponent).fontWeight(.medium).lineLimit(1)
                        Spacer()
                        Text("Change").font(.footnote)
                    }
                    .padding(.horizontal, 12).padding(.vertical, 10)
                    .background(Color(white: 0.5).opacity(0.14), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                }
                .buttonStyle(.plain)

                if let problem {
                    Text(problem).font(.footnote).foregroundStyle(.red)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }

                Spacer(minLength: 0)

                Button { make() } label: {
                    Text("Set as Album Cover").fontWeight(.semibold).frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.large)
                .disabled(making || duration <= 0)
            }
            .padding(16)
            .disabled(making)
            .navigationTitle("GIF Cover")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { work?.cancel(); dismiss() }
                }
            }
        }
        .task {
            // The length decides how far the start can go; time-boxed like every metadata read,
            // so a slow drive can't leave the sheet waiting.
            let url = video
            let seconds = await MetadataLoader.withTimeout(8) {
                (try? await AVURLAsset(url: url).load(.duration))?.seconds
            } ?? nil
            duration = (seconds ?? 0).isFinite ? max(0, seconds ?? 0) : 0
            start = GIFCover.clamp(start: start, length: length, duration: duration).start
            if duration <= 0 { problem = "This video couldn't be read." }
        }
        .onChange(of: length) { _, _ in start = range.start }
        .sheet(isPresented: $showFolderPicker) {
            FolderPicker(root: library.rootURL ?? video.deletingLastPathComponent(),
                         confirmTitle: "Use Here", startAt: folder) { picked in folder = picked }
        }
        .interactiveDismissDisabled(making)
        .onDisappear { work?.cancel() }
    }

    private var span: String {
        let r = range
        let whole = duration > 0 ? "  of \(Self.clock(duration))" : ""
        return "\(Self.clock(r.start)) → \(Self.clock(r.start + r.length))\(whole)"
    }

    private static func clock(_ seconds: Double) -> String {
        let s = max(0, seconds)
        return String(format: "%d:%04.1f", Int(s) / 60, s.truncatingRemainder(dividingBy: 60))
    }

    private func nudge(_ symbol: String, by step: Double) -> some View {
        Button {
            start = min(lastStart, max(0, ((start + step) * 10).rounded() / 10))
        } label: {
            Image(systemName: symbol).frame(width: 34, height: 34)
                .background(Color(white: 0.5).opacity(0.14), in: Circle())
        }
        .buttonStyle(.plain)
        .buttonRepeatBehavior(.enabled)
        .disabled(lastStart <= 0)
    }

    private func make() {
        guard !making else { return }
        making = true
        problem = nil
        let url = video, r = range, target = folder
        work = Task {
            let data = await GIFCover.makeCover(video: url, start: r.start, length: r.length)
            guard !Task.isCancelled else { return }
            making = false
            guard let data else {
                problem = "The GIF couldn't be made from this video."
                return
            }
            library.setCover(gif: data, for: target)
            library.showToast("GIF cover set for “\(target.lastPathComponent)”")
            dismiss()
        }
    }
}

/// The video, muted, looping over `start ..< start + length` — the editor's preview.
private struct ClipLoopPlayer: UIViewRepresentable {
    let url: URL
    let start: Double
    let length: Double
    let paused: Bool

    func makeUIView(context: Context) -> ClipLoopView {
        let view = ClipLoopView()
        view.load(url)
        view.setRange(start: start, length: length)
        return view
    }

    func updateUIView(_ view: ClipLoopView, context: Context) {
        view.setRange(start: start, length: length)
        view.setPaused(paused)
    }

    static func dismantleUIView(_ view: ClipLoopView, coordinator: Void) {
        view.stop()
    }
}

private final class ClipLoopView: UIView {
    override class var layerClass: AnyClass { AVPlayerLayer.self }

    private let player = AVPlayer()
    private var observer: Any?
    private var start = 0.0
    private var length = 4.0
    private var paused = false

    func load(_ url: URL) {
        backgroundColor = .black
        player.isMuted = true
        player.actionAtItemEnd = .pause
        player.replaceCurrentItem(with: AVPlayerItem(url: url))
        if let layer = layer as? AVPlayerLayer {
            layer.player = player
            layer.videoGravity = .resizeAspect
        }
        // Thirty looks a second: back to the start as soon as the stretch is over — or the video
        // is (a stretch that runs to the last frame never passes its own end).
        observer = player.addPeriodicTimeObserver(
            forInterval: CMTime(value: 1, timescale: 30), queue: .main) { [weak self] time in
            self?.tick(time.seconds)
        }
    }

    func setRange(start: Double, length: Double) {
        guard start != self.start || length != self.length || player.rate == 0 else { return }
        let moved = start != self.start || length != self.length
        self.start = start
        self.length = length
        if moved { rewind() } else if !paused { player.play() }
    }

    func setPaused(_ paused: Bool) {
        guard paused != self.paused else { return }
        self.paused = paused
        if paused { player.pause() } else { player.play() }
    }

    func stop() {
        if let observer { player.removeTimeObserver(observer) }
        observer = nil
        player.pause()
        player.replaceCurrentItem(with: nil)
    }

    private func tick(_ seconds: Double) {
        guard !paused, seconds.isFinite else { return }
        let ended = player.rate == 0 && seconds > start + 0.2
        if seconds >= start + length || seconds < start - 0.25 || ended { rewind() }
    }

    private func rewind() {
        player.seek(to: CMTime(seconds: start, preferredTimescale: 600),
                    toleranceBefore: .zero, toleranceAfter: .zero) { [weak self] _ in
            DispatchQueue.main.async {
                guard let self, !self.paused else { return }
                self.player.play()
            }
        }
    }
}
