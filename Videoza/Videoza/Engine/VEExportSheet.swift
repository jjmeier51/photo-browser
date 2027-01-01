import SwiftUI
import AVKit
import Combine

/// EXP-1 export sheet → EXP-6 progress modal → EXP-10 completion. Defaults come from `settings.json`
/// on the drive and are written back on Export.
struct VEExportSheet: View {
    let session: VEEditorSession
    /// Called with the exported file when the user taps "Show in browser".
    var onShowInBrowser: (URL) -> Void
    @Environment(\.dismiss) private var dismiss

    @State private var resolution: VEResolution = .p1080
    @State private var frameRate = 30
    @State private var quality: VEExportQuality = .recommended
    @State private var customMbps: Double = 12
    @State private var codecChoice = "auto"
    @State private var fileName = ""
    @State private var saveToPhotos = false
    @State private var hdr = false
    @State private var report = VEPreflightReport()
    @State private var job: VEExportJob?
    @State private var loaded = false
    /// The tags the finished video will carry: every source's (as Photo Browser sent them), plus what's added here.
    @State private var tags: [String] = []
    @State private var newTag = ""
    @State private var sharpenUpscale = true

    private var project: VEProject { session.project }

    private var codec: VEExportCodec {
        if hdr { return .hevc }
        return codecChoice == "h264" ? .h264 : (codecChoice == "hevc" ? .hevc : VEExportSettings.codecDefault(for: resolution))
    }

    private var exportSettings: VEExportSettings {
        VEExportSettings(resolution: resolution, frameRate: frameRate, quality: quality, customMbps: customMbps, codec: codec,
                         fileName: fileName, saveToPhotos: saveToPhotos, hdr: hdr, sharpenUpscale: sharpenUpscale)
    }

    /// The date the export will carry (the oldest embedded capture date; the service falls back
    /// to file dates when no source has one).
    private var captureDateText: String {
        project.oldestCaptureDate.map { $0.formatted(date: .abbreviated, time: .shortened) } ?? "From the files' dates"
    }

    /// 2K / 4K are offered always but labelled when no source is that large (EXP-1).
    private func upscales(_ r: VEResolution) -> Bool {
        guard r == .p1440 || r == .p2160 else { return false }
        let maxShort = project.media.filter { $0.kind == .video || $0.kind == .image }.map { min($0.width, $0.height) }.max() ?? 0
        return maxShort < r.shortEdge
    }

    /// Whether this resolution is larger than the footage (any step, not only 2K / 4K).
    private var enlarges: Bool {
        let maxShort = project.media.filter { $0.kind == .video || $0.kind == .image }.map { min($0.width, $0.height) }.max() ?? 0
        return maxShort > 0 && maxShort < resolution.shortEdge
    }

    /// Whether any clip has a retouch that looks at every frame (which is what makes an export slow).
    private var retouched: Bool { project.tracks.main.contains { $0.fx?.needsAnalysis == true } }

    private var timeGuess: String {
        let canvas = project.settings.canvas.scaled(to: resolution)
        let seconds = VZExportGuess.seconds(video: VETimeUtil.seconds(project.duration), width: canvas.width, height: canvas.height,
                                            frameRate: frameRate, retouched: retouched, hdr: hdr,
                                            measured: VZExportPace.measured(retouched: retouched))
        return VZExportGuess.words(seconds)
    }

    private var is4K60Allowed: Bool {
        // 4K at 50/60 fps needs the newer encoders (NFR-1); approximate "A15 and later" by RAM ≥ 5.5 GB.
        ProcessInfo.processInfo.physicalMemory >= 5_500_000_000
    }

