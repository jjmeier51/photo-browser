import SwiftUI
import AVFoundation

/// The editor screen: preview with on-canvas gizmo, transport row, the UIKit timeline and a
/// context-sensitive tool bar (TL-2). Tool sheets replace the bar and confirm with ✓ / cancel
/// with ✕, each one undo step.
struct VEEditorView: View {
    @State var session: VEEditorSession
    var onClose: (() -> Void)?
    /// Called with the Exports folder so the host can navigate there (EXP-10).
    var onShowInBrowser: ((URL) -> Void)?
    /// Videoza: open AI Director as soon as the editor is up, and on which screen (references sent over for a
    /// new AI video open its Create screen).
    var opensAI: VZAIStart?
    @State private var openedAI = false

    @State private var tool: VETool?
    @State private var showExport = false
    @State private var showSettings = false
    @State private var showRename = false
    @State private var renameDraft = ""
    @State private var fullScreen = false
    /// Videoza: the preview looked at closer (the view only — see `VEPreviewUIView`).
    @State private var previewZoom: CGFloat = 1
    @State private var zoomLocked = false
    @State private var zoomReset = 0
    @State private var showMissing = false
    @State private var relinkSource: VEMediaSource?
    @State private var closing = false
    @State private var stickerSheet: VZStickerSheet?
    @State private var showAudio = false
    /// The clip's tool bar is showing its Retouch tools (one level down).
    @State private var retouchLevel = false
    @State private var showReorder = false
    /// Videoza: AI Director, and how it was opened (on the selected clip, or for new footage).
    @State private var aiStart: VZAIStart?

