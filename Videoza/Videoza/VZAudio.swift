import SwiftUI
import AVFoundation

/// One of the music tracks that come with Videoza.
///
/// The thirty of them are **made by a program** — `mac/videoza_music.py` writes every note from seeded random
/// choices and a handful of synthesised instruments (plucked strings, bells, claps, a soft kick) — so they are
/// nobody's recording and nobody's tune: no licence to keep, nothing to credit. They are instrumental, bright and
/// simple, in the manner of an early-2000s advert. `Music/vzmusic.json` lists them; both it and the `.m4a`
/// files are the program's output (never edited by hand; run it again to change them).
nonisolated struct VZMusicTrack: Codable, Identifiable, Sendable, Equatable {
    var id: String
    var file: String
    var title: String
    var mood: String
    var bpm: Int
    var seconds: Double

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: VEDynamicKey.self)
        id = VECoding.get(c, "id", ""); file = VECoding.get(c, "file", ""); title = VECoding.get(c, "title", "Music")
        mood = VECoding.get(c, "mood", "Music"); bpm = VECoding.get(c, "bpm", 0); seconds = VECoding.get(c, "seconds", 0.0)
    }
}

nonisolated enum VZMusicLibrary {
    /// A resource of the app, wherever the build put it (at the bundle's top, or in its `Music` folder).
    static func resource(_ name: String, _ ext: String) -> URL? {
        Bundle.main.url(forResource: name, withExtension: ext) ?? Bundle.main.url(forResource: name, withExtension: ext, subdirectory: "Music")
    }

    /// The tracks that are really there (listed *and* in the bundle), in the list's order.
    static let tracks: [VZMusicTrack] = {
        guard let url = resource("vzmusic", "json"), let data = try? Data(contentsOf: url),
              let list = try? JSONDecoder().decode([VZMusicTrack].self, from: data) else { return [] }
        return list.filter { !$0.id.isEmpty && VZMusicLibrary.url(of: $0) != nil }
    }()

    static func url(of track: VZMusicTrack) -> URL? {
        let name = (track.file as NSString).deletingPathExtension, ext = (track.file as NSString).pathExtension
        return resource(name.isEmpty ? track.id : name, ext.isEmpty ? "m4a" : ext)
    }
}

/// **Audio.** The videos' own sound (on, off, or all turned up or down together); music and sounds laid under
/// the video, each with its own volume, place, trim, speed, fades and loop; the music that comes with Videoza;
/// and **Replace the Sound** — the videos' own sound muted and one piece of music or one file run under the
/// whole video in its place.
struct VZAudioSheet: View {
    let session: VEEditorSession
    @Environment(\.dismiss) private var dismiss
    @State private var showReplace = false
    @State private var replaceFromLibrary = false

