import SwiftUI
import AVFoundation
import UIKit

/// A job to open Review on (a value, so that the screen is built when it is opened — not for every row).
struct VZAIJobRoute: Hashable {
    let id: String
}

/// What Review can ask the sheet it is in to do.
struct VZAIReviewHooks {
    /// Everything is done here: show the timeline.
    var close: () -> Void = {}
    /// Start a new video from this picture (an edited frame as a first frame).
    var animate: ((URL) -> Void)?
    /// Leave this screen and the editor under it: a result is to be opened in a project of its own
    /// (`VZWorkspace.pendingAIEdit` says which; Home opens it once nothing else is up).
    var leave: (() -> Void)?
}

// MARK: - The queue and the history

/// Every generation: what is under way, what is waiting to be looked at, and what came before. With no editor
/// behind it (`session` nil — opened from Settings) results can be looked at, saved and discarded; putting one
/// on a timeline needs the project open.
struct VZAIQueueView: View {
    let session: VEEditorSession?
    var hooks = VZAIReviewHooks()
    private let director = VZAIDirector.shared
    @State private var stopping: VZAIJob?
    @State private var removing: VZAIJob?
    @State private var note: String?
    @State private var applyingGroup: String?
    @State private var asking: Ask?

    /// A one-tap action that costs money, waiting to be agreed to.
    struct Ask: Identifiable {
        enum Kind { case again, resend }
        let id = UUID()
        var kind: Kind
        var job: VZAIJob
    }

    var body: some View {
        let working = director.jobs.filter(\.isWorking)
        let ready = director.jobs.filter { $0.state == .ready }
        let earlier = director.jobs.filter { !$0.isWorking && $0.state != .ready }
        List {
            if !director.hasKey {
                Section { Label("Enter your Astria API key in Videoza's Settings to use AI Director.", systemImage: "key").font(.footnote) }
            }
            if director.jobs.isEmpty {
                Section {
                    VStack(spacing: 8) {
                        Image(systemName: "sparkles.tv").font(.largeTitle).foregroundStyle(.secondary)
                        Text("Nothing yet").font(.headline)
                        Text("What you generate appears here — while it is being made, and afterwards for as long as you keep it.")
                            .font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
                    }
                    .frame(maxWidth: .infinity).padding(.vertical, 24)
                }
            }
            if !working.isEmpty {
                Section("Under way") { ForEach(working) { row($0) } }
            }
            if !ready.isEmpty {
                Section("Ready to look at") {
                    ForEach(groups(in: ready), id: \.self) { group in groupRow(group, among: director.jobs) }
                    ForEach(ready) { row($0) }
                }
            }
            if !earlier.isEmpty {
                Section("Earlier") { ForEach(earlier) { row($0) } }
            }
            Section {
                NavigationLink { VZAIAtAstriaView() } label: { Label("At Astria…", systemImage: "cloud") }
            } footer: {
                Text("Generations your account made that this iPhone has no record of — one whose answer was lost, or one made elsewhere. Astria keeps results for 30 days.")
            }
        }
        .scrollContentBackground(.hidden)
        .background(VZTheme.background)
        .refreshable { await director.sweep(); await director.refreshBalance() }
        .alert("Stop this?", isPresented: Binding(get: { stopping != nil }, set: { if !$0 { stopping = nil } }), presenting: stopping) { job in
            Button(director.cancelIsFree(job) ? "Stop" : "Stop following it", role: .destructive) { director.cancel(job.id) }
            Button("Keep going", role: .cancel) {}
        } message: { job in
            Text(director.cancelIsFree(job)
                 ? "Nothing has been sent to Astria's models yet, so nothing is charged."
                 : "Astria has this and has no way to be told to stop: the generation will finish and be charged. Stopping here only stops Videoza following it — it can be brought back from At Astria.")
        }
        .alert("Remove this?", isPresented: Binding(get: { removing != nil }, set: { if !$0 { removing = nil } }), presenting: removing) { job in
            Button("Remove", role: .destructive) { director.remove(job.id) }
            Button("Keep", role: .cancel) {}
        } message: { job in
            Text(job.appliedAt != nil ? "It comes off this list and its working files are deleted from the iPhone. The copy in your project stays."
                 : "It comes off this list and its files are deleted from the iPhone. Nothing at Astria is touched.")
        }
        .alert("AI Director", isPresented: Binding(get: { note != nil }, set: { if !$0 { note = nil } })) {
            Button("OK", role: .cancel) {}
        } message: { Text(note ?? "") }
        .alert(asking?.kind == .resend ? "Send it again?" : "Generate again?", isPresented: Binding(get: { asking != nil }, set: { if !$0 { asking = nil } }), presenting: asking) { ask in
            Button("Send") {
                asking = nil
                if ask.kind == .resend { director.sendAgain(ask.job.id) } else { director.again(ask.job.id) }
            }
            Button("Not now", role: .cancel) { asking = nil }
        } message: { ask in
            Text(ask.kind == .resend
                 ? "No answer came back the first time, and Astria shows no generation for it. Sent again it carries the same key, so Astria should treat it as the same request — but if it did accept the first and doesn't recognise the key, this is a second charge."
                 : "This is a new generation, and a new charge.")
        }
        .navigationDestination(for: VZAIJobRoute.self) { route in
            VZAIReviewView(jobID: route.id, session: session, hooks: hooks)
        }
    }