    private var doc: VEDocument { session.document }
    private var project: VEProject { session.project }

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
            topBar
            GeometryReader { geo in
                let landscape = geo.size.width > geo.size.height && geo.size.width > 700
                Group {
                    if landscape && fullScreen {
                        // Videoza: sideways, full screen is the picture and its transport row alone (the
                        // button used to do nothing in this layout).
                        VStack(spacing: 0) { preview; transport }
                    } else if landscape {
                        HStack(spacing: 0) {
                            VStack(spacing: 0) { preview; transport }
                                .frame(width: geo.size.width * 0.55)
                            Divider()
                            // (Room for a panel's controls: the height, less the timeline and the panel's own row.)
                            VStack(spacing: 0) { timeline; Spacer(minLength: 0); toolArea(room: geo.size.height - 120 - 70) }
                        }
                    } else {
                        VStack(spacing: 0) {
                            // The picture takes whatever the rows below leave (it was a fixed 38 % of the
                            // height, which on a tall iPhone left a black band under the tools).
                            // It is never squeezed below a usable size: a tall tool panel scrolls instead (`VEToolSheet`).
                            // With a tool panel open the picture may be a little smaller still, so the panel's
                            // controls have room on a short iPhone.
                            preview.frame(minHeight: tool == nil ? 200 : 150, maxHeight: .infinity).layoutPriority(1)
                            transport
                            if !fullScreen {
                                timeline
                                // (What is left for a panel's controls once the picture, the transport row, the
                                // timeline and the panel's own ✕ / ✓ row have their least.)
                                toolArea(room: geo.size.height - 150 - 46 - 120 - 70)
                            }
                        }
                    }
                }
            }
            }
            .background(Color.black.ignoresSafeArea())
            // Videoza: the editor is worked right down to the bottom edge — the tool rows scroll sideways there and
            // a panel's controls are dragged there — which is where iOS listens for "switch apps" and "go home".
            // Asked to defer, iOS takes the first such drag for the app and shows its bar; a second one does it.
            .defersSystemGestures(on: .bottom)
            // Videoza: its own top bar (below), not the navigation bar's. On iOS 26 the system puts each bar item
            // in a glass capsule of its own and gives a long title no room: Close, the project's name and Export
            // were drawn over one another.
            .toolbar(.hidden, for: .navigationBar)
        }
        .preferredColorScheme(.dark)
        .onAppear { session.start(); VZAIDirector.shared.notice = nil }
        .sheet(item: $session.showImport) { req in
            VEImportPicker(session: session, mode: .add(insertAtPlayhead: req.insertAtPlayhead), audioOnly: req.audioOnly, replaceSound: req.replaceSound)
        }
        .sheet(isPresented: $showExport) { VEExportSheet(session: session) { _ in showExport = false } }
        .sheet(isPresented: $showAudio) { VZAudioSheet(session: session) }
        .sheet(isPresented: $showReorder) { VZReorderSheet(session: session) }
        .sheet(item: $aiStart) { start in
            // (`leave`: a result is to be edited in a project of its own — this editor closes, once the sheet has gone.)
            VZAIDirectorSheet(session: session, start: start, leave: {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { close() }
            })
        }
        .task {
            // (Once, and after the editor has finished arriving: a sheet asked for while its cover is still
            // sliding in is dropped.)
            guard let opensAI, !openedAI else { return }
            openedAI = true
            try? await Task.sleep(nanoseconds: 600_000_000)
            // (After "Some files were skipped" has been read, if it is up: two things presented at once lose one.)
            while !session.importSkipped.isEmpty {
                try? await Task.sleep(nanoseconds: 300_000_000)
                if Task.isCancelled { return }
            }
            guard aiStart == nil, tool == nil, session.showImport == nil, !Task.isCancelled else { return }
            session.playback.pause()
            aiStart = opensAI
        }
        // (A generation that finishes while the editor is open says so here; it is never put on the timeline by itself.)
        .onChange(of: VZAIDirector.shared.notice) { _, said in
            if let said { session.toast = said; VZAIDirector.shared.notice = nil }
        }
        // (Also when the selected clip itself has gone — an undo — with its id left behind.)
        .onChange(of: session.selectedClip?.id) { _, id in if id == nil { retouchLevel = false } }
        .modifier(VZStickerSheets(session: session, sheet: $stickerSheet))
        .sheet(isPresented: $showSettings) { VEProjectSettingsSheet(session: session) }
        .sheet(isPresented: $session.showCoverSheet) { VECoverSheet(session: session) }
        .sheet(item: $relinkSource) { src in
            VEImportPicker(session: session, mode: .relink(sourceID: src.id, kind: src.kind))
        }
        .sheet(isPresented: $session.driveLost) {
            VEDriveLostSheet(lastSaved: doc.lastSavedAt) {
                // Leave without the drive: nothing can be saved, so nothing is tried.
                session.abandon()
                session.driveLost = false
                onClose?()
            }
            .interactiveDismissDisabled(true)
        }
        .alert("Rename Project", isPresented: $showRename) {
            TextField("Name", text: $renameDraft)
            Button("Rename") { session.rename(renameDraft) }
            Button("Cancel", role: .cancel) {}
        }
        .alert("Some files were skipped", isPresented: Binding(get: { !session.importSkipped.isEmpty }, set: { if !$0 { session.importSkipped = [] } })) {
            Button("OK") { session.importSkipped = [] }
        } message: {
            Text(session.importSkipped.prefix(5).map { "\($0.name): \($0.reason)" }.joined(separator: "\n"))
        }
        .overlay(alignment: .bottom) { toastView }
        .overlay { importOverlay }
        .overlay {
            // A clip's reversed copy being made (once per video: it is kept with the project).
            if let p = session.reverseProgress {
                // (Nothing else is to be touched meanwhile: the step it ends in is an edit of its own.)
                Color.black.opacity(0.45).ignoresSafeArea().contentShape(Rectangle()).onTapGesture { }
                VStack(spacing: 10) {
                    ProgressView(value: p).tint(VZTheme.accent)
                    Text("Reversing… \(Int(p * 100))%").font(.footnote.monospacedDigit())
                    Text("Done once for this video; after that it turns round at once.").font(.caption2).foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                    Button("Cancel") { session.cancelReverse() }.font(.footnote.weight(.semibold))
                }
                .padding(16).frame(width: 270).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14))
            }
        }
        .overlay {
            // Saving and drawing the cover can take a moment on a drive: say so (a greyed Close looked like a hang).
            if closing {
                VStack(spacing: 10) {
                    ProgressView()
                    Text("Saving…").font(.footnote)
                }
                .padding(18).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12))
            }
        }
    }

    // MARK: Top bar

    /// Close · the project's name · resolution · Export — CapCut's arrangement. The name takes what is left
    /// between the buttons and is cut in its middle when it doesn't fit; nothing can be drawn over anything else.
    private var topBar: some View {
        HStack(spacing: 10) {
            VZRoundButton(symbol: "xmark", label: "Close the project") { close() }
                .disabled(closing)
            Button { renameDraft = project.name; showRename = true } label: {
                HStack(spacing: 4) {
                    Text(project.name).font(.subheadline.weight(.semibold)).lineLimit(1).truncationMode(.middle)
                    if !doc.readOnly { Image(systemName: "pencil").font(.caption2).foregroundStyle(.secondary) }
                }
                .frame(maxWidth: .infinity)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .foregroundStyle(.white)
            .disabled(doc.readOnly)
            .accessibilityLabel("Project \(project.name)")
            .accessibilityHint("Rename")
            // AI Director — always in sight, whatever is selected below. On a video clip (the selected one, else
            // the one under the playhead) it opens to edit that clip; a dot says a result is waiting to be seen.
            Button { openAI() } label: {
                HStack(spacing: 4) {
                    Image(systemName: "sparkles").font(.system(size: 13, weight: .bold))
                    Text("AI").font(.caption.weight(.heavy))
                }
                .foregroundStyle(.white)
                .padding(.horizontal, 11).frame(height: 32)
                .background(VZTheme.gradient, in: Capsule())
                .overlay(alignment: .topTrailing) {
                    if !VZAIDirector.shared.waitingForReview.isEmpty {
                        Circle().fill(Color.green).frame(width: 9, height: 9).overlay(Circle().stroke(Color.black, lineWidth: 1.5)).offset(x: 2, y: -2)
                    }
                }
                .frame(minWidth: 44, minHeight: 44)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .disabled(tool != nil)
            .opacity(tool != nil ? 0.4 : 1)
            .accessibilityLabel("AI Director")
            .accessibilityHint("Edit this clip, or make new footage, with AI")
            Button { showSettings = true } label: {
                HStack(spacing: 3) {
                    Text(project.settings.resolution.rawValue)
                    Image(systemName: "chevron.down").font(.system(size: 8, weight: .bold))
                }
                .font(.caption.weight(.bold)).foregroundStyle(.white)
                .padding(.horizontal, 11).frame(height: 32)
                .background(VZTheme.raised, in: Capsule())
                // (A 32-point pill with a 44-point touch.)
                .frame(minWidth: 44, minHeight: 44)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Project settings, \(project.settings.resolution.rawValue)")
            if let going = VZExportCenter.shared.item(for: doc.packageURL), going.job.isRunning || going.job.isQueued {
                // An export of this project is under way (its screen hidden): how far, and a way back to it.
                Button { showExport = true } label: {
                    HStack(spacing: 5) {
                        ProgressView().controlSize(.mini).tint(.white)
                        Text(going.job.isQueued ? "Waiting" : "\(Int(going.job.fraction * 100))%").monospacedDigit()
                    }
                }
                .buttonStyle(VZPrimaryCapsule())
            } else {
                Button("Export") { showExport = true }
                    .buttonStyle(VZPrimaryCapsule())
                    .disabled(project.duration <= 0 || doc.readOnly)
            }
        }
        .padding(.horizontal, 12).padding(.vertical, 6)
        .background(Color.black)
    }

    // MARK: Preview

    private var preview: some View {
        ZStack {
            VEPreviewView(player: session.playback.player, canvasSize: project.settings.canvas.size, gizmo: gizmoState,
                          onPixelSize: { px in
                              if session.playback.previewPixelSize != px { session.playback.previewPixelSize = px; session.rebuildPreview() }
                          },
                          onTransform: { t, phase in
                              if tool == .vz(.erase) { session.eraseTransform(t, phase: phase) }
                              else if session.selectedOverlayID != nil { session.overlayTransform(t, phase: phase) } else { session.canvasTransform(t, phase: phase) }
                          },
                          onTapCanvas: { tapCanvas() },
                          zoomLocked: zoomLocked, zoomReset: zoomReset,
                          onZoom: { z in if abs(z - previewZoom) > 0.01 { previewZoom = z } })
            // Looking closer: the magnifier gives two-finger gestures to the view (they otherwise resize what is
            // selected); once zoomed, the badge says how far and puts the whole picture back.
            VZGlassGroup {
            VStack {
                Spacer()
                HStack(spacing: 6) {
                    Spacer()
                    if previewZoom > 1.01 {
                        Button { zoomReset += 1; zoomLocked = false } label: {
                            Label(String(format: "%.1f×", Double(previewZoom)), systemImage: "xmark")
                                .font(.caption2.bold().monospacedDigit())
                                .padding(.horizontal, 9).padding(.vertical, 6)
                                .contentShape(Capsule())
                        }
                        .buttonStyle(.plain)
                        .vzGlassOverMedia(Capsule(), interactive: true)
                        .accessibilityLabel("Show the whole picture")
                    }
                    Button {
                        zoomLocked.toggle()
                        if zoomLocked { session.toast = "Pinch the picture to look closer. The video itself isn't cropped or changed." }
                    } label: {
                        Image(systemName: zoomLocked ? "plus.magnifyingglass" : "magnifyingglass")
                            .font(.caption.bold())
                            .frame(width: 32, height: 32)
                            .contentShape(Circle())
                    }
                    .buttonStyle(.plain)
                    .modifier(VZGlassSurface(shape: Circle(), overMedia: true, tint: zoomLocked ? VZTheme.accent : nil, interactive: true,
                                             fallback: AnyShapeStyle(zoomLocked ? VZTheme.accent : Color.black.opacity(0.5))))
                    .accessibilityLabel(zoomLocked ? "Gestures zoom the picture" : "Zoom the picture")
                }
                .foregroundStyle(.white)
                .padding(8)
            }
            }
            VStack {
                HStack {
                    if session.playback.usesProxy {
                        Text("Proxy").font(.caption2.bold()).padding(.horizontal, 7).padding(.vertical, 3)
                            .vzGlassOverMedia(Capsule())
                    }
                    if project.settings.hdr {
                        Text("HDR").font(.caption2.bold()).padding(.horizontal, 7).padding(.vertical, 3)
                            .vzGlassOverMedia(Capsule())
                    }
                    if session.playback.isBuilding { ProgressView().controlSize(.small) }
                    Spacer()
                    if !session.missingSources.isEmpty {
                        Button { showMissing = true } label: {
                            Label("Missing media", systemImage: "exclamationmark.triangle.fill").font(.caption.bold())
                                .padding(.horizontal, 8).padding(.vertical, 4).background(.yellow.opacity(0.9), in: Capsule()).foregroundStyle(.black)
                        }
                        .confirmationDialog("Missing media", isPresented: $showMissing, titleVisibility: .visible) {
                            ForEach(session.missingSources) { s in
                                Button("Relink \(s.displayName)…") { relinkSource = s }
                            }
                        } message: {
                            Text(session.relinkSearching ? "Searching the drive for moved files…" : "These files aren't where the project expects them. Relink them to export.")
                        }
                    }
                }
                .padding(8)
                Spacer()
                if let e = doc.saveError {
                    Text(e).font(.caption).padding(6).background(.red.opacity(0.8), in: RoundedRectangle(cornerRadius: 6)).padding(.bottom, 4)
                }
            }
        }
        .background(Color.black)
    }

    /// A tap on the video: whatever is selected is let go; with nothing selected, the text or sticker on
    /// screen at the playhead is taken, else the clip.
    private func tapCanvas() {
        guard tool == nil else { return }
        if session.selectedOverlayID != nil { session.selectedOverlayID = nil; return }
        if session.selectedClipID != nil { session.selectedClipID = nil; return }
        if let o = session.overlay(at: session.playback.currentTime) { session.selectedOverlayID = o.id; return }
        if let hit = project.mainClip(at: session.playback.currentTime) { session.selectedClipID = hit.clip.id }
    }

    private var gizmoState: VEGizmoState? {
        // The Remove panel: the frame is the region being painted out (moved and sized like anything else).
        if tool == .vz(.erase) { return session.eraseGizmo() }
        // A selected text or sticker has the frame (and the gestures); its picture's size is its "source".
        if let o = session.selectedOverlay {
            guard tool == nil || tool == .vz(.overlay),
                  let size = VZOverlayImages.size(of: o, project: project, package: doc.packageURL, store: session.store) else { return nil }
            return VEGizmoState(clipID: o.id, sourceSize: size, crop: VECrop(), transform: o.transform,
                                snapping: session.settings.snapping, haptics: session.settings.haptics)
        }
        guard let c = session.selectedClip, let s = project.source(c.mediaId), tool == nil || tool == .edit else { return nil }
        return VEGizmoState(clipID: c.id, sourceSize: s.displaySize.cgSize, crop: c.crop, transform: c.transform,
                            snapping: session.settings.snapping, haptics: session.settings.haptics)
    }

    // MARK: Transport (PRV-1)

    private var transport: some View {
        let p = session.playback
        // CapCut's row: the time at the left, Play in the very middle (with a frame step either side of it),
        // Undo, Redo and Full Screen at the right. Two layers, so Play is centred on the row whatever the
        // widths of what sits at its ends.
        return ZStack {
            HStack(spacing: 4) {
                Text("\(VETimeUtil.format(p.currentTime, fps: p.frameRate)) / \(VETimeUtil.format(project.duration, fps: p.frameRate))")
                    .font(.system(size: 12, weight: .medium).monospacedDigit()).foregroundStyle(.white.opacity(0.6))
                    .lineLimit(1).minimumScaleFactor(0.8)
                Spacer(minLength: 120)
                transportButton("arrow.uturn.backward", "Undo") { session.undo() }.disabled(!doc.canUndo || tool != nil)
                transportButton("arrow.uturn.forward", "Redo") { session.redo() }.disabled(!doc.canRedo || tool != nil)
                transportButton(fullScreen ? "arrow.down.right.and.arrow.up.left" : "arrow.up.left.and.arrow.down.right",
                                fullScreen ? "Leave full screen" : "Full screen") { withAnimation(.spring(duration: 0.22)) { fullScreen.toggle() } }
            }
            HStack(spacing: 6) {
                transportButton("backward.frame", "Back one frame") { p.step(-1) }
                Button { p.togglePlay() } label: {
                    Image(systemName: p.isPlaying ? "pause.fill" : "play.fill").font(.system(size: 26)).frame(width: 44, height: 44)
                        .contentShape(Rectangle())
                }
                .disabled(project.duration <= 0)
                .accessibilityLabel(p.isPlaying ? "Pause" : "Play")
                transportButton("forward.frame", "Forward one frame") { p.step(1) }
            }
        }
        .foregroundStyle(.white)
        .padding(.horizontal, 12)
        .frame(height: 46)
        .background(VZTheme.chrome)
        .highPriorityGesture(undoSwipe)
    }

    private func transportButton(_ symbol: String, _ label: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            // (34 wide: on a 375-point iPhone the row's ends and its middle then keep clear of one another.)
            Image(systemName: symbol).font(.system(size: 17, weight: .medium)).frame(width: 34, height: 44).contentShape(Rectangle())
        }
        .buttonStyle(VZToolPress())
        .accessibilityLabel(label)
    }

    /// PRJ-4: three-finger swipes mirror undo / redo. SwiftUI can't count fingers, so a horizontal
    /// drag on the transport row with the system's three-finger undo gesture is left to UIKit; this
    /// is the keyboard-free fallback.
    private var undoSwipe: some Gesture {
        DragGesture(minimumDistance: 60).onEnded { v in
            if v.translation.width < -60 { session.undo() } else if v.translation.width > 60 { session.redo() }
        }
    }

    // MARK: Timeline

    private var timeline: some View {
        // CapCut's stack: text and stickers above the main track, music below it — one colour per kind.
        // With a tool panel open the two strips step aside: on a short iPhone the panel needs their room.
        VStack(spacing: 0) {
            if tool == nil { VZOverlayLane(session: session) }
            VETimeline(model: session.timelineModel, playhead: session.playback.currentTime, isPlaying: session.playback.isPlaying,
                       thumbsRevision: session.thumbsRevision, provider: session.thumbs, delegate: session)
                .frame(minHeight: 120, maxHeight: 170)
            if tool == nil { VZAudioLane(session: session) { showAudio = true } }
        }
    }

    // MARK: Tools (TL-2)

    /// The bottom of the editor: a row of tools, or the open tool's panel. `room`: the height there is for a
    /// panel's controls (they scroll within it when there are more).
    ///
    /// **It is never squeezed.** The picture above takes every point the rows below don't insist on
    /// (`layoutPriority`), and what a view "insists on" is the least it says it can live with. The panel used to
    /// say 72 points (`.frame(minHeight: 72)` — which in SwiftUI means "at least 72", and so "72 will do"): it was
    /// given 72, and its 170 points of controls were drawn centred on that slot — over the timeline above and off
    /// the bottom of the screen below. That was the cut-off sliders. `.fixedSize` makes the answer "exactly what
    /// I hold".
    private func toolArea(room: CGFloat) -> some View {
        Group {
            if let activeTool = tool {
                VEToolSheet(session: session, tool: activeTool, most: max(96, min(232, room)), onDismiss: closeTool)
                    .transition(.move(edge: .bottom))
            } else if session.selectedOverlay != nil {
                overlayToolBar
            } else if session.selectedClip != nil {
                clipToolBar
            } else {
                topToolBar
            }
        }
        .frame(maxWidth: .infinity)
        .fixedSize(horizontal: false, vertical: true)
        .background(VZTheme.chrome)
        .overlay(alignment: .top) { Rectangle().fill(Color.white.opacity(0.06)).frame(height: 0.5) }
        .animation(.easeInOut(duration: 0.15), value: tool)
        .animation(.easeInOut(duration: 0.15), value: retouchLevel)
    }

    /// Opens AI Director: on the selected video clip, else on the one under the playhead (which it selects),
    /// else for new footage; on its queue when a finished result is waiting to be looked at.
    private func openAI() {
        guard tool == nil else { return }
        session.playback.pause()
        if !VZAIDirector.shared.waitingForReview.isEmpty { aiStart = .queue; return }
        if let clip = session.selectedClip, clip.kind == .video { aiStart = .clip(clip.id); return }
        if session.selectedClip == nil, let hit = project.mainClip(at: session.playback.currentTime), hit.clip.kind == .video {
            session.selectedOverlayID = nil
            session.selectedClipID = hit.clip.id
            aiStart = .clip(hit.clip.id)
            return
        }
        aiStart = .new
    }

    /// Closes the open tool sheet. A named method rather than an inline `{ tool = nil }`: inside
    /// `if let tool` the shorthand binding shadows the `@State` property, and the Swift 6.4
    /// type-checker asserts (NamingPatternRequest) instead of diagnosing the assignment.
    private func closeTool() {
        tool = nil
    }

    /// Selects the clip under the playhead (the first, with none there) and opens a clip tool on it (nil: only
    /// selects, which brings up the clip's tools).
    private func onClip(_ t: VETool?) {
        if session.selectedClip == nil {
            guard let clip = project.mainClip(at: session.playback.currentTime)?.clip ?? project.tracks.main.first else {
                session.toast = "Add a video first."
                retouchLevel = false
                return
            }
            session.selectedClipID = clip.id
        }
        session.selectedOverlayID = nil
        if let t { tool = t }
    }

    /// Text or a caption at the playhead, with its panel open. Not on an empty project: there is nothing for
    /// it to sit on, and nothing would be drawn.
    private func addWords(caption: Bool) {
        guard project.duration > 0 else { session.toast = "Add a video first."; return }
        session.beginTool(caption ? "Add caption" : "Add text")
        if caption { session.addText("Caption", snap: true) } else { session.addText() }
        tool = .vz(.overlay)
    }

    /// One row of tools. With `back`, a round button at its left end that goes up a level — where CapCut has
    /// its chevron — and stays put while the tools scroll.
    private func toolRow<Content: View>(back: (() -> Void)? = nil, @ViewBuilder _ content: () -> Content) -> some View {
        HStack(spacing: 0) {
            if let back {
                VZRoundButton(symbol: "chevron.left", size: 36, label: "Back", action: back)
                    .padding(.leading, 10).padding(.trailing, 4)
            }
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 2) { content() }
                    .padding(.horizontal, back == nil ? 8 : 4)
            }
        }
        .frame(height: 70)
    }

    /// Nothing selected: the project's tools, in CapCut's order.
    private var topToolBar: some View {
        toolRow {
            toolButton("Add", "plus.square") { session.showImport = VEImportRequest(insertAtPlayhead: false) }
            // AI Director with nothing selected: new footage, and the queue of what is being made.
            // (Straight to the queue when something is waiting there to be looked at.)
            toolButton("AI Director", "sparkles", tint: VZTheme.accent2) { openAI() }
            toolButton("Edit", "scissors") {
                if let hit = project.mainClip(at: session.playback.currentTime) { session.selectedClipID = hit.clip.id }
                else if let first = project.tracks.main.first { session.selectedClipID = first.id }
            }
            toolButton("Audio", "music.note") { showAudio = true }
            // (The panel's undo step is opened first, so the new text is part of it: ✕ takes it away again.)
            toolButton("Text", "textformat") { addWords(caption: false) }
            toolButton("Caption", "captions.bubble") { addWords(caption: true) }
            Menu {
                // (Each a tick later: a sheet presented straight from a menu's button can be swallowed.)
                Button { DispatchQueue.main.async { stickerSheet = .pack } } label: { Label("Stickers, Sayings and Logos", systemImage: "face.smiling") }
                Button { DispatchQueue.main.async { stickerSheet = .cheeky } } label: { Label("Cheeky Pack", systemImage: "heart") }
                Button { DispatchQueue.main.async { stickerSheet = .maker } } label: { Label("Make a Sticker…", systemImage: "wand.and.stars") }
            } label: { toolLabel("Stickers", "face.smiling") }
            .disabled(doc.readOnly || project.duration <= 0)
            toolButton("Retouch", "sparkles") { retouchLevel = true; onClip(nil) }
            toolButton("Filters", "camera.filters") { onClip(.filter) }
            toolButton("Adjust", "slider.horizontal.3") { onClip(.vz(.adjust)) }
            toolButton("Reorder", "arrow.up.arrow.down") { showReorder = true }
                .disabled(project.tracks.main.count < 2)
            toolButton("Ratio", "aspectratio") { tool = .ratio }
            toolButton("Cover", "photo.on.rectangle") { session.showCoverSheet = true }
            toolButton("Settings", "gearshape") { showSettings = true }
        }
    }

    /// A clip selected.
    private var clipToolBar: some View {
        let clip = session.selectedClip
        let isStill = clip?.hasSpeed == false
        let hasSound: Bool = {
            guard let c = clip else { return false }
            // (An AI clip can carry the original's sound without having any of its own.)
            return !isStill && ((project.source(c.mediaId)?.hasAudio == true && !c.audioExtracted) || c.aiSound != nil)
        }()
        return Group {
            if retouchLevel {
                // One level down: the tools that follow the person in the frame.
                toolRow(back: { retouchLevel = false }) {
                    toolButton("Body", "figure.stand") { tool = .vz(.body) }
                    toolButton("Face", "face.smiling") { tool = .vz(.face) }
                    toolButton("Makeup", "paintbrush.pointed") { tool = .vz(.makeup) }
                    toolButton("Skin & Hair", "comb") { tool = .vz(.skin) }
                    toolButton("Contort", "tornado") { tool = .vz(.contort) }
                    toolButton("Background", "person.and.background.dotted") { tool = .vz(.backdrop) }
                }
            } else {
                toolRow(back: { session.selectedClipID = nil }) {
                    // AI Director on this clip (a video; a clip playing backwards opens it for new footage only).
                    if clip?.kind == .video, let id = clip?.id {
                        toolButton("AI Edit", "wand.and.stars", tint: VZTheme.accent2) { session.playback.pause(); aiStart = .clip(id) }
                    }
                    // An AI clip that took the place of something: the way back to the original.
                    if clip?.aiOriginal != nil {
                        toolButton("Original", "arrow.uturn.backward.circle") { session.aiRevertSelected() }
                    }
                    toolButton("Split", "scissors") { session.split() }.disabled(!session.canSplit)
                    if !isStill { toolButton("Speed", "gauge.with.needle") { tool = .speed } }
                    if hasSound { toolButton("Volume", "speaker.wave.2") { tool = .volume } }
                    if hasSound { toolButton("Fade", "waveform.path.ecg") { tool = .vz(.fade) } }
                    if isStill { toolButton("Duration", "timer") { tool = .duration } }
                    toolButton("Retouch", "sparkles") { retouchLevel = true }
                    toolButton("Remove", "eraser") { tool = .vz(.erase) }
                    toolButton("Camera", "camera.viewfinder") { tool = .vz(.camera) }
                    toolButton("Filters", "camera.filters") { tool = .filter }
                    toolButton("Adjust", "slider.horizontal.3") { tool = .vz(.adjust) }
                    toolButton("Crop", "crop.rotate") { tool = .edit }
                    toolButton("Lens", "camera.aperture") { tool = .vz(.lens) }
                    toolButton("Opacity", "circle.lefthalf.filled") { tool = .opacity }
                    toolButton("Canvas", "rectangle.on.rectangle") { tool = .canvas }
                    if clip?.kind == .video {
                        toolButton(session.selectedPlaysBackwards ? "Forwards" : "Reverse",
                                   session.selectedPlaysBackwards ? "forward.fill" : "backward.fill") { session.toggleReverse() }
                    }
                    if !isStill { toolButton("Freeze", "snowflake") { session.freezeFrame() } }
                    toolButton("Copy", "plus.square.on.square") { session.duplicateSelected() }
                    toolButton("Reorder", "arrow.up.arrow.down") { showReorder = true }
                        .disabled(project.tracks.main.count < 2)
                    toolButton("Delete", "trash", tint: .red) { session.deleteSelected() }
                }
            }
        }
    }

    /// A text or sticker selected.
    private var overlayToolBar: some View {
        let o = session.selectedOverlay
        return toolRow(back: { session.selectedOverlayID = nil }) {
            toolButton(o?.kind == .text ? "Edit" : "Timing", o?.kind == .text ? "character.cursor.ibeam" : "timer") { tool = .vz(.overlay) }
            toolButton("Copy", "plus.square.on.square") { if let id = o?.id { session.duplicateOverlay(id) } }
            toolButton("To Front", "square.3.layers.3d.top.filled") { if let id = o?.id { session.reorderOverlay(id, toFront: true) } }
            toolButton("To Back", "square.3.layers.3d.bottom.filled") { if let id = o?.id { session.reorderOverlay(id, toFront: false) } }
            toolButton("Delete", "trash", tint: .red) { if let id = o?.id { session.deleteOverlay(id) } }
        }
    }

    /// A tool: its symbol over its name, CapCut's way — a 22-point symbol over an 11-point label (Apple's
    /// smallest text size; CapCut's own labels are criticised as too small), 64 points wide.
    private func toolLabel(_ title: String, _ symbol: String, tint: Color = .white) -> some View {
        VStack(spacing: 5) {
            Image(systemName: symbol).font(.system(size: 22, weight: .regular)).frame(height: 26)
            Text(title).font(.system(size: 11, weight: .medium)).lineLimit(1).minimumScaleFactor(0.75)
        }
        .frame(width: 64, height: 58)
        .foregroundStyle(tint)
        .contentShape(Rectangle())
    }

    private func toolButton(_ title: String, _ symbol: String, tint: Color = .white, action: @escaping () -> Void) -> some View {
        Button(action: action) { toolLabel(title, symbol, tint: tint) }
            .buttonStyle(VZToolPress())
            .disabled(doc.readOnly)
    }

    // MARK: Overlays

    private var toastView: some View {
        Group {
            if let t = session.toast {
                Text(t).font(.footnote).multilineTextAlignment(.center)
                    .padding(.horizontal, 14).padding(.vertical, 10)
                    .vzGlassOverMedia(RoundedRectangle(cornerRadius: 16, style: .continuous))
                    .padding(.bottom, 90).padding(.horizontal)
                    .transition(.opacity)
                    // (Keyed on the message count: the same words posted again get their full four seconds.)
                    .task(id: session.toastStamp) {
                        try? await Task.sleep(nanoseconds: 4_000_000_000)
                        if !Task.isCancelled, session.toast == t { session.toast = nil }
                    }
            }
        }
        .animation(.easeInOut, value: session.toast)
    }

    private var importOverlay: some View {
        Group {
            if let p = session.importProgress {
                VStack(spacing: 10) {
                    ProgressView(value: p.fraction)
                    Text(p.name.isEmpty ? "Importing…" : "Importing \(p.name)…").font(.footnote).lineLimit(1)
                }
                .padding(16).frame(width: 260).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12))
            }
        }
    }

    private func close(then: (() -> Void)? = nil) {
        guard !closing else { return }
        closing = true
        Task {
            await session.close()
            onClose?()
            then?()
        }
    }
}

