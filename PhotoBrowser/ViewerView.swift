import SwiftUI
import AVFoundation

/// Full-screen viewer. Shows one item at a time as a plain SwiftUI view (no
/// UIPageViewController — that left the first page never appearing). Navigation
/// is via left/right swipes handled inside each page (reliable over the zoom
/// view). Decoding one image at a time keeps big folders fast.
/// - swipe left/right = next/previous, swipe down = exit, swipe up = info
/// - photos: pinch & double-tap zoom; videos: zoom + scrubber
struct ViewerView: View {
    @State private var items: [Entry]      // mutable so Delete/Move can drop the current item and advance
    let slideshow: Bool
    @State private var index: Int
    @State private var isZoomed = false
    @State private var chromeHidden: Bool        // single-tap hides all overlays (set in `init`: a slideshow starts hidden)
    /// Moved on from the item the viewer opened on. Only that first page gets a video poster (the grid
    /// tile, so the open lands on a picture); after a swipe a video starts on black and its own first
    /// frame, as it always did — the small tile stretched full-screen and cross-faded into a different
    /// frame made every swipe look smeared.
    @State private var hasPaged = false
    @State private var showInfo = false
    @State private var headerDate: Date?
    @State private var coverSource = CoverFrameSource()
    @State private var coverEntry: Entry?
    @State private var croppedCover: UIImage?
    // Provenance of the pending cover crop, for the HDR re-render (see HDRCover).
    @State private var croppedCoverRegion: CGRect?
    @State private var croppedCoverEntry: Entry?
    @State private var croppedCoverTime: Double?
    @State private var showCoverFolderPicker = false
    @State private var thumbnailEntry: Entry?           // "Set as Thumbnail" cropper target
    @State private var gifCoverEntry: Entry?            // "Create GIF Cover…" editor target (a video)
    @State private var gifCoverStart = 0.0              // …opening on the moment the video was at
    @State private var clipEntry: Entry?                // "Clip Video…" editor target (a video)
    @State private var clipStart = 0.0                  // …opening on the moment the video was at
    @State private var showEditor = false
    @State private var showStudio = false
    @State private var showResize = false
    @State private var showChangeSize = false
    @State private var showAIEdit = false
    @State private var showMovePicker = false
    @State private var showCopyPicker = false
    @State private var confirmDelete = false
    @State private var actionNote: String?
    @Environment(Library.self) private var library
    @Environment(\.dismiss) private var dismiss

    init(items: [Entry], startIndex: Int, slideshow: Bool = false) {
        _items = State(initialValue: items)
        self.slideshow = slideshow
        _index = State(initialValue: startIndex)
        _chromeHidden = State(initialValue: slideshow)
    }

    private var current: Entry? { items.indices.contains(index) ? items[index] : nil }
    /// All overlays hide while zoomed in or after a single tap (and, for videos,
    /// when the player controls are tapped away).
    private var showChrome: Bool { !isZoomed && !chromeHidden }
    private var showHeader: Bool { current?.kind == .image && showChrome }

