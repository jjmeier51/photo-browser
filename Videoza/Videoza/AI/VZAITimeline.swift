import Foundation

/// **Putting an AI result on the timeline, and taking it off again.** Pure arithmetic on the project — no
/// files, no player — so it is compiled and run on Linux with the rest of the model
/// (`sh Videoza/tests/model/run.sh`).
///
/// Nothing is overwritten: a result is another piece of media in the project, and the clip that shows it
/// remembers exactly what it took the place of (`aiOriginal`), so **Revert** puts the original back as it was —
/// its looks, its crop, its speed — at any later time. Every one of these is a change to the project like any
/// other, made inside one undo step by the caller.
///
/// **The original's sound under an AI picture** (`VZAISound`). An edit changes the picture; the sound that
/// belongs with it is the original's. Rather than lay that sound somewhere it could drift from the picture, the
/// AI clip *carries a link* to it: "my sound is that video's, starting there". The link moves, trims, splits and
/// speeds up with the clip, because it is part of the clip (`VECompositionBuilder` plays it).
nonisolated struct VZAISound: Codable, Equatable, Sendable {
    /// The video whose sound this is.
    var mediaId: String
    /// The moment in that video that goes with the **start of the AI video file** (its time 0).
    var start: VETime
    /// How many seconds of AI video go by for each second of the original (1 when the result is as long as
    /// the stretch it was made from; a model that returns 5 s for a 6 s stretch makes it 5/6).
    var ratio: Double
    /// The AI video's own sound plays as well (a mix), instead of being left out.
    var keepOwn = false

    /// The stretch of the original's sound that goes with `range` of the AI video.
    func range(for range: VERange) -> VERange {
        let r = max(0.01, ratio)
        return VERange(start: start + VETime((Double(range.start) / r).rounded()), duration: max(1, VETime((Double(range.duration) / r).rounded())))
    }
}

nonisolated extension VEClip {
    private func decoded<T: Decodable>(_ key: String, as type: T.Type) -> T? {
        guard case .string(let text)? = extra[key] else { return nil }
        return try? JSONDecoder().decode(type, from: Data(text.utf8))
    }
    private mutating func encode<T: Encodable>(_ value: T?, _ key: String) {
        guard let value, let data = try? JSONEncoder().encode(value), let text = String(data: data, encoding: .utf8) else { extra[key] = nil; return }
        extra[key] = .string(text)
    }

    /// The original sound this clip plays (see `VZAISound`). Kept in `extra`, so older builds and the built-in
    /// editor's documents are untouched by it.
    var aiSound: VZAISound? {
        get { decoded("aiSound", as: VZAISound.self) }
        set { encode(newValue, "aiSound") }
    }
    /// The AI Director job whose result this clip shows.
    var aiJob: String? {
        get { if case .string(let s)? = extra["aiJob"] { return s } else { return nil } }
        set { extra["aiJob"] = newValue.map { .string($0) } }
    }
    /// The clip this one took the place of, whole (what Revert puts back).
    var aiOriginal: VEClip? {
        get { decoded("aiOriginal", as: VEClip.self) }
        set { encode(newValue, "aiOriginal") }
    }
    /// The stretch of the AI video this clip showed when it took `aiOriginal`'s place. A clip that has been
    /// split or trimmed since shows part of that stretch, and Revert puts back the matching part of the original.
    var aiSpan: VERange? {
        get { decoded("aiSpan", as: VERange.self) }
        set { encode(newValue, "aiSpan") }
    }
    var isAI: Bool { aiJob != nil }

    /// Writes down the media this clip depends on besides its own (`VEProject.usedMediaIDs` reads it).
    mutating func noteAIUses() {
        let ids = Set([aiSound?.mediaId, aiOriginal?.mediaId].compactMap { $0 }).sorted()
        extra["aiUses"] = ids.isEmpty ? nil : .array(ids.map { .string($0) })
    }
}

