import Foundation
import UIKit
import CoreImage
import AVFoundation
import UniformTypeIdentifiers

/// The few things the shared code expects from Photo Browser that Videoza supplies itself.
///
/// Videoza builds a handful of Photo Browser's own files **by reference** (see the project's "From Photo
/// Browser" group: the stickers, the text renderer, the body / face / makeup / skin code, `DriveWriter`,
/// `Haptics`, `VideozaLink`), and the video engine in `Engine/` was Photo Browser's built-in editor. Between
/// them they name five things that live in files Videoza does *not* build; this file stands in for those,
/// with the same names so the shared files compile untouched.

/// Folder listings (`Library.coordinatedContents` in Photo Browser): read through a file coordinator so the
/// system reconciles what other apps wrote to an external drive before the listing is taken.
/// Hidden files are left out, as there: a `._Name.vep` beside a project on an exFAT drive, or a half-written
/// `.name.tmp`, must not be listed as a project or as media.
nonisolated enum VZFiles {
    static func contents(of folder: URL, keys: [URLResourceKey]) -> [URL] {
        let fm = FileManager.default
        var result: [URL] = []
        var coordError: NSError?
        NSFileCoordinator().coordinate(readingItemAt: folder, options: [.withoutChanges], error: &coordError) { u in
            result = (try? fm.contentsOfDirectory(at: u, includingPropertiesForKeys: keys, options: [.skipsHiddenFiles])) ?? []
        }
        if coordError != nil || result.isEmpty {
            result = (try? fm.contentsOfDirectory(at: folder, includingPropertiesForKeys: keys, options: [.skipsHiddenFiles])) ?? result
        }
        // The coordinator may hand back another spelling of the folder; keep the caller's.
        return result.map { folder.appendingPathComponent($0.lastPathComponent, isDirectory: $0.hasDirectoryPath) }
    }
}

/// What the media picker lists (Photo Browser's `Entry`, as much of it as the picker uses).
nonisolated enum FileKind: String, Codable, Sendable { case folder, image, video, audio, pdf, other }

nonisolated struct Entry: Identifiable, Hashable, Sendable {
    let url: URL
    let name: String
    let kind: FileKind
    let size: Int64
    let modified: Date
    var id: URL { url }
    var isFolder: Bool { kind == .folder }
}

/// Thumbnails for the media picker: a video's frame or a photo's small copy, kept in memory only.
nonisolated final class Thumbnailer: @unchecked Sendable {
    static let shared = Thumbnailer()
    private let cache = NSCache<NSURL, UIImage>()

    func thumbnail(for entry: Entry, size: CGSize, scale: CGFloat) async -> UIImage? {
        if let hit = cache.object(forKey: entry.url as NSURL) { return hit }
        let side = max(size.width, size.height) * scale
        let made = await Self.make(entry.url, kind: entry.kind, side: side)
        if let made { cache.setObject(made, forKey: entry.url as NSURL) }
        return made
    }

    @concurrent private static func make(_ url: URL, kind: FileKind, side: CGFloat) async -> UIImage? {
        switch kind {
        case .video:
            let gen = AVAssetImageGenerator(asset: AVURLAsset(url: url))
            gen.appliesPreferredTrackTransform = true
            gen.maximumSize = CGSize(width: side, height: side)
            guard let cg = try? await gen.image(at: .zero).image else { return nil }
            return UIImage(cgImage: cg)
        case .image:
            return VEMediaService.downsampledImage(url, maxPixel: Int(side))
        default:
            return nil
        }
    }
}

/// The photo editor's shared Core Image context (`PhotoEditorIO.context`), which its mesh warp renders with.
nonisolated enum PhotoEditorIO {
    nonisolated(unsafe) static let context = CIContext(options: [.useSoftwareRenderer: false])
}