    var body: some View {
        NavigationStack {
            Form {
                // Videoza: how big and how long, said first and kept up to date as the choices below change.
                Section {
                    HStack(alignment: .firstTextBaseline) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("≈ " + ByteCountFormatter.string(fromByteCount: report.estimatedBytes, countStyle: .file))
                                .font(.title3.weight(.bold)).monospacedDigit()
                            Text("File size").font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer()
                        VStack(alignment: .trailing, spacing: 2) {
                            Text(timeGuess.prefix(1).uppercased() + timeGuess.dropFirst()).font(.title3.weight(.bold))
                            Text("To export").font(.caption).foregroundStyle(.secondary)
                        }
                    }
                    .padding(.vertical, 2)
                } footer: {
                    Text(VZExportPace.measured(retouched: retouched) != nil
                         ? "The time is judged from how fast this iPhone has exported before."
                         : "The time is a rule of thumb until this iPhone has exported once; after that it is judged from its own speed.")
                }
                Section("Video") {
                    // Stepped, all the choices in view (CapCut's export is three such rows).
                    VStack(alignment: .leading, spacing: 6) {
                        Text("Resolution").font(.footnote).foregroundStyle(.secondary)
                        Picker("Resolution", selection: $resolution) {
                            ForEach(VEResolution.allCases, id: \.self) { r in Text(r.label).tag(r) }
                        }
                        .pickerStyle(.segmented)
                        if upscales(resolution) {
                            Text("Larger than the footage: it is enlarged.").font(.caption2).foregroundStyle(.secondary)
                        }
                    }
                    if enlarges {
                        Toggle("Sharpen what is enlarged", isOn: $sharpenUpscale)
                    }
                    VStack(alignment: .leading, spacing: 6) {
                        Text("Frames a second").font(.footnote).foregroundStyle(.secondary)
                        Picker("Frame rate", selection: $frameRate) {
                            ForEach([24, 25, 30, 50, 60], id: \.self) { f in
                                if f <= 30 || resolution != .p2160 || is4K60Allowed { Text("\(f)").tag(f) }
                            }
                        }
                        .pickerStyle(.segmented)
                    }
                    VStack(alignment: .leading, spacing: 6) {
                        Text("Quality").font(.footnote).foregroundStyle(.secondary)
                        Picker("Quality", selection: $quality) {
                            ForEach(VEExportQuality.allCases, id: \.self) { Text($0 == .recommended ? "Standard" : $0.label).tag($0) }
                        }
                        .pickerStyle(.segmented)
                    }
                    if quality == .custom {
                        HStack {
                            Text("\(Int(customMbps)) Mb/s").monospacedDigit().frame(width: 80, alignment: .leading)
                            Slider(value: $customMbps, in: 1...120, step: 1)
                        }
                    } else {
                        LabeledContent("Bitrate", value: String(format: "%.1f Mb/s", Double(exportSettings.videoBitrateBps) / 1_000_000))
                    }
                    Picker("Codec", selection: $codecChoice) {
                        Text("Auto (\(VEExportSettings.codecDefault(for: resolution).label))").tag("auto")
                        Text("H.264").tag("h264")
                        Text("HEVC").tag("hevc")
                    }
                    .disabled(hdr)
                    Toggle("HDR (10-bit HEVC, HLG)", isOn: $hdr)
                }
                Section {
                    TextField("File name", text: $fileName)
                    LabeledContent("Kept in", value: "Videoza/Exports")
                    LabeledContent("Capture date", value: captureDateText)
                } header: { Text("File") } footer: {
                    Text(hdr
                         ? "The file keeps the clips' location, camera and dates; its date is the oldest clip's capture date. HDR exports need HEVC and show as HDR in Photos."
                         : (project.settings.hdr
                            ? "The file keeps the clips' location, camera and dates; its date is the oldest clip's capture date. HDR is off, so the HDR footage is tone-mapped to SDR."
                            : "The file keeps the clips' location, camera and dates; its date is the oldest clip's capture date."))
                }
                Section {
                    if tags.isEmpty {
                        Text("No tags").foregroundStyle(.secondary)
                    } else {
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 6) {
                                ForEach(tags, id: \.self) { tag in
                                    HStack(spacing: 4) {
                                        Text(tag).font(.footnote)
                                        Button { tags.removeAll { $0 == tag } } label: { Image(systemName: "xmark.circle.fill").font(.footnote) }
                                            .buttonStyle(.plain).foregroundStyle(.secondary)
                                    }
                                    .padding(.horizontal, 10).padding(.vertical, 6)
                                    .background(Color(white: 0.2), in: Capsule())
                                }
                            }
                        }
                    }
                    HStack {
                        TextField("Add a tag", text: $newTag)
                            .textInputAutocapitalization(.never).autocorrectionDisabled()
                            .onSubmit { addTag() }
                        Button("Add") { addTag() }.disabled(newTag.trimmingCharacters(in: .whitespaces).isEmpty)
                    }
                } header: { Text("Tags") } footer: {
                    Text("The video starts with every tag its clips had in Photo Browser. They go with it when you save it to Photo Browser, and travel inside the file wherever the drive's format allows.")
                }
                Section {
                    LabeledContent("Estimated size", value: ByteCountFormatter.string(fromByteCount: report.estimatedBytes, countStyle: .file))
                    if let free = report.freeBytes { LabeledContent("Free on drive", value: ByteCountFormatter.string(fromByteCount: free, countStyle: .file)) }
                    LabeledContent("Duration", value: VETimeUtil.format(project.duration, fps: project.settings.frameRate))
                    LabeledContent("Output", value: "\(project.settings.canvas.scaled(to: resolution).width) × \(project.settings.canvas.scaled(to: resolution).height) · \(frameRate) fps · \(codec.label)")
                    ForEach(report.blockers.indices, id: \.self) { i in
                        Label("\(report.blockers[i].title). \(report.blockers[i].message)", systemImage: "xmark.octagon.fill").foregroundStyle(.red).font(.footnote)
                    }
                    ForEach(report.warnings, id: \.self) { w in
                        Label(w, systemImage: "exclamationmark.triangle").foregroundStyle(.yellow).font(.footnote)
                    }
                } footer: {
                    Text("You don't have to wait here: hide the export and carry on, or leave Videoza — Settings says how an export goes on while the app is out of sight on this iPhone. When it's done you choose where it goes: Photo Browser, Photos or Files.")
                }
            }
            .navigationTitle("Export")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Export") { startExport() }.disabled(!report.ok || fileName.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
            .onAppear {
                guard !loaded else { return }
                loaded = true
                restoreDefaults(); refreshPreflight()
                // An export of this project that is still going (its screen was hidden): back to it. (Only when
                // the sheet first appears — appearing again as the progress screen closes must not reopen it.)
                if let going = VZExportCenter.shared.item(for: session.document.packageURL), going.job.isRunning || going.job.isQueued {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { if job == nil { job = going.job } }
                }
            }
            .onChange(of: resolution) { _, _ in
                // Videoza: 50 and 60 fps aren't offered at 4K on smaller iPhones — a 60 chosen before the
                // resolution was raised mustn't stay selected behind a picker that no longer lists it.
                if resolution == .p2160, frameRate > 30, !is4K60Allowed { frameRate = 30 }
                refreshPreflight()
            }
            .onChange(of: frameRate) { _, _ in refreshPreflight() }
            .onChange(of: quality) { _, _ in refreshPreflight() }
            .onChange(of: customMbps) { _, _ in refreshPreflight() }
            .onChange(of: codecChoice) { _, _ in refreshPreflight() }
            .onChange(of: hdr) { _, _ in refreshPreflight() }
            .fullScreenCover(item: $job) { j in
                VEExportProgressView(job: j, project: project, package: session.document.packageURL, store: session.store, tags: tags,
                                     onHide: { job = nil; dismiss() }) { url in
                    job = nil
                    onShowInBrowser(url)
                } onDone: {
                    // Seen and dealt with here: it needn't also wait on Home.
                    VZExportCenter.shared.clear(job: j)
                    job = nil
                    dismiss()
                }
                .interactiveDismissDisabled(true)
            }
        }
        .preferredColorScheme(.dark)
    }

    private func restoreDefaults() {
        let prefs = session.settings.lastExport
        resolution = prefs.resolution
        frameRate = prefs.frameRate ?? project.settings.frameRate
        quality = VEExportQuality(rawValue: prefs.quality) ?? .recommended
        customMbps = prefs.customBitrateMbps
        codecChoice = prefs.codec
        saveToPhotos = false            // (Videoza: Save to Photos is a button on the finish screen)
        // HDR follows the project unless the user chose otherwise last time; an SDR project can't
        // become HDR by exporting, so the remembered "on" only applies when there is HDR footage.
        hdr = project.settings.hdr ? (prefs.hdr ?? true) : false
        fileName = VENames.exportName(project: project.name)
        tags = VideozaLink.union([VZNotes.tags(of: project), VZNotes.extraTags(of: project)])
    }

    private func addTag() {
        let t = newTag.trimmingCharacters(in: .whitespacesAndNewlines)
        newTag = ""
        guard !t.isEmpty else { return }
        tags = VideozaLink.union([tags, [t]])
    }

    private func refreshPreflight() {
        let s = exportSettings
        let p = project
        let store = session.store
        let pkg = session.document.packageURL
        Task.detached(priority: .userInitiated) {
            let r = VEExportPreflight.check(project: p, settings: s, store: store, package: pkg)
            await MainActor.run { report = r }
        }
    }

    private func startExport() {
        var prefs = session.settings.lastExport
        prefs.resolution = resolution; prefs.frameRate = frameRate; prefs.quality = quality.rawValue
        prefs.customBitrateMbps = customMbps; prefs.codec = codecChoice; prefs.saveToPhotos = saveToPhotos
        if project.settings.hdr { prefs.hdr = hdr }
        session.settings.lastExport = prefs
        session.store.saveSettings(session.settings)
        session.playback.pause()
        let settings = exportSettings
        let j = VEExportJob(settings: settings, duration: project.duration)
        job = j
        // What was added by hand is remembered with the project (the sources' own tags are already there).
        let fromSources = Set(VZNotes.tags(of: project).map { $0.lowercased() })
        let added = tags.filter { !fromSources.contains($0.lowercased()) }
        session.document.updateExtra { VZNotes.setExtraTags(added, in: &$0) }
        Task {
            await session.regenerateCover()      // the cover goes into the file: make sure it's the current one
            await session.document.saveNow()     // PRJ-2: save before every export
            // Handed to the app's queue, not run by this sheet: it goes on when the sheet is hidden, when the
            // project is closed and while another is edited; behind another export, it waits its turn.
            VZExportCenter.shared.add(j, project: session.project, package: session.document.packageURL, store: session.store, tags: tags)
        }
    }
}

