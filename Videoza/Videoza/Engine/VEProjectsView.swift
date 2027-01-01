import SwiftUI

/// A project's row and cover thumbnail (the list itself is Videoza's home screen, `VZHome.swift`).
struct VEProjectRow: View {
    let summary: VEProjectSummary
    let sizes: VEProjectSizes?

    var body: some View {
        HStack(spacing: 12) {
            VECoverThumb(url: summary.coverURL, aspect: summary.canvas?.aspect ?? (16.0 / 9.0))
                .frame(width: 84, height: 64)
            VStack(alignment: .leading, spacing: 3) {
                Text(summary.name).font(.headline).lineLimit(1)
                HStack(spacing: 6) {
                    Text(VETimeUtil.format(summary.duration, fps: 30))
                    Text("·"); Text(summary.ratio.rawValue)
                    Text("·"); Text("\(summary.clipCount) clip\(summary.clipCount == 1 ? "" : "s")")
                }
                .font(.caption).foregroundStyle(.secondary)
                Text("Edited \(summary.modifiedAt.formatted(.relative(presentation: .named)))" + savedSuffix)
                    .font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                if let s = sizes {
                    Text("Media \(bytes(s.media)) · Caches \(bytes(s.caches)) · Exports \(bytes(s.exports))")
                        .font(.caption2).foregroundStyle(.tertiary).lineLimit(1)
                }
                if summary.unreadable {
                    Label("Needs recovery", systemImage: "exclamationmark.triangle.fill").font(.caption2).foregroundStyle(.yellow)
                }
            }
            Spacer()
        }
        .contentShape(Rectangle())
    }

    private func bytes(_ b: Int64) -> String { ByteCountFormatter.string(fromByteCount: b, countStyle: .file) }

    private var savedSuffix: String {
        guard let saved = summary.lastSavedAt else { return "" }
        return " · saved " + saved.formatted(date: .abbreviated, time: .shortened)
    }
}

struct VECoverThumb: View {
    let url: URL
    let aspect: Double
    @State private var image: UIImage?
    var radius: CGFloat = 8
    var body: some View {
        // The picture is laid *over* the tile's own shape and cut to it. (It used to share a stack with it: a
        // picture that is filled to a frame asks for more room than the frame, the stack grew to give it, and
        // covers spilled over their tiles and each other — the home screen's jumbled thumbnails.)
        RoundedRectangle(cornerRadius: radius, style: .continuous).fill(Color(white: 0.16))
            .overlay {
                if let image {
                    Image(uiImage: image).resizable().scaledToFill()
                } else {
                    Image(systemName: "film").font(.title2).foregroundStyle(.secondary)
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: radius, style: .continuous))
            .contentShape(RoundedRectangle(cornerRadius: radius, style: .continuous))
        .task(id: url) {
            let path = url.path
            image = await Task.detached(priority: .utility) { UIImage(contentsOfFile: path).map { VEMediaService.resized($0, maxPixel: 480) } }.value
        }
    }
}
