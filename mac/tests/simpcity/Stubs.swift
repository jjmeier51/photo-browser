import Foundation
// Stand-ins for the app's own types the two files touch (the real ones need the app).
nonisolated enum SimpCity {
    static let folderName = "simpcity"
    static let recordName = ".simpcity.json"
    static let videoExts: Set<String> = ["mp4", "mov", "m4v", "webm", "mkv"]
    nonisolated final class Dedup { static let minSize: Int64 = 1 << 20 }
    nonisolated struct Record {
        var threads: [String: [String: Any]] = [:]
        init(folder: URL) {
            if let data = try? Data(contentsOf: folder.appendingPathComponent(SimpCity.recordName)),
               let doc = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                for (k, v) in (doc["threads"] as? [String: Any]) ?? [:] { if let v = v as? [String: Any] { threads[k] = v } }
            }
        }
    }
}
nonisolated enum MetadataBackup {
    static func driveBackupDirectory(root: URL) -> URL { root.appendingPathComponent(".Photo Browser Metadata", isDirectory: true) }
}
nonisolated enum DriveWriter {
    static func createDirectory(at url: URL) throws { try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true) }
    static func writeDataSync(_ data: Data, to url: URL) throws { try data.write(to: url, options: .atomic) }
}
nonisolated enum FolderLinks {
    static func relative(_ folder: URL, root: URL) -> String? {
        let base = root.standardizedFileURL.path, path = folder.standardizedFileURL.path
        if path == base { return "" }
        guard path.hasPrefix(base + "/") else { return nil }
        return String(path.dropFirst(base.count + 1)).precomposedStringWithCanonicalMapping
    }
}
