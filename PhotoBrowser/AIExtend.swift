import Foundation
import CoreImage
import ImageIO
import UniformTypeIdentifiers
import UIKit

/// Cloud AI image features via Astria (https://astria.ai). Two ops: "extend"
/// (masked outpaint — the original is preserved by a mask and only the new border
/// is generated) and "edit" (img2img from a free-text instruction). Astria is
/// multipart + asynchronous: POST a prompt, then poll the prompt id until its
/// `images` array is populated, then download. Opt-in: nothing uploads without the
/// user's key. Results are reviewed (Keep/Delete) before being saved.
enum AIExtend {
    static let base = "https://api.astria.ai"

    /// Two dedicated sessions instead of `URLSession.shared`, so AI traffic doesn't fight the rest of
    /// the app (browsing, MEGA, thumbnails) for `URLSession.shared`'s tiny ~6-connection pool — which
    /// is what made the UI hitch while several edits generated at once.
    /// * `apiSession` — small, timely requests (submit a prompt, poll, list/create tunes).
    /// * `downloadSession` — the RESULT-image fetches. `.background` service class = it uses spare
    ///   bandwidth and YIELDS to interactive traffic, and the per-host cap bounds it across every job,
    ///   so multiple edits' results stream in smoothly without stealing the network from the UI.
    ///
    /// Both cap `timeoutIntervalForResource`: with `waitsForConnectivity` on, a request made while
    /// offline otherwise waits for connectivity up to the *resource* timeout (a week by default), so
    /// one poll issued in a tunnel could pin a job for hours. Bounded, the poll loop just retries.
    nonisolated static let apiSession: URLSession = {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.httpMaximumConnectionsPerHost = 6
        cfg.timeoutIntervalForRequest = 60
        cfg.timeoutIntervalForResource = 300
        cfg.waitsForConnectivity = true
        return URLSession(configuration: cfg)
    }()
    nonisolated static let downloadSession: URLSession = {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.httpMaximumConnectionsPerHost = 6
        cfg.timeoutIntervalForRequest = 120
        cfg.timeoutIntervalForResource = 600
        cfg.networkServiceType = .background
        cfg.waitsForConnectivity = true
        return URLSession(configuration: cfg)
    }()

    /// The partner models, each backed by an Astria gallery "tune". The exact tune
    /// ids for these newest versions aren't published, so each has a best-known
    /// default that the user can override in Settings.
    enum AIModel: String, CaseIterable, Identifiable, Sendable {
        case seedream55 = "Seedream 5.5"
        case seedream5Pro = "Seedream 5.0 Pro"
        case seedream5Lite = "Seedream 5.0 Lite"
        case seedream45 = "Seedream 4.5"
        case nanoBananaPro = "Nano Banana Pro"
        case nanoBanana21 = "Nano Banana 2.1"
        case nanoBanana2 = "Nano Banana 2"
        case flux = "Flux"           // the LoRA-composable base — pick it to run one of your own tunes on top
        var id: String { rawValue }
        /// Known Astria gallery tune ids (override in Settings). 5.0 Lite's id comes from its public
        /// gallery page (astria.ai/gallery/tunes/4160332); 4.5's is the id this app shipped with before
        /// the model was dropped from the picker. Nano Banana 2.1 (Oct 2026): Astria upgraded the
        /// gallery tune this app had been using for Nano Banana 2 (4180298) to 2.1 in place, and the
        /// "Nano Banana 2.0" card moved to its own id (5850983) — so the old id now means 2.1.
        /// Nano Banana Pro (added here Nov 2026): 3618064 is read off Astria's gallery page by position
        /// (the same reading gave the five ids above correctly) — it can be overridden in Settings.
        /// Seedream 5.5 (Nov 20, 2026): 6000082, from Astria's public gallery listing
        /// (astria.ai/gallery/tunes.json?title=seedream — "Seedream 5.5", added Oct 30). Astria's docs
        /// don't describe it yet, so its reference limit is taken as 5.0 Pro's; it makes 2K only.
        var fallbackTune: Int {
            switch self {
            case .seedream55:    return 6000082
            case .seedream5Pro:  return 5236038
            case .seedream5Lite: return 4160332
            case .seedream45:    return 3691308
            case .nanoBananaPro: return 3618064
            case .nanoBanana21:  return 4180298
            case .nanoBanana2:   return 5850983
            case .flux:          return AIExtend.defaultFluxTune
            }
        }
        /// Whether this base can run a user LoRA tune composed into the prompt (`<lora:id:…>`). Only
        /// Flux composes LoRAs; the partner models (Seedream / Nano Banana) can't.
        var composesLoRA: Bool { self == .flux }
        var maxLongSide: CGFloat { 2048 }
        /// How many extra reference images the model accepts alongside the prompt (and, for Edit,
        /// the source photo): Seedream 4.5 / 5.0 Lite and Nano Banana 2 / 2.1 take up to 14 (2.1's
        /// limit is from Astria's own launch note), Seedream 5.0 Pro up to 10. Flux takes none here
        /// (its img2img path is the single input image).
        var maxReferenceImages: Int {
            switch self {
            case .seedream55, .seedream5Pro:                               return 10
            case .seedream5Lite, .seedream45, .nanoBananaPro, .nanoBanana21, .nanoBanana2: return 14
            case .flux:                                                    return 0
            }
        }
        /// The output tier a model is pinned to, or nil for the user's choice. Seedream 5.5 and 5.0 Pro
        /// make 2K only on Astria, so they always generate at 2K whatever the picker held (the picker
        /// is disabled and shows 2K while one is selected).
        var fixedResolution: OutputResolution? { (self == .seedream55 || self == .seedream5Pro) ? .k2 : nil }
        fileprivate var tuneKey: String { "photoBrowser.astriaTune.\(rawValue)" }
        /// The partner models offered as the built-in default / Settings overrides (Flux is offered
        /// only in the Edit/Create pickers, and shares the separate Flux tune setting).
        static var partnerModels: [AIModel] { [.seedream55, .seedream5Pro, .seedream5Lite, .seedream45, .nanoBananaPro, .nanoBanana21, .nanoBanana2] }
    }

    /// One reference photo for Edit/Create: its upload JPEG, a stable identity (`path|mtime|size`)
    /// so the reference tune made from it is reused instead of re-created, and a title.
    struct ReferenceImage: Sendable {
        let data: Data
        let key: String
        let title: String
    }

    /// Astria image prompts take **no raw reference images** — `prompt[image_references][]` is
    /// video-only (image prompts fail with "… image_references can only be used with a video
    /// prompt"). Per Astria's own CLI (astria-claude-skills `bin/astria`, `--reference`), a reference
    /// is an instant **faceid tune** — `POST /tunes` with `tune[model_type]=faceid`,
    /// `tune[base_tune_id]=<the generating model>` and the image — mentioned in the prompt text as
    /// `<faceid:ID:1> NAME`. These tunes are titled with this prefix so the tune pickers hide them.
    static let referenceTitlePrefix = "Photo Browser reference · "
    /// Class name given to reference tunes (Astria's CLI falls back to "image" when it can't
    /// classify one); the prompt mentions each as `<faceid:ID:1> image`.
    private static let referenceClassName = "image"
    /// `"<base tune>|<path|mtime|size>"` → `"<tune id>|<name>"`: reference tunes already created.
    private static let referenceTunesKey = "photoBrowser.astriaReferenceTunes"

    /// Output resolution the user picks. Sent as Astria's `prompt[resolution]` size **tier**
    /// (1K / 2K / 4K) — the documented way to control output size on the gallery tunes. (The old
    /// path only set `super_resolution` for 4K, which Nano Banana 2 ignored, so it capped at 2K.)
    /// The uploaded input is still capped at 2048 px (the tune's input limit); the tier drives the
    /// generated size.
    enum OutputResolution: String, CaseIterable, Identifiable, Sendable {
        case k1 = "1K", k2 = "2K", k4 = "4K"
        var id: String { rawValue }
        /// Long side (px) of the uploaded input. Capped at 2048 — the tune limit.
        var uploadLongSide: CGFloat { self == .k1 ? 1024 : 2048 }
        /// Value for `prompt[resolution]` — the output size tier.
        var tier: String { rawValue }
    }

    /// Output shape the user picks. `.original` keeps the source photo's aspect (the prior
    /// behaviour); the others force a fixed ratio that `aspectRatio(_:_:)`'s supported set maps.
    enum OutputAspect: String, CaseIterable, Identifiable, Sendable {
        case original = "Original", square = "1:1", portrait = "4:5", story = "9:16"
        var id: String { rawValue }
        /// Value sent as `prompt[aspect_ratio]`. "Original" returns nil so `generate` derives the
        /// nearest supported ratio from the source's own (now upright) dimensions — which preserves
        /// its orientation and shape. Astria's Seedream tune rejects the literal `"auto"`
        /// ("auto is not a valid aspect ratio for this model"), and a blank value defaults to
        /// landscape, so deriving the concrete ratio is the reliable way to keep the original shape.
        /// The fixed options send their literal ratio.
        var ratio: String? {
            switch self {
            case .original: return nil
            case .square:   return "1:1"
            case .portrait: return "4:5"
            case .story:    return "9:16"
            }
        }
    }

    /// * `network` — couldn't reach Astria / couldn't fetch the finished images. The prompt (if one
    ///   was created) may still complete server-side, so callers keep its recovery record.
    /// * `timedOut` — the prompt was created but its images didn't arrive within the poll budget.
    ///   Astria is still working; the recovery record is kept and re-polled later.
    /// * `generationFailed` — Astria reported the prompt itself failed (e.g. moderation). Terminal.
    /// * `server` — the request was rejected outright (validation, auth, Cloudflare). Terminal.
    enum AIError: Error {
        case notConfigured, badImage, network, badResult, timedOut
        case generationFailed(String)
        case server(String)
    }

    // MARK: - Config

    private static let keyKey = "photoBrowser.astriaKey"
    private static let modelKey = "photoBrowser.astriaModel"
    private static let promptKey = "photoBrowser.astriaPrompt"
    static let defaultPrompt = "Expand this exact photo outward to fill the larger frame, generating realistic new surroundings that seamlessly continue the existing scene. Keep the original subject, framing and details unchanged and sharp. Output one single seamless photograph — no borders, frames, padding, or duplicated copies."

    /// Prompts kept on hand to reuse in Edit / Create with AI — shown in a "Reusable Prompts" section
    /// with one-tap Use (fills the prompt field) and Copy.
    static let reusablePrompts: [String] = [
        "A full-body portrait of a 5'5\" woman with an elegant 8-heads-tall artistic structure and long legs. She has high-waisted proportions, with her legs making up the majority of her height. Low-angle shot looking up. Her body has a completely smooth, seamless silhouette with soft skin texture and no visible muscle or bone definition. Soft, flat diffuse lighting eliminates all harsh shadows on her body.",
        "long hair with a soft center part, brushed back off the face and tucked fully behind both ears, natural volume at the crown, gathered into a three-strand braid draped over the right shoulder, forehead and temples clear, matte natural texture."
    ]

