import Foundation

/// What Photo Browser for Mac's SimpCity downloader could do and the iPhone's couldn't, as rules with no
/// screen and no browser in them (the Mac's are in `mac/simpcity.py` — **keep the two in step**):
///
/// - **What to download** (`Kinds`): everything, photos only, or videos only — what's left out is noted in
///   the record for a later run, exactly as the Mac notes it.
/// - **A smallest file size** (`megabyte`, `megabytes`): Finder's megabytes, as on the Mac.
/// - **Tags by the posts' words** (`tagWords`, `nearTexts`, `tagsIn`): a download gets a tag when its post
///   says the word — in a post with several links, near that link.
/// - **Videos already in the person's folder** (`FolderVideos`): one already there — in any subfolder — isn't
///   saved again: told by its exact size as a download starts, by size and length once it's in.
/// - **Each site at its own pace** (`SitePacer`): how many downloads a site gets at once and how far apart
///   they start; half as many, after a pause, when it says it's busy.
///
/// Foundation only, on purpose: this file is compiled and run on Linux against the Mac's Python — the same
/// posts through both must give the same words, and the same sizes and lengths the same answers.
nonisolated extension SimpCity {
    /// How much text either side of a link counts as "beside" it, when a post has several (`NEAR_CHARS`).
    static let nearChars = 300
    /// A megabyte as Finder counts it — what the smallest-size box is read in (`simpcity.MB`).
    static let megabyte: Int64 = 1_000_000

    static func megabytes(_ n: Int64) -> String {
        let mb = Double(n) / Double(megabyte)
        return n < 10 * megabyte ? String(format: "%.1f MB", mb) : String(format: "%.0f MB", mb)
    }

    /// What a run takes (the Mac's `KINDS`).
    nonisolated enum Kinds: String, CaseIterable, Identifiable, Sendable {
        case all, photos, videos
        var id: String { rawValue }
        var title: String {
            switch self {
            case .all: return "Photos and videos"
            case .photos: return "Photos only"
            case .videos: return "Videos only"
            }
        }
        var wantsVideos: Bool { self != .photos }
        var wantsPhotos: Bool { self != .videos }
    }

    // MARK: - Tags from the posts' words

    /// Lower case, accents and punctuation gone, padded with spaces: " red dress " — what a tag is looked
    /// for in (`simpcity._words`).
    static func words(_ s: String) -> String {
        var out = String.UnicodeScalarView()
        var gap = false
        // (Python's casefold: lower case, and ß as "ss".)
        for scalar in s.lowercased().replacingOccurrences(of: "ß", with: "ss").decomposedStringWithCompatibilityMapping.unicodeScalars {
            if scalar.properties.canonicalCombiningClass.rawValue != 0 { continue }       // an accent: dropped
            if scalar.properties.isAlphabetic || scalar.properties.numericType != nil
                || scalar.properties.generalCategory == .decimalNumber {
                if gap, !out.isEmpty { out.append(" ") }
                gap = false
                out.append(scalar)
            } else {
                gap = true
            }
        }
        return " " + String(out) + " "
    }

    /// The tags a person typed: separated by commas, semicolons or new lines; each one also the word (or
    /// words) looked for. Duplicates (by case and accent) dropped.
    static func tagWords(_ text: String) -> [String] {
        var out: [String] = [], seen = Set<String>()
        for piece in text.split(whereSeparator: { $0 == "," || $0 == ";" || $0.isNewline }) {
            let tag = piece.split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
            let key = words(tag)
            if tag.isEmpty || key.trimmingCharacters(in: .whitespaces).isEmpty || seen.contains(key) { continue }
            seen.insert(key)
            out.append(tag)
        }
        return out
    }

    /// The tags whose words appear in any of `texts` — whole words, in order, case- and accent-blind.
    static func tagsIn(_ texts: [String], tags: [String]) -> [String] {
        guard !tags.isEmpty, !texts.isEmpty else { return [] }
        let hay = texts.map(words)
        return tags.filter { tag in
            let needle = words(tag)
            return hay.contains { $0.contains(needle) }
        }
    }

    static func joined(_ a: [String], _ b: [String]) -> [String] {
        a + b.filter { !a.contains($0) }
    }

    private static let addressInLabel = try? NSRegularExpression(
        pattern: #"\S*https?://\S+|\S+\.(?:com|net|org|cr|io|su|cc|to|li|is|me)/\S*"#)

    private static func tail(_ s: String, _ n: Int) -> String {
        String(String.UnicodeScalarView(s.unicodeScalars.suffix(n)))
    }

    private static func head(_ s: String, _ n: Int) -> String {
        String(String.UnicodeScalarView(s.unicodeScalars.prefix(n)))
    }

    /// url → the words posted beside it, from a post's `parts` (its text and links in order: strings, and
    /// `{"u": address, "l": the link's own words}`). One group of links (nothing written between them) takes
    /// the whole post. With several groups, a group takes the text just before it — what a label like
    /// "Beach:" is — or, for a first group with nothing before it, the text after it; the last group also
    /// takes the text after it (a caption under it). Each within `nearChars`; a link's own words always
    /// count. (`simpcity.near_texts`.)
    static func nearTexts(_ parts: [Any]?) -> [String: [String]] {
        enum Piece { case text(String), links([[String: Any]]) }
        var seq: [Piece] = []
        for x in parts ?? [] {
            if let s = x as? String {
                let t = s.trimmingCharacters(in: .whitespacesAndNewlines)
                guard !t.isEmpty else { continue }
                if case .text(let before)? = seq.last { seq[seq.count - 1] = .text(before + " " + t) } else { seq.append(.text(t)) }
            } else if let d = x as? [String: Any], let u = d["u"] as? String, !u.isEmpty {
                if case .links(var group)? = seq.last { group.append(d); seq[seq.count - 1] = .links(group) } else { seq.append(.links([d])) }
            }
        }
        func text(at i: Int) -> String {
            guard seq.indices.contains(i), case .text(let t) = seq[i] else { return "" }
            return t
        }
        let groups = seq.indices.filter { if case .links = seq[$0] { return true } else { return false } }
        let whole = seq.compactMap { piece -> String? in if case .text(let t) = piece { return t } else { return nil } }
            .joined(separator: " ")
        var out: [String: [String]] = [:]
        for (n, i) in groups.enumerated() {
            var context: String
            if groups.count == 1 {
                context = whole
            } else {
                let before = text(at: i - 1), after = text(at: i + 1)
                context = before.isEmpty ? head(after, nearChars) : tail(before, nearChars)
                if !before.isEmpty, n == groups.count - 1 { context += " " + head(after, nearChars) }
            }
            guard case .links(let links) = seq[i] else { continue }
            for link in links {
                guard let u = link["u"] as? String else { continue }
                var label = (link["l"] as? String) ?? ""
                if let re = addressInLabel {
                    label = re.stringByReplacingMatches(in: label, range: NSRange(label.startIndex..., in: label), withTemplate: " ")
                }
                let said = (context + " " + label).trimmingCharacters(in: .whitespacesAndNewlines)
                guard !said.isEmpty else { continue }
                if out[u]?.contains(said) != true { out[u, default: []].append(said) }
            }
        }
        return out
    }

    // MARK: - Videos already in the person's folder

    /// The videos already in a person's folder — every subfolder too (Instagram, TikTok, …), hidden folders
    /// left out — that the SimpCity record doesn't know (its own downloads are `Dedup`'s): what a video
    /// download is checked against, so one already here isn't saved twice.
    ///
    /// As a download starts, by its exact size (from 1 MB — the same rule as `Dedup`); once it's in, by
    /// **size and length**: a size within `nearSize` and a length within `nearLength` s (a host that re-saved
    /// or remuxed the file changes a few bytes, never the length) — and, when both can be read, the same
    /// picture size. Lengths are read only for the videos whose size is near, never for the whole folder.
    /// Thread-safe. (`simpcity.FolderVideos`.)
    nonisolated final class FolderVideos: @unchecked Sendable {
        static let nearSize = 0.01
        static let nearLength = 0.1
        /// A video's length in seconds and its picture's (short, long) sides — nil for what can't be told.
        typealias Shape = (length: Double?, sides: [Int]?)

        let root: URL
        private let lock = NSLock()
        private var files: [(size: Int64, path: String)]
        private var shapes: [String: Shape] = [:]
        private let shape: @Sendable (URL) async -> Shape

        init(root: URL, files: [(size: Int64, path: String)], shape: @escaping @Sendable (URL) async -> Shape) {
            self.root = root
            self.files = files.sorted { ($0.size, $0.path) < ($1.size, $1.path) }
            self.shape = shape
        }

        var count: Int { lock.lock(); defer { lock.unlock() }; return files.count }

        /// Every video under `root` but the paths in `known` (the record's own files) — sizes only.
        static func scan(root: URL, known: Set<String>, stop: () -> Bool = { false }) -> [(size: Int64, path: String)] {
            var out: [(size: Int64, path: String)] = []
            let fm = FileManager.default
            var stack = [root]
            let keys: [URLResourceKey] = [.isDirectoryKey, .fileSizeKey]
            while let folder = stack.popLast() {
                if stop() { break }
                guard let items = try? fm.contentsOfDirectory(at: folder, includingPropertiesForKeys: keys, options: []) else { continue }
                for url in items {
                    let name = url.lastPathComponent
                    if name.hasPrefix(".") { continue }
                    let values = try? url.resourceValues(forKeys: Set(keys))
                    if values?.isDirectory == true { stack.append(url); continue }
                    guard SimpCity.videoExts.contains(url.pathExtension.lowercased()), !known.contains(url.path),
                          let size = values?.fileSize else { continue }
                    out.append((Int64(size), url.path))
                }
            }
            return out
        }

        func rel(_ path: String) -> String {
            let base = root.path.hasSuffix("/") ? root.path : root.path + "/"
            return path.hasPrefix(base) ? String(path.dropFirst(base.count)) : path
        }

        /// The first index whose size is ≥ `size` (the files are kept sorted).
        private func lowerBound(_ size: Int64) -> Int {
            var lo = 0, hi = files.count
            while lo < hi {
                let mid = (lo + hi) / 2
                if files[mid].size < size { lo = mid + 1 } else { hi = mid }
            }
            return lo
        }

        /// A video here of exactly `size` bytes (from 1 MB up), as a path from the person folder.
        func exact(_ size: Int64?) -> String? {
            guard let size, size >= Dedup.minSize else { return nil }
            lock.lock(); defer { lock.unlock() }
            let i = lowerBound(size)
            return i < files.count && files[i].size == size ? rel(files[i].path) : nil
        }

        private func cached(_ path: String) -> Shape? {
            lock.lock(); defer { lock.unlock() }
            return shapes[path]
        }

        private func remember(_ got: Shape, for path: String) {
            lock.lock(); defer { lock.unlock() }
            shapes[path] = got
        }

        private func shapeOf(_ path: String) async -> Shape {
            if let have = cached(path) { return have }
            let got = await shape(URL(fileURLWithPath: path))
            remember(got, for: path)
            return got
        }

        /// The videos here within `nearSize` of `size` bytes, other than `me` itself.
        private func near(_ size: Int64, not me: String) -> [String] {
            let lo = Double(size) * (1 - Self.nearSize), hi = Double(size) * (1 + Self.nearSize)
            lock.lock(); defer { lock.unlock() }
            var out: [String] = []
            var i = lowerBound(Int64(lo))
            while i < files.count, Double(files[i].size) <= hi {
                if files[i].path != me { out.append(files[i].path) }      // (no file is looked at while the lock is held)
                i += 1
            }
            return out
        }

        /// The video here that a download (`file`, `size` bytes) is — (path from the person folder, how it was
        /// told) — or nil.
        func same(_ file: URL, size: Int64) async -> (rel: String, how: String)? {
            if let rel = exact(size) { return (rel, "the same size") }
            let candidates = near(size, not: file.path)
            guard !candidates.isEmpty else { return nil }
            let mine = await shape(file)
            guard let length = mine.length else { return nil }      // a length can't be told: never taken for the same
            for path in candidates {
                let other = await shapeOf(path)
                guard let otherLength = other.length, abs(otherLength - length) <= Self.nearLength else { continue }
                if let a = mine.sides, let b = other.sides, a != b { continue }
                return (rel(path), String(format: "the same length, %.1f s, and nearly the same size", length))
            }
            return nil
        }

        /// A video just saved joins (so two downloads of one run are compared too).
        func add(_ file: URL) {
            guard let size = (try? file.resourceValues(forKeys: [.fileSizeKey]))?.fileSize else { return }
            lock.lock(); defer { lock.unlock() }
            files.insert((Int64(size), file.path), at: lowerBound(Int64(size)))
        }
    }

    // MARK: - Each site at its own pace

    /// Per site (an `Item.kind`): downloads at once to start with, the most it may grow to, seconds between
    /// two starts. The file hosts that limit hardest start low. (The Mac's `SITE_POLICY`, sized for a phone's
    /// four lanes.)
    static let sitePolicy: [String: (start: Int, most: Int, gap: Double)] = [
        "goonbox": (4, 4, 0.12), "pixhost": (3, 4, 0.25), "turbo": (2, 4, 0.4),
        "pixeldrain": (2, 3, 1.0), "gofile": (1, 2, 2.0), "bunkr": (2, 4, 0.75), "cyberdrop": (2, 4, 0.75),
        "filester": (2, 3, 1.0), "fileditch": (2, 3, 1.0),
    ]
    static let siteDefault: (start: Int, most: Int, gap: Double) = (2, 4, 0.5)
    /// Seconds a site is left alone after it says it's busy (doubling each time, up to the second).
    static let coolFirst = 10.0, coolMost = 120.0

    /// A plain download refused because the server is busy or limiting (`simpcity.is_busy`).
    static func isBusy(_ why: String) -> Bool {
        ["HTTP 503", "HTTP 429", "HTTP 502", "HTTP 504"].contains { why.hasPrefix($0) }
    }

    /// How many downloads each site has under way and when the next may start. A site that answers "busy"
    /// (429 / 502 / 503 / 504) gets half as many at once after a pause; one that keeps delivering gets one
    /// more, up to its most. Thread-safe; the clock is handed in (`ProcessInfo.systemUptime`).
    nonisolated final class SitePacer: @unchecked Sendable {
        private struct Site {
            var limit: Int
            let most: Int
            let gap: Double
            var active = 0
            var lastStart = -Double.infinity
            var coolUntil = -Double.infinity
            var cool = SimpCity.coolFirst
            var streak = 0
            var fails = 0
        }
        private let lock = NSLock()
        private var sites: [String: Site] = [:]

        private func site(_ name: String) -> Site {
            sites[name] ?? {
                let p = SimpCity.sitePolicy[name] ?? SimpCity.siteDefault
                return Site(limit: p.start, most: p.most, gap: p.gap)
            }()
        }

        /// Seconds until `name` may start another download: 0 = now. (Infinity never: a full site answers
        /// with a short wait, and is asked again.)
        func wait(_ name: String, now: Double) -> Double {
            lock.lock(); defer { lock.unlock() }
            let s = site(name)
            if now < s.coolUntil { return s.coolUntil - now }
            if s.active >= s.limit { return 0.25 }
            return max(0, s.lastStart + s.gap - now)
        }

        func limit(_ name: String) -> Int { lock.lock(); defer { lock.unlock() }; return site(name).limit }

        func started(_ name: String, now: Double) {
            lock.lock(); defer { lock.unlock() }
            var s = site(name)
            s.active += 1
            s.lastStart = now
            sites[name] = s
        }

        /// A download ended. Returns a line for the log when the site's pace changed.
        @discardableResult
        func finished(_ name: String, ok: Bool, busy: Bool, now: Double) -> String? {
            lock.lock(); defer { lock.unlock() }
            var s = site(name)
            defer { sites[name] = s }
            s.active = max(0, s.active - 1)
            if busy {
                guard now >= s.coolUntil else { return nil }          // the same burst: one halving
                s.limit = max(1, s.limit / 2)
                s.coolUntil = now + s.cool
                let paused = Int(s.cool)
                s.cool = min(SimpCity.coolMost, s.cool * 2)
                s.streak = 0
                return "\(name) asked to slow down — \(s.limit) at a time from now, after a \(paused) s pause."
            }
            if !ok {
                s.fails += 1
                s.streak = 0
                if s.fails >= 3, s.limit > 1 {
                    s.limit -= 1
                    s.fails = 0
                    return "\(name): several failures in a row — \(s.limit) at a time."
                }
                return nil
            }
            s.fails = 0
            s.cool = max(SimpCity.coolFirst, s.cool * 0.75)
            s.streak += 1
            if s.streak >= 3 * s.limit, s.limit < s.most {
                s.limit += 1
                s.streak = 0
                return "\(name): going well — \(s.limit) at a time."
            }
            return nil
        }
    }
}
