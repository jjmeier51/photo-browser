import Foundation
import SwiftUI
import UIKit
import UserNotifications
import BackgroundTasks
import ImageIO

/// What the screen hands over to start a generation: the request, and where its files are to come from. The
/// files are gathered into the job's own folder first (`VZAIStaging`) — a stretch cut from the original video, a
/// frame taken from it, a picture or sound that was picked — so that nothing sent depends on a project, a drive
/// or the Photos library still being there.
nonisolated struct VZAIDraft: Sendable {
    enum Stage: Sendable {
        /// `seconds` of the video at `url` from `start`, as a video reference (`@Video1`, `@Video2`… in order).
        case stretch(url: URL, start: Double, seconds: Double, sound: Bool)
        /// The frame of `url` at `at`, as the first or last frame, or as a reference picture.
        case frame(slot: String, url: URL, at: Double)
        /// A file to be copied in as it is ("image", "audio", "video", "first" or "last").
        case file(slot: String, url: URL, seconds: Double?)
        /// A file an earlier job already has (a follow-up uses its source again, not its result).
        case reuse(slot: String, job: String, file: String, seconds: Double?)
    }
    var request = VZAIRequest()
    var audio: VZAIAudioMode = .original
    var stages: [Stage] = []
    var cut: VZAIMedia.Cut = .exact
    var maxSide: Int?
    var projectID: String?
    var projectName = ""
    var clipID: String?
    var mediaID: String?
    var sourceStart: Double?
    var sourceSeconds: Double?
    var parent: String?
    var group: String?
    var piece: Int?
    var afterClipID: String?
    var carryTags: [String]?
    var carryOrigins: [String]?
    var carryFolder: String?
}

nonisolated enum VZAIStaging {
    /// Gathers the draft's files into `folder` and returns the request with them named. Off the main thread.
    @concurrent static func run(_ draft: VZAIDraft, into folder: URL, jobs: URL, progress: @escaping @Sendable (Double) -> Void) async throws -> VZAIRequest {
        var request = draft.request
        request.videos = []; request.images = []; request.audios = []; request.firstFrame = nil; request.lastFrame = nil
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let total = Double(max(1, draft.stages.count))
        for (n, stage) in draft.stages.enumerated() {
            try Task.checkCancellation()
            let done = Double(n) / total
            switch stage {
            case .stretch(let url, let start, let seconds, let sound):
                let base = folder.appendingPathComponent("source\(request.videos.count)")
                let made = try await VZAIMedia.extract(from: url, start: start, seconds: seconds, keepSound: sound, cut: draft.cut,
                                                       maxSide: draft.maxSide, to: base) { f in progress(done + f / total) }
                request.videos.append(VZAIAsset(file: made.file.lastPathComponent, mime: VZAIFiles.mime(for: made.file),
                                                seconds: made.facts.seconds, bytes: made.facts.bytes))
            case .frame(let slot, let url, let at):
                guard let image = await VZAIMedia.frame(of: url, at: at) else { throw VZAIMedia.Failure.unreadable }
                let name = slot == "image" ? "image\(request.images.count).jpg" : "\(slot).jpg"
                let dest = folder.appendingPathComponent(name)
                guard VZAIMedia.writeJPEG(image, to: dest) else { throw VZAIMedia.Failure.cannotExport("The frame couldn't be written.") }
                place(VZAIAsset(file: name, mime: "image/jpeg", seconds: nil, bytes: VZAIFiles.size(of: dest)), slot, in: &request)
            case .file(let slot, let url, let seconds):
                let name = Self.name(slot, in: request, ext: url.pathExtension)
                let dest = folder.appendingPathComponent(name)
                try? FileManager.default.removeItem(at: dest)
                try FileManager.default.copyItem(at: url, to: dest)
                place(VZAIAsset(file: name, mime: VZAIFiles.mime(for: dest), seconds: seconds, bytes: VZAIFiles.size(of: dest)), slot, in: &request)
            case .reuse(let slot, let job, let file, let seconds):
                let from = jobs.appendingPathComponent(job, isDirectory: true).appendingPathComponent(file)
                let name = Self.name(slot, in: request, ext: from.pathExtension)
                let dest = folder.appendingPathComponent(name)
                try? FileManager.default.removeItem(at: dest)
                try FileManager.default.copyItem(at: from, to: dest)
                place(VZAIAsset(file: name, mime: VZAIFiles.mime(for: dest), seconds: seconds, bytes: VZAIFiles.size(of: dest)), slot, in: &request)
            }
        }
        progress(1)
        return request
    }

    private static func name(_ slot: String, in r: VZAIRequest, ext: String) -> String {
        let e = ext.isEmpty ? "bin" : ext.lowercased()
        switch slot {
        case "video": return "source\(r.videos.count).\(e)"
        case "image": return "image\(r.images.count).\(e)"
        case "audio": return "audio\(r.audios.count).\(e)"
        default: return "\(slot).\(e)"
        }
    }

    private static func place(_ asset: VZAIAsset, _ slot: String, in r: inout VZAIRequest) {
        switch slot {
        case "video": r.videos.append(asset)
        case "image": r.images.append(asset)
        case "audio": r.audios.append(asset)
        case "first": r.firstFrame = asset
        default: r.lastFrame = asset
        }
    }
}