    /// The prompt as Astria receives it when a negative prompt is given: the user's prompt, a blank
    /// line, then "Negative Prompt: …" in free text — the partner models (Seedream, Nano) take no
    /// separate negative field, so it travels inside the prompt. An empty/blank negative prompt
    /// leaves the prompt untouched.
    static func composePrompt(_ prompt: String, negative: String?) -> String {
        guard let n = negative?.trimmingCharacters(in: .whitespacesAndNewlines), !n.isEmpty else { return prompt }
        return prompt.trimmingCharacters(in: .whitespacesAndNewlines) + "\n\nNegative Prompt: " + n
    }

    static var apiKey: String { UserDefaults.standard.string(forKey: keyKey) ?? "" }
    static var isConfigured: Bool { !apiKey.isEmpty }
    static var extendPrompt: String {
        let v = UserDefaults.standard.string(forKey: promptKey) ?? ""
        return v.isEmpty ? defaultPrompt : v
    }
    static var defaultModel: AIModel {
        adoptSeedream55Once()
        return AIModel(rawValue: UserDefaults.standard.string(forKey: modelKey) ?? "") ?? .seedream55
    }
    /// One-time move to the new default, Seedream 5.5 (Nov 2026): a previously saved default would
    /// otherwise keep winning — and so would the model the Edit / Create sheets remember from their
    /// last run, which is what they reopen on. Both are moved once (a sheet left on Flux stays on
    /// Flux: that was a choice of tune, not of model); the Settings picker and the sheets can change
    /// it afterwards as before. Called from `defaultModel` and `lastRunSettings`.
    private static func adoptSeedream55Once() {
        let d = UserDefaults.standard
        guard !d.bool(forKey: "photoBrowser.astriaDefault55") else { return }
        d.set(true, forKey: "photoBrowser.astriaDefault55")       // first: `lastRunSettings` below comes back here
        d.set(true, forKey: "photoBrowser.astriaDefault5Pro")     // (the earlier move to 5.0 Pro is superseded)
        d.set(AIModel.seedream55.rawValue, forKey: modelKey)
        for create in [false, true] {
            var s = lastRunSettings(create: create)
            if let m = AIModel(rawValue: s.model), m != .flux, m != .seedream55 {
                s.model = AIModel.seedream55.rawValue
                saveRunSettings(s, create: create)
            }
        }
    }

    static func tuneID(for model: AIModel) -> Int {
        if model == .flux { return fluxTune }     // Flux shares the single editable Flux tune setting
        let d = UserDefaults.standard
        // Astria turned gallery tune 4180298 into Nano Banana 2.1 in place (Oct 2026). A "Nano Banana 2"
        // override that still names it would silently run 2.1, so it is cleared once; the model then
        // falls back to the 2.0 card's own id. Any other override is the user's and stays.
        if model == .nanoBanana2, d.integer(forKey: model.tuneKey) == AIModel.nanoBanana21.fallbackTune {
            d.removeObject(forKey: model.tuneKey)
        }
        let v = d.integer(forKey: model.tuneKey)
        return v > 0 ? v : model.fallbackTune
    }

    /// Resolves the (model, optional tune) pair the user picked into what a prompt actually needs: the
    /// tune id to POST to, a prompt prefix (a `<lora:…>` tag when composing a tune on Flux), the
    /// tune's subject token, and a human label for metadata.
    /// `token` carries the full trigger phrase (`<token> <class>`, e.g. `ohwx woman`) a LoRA/PTI tune
    /// requires in the prompt. `supportsResolution` is false for any Flux base, which rejects
    /// `prompt[resolution]` — only the newer partner models accept the size tier.
    struct Generation: Sendable { let tuneID: Int; let promptPrefix: String; let token: String?; let label: String; let supportsResolution: Bool }

    /// Most tunes that can be combined into one generation.
    static let maxTunes = 10

    /// Resolves the picked model + selected tunes (0…`maxTunes`) into what a prompt needs. A single
    /// tune keeps the original behaviour; multiple tunes are **stacked** into the prompt — several
    /// `<lora:…>` tags on the Flux base, or several `<faceid:…>` tags on a partner gallery model —
    /// which is Astria's documented way to compose more than one fine-tune in one image.
    static func resolveGeneration(model: AIModel, tunes: [AstriaTune]) -> Generation {
        let picked = Array(tunes.prefix(maxTunes))
        guard !picked.isEmpty else {
            // A gallery model with no tune: only the partner models accept the resolution tier.
            return Generation(tuneID: tuneID(for: model), promptPrefix: "", token: nil,
                              label: model.rawValue, supportsResolution: model != .flux)
        }
        if picked.count == 1 { return resolveSingle(model: model, tune: picked[0]) }

        if model.composesLoRA {
            // Flux: POST to the Flux base and stack every selected tune as a LoRA, naming each
            // subject by its trigger phrase so it's summoned. Flux rejects prompt[resolution].
            let tags = picked.map { "<lora:\($0.id):1>" }.joined()
            let triggers = picked.compactMap { $0.triggerPhrase }.joined(separator: ", ")
            let prefix = triggers.isEmpty ? "\(tags) " : "\(tags) \(triggers), "
            return Generation(tuneID: tuneID(for: model), promptPrefix: prefix, token: nil,
                              label: "\(model.rawValue) + \(picked.count) tunes", supportsResolution: false)
        }
        // Partner model (FaceID tunes): POST to the partner gallery model and compose each selected
        // tune as a `<faceid:…>` — the partner base accepts the resolution tier.
        let tags = picked.map { "<faceid:\($0.id):1>" }.joined()
        return Generation(tuneID: tuneID(for: model), promptPrefix: "\(tags) ", token: nil,
                          label: "\(model.rawValue) + \(picked.count) tunes", supportsResolution: true)
    }

    /// One model + one tune — the common case, kept exactly as before.
    private static func resolveSingle(model: AIModel, tune: AstriaTune) -> Generation {
        if model.composesLoRA {
            // Compose the LoRA on the Flux base — the real "model + tune" combination. Flux rejects
            // prompt[resolution], and the LoRA needs its "<token> <class>" trigger word in the text.
            return Generation(tuneID: tuneID(for: model), promptPrefix: "<lora:\(tune.id):1> ",
                              token: tune.triggerPhrase, label: "\(model.rawValue) + \(tune.label)",
                              supportsResolution: false)
        }
        // A partner model can't run a Flux LoRA — the tune runs on its own base instead. That base
        // accepts the resolution tier unless the tune is itself Flux (which the picker won't offer here).
        return Generation(tuneID: tune.id, promptPrefix: "", token: tune.triggerPhrase,
                          label: tune.label, supportsResolution: !tune.isFluxLoRA)
    }
    static func setTune(_ id: Int, for model: AIModel) {
        UserDefaults.standard.set(id > 0 ? id : model.fallbackTune, forKey: model.tuneKey)
    }
    // Flux tune used for masked outpaint ("Extend with AI"). Editable in Settings.
    private static let fluxKey = "photoBrowser.astriaFluxTune"
    static let defaultFluxTune = 1504944        // Flux1.dev — supports mask_image inpainting
    static var fluxTune: Int {
        let v = UserDefaults.standard.integer(forKey: fluxKey)
        return v > 0 ? v : defaultFluxTune
    }
    static func setFluxTune(_ id: Int) { UserDefaults.standard.set(id > 0 ? id : defaultFluxTune, forKey: fluxKey) }

    // MARK: - Remembered run settings (per flow)

    /// The settings of the last Edit / Create run, so the sheet reopens pre-filled the same way.
    /// `tuneID == 0` means "no tune". Persisted per flow (Edit vs Create) in UserDefaults.
    struct RunSettings: Codable, Sendable {
        var prompt = ""
        var model = ""            // AIModel rawValue
        var tuneIDs: [Int] = []   // selected account tune ids (empty = None)
        var resolution = OutputResolution.k2.rawValue
        var aspect = OutputAspect.original.rawValue
        var count = 1
        var negativeEnabled = false     // the "Negative Prompt" switch under the prompt
        var negativePrompt = ""         // its text (kept even while the switch is off)
        var referencePaths: [String] = []   // reference images picked last time (paths; missing files are dropped on restore)

        init() {}
        init(prompt: String, model: String, tuneIDs: [Int], resolution: String, aspect: String, count: Int,
             negativeEnabled: Bool = false, negativePrompt: String = "", referencePaths: [String] = []) {
            self.prompt = prompt; self.model = model; self.tuneIDs = tuneIDs
            self.resolution = resolution; self.aspect = aspect; self.count = count
            self.negativeEnabled = negativeEnabled; self.negativePrompt = negativePrompt
            self.referencePaths = referencePaths
        }
        // Lenient decoding so an older saved blob (a single `tuneID`, or any missing key) still
        // restores the rest of the settings instead of resetting them all.
        enum CodingKeys: String, CodingKey { case prompt, model, tuneIDs, tuneID, resolution, aspect, count, negativeEnabled, negativePrompt, referencePaths }
        init(from d: Decoder) throws {
            let c = try d.container(keyedBy: CodingKeys.self)
            prompt = (try? c.decode(String.self, forKey: .prompt)) ?? ""
            model = (try? c.decode(String.self, forKey: .model)) ?? ""
            if let ids = try? c.decode([Int].self, forKey: .tuneIDs) { tuneIDs = ids }
            else if let one = try? c.decode(Int.self, forKey: .tuneID), one > 0 { tuneIDs = [one] }
            resolution = (try? c.decode(String.self, forKey: .resolution)) ?? OutputResolution.k2.rawValue
            aspect = (try? c.decode(String.self, forKey: .aspect)) ?? OutputAspect.original.rawValue
            count = (try? c.decode(Int.self, forKey: .count)) ?? 1
            negativeEnabled = (try? c.decode(Bool.self, forKey: .negativeEnabled)) ?? false
            negativePrompt = (try? c.decode(String.self, forKey: .negativePrompt)) ?? ""
            referencePaths = (try? c.decode([String].self, forKey: .referencePaths)) ?? []
        }
        func encode(to e: Encoder) throws {
            var c = e.container(keyedBy: CodingKeys.self)
            try c.encode(prompt, forKey: .prompt)
            try c.encode(model, forKey: .model)
            try c.encode(tuneIDs, forKey: .tuneIDs)
            try c.encode(resolution, forKey: .resolution)
            try c.encode(aspect, forKey: .aspect)
            try c.encode(count, forKey: .count)
            try c.encode(negativeEnabled, forKey: .negativeEnabled)
            try c.encode(negativePrompt, forKey: .negativePrompt)
            try c.encode(referencePaths, forKey: .referencePaths)
        }
    }
    private static func runSettingsKey(create: Bool) -> String {
        create ? "photoBrowser.aiRun.create" : "photoBrowser.aiRun.edit"
    }
    static func lastRunSettings(create: Bool) -> RunSettings {
        adoptSeedream55Once()
        guard let data = UserDefaults.standard.data(forKey: runSettingsKey(create: create)),
              let s = try? JSONDecoder().decode(RunSettings.self, from: data) else { return RunSettings() }
        return s
    }
    static func saveRunSettings(_ s: RunSettings, create: Bool) {
        if let data = try? JSONEncoder().encode(s) {
            UserDefaults.standard.set(data, forKey: runSettingsKey(create: create))
        }
    }