enum VETool: Equatable { case speed, volume, opacity, duration, edit, filter, ratio, canvas, vz(VZTool) }

/// The bottom tool sheet with ✕ / ✓ (TL-2). Cancel restores the pre-sheet state as one undo step.
struct VEToolSheet: View {
    let session: VEEditorSession
    let tool: VETool
    /// The most height its controls may take before they scroll (what the screen has room for).
    var most: CGFloat = 232
    var onDismiss: () -> Void

    @State private var speed: Double = 1
    @State private var keepPitch = true
    @State private var volume: Double = 100
    @State private var opacity: Double = 100
    @State private var duration: Double = 3
    @State private var started = false

    var body: some View {
        // Videoza: **the controls above, the ✕ / title / ✓ row below them.** The row used to be on top, which put
        // the sliders at the very bottom of the screen — in the strip where iOS takes a sideways drag for
        // "switch apps" and an upward one for "go home", so the lowest sliders couldn't be moved. Only taps are
        // down there now (`VEEditorView` also asks iOS to make its bottom-edge gestures ask twice).
        VStack(spacing: 10) {
            // A panel is as tall as what it holds, up to a limit; past that it scrolls. (Remove's and Makeup's
            // would otherwise take the room the picture needs — and Remove is worked on the picture.)
            // (Its bar shows when there is more than fits, and it doesn't bounce when there isn't.)
            ScrollView(.vertical, showsIndicators: true) { content }
                .scrollBounceBehavior(.basedOnSize)
                .frame(maxHeight: most)
                .fixedSize(horizontal: false, vertical: true)
            HStack {
                VZRoundButton(symbol: "xmark", size: 34, label: "Cancel") { session.comparing = false; session.cancelTool(); onDismiss() }
                Spacer()
                Text(title).font(.subheadline.bold())
                if case .vz(let t) = tool, t.changesLook {
                    // Held down: the clip as it was shot, so a retouch can be judged against what it started from.
                    Image(systemName: "square.split.2x1").font(.subheadline)
                        .padding(.horizontal, 10).padding(.vertical, 5)
                        .background(session.comparing ? VZTheme.accent : VZTheme.raised, in: Capsule())
                        .contentShape(Capsule())
                        // (A touch that lasts as long as the finger is down — a long-press gesture lets go the
                        // moment it is recognised.)
                        .gesture(DragGesture(minimumDistance: 0)
                            .onChanged { _ in if !session.comparing { session.comparing = true } }
                            .onEnded { _ in session.comparing = false })
                        .accessibilityLabel("Compare with the original")
                        .accessibilityHint("Hold to see the clip without its effects")
                }
                Spacer()
                Button { session.comparing = false; session.confirmTool(); onDismiss() } label: {
                    Image(systemName: "checkmark").font(.system(size: 14, weight: .bold)).foregroundStyle(.black)
                        .frame(width: 34, height: 34).background(Color.white, in: Circle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Done")
            }
            .padding(.horizontal, 16)
        }
        .padding(.top, 12).padding(.bottom, 8)
        // (Exactly as tall as what it holds — never "at least": see `VEEditorView.toolArea`.)
        .fixedSize(horizontal: false, vertical: true)
        .onAppear {
            guard !started else { return }
            started = true
            if let c = session.selectedClip {
                speed = c.speed.rate; keepPitch = c.speed.keepPitch
                volume = c.volume * 100; opacity = c.opacity * 100
                duration = VETimeUtil.seconds(c.sourceRange.duration)
            }
            session.beginTool(title)
        }
    }

    /// Slider 0.1x–100x (SPD-1 range) with 1x in the middle; snaps to 1x within ±4 %.
    /// Videoza: the two halves have their own scales — the left half runs 0.1x…1x, the right 1x…100x — so
    /// normal speed sits at the centre, as the label says. (One logarithmic run put it a third of the way
    /// along and gave slow motion only that third.)
    private var speedBinding: Binding<Double> {
        Binding<Double>(
            get: { speed <= 1 ? 1 + log10(max(0.1, speed)) : 1 + log10(min(100, speed)) / 2 },
            set: { (v: Double) in
                var s: Double = v <= 1 ? pow(10.0, v - 1) : pow(10.0, (v - 1) * 2)
                if abs(s - 1) < 0.04 { s = 1 }
                speed = (s * 100).rounded() / 100
                session.setSpeed(speed, keepPitch: keepPitch, commit: false)
            })
    }

    private var title: String {
        switch tool {
        case .speed: return "Speed"
        case .volume: return "Volume"
        case .opacity: return "Opacity"
        case .duration: return "Duration"
        case .edit: return "Edit"
        case .filter: return "Filters"
        case .ratio: return "Ratio"
        case .canvas: return "Canvas"
        case .vz(let t): return t.title
        }
    }

    @ViewBuilder private var content: some View {
        switch tool {
        case .speed:
            VStack(spacing: 4) {
                HStack {
                    Text(String(format: "%.2fx", speed)).font(.caption.monospacedDigit()).frame(width: 56)
                    // 0.1x–100x (SPD-1 range), 1x in the middle (see `speedBinding`).
                    Slider(value: speedBinding, in: 0.0...2.0)
                    Toggle("Keep pitch", isOn: $keepPitch).labelsHidden()
                        .onChange(of: keepPitch) { _, v in session.setSpeed(speed, keepPitch: v, commit: false) }
                }
                Text("Pitch is kept when the switch is on").font(.caption2).foregroundStyle(.secondary)
            }
            .padding(.horizontal, 16)
        case .volume:
            HStack {
                Text("\(Int(volume))").font(.caption.monospacedDigit()).frame(width: 44)
                Slider(value: $volume, in: 0...1000, step: 1).onChange(of: volume) { _, v in session.setVolume(v / 100, commit: false) }
                Button { session.toggleMuteSelected(); } label: {
                    Image(systemName: session.selectedClip?.audioMuted == true ? "speaker.slash.fill" : "speaker.wave.2.fill")
                }
            }
            .padding(.horizontal, 16)
        case .opacity:
            HStack {
                Text("\(Int(opacity))").font(.caption.monospacedDigit()).frame(width: 44)
                Slider(value: $opacity, in: 0...100, step: 1).onChange(of: opacity) { _, v in session.setOpacity(v / 100, commit: false) }
            }
            .padding(.horizontal, 16)
        case .duration:
            HStack {
                Text(String(format: "%.1f s", duration)).font(.caption.monospacedDigit()).frame(width: 56)
                Slider(value: $duration, in: 0.5...30, step: 0.1).onChange(of: duration) { _, v in session.setStillDuration(v, commit: false) }
            }
            .padding(.horizontal, 16)
        case .edit:
            VEEditToolRow(session: session)
        case .filter:
            VEFilterToolRow(session: session)
        case .ratio:
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(VERatio.allCases, id: \.self) { r in
                        let on = session.project.settings.canvas.ratio == r
                        Button(r.rawValue) { session.document.updateTransaction { p in p.settings.canvas.ratio = r; p.refreshCanvas() }; session.rebuildPreview() }
                            .font(.caption.bold())
                            .padding(.horizontal, 12).padding(.vertical, 8)
                            .background(on ? Color.accentColor : Color(white: 0.2), in: Capsule())
                            .foregroundStyle(.white)
                    }
                }
                .padding(.horizontal, 16)
            }
        case .canvas:
            VECanvasToolRow(session: session)
        case .vz(let t):
            VZToolPanel(session: session, tool: t)
        }
    }
}

