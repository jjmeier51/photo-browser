import Foundation
// Stand-ins for what the extracted code expects from Photo Browser and from iOS.
nonisolated(unsafe) var testContainer: URL = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("vzgroup-\(UUID().uuidString)")
extension FileManager {
    nonisolated func containerURL(forSecurityApplicationGroupIdentifier id: String) -> URL? { testContainer }
}
nonisolated enum DriveWriter {
    static func createDirectory(at dir: URL) throws { try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true) }
    static func moveItem(at src: URL, to dest: URL) throws {
        guard !FileManager.default.fileExists(atPath: dest.path) else { throw CocoaError(.fileWriteFileExists) }
        try FileManager.default.moveItem(at: src, to: dest)
    }
    static func fullSyncFileAndParent(_ url: URL) {}
}
nonisolated enum FileActions {
    static func uniqueDestination(for name: String, in folder: URL) -> URL {
        let fm = FileManager.default
        var dest = folder.appendingPathComponent(name.isEmpty ? "Photo" : name)
        let base = dest.deletingPathExtension().lastPathComponent, ext = dest.pathExtension
        var n = 1
        while fm.fileExists(atPath: dest.path) {
            dest = folder.appendingPathComponent(ext.isEmpty ? "\(base) \(n)" : "\(base) \(n).\(ext)")
            n += 1
        }
        return dest
    }
}