    static func save(apiKey: String, defaultModel: AIModel, prompt: String) {
        let d = UserDefaults.standard
        d.set(apiKey.trimmingCharacters(in: .whitespacesAndNewlines), forKey: keyKey)
        d.set(defaultModel.rawValue, forKey: modelKey)
        d.set(prompt, forKey: promptKey)
    }

    // MARK: - Generation

    /// Creates a prompt against `tune`, polls until Astria finishes, and downloads the result(s).
    /// Works for both **Edit with AI** (pass `imageData` → img2img) and **Create with AI** (pass
    /// `imageData: nil` → text2img). `token` is a fine-tune's subject word (e.g. `ohwx`) for a
    /// user's own account tune — it's prefixed into the prompt when missing so the trained subject
    /// actually appears. `resolutionTier` is "1K"/"2K"/"4K".
    /// `heartbeat(ready, expected)` fires on every poll tick while this process is still waiting on
    /// Astria (how many images exist so far, and how many are expected when known) — the caller
    /// uses it to update progress and keep the "app was suspended mid-generation" alert pushed out.
    /// `references` are extra photos the model should draw on (people, products, styles). Each
    /// becomes (or reuses) an instant faceid reference tune on `tune` and is mentioned at the start
    /// of the prompt as `<faceid:ID:1> image`; the caller caps the count at
    /// `AIModel.maxReferenceImages`. `referenceNote` receives a short user-facing note when any
    /// reference couldn't be prepared (the job then runs without it rather than failing).
    nonisolated static func generate(tune: Int, token: String? = nil, prompt: String, imageData: Data?,
                                     references: [ReferenceImage] = [],
                                     referenceNote: (@Sendable (String) -> Void)? = nil,
                                     count: Int, width: Int?, height: Int?,
                                     aspect: String?, resolutionTier: String?,
                                     onPrompt: (@Sendable (Int) -> Void)? = nil,
                                     heartbeat: (@Sendable (Int, Int?) -> Void)? = nil) async -> Result<[Data], AIError> {
        guard isConfigured else { return .failure(.notConfigured) }
        guard let url = URL(string: "\(base)/tunes/\(tune)/prompts") else { return .failure(.server("Bad endpoint URL.")) }

        var text = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        // `token` is the full trigger phrase (e.g. "ohwx woman") a LoRA/PTI tune requires. Test for
        // its distinctive first word so we prepend the phrase only when the user hasn't already typed
        // the subject — Astria rejects the prompt outright ("must include `ohwx woman`") without it.
        if let token, !token.isEmpty {
            let key = token.split(separator: " ").first.map(String.init) ?? token
            if !text.localizedCaseInsensitiveContains(key) { text = "\(token) \(text)" }
        }
        var usedCachedReferences: [String] = []
        if !references.isEmpty {
            let prepared = await referenceMentions(for: references, baseTune: tune)
            if !prepared.mentions.isEmpty { text = prepared.mentions.joined(separator: " ") + " " + text }
            usedCachedReferences = prepared.cachedKeys
            if prepared.failed > 0 {
                let n = prepared.failed
                referenceNote?("\(n) reference image\(n == 1 ? "" : "s") couldn’t be prepared on Astria and \(n == 1 ? "was" : "were") left out" +
                               (prepared.error.map { " (\($0))." } ?? "."))
            }
        }
        let expected = min(max(count, 1), 8)
        var fields: [String: String] = [
            "prompt[text]": text,
            "prompt[num_images]": String(expected)
        ]
        // A fixed shape (1:1 / 4:5 / 9:16) wins. "Original" resolves to nil, so we derive the nearest
        // supported ratio from the (upright) input's dimensions — which keeps its shape/orientation
        // (Astria's tunes reject "auto" and a blank value defaults to landscape). Create-with-AI
        // always passes a concrete ratio, so it never hits the derive branch.
        if let aspect, !aspect.isEmpty {
            fields["prompt[aspect_ratio]"] = aspect
        } else if let width, let height {
            fields["prompt[aspect_ratio]"] = aspectRatio(width, height)
        }
        // Output size tier (1K/2K/4K) — the documented control that actually lifts a gallery tune to
        // 4K (super_resolution alone left Nano Banana 2 at 2K).
        if let resolutionTier, !resolutionTier.isEmpty {
            fields["prompt[resolution]"] = resolutionTier
        }
        var files: [(name: String, filename: String, mime: String, data: Data)] = []
        if let imageData {
            files.append(("prompt[input_image]", "input.jpg", "image/jpeg", imageData))
        }
        let result = await submit(tune: tune, url: url, fields: fields, files: files, expected: expected,
                                  onPrompt: onPrompt, heartbeat: heartbeat)
        // A rejected prompt that used remembered reference tunes may mean one was deleted on
        // Astria — forget them so the next run creates fresh ones.
        if case .failure(.server) = result, !usedCachedReferences.isEmpty {
            forgetReferenceTunes(keys: usedCachedReferences)
        }
        return result
    }

    // MARK: - Reference tunes

    /// `<faceid:ID:1> NAME` mentions for `refs` on `baseTune`, creating the instant reference tunes
    /// that don't exist yet (cached per photo + base model). A reference that can't be created is
    /// counted in `failed` and left out. `cachedKeys` are the cache entries reused this time.
    private nonisolated static func referenceMentions(for refs: [ReferenceImage], baseTune: Int)
        async -> (mentions: [String], cachedKeys: [String], failed: Int, error: String?) {
        var mentions: [String] = [], cachedKeys: [String] = []
        var failed = 0
        var lastError: String?
        for ref in refs {
            let cacheKey = "\(baseTune)|\(ref.key)"
            if let hit = referenceTuneCache()[cacheKey] {
                let parts = hit.split(separator: "|", maxSplits: 1).map(String.init)
                if parts.count == 2 {
                    mentions.append("<faceid:\(parts[0]):1> \(parts[1])")
                    cachedKeys.append(cacheKey)
                    continue
                }
            }
            switch await createReferenceTune(ref, baseTune: baseTune) {
            case .success(let made):
                mentions.append("<faceid:\(made.id):1> \(made.name)")
                var cache = referenceTuneCache()
                cache[cacheKey] = "\(made.id)|\(made.name)"
                UserDefaults.standard.set(cache, forKey: referenceTunesKey)
            case .failure(let err):
                failed += 1
                if case .server(let m) = err { lastError = m }
            }
        }
        return (mentions, cachedKeys, failed, lastError)
    }

    private nonisolated static func referenceTuneCache() -> [String: String] {
        UserDefaults.standard.dictionary(forKey: referenceTunesKey) as? [String: String] ?? [:]
    }

    private nonisolated static func forgetReferenceTunes(keys: [String]) {
        var cache = referenceTuneCache()
        for k in keys { cache.removeValue(forKey: k) }
        UserDefaults.standard.set(cache, forKey: referenceTunesKey)
    }