/// Edit: Crop, Rotate, Mirror, Fit, Fill, Reset (TL-8, TL-9).
struct VEEditToolRow: View {
    let session: VEEditorSession
    @State private var showCrop = false

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 4) {
                item("Crop", "crop") { showCrop = true }
                item("Rotate", "rotate.right") { session.rotateSelected90() }
                item("Mirror", "arrow.left.and.right.righttriangle.left.righttriangle.right") { session.mirrorSelected() }
                item("Fit", "arrow.down.right.and.arrow.up.left.square") { session.fitSelected(fill: false) }
                item("Fill", "arrow.up.left.and.arrow.down.right.square") { session.fitSelected(fill: true) }
                item("Reset", "arrow.counterclockwise") { session.resetTransformSelected() }
            }
            .padding(.horizontal, 8)
        }
        .fullScreenCover(isPresented: $showCrop) {
            if let clip = session.selectedClip, let src = session.project.source(clip.mediaId) {
                VECropScreen(session: session, clip: clip, source: src)
            }
        }
    }

    private func item(_ title: String, _ symbol: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            VStack(spacing: 4) { Image(systemName: symbol).font(.system(size: 18)); Text(title).font(.caption2) }.frame(width: 64, height: 50)
        }
        .foregroundStyle(.white)
    }
}

