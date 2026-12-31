import Foundation
// Stand-ins for what Linux lacks.
nonisolated struct CMTime: Sendable { var value: Int64; var timescale: Int32
    init(value: Int64, timescale: Int32) { self.value = value; self.timescale = timescale }
    var seconds: Double { Double(value) / Double(timescale) }
    var isNumeric: Bool { true } }
nonisolated func CMTimeGetSeconds(_ t: CMTime) -> Double { t.seconds }
nonisolated func CMTimeConvertScale(_ t: CMTime, timescale: Int32, method: Int) -> CMTime { CMTime(value: Int64((t.seconds * Double(timescale)).rounded()), timescale: timescale) }
nonisolated(unsafe) var testContainer: URL = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("vzgroup-\(UUID().uuidString)")
extension FileManager {
    nonisolated func containerURL(forSecurityApplicationGroupIdentifier id: String) -> URL? { testContainer }
}