    /// Creates one instant faceid reference tune from `ref` on `baseTune` (the request Astria's CLI
    /// makes for `--reference`). Gallery/partner bases are ready at once; if `trained_at` isn't set
    /// yet, waits briefly (≤ 2 min) so the prompt doesn't reference an unready tune.
    private nonisolated static func createReferenceTune(_ ref: ReferenceImage, baseTune: Int)
        async -> Result<(id: Int, name: String), AIError> {
        guard let url = URL(string: "\(base)/tunes") else { return .failure(.server("Bad endpoint URL.")) }
        let fields: [String: String] = [
            "tune[title]": referenceTitlePrefix + ref.title,
            "tune[name]": referenceClassName,
            "tune[model_type]": "faceid",
            "tune[base_tune_id]": String(baseTune)
        ]
        let files = [(name: "tune[images][]", filename: "reference.jpg", mime: "image/jpeg", data: ref.data)]
        let boundary = "PB-\(UUID().uuidString)"
        var req = URLRequest(url: url); req.httpMethod = "POST"; req.timeoutInterval = 120
        applyAPIHeaders(&req)
        req.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        req.httpBody = multipart(fields: fields, files: files, boundary: boundary)
        guard let (data, resp) = try? await apiSession.data(for: req) else { return .failure(.network) }
        guard let http = resp as? HTTPURLResponse, (200...299).contains(http.statusCode) else {
            return .failure(.server(message(from: data)))
        }
        guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let id = intValue(json["id"]) else { return .failure(.badResult) }
        let name = (json["name"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? referenceClassName
        if ((json["trained_at"] as? String) ?? "").isEmpty, !(await waitForReferenceTune(id: id)) {
            return .failure(.server("reference \(id) is still being prepared"))
        }
        return .success((id, name))
    }

    /// Polls a just-created reference tune every 4 s for up to 2 minutes until `trained_at` is set.
    private nonisolated static func waitForReferenceTune(id: Int) async -> Bool {
        guard let url = URL(string: "\(base)/tunes/\(id)") else { return false }
        for _ in 0..<30 {
            try? await Task.sleep(nanoseconds: 4_000_000_000)
            var req = URLRequest(url: url); applyAPIHeaders(&req)
            if let (data, _) = try? await apiSession.data(for: req),
               let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
               let trained = json["trained_at"] as? String, !trained.isEmpty {
                return true
            }
        }
        return false
    }

    /// Masked outpaint via Flux (the "Extend" feature). `imageData` is the original
    /// composited onto the target canvas at the user's chosen position; `maskData`
    /// is white where new scenery should be generated and black over the kept
    /// original. Flux regenerates only the white region, so placement is exact —
    /// this is the real "Generative Expand" behaviour the partner edit models
    /// (Seedream / Nano Banana) can't do because they take no mask.
    nonisolated static func generateOutpaint(prompt: String, imageData: Data, maskData: Data,
                                             width: Int, height: Int) async -> Result<[Data], AIError> {
        guard isConfigured else { return .failure(.notConfigured) }
        let tune = fluxTune
        guard let url = URL(string: "\(base)/tunes/\(tune)/prompts") else { return .failure(.server("Bad endpoint URL.")) }
        let fields: [String: String] = [
            "prompt[text]": prompt,
            "prompt[num_images]": "1",
            "prompt[w]": String((width / 8) * 8),
            "prompt[h]": String((height / 8) * 8),
            "prompt[denoising_strength]": "1.0",
            "prompt[super_resolution]": "true",
            "prompt[hires_fix]": "true"
        ]
        let files: [(name: String, filename: String, mime: String, data: Data)] = [
            ("prompt[input_image]", "input.jpg", "image/jpeg", imageData),
            ("prompt[mask_image]", "mask.png", "image/png", maskData)
        ]
        return await submit(tune: tune, url: url, fields: fields, files: files, expected: 1)
    }

    /// Posts a prompt (multipart), polls until Astria finishes, downloads the image(s). `onPrompt`
    /// fires with the created prompt id the moment Astria accepts it — the caller persists that so a
    /// job can be recovered (re-polled + saved) if the app is killed before generation finishes.
    private nonisolated static func submit(tune: Int, url: URL, fields: [String: String],
                                           files: [(name: String, filename: String, mime: String, data: Data)],
                                           expected: Int,
                                           onPrompt: (@Sendable (Int) -> Void)? = nil,
                                           heartbeat: (@Sendable (Int, Int?) -> Void)? = nil) async -> Result<[Data], AIError> {
        switch await createPrompt(tune: tune, url: url, fields: fields, files: files) {
        case .failure(let err):
            return .failure(err)
        case .success(let id):
            onPrompt?(id)
            return await downloadPromptImages(promptID: id, tune: tune, expected: expected, heartbeat: heartbeat)
        }
    }

    /// Creates the prompt, surviving the two ways the single-shot POST used to lose a job:
    /// * A **transient rejection** (429 / 5xx / Cloudflare 52x, or a connection that never got
    ///   established) — retried with backoff + jitter, honouring `Retry-After`. Safe: Astria never
    ///   saw (or explicitly refused) the request, so a retry can't double-create.
    /// * An **ambiguous** failure (timeout / connection lost *after* the upload may have landed) —
    ///   the prompt may exist server-side with nobody polling it, which is the "Astria has my
    ///   images but the app never got them" case. We reconcile by listing the tune's newest prompts
    ///   and adopting the one with our exact text created since we started; only a *definitive*
    ///   "not there" allows a re-POST, so a job is never created twice.
    private nonisolated static func createPrompt(tune: Int, url: URL, fields: [String: String],
                                                 files: [(name: String, filename: String, mime: String, data: Data)]) async -> Result<Int, AIError> {
        let text = fields["prompt[text]"] ?? ""
        let boundary = "PB-\(UUID().uuidString)"
        let body = multipart(fields: fields, files: files, boundary: boundary)
        let maxAttempts = 4
        for attempt in 1...maxAttempts {
            let startedAt = Date()
            var req = URLRequest(url: url)
            req.httpMethod = "POST"
            req.timeoutInterval = 180        // this leg also uploads the image — headroom for slow links
            applyAPIHeaders(&req)
            req.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
            req.httpBody = body

            let response: (Data, URLResponse)
            do {
                response = try await apiSession.data(for: req)
            } catch {
                if isPreSendFailure(error) {
                    // The request never reached Astria — plain retry.
                    guard attempt < maxAttempts else { return .failure(.network) }
                    await backoff(attempt: attempt, retryAfter: nil)
                    continue
                }
                // Ambiguous: the upload may have completed. Look for the prompt before re-posting.
                switch await findRecentPrompt(tune: tune, text: text, since: startedAt.addingTimeInterval(-30)) {
                case .found(let id): return .success(id)
                case .unavailable:   return .failure(.network)        // can't tell → don't risk a duplicate
                case .notFound:
                    guard attempt < maxAttempts else { return .failure(.network) }
                    await backoff(attempt: attempt, retryAfter: nil)
                    continue
                }
            }
            let (data, resp) = response
            guard let http = resp as? HTTPURLResponse else { return .failure(.network) }
            if (200...299).contains(http.statusCode) {
                guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                      let id = intValue(json["id"]) else { return .failure(.badResult) }
                return .success(id)
            }
            if isTransientStatus(http.statusCode), attempt < maxAttempts {
                await backoff(attempt: attempt, retryAfter: http.value(forHTTPHeaderField: "Retry-After"))
                continue
            }
            return .failure(.server(message(from: data)))
        }
        return .failure(.network)
    }

    /// Outcome of looking for a prompt Astria may have created although we never saw its response.
    private enum PromptLookup { case found(Int), notFound, unavailable }

    /// Newest prompts on `tune` (Astria lists a tune's prompts newest first) → the first whose text
    /// matches ours and was created after `since`. `.unavailable` when the listing itself failed.
    private nonisolated static func findRecentPrompt(tune: Int, text: String, since: Date) async -> PromptLookup {
        guard var comps = URLComponents(string: "\(base)/tunes/\(tune)/prompts") else { return .unavailable }
        comps.queryItems = [URLQueryItem(name: "limit", value: "20")]
        guard let url = comps.url else { return .unavailable }
        var req = URLRequest(url: url); req.timeoutInterval = 30; applyAPIHeaders(&req)
        guard let (data, resp) = try? await apiSession.data(for: req),
              let http = resp as? HTTPURLResponse, (200...299).contains(http.statusCode),
              let arr = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]] else { return .unavailable }
        let wanted = text.trimmingCharacters(in: .whitespacesAndNewlines)
        for p in arr {
            guard let id = intValue(p["id"]),
                  let t = p["text"] as? String,
                  t.trimmingCharacters(in: .whitespacesAndNewlines) == wanted else { continue }
            // Only adopt a prompt created around our attempt — an identical older prompt is a
            // different job (and its images may already have been reviewed).
            if let created = (p["created_at"] as? String).flatMap(parseISODate), created < since { continue }
            return .found(id)
        }
        return .notFound
    }

    /// Errors that mean the request was never transmitted, so a retry can't duplicate anything.
    private nonisolated static func isPreSendFailure(_ error: Error) -> Bool {
        guard let e = error as? URLError else { return false }
        switch e.code {
        case .cannotConnectToHost, .cannotFindHost, .dnsLookupFailed, .notConnectedToInternet,
             .secureConnectionFailed, .serverCertificateUntrusted, .internationalRoamingOff,
             .dataNotAllowed, .callIsActive:
            return true
        default:
            return false
        }
    }

    /// HTTP statuses worth retrying: rate limits, server hiccups, and Cloudflare's origin errors.
    private nonisolated static func isTransientStatus(_ code: Int) -> Bool {
        code == 408 || code == 425 || code == 429 || (500...599).contains(code)
    }

    /// Exponential backoff with jitter (≈2s, 4s, 8s…), or the server's `Retry-After` when given.
    private nonisolated static func backoff(attempt: Int, retryAfter: String?) async {
        var seconds = min(pow(2.0, Double(attempt)), 30) * Double.random(in: 0.75...1.25)
        if let retryAfter, let s = Double(retryAfter.trimmingCharacters(in: .whitespaces)), s > 0 {
            seconds = min(s, 60)
        }
        try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
    }

    /// What one poll of a prompt told us.
    private struct PromptState: Sendable {
        var urls: [URL]          // result images so far (Astria fills `images` progressively)
        var expected: Int?       // `num_images` on the prompt, when Astria reports it
        var error: String?       // a prompt-level failure Astria reported (moderation etc.)
    }

    /// One GET of the prompt. Any non-terminal answer (4xx/5xx, a just-created 404, a Cloudflare
    /// challenge, a parse miss) returns nil and the loop simply tries again next tick.
    private nonisolated static func fetchPromptState(promptID: Int, tune: Int) async -> PromptState? {
        guard let url = URL(string: "\(base)/tunes/\(tune)/prompts/\(promptID)") else { return nil }
        var req = URLRequest(url: url)
        req.timeoutInterval = 25          // a hung poll must not stall the loop for a whole minute
        applyAPIHeaders(&req)
        guard let (data, resp) = try? await apiSession.data(for: req) else { return nil }
        if let http = resp as? HTTPURLResponse, !(200...299).contains(http.statusCode) { return nil }
        guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        var urls: [URL] = []
        if let images = json["images"] as? [String] {
            urls = images.compactMap { URL(string: $0) }
        } else if let images = json["images"] as? [[String: Any]] {
            urls = images.compactMap { ($0["url"] as? String).flatMap { URL(string: $0) } }
        }
        return PromptState(urls: urls, expected: intValue(json["num_images"]), error: promptFailure(json))
    }

    /// What stopped a prompt, or nil while nothing has. Astria documents no failure field: `error` is the one
    /// it has been seen to fill, and a prompt its moderation stopped shows "moderated" in Astria's own pages
    /// with no documented place in the JSON — so any value saying so (outside the prompt's own words), or a
    /// true flag whose name does, ends the wait at once instead of polling ~25 minutes for nothing.
    /// Photo Browser for Mac's `astria.prompt_failure` is the same rule — keep the two in step.
    nonisolated static func promptFailure(_ json: [String: Any]) -> String? {
        for key in ["error", "error_message", "failure_reason"] {
            if let e = json[key] as? String, !e.trimmingCharacters(in: .whitespaces).isEmpty { return e }
        }
        let prose: Set<String> = ["text", "negative_prompt", "prompt", "url", "callback", "title", "name", "images",
                                  "input_image", "orig_images", "video_prompt"]
        let words = ["moderat", "nsfw", "flagged", "censor", "blocked"]
        func look(_ d: [String: Any], _ depth: Int) -> String? {
            for (k, v) in d {
                let key = k.lowercased()
                if prose.contains(key) { continue }
                // A real JSON `true` only — an NSNumber 1 (a count, a level) also bridges to Bool.
                if let n = v as? NSNumber, CFGetTypeID(n) == CFBooleanGetTypeID(), n.boolValue,
                   words.contains(where: { key.contains($0) }) {
                    return "Astria’s moderation stopped it (\(k))"
                }
                if let s = v as? String, words.contains(where: { s.lowercased().contains($0) }) {
                    return "Astria’s moderation stopped it (\(k): \(s.prefix(120)))"
                }
                if let sub = v as? [String: Any], depth < 2, let hit = look(sub, depth + 1) { return hit }
            }
            return nil
        }
        return look(json, 0)
    }