    private var clips: [VEAudioClip] { session.project.tracks.audio.flatMap { $0 } }
    private var videoVolume: Double {
        let list = session.project.tracks.main.filter { $0.kind == .video }.map(\.volume)
        return list.isEmpty ? 1 : list.reduce(0, +) / Double(list.count)
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Toggle("Mute the videos' own sound", isOn: Binding(get: { session.project.settings.muteOriginalAudio },
                                                                         set: { _ in session.toggleMuteOriginalAudio() }))
                    if !session.project.settings.muteOriginalAudio {
                        slider("All clips", videoVolume * 100, 0...300, "%.0f") { v in session.setEveryClipVolume(v / 100) }
                    }
                    Button { showReplace = true } label: { Label("Replace the Sound…", systemImage: "arrow.triangle.2.circlepath") }
                        .confirmationDialog("Replace the videos' sound with", isPresented: $showReplace, titleVisibility: .visible) {
                            Button("Music That Comes with Videoza") { replaceFromLibrary = true }
                            Button("A File from the Drive or Files…") { pickFile(replacing: true) }
                            Button("Cancel", role: .cancel) {}
                        } message: {
                            Text("The videos' own sound is muted and the one you choose runs under the whole video, starting again if it is shorter and fading out at the end.")
                        }
                } header: { Text("The videos' own sound") } footer: {
                    Text("Each clip also has its own Volume and Fade in the clip's tools.")
                }
                Section {
                    NavigationLink { VZMusicList(session: session, replacing: false) { dismiss() } } label: {
                        Label("Music That Comes with Videoza", systemImage: "music.note.list")
                    }
                    Button { pickFile(replacing: false) } label: { Label("Add from the Drive or Files…", systemImage: "folder") }
                } header: { Text("Add music or a sound") } footer: {
                    Text("It starts at the playhead and plays with whatever else is there. Sound that runs past the end of the video isn't exported.")
                }
                Section {
                    if clips.isEmpty { Text("No music or sounds yet.").foregroundStyle(.secondary) }
                    ForEach(clips) { a in row(a) }
                } header: { Text("In this video") }
            }
            .navigationTitle("Audio")
            .navigationBarTitleDisplayMode(.inline)
            .navigationDestination(isPresented: $replaceFromLibrary) { VZMusicList(session: session, replacing: true) { dismiss() } }
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        }
        .preferredColorScheme(.dark)
        .presentationDetents([.medium, .large])
        // A drag cut short by the sheet going away: its undo step is closed here (nothing open: nothing happens).
        .onDisappear { session.endAudioDrag() }
    }

    private func pickFile(replacing: Bool) {
        dismiss()
        // (A moment later: the picker is a sheet of the editor's, and this sheet has to be gone first.)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.45) {
            session.showImport = VEImportRequest(insertAtPlayhead: true, audioOnly: true, replaceSound: replacing)
        }
    }

    private func row(_ a: VEAudioClip) -> some View {
        let source = session.project.source(a.mediaId)
        let whole = max(0.5, VETimeUtil.seconds(source?.duration ?? (a.sourceRange.start + a.sourceRange.duration)))
        return DisclosureGroup {
            slider("Volume", a.volume * 100, 0...300, "%.0f") { v in session.updateAudio(a.id) { $0.volume = v / 100 } }
            slider("Starts at", VETimeUtil.seconds(a.timelineStart), 0...max(0.5, VETimeUtil.seconds(session.project.duration)), "%.1f s") { v in
                session.updateAudio(a.id) { $0.timelineStart = VETimeUtil.fromSeconds(v) }
            }
            slider("Skip", VETimeUtil.seconds(a.sourceRange.start), 0...max(0.1, whole - 0.5), "%.1f s") { v in
                // The sound begins this far into itself; its end stays where it was.
                session.updateAudio(a.id) { c in
                    let end = c.sourceRange.start + c.sourceRange.duration
                    let start = min(VETimeUtil.fromSeconds(v), end - VETimeUtil.second / 2)
                    c.sourceRange = VERange(start: max(0, start), duration: max(VETimeUtil.second / 2, end - max(0, start)))
                }
            }
            slider("Length", VETimeUtil.seconds(a.sourceRange.duration), 0.5...max(0.6, whole - VETimeUtil.seconds(a.sourceRange.start)), "%.1f s") { v in
                session.updateAudio(a.id) { $0.sourceRange.duration = VETimeUtil.fromSeconds(v) }
            }
            slider("Speed", a.rate, 0.5...2, "%.2f×") { v in session.updateAudio(a.id) { $0.rate = abs(v - 1) < 0.03 ? 1 : v } }
            slider("Fade in", VETimeUtil.seconds(a.fadeIn), 0...5, "%.1f s") { v in session.updateAudio(a.id) { $0.fadeIn = VETimeUtil.fromSeconds(v) } }
            slider("Fade out", VETimeUtil.seconds(a.fadeOut), 0...5, "%.1f s") { v in session.updateAudio(a.id) { $0.fadeOut = VETimeUtil.fromSeconds(v) } }
            Toggle("Start again when it ends", isOn: Binding(get: { a.loops }, set: { v in session.updateAudio(a.id) { $0.loops = v } })).font(.footnote)
            Toggle("Keep its pitch when the speed changes", isOn: Binding(get: { a.keepPitch }, set: { v in session.updateAudio(a.id) { $0.keepPitch = v } })).font(.footnote)
            Toggle("Muted", isOn: Binding(get: { a.muted }, set: { v in session.updateAudio(a.id) { $0.muted = v } })).font(.footnote)
            Button("Run It Under the Whole Video") {
                session.updateAudio(a.id) { $0.timelineStart = 0; $0.loops = true; if $0.fadeOut == 0 { $0.fadeOut = VETimeUtil.fromSeconds(1.5) } }
            }
            .font(.footnote)
            Button("Remove", role: .destructive) { session.deleteAudio(a.id) }.font(.footnote)
        } label: {
            HStack {
                Image(systemName: a.muted ? "speaker.slash" : "music.note").foregroundStyle(VZTheme.accent)
                VStack(alignment: .leading, spacing: 1) {
                    Text(source?.displayName ?? "Sound").lineLimit(1)
                    Text("\(Int((a.volume * 100).rounded()))% · from \(String(format: "%.1f", VETimeUtil.seconds(a.timelineStart))) s" + (a.loops ? " · repeats" : ""))
                        .font(.caption2).foregroundStyle(.secondary)
                }
            }
        }
    }

    private func slider(_ title: String, _ value: Double, _ range: ClosedRange<Double>, _ format: String,
                        _ change: @escaping (Double) -> Void) -> some View {
        HStack(spacing: 8) {
            Text(title).font(.caption).frame(width: 62, alignment: .leading)
            Text(String(format: format, value)).font(.caption.monospacedDigit()).frame(width: 52, alignment: .trailing)
            // One drag of a slider is one undo step.
            Slider(value: Binding(get: { min(range.upperBound, max(range.lowerBound, value)) }, set: { change($0) }), in: range,
                   onEditingChanged: { editing in
                       if editing { session.document.beginTransaction("Sound") } else { session.endAudioDrag() }
                   })
        }
    }
}