    private func groups(in ready: [VZAIJob]) -> [String] {
        var seen = Set<String>()
        return ready.compactMap(\.group).filter { seen.insert($0).inserted }
    }

    /// The pieces of a long edit to put on the timeline: for each piece, its newest ready result (a piece made
    /// again has two jobs; the older one, or a failed one, doesn't count). nil until every piece has one.
    private func readyPieces(_ group: String, among all: [VZAIJob]) -> (pieces: [VZAIJob], of: Int)? {
        let jobs = all.filter { $0.group == group }
        let count = (jobs.compactMap(\.piece).max() ?? -1) + 1
        guard count > 1 else { return nil }
        var out: [VZAIJob] = []
        for n in 0..<count {
            guard let best = jobs.filter({ $0.piece == n && $0.state == .ready }).max(by: { $0.createdAt < $1.createdAt }) else { return nil }
            out.append(best)
        }
        return (out, count)
    }

    /// A long edit made in pieces: how many are in, and one button for all of them once they all are.
    @ViewBuilder private func groupRow(_ group: String, among all: [VZAIJob]) -> some View {
        let jobs = all.filter { $0.group == group }
        let count = (jobs.compactMap(\.piece).max() ?? -1) + 1
        let have = Set(jobs.filter { $0.state == .ready || $0.state == .applied }.compactMap(\.piece)).count
        let whole = readyPieces(group, among: all)
        VStack(alignment: .leading, spacing: 6) {
            Text("A long edit in \(count) pieces").font(.subheadline.weight(.semibold))
            Text(whole != nil ? "All \(count) are ready." : "\(have) of \(count) ready — the button appears when every piece has a result. A piece that failed can be made again from its own row.")
                .font(.caption).foregroundStyle(.secondary)
            if let session, let pieces = whole?.pieces {
                Button {
                    applyingGroup = group
                    Task {
                        var problem: String?
                        for piece in pieces {
                            guard let now = director.job(piece.id) else { continue }
                            if let p = await session.aiApply(now, .replace(fit: true), audio: now.audio) { problem = p; break }
                        }
                        applyingGroup = nil
                        if let problem { note = problem } else { hooks.close() }
                    }
                } label: {
                    if applyingGroup == group { ProgressView() } else { Label("Put all \(count) on the timeline", systemImage: "rectangle.stack.badge.plus") }
                }
                .buttonStyle(VZPrimaryCapsule())
                .disabled(applyingGroup != nil)
            }
        }
        .padding(.vertical, 4)
    }

    @ViewBuilder private func row(_ job: VZAIJob) -> some View {
        if job.isFinished {
            NavigationLink(value: VZAIJobRoute(id: job.id)) { rowBody(job) }
                .swipeActions { Button("Remove", role: .destructive) { removing = job } }
        } else {
            rowBody(job)
                .swipeActions {
                    if job.isWorking { Button("Stop", role: .destructive) { stopping = job } } else { Button("Remove", role: .destructive) { removing = job } }
                }
        }
    }

    private func rowBody(_ job: VZAIJob) -> some View {
        HStack(alignment: .top, spacing: 12) {
            VZAIThumb(job: job).frame(width: 62, height: 62)
            VStack(alignment: .leading, spacing: 4) {
                Text(job.title).font(.subheadline.weight(.semibold)).lineLimit(2)
                Text(detail(job)).font(.caption).foregroundStyle(.secondary).lineLimit(2)
                if job.state == .preparing || job.state == .uploading || job.state == .downloading, let f = director.progress[job.id] {
                    ProgressView(value: f).tint(VZTheme.accent)
                } else if job.isWorking {
                    // (Astria gives no percentage: a moving bar with no number is all that can honestly be shown.)
                    ProgressView().controlSize(.small)
                }
                status(job)
                actions(job)
            }
        }
        .padding(.vertical, 2)
    }

    private func detail(_ job: VZAIJob) -> String {
        var parts: [String] = []
        if job.isVideo {
            if let f = director.catalog.family(job.request.family) { parts.append(f.title) }
            if let r = job.request.resolution { parts.append(r) }
        } else {
            parts.append(director.catalog.imageModel(job.request.imageModel ?? VZAI.frameModel)?.title ?? "Picture")
        }
        if let piece = job.piece { parts.append("piece \(piece + 1)") }
        if let s = job.resultSeconds ?? job.sourceSeconds, job.isVideo { parts.append(String(format: "%.1f s", s)) }
        if let mc = job.costMC, mc > 0 { parts.append(VZAICosts.text(mc)) }
        if !job.projectName.isEmpty, session == nil { parts.append(job.projectName) }
        return parts.joined(separator: " · ")
    }

