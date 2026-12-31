import SwiftUI

/// Text and stickers in the editor: the panel for the one selected, the strip that shows when each is on
/// screen, the sticker pickers (the photo editor's own packs and maker), and the sound sheet.

// MARK: - The selected overlay's panel

struct VZOverlayPanel: View {
    let session: VEEditorSession
    @State private var tab = "words"
    @FocusState private var typing: Bool

    private var overlay: VZOverlay? { session.selectedOverlay }
    private func set(_ label: String, _ change: @escaping (inout VZOverlay) -> Void) {
        if let id = overlay?.id { session.updateOverlay(id, label, change) }
    }
    private var total: Double { max(0.5, VETimeUtil.seconds(session.project.duration)) }

    var body: some View {
        if let o = overlay {
            VStack(spacing: 8) {
                HStack(spacing: 6) {
                    if o.kind == .text {
                        VZChip(title: "Words", on: tab == "words") { tab = "words" }
                        if !o.snap { VZChip(title: "Style", on: tab == "style") { tab = "style" } }
                    }
                    VZChip(title: "Timing", on: tab == "time" || (o.kind == .sticker && tab == "words")) { tab = "time" }
                    VZChip(title: "Motion", on: tab == "motion") { tab = "motion" }
                    VZChip(title: "Arrange", on: tab == "arrange") { tab = "arrange" }
                }
                switch (o.kind == .sticker && tab == "words") ? "time" : tab {
                case "style": style(o)
                case "time": timing(o)
                case "motion": motion(o)
                case "arrange": arrange(o)
                default: words(o)
                }
            }
        } else {
            Text("Nothing selected").font(.caption).foregroundStyle(.secondary)
        }
    }

    private func words(_ o: VZOverlay) -> some View {
        VStack(spacing: 8) {
            TextField("Text", text: Binding(get: { o.text }, set: { v in set("Text") { $0.text = v } }), axis: .vertical)
                .lineLimit(1...3)
                .focused($typing)
                .padding(10)
                .background(VZTheme.raised, in: RoundedRectangle(cornerRadius: 10))
                .padding(.horizontal, 16)
            if o.snap {
                Text("A caption bar runs right across the picture. Drag it up or down on the video.")
                    .font(.caption2).foregroundStyle(.secondary)
            }
        }
    }

