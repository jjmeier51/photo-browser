import SwiftUI
import UIKit
import AVFoundation

/// One square tile: a folder, or a file with a lazily-loaded thumbnail.
/// The thumbnail is framed to the cell and clipped so wide/tall images can't
/// bleed over neighbouring tiles.
///
/// `Equatable` over everything it draws (not `onReady`, a closure SwiftUI can't compare): the grid
/// wraps it in `.equatable()`, so a selection tap or a favorite redraws the one or two tiles that
/// changed instead of every visible tile.
struct EntryCell: View, Equatable {
    nonisolated static func == (lhs: EntryCell, rhs: EntryCell) -> Bool {
        lhs.entry == rhs.entry && lhs.selecting == rhs.selecting && lhs.selected == rhs.selected
            && lhs.favorited == rhs.favorited && lhs.aiLabeled == rhs.aiLabeled && lhs.isLive == rhs.isLive
            && lhs.isAIGenerated == rhs.isAIGenerated && lhs.coverURL == rhs.coverURL
            && lhs.thumbnailOverrideURL == rhs.thumbnailOverrideURL && lhs.likeCount == rhs.likeCount
            && lhs.reactionScore == rhs.reactionScore && lhs.reviewsFolder == rhs.reviewsFolder
            && lhs.keptLocally == rhs.keptLocally
    }

    let entry: Entry
    var selecting: Bool = false
    var selected: Bool = false
    var favorited: Bool = false
    var aiLabeled: Bool = false
    var isLive: Bool = false
    var isAIGenerated: Bool = false
    var coverURL: URL? = nil
    var thumbnailOverrideURL: URL? = nil        // custom "Set as Thumbnail" image for this item
    var likeCount: Int? = nil
    var reactionScore: Int? = nil               // a SimpCity download's reactions (shown while sorting by them)
    var reviewsFolder: Bool = false             // a "Reviews" folder — marked with a green outline/glow
    var keptLocally: Bool = false               // a folder also kept on this iPhone (Sync to Local Folder)
    /// Fired once when the cell's visual content is finalized (cover/thumbnail loaded, or an icon
    /// that needs no load) — drives the home-screen launch haze, which lifts once tiles have settled.
    var onReady: () -> Void = {}

    @State private var image: UIImage?
    @State private var duration: String?
    @State private var cover: UIImage?
    @State private var reported = false

    /// Folders without a cover blend into the (orange) app background instead of
    /// showing a stark dark tile; everything else keeps a dark placeholder while its
    /// thumbnail loads.
    private var placeholderFill: Color {
        (entry.isFolder && cover == nil) ? .clear : Color(white: 0.10)
    }

    var body: some View {
        Rectangle()
            .fill(placeholderFill)
            .aspectRatio(1, contentMode: .fit)
            .overlay { content }
            .overlay(alignment: .bottomTrailing) {
                if entry.kind == .video {
                    Image(systemName: "play.circle.fill")
                        .foregroundStyle(.white).shadow(radius: 2).padding(5)
                }
            }
            .overlay(alignment: .bottomLeading) {
                VStack(alignment: .leading, spacing: 2) {
                    if let likeCount {
                        Label(InfoPanel.compactCount(likeCount), systemImage: "heart.fill")
                            .font(.system(size: 9, weight: .bold))
                            .foregroundStyle(.white)
                            .padding(.horizontal, 4).padding(.vertical, 1)
                            .background(.black.opacity(0.5), in: Capsule())
                    }
                    if let reactionScore {
                        Label(InfoPanel.compactCount(reactionScore), systemImage: "hand.thumbsup.fill")
                            .font(.system(size: 9, weight: .bold))
                            .foregroundStyle(.white)
                            .padding(.horizontal, 4).padding(.vertical, 1)
                            .background(.black.opacity(0.5), in: Capsule())
                    }
                    if entry.kind == .video, let duration {
                        Text(duration)
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundStyle(.white)
                            .padding(.horizontal, 4).padding(.vertical, 1)
                            .background(.black.opacity(0.5), in: Capsule())
                    }
                }
                .padding(4)
            }
            .overlay(alignment: .topTrailing) {
                VStack(alignment: .trailing, spacing: 3) {
                    if isLive { cornerBadge("LIVE", "livephoto", .black.opacity(0.5)) }
                    if isAIGenerated { cornerBadge("AI", "sparkles", .purple.opacity(0.85)) }
                    if keptLocally {
                        // Also on this iPhone: status shown on the item it describes.
                        Image(systemName: "iphone")
                            .font(.system(size: 10, weight: .bold))
                            .foregroundStyle(.white)
                            .padding(4)
                            .background(.black.opacity(0.5), in: Circle())
                    }
                }
                .padding(4)
            }
            .overlay(alignment: .topLeading) {
                if favorited || aiLabeled {
                    HStack(spacing: 3) {
                        if favorited { Image(systemName: "heart.fill").foregroundStyle(.red) }
                        if aiLabeled { Image(systemName: "sparkles").foregroundStyle(.yellow) }
                    }
                    .font(.system(size: 11, weight: .bold))
                    .shadow(color: .black.opacity(0.6), radius: 1)
                    .padding(5)
                }
            }
            .overlay { if selecting { selectionOverlay } }
            .clipShape(RoundedRectangle(cornerRadius: 5, style: .continuous))   // ever-so-slightly rounded
            // A Reviews folder stands out with a green outline and a soft green glow.
            .overlay {
                if reviewsFolder {
                    RoundedRectangle(cornerRadius: 5, style: .continuous)
                        .strokeBorder(Color.green, lineWidth: 2.5)
                }
            }
            .shadow(color: reviewsFolder ? .green.opacity(0.75) : .clear, radius: reviewsFolder ? 6 : 0)
            .contentShape(Rectangle())
            // One VoiceOver element per tile, saying what it is: a thumbnail has no words of its own, so a
            // grid of photos read as nothing at all. (The tap and the long-press menu stay the wrapper's.)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(spokenName)
            .accessibilityAddTraits(entry.isFolder ? .isButton : .isImage)
            .accessibilityAddTraits(selected ? .isSelected : [])
            .task(id: "\(entry.id.absoluteString)|\(thumbnailOverrideURL?.lastPathComponent ?? "")") {
                guard entry.kind == .image || entry.kind == .video || entry.kind == .pdf else {
                    if !entry.isFolder { report() }   // audio/other: an icon, instantly ready (folders report via the cover task)
                    return
                }
                // A custom "Set as Thumbnail" image wins; otherwise generate the usual thumbnail —
                // it's what the user is waiting on; the duration badge fills in right after.
                // (Read and decoded off the main thread: this closure runs on it.)
                if let ov = thumbnailOverrideURL, let custom = await CoverImageLoader.load(ov) {
                    image = custom
                } else {
                    image = await Thumbnailer.shared.thumbnail(
                        for: entry,
                        size: CGSize(width: 110, height: 110),
                        scale: UIScreen.main.scale)
                }
                if entry.kind == .video { duration = await Self.loadDuration(entry) }
                report()
            }
            .task(id: coverURL) {
                cover = await CoverImageLoader.load(coverURL)
                if entry.isFolder { report() }   // folder cell is finalized once its cover (or lack of one) resolves
            }
    }