    @ViewBuilder private func status(_ job: VZAIJob) -> some View {
        let words: String = {
            if job.uncertain, job.promptID == nil, job.isWorking { return "Sent — no answer came back. Looking for it at Astria." }
            switch job.state {
            case .uploading where job.request.isFullyUploaded: return "Sending to Astria"
            case .submitted, .queued, .generating:
                let since = job.submittedAt.map { " · " + Self.ago($0) } ?? ""
                return job.state.title + since
            default: return job.state.title
            }
        }()
        HStack(spacing: 6) {
            Circle().fill(colour(job)).frame(width: 7, height: 7)
            Text(words).font(.caption.weight(.medium))
        }
        if let error = job.error, job.state == .failed || job.uncertain || job.isWorking {
            Text(error).font(.caption2).foregroundStyle(job.state == .failed ? .orange : .secondary).fixedSize(horizontal: false, vertical: true)
        }
    }

    private func colour(_ job: VZAIJob) -> Color {
        switch job.state {
        case .ready: return .green
        case .applied: return VZTheme.accent
        case .failed: return .orange
        case .cancelled: return .gray
        default: return job.uncertain ? .yellow : .blue
        }
    }

    @ViewBuilder private func actions(_ job: VZAIJob) -> some View {
        HStack(spacing: 14) {
            if job.uncertain, job.promptID == nil, job.isWorking || job.errorKind == "lost" {
                // (Its fate is unknown. Looking costs nothing; sending again is asked about first.)
                Button("Look again") { if job.isWorking { director.lookAgain(job.id) } else { director.retry(job.id) } }
                Button("Send again") { asking = Ask(kind: .resend, job: job) }
                if !job.isWorking { Button("Remove", role: .destructive) { removing = job } }
            } else if job.state == .failed {
                if job.errorKind == "astria" {
                    // (It ran at Astria and failed there: it has to be made anew — asked about first.)
                    Button("Generate again") { asking = Ask(kind: .again, job: job) }
                } else if job.errorKind != "request", job.errorKind != "refused", director.canRetry(job) {
                    // (It never reached Astria, and its files are ready: picked up where it stopped — the same
                    // job, so no second charge is possible. One whose files were never gathered, or that Astria
                    // refused as it stands, has to be started afresh from Create.)
                    Button("Try again") { director.retry(job.id) }
                }
                Button("Remove", role: .destructive) { removing = job }
            } else if job.state == .cancelled {
                if job.promptID != nil || job.uncertain { Button("Follow it again") { director.retry(job.id) } }
                Button("Remove", role: .destructive) { removing = job }
            } else if job.isWorking {
                Button("Stop", role: .destructive) { stopping = job }
            }
        }
        .font(.caption.weight(.semibold))
        .buttonStyle(.borderless)
    }

    static func ago(_ date: Date) -> String {
        let s = Int(max(0, Date().timeIntervalSince(date)))
        if s < 60 { return "just now" }
        if s < 3600 { return "\(s / 60) min ago" }
        if s < 86_400 { return "\(s / 3600) h ago" }
        return "\(s / 86_400) d ago"
    }
}

/// A job's picture: its result when it has one, else what was sent.
struct VZAIThumb: View {
    let job: VZAIJob
    @State private var image: UIImage?
    private static let cache = NSCache<NSString, UIImage>()

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 10).fill(VZTheme.raised)
            if let image {
                Color.clear.overlay { Image(uiImage: image).resizable().scaledToFill() }.clipShape(RoundedRectangle(cornerRadius: 10))
            } else {
                Image(systemName: job.request.action.symbol).foregroundStyle(.secondary)
            }
        }
        .task(id: job.id + (job.resultFile ?? "") + "\(job.request.slots.count)") {
            let key = (job.id + (job.resultFile ?? "") + "\(job.request.slots.count)") as NSString
            if let kept = Self.cache.object(forKey: key) { image = kept; return }
            let director = VZAIDirector.shared
            let file = director.resultURL(of: job) ?? director.sourceURL(of: job)
                ?? job.request.firstFrame.map { director.folder(of: job).appendingPathComponent($0.file) }
            guard let file, FileManager.default.fileExists(atPath: file.path) else { return }
            let made: UIImage?
            if ["jpg", "jpeg", "png", "webp", "heic"].contains(file.pathExtension.lowercased()) {
                made = await VZAIPicks.thumb(of: file)
            } else {
                made = await VZAIMedia.frame(of: file, at: 0.1, maxSide: 200).map { UIImage(cgImage: $0) }
            }
            if let made { Self.cache.setObject(made, forKey: key); image = made }
        }
    }
}

// MARK: - Review