    /// Polls a created prompt to completion and downloads its image(s). Split out from `submit` so a
    /// recovered job (app killed mid-generation) can re-enter here with just the prompt id — Astria
    /// keeps the finished result server-side, so it's still fetchable later.
    ///
    /// Why this is shaped the way it is (each point was a real symptom):
    /// * Astria fills a prompt's `images` **progressively** — a 4-image job shows 1, then 2, … so
    ///   "first non-empty array wins" returned partial batches. Now we wait for `expected`
    ///   (`num_images`, from the request or the prompt itself), only accepting fewer once the list
    ///   has stopped growing for a good while.
    /// * Each image is downloaded **the moment its URL appears**, overlapping downloads with the
    ///   rest of the generation — a multi-image 4K batch is ready to review much sooner.
    /// * Downloads **retry** and are validated as decodable images; a single dropped connection
    ///   (typically the app being suspended mid-fetch) no longer silently loses a result.
    /// * The budget is counted in **polls, not wall-clock**, so a suspended app resumes where it
    ///   left off instead of "timing out" on return. ~25 minutes of active polling — Seedream 5.0
    ///   Pro at 4K × 8 images can run well past the old 6.5-minute cap.
    private nonisolated static func downloadPromptImages(promptID: Int, tune: Int, expected: Int?,
                                                         maxTicks: Int = 320,     // ≈25 min active at the adaptive cadence below
                                                         heartbeat: (@Sendable (Int, Int?) -> Void)? = nil) async -> Result<[Data], AIError> {
        let stableTicks = 20               // no growth for this many polls → accept what we have
        var known: [URL] = []
        var want = expected
        var terminalError: String?
        let slots: [Int: Data] = await withTaskGroup(of: (Int, Data?).self, returning: [Int: Data].self) { group in
            var tick = 0
            var lastGrowth = 0
            while tick < maxTicks, !Task.isCancelled {
                // Fast at first (most edits land in under a minute), easing off for long jobs so
                // the API isn't hammered for the whole run.
                let delay: UInt64 = tick < 15 ? 2 : (tick < 60 ? 4 : 6)
                try? await Task.sleep(nanoseconds: delay * 1_000_000_000)
                tick += 1
                heartbeat?(known.count, want)
                guard let state = await fetchPromptState(promptID: promptID, tune: tune) else { continue }
                if want == nil, let e = state.expected, e > 0 { want = e }
                if state.urls.count > known.count {
                    for i in known.count..<state.urls.count {
                        let u = state.urls[i]
                        group.addTask {
                            let d = await downloadImage(u)
                            return (i, d)
                        }
                    }
                    known = state.urls
                    lastGrowth = tick
                }
                if let want, known.count >= want { break }
                if !known.isEmpty, tick - lastGrowth >= stableTicks { break }
                if known.isEmpty, let err = state.error { terminalError = err; break }
            }
            var out: [Int: Data] = [:]
            for await (i, d) in group { if let d { out[i] = d } }
            // Second sweep for anything still missing, with URLs re-read from the prompt: a result
            // URL is signed and can expire (a 403 the first pass rightly treats as definitive), and
            // a fetch cut short by suspension may have exhausted its retries while offline. One
            // more pass against fresh URLs turns most "3 of 4" batches into 4 of 4.
            if out.count < known.count, !Task.isCancelled {
                let fresh = await fetchPromptState(promptID: promptID, tune: tune)?.urls ?? []
                let urls = fresh.count >= known.count ? fresh : known
                for i in 0..<known.count where out[i] == nil {
                    let u = urls[i]
                    group.addTask {
                        let d = await downloadImage(u, attempts: 2)
                        return (i, d)
                    }
                }
                for await (i, d) in group { if let d { out[i] = d } }
            }
            return out
        }
        if slots.isEmpty {
            if let terminalError { return .failure(.generationFailed(terminalError)) }
            return .failure(known.isEmpty ? .timedOut : .network)
        }
        return .success(slots.keys.sorted().compactMap { slots[$0] })
    }

    /// Fetches one result image, retrying transient failures (≈1.5s, 3s, 6s). Only a 2xx body that
    /// ImageIO can actually open counts — an expired/re-signed result URL can answer with an error
    /// page, and a fetch cut short by app suspension yields a truncated file; neither may be saved
    /// as a "result".
    nonisolated static func downloadImage(_ url: URL, attempts: Int = 3) async -> Data? {
        for attempt in 0..<max(1, attempts) {
            if attempt > 0 {
                let seconds = 1.5 * pow(2.0, Double(attempt - 1))
                try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
            }
            var req = URLRequest(url: url)
            req.setValue("PhotoBrowser/1.0 (iOS; Astria client)", forHTTPHeaderField: "User-Agent")
            guard let (d, r) = try? await downloadSession.data(for: req), !d.isEmpty else { continue }
            if let http = r as? HTTPURLResponse {
                if isTransientStatus(http.statusCode) { continue }
                if !(200...299).contains(http.statusCode) { return nil }   // definitive (403/404) — retrying won't help
            }
            guard let src = CGImageSourceCreateWithData(d as CFData, nil),
                  CGImageSourceGetCount(src) > 0, CGImageSourceGetStatus(src) == .statusComplete else { continue }
            return d
        }
        return nil
    }

    /// Recover a previously-created prompt: poll for its images + download. Used to finish a job whose
    /// app was suspended or killed while Astria was still generating. `expected` is the requested
    /// image count when known (older records don't carry it; the prompt's own `num_images` fills in).
    /// `maxTicks` bounds the poll: a recovery pass passes a small budget so a prompt that isn't done
    /// is handed back quickly (checked again later) instead of being watched for 25 minutes.
    nonisolated static func resumePrompt(promptID: Int, tune: Int, expected: Int? = nil, maxTicks: Int = 320,
                                         heartbeat: (@Sendable (Int, Int?) -> Void)? = nil) async -> Result<[Data], AIError> {
        await downloadPromptImages(promptID: promptID, tune: tune, expected: expected, maxTicks: maxTicks, heartbeat: heartbeat)
    }

    // MARK: - Past generations (the Astria.ai Browser)

    /// One past generation on the account: the prompt and every image Astria produced for it.
    struct AstriaPrompt: Identifiable, Sendable, Hashable {
        let id: Int
        let text: String
        let tuneID: Int?
        let createdAt: Date?
        let images: [URL]
        let numImages: Int?
        /// What each of `images` is, side by side with it: "video", "image", or "" when neither what Astria says
        /// of it nor its address tells. (**Astria lists everything a prompt made in `images`** — a video prompt's
        /// video is there, and can have a picture beside it.)
        var kinds: [String] = []
    }

    /// "video" / "image" / "": an entry's kind by its stated type when it has one, else by its address's ending.
    nonisolated static func mediaKind(of url: URL, stated: String?) -> String {
        if let t = stated?.lowercased() {
            if t.hasPrefix("video/") { return "video" }
            if t.hasPrefix("image/") { return "image" }
        }
        let ext = url.pathExtension.lowercased()
        if ["mp4", "mov", "m4v", "webm", "mkv"].contains(ext) { return "video" }
        if ["jpg", "jpeg", "png", "webp", "gif", "heic", "avif"].contains(ext) { return "image" }
        return ""
    }

    /// What a file is by its first bytes: "mp4" / "mov" for a video an iPhone opens, "webm", or nil for
    /// anything else (a picture, a page). A download is named for what it is, not for what it was called.
    nonisolated static func videoEnding(ofFileAt url: URL) -> String? {
        guard let handle = try? FileHandle(forReadingFrom: url) else { return nil }
        defer { try? handle.close() }
        return videoEnding(ofLeading: [UInt8]((try? handle.read(upToCount: 16)) ?? Data()))
    }

    /// The same, from a file's first bytes (twelve at least). An `ftyp` file is a video unless its brand says
    /// it is a picture or a sound (HEIC, AVIF, M4A share the container).
    nonisolated static func videoEnding(ofLeading b: [UInt8]) -> String? {
        guard b.count >= 12 else { return nil }
        if b[4] == 0x66, b[5] == 0x74, b[6] == 0x79, b[7] == 0x70 {                    // "ftyp"
            let brand = (String(bytes: b[8..<12], encoding: .ascii) ?? "").lowercased()
            if ["heic", "heix", "hevc", "hevx", "heim", "heis", "mif1", "msf1", "avif", "avis", "m4a ", "m4b ", "m4p "].contains(brand) { return nil }
            return brand.hasPrefix("qt") ? "mov" : "mp4"
        }
        if b[0] == 0x1A, b[1] == 0x45, b[2] == 0xDF, b[3] == 0xA3 { return "webm" }
        let box = String(bytes: b[4..<8], encoding: .ascii) ?? ""
        return ["moov", "mdat", "wide", "free", "skip"].contains(box) ? "mov" : nil
    }