    /// The thumbnail already in memory, drawn on the tile's first frame — otherwise a tile whose
    /// thumbnail is cached still rendered once empty and again after its load task resumed.
    private var memoryThumbnail: UIImage? {
        guard thumbnailOverrideURL == nil, entry.kind == .image || entry.kind == .video || entry.kind == .pdf
        else { return nil }
        return Thumbnailer.shared.cached(for: entry)
    }

    /// What VoiceOver says for the tile: its name, what it is, and the marks it carries.
    private var spokenName: String {
        var parts = [entry.name]
        switch entry.kind {
        case .folder: parts.append(reviewsFolder ? "Reviews folder" : "Folder")
        case .video:  parts.append(duration.map { "Video, \($0)" } ?? "Video")
        case .image:  parts.append(isLive ? "Live Photo" : "Photo")
        case .audio:  parts.append("Audio")
        case .pdf:    parts.append("PDF")
        case .other:  parts.append("File")
        }
        if favorited { parts.append("Favorite") }
        if aiLabeled { parts.append("To AI") }
        if isAIGenerated { parts.append("AI-generated") }
        if keptLocally { parts.append("Also on this iPhone") }
        if entry.isUnreadable { parts.append("Can't be read") }
        return parts.joined(separator: ", ")
    }

    /// Fires `onReady` exactly once for this cell.
    private func report() {
        guard !reported else { return }
        reported = true
        onReady()
    }