/// One result, beside what it was made from, and everything that can be done with it. Nothing here changes
/// the project until a button that says so is pressed — and that is one undo step.
struct VZAIReviewView: View {
    let jobID: String
    let session: VEEditorSession?
    var hooks = VZAIReviewHooks()
    private let director = VZAIDirector.shared
    @Environment(\.dismiss) private var dismiss
    @State private var mode = 0                 // 0 result · 1 side by side · 2 slider · 3 original
    @State private var split: CGFloat = 0.5
    @State private var after = VZAILoop()
    @State private var before = VZAILoop()
    @State private var pictures: (before: UIImage?, after: UIImage?) = (nil, nil)
    @State private var fit = true
    @State private var audio: VZAIAudioMode = .original
    @State private var busy = false
    @State private var note: String?
    @State private var change = ""
    @State private var again: Again?
    @State private var confirmDiscard = false
    @State private var loaded = false
    @State private var handing = false
    @State private var handedToBrowser = false

    /// A new generation being asked for from here: the same again, or with `adding` said after it.
    struct Again: Identifiable {
        let id = UUID()
        var adding: String?
    }

    private var job: VZAIJob? { director.job(jobID) }

    var body: some View {
        Group {
            if let job, let result = director.resultURL(of: job) {
                ScrollView {
                    VStack(spacing: 14) {
                        compare(job, result)
                        facts(job)
                        if session != nil { place(job) } else {
                            Text("Open the project to put this on its timeline.").font(.footnote).foregroundStyle(.secondary)
                        }
                        followUp(job)
                        keep(job, result)
                    }
                    .padding(14)
                }
                .onAppear { if !loaded { loaded = true; audio = job.audio; load(job, result) } }
            } else {
                Text("This result is no longer on the iPhone.").foregroundStyle(.secondary).padding(40)
            }
        }
        .background(VZTheme.background.ignoresSafeArea())
        .navigationTitle("Review")
        .navigationBarTitleDisplayMode(.inline)
        .onDisappear { after.stop(); before.stop() }
        .alert("AI Director", isPresented: Binding(get: { note != nil }, set: { if !$0 { note = nil } })) {
            Button("OK", role: .cancel) {}
        } message: { Text(note ?? "") }
        .alert("Generate again?", isPresented: Binding(get: { again != nil }, set: { if !$0 { again = nil } }), presenting: again) { asked in
            Button("Send") {
                again = nil
                if director.again(jobID, adding: asked.adding, prepare: director.prefs.prepare) != nil { change = ""; dismiss() }
            }
            Button("Not now", role: .cancel) { again = nil }
        } message: { _ in
            Text("This is a new generation, charged like the first" + (job?.costMC.map { " (that one cost \(VZAICosts.text($0)))" } ?? "")
                 + ". It is made from the original footage again, not from this result.")
        }
        .alert("Discard this result?", isPresented: $confirmDiscard) {
            Button("Discard", role: .destructive) { director.remove(jobID); dismiss() }
            Button("Keep", role: .cancel) {}
        } message: { Text("Its files are deleted from the iPhone. Nothing at Astria is touched, and what it cost is not returned.") }
    }

    private func load(_ job: VZAIJob, _ result: URL) {
        if job.isVideo {
            after.load(result)
            if let source = director.sourceURL(of: job), FileManager.default.fileExists(atPath: source.path) {
                before.load(source, muted: true)
                // The original is kept in step with the result (which may be a little shorter or longer).
                let ratio = max(0.01, (job.resultSeconds ?? 1) / max(0.01, job.request.videos.first?.seconds ?? job.resultSeconds ?? 1))
                after.onTime = { [before] t in
                    let want = t / ratio
                    if abs(before.player.currentTime().seconds - want) > 0.12 { before.seek(want) }
                }
            }
            after.play()
            before.play()
        } else {
            let shot = job.request.firstFrame.map { director.folder(of: job).appendingPathComponent($0.file) }
            pictures = (shot.flatMap { UIImage(contentsOfFile: $0.path) }, UIImage(contentsOfFile: result.path))
        }
    }

    private var hasOriginal: Bool {
        guard let job else { return false }
        return job.isVideo ? job.request.videos.first != nil : pictures.before != nil
    }

    // MARK: Looking

