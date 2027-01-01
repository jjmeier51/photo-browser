import SwiftUI
import AVFoundation
import PhotosUI
import ImageIO
import UniformTypeIdentifiers
import UIKit

/// How AI Director is opened.
enum VZAIStart: Identifiable, Equatable {
    /// On the selected clip.
    case clip(String)
    /// With nothing selected: new footage.
    case new
    /// Straight to the queue (a finished generation's notice was tapped; Home's button).
    case queue
    var id: String {
        switch self {
        case .clip(let id): return "clip-" + id
        case .new: return "new"
        case .queue: return "queue"
        }
    }
}

/// A picture, video or sound the person picked as a reference — already a file of our own in a temporary place.
nonisolated struct VZAIPicked: Identifiable, Equatable {
    let id = UUID()
    var url: URL
    var seconds: Double?
    var thumb: UIImage?
    static func == (a: VZAIPicked, b: VZAIPicked) -> Bool { a.id == b.id }
}

// MARK: - The form

/// Everything the AI Director screen is holding before Generate is pressed, and how that becomes a request.
@MainActor @Observable
final class VZAIFormModel {
    let session: VEEditorSession
    let director = VZAIDirector.shared
    let clip: VEClip?
    let source: VEMediaSource?
    let url: URL?
    let actions: [VZAIAction]
    /// The clip's stretch of its video file (seconds of the file), and what is chosen inside it.
    let lower: Double
    let upper: Double
    var start: Double
    var end: Double

    var action: VZAIAction { didSet { if action != oldValue { actionChanged() } } }
    var text = "" { didSet { rebuild() } }
    var prepared = ""
    /// The person changed the prepared words themselves: they are theirs now, and no longer rewritten.
    var ownWords = false
    var recipe: VZAIPrompt.Recipe? { didSet { rebuild() } }
    var recipeWhat = "" { didSet { rebuild() } }
    var preset: String? = "morph" { didSet { rebuild() } }
    var extendAt: VZAIPrompt.End = .end { didSet { rebuild() } }
    var familyID: String { didSet { if familyID != oldValue { familyChanged() } } }
    var resolution: String?
    var duration: Int?
    var aspect: String?
    var first: VZAIPicked? { didSet { rebuild() } }
    var last: VZAIPicked? { didSet { rebuild() } }
    var pictures: [VZAIPicked] = []
    var videos: [VZAIPicked] = []
    var sounds: [VZAIPicked] = []
    var imageModel = VZAI.frameModel
    /// "Edit a frame": the moment of the video (seconds of the file) whose frame is sent — where the playhead
    /// was when AI Director was opened, and movable on the screen.
    var frameMoment: Double
    var facts: VZAIMedia.Facts?
    var composing = false
    var busy = false
    var message: String?
    var confirming: Confirmation?

    struct Confirmation: Identifiable {
        let id = UUID()
        var title: String
        var lines: [String]
        var drafts: [VZAIDraft]
    }

    init(session: VEEditorSession, start: VZAIStart) {
        self.session = session
        var clip: VEClip?
        if case .clip(let id) = start, let c = session.project.mainClip(id), c.kind == .video, !c.reversed { clip = c }
        self.clip = clip
        source = clip.flatMap { session.project.source($0.mediaId) }
        url = source.map { session.store.resolve($0.path, package: session.document.packageURL) }
        lower = clip.map { VETimeUtil.seconds($0.sourceRange.start) } ?? 0
        upper = clip.map { VETimeUtil.seconds($0.sourceRange.end) } ?? 0
        self.start = lower
        end = upper
        // (The playhead, if it is on this clip; else the clip's middle.)
        var moment = (lower + upper) / 2
        if let c = clip, let at = session.project.mainStart(of: c.id) {
            let offset = session.playback.currentTime - at
            if offset >= 0, offset <= c.timelineDuration { moment = VETimeUtil.seconds(c.sourceTime(atOffset: offset)) }
        }
        frameMoment = max(lower, min(upper, moment))
        var list: [VZAIAction] = []
        if clip != nil {
            list = [.edit, .extend]
            if let c = clip, let i = session.project.mainIndex(of: c.id), i + 1 < session.project.tracks.main.count { list.append(.transition) }
            list += [.frame, .broll, .generate, .animate]
        } else {
            list = session.project.tracks.main.isEmpty ? [.generate, .animate] : [.generate, .animate, .broll]
        }
        actions = list
        action = list[0]
        let prefs = VZAIDirector.shared.prefs
        familyID = prefs.families[list[0].rawValue] ?? prefs.family
        resolution = prefs.resolutions[familyID]
        if let url { Task { [weak self] in let f = await VZAIMedia.facts(of: url); self?.facts = f } }
        clampToFamily()
        if action == .generate || action == .broll { aspect = canvasAspect() }
    }

    /// Whether this kind of job takes reference pictures and sounds (and so shows the card for them).
    var takesReferences: Bool { [.generate, .broll, .animate, .edit].contains(action) }

    var family: VZAIFamily? { director.catalog.family(familyID) }
    var seconds: Double { max(0, end - start) }
    var usesClip: Bool { action == .edit }
    /// The longest stretch the family takes in one go, and the shortest.
    var longest: Double? { family.flatMap { $0.inputVideoMax ?? $0.referenceVideosMaxTotal } }
    var shortest: Double { family?.inputVideoMin ?? 1 }

    private func actionChanged() {
        let prefs = director.prefs
        if let kept = prefs.families[action.rawValue], director.catalog.family(kept) != nil { familyID = kept }
        ownWords = false
        // (New footage starts in the project's own shape — shown as chosen, and changeable; "Auto" sends none.)
        if (action == .generate || action == .broll), aspect == nil { aspect = canvasAspect() }
        clampToFamily()
        rebuild()
    }

    private func familyChanged() {
        resolution = director.prefs.resolutions[familyID]
        clampToFamily()
    }

    /// What was chosen for another family is dropped where this one doesn't have it (nothing is sent that a
    /// family doesn't take).
    private func clampToFamily() {
        guard let f = family else { return }
        if let r = resolution, !f.resolutions.contains(r) { resolution = nil }
        if let a = aspect, !(f.aspectRatios ?? []).contains(a) { aspect = nil }
        if !f.supportsLastFrame, action == .animate { last = nil }
    }

    /// The dedicated edit model to point at when an edit is being made with a model that isn't one.
    var suggestion: VZAIFamily? {
        guard action == .edit, let f = family, !f.isEdit else { return nil }
        return VZAI.featured.compactMap { director.catalog.family($0) }.first { $0.isEdit }
    }

    // MARK: The words

    private var instruction: String {
        if action == .edit, let recipe {
            let said = recipe.instruction(recipeWhat)
            return [said, text].filter { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }.joined(separator: ". ")
        }
        return text
    }

