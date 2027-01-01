import Foundation

/// **AI Director — the part with no iPhone in it.** What Astria's models are and can take (`VZAICatalog`), what
/// one generation asks for (`VZAIRequest`) and how that becomes the form Astria reads, what is remembered about
/// it from the first tap to the finished video (`VZAIJob`, `VZAIStore`), how an instruction is prepared
/// (`VZAIPrompt`), how a long stretch is divided (`VZAIPlan`), and how Astria's answers and refusals are read
/// (`VZAIReply`). Foundation only, so it is compiled and run on Linux against made-up answers
/// (`sh Videoza/tests/ai/run.sh`) — nothing here can be tried against Astria without spending money.
///
/// **Where every name comes from.** Nothing in this file is guessed: each field, path and rule was read on
/// Jan 1, 2027 from Astria's own command-line tool (github.com/astriaai/cli), its written documentation and its
/// live catalog (`GET /cli/models`), and `docs/videoza-ai-director.md` says which source says what — and what
/// none of them says (a model's allowed lengths, its price before it is run, whether a generation can be
/// stopped). Where Astria says nothing, this code asks for nothing and promises nothing.
nonisolated enum VZAI {
    static let base = "https://api.astria.ai"
    /// Astria's front door turns away requests that don't say what they are (Photo Browser's experience).
    static let userAgent = "Videoza/1.0 (iOS; Astria client)"
    /// The families shown first, in this order, when the catalog has them.
    static let featured = ["seedance26", "seedance25_edit", "seedance25_draft", "kling40_edit", "wan30_edit", "wan30_prime_edit"]
    /// The family a first generation starts on (the owner's choice); the image model for frames.
    static let firstFamily = "seedance26"
    static let frameModel = "seedream5.5"
    /// Astria's own limit for a file sent to it directly (its command-line tool refuses more).
    static let largestUpload: Int64 = 100 * 1024 * 1024
}

// MARK: - The catalog

/// One family of video model, as Astria's catalog describes it. Every control on the screen is decided by
/// these: nothing about a model is written into the app's code.
nonisolated struct VZAIFamily: Codable, Equatable, Sendable, Identifiable {
    var id: String
    var title: String
    var blurb = ""
    var resolutions: [String] = []
    var defaultResolution: String?
    /// nil: the model takes no shape of its own (it follows its source).
    var aspectRatios: [String]?
    var needsInputVideo = false
    var supportsInputVideo = false
    var supportsLastFrame = false
    var supportsImageReferences = false
    var supportsAudioReference = false
    var maxReferenceVideos = 0
    var maxReferenceAudios = 0
    var referenceVideosMaxTotal: Double?
    var inputVideoMin: Double?
    var inputVideoMax: Double?
    var generatesAudio = false
    var exclusiveMediaModes = false
    var motionControl = false

    /// A model made for changing footage that exists (it must be given one video).
    var isEdit: Bool { needsInputVideo && !motionControl }

    /// What it can and can't take, in a sentence or two, for the model picker.
    var capabilities: String {
        var parts: [String] = []
        if isEdit {
            var s = "Changes a clip you give it"
            if let lo = inputVideoMin, let hi = inputVideoMax { s += " (\(Int(lo))–\(Int(hi)) s)" }
            else if let hi = inputVideoMax { s += " (up to \(Int(hi)) s)" }
            parts.append(s)
        } else if motionControl {
            parts.append("Driven by a video you give it")
        } else {
            var s = "Makes new footage from words"
            if supportsInputVideo, maxReferenceVideos > 0 {
                s += ", with up to \(maxReferenceVideos) reference video\(maxReferenceVideos == 1 ? "" : "s")"
                if let total = referenceVideosMaxTotal { s += " (\(Int(total)) s in all)" }
            }
            parts.append(s)
        }
        if supportsLastFrame { parts.append("first and last frame") }
        if supportsImageReferences { parts.append("reference pictures") }
        if supportsAudioReference, maxReferenceAudios > 0 { parts.append("reference sound") }
        if !resolutions.isEmpty { parts.append(resolutions.joined(separator: " / ")) }
        if generatesAudio { parts.append("can make its own sound") }
        return parts.joined(separator: " · ")
    }
}

/// An image model (for editing a frame): Astria posts an image prompt to the model's own "tune".
nonisolated struct VZAIImageModel: Codable, Equatable, Sendable, Identifiable {
    var id: String
    var title: String
    var tuneID: Int
    var resolutions: [String] = []
    var defaultResolution: String?
}