    @ViewBuilder private func compare(_ job: VZAIJob, _ result: URL) -> some View {
        let aspect: CGFloat = {
            guard let w = job.resultWidth, let h = job.resultHeight, h > 0 else { return 16.0 / 9 }
            return max(0.5, min(2.4, CGFloat(w) / CGFloat(h)))
        }()
        VStack(spacing: 10) {
            if hasOriginal {
                Picker("", selection: $mode) {
                    Text("Result").tag(0); Text("Side by side").tag(1); Text("Slider").tag(2); Text("Original").tag(3)
                }
                .pickerStyle(.segmented)
            }
            Group {
                switch hasOriginal ? mode : 0 {
                case 1:
                    HStack(spacing: 4) {
                        labelled("Original") { pane(job, original: true) }
                        labelled("Result") { pane(job, original: false) }
                    }
                    .aspectRatio(aspect * 2, contentMode: .fit)
                case 2:
                    GeometryReader { geo in
                        // (The original to the left of the line, the result to the right — as in Side by side.)
                        ZStack(alignment: .leading) {
                            pane(job, original: false)
                            pane(job, original: true)
                                .mask(alignment: .leading) { Rectangle().frame(width: geo.size.width * split) }
                            Rectangle().fill(.white).frame(width: 2).offset(x: geo.size.width * split - 1)
                            Image(systemName: "arrow.left.and.right.circle.fill").font(.title2).foregroundStyle(.white, .black.opacity(0.5))
                                .offset(x: geo.size.width * split - 14)
                        }
                        .contentShape(Rectangle())
                        .gesture(DragGesture(minimumDistance: 0).onChanged { g in split = max(0, min(1, g.location.x / max(1, geo.size.width))) })
                    }
                    .aspectRatio(aspect, contentMode: .fit)
                case 3:
                    pane(job, original: true).aspectRatio(aspect, contentMode: .fit)
                default:
                    pane(job, original: false).aspectRatio(aspect, contentMode: .fit)
                }
            }
            .frame(maxHeight: 380)
            .clipShape(RoundedRectangle(cornerRadius: 14))
            if job.isVideo {
                HStack {
                    Button { after.toggle(); if after.isPlaying { before.play() } else { before.pause() } } label: {
                        Image(systemName: after.isPlaying ? "pause.fill" : "play.fill").frame(width: 44, height: 36)
                    }
                    Button { after.seek(0); before.seek(0) } label: { Image(systemName: "backward.end.fill").frame(width: 44, height: 36) }
                    Spacer()
                    if mode == 2 { Text("Original ◀︎ ▶︎ Result").font(.caption2).foregroundStyle(.secondary) }
                }
                .buttonStyle(.borderless)
            }
        }
        .padding(12).background(VZTheme.surface, in: RoundedRectangle(cornerRadius: 16))
    }

    @ViewBuilder private func pane(_ job: VZAIJob, original: Bool) -> some View {
        if job.isVideo {
            VZAILoopView(player: original ? before.player : after.player).background(Color.black)
        } else if let image = original ? pictures.before : pictures.after {
            Color.black.overlay { Image(uiImage: image).resizable().scaledToFit() }
        } else {
            Color.black
        }
    }

    private func labelled<Content: View>(_ title: String, @ViewBuilder _ content: () -> Content) -> some View {
        content().overlay(alignment: .topLeading) {
            Text(title).font(.caption2.weight(.semibold)).padding(.horizontal, 6).padding(.vertical, 3).background(.black.opacity(0.55), in: Capsule()).padding(6)
        }
    }

    private func facts(_ job: VZAIJob) -> some View {
        var lines: [String] = []
        var first: [String] = []
        if let w = job.resultWidth, let h = job.resultHeight { first.append("\(w) × \(h)") }
        if let s = job.resultSeconds { first.append(String(format: "%.1f s", s)) }
        if job.isVideo { first.append(job.resultHasSound == true ? "with sound" : "no sound") }
        if let mc = job.costMC, mc > 0 { first.append("cost " + VZAICosts.text(mc)) }
        lines.append(first.joined(separator: " · "))
        if let sent = job.request.videos.first?.seconds, let got = job.resultSeconds, abs(sent - got) > 0.1, job.request.action == .edit {
            lines.append(String(format: "The stretch sent was %.1f s and the result is %.1f s.", sent, got))
        }
        if job.request.action == .edit { lines.append("What a model keeps of the original — faces, motion, framing — is its best attempt, not a guarantee. Compare before you replace.") }
        return VStack(alignment: .leading, spacing: 4) {
            Text(job.title).font(.subheadline.weight(.semibold))
            ForEach(lines, id: \.self) { Text($0).font(.caption).foregroundStyle(.secondary) }
            DisclosureGroup("What was sent") {
                Text(job.request.prompt).font(.caption).foregroundStyle(.secondary).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
            }
            .font(.caption)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12).background(VZTheme.surface, in: RoundedRectangle(cornerRadius: 16))
    }

    // MARK: Onto the timeline