    var body: some View {
        ZStack(alignment: .top) {
            Color.black.ignoresSafeArea()

            if let item = current {
                PageView(item: item,
                         coverSource: coverSource,
                         usePoster: !hasPaged,
                         infoShown: showInfo || gifCoverEntry != nil || clipEntry != nil,   // (those editors play their own preview)
                         onDismiss: { dismiss() },
                         onInfo: { showInfo = true },
                         onZoomChanged: { isZoomed = $0 },
                         onControlsHidden: { chromeHidden = $0 },
                         onToggleChrome: { chromeHidden.toggle() },
                         onPrev: { go(-1) },
                         onNext: { go(1) })
                    .id(item.url)      // keyed on the entry, so removing the current item refreshes the page
            }

            topChrome
            bottomBar
            if let actionNote { toast(actionNote) }
        }
        .statusBarHidden(true)
        .onChange(of: index) { isZoomed = false; hasPaged = true; if !slideshow { chromeHidden = false } }
        .sheet(isPresented: $showInfo) {
            if let current { InfoPanel(entry: current) }
        }
        // "Open Stories" (etc.) requested a folder jump from the info panel — close the viewer
        // (which also dismisses the info sheet) so the folder view underneath can push.
        .onChange(of: library.pendingFolderNavigation) { _, target in
            if target != nil { dismiss() }
        }
        // (AI results present themselves on top of this cover via `ModalPresenter`, so the viewer no
        // longer has to tear itself down for them.)
        .fullScreenCover(isPresented: $showEditor) {
            if let current { MediaEditorView(entry: current) }
        }
        .fullScreenCover(isPresented: $showStudio) {
            if let current { PhotoEditorView(entry: current) }
        }
        .sheet(isPresented: $showMovePicker) {
            FolderPicker(root: coverPickerRoot, confirmTitle: "Move Here") { dest in moveCurrent(to: dest) }
        }
        .sheet(isPresented: $showCopyPicker) {
            FolderPicker(root: coverPickerRoot, confirmTitle: "Copy Here") { dest in copyCurrent(to: dest) }
        }
        .confirmationDialog("Move to Recently Deleted?", isPresented: $confirmDelete, titleVisibility: .visible) {
            Button("Delete", role: .destructive) { deleteCurrent() }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text(current?.name ?? "")
        }
        .fullScreenCover(isPresented: $showResize) {
            if let current { ResizeEditorView(entry: current) }
        }
        .sheet(isPresented: $showChangeSize) {
            if let current { ChangeSizeView(entry: current) }
        }
        .sheet(isPresented: $showAIEdit) {
            if let current { AIEditView(entry: current) }
        }
        .fullScreenCover(item: $coverEntry, onDismiss: {
            if croppedCover != nil { showCoverFolderPicker = true }
        }) { entry in
            AlbumCoverCropper(entry: entry,
                              providedImage: entry.kind == .video ? coverSource.current() : nil) { cropped, region in
                croppedCover = cropped
                croppedCoverRegion = region
                croppedCoverEntry = entry
                croppedCoverTime = coverSource.lastCaptureTime
            }
        }
        .sheet(isPresented: $showCoverFolderPicker) {
            FolderPicker(root: coverPickerRoot, confirmTitle: "Use Here") { folder in
                if let sdr = croppedCover {
                    // HDR sources get re-rendered from the original media as a 10-bit HEIC
                    // (photo via gain-map expansion; video via the frame at the captured time);
                    // SDR sources keep the existing JPEG path.
                    let entry = croppedCoverEntry, region = croppedCoverRegion, time = croppedCoverTime
                    Task {
                        if let entry, let data = await HDRCover.render(entry: entry, region: region, videoTime: time) {
                            library.setCover(hdrHEIC: data, for: folder)
                        } else {
                            library.setCover(sdr, for: folder)
                        }
                    }
                }
                croppedCover = nil; croppedCoverRegion = nil; croppedCoverEntry = nil; croppedCoverTime = nil
            }
        }
        // "Set as Thumbnail" — same cropper as the album cover, but the crop is saved onto the item
        // itself (no folder picker).
        .fullScreenCover(item: $thumbnailEntry) { entry in
            AlbumCoverCropper(entry: entry, title: "Crop Thumbnail",
                              providedImage: entry.kind == .video ? coverSource.current() : nil) { cropped, _ in
                library.setItemThumbnail(cropped, for: entry.url)
            }
        }
        .sheet(item: $gifCoverEntry) { entry in
            GIFCoverEditor(video: entry.url, startAt: gifCoverStart)
        }
        .fullScreenCover(item: $clipEntry) { entry in
            VideoClipEditor(url: entry.url, startAt: clipStart)
        }
        // Show the real capture date (EXIF / video creation) — for exported video
        // frames this is the video's date, not the file's creation/modified time.
        .task(id: current?.url) {
            headerDate = nil
            if let current { headerDate = await MetadataLoader.captureDate(for: current) }
        }
        // Preload the neighbouring photos so a swipe shows an already-decoded page
        // (like Photos) instead of starting a cold decode from the drive.
        .task(id: index) {
            for delta in [1, -1] {
                let i = index + delta
                guard items.indices.contains(i), items[i].kind == .image else { continue }
                ViewerPageCache.shared.preload(url: items[i].url, maxPixel: ZoomableImageView.fitPixels)
            }
        }
        // Slideshow: hold each item, then advance (wrapping around).
        .task(id: slideshow ? index : -1) {
            guard slideshow, !items.isEmpty else { return }
            let dwell = await slideshowDwell(for: current)
            try? await Task.sleep(nanoseconds: UInt64(dwell * 1_000_000_000))
            if !Task.isCancelled { Haptics.soft(); index = (index + 1) % items.count }   // muted tick on advance
        }
    }