    @ViewBuilder private var content: some View {
        if entry.isFolder {
            if let cover {
                GeometryReader { geo in
                    Group {
                        if let coverURL, GIFCover.isGIF(coverURL) {
                            // A GIF cover moves (`cover` is its first frame, shown until it does).
                            AnimatedCover(url: coverURL, still: cover)
                        } else {
                            Image(uiImage: cover)
                                .resizable().scaledToFill()
                                .allowedDynamicRange(.high)
                        }
                    }
                    .frame(width: geo.size.width, height: geo.size.height)
                    .clipped()
                }
                .overlay(alignment: .bottom) {
                    // Frosted capsule: a blurred-glass pill (iOS home-screen folder style) keeps
                    // the name readable on ANY cover — the old white-text-with-shadow washed out
                    // on light, busy images. SF Pro at 9.5pt (~15% under caption2); the faint
                    // white wash lightens the dark glass a touch.
                    Text(entry.name)
                        .font(.system(size: 9.5, weight: .medium)).lineLimit(1)
                        .foregroundStyle(.white)
                        .padding(.horizontal, 8).padding(.vertical, 3)
                        .background {
                            ZStack {
                                Capsule().fill(.ultraThinMaterial)
                                Capsule().fill(.white.opacity(0.10))
                            }
                            .opacity(0.7)   // let more of the cover show through the glass
                        }
                        .overlay(Capsule().strokeBorder(.white.opacity(0.15), lineWidth: 0.5))
                        .padding(.horizontal, 4)
                        .padding(.bottom, 5)
                }
            } else if entry.isUnreadable {
                // A folder iOS's exFAT driver can't read (see `Entry.unreadable`): shown, flagged,
                // rather than silently missing — opening it explains the Mac-side repair.
                VStack(spacing: 6) {
                    Image(systemName: "folder.badge.questionmark").font(.system(size: 30))
                        .foregroundStyle(.orange)
                    Text(entry.name)
                        .font(.caption2).lineLimit(2)
                        .multilineTextAlignment(.center).padding(.horizontal, 4)
                        .foregroundStyle(.white)
                    Text("Can’t read on iOS")
                        .font(.system(size: 9, weight: .semibold)).foregroundStyle(.orange)
                }
            } else {
                VStack(spacing: 6) {
                    Image(systemName: "folder.fill").font(.system(size: 34))
                        .foregroundStyle(.white.opacity(0.55))               // soft, blends with the background
                    Text(entry.name)
                        .font(.caption2).lineLimit(2)
                        .multilineTextAlignment(.center).padding(.horizontal, 4)
                        .foregroundStyle(.white)
                        .shadow(color: .black.opacity(0.5), radius: 1)       // legible on the gradient
                }
            }
        } else if let image = image ?? memoryThumbnail {
            GeometryReader { geo in
                Image(uiImage: image)
                    .resizable()
                    .scaledToFill()
                    .frame(width: geo.size.width, height: geo.size.height)
                    .clipped()
            }
        } else if entry.kind == .other {
            // Show the file's name (e.g. an .html link sheet) rather than just its type, so it's
            // identifiable at a glance.
            VStack(spacing: 6) {
                Image(systemName: otherIcon).font(.system(size: 30)).foregroundStyle(.secondary)
                Text(entry.name).font(.caption2).foregroundStyle(.secondary)
                    .lineLimit(2).multilineTextAlignment(.center).padding(.horizontal, 4)
            }
        } else if entry.kind == .audio {
            VStack(spacing: 6) {
                Image(systemName: "music.note").font(.system(size: 30)).foregroundStyle(.secondary)
                Text(entry.name).font(.caption2).foregroundStyle(.secondary)
                    .lineLimit(2).multilineTextAlignment(.center).padding(.horizontal, 4)
            }
        } else {
            Image(systemName: entry.kind.systemImage).font(.title3).foregroundStyle(.secondary)
        }
    }

    /// Tiles recycle as the grid scrolls, so without a cache every pass over a
    /// video re-opens its AVAsset just to re-read the duration — slow on an
    /// external drive. Keyed by path|mtime|size so in-place edits invalidate.
    private static let durationCache: NSCache<NSString, NSString> = {
        let cache = NSCache<NSString, NSString>()
        cache.countLimit = 20_000
        return cache
    }()

    private static func loadDuration(_ entry: Entry) async -> String? {
        let key = "\(entry.url.stableCacheID)|\(Int(entry.modified.timeIntervalSince1970))|\(entry.size)" as NSString
        if let cached = durationCache.object(forKey: key) { return cached as String }
        // Durations come from the media-spec store, which persists to disk — so a
        // video's AVAsset is opened at most once ever, not once per launch. (This
        // also pre-warms the spec the resolution/HDR filters need.)
        let s = await MetadataLoader.mediaSpec(for: entry).duration
        guard s.isFinite, s > 0 else { return nil }
        let t = Int(s.rounded())
        let label = String(format: "%d:%02d", t / 60, t % 60)
        durationCache.setObject(label as NSString, forKey: key)
        return label
    }

    private func cornerBadge(_ text: String, _ icon: String, _ bg: Color) -> some View {
        Label(text, systemImage: icon)
            .font(.system(size: 9, weight: .bold))
            .foregroundStyle(.white)
            .padding(.horizontal, 4).padding(.vertical, 1)
            .background(bg, in: Capsule())
    }

    private var otherIcon: String {
        switch entry.url.pathExtension.lowercased() {
        case "zip", "rar", "7z", "tar", "gz", "gzip": return "doc.zipper"
        case "txt", "rtf", "md": return "doc.text"
        default: return "doc"
        }
    }

    private var extLabel: String {
        let ext = entry.url.pathExtension.lowercased()
        return ext.isEmpty ? "File" : ".\(ext) File"
    }

    private var selectionOverlay: some View {
        ZStack {
            if selected { Color.accentColor.opacity(0.25) }
            VStack { Spacer(); HStack {
                Image(systemName: selected ? "checkmark.circle.fill" : "circle")
                    .foregroundStyle(selected ? Color.accentColor : .white)
                    .background(Circle().fill(.black.opacity(0.25)))
                    .padding(5)
                Spacer()
            } }
        }
    }
}