/// The music that comes with Videoza: listened to here, and added to the video — or put in place of its sound.
struct VZMusicList: View {
    let session: VEEditorSession
    let replacing: Bool
    var onAdded: () -> Void
    @State private var player: AVAudioPlayer?
    @State private var playing: String?
    @State private var adding: String?

    private var moods: [String] {
        var seen: [String] = []
        for t in VZMusicLibrary.tracks where !seen.contains(t.mood) { seen.append(t.mood) }
        return seen
    }

    var body: some View {
        List {
            if VZMusicLibrary.tracks.isEmpty {
                Text("The music isn't in this build of Videoza.").foregroundStyle(.secondary)
            }
            ForEach(moods, id: \.self) { mood in
                Section(mood) {
                    ForEach(VZMusicLibrary.tracks.filter { $0.mood == mood }) { track in
                        HStack(spacing: 12) {
                            Button { toggle(track) } label: {
                                Image(systemName: playing == track.id ? "stop.fill" : "play.fill")
                                    .frame(width: 36, height: 36)
                                    .background(playing == track.id ? VZTheme.accent : VZTheme.raised, in: Circle())
                            }
                            .buttonStyle(.plain)
                            .accessibilityLabel(playing == track.id ? "Stop" : "Listen to \(track.title)")
                            VStack(alignment: .leading, spacing: 2) {
                                Text(track.title)
                                Text("\(track.bpm) bpm · \(Int(track.seconds.rounded())) s").font(.caption2).foregroundStyle(.secondary)
                            }
                            Spacer()
                            if adding == track.id {
                                ProgressView()
                            } else {
                                Button(replacing ? "Use" : "Add") { add(track) }
                                    .buttonStyle(.borderedProminent).controlSize(.small)
                                    .disabled(adding != nil)
                            }
                        }
                    }
                }
            }
            Section {
                EmptyView()
            } footer: {
                Text("Instrumental pieces made for Videoza by a program — no one's recording, free to use in anything. \(replacing ? "The one you choose replaces the videos' own sound and runs under the whole video." : "A piece is added at the playhead.")")
            }
        }
        .navigationTitle(replacing ? "Replace the Sound" : "Music")
        .navigationBarTitleDisplayMode(.inline)
        .onDisappear { player?.stop(); player = nil; playing = nil }
    }

    private func toggle(_ track: VZMusicTrack) {
        if playing == track.id { player?.stop(); playing = nil; return }
        guard let url = VZMusicLibrary.url(of: track), let next = try? AVAudioPlayer(contentsOf: url) else { return }
        player?.stop()
        session.playback.pause()
        // (Heard even with the ring switch off, as the editor's own playback is.)
        try? AVAudioSession.sharedInstance().setCategory(.playback, mode: .default)
        next.numberOfLoops = 0
        next.play()
        player = next
        playing = track.id
    }

    private func add(_ track: VZMusicTrack) {
        guard let url = VZMusicLibrary.url(of: track) else { return }
        player?.stop(); playing = nil
        adding = track.id
        let before = session.project.tracks.audio.flatMap { $0 }.map(\.id)
        session.replaceSoundWithNext = replacing
        Task {
            // (Brought in like any other file: copied into the project, so the project doesn't depend on the app.)
            await session.importAndWait([url], insertAtPlayhead: true, progress: nil)
            session.replaceSoundWithNext = false
            adding = nil
            let added = session.project.tracks.audio.flatMap { $0 }.contains { !before.contains($0.id) }
            guard added else { session.toast = "“\(track.title)” couldn't be added."; return }
            session.toast = replacing ? "“\(track.title)” now runs under the whole video; the clips' own sound is muted." : "“\(track.title)” added at the playhead."
            onAdded()
        }
    }
}

extension VEEditorSession {
    /// Every video clip's own volume set together (one undo step per drag, like the other Audio sliders).
    func setEveryClipVolume(_ v: Double) {
        let change: (inout VEProject) -> Void = { p in
            for i in p.tracks.main.indices where p.tracks.main[i].kind == .video { p.tracks.main[i].volume = max(0, min(10, v)) }
        }
        if document.inTransaction { document.updateTransaction(change); rebuildPreview() } else { edit("Volume of all clips", change) }
    }
}

/// The music strip under the timeline: each sound as a bar over the stretch of the video it plays through
/// (all the way to the end when it repeats), in the music's own colour. A tap opens Audio.
struct VZAudioLane: View {
    let session: VEEditorSession
    var onTap: () -> Void