    @ViewBuilder private func place(_ job: VZAIJob) -> some View {
        if let session {
            let refusal = session.aiReplaceRefusal(job)
            let lengthsDiffer: Bool = {
                guard let sent = job.request.videos.first?.seconds, let got = job.resultSeconds else { return false }
                return abs(sent - got) > 0.05
            }()
            VStack(alignment: .leading, spacing: 10) {
                Text(job.state == .applied ? "On the timeline — it can be put there again" : "Put it on the timeline").font(.footnote.weight(.semibold))
                if job.isVideo, job.request.action == .edit, refusal == nil {
                    // (Replacing an edit: the original's sound can be kept, mixed with the result's, or left out.)
                    HStack {
                        Text("Sound").font(.caption).foregroundStyle(.secondary)
                        Spacer()
                        Picker("", selection: $audio) { ForEach(VZAIAudioMode.allCases) { Text($0.title).tag($0) } }.labelsHidden()
                    }
                    Text("Inserting it instead uses the result's own sound, or none.").font(.caption2).foregroundStyle(.secondary)
                } else if job.isVideo, job.request.action != .broll {
                    // (A clip of its own has only its own sound: with it, or without.)
                    Toggle("Mute its sound", isOn: Binding(get: { audio == .mute }, set: { audio = $0 ? .mute : .generated })).font(.caption)
                        .disabled(job.resultHasSound != true)
                }
                switch job.request.action {
                case .edit:
                    if let refusal {
                        Text(refusal).font(.caption).foregroundStyle(.orange)
                    } else {
                        if lengthsDiffer { Toggle("Keep the original's timing (the result is retimed to fit)", isOn: $fit).font(.caption) }
                        big("Replace the original stretch", "arrow.triangle.2.circlepath") { .replace(fit: fit || !lengthsDiffer) }
                    }
                    small("Insert at the playhead", "plus.rectangle.on.rectangle") { .insertAtPlayhead }
                case .transition:
                    if let id = job.afterClipID, session.project.mainClip(id) != nil {
                        big("Insert between the two clips", "rectangle.2.swap") { .insertAfter(id) }
                    }
                    small("Insert at the playhead", "plus.rectangle.on.rectangle") { .insertAtPlayhead }
                case .extend:
                    if let id = job.afterClipID, session.project.mainClip(id) != nil {
                        big("Add after the clip", "arrow.right.to.line") { .insertAfter(id) }
                    } else if let id = job.clipID, job.afterClipID == nil, session.project.mainClip(id) != nil {
                        big("Add before the clip", "arrow.left.to.line") { .insertBefore(id) }
                    }
                    small("Insert at the playhead", "plus.rectangle.on.rectangle") { .insertAtPlayhead }
                case .broll:
                    big("Lay over the picture at the playhead", "rectangle.on.rectangle") { .cutaway }
                    small("Insert at the playhead", "plus.rectangle.on.rectangle") { .insertAtPlayhead }
                case .generate, .animate:
                    big("Insert at the playhead", "plus.rectangle.on.rectangle") { .insertAtPlayhead }
                    if let selected = session.selectedClipID { small("Put it in place of the selected clip", "arrow.triangle.swap") { .swap(selected) } }
                    small("Lay over the picture at the playhead (B-roll)", "rectangle.on.rectangle") { .cutaway }
                case .frame:
                    big("Insert as a still at the playhead", "photo.badge.plus") { .insertAtPlayhead }
                    if let animate = hooks.animate, let result = director.resultURL(of: job) {
                        Button { animate(result) } label: { Label("Make a video that starts on this picture…", systemImage: "photo.on.rectangle.angled").font(.footnote) }
                    }
                }
                if job.request.action == .edit || job.request.action == .broll {
                    Text("Replacing and laying over keep the original: select the new clip and tap Original in its tools to put it back, at any time.")
                        .font(.caption2).foregroundStyle(.secondary)
                }
            }
            .padding(12).background(VZTheme.surface, in: RoundedRectangle(cornerRadius: 16))
            .disabled(busy)
        }
    }

    private func big(_ title: String, _ symbol: String, _ how: @escaping () -> VZAIPlacement) -> some View {
        Button { apply(how()) } label: {
            if busy { ProgressView().tint(.white).frame(maxWidth: .infinity) } else { Label(title, systemImage: symbol).frame(maxWidth: .infinity) }
        }
        .buttonStyle(VZPrimaryCapsule())
    }

    private func small(_ title: String, _ symbol: String, _ how: @escaping () -> VZAIPlacement) -> some View {
        Button { apply(how()) } label: { Label(title, systemImage: symbol).font(.footnote) }
    }

    private func apply(_ how: VZAIPlacement) {
        guard let session, let job, !busy else { return }
        busy = true
        after.pause(); before.pause()
        Task {
            let problem = await session.aiApply(job, how, audio: audio)
            busy = false
            if let problem { note = problem } else { hooks.close() }
        }
    }

    // MARK: Changing it, keeping it

    @ViewBuilder private func followUp(_ job: VZAIJob) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Not quite right?").font(.footnote.weight(.semibold))
            if job.request.action == .edit {
                TextField("Say what to change: \"Make the snowfall lighter.\"", text: $change, axis: .vertical).lineLimit(1...3)
                    .padding(10).background(VZTheme.raised, in: RoundedRectangle(cornerRadius: 10))
                Button { again = Again(adding: change) } label: { Label("Generate with that change", systemImage: "arrow.turn.down.right") }
                    .font(.footnote.weight(.semibold))
                    .disabled(change.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
            Button { again = Again(adding: nil) } label: { Label("Generate again, as it was", systemImage: "arrow.clockwise") }.font(.footnote)
            Text("Each is made from the original footage, so a change never works on an already-generated copy.").font(.caption2).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12).background(VZTheme.surface, in: RoundedRectangle(cornerRadius: 16))
    }