nonisolated struct VZAICatalog: Codable, Equatable, Sendable {
    var fetchedAt: Date
    /// How long Astria says its list may be kept (seconds).
    var ttl: Double = 86_400
    /// The image model a video prompt is posted under (Astria's default; read from the list, never fixed here).
    var defaultTuneID: Int?
    var families: [VZAIFamily] = []
    var imageModels: [VZAIImageModel] = []
    /// False for the list built into the app (used until the first one has been fetched).
    var live = true

    func family(_ id: String) -> VZAIFamily? { families.first { $0.id == id } }
    func imageModel(_ id: String) -> VZAIImageModel? { imageModels.first { $0.id == id } }
    var isStale: Bool { !live || Date().timeIntervalSince(fetchedAt) > ttl }

    /// Featured first, in the owner's order; then every other family by name. A new family on Astria shows up
    /// here without a change to the app.
    var ordered: [VZAIFamily] {
        let first = VZAI.featured.compactMap { family($0) }
        let rest = families.filter { !VZAI.featured.contains($0.id) }.sorted { $0.title.localizedCaseInsensitiveCompare($1.title) == .orderedAscending }
        return first + rest
    }

    /// Astria's list (`GET /cli/models`) read leniently: a key that is missing or of another type is left at
    /// its default, and a list with no video families at all is not a list.
    static func parse(_ data: Data, at now: Date = Date()) -> VZAICatalog? {
        guard let root = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              let families = root["video_model_families"] as? [String: Any], !families.isEmpty else { return nil }
        var out = VZAICatalog(fetchedAt: now)
        if let ttl = number(root["cache_ttl"]), ttl >= 60 { out.ttl = ttl }
        out.defaultTuneID = number(root["default_tune_id"]).map { Int($0) }
        for (id, raw) in families {
            guard let f = raw as? [String: Any] else { continue }
            var family = VZAIFamily(id: id, title: (f["title"] as? String) ?? id)
            family.blurb = (f["description"] as? String) ?? ""
            family.resolutions = (f["resolutions"] as? [String]) ?? []
            family.defaultResolution = f["default_resolution"] as? String
            family.aspectRatios = f["aspect_ratios"] as? [String]
            family.needsInputVideo = flag(f["needs_input_video"])
            family.supportsInputVideo = flag(f["supports_input_video"])
            family.supportsLastFrame = flag(f["supports_last_frame"])
            family.supportsImageReferences = flag(f["supports_image_references"])
            family.supportsAudioReference = flag(f["supports_audio_reference"])
            family.maxReferenceVideos = Int(number(f["max_reference_videos"]) ?? 0)
            family.maxReferenceAudios = Int(number(f["max_reference_audios"]) ?? 0)
            family.referenceVideosMaxTotal = number(f["reference_videos_max_total_duration"])
            family.inputVideoMin = number(f["input_video_min_duration"])
            family.inputVideoMax = number(f["input_video_max_duration"])
            family.generatesAudio = flag(f["generates_audio"])
            family.exclusiveMediaModes = flag(f["exclusive_media_modes"])
            family.motionControl = flag(f["motion_control"])
            out.families.append(family)
        }
        out.families.sort { $0.id < $1.id }
        for (id, raw) in (root["models"] as? [String: Any]) ?? [:] {
            guard let m = raw as? [String: Any], let tune = number(m["tune_id"]) else { continue }
            out.imageModels.append(VZAIImageModel(id: id, title: (m["title"] as? String) ?? id, tuneID: Int(tune),
                                                  resolutions: (m["resolutions"] as? [String]) ?? [],
                                                  defaultResolution: m["default_resolution"] as? String))
        }
        out.imageModels.sort { $0.id < $1.id }
        return out
    }

    static func number(_ any: Any?) -> Double? {
        if let n = any as? NSNumber { return n.doubleValue }
        if let s = any as? String { return Double(s) }
        return nil
    }
    static func flag(_ any: Any?) -> Bool {
        if let b = any as? Bool { return b }
        if let n = any as? NSNumber { return n.boolValue }
        return false
    }

    /// The six families and the frame model as Astria listed them on Jan 1, 2027 — what the screen shows
    /// before the live list has ever been fetched (no signal the first time). It carries no default tune: a
    /// video prompt is then posted without one, as Astria's own tool does.
    static let builtIn: VZAICatalog = {
        func family(_ id: String, _ title: String, edit: Bool, res: [String], def: String?, aspects: [String]?, min: Double? = nil,
                    max: Double? = nil) -> VZAIFamily {
            var f = VZAIFamily(id: id, title: title)
            f.resolutions = res; f.defaultResolution = def; f.aspectRatios = aspects
            f.needsInputVideo = edit; f.supportsInputVideo = true; f.supportsLastFrame = !edit
            f.supportsImageReferences = true; f.supportsAudioReference = true
            f.maxReferenceVideos = edit ? 1 : 10; f.maxReferenceAudios = edit ? 1 : 10
            f.referenceVideosMaxTotal = edit ? nil : 30
            f.inputVideoMin = min; f.inputVideoMax = max
            f.generatesAudio = true; f.exclusiveMediaModes = !edit
            return f
        }
        let wide = ["", "21:9", "16:9", "4:3", "1:1", "3:4", "9:16"]
        var c = VZAICatalog(fetchedAt: Date(timeIntervalSince1970: 1_798_761_600))
        c.live = false
        c.families = [
            family("seedance26", "Seedance 2.6", edit: false, res: ["720p", "1080p", "4k"], def: "720p", aspects: wide),
            family("seedance25_edit", "Seedance 2.5 Edit", edit: true, res: ["480p", "720p", "1080p"], def: "720p", aspects: nil, min: 4, max: 30),
            family("seedance25_draft", "Seedance 2.5 Draft 480p", edit: false, res: [], def: nil, aspects: wide),
            family("kling40_edit", "Kling 4.0 Edit", edit: true, res: ["720p", "1080p", "4k"], def: "720p",
                   aspects: ["", "16:9", "9:16", "1:1", "21:9"], min: 3, max: 30),
            family("wan30_edit", "WAN 3.0 Edit", edit: true, res: ["480p", "720p", "1080p"], def: "720p", aspects: nil, max: 15),
            family("wan30_prime_edit", "WAN 3.0 Prime Edit", edit: true, res: ["480p", "720p", "1080p"], def: "720p", aspects: nil, max: 15),
        ].sorted { $0.id < $1.id }
        c.imageModels = [VZAIImageModel(id: "seedream5.5", title: "Seedream 5.5", tuneID: 6_000_082,
                                        resolutions: ["1K", "1.5K", "2K", "3K"], defaultResolution: "2K")]
        return c
    }()
}

// MARK: - One request

/// What the person is doing. (Each is a way of filling in the same request; none is a different kind of call.)
nonisolated enum VZAIAction: String, Codable, Sendable, CaseIterable, Identifiable {
    case edit, generate, animate, extend, transition, broll, frame
    var id: String { rawValue }
    var title: String {
        switch self {
        case .edit: return "Edit clip"
        case .generate: return "New footage"
        case .animate: return "Animate pictures"
        case .extend: return "Extend"
        case .transition: return "Transition"
        case .broll: return "B-roll"
        case .frame: return "Edit a frame"
        }
    }
    var symbol: String {
        switch self {
        case .edit: return "wand.and.stars"
        case .generate: return "sparkles.tv"
        case .animate: return "photo.on.rectangle.angled"
        case .extend: return "arrow.left.and.right"
        case .transition: return "rectangle.2.swap"
        case .broll: return "rectangle.on.rectangle"
        case .frame: return "photo"
        }
    }
}

/// A file that goes with a request: on the phone first (`file`, a name inside the job's own folder), then at
/// Astria (`signedID`, what Astria gave back for it — that, not the file, is what the request names).
nonisolated struct VZAIAsset: Codable, Equatable, Sendable {
    var file: String
    var mime: String
    var seconds: Double?
    var bytes: Int64 = 0
    /// The id Astria promised for the file when it said where to send it; it becomes `signedID` once the file
    /// has arrived there. (Kept so that an upload which finishes while the app is closed is still known.)
    var pendingID: String?
    var signedID: String?
    var isUploaded: Bool { signedID?.isEmpty == false }
}