    static let tint = Color(red: 0.16, green: 0.72, blue: 0.55)

    var body: some View {
        let sounds = session.project.tracks.audio.flatMap { $0 }
        let whole = max(1, Double(session.project.duration))
        if !sounds.isEmpty {
            GeometryReader { geo in
                let w = geo.size.width - 16
                ZStack(alignment: .topLeading) {
                    ForEach(Array(sounds.prefix(3).enumerated()), id: \.element.id) { i, a in
                        let start = min(Double(a.timelineStart), whole)
                        let end = a.loops ? whole : min(whole, Double(a.timelineEnd))
                        HStack(spacing: 3) {
                            Image(systemName: a.muted ? "speaker.slash.fill" : "music.note").font(.system(size: 9, weight: .bold))
                            Text(session.project.source(a.mediaId)?.displayName ?? "Sound").font(.system(size: 10, weight: .semibold)).lineLimit(1)
                            Spacer(minLength: 0)
                            if a.loops { Image(systemName: "repeat").font(.system(size: 8, weight: .bold)) }
                        }
                        .padding(.horizontal, 5)
                        .frame(width: max(14, w * CGFloat((end - start) / whole)), height: 18, alignment: .leading)
                        .background(Self.tint.opacity(a.muted ? 0.35 : 0.8), in: RoundedRectangle(cornerRadius: 5))
                        .offset(x: 8 + w * CGFloat(start / whole), y: CGFloat(i) * 20 + 3)
                    }
                    Rectangle().fill(Color.white).frame(width: 1.5)
                        .offset(x: 8 + w * CGFloat(Double(session.playback.currentTime) / whole))
                }
            }
            .frame(height: CGFloat(min(3, sounds.count)) * 20 + 6)
            .background(Color(white: 0.06))
            .foregroundStyle(.white)
            .contentShape(Rectangle())
            .onTapGesture(perform: onTap)
            .accessibilityLabel("\(sounds.count) sound\(sounds.count == 1 ? "" : "s"). Opens Audio.")
        }
    }
}