    private func composed() -> String {
        let said = instruction
        switch action {
        case .edit: return VZAIPrompt.edit([said])
        case .generate, .broll: return VZAIPrompt.generate(said)
        case .animate: return VZAIPrompt.animate(said, hasLast: last != nil)
        case .extend: return VZAIPrompt.extend(extendAt, said, hasFootage: false)
        case .transition: return VZAIPrompt.transition(preset, custom: said)
        case .frame:
            let t = said.trimmingCharacters(in: .whitespacesAndNewlines)
            return t.isEmpty ? "" : t + (".!?".contains(t.last ?? ".") ? "" : ".") + " Keep everything else in the picture exactly as it is."
        }
    }

    /// The words with nothing added to them — except where the words *are* a ready-made move (a transition's
    /// preset) or there are none (an extension with nothing typed), which have to be said somehow.
    private func plain() -> String {
        let said = instruction.trimmingCharacters(in: .whitespacesAndNewlines)
        switch action {
        case .transition:
            let move = VZAIPrompt.transitions.first { $0.id == preset }?.say ?? ""
            return [move, said].filter { !$0.isEmpty }.joined(separator: " ")
        case .extend: return said.isEmpty ? composed() : said
        default: return said
        }
    }

    private func rebuild() {
        guard !ownWords else { return }
        prepared = director.prefs.prepare ? composed() : plain()
    }

    func preparationChanged() { ownWords = false; rebuild() }
    func resetWords() { ownWords = false; rebuild() }

    /// Astria's own writer, when asked.
    func askAstria() async {
        let brief = instruction.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !brief.isEmpty, !composing else { return }
        composing = true
        defer { composing = false }
        switch await director.compose(brief) {
        case .success(let words): prepared = words; ownWords = true
        case .failure(let problem): message = problem.message + " " + problem.advice
        }
    }

    // MARK: The request

    private func baseRequest() -> VZAIRequest {
        var r = VZAIRequest()
        r.action = action
        r.family = familyID
        // (Said outright, so that what a generation cost can be matched with the next one like it.)
        r.resolution = (family?.resolutions.isEmpty ?? true) ? nil : (resolution ?? family?.defaultResolution)
        r.instructions = [instruction.trimmingCharacters(in: .whitespacesAndNewlines)].filter { !$0.isEmpty }
        r.prompt = prepared.trimmingCharacters(in: .whitespacesAndNewlines)
        r.generateAudio = director.prefs.generateAudio && (family?.generatesAudio ?? false)
        r.expand = director.prefs.expand
        if action == .frame { r.imageModel = imageModel }
        return r
    }

    /// The shape nearest the project's own among those the family makes ("" is the family's "as the media is").
    private func canvasAspect() -> String? {
        guard let allowed = family?.aspectRatios?.filter({ !$0.isEmpty }), !allowed.isEmpty else { return nil }
        let want = session.project.settings.canvas.aspect
        func value(_ s: String) -> Double {
            let p = s.split(separator: ":").compactMap { Double($0) }
            return p.count == 2 && p[1] > 0 ? p[0] / p[1] : 1
        }
        return allowed.min { abs(log(value($0) / want)) < abs(log(value($1) / want)) }
    }

    /// What is wrong, before anything is made or sent (the same checks the job makes again on the real files).
    var problems: [String] {
        guard let family else { return ["Choose a model."] }
        var out: [String] = []
        if !director.hasKey { out.append("Enter your Astria API key in Videoza's Settings first.") }
        var r = baseRequest()
        switch action {
        case .edit:
            guard url != nil else { return ["Select a video clip to edit."] }
            // (A stretch longer than the model takes is sent in pieces, each within its limits: checked as one piece.)
            let piece = longest.map { min(seconds, $0) } ?? seconds
            r.videos = [VZAIAsset(file: "", mime: "video/mp4", seconds: piece)]
        case .generate, .broll:
            r.duration = duration
            r.videos = videos.map { VZAIAsset(file: "", mime: "video/mp4", seconds: $0.seconds) }
        case .animate:
            if first == nil { out.append("Choose the picture to start from.") }
            r.firstFrame = first.map { _ in VZAIAsset(file: "", mime: "image/jpeg") }
            r.lastFrame = last.map { _ in VZAIAsset(file: "", mime: "image/jpeg") }
        case .extend:
            if extendAt == .end { r.firstFrame = VZAIAsset(file: "", mime: "image/jpeg") } else { r.lastFrame = VZAIAsset(file: "", mime: "image/jpeg") }
        case .transition:
            r.firstFrame = VZAIAsset(file: "", mime: "image/jpeg"); r.lastFrame = VZAIAsset(file: "", mime: "image/jpeg")
        case .frame:
            if director.catalog.imageModel(imageModel) == nil { out.append("Astria doesn't list that image model.") }
            if r.prompt.isEmpty { out.append("Say what you want, in words.") }
            return out
        }
        if takesReferences {
            r.images = pictures.map { _ in VZAIAsset(file: "", mime: "image/jpeg") }
            r.audios = sounds.map { VZAIAsset(file: "", mime: "audio/mp4", seconds: $0.seconds) }
        }
        return out + r.problems(for: family)
    }

    /// What this has cost before, in words — or that nothing is known.
    var costLine: String {
        if action == .frame { return "Astria shows a picture's cost once it is accepted." }
        let length: Double? = action == .edit ? (longest.map { min(seconds, $0) } ?? seconds) : duration.map(Double.init)
        if let known = director.known(family: familyID, resolution: baseRequest().resolution, seconds: length) {
            let each = known.dollars < 1 ? String(format: "%.0f¢", known.dollars * 100) : String(format: "$%.2f", known.dollars)
            return "About \(each) — what \(known.scaled ? "this works out to at the rate" : "the same") your \(known.from) earlier generation\(known.from == 1 ? "" : "s") cost."
        }
        return "Astria publishes no price for this model. The cost is shown as soon as it accepts the generation."
    }

    // MARK: Generate

    /// Works out what would be sent and asks before sending (always, when it is more than one generation).
    /// True when it was sent there and then (no question was asked).
    @discardableResult func prepareToGenerate() async -> Bool {
        guard !busy, problems.isEmpty else { return false }
        busy = true
        defer { busy = false }
        let drafts = await makeDrafts()
        guard !drafts.isEmpty else { if message == nil { message = "That couldn't be made ready." }; return false }
        if director.prefs.confirm || drafts.count > 1 {
            var lines: [String] = []
            let f = family
            lines.append(action == .frame ? (director.catalog.imageModel(imageModel)?.title ?? imageModel) : (f?.title ?? familyID))
            if action != .frame, let r = resolution ?? f?.defaultResolution { lines.append(r) }
            if drafts.count > 1 {
                lines.append("\(drafts.count) generations — the stretch is longer than the model takes in one, so it is made in \(drafts.count) pieces.")
            } else if action == .edit {
                lines.append(String(format: "%.1f s of footage", seconds))
            } else if let d = duration { lines.append("\(d) s") }
            lines.append(drafts.count > 1 ? "Each piece: " + costLine : costLine)
            if let mc = director.balanceMC { lines.append("Balance: " + VZAICosts.text(mc)) }
            confirming = Confirmation(title: drafts.count > 1 ? "Send \(drafts.count) generations?" : "Send this to Astria?", lines: lines, drafts: drafts)
            return false
        }
        return send(drafts) > 0
    }