/// What the person last chose, kept between sessions.
nonisolated struct VZAIPrefs: Codable, Equatable, Sendable {
    var family = VZAI.firstFamily
    /// …and per kind of job ("edit", "generate"…): an edit model chosen for edits isn't offered for new footage.
    var families: [String: String] = [:]
    /// The size last chosen, per family.
    var resolutions: [String: String] = [:]
    var audio: VZAIAudioMode = .original
    var generateAudio = false
    var prepare = true
    var expand = false
    var confirm = true
    var cut: VZAIMedia.Cut = .exact
    var sendSound = false
    var notify = true
    /// The longer side a stretch is brought down to before it is sent (nil: as it is).
    var maxSide: Int?

    static let key = "videoza.ai.prefs"
    static func load() -> VZAIPrefs {
        (UserDefaults.standard.data(forKey: key)).flatMap { try? JSONDecoder().decode(VZAIPrefs.self, from: $0) } ?? VZAIPrefs()
    }
    func save() { if let d = try? JSONEncoder().encode(self) { UserDefaults.standard.set(d, forKey: Self.key) } }

    init() {}
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        family = (try? c.decode(String.self, forKey: .family)) ?? VZAI.firstFamily
        families = (try? c.decode([String: String].self, forKey: .families)) ?? [:]
        resolutions = (try? c.decode([String: String].self, forKey: .resolutions)) ?? [:]
        audio = (try? c.decode(VZAIAudioMode.self, forKey: .audio)) ?? .original
        generateAudio = (try? c.decode(Bool.self, forKey: .generateAudio)) ?? false
        prepare = (try? c.decode(Bool.self, forKey: .prepare)) ?? true
        expand = (try? c.decode(Bool.self, forKey: .expand)) ?? false
        confirm = (try? c.decode(Bool.self, forKey: .confirm)) ?? true
        cut = (try? c.decode(VZAIMedia.Cut.self, forKey: .cut)) ?? .exact
        sendSound = (try? c.decode(Bool.self, forKey: .sendSound)) ?? false
        notify = (try? c.decode(Bool.self, forKey: .notify)) ?? true
        maxSide = try? c.decode(Int.self, forKey: .maxSide)
    }
}

/// **AI Director's engine room** — one for the app, alive from launch, whatever screen is showing.
///
/// A job goes: *preparing* (its files gathered on the phone) → *uploading* (each file sent to Astria's storage
/// by iOS's background transfer, then **one** request that costs money) → *submitted / queued / generating*
/// (asked about, at growing intervals) → *downloading* (the result fetched by a background transfer) →
/// *ready*. Every step is written to disk before the next begins, so the app can be closed at any point.
///
/// **What survives leaving the app, and what doesn't** (said plainly, because it decides the design):
/// - Astria does the generating; nothing on the phone has to run for that.
/// - The upload and the download are iOS's own background transfers and carry on with the app suspended,
///   locked or closed.
/// - *Asking* Astria whether it has finished is the one thing a suspended app can't keep doing. It is done
///   while Videoza is in front, whenever iOS grants a background refresh (`backgroundRefresh`; iOS decides
///   when, and sometimes doesn't), and the moment the app comes back. So: start it, leave, and the result is
///   fetched when you return — often sooner, with a notification; never later than opening the app.
///
/// **One paid request per job, ever, unless the person says otherwise.** The request carries the job's own
/// `Idempotency-Key`; `sendStarted` is on disk before it leaves; an answer that never came makes the job
/// *uncertain*, which is looked for at Astria (by its words and its seed) and never sent again by itself.
@MainActor @Observable
final class VZAIDirector {
    static let shared = VZAIDirector()
    static let refreshID = (Bundle.main.bundleIdentifier ?? "Videoza") + ".ai.refresh"

    /// Newest first.
    private(set) var jobs: [VZAIJob] = []
    private(set) var catalog: VZAICatalog
    private(set) var balanceMC: Int?
    private(set) var hasKey: Bool
    /// How far a job's transfer or preparation has got (0…1) — real bytes and real frames only.
    private(set) var progress: [String: Double] = [:]
    /// The latest thing worth telling the person (a toast reads and clears it).
    var notice: String?
    var prefs = VZAIPrefs.load() { didSet { if prefs != oldValue { prefs.save() } } }

    @ObservationIgnored let folder: URL
    @ObservationIgnored let jobsFolder: URL
    @ObservationIgnored private let store: VZAIStore
    @ObservationIgnored private let client: VZAIClient
    @ObservationIgnored private var busy: Set<String> = []
    @ObservationIgnored private var uploading: Set<String> = []
    @ObservationIgnored private var staging: [String: Task<Void, Never>] = [:]
    @ObservationIgnored private var loop: Task<Void, Never>?
    @ObservationIgnored private var booted = false
    /// What was under way at the last close has been squared with what iOS still has in hand (`reconcile`).
    /// Until then nothing is started and no transfer's news is acted on — it is kept, in order — so that a
    /// file iOS is still sending can't be sent a second time, or a request sent on half-read state.
    @ObservationIgnored private var ready = false
    @ObservationIgnored private var early: [VZAITransfers.Event] = []
    @ObservationIgnored private var lastDraft: (key: String, at: Date)?

    private init() {
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? FileManager.default.temporaryDirectory
        var root = support.appendingPathComponent("AIDirector", isDirectory: true)
        try? FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        // (Videos in the making: not for iCloud's backup of the phone.)
        var values = URLResourceValues(); values.isExcludedFromBackup = true
        try? root.setResourceValues(values)
        folder = root
        jobsFolder = root.appendingPathComponent("jobs", isDirectory: true)
        try? FileManager.default.createDirectory(at: jobsFolder, withIntermediateDirectories: true)
        store = VZAIStore(folder: root)
        client = VZAIClient(key: { VZAIKeychain.key }, transport: VZAISessionTransport())
        hasKey = VZAIKeychain.hasKey
        let kept = (try? Data(contentsOf: root.appendingPathComponent("catalog.json"))).flatMap { try? JSONDecoder().decode(VZAICatalog.self, from: $0) }
        catalog = kept ?? .builtIn
        jobs = Self.sorted(store.all)
    }

    private static func sorted(_ jobs: [VZAIJob]) -> [VZAIJob] { jobs.sorted { $0.createdAt > $1.createdAt } }
    private func reload() { jobs = Self.sorted(store.all) }

    @discardableResult private func change(_ id: String, _ edit: (inout VZAIJob) -> Void) -> VZAIJob? {
        let out = store.change(id, edit)
        reload()
        return out
    }

