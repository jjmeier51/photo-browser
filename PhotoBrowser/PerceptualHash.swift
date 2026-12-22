import Foundation
import ImageIO
import CoreGraphics

/// A tiny perceptual **dHash** (difference hash) for near-duplicate image detection: images that are
/// the same picture re-encoded, resized, lightly edited or re-saved hash to the same (or very close)
/// 64-bit value, even when their bytes and exact dimensions differ — which size+dimension matching
/// misses. Pure ImageIO/CoreGraphics (no dependency), and cheap: it decodes each image once at a
/// tiny size. Runs off the main actor (call from a detached task).
enum PerceptualHash {
    /// 64-bit dHash: downscale to 9×8 grayscale, then set one bit per row for each pixel brighter
    /// than its right neighbour (8 comparisons × 8 rows). Returns nil if the image can't be decoded.
    nonisolated static func dHash(_ url: URL) -> UInt64? {
        guard let src = CGImageSourceCreateWithURL(url as CFURL, nil) else { return nil }
        let opts: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: 32]
        guard let cg = CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary) else { return nil }

        let w = 9, h = 8
        var buf = [UInt8](repeating: 0, count: w * h)
        guard let ctx = CGContext(data: &buf, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w,
                                  space: CGColorSpaceCreateDeviceGray(),
                                  bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return nil }
        ctx.interpolationQuality = .low
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))

        var hash: UInt64 = 0
        var bit: UInt64 = 0
        for row in 0..<h {
            for col in 0..<(w - 1) {
                if buf[row * w + col] > buf[row * w + col + 1] { hash |= (1 << bit) }
                bit += 1
            }
        }
        return hash
    }

    /// Hamming distance between two hashes — how many of the 64 bits differ. 0 = identical look;
    /// small values (≤ ~10) mean visually the same/near-duplicate.
    nonisolated static func distance(_ a: UInt64, _ b: UInt64) -> Int { (a ^ b).nonzeroBitCount }

    // MARK: - The same picture, looked at closely

    /// The 9×8 dHash sketches two different photos taken from the same spot (the same door, another pose or
    /// outfit) alike — Photo Browser for Mac listed such a pair as "Same picture" (Dec 22). So a look-alike by the
    /// hash is only a candidate: both pictures are drawn at 32×32 grey, each evened out (mean 0, spread 1), and must
    /// correlate ≥ `fineAlike` with no more than `fineApart` of the cells more than `fineCell` apart. Measured: that
    /// pair 0.91 / 6.7 %; copies of one photo (half size, gamma, brighter and flatter, warmer, JPEG 40, 1 % crop)
    /// ≥ 0.99 / ≤ 0.1 %. **The same steps and numbers as `mac/duplicates.py` (`fingerprint`, `same_picture`) —
    /// keep the two in step.**
    nonisolated static let fineSide = 32
    nonisolated static let fineAlike: Float = 0.97
    nonisolated static let fineApart: Float = 0.02
    nonisolated static let fineCell: Float = 0.8

    /// The picture at 32×32 grey, upright, evened out — nil when it can't be decoded.
    nonisolated static func fingerprint(_ url: URL) -> [Float]? {
        guard let src = CGImageSourceCreateWithURL(url as CFURL, nil) else { return nil }
        let opts: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: fineSide * 4]
        guard let cg = CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary) else { return nil }
        let n = fineSide
        var buf = [UInt8](repeating: 0, count: n * n)
        guard let ctx = CGContext(data: &buf, width: n, height: n, bitsPerComponent: 8, bytesPerRow: n,
                                  space: CGColorSpaceCreateDeviceGray(),
                                  bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return nil }
        ctx.interpolationQuality = .medium
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: n, height: n))
        let values = buf.map { Float($0) }
        let mean = values.reduce(0, +) / Float(values.count)
        let variance = values.reduce(0) { $0 + ($1 - mean) * ($1 - mean) } / Float(values.count)
        let spread = max(variance.squareRoot(), 1)
        return values.map { ($0 - mean) / spread }
    }

    /// Whether two fingerprints are the same picture (any size, brightness or colour; not another shot).
    nonisolated static func samePicture(_ a: [Float], _ b: [Float]) -> Bool {
        guard a.count == b.count, !a.isEmpty else { return false }
        var alike: Float = 0
        var apart = 0
        for i in a.indices {
            alike += a[i] * b[i]
            if abs(a[i] - b[i]) > fineCell { apart += 1 }
        }
        alike /= Float(a.count)
        return alike >= fineAlike && Float(apart) / Float(a.count) <= fineApart
    }
}