    private func style(_ o: VZOverlay) -> some View {
        VStack(spacing: 8) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(TextRender.festiveFonts.map(\.label) + TextRender.fonts, id: \.self) { name in
                        Button { set("Font") { $0.font = name } } label: {
                            Text("Abc").font(.custom(TextRender.fontName(for: name), size: 17))
                                .frame(width: 58, height: 38)
                                .background(o.font == name ? VZTheme.accent : VZTheme.raised, in: RoundedRectangle(cornerRadius: 9))
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel(name)
                    }
                }
                .padding(.horizontal, 12)
            }
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(TextEffect.allCases) { e in
                        VZChip(title: e.label, on: o.effect == e.rawValue) { set("Text effect") { $0.effect = e.rawValue } }
                    }
                }
                .padding(.horizontal, 12)
            }
            HStack(spacing: 12) {
                ColorPicker("", selection: Binding(get: { Color(uiColor: StickerMaker.uiColor(o.color)) },
                                                   set: { c in let hex = StickerMaker.hex(UIColor(c)); set("Colour") { $0.color = hex } }),
                            supportsOpacity: false).labelsHidden()
                ForEach(["#FFFFFF", "#000000", "#FF3B6B", "#FFD60A", "#34C759", "#0A84FF", "#BF5AF2"], id: \.self) { hex in
                    Button { set("Colour") { $0.color = hex } } label: {
                        Circle().fill(Color(uiColor: StickerMaker.uiColor(hex))).frame(width: 26, height: 26)
                            .overlay(Circle().stroke(Color.white.opacity(0.35), lineWidth: 1))
                    }
                    .buttonStyle(.plain)
                }
                Spacer()
                Toggle("B", isOn: Binding(get: { o.bold }, set: { v in set("Bold") { $0.bold = v } })).toggleStyle(.button).font(.body.bold())
                Toggle("I", isOn: Binding(get: { o.italic }, set: { v in set("Italic") { $0.italic = v } })).toggleStyle(.button).font(.body.italic())
            }
            .padding(.horizontal, 16)
        }
    }

    private func timing(_ o: VZOverlay) -> some View {
        let start = VETimeUtil.seconds(o.start), length = VETimeUtil.seconds(o.duration)
        return VStack(spacing: 4) {
            row("Starts", start, 0...max(0.25, total - 0.25)) { v in
                session.setOverlayTiming(o.id, start: VETimeUtil.fromSeconds(v), duration: o.duration)
            }
            row("Lasts", length, 0.25...max(0.5, total)) { v in
                session.setOverlayTiming(o.id, start: o.start, duration: VETimeUtil.fromSeconds(v))
            }
            HStack(spacing: 10) {
                Button("Start at playhead") {
                    session.setOverlayTiming(o.id, start: session.playback.currentTime, duration: o.duration)
                }
                Button("End at playhead") {
                    let end = session.playback.currentTime
                    if end > o.start { session.setOverlayTiming(o.id, start: o.start, duration: end - o.start) }
                }
                Button("Whole video") { session.setOverlayTiming(o.id, start: 0, duration: session.project.duration) }
            }
            .font(.caption).buttonStyle(.bordered)
        }
        .padding(.horizontal, 16)
    }

    private func row(_ title: String, _ value: Double, _ range: ClosedRange<Double>, _ change: @escaping (Double) -> Void) -> some View {
        HStack(spacing: 10) {
            Text(title).font(.caption).frame(width: 50, alignment: .leading)
            Text(String(format: "%.1f s", value)).font(.caption.monospacedDigit()).frame(width: 52, alignment: .trailing)
            Slider(value: Binding(get: { min(range.upperBound, max(range.lowerBound, value)) }, set: { change($0) }), in: range)
        }
    }

    private func motion(_ o: VZOverlay) -> some View {
        let ways: [(String, String)] = [("none", "None"), ("fade", "Fade"), ("pop", "Pop"), ("slide", "Slide")]
        return VStack(spacing: 8) {
            HStack(spacing: 6) {
                Text("In").font(.caption).frame(width: 30, alignment: .leading)
                ForEach(ways, id: \.0) { w in VZChip(title: w.1, on: o.animIn == w.0) { set("Animation") { $0.animIn = w.0 } } }
                Spacer()
            }
            HStack(spacing: 6) {
                Text("Out").font(.caption).frame(width: 30, alignment: .leading)
                ForEach(ways, id: \.0) { w in VZChip(title: w.1, on: o.animOut == w.0) { set("Animation") { $0.animOut = w.0 } } }
                Spacer()
            }
            VZSlider(value: o.opacity, range: 0...1, label: "Opacity") { v in set("Opacity") { $0.opacity = max(0.05, v) } }
        }
        .padding(.horizontal, 16)
    }

    private func arrange(_ o: VZOverlay) -> some View {
        VStack(spacing: 8) {
            HStack(spacing: 10) {
                Button { set("Centre") { $0.transform.x = 0; $0.transform.y = 0 } } label: { Label("Centre", systemImage: "scope") }
                Button { set("Straighten") { $0.transform.rotation = 0 } } label: { Label("Straighten", systemImage: "level") }
                Button { set("Mirror") { $0.transform.flipH.toggle() } } label: { Label("Mirror", systemImage: "arrow.left.and.right.righttriangle.left.righttriangle.right") }
            }
            .font(.caption).buttonStyle(.bordered)
            if !o.snap {
                VZSlider(value: min(3, o.transform.scale), range: 0.05...3, label: "Size") { v in set("Size") { $0.transform.scale = max(0.05, v) } }
                    .padding(.horizontal, 16)
            }
            if o.kind == .sticker, o.stickerKey.flatMap({ ChristmasArt.sticker($0) })?.hasEffects == true || o.recipe != nil {
                Toggle("Hearts, stars and sparkles", isOn: Binding(get: { o.effects }, set: { v in set("Effects") { $0.effects = v } }))
                    .font(.caption).padding(.horizontal, 16)
            }
            Text("Drag, pinch and twist it on the video to place it.").font(.caption2).foregroundStyle(.secondary)
        }
    }
}

// MARK: - The strip of overlays