    /// Returns how many were started.
    @discardableResult func send(_ drafts: [VZAIDraft]) -> Int {
        var started = 0
        for d in drafts where director.start(d) != nil { started += 1 }
        if started == 0 {
            message = director.notice ?? "That couldn't be started."
            director.notice = nil
            return 0
        }
        var prefs = director.prefs
        prefs.family = familyID
        prefs.families[action.rawValue] = familyID
        if let r = resolution { prefs.resolutions[familyID] = r }
        director.prefs = prefs
        return started
    }

    private func makeDrafts() async -> [VZAIDraft] {
        var base = VZAIDraft()
        base.request = baseRequest()
        base.audio = director.prefs.audio
        base.cut = director.prefs.cut
        base.maxSide = director.prefs.maxSide
        base.projectID = session.project.id.uuidString
        base.projectName = session.project.name
        // (Only where the screen shows them: a picture added for one kind of job isn't sent unseen with another.)
        if takesReferences {
            for p in pictures { base.stages.append(.file(slot: "image", url: p.url, seconds: nil)) }
            for s in sounds { base.stages.append(.file(slot: "audio", url: s.url, seconds: s.seconds)) }
        }
        let frame = VETimeUtil.frame(session.project.settings.frameRate)
        switch action {
        case .edit:
            guard let clip, let source, let url else { return [] }
            var pieces = [VZAIPlan.Piece(start: start, seconds: seconds)]
            if let longest, seconds > longest + 0.05 {
                let cuts = await VZAIMedia.sceneCuts(in: url, start: start, seconds: seconds)
                pieces = VZAIPlan.pieces(start: start, seconds: seconds, cuts: cuts, shortest: max(shortest, 2), longest: longest)
            }
            let group = pieces.count > 1 ? UUID().uuidString : nil
            return pieces.enumerated().map { n, piece in
                var d = base
                d.clipID = clip.id; d.mediaID = source.id
                d.sourceStart = piece.start; d.sourceSeconds = piece.seconds
                d.group = group; d.piece = group == nil ? nil : n
                // (The clip itself first, so that it is @Video1 whatever else is sent along.)
                d.stages.insert(.stretch(url: url, start: piece.start, seconds: piece.seconds, sound: director.prefs.sendSound), at: 0)
                return d
            }
        case .generate, .broll:
            var d = base
            d.request.duration = duration
            d.request.aspect = aspect
            for v in videos { d.stages.append(.file(slot: "video", url: v.url, seconds: v.seconds)) }
            d.clipID = clip?.id
            return [d]
        case .animate:
            guard let first else { return [] }
            var d = base
            d.request.duration = duration
            d.request.aspect = aspect
            d.stages.append(.file(slot: "first", url: first.url, seconds: nil))
            if let last { d.stages.append(.file(slot: "last", url: last.url, seconds: nil)) }
            d.clipID = clip?.id
            return [d]
        case .extend:
            guard let clip, let at = session.project.mainStart(of: clip.id) else { return [] }
            var d = base
            d.request.duration = duration
            // The frame the viewer sees at that end of the clip — looks, crop and all.
            let time = extendAt == .end ? at + clip.timelineDuration - frame : at
            guard let shot = await session.aiTimelineFrame(at: time) else { message = "The clip's frame couldn't be drawn."; return [] }
            d.stages.append(.file(slot: extendAt == .end ? "first" : "last", url: shot, seconds: nil))
            d.clipID = clip.id
            d.afterClipID = extendAt == .end ? clip.id : nil
            return [d]
        case .transition:
            guard let clip, let at = session.project.mainStart(of: clip.id) else { return [] }
            var d = base
            d.request.duration = duration
            let seam = at + clip.timelineDuration
            guard let a = await session.aiTimelineFrame(at: seam - frame), let b = await session.aiTimelineFrame(at: seam + frame / 2) else {
                message = "The two frames couldn't be drawn."; return []
            }
            d.stages.append(.file(slot: "first", url: a, seconds: nil))
            d.stages.append(.file(slot: "last", url: b, seconds: nil))
            d.clipID = clip.id
            d.afterClipID = clip.id
            return [d]
        case .frame:
            guard let clip, let source, let url else { return [] }
            var d = base
            let moment = frameMoment
            d.stages = [.frame(slot: "first", url: url, at: moment)]
            d.clipID = clip.id; d.mediaID = source.id
            d.sourceStart = moment
            return [d]
        }
    }
}

// MARK: - The sheet

/// The sheet. (The form behind it is made once, when the sheet appears — not each time the editor under it
/// redraws, which is when this view's `init` runs.)
struct VZAIDirectorSheet: View {
    let session: VEEditorSession
    let start: VZAIStart
    @State private var model: VZAIFormModel?

    var body: some View {
        Group {
            if let model {
                VZAIDirectorBody(session: session, model: model, onQueue: start == .queue)
            } else {
                VZTheme.background.ignoresSafeArea()
            }
        }
        .onAppear { if model == nil { model = VZAIFormModel(session: session, start: start) } }
    }
}

struct VZAIDirectorBody: View {
    let session: VEEditorSession
    let model: VZAIFormModel
    @State private var tab: Int
    @State private var path = NavigationPath()
    @State private var loop = VZAILoop()
    @State private var picking: Pick?
    @State private var pickSound = false
    @State private var showAdvanced = false
    @State private var showWords = false
    @Environment(\.dismiss) private var dismiss
    private let director = VZAIDirector.shared

    enum Pick: String, Identifiable { case first, last, pictures, videos; var id: String { rawValue } }

    init(session: VEEditorSession, model: VZAIFormModel, onQueue: Bool) {
        self.session = session
        self.model = model
        _tab = State(initialValue: onQueue ? 1 : 0)
    }