    private func slideshowDwell(for entry: Entry?) async -> Double {
        guard let entry, entry.kind == .video else { return 4 }
        let d = (try? await AVURLAsset(url: entry.url).load(.duration))?.seconds ?? 6
        return min(max(d.isFinite ? d : 6, 4), 30)
    }

    private var coverPickerRoot: URL {
        library.rootURL ?? current?.url.deletingLastPathComponent()
            ?? items.first?.url.deletingLastPathComponent()
            ?? URL(fileURLWithPath: NSHomeDirectory())
    }

    private func useAsAlbumCover() { coverEntry = current }

    private func go(_ delta: Int) {
        let next = index + delta
        guard next >= 0, next < items.count else { return }
        index = next
    }

    // MARK: - Item actions (Duplicate / Copy / Move / Delete)

    /// Duplicates in place; the copy gets the original's labels, caption, tags and the rest of its
    /// path-keyed metadata.
    private func duplicateCurrent() {
        guard let current else { return }
        let pairs = FileActions.duplicate([current])
        for pair in pairs { _ = library.duplicateMetadata(from: pair.source, to: pair.copy) }
        library.contentDidChange(under: current.url.deletingLastPathComponent())
        note(pairs.isEmpty ? "Couldn’t duplicate" : "Duplicated")
    }

    private func copyCurrent(to dest: URL) {
        guard let current else { return }
        let src = current.url
        Task {
            let outcome = await FileActions.copyItems([src], to: dest, skipCollisions: false) { _ in }
            library.itemsMoved(outcome.relocated)
            library.copyTags(outcome.copied)
            if !outcome.copied.isEmpty { library.setLastTransferDestination(dest) }
            library.contentDidChange(under: dest)   // a copy into the visible folder should appear
            note(outcome.copied.isEmpty ? "Couldn’t copy" : "Copied")
        }
    }

    private func moveCurrent(to dest: URL) {
        guard let current else { return }
        let src = current.url
        Task {
            let outcome = await FileActions.moveItems([src], to: dest, renameOnCollision: true) { _ in }
            guard !outcome.moved.isEmpty else { note("Couldn’t move"); return }
            library.itemsMoved(outcome.moved + outcome.relocated)   // labels/captions follow the file (and any duplicate set aside)
            library.setLastTransferDestination(dest)
            library.contentDidChange(under: src.deletingLastPathComponent())
            library.contentDidChange(under: dest)
            note("Moved")
            removeCurrentAndAdvance()
        }
    }

    /// Same Delete as the grid: to the drive's Recently Deleted (restorable for 30 days), with the
    /// iOS Photos original of an imported file left alone. It used to delete the file for good and
    /// the Photos original with it.
    private func deleteCurrent() {
        guard let current else { return }
        Haptics.warning()
        library.trashItems([current])
        removeCurrentAndAdvance()
    }

    /// Drops the current item from the strip after it left the folder (delete/move) and shows the
    /// next one; closes the viewer when nothing remains. The page is keyed on the entry URL, so it
    /// refreshes even though `index` may be unchanged.
    private func removeCurrentAndAdvance() {
        guard items.indices.contains(index) else { dismiss(); return }
        items.remove(at: index)
        isZoomed = false
        if items.isEmpty { dismiss(); return }
        if index >= items.count { index = items.count - 1 }
    }

    /// A brief auto-dismissing status line at the bottom (Duplicate/Copy/Move feedback).
    private func note(_ text: String) {
        actionNote = text
        Task { try? await Task.sleep(nanoseconds: 1_600_000_000); if actionNote == text { actionNote = nil } }
    }

    private func toast(_ text: String) -> some View {
        VStack {
            Spacer()
            Text(text)
                .font(.subheadline.weight(.medium)).foregroundStyle(.white)
                .padding(.horizontal, 16).padding(.vertical, 10)
                .glassOverMedia(Capsule(), fallback: AnyShapeStyle(Color.black.opacity(0.6)))
                .padding(.bottom, 130)              // clear of the bottom bar (and a video's scrubber)
        }
        .frame(maxWidth: .infinity)
        .allowsHitTesting(false)
        .transition(.opacity)
    }