    private func keep(_ job: VZAIJob, _ result: URL) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Keep it").font(.footnote.weight(.semibold))
            if job.isVideo {
                // Into the editor first: trimmed, retouched, made larger or given another frame rate there, and
                // sent on from Export when it is as wanted.
                Button { editFirst(job) } label: {
                    if busy { ProgressView().tint(.white).frame(maxWidth: .infinity) }
                    else { Label("Edit It First…", systemImage: "slider.horizontal.3").frame(maxWidth: .infinity) }
                }
                .buttonStyle(VZPrimaryCapsule())
                .disabled(busy || handing)
                Text(editsHere
                     ? "Puts it on this project's timeline. Trim it, retouch it, then Export — the size (up to 4K) and the frame rate are chosen there, and Save to Photo Browser is on the last screen."
                     : "Opens it in a project of its own. Trim it, retouch it, then Export — the size (up to 4K) and the frame rate are chosen there, and Save to Photo Browser is on the last screen.")
                    .font(.caption2).foregroundStyle(.secondary)
            }
            // As it is — no export, nothing re-encoded. Photo Browser asks which folder, and files it with the
            // tags of what it was made from.
            if job.isVideo {
                Button { toPhotoBrowser(job, result) } label: {
                    if handing { ProgressView().frame(maxWidth: .infinity) }
                    else {
                        Label(handedToBrowser ? "Handed to Photo Browser" : (job.handed == true ? "Save to Photo Browser Again" : "Save to Photo Browser"),
                              systemImage: "photo.on.rectangle.angled").frame(maxWidth: .infinity)
                    }
                }
                .buttonStyle(.bordered)
                .disabled(handing || handedToBrowser)
            }
            HStack(spacing: 18) {
                Button {
                    Task {
                        let problem = await VZAIPhotos.save(result, isVideo: job.isVideo)
                        note = problem ?? "Saved to Photos."
                    }
                } label: { Label("Save to Photos", systemImage: "square.and.arrow.down") }
                ShareLink(item: result) { Label("Share", systemImage: "square.and.arrow.up") }
                Spacer()
                Button(role: .destructive) { confirmDiscard = true } label: { Label("Discard", systemImage: "trash") }
            }
        }
        .font(.footnote)
        .padding(12).background(VZTheme.surface, in: RoundedRectangle(cornerRadius: 16))
    }

    /// This project was made for the video (nothing is on its timeline yet): editing it first happens here.
    private var editsHere: Bool {
        guard let session else { return false }
        return session.project.tracks.main.isEmpty && !session.document.readOnly
    }

    /// The result into the editor, to be changed before it is sent anywhere: on this project's timeline when
    /// the project has nothing else on it, else in a project of its own (this screen, and the editor under
    /// it, close; Home opens the new project).
    private func editFirst(_ job: VZAIJob) {
        guard !busy else { return }
        after.pause(); before.pause()
        if editsHere, let session {
            busy = true
            let sound: VZAIAudioMode = audio == .mute ? .mute : .generated
            Task {
                let problem = await session.aiApply(job, .insertAtPlayhead, audio: sound)
                busy = false
                if let problem { note = problem; return }
                session.toast = "On the timeline. When it is ready: Export — the size and the frame rate are chosen there — then Save to Photo Browser."
                hooks.close()
            }
            return
        }
        VZWorkspace.shared.pendingAIEdit = job.id
        hooks.leave?()
    }

    /// Hands the result to Photo Browser as the file it is. Its tags are those of what it was made from — the
    /// clip it changed, or the references Photo Browser sent — and "AI"; the folder those came from is
    /// offered first there. The job wrote these down when it was made (`carryTags`…), so they are known
    /// whichever way this screen was reached; a job from before it did is worked out from the open project.
    private func toPhotoBrowser(_ job: VZAIJob, _ result: URL) {
        guard !handing else { return }
        handing = true
        var tags = VideozaLink.union([job.carryTags ?? [], ["AI"]])
        var sources = job.carryOrigins ?? []
        var folderRel = job.carryFolder
        if job.carryTags == nil, let project = session?.project, project.id.uuidString == job.projectID {
            tags = VideozaLink.union([VZNotes.aiTags(of: project, mediaID: job.mediaID), ["AI"]])
            sources = VZNotes.aiOrigins(of: project, mediaID: job.mediaID)
            folderRel = VZNotes.folderRel(of: project)
        }
        let ending = result.pathExtension.isEmpty ? (job.isVideo ? "mp4" : "jpg") : result.pathExtension
        let name = VENames.sanitize("AI " + String(job.title.prefix(40)), fallback: "AI video") + "." + ending
        Task {
            let said = await VZSaver.handOver(result, name: name, tags: tags, sources: sources, folderRel: folderRel)
            handing = false
            handedToBrowser = said.sent
            // (No longer "waiting to be looked at": AI Director stops opening on its queue for it.)
            if said.sent { director.markHanded(job.id) }
            note = said.words
        }
    }
}