nonisolated struct VZAIRequest: Codable, Equatable, Sendable {
    var action: VZAIAction = .edit
    var family: String = VZAI.firstFamily
    /// nil: the family's own default (or it takes none).
    var resolution: String?
    /// Whole seconds; nil: left to the model (an edit then follows its source, as Astria's own tool leaves it).
    var duration: Int?
    /// nil or "": left to the model and the media.
    var aspect: String?
    /// The words as the person typed them, and every follow-up after (the first is the original instruction).
    var instructions: [String] = []
    /// The words that are sent (`video_prompt`): the prepared ones, or the person's own.
    var prompt = ""
    var generateAudio = false
    /// Astria's own switch: "ask supported models to expand the supplied prompt before generation".
    var expand = false
    /// A number of this request's own: Astria tells two otherwise identical prompts apart by it, and it is how a
    /// request whose answer was lost is found again.
    var seed = 0
    var videos: [VZAIAsset] = []
    var images: [VZAIAsset] = []
    var audios: [VZAIAsset] = []
    var firstFrame: VZAIAsset?
    var lastFrame: VZAIAsset?
    /// `.frame` only: the image model's id in the catalog and the picture's size word.
    var imageModel: String?
    var imageResolution: String?

    /// Every file of the request by a name of its place: "video0", "image1", "audio0", "first", "last".
    var slots: [String] {
        videos.indices.map { "video\($0)" } + images.indices.map { "image\($0)" } + audios.indices.map { "audio\($0)" }
            + (firstFrame == nil ? [] : ["first"]) + (lastFrame == nil ? [] : ["last"])
    }

    private static func index(_ slot: String, _ prefix: String) -> Int? {
        slot.hasPrefix(prefix) ? Int(slot.dropFirst(prefix.count)) : nil
    }

    func asset(_ slot: String) -> VZAIAsset? {
        if slot == "first" { return firstFrame }
        if slot == "last" { return lastFrame }
        if let i = Self.index(slot, "video"), videos.indices.contains(i) { return videos[i] }
        if let i = Self.index(slot, "image"), images.indices.contains(i) { return images[i] }
        if let i = Self.index(slot, "audio"), audios.indices.contains(i) { return audios[i] }
        return nil
    }

    mutating func change(_ slot: String, _ edit: (inout VZAIAsset) -> Void) {
        if slot == "first", var a = firstFrame { edit(&a); firstFrame = a }
        else if slot == "last", var a = lastFrame { edit(&a); lastFrame = a }
        else if let i = Self.index(slot, "video"), videos.indices.contains(i) { edit(&videos[i]) }
        else if let i = Self.index(slot, "image"), images.indices.contains(i) { edit(&images[i]) }
        else if let i = Self.index(slot, "audio"), audios.indices.contains(i) { edit(&audios[i]) }
    }

    var usesFrames: Bool { firstFrame != nil || lastFrame != nil }
    var usesReferences: Bool { !videos.isEmpty || !images.isEmpty || !audios.isEmpty }
    var allAssets: [VZAIAsset] { videos + images + audios + [firstFrame, lastFrame].compactMap { $0 } }
    var isFullyUploaded: Bool { allAssets.allSatisfy(\.isUploaded) }

    /// What is wrong with this request for `family`, in words for the person — empty when it can be sent. Every
    /// rule is one the catalog states (or Astria's documentation, for the two-modes rule).
    func problems(for family: VZAIFamily) -> [String] {
        var out: [String] = []
        if prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { out.append("Say what you want, in words.") }
        if family.needsInputVideo, videos.isEmpty { out.append("\(family.title) changes a clip: it needs one to work on.") }
        if !family.supportsInputVideo, !videos.isEmpty { out.append("\(family.title) can't be given a video.") }
        if videos.count > max(0, family.maxReferenceVideos), family.supportsInputVideo {
            out.append("\(family.title) takes \(family.maxReferenceVideos) video\(family.maxReferenceVideos == 1 ? "" : "s") at most.")
        }
        if audios.count > family.maxReferenceAudios || (!audios.isEmpty && !family.supportsAudioReference) {
            out.append(family.supportsAudioReference ? "\(family.title) takes \(family.maxReferenceAudios) sound\(family.maxReferenceAudios == 1 ? "" : "s") at most."
                       : "\(family.title) can't be given a sound.")
        }
        if !images.isEmpty, !family.supportsImageReferences { out.append("\(family.title) can't be given reference pictures.") }
        if lastFrame != nil, !family.supportsLastFrame { out.append("\(family.title) can't be given a last frame.") }
        if family.exclusiveMediaModes, usesFrames, usesReferences {
            out.append("\(family.title) takes either a first / last frame or references — not both in one go.")
        }
        for v in videos {
            guard let s = v.seconds else { continue }
            if let lo = family.inputVideoMin, s < lo - 0.05 { out.append("The clip is \(Self.short(s)); \(family.title) needs at least \(Int(lo)) s.") }
            if let hi = family.inputVideoMax, s > hi + 0.05 { out.append("The clip is \(Self.short(s)); \(family.title) takes \(Int(hi)) s at most.") }
        }
        if let total = family.referenceVideosMaxTotal {
            let sum = videos.compactMap(\.seconds).reduce(0, +)
            if sum > total + 0.05 { out.append("The videos come to \(Self.short(sum)); \(family.title) takes \(Int(total)) s in all.") }
        }
        if let r = resolution, !r.isEmpty, !family.resolutions.isEmpty, !family.resolutions.contains(r) {
            out.append("\(family.title) doesn't make \(r).")
        }
        if let a = aspect, !a.isEmpty, let allowed = family.aspectRatios, !allowed.contains(a) { out.append("\(family.title) doesn't make \(a).") }
        for a in allAssets where a.bytes > VZAI.largestUpload {
            out.append("One of the files is \(a.bytes / 1_048_576) MB; Astria takes 100 MB at most. Use a shorter stretch, or a smaller \"Largest size sent\" under Advanced.")
        }
        return out
    }

    private static func short(_ seconds: Double) -> String { String(format: "%.1f s", seconds) }

    /// The form Astria reads for a **video** prompt, in order. Every file must have been sent first (it is
    /// named by the id Astria gave it). Only what the family takes is put in: a size for a family with sizes, a
    /// shape for a family with shapes — Astria refuses (422) a field a family doesn't know.
    func videoFields(for family: VZAIFamily) -> [(name: String, value: String)] {
        var f: [(String, String)] = [("prompt[video_model]", family.id)]
        if !family.resolutions.isEmpty, let r = resolution ?? family.defaultResolution, !r.isEmpty { f.append(("prompt[video_resolution]", r)) }
        f.append(("prompt[video_prompt]", prompt))
        if let d = duration, d > 0 { f.append(("prompt[video_duration]", String(d))) }
        if let a = aspect, !a.isEmpty, family.aspectRatios?.contains(a) == true { f.append(("prompt[aspect_ratio]", a)) }
        // (One video. Astria's page on video says to say so, or the image stage's own default count is used.)
        f.append(("prompt[num_images]", "1"))
        if seed != 0 { f.append(("prompt[seed]", String(seed))) }
        if family.generatesAudio {
            // (Both names, as Astria's own tool sends them: the documented one and the one the models are handed.)
            f.append(("prompt[video_audio]", generateAudio ? "true" : "false"))
            f.append(("prompt[generate_audio]", generateAudio ? "true" : "false"))
        }
        if expand { f.append(("prompt[prompt_expansion]", "true")) }
        if let first = firstFrame?.signedID { f.append(("prompt[video_first_frame]", first)) }
        if let last = lastFrame?.signedID { f.append(("prompt[video_last_frame]", last)) }
        for i in images { if let id = i.signedID { f.append(("prompt[image_references][]", id)) } }
        for v in videos { if let id = v.signedID { f.append(("prompt[video_references][]", id)) } }
        for a in audios { if let id = a.signedID { f.append(("prompt[audio_references][]", id)) } }
        return f.map { (name: $0.0, value: $0.1) }
    }

    /// The form for an **image** prompt (a frame edited by an image model): Photo Browser's fields.
    func imageFields(model: VZAIImageModel) -> [(name: String, value: String)] {
        var f: [(String, String)] = [("prompt[text]", prompt), ("prompt[num_images]", "1")]
        if let a = aspect, !a.isEmpty { f.append(("prompt[aspect_ratio]", a)) }
        if !model.resolutions.isEmpty, let r = imageResolution ?? model.defaultResolution, !r.isEmpty { f.append(("prompt[resolution]", r)) }
        if seed != 0 { f.append(("prompt[seed]", String(seed))) }
        if let picture = firstFrame?.signedID { f.append(("prompt[input_image]", picture)) }
        return f.map { (name: $0.0, value: $0.1) }
    }
}

// MARK: - One job