/// Filters: the clip's poster wearing each look in `VEFilterCatalog`, an intensity slider and
/// "Apply to all clips". Every change updates the open tool transaction (✓ = one undo step).
struct VEFilterToolRow: View {
    let session: VEEditorSession
    @State private var intensity: Double = 100
    @State private var base: UIImage?
    @State private var previews: [String: UIImage] = [:]

    private var current: VEFilter? { session.selectedClip?.filter }

    var body: some View {
        VStack(spacing: 6) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    chip(name: "None", image: base, on: current?.isActive != true) { session.setFilter(nil, commit: false) }
                    ForEach(VEFilterCatalog.all) { d in
                        chip(name: d.name, image: previews[d.id], on: current?.isActive == true && current?.id == d.id) {
                            session.setFilter(VEFilter(id: d.id, intensity: intensity / 100), commit: false)
                        }
                    }
                }
                .padding(.horizontal, 16)
            }
            HStack(spacing: 10) {
                Text("\(Int(intensity))").font(.caption.monospacedDigit()).frame(width: 36)
                Slider(value: $intensity, in: 0...100, step: 1)
                    .disabled(current == nil)
                    .onChange(of: intensity) { _, v in
                        guard let c = current else { return }
                        session.setFilter(VEFilter(id: c.id, intensity: v / 100), commit: false)
                    }
                Button("Apply to all") { session.applyFilterToAllClips() }.font(.caption)
            }
            .padding(.horizontal, 16)
        }
        .foregroundStyle(.white)
        .onAppear { if let c = current { intensity = c.intensity * 100 } }
        .task { await loadPreviews() }
    }

    private func chip(name: String, image: UIImage?, on: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            VStack(spacing: 3) {
                ZStack {
                    RoundedRectangle(cornerRadius: 8).fill(Color(white: 0.2))
                    if let image { Image(uiImage: image).resizable().scaledToFill() }
                }
                .frame(width: 56, height: 56)
                .clipShape(RoundedRectangle(cornerRadius: 8))
                .overlay(RoundedRectangle(cornerRadius: 8).stroke(on ? Color.accentColor : Color.clear, lineWidth: 2.5))
                Text(name).font(.caption2).lineLimit(1)
            }
            .frame(width: 64)
        }
    }

    /// The poster (or a frame / downsampled still when thumbnails haven't landed yet) rendered
    /// through every preset once, off the main actor.
    private func loadPreviews() async {
        guard let clip = session.selectedClip, let src = session.project.source(clip.mediaId) else { return }
        let package = session.document.packageURL
        let store = session.store
        let url = store.resolve(src.path, package: package)
        let poster = VEDriveLayout.thumbs(package).appendingPathComponent(src.id, isDirectory: true).appendingPathComponent("poster.jpg")
        let kind = src.kind
        let time = clip.sourceRange.start
        let rendered = await Task.detached(priority: .userInitiated) { () async -> VEFilterPreviews in
            var img = UIImage(contentsOfFile: poster.path)
            if img == nil {
                img = kind == .video ? await VEMediaService.shared.frame(of: url, at: time, maxPixel: 160) : VEMediaService.downsampledImage(url, maxPixel: 160)
            }
            guard let loaded = img else { return VEFilterPreviews() }
            let small = VEMediaService.resized(loaded, maxPixel: 112)
            guard let cg = small.cgImage else { return VEFilterPreviews() }
            let ci = CIImage(cgImage: cg)
            let ctx = CIContext(options: [.cacheIntermediates: false])
            var out = VEFilterPreviews()
            out.base = small
            for d in VEFilterCatalog.all {
                let f = d.apply(ci).cropped(to: ci.extent)
                if let r = ctx.createCGImage(f, from: ci.extent) { out.filtered[d.id] = UIImage(cgImage: r) }
            }
            return out
        }.value
        base = rendered.base
        previews = rendered.filtered
    }
}