    var body: some View {
        @Bindable var model = model
        NavigationStack(path: $path) {
            Group {
                if tab == 0 { create } else { VZAIQueueView(session: session, hooks: hooks) }
            }
            .background(VZTheme.background.ignoresSafeArea())
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .principal) {
                    Picker("", selection: $tab) {
                        Text("Create").tag(0)
                        Text(director.working.isEmpty && director.waitingForReview.isEmpty ? "Queue" : "Queue (\(director.working.count + director.waitingForReview.count))").tag(1)
                    }
                    .pickerStyle(.segmented).frame(width: 230)
                }
                ToolbarItem(placement: .topBarLeading) { Button("Close") { dismiss() } }
            }
        }
        .preferredColorScheme(.dark)
        .tint(VZTheme.accent)
        .onAppear {
            if let url = model.url, model.clip != nil { loop.load(url, start: model.start, end: model.end) }
            Task { await director.refreshBalance() }
        }
        .onDisappear { loop.stop() }
        .onChange(of: tab) { _, now in
            if now != 0 { loop.pause() }
            path = NavigationPath()
        }
        .onChange(of: model.action) { _, now in
            loop.pause()
            if now == .frame { loop.range(start: model.lower, end: model.upper, show: model.frameMoment) }
            else if now == .edit { loop.range(start: model.start, end: model.end, show: model.start) }
        }
        .sheet(item: $picking) { kind in
            VZAIPhotoPicker(videos: kind == .videos, limit: kind == .first || kind == .last ? 1 : 6) { picked in
                switch kind {
                case .first: model.first = picked.first ?? model.first
                case .last: model.last = picked.first ?? model.last
                case .pictures: model.pictures.append(contentsOf: picked)
                case .videos: model.videos.append(contentsOf: picked)
                }
            }
            .ignoresSafeArea()
        }
        .fileImporter(isPresented: $pickSound, allowedContentTypes: [.audio]) { result in
            guard case .success(let url) = result else { return }
            Task { if let picked = await VZAIPicks.sound(from: url) { model.sounds.append(picked) } }
        }
        .alert(model.confirming?.title ?? "", isPresented: Binding(get: { model.confirming != nil }, set: { if !$0 { model.confirming = nil } }), presenting: model.confirming) { c in
            Button("Send") {
                if model.send(c.drafts) > 0 { tab = 1 }
                model.confirming = nil
            }
            Button("Not now", role: .cancel) { model.confirming = nil }
        } message: { c in Text(c.lines.joined(separator: "\n")) }
        .alert("AI Director", isPresented: Binding(get: { model.message != nil }, set: { if !$0 { model.message = nil } })) {
            Button("OK", role: .cancel) { model.message = nil }
        } message: { Text(model.message ?? "") }
    }

    /// What a result's review can ask of this sheet.
    private var hooks: VZAIReviewHooks {
        VZAIReviewHooks(close: { dismiss() }, animate: { picture in
            Task {
                guard let made = await VZAIPicks.picture(from: picture) else { return }
                model.action = .animate
                model.first = VZAIPicked(url: made.file, seconds: nil, thumb: made.thumb)
                path = NavigationPath()
                tab = 0
            }
        })
    }

    // MARK: Create

    private var create: some View {
        @Bindable var model = model
        return VStack(spacing: 0) {
            ScrollView {
                VStack(spacing: 14) {
                    actions
                    if model.clip != nil, [.edit, .extend, .frame, .transition].contains(model.action) { preview }
                    words
                    modelCard
                    settings
                    if model.takesReferences { references }
                    if model.action != .frame { sound }
                    advanced
                }
                .padding(.horizontal, 14).padding(.top, 10).padding(.bottom, 18)
            }
            .scrollDismissesKeyboard(.interactively)
            foot
        }
    }

    private var actions: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(model.actions) { a in
                    Button { model.action = a } label: {
                        Label(a.title, systemImage: a.symbol).font(.caption.weight(.semibold)).lineLimit(1)
                            .padding(.horizontal, 12).padding(.vertical, 9)
                            .background(model.action == a ? VZTheme.accent : VZTheme.raised, in: Capsule())
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }

    private var preview: some View {
        @Bindable var model = model
        return VStack(spacing: 10) {
            ZStack {
                Color.black
                VZAILoopView(player: loop.player)
                if !loop.isPlaying, model.action != .frame {
                    Image(systemName: "play.fill").font(.title2).padding(14).vzGlassOverMedia(Circle())
                }
            }
            .aspectRatio(previewAspect, contentMode: .fit)
            .frame(maxHeight: 300)
            .clipShape(RoundedRectangle(cornerRadius: 14))
            .contentShape(Rectangle())
            .onTapGesture { if model.action != .frame { loop.toggle() } }
            if model.action == .edit {
                VZAIRangeBar(lower: model.lower, upper: model.upper, start: $model.start, end: $model.end, least: min(1, model.upper - model.lower)) { movedStart in
                    loop.range(start: model.start, end: model.end, show: movedStart ? model.start : max(model.start, model.end - 0.6))
                }
                HStack {
                    Text("\(Self.clock(model.start)) – \(Self.clock(model.end))").font(.caption.monospacedDigit())
                    Spacer()
                    Text(String(format: "%.1f s", model.seconds)).font(.caption.weight(.semibold).monospacedDigit())
                    if model.start > model.lower + 0.01 || model.end < model.upper - 0.01 {
                        Button("Whole clip") { model.start = model.lower; model.end = model.upper; loop.range(start: model.start, end: model.end, show: model.start) }
                            .font(.caption)
                    }
                }
                if let longest = model.longest, model.seconds > longest + 0.05 {
                    note("\(model.family?.title ?? "This model") takes \(Int(longest)) s at a time, so this stretch is made in pieces — you are shown how many before anything is sent.")
                }
                if model.facts?.hdr == true {
                    note("This clip is HDR. The models work in standard range: it is sent in standard range, and what comes back is standard range.")
                }
            } else if model.action == .frame {
                Slider(value: Binding(get: { model.frameMoment }, set: { model.frameMoment = $0; loop.range(start: model.lower, end: model.upper, show: $0) }),
                       in: model.lower...max(model.lower + 0.05, model.upper))
                HStack {
                    Text("Frame at \(Self.clock(model.frameMoment))").font(.caption.monospacedDigit())
                    Spacer()
                }
                note("The frame shown is the one sent — taken from the original video at its full size.")
            } else if model.action == .transition {
                note("Made between the last frame of this clip and the first frame of the next, as the timeline shows them.")
            }
        }
        .padding(12).background(VZTheme.surface, in: RoundedRectangle(cornerRadius: 16))
    }

    private var previewAspect: CGFloat {
        guard let s = model.source?.displaySize, s.height > 0 else { return 16.0 / 9 }
        return max(0.5, min(2.4, CGFloat(s.width) / CGFloat(s.height)))
    }

    private var words: some View {
        @Bindable var model = model
        return VStack(alignment: .leading, spacing: 10) {
            if model.action == .edit {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        VZChip(title: "In my words", on: model.recipe == nil) { model.recipe = nil }
                        ForEach(VZAIPrompt.Recipe.allCases) { r in
                            VZChip(title: r.title, on: model.recipe == r) { model.recipe = r }
                        }
                    }
                }
                if let recipe = model.recipe {
                    TextField(recipe.asks, text: $model.recipeWhat, axis: .vertical).lineLimit(1...3)
                        .padding(10).background(VZTheme.raised, in: RoundedRectangle(cornerRadius: 10))
                }
            }
            if model.action == .transition {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        ForEach(VZAIPrompt.transitions, id: \.id) { t in
                            VZChip(title: t.title, on: model.preset == t.id) { model.preset = t.id }
                        }
                        VZChip(title: "My own", on: model.preset == nil) { model.preset = nil }
                    }
                }
            }
            if model.action == .extend {
                Picker("", selection: $model.extendAt) {
                    Text("After the end").tag(VZAIPrompt.End.end)
                    Text("Before the start").tag(VZAIPrompt.End.start)
                }
                .pickerStyle(.segmented)
            }
            TextField(placeholder, text: $model.text, axis: .vertical).lineLimit(2...6)
                .padding(12).background(VZTheme.raised, in: RoundedRectangle(cornerRadius: 12))
            if model.ownWords {
                HStack(alignment: .top, spacing: 8) {
                    Text("What is sent was changed by hand (or written by Astria) and no longer follows this box.").font(.caption2).foregroundStyle(.orange)
                    Spacer()
                    Button("Follow it again") { model.resetWords() }.font(.caption2.weight(.semibold))
                }
            }
            DisclosureGroup(isExpanded: $showWords) {
                VStack(alignment: .leading, spacing: 8) {
                    Toggle("Prepare my words for the model", isOn: Binding(get: { director.prefs.prepare }, set: { director.prefs.prepare = $0; model.preparationChanged() }))
                        .font(.footnote)
                    TextEditor(text: Binding(get: { model.prepared }, set: { model.prepared = $0; model.ownWords = true }))
                        .font(.footnote).frame(minHeight: 110).scrollContentBackground(.hidden)
                        .padding(8).background(VZTheme.raised, in: RoundedRectangle(cornerRadius: 10))
                    HStack {
                        if model.ownWords { Button("Start over from my words") { model.resetWords() }.font(.caption) }
                        Spacer()
                        if model.action == .edit {
                            Button { Task { await model.askAstria() } } label: {
                                if model.composing { ProgressView().controlSize(.small) } else { Label("Ask Astria to write it", systemImage: "text.badge.star").font(.caption) }
                            }
                            .disabled(model.composing || model.text.isEmpty && model.recipeWhat.isEmpty)
                        }
                    }
                    Text(director.prefs.prepare
                         ? "This is what is sent. Your words are placed on the footage and told what to leave alone; change anything here and it is sent as you leave it."
                         : "Your words are sent exactly as you wrote them.")
                        .font(.caption2).foregroundStyle(.secondary)
                }
                .padding(.top, 6)
            } label: {
                Text("What is sent").font(.footnote.weight(.semibold))
            }
        }
        .padding(12).background(VZTheme.surface, in: RoundedRectangle(cornerRadius: 16))
    }

    private var placeholder: String {
        switch model.action {
        case .edit: return model.recipe == nil ? "What should change? \"Make it snow.\"" : "Anything else? (optional)"
        case .generate: return "Describe the footage you want."
        case .animate: return "What should happen in the picture?"
        case .extend: return "What happens next? (optional)"
        case .transition: return model.preset == nil ? "Describe the transition." : "Anything to add? (optional)"
        case .broll: return "Describe the B-roll."
        case .frame: return "What should change in this frame?"
        }
    }

    private var modelCard: some View {
        @Bindable var model = model
        return VStack(alignment: .leading, spacing: 8) {
            if model.action == .frame {
                HStack {
                    Text("Image model").font(.footnote.weight(.semibold))
                    Spacer()
                    Picker("", selection: $model.imageModel) {
                        ForEach(director.catalog.imageModels) { m in Text(m.title).tag(m.id) }
                    }
                    .labelsHidden()
                }
            } else {
                HStack {
                    Text("Model").font(.footnote.weight(.semibold))
                    Spacer()
                    Menu {
                        Section("Featured") {
                            ForEach(director.catalog.ordered.filter { VZAI.featured.contains($0.id) }) { f in
                                Button { model.familyID = f.id } label: { Label(f.title, systemImage: f.id == model.familyID ? "checkmark" : (f.isEdit ? "wand.and.stars" : "sparkles")) }
                            }
                        }
                        Section("Everything Astria lists") {
                            ForEach(director.catalog.ordered.filter { !VZAI.featured.contains($0.id) }) { f in
                                Button { model.familyID = f.id } label: { Label(f.title, systemImage: f.id == model.familyID ? "checkmark" : "circle") }
                            }
                        }
                    } label: {
                        HStack(spacing: 4) {
                            Text(model.family?.title ?? "Choose").font(.subheadline.weight(.semibold))
                            Image(systemName: "chevron.up.chevron.down").font(.caption2)
                        }
                        .padding(.horizontal, 12).padding(.vertical, 8).background(VZTheme.raised, in: Capsule())
                    }
                }
                if let f = model.family {
                    Text(f.capabilities).font(.caption).foregroundStyle(.secondary)
                    if !f.blurb.isEmpty { Text("Astria says: " + f.blurb).font(.caption2).foregroundStyle(.secondary) }
                }
                if let better = model.suggestion {
                    HStack(alignment: .top, spacing: 8) {
                        Image(systemName: "lightbulb").foregroundStyle(.yellow)
                        Text("\(model.family?.title ?? "This model") makes new footage guided by your clip. To change a clip while keeping its motion and timing, \(better.title) is the model made for it.")
                            .font(.caption)
                        Button("Use it") { model.familyID = better.id }.font(.caption.weight(.semibold))
                    }
                    .padding(10).background(VZTheme.raised, in: RoundedRectangle(cornerRadius: 10))
                }
                if !director.catalog.live {
                    note("Astria's list of models hasn't been fetched yet — these are the ones known when Videoza was built.")
                }
            }
        }
        .padding(12).background(VZTheme.surface, in: RoundedRectangle(cornerRadius: 16))
    }

    @ViewBuilder private var settings: some View {
        @Bindable var model = model
        if model.action != .frame, let f = model.family {
            VStack(alignment: .leading, spacing: 10) {
                if !f.resolutions.isEmpty {
                    row("Size") {
                        ForEach(f.resolutions, id: \.self) { r in
                            VZChip(title: r, on: (model.resolution ?? f.defaultResolution) == r) { model.resolution = r }
                        }
                    }
                }
                if model.action != .edit {
                    HStack {
                        Text("Length").font(.caption).foregroundStyle(.secondary).frame(width: 54, alignment: .leading)
                        VZChip(title: "Model's own", on: model.duration == nil) { model.duration = nil }
                        Stepper(value: Binding(get: { model.duration ?? 5 }, set: { model.duration = $0 }), in: 2...60) {
                            Text(model.duration.map { "\($0) s" } ?? "").font(.caption.monospacedDigit())
                        }
                    }
                    Text("Astria doesn't publish which lengths each model makes. One it doesn't take is refused before anything is generated.")
                        .font(.caption2).foregroundStyle(.secondary)
                }
                if let ratios = f.aspectRatios, model.action != .edit, model.action != .transition, model.action != .extend {
                    row("Shape") {
                        ForEach(ratios, id: \.self) { a in
                            VZChip(title: a.isEmpty ? "Auto" : a, on: (model.aspect ?? "") == a) { model.aspect = a.isEmpty ? nil : a }
                        }
                    }
                }
            }
            .padding(12).background(VZTheme.surface, in: RoundedRectangle(cornerRadius: 16))
        }
    }

    private var references: some View {
        @Bindable var model = model
        let f = model.family
        return VStack(alignment: .leading, spacing: 10) {
            Text("References").font(.footnote.weight(.semibold))
            if model.action == .animate {
                HStack(spacing: 10) {
                    slot("First frame", model.first) { picking = .first } clear: { model.first = nil }
                    if f?.supportsLastFrame == true {
                        slot("Last frame", model.last) { picking = .last } clear: { model.last = nil }
                    }
                }
            }
            if f?.supportsImageReferences == true {
                strip("Pictures", model.pictures, add: { picking = .pictures }) { id in model.pictures.removeAll { $0.id == id } }
            }
            if model.action != .edit, model.action != .animate, f?.supportsInputVideo == true, (f?.maxReferenceVideos ?? 0) > 0 {
                strip("Videos", model.videos, add: { picking = .videos }) { id in model.videos.removeAll { $0.id == id } }
            }
            if f?.supportsAudioReference == true, (f?.maxReferenceAudios ?? 0) > 0 {
                strip("Sound", model.sounds, add: { pickSound = true }) { id in model.sounds.removeAll { $0.id == id } }
            }
            if !model.videos.isEmpty || !model.sounds.isEmpty {
                Text("In your words, a video is @Video1, @Video2… and a sound @Audio1…, in the order shown.").font(.caption2).foregroundStyle(.secondary)
            }
        }
        .padding(12).background(VZTheme.surface, in: RoundedRectangle(cornerRadius: 16))
    }

    private var sound: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("Sound").font(.footnote.weight(.semibold))
                Spacer()
                // (Only an edit has an original whose sound can be kept or mixed; the choice is made again on Review.)
                if model.action == .edit {
                    Picker("", selection: Binding(get: { director.prefs.audio }, set: { director.prefs.audio = $0 })) {
                        ForEach(VZAIAudioMode.allCases) { m in Text(m.title).tag(m) }
                    }
                    .labelsHidden()
                }
            }
            if model.family?.generatesAudio == true {
                Toggle("Have the model make sound", isOn: Binding(get: { director.prefs.generateAudio }, set: { director.prefs.generateAudio = $0 }))
                    .font(.footnote)
            }
            Text(soundNote).font(.caption2).foregroundStyle(.secondary)
        }
        .padding(12).background(VZTheme.surface, in: RoundedRectangle(cornerRadius: 16))
    }

    private var soundNote: String {
        if model.action == .broll { return "B-roll covers the picture only: the sound of what is under it carries on." }
        if model.action != .edit {
            return director.prefs.generateAudio && model.family?.generatesAudio == true
                ? "The new footage comes with the sound the model makes. It can be muted when it is put on the timeline."
                : "The new footage is silent unless the model is asked to make sound."
        }
        switch director.prefs.audio {
        case .original: return "The original's own sound plays under the new picture, in step with it. It never leaves the phone unless you choose to send it."
        case .generated: return director.prefs.generateAudio ? "The model's sound is used; the original's is left out." : "Turn on \"Have the model make sound\", or the result will be silent."
        case .mix: return "The original's sound and the model's play together."
        case .mute: return "The new footage is silent."
        }
    }

    private var advanced: some View {
        DisclosureGroup(isExpanded: $showAdvanced) {
            VStack(alignment: .leading, spacing: 10) {
                if model.action == .edit {
                    Picker("Footage sent", selection: Binding(get: { director.prefs.cut }, set: { director.prefs.cut = $0 })) {
                        Text("Cut exactly").tag(VZAIMedia.Cut.exact)
                        Text("Untouched data").tag(VZAIMedia.Cut.untouched)
                    }
                    .font(.footnote)
                    Text(director.prefs.cut == .exact
                         ? "The stretch is cut on the exact frames and encoded once at the highest quality. The whole of a video is sent as it is, untouched."
                         : "The file's own data, not re-encoded — but it can begin up to a second or two early, at the nearest key frame.")
                        .font(.caption2).foregroundStyle(.secondary)
                    Picker("Largest size sent", selection: Binding(get: { director.prefs.maxSide ?? 0 }, set: { director.prefs.maxSide = $0 == 0 ? nil : $0 })) {
                        Text("As it is").tag(0)
                        Text("4K").tag(3840)
                        Text("1080p").tag(1920)
                        Text("720p").tag(1280)
                    }
                    .font(.footnote)
                    Text("Astria takes 100 MB a file. A long 4K stretch can be more: send it smaller, or shorter. (A model works at its own size anyway — the Size chosen above.)")
                        .font(.caption2).foregroundStyle(.secondary)
                    Toggle("Send the clip's sound too", isOn: Binding(get: { director.prefs.sendSound }, set: { director.prefs.sendSound = $0 })).font(.footnote)
                }
                Toggle("Let the model expand the words", isOn: Binding(get: { director.prefs.expand }, set: { director.prefs.expand = $0 })).font(.footnote)
                Toggle("Ask before sending", isOn: Binding(get: { director.prefs.confirm }, set: { director.prefs.confirm = $0 })).font(.footnote)
                Text("One generation is sent each time — never several versions at once.").font(.caption2).foregroundStyle(.secondary)
            }
            .padding(.top, 6)
        } label: { Text("Advanced").font(.footnote.weight(.semibold)) }
        .padding(12).background(VZTheme.surface, in: RoundedRectangle(cornerRadius: 16))
    }

    private var foot: some View {
        let problems = model.problems
        return VStack(spacing: 8) {
            if let first = problems.first {
                Text(first).font(.caption).foregroundStyle(.orange).frame(maxWidth: .infinity, alignment: .leading)
            } else {
                Text(model.costLine).font(.caption).foregroundStyle(.secondary).frame(maxWidth: .infinity, alignment: .leading)
            }
            HStack {
                if let mc = director.balanceMC {
                    Text("Balance " + VZAICosts.text(mc)).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                }
                Spacer()
                Button {
                    Task { if await model.prepareToGenerate() { tab = 1 } }
                } label: {
                    if model.busy { ProgressView().tint(.white).frame(width: 90) } else { Label("Generate", systemImage: "sparkles").frame(minWidth: 90) }
                }
                .buttonStyle(VZPrimaryCapsule())
                .disabled(!problems.isEmpty || model.busy)
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 10)
        .background(VZTheme.chrome)
    }

    // MARK: Small pieces

    private func note(_ text: String) -> some View {
        Text(text).font(.caption2).foregroundStyle(.secondary).frame(maxWidth: .infinity, alignment: .leading)
    }

    private func row<Content: View>(_ title: String, @ViewBuilder _ content: () -> Content) -> some View {
        HStack(spacing: 6) {
            Text(title).font(.caption).foregroundStyle(.secondary).frame(width: 54, alignment: .leading)
            ScrollView(.horizontal, showsIndicators: false) { HStack(spacing: 6) { content() } }
        }
    }

    private func slot(_ title: String, _ picked: VZAIPicked?, pick: @escaping () -> Void, clear: @escaping () -> Void) -> some View {
        VStack(spacing: 4) {
            Button(action: pick) {
                ZStack {
                    RoundedRectangle(cornerRadius: 12).fill(VZTheme.raised)
                    if let image = picked?.thumb {
                        Color.clear.overlay { Image(uiImage: image).resizable().scaledToFill() }.clipShape(RoundedRectangle(cornerRadius: 12))
                    } else {
                        Image(systemName: "plus").font(.title3).foregroundStyle(.secondary)
                    }
                }
                .frame(width: 96, height: 96)
            }
            .buttonStyle(.plain)
            .overlay(alignment: .topTrailing) {
                if picked != nil {
                    Button(action: clear) { Image(systemName: "xmark.circle.fill").foregroundStyle(.white, .black.opacity(0.6)) }.padding(4)
                }
            }
            Text(title).font(.caption2).foregroundStyle(.secondary)
        }
    }

    private func strip(_ title: String, _ items: [VZAIPicked], add: @escaping () -> Void, remove: @escaping (UUID) -> Void) -> some View {
        HStack(spacing: 8) {
            Text(title).font(.caption).foregroundStyle(.secondary).frame(width: 54, alignment: .leading)
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(Array(items.enumerated()), id: \.element.id) { n, item in
                        ZStack {
                            RoundedRectangle(cornerRadius: 10).fill(VZTheme.raised)
                            if let image = item.thumb {
                                Color.clear.overlay { Image(uiImage: image).resizable().scaledToFill() }.clipShape(RoundedRectangle(cornerRadius: 10))
                            } else {
                                Image(systemName: "waveform").foregroundStyle(.secondary)
                            }
                            if let s = item.seconds {
                                Text(String(format: "%.0f s", s)).font(.caption2.monospacedDigit()).padding(3).background(.black.opacity(0.6), in: Capsule())
                                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottomLeading).padding(3)
                            }
                            Text("\(n + 1)").font(.caption2.bold()).padding(4).background(.black.opacity(0.6), in: Circle())
                                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading).padding(2)
                        }
                        .frame(width: 58, height: 58)
                        .overlay(alignment: .topTrailing) {
                            Button { remove(item.id) } label: { Image(systemName: "xmark.circle.fill").font(.caption).foregroundStyle(.white, .black.opacity(0.6)) }
                        }
                    }
                    Button(action: add) {
                        Image(systemName: "plus").frame(width: 58, height: 58).background(VZTheme.raised, in: RoundedRectangle(cornerRadius: 10))
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }

    static func clock(_ seconds: Double) -> String {
        let s = max(0, seconds)
        return String(format: "%d:%04.1f", Int(s) / 60, s - Double(Int(s) / 60 * 60))
    }
}