extension VEExportJob: Identifiable {}

/// EXP-6 full-screen progress with Cancel (confirmed after 10 %), then the EXP-10 completion card.
struct VEExportProgressView: View {
    let job: VEExportJob
    let project: VEProject
    /// Where the project lives (not the editor: this is shown from Home too, with the project closed).
    let package: URL
    let store: VEDriveStore
    let tags: [String]
    /// Shown while the export is under way: leave the screen, the export goes on (nil: no such button).
    var onHide: (() -> Void)? = nil
    var onShowInBrowser: (URL) -> Void
    var onDone: () -> Void
    @State private var saver = VZSaver()
    @State private var showFiles = false
    @State private var confirmCancel = false
    @State private var showPlayer = false
    @State private var tick = Date()
    private let timer = Timer.publish(every: 0.5, on: .main, in: .common).autoconnect()

    var body: some View {
        VStack(spacing: 20) {
            Spacer()
            switch job.status {
            case .done(let url): completion(url)
            case .failed(let e): failure(e)
            case .cancelled:
                Image(systemName: "xmark.circle").font(.system(size: 48)).foregroundStyle(.secondary)
                Text("Export cancelled").font(.title3.bold())
                Button("Done") { onDone() }.buttonStyle(.borderedProminent)
            default: progress
            }
            Spacer()
        }
        .padding(28)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color.black.ignoresSafeArea())
        .preferredColorScheme(.dark)
        .onReceive(timer) { t in tick = t }
        .sheet(isPresented: $showPlayer) {
            if case .done(let url) = job.status {
                VideoPlayer(player: AVPlayer(url: url)).ignoresSafeArea()
            }
        }
    }

    private var progress: some View {
        VStack(spacing: 18) {
            if let img = job.thumbnail {
                Image(uiImage: img).resizable().scaledToFit().frame(maxHeight: 180).clipShape(RoundedRectangle(cornerRadius: 10))
            } else {
                RoundedRectangle(cornerRadius: 10).fill(Color(white: 0.15)).frame(height: 160).overlay(ProgressView())
            }
            Text(job.isQueued ? "Waiting for another export to finish"
                 : job.status == .preparing ? "Preparing…"
                 : job.status == .finishing ? "Finishing…"
                 : job.status == .paused ? "Paused at \(Int(job.fraction * 100))%"
                 : "Exporting \(Int(job.fraction * 100))%")
                .font(.title3.bold())
            ProgressView(value: job.fraction).tint(.accentColor)
            HStack {
                Text("Elapsed \(format(job.elapsed))")
                Spacer()
                if let r = job.remaining { Text("About \(format(r)) left") }
            }
            .font(.footnote.monospacedDigit()).foregroundStyle(.secondary)
            .opacity(job.isQueued ? 0 : 1)            // (nothing has been timed yet while it waits its turn)
            // Videoza: only the two times are remade on each tick. The whole column used to be — and the
            // "cancel?" question hangs off the Cancel button in it, so it could flicker or close by itself.
            .id(tick)
            // Videoza: the export no longer has to be sat through.
            Text(job.status == .paused
                 ? "Carries on from here as soon as Videoza is in front again."
                 : job.runsInBackground
                   ? (job.backgroundHasChip
                      ? "You can leave Videoza — the export carries on, with its progress on the Lock Screen and in the Dynamic Island."
                      : "You can leave Videoza — the export carries on, more slowly while it is out of sight, with its progress on the Lock Screen.")
                   : "You can leave Videoza. The export waits where it is and carries on when you come back.")
                .font(.caption).foregroundStyle(.secondary).multilineTextAlignment(.center)
            HStack(spacing: 12) {
                if let onHide {
                    // The export belongs to the app, not to this screen: carry on editing, or close the project.
                    Button("Hide") { onHide() }.buttonStyle(.borderedProminent)
                }
                Button("Cancel", role: .destructive) {
                    if job.fraction > 0.1 { confirmCancel = true } else { job.cancel() }
                }
                .buttonStyle(.bordered)
            }
            .confirmationDialog("Cancel the export? The partial file will be deleted.", isPresented: $confirmCancel, titleVisibility: .visible) {
                Button("Cancel Export", role: .destructive) { job.cancel() }
                Button("Keep Exporting", role: .cancel) {}
            }
        }
    }

    /// The video is made and kept in Videoza's Exports; from here it goes where the person says.
    private func completion(_ url: URL) -> some View {
        VStack(spacing: 12) {
            if let img = job.thumbnail {
                Image(uiImage: img).resizable().scaledToFit().frame(maxHeight: 160).clipShape(RoundedRectangle(cornerRadius: 10))
            }
            Text(url.lastPathComponent).font(.headline).multilineTextAlignment(.center)
            let canvas = project.settings.canvas.scaled(to: job.settings.resolution)
            Text("\(ByteCountFormatter.string(fromByteCount: job.outputBytes, countStyle: .file)) · \(VETimeUtil.format(job.duration, fps: job.settings.frameRate)) · \(canvas.width)×\(canvas.height) · \(job.settings.frameRate) fps")
                .font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
            if !tags.isEmpty {
                Text(tags.joined(separator: " · ")).font(.caption).foregroundStyle(.secondary).lineLimit(2).multilineTextAlignment(.center)
            }
            VStack(spacing: 8) {
                Button { saver.toPhotoBrowser(url, project: project, package: package, tags: tags) } label: {
                    Label(saver.sentToPhotoBrowser ? "Handed to Photo Browser" : "Save to Photo Browser", systemImage: saver.sentToPhotoBrowser ? "checkmark" : "folder.badge.plus").frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent)
                .disabled(saver.sentToPhotoBrowser)
                Button { saver.toPhotos(url) } label: {
                    Label(saver.savedToPhotos ? "Saved to Photos" : "Save to Photos", systemImage: saver.savedToPhotos ? "checkmark" : "photo.on.rectangle.angled").frame(maxWidth: .infinity)
                }
                .buttonStyle(.bordered)
                .disabled(saver.savedToPhotos)
                Button { showFiles = true } label: {
                    Label("Save to Files", systemImage: "folder").frame(maxWidth: .infinity)
                }
                .buttonStyle(.bordered)
            }
            .disabled(saver.busy)
            .frame(maxWidth: 340)
            if saver.busy { ProgressView() }
            if let note = saver.note {
                Text(note).font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
            }
            HStack(spacing: 12) {
                Button { showPlayer = true } label: { Label("Play", systemImage: "play.fill") }.buttonStyle(.bordered)
                Button("Done") { onDone() }.buttonStyle(.bordered)
            }
            Text("The export is in Videoza/Exports.").font(.caption2).foregroundStyle(.tertiary)
        }
        .sheet(isPresented: $showFiles) {
            VZFilesExporter(url: url) { saved in saver.note = saved ? "Saved to Files." : nil }
        }
        .task(id: url) { await VZSaver.mark(url, tags: tags, store: store) }
    }

    private func failure(_ e: VEError) -> some View {
        VStack(spacing: 12) {
            Image(systemName: "exclamationmark.triangle.fill").font(.system(size: 40)).foregroundStyle(.yellow)
            Text(e.title).font(.title3.bold())
            Text(e.message).font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
            Button("Done") { onDone() }.buttonStyle(.borderedProminent)
        }
    }

    private func format(_ t: TimeInterval) -> String {
        let s = Int(max(0, t))
        return s >= 3600 ? String(format: "%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60) : String(format: "%d:%02d", s / 60, s % 60)
    }
}
