import Foundation
// Stand-ins for the app's own types the sync engine touches (tests only).
enum MetadataBackup {
    static let driveFolderName = ".Photo Browser Metadata"
    static func driveBackupDirectory(root: URL) -> URL { root.appendingPathComponent(driveFolderName, isDirectory: true) }
}
struct MetadataSnapshot: Codable, Sendable { var createdAt: Double = 0; var rootName: String = "" }
enum Refusals {
    static let fileName = "refusals.json"
    struct Photo: Sendable { let key: String; let length: Int; let name: String; let from: String }
    static func fold(_ s: String) -> String { s.lowercased() }
}
enum DriveWriter {
    static func createDirectory(at dir: URL) throws { try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true) }
    static func copyItem(at src: URL, to dest: URL) throws {
        if FileManager.default.fileExists(atPath: dest.path) { throw NSError(domain: "test", code: 17, userInfo: [NSLocalizedDescriptionKey: "exists"]) }
        let tmp = dest.deletingLastPathComponent().appendingPathComponent(".pbcopy_" + UUID().uuidString)
        try FileManager.default.copyItem(at: src, to: tmp)
        try FileManager.default.moveItem(at: tmp, to: dest)
    }
    static func moveItem(at src: URL, to dest: URL) throws { try FileManager.default.moveItem(at: src, to: dest) }
    static func writeDataSync(_ data: Data, to dest: URL, dates: (created: Date?, modified: Date?)? = nil) throws {
        try data.write(to: dest, options: .atomic)
        if let m = dates?.modified { try FileManager.default.setAttributes([.modificationDate: m], ofItemAtPath: dest.path) }
    }
}
extension URL { var stableCacheID: String { path } }
extension Int64 { var sizeString: String { ByteCountFormatter.string(fromByteCount: self, countStyle: .file) } }