/// The rendered filter chips for one clip (a struct rather than a tuple so it crosses the
/// detached-task boundary as one Sendable value).
struct VEFilterPreviews: Sendable {
    var base: UIImage?
    var filtered: [String: UIImage] = [:]
}

/// Canvas background per clip (CAN-4, colour tab + blur in Phase 1) with "Apply to all".
struct VECanvasToolRow: View {
    let session: VEEditorSession
    private let swatches = ["#000000", "#FFFFFF", "#1C1C1E", "#8E8E93", "#FF3B30", "#FF9500", "#FFCC00", "#34C759", "#00C7BE", "#30B0C7",
                            "#007AFF", "#5856D6", "#AF52DE", "#FF2D55", "#A2845E", "#2C2C54", "#0B3D2E", "#4A1C40", "#F5E6CC", "#D9E8F5"]

    var body: some View {
        VStack(spacing: 8) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(1...4, id: \.self) { level in
                        let on = session.selectedClip?.background.kind == "blur" && session.selectedClip?.background.blurLevel == level
                        Button { set { $0.kind = "blur"; $0.blurLevel = level } } label: {
                            Text("Blur \(level)").font(.caption2.bold()).frame(width: 52, height: 30)
                                .background(on ? Color.accentColor : Color(white: 0.25), in: RoundedRectangle(cornerRadius: 6))
                        }
                    }
                    ForEach(swatches, id: \.self) { hex in
                        let on = session.selectedClip?.background.kind == "color" && session.selectedClip?.background.color.uppercased() == hex
                        Button { set { $0.kind = "color"; $0.color = hex } } label: {
                            Circle().fill(Color(VEColor.uiColor(hex))).frame(width: 30, height: 30)
                                .overlay(Circle().stroke(on ? Color.white : Color.gray.opacity(0.5), lineWidth: on ? 3 : 1))
                        }
                    }
                }
                .padding(.horizontal, 16)
            }
            Button("Apply to all clips") {
                guard let bg = session.selectedClip?.background else { return }
                session.document.updateTransaction { p in for i in p.tracks.main.indices { p.tracks.main[i].background = bg } }
                session.rebuildPreview()
            }
            .font(.caption)
        }
        .foregroundStyle(.white)
    }

    private func set(_ mutate: (inout VEBackground) -> Void) {
        guard let id = session.selectedClipID else { return }
        session.document.updateTransaction { p in if let i = p.mainIndex(of: id) { mutate(&p.tracks.main[i].background) } }
        session.rebuildPreview()
    }
}