    /// Share, Favorite, Info and Delete as buttons — the viewer's main actions used to be reachable
    /// only by gestures (swipe up for Info) or from inside the info panel. Hidden with the rest of
    /// the chrome; on a video it sits above the player's scrubber.
    @ViewBuilder private var bottomBar: some View {
        if showChrome, let current {
            let favorite = library.isFavorite(current.url)
            VStack {
                Spacer()
                GlassGroup {
                HStack {
                    ShareLink(item: current.url) {
                        barIcon("square.and.arrow.up")
                    }
                    .accessibilityLabel("Share")
                    Spacer()
                    Button {
                        Haptics.light()
                        library.toggleFavorite(current.url)
                    } label: {
                        barIcon(favorite ? "heart.fill" : "heart", tint: favorite ? .red : .white)
                    }
                    .accessibilityLabel(favorite ? "Remove from Favorites" : "Add to Favorites")
                    Spacer()
                    Button { showInfo = true } label: { barIcon("info.circle") }
                        .accessibilityLabel("Info")
                    Spacer()
                    Button { confirmDelete = true } label: { barIcon("trash") }
                        .accessibilityLabel("Delete")
                }
                }
                .padding(.horizontal, 28)
                .padding(.bottom, current.kind == .video ? 72 : 14)
            }
            .transition(.opacity)
        }
    }

    private func barIcon(_ name: String, tint: Color = .white) -> some View {
        Image(systemName: name)
            .font(.title3).foregroundStyle(tint)
            .frame(width: 46, height: 46)
            .glassOverMedia(Circle(), interactive: true)
            .contentShape(Circle())
    }

    // Close button + centered title/date; both hidden while zoomed in.
    private var topChrome: some View {
        ZStack(alignment: .top) {
            if showHeader { header }
            if showChrome {
                HStack(spacing: 12) {
                    Button { dismiss() } label: {
                        Image(systemName: "xmark")
                            .font(.headline).foregroundStyle(.white)
                            .padding(10).glassOverMedia(Circle(), interactive: true)
                    }
                    .accessibilityLabel("Close")
                    Spacer()
                    Menu {
                        if !library.pureTransferMode {   // pixel editors — not offered in Pure File Transfer
                            if current?.kind == .image {
                                Button { showStudio = true } label: {
                                    Label("Edit Photo", systemImage: "slider.horizontal.3")
                                }
                            }
                            Button { showEditor = true } label: {
                                Label("Crop & Rotate", systemImage: "crop.rotate")
                            }
                            if current?.kind == .image {
                                Button { showResize = true } label: {
                                    Label("Resize / Extend", systemImage: "aspectratio")
                                }
                                Button { showChangeSize = true } label: {
                                    Label("Change Size…", systemImage: "arrow.up.left.and.arrow.down.right")
                                }
                                Button { showAIEdit = true } label: {
                                    Label("Edit with AI", systemImage: "wand.and.stars")
                                }
                            }
                            // A new AI video made from this photo or video, in Videoza (it is only read).
                            if let current, current.kind == .image || (current.kind == .video && !isWebVideo(current.url)) {
                                Button {
                                    let url = current.url
                                    DispatchQueue.main.async { library.createAIVideo([url]) }
                                } label: {
                                    Label("Create AI Video…", systemImage: "sparkles.rectangle.stack")
                                }
                            }
                        }
                        Button { useAsAlbumCover() } label: {
                            Label("Use as Album Cover", systemImage: "rectangle.center.inset.filled.badge.plus")
                        }
                        if let current, current.kind == .video, !isWebVideo(current.url), !library.pureTransferMode {
                            // A stretch of this video as a new one — cropped, sized, with stickers.
                            Button {
                                clipStart = coverSource.liveTime?() ?? 0
                                DispatchQueue.main.async { clipEntry = current }       // (after the menu has closed)
                            } label: {
                                Label("Clip Video…", systemImage: "film.stack")
                            }
                            // The whole editor, in its own app; this video is read there, never changed.
                            Button {
                                let url = current.url
                                DispatchQueue.main.async { library.sendToVideoza([url]) }
                            } label: {
                                Label("Send to Videoza", systemImage: "wand.and.stars.inverse")
                            }
                        }
                        if let current, current.kind == .video, !isWebVideo(current.url) {
                            // A few seconds from where the video is now, as a folder's moving cover.
                            Button {
                                gifCoverStart = coverSource.liveTime?() ?? 0
                                DispatchQueue.main.async { gifCoverEntry = current }   // (after the menu has closed)
                            } label: {
                                Label("Create GIF Cover…", systemImage: "square.stack.3d.forward.dottedline")
                            }
                        }
                        Button { thumbnailEntry = current } label: {
                            Label("Set as Thumbnail", systemImage: "photo.badge.checkmark")
                        }
                        if let current, library.hasItemThumbnail(for: current.url) {
                            Button { library.removeItemThumbnail(for: current.url) } label: {
                                Label("Reset Thumbnail", systemImage: "arrow.uturn.backward")
                            }
                        }
                        Divider()
                        Button { duplicateCurrent() } label: {
                            Label("Duplicate", systemImage: "plus.square.on.square")
                        }
                        Button { showCopyPicker = true } label: {
                            Label("Copy to Folder…", systemImage: "doc.on.doc")
                        }
                        Button { showMovePicker = true } label: {
                            Label("Move to Folder…", systemImage: "folder")
                        }
                        Button(role: .destructive) { confirmDelete = true } label: {
                            Label("Delete", systemImage: "trash")
                        }
                    } label: {
                        Image(systemName: "ellipsis.circle")
                            .font(.headline).foregroundStyle(.white)
                            .padding(10).glassOverMedia(Circle(), interactive: true)
                    }
                }
                .padding(.horizontal, 14)
                .padding(.top, 6)
            }
        }
    }