// MARK: - At Astria

/// The account's recent videos at Astria, for bringing in one this iPhone doesn't have.
struct VZAIAtAstriaView: View {
    private let director = VZAIDirector.shared
    @State private var prompts: [VZAIReply.Prompt] = []
    @State private var loading = true
    @State private var problem: String?

    var body: some View {
        List {
            if loading { HStack { Spacer(); ProgressView(); Spacer() } }
            if let problem { Text(problem).font(.footnote).foregroundStyle(.orange) }
            if !loading, problem == nil, prompts.isEmpty { Text("Astria lists no videos for this account.").font(.footnote).foregroundStyle(.secondary) }
            ForEach(prompts, id: \.id) { p in
                let here = director.jobs.contains { $0.promptID == p.id }
                VStack(alignment: .leading, spacing: 4) {
                    Text(p.videoPrompt.isEmpty ? p.text : p.videoPrompt).font(.footnote).lineLimit(3)
                    HStack(spacing: 8) {
                        if let made = p.createdAt { Text(VZAIQueueView.ago(made)) }
                        Text(p.isDone ? "Finished" : (p.failure != nil ? "Failed" : "Being made"))
                        if let mc = p.costMC, mc > 0 { Text(VZAICosts.text(mc)) }
                        Spacer()
                        if here { Text("On this iPhone").foregroundStyle(.secondary) } else if p.failure == nil {
                            Button("Bring in") { director.adopt(p) }.font(.caption.weight(.semibold))
                        }
                    }
                    .font(.caption).foregroundStyle(.secondary)
                }
            }
        }
        .scrollContentBackground(.hidden)
        .background(VZTheme.background)
        .navigationTitle("At Astria")
        .navigationBarTitleDisplayMode(.inline)
        .task {
            switch await director.astriaVideos() {
            case .success(let list): prompts = list
            case .failure(let p): problem = p.message + " " + p.advice
            }
            loading = false
        }
    }
}

// MARK: - Settings

/// AI Director in Videoza's Settings: the key, the balance, and the list of what has been made.
struct VZAISettingsSection: View {
    private let director = VZAIDirector.shared
    @State private var key = ""
    @State private var checking = false
    @State private var answer: String?
    @State private var replacing = false

    var body: some View {
        Section {
            if director.hasKey && !replacing {
                LabeledContent("Astria API key", value: "Saved in the Keychain")
                LabeledContent("Balance", value: director.balanceMC.map { VZAICosts.text($0) } ?? "—")
                Button(checking ? "Checking…" : "Check the Connection") { check() }.disabled(checking)
                Button("Replace the Key") { replacing = true; key = "" }
                Button("Remove the Key", role: .destructive) { director.setKey(""); answer = nil }
            } else {
                SecureField("Astria API key (sd_…)", text: $key).textInputAutocapitalization(.never).autocorrectionDisabled()
                Button("Save") {
                    director.setKey(key); key = ""; replacing = false
                    check()
                }
                .disabled(key.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                if replacing { Button("Cancel") { replacing = false; key = "" } }
            }
            if let answer { Text(answer).font(.footnote).foregroundStyle(.secondary) }
            Toggle("Ask before sending a generation", isOn: Binding(get: { director.prefs.confirm }, set: { director.prefs.confirm = $0 }))
            Toggle("Tell me when one is ready", isOn: Binding(get: { director.prefs.notify }, set: { director.prefs.notify = $0 }))
            NavigationLink { VZAIQueueView(session: nil).navigationTitle("AI Director") } label: {
                LabeledContent("Generations", value: director.jobs.isEmpty ? "None" : "\(director.jobs.count)")
            }
            LabeledContent("Models", value: director.catalog.live ? "\(director.catalog.families.count) from Astria, \(VZAIQueueView.ago(director.catalog.fetchedAt))" : "Built-in list")
            Button("Refresh the List of Models") {
                Task {
                    if let problem = await director.refreshCatalog() { answer = "The list couldn't be fetched: " + problem.message }
                    else { answer = "Astria lists \(director.catalog.families.count) video models." }
                }
            }
        } header: { Text("AI Director") } footer: {
            Text("AI Director sends the footage you choose to Astria.ai and uses your own Astria balance; nothing else leaves the iPhone. The key is kept in this iPhone's Keychain only — find it at astria.ai under your account's API settings. Each generation is one charge, shown as soon as Astria accepts it.")
        }
    }

    private func check() {
        checking = true
        Task {
            if let problem = await director.refreshBalance() {
                answer = problem.message + " " + problem.advice
            } else {
                answer = "Connected. Balance " + (director.balanceMC.map { VZAICosts.text($0) } ?? "unknown") + "."
            }
            checking = false
        }
    }
}