/// STO-6: blocking sheet while the drive is gone; dismisses itself on reconnect.
struct VEDriveLostSheet: View {
    var lastSaved: Date?
    /// Videoza: leave the project as it was last saved (the sheet used to have no way out at all — with the
    /// drive gone for good, the only exit was to force-quit the app).
    var onLeave: () -> Void = {}
    @State private var confirmLeave = false
    var body: some View {
        VStack(spacing: 16) {
            Image(systemName: "externaldrive.badge.xmark").font(.system(size: 48)).foregroundStyle(.secondary)
            Text("Drive disconnected").font(.title2.bold())
            Text("Reconnect the drive to keep editing. Your edits are kept in memory and will be saved as soon as it comes back.")
                .multilineTextAlignment(.center).foregroundStyle(.secondary)
            if let lastSaved {
                Text("Last saved \(lastSaved.formatted(date: .omitted, time: .standard))").font(.footnote).foregroundStyle(.secondary)
            } else {
                Text("Not saved yet").font(.footnote).foregroundStyle(.secondary)
            }
            ProgressView()
            Button("Close Without Saving…", role: .destructive) { confirmLeave = true }
                .buttonStyle(.bordered)
                .padding(.top, 4)
        }
        .padding(32)
        .presentationDetents([.medium])
        .confirmationDialog("Close without saving?", isPresented: $confirmLeave, titleVisibility: .visible) {
            Button("Close Without Saving", role: .destructive) { onLeave() }
            Button("Keep Waiting", role: .cancel) {}
        } message: {
            Text(lastSaved == nil
                 ? "Nothing of this project has been saved yet. Closing now loses it."
                 : "The project stays as it was last saved. Anything done since then is lost.")
        }
    }
}