    func job(_ id: String) -> VZAIJob? { jobs.first { $0.id == id } }
    var working: [VZAIJob] { jobs.filter(\.isWorking) }
    /// (A result already handed to Photo Browser has been dealt with: it stays in the queue, but isn't "waiting".)
    var waitingForReview: [VZAIJob] { jobs.filter { $0.state == .ready && $0.handed != true } }
    func folder(of job: VZAIJob) -> URL { jobsFolder.appendingPathComponent(job.id, isDirectory: true) }
    func resultURL(of job: VZAIJob) -> URL? { job.resultFile.map { folder(of: job).appendingPathComponent($0) } }
    /// The stretch that was sent, for the comparison beside the result.
    func sourceURL(of job: VZAIJob) -> URL? { job.request.videos.first.map { folder(of: job).appendingPathComponent($0.file) } }

    // MARK: Starting up, and coming back

    /// Once, at launch (also when iOS launches the app only to hand over a finished transfer).
    func boot() {
        guard !booted else { return }
        booted = true
        VZAITransfers.shared.listen(jobsFolder: jobsFolder) { event in
            Task { @MainActor in VZAIDirector.shared.handle(event) }
        }
        Task { await reconcile() }
        loop = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 2_000_000_000)
                self?.tick()
            }
        }
        if catalog.isStale { Task { await refreshCatalog() } }
    }

    /// What was under way when the app was last closed, squared with what iOS still has in hand.
    private func reconcile() async {
        let live = await VZAITransfers.shared.live()
        for job in store.all {
            switch job.state {
            case .preparing:
                // (Its files were being gathered; where they were to come from isn't kept. Nothing was sent.)
                // …unless it is one started in this very run, before this look had finished.
                if staging[job.id] != nil { continue }
                change(job.id) { $0.state = .failed; $0.error = "Videoza was closed before this was ready to send. Nothing was sent, and nothing was charged."; $0.errorKind = "closed" }
            case .uploading:
                for slot in job.request.slots where live.contains(where: { $0.hasPrefix("up|\(job.id)|\(slot)|") }) { uploading.insert("\(job.id)|\(slot)") }
                if job.sendStarted != nil, job.promptID == nil {
                    // (Closed while the paid request was out: it may have been accepted. Looked for, not sent again.)
                    change(job.id) { $0.uncertain = true; $0.state = .submitted; $0.nextPoll = Date() }
                }
            case .downloading:
                if let file = job.resultFile, FileManager.default.fileExists(atPath: folder(of: job).appendingPathComponent(file).path) {
                    change(job.id) { $0.state = .ready }
                } else if let landed = Self.result(in: folder(of: job)) {
                    // (It came down while the app was closed, and its news may have been missed: looked at now.)
                    finish(job.id, landed)
                } else if !live.contains("down|\(job.id)") {
                    change(job.id) { $0.state = .generating; $0.nextPoll = Date() }     // (asked again: a fresh address)
                }
            default: break
            }
        }
        ready = true
        let kept = early
        early = []
        for event in kept { handle(event) }
        tick()
    }

    /// A result file already in a job's folder.
    private static func result(in folder: URL) -> URL? {
        ((try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? [])
            .first { $0.deletingPathExtension().lastPathComponent == "result" }
    }

    /// A stretch of background time for a step that must not be cut off half-way. Returns what ends it; iOS
    /// running out of patience ends it too (an app that overstays is killed, not suspended).
    private func backgroundTime(_ name: String) -> () -> Void {
        let box = VZAIBackgroundTime()
        box.id = UIApplication.shared.beginBackgroundTask(withName: name) { box.end() }
        return { box.end() }
    }

    /// The app is in front again: everything outstanding is asked about now.
    func cameForward() {
        boot()
        hasKey = VZAIKeychain.hasKey
        for job in store.all where job.isWorking { store.change(job.id) { $0.nextPoll = Date() } }
        reload()
        tick()
        if catalog.isStale { Task { await refreshCatalog() } }
    }

    /// The app is leaving the front with work outstanding: iOS is asked for a look-in later.
    func wentAway() {
        guard store.all.contains(where: \.isWorking) else { return }
        let request = BGAppRefreshTaskRequest(identifier: Self.refreshID)
        request.earliestBeginDate = Date().addingTimeInterval(90)
        try? BGTaskScheduler.shared.submit(request)
    }

    /// Registered before the app finishes launching (`VZAppDelegate`).
    static func registerBackgroundRefresh() {
        // (`@Sendable`: iOS calls this off the main thread, and a closure written inside a main-actor type is
        // otherwise taken to belong to the main actor — which is checked, fatally, when it runs.)
        BGTaskScheduler.shared.register(forTaskWithIdentifier: refreshID, using: nil) { @Sendable task in
            guard let task = task as? BGAppRefreshTask else { task.setTaskCompleted(success: false); return }
            nonisolated(unsafe) let granted = task
            let work = Task { @MainActor in
                let director = VZAIDirector.shared
                director.boot()
                await director.sweep()
                director.wentAway()                 // (another look later, while anything is still outstanding)
                granted.setTaskCompleted(success: true)
            }
            task.expirationHandler = { work.cancel(); granted.setTaskCompleted(success: false) }
        }
    }

    /// One round: every outstanding job asked about once, in turn.
    func sweep() async {
        for job in store.all where job.isOutstanding {
            if Task.isCancelled { return }
            if job.promptID != nil { await poll(job.id) } else if job.uncertain { await look(job.id) }
        }
    }

    // MARK: The list of models, the balance, the key

    /// nil when the list was fetched; else why not.
    @discardableResult func refreshCatalog() async -> VZAIReply.Problem? {
        switch await client.catalog() {
        case .success(let fresh):
            catalog = fresh
            if let data = try? JSONEncoder().encode(fresh) { try? data.write(to: folder.appendingPathComponent("catalog.json"), options: .atomic) }
            return nil
        case .failure(let problem):
            return problem
        }
    }

    @discardableResult func refreshBalance() async -> VZAIReply.Problem? {
        guard hasKey else { balanceMC = nil; return VZAIReply.Problem(kind: .key, message: "No Astria API key has been entered.") }
        switch await client.balance() {
        case .success(let mc): balanceMC = mc; return nil
        case .failure(let p): return p
        }
    }

    func setKey(_ key: String) {
        VZAIKeychain.set(key)
        hasKey = VZAIKeychain.hasKey
        balanceMC = nil
    }

    /// Astria's own writer of edit prompts, on the person's say.
    func compose(_ brief: String) async -> Result<String, VZAIReply.Problem> { await client.compose(brief: brief) }

    /// The account's recent videos at Astria (for bringing in one this phone has no record of).
    func astriaVideos() async -> Result<[VZAIReply.Prompt], VZAIReply.Problem> {
        switch await client.recent(limit: 60) {
        case .success(let all): return .success(all.filter { $0.isVideo })
        case .failure(let p): return .failure(p)
        }
    }

    /// What this has cost before, if anything like it has been run (`VZAICosts`).
    func known(family: String, resolution: String?, seconds: Double?) -> VZAICosts.Known? {
        VZAICosts.known(family: family, resolution: resolution, seconds: seconds, in: jobs)
    }

    // MARK: Starting a job

    /// Starts a generation. nil (with `notice` set) when the very same thing was started a moment ago — a
    /// second tap on Generate is not a second generation.
    @discardableResult func start(_ draft: VZAIDraft) -> String? {
        boot()
        let fingerprint = "\(draft.request.family)|\(draft.request.prompt)|\(draft.clipID ?? "")|\(draft.sourceStart ?? -1)|\(draft.sourceSeconds ?? -1)|\(draft.piece ?? -1)|\(draft.stages.count)"
        if let last = lastDraft, last.key == fingerprint, Date().timeIntervalSince(last.at) < 4 {
            notice = "That is already on its way."
            return nil
        }
        lastDraft = (fingerprint, Date())

        var job = VZAIJob()
        job.request = draft.request
        if job.request.seed == 0 { job.request.seed = Int.random(in: 1...2_000_000_000) }
        job.audio = draft.audio
        job.projectID = draft.projectID; job.projectName = draft.projectName
        job.clipID = draft.clipID; job.mediaID = draft.mediaID
        job.sourceStart = draft.sourceStart; job.sourceSeconds = draft.sourceSeconds
        job.parent = draft.parent; job.group = draft.group; job.piece = draft.piece; job.afterClipID = draft.afterClipID
        job.carryTags = draft.carryTags; job.carryOrigins = draft.carryOrigins; job.carryFolder = draft.carryFolder
        job.state = .preparing
        store.put(job)                               // (on disk before anything else happens)
        reload()
        if prefs.notify { Task { _ = try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) } }

        let id = job.id
        let dir = folder(of: job)
        let jobs = jobsFolder
        var prepared = draft
        prepared.request = job.request
        let done = backgroundTime("Videoza.ai.prepare")
        staging[id] = Task { [weak self] in
            defer { done() }
            do {
                let request = try await VZAIStaging.run(prepared, into: dir, jobs: jobs) { f in
                    Task { @MainActor in VZAIDirector.shared.progress[id] = f }
                }
                guard let self, !Task.isCancelled else { return }
                self.staging[id] = nil
                self.progress[id] = nil
                guard self.store.job(id)?.state == .preparing else { return }
                let family = self.catalog.family(request.family)
                let problems = request.action == .frame ? [] : (family.map { request.problems(for: $0) } ?? ["Astria no longer lists that model."])
                if !problems.isEmpty {
                    self.change(id) { $0.request = request; $0.state = .failed; $0.error = problems.joined(separator: " ") + " Nothing was sent."; $0.errorKind = "request" }
                    return
                }
                self.change(id) { $0.request = request; $0.staged = true; $0.state = .uploading; $0.nextPoll = nil }
                self.advance(id)
            } catch {
                guard let self else { return }
                self.staging[id] = nil
                self.progress[id] = nil
                guard self.store.job(id)?.state == .preparing else { return }
                let why = (error as? VZAIMedia.Failure)?.message ?? "The files couldn't be made ready."
                self.change(id) { $0.state = .failed; $0.error = why + " Nothing was sent."; $0.errorKind = "prepare" }
            }
        }
        return id
    }

    /// The same request again as a job of its own (a new seed, a new key — a new charge), from the same files.
    /// `adding`: a follow-up instruction, said after the ones before about the *original* footage.
    @discardableResult func again(_ id: String, adding instruction: String? = nil, prepare: Bool = true) -> String? {
        guard let old = store.job(id) else { return nil }
        var draft = VZAIDraft()
        draft.request = old.request
        draft.request.seed = 0
        for slot in ["video", "image", "audio"] {
            let list = slot == "video" ? old.request.videos : (slot == "image" ? old.request.images : old.request.audios)
            for a in list { draft.stages.append(.reuse(slot: slot, job: old.id, file: a.file, seconds: a.seconds)) }
        }
        if let a = old.request.firstFrame { draft.stages.append(.reuse(slot: "first", job: old.id, file: a.file, seconds: nil)) }
        if let a = old.request.lastFrame { draft.stages.append(.reuse(slot: "last", job: old.id, file: a.file, seconds: nil)) }
        if let instruction, !instruction.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            // The words that were sent are the prepared ones only if nobody rewrote them: then every instruction
            // is said again in order. Words written by hand, or by Astria, are kept and the change added.
            let wasPrepared = old.request.action == .edit && old.request.prompt == VZAIPrompt.edit(old.request.instructions)
            draft.request.instructions.append(instruction)
            draft.request.prompt = wasPrepared && prepare ? VZAIPrompt.edit(draft.request.instructions) : VZAIPrompt.adding(instruction, to: old.request.prompt)
        }
        draft.audio = old.audio
        draft.projectID = old.projectID; draft.projectName = old.projectName; draft.clipID = old.clipID; draft.mediaID = old.mediaID
        draft.sourceStart = old.sourceStart; draft.sourceSeconds = old.sourceSeconds; draft.afterClipID = old.afterClipID
        draft.group = old.group; draft.piece = old.piece
        draft.carryTags = old.carryTags; draft.carryOrigins = old.carryOrigins; draft.carryFolder = old.carryFolder
        draft.parent = old.parent ?? old.id
        return start(draft)
    }

    /// A generation at Astria that this phone has no record of, taken on so its result can be fetched.
    @discardableResult func adopt(_ prompt: VZAIReply.Prompt) -> String? {
        if let have = store.all.first(where: { $0.promptID == prompt.id }) { return have.id }
        var job = VZAIJob()
        job.request.action = .generate
        job.request.prompt = prompt.videoPrompt.isEmpty ? prompt.text : prompt.videoPrompt
        job.request.instructions = [job.request.prompt]
        job.request.family = ""
        job.promptID = prompt.id
        job.costMC = prompt.costMC
        job.createdAt = prompt.createdAt ?? Date()
        job.submittedAt = prompt.createdAt
        job.state = .submitted
        job.nextPoll = Date()
        store.put(job)
        reload()
        advance(job.id)
        return job.id
    }

    // MARK: What the person can do to a job

    /// Stops a job. Before the paid request has gone, that is a real stop: nothing was charged. After it,
    /// Astria has no way to be told to stop — the generation runs on and is charged, and this only stops
    /// Videoza following it (it can be brought back from "At Astria").
    func cancel(_ id: String) {
        staging[id]?.cancel(); staging[id] = nil
        VZAITransfers.shared.cancel(job: id)
        for key in uploading where key.hasPrefix(id + "|") { uploading.remove(key) }
        progress[id] = nil
        change(id) { $0.state = .cancelled; $0.finishedAt = Date() }
    }

    /// Whether stopping `job` now stops any charge.
    func cancelIsFree(_ job: VZAIJob) -> Bool { job.promptID == nil && !job.uncertain && job.sendStarted == nil }

    /// Takes a job off the list, with its files on the phone. (Nothing at Astria is touched.)
    func remove(_ id: String) {
        // (The paid request is out and its answer not yet in: removed now, that answer would have nowhere to go —
        // charged, with no record. A moment later it can go.)
        if busy.contains(id) { notice = "This one is being sent right now — it can be removed in a moment."; return }
        staging[id]?.cancel(); staging[id] = nil
        VZAITransfers.shared.cancel(job: id)
        let dir = jobsFolder.appendingPathComponent(id, isDirectory: true)
        store.remove(id)
        progress[id] = nil
        reload()
        Task.detached(priority: .utility) { try? FileManager.default.removeItem(at: dir) }
    }

    /// A job that failed **before** Astria accepted it is picked up where it stopped (the same job, the same
    /// key: no second charge is possible). One that failed at Astria is run with `again` instead.
    func retry(_ id: String) {
        guard let job = store.job(id), job.state == .failed || job.state == .cancelled else { return }
        if job.promptID != nil {
            // (Followed afresh: its day of waiting starts again.)
            change(id) {
                $0.state = .generating; $0.error = nil; $0.errorKind = nil; $0.nextPoll = Date(); $0.attempts = 0; $0.submittedAt = Date()
                $0.polls = 0; $0.rejected = nil; $0.fetching = nil
            }
        } else if job.uncertain || job.sendStarted != nil {
            // (It may have been accepted: it is looked for again — not sent.)
            change(id) { $0.uncertain = true; $0.state = .submitted; $0.error = nil; $0.errorKind = nil; $0.polls = 0; $0.nextPoll = Date() }
        } else if canRetry(job) {
            change(id) { $0.state = .uploading; $0.error = nil; $0.errorKind = nil; $0.nextPoll = nil; $0.attempts = 0 }
        }
        advance(id)
    }

    /// Whether a job that never reached Astria can be picked up where it stopped: only when its files were
    /// gathered. (One that failed while they were being gathered has a request with nothing in it — sending
    /// that would be a different, and paid, request. It has to be started afresh from the screen.)
    func canRetry(_ job: VZAIJob) -> Bool {
        guard job.state == .failed || job.state == .cancelled else { return false }
        if job.promptID != nil || job.uncertain || job.sendStarted != nil { return true }
        return job.staged == true
    }

    /// The person's own say-so for a request whose fate is unknown: sent once more, **with the same key**, which
    /// Astria answers with the request it already has if it has one.
    func sendAgain(_ id: String) {
        guard !busy.contains(id), let job = store.job(id), job.uncertain, job.promptID == nil else { return }
        change(id) { $0.uncertain = false; $0.state = .uploading; $0.error = nil; $0.sendStarted = nil; $0.nextPoll = nil }
        advance(id)
    }

    func lookAgain(_ id: String) {
        change(id) { $0.nextPoll = Date() }
        advance(id)
    }

    func markHanded(_ id: String) { change(id) { $0.handed = true } }
    func markApplied(_ id: String) { change(id) { $0.state = .applied; $0.appliedAt = Date() } }
    /// (Its clip was taken off the timeline again: the result is back to being a result.)
    func markUnapplied(_ id: String) { change(id) { if $0.state == .applied { $0.state = .ready; $0.appliedAt = nil } } }

    // MARK: The steps

    private func tick() {
        guard ready else { return }
        let now = Date()
        for job in store.all where job.isWorking && !busy.contains(job.id) {
            if let next = job.nextPoll, next > now { continue }
            advance(job.id)
        }
    }

    private func advance(_ id: String) {
        guard ready, let job = store.job(id), !busy.contains(id) else { return }
        switch job.state {
        case .uploading:
            if job.request.isFullyUploaded {
                if job.sendStarted == nil, job.promptID == nil { Task { await send(id) } }
            } else {
                for slot in job.request.slots where job.request.asset(slot)?.isUploaded == false && !uploading.contains("\(id)|\(slot)") {
                    startUpload(id, slot)
                }
            }
        case .submitted, .queued, .generating:
            if job.promptID != nil { Task { await poll(id) } } else if job.uncertain { Task { await look(id) } }
        default: break
        }
    }

    private func startUpload(_ id: String, _ slot: String) {
        guard let job = store.job(id), let asset = job.request.asset(slot) else { return }
        let key = "\(id)|\(slot)"
        uploading.insert(key)
        let file = folder(of: job).appendingPathComponent(asset.file)
        Task { [weak self] in
            let facts: (md5: String?, bytes: Int64) = await Task.detached(priority: .userInitiated) { (VZAIFiles.md5(of: file), VZAIFiles.size(of: file)) }.value
            guard let self else { return }
            guard let md5 = facts.md5, facts.bytes > 0 else {
                self.uploading.remove(key)
                self.fail(id, "A file for this generation is missing from the phone.", kind: "file")
                return
            }
            guard facts.bytes <= VZAI.largestUpload else {
                self.uploading.remove(key)
                self.fail(id, "The clip is \(facts.bytes / 1_048_576) MB; Astria takes 100 MB at most. Use a shorter stretch, or a smaller \"Largest size sent\" under Advanced. Nothing was sent.", kind: "request")
                return
            }
            let asked = await self.client.ticket(filename: asset.file, bytes: facts.bytes, md5: md5, mime: asset.mime,
                                                 idempotencyKey: "videoza-up-" + UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased())
            guard self.store.job(id)?.state == .uploading else { self.uploading.remove(key); return }
            switch asked {
            case .success(let ticket):
                self.change(id) { $0.request.change(slot) { $0.pendingID = ticket.signedID } }
                VZAITransfers.shared.upload(file, ticket: ticket, job: id, slot: slot)
            case .failure(let problem):
                self.uploading.remove(key)
                if problem.kind == .offline || problem.kind == .limited || problem.kind == .lost || problem.kind == .gateway {
                    self.change(id) { $0.nextPoll = Date().addingTimeInterval(problem.kind == .limited ? VZAIPoll.pause(retryAfter: problem.retryAfter, strikes: 1) : 12); $0.error = problem.message }
                } else {
                    self.fail(id, problem.message + " " + problem.advice + " Nothing was charged.", kind: problem.kind.rawValue)
                }
            }
        }
    }

    private func handle(_ event: VZAITransfers.Event) {
        if case .progress = event {} else if !ready { early.append(event); return }
        switch event {
        case .progress(let id, let fraction):
            progress[id] = fraction
        case .uploaded(let id, let slot, let token):
            // Only the upload this file is *now* waiting on counts: one that was started again has a new id, and
            // the old one finishing must not be taken for it (the request would then name a file not yet there).
            guard let waiting = store.job(id)?.request.asset(slot)?.pendingID, VZAITransfers.token(waiting) == token else { return }
            uploading.remove("\(id)|\(slot)")
            progress[id] = nil
            change(id) { job in job.request.change(slot) { $0.signedID = waiting }; job.error = nil }
            advance(id)
        case .uploadFailed(let id, let slot, let why, let lost):
            uploading.remove("\(id)|\(slot)")
            progress[id] = nil
            guard let job = store.job(id), job.state == .uploading else { return }
            // (A lost connection is tried again several times; a refusal by the storage once more, with a new
            // address — the first may simply have gone stale.)
            if job.attempts < (lost ? 5 : 1) {
                change(id) { $0.attempts += 1; $0.nextPoll = Date().addingTimeInterval(lost ? 10 : 4); $0.error = why + " It will be tried again." }
            } else {
                fail(id, why + " Nothing was charged.", kind: "upload")
            }
        case .downloaded(let id, let file):
            progress[id] = nil
            finish(id, file)
        case .downloadFailed(let id, let why, _):
            progress[id] = nil
            guard let job = store.job(id), job.state == .downloading else { return }
            if job.attempts < 5 {
                // (Asked about again: Astria gives a fresh address for the result.)
                change(id) { $0.attempts += 1; $0.state = .generating; $0.nextPoll = Date().addingTimeInterval(6) }
            } else {
                fail(id, why + " The video is still at Astria: tap Try Again to fetch it.", kind: "download")
            }
        }
    }

    /// **The request that costs money.** Once per job.
    private func send(_ id: String) async {
        guard !busy.contains(id), let job = store.job(id), job.state == .uploading, job.promptID == nil, job.sendStarted == nil,
              job.request.isFullyUploaded else { return }
        let fields: [(name: String, value: String)]
        var tune: Int?
        if job.request.action == .frame {
            guard let model = catalog.imageModel(job.request.imageModel ?? VZAI.frameModel) else {
                fail(id, "Astria no longer lists that image model. Nothing was sent.", kind: "request"); return
            }
            fields = job.request.imageFields(model: model)
            tune = model.tuneID
        } else {
            guard let family = catalog.family(job.request.family) else {
                fail(id, "Astria no longer lists that model. Nothing was sent.", kind: "request"); return
            }
            // (Checked once more, on the files as they really are: nothing is sent that the model won't take.)
            let problems = job.request.problems(for: family)
            if !problems.isEmpty { fail(id, problems.joined(separator: " ") + " Nothing was sent.", kind: "request"); return }
            fields = job.request.videoFields(for: family)
            tune = catalog.live ? catalog.defaultTuneID : nil
        }
        busy.insert(id)
        defer { busy.remove(id) }
        // On disk first: if the app dies with the request out, it is found again as "may have been accepted".
        change(id) { $0.sendStarted = Date(); $0.tuneID = tune; $0.error = nil }
        let done = backgroundTime("Videoza.ai.send")
        defer { done() }
        let result = await client.create(fields: fields, tune: tune, idempotencyKey: job.idempotencyKey)
        switch result {
        case .accepted(let prompt):
            change(id) {
                $0.promptID = prompt.id; $0.costMC = prompt.costMC; $0.submittedAt = Date(); $0.state = .submitted
                $0.uncertain = false; $0.polls = 0; $0.nextPoll = Date().addingTimeInterval(VZAIPoll.wait(after: 0)); $0.error = nil
            }
            if prompt.isSettled { take(prompt, for: id) }
            // (Sent from the background — a finished upload woke the app: iOS is asked for a look-in later.)
            if UIApplication.shared.applicationState != .active { wentAway() }
            Task { await refreshBalance() }
        case .refused(let problem):
            if problem.kind == .limited {
                // (The door's answer, not Astria's: it went no further. Waited out, then sent — the same key.)
                change(id) { $0.sendStarted = nil; $0.nextPoll = Date().addingTimeInterval(VZAIPoll.pause(retryAfter: problem.retryAfter, strikes: 1)); $0.error = problem.message }
            } else {
                change(id) { $0.sendStarted = nil }
                fail(id, problem.message + " " + problem.advice, kind: problem.kind.rawValue)
            }
        case .notSent(let problem):
            change(id) { $0.sendStarted = nil; $0.nextPoll = Date().addingTimeInterval(10); $0.error = problem.message + " It will be sent when there is a connection." }
        case .unknown(let problem):
            change(id) {
                $0.uncertain = true; $0.state = .submitted; $0.submittedAt = Date(); $0.polls = 0
                $0.nextPoll = Date().addingTimeInterval(6); $0.error = problem.message
            }
        }
    }

    /// Looks at Astria for a request whose answer never came.
    private func look(_ id: String) async {
        guard !busy.contains(id), let job = store.job(id), job.uncertain, job.promptID == nil else { return }
        busy.insert(id)
        defer { busy.remove(id) }
        let taken = Set(store.all.filter { $0.id != id }.compactMap(\.promptID))
        let found = await client.find(prompt: job.request.prompt, seed: job.request.seed, since: job.sendStarted ?? job.createdAt, excluding: taken)
        switch found {
        case .success(let prompt?):
            change(id) {
                $0.promptID = prompt.id; $0.costMC = prompt.costMC; $0.uncertain = false; $0.error = nil
                $0.state = .submitted; $0.submittedAt = $0.submittedAt ?? Date()
                $0.polls = 0; $0.nextPoll = Date()
            }
            take(prompt, for: id)
        case .success(nil):
            change(id) {
                $0.polls += 1
                $0.nextPoll = Date().addingTimeInterval(VZAIPoll.wait(after: $0.polls + 3))
                if $0.polls >= 4 { $0.error = "Astria shows no generation for this. It was probably never received." }
                // (Some forty looks — half an hour with the app open: it isn't there. It stops here; Look Again and
                // Send Again remain.)
                if $0.polls >= 40, $0.state == .submitted {
                    $0.state = .failed; $0.errorKind = "lost"; $0.finishedAt = Date()
                    $0.error = "No answer came back when this was sent, and Astria shows no generation for it — it was almost certainly never received, and nothing charged."
                }
            }
        case .failure(let problem):
            change(id) { $0.polls += 1; $0.nextPoll = Date().addingTimeInterval(VZAIPoll.wait(after: $0.polls + 3)); $0.error = problem.message }
        }
    }

    private func poll(_ id: String) async {
        guard !busy.contains(id), let job = store.job(id), job.isOutstanding, job.state != .downloading, let prompt = job.promptID else { return }
        busy.insert(id)
        defer { busy.remove(id) }
        switch await client.prompt(prompt) {
        case .success(let now):
            take(now, for: id)
        case .failure(let problem):
            let held = await VZAIGate.shared.held
            change(id) {
                $0.polls += 1
                $0.nextPoll = Date().addingTimeInterval(max(held, VZAIPoll.wait(after: $0.polls)))
                $0.error = problem.kind == .offline ? nil : problem.message
                // (A day with no end to it: Astria keeps results 30 days, so it can still be brought in later.)
                if let sent = $0.submittedAt, Date().timeIntervalSince(sent) > 86_400 {
                    $0.state = .failed; $0.error = "Astria hasn't finished this after a day. It can still be looked for under At Astria."; $0.errorKind = "timeout"
                }
            }
        }
    }

    /// What Astria says about a job's prompt, acted on.
    private func take(_ prompt: VZAIReply.Prompt, for id: String) {
        guard let job = store.job(id), job.isOutstanding, job.state != .downloading else { return }
        if let why = prompt.failure, !prompt.isDone {
            change(id) { $0.state = .failed; $0.error = why; $0.errorKind = "astria"; $0.finishedAt = Date(); if let c = prompt.costMC { $0.costMC = c } }
            tell(id, "AI Director", "A generation failed: \(why)")
            return
        }
        // Which of what Astria lists is the result. (It lists everything a prompt made in one array — for a video
        // that can include the picture it started from — so the first entry is not assumed to be it.)
        let rejected = Set(job.rejected ?? [])
        if let address = prompt.candidates(video: job.isVideo, rejected: rejected).first {
            // (Named for what it turns out to be once it is here — `finish` looks at the file itself.)
            let dest = folder(of: job).appendingPathComponent("result.part")
            let key = VZAIReply.key(of: address)
            change(id) { $0.state = .downloading; $0.error = nil; $0.fetching = key; if let c = prompt.costMC { $0.costMC = c } }
            // (The address is used here and kept nowhere: it is a key to the video.)
            VZAITransfers.shared.download(address, job: id, to: dest)
            return
        }
        if !prompt.media.isEmpty {
            // Astria lists something, and none of it is the result.
            if !job.isVideo {
                fail(id, "What Astria lists for this isn't a picture.", kind: "result")
                return
            }
            if job.polls > 45 {
                fail(id, "Astria lists a picture for this generation but no video. If the video is on astria.ai, Try Again looks once more.", kind: "result")
                return
            }
        }
        let waitingForVideo = !prompt.media.isEmpty
        change(id) {
            $0.state = prompt.started == false ? .queued : .generating
            $0.polls += 1
            $0.nextPoll = Date().addingTimeInterval(VZAIPoll.wait(after: $0.polls))
            $0.error = waitingForVideo ? "Astria has the first picture; the video isn't listed yet." : nil
            if let c = prompt.costMC { $0.costMC = c }
            // (A day with no end to it. Astria keeps results 30 days: it can be followed again, or brought in later.)
            if let sent = $0.submittedAt, Date().timeIntervalSince(sent) > 86_400 {
                $0.state = .failed; $0.errorKind = "timeout"; $0.finishedAt = Date()
                $0.error = "Astria hasn't finished this after a day. Try Again follows it once more."
            }
        }
    }

    /// A result has arrived: it is looked at before it is called ready.
    private func finish(_ id: String, _ file: URL) {
        guard let job = store.job(id) else { try? FileManager.default.removeItem(at: file); return }
        // (Only a job that is waiting for its result: a second copy arriving late changes nothing.)
        guard job.state == .downloading else { return }
        let isVideo = job.isVideo
        Task { [weak self] in
            // What the file **is**, by its first bytes — not by its name, nor by what it was listed as.
            let looked: (what: VZAIReply.Sniffed, bytes: Int64) = await Task.detached(priority: .userInitiated) {
                var head = Data()
                if let handle = try? FileHandle(forReadingFrom: file) {
                    head = (try? handle.read(upToCount: 32)) ?? Data()
                    try? handle.close()
                }
                return (VZAIReply.sniff(head), VZAIFiles.size(of: file))
            }.value
            guard let self else { return }
            guard self.store.job(id)?.state == .downloading else { return }
            let what = looked.what
            let size = ByteCountFormatter.string(fromByteCount: looked.bytes, countStyle: .file)

            if isVideo, what == .webm {
                try? FileManager.default.removeItem(at: file)
                self.fail(id, "Astria's result is a WebM video, which an iPhone can't open. It is still at Astria.", kind: "result")
                return
            }
            if (isVideo && what.isPicture) || (!isVideo && what.isVideo) {
                // Not the result, but a real file: the picture a video was made from, say. It is set aside, and
                // the prompt is asked about again — for another entry, or for the video when Astria lists it.
                try? FileManager.default.removeItem(at: file)
                self.change(id) {
                    if let key = $0.fetching { $0.rejected = ($0.rejected ?? []) + [key] }
                    $0.fetching = nil
                    $0.state = .generating
                    $0.nextPoll = Date().addingTimeInterval(2)
                }
                return
            }
            if what == .text {
                // The address answered with a page or a message (an address gone stale, a check at the door).
                try? FileManager.default.removeItem(at: file)
                if (self.store.job(id)?.attempts ?? 9) < 4 {
                    self.change(id) { $0.attempts += 1; $0.fetching = nil; $0.state = .generating; $0.nextPoll = Date().addingTimeInterval(8) }
                } else {
                    self.fail(id, "Astria's address for the result gave back a web page or a message (\(size)), not a file. The result is still at Astria: Try Again fetches it.", kind: "result")
                }
                return
            }

            // Named for what it is (the system opens a file by its ending).
            let ending = what.ending ?? (isVideo ? "mp4" : "jpg")
            let named = file.deletingLastPathComponent().appendingPathComponent("result." + ending)
            if named.path != file.path {
                try? FileManager.default.removeItem(at: named)
                try? FileManager.default.moveItem(at: file, to: named)
            }
            let kept = FileManager.default.fileExists(atPath: named.path) ? named : file

            var facts: VZAIMedia.Facts?
            var sound = false
            if isVideo {
                facts = await VZAIMedia.facts(of: kept)
                if (facts?.seconds ?? 0) <= 0.05 { facts = nil }
                sound = facts?.hasSound ?? false
            } else {
                let dimensions: (Int, Int)? = await Task.detached(priority: .userInitiated) {
                    guard let source = CGImageSourceCreateWithURL(kept as CFURL, nil),
                          let p = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
                          let w = p[kCGImagePropertyPixelWidth] as? Int, let h = p[kCGImagePropertyPixelHeight] as? Int else { return nil }
                    return (w, h)
                }.value
                if let dimensions { facts = VZAIMedia.Facts(width: dimensions.0, height: dimensions.1) }
            }
            guard self.store.job(id)?.state == .downloading else { return }
            guard let facts else {
                try? FileManager.default.removeItem(at: kept)
                if (self.store.job(id)?.attempts ?? 9) < 2 {
                    // (Once more: a download cut short looks like this.)
                    self.change(id) { $0.attempts += 1; $0.fetching = nil; $0.state = .generating; $0.nextPoll = Date().addingTimeInterval(8) }
                } else {
                    self.fail(id, "What came back from Astria is \(what.words) (\(size)) that this iPhone can't open as a \(isVideo ? "video" : "picture"). It is still at Astria.", kind: "result")
                }
                return
            }
            self.change(id) {
                $0.resultFile = kept.lastPathComponent
                $0.resultSeconds = isVideo ? facts.seconds : nil
                $0.resultWidth = facts.width; $0.resultHeight = facts.height; $0.resultHasSound = sound
                $0.fetching = nil
                $0.state = .ready; $0.finishedAt = Date(); $0.error = nil
            }
            self.tell(id, "AI Director", "\"\(self.store.job(id)?.title ?? "Your generation")\" is ready to look at.")
        }
    }

    private func fail(_ id: String, _ why: String, kind: String) {
        change(id) { $0.state = .failed; $0.error = why; $0.errorKind = kind; $0.finishedAt = Date() }
    }

    /// A notification (shown over the app too, whatever screen is up — `VZAINotices`), and a line for the
    /// editor's toast when the app is in front.
    private func tell(_ id: String, _ title: String, _ body: String) {
        if UIApplication.shared.applicationState == .active { notice = body }
        guard prefs.notify else { return }
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        content.sound = .default
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "Videoza.ai." + id, content: content, trigger: nil))
    }
}

/// One stretch of background time, ended once — by the work finishing or by iOS calling time.
@MainActor final class VZAIBackgroundTime {
    var id: UIBackgroundTaskIdentifier = .invalid
    func end() {
        guard id != .invalid else { return }
        UIApplication.shared.endBackgroundTask(id)
        id = .invalid
    }
}