/// What becomes of the sound when a result goes on the timeline.
nonisolated enum VZAIAudioMode: String, Codable, Sendable, CaseIterable, Identifiable {
    case original, generated, mix, mute
    var id: String { rawValue }
    var title: String {
        switch self {
        case .original: return "Keep original sound"
        case .generated: return "Use the new sound"
        case .mix: return "Mix both"
        case .mute: return "No sound"
        }
    }
}

nonisolated struct VZAIJob: Codable, Equatable, Sendable, Identifiable {
    enum State: String, Codable, Sendable {
        case preparing, uploading, submitted, queued, generating, downloading, ready, applied, failed, cancelled
        var title: String {
            switch self {
            case .preparing: return "Preparing"
            case .uploading: return "Uploading"
            case .submitted: return "Sent to Astria"
            case .queued: return "Waiting its turn"
            case .generating: return "Generating"
            case .downloading: return "Downloading"
            case .ready: return "Ready"
            case .applied: return "On the timeline"
            case .failed: return "Failed"
            case .cancelled: return "Cancelled"
            }
        }
    }

    var id: String = UUID().uuidString
    var state: State = .preparing
    var request = VZAIRequest()
    var audio: VZAIAudioMode = .original

    // Where it came from.
    var projectID: String?
    var projectName = ""
    var clipID: String?
    var mediaID: String?
    /// The stretch of the source *video file* (seconds), when the job is about one.
    var sourceStart: Double?
    var sourceSeconds: Double?
    /// The job this one follows up (its source is used again, so quality is never lost twice).
    var parent: String?
    /// Jobs that are the pieces of one long stretch share a group; `piece` is their order.
    var group: String?
    var piece: Int?
    /// For a transition: the clip it goes after.
    var afterClipID: String?

    // At Astria.
    /// Sent with the request that costs money, and with every retry of that same request: Astria answers a
    /// repeat with the request it already accepted.
    var idempotencyKey = "videoza-" + UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
    var promptID: Int?
    var tuneID: Int?
    /// The request went out and no answer came back: it may or may not have been accepted. Nothing is sent
    /// again by itself while this is so.
    var uncertain = false
    /// Written down *before* the request that costs money is sent, and taken back only when it is known not to
    /// have been accepted. A job found with this set and no prompt (the app was closed mid-request) is treated
    /// as uncertain — looked for at Astria, never simply sent again.
    var sendStarted: Date?
    /// How many times a transfer for this job has had to be started again.
    var attempts = 0
    /// Entries of the prompt's results that were fetched and turned out not to be the result (a picture, for a
    /// video) — by `VZAIReply.key`, never the address — and the one being fetched now.
    var rejected: [String]?
    var fetching: String?
    /// What the result should carry when it leaves Videoza: the tags of the media it was made from (the clip it
    /// changed, or the references Photo Browser sent), where those were on the drive, and the folder they came
    /// from. Written down when the job is made — the project may not be open when the result is kept.
    var carryTags: [String]?
    var carryOrigins: [String]?
    var carryFolder: String?
    /// The result was handed to Photo Browser as it is: it is no longer waiting to be looked at.
    var handed: Bool?
    /// Its files have been gathered on the phone (so it can be picked up again after a failure). Optional, like
    /// every field added after the first build must be: a job saved before a field existed has no value for
    /// it, and a field that isn't optional would make that job unreadable.
    var staged: Bool?
    /// Thousandths of a cent, as Astria reports it once a generation is accepted.
    var costMC: Int?

    // When.
    var createdAt = Date()
    var submittedAt: Date?
    var finishedAt: Date?
    var polls = 0
    var nextPoll: Date?

    // What came back.
    var resultFile: String?
    var resultSeconds: Double?
    var resultWidth: Int?
    var resultHeight: Int?
    var resultHasSound: Bool?
    var error: String?
    var errorKind: String?
    /// How far a transfer has got (0…1) — real bytes, the only progress there is.
    var transfer: Double?
    var appliedAt: Date?

    /// Still to be heard from: Astria has it (or may have it) and the result isn't on the phone yet.
    var isOutstanding: Bool { [.submitted, .queued, .generating, .downloading].contains(state) }
    var isWorking: Bool { isOutstanding || state == .preparing || state == .uploading }
    var isFinished: Bool { state == .ready || state == .applied }
    var isVideo: Bool { request.action != .frame }
    var title: String {
        let words = request.instructions.last ?? request.prompt
        return words.isEmpty ? request.action.title : words
    }
}

/// When to ask Astria about a job again. Astria gives no progress and asks not to be asked too often (429), so
/// the wait grows: every 5 s at first, then longer, to a minute.
nonisolated enum VZAIPoll {
    static func wait(after polls: Int) -> Double {
        let steps: [Double] = [5, 5, 5, 6, 8, 10, 12, 15, 20, 25, 30, 40, 50]
        return polls < steps.count ? steps[polls] : 60
    }
    /// After Astria says "too many requests": what it asks for, else half a minute, doubling, to four minutes.
    static func pause(retryAfter: Double?, strikes: Int) -> Double {
        if let r = retryAfter, r > 0 { return min(r, 300) }
        return min(240, 30 * pow(2, Double(max(0, strikes - 1))))
    }
}

// MARK: - The store

/// Every job, in a file of the app's own (`Application Support/AIDirector/jobs.json`) — not in a project and
/// not on the drive: a job outlives the editor it was started in, and must be found when the drive is away.
/// Written whole and atomically on every change; a job is on disk before anything is sent for it.
nonisolated final class VZAIStore: @unchecked Sendable {
    private let lock = NSLock()
    private let url: URL
    private var jobs: [VZAIJob] = []

    init(folder: URL) {
        url = folder.appendingPathComponent("jobs.json")
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        if let list = (try? Data(contentsOf: url)).flatMap(Self.read) {
            jobs = list
        } else if let list = (try? Data(contentsOf: url.appendingPathExtension("bak"))).flatMap(Self.read) {
            jobs = list                          // (the file was lost or cut short: the copy kept from the write before)
        }
    }

    /// One job that can't be read doesn't lose the rest. nil: this isn't a list of jobs at all.
    private static func read(_ data: Data) -> [VZAIJob]? {
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .secondsSince1970
        if let all = try? decoder.decode([VZAIJob].self, from: data) { return all }
        guard let each = (try? JSONSerialization.jsonObject(with: data)) as? [Any] else { return nil }
        return each.compactMap { one in
            (try? JSONSerialization.data(withJSONObject: one)).flatMap { try? decoder.decode(VZAIJob.self, from: $0) }
        }
    }

    var all: [VZAIJob] { lock.lock(); defer { lock.unlock() }; return jobs }
    func job(_ id: String) -> VZAIJob? { lock.lock(); defer { lock.unlock() }; return jobs.first { $0.id == id } }

    func put(_ job: VZAIJob) {
        lock.lock()
        if let i = jobs.firstIndex(where: { $0.id == job.id }) { jobs[i] = job } else { jobs.append(job) }
        save()
        lock.unlock()
    }

    /// Changes the job as it is *now* (another change may have landed since the caller last read it).
    @discardableResult func change(_ id: String, _ edit: (inout VZAIJob) -> Void) -> VZAIJob? {
        lock.lock(); defer { lock.unlock() }
        guard let i = jobs.firstIndex(where: { $0.id == id }) else { return nil }
        edit(&jobs[i])
        save()
        return jobs[i]
    }

    func remove(_ id: String) {
        lock.lock(); jobs.removeAll { $0.id == id }; save(); lock.unlock()
    }

    /// (Called with the lock held.)
    private func save() {
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .secondsSince1970
        guard let data = try? encoder.encode(jobs) else { return }
        if FileManager.default.fileExists(atPath: url.path) {
            let kept = url.appendingPathExtension("bak")
            try? FileManager.default.removeItem(at: kept)
            try? FileManager.default.copyItem(at: url, to: kept)
        }
        try? data.write(to: url, options: .atomic)
    }
}