/// One thin line per overlay across the whole video's length, with the playhead: what is on screen when, at a
/// glance. A tap selects one (its frame then shows on the video and takes the gestures).
struct VZOverlayLane: View {
    let session: VEEditorSession

    var body: some View {
        let overlays = session.overlays
        let total = max(1, Double(session.project.duration))
        // Each on a row where nothing else is on screen at the same time (a fourth used to share the
        // first one's row whether or not they overlapped).
        let rows = VZOverlay.rows(overlays)
        let rowCount = (rows.values.max() ?? 0) + 1
        if !overlays.isEmpty {
            GeometryReader { geo in
                let w = geo.size.width - 16
                ZStack(alignment: .topLeading) {
                    ForEach(overlays) { o in
                        let x = 8 + w * CGFloat(Double(o.start) / total)
                        let len = max(14, w * CGFloat(Double(min(o.duration, session.project.duration - o.start)) / total))
                        let on = o.id == session.selectedOverlayID
                        Button {
                            // (Not while a tool panel is open: its controls belong to what was selected.)
                            guard !session.document.inTransaction else { return }
                            session.selectedClipID = nil
                            session.selectedOverlayID = on ? nil : o.id
                        } label: {
                            HStack(spacing: 3) {
                                Image(systemName: o.kind == .text ? "textformat" : "face.smiling").font(.system(size: 9, weight: .bold))
                                Text(o.label).font(.system(size: 10, weight: .semibold)).lineLimit(1)
                                Spacer(minLength: 0)
                            }
                            .padding(.horizontal, 5)
                            .frame(width: len, height: 18, alignment: .leading)
                            .background((o.kind == .text ? VZTheme.accent : VZTheme.accent2).opacity(on ? 1 : 0.55),
                                        in: RoundedRectangle(cornerRadius: 5))
                            .overlay(RoundedRectangle(cornerRadius: 5).stroke(Color.white, lineWidth: on ? 1.5 : 0))
                        }
                        .buttonStyle(.plain)
                        .offset(x: x, y: CGFloat(rows[o.id] ?? 0) * 20 + 3)
                    }
                    Rectangle().fill(Color.white).frame(width: 1.5)
                        .offset(x: 8 + w * CGFloat(Double(session.playback.currentTime) / total))
                }
            }
            .frame(height: CGFloat(rowCount) * 20 + 6)
            .background(Color(white: 0.06))
            .foregroundStyle(.white)
        }
    }
}

// MARK: - Adding stickers

/// Which sticker sheet is up.
enum VZStickerSheet: String, Identifiable {
    case pack, cheeky, maker
    var id: String { rawValue }
}

/// The photo editor's sticker pickers and maker, handing what's picked to the timeline at the playhead.
struct VZStickerSheets: ViewModifier {
    let session: VEEditorSession
    @Binding var sheet: VZStickerSheet?

    func body(content: Content) -> some View {
        content.sheet(item: $sheet) { which in
            switch which {
            case .pack:
                ChristmasStickerPicker(title: "Stickers", stickers: ChristmasArt.stickers,
                                       onPickMine: { recipe, effects in session.addSticker(recipe: recipe, effects: effects) },
                                       onMake: { DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { sheet = .maker } },
                                       onPick: { sticker, effects in session.addSticker(key: sticker.key, effects: effects) })
            case .cheeky:
                ChristmasStickerPicker(title: "Cheeky Stickers", stickers: ChristmasArt.cheeky,
                                       onPickMine: { recipe, effects in session.addSticker(recipe: recipe, effects: effects) },
                                       onMake: { DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { sheet = .maker } },
                                       onPick: { sticker, effects in session.addSticker(key: sticker.key, effects: effects) })
            case .maker:
                StickerMakerView { recipe in session.addSticker(recipe: recipe, effects: true) }
            }
        }
    }
}

// MARK: - Sound

/// The Sound sheet: the clips' own sound on or off, and the music and sounds laid under the video.
struct VZAudioSheet: View {
    let session: VEEditorSession
    @Environment(\.dismiss) private var dismiss