    /// The first bytes of what is at `url` — asked for as a range, read off the stream, and the transfer
    /// stopped there, so a video is never fetched just to learn that it is one. nil: it couldn't be asked.
    nonisolated static func leadingBytes(of url: URL, count: Int = 16) async -> [UInt8]? {
        var req = URLRequest(url: url)
        req.timeoutInterval = 30
        req.setValue("PhotoBrowser/1.0 (iOS; Astria client)", forHTTPHeaderField: "User-Agent")
        req.setValue("bytes=0-\(max(12, count) - 1)", forHTTPHeaderField: "Range")
        guard let (stream, response) = try? await downloadSession.bytes(for: req) else { return nil }
        defer { stream.task.cancel() }
        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) { return nil }
        var head: [UInt8] = []
        do {
            for try await byte in stream {
                head.append(byte)
                if head.count >= max(12, count) { break }
            }
        } catch { return nil }
        return head
    }

    /// A result **video**, downloaded whole to a temporary file named for what it is (nil: it couldn't be
    /// fetched, or what came isn't a video). Streamed to disk — a video is not held in memory. Read-only over
    /// the network, like every fetch of a result.
    nonisolated static func downloadVideo(_ url: URL, attempts: Int = 3) async -> URL? {
        let fm = FileManager.default
        for attempt in 0..<max(1, attempts) {
            if attempt > 0 {
                let seconds = 1.5 * pow(2.0, Double(attempt - 1))
                try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
            }
            var req = URLRequest(url: url)
            req.setValue("PhotoBrowser/1.0 (iOS; Astria client)", forHTTPHeaderField: "User-Agent")
            guard let (file, response) = try? await downloadSession.download(for: req) else { continue }
            if let http = response as? HTTPURLResponse {
                if isTransientStatus(http.statusCode) { try? fm.removeItem(at: file); continue }
                if !(200...299).contains(http.statusCode) { try? fm.removeItem(at: file); return nil }
            }
            guard let ending = videoEnding(ofFileAt: file) else { try? fm.removeItem(at: file); return nil }
            let dir = fm.temporaryDirectory.appendingPathComponent("astria-videos", isDirectory: true)
            try? fm.createDirectory(at: dir, withIntermediateDirectories: true)
            let kept = dir.appendingPathComponent(UUID().uuidString + "." + ending)
            guard (try? fm.moveItem(at: file, to: kept)) != nil else { try? fm.removeItem(at: file); return nil }
            return kept
        }
        return nil
    }

    /// Puts a downloaded video into `folder` under a name made from its prompt, through the drive writer
    /// (never over a file that is there). Returns where it is, or nil.
    nonisolated static func placeVideo(_ temp: URL, in folder: URL, prompt: String?) -> URL? {
        let trimmed = (prompt ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let base = sanitizeName(trimmed.isEmpty ? "AI Video" : String(trimmed.prefix(40)))
        do {
            try DriveWriter.createDirectory(at: folder)
            let dest = FileActions.uniqueDestination(for: base + "." + temp.pathExtension, in: folder)
            try DriveWriter.moveItem(at: temp, to: dest)
            DriveWriter.fullSyncFileAndParent(dest)
            return dest
        } catch {
            try? FileManager.default.removeItem(at: temp)
            return nil
        }
    }

    /// Every prompt on the account, newest first, for the Astria.ai Browser. Astria's cross-tune
    /// listing (`/prompts`, offset-paginated) is tried first; if it's unavailable, the same listing
    /// is assembled per tune (the gallery models the app uses + the account's own tunes) — slower,
    /// but it never leaves the browser empty because one endpoint changed. Read-only.
    nonisolated static func listPrompts(maxPages: Int = 12, pageSize: Int = 50) async -> [AstriaPrompt] {
        guard isConfigured else { return [] }
        var out = await promptPages(path: "/prompts", maxPages: maxPages, pageSize: pageSize)
        if out == nil {
            // The tune-id settings are main-actor state; read them there.
            var ids: [Int] = await MainActor.run { AIModel.allCases.map { tuneID(for: $0) } + [fluxTune] }
            for t in await listTunes() { ids.append(t.id) }
            var merged: [AstriaPrompt] = []
            for id in Array(Set(ids)) {
                merged += await promptPages(path: "/tunes/\(id)/prompts", maxPages: 4, pageSize: pageSize) ?? []
            }
            out = merged
        }
        var seen = Set<Int>()
        let unique = (out ?? []).filter { seen.insert($0.id).inserted }
        return unique.sorted {
            switch ($0.createdAt, $1.createdAt) {
            case let (a?, b?): return a > b
            default:           return $0.id > $1.id
            }
        }
    }

    /// Offset-paginated prompt listing. nil when the first page can't be fetched at all (the caller
    /// falls back); a later page failing just ends the listing with what's been read.
    private nonisolated static func promptPages(path: String, maxPages: Int, pageSize: Int) async -> [AstriaPrompt]? {
        var out: [AstriaPrompt] = []
        var seen = Set<Int>()
        for page in 0..<maxPages {
            guard var comps = URLComponents(string: "\(base)\(path)") else { return page == 0 ? nil : out }
            comps.queryItems = [URLQueryItem(name: "limit", value: String(pageSize)),
                                URLQueryItem(name: "offset", value: String(out.count))]
            guard let url = comps.url else { return page == 0 ? nil : out }
            var req = URLRequest(url: url); req.timeoutInterval = 40; applyAPIHeaders(&req)
            guard let (data, resp) = try? await apiSession.data(for: req),
                  let http = resp as? HTTPURLResponse, (200...299).contains(http.statusCode),
                  let arr = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]] else {
                return page == 0 ? nil : out
            }
            let fresh = arr.compactMap(astriaPrompt).filter { seen.insert($0.id).inserted }
            guard !fresh.isEmpty else { break }            // empty page, or the server ignored offset
            out += fresh
            if arr.count < pageSize { break }              // short page → last one
        }
        return out
    }

    private nonisolated static func astriaPrompt(from p: [String: Any]) -> AstriaPrompt? {
        guard let id = intValue(p["id"]) else { return nil }
        var urls: [URL] = []
        var kinds: [String] = []
        // (Strings, or objects with a `url` — and sometimes a type; either, entry by entry.)
        for entry in (p["images"] as? [Any]) ?? [] {
            if let s = entry as? String, let url = URL(string: s) {
                urls.append(url); kinds.append(mediaKind(of: url, stated: nil))
            } else if let o = entry as? [String: Any], let s = o["url"] as? String, let url = URL(string: s) {
                urls.append(url); kinds.append(mediaKind(of: url, stated: (o["content_type"] as? String) ?? (o["mime_type"] as? String)))
            }
        }
        // (A video prompt's words are in `video_prompt`; its `text` can be empty.)
        let words = (p["text"] as? String) ?? ""
        return AstriaPrompt(id: id,
                            text: words.isEmpty ? ((p["video_prompt"] as? String) ?? "") : words,
                            tuneID: intValue(p["tune_id"]),
                            createdAt: (p["created_at"] as? String).flatMap(parseISODate),
                            images: urls,
                            numImages: intValue(p["num_images"]),
                            kinds: kinds)
    }

    /// A readable name for the tune a past prompt ran on: a built-in model, one of the account's
    /// tunes, or the bare id.
    static func modelName(forTune id: Int?, tunes: [AstriaTune]) -> String {
        guard let id else { return "Astria" }
        if let m = AIModel.allCases.first(where: { tuneID(for: $0) == id }) { return m.rawValue }
        if let t = tunes.first(where: { $0.id == id }) { return t.label }
        return "Tune \(id)"
    }

    /// Astria timestamps are ISO-8601, with or without fractional seconds.
    private nonisolated static func parseISODate(_ s: String) -> Date? {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let d = f.date(from: s) { return d }
        f.formatOptions = [.withInternetDateTime]
        return f.date(from: s)
    }

    // MARK: - Tunes (the account's own fine-tunes)

    /// One of the user's Astria tunes, for the picker in Edit/Create with AI.
    struct AstriaTune: Identifiable, Sendable, Hashable {
        let id: Int
        let title: String
        let name: String        // class descriptor (woman / man / style / object…)
        let branch: String      // flux1 / sdxl1 / …
        let modelType: String   // lora / pti / faceid / checkpoint
        let token: String       // subject word to include in prompts (e.g. ohwx)
        let ready: Bool         // finished training (trained_at present)
        var baseTuneID: Int? = nil   // base_tune_id it was trained on (partner tunes → the partner id)
        var label: String {
            let t = title.trimmingCharacters(in: .whitespacesAndNewlines)
            let base = t.isEmpty ? name : t
            return base.isEmpty ? "Tune \(id)" : base
        }
        /// A Flux LoRA — the only kind that composes onto the Flux base as `<lora:…>`.
        var isFluxLoRA: Bool { branch == "flux1" }
        /// The trigger phrase Astria requires in the prompt for a LoRA/PTI tune with a subject word
        /// (e.g. `ohwx woman`). FaceID tunes have no token, so this is nil for them.
        var triggerPhrase: String? {
            let tok = token.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !tok.isEmpty else { return nil }
            let cls = name.trimmingCharacters(in: .whitespacesAndNewlines)
            return cls.isEmpty ? tok : "\(tok) \(cls)"
        }
    }

    /// The account tunes that can actually be used with `model`, so the Tune picker never offers an
    /// impossible pair (a Flux LoRA can't run on Seedream/Nano, and vice-versa). Flux shows its
    /// LoRAs; a partner model shows the tunes trained on that partner (matched by `base_tune_id`
    /// when known, otherwise any non-Flux tune — those run on their own embedded base regardless of
    /// which partner is picked, so no invalid request results).
    static func tunes(_ all: [AstriaTune], compatibleWith model: AIModel) -> [AstriaTune] {
        if model.composesLoRA { return all.filter { $0.isFluxLoRA } }
        let partnerID = tuneID(for: model)
        return all.filter { t in
            guard !t.isFluxLoRA else { return false }          // Flux LoRAs never run on a partner base
            if let base = t.baseTuneID { return base == partnerID }
            return true                                         // base unknown → safe to offer
        }
    }

    /// Lists the account's own tunes, newest first, following keyset pagination a few pages deep.
    nonisolated static func listTunes(limit: Int = 100, maxPages: Int = 4) async -> [AstriaTune] {
        guard isConfigured else { return [] }
        var out: [AstriaTune] = []
        var beforeID: Int?
        for _ in 0..<maxPages {
            var comps = URLComponents(string: "\(base)/tunes")!
            var q = [URLQueryItem(name: "limit", value: String(limit))]
            if let beforeID { q.append(URLQueryItem(name: "before_id", value: String(beforeID))) }
            comps.queryItems = q
            guard let url = comps.url else { break }
            var req = URLRequest(url: url); applyAPIHeaders(&req)
            guard let (data, resp) = try? await apiSession.data(for: req),
                  let http = resp as? HTTPURLResponse, (200...299).contains(http.statusCode),
                  let arr = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]], !arr.isEmpty else { break }
            for t in arr { if let tune = astriaTune(from: t) { out.append(tune) } }
            guard arr.count == limit, let last = out.last?.id else { break }   // full page → maybe more
            beforeID = last
        }
        return out
    }

    private nonisolated static func astriaTune(from t: [String: Any]) -> AstriaTune? {
        guard let id = intValue(t["id"]) else { return nil }
        return AstriaTune(id: id,
                          title: (t["title"] as? String) ?? "",
                          name: (t["name"] as? String) ?? "",
                          branch: (t["branch"] as? String) ?? "",
                          modelType: (t["model_type"] as? String) ?? "",
                          token: (t["token"] as? String) ?? "",
                          ready: (t["trained_at"] as? String).map { !$0.isEmpty } ?? false,
                          baseTuneID: intValue(t["base_tune_id"]))
    }

    /// The base tune a new LoRA trains on (Flux). Reuses the editable Flux tune setting.
    static var trainingBaseTune: Int { fluxTune }

    /// Starts training a new tune from `images` on the chosen base model. Returns the new tune id
    /// immediately (training runs async on Astria — poll `waitForTune`). `name` is the class
    /// (woman/man/style), `token` the subject word used in prompts.
    ///
    /// The base can be a raw branch (Flux/SDXL/SD1.5) OR an existing gallery tune — including the
    /// partner models (Nano Banana 2, Seedream 5.0 Pro). For a partner/gallery base, pass its
    /// `baseTuneID` and leave `branch` nil so Astria inherits the branch from that base tune.
    nonisolated static func createTune(title: String, name: String, token: String, branch: String?,
                                       baseTuneID: Int?, modelType: String, images: [Data]) async -> Result<Int, AIError> {
        guard isConfigured else { return .failure(.notConfigured) }
        guard !images.isEmpty else { return .failure(.badImage) }
        guard let url = URL(string: "\(base)/tunes") else { return .failure(.server("Bad endpoint URL.")) }
        var fields: [String: String] = [
            "tune[title]": title, "tune[name]": name,
            "tune[model_type]": modelType     // faceid for partner bases; lora for Flux/SD (ignored→PTI on SDXL)
        ]
        if let branch, !branch.isEmpty { fields["tune[branch]"] = branch }   // else inherit from the base tune
        if let baseTuneID { fields["tune[base_tune_id]"] = String(baseTuneID) }
        // FaceID tunes reject a custom token ("not allowed for FaceID") — only send one otherwise.
        if modelType != "faceid", !token.isEmpty { fields["tune[token]"] = token }
        let files = images.enumerated().map {
            (name: "tune[images][]", filename: "img\($0.offset).jpg", mime: "image/jpeg", data: $0.element)
        }
        let boundary = "PB-\(UUID().uuidString)"
        var req = URLRequest(url: url); req.httpMethod = "POST"; req.timeoutInterval = 300
        applyAPIHeaders(&req)
        req.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        req.httpBody = multipart(fields: fields, files: files, boundary: boundary)
        guard let (data, resp) = try? await apiSession.data(for: req) else { return .failure(.network) }
        guard let http = resp as? HTTPURLResponse, (200...299).contains(http.statusCode) else {
            return .failure(.server(message(from: data)))
        }
        guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let id = intValue(json["id"]) else { return .failure(.badResult) }
        return .success(id)
    }

    /// Polls a tune until `trained_at` is set (finished training). Returns false if it's still
    /// training when the bounded wait gives up (the tune still exists and finishes on Astria's side).
    nonisolated static func waitForTune(id: Int, minutes: Int = 30) async -> Bool {
        guard let url = URL(string: "\(base)/tunes/\(id)") else { return false }
        for _ in 0..<max(1, minutes * 6) {          // every 10s
            try? await Task.sleep(nanoseconds: 10_000_000_000)
            var req = URLRequest(url: url); applyAPIHeaders(&req)
            if let (data, _) = try? await apiSession.data(for: req),
               let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
               let trained = json["trained_at"] as? String, !trained.isEmpty {
                return true
            }
        }
        return false
    }

    // MARK: - Preparing input + saving results

    /// A photo as an upload JPEG (long side <= `maxPixel`), with its pixel size.
    ///
    /// Rendered as a **tone-mapped SDR sRGB** JPEG. HDR photos otherwise upload with their
    /// HDR gain baked in (the `CGImageSource` thumbnail applies the gain map on modern iOS),
    /// so Astria — which treats the input as ordinary SDR — returns washed-out, over-exposed
    /// results. `CIImage(contentsOf:)` loads the **base SDR image** (gain map *not* applied)
    /// for gain-map HEICs; clamping the extended range then handles PQ/HLG too, and encoding
    /// in sRGB gives a file any service interprets correctly.
    nonisolated static func uploadJPEG(of url: URL, maxPixel: CGFloat) -> (data: Data, width: Int, height: Int)? {
        // Load the base SDR image (gain map not applied — see below) WITH the EXIF orientation baked
        // in, so a portrait photo uploads upright rather than sideways. `.applyOrientationProperty`
        // applies the orientation exactly once, deterministically — the previous manual
        // `oriented(forExifOrientation:)` mis-handled iPhone HEICs (the orientation, a CFNumber, did
        // not reliably cast to `UInt32`, so it was skipped and portrait photos reached Astria on
        // their side; and where it did fire it could double-apply). This is the actual cause of the
        // sideways uploads (the aspect-ratio derivation only matters once the input is upright).
        guard var ci = CIImage(contentsOf: url, options: [.applyOrientationProperty: true]) else {
            return uploadJPEGViaThumbnail(of: url, maxPixel: maxPixel)
        }
        let long = max(ci.extent.width, ci.extent.height)
        if long > maxPixel, long > 0 {
            let s = maxPixel / long
            ci = ci.transformed(by: CGAffineTransform(scaleX: s, y: s))
        }
        // Tone-map ONLY genuine HDR headroom. An ordinary SDR photo — including the SDR base of
        // a gain-map HEIC, which is what `CIImage(contentsOf:)` gives us — already sits in [0,1];
        // running the rolloff on it just lowers the white point and washes it out (the bug on
        // HEIC uploads). So: measure the peak, and only extended-range images (peak > 1) get the
        // gentle highlight rolloff; everything else is just clamped and left alone.
        let peak = peakValue(ci)
        if peak > 1.02, let rolled = softClip(ci, peak: peak) {
            ci = rolled.cropped(to: ci.extent)
        } else {
            ci = ci.applyingFilter("CIColorClamp").cropped(to: ci.extent)
        }
        guard !ci.extent.isInfinite, !ci.extent.isNull else { return uploadJPEGViaThumbnail(of: url, maxPixel: maxPixel) }
        let space = CGColorSpace(name: CGColorSpace.sRGB) ?? CGColorSpaceCreateDeviceRGB()
        let opts: [CIImageRepresentationOption: Any] = [
            CIImageRepresentationOption(rawValue: kCGImageDestinationLossyCompressionQuality as String): 0.92]
        guard let data = PhotoEditorIO.context.jpegRepresentation(of: ci, colorSpace: space, options: opts) else {
            return uploadJPEGViaThumbnail(of: url, maxPixel: maxPixel)
        }
        return (data, Int(ci.extent.width.rounded()), Int(ci.extent.height.rounded()))
    }

    /// Fallback upload encoder (used if the CoreImage path can't load the file): the prior
    /// thumbnail-based route. Doesn't tone-map HDR, but keeps uploads working.
    private nonisolated static func uploadJPEGViaThumbnail(of url: URL, maxPixel: CGFloat) -> (data: Data, width: Int, height: Int)? {
        guard let src = CGImageSourceCreateWithURL(url as CFURL, nil) else { return nil }
        let opts: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceShouldCacheImmediately: true,
            kCGImageSourceThumbnailMaxPixelSize: maxPixel
        ]
        guard let cg = CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary) else { return nil }
        return uploadJPEG(of: cg, maxPixel: maxPixel)
    }

    nonisolated static func uploadJPEG(of cg: CGImage, maxPixel: CGFloat) -> (data: Data, width: Int, height: Int)? {
        let capped = downscale(cg, maxLongSide: maxPixel)
        guard let data = UIImage(cgImage: capped).jpegData(compressionQuality: 0.92) else { return nil }
        return (data, capped.width, capped.height)
    }

    /// PNG of a (mask) image, downscaled so its long side <= `maxPixel` (kept in
    /// lock-step with the matching input JPEG).
    nonisolated static func pngData(of cg: CGImage, maxPixel: CGFloat) -> Data? {
        UIImage(cgImage: downscale(cg, maxLongSide: maxPixel)).pngData()
    }

    private nonisolated static func downscale(_ cg: CGImage, maxLongSide: CGFloat) -> CGImage {
        let long = CGFloat(max(cg.width, cg.height))
        guard long > maxLongSide else { return cg }
        let s = maxLongSide / long
        let w = Int((CGFloat(cg.width) * s).rounded()), h = Int((CGFloat(cg.height) * s).rounded())
        guard let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                                  space: cg.colorSpace ?? CGColorSpaceCreateDeviceRGB(),
                                  bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return cg }
        ctx.interpolationQuality = .high
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        return ctx.makeImage() ?? cg
    }

    /// Saves a generated image into an "AI" subfolder beside `original`, carrying the
    /// original's EXIF/GPS and forcing its capture date (EXIF + the file's own date)
    /// so it sorts correctly. Tags it AI-generated. Returns the new URL.
    nonisolated static func saveToAIFolder(_ data: Data, basedOn original: URL,
                                           model: String? = nil, prompt: String? = nil) async -> URL? {
        guard let resultSrc = CGImageSourceCreateWithData(data as CFData, nil),
              var resultCG = CGImageSourceCreateImageAtIndex(resultSrc, 0, nil) else { return nil }
        // Astria can hand back a JPEG whose pixels are rotated with an EXIF orientation flag (its web
        // UI applies that flag, so it looks upright). `CGImageSourceCreateImageAtIndex` gives the RAW
        // pixels — so forcing orientation=1 below without baking the flag in saved the photo sideways.
        // Read the result's own orientation and bake it into upright pixels here.
        let resultOrientation = (CGImageSourceCopyPropertiesAtIndex(resultSrc, 0, nil) as? [CFString: Any])
            .flatMap { ($0[kCGImagePropertyOrientation] as? NSNumber)?.int32Value } ?? 1
        if resultOrientation != 1 {
            let ci = CIImage(cgImage: resultCG).oriented(forExifOrientation: resultOrientation)
            if let baked = PhotoEditorIO.context.createCGImage(ci, from: ci.extent) { resultCG = baked }
        }
        guard let aiDir = aiFolder(in: original.deletingLastPathComponent()) else { return nil }

        var props: [CFString: Any] = [:]
        if let src = CGImageSourceCreateWithURL(original as CFURL, nil) {
            props = (CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [CFString: Any]) ?? [:]
        }
        let captureDate = exifDate(from: props)
            ?? (try? original.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate
        if let captureDate {
            let f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX")
            f.dateFormat = "yyyy:MM:dd HH:mm:ss"; f.timeZone = .current
            let stamp = f.string(from: captureDate)
            var exif = (props[kCGImagePropertyExifDictionary] as? [CFString: Any]) ?? [:]
            exif[kCGImagePropertyExifDateTimeOriginal] = stamp
            exif[kCGImagePropertyExifDateTimeDigitized] = stamp
            props[kCGImagePropertyExifDictionary] = exif
            var tiff = (props[kCGImagePropertyTIFFDictionary] as? [CFString: Any]) ?? [:]
            tiff[kCGImagePropertyTIFFDateTime] = stamp
            props[kCGImagePropertyTIFFDictionary] = tiff
        }
        // Embed the model + prompt so the provenance travels with the file (readable by
        // any EXIF viewer, and re-derivable if the app's side store is ever lost). The
        // UserComment carries the prompt; the Software tag names the model.
        let trimmedPrompt = (prompt ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        var exifBlob = (props[kCGImagePropertyExifDictionary] as? [CFString: Any]) ?? [:]
        exifBlob[kCGImagePropertyExifUserComment] = trimmedPrompt.isEmpty
            ? "AI-generated" : "AI-generated · Prompt: \(trimmedPrompt)"
        props[kCGImagePropertyExifDictionary] = exifBlob
        var tiffBlob = (props[kCGImagePropertyTIFFDictionary] as? [CFString: Any]) ?? [:]
        tiffBlob[kCGImagePropertyTIFFSoftware] = (model?.isEmpty == false)
            ? "PhotoBrowser AI — \(model!)" : "PhotoBrowser AI"
        props[kCGImagePropertyTIFFDictionary] = tiffBlob
        props[kCGImagePropertyOrientation] = 1
        props[kCGImagePropertyPixelWidth] = resultCG.width
        props[kCGImagePropertyPixelHeight] = resultCG.height

        // Encode in memory, then let `DriveWriter` place it: serialized against every other drive
        // write, temp → fsync → rename, name chosen inside the actor, dates stamped before the rename.
        // Writing straight to the final path with ImageIO (the old way) left a half-written entry in a
        // freshly created "AI" folder whenever the app was suspended or the drive pulled mid-write —
        // the exFAT "unexpected directory entry" / "zero-length directory" repairs.
        guard let jpeg = encodeJPEG(resultCG, properties: props) else { return nil }
        // exFAT names max out at 255 UTF-16 units; leave room for " AI", " 12" and ".jpg".
        let name = "\(String(original.deletingPathExtension().lastPathComponent.prefix(200))) AI.jpg"
        let dates: (created: Date?, modified: Date?)? = captureDate.map { (created: Optional($0), modified: Optional($0)) }
        return try? await DriveWriter.shared.writeDataUnique(jpeg, named: name, in: aiDir, dates: dates)
    }

    /// The "AI" subfolder of `folder` to save into. Goes through `DriveWriter.usableDirectory`, so an
    /// existing "AI" entry iOS can't read (the old damaged AI folders — feature-notes §12) no longer
    /// makes every save fail: the first usable "AI 2"… is used instead. A source that already lives
    /// in an AI folder saves beside itself (no "AI/AI"). If no AI folder can be made in an existing
    /// `folder`, results go into `folder` itself rather than being lost; nil only when `folder` itself
    /// is gone (renamed/moved, or the drive was replugged) — the caller reports that as a failure.
    nonisolated static func aiFolder(in folder: URL) -> URL? {
        var isDir: ObjCBool = false
        guard FileManager.default.fileExists(atPath: folder.path, isDirectory: &isDir), isDir.boolValue else { return nil }
        let name = folder.lastPathComponent
        if name == "AI" || name.range(of: #"^AI \d+$"#, options: .regularExpression) != nil { return folder }
        return (try? DriveWriter.usableDirectory(named: "AI", in: folder)) ?? folder
    }

    /// JPEG bytes for `cg` with `properties` as the image metadata.
    private nonisolated static func encodeJPEG(_ cg: CGImage, properties: [CFString: Any]) -> Data? {
        let out = NSMutableData()
        guard let d = CGImageDestinationCreateWithData(out, UTType.jpeg.identifier as CFString, 1, nil) else { return nil }
        CGImageDestinationAddImage(d, cg, properties as CFDictionary)
        guard CGImageDestinationFinalize(d) else { return nil }
        return out as Data
    }

    /// Saves a **Create with AI** result (there's no source photo) into an "AI" subfolder of
    /// `folder` (or straight into `folder` when `intoAISubfolder` is false — the Astria browser
    /// saves wherever the user pointed), stamping `date` (default: now) and the model/prompt
    /// provenance. Returns the new URL.
    nonisolated static func saveGeneratedToFolder(_ data: Data, in folder: URL,
                                                  model: String? = nil, prompt: String? = nil,
                                                  date: Date? = nil, intoAISubfolder: Bool = true) async -> URL? {
        guard let src = CGImageSourceCreateWithData(data as CFData, nil),
              let cg = CGImageSourceCreateImageAtIndex(src, 0, nil) else { return nil }
        guard let aiDir = intoAISubfolder ? aiFolder(in: folder) : folder else { return nil }
        let now = date ?? Date()
        let f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy:MM:dd HH:mm:ss"; f.timeZone = .current
        let stamp = f.string(from: now)
        let trimmed = (prompt ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        var exif: [CFString: Any] = [kCGImagePropertyExifDateTimeOriginal: stamp,
                                     kCGImagePropertyExifDateTimeDigitized: stamp]
        exif[kCGImagePropertyExifUserComment] = trimmed.isEmpty ? "AI-generated" : "AI-generated · Prompt: \(trimmed)"
        let props: [CFString: Any] = [
            kCGImagePropertyExifDictionary: exif,
            kCGImagePropertyTIFFDictionary: [
                kCGImagePropertyTIFFDateTime: stamp,
                kCGImagePropertyTIFFSoftware: (model?.isEmpty == false) ? "PhotoBrowser AI — \(model!)" : "PhotoBrowser AI"
            ] as [CFString: Any],
            kCGImagePropertyOrientation: 1,
            kCGImagePropertyPixelWidth: cg.width, kCGImagePropertyPixelHeight: cg.height]
        let base = trimmed.isEmpty ? "AI Creation" : String(trimmed.prefix(40))
        guard let jpeg = encodeJPEG(cg, properties: props) else { return nil }
        // Same durable, serialized placement as `saveToAIFolder` (see the note there).
        return try? await DriveWriter.shared.writeDataUnique(jpeg, named: "\(sanitizeName(base)).jpg", in: aiDir,
                                                              dates: (created: now, modified: now))
    }

    private nonisolated static func sanitizeName(_ s: String) -> String {
        let cleaned = s.components(separatedBy: CharacterSet(charactersIn: "/\\:?%*|\"<>").union(.controlCharacters))
            .joined(separator: " ").trimmingCharacters(in: .whitespacesAndNewlines)
        return cleaned.isEmpty ? "AI Creation" : cleaned
    }

    // MARK: - Helpers

    /// A soft highlight rolloff for HDR uploads. Builds a per-channel tone curve over the
    /// extended-range domain [0, headroom] that is identity through the midtones and
    /// asymptotes toward white above the knee, so highlights above 1.0 keep their gradient
    /// instead of clipping to flat white. Uses stock `CIColorCurves` (which, unlike a plain
    /// clamp, accepts an input domain past 1.0); returns nil if the filter can't be built so
    /// the caller can fall back to a hard clamp.
    private nonisolated static func softClip(_ image: CIImage, peak: CGFloat) -> CIImage? {
        let n = 64
        let knee: Float = 0.95                          // leave the SDR range essentially untouched
        let hi = max(Float(peak), knee + 0.001)
        var data = [Float](); data.reserveCapacity(n * 3)
        for i in 0..<n {
            let v = hi * Float(i) / Float(n - 1)
            // Identity below the knee; linearly compress [knee, peak] into [knee, 1] so the peak
            // maps to white and highlights keep their gradient instead of clipping.
            let out = v <= knee ? v : knee + (1 - knee) * ((v - knee) / (hi - knee))
            let c = min(max(out, 0), 1)
            data.append(c); data.append(c); data.append(c)
        }
        let space = CGColorSpace(name: CGColorSpace.sRGB) ?? CGColorSpaceCreateDeviceRGB()
        let curves = CIFilter(name: "CIColorCurves", parameters: [
            kCIInputImageKey: image,
            "inputCurvesData": Data(bytes: data, count: data.count * MemoryLayout<Float>.size),
            "inputCurvesDomain": CIVector(x: 0, y: CGFloat(hi)),
            "inputColorSpace": space
        ])
        return curves?.outputImage
    }

    /// The image's peak component value (read in extended sRGB), so we can distinguish genuine
    /// HDR headroom (> 1) from an ordinary SDR photo whose values already sit within [0, 1].
    private nonisolated static func peakValue(_ image: CIImage) -> CGFloat {
        guard !image.extent.isInfinite, !image.extent.isNull else { return 1 }
        let maxImg = image.applyingFilter("CIAreaMaximum",
                                          parameters: [kCIInputExtentKey: CIVector(cgRect: image.extent)])
        var px = [Float](repeating: 0, count: 4)
        let space = CGColorSpace(name: CGColorSpace.extendedSRGB) ?? CGColorSpaceCreateDeviceRGB()
        PhotoEditorIO.context.render(maxImg, toBitmap: &px, rowBytes: 16,
                                     bounds: CGRect(x: 0, y: 0, width: 1, height: 1),
                                     format: .RGBAf, colorSpace: space)
        return CGFloat(max(px[0], max(px[1], px[2])))
    }

    /// Astria's gallery tunes control output shape via `aspect_ratio` (they reject
    /// explicit small `w`/`h` — "requires at least 1920×1920, use aspect_ratio
    /// instead"), so snap the requested width:height to the nearest ratio the tunes
    /// accept. The result then matches the shape the user picked.
    private nonisolated static func aspectRatio(_ w: Int, _ h: Int) -> String {
        let supported: [(String, Double)] = [
            ("1:1", 1.0), ("4:5", 0.8), ("5:4", 1.25), ("3:4", 0.75), ("4:3", 1.0 / 0.75),
            ("2:3", 2.0 / 3.0), ("3:2", 1.5), ("9:16", 9.0 / 16.0), ("16:9", 16.0 / 9.0)
        ]
        let target = Double(max(w, 1)) / Double(max(h, 1))
        return supported.min { abs($0.1 - target) < abs($1.1 - target) }!.0
    }

    private nonisolated static func multipart(fields: [String: String],
                                              files: [(name: String, filename: String, mime: String, data: Data)],
                                              boundary: String) -> Data {
        var body = Data()
        func add(_ s: String) { body.append(s.data(using: .utf8)!) }
        for (k, v) in fields {
            add("--\(boundary)\r\nContent-Disposition: form-data; name=\"\(k)\"\r\n\r\n\(v)\r\n")
        }
        for f in files {
            add("--\(boundary)\r\nContent-Disposition: form-data; name=\"\(f.name)\"; filename=\"\(f.filename)\"\r\n")
            add("Content-Type: \(f.mime)\r\n\r\n")
            body.append(f.data); add("\r\n")
        }
        add("--\(boundary)--\r\n")
        return body
    }

    private nonisolated static func intValue(_ any: Any?) -> Int? {
        if let i = any as? Int { return i }
        if let n = any as? NSNumber { return n.intValue }
        if let s = any as? String { return Int(s) }
        return nil
    }

    private nonisolated static func exifDate(from props: [CFString: Any]) -> Date? {
        let exif = props[kCGImagePropertyExifDictionary] as? [CFString: Any]
        let tiff = props[kCGImagePropertyTIFFDictionary] as? [CFString: Any]
        let candidates = [exif?[kCGImagePropertyExifDateTimeOriginal] as? String,
                          exif?[kCGImagePropertyExifDateTimeDigitized] as? String,
                          tiff?[kCGImagePropertyTIFFDateTime] as? String]
        // POSIX locale: EXIF dates are a fixed Gregorian format, so the parse must
        // not depend on the device's locale/calendar (a non-Gregorian default
        // otherwise fails and the date silently falls back to the file's copy time).
        let f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy:MM:dd HH:mm:ss"; f.timeZone = .current
        for case let s? in candidates { if let d = f.date(from: s) { return d } }
        return nil
    }

    /// Standard headers for Astria's API. `Accept: application/json` + a real `User-Agent` are what stop
    /// Astria's Cloudflare layer from serving a "Just a moment…" bot-challenge HTML page instead of the
    /// JSON response (a request with no UA / no Accept reads as an automated bot to Cloudflare).
    private nonisolated static func applyAPIHeaders(_ req: inout URLRequest) {
        req.setValue("Bearer \(apiKey)", forHTTPHeaderField: "Authorization")
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        if req.value(forHTTPHeaderField: "User-Agent") == nil {
            req.setValue("PhotoBrowser/1.0 (iOS; Astria client)", forHTTPHeaderField: "User-Agent")
        }
    }

    private nonisolated static func message(from data: Data) -> String {
        if let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
            if let m = json["message"] as? String { return m }
            if let errors = json["errors"] as? [String], let m = errors.first { return m }
            if let e = json["error"] as? String { return e }
        }
        // A Cloudflare bot-challenge (or any HTML) came back instead of JSON — don't dump raw HTML at the user.
        let text = (String(data: data.prefix(4000), encoding: .utf8) ?? "").lowercased()
        if text.contains("just a moment") || text.contains("cf-browser-verification")
            || text.contains("/cdn-cgi/") || text.contains("cloudflare")
            || text.hasPrefix("<!doctype") || text.hasPrefix("<html") {
            return "Astria's service blocked the request at its Cloudflare bot check (it returned a "
                + "\"Just a moment…\" page instead of a result). This is usually temporary — wait a minute "
                + "and try again. If it persists, it may be rate-limiting on Astria's side, a network/VPN "
                + "being challenged, or an invalid API key (check Settings)."
        }
        return String(data: data.prefix(300), encoding: .utf8) ?? "The provider rejected the request."
    }
}