// MARK: - Preparing the words

/// Turning "make it snow" into an instruction a video model follows without changing what it wasn't asked to.
///
/// Two things are done here, on the phone, with no service: the instruction is **placed** — told which footage
/// it is about (`@Video1`, Astria's name for the first video sent) and what must stay as it is — and, for the
/// common requests, **filled out** with what that effect should look like (`details`). Anything cleverer is a
/// language model's job, and Astria has one for exactly this (`POST /variate/prompt`, "Ask Astria to write it"
/// on the screen) — that is a button the person presses, not something done behind their back. The prepared
/// words are always shown and can be changed, and preparation can be turned off.
nonisolated enum VZAIPrompt {
    /// What an edit must leave alone.
    static let keep = "Preserve everything else exactly: the people and their faces, clothing, the camera movement and framing, the scene's layout, the lighting, the action and its timing. Do not add other people, text, logos or unrelated objects."

    /// Phrases a request is recognised by, and what that effect should look like.
    static let details: [(words: [String], say: String)] = [
        (["snow"], "Introduce realistic natural snowfall, with believable flake movement, depth and interaction with the surroundings."),
        (["rain"], "Add realistic rain, with visible streaks, wet surfaces and reflections that match the scene's lighting."),
        (["sunset", "golden hour"], "Relight the scene as at sunset: a low warm sun, long soft shadows and a warm sky."),
        (["night", "nighttime", "at night"], "Relight the scene as at night: a dark sky, practical light sources and natural low-light contrast."),
        (["cinematic light", "cinematic lighting"], "Give the scene cinematic lighting: motivated key light, gentle contrast and natural skin tones."),
        (["vintage", "home movie", "old film", "super 8"], "Give the footage the look of a vintage home movie: soft focus, film grain, slight colour fade and gentle gate weave."),
        (["futuristic", "cyberpunk"], "Transform the surroundings into a futuristic city, keeping the same layout, perspective and camera path."),
        (["beach"], "Replace the background with a natural beach — sand, sea and sky — matched to the original perspective and light."),
        (["fog", "mist"], "Add natural fog that thickens with distance and catches the existing light."),
        (["sky"], "Change the sky as asked, keeping the horizon, the light direction and everything below it as they are."),
    ]

    private static func sentence(_ s: String) -> String {
        let t = s.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let last = t.last else { return "" }
        return ".!?".contains(last) ? t : t + "."
    }

    /// The extra sentence for an instruction, when it is one of the common requests.
    static func detail(for instruction: String) -> String? {
        let lower = " " + instruction.lowercased() + " "
        return details.first { entry in entry.words.contains { lower.contains($0) } }?.say
    }

    /// An edit of footage that exists. `instructions`: the first one, then each follow-up — all of them are
    /// said again, about the *original* footage, so a follow-up never works on an already-generated copy.
    static func edit(_ instructions: [String]) -> String {
        let said = instructions.map(sentence).filter { !$0.isEmpty }
        guard let first = said.first else { return "" }
        var out = "Use @Video1 as the source footage. " + first
        if let more = detail(for: first) { out += " " + more }
        if said.count > 1 {
            out += " Then adjust that result as follows, changing nothing else: " + said.dropFirst().joined(separator: " ")
        }
        out += " Change only what is asked. " + keep + " Keep the original duration."
        return out
    }

    /// New footage from words alone: the person's words, with the usual asks that keep a result usable.
    static func generate(_ text: String) -> String {
        let said = sentence(text)
        guard !said.isEmpty else { return "" }
        return said + " Natural, physically believable motion; realistic lighting; steady, intentional camera work. No on-screen text, captions, logos or watermarks."
    }

    /// Pictures brought to life (the first frame, and the last when there is one).
    static func animate(_ text: String, hasLast: Bool) -> String {
        let said = sentence(text)
        let frame = hasLast ? "Start exactly on the first frame and arrive exactly on the last frame" : "Start exactly on the given first frame"
        return (said.isEmpty ? "" : said + " ") + frame + ", keeping the people, objects and style of the picture consistent throughout. Natural motion; no on-screen text or watermarks."
    }

    enum End: String, Codable, Sendable { case start, end }

    /// More of a clip, before its start or after its end (`hasFootage`: the clip's own last seconds were sent).
    static func extend(_ end: End, _ text: String, hasFootage: Bool) -> String {
        let said = sentence(text)
        let more: String
        if end == .end {
            more = hasFootage ? "Continue @Video1 seamlessly from its final frame: the same people, place, lighting, camera motion and pace, with no cut."
                              : "Continue seamlessly from the given first frame: the same people, place, lighting and camera motion."
        } else {
            more = "Show the moments that lead up to the given last frame and arrive on it exactly: the same people, place, lighting and camera motion."
        }
        return more + (said.isEmpty ? "" : " " + said) + " No on-screen text or watermarks."
    }

    struct Transition: Identifiable, Equatable, Sendable {
        var id: String
        var title: String
        var say: String
    }

    /// The ready-made transitions (between the last frame of one clip and the first of the next).
    static let transitions: [Transition] = [
        Transition(id: "zoom", title: "Cinematic zoom", say: "A smooth cinematic push-in that carries the camera from the first frame into the last frame."),
        Transition(id: "whip", title: "Whip pan", say: "A fast whip pan with natural motion blur that lands on the last frame."),
        Transition(id: "orbit", title: "Camera orbit", say: "The camera orbits the scene in one fluid move, and the scene resolves into the last frame."),
        Transition(id: "drone", title: "Drone fly-through", say: "A continuous drone shot that rises, flies through the scene and descends into the last frame."),
        Transition(id: "match", title: "Match cut", say: "A match cut: the main shape and motion of the first frame become those of the last frame."),
        Transition(id: "smoke", title: "Smoke", say: "Drifting smoke fills the frame and clears to reveal the last frame."),
        Transition(id: "morph", title: "Seamless morph", say: "The first frame transforms smoothly and continuously into the last frame, with no cut."),
        Transition(id: "time", title: "Time passing", say: "Time passes — light and shadows sweep across the scene — until it becomes the last frame."),
    ]

    /// A follow-up said after words that were written by hand (or by Astria): those words are kept as they
    /// are, and the change is added to them.
    static func adding(_ change: String, to prompt: String) -> String {
        let said = sentence(change)
        return said.isEmpty ? prompt : prompt + " Then adjust that result as follows, changing nothing else: " + said
    }

    static func transition(_ preset: String?, custom: String) -> String {
        let chosen = transitions.first { $0.id == preset }?.say ?? ""
        let said = sentence(custom)
        let body = [chosen, said].filter { !$0.isEmpty }.joined(separator: " ")
        return (body.isEmpty ? "A smooth, continuous transition." : body)
            + " Start exactly on the first frame and end exactly on the last frame. No on-screen text or watermarks."
    }

    /// The object workflows: each is a way of *saying* an edit so the model changes one thing (the edit models
    /// take words, not masks — see the notes for what was looked at and left out).
    enum Recipe: String, CaseIterable, Identifiable, Sendable {
        case remove, replace, add, background, clothing, colour, weather, lighting, sky
        var id: String { rawValue }
        var title: String {
            switch self {
            case .remove: return "Remove"
            case .replace: return "Replace"
            case .add: return "Add"
            case .background: return "Background"
            case .clothing: return "Clothing"
            case .colour: return "Colour"
            case .weather: return "Weather"
            case .lighting: return "Lighting"
            case .sky: return "Sky"
            }
        }
        var asks: String {
            switch self {
            case .remove: return "What should go?"
            case .replace: return "What, and with what? (\"the red car with a bicycle\")"
            case .add: return "What, and where?"
            case .background: return "What should be behind them?"
            case .clothing: return "Which garment, and what should it become?"
            case .colour: return "What, and which colour?"
            case .weather: return "Which weather?"
            case .lighting: return "What light?"
            case .sky: return "What sky?"
            }
        }
        func instruction(_ what: String) -> String {
            let w = what.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !w.isEmpty else { return "" }
            switch self {
            case .remove: return "Remove \(w) and fill in what was behind it so nothing looks missing"
            case .replace: return "Replace \(w), matching its position, scale, motion and the scene's lighting"
            case .add: return "Add \(w), matching the scene's perspective, lighting and motion"
            case .background: return "Replace the background with \(w), keeping the people and everything in front exactly as they are"
            case .clothing: return "Change the clothing: \(w). Keep the fit, folds and movement of the fabric natural, and the person unchanged"
            case .colour: return "Change the colour: \(w). Keep its shape, texture and shading"
            case .weather: return "Change the weather to \(w), with matching light, sky and surfaces"
            case .lighting: return "Change the lighting to \(w), keeping the scene itself as it is"
            case .sky: return "Replace the sky with \(w), keeping the horizon and everything below it as they are"
            }
        }
    }
}