    private var header: some View {
        VStack(spacing: 1) {
            Text(current?.name ?? "")
                .font(.subheadline.weight(.semibold)).lineLimit(1)
            if let date = headerDate ?? current?.modified {
                Text(date, format: .dateTime.month(.abbreviated).day().year().hour().minute())
                    .font(.caption2).opacity(0.85)
            }
        }
        .foregroundStyle(.white)
        .frame(maxWidth: .infinity)
        .padding(.horizontal, 56)
        .padding(.top, 8)
        .shadow(color: .black.opacity(0.7), radius: 4)
    }
}

private struct PageView: View {
    @Environment(Library.self) private var library
    let item: Entry
    let coverSource: CoverFrameSource
    var usePoster = true                    // a video's grid tile as its first picture (see `hasPaged`)
    var infoShown: Bool = false
    let onDismiss: () -> Void
    let onInfo: () -> Void
    let onZoomChanged: (Bool) -> Void
    let onControlsHidden: (Bool) -> Void
    let onToggleChrome: () -> Void
    let onPrev: () -> Void
    let onNext: () -> Void

    /// The item's Age — whole years from the birthday set on a folder above it to its capture date
    /// (the info panel's "Age") — for the badge beside the resolution. Nil without a birthday there,
    /// without a capture date, or from before the birthday.
    @State private var age: Int?

    var body: some View {
        Group {
            if item.kind == .video, isWebVideo(item.url) {
                // AVPlayer can't open WebM; WebKit can (see WebMPlayer.swift).
                ZStack(alignment: .topTrailing) {
                    WebMPage(url: item.url, onDismiss: onDismiss, onInfo: onInfo, onPrev: onPrev, onNext: onNext)
                        .ignoresSafeArea()
                    ViewerBadges(age: age, quality: nil).allowsHitTesting(false)
                }
            } else if item.kind == .video {
                VideoPage(url: item.url, poster: usePoster ? Thumbnailer.shared.cached(for: item) : nil,
                          coverSource: coverSource, infoShown: infoShown, age: age,
                          onDismiss: onDismiss, onInfo: onInfo,
                          onZoomChanged: onZoomChanged, onControlsHidden: onControlsHidden,
                          onPrev: onPrev, onNext: onNext,
                          onCaptured: { library.contentDidChange(under: item.url.deletingLastPathComponent()) })
            } else {
                ZoomableImageView(url: item.url, placeholder: Thumbnailer.shared.cached(for: item),
                                  coverSource: coverSource, age: age, onDismiss: onDismiss, onInfo: onInfo,
                                  onZoomChanged: onZoomChanged, onToggleChrome: onToggleChrome,
                                  onPrev: onPrev, onNext: onNext)
            }
        }
        // Only a file under a folder with a birthday is read for its date (cached per file, and
        // time-boxed, by `MetadataLoader.captureDate`); `labelsVersion` so a birthday set or
        // changed while the viewer is open shows at once.
        .task(id: AgeKey(url: item.url, labels: library.labelsVersion)) {
            guard library.birthdayForFile(item.url) != nil else { age = nil; return }
            guard let date = await MetadataLoader.captureDate(for: item) else { age = nil; return }
            age = library.age(forFile: item.url, captureDate: date)
        }
    }

    private struct AgeKey: Hashable {
        let url: URL
        let labels: Int
    }
}