/// PRJ-7 cover: the frame under the playhead (rendered through the full composition).
struct VECoverSheet: View {
    let session: VEEditorSession
    @Environment(\.dismiss) private var dismiss
    @State private var image: UIImage?

    var body: some View {
        NavigationStack {
            VStack(spacing: 16) {
                if let image {
                    Image(uiImage: image).resizable().scaledToFit().frame(maxHeight: 300).clipShape(RoundedRectangle(cornerRadius: 8))
                } else {
                    RoundedRectangle(cornerRadius: 8).fill(Color(white: 0.15)).frame(height: 200).overlay(Text("No cover yet").foregroundStyle(.secondary))
                }
                Text("The cover is the project's thumbnail, and goes into the exported file as its artwork — what Photo Browser shows for the video. It doesn't add a frame to the video itself.")
                    .font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
                Button("Use the frame at \(VETimeUtil.format(session.playback.currentTime, fps: session.project.settings.frameRate))") {
                    session.setCoverToPlayhead()
                    dismiss()
                }
                .buttonStyle(.borderedProminent)
                .disabled(session.project.duration <= 0)
            }
            .padding()
            .navigationTitle("Cover")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Done") { dismiss() } } }
            .task { image = UIImage(contentsOfFile: VEDriveLayout.cover(session.document.packageURL).path) }
        }
        .presentationDetents([.medium, .large])
    }
}

/// PRJ-5 project settings.
struct VEProjectSettingsSheet: View {
    let session: VEEditorSession
    @Environment(\.dismiss) private var dismiss
    @State private var frameRate = 30
    @State private var resolution: VEResolution = .p1080
    @State private var photo: Double = 3
    @State private var freeze: Double = 3
    @State private var layer: Double = 3
    @State private var proxy: VEProxyMode = .auto
    @State private var hdrMode: VEHDRMode = .auto
    @State private var snapping = true
    @State private var haptics = true
    @State private var diagnostics = false

    var body: some View {
        NavigationStack {
            Form {
                Section("Project") {
                    Picker("Resolution", selection: $resolution) { ForEach(VEResolution.allCases, id: \.self) { Text($0.label).tag($0) } }
                    Picker("Frame rate", selection: $frameRate) { ForEach([24, 25, 30, 50, 60], id: \.self) { Text("\($0) fps").tag($0) } }
                    LabeledContent("Canvas", value: "\(session.project.settings.canvas.width) × \(session.project.settings.canvas.height)")
                    LabeledContent("Aspect ratio", value: session.project.settings.canvas.ratio.rawValue)
                }
                Section {
                    Picker("HDR", selection: $hdrMode) {
                        Text("Auto").tag(VEHDRMode.auto); Text("On").tag(VEHDRMode.on); Text("Off").tag(VEHDRMode.off)
                    }
                    LabeledContent("Renders in", value: session.project.settings.hdr ? "HDR (BT.2020 / HLG)" : "SDR (BT.709)")
                    LabeledContent("HDR clips", value: session.project.hasHDRMedia ? "Yes" : "None")
                } header: { Text("Colour") } footer: {
                    Text("Auto switches the project to HDR as soon as an HLG or PQ clip is on the timeline. HDR projects preview in HDR on capable screens and export as 10-bit HEVC; SDR clips and photos are placed at standard white.")
                }
                Section("Defaults") {
                    Stepper("Photo duration: \(photo, specifier: "%.1f") s", value: $photo, in: 0.5...30, step: 0.5)
                    Stepper("Freeze duration: \(freeze, specifier: "%.1f") s", value: $freeze, in: 0.5...30, step: 0.5)
                    Stepper("Layer duration: \(layer, specifier: "%.1f") s", value: $layer, in: 0.5...30, step: 0.5)
                }
                Section {
                    Picker("Proxy playback", selection: $proxy) {
                        Text("Auto").tag(VEProxyMode.auto); Text("Always").tag(VEProxyMode.always); Text("Never").tag(VEProxyMode.never)
                    }
                    Toggle("Snapping", isOn: $snapping)
                    Toggle("Haptics", isOn: $haptics)
                    Toggle("Diagnostics log on the drive", isOn: $diagnostics)
                } header: { Text("Editor") } footer: {
                    Text("Proxies are 720p preview copies kept in the project's caches so 4K and HDR footage scrubs smoothly from the drive. Export always uses the originals.")
                }
                Section {
                    Button("Clear this project's caches", role: .destructive) {
                        let pkg = session.document.packageURL, store = session.store
                        Task.detached { VEProjectCatalog.clearCaches(pkg, store: store) }
                        session.document.updateMedia { m in for i in m.indices { m[i].derived.proxy = nil; m[i].derived.thumbs = nil; m[i].derived.waveform = nil } }
                        session.thumbs.flush()
                        session.scheduleDerivedAssets()
                    }
                } footer: { Text("Thumbnails, waveforms and proxies rebuild on their own.") }
            }
            .navigationTitle("Project Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") {
                        session.setProjectSettings(frameRate: frameRate, resolution: resolution, photoDuration: VETimeUtil.fromSeconds(photo),
                                                   freeze: VETimeUtil.fromSeconds(freeze), layer: VETimeUtil.fromSeconds(layer), proxy: proxy,
                                                   hdr: hdrMode)
                        session.settings.snapping = snapping; session.settings.haptics = haptics; session.settings.diagnostics = diagnostics
                        session.settings.defaultPhotoDuration = VETimeUtil.fromSeconds(photo)
                        VELog.diagnosticsRoot = diagnostics ? session.store.editorRoot : nil
                        session.store.saveSettings(session.settings)
                        dismiss()
                    }
                }
            }
            .onAppear {
                let s = session.project.settings
                frameRate = s.frameRate; resolution = s.resolution
                photo = VETimeUtil.seconds(s.defaultPhotoDuration); freeze = VETimeUtil.seconds(s.defaultFreezeDuration); layer = VETimeUtil.seconds(s.defaultLayerDuration)
                proxy = s.proxyPlayback
                hdrMode = s.hdrMode
                snapping = session.settings.snapping; haptics = session.settings.haptics; diagnostics = session.settings.diagnostics
            }
        }
    }
}
