import SwiftUI
import AVFoundation
import ImageIO

/// **Reorder Clips** — every clip of the timeline as a row, to be dragged into the order wanted. (A clip can
/// be dragged along the timeline itself too; this is the same thing with all of them in view at once, which is
/// what makes a long timeline easy to rearrange.) Nothing changes until Done, and Done is one undo step.
struct VZReorderSheet: View {
    let session: VEEditorSession
    @Environment(\.dismiss) private var dismiss
    /// The clips' ids in the order being made.
    @State private var order: [String] = []
    @State private var loaded = false

    private var clips: [VEClip] {
        let byID = Dictionary(uniqueKeysWithValues: session.project.tracks.main.map { ($0.id, $0) })
        return order.compactMap { byID[$0] }
    }
    private var changed: Bool { order != session.project.tracks.main.map(\.id) }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    ForEach(Array(clips.enumerated()), id: \.element.id) { i, clip in
                        row(clip, number: i + 1)
                            .listRowBackground(VZTheme.surface)
                    }
                    .onMove { from, to in order.move(fromOffsets: from, toOffset: to) }
                } footer: {
                    Text("Drag a clip by its handle. The first plays first.")
                }
            }
            .scrollContentBackground(.hidden)
            .background(VZTheme.background)
            // (Always in edit mode: the handles are the whole point of the screen.)
            .environment(\.editMode, .constant(.active))
            .navigationTitle("Reorder Clips")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .principal) {
                    Button { order.reverse() } label: { Label("Reverse", systemImage: "arrow.up.arrow.down") .labelStyle(.titleAndIcon).font(.footnote) }
                        .disabled(order.count < 2)
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") {
                        if changed { session.reorderClips(order) }
                        dismiss()
                    }
                    .fontWeight(.semibold)
                }
            }
        }
        .preferredColorScheme(.dark)
        .onAppear {
            guard !loaded else { return }
            loaded = true
            order = session.project.tracks.main.map(\.id)
        }
    }

    private func row(_ clip: VEClip, number: Int) -> some View {
        let source = session.project.source(clip.mediaId)
        return HStack(spacing: 12) {
            Text("\(number)").font(.footnote.monospacedDigit().weight(.bold)).foregroundStyle(.secondary).frame(width: 22)
            VZClipThumb(url: source.map { session.store.resolve($0.path, package: session.document.packageURL) },
                        isVideo: clip.kind == .video, at: clip.sourceRange.start)
                .frame(width: 64, height: 64)
            VStack(alignment: .leading, spacing: 3) {
                Text(source?.displayName ?? "Missing").font(.subheadline.weight(.medium)).lineLimit(1)
                HStack(spacing: 5) {
                    Image(systemName: clip.kind == .video ? "video.fill" : "photo.fill").font(.caption2)
                    Text(VETimeUtil.format(clip.timelineDuration, fps: session.project.settings.frameRate)).font(.caption.monospacedDigit())
                }
                .foregroundStyle(.secondary)
            }
        }
        .padding(.vertical, 2)
    }
}

/// A small picture of a clip: the frame it starts on (a video), or the photo itself.
struct VZClipThumb: View {
    let url: URL?
    let isVideo: Bool
    let at: VETime
    @State private var image: UIImage?

    var body: some View {
        RoundedRectangle(cornerRadius: 10, style: .continuous).fill(Color(white: 0.16))
            .overlay {
                if let image { Image(uiImage: image).resizable().scaledToFill() }
                else { Image(systemName: isVideo ? "film" : "photo").foregroundStyle(.secondary) }
            }
            .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            .task(id: url) {
                guard let url else { return }
                image = await Self.picture(url, isVideo: isVideo, at: at)
            }
    }

    /// Read off the main thread: a frame from a file on a drive can take a moment.
    @concurrent nonisolated private static func picture(_ url: URL, isVideo: Bool, at: VETime) async -> UIImage? {
        if isVideo {
            let generator = AVAssetImageGenerator(asset: AVURLAsset(url: url))
            generator.appliesPreferredTrackTransform = true
            generator.maximumSize = CGSize(width: 200, height: 200)
            guard let frame = try? await generator.image(at: VETimeUtil.cm(at)).image else { return nil }
            return UIImage(cgImage: frame)
        }
        guard let source = CGImageSourceCreateWithURL(url as CFURL, [kCGImageSourceShouldCache: false] as CFDictionary) else { return nil }
        let options: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true, kCGImageSourceCreateThumbnailWithTransform: true,
                                        kCGImageSourceThumbnailMaxPixelSize: 200]
        return CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary).map { UIImage(cgImage: $0) }
    }
}

extension VEEditorSession {
    /// The main track put in the order of `ids` (clips not named keep their places at the end, so nothing can
    /// be lost by a list that is out of date). One undo step.
    func reorderClips(_ ids: [String]) {
        guard !document.readOnly else { return }
        edit("Reorder clips") { p in
            let byID = Dictionary(uniqueKeysWithValues: p.tracks.main.map { ($0.id, $0) })
            var seen = Set<String>()
            var next: [VEClip] = []
            for id in ids { if let c = byID[id], seen.insert(id).inserted { next.append(c) } }
            for c in p.tracks.main where !seen.contains(c.id) { next.append(c) }
            p.tracks.main = next
        }
        toast = "Clips reordered."
    }
}