nonisolated enum VZAITimeline {
    /// The shortest piece worth keeping either side of a replacement (under a frame is a flash of the original).
    static let sliver: VETime = 40_000

    enum Refusal: Error, Equatable, Sendable {
        case clipGone, otherVideo, backwards, outside
        var message: String {
            switch self {
            case .clipGone: return "The clip this was made from is no longer on the timeline. It can be inserted instead."
            case .otherVideo: return "That clip now shows a different video. The result can be inserted instead."
            case .backwards: return "A clip playing backwards can't have part of it replaced. Turn it forwards first, or insert the result."
            case .outside: return "The clip has been trimmed and no longer shows the stretch this was made from. The result can be inserted instead."
            }
        }
    }

    /// The stretch of clip `clipID` that shows `[start, start + length)` of video `mediaID` gives way to
    /// `result`. What is left of the clip before and after stays, as clips of their own; if the clip has been
    /// trimmed since the job was started, only the part still showing is replaced, and the result is trimmed to
    /// match. Returns the new clip's id.
    ///
    /// `fit`: the result plays in exactly the time the original stretch took (so nothing after it moves, and
    /// the original's sound stays in step). Without it the result plays at its own speed and its own length.
    @discardableResult
    static func replace(in p: inout VEProject, clipID: String, mediaID: String, start: VETime, length: VETime, with result: VEMediaSource,
                        fit: Bool, audio: VZAIAudioMode, job: String) -> Result<String, Refusal> {
        let i: Int
        switch target(in: p, clipID: clipID, mediaID: mediaID, start: start, length: length) {
        case .success(let found): i = found
        case .failure(let why): return .failure(why)
        }
        let c = p.tracks.main[i]
        let s = max(start, c.sourceRange.start), e = min(start + length, c.sourceRange.end)
        guard length > 0, result.duration > 0, e - s >= 200_000 else { return .failure(.outside) }
        // AI-video seconds per original second, and the part of the result that goes with what is still shown.
        let ratio = Double(result.duration) / Double(length)
        var from = VETime((Double(s - start) * ratio).rounded())
        var span = VETime((Double(e - s) * ratio).rounded())
        from = max(0, min(from, result.duration - 1)); span = max(1, min(span, result.duration - from))

        var before: VEClip?, after: VEClip?
        if s - c.sourceRange.start > sliver {
            var b = c
            b.sourceRange = VERange(start: c.sourceRange.start, duration: s - c.sourceRange.start)
            b.fadeOut = 0
            before = b
        }
        if c.sourceRange.end - e > sliver {
            var a = c
            a.id = VEIDs.new()
            a.sourceRange = VERange(start: e, duration: c.sourceRange.end - e)
            a.fadeIn = 0
            after = a
        }
        // What is being replaced, exactly as it was (its own id goes to the piece before, so a new one here).
        var original = c
        original.id = VEIDs.new()
        original.sourceRange = VERange(start: before == nil ? c.sourceRange.start : s, duration: (after == nil ? c.sourceRange.end : e) - (before == nil ? c.sourceRange.start : s))
        if before != nil { original.fadeIn = 0 }
        if after != nil { original.fadeOut = 0 }

        var made = c
        made.id = before == nil ? c.id : VEIDs.new()
        made.mediaId = result.id
        // (When no piece is kept on a side, the result covers that side's sliver too: it is under a frame.)
        made.sourceRange = VERange(start: from, duration: span)
        made.reversed = false
        made.freezeSourceTime = nil
        made.keyframes = []
        var speed = VESpeed()
        speed.keepPitch = c.speed.keepPitch
        let fitted = c.rate * ratio
        speed.rate = fit && fitted >= 0.1 && fitted <= 10 ? fitted : 1
        made.speed = speed
        made.fadeIn = before == nil ? c.fadeIn : 0
        made.fadeOut = after == nil ? c.fadeOut : 0
        // (Things painted out of the original were marked on the original's frames, by its times.)
        if var fx = made.fx { fx.erase = []; made.fx = fx.isIdentity ? nil : fx }
        // The sound that was playing there: the clip's own video's — or, when the clip is itself an AI clip
        // carrying an original's sound (B-roll laid over an edit), that original's, followed through.
        var under: VZAISound?
        if let carried = c.aiSound {
            let r = max(0.01, carried.ratio)
            under = VZAISound(mediaId: carried.mediaId, start: carried.start + VETime((Double(start) / r).rounded()), ratio: ratio * r)
        } else if (p.source(mediaID)?.hasAudio ?? false) && !c.audioExtracted {
            under = VZAISound(mediaId: mediaID, start: start, ratio: ratio)
        }
        let hasSound = under != nil
        made.audioExtracted = false
        switch audio {
        case .original:
            made.aiSound = under
            // (No original sound to keep: the silence is kept.)
            if !hasSound { made.audioMuted = true }
        case .mix:
            made.aiSound = under.map { var u = $0; u.keepOwn = true; return u }
            made.audioMuted = false
        case .generated:
            made.aiSound = nil
            made.audioMuted = false
        case .mute:
            made.aiSound = nil
            made.audioMuted = true
        }
        made.aiJob = job
        made.aiOriginal = original
        made.aiSpan = made.sourceRange
        made.noteAIUses()

        if p.source(result.id) == nil { p.media.append(result) }
        let pieces = [before, made, after].compactMap { $0 }
        p.tracks.main.replaceSubrange(i...i, with: pieces)
        // (A transition that followed the clip follows its last piece.)
        if let last = pieces.last, last.id != c.id {
            for t in p.transitions.indices where p.transitions[t].afterMainClip == c.id { p.transitions[t].afterMainClip = last.id }
        }
        return .success(made.id)
    }

    /// The clip a replacement is for: the one named, if it still shows part of the stretch; else another clip
    /// of the same video that does (a clip that has been split since — by an earlier piece of the same long
    /// edit, or by hand — has its later part under a new id); of several, the one showing the most of it.
    static func target(in p: VEProject, clipID: String?, mediaID: String?, start: VETime, length: VETime) -> Result<Int, Refusal> {
        func shown(_ c: VEClip) -> VETime { min(start + length, c.sourceRange.end) - max(start, c.sourceRange.start) }
        let named = clipID.flatMap { p.mainIndex(of: $0) }
        if let named {
            let c = p.tracks.main[named]
            if c.mediaId == mediaID, c.kind == .video, !c.reversed, shown(c) >= 200_000 { return .success(named) }
        }
        let others = p.tracks.main.indices.filter { i in
            let c = p.tracks.main[i]
            return c.mediaId == mediaID && c.kind == .video && !c.reversed && !c.isAI && shown(c) >= 200_000
        }
        if let best = others.max(by: { shown(p.tracks.main[$0]) < shown(p.tracks.main[$1]) }) { return .success(best) }
        guard let named else { return .failure(.clipGone) }
        let c = p.tracks.main[named]
        if c.mediaId != mediaID || c.kind != .video { return .failure(.otherVideo) }
        return .failure(c.reversed ? .backwards : .outside)
    }

    /// `result` as a clip of its own at `index` of the main track (what comes after moves along). `trimStart` /
    /// `trimEnd` leave that much of the result's ends out — a frame, where the result begins or ends on a frame
    /// the timeline already shows (a transition, an extension), so that frame isn't seen twice.
    @discardableResult
    static func insert(in p: inout VEProject, result: VEMediaSource, at index: Int, audio: VZAIAudioMode, job: String,
                       trimStart: VETime = 0, trimEnd: VETime = 0) -> String {
        if p.source(result.id) == nil { p.media.append(result) }
        var clip: VEClip
        if result.kind == .image {
            clip = VEClip(mediaId: result.id, kind: .image, sourceRange: VERange(start: 0, duration: p.settings.defaultPhotoDuration))
        } else {
            let whole = max(1, result.duration)
            let from = whole > 4 * (trimStart + trimEnd) ? trimStart : 0
            let to = whole > 4 * (trimStart + trimEnd) ? whole - trimEnd : whole
            clip = VEClip(mediaId: result.id, kind: .video, sourceRange: VERange(start: from, duration: max(1, to - from)))
            clip.audioMuted = audio == .mute
        }
        clip.aiJob = job
        p.tracks.main.insert(clip, at: max(0, min(index, p.tracks.main.count)))
        return clip.id
    }

    /// **B-roll**: from `time` on the timeline, the picture becomes `result` for as long as the result lasts,
    /// while the sound of what was there carries on underneath. (It is a replacement with the original's sound
    /// linked — the one way this editor has of showing one video over another's sound; it has no second
    /// picture track.) The result plays at its own speed.
    @discardableResult
    static func cutaway(in p: inout VEProject, at time: VETime, result: VEMediaSource, job: String) -> Result<String, Refusal> {
        guard let hit = p.mainClip(at: time) else { return .failure(.clipGone) }
        let c = hit.clip
        guard c.kind == .video else { return .failure(.otherVideo) }
        guard !c.reversed else { return .failure(.backwards) }
        let s = c.sourceTime(atOffset: time - hit.start)
        // The stretch of the original that the result, at its own speed, lasts for.
        let length = VETime((Double(result.duration) * c.rate).rounded())
        return replace(in: &p, clipID: c.id, mediaID: c.mediaId, start: s, length: max(1, length), with: result, fit: true, audio: .original, job: job)
    }

    /// `result` in the place of clip `clipID`, whole (new footage in place of a clip, not a change to it). The
    /// clip it replaces is remembered, so Revert brings it back.
    @discardableResult
    static func swap(in p: inout VEProject, clipID: String, result: VEMediaSource, audio: VZAIAudioMode, job: String) -> Result<String, Refusal> {
        guard let i = p.mainIndex(of: clipID) else { return .failure(.clipGone) }
        let old = p.tracks.main[i]
        if p.source(result.id) == nil { p.media.append(result) }
        var clip: VEClip
        if result.kind == .image {
            clip = VEClip(id: old.id, mediaId: result.id, kind: .image, sourceRange: VERange(start: 0, duration: old.timelineDuration))
        } else {
            clip = VEClip(id: old.id, mediaId: result.id, kind: .video, sourceRange: VERange(start: 0, duration: max(1, result.duration)))
            clip.audioMuted = audio == .mute
        }
        clip.aiJob = job
        var kept = old
        kept.id = VEIDs.new()
        clip.aiOriginal = kept
        clip.aiSpan = clip.sourceRange
        clip.noteAIUses()
        p.tracks.main[i] = clip
        return .success(clip.id)
    }

    /// The clip `clipID` goes back to what it took the place of. False when it isn't an AI clip that replaced
    /// something (an inserted one is simply deleted).
    @discardableResult
    static func revert(in p: inout VEProject, clipID: String) -> Bool {
        guard let i = p.mainIndex(of: clipID), let original = p.tracks.main[i].aiOriginal, p.source(original.mediaId) != nil else { return false }
        let now = p.tracks.main[i]
        var back = original
        back.id = clipID                                  // (so a transition or a selection that names it still does)
        // A clip that has been split or trimmed since shows part of the result: the matching part of the
        // original comes back (or each half would bring back the whole of it).
        if let span = now.aiSpan, span.duration > 0, original.kind == .video, now.sourceRange != span {
            let a = max(0, min(1, Double(now.sourceRange.start - span.start) / Double(span.duration)))
            let b = max(a, min(1, Double(now.sourceRange.end - span.start) / Double(span.duration)))
            let from = original.sourceRange.start + VETime((a * Double(original.sourceRange.duration)).rounded())
            let to = original.sourceRange.start + VETime((b * Double(original.sourceRange.duration)).rounded())
            back.sourceRange = VERange(start: from, duration: max(1, to - from))
            if a > 0.0001 { back.fadeIn = 0 }
            if b < 0.9999 { back.fadeOut = 0 }
        }
        p.tracks.main[i] = back
        return true
    }

    /// Where clip `clipID` could be replaced for a job about `[start, start + length)` of `mediaID`: nil when it
    /// can, else why not.
    static func refusal(in p: VEProject, clipID: String?, mediaID: String?, start: VETime?, length: VETime?) -> Refusal? {
        guard let mediaID, let start, let length else { return clipID.flatMap { p.mainClip($0) } == nil ? .clipGone : .outside }
        if case .failure(let why) = target(in: p, clipID: clipID, mediaID: mediaID, start: start, length: length) { return why }
        return nil
    }
}