// MARK: - The range bar

/// Two handles on a bar: the stretch of the clip that is sent.
struct VZAIRangeBar: View {
    let lower: Double
    let upper: Double
    @Binding var start: Double
    @Binding var end: Double
    let least: Double
    var moved: (Bool) -> Void

    var body: some View {
        GeometryReader { geo in
            let w = max(1, geo.size.width - 24)
            let span = max(0.001, upper - lower)
            let x0 = CGFloat((start - lower) / span) * w
            let x1 = CGFloat((end - lower) / span) * w
            ZStack(alignment: .leading) {
                Capsule().fill(VZTheme.raised).frame(height: 8).padding(.horizontal, 12)
                RoundedRectangle(cornerRadius: 4).fill(VZTheme.accent.opacity(0.55)).frame(width: max(0, x1 - x0), height: 8).offset(x: 12 + x0)
                handle.offset(x: x0)
                    .gesture(DragGesture(minimumDistance: 0, coordinateSpace: .named("vzai-range")).onChanged { g in
                        let v = lower + Double(max(0, min(w, g.location.x - 12)) / w) * span
                        start = max(lower, min(v, end - least))
                        moved(true)
                    })
                handle.offset(x: x1)
                    .gesture(DragGesture(minimumDistance: 0, coordinateSpace: .named("vzai-range")).onChanged { g in
                        let v = lower + Double(max(0, min(w, g.location.x - 12)) / w) * span
                        end = min(upper, max(v, start + least))
                        moved(false)
                    })
            }
            .frame(height: 36)
            .coordinateSpace(name: "vzai-range")
        }
        .frame(height: 36)
    }

