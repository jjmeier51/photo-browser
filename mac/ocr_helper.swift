// Photo Browser for Mac — Apple's text recognition (Vision) for Find Jersey Number (jersey.py).
//
// Kept running by jersey.VisionReader: one photo path per line on stdin, one line of JSON per photo on stdout:
//   {"path": "...", "items": [{"t": "27", "c": 0.93, "b": [x, y, w, h]}, ...]}
// Boxes are fractions of the upright picture, measured from its top-left. Each piece of text gives its three best
// readings (a creased "27" is often the second one). Language correction is off: numbers aren't words.
// Built once with swiftc (-parse-as-library) into ~/Library/Caches/PhotoBrowser/ocr_helper.

import Foundation
import ImageIO
import Vision

@main
struct OCRHelper {
    static func items(for path: String) -> [[String: Any]] {
        let url = URL(fileURLWithPath: path)
        guard let source = CGImageSourceCreateWithURL(url as CFURL, nil) else { return [] }
        let options: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,      // upright, as it's meant to be seen
            kCGImageSourceThumbnailMaxPixelSize: 3200,
        ]
        guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary) else { return [] }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        request.minimumTextHeight = 0.012
        request.recognitionLanguages = ["en-US"]
        let handler = VNImageRequestHandler(cgImage: image, options: [:])
        do {
            try handler.perform([request])
        } catch {
            return []
        }
        var out: [[String: Any]] = []
        for observation in request.results ?? [] {
            let box = observation.boundingBox                     // Vision's: from the bottom-left, 0–1
            let frame: [Double] = [Double(box.minX), Double(1 - box.maxY), Double(box.width), Double(box.height)]
            for candidate in observation.topCandidates(3) {
                out.append(["t": candidate.string, "c": Double(candidate.confidence), "b": frame])
            }
        }
        return out
    }

    static func main() {
        while let line = readLine(strippingNewline: true) {
            let path = line.trimmingCharacters(in: .whitespaces)
            if path.isEmpty { continue }
            let answer: [String: Any] = ["path": path, "items": autoreleasepool { items(for: path) }]
            if let data = try? JSONSerialization.data(withJSONObject: answer),
               let text = String(data: data, encoding: .utf8) {
                print(text)
            } else {
                print("{\"path\": \"\", \"items\": []}")
            }
            fflush(stdout)
        }
    }
}