// MARK: - Dividing a long stretch

/// A stretch longer than a model takes is sent as pieces. They are cut where the footage itself cuts when it
/// can be done within the model's limits, and evenly where it can't.
nonisolated enum VZAIPlan {
    struct Piece: Equatable, Sendable { var start: Double; var seconds: Double }

    /// The shot changes among frame-to-frame differences (`by`: 0 the same picture … 1 wholly different): a
    /// difference that stands far above what the footage had been doing, at least a second after the last cut.
    static func cuts(among changes: [(at: Double, by: Double)]) -> [Double] {
        guard changes.count >= 4 else { return [] }
        let sorted = changes.map(\.by).sorted()
        let usual = sorted[sorted.count / 2]
        let bar = max(0.12, usual * 4 + 0.04)
        var out: [Double] = []
        for (i, c) in changes.enumerated() where c.by >= bar {
            // (The largest of its neighbours: one cut is one moment, not three.)
            let before = i > 0 ? changes[i - 1].by : 0
            let after = i + 1 < changes.count ? changes[i + 1].by : 0
            guard c.by >= before, c.by > after else { continue }
            if let last = out.last, c.at - last < 1 { continue }
            out.append(c.at)
        }
        return out
    }

    /// `seconds` from `start` as pieces each between `shortest` and `longest` long. A piece ends at the last
    /// shot change it can reach; with none in reach it ends at `longest` — or earlier, when that would leave a
    /// last piece too short to send.
    static func pieces(start: Double, seconds: Double, cuts: [Double], shortest: Double, longest: Double) -> [Piece] {
        let lo = max(0.5, shortest), hi = max(lo, longest)
        guard seconds > hi else { return [Piece(start: start, seconds: max(0, seconds))] }
        var out: [Piece] = []
        var at = start
        let end = start + seconds
        while end - at > hi {
            let left = end - at
            // The latest moment this piece may end, leaving enough for the piece after.
            let latest = min(at + hi, end - lo)
            let earliest = at + lo
            var stop = latest
            if let natural = cuts.last(where: { $0 >= earliest && $0 <= latest }) {
                stop = natural
            } else if left < hi + lo {
                stop = at + left / 2                     // (two even pieces rather than a long one and a scrap)
            }
            out.append(Piece(start: at, seconds: stop - at))
            at = stop
        }
        out.append(Piece(start: at, seconds: end - at))
        return out
    }
}

// MARK: - What earlier generations cost

/// Astria publishes no price for these models and has no way to ask one before a generation is run: the only
/// honest figure is what *this account's own* earlier generations were charged (`cost_mc` on each). So an
/// estimate is only ever "what the same thing cost you before", said as that.
nonisolated enum VZAICosts {
    struct Known: Equatable, Sendable {
        var dollars: Double
        /// How many earlier generations it is from, and whether they were the same length or scaled by the second.
        var from: Int
        var scaled: Bool
    }

    static func dollars(_ mc: Int) -> Double { Double(mc) / 100_000 }

    static func text(_ mc: Int) -> String {
        let d = dollars(mc)
        return d < 1 ? String(format: "%.1f¢", d * 100) : String(format: "$%.2f", d)
    }

    /// What `family` at `resolution` for `seconds` has cost before, from `jobs` — nil when there is nothing to go by.
    static func known(family: String, resolution: String?, seconds: Double?, in jobs: [VZAIJob]) -> Known? {
        let same = jobs.filter { $0.request.family == family && ($0.request.resolution ?? "") == (resolution ?? "") && ($0.costMC ?? 0) > 0 }
        guard !same.isEmpty else { return nil }
        func length(_ j: VZAIJob) -> Double? { j.resultSeconds ?? j.request.duration.map(Double.init) ?? j.sourceSeconds }
        if let seconds {
            let exact = same.filter { length($0).map { abs($0 - seconds) < 0.75 } ?? false }
            if !exact.isEmpty {
                return Known(dollars: exact.map { dollars($0.costMC ?? 0) }.reduce(0, +) / Double(exact.count), from: exact.count, scaled: false)
            }
            let rates = same.compactMap { j -> Double? in length(j).flatMap { $0 > 0.5 ? dollars(j.costMC ?? 0) / $0 : nil } }
            guard !rates.isEmpty else { return nil }
            return Known(dollars: rates.reduce(0, +) / Double(rates.count) * seconds, from: rates.count, scaled: true)
        }
        return Known(dollars: same.map { dollars($0.costMC ?? 0) }.reduce(0, +) / Double(same.count), from: same.count, scaled: false)
    }
}

// MARK: - Reading Astria's answers