    private var handle: some View {
        RoundedRectangle(cornerRadius: 6).fill(.white).frame(width: 24, height: 32)
            .overlay { Capsule().fill(Color.black.opacity(0.35)).frame(width: 3, height: 14) }
            .shadow(radius: 2)
            .contentShape(Rectangle().inset(by: -8))
    }
}

// MARK: - A looping player

/// Plays a stretch of a video round and round (the preview on the Create screen; the result on Review).
@MainActor @Observable
final class VZAILoop {
    let player = AVPlayer()
    private(set) var isPlaying = false
    @ObservationIgnored private var start = 0.0
    @ObservationIgnored private var end = 0.0
    @ObservationIgnored private var watcher: Any?
    /// Called as time passes (Review keeps a second player in step with it).
    @ObservationIgnored var onTime: ((Double) -> Void)?

    func load(_ url: URL, start: Double = 0, end: Double = 0, muted: Bool = false) {
        stop()
        self.start = start
        self.end = end
        player.replaceCurrentItem(with: AVPlayerItem(url: url))
        player.isMuted = muted
        player.seek(to: CMTime(seconds: start, preferredTimescale: 600), toleranceBefore: .zero, toleranceAfter: .zero)
        watcher = player.addPeriodicTimeObserver(forInterval: CMTime(value: 1, timescale: 20), queue: .main) { [weak self] time in
            MainActor.assumeIsolated { self?.tick(time.seconds) }
        }
    }

