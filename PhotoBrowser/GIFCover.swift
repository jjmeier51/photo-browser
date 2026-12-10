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
///
/// **A cover is a square of the frame** (`GIFCover.Framing`): a tile shows its cover cropped
/// square and a highlight bubble cuts a circle from that, so the GIF is made of just the square
/// — and the editor *is* that square: the video fills it, a pinch (or − / +) zooms, a drag moves
/// it, and a switch shows it as the tile or as the bubble it will be. The square is cut from the
/// video's own pixels before the frames are shrunk, so a zoomed cover stays sharp. Photo Browser
/// for Mac's editor frames the same way (`gif_cover.Framing` — keep the arithmetic in step).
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

    /// The square of the frame a cover is cut from: its centre as fractions of the frame's width
    /// and height (from the top left), and a zoom — 1 is the largest square that fits, 2 a
    /// square half as wide.
    nonisolated struct Framing: Equatable, Sendable {
        var cx = 0.5
        var cy = 0.5
        var zoom = 1.0

        static let mostZoom = 4.0

        /// Zoom kept within 1…`mostZoom`, and the centre moved so the square lies inside a frame
        /// of that shape (`aspect` = width ÷ height).
        func clamped(aspect: Double) -> Framing {
            let z = min(Self.mostZoom, max(1, zoom.isFinite ? zoom : 1))
            let a = aspect > 0 && aspect.isFinite ? aspect : 1
            let side = min(a, 1) / z                        // in a frame `a` wide and 1 high
            let hx = side / (2 * a), hy = side / 2
            return Framing(cx: min(1 - hx, max(hx, cx.isFinite ? cx : 0.5)),
                           cy: min(1 - hy, max(hy, cy.isFinite ? cy : 0.5)), zoom: z)
        }

        /// The square in a frame `width` × `height` pixels.
        func box(width: Double, height: Double) -> CGRect {
            guard width > 0, height > 0 else { return .zero }
            let f = clamped(aspect: width / height)
            let side = min(width, height) / f.zoom
            return CGRect(x: f.cx * width - side / 2, y: f.cy * height - side / 2, width: side, height: side)
        }
    }

    /// The video's shape as it's shown — width ÷ height with its rotation applied; 0 when unknown.
    @concurrent static func aspect(of video: URL) async -> Double {
        guard let track = try? await AVURLAsset(url: video).loadTracks(withMediaType: .video).first,
              let size = try? await track.load(.naturalSize) else { return 0 }
        let transform = (try? await track.load(.preferredTransform)) ?? .identity
        let shown = CGRect(origin: .zero, size: size).applying(transform)
        return shown.height != 0 ? Double(abs(shown.width) / abs(shown.height)) : 0
    }

    /// `length` seconds of `video` from `start` as a looping GIF of the square `framing` says:
    /// 400 px at 12 frames a second, or 320 px at 10 when that came out over `mostBytes`. Nil
    /// when the video's frames can't be read (or the task was cancelled).
    @concurrent static func makeCover(video: URL, start: Double, length: Double, framing: Framing = Framing()) async -> Data? {
        guard let data = await make(video: video, start: start, length: length, side: 400, fps: 12, framing: framing) else { return nil }
        if data.count <= mostBytes { return data }
        return await make(video: video, start: start, length: length, side: 320, fps: 10, framing: framing) ?? data
    }

    @concurrent static func make(video: URL, start: Double, length: Double, side: CGFloat, fps: Double,
                                 framing: Framing = Framing()) async -> Data? {
        let known = await aspect(of: video)
        let shape = known > 0 ? known : 16.0 / 9.0
        let framed = framing.clamped(aspect: shape)
        let generator = AVAssetImageGenerator(asset: AVURLAsset(url: video))
        generator.appliesPreferredTrackTransform = true
        // Frames big enough that the square cut from them is `side` across (never more than the
        // video has): the short side at `side` × zoom, so the long one that times the shape.
        let long = side * framed.zoom * max(shape, 1 / shape)
        generator.maximumSize = CGSize(width: long, height: long)       // fits inside, shape kept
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
            frames.append(square(frame, framing: framed, side: Int(side)))
        }
        guard frames.count >= 2 else { return nil }
        return encode(frames, delay: 1 / fps)
    }

    /// The framing's square of `image`, at most `side` across (never enlarged), redrawn as plain
    /// 8-bit sRGB — a wide-gamut or 10-bit frame goes to the GIF encoder as ordinary pixels
    /// rather than whatever it makes of the original's colour space.
    private static func square(_ image: CGImage, framing: Framing, side: Int) -> CGImage {
        let box = framing.box(width: Double(image.width), height: Double(image.height))
        let crop = CGRect(x: box.minX.rounded(), y: box.minY.rounded(),
                          width: box.width.rounded(), height: box.height.rounded())
        let cut = image.cropping(to: crop) ?? image             // (pixel coordinates, from the top left)
        let out = max(2, min(side, min(cut.width, cut.height)))
        guard let space = CGColorSpace(name: CGColorSpace.sRGB),
              let context = CGContext(data: nil, width: out, height: out, bitsPerComponent: 8,
                                      bytesPerRow: 0, space: space,
                                      bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { return cut }
        context.interpolationQuality = .high
        context.draw(cut, in: CGRect(x: 0, y: 0, width: out, height: out))
        return context.makeImage() ?? cut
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
        // The moving picture is a UIKit view that takes no touches (it mustn't swallow the tile's own), so
        // while it plays nothing in the middle of a bubble or tile counted as tappable — a tap there went
        // nowhere, but only when the cover had a slot to move in ("sometimes nothing happens"). The whole
        // cover is the shape a tap lands on, whichever of the three is showing.
        .contentShape(Rectangle())
        .task(id: url) { await load() }
        .onDisappear { release() }
    }

    private func load() async {
        release()
        // Reduce Motion: a cover that never stops moving is exactly what that setting is for — the
        // still stays (as Photo Browser for Mac does).
        guard !UIAccessibility.isReduceMotionEnabled else { return }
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
/// The preview is the video itself, muted, looping over exactly the chosen stretch, inside the
/// square the cover is cut from — so what plays here is what the cover will show. Pinch (or the
/// − / + buttons) to zoom, drag to move; **Tile / Bubble** shows it as the folder's thumbnail or
/// in a highlight's ring.
struct GIFCoverEditor: View {
    let video: URL

    /// How the square is shown: as the folder's tile, or as a highlight bubble.
    enum Look: String, CaseIterable, Identifiable {
        case tile = "Tile"
        case bubble = "Bubble"
        var id: String { rawValue }
    }

    /// A highlight's ring (the app's warm gradient — `FolderView.bubbleRing`'s default).
    private static let ring = LinearGradient(colors: [Color(red: 0.99, green: 0.60, blue: 0.11),
                                                      Color(red: 0.95, green: 0.27, blue: 0.42),
                                                      Color(red: 0.56, green: 0.23, blue: 0.83)],
                                             startPoint: .topLeading, endPoint: .bottomTrailing)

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
    @State private var framing = GIFCover.Framing()     // the square the cover is cut from
    @State private var aspect = 0.0                     // the video's shape (width ÷ height); 0 until read
    @State private var look = Look.tile
    @State private var dragFrom: GIFCover.Framing?      // the framing when a drag / a pinch began
    @State private var pinchFrom: Double?

    init(video: URL, startAt: Double = 0) {
        self.video = video
        _start = State(initialValue: startAt.isFinite ? max(0, startAt) : 0)
        _folder = State(initialValue: video.deletingLastPathComponent())
    }

    private var range: (start: Double, length: Double) {
        GIFCover.clamp(start: start, length: length, duration: duration)
    }
    private var lastStart: Double { max(0, duration - range.length) }
    private var shape: Double { aspect > 0 ? aspect : 16.0 / 9.0 }

    /// The square, live: the video laid out so that the framing's square fills `side`, clipped to
    /// the tile's rounded square or the bubble's circle. The player view is given the size the
    /// whole frame has at this zoom and slid so the square's centre sits in the middle.
    private func stage(side: CGFloat) -> some View {
        let f = framing.clamped(aspect: shape)
        let inner = look == .bubble ? side - 26 : side              // (a bubble's picture sits inside its ring)
        let shown = CGSize(width: inner * max(shape, 1) * f.zoom, height: inner * max(1 / shape, 1) * f.zoom)
        return ZStack {
            if look == .bubble {
                Circle().strokeBorder(Self.ring, lineWidth: 6).frame(width: side, height: side)
            }
            ClipLoopPlayer(url: video, start: range.start, length: range.length, paused: making)
                .frame(width: shown.width, height: shown.height)
                .offset(x: (0.5 - f.cx) * shown.width, y: (0.5 - f.cy) * shown.height)
                .frame(width: inner, height: inner)
                .background(.black)
                .clipShape(look == .bubble ? AnyShape(Circle())
                                           : AnyShape(RoundedRectangle(cornerRadius: 14, style: .continuous)))
                .overlay(alignment: .bottom) {
                    if look == .tile {                              // the name, as a folder's tile carries it
                        Text(folder.lastPathComponent)
                            .font(.system(size: 13, weight: .medium)).lineLimit(1)
                            .foregroundStyle(.white)
                            .padding(.horizontal, 12).padding(.vertical, 5)
                            .background(.ultraThinMaterial, in: Capsule())
                            .padding(.horizontal, 10).padding(.bottom, 10)
                            .allowsHitTesting(false)
                    }
                }
                .contentShape(Rectangle())
                .gesture(
                    DragGesture()
                        .onChanged { value in
                            let from = dragFrom ?? f
                            dragFrom = from
                            framing = GIFCover.Framing(cx: from.cx - Double(value.translation.width / shown.width),
                                                       cy: from.cy - Double(value.translation.height / shown.height),
                                                       zoom: framing.zoom).clamped(aspect: shape)
                        }
                        .onEnded { _ in dragFrom = nil }
                        .simultaneously(with: MagnifyGesture()
                            .onChanged { value in
                                let from = pinchFrom ?? f.zoom
                                pinchFrom = from
                                setZoom(from * Double(value.magnification))
                            }
                            .onEnded { _ in pinchFrom = nil })
                )
        }
        .frame(width: side, height: side)
        .overlay {
            if making {
                ZStack {
                    Color.black.opacity(0.55)
                    VStack(spacing: 10) {
                        ProgressView().tint(.white)
                        Text("Making the GIF…").font(.footnote).foregroundStyle(.white)
                    }
                }
                .clipShape(look == .bubble ? AnyShape(Circle())
                                           : AnyShape(RoundedRectangle(cornerRadius: 14, style: .continuous)))
            }
        }
    }

    private func setZoom(_ zoom: Double) {
        framing = GIFCover.Framing(cx: framing.cx, cy: framing.cy, zoom: zoom).clamped(aspect: shape)
    }

    private func zoomButton(_ symbol: String, by factor: Double) -> some View {
        Button { setZoom(framing.zoom * factor) } label: {
            Image(systemName: symbol).frame(width: 34, height: 34)
                .background(Color(white: 0.5).opacity(0.14), in: Circle())
        }
        .buttonStyle(.plain)
        .buttonRepeatBehavior(.enabled)
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 16) {
                // The cover itself: the square of the video it's cut from, as a tile or a bubble.
                GeometryReader { geo in
                    stage(side: min(geo.size.width, geo.size.height))
                        .frame(width: geo.size.width, height: geo.size.height)
                }
                .aspectRatio(1, contentMode: .fit)
                .frame(maxWidth: 320)

                HStack(spacing: 10) {
                    Picker("Shown as", selection: $look) {
                        ForEach(Look.allCases) { Text($0.rawValue).tag($0) }
                    }
                    .pickerStyle(.segmented)
                    .frame(maxWidth: 170)
                    Spacer()
                    zoomButton("minus.magnifyingglass", by: 1 / 1.25)
                    Text(String(format: "%.1f×", framing.zoom))
                        .font(.footnote.monospacedDigit()).foregroundStyle(.secondary)
                        .frame(minWidth: 36)
                    zoomButton("plus.magnifyingglass", by: 1.25)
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
            aspect = await MetadataLoader.withTimeout(8) { await GIFCover.aspect(of: url) } ?? 0
            framing = framing.clamped(aspect: shape)
        }
        .onChange(of: length) { _, _ in start = range.start }
        .sheet(isPresented: $showFolderPicker) {
            FolderPicker(root: library.rootURL ?? video.deletingLastPathComponent(),
                         confirmTitle: "Use Here", startAt: folder) { picked in folder = picked }
        }
        .interactiveDismissDisabled()          // (a drag here frames the cover — it mustn't also pull the sheet away)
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
        let url = video, r = range, target = folder, framed = framing.clamped(aspect: shape)
        work = Task {
            let data = await GIFCover.makeCover(video: url, start: r.start, length: r.length, framing: framed)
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