nonisolated enum VZAIReply {
    /// A prompt as Astria reports it. There is no status word and no percentage: a prompt is **done** when it
    /// has media, **failed** when it carries `user_error`, and otherwise still being worked on (Astria's own
    /// tool goes by exactly this).
    struct Prompt: Equatable, Sendable {
        var id: Int
        var media: [String] = []
        /// What each of `media` is said to be, side by side with it: "video", "image", or "" when neither its
        /// stated type nor its address says.
        var kinds: [String] = []
        var failure: String?
        var costMC: Int?
        /// nil: Astria didn't say. (`started_training_at`: null until work begins.)
        var started: Bool?
        var text = ""
        var videoPrompt = ""
        var seed: Int?
        var createdAt: Date?
        var isVideo = false
        var isDone: Bool { !media.isEmpty }
        var isSettled: Bool { isDone || failure != nil }

        /// The addresses worth fetching as this prompt's result, best first. **Astria lists everything a prompt
        /// made in one array** — and for a video that can be a picture (the first frame the video was made
        /// from) as well as the video, in no promised order. So for a video: what is said to be a video first,
        /// then what isn't said to be anything; what is said to be a picture is never the video. `rejected`:
        /// entries already fetched and found not to be the thing (by `key`), left out.
        func candidates(video: Bool, rejected: Set<String> = []) -> [String] {
            let pairs = zip(media, kinds + Array(repeating: "", count: max(0, media.count - kinds.count)))
                .filter { !rejected.contains(VZAIReply.key(of: $0.0)) }
            let wanted = video ? "video" : "image", other = video ? "image" : "video"
            return pairs.filter { $0.1 == wanted }.map(\.0) + pairs.filter { $0.1 != wanted && $0.1 != other }.map(\.0)
        }
    }

    static func prompt(from data: Data) -> Prompt? {
        guard let any = try? JSONSerialization.jsonObject(with: data) else { return nil }
        // (The answer is the prompt; or a list whose first item is it; or the prompt inside "prompt".)
        var dict = any as? [String: Any]
        if dict == nil, let list = any as? [Any] { dict = list.first as? [String: Any] }
        if let inner = dict?["prompt"] as? [String: Any] { dict = inner }
        return dict.flatMap(prompt(from:))
    }

    static func prompt(from d: [String: Any]) -> Prompt? {
        guard let id = VZAICatalog.number(d["id"]).map({ Int($0) }) else { return nil }
        var p = Prompt(id: id)
        // (Pictures and videos alike are in `images`: addresses as plain text, or objects with a `url`.)
        for item in (d["images"] as? [Any]) ?? [] {
            if let s = item as? String, !s.isEmpty {
                p.media.append(s); p.kinds.append(kind(ofAddress: s, stated: nil))
            } else if let o = item as? [String: Any], let s = o["url"] as? String, !s.isEmpty {
                p.media.append(s); p.kinds.append(kind(ofAddress: s, stated: (o["content_type"] as? String) ?? (o["mime_type"] as? String)))
            }
        }
        if let e = d["user_error"] as? String, !e.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { p.failure = e }
        p.costMC = VZAICatalog.number(d["cost_mc"]).map { Int($0) }
        if d.keys.contains("started_training_at") { p.started = !(d["started_training_at"] is NSNull) }
        p.text = (d["text"] as? String) ?? ""
        p.videoPrompt = (d["video_prompt"] as? String) ?? ""
        p.seed = VZAICatalog.number(d["seed"]).map { Int($0) }
        p.isVideo = VZAICatalog.flag(d["is_video"]) || !p.videoPrompt.isEmpty
        if let when = d["created_at"] as? String { p.createdAt = date(when) }
        return p
    }

    /// "video" / "image" / "": what an entry is, by its stated type when it has one, else by its address's ending.
    static func kind(ofAddress address: String, stated: String?) -> String {
        if let t = stated?.lowercased() {
            if t.hasPrefix("video/") { return "video" }
            if t.hasPrefix("image/") { return "image" }
        }
        let path = URLComponents(string: address)?.path ?? address
        let ext = (path as NSString).pathExtension.lowercased()
        if ["mp4", "mov", "m4v", "webm", "mkv"].contains(ext) { return "video" }
        if ["jpg", "jpeg", "png", "webp", "gif", "heic", "avif"].contains(ext) { return "image" }
        return ""
    }

    /// A short name for an entry that is the same each time the prompt is asked about (its address without
    /// the signed part, hashed) — so that "this one wasn't it" can be remembered without keeping the address.
    static func key(of address: String) -> String {
        let parts = URLComponents(string: address)
        let stable = (parts?.host ?? "") + (parts?.path ?? address)
        var hash: UInt64 = 0xcbf29ce484222325
        for byte in stable.utf8 { hash = (hash ^ UInt64(byte)) &* 0x100000001b3 }
        return String(hash, radix: 16)
    }

    /// What a file really is, by its first bytes — whatever it is called and whatever it was said to be.
    enum Sniffed: String, Equatable, Sendable {
        case mp4, mov, webm, jpeg, png, webp, gif, text, unknown
        var isVideo: Bool { self == .mp4 || self == .mov || self == .webm }
        var isPicture: Bool { self == .jpeg || self == .png || self == .webp || self == .gif }
        /// The ending a file of this kind must have for the system to open it.
        var ending: String? {
            switch self {
            case .mp4: return "mp4"
            case .mov: return "mov"
            case .webm: return "webm"
            case .jpeg: return "jpg"
            case .png: return "png"
            case .webp: return "webp"
            case .gif: return "gif"
            case .text, .unknown: return nil
            }
        }
        var words: String {
            switch self {
            case .mp4, .mov: return "a video"
            case .webm: return "a WebM video"
            case .jpeg, .png, .webp, .gif: return "a picture"
            case .text: return "a web page or a message, not a file"
            case .unknown: return "a file of a kind Videoza doesn't know"
            }
        }
    }

    static func sniff(_ head: Data) -> Sniffed {
        let b = [UInt8](head.prefix(16))
        guard b.count >= 12 else { return b.isEmpty ? .unknown : (looksLikeText(b) ? .text : .unknown) }
        if b[4] == 0x66, b[5] == 0x74, b[6] == 0x79, b[7] == 0x70 {                 // "ftyp"
            return b[8] == 0x71 && b[9] == 0x74 ? .mov : .mp4                       // brand "qt  " is QuickTime
        }
        if b[0] == 0x1A, b[1] == 0x45, b[2] == 0xDF, b[3] == 0xA3 { return .webm }
        if b[0] == 0xFF, b[1] == 0xD8, b[2] == 0xFF { return .jpeg }
        if b[0] == 0x89, b[1] == 0x50, b[2] == 0x4E, b[3] == 0x47 { return .png }
        if b[0] == 0x52, b[1] == 0x49, b[2] == 0x46, b[3] == 0x46, b[8] == 0x57, b[9] == 0x45, b[10] == 0x42, b[11] == 0x50 { return .webp }
        if b[0] == 0x47, b[1] == 0x49, b[2] == 0x46, b[3] == 0x38 { return .gif }
        // (A QuickTime file that begins with its "moov" / "mdat" / "wide" / "free" box and has no "ftyp".)
        let box = String(bytes: b[4..<8], encoding: .ascii) ?? ""
        if ["moov", "mdat", "wide", "free", "skip"].contains(box) { return .mov }
        return looksLikeText(b) ? .text : .unknown
    }

    private static func looksLikeText(_ b: [UInt8]) -> Bool {
        let start = b.drop { $0 == 0x20 || $0 == 0x0A || $0 == 0x0D || $0 == 0x09 || $0 == 0xEF || $0 == 0xBB || $0 == 0xBF }
        guard let first = start.first else { return false }
        return first == 0x3C || first == 0x7B || first == 0x5B                        // "<"  "{"  "["
    }

    static func prompts(from data: Data) -> [Prompt] {
        guard let any = try? JSONSerialization.jsonObject(with: data) else { return [] }
        let list = (any as? [Any]) ?? ((any as? [String: Any])?["prompts"] as? [Any]) ?? []
        return list.compactMap { ($0 as? [String: Any]).flatMap(prompt(from:)) }
    }

    static func date(_ text: String) -> Date? {
        let a = ISO8601DateFormatter()
        a.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let d = a.date(from: text) { return d }
        let b = ISO8601DateFormatter()
        b.formatOptions = [.withInternetDateTime]
        return b.date(from: text)
    }

    /// Where to send a file, and what Astria will know it by afterwards (`POST /api/direct_uploads`).
    struct Ticket: Equatable, Sendable {
        var signedID: String
        var url: String
        var headers: [String: String]
    }

    static func ticket(from data: Data) -> Ticket? {
        guard let d = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              let id = d["signed_id"] as? String, !id.isEmpty,
              let up = d["direct_upload"] as? [String: Any], let url = up["url"] as? String, url.hasPrefix("https://") else { return nil }
        var headers: [String: String] = [:]
        for (k, v) in (up["headers"] as? [String: Any]) ?? [:] { headers[k] = (v as? String) ?? "\(v)" }
        return Ticket(signedID: id, url: url, headers: headers)
    }

    /// The account's balance in thousandths of a cent (`GET /users` → `usd_balance_mc`).
    static func balance(from data: Data) -> Int? {
        guard let d = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { return nil }
        return VZAICatalog.number(d["usd_balance_mc"]).map { Int($0) }
    }

    // MARK: Refusals

    /// Why a request didn't go through, told apart the way Photo Browser for Mac learned to (`explain()` there):
    /// Astria's own answer is not its front door's, and neither is a bad key.
    struct Problem: Error, Equatable, Sendable {
        enum Kind: String, Sendable {
            case key, refused, balance, limited, tooLarge, gateway, server, check, blocked, page, offline, lost, other
        }
        var kind: Kind
        var message: String
        /// Seconds Astria asked to be left alone for.
        var retryAfter: Double?
        /// The request may have been accepted all the same (no answer, or an answer from something in between).
        var maybeAccepted: Bool { kind == .gateway || kind == .lost || kind == .server }
        /// What to do about it.
        var advice: String {
            switch kind {
            case .key: return "Check the Astria API key in Settings."
            case .refused: return "Change what it names and try again — nothing was started."
            case .balance: return "Add to your Astria balance, then send it again."
            case .limited: return "Astria asked for a pause. It will be tried again by itself."
            case .tooLarge: return "Use a shorter stretch or a smaller size."
            case .gateway, .lost, .server: return "It may have gone through. Look again before sending it again."
            case .check, .blocked, .page: return "Astria's front door stopped this. Try again on another network, or later."
            case .offline: return "It will be tried again when there is a connection."
            case .other: return "Try again."
            }
        }
    }

    /// `status` and `body` of an answer that wasn't a success.
    static func problem(status: Int, headers: [String: String], body: Data) -> Problem {
        let text = String(data: body.prefix(4000), encoding: .utf8) ?? ""
        let lower = text.lowercased()
        var head: [String: String] = [:]
        for (k, v) in headers { head[k.lowercased()] = v }
        let retry = head["retry-after"].flatMap { Double($0) }
        let isPage = lower.contains("<html") || lower.contains("<!doctype")
        // Astria's own words, when the answer is its own (JSON with "error" or "message", else plain text).
        var said = ""
        if let d = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any] {
            if let e = d["error"] as? String { said = e }
            else if let m = d["message"] as? String { said = m }
            else if let errors = d["errors"] as? [Any], let first = errors.first { said = "\(first)" }
            else if let fields = d["errors"] as? [String: Any] {
                said = fields.map { "\($0.key) \(($0.value as? [Any])?.map { "\($0)" }.joined(separator: ", ") ?? "\($0.value)")" }.sorted().joined(separator: "; ")
            } else if let base = d["base"] as? [Any] { said = base.map { "\($0)" }.joined(separator: "; ") }
            else {
                // (A 422 that is a map of field → complaints, at the top level.)
                let parts = d.compactMap { k, v -> String? in (v as? [Any]).map { "\(k) " + $0.map { "\($0)" }.joined(separator: ", ") } }.sorted()
                said = parts.joined(separator: "; ")
            }
        } else if !isPage {
            said = String(text.trimmingCharacters(in: .whitespacesAndNewlines).prefix(300))
        }
        if head["cf-mitigated"]?.lowercased() == "challenge" || (isPage && lower.contains("just a moment")) {
            return Problem(kind: .check, message: "Astria's front door asked for a browser check, which an app can't answer.")
        }
        if status == 429 || lower.contains("error code: 1015") {
            return Problem(kind: .limited, message: "Astria is being asked too often.", retryAfter: retry)
        }
        if status == 401 { return Problem(kind: .key, message: "Astria didn't accept the API key.") }
        if status == 413 { return Problem(kind: .tooLarge, message: "That was too large for Astria.") }
        if [502, 503, 504].contains(status) || (520...527).contains(status) {
            return Problem(kind: .gateway, message: "Astria's front door gave up waiting (\(status)).", retryAfter: retry)
        }
        if isPage {
            let blocked = ["error code: 1006", "error code: 1007", "error code: 1008", "error code: 1009", "error code: 1010", "error code: 1012", "error code: 1020"]
                .contains { lower.contains($0) }
            return Problem(kind: blocked ? .blocked : .page, message: blocked ? "Astria's front door refused this connection." : "A web page came back where Astria's answer should be (\(status)).")
        }
        if status == 402 || lower.contains("insufficient") || lower.contains("balance") || lower.contains("credit") {
            return Problem(kind: .balance, message: said.isEmpty ? "Astria says the account's balance won't cover this." : said)
        }
        if status == 422 || status == 400 { return Problem(kind: .refused, message: said.isEmpty ? "Astria refused the request (\(status))." : said) }
        if status >= 500 { return Problem(kind: .server, message: said.isEmpty ? "Astria had an error of its own (\(status))." : said) }
        return Problem(kind: .other, message: said.isEmpty ? "Astria answered \(status)." : said)
    }
}

// MARK: - The form

nonisolated enum VZAIForm {
    /// Text fields as `multipart/form-data` (what Astria's own tool sends: every part a plain string — files
    /// have gone ahead by themselves and are named here by their ids).
    static func body(_ fields: [(name: String, value: String)], boundary: String) -> Data {
        var body = Data()
        for f in fields {
            // (A quote or a line break in a *name* would break the part; the names are Astria's own and have neither.)
            body.append(Data("--\(boundary)\r\nContent-Disposition: form-data; name=\"\(f.name)\"\r\n\r\n".utf8))
            body.append(Data(f.value.utf8))
            body.append(Data("\r\n".utf8))
        }
        body.append(Data("--\(boundary)--\r\n".utf8))
        return body
    }
}