    private func tick(_ now: Double) {
        onTime?(now)
        let length = player.currentItem?.duration.seconds ?? 0
        let stop = end > start ? end : (length.isFinite ? length : 0)
        if stop > 0, now >= stop - 0.03, isPlaying {
            player.seek(to: CMTime(seconds: start, preferredTimescale: 600), toleranceBefore: .zero, toleranceAfter: .zero)
            player.play()
        }
    }

    func range(start: Double, end: Double, show: Double) {
        self.start = start
        self.end = end
        pause()
        player.seek(to: CMTime(seconds: show, preferredTimescale: 600), toleranceBefore: .zero, toleranceAfter: .zero)
    }

    func play() { player.play(); isPlaying = true }
    func pause() { player.pause(); isPlaying = false }
    func toggle() { if isPlaying { pause() } else { play() } }
    func seek(_ seconds: Double) {
        player.seek(to: CMTime(seconds: seconds, preferredTimescale: 600), toleranceBefore: CMTime(value: 1, timescale: 30), toleranceAfter: CMTime(value: 1, timescale: 30))
    }

    func stop() {
        pause()
        if let watcher { player.removeTimeObserver(watcher) }
        watcher = nil
        player.replaceCurrentItem(with: nil)
    }
}

struct VZAILoopView: UIViewRepresentable {
    let player: AVPlayer
    final class Surface: UIView {
        override class var layerClass: AnyClass { AVPlayerLayer.self }
        var playerLayer: AVPlayerLayer { layer as! AVPlayerLayer }
    }
    func makeUIView(context: Context) -> Surface {
        let v = Surface()
        v.playerLayer.player = player
        v.playerLayer.videoGravity = .resizeAspect
        v.backgroundColor = .black
        return v
    }
    func updateUIView(_ view: Surface, context: Context) { if view.playerLayer.player !== player { view.playerLayer.player = player } }
}