    private var clips: [VEAudioClip] { session.project.tracks.audio.flatMap { $0 } }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Toggle("Mute the videos' own sound", isOn: Binding(get: { session.project.settings.muteOriginalAudio },
                                                                         set: { _ in session.toggleMuteOriginalAudio() }))
                } footer: {
                    Text("Each clip also has its own Volume (0–1000, 100 as recorded) and Fade in the clip's tools.")
                }
                Section {
                    if clips.isEmpty {
                        Text("No music or sounds yet.").foregroundStyle(.secondary)
                    }
                    ForEach(clips) { a in
                        VStack(alignment: .leading, spacing: 6) {
                            HStack {
                                Image(systemName: "music.note").foregroundStyle(VZTheme.accent)
                                Text(session.project.source(a.mediaId)?.displayName ?? "Sound").lineLimit(1)
                                Spacer()
                                Button(role: .destructive) { session.deleteAudio(a.id) } label: { Image(systemName: "trash") }
                                    .buttonStyle(.borderless)
                            }
                            slider("Volume", a.volume * 100, 0...300, "%.0f") { v in session.updateAudio(a.id) { $0.volume = v / 100 } }
                            slider("Starts at", VETimeUtil.seconds(a.timelineStart), 0...max(0.5, VETimeUtil.seconds(session.project.duration)), "%.1f s") { v in
                                session.updateAudio(a.id) { $0.timelineStart = VETimeUtil.fromSeconds(v) }
                            }
                            slider("Fade in", VETimeUtil.seconds(a.fadeIn), 0...5, "%.1f s") { v in session.updateAudio(a.id) { $0.fadeIn = VETimeUtil.fromSeconds(v) } }
                            slider("Fade out", VETimeUtil.seconds(a.fadeOut), 0...5, "%.1f s") { v in session.updateAudio(a.id) { $0.fadeOut = VETimeUtil.fromSeconds(v) } }
                            Toggle("Muted", isOn: Binding(get: { a.muted }, set: { v in session.updateAudio(a.id) { $0.muted = v } })).font(.footnote)
                        }
                        .padding(.vertical, 4)
                    }
                    Button {
                        dismiss()
                        DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { session.showImport = VEImportRequest(insertAtPlayhead: true, audioOnly: true) }
                    } label: { Label("Add Music or a Sound…", systemImage: "plus") }
                } header: { Text("Music and sounds") } footer: {
                    Text("Pick an audio file from the drive or Files; it starts at the playhead. Sound that runs past the end of the video isn't exported.")
                }
            }
            .navigationTitle("Sound")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        }
        .preferredColorScheme(.dark)
        .presentationDetents([.medium, .large])
        // A drag cut short by the sheet going away: its undo step is closed here (nothing open: nothing happens).
        .onDisappear { session.endAudioDrag() }
    }

    private func slider(_ title: String, _ value: Double, _ range: ClosedRange<Double>, _ format: String,
                        _ change: @escaping (Double) -> Void) -> some View {
        HStack(spacing: 8) {
            Text(title).font(.caption).frame(width: 62, alignment: .leading)
            Text(String(format: format, value)).font(.caption.monospacedDigit()).frame(width: 48, alignment: .trailing)
            // One drag of a slider is one undo step.
            Slider(value: Binding(get: { min(range.upperBound, max(range.lowerBound, value)) }, set: { change($0) }), in: range) { editing in
                if editing { session.document.beginTransaction("Sound") } else { session.endAudioDrag() }
            }
        }
    }
}

extension VEEditorSession {
    /// A change to one music / sound clip: part of the slider drag under way, else an undo step of its own.
    func updateAudio(_ id: String, _ mutate: @escaping (inout VEAudioClip) -> Void) {
        let change: (inout VEProject) -> Void = { p in
            for lane in p.tracks.audio.indices {
                if let i = p.tracks.audio[lane].firstIndex(where: { $0.id == id }) { mutate(&p.tracks.audio[lane][i]) }
            }
        }
        if document.inTransaction {
            document.updateTransaction(change)
            rebuildPreview()
        } else {
            edit("Sound", change)
        }
    }

    func endAudioDrag() {
        document.commitTransaction()
        rebuildPreview()
    }

    func deleteAudio(_ id: String) {
        edit("Remove sound") { p in
            for lane in p.tracks.audio.indices { p.tracks.audio[lane].removeAll { $0.id == id } }
        }
    }
}