// MARK: - Picking references

nonisolated enum VZAIPicks {
    static var folder: URL {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("vzai-picks", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    /// A picture as an upright JPEG of our own (whatever it was — HEIC, a sideways photo), at most 4096 on its
    /// longer side, with a small copy to show.
    @concurrent static func picture(from url: URL) async -> (file: URL, thumb: UIImage?)? {
        guard let source = CGImageSourceCreateWithURL(url as CFURL, nil) else { return nil }
        func made(_ side: Int) -> CGImage? {
            CGImageSourceCreateThumbnailAtIndex(source, 0, [kCGImageSourceCreateThumbnailFromImageAlways: true, kCGImageSourceCreateThumbnailWithTransform: true,
                                                            kCGImageSourceThumbnailMaxPixelSize: side] as CFDictionary)
        }
        guard let full = made(4096) else { return nil }
        let file = folder.appendingPathComponent(UUID().uuidString + ".jpg")
        guard VZAIMedia.writeJPEG(full, to: file) else { return nil }
        return (file, made(240).map { UIImage(cgImage: $0) })
    }

    /// A small, upright copy of a picture, to show.
    @concurrent static func thumb(of url: URL, side: Int = 240) async -> UIImage? {
        guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
              let small = CGImageSourceCreateThumbnailAtIndex(source, 0, [kCGImageSourceCreateThumbnailFromImageAlways: true,
                                                                       kCGImageSourceCreateThumbnailWithTransform: true,
                                                                       kCGImageSourceThumbnailMaxPixelSize: side] as CFDictionary) else { return nil }
        return UIImage(cgImage: small)
    }

    @concurrent static func video(from url: URL) async -> VZAIPicked? {
        let file = folder.appendingPathComponent(UUID().uuidString + "." + (url.pathExtension.isEmpty ? "mov" : url.pathExtension.lowercased()))
        guard (try? FileManager.default.copyItem(at: url, to: file)) != nil, let facts = await VZAIMedia.facts(of: file) else { return nil }
        let thumb = await VZAIMedia.frame(of: file, at: 0, maxSide: 240).map { UIImage(cgImage: $0) }
        return VZAIPicked(url: file, seconds: facts.seconds, thumb: thumb)
    }

    /// A sound picked in Files, copied in while the permission to read it lasts.
    @concurrent static func sound(from url: URL) async -> VZAIPicked? {
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        let file = folder.appendingPathComponent(UUID().uuidString + "." + (url.pathExtension.isEmpty ? "m4a" : url.pathExtension.lowercased()))
        guard (try? FileManager.default.copyItem(at: url, to: file)) != nil else { return nil }
        let seconds = ((try? await AVURLAsset(url: file).load(.duration)) ?? .zero).seconds
        return VZAIPicked(url: file, seconds: seconds.isFinite && seconds > 0 ? seconds : nil, thumb: nil)
    }
}

/// The Photos picker (the system's own, which needs no permission to the library): pictures or videos, copied
/// out to files of our own as they are handed over.
struct VZAIPhotoPicker: UIViewControllerRepresentable {
    var videos: Bool
    var limit: Int
    var onPick: ([VZAIPicked]) -> Void

    func makeUIViewController(context: Context) -> PHPickerViewController {
        var config = PHPickerConfiguration()
        config.selectionLimit = limit
        config.filter = videos ? .videos : .images
        config.preferredAssetRepresentationMode = .current
        if limit != 1 { config.selection = .ordered }
        let picker = PHPickerViewController(configuration: config)
        picker.delegate = context.coordinator
        return picker
    }
    func updateUIViewController(_ controller: PHPickerViewController, context: Context) {}
    func makeCoordinator() -> Coordinator { Coordinator(videos: videos, onPick: onPick) }

    final class Coordinator: NSObject, PHPickerViewControllerDelegate {
        let videos: Bool
        let onPick: ([VZAIPicked]) -> Void
        init(videos: Bool, onPick: @escaping ([VZAIPicked]) -> Void) { self.videos = videos; self.onPick = onPick }

        func picker(_ picker: PHPickerViewController, didFinishPicking results: [PHPickerResult]) {
            picker.dismiss(animated: true)
            guard !results.isEmpty else { return }
            let type = videos ? UTType.movie.identifier : UTType.image.identifier
            let wantsVideo = videos
            let deliver = onPick
            Task { @MainActor in
                var picked: [VZAIPicked] = []
                for result in results {
                    // (Copied inside the hand-over: the file it is given at is gone when that returns.)
                    let copy: URL? = await withCheckedContinuation { (c: CheckedContinuation<URL?, Never>) in
                        result.itemProvider.loadFileRepresentation(forTypeIdentifier: type) { @Sendable url, _ in
                            guard let url else { c.resume(returning: nil); return }
                            let kept = VZAIPicks.folder.appendingPathComponent(UUID().uuidString + "." + (url.pathExtension.isEmpty ? (wantsVideo ? "mov" : "jpg") : url.pathExtension))
                            c.resume(returning: (try? FileManager.default.copyItem(at: url, to: kept)) != nil ? kept : nil)
                        }
                    }
                    guard let copy else { continue }
                    if wantsVideo {
                        if let v = await VZAIPicks.video(from: copy) { picked.append(v) }
                    } else if let p = await VZAIPicks.picture(from: copy) {
                        picked.append(VZAIPicked(url: p.file, seconds: nil, thumb: p.thumb))
                    }
                    try? FileManager.default.removeItem(at: copy)
                }
                deliver(picked)
            }
        }
    }
}
