import SwiftUI
import UniformTypeIdentifiers
import PhotosUI

/// Carries the viewer's data so it's presented via `.fullScreenCover(item:)`,
/// which captures the items/index reliably (isPresented can capture stale state).
struct ViewerPresentation: Identifiable {
    let id = UUID()
    let items: [Entry]
    let startIndex: Int
    var slideshow: Bool = false
}

/// What the single folder picker is being used for (one `.fileImporter` total —
/// multiple `.fileImporter` modifiers on one view conflict in SwiftUI).
enum ImportPurpose { case open, transfer, relink, backupMetadata, photosBackup }

/// Records when Home tiles last finished loading, for the launch haze. A plain reference type held
/// in `@State` (its identity never changes) so per-tile updates don't re-render the grid.
final class HomeSettleTracker {
    var lastReady = Date()
    var sawAny = false
}

/// The grid's visible cell frames (see `FolderView.frameStore`): updated on every scroll tick, read
/// only by the drag-select hit-testing, so it lives outside SwiftUI's state tracking.
final class CellFrameStore {
    var frames: [URL: CGRect] = [:]
}

/// Carries the selected photos into the batch Crop screen.
struct CropRequest: Identifiable {
    let id = UUID()
    let photos: [Entry]
}

/// Carries the selected videos into the combine-order sheet (an array isn't `Identifiable`).
struct CombineRequest: Identifiable {
    let id = UUID()
    let videos: [Entry]
}

/// Carries the selected videos into the blocking bulk frame-export screen.
struct FrameExportRequest: Identifiable {
    let id = UUID()
    let videos: [Entry]
}

/// Browses one directory: subfolders + files, with sort, search, a full-screen
/// viewer for photos/videos, and a Select mode for save/delete.
struct FolderView: View {
    @Environment(Library.self) private var library
    @Environment(\.scenePhase) private var scenePhase
    let url: URL
    let isRoot: Bool

    @State private var entries: [Entry] = []
    @State private var entriesVersion = 0                   // bumps with every `entries` assignment (memo keys)
    /// Per-render memo of the expensive derived lists. SwiftUI re-evaluates `body` on every selection
    /// tap, and recomputing the whole filter/sort pipeline — plus the chip bar's option lists — each
    /// time was the lag when selecting in a big folder. These are plain objects, so refilling them inside
    /// `body` doesn't itself trigger another render; each is keyed on everything its result depends on.
    @State private var filteredMemo = Memo<[Entry]>()
    @State private var bubblesMemo = Memo<[Entry]>()
    @State private var tagsMemo = Memo<[Library.TagCount]>()
    @State private var tagNamesMemo = Memo<[String]>()
    @State private var locationsMemo = Memo<[LocationOption]>()
    @State private var yearsMemo = Memo<[Int]>()
    @State private var categoriesMemo = Memo<[CategoryOption]>()
    @State private var query = ""
    @State private var submittedQuery = ""   // the query actually searched — only set on Return/Search

    @State private var selecting = false
    @State private var selection = Set<URL>()

    @State private var viewerPresentation: ViewerPresentation?
    // Launch haze: a glassy blur over the Home grid on first open that lifts once the tiles have
    // loaded, so the staggered thumbnail pop-in isn't visible. Tiles record their load time on a
    // plain reference `homeSettle` (NOT @State — a per-tile @State bump would re-render the heavy
    // grid dozens of times mid-launch); a single poller lifts the haze a beat after they stop
    // settling (or a hard cap).
    @State private var showHomeHaze = true
    @State private var homeSettle = HomeSettleTracker()

    @State private var previewItem: PreviewItem?
    @State private var htmlItem: PreviewItem?       // a tapped .html file → custom viewer (links + checkboxes)
    @State private var pendingArchive: Entry?      // a tapped .zip → offer Extract / Quick Look
    @State private var confirmDelete = false
    @State private var showExporter = false
    @State private var exportURLs: [URL] = []
    @State private var resultMessage: String?          // a confirmation → shown as a toast
    @State private var showFolderPicker = false
    @State private var folderPurpose: ImportPurpose = .open
    @State private var loaded = false
    @State private var yearFilter: Int?
    /// Location filter: a place label ("Hauppauge, NY"), or "" for files with no location.
    @State private var locationFilter: String?
    /// Each file's place label (from its GPS, reverse-geocoded; "" = no location). Loaded only once
    /// the Location menu is opened or a location filter is active — see the "places" task.
    @State private var placeLabels: [URL: String] = [:]
    @State private var placesRequested = false
    @State private var loadingPlaces = false
    @State private var placeProgress: String?
    @State private var typeFilter: TypeFilter = .all
    @State private var formatFilter: FormatFilter = .all
    @State private var showEditedOnly = false
    @State private var showHiddenFolders = false
    @State private var showFavoritesOnly = false
    @State private var favoriteEntries: [Entry] = []
    /// Tags filter: files carrying this tag anywhere under the folder (recursive, like Favorites).
    @State private var tagFilters: Set<String> = []                // selected tags (a file must carry all of them)
    @State private var noTagsFilter = false                        // photos/videos under here with no tag yet
    @State private var tagMatchAny = false                         // Tags filter: any of the chosen tags (OR), not all of them
    @State private var tagTargets: [Entry]? = nil                  // "Add Tag…" prompt targets from a long-press (else the selection)
    @State private var folderTagQuestion: FolderTagQuestion?        // a tag on folders: the items inside too?
    @State private var notHerQuestion: NotHerQuestion?              // photos out of a person's folder: "not her"
    @State private var localSyncPlan: LocalSync.Plan?
    @State private var desyncRequest: DesyncRequest?               // a local-folder sync waiting for its yes (`LocalSync.swift`)
    @State private var showLocalFolders = false
    @State private var pendingUpscale: PendingUpscale? = nil       // an upscale waiting on the frame-rate choice
    @State private var showFrameRateChoice = false
    @State private var deepMemo = Memo<[Entry]>()                  // Home: the whole drive's media, for drive-wide filters
    @State private var deepGalleryFolders: [Entry] = []            // Home: every gallery folder on the drive (Categories)
    @State private var deepYearsRequested = false                  // Home: the Year menu was opened → load drive-wide dates
    @State private var deepResults: [Entry] = []                   // Home: the drive-wide filter's result (computed off-main)
    @State private var deepResultsVersion = 0
    @State private var deepFiltering = false                       // the drive-wide pass is running
    @State private var deepStatus: String? = nil                   // what a drive-wide loader is reading right now
    @State private var deepYears: [Int] = []                       // Home: years across the drive (computed off-main)
    @State private var visibleLimit = FolderView.pageSize          // tiles rendered so far (the grid pages large results)
    @State private var tagEntries: [Entry] = []
    @State private var captureDates: [URL: Date] = [:]
    /// Years present under each subfolder — fills in while a year filter is active
    /// so folders with nothing from that year can be hidden.
    @State private var folderYears: [URL: Set<Int>] = [:]
    /// Image URLs that have a same-basename sibling video (Live Photo pairs), for
    /// the LIVE badge. Computed once per listing — no per-cell filesystem checks.
    @State private var liveImageURLs: Set<URL> = []
    @State private var fileCaptions: [URL: String] = [:]
    @State private var showCaptionEditor = false
    @State private var captionDraft = ""
    @State private var showNewFolder = false
    @State private var showBulkTag = false          // "Add Tag…" prompt for the selection
    @State private var bulkTagDraft = ""
    @State private var newFolderName = ""
    @State private var showNewReviewsFolder = false   // "Create Reviews Folder" prompt
    @State private var newReviewsFolderName = ""
    @State private var showTextMessages = false        // in-app Messages viewer for this folder
    @State private var showMoveToNewFolder = false   // multi-select "Move N Items to New Folder…"
    @State private var moveNewFolderName = ""
    @State private var renameTarget: Entry?
    @State private var renameDraft = ""
    @State private var showMovePicker = false
    @State private var moveConflict: MoveConflict?
    struct MoveConflict: Identifiable { let id = UUID(); let dest: URL; let items: [Entry]; var isCopy = false }
    @State private var showCopyPicker = false
    @State private var searchResults: [Entry] = []
    @State private var searching = false
    @State private var exportTarget: Entry?
    @State private var trimTarget: Entry?
    @State private var gifCoverTarget: Entry?           // long-press ▸ Create GIF Cover… (a video)
    @State private var clipTarget: Entry?               // long-press ▸ Clip Video… (a video)
    @State private var combineRequest: CombineRequest?
    @State private var cropRequest: CropRequest?
    @State private var frameExportRequest: FrameExportRequest?
    @State private var showAIOnly = false
    @State private var aiEntries: [Entry] = []
    @State private var labelKind: LabelKind = .all
    @State private var tsLabelFilter: Set<String> = []
    @State private var tsNoLabel = false
    @State private var tsLabelEntries: [Entry] = []
    @State private var galleryCategories: [URL: [String]] = [:]   // subfolder → its gallery.json categories
    @State private var categoryFilter: Set<String> = []            // selected categories (folder must have all)
    @State private var showDuplicates = false
    @State private var showPNGMatches = false
    @State private var videoEditorLaunch: VEEditorLaunch?     // New video project / Edit in video editor / Add to project…
    @State private var showVideoProjects = false
    @State private var showCleanup = false
    @State private var showRandomCleanup = false
    @State private var bubbleItems: [Entry] = []       // live order while dragging highlight bubbles
    @State private var draggingBubble: Entry?
    @State private var showInstagram = false
    @State private var igForceFull = false
    @State private var showAllStories = false
    @State private var showBulkInstagram = false
    @State private var showFacebook = false
    @State private var showOF = false
    @State private var showLinkDownload = false
    @State private var showSimpCity = false
    @State private var showSimpCityThreads = false        // the list of threads shared with the Mac
    @State private var showTikTok = false
    @State private var showVSCO = false
    @State private var showYouTube = false
    @State private var showWebBrowser = false
    @State private var confirmFixDates = false
    @State private var fixingDates = false
    @State private var indexingText = false
    @State private var textIndexProgress = 0.0
    @State private var indexingPlaces = false
    @State private var placeIndexProgress = 0.0
    @State private var confirmPhoneCheck = false
    @State private var checkingPhone = false
    @State private var phoneProgress = 0.0
    @State private var showPeople = false
    @State private var showPlaces = false
    @State private var showMemories = false
    @State private var showTrash = false
    @State private var showSettings = false
    @State private var fixProgress: Double = 0
    @State private var videoRes: VideoRes = .all
    @State private var imageRes: ImageRes = .all
    @State private var hdrOnly = false
    @State private var fileSpecs: [URL: MediaSpec] = [:]
    /// The Media Type chip — the Photos app's Selfies / Live Photos / Portraits / … (`MediaTypes.swift`) — and
    /// what's been read of the files for it (nothing is read until a type is chosen).
    @State private var mediaType: MediaType? = nil
    @State private var fileMediaTypes: [URL: Set<MediaType>] = [:]
    /// SimpCity downloads' reaction scores (from the folders' `.simpcity.json`), loaded while sorting by
    /// them; `reactionsVersion` bumps with each load (the scores can change without the count changing).
    @State private var reactionScores: [URL: Int] = [:]
    @State private var reactionsVersion = 0
    @State private var hasSimpCityRecord = false          // this folder holds one: "Most reactions" is offered
    @State private var infoEntry: Entry?
    @State private var folderInfoItem: PreviewItem?
    @State private var birthdayFolderItem: PreviewItem?
    @State private var profilePhotoItem: PreviewItem?    // cover URL of an IG folder, viewed full-screen
    @State private var ageFilter: Int?
    @State private var agedList: [(entry: Entry, age: Int)] = []
    @State private var loadingAges = false
    /// Set when the Age menu is first opened, so ages compute lazily on demand.
    @State private var agesRequested = false
    @State private var showPhotosPicker = false
    @State private var showPhotosLibrary = false
    @State private var photosLibraryMoves = false
    @State private var showMegaImport = false
    @State private var showGoogleDrive = false
    @State private var showTaylorBrowser = false
    @State private var showAccessKardashian = false
    @State private var showTaylorCrossRef = false
    @State private var showEject = false
    @State private var importing = false
    @State private var editEntry: Entry?
    @State private var studioEntry: Entry?
    @State private var resizeEntry: Entry?
    @State private var aiEditEntry: Entry?
    @State private var showAICreate = false        // "Create with AI" (text2img, no source photo)
    @State private var showAstriaBrowser = false   // "Astria.ai Browser" (every past generation, save anywhere)
    @State private var showCreateTune = false      // "Create AI Tune" (train from folder photos)
    @State private var audioEntry: Entry?          // a tapped audio file → full-screen player
    @State private var reloading = false           // single-flight guard for reload()
    @State private var reloadPending = false
    @State private var missedReload = false        // a content change arrived while another folder was on top
    @State private var thoroughNextReload = false  // the next reload() merges every directory read (Force Refresh)
    @State private var unreadableReason: String?   // set when iOS can't read this folder at all (see emptyOverlay)
    @State private var showRotatePreview = false   // bulk photo-rotate preview sheet
    @State private var rotateTargets: [Entry] = []
    @State private var audioExtractSources: [URL] = []   // videos queued for "Extract Audio"
    @State private var audioExtractName = ""
    @State private var showAudioExtractPrompt = false
    @State private var editProcessing = false
    @State private var editProgress: Double = 0
    @State private var editLabel = "Working…"
    @State private var makingLive = false
    @State private var metadataTargets: [URL] = []
    @State private var showMetadataEditor = false
    @State private var transferItem: PreviewItem?
    @State private var photosBackupItem: PreviewItem?
    /// The visible cells' frames, for drag-select hit-testing. A plain reference, NOT @State: the
    /// preference that feeds it fires on every scroll tick, and keeping it in @State re-ran this
    /// whole body — every filter, memo key and the grid — on each tick, which is what made scrolling
    /// (and everything timed against it) feel sluggish.
    @State private var frameStore = CellFrameStore()
    @State private var dragSelectAdding = true
    @State private var lastDragPoint: CGPoint?
    // Drag-select state, snapshotted at the start of a drag so it's stable while
    // the grid scrolls: the row-major order, a url→index map, the anchor cell, and
    // the selection before the drag (so moving back shrinks the painted range).
    @State private var dragOrder: [URL] = []
    @State private var dragIndexMap: [URL: Int] = [:]
    @State private var dragAnchorIndex: Int?
    @State private var dragBaseSelection: Set<URL> = []
    @State private var scrollLocked = false        // page scroll off during a select-drag
    @State private var gridSize: CGSize = .zero
    @State private var autoScrollDir = 0
    @State private var autoScrollTask: Task<Void, Never>?

    private var columns: [GridItem] {
        [GridItem(.adaptive(minimum: CGFloat(library.thumbSize)), spacing: 4)]
    }

    private var advancedActive: Bool { videoRes != .all || imageRes != .all || hdrOnly }

    /// At Home, a Type / Format / Resolution / Year / Location / Edited / Categories filter looks through
    /// every subfolder: the grid draws on the whole drive (the full index) instead of the top level's
    /// own listing, so a filter at Home finds things wherever they sit. (Tags, Age, Favorites and
    /// search already cover the subtree.)
    private var deepFilterActive: Bool {
        isRoot && !labelMode && !tsLabelMode && tagFilters.isEmpty && !noTagsFilter && ageFilter == nil
            && submittedQuery.trimmingCharacters(in: .whitespaces).isEmpty
            && (typeFilter != .all || formatFilter != .all || advancedActive || yearFilter != nil
                || locationFilter != nil || showEditedOnly || !categoryFilter.isEmpty || mediaType != nil)
    }

    /// Every file on the drive (the full index), unsorted — what Home's drive-wide loaders and its
    /// Year / Location menus draw on. The filter itself (`deepFilter`) sorts its own result off-main.
    private var deepMedia: [Entry] {
        deepMemo.value(for: "\(library.indexRevision)|\(library.changeToken)") {
            library.index.filter { !$0.isFolder }
        }
    }

    /// Everything the drive-wide filter depends on, as one string: the `.task` keyed on it re-runs
    /// the pass whenever a filter, the sort, the index or a loader's data changes.
    private var deepKey: String {
        [
            "\(library.indexRevision)", library.sort.rawValue, "\(typeFilter)", "\(formatFilter)",
            yearFilter.map(String.init) ?? "", locationFilter ?? "-", categoryFilter.sorted().joined(separator: ","),
            "\(videoRes)\(imageRes)\(hdrOnly)", "\(showEditedOnly)\(showHiddenFolders)",
            "\(library.labelsVersion)", "\(library.changeToken)",
            "\(captureDates.count)/\(placeLabels.count)/\(fileSpecs.count)/\(galleryCategories.count)/\(deepGalleryFolders.count)",
            "\(mediaType?.rawValue ?? "")/\(fileMediaTypes.count)",
        ].joined(separator: "|")
    }

    /// The drive-wide filter's inputs, snapshotted on the main actor so the pass itself can run
    /// detached: sifting and sorting 100k entries takes a moment, and doing it inside `filtered`
    /// (on the main actor, on every re-render) froze the grid.
    private struct DeepInputs {
        let index: [Entry]; let galleryFolders: [Entry]
        let sort: SortKey; let typeFilter: TypeFilter; let formatExts: Set<String>
        let yearFilter: Int?; let locationFilter: String?; let categoryFilter: Set<String>
        let videoRes: VideoRes; let imageRes: ImageRes; let hdrOnly: Bool; let editedOnly: Bool
        let showHidden: Bool; let hiddenFolders: Set<String>; let hiddenFiles: Set<String>; let editedPaths: Set<String>
        let captureDates: [URL: Date]; let placeLabels: [URL: String]; let fileSpecs: [URL: MediaSpec]
        let galleryCategories: [URL: [String]]
        let mediaType: MediaType?; let fileMediaTypes: [URL: Set<MediaType>]
    }

    /// Home's drive-wide filter, off the main actor: the same rules as `filteredRaw` / `applyHidden` /
    /// `passesAdvanced`, over the whole index, then sorted (capture dates refine the date sorts).
    nonisolated private static func deepFilter(_ inp: DeepInputs) -> [Entry] {
        func hidden(_ list: [Entry]) -> [Entry] {
            let list = list.filter { !GalleryCategories.isSidecar($0.url) }
            guard !inp.showHidden else { return list }
            let anyFolders = !inp.hiddenFolders.isEmpty, anyFiles = !inp.hiddenFiles.isEmpty
            return list.filter { e in
                if e.kind != .folder && e.size == 0 && e.unreadable != true && e.modified != .distantPast { return false }
                if anyFolders {
                    let path = e.url.path
                    if inp.hiddenFolders.contains(where: { path == $0 || path.hasPrefix($0 + "/") }) { return false }
                }
                if anyFiles && e.kind != .folder && inp.hiddenFiles.contains(e.url.path) { return false }
                return true
            }
        }
        if !inp.categoryFilter.isEmpty {
            return hidden(inp.galleryFolders.filter { inp.categoryFilter.isSubset(of: Set(inp.galleryCategories[$0.url] ?? [])) })
        }
        func screenshot(_ e: Entry) -> Bool {
            e.kind == .image && (e.url.pathExtension.lowercased() == "png" || e.name.localizedCaseInsensitiveContains("screenshot"))
        }
        var list = inp.index.filter { $0.kind != .folder }
        switch inp.typeFilter {
        case .all:        break
        case .photo:      list = list.filter { $0.kind == .image && !screenshot($0) }
        case .video:      list = list.filter { $0.kind == .video }
        case .screenshot: list = list.filter { screenshot($0) }
        }
        if !inp.formatExts.isEmpty { list = list.filter { inp.formatExts.contains($0.url.pathExtension.lowercased()) } }
        // Capture dates for the Year filter and the date sorts: every one the store already holds (the
        // index build fills it for the whole drive), plus whatever this view has read itself.
        var dates: [URL: Date] = [:]
        if inp.yearFilter != nil || Library.isDateSort(inp.sort) {
            dates = MetadataLoader.cachedCaptureDates(for: list).known
            dates.merge(inp.captureDates) { _, read in read }
        }
        if let year = inp.yearFilter {
            let cal = Calendar.current
            list = list.filter { cal.component(.year, from: dates[$0.url] ?? $0.modified) == year }
        }
        if let place = inp.locationFilter { list = list.filter { inp.placeLabels[$0.url] == place } }
        if inp.editedOnly { list = list.filter { inp.editedPaths.contains($0.url.path) } }
        if inp.videoRes != .all || inp.imageRes != .all || inp.hdrOnly {
            let resActive = inp.videoRes != .all || inp.imageRes != .all
            list = list.filter { e in
                guard let spec = inp.fileSpecs[e.url] else { return false }
                if inp.hdrOnly, !spec.isHDR { return false }
                guard resActive else { return true }
                switch e.kind {
                case .video: return inp.videoRes != .all ? spec.videoRes == inp.videoRes : inp.imageRes == .all
                case .image: return inp.imageRes != .all ? spec.imageRes == inp.imageRes : inp.videoRes == .all
                default:     return false
                }
            }
        }
        if let type = inp.mediaType {
            list = list.filter { Self.isMediaType(type, $0, inp.fileMediaTypes) }
        }
        list = hidden(list)
        return Library.isDateSort(inp.sort) ? Library.sortedByCaptureDate(list, dates: dates, sort: inp.sort)
                                            : Library.sortEntries(list, by: inp.sort)
    }

    /// The grid draws large results a page at a time: `displayed` is the first `visibleLimit` of
    /// `filtered`, and reaching the end of it draws the next page. A `ForEach` over tens of
    /// thousands of tiles is what made a drive-wide result lag on every re-render.
    static let pageSize = 400
    /// A failure, as an alert titled with what failed (a Photos permission problem offers Settings).
    private func fail(_ title: String, _ message: String) {
        let lower = message.lowercased()
        library.postNotice(title, message, opensSettings: lower.contains("access") && lower.contains("settings"))
    }

    /// Whether this folder is the one on screen (the root with nothing pushed, or the last pushed).
    private var isTopMost: Bool { isRoot ? library.path.isEmpty : library.path.last == url }

    private var displayed: [Entry] { filtered.count > visibleLimit ? Array(filtered.prefix(visibleLimit)) : filtered }

    /// The filters and sort alone (no counts): a change here is a new result, so the grid starts
    /// again from its first page.
    private var filterSignature: String {
        "\(url.path)|\(library.sort.rawValue)|\(submittedQuery)|\(typeFilter)|\(formatFilter)|\(yearFilter ?? -1)|\(locationFilter ?? "-")|"
            + "\(categoryFilter.sorted())|\(tagFilters.sorted())|\(noTagsFilter)|\(tagMatchAny)|\(showFavoritesOnly)\(showAIOnly)\(showEditedOnly)|"
            + "\(videoRes)\(imageRes)\(hdrOnly)\(mediaType?.rawValue ?? "")|\(ageFilter ?? -1)|\(tsLabelFilter.sorted())|\(tsNoLabel)|\(labelKind)"
            + "|\(library.videosAtTop(in: url))"
    }

    /// An upscale waiting on the frame-rate prompt (1080p / 4K ask for 30, 60 or the source rate).
    private struct PendingUpscale { let urls: [URL]; let target: CGFloat; let label: String; let enhance: Bool }
    private var labelMode: Bool { showFavoritesOnly || showAIOnly }
    /// A "Reviews" folder: a container that holds only highlight folders. Its whole
    /// presentation is replaced by a centered grid of large highlight bubbles.
    private var isReviews: Bool { library.isReviewsFolder(url) }
    /// The bespoke labeling/filtering only appears inside the "Taylor Swift"
    /// folder (or any folder nested under it).
    private var inTaylorSwift: Bool { url.pathComponents.contains("Taylor Swift") }
    /// The nearest ancestor folder named "Taylor Swift" strictly above this folder
    /// (nil when we're at it or outside it) — the target for "Move to Taylor Swift".
    private var taylorSwiftRoot: URL? {
        guard let root = library.rootURL?.standardizedFileURL else { return nil }
        var cur = url.standardizedFileURL
        while cur.pathComponents.count > root.pathComponents.count {
            cur = cur.deletingLastPathComponent()
            if cur.lastPathComponent == "Taylor Swift" { return cur }
        }
        return nil
    }
    /// Bespoke category labeling also applies inside an accessKardashian member
    /// folder (or any subfolder), with that member's seven Kardashian categories.
    private var inKardashian: Bool { library.inKardashianContext(url) }
    /// Whether this folder offers custom label chips (Taylor Swift or Kardashian).
    private var hasCustomLabels: Bool { inTaylorSwift || inKardashian }
    /// The label set offered here (Kardashian categories take precedence when both
    /// somehow apply, since the Kardashian folders are the more specific context).
    private var currentLabelSet: [String] { inKardashian ? Library.kardashianLabels : Library.taylorSwiftLabels }
    private var customLabelMenuTitle: String { inKardashian ? "Category" : "Taylor Swift Label" }

    private var tsLabelMode: Bool { !tsLabelFilter.isEmpty || tsNoLabel }

    /// Whether `folder`'s gallery.json carries every selected category.
    private func matchesCategories(_ folder: Entry) -> Bool {
        guard let cats = galleryCategories[folder.url] else { return false }
        return categoryFilter.isSubset(of: Set(cats))
    }

    /// The Categories menu: every category of this folder's galleries, with how many of the
    /// galleries still shown (given the current selection) carry it. Selected ones always stay
    /// listed so they can be unticked.
    private struct CategoryOption: Identifiable {
        let name: String
        let count: Int
        var id: String { name }
    }

    private var categoryOptions: [CategoryOption] {
        categoriesMemo.value(for: "\(galleryCategories.count)|\(categoryFilter.sorted())|\(showHiddenFolders)|\(library.labelsVersion)") {
            var counts: [String: Int] = [:]
            for (folder, cats) in galleryCategories where categoryFilter.isSubset(of: Set(cats)) {
                if library.isUnderHiddenFolder(folder.path) && !showHiddenFolders { continue }
                for c in cats { counts[c, default: 0] += 1 }
            }
            for c in categoryFilter where counts[c] == nil { counts[c] = 0 }
            return counts.map { CategoryOption(name: $0.key, count: $0.value) }
                .sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        }
    }
    private var availableAges: [Int] { Array(Set(agedList.map { $0.age })).sorted() }
    /// Whether anything on screen actually needs per-file ages right now.
    private var agesNeeded: Bool {
        library.sort.isAge || ageFilter != nil || agesRequested
            || Int(submittedQuery.trimmingCharacters(in: .whitespaces)) != nil
    }

    /// Real capture year (EXIF/creation) when known, else the file's modified year.
    private func year(of entry: Entry) -> Int {
        Calendar.current.component(.year, from: captureDates[entry.url] ?? entry.modified)
    }

    /// App caption override wins; otherwise the caption pulled from the file.
    private func effectiveCaption(for entry: Entry) -> String {
        if let override = library.captions[entry.url.path] { return override }
        return fileCaptions[entry.url] ?? ""
    }

    private var filtered: [Entry] {
        filteredMemo.value(for: filterKey + "|r\(reactionsVersion)") {
            let list = applyFormat(filteredRaw)
            let sorted: [Entry]
            if library.sort.isAge { sorted = sortByAge(list) }
            else if library.sort.isLikes { sorted = sortByLikes(list) }
            else if library.sort.isReactions { sorted = sortByReactions(list) }
            else if library.sort.isDuration { sorted = sortByDuration(list) }
            else { sorted = list }
            // This folder's "Videos at the Top": the videos ahead of the photos, each group still in
            // the sort's order; folders (and the highlight bubbles above the grid) stay first.
            return library.videosAtTop(in: url) ? Library.videosAhead(sorted) : sorted
        }
    }

    /// Everything `filtered` depends on, as one string: the listing, every filter and mode, the
    /// derived lists the modes draw on, and the library counters that change labels / hidden items.
    private var filterKey: String {
        [
            "\(entriesVersion)", "\(library.changeToken)", "\(library.labelsVersion)", library.sort.rawValue,
            submittedQuery, "\(typeFilter)", "\(formatFilter)", "\(labelKind)",
            "\(showFavoritesOnly)\(showAIOnly)\(showEditedOnly)\(showHiddenFolders)\(tsNoLabel)",
            tsLabelFilter.sorted().joined(separator: ","), tagFilters.sorted().joined(separator: ",") + (noTagsFilter ? "|none" : "") + (tagMatchAny ? "|any" : ""),
            "\(deepFilterActive)/\(library.indexRevision)/\(deepGalleryFolders.count)/\(deepResultsVersion)",
            categoryFilter.sorted().joined(separator: ","),
            yearFilter.map(String.init) ?? "", locationFilter ?? "-", ageFilter.map(String.init) ?? "",
            "\(videoRes)\(imageRes)\(hdrOnly)", "\(mediaType?.rawValue ?? "")/\(fileMediaTypes.count)",
            "\(favoriteEntries.count)/\(aiEntries.count)/\(tagEntries.count)/\(tsLabelEntries.count)/\(searchResults.count)",
            "\(agedList.count)/\(fileSpecs.count)/\(captureDates.count)/\(placeLabels.count)/\(folderYears.count)/\(galleryCategories.count)",
            "\(library.captions.count)/\(fileCaptions.count)/\(library.tiktokLikes.count)",
            library.videosAtTop(in: url) ? "videosFirst" : "",
        ].joined(separator: "|")
    }

    /// Sorts by TikTok like count, most-liked first (folders first; items without a count last).
    private func sortByLikes(_ list: [Entry]) -> [Entry] {
        list.sorted { a, b in
            if a.isFolder != b.isFolder { return a.isFolder }
            let la = library.tiktokLikeCount(for: a.url), lb = library.tiktokLikeCount(for: b.url)
            if let x = la, let y = lb { return x != y ? x > y : a.name.localizedStandardCompare(b.name) == .orderedAscending }
            if la == nil && lb == nil { return a.name.localizedStandardCompare(b.name) == .orderedAscending }
            return la != nil      // items with a like count come first
        }
    }

    /// Sorts by SimpCity reaction score, most first (folders first; items without a score last, by name).
    private func sortByReactions(_ list: [Entry]) -> [Entry] {
        list.sorted { a, b in
            if a.isFolder != b.isFolder { return a.isFolder }
            let ra = reactionScores[a.url], rb = reactionScores[b.url]
            if let x = ra, let y = rb { return x != y ? x > y : a.name.localizedStandardCompare(b.name) == .orderedAscending }
            if ra == nil && rb == nil { return a.name.localizedStandardCompare(b.name) == .orderedAscending }
            return ra != nil      // items with a score come first
        }
    }

    /// Sorts by video length (folders first; items without a known duration last). Durations
    /// come from the per-file media specs loaded for this folder.
    private func sortByDuration(_ list: [Entry]) -> [Entry] {
        let ascending = (library.sort == .durationAsc)
        return list.sorted { a, b in
            if a.isFolder != b.isFolder { return a.isFolder }
            let da = fileSpecs[a.url]?.duration ?? 0, db = fileSpecs[b.url]?.duration ?? 0
            if da > 0 && db > 0 { return da != db ? (ascending ? da < db : da > db) : a.name.localizedStandardCompare(b.name) == .orderedAscending }
            if da == 0 && db == 0 { return a.name.localizedStandardCompare(b.name) == .orderedAscending }
            return da > 0         // items with a duration come first
        }
    }

    /// Sorts entries by computed age (folders first; items without an age last).
    /// Ages are precomputed once into a dict so the sort comparator stays O(1) —
    /// computing per comparison (n·log n × an ancestor walk) froze the app.
    private func sortByAge(_ list: [Entry]) -> [Entry] {
        var ages: [URL: Int] = [:]
        for item in agedList { ages[item.entry.url] = item.age }
        // Fill in any displayed media not already in agedList — once, not per compare.
        for e in list where !e.isFolder && ages[e.url] == nil {
            if let d = captureDates[e.url], let a = library.age(forFile: e.url, captureDate: d) {
                ages[e.url] = a
            }
        }
        let ascending = (library.sort == .ageAsc)
        return list.sorted { a, b in
            if a.isFolder != b.isFolder { return a.isFolder }
            let aa = ages[a.url], ba = ages[b.url]
            if let x = aa, let y = ba {
                return x != y ? (ascending ? x < y : x > y)
                              : a.name.localizedStandardCompare(b.name) == .orderedAscending
            }
            if aa == nil && ba == nil {
                return a.name.localizedStandardCompare(b.name) == .orderedAscending
            }
            return aa != nil    // items with an age come before those without
        }
    }

    private var filteredRaw: [Entry] {
        // Driven by the SUBMITTED query (Return/Search), not each keystroke — typing doesn't filter
        // or churn the grid until the user commits the search.
        let q = submittedQuery.trimmingCharacters(in: .whitespaces).lowercased()

        // Taylor Swift label mode: items carrying every selected label (AND),
        // gathered recursively under this folder.
        if tsLabelMode {
            let base = applyType(tsLabelEntries)
            return applyHidden(q.isEmpty ? base : base.filter { matches($0, q) })
        }

        // Favorites / To AI mode: labeled items + folder/photo/video sub-filter.
        if labelMode {
            let base = applyType(applyLabelKind(showAIOnly ? aiEntries : favoriteEntries))
            return applyHidden(q.isEmpty ? base : base.filter { matches($0, q) })
        }

        // Tag mode: files carrying every selected tag (any of them, in Any mode) — or, for No Tags,
        // none at all — gathered recursively under this folder.
        if !tagFilters.isEmpty || noTagsFilter {
            let base = applyType(tagEntries)
            return applyHidden(q.isEmpty ? base : base.filter { matches($0, q) })
        }

        // Age mode: recursive aged media (folder + subfolders) of the chosen age.
        if let ageFilter {
            let base = applyType(agedList.filter { $0.age == ageFilter }.map { $0.entry })
            return applyHidden(q.isEmpty ? base : base.filter { matches($0, q) })
        }

        // Searching: recursive results (current folder + all subfolders).
        if !q.isEmpty {
            var results = applyType(searchResults)
            var existing = Set(results.map { $0.url })
            // Always match this folder's own subfolders by name — the index only knows folders that hold
            // indexed media, so this guarantees folders like "Today's Instagram Stories" are findable.
            let folderHits = entries.filter { $0.isFolder && !existing.contains($0.url) && matches($0, q) }
            results += folderHits
            existing.formUnion(folderHits.map { $0.url })
            // Age search: a numeric query also matches media of that age.
            if let target = Int(q) {
                let aged = applyType(agedList.filter { $0.age == target }.map { $0.entry })
                results += aged.filter { !existing.contains($0.url) }
            }
            return applyHidden(applyEdited(results))
        }

        // Home with a filter on: the whole drive, not just the top level — computed off-main by
        // `deepFilter` (see `deepFilterActive`); hidden items and the sort are already applied.
        if deepFilterActive { return deepResults }

        // Bubble folders (Instagram + album highlights) are shown as bubbles, not tiles.
        var list = entries.filter { !($0.isFolder && isBubbleFolder($0.url)) }
        if let yearFilter {
            // Files must match the year; folders are hidden once we know they hold
            // nothing from that year (shown until their years are computed).
            list = list.filter { entry in
                entry.isFolder ? (folderYears[entry.url]?.contains(yearFilter) ?? true)
                               : year(of: entry) == yearFilter
            }
        }
        // Location: files whose place label matches ("" = no location). Folders stay — naming every
        // place under every subfolder would mean geocoding the whole subtree.
        if let locationFilter { list = list.filter { $0.isFolder || placeLabels[$0.url] == locationFilter } }
        // Categories (pornpics galleries): only gallery folders carrying every selected category.
        if !categoryFilter.isEmpty { list = list.filter { $0.isFolder && matchesCategories($0) } }
        list = applyType(list)
        list = applyEdited(list)
        if advancedActive { list = list.filter { passesAdvanced($0) } }
        if let mediaType { list = list.filter { Self.isMediaType(mediaType, $0, fileMediaTypes) } }
        return applyHidden(list)
    }

    /// Removes hidden folders (and, for recursive result sets, anything inside them), individually
    /// hidden files, and empty (0 KB) files — unless "Show Hidden Items" is on. A 0 KB file is
    /// usually a broken/failed download; it's hidden like a manually-hidden file (revealable, so it
    /// can still be found and deleted).
    private func applyHidden(_ list: [Entry]) -> [Entry] {
        // Downloader sidecars never show (a listing cached before they were filtered may hold them).
        let list = list.filter { !GalleryCategories.isSidecar($0.url) }
        guard !showHiddenFolders else { return list }
        let anyHiddenFolders = !library.hiddenFolders.isEmpty
        let anyHiddenFiles = !library.hiddenFiles.isEmpty
        // Opened a hidden folder on purpose (via Show Hidden Items in its parent)? Then its contents
        // must not all vanish for being "inside a hidden folder" — "Show Hidden Items" resets per
        // folder, so that rule made every hidden folder look empty once opened. Only hidden folders
        // *below* this one stay hidden.
        let insideHidden = anyHiddenFolders && library.isUnderHiddenFolder(url.path)
        return list.filter { e in
            // A real 0 KB file (a failed download) — but not an entry whose size was never read: the
            // huge-folder path defers size/date (`modified == .distantPast`, size 0), which hid
            // EVERY file in folders over 8000 items; nor one iOS couldn't stat (`isUnreadable`).
            if !e.isFolder && e.size == 0 && !e.isUnreadable && e.modified != .distantPast { return false }
            if anyHiddenFolders {
                let hidden = insideHidden ? library.isHiddenFolder(e.url) : library.isUnderHiddenFolder(e.url.path)
                if hidden { return false }                                                     // hidden folder / inside one
            }
            if anyHiddenFiles && !e.isFolder && library.isHiddenFile(e.url) { return false }   // hidden file
            return true
        }
    }

    /// Whether a (revealed) entry should be dimmed to read as hidden: a hidden folder, a hidden
    /// file, or a real 0 KB file. Not a file whose size was never read — the huge-folder path
    /// defers size and date (`modified == .distantPast`), and a stat the drive refused leaves 0 —
    /// the same exemption `applyHidden` makes; those used to draw at 45% and look dull and shadowed.
    private func isDimmedHidden(_ entry: Entry) -> Bool {
        if entry.isFolder { return library.isHiddenFolder(entry.url) }
        if library.isHiddenFile(entry.url) { return true }
        return entry.size == 0 && !entry.isUnreadable && entry.modified != .distantPast
    }

    /// Keeps only files produced by the in-app editor (when the "Edited" filter is on).
    private func applyEdited(_ list: [Entry]) -> [Entry] {
        // Keep folders visible so you can still navigate / create folders while the filter is on; only the
        // *media* is narrowed to in-app-edited items. (Hiding folders made "Today's Instagram Stories" and
        // newly-created folders seem to vanish.)
        showEditedOnly ? list.filter { $0.isFolder || library.isEditedInApp($0.url) } : list
    }

    /// File-format filter (JPEG/PNG/HEIF/RAW/GIF/MOV/MP4/AVI), matched on extension. Hides
    /// subfolders while active, like the content-type filter.
    private func applyFormat(_ list: [Entry]) -> [Entry] {
        guard formatFilter != .all else { return list }
        return list.filter { !$0.isFolder && formatFilter.matches($0.url) }
    }

    /// Content-type filter (hides subfolders when a type is chosen).
    private func applyType(_ list: [Entry]) -> [Entry] {
        switch typeFilter {
        case .all:        return list
        case .photo:      return list.filter { $0.kind == .image && !$0.isScreenshot }
        case .video:      return list.filter { $0.kind == .video }
        case .screenshot: return list.filter { $0.isScreenshot }
        }
    }

    /// Folder / photo / video sub-filter used in Favorites / To AI views.
    private func applyLabelKind(_ list: [Entry]) -> [Entry] {
        switch labelKind {
        case .all:     return list
        case .folders: return list.filter { $0.isFolder }
        case .photos:  return list.filter { $0.kind == .image }
        case .videos:  return list.filter { $0.kind == .video }
        }
    }

    /// Resolution / HDR filter (folders & not-yet-scanned media are hidden).
    /// HDR is combined with the resolution filters (AND); a video-resolution and
    /// an image-resolution selection combine as OR across the two media types.
    private func passesAdvanced(_ entry: Entry) -> Bool {
        guard let spec = fileSpecs[entry.url] else { return false }
        if hdrOnly, !spec.isHDR { return false }
        let resActive = videoRes != .all || imageRes != .all
        guard resActive else { return true }
        switch entry.kind {
        case .video: return videoRes != .all ? spec.videoRes == videoRes : imageRes == .all
        case .image: return imageRes != .all ? spec.imageRes == imageRes : videoRes == .all
        default:     return false
        }
    }

    /// The Media Type filter: photos and videos that are one (folders and files not read yet are hidden, as
    /// under the resolution filters). RAW is told by the extension alone, so it needs no reading.
    nonisolated private static func isMediaType(_ type: MediaType, _ entry: Entry,
                                                _ read: [URL: Set<MediaType>]) -> Bool {
        guard entry.kind == .image || entry.kind == .video else { return false }
        if type == .raw { return entry.kind == .image && MediaTypes.isRAW(entry.url) }
        return read[entry.url]?.contains(type) == true
    }

    /// Search matches filename, caption, an indexed place name, or the AI model/prompt
    /// used to generate the item.
    private func matches(_ entry: Entry, _ q: String) -> Bool {
        if entry.name.lowercased().contains(q)
            || effectiveCaption(for: entry).lowercased().contains(q)
            || (MetadataLoader.placeTextCached(for: entry)?.contains(q) ?? false) { return true }
        if let ai = library.aiGeneration(for: entry.url) {
            return ai.model.lowercased().contains(q) || ai.prompt.lowercased().contains(q)
        }
        return false
    }

    private var mediaItems: [Entry] { filtered.filter { $0.isViewable } }

    /// Cheap "does this folder hold any playable media?" for menu enable-state. Using
    /// `mediaItems.isEmpty` here forced the whole `filtered` pipeline (search, place-name
    /// lookups, resolution specs, sort) to recompute several times the instant the toolbar
    /// menu opened — the 2–3s stall before it became scrollable. This short-circuits over
    /// the raw entries with no filtering.
    private var hasViewableMedia: Bool { entries.contains { $0.isViewable } }

    /// Clean-up queue: every viewable item in this folder, stably name-sorted (so the
    /// review order is consistent across sessions regardless of the active sort/filter).
    private var cleanupItems: [Entry] {
        entries.filter { $0.isViewable }
            .sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
    }

    private enum CleanupAction {
        case start, resume, rerun      // no progress / partway / fully reviewed → restart
        var title: String {
            switch self {
            case .start:  return "Start Clean Up"
            case .resume: return "Resume Clean Up"
            case .rerun:  return "Re-run Clean Up"
            }
        }
    }

    /// What the clean-up button should do for this folder, given its current items. Scans
    /// `entries` directly (no sort) — `cleanupItems` sorts every viewable item with a slow
    /// locale-aware compare, and running that just to build the toolbar menu's label was the
    /// ~1s stall when opening the “…” menu in a large folder.
    private var cleanupAction: CleanupAction {
        // Evaluated whenever the toolbar's "…" menu builds, so the common no-history case must
        // stay a bare dictionary lookup — no Set of (possibly thousands of) reviewed paths.
        guard let reviewedList = library.cleanupReviewed[url.path], !reviewedList.isEmpty else { return .start }
        let reviewed = Set(reviewedList)
        return entries.contains { $0.isViewable && !reviewed.contains($0.url.path) } ? .resume : .rerun
    }

    /// Years to offer: this folder's files — or, at Home, every file on the drive (real capture dates
    /// once the drive-wide pass has them, the file date meanwhile).
    private var availableYears: [Int] {
        if isRoot { return deepYears }           // computed off-main (see the `deepyears` task)
        return yearsMemo.value(for: "\(entriesVersion)|\(captureDates.count)") {
            Array(Set(entries.filter { !$0.isFolder }.map { year(of: $0) })).sorted(by: >)
        }
    }

    private struct LocationOption: Identifiable {
        let label: String          // "" = no location
        let count: Int
        var id: String { label }
    }

    /// The Location menu: each place with how many files here are from it, most first; "No
    /// Location" (label "") last.
    private var locationOptions: [LocationOption] {
        locationsMemo.value(for: "\(entriesVersion)|\(placeLabels.count)|\(isRoot ? library.indexRevision : -1)") {
            var counts: [String: Int] = [:]
            let scope = isRoot ? deepMedia : entries        // Home offers the whole drive's places
            for e in scope where !e.isFolder { if let label = placeLabels[e.url] { counts[label, default: 0] += 1 } }
            let named = counts.filter { !$0.key.isEmpty }
                .sorted { $0.value != $1.value ? $0.value > $1.value : $0.key < $1.key }
                .map { LocationOption(label: $0.key, count: $0.value) }
            return named + (counts[""].map { [LocationOption(label: "", count: $0)] } ?? [])
        }
    }

    private var placesNeeded: Bool { locationFilter != nil || placesRequested }

    /// Same ceiling as the capture-date pass: reading every file's GPS in a huge folder would stall
    /// the drive just like reading every EXIF date did.
    /// Home reads the whole drive's places (the place index makes repeat passes cheap), so its ceiling
    /// is far higher.
    private var tooManyForPlaces: Bool {
        isRoot ? deepMedia.count > 200_000 : entries.filter { !$0.isFolder }.count > 8000
    }

    private var grid: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(spacing: 0) {
                    // Home's highlight folders head the page and scroll away with it (they used to sit fixed
                    // above the list, taking that room however far down the folders one was). Inside the
                    // scroll view their grid is lazy too: only the rows on screen are made.
                    if bubblesScrollWithPage { albumHighlightGrid }
                    let shown = displayed
                    let lastShown = shown.last?.id
                    LazyVGrid(columns: columns, spacing: 4) {
                        ForEach(shown) { entry in
                            cell(for: entry)
                                // The last rendered tile coming into view draws the next page. (A footer's own
                                // onAppear fires once, when it's first built, and never again as it's pushed down.)
                                .onAppear {
                                    if entry.id == lastShown, filtered.count > visibleLimit { visibleLimit += Self.pageSize }
                                }
                        }
                    }
                    .padding(4)
                    if filtered.count > shown.count {
                        Button { visibleLimit += Self.pageSize } label: {
                            HStack(spacing: 8) {
                                Image(systemName: "chevron.down.circle")
                                Text("Showing \(shown.count) of \(filtered.count) — scroll or tap for more")
                            }
                            .font(.footnote).foregroundStyle(.secondary)
                        }
                        .buttonStyle(.plain)
                        .padding(.vertical, 14)
                    }
                }
            }
            .scrollDisabled(scrollLocked)        // freeze the page while a select-drag is active
            .scrollDismissesKeyboard(.immediately)   // looking through search results puts the keyboard away
            .allowsHitTesting(!library.waitingForDrive)   // the drive is gone (see the banner): nothing here would work
            .refreshable { Haptics.light(); await forceRefresh() }   // pull down to force a fresh disk re-listing
            .coordinateSpace(name: "grid")
            .background(
                GeometryReader { g in
                    Color.clear
                        .onAppear { gridSize = g.size }
                        .onChange(of: g.size) { _, newValue in gridSize = newValue }
                }
            )
            .onPreferenceChange(CellFramesKey.self) { frameStore.frames = $0 }
            // Pinch out → bigger thumbnails (+30%), pinch in → smaller (−30%).
            .simultaneousGesture(
                MagnificationGesture(minimumScaleDelta: 0.05)
                    .onEnded { scale in
                        if scale > 1.08 { library.setThumbSize(library.thumbSize * 1.3) }
                        else if scale < 0.93 { library.setThumbSize(library.thumbSize * 0.7) }
                    }
            )
            // Smoothly animate the thumbnail-size change.
            .animation(.easeInOut(duration: 0.22), value: library.thumbSize)
            // Photos-style drag-select (Select mode only): a brief press on a cell
            // locks page scrolling, then dragging paints a contiguous selection with
            // edge auto-scroll. The brief hold is what distinguishes a select-drag
            // from a scroll flick — a quick swipe (no hold) still free-scrolls; only a
            // deliberate press-then-drag selects. In browse mode the gesture is limited
            // to subviews so the cells' context menu (long-press) still works.
            // A plain `.gesture` keeps it below the cells' tap gesture (tap toggles).
            .gesture(
                LongPressGesture(minimumDuration: 0.12)
                    .sequenced(before: DragGesture(minimumDistance: 0, coordinateSpace: .named("grid")))
                    .onChanged { value in
                        guard case .second(true, let drag) = value else { return }
                        scrollLocked = true                  // hold completed → freeze scroll, then select
                        if let drag {
                            lastDragPoint = drag.location
                            dragSelect(at: drag.location)
                            updateAutoScroll(for: drag.location)
                        }
                    }
                    .onEnded { _ in endDragSelect() },
                including: selecting ? .all : .subviews
            )
            .onChange(of: autoScrollDir) { runAutoScroll(proxy) }
        }
    }

    private func cell(for entry: Entry) -> some View {
        EntryCell(entry: entry, selecting: selecting, selected: selection.contains(entry.url),
                  favorited: library.isFavorite(entry.url), aiLabeled: library.isAI(entry.url),
                  isLive: liveImageURLs.contains(entry.url),
                  isAIGenerated: library.isAIGenerated(entry.url),
                  coverURL: entry.isFolder ? library.coverURL(for: entry.url) : nil,
                  thumbnailOverrideURL: entry.isFolder ? nil : library.itemThumbnailURL(for: entry.url),
                  likeCount: entry.kind == .video ? library.tiktokLikeCount(for: entry.url) : nil,
                  reactionScore: library.sort.isReactions && !entry.isFolder ? reactionScores[entry.url] : nil,
                  reviewsFolder: entry.isFolder && library.isReviewsFolder(entry.url),
                  keptLocally: entry.isFolder && library.localPair(forDriveFolder: entry.url) != nil,
                  onReady: { homeCellReady() })
            .equatable()            // redraw only tiles whose inputs changed (see `EntryCell`)
            // A revealed hidden item (folder, file, or 0 KB file) reads as hidden (dimmed) so it
            // isn't mistaken for a normal one; invisible entirely unless Show Hidden Items is on.
            .opacity(isDimmedHidden(entry) ? 0.45 : 1)
            .background {
                // Always publish cell frames (only the visible LazyVGrid cells exist)
                // so a drag-select can begin immediately — even before Select mode.
                GeometryReader { geo in
                    Color.clear.preference(key: CellFramesKey.self,
                                           value: [entry.url: geo.frame(in: .named("grid"))])
                }
            }
            .onTapGesture { tap(entry) }
            // No long-press menu while selecting — press-and-hold there starts a drag-select.
            .contextMenu { if !selecting { contextMenu(for: entry) } }
            // Auto-thumbnail: a cover-less folder gets a random photo from inside it the first
            // time its cell appears, so the grid fills in as you browse.
            .task(id: entry.url) {
                if entry.isFolder, library.coverURL(for: entry.url) == nil {
                    await library.ensureRandomCover(for: entry.url)
                }
            }
    }

    /// A glassy blur laid over the Home grid on first launch until its tiles have loaded, so the
    /// staggered thumbnail pop-in is hidden behind frosted glass and then revealed all at once.
    @ViewBuilder private var homeHazeOverlay: some View {
        if isRoot && showHomeHaze {
            Rectangle()
                .fill(.ultraThinMaterial)
                .ignoresSafeArea()
                .allowsHitTesting(false)      // the grid underneath still scrolls/taps
                .transition(.opacity)
        }
    }

    /// A Home tile finished loading its cover/thumbnail — record the time on the plain tracker (no
    /// view re-render) so the poller can lift the haze once tiles stop settling.
    private func homeCellReady() {
        guard isRoot, showHomeHaze else { return }
        homeSettle.lastReady = Date()
        homeSettle.sawAny = true
    }

    /// Polls the settle tracker and lifts the launch haze a beat after the last tile loads — or fast
    /// when there's nothing to load, or at a hard cap so a slow drive can never leave it stuck on.
    private func runHomeHaze() async {
        guard isRoot, showHomeHaze else { return }
        homeSettle.lastReady = Date()
        let start = Date()
        while showHomeHaze {
            try? await Task.sleep(nanoseconds: 120_000_000)
            if Task.isCancelled { return }
            let sinceReady = Date().timeIntervalSince(homeSettle.lastReady)
            let elapsed = Date().timeIntervalSince(start)
            let settled = homeSettle.sawAny && sinceReady > 0.4         // tiles loaded, then quiet
            // Genuinely nothing to load (listing came back empty) — reveal quickly. Requiring
            // `entries.isEmpty` avoids a premature lift while folders are still being listed on a
            // slow drive (they'll report and take the `settled` path instead).
            let empty = !homeSettle.sawAny && entries.isEmpty && elapsed > 0.8
            if settled || empty || elapsed > 6 {
                // A long, gentle cross-dissolve so the folders emerge from the glass rather than the
                // haze cutting away.
                withAnimation(.easeInOut(duration: 1.0)) { showHomeHaze = false }
                return
            }
        }
    }

    /// Paints a contiguous selection range as the finger moves — like Photos: every
    /// item between the anchor (where the drag began) and the cell under the finger,
    /// in row-major order, is selected (or deselected), so full rows fill in even
    /// when the finger only travels down one column.
    private func dragSelect(at point: CGPoint) {
        guard let curIndex = dragIndex(at: point) else { return }
        if dragAnchorIndex == nil {
            // First touch: snapshot the order + the pre-drag selection, and decide
            // whether this drag adds or removes (based on the anchor's current state).
            dragOrder = filtered.map(\.url)
            dragIndexMap = Dictionary(uniqueKeysWithValues: dragOrder.enumerated().map { ($1, $0) })
            dragAnchorIndex = dragIndexMap[filtered[curIndex].url]
            dragBaseSelection = selection
            dragSelectAdding = curIndex < dragOrder.count ? !selection.contains(dragOrder[curIndex]) : true
        }
        guard let anchor = dragAnchorIndex else { return }
        let lo = min(anchor, curIndex), hi = max(anchor, curIndex)
        var newSel = dragBaseSelection
        for i in lo...hi where i >= 0 && i < dragOrder.count {
            if dragSelectAdding { newSel.insert(dragOrder[i]) } else { newSel.remove(dragOrder[i]) }
        }
        if newSel.count != selection.count { Haptics.selection() }   // tick as the painted range grows/shrinks
        selection = newSel
    }

    /// The row-major index of the cell under `point` — or, when the finger is in a
    /// gap or off the side (e.g. dragging down the right edge), the nearest visible
    /// cell, so the painted range still extends through the whole rows it passes.
    private func dragIndex(at point: CGPoint) -> Int? {
        let map = dragAnchorIndex == nil
            ? Dictionary(uniqueKeysWithValues: filtered.enumerated().map { ($1.url, $0) })
            : dragIndexMap
        let frames = frameStore.frames
        if let url = frames.first(where: { $0.value.contains(point) })?.key, let i = map[url] { return i }
        var best: (idx: Int, dist: CGFloat)?
        for (url, frame) in frames {
            guard let i = map[url] else { continue }
            let dx = max(frame.minX - point.x, point.x - frame.maxX, 0)
            let dy = max(frame.minY - point.y, point.y - frame.maxY, 0)
            let d = dx * dx + dy * dy
            if best == nil || d < best!.dist { best = (i, d) }
        }
        return best?.idx
    }

    /// Sets the auto-scroll direction when the drag nears the top/bottom edge.
    private func updateAutoScroll(for point: CGPoint) {
        guard gridSize.height > 0 else { autoScrollDir = 0; return }
        let edge: CGFloat = 70
        if point.y < edge { autoScrollDir = -1 }
        else if point.y > gridSize.height - edge { autoScrollDir = 1 }
        else { autoScrollDir = 0 }
    }

    private func endDragSelect() {
        dragAnchorIndex = nil
        dragOrder = []
        dragIndexMap = [:]
        dragBaseSelection = []
        lastDragPoint = nil
        autoScrollDir = 0
        scrollLocked = false
    }

    /// Starts/stops the repeating edge auto-scroll, re-selecting at the held point.
    private func runAutoScroll(_ proxy: ScrollViewProxy) {
        autoScrollTask?.cancel()
        let dir = autoScrollDir
        guard dir != 0 else { return }
        autoScrollTask = Task { @MainActor in
            while !Task.isCancelled {
                autoScrollStep(proxy, direction: dir)
                try? await Task.sleep(nanoseconds: 180_000_000)
                if Task.isCancelled { break }
                if let p = lastDragPoint { dragSelect(at: p) }
            }
        }
    }

    private func autoScrollStep(_ proxy: ScrollViewProxy, direction: Int) {
        // The drag's index map, when a drag is on (it always is here); a linear search per visible
        // cell over a large result was a stall on every auto-scroll step.
        let map = dragIndexMap.isEmpty ? Dictionary(uniqueKeysWithValues: filtered.enumerated().map { ($1.url, $0) }) : dragIndexMap
        let indices = frameStore.frames.keys.compactMap { map[$0] }
        guard let edge = (direction > 0 ? indices.max() : indices.min()) else { return }
        let target = edge + direction * 4
        guard target >= 0, target < filtered.count else { return }
        withAnimation(.linear(duration: 0.18)) {
            proxy.scrollTo(filtered[target].id, anchor: direction > 0 ? .bottom : .top)
        }
    }

    /// A plan waiting to be put to the person (`Library.localSyncPending`) is this screen's to show when it is
    /// the one in front and the Local Folders sheet isn't over it (that sheet shows it itself). Looked at again
    /// whenever any of that changes — so a plan put out while another screen was in the way is still shown.
    private var waitingSyncKey: String {
        "\(library.localSyncPending?.id.uuidString ?? "")|\(library.localFoldersSheetOpen)|\(isTopMost)|\(library.localSyncNudge)"
    }

    private func takeWaitingSync() {
        guard isTopMost, !library.localFoldersSheetOpen, !showLocalFolders, localSyncPlan == nil,
              let waiting = library.localSyncPending else { return }
        library.localSyncPending = nil
        localSyncPlan = waiting
    }

    /// A folder of the drive and its copy on this iPhone (`LocalSync.swift`): **Sync Now** for one that is kept
    /// here — both ways, in one press — and Sync to Local Folder for one that isn't yet (which says what it will
    /// take first). Anything a sync would remove, from either side, is shown before it is.
    @ViewBuilder
    private func localSyncButtons(for folder: URL) -> some View {
        if let pair = library.localPair(forDriveFolder: folder) {
            Button {
                library.syncLocalNow([pair])
            } label: {
                Label("Sync Now", systemImage: "arrow.triangle.2.circlepath")
            }
        } else {
            Button {
                library.startLocalSync(of: folder, mode: .both)
            } label: {
                Label("Sync to Local Folder", systemImage: "arrow.triangle.2.circlepath")
            }
        }
    }

    /// De-sync, for a folder kept on this iPhone (from the drive or from the local copies): asks first, in
    /// `DesyncSheet` — which checks for changes that haven't reached the drive — then deletes only the iPhone's copy.
    @ViewBuilder
    private func desyncButton(for folder: URL) -> some View {
        if let pair = library.keptPair(for: folder) {
            Button(role: .destructive) {
                DispatchQueue.main.async { desyncRequest = DesyncRequest(pairs: [pair]) }   // (after the menu has closed)
            } label: {
                Label("De-sync from This iPhone…", systemImage: "iphone.slash")
            }
        }
    }

    @ViewBuilder
    private func contextMenu(for entry: Entry) -> some View {
        if entry.isFolder {
            Button { folderInfoItem = PreviewItem(url: entry.url) } label: {
                Label("Get Info", systemImage: "info.circle")
            }
            // Hide = out of sight (tile, bubble, search), nothing touched on the drive.
            Button { library.toggleFavorite(entry.url) } label: {
                Label(library.isFavorite(entry.url) ? "Unfavorite" : "Favorite",
                      systemImage: library.isFavorite(entry.url) ? "heart.slash" : "heart")
            }
            tagMenu(for: [entry])
            Button {
                library.setFolderHidden(!library.isHiddenFolder(entry.url), for: entry.url)
            } label: {
                library.isHiddenFolder(entry.url)
                    ? Label("Unhide Folder", systemImage: "eye")
                    : Label("Hide Folder", systemImage: "eye.slash")
            }
            Button { birthdayFolderItem = PreviewItem(url: entry.url) } label: {
                Label(library.birthday(for: entry.url) != nil ? "Edit Birthday" : "Add Birthday",
                      systemImage: "birthday.cake")
            }
            Button { renameTarget = entry; renameDraft = entry.name } label: {
                Label("Rename", systemImage: "pencil")
            }
            if library.isInstagramFolder(entry.url), let cover = library.coverURL(for: entry.url) {
                Button { profilePhotoItem = PreviewItem(url: cover) } label: {
                    Label("View Profile Photo", systemImage: "person.crop.circle")
                }
            }
            if !library.isInstagramFolder(entry.url) && !library.isInstagramHighlight(entry.url) {
                Button { makeAlbumHighlight(entry) } label: {
                    Label(library.isAlbumHighlight(entry.url) ? "Remove from Highlights" : "Turn into Album Highlight",
                          systemImage: library.isAlbumHighlight(entry.url) ? "circle.badge.minus" : "circle.dashed.inset.filled")
                }
            }
            Button { compress([entry]) } label: {
                Label("Compress to Zip", systemImage: "archivebox")
            }
            // The folder's own "Videos at the Top" (also in its Sort menu once it's open).
            Button { library.setVideosAtTop(!library.videosAtTop(in: entry.url), in: entry.url) } label: {
                Label(library.videosAtTop(in: entry.url) ? "Videos at the Top: On" : "Videos at the Top",
                      systemImage: library.videosAtTop(in: entry.url) ? "checkmark" : "film.stack")
            }
            if !library.isLocalRoot { localSyncButtons(for: entry.url) }
            desyncButton(for: entry.url)
        } else {
            if entry.isViewable {
                Button { infoEntry = entry } label: {
                    Label("Get Info", systemImage: "info.circle")
                }
                if !library.pureTransferMode {   // pixel editors are out of scope for Pure File Transfer
                    Button { editEntry = entry } label: {
                        Label("Crop & Rotate", systemImage: "crop.rotate")
                    }
                    Button {
                        let e = entry
                        DispatchQueue.main.async { videoEditorLaunch = .new(items: [e.url]) }   // defer past the menu dismissal
                    } label: {
                        Label("Edit in Video Editor", systemImage: "film.stack")
                    }
                    if entry.kind == .image {
                        Button { studioEntry = entry } label: {
                            Label("Edit Photo", systemImage: "slider.horizontal.3")
                        }
                        Button { resizeEntry = entry } label: {
                            Label("Resize / Extend", systemImage: "aspectratio")
                        }
                        Button { aiEditEntry = entry } label: {
                            Label("Edit with AI", systemImage: "wand.and.stars")
                        }
                        // A new video made from this photo, in Videoza's AI Director (VideozaBridge.swift).
                        Button {
                            let e = entry
                            DispatchQueue.main.async { library.createAIVideo([e.url]) }
                        } label: {
                            Label("Create AI Video…", systemImage: "sparkles.rectangle.stack")
                        }
                        Button { aiUpscale(entry) } label: {
                            Label("AI Upscale", systemImage: "wand.and.rays")
                        }
                    }
                }
                Button { metadataTargets = [entry.url]; showMetadataEditor = true } label: {
                    Label("Edit Metadata", systemImage: "calendar.badge.clock")
                }
                Button { library.toggleFavorite(entry.url) } label: {
                    Label(library.isFavorite(entry.url) ? "Unfavorite" : "Favorite",
                          systemImage: library.isFavorite(entry.url) ? "heart.slash" : "heart")
                }
                Button { library.toggleAI(entry.url) } label: {
                    Label(library.isAI(entry.url) ? "Remove To AI" : "To AI", systemImage: "sparkles")
                }
                tagMenu(for: [entry])
                notHerButton(for: [entry])
                Button { saveSingleToPhotos(entry) } label: {
                    Label("Save to Photos", systemImage: "photo.on.rectangle")
                }
                Button { duplicateEntries([entry]) } label: {
                    Label("Duplicate", systemImage: "plus.square.on.square")
                }
                Button { startSingleMove(entry) } label: {
                    Label("Move", systemImage: "folder")
                }
                Button { startSingleCopy(entry) } label: {
                    Label("Copy to Folder…", systemImage: "doc.on.doc")
                }
            }
            if entry.kind == .audio {
                Button { audioEntry = entry } label: {
                    Label("Play", systemImage: "play.circle")
                }
                Button { infoEntry = entry } label: {
                    Label("Get Info", systemImage: "info.circle")
                }
                Button { startSingleMove(entry) } label: {
                    Label("Move", systemImage: "folder")
                }
                Button { startSingleCopy(entry) } label: {
                    Label("Copy to Folder…", systemImage: "doc.on.doc")
                }
            }
            if entry.kind == .video {
                Menu {
                    Button { aiUpscaleVideo(entry, to: 1080, label: "1080p") } label: { Text("1080p") }
                    Button { aiUpscaleVideo(entry, to: 2160, label: "4K") } label: { Text("4K") }
                } label: {
                    Label("AI Upscale", systemImage: "wand.and.rays")
                }
                Button {
                    let e = entry
                    DispatchQueue.main.async { exportTarget = e }   // defer so the menu dismissal doesn't swallow the sheet
                } label: {
                    Label("Export all frames", systemImage: "square.stack.3d.down.right")
                }
                Button { startAudioExtract([entry]) } label: {
                    Label("Extract Audio…", systemImage: "waveform")
                }
                Button {
                    let e = entry
                    DispatchQueue.main.async { trimTarget = e }   // defer so the menu dismissal doesn't swallow the cover
                } label: {
                    Label("Trim Video…", systemImage: "scissors")
                }
                if !isWebVideo(entry.url), !library.pureTransferMode {
                    // A stretch of it as a new video: cropped freely, at a chosen size and frame rate, stickers on it.
                    Button {
                        let e = entry
                        DispatchQueue.main.async { clipTarget = e }   // defer so the menu dismissal doesn't swallow the cover
                    } label: {
                        Label("Clip Video…", systemImage: "film.stack")
                    }
                    // The whole editor, in its own app: the video is read there, never changed (VideozaBridge.swift).
                    Button {
                        let e = entry
                        DispatchQueue.main.async { library.sendToVideoza([e.url]) }
                    } label: {
                        Label("Send to Videoza", systemImage: "wand.and.stars.inverse")
                    }
                    // A new AI video with this one as its reference (trimmed there if it is too long).
                    Button {
                        let e = entry
                        DispatchQueue.main.async { library.createAIVideo([e.url]) }
                    } label: {
                        Label("Create AI Video…", systemImage: "sparkles.rectangle.stack")
                    }
                }
                if !isWebVideo(entry.url) {
                    Button {
                        let e = entry
                        DispatchQueue.main.async { gifCoverTarget = e }
                    } label: {
                        Label("Create GIF Cover…", systemImage: "square.stack.3d.forward.dottedline")
                    }
                }
            }
            // A transport-stream download (.ts) that an earlier build couldn't convert: iOS can't play
            // it as-is, so offer the in-place remux to MP4 (no re-encode; metadata follows the file).
            if extraVideoExtensions.contains(entry.url.pathExtension.lowercased()) {
                Button { convertTransportStreams([entry]) } label: {
                    Label("Convert to MP4", systemImage: "film.stack")
                }
            }
            // File utilities for every file, including non-viewable ones (e.g. a downloaded .zip).
            // Offer Extract for a .zip or .pbgallery (the Mac tools' AirDrop archive), or any
            // extension-less "data" file (a zip saved without a suffix) — the extractor validates the
            // contents and reports cleanly if it isn't one.
            if ["zip", "pbgallery", ""].contains(entry.url.pathExtension.lowercased()) {
                Button { extractZip(entry) } label: {
                    Label("Extract Here", systemImage: "tray.and.arrow.up")
                }
            }
            Button { compress([entry]) } label: {
                Label("Compress to Zip", systemImage: "archivebox")
            }
            Button { library.setFileHidden(!library.isHiddenFile(entry.url), for: entry.url) } label: {
                library.isHiddenFile(entry.url)
                    ? Label("Unhide File", systemImage: "eye")
                    : Label("Hide File", systemImage: "eye.slash")
            }
            Button(role: .destructive) { startSingleDelete(entry) } label: {
                Label("Delete", systemImage: "trash")
            }
        }
    }

    /// Remuxes `.ts` transport-stream files into playable `.mp4`s next to them (same name, no
    /// re-encode), app-wide behind a progress pill. Each converted file's Favorites, captions and
    /// labels move to the new name; a file that can't be converted is left untouched.
    private func convertTransportStreams(_ targets: [Entry]) {
        let files = targets.filter { !$0.isFolder && extraVideoExtensions.contains($0.url.pathExtension.lowercased()) }
        guard !files.isEmpty else { return }
        let id = library.beginActivity("Converting to MP4", indeterminate: true)
        Task {
            var done = 0, failed = 0
            for (i, e) in files.enumerated() {
                library.setActivity(id, status: "\(i + 1) of \(files.count): \(e.name)")
                if let new = await TSRemuxer.convertInPlace(e.url) {
                    library.itemMoved(from: e.url, to: new)
                    done += 1
                } else {
                    failed += 1
                }
            }
            selection.removeAll()
            await reload()
            library.endActivity(id, result: failed == 0
                ? "Converted \(done) video\(done == 1 ? "" : "s") to MP4."
                : "Converted \(done) to MP4; \(failed) couldn’t be converted (not an H.264/HEVC stream, or the file is damaged) and \(failed == 1 ? "was" : "were") left as .ts.")
        }
    }

    // Single-item actions from the long-press menu, reusing the selection plumbing.
    private func saveSingleToPhotos(_ entry: Entry) {
        Task {
            let r = await FileActions.saveToPhotos([entry])
            if r.failed > 0 { fail("Couldn’t Save to Photos", r.note ?? "The photo couldn’t be added to your library.") }
            else { resultMessage = r.note ?? "Saved to Photos." }
        }
    }

    private func startSingleMove(_ entry: Entry) {
        selection = [entry.url]
        showMovePicker = true
    }

    private func startSingleCopy(_ entry: Entry) {
        selection = [entry.url]
        showCopyPicker = true
    }

    private func playSlideshow() {
        let media = mediaItems.shuffled()
        guard !media.isEmpty else { return }
        viewerPresentation = ViewerPresentation(items: media, startIndex: 0, slideshow: true)
    }

    /// Duplicates in place; each copy gets the original's labels, caption, tags and the rest of its
    /// path-keyed metadata (`duplicateMetadata` maps every store).
    private func duplicateEntries(_ entries: [Entry]) {
        let pairs = FileActions.duplicate(entries)
        for pair in pairs { _ = library.duplicateMetadata(from: pair.source, to: pair.copy) }
        if selecting { selecting = false; selection.removeAll() }
        if entries.count > 1 { resultMessage = "Duplicated \(pairs.count) item(s)." }
        Task { await reload() }
    }

    private func startSingleDelete(_ entry: Entry) {
        selection = [entry.url]
        confirmDelete = true
    }

    private func runSearch() async {
        let q = submittedQuery.trimmingCharacters(in: .whitespaces)
        guard !q.isEmpty else { searchResults = []; searching = false; return }
        searching = true
        if Task.isCancelled { return }
        if !library.index.isEmpty {
            searchResults = library.searchIndex(under: url, query: q, captions: library.captions, sort: library.sort)
            searching = false
        } else {
            let results = await library.search(in: url, query: q, captions: library.captions, sort: library.sort)
            if !Task.isCancelled { searchResults = results; searching = false }
        }
    }

    var body: some View {
        // The presentation chain (≈35 sheets/covers/alerts + ≈10 overlays) nested
        // `ModifiedContent` so deep the runtime overflowed the stack computing the
        // type metadata. Applying it in AnyView-separated chunks caps the depth.
        let g1 = AnyView(content
            .fileImporter(isPresented: $showFolderPicker,
                          allowedContentTypes: [.folder],
                          allowsMultipleSelection: false) { result in
                let purpose = folderPurpose
                guard case .success(let urls) = result, let picked = urls.first else { return }
                // Defer so the document picker fully dismisses before we present the
                // confirmation / start work (otherwise it gets swallowed mid-dismiss).
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.45) {
                    switch purpose {
                    case .open:           library.chooseFolder(picked)
                    case .transfer:       transferItem = PreviewItem(url: picked)
                    case .relink:         performRelink(oldRoot: picked)
                    case .backupMetadata: performBackupCopy(newRoot: picked)
                    case .photosBackup:   photosBackupItem = PreviewItem(url: picked)
                    }
                }
            }
            .sheet(item: $previewItem) { item in
                QuickLookPreview(url: item.url).ignoresSafeArea()
            }
            .fullScreenCover(item: $htmlItem) { item in
                HTMLFileView(url: item.url, targetFolder: url).environment(library)
            }
            .sheet(item: $moveConflict) { c in
                MoveConflictView(dest: c.dest, items: c.items, verb: c.isCopy ? "Copy" : "Move",
                                 onConfirm: { keep in c.isCopy ? finishCopy(to: c.dest, keepConflicts: keep)
                                                               : finishMove(to: c.dest, keepConflicts: keep) })
            }
            .fullScreenCover(item: $viewerPresentation, onDismiss: {
                // A jump requested from inside the viewer (e.g. "Open Stories") lands here once
                // the cover is fully gone. Defer to the next runloop tick — changing the
                // navigation path *during* the cover's dismissal gets swallowed.
                if let target = library.pendingFolderNavigation {
                    library.pendingFolderNavigation = nil
                    DispatchQueue.main.async { library.path = [target] }
                }
            }) { p in
                ViewerView(items: p.items, startIndex: p.startIndex, slideshow: p.slideshow)
            }
            .sheet(isPresented: $showExporter) {
                FilesExporter(urls: exportURLs) { showExporter = false }
            }
            .sheet(isPresented: $showMovePicker) {
                FolderPicker(root: library.rootURL ?? url, startAt: library.lastTransferDestination) { dest in performMove(to: dest) }
            }
            .sheet(isPresented: $showCopyPicker) {
                FolderPicker(root: library.rootURL ?? url, confirmTitle: "Copy Here", startAt: library.lastTransferDestination) { dest in performCopy(to: dest) }
            }
        )
        let g2 = AnyView(g1
            .confirmationDialog("Move \(selection.count) item(s) to Recently Deleted? You can restore them for 30 days.",
                                isPresented: $confirmDelete, titleVisibility: .visible) {
                Button("Delete", role: .destructive) { performDelete() }
                Button("Cancel", role: .cancel) {}
            }
            // Confirmations ("Tagged 3 items", "Moved 5 items") are toasts now, not a modal "Done"
            // alert to tap away; failures go through `fail(_:_:)` as alerts that say what failed.
            .onChange(of: resultMessage) {
                guard let message = resultMessage else { return }
                resultMessage = nil
                library.showToast(message)
            }
            .alert("Caption", isPresented: $showCaptionEditor) {
                TextField("Caption", text: $captionDraft)
                Button("Save") { applyCaption() }
                Button("Cancel", role: .cancel) {}
            }
            .alert("New Folder", isPresented: $showNewFolder) {
                TextField("Name", text: $newFolderName)
                Button("Create") { createFolder() }
                Button("Cancel", role: .cancel) { newFolderName = "" }
            }
            .alert("Add Tag to \(tagTargetEntries.count) Item\(tagTargetEntries.count == 1 ? "" : "s")", isPresented: $showBulkTag) {
                TextField("Tag", text: $bulkTagDraft)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                Button("Add") { bulkAddTag(bulkTagDraft) }
                Button("Cancel", role: .cancel) { bulkTagDraft = ""; tagTargets = nil }
            } message: {
                Text("One tag at a time. Items that already have it are left as they are.")
            }
            .folderTagPrompt($folderTagQuestion) { resultMessage = $0 }
            // Not Her (`Refusals.swift`): asked once, then removed, untagged and remembered.
            .notHerPrompt($notHerQuestion) { q, line in
                if !line.isEmpty { resultMessage = line }
                selection.subtract(q.entries.map(\.url))
            }
            // A folder kept on this iPhone: its Sync Now bar (`KeptFolderBar` — where it stands, and the button
            // when its drive is connected), and the review a sync shows before it removes anything.
            .keptFolderBar(selecting ? [] : syncPairs)
            .localSyncPrompt($localSyncPlan)
            .desyncPrompt($desyncRequest)
            // A Sync Now that would remove something — from the drive or from this iPhone: it is shown, not done.
            // (The screen in front takes it — `takeWaitingSync`.)
            .onChange(of: waitingSyncKey) { _, _ in takeWaitingSync() }
            .onAppear { takeWaitingSync() }     // a screen that came up after the plan was put out (Sync reopened the drive)
            .sheet(isPresented: $showLocalFolders) { LocalFoldersView() }
            // Every 1080p / 4K upscale asks this first, then runs in the background (see UpscaleQueue).
            .alert("Frame Rate", isPresented: $showFrameRateChoice) {
                Button("Keep Source Rate") { startUpscale(frameRate: nil) }
                Button("30 fps") { startUpscale(frameRate: 30) }
                Button("60 fps") { startUpscale(frameRate: 60) }
                Button("Cancel", role: .cancel) { pendingUpscale = nil }
            } message: {
                Text("Upscale to \(pendingUpscale?.label ?? "") at which frame rate? It runs in the background and each finished video is tagged “upscaled”. 60 fps from a 30 fps video repeats frames rather than inventing new ones.")
            }
            .alert("Create Reviews Folder", isPresented: $showNewReviewsFolder) {
                TextField("Name", text: $newReviewsFolderName)
                Button("Create") { createReviewsFolder() }
                Button("Cancel", role: .cancel) { newReviewsFolderName = "" }
            } message: {
                Text("A Reviews folder holds only highlight folders — every folder you make inside it becomes a highlight.")
            }
            .alert("Move to New Folder", isPresented: $showMoveToNewFolder) {
                TextField("Folder name", text: $moveNewFolderName)
                Button("Move") { moveToNewFolder() }
                Button("Cancel", role: .cancel) { moveNewFolderName = "" }
            } message: {
                Text("Creates a folder here and moves the selected items into it.")
            }
            .alert("Extract Audio", isPresented: $showAudioExtractPrompt) {
                TextField("MP3 name", text: $audioExtractName)
                Button("Extract") { runAudioExtract() }
                Button("Cancel", role: .cancel) { audioExtractSources = [] }
            } message: {
                Text(audioExtractSources.count > 1
                     ? "Audio from \(audioExtractSources.count) videos will be stitched into one file (saved as .m4a — iOS can't write true MP3)."
                     : "The audio will be saved as an .m4a file (iOS can't write true MP3).")
            }
            .alert("Restore Capture Dates", isPresented: $confirmFixDates) {
                Button("Restore") { runRestoreDates() }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text("Resets each photo and video in this folder (and its subfolders) to its original capture date, fixing items whose date was changed when added. Items with no embedded date are left unchanged.")
            }
            .alert("Check if on iPhone", isPresented: $confirmPhoneCheck) {
                Button("Check & Remove", role: .destructive) { runPhoneCheck() }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text("Finds items in this folder that are still in your iPhone Photos (exact matches) and removes the iPhone copies — the drive copies stay. iOS will ask you to confirm the deletion.")
            }
            .sheet(item: $exportTarget) { e in
                ExportFramesSheet(entry: e) { name, fps, standardRange in
                    library.startFrameExport(of: e, name: name, fps: fps, standardRange: standardRange)
                }
            }
            .alert("Rename Folder",
                   isPresented: Binding(get: { renameTarget != nil }, set: { if !$0 { renameTarget = nil } })) {
                TextField("Name", text: $renameDraft)
                Button("Rename") { performRename() }
                Button("Cancel", role: .cancel) { renameTarget = nil }
            }
            .confirmationDialog("“\(pendingArchive?.name ?? "")”",
                                isPresented: Binding(get: { pendingArchive != nil }, set: { if !$0 { pendingArchive = nil } }),
                                titleVisibility: .visible, presenting: pendingArchive) { archive in
                Button("Extract Here") { extractZip(archive) }
                Button("Quick Look") { previewItem = PreviewItem(url: archive.url) }
                Button("Cancel", role: .cancel) {}
            } message: { _ in Text("Unzip this archive into a new folder here?") }
        )
        let g3 = AnyView(g2
            .sheet(item: $infoEntry) { e in InfoPanel(entry: e) }
            .sheet(item: $folderInfoItem) { item in FolderInfoView(folder: item.url) }
            .sheet(item: $birthdayFolderItem) { item in
                BirthdayEditorView(folder: item.url, existing: library.birthday(for: item.url))
            }
            .sheet(isPresented: $showMetadataEditor) {
                if !metadataTargets.isEmpty { MetadataEditorView(urls: metadataTargets) }
            }
            .sheet(isPresented: $showPhotosPicker) {
                PhotosImportPicker { results in handlePhotosImport(results) }
                    .ignoresSafeArea()
            }
            .fullScreenCover(item: $editEntry) { e in MediaEditorView(entry: e) }
            .fullScreenCover(item: $audioEntry) { e in
                AudioPlayerView(entry: e, onDismiss: { audioEntry = nil })
            }
            .sheet(isPresented: $showRotatePreview) {
                RotatePreviewView(entries: rotateTargets) { quarters in
                    bulkRotateImages(rotateTargets, quarters: quarters)
                }
            }
            .fullScreenCover(item: $studioEntry) { e in PhotoEditorView(entry: e) }
            .fullScreenCover(item: $cropRequest) { req in
                BatchCropView(photos: req.photos) {
                    selecting = false; selection.removeAll()
                    Task { await reload() }
                }
            }
            .fullScreenCover(item: $trimTarget) { e in VideoTrimView(url: e.url) { Task { await reload() } } }
            .fullScreenCover(item: $clipTarget) { e in VideoClipEditor(url: e.url) { Task { await reload() } } }
            .sheet(item: $gifCoverTarget) { e in GIFCoverEditor(video: e.url) }
            .sheet(item: $combineRequest) { req in
                VideoCombineView(videos: req.videos) { ordered in runCombine(ordered) }
            }
            .fullScreenCover(item: $frameExportRequest) { req in
                BulkFrameExportView(videos: req.videos)
            }
            .fullScreenCover(isPresented: $showTextMessages) {
                TextMessagesView(folder: url).environment(library)
            }
            .fullScreenCover(item: $resizeEntry) { e in ResizeEditorView(entry: e) }
            .sheet(item: $aiEditEntry) { e in AIEditView(entry: e) }
            .fullScreenCover(isPresented: $showPeople) { PeopleView(folder: url) }
            .fullScreenCover(isPresented: $showPlaces) { PlacesMapView(root: url) }
            .fullScreenCover(isPresented: $showMemories) { MemoriesView(root: url) }
            .sheet(isPresented: $showTrash, onDismiss: { Task { await reload() } }) { RecentlyDeletedView() }
            .sheet(isPresented: $showSettings) { SettingsView() }
            .sheet(isPresented: $showEject) { EjectDriveView(root: library.rootURL) }
        )
        let g4 = AnyView(g3
            .fullScreenCover(isPresented: $showPhotosLibrary) {
                PhotosLibraryView(targetFolder: url, deleteOriginals: photosLibraryMoves)
            }
            .fullScreenCover(isPresented: $showTaylorBrowser) {
                TaylorBrowserView(targetFolder: url) { Task { await reload() } }
            }
            .fullScreenCover(isPresented: $showAccessKardashian) {
                AccessKardashianView(targetFolder: url)   // runs app-wide; contentDidChange refreshes the folder
            }
            .fullScreenCover(isPresented: $showTaylorCrossRef) {
                TaylorCrossReferenceView(folder: url) { Task { await reload() } }
            }
            .fullScreenCover(isPresented: $showMegaImport) {
                MegaImportView(targetFolder: url) { Task { await reload() } }
            }
            .sheet(isPresented: $showAICreate) { AICreateView(folder: url) }
            .fullScreenCover(isPresented: $showAstriaBrowser) { AstriaBrowserView(currentFolder: url) }
            .sheet(isPresented: $showCreateTune) {
                CreateTuneView(folder: url, candidates: entries.filter { $0.kind == .image }.map(\.url))
            }
            .fullScreenCover(isPresented: $showGoogleDrive) {
                GoogleDriveBrowserView(targetFolder: url)
            }
            .fullScreenCover(isPresented: $showDuplicates) {
                DuplicatesView(folder: url)
            }
            .fullScreenCover(isPresented: $showPNGMatches) {
                PNGMatchesView(folder: url)
            }
            .fullScreenCover(item: $videoEditorLaunch, onDismiss: { Task { await reload() } }) { launch in
                VEEditorHostView(launch: launch)
            }
            .fullScreenCover(isPresented: $showVideoProjects, onDismiss: { Task { await reload() } }) {
                VEProjectsView()
            }
            .fullScreenCover(isPresented: $showCleanup, onDismiss: { Task { await reload() } }) {
                FrameCleanupView(folder: url, items: cleanupItems)
            }
            .fullScreenCover(isPresented: $showRandomCleanup, onDismiss: { Task { await reload() } }) {
                FrameCleanupView(folder: url, items: cleanupItems, randomized: true)
            }
            .fullScreenCover(isPresented: $showInstagram, onDismiss: { igForceFull = false; Task { await reload() } }) {
                InstagramImportView(targetFolder: url, existing: library.instagramInfo(for: url), forceFull: igForceFull) { Task { await reload() } }
            }
            .fullScreenCover(isPresented: $showAllStories, onDismiss: { Task { await reload() } }) {
                AllStoriesView(root: library.rootURL ?? url) { Task { await reload() } }
            }
            .fullScreenCover(isPresented: $showBulkInstagram, onDismiss: { Task { await reload() } }) {
                BulkInstagramView(root: library.rootURL ?? url) { Task { await reload() } }
            }
            .fullScreenCover(item: $profilePhotoItem) { item in
                ProfilePhotoView(url: item.url) { profilePhotoItem = nil }
            }
            .fullScreenCover(isPresented: $showFacebook, onDismiss: { Task { await reload() } }) {
                FacebookImportView(targetFolder: url, existing: library.facebookInfo(for: url)) { Task { await reload() } }
            }
            .fullScreenCover(isPresented: $showOF, onDismiss: { Task { await reload() } }) {
                OFImportView(targetFolder: url, existing: library.ofInfo(for: url)) { Task { await reload() } }
            }
            .sheet(isPresented: $showLinkDownload, onDismiss: { Task { await reload() } }) {
                LinkImportView(targetFolder: url) { Task { await reload() } }
            }
            .fullScreenCover(isPresented: $showSimpCity, onDismiss: { Task { await reload() } }) {
                // From inside a person's "simpcity" folder, the person is the folder above it.
                SimpCityImportView(personFolder: url.lastPathComponent.lowercased() == SimpCity.folderName
                                   ? url.deletingLastPathComponent() : url) { Task { await reload() } }
            }
            .sheet(isPresented: $showSimpCityThreads, onDismiss: { Task { await reload() } }) {
                SimpCityThreadsView(here: isRoot ? nil : url)
            }
            .fullScreenCover(isPresented: $showTikTok, onDismiss: { Task { await reload() } }) {
                TikTokImportView(targetFolder: url) { Task { await reload() } }
            }
            .sheet(isPresented: $showYouTube, onDismiss: { Task { await reload() } }) {
                YouTubeImportView(targetFolder: url) { Task { await reload() } }
            }
            .sheet(isPresented: $showVSCO, onDismiss: { Task { await reload() } }) {
                VSCOImportView(targetFolder: url) { Task { await reload() } }
            }
            .fullScreenCover(isPresented: $showWebBrowser, onDismiss: { Task { await reload() } }) {
                WebBrowserView(targetFolder: url)
            }
        )
        return AnyView(g4
            .overlay(alignment: .bottom) { if selecting { selectionBar } }
            .overlay { if editProcessing { editingOverlay } }
            .overlay { if makingLive { makingLiveOverlay } }
            .overlay { if importing { importingOverlay } }
            .overlay { if fixingDates { fixingOverlay } }
            .overlay { if indexingText { textIndexOverlay } }
            .overlay { if indexingPlaces { placeIndexOverlay } }
            .overlay { if checkingPhone { phoneCheckOverlay } }
            .overlay { emptyOverlay }
            .fullScreenCover(item: $transferItem) { item in
                DriveTransferView(source: item.url, destination: url)
            }
            .fullScreenCover(item: $photosBackupItem) { item in
                PhotosBackupImportView(source: item.url, destination: url)
            }
        )
    }

    /// Opens the folder picker for a given purpose. Deferred a beat so the
    /// toolbar menu finishes dismissing before the picker presents (otherwise the
    /// presentation can be swallowed and nothing happens).
    private func pickFolder(_ purpose: ImportPurpose) {
        folderPurpose = purpose
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { showFolderPicker = true }
    }

    /// Re-keys Favorites/covers/captions from an already-copied drive onto this one.
    private func performRelink(oldRoot: URL) {
        let accessed = oldRoot.startAccessingSecurityScopedResource()
        library.migrateMetadata(fromRoot: oldRoot, toRoot: url, removeSource: true, verifyExists: true)
        if accessed { oldRoot.stopAccessingSecurityScopedResource() }
        resultMessage = "Re-linked Favorites, covers, and captions to this drive."
    }

    /// Duplicates ALL metadata under this folder (favorites, labels, captions,
    /// covers, birthdays, People, profile records, cached dates/specs/OCR) onto its
    /// copy on a backup drive — pick the backup's copy of *this* folder. Originals
    /// stay untouched; this drive remains the primary.
    private func performBackupCopy(newRoot: URL) {
        let n = library.duplicateMetadata(from: url, to: newRoot)
        // Cached thumbnails follow in the background (folders, photos and videos alike), so the
        // backup browses with instant tiles. Faithful copies share keys already; this covers
        // the rest with cheap local file copies.
        library.startThumbnailBackup(from: url, to: newRoot)
        resultMessage = n > 0
            ? "Copied \(n) metadata entr\(n == 1 ? "y" : "ies") — favorites, labels, captions, covers, birthdays, People and profile records — onto “\(newRoot.lastPathComponent)”. Cached thumbnails are copying in the background."
            : "Nothing to copy — no metadata found under “\(url.lastPathComponent)”, or the same folder was picked."
    }

    @ViewBuilder private var makingLiveOverlay: some View {
        VStack(spacing: 12) {
            ProgressView()
            Text("Making Live Photo…").font(.subheadline.weight(.medium))
        }
        .padding(24).frame(maxWidth: 280)
        .glassSurface(RoundedRectangle(cornerRadius: 16, style: .continuous))
    }

    @ViewBuilder private var editingOverlay: some View {
        VStack(spacing: 12) {
            Text(editLabel).font(.subheadline.weight(.medium))
            ProgressView(value: editProgress).progressViewStyle(.linear).frame(width: 220)
            Text("\(Int(editProgress * 100))%").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
            Text("You can leave the app — it keeps going briefly in the background.")
                .font(.caption2).foregroundStyle(.secondary).multilineTextAlignment(.center)
        }
        .padding(24).frame(maxWidth: 280)
        .glassSurface(RoundedRectangle(cornerRadius: 16, style: .continuous))
    }

    @ViewBuilder private var importingOverlay: some View {
        VStack(spacing: 12) {
            ProgressView().controlSize(.large)
            Text("Adding from Photos…").font(.subheadline)
        }
        .padding(24)
        .glassSurface(RoundedRectangle(cornerRadius: 16, style: .continuous))
    }

    @ViewBuilder private var fixingOverlay: some View {
        VStack(spacing: 12) {
            Text("Restoring dates…").font(.subheadline.weight(.medium))
            ProgressView(value: fixProgress).progressViewStyle(.linear).frame(width: 220)
            Text("\(Int(fixProgress * 100))%").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
        }
        .padding(24).frame(maxWidth: 280)
        .glassSurface(RoundedRectangle(cornerRadius: 16, style: .continuous))
    }

    @ViewBuilder private var textIndexOverlay: some View {
        VStack(spacing: 12) {
            Text("Reading text in photos…").font(.subheadline.weight(.medium))
            ProgressView(value: textIndexProgress).progressViewStyle(.linear).frame(width: 220)
            Text("\(Int(textIndexProgress * 100))%").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
            Text("Afterwards, search also finds words printed inside your photos.")
                .font(.caption2).foregroundStyle(.secondary).multilineTextAlignment(.center)
        }
        .padding(24).frame(maxWidth: 280)
        .glassSurface(RoundedRectangle(cornerRadius: 16, style: .continuous))
    }

    @ViewBuilder private var placeIndexOverlay: some View {
        VStack(spacing: 12) {
            Text(placeIndexProgress < 0.5 ? "Reading photo locations…" : "Naming places…")
                .font(.subheadline.weight(.medium))
            ProgressView(value: placeIndexProgress).progressViewStyle(.linear).frame(width: 220)
            Text("\(Int(placeIndexProgress * 100))%").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
            Text("Afterwards, search also finds photos by where they were taken.")
                .font(.caption2).foregroundStyle(.secondary).multilineTextAlignment(.center)
        }
        .padding(24).frame(maxWidth: 280)
        .glassSurface(RoundedRectangle(cornerRadius: 16, style: .continuous))
    }

    @ViewBuilder private var phoneCheckOverlay: some View {
        VStack(spacing: 12) {
            Text("Checking your iPhone Photos…").font(.subheadline.weight(.medium))
            ProgressView(value: phoneProgress).progressViewStyle(.linear).frame(width: 220)
            Text("Matching this folder against your library.")
                .font(.caption2).foregroundStyle(.secondary).multilineTextAlignment(.center)
        }
        .padding(24).frame(maxWidth: 280)
        .glassSurface(RoundedRectangle(cornerRadius: 16, style: .continuous))
    }

    /// Finds this folder's items that are still in the iPhone Photos library (exact
    /// matches) and removes the iPhone copies — the drive copies stay.
    private func runPhoneCheck() {
        checkingPhone = true; phoneProgress = 0
        let urls = entries.filter { $0.isViewable }.map(\.url)
        let bg = BackgroundTaskHolder(); bg.begin(name: "Check if on iPhone")
        Task {
            let ids = await FileActions.photosMatches(for: urls, origins: library.photoOrigins) { p in
                Task { @MainActor in phoneProgress = p }
            }
            checkingPhone = false
            if ids.isEmpty {
                bg.end()
                resultMessage = "None of these are still on your iPhone."
                return
            }
            let removed = await FileActions.deletePhotosAssets(ids)   // iOS shows its own confirmation
            bg.end()
            resultMessage = removed
                ? "Removed \(ids.count) item(s) from your iPhone (the copies here are kept)."
                : "Found \(ids.count) on your iPhone, but the removal was cancelled."
        }
    }

    /// OCRs every photo under this folder so search can match text inside them.
    private func runTextIndex() {
        indexingText = true; textIndexProgress = 0
        let bg = BackgroundTaskHolder()
        bg.begin(name: "Index Text in Photos")
        Task {
            let total = await library.buildTextIndex(under: url) { done, tot in
                Task { @MainActor in textIndexProgress = tot > 0 ? Double(done) / Double(tot) : 1 }
            }
            indexingText = false
            bg.end()
            resultMessage = total == 0 ? "No photos here to read." : "Read text in \(total) photo(s). Search now finds words inside them."
        }
    }

    /// Scans photo GPS + names each distinct place under this folder so search can
    /// match locations ("paris", "brooklyn", …). Geocoding is rate-limited and
    /// capped per run — re-run to continue naming a very travelled library.
    private func runLocationIndex() {
        indexingPlaces = true; placeIndexProgress = 0
        let bg = BackgroundTaskHolder()
        bg.begin(name: "Index Locations")
        Task {
            let (photos, places) = await library.buildLocationIndex(under: url) { p in
                Task { @MainActor in placeIndexProgress = p }
            }
            indexingPlaces = false
            bg.end()
            resultMessage = photos == 0 ? "No photos here to scan."
                : places == 0 ? "Scanned \(photos) photo(s) — no new places to name. Search matches the already-indexed locations."
                : "Scanned \(photos) photo(s) and named \(places) place(s). Search now finds photos by location."
        }
    }

    /// Resets each photo/video under this folder to its embedded capture date,
    /// repairing items whose modified date was changed to the import time.
    private func runRestoreDates() {
        fixingDates = true; fixProgress = 0
        let bg = BackgroundTaskHolder()
        bg.begin(name: "Restore Capture Dates")
        Task {
            let r = await FileActions.restoreCaptureDates(in: url, origins: library.photoOrigins) { done, tot in
                Task { @MainActor in fixProgress = tot > 0 ? Double(done) / Double(tot) : 1 }
            }
            fixingDates = false
            bg.end()
            if r.scanned == 0 {
                resultMessage = "No photos or videos here."
            } else {
                var msg = "Restored \(r.fixed) of \(r.scanned) item(s) to their capture date."
                if r.fromFallback > 0 { msg += " \(r.fromFallback) from filename/EXIF/Photos." }
                if r.noDate > 0 { msg += " \(r.noDate) had no date." }
                if r.failed > 0 { msg += " \(r.failed) couldn’t be written." }
                resultMessage = msg
            }
            library.contentDidChange(under: url)
            await reload()
        }
    }

    private func handlePhotosImport(_ results: [PHPickerResult]) {
        showPhotosPicker = false
        guard !results.isEmpty else { return }
        importing = true
        Task {
            let imported = await FileActions.importFromPhotos(results, into: url)
            for item in imported {
                if let id = item.assetID { library.setOrigin(id, for: item.url) }
            }
            importing = false
            if imported.isEmpty { fail("Couldn’t Add from Photos", "None of the selected items could be copied to the drive.") }
            else { resultMessage = "Added \(imported.count) item\(imported.count == 1 ? "" : "s") from Photos." }
            await reload()
        }
    }

    private var content: some View {
        // Built in AnyView-separated chunks: the modifier chain (background + nav +
        // searchable + toolbar + ~9 tasks) was nesting `ModifiedContent` so deep that
        // the runtime overflowed the stack computing the type's generic metadata
        // (EXC_BAD_ACCESS in content.getter). Type-erasing between groups caps the depth.
        let core = AnyView(
            VStack(spacing: 0) {
                header
                if isReviews {
                    // Reviews folder: clear the screen down to just its highlight folders,
                    // shown as a centered grid of large bubbles (no photo grid, no filters).
                    reviewsGrid.simultaneousGesture(folderSwipeGesture)
                } else {
                    if showBubbles {
                        // Highlights that are album folders (Home, and album-highlight folders
                        // like HD/ and Hilary Duff/) wrap into rows, A–Z, so they're all visible
                        // at once. Social-profile folders (Instagram/Facebook/TikTok/OF)
                        // keep the horizontal scroller with the user's drag-arranged order.
                        // (Home's are not here: they are the top of the list itself — `grid`,
                        // `bubblesScrollWithPage` — so they scroll out of the way.)
                        if wrapsBubbles {
                            if !isRoot { largeHighlightGrid }
                        } else {
                            instagramBubbleRow
                        }
                    }
                    if !entries.isEmpty { filterBar }
                    if deepFilterActive, deepFiltering || deepStatus != nil {
                        HStack(spacing: 8) {
                            ProgressView().controlSize(.small)
                            Text(deepStatus ?? "Filtering the whole drive…").font(.footnote).foregroundStyle(.secondary)
                            Spacer()
                        }
                        .padding(.horizontal, 14).padding(.vertical, 6)
                    }
                    // Edge swipes on the grid: left edge, swipe right → back to the parent folder;
                    // right edge, swipe left → next alphabetical sibling. Simultaneous so scrolling,
                    // taps and long-presses are untouched; attached to the grid only so the horizontal
                    // filter-chip scroller can't trigger it.
                    grid.simultaneousGesture(folderSwipeGesture)
                }
            }
            .background(AppGradient())
            .overlay { homeHazeOverlay }
            .task { await runHomeHaze() }
            // Browser downloads keep running after the browser is dismissed — surface them here
            // (the chip observes WebController itself, so this heavy body never re-renders on
            // download progress) with a one-tap way back into the browser.
            .overlay(alignment: .bottomTrailing) {
                WebDownloadsChip { showWebBrowser = true }
                    .padding(.trailing, 16).padding(.bottom, 28)
            }
        )
        let chrome = AnyView(core
            // (At the top of the iPhone's own Local Folders the title says so: which of the two roots is
            // open is the first thing to know there.)
            .navigationTitle(isRoot ? (library.isLocalRoot ? "On This iPhone" : "Home") : url.lastPathComponent)
            .navigationBarTitleDisplayMode(.inline)
            .searchable(text: $query, prompt: "Search folder + subfolders")
            // Search only when the user hits Return/Search — not on every keystroke. Clearing the
            // field (X or deleting the text) exits search immediately.
            .onSubmit(of: .search) { submittedQuery = query }
            .onChange(of: query) { if query.trimmingCharacters(in: .whitespaces).isEmpty { submittedQuery = "" } }
            .toolbar { toolbar }
        )
        let loaders = AnyView(chrome
            .task(id: library.sort) { await resort() }
            .onChange(of: filterSignature) { visibleLimit = Self.pageSize }
            // Only the folder on screen re-reads at once. Folders further back in the navigation stack
            // stay alive, and a download landing a file per second used to re-list every one of them;
            // they reload once when they're back on top.
            .onChange(of: library.changeToken) {
                if isTopMost { Task { await reload() } } else { missedReload = true }
            }
            .onChange(of: isTopMost) {
                if isTopMost && missedReload { missedReload = false; Task { await reload() } }
            }
            // Re-list on return to foreground, so folders created/changed while the app was backgrounded
            // (e.g. a stories run finishing, or a change made in the Files app) show up.
            .onChange(of: scenePhase) {
                guard scenePhase == .active else { return }
                if isTopMost { Task { await reload() } } else { missedReload = true }
            }
            .task(id: "search-\(submittedQuery)-\(library.sort.rawValue)-\(library.indexRevision)") { await runSearch() }
            // Embedded captions are only needed to match a search; load them lazily so a
            // plain folder open doesn't read every file on the drive.
            .task(id: "filecaps-\(submittedQuery.trimmingCharacters(in: .whitespaces).isEmpty)-\(entries.count)") {
                if submittedQuery.trimmingCharacters(in: .whitespaces).isEmpty { fileCaptions = [:] }
                else if fileCaptions.isEmpty { fileCaptions = await library.fileCaptions(for: entries) }
            }
            .task(id: "labels-\(showFavoritesOnly)-\(showAIOnly)-\(tagFilters.sorted().joined(separator: "|"))-\(noTagsFilter)-\(tagMatchAny)-\(library.labelsVersion)-\(library.sort.rawValue)-\(library.indexRevision)") {
                // Favorites / To AI / a tag are scoped to *this* folder (and its subfolders).
                if showFavoritesOnly {
                    favoriteEntries = await library.labeledEntries(under: url, paths: library.favorites, sort: library.sort)
                }
                if showAIOnly {
                    aiEntries = await library.labeledEntries(under: url, paths: library.aiLabels, sort: library.sort)
                }
                if noTagsFilter {
                    tagEntries = await library.unlabeledMedia(under: url, labeled: library.taggedPathSet, sort: library.sort)
                } else if !tagFilters.isEmpty {
                    tagEntries = await library.labeledEntries(under: url, paths: library.taggedPaths(under: url, tags: tagFilters, any: tagMatchAny),
                                                              sort: library.sort)
                }
            }
        )
        return AnyView(loaders
            // Taylor Swift label filter: either items carrying every selected label,
            // or (No Label) every photo/video under this folder with no label yet.
            .task(id: "tslabels-\(tsLabelFilter.sorted().joined(separator: "|"))-\(tsNoLabel)-\(library.labelsVersion)-\(library.sort.rawValue)-\(library.indexRevision)") {
                if tsNoLabel {
                    tsLabelEntries = await library.unlabeledMedia(under: url, labeled: library.allLabeledPaths(), sort: library.sort)
                } else if !tsLabelFilter.isEmpty {
                    tsLabelEntries = await library.labeledEntries(under: url, paths: library.pathsMatchingAll(tsLabelFilter), sort: library.sort)
                } else {
                    tsLabelEntries = []
                }
            }
            // Load dimensions/HDR/duration when the resolution filter is on or sorting by length.
            .task(id: "specs-\(advancedActive)-\(library.sort.isDuration)-\(entries.count)-\(url.path)-\(deepFilterActive ? library.indexRevision : 0)") {
                guard advancedActive || library.sort.isDuration else { return }
                // Home's drive-wide resolution filter needs every file's specs; elsewhere this folder's.
                let scope = deepFilterActive ? deepMedia : entries
                let missing = scope.filter { !$0.isFolder && fileSpecs[$0.url] == nil }
                guard !missing.isEmpty else { return }
                if deepFilterActive { deepStatus = "Reading resolutions across the drive…" }
                defer { if deepFilterActive { deepStatus = nil } }
                let more = await library.mediaSpecs(for: missing)
                if Task.isCancelled { return }
                fileSpecs.merge(more) { $1 }
            }
            // Media types (Selfies, Live Photos, Slo-Mo…): read once a type is chosen, a batch at a time so the
            // grid fills in as the pass goes. Home's drive-wide filter needs every file's; elsewhere this folder's.
            .task(id: "mediatypes-\(mediaType?.rawValue ?? "")-\(entries.count)-\(url.path)-\(deepFilterActive ? library.indexRevision : 0)") {
                guard let mediaType, mediaType != .raw else { return }
                let scope = deepFilterActive ? deepMedia : entries
                let missing = scope.filter { ($0.kind == .image || $0.kind == .video) && fileMediaTypes[$0.url] == nil }
                guard !missing.isEmpty else { return }
                let deep = deepFilterActive
                defer { if deep { deepStatus = nil } }
                let batch = deep ? 1500 : 300
                var done = 0
                while done < missing.count {
                    if deep { deepStatus = "Reading media types across the drive… \(done) of \(missing.count)" }
                    let slice = Array(missing[done..<min(done + batch, missing.count)])
                    done += slice.count
                    let more = await MediaTypes.types(for: slice)
                    if Task.isCancelled { return }
                    fileMediaTypes.merge(more) { $1 }
                }
            }
            // SimpCity reaction scores: whether this folder has a record (the sort is offered), and — while
            // sorting by them — the score of every file shown, from the record of the folder each is in.
            .task(id: "reactions-\(url.path)-\(library.changeToken)-\(library.sort.isReactions ? filterKey : "")") {
                let folder = url, wanted = library.sort.isReactions
                let files = wanted ? applyFormat(filteredRaw).filter { !$0.isFolder }.map(\.url) : []
                let (has, scores) = await Task.detached(priority: .utility) { () -> (Bool, [URL: Int]) in
                    (SimpCityScores.hasRecord(in: folder), wanted ? SimpCityScores.scores(for: files) : [:])
                }.value
                if Task.isCancelled { return }
                hasSimpCityRecord = has
                if wanted || !reactionScores.isEmpty {
                    reactionScores = scores
                    reactionsVersion += 1
                }
            }
            // Compute ages (folder + subfolders) only when actually engaged — an age
            // sort/filter, a numeric (age) search, or the Age menu being opened. The
            // pass is a recursive walk + EXIF read of the whole subtree, far too heavy
            // to run just because a folder sits somewhere under a birthday folder.
            .task(id: "ages-\(library.changeToken)-\(url.path)-\(agesNeeded)") {
                guard agesNeeded else { return }
                if library.hasBirthdayContext(url) {
                    loadingAges = true
                    agedList = await library.agedMedia(under: url, birthdays: library.folderBirthdays, sort: library.sort)
                    loadingAges = false
                } else {
                    agedList = []
                    if ageFilter != nil { ageFilter = nil }
                }
            }
            // While a year filter is active, learn which years each subfolder holds so
            // folders with nothing from that year drop out (computed lazily, cached).
            .task(id: "folderyears-\(yearFilter ?? -1)-\(entries.count)-\(library.changeToken)-\(url.path)") {
                guard yearFilter != nil else { return }
                for folder in entries where folder.isFolder && folderYears[folder.url] == nil {
                    if Task.isCancelled { return }
                    folderYears[folder.url] = await library.folderYears(of: folder.url)
                }
            }
            // Home's drive-wide filter: snapshot the inputs, sift and sort off-main, hand the result to
            // `filteredRaw`. Re-runs whenever a filter, the sort, the index or a loader's data changes.
            .task(id: "deep-\(deepFilterActive ? deepKey : "")") {
                guard deepFilterActive else { deepFiltering = false; return }
                deepFiltering = true
                let inputs = DeepInputs(
                    index: library.index, galleryFolders: deepGalleryFolders,
                    sort: library.sort, typeFilter: typeFilter, formatExts: formatFilter.extensions,
                    yearFilter: yearFilter, locationFilter: locationFilter, categoryFilter: categoryFilter,
                    videoRes: videoRes, imageRes: imageRes, hdrOnly: hdrOnly, editedOnly: showEditedOnly,
                    showHidden: showHiddenFolders, hiddenFolders: library.hiddenFolders, hiddenFiles: library.hiddenFiles,
                    editedPaths: library.editedInAppPaths, captureDates: captureDates, placeLabels: placeLabels,
                    fileSpecs: fileSpecs, galleryCategories: galleryCategories,
                    mediaType: mediaType, fileMediaTypes: fileMediaTypes)
                let results = await Task.detached(priority: .userInitiated) { Self.deepFilter(inputs) }.value
                if Task.isCancelled { return }
                deepResults = results; deepResultsVersion &+= 1
                deepFiltering = false
            }
            // Home: the years across the drive for the Year menu — file dates at once, real capture
            // dates as the pass below brings them in. Off-main: a Calendar read per file adds up.
            .task(id: "deepyears-\(isRoot ? library.indexRevision : 0)-\(captureDates.count)") {
                guard isRoot, !library.index.isEmpty else { return }
                let media = deepMedia, dates = captureDates
                let years = await Task.detached(priority: .utility) { () -> [Int] in
                    let cal = Calendar.current
                    return Array(Set(media.map { cal.component(.year, from: dates[$0.url] ?? $0.modified) })).sorted(by: >)
                }.value
                if Task.isCancelled { return }
                deepYears = years
            }
            // Home: real capture dates for the whole drive, for its Year menu and drive-wide Year filter.
            // Mostly cache hits — the index build prewarms them — so cheap after the first pass.
            .task(id: "deepdates-\(isRoot && (yearFilter != nil || deepYearsRequested))-\(library.indexRevision)-\(library.changeToken)") {
                guard isRoot, yearFilter != nil || deepYearsRequested, !library.index.isEmpty else { return }
                let missing = deepMedia.filter { captureDates[$0.url] == nil }
                guard !missing.isEmpty else { return }
                deepStatus = "Reading capture dates across the drive…"
                defer { deepStatus = nil }
                let dates = await library.captureDates(for: missing)
                if Task.isCancelled { return }
                captureDates.merge(dates) { $1 }
            }
            // Place labels for the Location filter — lazy (the menu opening or an active filter asks
            // for them): a GPS read per file, then one geocode per distinct place.
            .task(id: "places-\(placesNeeded)-\(entries.count)-\(library.changeToken)-\(url.path)-\(isRoot ? library.indexRevision : 0)") {
                guard placesNeeded, !tooManyForPlaces else { return }
                loadingPlaces = true; placeProgress = nil
                if isRoot { deepStatus = "Reading places across the drive…" }
                defer { if isRoot { deepStatus = nil } }
                let labels = await library.placeLabels(in: url, for: isRoot ? deepMedia : entries) { text in
                    Task { @MainActor in placeProgress = text }
                }
                if Task.isCancelled { return }
                placeLabels = labels
                loadingPlaces = false
            }
            // Gallery categories: subfolders holding a pornpics gallery.json (a star's folder of
            // galleries) feed the Categories filter. Folders without one cost a cached miss.
            .task(id: "gallerycats-\(entries.count)-\(library.changeToken)-\(url.path)-\(isRoot ? library.indexRevision : 0)") {
                var scope = entries
                if isRoot, !library.index.isEmpty {
                    // Home looks through every folder on the drive, so Categories can find galleries
                    // wherever they sit (a star's folder is usually two levels down). The index lists
                    // the gallery.json sidecars themselves, so their parents are the gallery folders —
                    // no stat needed; the sidecar's own date keys the categories cache.
                    let folders = library.index.filter { $0.name.lowercased() == "gallery.json" }.map { sidecar in
                        let folder = sidecar.url.deletingLastPathComponent()
                        return Entry(url: folder, name: folder.lastPathComponent, kind: .folder, size: 0, modified: sidecar.modified)
                    }
                    deepGalleryFolders = folders
                    scope = entries + folders
                }
                let cats = await GalleryCategories.load(for: scope)
                if Task.isCancelled { return }
                galleryCategories = cats
                // Drop selections no gallery here carries any more (e.g. after a re-download).
                let known = Set(cats.values.flatMap { $0 })
                if !categoryFilter.isSubset(of: known) { categoryFilter.formIntersection(known) }
            }
        )
    }


    @ViewBuilder private var emptyOverlay: some View {
        // A Reviews folder draws its own centered empty state in `reviewsGrid`.
        if filtered.isEmpty && !isReviews {
            VStack(spacing: 8) {
                if let unreadableReason, loaded {
                    Image(systemName: "folder.badge.questionmark").font(.largeTitle).foregroundStyle(.orange)
                    Text("iOS can’t read this folder").font(.headline)
                    Text(DriveWriter.syncMode == .full
                         ? "This folder’s list of contents is stored more than 2.2 TB into the drive, where iOS’s exFAT driver misreads it (macOS reads it fine). Fix it on the Mac: run mac/relocate_folders.py on the SSD, which moves the list below that point without touching the files. Then eject the drive properly and reconnect."
                         : "iOS couldn’t open this folder. Check the drive on the Mac with Disk Utility ▸ First Aid, then eject it properly and reconnect.")
                        .font(.footnote).foregroundStyle(.secondary)
                        .multilineTextAlignment(.center).padding(.horizontal, 28)
                    Text(unreadableReason).font(.caption2).foregroundStyle(.tertiary)
                        .multilineTextAlignment(.center).padding(.horizontal, 28)
                } else if loadingAges && (ageFilter != nil || Int(submittedQuery.trimmingCharacters(in: .whitespaces)) != nil) {
                    // Only block on ages for an actual age filter / numeric (age) query — a text search must
                    // not get stuck behind the age computation.
                    ProgressView()
                    Text("Calculating ages…").foregroundStyle(.secondary)
                } else if searching {
                    ProgressView()
                    Text("Searching…").foregroundStyle(.secondary)
                } else if !submittedQuery.trimmingCharacters(in: .whitespaces).isEmpty {
                    Image(systemName: "magnifyingglass").font(.largeTitle).foregroundStyle(.secondary)
                    Text("No results").foregroundStyle(.secondary)
                } else if deepFilterActive, deepFiltering || deepStatus != nil {
                    ProgressView()
                    Text(deepStatus ?? "Filtering the whole drive…").foregroundStyle(.secondary)
                } else if loaded {
                    // A folder presented as album-highlight bubbles isn't "empty" — the albums
                    // ARE its content — so no empty-state text or actions (they collided with
                    // the bubble grid).
                    if !showBubbles {
                        Image(systemName: "photo.on.rectangle.angled")
                            .font(.largeTitle).foregroundStyle(.secondary)
                        Text(tsNoLabel ? "Everything here is labeled"
                             : tsLabelMode ? "No items match these labels"
                             : showFavoritesOnly ? "No favorites here yet"
                             : showAIOnly ? "Nothing marked To AI yet"
                             : noTagsFilter ? "Everything here is tagged"
                             : !tagFilters.isEmpty ? (tagFilters.count == 1 ? "Nothing tagged “\(tagFilters.first ?? "")” here"
                                                       : tagMatchAny ? "Nothing here carries any of these tags" : "Nothing here carries all of these tags")
                             : !categoryFilter.isEmpty ? "No galleries have all of these categories"
                             : mediaType != nil ? "No \(mediaType?.title ?? "matches") here"
                             : (advancedActive || typeFilter != .all || formatFilter != .all || yearFilter != nil || ageFilter != nil || locationFilter != nil) ? "No matches for this filter"
                             : "This folder is empty")
                            .foregroundStyle(.secondary)
                        if DriveWriter.syncMode == .full && !tsNoLabel && !tsLabelMode && !showFavoritesOnly && !showAIOnly && !advancedActive && mediaType == nil && tagFilters.isEmpty && !noTagsFilter
                            && yearFilter == nil && locationFilter == nil && typeFilter == .all && formatFilter == .all && ageFilter == nil
                            && categoryFilter.isEmpty && submittedQuery.trimmingCharacters(in: .whitespaces).isEmpty {
                            // A folder stored past 2.2 TB on a big exFAT drive can read as empty with no
                            // error at all — so say what to do if Finder disagrees.
                            Text("Finder shows files here? Run mac/relocate_folders.py on the Mac.")
                                .font(.caption2).foregroundStyle(.tertiary)
                        }
                        // A genuinely empty folder (no filter hiding things) gets the two ways to
                        // fill it, instead of a dead end.
                        if !tsNoLabel && !tsLabelMode && !showFavoritesOnly && !showAIOnly && !showEditedOnly && tagFilters.isEmpty && !noTagsFilter
                            && !advancedActive && mediaType == nil && yearFilter == nil && locationFilter == nil && typeFilter == .all && formatFilter == .all && ageFilter == nil
                            && categoryFilter.isEmpty {
                            HStack(spacing: 12) {
                                Button { showPhotosPicker = true } label: {
                                    Label("Add from Photos", systemImage: "photo.badge.plus")
                                }
                                .buttonStyle(.bordered)
                                Button { showWebBrowser = true } label: {
                                    Label("Web Browser", systemImage: "safari")
                                }
                                .buttonStyle(.bordered)
                            }
                            .padding(.top, 6)
                        }
                    }
                } else {
                    ProgressView()
                }
            }
        }
    }

    // MARK: - Header

    /// Full folder name shown in-content (the inline nav title truncates badly when
    /// crowded by the toolbar + filter chips). Always fully visible above the filters.
    private var header: some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(isRoot ? "Home" : url.lastPathComponent)
                .font(.title3.weight(.semibold))
                .lineLimit(2)
                .fixedSize(horizontal: false, vertical: true)
            Text(headerSubtitle)
                .font(.caption)
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 14)
        .padding(.top, 6)
        .padding(.bottom, 4)
    }

    // MARK: - Instagram highlight bubbles

    /// Instagram profile subfolders, shown as a row of circular bubbles (like the
    /// highlights on a profile) instead of regular grid tiles.
    /// Folders shown as circular bubbles: Instagram profiles/highlights, Facebook
    /// profiles, and any folder turned into an "album highlight".
    private func isBubbleFolder(_ url: URL) -> Bool {
        library.isInstagramFolder(url) || library.isInstagramHighlight(url)
            || library.isAlbumHighlight(url) || library.isFacebookFolder(url)
            || library.isTikTokFolder(url) || library.isOFFolder(url)
    }
    /// Pin rank: a profile's "Stories" highlight first, then the Instagram profile, the
    /// Facebook profile, the TikTok profile, the OF creator, and everything else after.
    private func bubbleRank(_ url: URL) -> Int {
        if library.isInstagramHighlight(url) && url.lastPathComponent == "Stories" { return -1 }
        if library.isInstagramFolder(url) { return 0 }
        if library.isFacebookFolder(url) { return 1 }
        if library.isTikTokFolder(url) { return 2 }
        if library.isOFFolder(url) { return 3 }
        return 4
    }
    private var igBubbles: [Entry] {
        bubblesMemo.value(for: "\(entriesVersion)|\(library.labelsVersion)|\(library.changeToken)|\(showHiddenFolders)") { computeBubbles() }
    }

    private func computeBubbles() -> [Entry] {
        let order = library.bubbleOrder(for: url)
        return entries.filter { $0.isFolder && isBubbleFolder($0.url)
                && (showHiddenFolders || !library.isHiddenFolder($0.url)) }
            .sorted { a, b in
                let ra = bubbleRank(a.url), rb = bubbleRank(b.url)
                if ra != rb { return ra < rb }     // Instagram, then Facebook, pinned
                // Then the user's chosen order (drag to rearrange); unordered ones last, A–Z.
                let ia = order.firstIndex(of: a.url.path) ?? Int.max
                let ib = order.firstIndex(of: b.url.path) ?? Int.max
                if ia != ib { return ia < ib }
                return a.name.localizedStandardCompare(b.name) == .orderedAscending
            }
    }
    private var showBubbles: Bool {
        submittedQuery.trimmingCharacters(in: .whitespaces).isEmpty && !labelMode && !tsLabelMode && ageFilter == nil && !igBubbles.isEmpty
    }
    /// Whether this folder's highlights should wrap into a grid rather than sit in the
    /// horizontal scroller. Only the Home page and the two folders the user asked for — HD/
    /// and Hilary Duff/ — wrap; every other folder keeps the drag-arrangeable row it had.
    private var wrapsBubbles: Bool {
        if isRoot { return true }
        let name = url.lastPathComponent.lowercased()
        return name == "hd" || name == "hilary duff"
    }

    /// Home's highlight folders are the first thing *in* the folder list — at the top of the page when it is at
    /// its top, gone once the list is scrolled down — rather than a band fixed above it.
    private var bubblesScrollWithPage: Bool { showBubbles && wrapsBubbles && isRoot }

    private var instagramBubbleRow: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(alignment: .top, spacing: 14) {
                ForEach(bubbleItems.isEmpty ? igBubbles : bubbleItems) { entry in
                    bubbleCell(entry)
                }
            }
            .padding(.horizontal, 14).padding(.vertical, 8)
        }
        // Keep the live drag list in sync with the persisted order (and any
        // added/removed bubbles), except mid-drag.
        .task(id: igBubbles.map(\.url)) { bubbleItems = igBubbles }
    }

    /// Home-page highlights: sorted A–Z by album name (the Home page ignores the
    /// drag-arranged order the horizontal scroller uses elsewhere).
    private var homeBubbles: [Entry] {
        igBubbles.sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
    }

    /// The Home-only highlights layout: a wrapping grid, max 5 per line. Bubbles are a touch
    /// smaller so five fit a phone's width, and they aren't drag-reorderable here (the order is
    /// alphabetical). It is the head of Home's scrolling list (`grid`), not a fixed band.
    private var albumHighlightGrid: some View {
        let columns = Array(repeating: GridItem(.flexible(), spacing: 4, alignment: .top), count: 5)
        return LazyVGrid(columns: columns, spacing: 12) {
            ForEach(homeBubbles) { entry in
                bubbleCell(entry, diameter: 62, draggable: false)   // 10% larger than the initial 56
            }
        }
        .padding(.horizontal, 10).padding(.vertical, 8)
    }

    /// Album-highlight *folders* (e.g. HD/, Hilary Duff/): the same wrapping A–Z layout as
    /// Home, but with larger bubbles and an adaptive column count so the highlights read big
    /// on a phone (≈4 across) and fill the width on iPad. Not drag-reorderable (order is A–Z).
    ///
    /// Wrapped in a height-bounded `ScrollView` on purpose: these folders can hold hundreds of
    /// album highlights, and a bare `LazyVGrid` in this fixed (non-scrolling) region above the
    /// photo grid isn't actually lazy — it realizes *every* bubble at once, each kicking off a
    /// cover scan (`ensureRandomCover`). That storm of eager cells + I/O is what crashed the app
    /// after browsing into such a folder. Inside a scroll view the grid is truly lazy (only the
    /// visible rows realize), so a big folder stays cheap while still wrapping and scrolling.
    private var largeHighlightGrid: some View {
        let columns = [GridItem(.adaptive(minimum: 86), spacing: 4, alignment: .top)]
        return ScrollView(.vertical, showsIndicators: true) {
            LazyVGrid(columns: columns, spacing: 14) {
                ForEach(homeBubbles) { entry in
                    bubbleCell(entry, diameter: 78, draggable: false)
                }
            }
            .padding(.horizontal, 10).padding(.vertical, 8)
        }
        .frame(maxHeight: 320)   // a few rows visible; scroll for the rest, keeping the photo grid on screen
    }

    /// The highlight folders inside a Reviews folder, A–Z (respecting hidden-folder visibility).
    /// Every subfolder is a highlight; loose files aren't surfaced — a Reviews folder holds only
    /// highlight folders.
    private var reviewHighlights: [Entry] {
        entries.filter { $0.isFolder && (showHiddenFolders || !library.isHiddenFolder($0.url)) }
            .sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
    }

    /// A Reviews folder's whole body: its highlight folders as large bubbles — four per line,
    /// bigger than the standard highlight, wrapping and flowing down the centered grid. No photo
    /// grid, no filters. An empty Reviews folder offers a one-tap way to add a highlight.
    private var reviewsGrid: some View {
        // Size the bubbles to the width so exactly four fit per line (as large as possible without
        // overflowing a narrow phone — well beyond the denser 62/72pt highlight layouts elsewhere),
        // capped so they don't balloon on iPad.
        GeometryReader { geo in
            reviewsScroll(diameter: reviewBubbleDiameter(for: geo.size.width))
        }
    }

    /// Diameter for a Reviews highlight bubble so four fit across `width` (accounting for the row's
    /// spacing, the grid's horizontal padding, and the label being a touch wider than the circle).
    private func reviewBubbleDiameter(for width: CGFloat) -> CGFloat {
        let usable = width - 28 - 36 - 16      // hPadding*2 + interItemSpacing*3 + label slack
        return min(max(usable / 4, 60), 112)
    }

    /// The scrollable centered grid of Reviews highlight bubbles. Rows are chunked into fours and
    /// each is a centered `HStack`, so a partial last row is centered too (a plain `LazyVGrid` would
    /// left-align it) — the "flow down the center" the folder asks for. A `LazyVStack` of rows keeps
    /// it lazy so a big Reviews folder stays cheap.
    private func reviewsScroll(diameter: CGFloat) -> some View {
        let highlights = reviewHighlights
        let rows: [[Entry]] = stride(from: 0, to: highlights.count, by: 4).map {
            Array(highlights[$0 ..< min($0 + 4, highlights.count)])
        }
        // A Reviews folder shows only its highlight subfolders — loose photos/videos in it were simply
        // invisible (and there was no way to turn the layout off), so a folder that inherited the
        // Reviews mark by path, or got photos dropped in, looked empty. Say so and offer the way out.
        let looseFiles = entries.filter { !$0.isFolder }.count
        return ScrollView { VStack(spacing: 0) {
            if looseFiles > 0 {
                VStack(spacing: 8) {
                    Text("\(looseFiles) file\(looseFiles == 1 ? "" : "s") in this folder \(looseFiles == 1 ? "isn’t" : "aren’t") shown in the Reviews layout.")
                        .font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
                    Button { library.setReviewsFolder(false, for: url) } label: {
                        Label("Show as Normal Folder", systemImage: "square.grid.3x3")
                    }
                    .buttonStyle(.bordered)
                }
                .padding(.horizontal, 24).padding(.top, 16)
            }
            Group {
                if highlights.isEmpty {
                    VStack(spacing: 12) {
                        Image(systemName: "star.square.on.square").font(.largeTitle).foregroundStyle(.secondary)
                        Text("No highlight folders yet").foregroundStyle(.secondary)
                        Button { showNewFolder = true } label: {
                            Label("Add Highlight Folder", systemImage: "folder.badge.plus")
                        }
                        .buttonStyle(.bordered)
                    }
                    .frame(maxWidth: .infinity).padding(.top, 60)
                } else {
                    LazyVStack(spacing: 20) {
                        ForEach(rows.indices, id: \.self) { i in
                            HStack(alignment: .top, spacing: 12) {
                                ForEach(rows[i]) { entry in
                                    bubbleCell(entry, diameter: diameter, draggable: false)
                                }
                            }
                        }
                    }
                    .frame(maxWidth: .infinity)      // center each row's bubbles horizontally
                    .padding(.horizontal, 14).padding(.vertical, 16)
                }
            }
        } }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .refreshable { Haptics.light(); await forceRefresh() }
    }

    /// One highlight bubble. Long-press initiates a drag to rearrange (the Instagram
    /// bubble is pinned first, so it isn't draggable and can't be displaced).
    @ViewBuilder private func bubbleCell(_ entry: Entry, diameter: CGFloat = 72, draggable: Bool = true) -> some View {
        let button = Button { tap(entry) } label: { bubble(entry, diameter: diameter) }      // select-aware (toggle vs open)
            .buttonStyle(.plain)
            .contextMenu { if !selecting { contextMenu(for: entry) } }
            // Fill a missing bubble thumbnail (e.g. a highlight/Stories folder) from a random
            // item inside it. ensureRandomCover skips IG/TikTok profile folders (they use the avatar).
            .task(id: entry.url) {
                if library.coverURL(for: entry.url) == nil { await library.ensureRandomCover(for: entry.url) }
            }
        if !draggable || selecting || isPinnedBubble(entry.url) {
            button                                              // Home grid (A–Z), Stories, Instagram + Facebook are pinned
        } else {
            button
                .opacity(draggingBubble == entry ? 0.4 : 1)
                .onDrag { draggingBubble = entry; return NSItemProvider(object: entry.url.path as NSString) }
                .onDrop(of: [UTType.text], delegate: BubbleDropDelegate(
                    item: entry, items: $bubbleItems, dragging: $draggingBubble,
                    isPinned: { isPinnedBubble($0) },
                    onReorder: { library.setBubbleOrder($0.map { $0.url.path }, for: url) }))
        }
    }

    /// Bubbles that stay fixed (not drag-rearrangeable): a profile's "Stories" highlight,
    /// the Instagram profile, and the Facebook profile.
    private func isPinnedBubble(_ url: URL) -> Bool {
        (library.isInstagramHighlight(url) && url.lastPathComponent == "Stories")
            || library.isInstagramFolder(url) || library.isFacebookFolder(url)
            || library.isTikTokFolder(url) || library.isOFFolder(url)
    }

    private func bubble(_ entry: Entry, diameter: CGFloat = 72) -> some View {
        let isSel = selection.contains(entry.url)
        let inner = diameter - 10
        let badgeOffset = diameter / 2 - 14
        return VStack(spacing: 5) {
            ZStack {
                Circle()
                    .strokeBorder(bubbleRing(entry.url), lineWidth: 2.5)
                    .frame(width: diameter, height: diameter)
                bubbleImage(entry).frame(width: inner, height: inner).clipShape(Circle())
                    .overlay { if selecting && !isSel { Circle().fill(.black.opacity(0.4)) } }
                if selecting {
                    Image(systemName: isSel ? "checkmark.circle.fill" : "circle")
                        .font(.body).foregroundStyle(isSel ? library.theme.accentColor : .white)
                        .background(Circle().fill(.black.opacity(0.4)))
                        .offset(x: badgeOffset, y: badgeOffset)
                }
            }
            Text(bubbleLabel(entry))
                .font(.caption2).lineLimit(1).frame(maxWidth: diameter + 4)
        }
        // The ring is only a stroke and a moving (GIF) cover takes no touches: the whole bubble, ring and
        // name, is where a tap lands — never only the line of the ring.
        .contentShape(Rectangle())
    }

    private func bubbleLabel(_ entry: Entry) -> String {
        if let ig = library.instagramInfo(for: entry.url) { return "@\(ig.handle)" }
        if let fb = library.facebookInfo(for: entry.url) { return fb.profileName }
        if let tt = library.tiktokInfo(for: entry.url) { return "@\(tt.handle)" }
        if let of = library.ofInfo(for: entry.url) { return "@\(of.username)" }
        return entry.name
    }

    /// The bubble ring: a blue gradient for a Facebook profile, the Instagram-style
    /// warm gradient otherwise.
    /// Ring color by source: Facebook blue, TikTok cyan→red, else the Instagram gradient.
    private func bubbleRing(_ url: URL) -> AnyShapeStyle {
        if library.isFacebookFolder(url) {
            return AnyShapeStyle(LinearGradient(colors: [Color(red: 0.10, green: 0.46, blue: 0.91),
                                                         Color(red: 0.30, green: 0.62, blue: 0.99)],
                                                startPoint: .topLeading, endPoint: .bottomTrailing))
        }
        if library.isTikTokFolder(url) {
            return AnyShapeStyle(LinearGradient(colors: [Color(red: 0.14, green: 0.96, blue: 0.93),   // #25F4EE
                                                         Color(red: 0.99, green: 0.17, blue: 0.33)],  // #FE2C55
                                                startPoint: .topLeading, endPoint: .bottomTrailing))
        }
        if library.isOFFolder(url) {
            return AnyShapeStyle(LinearGradient(colors: [Color(red: 0.00, green: 0.69, blue: 0.94),   // #00AFF0
                                                         Color(red: 0.00, green: 0.83, blue: 1.00)],
                                                startPoint: .topLeading, endPoint: .bottomTrailing))
        }
        return AnyShapeStyle(LinearGradient(colors: [Color(red: 0.99, green: 0.6, blue: 0.11),
                                                     Color(red: 0.95, green: 0.27, blue: 0.42),
                                                     Color(red: 0.56, green: 0.23, blue: 0.83)],
                                            startPoint: .topLeading, endPoint: .bottomTrailing))
    }

    @ViewBuilder private func bubbleImage(_ entry: Entry) -> some View {
        BubbleCover(coverURL: library.coverURL(for: entry.url))
    }

    /// Toggles a folder's "album highlight" status; seeds its bubble cover from the
    /// first item when it has none.
    private func makeAlbumHighlight(_ entry: Entry) {
        let on = !library.isAlbumHighlight(entry.url)
        library.setAlbumHighlight(on, for: entry.url)
        if on, library.coverURL(for: entry.url) == nil {
            Task { if let cover = await firstFolderThumbnail(entry.url) { library.setCover(cover, for: entry.url) } }
        }
    }

    /// A folder the person may turn into an album highlight (the long-press menu's rule).
    private func canBeAlbumHighlight(_ entry: Entry) -> Bool {
        entry.isFolder && !library.isInstagramFolder(entry.url) && !library.isInstagramHighlight(entry.url)
    }

    /// Selection ▸ More ▸ Turn N Folders into Album Highlights / Remove N from Highlights: every selected
    /// folder at once — one change, one save — each bubble's cover seeded from its first item, one folder at
    /// a time so a slow drive isn't asked for dozens of thumbnails together.
    private func bulkAlbumHighlight(_ entries: [Entry], on: Bool) {
        guard !entries.isEmpty else { return }
        library.setAlbumHighlights(on, for: entries.map(\.url))
        selecting = false; selection.removeAll()
        let n = entries.count
        resultMessage = on ? (n == 1 ? "“\(entries[0].name)” is a highlight." : "\(n) folders are highlights.")
                           : (n == 1 ? "“\(entries[0].name)” is a plain folder again." : "\(n) folders are plain folders again.")
        guard on else { return }
        let uncovered = entries.filter { library.coverURL(for: $0.url) == nil }
        guard !uncovered.isEmpty else { return }
        Task {
            for entry in uncovered {
                if let cover = await firstFolderThumbnail(entry.url) { library.setCover(cover, for: entry.url) }
            }
        }
    }

    private func firstFolderThumbnail(_ dir: URL) async -> UIImage? {
        let files = (try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil, options: [.skipsHiddenFiles])) ?? []
        guard let first = files.filter({ [.image, .video].contains(classify(url: $0, isDirectory: false)) })
            .sorted(by: { $0.lastPathComponent.localizedStandardCompare($1.lastPathComponent) == .orderedAscending })
            .first else { return nil }
        let e = Entry(url: first, name: first.lastPathComponent, kind: classify(url: first, isDirectory: false), size: 0, modified: Date())
        return await Thumbnailer.shared.thumbnail(for: e, size: CGSize(width: 200, height: 200), scale: 2)
    }

    private var headerSubtitle: String {
        if showFavoritesOnly { return "Favorites" }
        if showAIOnly { return "To AI" }
        if showEditedOnly { return "Edited" }
        if noTagsFilter { return "No Tags" }
        if !tagFilters.isEmpty { return (tagFilters.count == 1 ? "Tag: " : "Tags: ") + tagFilters.sorted().joined(separator: tagMatchAny ? " or " : ", ") }
        if let ig = library.instagramInfo(for: url) {
            let f = DateFormatter(); f.dateStyle = .medium; f.timeStyle = .short
            let when = f.string(from: Date(timeIntervalSince1970: ig.lastUpdated))
            return "Last Updated on \(when) · \(ig.photos) Photos and \(ig.videos) Videos"
        }
        if let fb = library.facebookInfo(for: url) {
            let f = DateFormatter(); f.dateStyle = .medium; f.timeStyle = .short
            let when = f.string(from: Date(timeIntervalSince1970: fb.lastUpdated))
            return "Last Updated on \(when) · \(fb.photos) Photos and \(fb.videos) Videos"
        }
        if let of = library.ofInfo(for: url) {
            let f = DateFormatter(); f.dateStyle = .medium; f.timeStyle = .short
            let when = f.string(from: Date(timeIntervalSince1970: of.lastUpdated))
            return "Last Updated on \(when) · \(of.photos) Photos and \(of.videos) Videos"
        }
        let albums = entries.filter { $0.isFolder }.count
        if isRoot || albums > 0 {
            let items = filtered.filter { !$0.isFolder }.count
            let albumPart = "\(albums) album\(albums == 1 ? "" : "s")"
            return items > 0 ? "\(albumPart) · \(items) item\(items == 1 ? "" : "s")" : albumPart
        }
        let n = filtered.count
        return "\(n) item\(n == 1 ? "" : "s")"
    }

    // MARK: - Filter bar

    private var filterBar: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            GlassGroup {
            HStack(spacing: 10) {
                if !submittedQuery.trimmingCharacters(in: .whitespaces).isEmpty {
                    // The navigation bar gives way to the search field during a search, taking the Select
                    // button with it — so the results get their own, with All/None alongside.
                    Button {
                        if selecting { selecting = false; selection.removeAll() } else { selecting = true }
                    } label: {
                        chip(selecting ? "Done" : "Select")
                            .foregroundStyle(selecting ? library.theme.accentColor : Color.primary)
                    }
                    if selecting {
                        Button { toggleAll() } label: { chip(selection.count == selectableEntries.count ? "None" : "All") }
                    }
                }
                Button {
                    showFavoritesOnly.toggle()
                    if showFavoritesOnly { showAIOnly = false; showEditedOnly = false; tsLabelFilter.removeAll(); tsNoLabel = false; tagFilters.removeAll(); noTagsFilter = false }
                } label: {
                    HStack(spacing: 4) {
                        Image(systemName: showFavoritesOnly ? "heart.fill" : "heart")
                        Text("Favorites").font(.subheadline.weight(.medium))
                    }
                    .padding(.horizontal, 12).padding(.vertical, 6)
                    .glassSurface(Capsule(), interactive: true, fallback: AnyShapeStyle(.thinMaterial))
                    .foregroundStyle(showFavoritesOnly ? Color.red : Color.primary)
                }

                Menu {
                    ForEach(TypeFilter.allCases) { type in
                        Button { typeFilter = type } label: { check(type.rawValue, typeFilter == type) }
                    }
                } label: {
                    chip("Type: \(typeFilter.rawValue)")
                        .foregroundStyle(typeFilter != .all ? library.theme.accentColor : Color.primary)
                }

                Menu {
                    ForEach(FormatFilter.allCases) { fmt in
                        Button { formatFilter = fmt } label: { check(fmt.rawValue, formatFilter == fmt) }
                    }
                } label: {
                    chip("Format: \(formatFilter.rawValue)")
                        .foregroundStyle(formatFilter != .all ? library.theme.accentColor : Color.primary)
                }

                // Sort lives here, not in the toolbar: on a phone the toolbar overflowed it into "…".
                Menu {
                    ForEach(SortKey.allCases) { key in
                        // Age sorting only where a birthday is in context; "Most liked" only in TikTok folders;
                        // "Most reactions" only in a SimpCity download folder (or while it's the sort).
                        if (!key.isAge || library.hasBirthdayContext(url)) && (!key.isLikes || library.isTikTokFolder(url))
                            && (!key.isReactions || hasSimpCityRecord || library.sort == key) {
                            Button { library.sort = key } label: { check(key.rawValue, key == library.sort) }
                        }
                    }
                    // This folder's own: its videos ahead of its photos (remembered for the folder, and
                    // shared with Photo Browser for Mac — `FolderOptions`).
                    Divider()
                    Button { library.setVideosAtTop(!library.videosAtTop(in: url), in: url) } label: {
                        check("Videos at the Top", library.videosAtTop(in: url))
                    }
                } label: {
                    chip("Sort: \(library.sort.rawValue)" + (library.videosAtTop(in: url) ? " · Videos first" : ""))
                }

                if !labelMode {
                    Menu {
                        Button { yearFilter = nil } label: { check("All Years", yearFilter == nil) }
                            .onAppear { if isRoot { deepYearsRequested = true } }     // the menu opened: Home needs every file's year
                        ForEach(availableYears, id: \.self) { year in
                            Button { yearFilter = year } label: { check(String(year), yearFilter == year) }
                        }
                    } label: {
                        chip("Year: \(yearFilter.map(String.init) ?? "All")")
                            .foregroundStyle(yearFilter != nil ? library.theme.accentColor : Color.primary)
                    }

                    // The Photos app's Media Types, each told from what the camera wrote into the file.
                    Menu {
                        Button { mediaType = nil } label: { check("All", mediaType == nil) }
                        Divider()
                        ForEach(MediaType.allCases) { type in
                            Button { mediaType = type } label: {
                                Label(type.title, systemImage: mediaType == type ? "checkmark" : type.symbol)
                            }
                        }
                    } label: {
                        chip("Media Type: \(mediaType?.title ?? "All")")
                            .foregroundStyle(mediaType != nil ? library.theme.accentColor : Color.primary)
                    }
                }

                Button {
                    showAIOnly.toggle()
                    if showAIOnly { showFavoritesOnly = false; showEditedOnly = false; tsLabelFilter.removeAll(); tsNoLabel = false; tagFilters.removeAll(); noTagsFilter = false }
                } label: {
                    HStack(spacing: 4) {
                        Image(systemName: "sparkles")
                        Text("To AI").font(.subheadline.weight(.medium))
                    }
                    .padding(.horizontal, 12).padding(.vertical, 6)
                    .glassSurface(Capsule(), interactive: true, fallback: AnyShapeStyle(.thinMaterial))
                    .foregroundStyle(showAIOnly ? Color.yellow : Color.primary)
                }

                Button {
                    showEditedOnly.toggle()
                    if showEditedOnly {
                        showFavoritesOnly = false; showAIOnly = false
                        tsLabelFilter.removeAll(); tsNoLabel = false; ageFilter = nil; tagFilters.removeAll(); noTagsFilter = false
                    }
                } label: {
                    HStack(spacing: 4) {
                        Image(systemName: "wand.and.stars")
                        Text("Edited").font(.subheadline.weight(.medium))
                    }
                    .padding(.horizontal, 12).padding(.vertical, 6)
                    .glassSurface(Capsule(), interactive: true, fallback: AnyShapeStyle(.thinMaterial))
                    .foregroundStyle(showEditedOnly ? library.theme.accentColor : Color.primary)
                }

                if hasCustomLabels {
                    Menu {
                        Button { toggleTSNoLabel() } label: { check("No Label", tsNoLabel) }
                        Divider()
                        ForEach(currentLabelSet, id: \.self) { name in
                            Button { toggleTSLabelFilter(name) } label: { check(name, tsLabelFilter.contains(name)) }
                        }
                        if tsLabelMode {
                            Divider()
                            Button(role: .destructive) { tsLabelFilter.removeAll(); tsNoLabel = false } label: {
                                Label("Clear", systemImage: "xmark.circle")
                            }
                        }
                    } label: {
                        chip(tsNoLabel ? "No Label" : tsLabelFilter.isEmpty ? "Labels" : "Labels (\(tsLabelFilter.count))")
                            .foregroundStyle(tsLabelMode ? library.theme.accentColor : Color.primary)
                    }
                }

                if labelMode {
                    Menu {
                        ForEach(LabelKind.allCases) { kind in
                            Button { labelKind = kind } label: { check(kind.rawValue, labelKind == kind) }
                        }
                    } label: { chip("Show: \(labelKind.rawValue)") }
                } else {
                    if library.hasBirthdayContext(url) {
                        Menu {
                            // Opening this menu is what triggers the lazy age pass.
                            Button { ageFilter = nil } label: { check("All Ages", ageFilter == nil) }
                                .onAppear { agesRequested = true }
                            if loadingAges && availableAges.isEmpty {
                                Text("Calculating ages…")
                            }
                            ForEach(availableAges, id: \.self) { age in
                                Button { ageFilter = age } label: { check("Age \(age)", ageFilter == age) }
                            }
                        } label: {
                            chip("Age: \(ageFilter.map { "\($0)" } ?? "All")")
                                .foregroundStyle(ageFilter != nil ? library.theme.accentColor : Color.primary)
                        }
                    }

                    if !galleryCategories.isEmpty {
                        Menu {
                            if !categoryFilter.isEmpty {
                                Button(role: .destructive) { categoryFilter.removeAll() } label: {
                                    Label("Clear Categories", systemImage: "xmark.circle")
                                }
                                Divider()
                            }
                            ForEach(categoryOptions) { option in
                                Button { toggleCategory(option.name) } label: {
                                    check("\(option.name) (\(option.count))", categoryFilter.contains(option.name))
                                }
                            }
                        } label: {
                            chip(categoryFilter.isEmpty ? "Categories"
                                 : categoryFilter.count == 1 ? categoryFilter.first!
                                 : "Categories (\(categoryFilter.count))")
                                .foregroundStyle(categoryFilter.isEmpty ? Color.primary : library.theme.accentColor)
                        }
                    }

                    Menu {
                        // Opening the menu is what triggers the lazy place pass.
                        Button { locationFilter = nil } label: { check("All Locations", locationFilter == nil) }
                            .onAppear { placesRequested = true }
                        if tooManyForPlaces {
                            Text("Too many items here — open a subfolder")
                        } else if loadingPlaces {
                            Text(placeProgress ?? "Reading locations…")
                        } else if placesRequested && locationOptions.isEmpty {
                            Text("No locations in this folder")
                        }
                        ForEach(locationOptions) { option in
                            Button { locationFilter = option.label } label: {
                                check("\(option.label.isEmpty ? "No Location" : option.label) (\(option.count))",
                                      locationFilter == option.label)
                            }
                        }
                    } label: {
                        chip("Location: \(locationFilter.map { $0.isEmpty ? "None" : $0 } ?? "All")")
                            .foregroundStyle(locationFilter != nil ? library.theme.accentColor : Color.primary)
                    }

                    if !tagOptions.isEmpty || !tagFilters.isEmpty || noTagsFilter || !library.tags.isEmpty {
                        // Several tags can be on at once: a file must carry all of them, or — Match any — at
                        // least one. In All mode the counts say what each further tag would narrow the
                        // selection to; in Any mode, what it would add. "No Tags" is the rest.
                        Menu {
                            if !tagFilters.isEmpty || noTagsFilter {
                                Button(role: .destructive) { tagFilters.removeAll(); noTagsFilter = false } label: {
                                    Label("Clear Tags", systemImage: "xmark.circle")
                                }
                                Divider()
                            }
                            if !tagFilters.isEmpty {
                                Picker("Match", selection: $tagMatchAny) {
                                    Text("Match all of these tags").tag(false)
                                    Text("Match any of these tags").tag(true)
                                }
                                Divider()
                            }
                            Button { toggleNoTags() } label: { check("No Tags", noTagsFilter) }
                            if !tagOptions.isEmpty { Divider() }
                            ForEach(tagOptions) { t in
                                Button { toggleTag(t.tag) } label: {
                                    check("\(t.tag) (\(t.count))", hasTagFilter(t.tag))
                                }
                            }
                        } label: {
                            chip(noTagsFilter ? "No Tags"
                                 : tagFilters.isEmpty ? "Tags"
                                 : tagFilters.count == 1 ? "Tag: \(tagFilters.first ?? "")"
                                 : "Tags: \(tagFilters.count)\(tagMatchAny ? " (any)" : "")")
                                .foregroundStyle(!tagFilters.isEmpty || noTagsFilter ? library.theme.accentColor : Color.primary)
                        }
                    }

                    // One tap back to an unfiltered view once any menu-driven filter is active.
                    if yearFilter != nil || locationFilter != nil || typeFilter != .all || formatFilter != .all || ageFilter != nil
                        || advancedActive || mediaType != nil || !categoryFilter.isEmpty || !tagFilters.isEmpty || noTagsFilter {
                        Button {
                            yearFilter = nil; locationFilter = nil; typeFilter = .all; formatFilter = .all; ageFilter = nil; tagFilters.removeAll(); noTagsFilter = false
                            videoRes = .all; imageRes = .all; hdrOnly = false; categoryFilter.removeAll(); mediaType = nil
                        } label: {
                            HStack(spacing: 4) {
                                Image(systemName: "xmark.circle.fill")
                                Text("Clear").font(.subheadline.weight(.medium))
                            }
                            .padding(.horizontal, 12).padding(.vertical, 6)
                            .glassSurface(Capsule(), interactive: true, fallback: AnyShapeStyle(.thinMaterial))
                            .foregroundStyle(library.theme.accentColor)
                        }
                    }
                }

                Spacer()
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 6)
            }
        }
    }

    /// Adds one tag to every target item (the "Add Tag…" prompt); one save for the batch. Folders get
    /// it themselves, and are asked about the items inside (`changeTag`).
    private func bulkAddTag(_ raw: String) {
        let tag = Library.normalizedTag(raw)
        let targets = tagTargetEntries
        bulkTagDraft = ""; tagTargets = nil
        guard !tag.isEmpty else { return }
        changeTag(tag, on: targets, remove: false)
    }

    /// The Tags submenu, for one item (long-press) or the selection: "Add Tag…" first, then every tag
    /// in use, alphabetically, checked when all the targets carry it — tap adds it to all, or takes it
    /// off all when they all have it already. Folders carry tags of their own (FolderTags.swift).
    /// `.menuOrder(.fixed)` keeps "Add Tag…" on top even when the menu opens upward from the selection bar.
    @ViewBuilder private func tagMenu(for entries: [Entry]) -> some View {
        let urls = entries.map(\.url)
        Menu {
            Button {
                bulkTagDraft = ""; tagTargets = entries
                // Defer so the Menu's dismissal doesn't swallow the alert (constraint #4).
                DispatchQueue.main.async { showBulkTag = true }
            } label: { Label("Add Tag…", systemImage: "plus") }
            if !tagNames.isEmpty {
                Divider()
                ForEach(tagNames, id: \.self) { tag in
                    Button { toggleTag(tag, on: entries) } label: {
                        check(tag, !urls.isEmpty && urls.allSatisfy { library.hasTag(tag, $0) })
                    }
                }
            }
        } label: { Label("Tags", systemImage: "number") }
        .menuOrder(.fixed)
    }

    /// Every tag in use, for the Tags menus — worked out once per tag change. SwiftUI builds a tile's
    /// long-press menu each time it builds the tile, so `library.allTags` there (a pass over every
    /// tagged file, twice) ran for every tile that scrolled into view.
    private var tagNames: [String] {
        tagNamesMemo.value(for: "\(library.labelsVersion)") { library.allTags }
    }

    /// The items the "Add Tag…" prompt applies to: a long-pressed item, else the selection.
    private var tagTargetEntries: [Entry] { tagTargets ?? selectedEntries() }

    /// "Not Harper…" — only for files that are all in one person's folder (a roster player's, or a
    /// folder named for a two-word tag): they aren't her. Asked first (`NotHerQuestion`), then they go
    /// to Recently Deleted, her tag comes off them and their copies, and they're remembered
    /// (`Library.notHer`, `Refusals.swift` — shared with Photo Browser for Mac).
    @ViewBuilder private func notHerButton(for entries: [Entry]) -> some View {
        if let person = library.refusalPerson(for: entries) {
            Button(role: .destructive) {
                // (from a menu: put the question a moment later, or the menu's closing swallows it)
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) {
                    notHerQuestion = NotHerQuestion(person: person, entries: entries)
                }
            } label: {
                Label("Not \(person.first)…", systemImage: "person.fill.xmark")
            }
        }
    }

    /// A tag row in `tagMenu`: adds the tag to every target, or removes it from all of them when they
    /// already all carry it.
    private func toggleTag(_ tag: String, on entries: [Entry]) {
        guard !entries.isEmpty else { return }
        changeTag(tag, on: entries, remove: entries.allSatisfy { library.hasTag(tag, $0.url) })
    }

    /// Puts `tag` on the items (or takes it off). With folders among them, first asks whether the items
    /// inside change too — unless none of those would (`Library.folderTagQuestion`).
    private func changeTag(_ tag: String, on entries: [Entry], remove: Bool) {
        let targets = entries.map(\.url)
        let folders = entries.filter(\.isFolder).map(\.url)
        guard !folders.isEmpty else {
            resultMessage = library.applyTag(tag, remove: remove, targets: targets)
            return
        }
        Task {
            guard let q = await library.folderTagQuestion(tag, remove: remove, targets: targets, folders: folders) else {
                resultMessage = library.applyTag(tag, remove: remove, targets: targets)
                return
            }
            try? await Task.sleep(for: .milliseconds(350))     // let a menu or the Add Tag alert finish closing
            folderTagQuestion = q
        }
    }

    /// Tags under this folder and its subfolders, with counts (recomputed as `library.tags` changes);
    /// with tags already selected, the counts are within that selection.
    private var tagOptions: [Library.TagCount] {
        tagsMemo.value(for: "\(library.labelsVersion)|\(tagFilters.sorted())|\(tagMatchAny)") {
            // Any mode: each tag's own count (what choosing it adds); All mode: counts within the selection.
            tagMatchAny ? library.tagCounts(under: url) : library.tagCounts(under: url, having: tagFilters)
        }
    }

    private func hasTagFilter(_ tag: String) -> Bool {
        tagFilters.contains { $0.caseInsensitiveCompare(tag) == .orderedSame }
    }

    /// Tags are a mode like Favorites: they show tagged files from the whole subtree, so the other
    /// modes step aside. Tapping a tag adds it to (or takes it out of) the selection.
    private func toggleTag(_ tag: String) {
        if let existing = tagFilters.first(where: { $0.caseInsensitiveCompare(tag) == .orderedSame }) {
            tagFilters.remove(existing)
        } else {
            tagFilters.insert(tag)
        }
        guard !tagFilters.isEmpty else { return }
        noTagsFilter = false
        showFavoritesOnly = false; showAIOnly = false; showEditedOnly = false
        tsLabelFilter.removeAll(); tsNoLabel = false; ageFilter = nil
    }

    /// "No Tags": every photo and video under this folder that has no tag yet — the ones still to
    /// do. A mode like the others, so they step aside.
    private func toggleNoTags() {
        noTagsFilter.toggle()
        guard noTagsFilter else { return }
        tagFilters.removeAll()
        showFavoritesOnly = false; showAIOnly = false; showEditedOnly = false
        tsLabelFilter.removeAll(); tsNoLabel = false; ageFilter = nil
    }

    private func chip(_ text: String) -> some View {
        HStack(spacing: 4) {
            Text(text).font(library.theme.font(.subheadline, weight: .medium))
            Image(systemName: "chevron.down").font(.caption2)
        }
        .padding(.horizontal, 12).padding(.vertical, 6)
        .glassSurface(Capsule(), interactive: true, fallback: AnyShapeStyle(.thinMaterial))
    }

    @ViewBuilder private func check(_ title: String, _ on: Bool) -> some View {
        if on { Label(title, systemImage: "checkmark") } else { Text(title) }
    }

    // MARK: - Toolbar

    /// The folders kept on this iPhone that this screen is part of — what its Sync Now bar brings into step: on the
    /// drive, the kept folder this is (or is inside); in the iPhone's Local Folders, the same — or, at their top,
    /// every one.
    private var syncPairs: [LocalSync.Pair] {
        guard !library.localPairs.isEmpty, !library.pureTransferMode, let root = library.rootURL,
              let rel = FolderLinks.relative(url, root: root) else { return [] }
        if rel.isEmpty { return library.isLocalRoot ? library.localPairs : [] }
        return library.localPairs.filter { rel == $0.relative || rel.hasPrefix($0.relative + "/") }
    }

    @ToolbarContentBuilder
    private var toolbar: some ToolbarContent {
        ToolbarItem(placement: .topBarLeading) {
            if selecting {
                Button("Done") { selecting = false; selection.removeAll() }
            } else {
                Button("Select") { selecting = true }.disabled(entries.isEmpty)
            }
        }
        ToolbarItemGroup(placement: .topBarTrailing) {
            if selecting {
                Button(selection.count == selectableEntries.count ? "None" : "All") { toggleAll() }
            } else {
                // Always visible so the browser is one tap away, not buried in the "…" menu.
                // The icon is intentionally static: FolderView doesn't observe WebController,
                // so a hasSession-dependent icon would go stale. (Not in Pure File Transfer.)
                if !library.pureTransferMode {
                    Button { showWebBrowser = true } label: { Image(systemName: "safari") }
                        .accessibilityLabel("Browser")
                }
                if !isRoot {
                    Button { library.goHome() } label: { Image(systemName: "house") }
                }
                if !labelMode {
                    filterMenu
                }
                Menu {
                    // Grouped into titled sections so the ~20 items scan as four short lists
                    // instead of one long one. Sections don't change what builds when the menu
                    // opens — the heavy lists still live in the lazy submenus below.
                    Section("This Folder") {
                        Button { playSlideshow() } label: { Label("Play Slideshow", systemImage: "play.rectangle") }
                            .disabled(!hasViewableMedia)
                        Button { showNewFolder = true } label: { Label("New Folder", systemImage: "folder.badge.plus") }
                        Button { showNewReviewsFolder = true } label: {
                            Label("Create Reviews Folder", systemImage: "star.square.on.square")
                        }
                        if !library.pureTransferMode {
                            Button { showTextMessages = true } label: {
                                Label("Import Your Text Messages", systemImage: "message")
                            }
                        }
                        Toggle(isOn: $showHiddenFolders) { Label("Show Hidden Items", systemImage: "eye.slash") }
                        Button { Task { await forceRefresh() } } label: {
                            Label("Force Refresh from Drive", systemImage: "arrow.clockwise.circle")
                        }
                        Button { library.setReviewsFolder(!isReviews, for: url) } label: {
                            isReviews ? Label("Show as Normal Folder", systemImage: "square.grid.3x3")
                                      : Label("Show as Reviews Folder", systemImage: "star.square.on.square")
                        }
                        Button {
                            if case .rerun = cleanupAction { library.resetCleanup(url) }   // fresh pass over what's left
                            showCleanup = true
                        } label: {
                            Label(cleanupAction.title, systemImage: "wand.and.sparkles")
                        }
                        .disabled(!hasViewableMedia)
                        Button {
                            if case .rerun = cleanupAction { library.resetCleanup(url) }   // fresh random pass
                            showRandomCleanup = true
                        } label: {
                            Label("Randomized Clean Up", systemImage: "shuffle")
                        }
                        .disabled(!hasViewableMedia)
                    }
                    Section("Add Media") {
                        Button { photosLibraryMoves = true; showPhotosLibrary = true } label: {
                            Label("Add from iOS Album…", systemImage: "photo.badge.arrow.down")
                        }
                        Button { photosLibraryMoves = false; showPhotosLibrary = true } label: { Label("Photos Library", systemImage: "photo.stack") }
                        // Pure File Transfer: the downloaders and the AI tools are not offered at all —
                        // moving files from the phone to the drive is the whole job.
                        if !library.pureTransferMode {
                        // Grouped into a submenu so the parent "…" menu doesn't build all ~16 of these
                        // eagerly on every open (that was the 1–2s stall). SwiftUI builds submenu content
                        // lazily, only when this item is opened.
                        Menu {
                            Button { showMegaImport = true } label: {
                                Label("Add from MEGA…", systemImage: "arrow.down.circle")
                            }
                            Button { showLinkDownload = true } label: {
                                Label("Download from a Link…", systemImage: "link.badge.plus")
                            }
                            Button { showSimpCity = true } label: {
                                Label("Download from SimpCity…", systemImage: "text.bubble")
                            }
                            Button { showSimpCityThreads = true } label: {
                                Label("SimpCity Threads…", systemImage: "list.bullet.rectangle")
                            }
                            Button { showGoogleDrive = true } label: {
                                Label("Download from Google Drive…", systemImage: "arrow.down.doc")
                            }
                            Button { igForceFull = false; showInstagram = true } label: {
                                Label(library.isInstagramFolder(url) ? "Get New Instagram Posts" : "Download Instagram Profile…",
                                      systemImage: library.isInstagramFolder(url) ? "arrow.triangle.2.circlepath" : "camera")
                            }
                            if library.isInstagramFolder(url) {
                                Button { igForceFull = true; showInstagram = true } label: {
                                    Label("Re-download Entire Profile", systemImage: "arrow.clockwise.circle")
                                }
                            }
                            if isRoot && !library.instagramFolders.isEmpty {
                                Button { showAllStories = true } label: {
                                    Label("Get All New Instagram Stories", systemImage: "sparkles.rectangle.stack")
                                }
                            }
                            if isRoot {
                                Button { showBulkInstagram = true } label: {
                                    Label("Bulk Download Instagram Profiles…", systemImage: "person.3.sequence")
                                }
                            }
                            Button { showFacebook = true } label: {
                                Label(library.isFacebookFolder(url) ? "Get New Facebook Photos" : "Download Facebook Profile…",
                                      systemImage: library.isFacebookFolder(url) ? "arrow.triangle.2.circlepath" : "person.2.fill")
                            }
                            Button { showOF = true } label: {
                                Label(library.isOFFolder(url) ? "Get New OF Posts" : "Download OF Profile…",
                                      systemImage: library.isOFFolder(url) ? "arrow.triangle.2.circlepath" : "lock.circle")
                            }
                            Button { showTikTok = true } label: {
                                Label(library.lastTikTokHandle(for: url) != nil || library.isTikTokFolder(url)
                                      ? "Get New TikTok Videos" : "Download TikTok Profile…",
                                      systemImage: "music.note")
                            }
                            Button { showVSCO = true } label: {
                                Label(library.isVSCOFolder(url) || library.lastVSCOUsername(for: url) != nil
                                      ? "Get New VSCO Photos" : "Download VSCO Profile…",
                                      systemImage: "camera.aperture")
                            }
                            Button { showYouTube = true } label: {
                                Label("Download YouTube Video Here…", systemImage: "play.rectangle.fill")
                            }
                            Button { showWebBrowser = true } label: {
                                Label("Browse the Web & Download Video…", systemImage: "safari")
                            }
                            Button { showTaylorBrowser = true } label: {
                                Label("Browse taylorpictures.net…", systemImage: "globe")
                            }
                            Button { showAccessKardashian = true } label: {
                                Label("Download from accessKardashian…", systemImage: "person.2.crop.square.stack.fill")
                            }
                            Button { showTaylorCrossRef = true } label: {
                                Label("Cross-Reference with taylorpictures.net…", systemImage: "calendar.badge.exclamationmark")
                            }
                        } label: {
                            Label("Download from the Web…", systemImage: "arrow.down.circle")
                        }
                        Button { showAICreate = true } label: {
                            Label("Create with AI…", systemImage: "wand.and.stars.inverse")
                        }
                        Button { showAstriaBrowser = true } label: {
                            Label("Astria.ai Browser…", systemImage: "photo.stack")
                        }
                        Button { showCreateTune = true } label: {
                            Label("Create AI Tune…", systemImage: "person.crop.rectangle.badge.plus")
                        }
                        }   // !pureTransferMode
                    }
                    Section {
                        // A lazy submenu like "Download from the Web…" above: these are rarely
                        // used, and SwiftUI builds a toolbar menu's TOP-LEVEL content eagerly
                        // (every toolbar render + every open) — submenu content only when the
                        // item is opened. Trimming the parent menu is what shrinks the hitch.
                        Menu {
                            Button { pickFolder(.transfer) } label: {
                                Label("Move Here from Another Drive…", systemImage: "externaldrive.badge.minus")
                            }
                            Button { pickFolder(.photosBackup) } label: {
                                Label("Import from Mac Photos Backup…", systemImage: "photo.on.rectangle.angled")
                            }
                            Button { pickFolder(.relink) } label: {
                                Label("Re-link Favorites from a Drive…", systemImage: "link")
                            }
                            Button { pickFolder(.backupMetadata) } label: {
                                Label("Copy Metadata to Backup Drive…", systemImage: "externaldrive.badge.checkmark")
                            }
                            // Folders kept on the iPhone itself, for when no drive is plugged in.
                            if !isRoot && !library.isLocalRoot { localSyncButtons(for: url) }
                            if !isRoot { desyncButton(for: url) }
                            Button { showLocalFolders = true } label: {
                                Label("Local Folders…", systemImage: "iphone")
                            }
                            if library.isLocalRoot {
                                Button { _ = library.reopenDrive() } label: {
                                    Label("Reopen the Drive", systemImage: "externaldrive.badge.checkmark")
                                }
                            }
                            if isRoot {
                                Button { pickFolder(.open) } label: { Label("Open Folder…", systemImage: "externaldrive") }
                                Button { showEject = true } label: {
                                    Label("Prepare Drive for Removal…", systemImage: "eject")
                                }
                            }
                        } label: {
                            Label("Drives & Backup…", systemImage: "externaldrive")
                        }
                    }
                    Section("Library") {
                        if !library.pureTransferMode {
                            Button { showPeople = true } label: { Label("People", systemImage: "person.2.crop.square.stack") }
                            Button { showPlaces = true } label: { Label("Places", systemImage: "map") }
                            Button { showMemories = true } label: { Label("On This Day", systemImage: "calendar") }
                            Button { showVideoProjects = true } label: { Label("Video Projects", systemImage: "film.stack") }
                        }
                        Button { showTrash = true } label: {
                            Label(library.trash.isEmpty ? "Recently Deleted" : "Recently Deleted (\(library.trash.count))",
                                  systemImage: "trash")
                        }
                        // Less-used maintenance tools stay in a submenu — same reason as above:
                        // keep the parent menu cheap to build so it opens instantly.
                        Menu {
                            if !library.pureTransferMode {
                                if library.thumbnailCacheRunning {
                                    Button(role: .destructive) { library.stopThumbnailCaching() } label: {
                                        Label("Stop Caching Process", systemImage: "stop.circle")
                                    }
                                } else {
                                    Button { library.startThumbnailCaching() } label: {
                                        Label("Cache All Thumbnails", systemImage: "square.grid.3x3.square")
                                    }
                                }
                            }
                            Button { showDuplicates = true } label: { Label("Find Duplicates", systemImage: "doc.on.doc") }
                            Button { showPNGMatches = true } label: { Label("Compare PNGs", systemImage: "photo.on.rectangle") }
                            Button { confirmFixDates = true } label: { Label("Restore Capture Dates", systemImage: "clock.arrow.circlepath") }
                            if !library.pureTransferMode {
                                Button { runTextIndex() } label: { Label("Index Text in Photos", systemImage: "text.viewfinder") }
                                Button { runLocationIndex() } label: { Label("Index Locations", systemImage: "location.viewfinder") }
                            }
                            Button { confirmPhoneCheck = true } label: { Label("Check if on iPhone", systemImage: "iphone") }
                                .disabled(!hasViewableMedia)
                        } label: {
                            Label("Maintenance…", systemImage: "wrench.and.screwdriver")
                        }
                        Button { showSettings = true } label: { Label("Settings", systemImage: "gearshape") }
                    }
                } label: {
                    Image(systemName: "ellipsis.circle")
                }
            }
        }
    }

    /// Resolution / HDR filter menu (videos, images, and HDR — combinable).
    private var filterMenu: some View {
        Menu {
            Menu("Video Resolution") {
                ForEach(VideoRes.allCases) { r in
                    Button { videoRes = r } label: { check(r.rawValue, videoRes == r) }
                }
            }
            Menu("Image Resolution") {
                ForEach(ImageRes.allCases) { r in
                    Button { imageRes = r } label: { check(r.rawValue, imageRes == r) }
                }
            }
            Button { hdrOnly.toggle() } label: { check("HDR", hdrOnly) }
            if advancedActive {
                Divider()
                Button(role: .destructive) {
                    videoRes = .all; imageRes = .all; hdrOnly = false
                } label: { Label("Clear Filters", systemImage: "xmark.circle") }
            }
        } label: {
            Image(systemName: advancedActive ? "line.3.horizontal.decrease.circle.fill"
                                             : "line.3.horizontal.decrease.circle")
        }
    }

    // MARK: - Zip / unzip

    /// Zip the given items into a new `.zip` in the current folder — a single item becomes
    /// "<name>.zip", several become "Archive.zip". Contents are copied byte-for-byte, so any
    /// embedded EXIF/metadata is preserved exactly. The originals are left untouched.
    /// Queues one or more videos for audio extraction and prompts for the output name. The
    /// default name is the single video's base name, or "Audio" for a multi-select stitch.
    private func startAudioExtract(_ videos: [Entry]) {
        let sources = videos.filter { $0.kind == .video }.map(\.url)
        guard !sources.isEmpty else { resultMessage = "Select one or more videos to extract audio from."; return }
        audioExtractSources = sources
        audioExtractName = sources.count == 1
            ? sources[0].deletingPathExtension().lastPathComponent
            : "Audio"
        // Defer so the presenting menu / context menu dismissal doesn't swallow the alert (constraint #4).
        DispatchQueue.main.async { showAudioExtractPrompt = true }
    }

    /// Extracts (and, for multiple, stitches) the queued videos' audio into one `.m4a` in this
    /// folder, then shows a transient result. Mirrors `compress`'s background-task pattern.
    private func runAudioExtract() {
        let sources = audioExtractSources
        let name = audioExtractName
        audioExtractSources = []
        guard !sources.isEmpty else { return }
        selecting = false; selection.removeAll()
        let folder = url
        editLabel = "Extracting audio…"; editProcessing = true; editProgress = 0
        let bg = BackgroundTaskHolder(); bg.begin(name: "Extract Audio")
        Task {
            let outcome = await FileActions.extractAudio(from: sources, to: folder, name: name)
            editProgress = 1; editProcessing = false; bg.end()
            if let dest = outcome.url {
                resultMessage = "Saved “\(dest.lastPathComponent)”."
                library.contentDidChange(under: folder)
                await reload()
            } else {
                fail("Couldn’t Extract the Audio", outcome.error ?? "The audio couldn’t be written to the drive.")
            }
        }
    }

    private func compress(_ entries: [Entry]) {
        let items = entries.map(\.url)
        guard !items.isEmpty else { resultMessage = "Select one or more items to compress."; return }
        selecting = false; selection.removeAll()
        let folder = url
        let single = items.count == 1
        let baseName = single ? items[0].deletingPathExtension().lastPathComponent : "Archive"
        editLabel = "Compressing…"; editProcessing = true; editProgress = 0
        let bg = BackgroundTaskHolder(); bg.begin(name: "Compress")
        Task {
            let outcome: (url: URL?, error: String?) = await Task.detached { () -> (URL?, String?) in
                let fm = FileManager.default
                var d = folder.appendingPathComponent("\(baseName).zip")
                var n = 1
                while fm.fileExists(atPath: d.path) { d = folder.appendingPathComponent("\(baseName) \(n).zip"); n += 1 }
                do {
                    if single { try Archiver.zip(items[0], to: d) }
                    else { try Archiver.zip(items: items, to: d, stagingName: baseName) }
                    return (d, nil)
                } catch { return (nil, error.localizedDescription) }
            }.value
            editProgress = 1; editProcessing = false; bg.end()
            if let dest = outcome.url {
                resultMessage = "Created “\(dest.lastPathComponent)”."
                library.contentDidChange(under: folder)
                await reload()
            } else {
                fail("Couldn’t Create the Zip", outcome.error ?? "The archive couldn’t be written to the drive.")
            }
        }
    }

    /// Extract a `.zip` into a new subfolder of the current folder. Files are written verbatim
    /// (EXIF kept) and each gets its archived modification date back. A Finder-zipped folder (or a
    /// `.pbgallery`) carries its folder at the top level; that level is dropped so the result is
    /// `Name/…`, not `Name/Name/…`.
    private func extractZip(_ entry: Entry) {
        let archive = entry.url
        let folder = url
        let destName = archive.deletingPathExtension().lastPathComponent
        editLabel = "Extracting…"; editProcessing = true; editProgress = 0
        let bg = BackgroundTaskHolder(); bg.begin(name: "Extract Zip")
        Task {
            let outcome: (url: URL?, error: String?) = await Task.detached { () -> (URL?, String?) in
                let fm = FileManager.default
                var d = folder.appendingPathComponent(destName, isDirectory: true)
                var n = 1
                while fm.fileExists(atPath: d.path) { d = folder.appendingPathComponent("\(destName) \(n)", isDirectory: true); n += 1 }
                do {
                    try await Archiver.unzip(archive, to: d, dropTopFolder: true) { f in Task { @MainActor in editProgress = f } }
                    return (d, nil)
                } catch {
                    // Failed partway → remove the half-extracted folder so no corrupt partial files
                    // are left cluttering the drive.
                    try? fm.removeItem(at: d)
                    return (nil, error.localizedDescription)
                }
            }.value
            editProgress = 1; editProcessing = false; bg.end()
            if let dest = outcome.url {
                // Extraction fully succeeded → remove the now-redundant archive and drop its labels.
                await Task.detached {
                    try? FileManager.default.removeItem(at: archive)
                }.value
                resultMessage = "Extracted to “\(dest.lastPathComponent)” and removed the .zip."
                library.contentDidChange(under: folder)
                await reload()
            } else {
                fail("Couldn’t Extract the Archive", outcome.error ?? "The archive couldn’t be unpacked.")
            }
        }
    }

    /// Repair a download that was saved without a file extension (a "data" tile): rename it to the
    /// extension its bytes actually are, re-key its labels/caption to the new path, and reload so it's
    /// recognized (a photo becomes viewable, a PDF opens, etc.).
    private func repairExtension(of entry: Entry, to ext: String) async {
        let dest = entry.url.deletingPathExtension().appendingPathExtension(ext)
        guard dest != entry.url, !FileManager.default.fileExists(atPath: dest.path),
              let newURL = FileActions.rename(entry.url, to: dest.lastPathComponent) else {
            previewItem = PreviewItem(url: entry.url); return
        }
        DriveWriter.fullSyncFileAndParent(newURL)
        library.itemMoved(from: entry.url, to: newURL)
        library.contentDidChange(under: url)
        await reload()
        resultMessage = "“\(entry.name)” was saved without an extension — renamed to .\(ext) so it opens now."
    }

    // MARK: - Selection action bar

    private var selectionBar: some View {
        let selected = selectedEntries()      // once per render — the bar used to recompute it a dozen times over
        return HStack {
            barButton("Delete", "trash", role: .destructive) { confirmDelete = true }
            Spacer()
            barButton("Favorite", "heart") { bulkFavorite() }
            Spacer()
            barButton("To AI", "sparkles") { bulkAI() }
            Spacer()
            barButton("Caption", "text.bubble") { startCaptionEdit() }
            Spacer()
            barButton("Move", "folder.fill") { showMovePicker = true }
            Spacer()
            Menu {
                Button { startBulkMetadataEdit() } label: { Label("Edit Metadata", systemImage: "calendar.badge.clock") }
                if hasCustomLabels {
                    Menu {
                        ForEach(currentLabelSet, id: \.self) { name in
                            Button { bulkToggleTSLabel(name) } label: {
                                check(name, !selection.isEmpty && selected.allSatisfy { library.hasLabel(name, $0.url) })
                            }
                        }
                    } label: { Label(customLabelMenuTitle, systemImage: "tag") }
                }
                tagMenu(for: selected)
                notHerButton(for: selected)
                // Several folders at once into album highlights (a profile's folder and Instagram's own
                // highlights are bubbles by what they are, and are left out).
                let plainFolders = selected.filter { canBeAlbumHighlight($0) && !library.isAlbumHighlight($0.url) }
                let albumHighlights = selected.filter { canBeAlbumHighlight($0) && library.isAlbumHighlight($0.url) }
                if !plainFolders.isEmpty {
                    Button { bulkAlbumHighlight(plainFolders, on: true) } label: {
                        Label(plainFolders.count == 1 ? "Turn into Album Highlight"
                              : "Turn \(plainFolders.count) Folders into Album Highlights",
                              systemImage: "circle.dashed.inset.filled")
                    }
                }
                if !albumHighlights.isEmpty {
                    Button { bulkAlbumHighlight(albumHighlights, on: false) } label: {
                        Label(albumHighlights.count == 1 ? "Remove from Highlights"
                              : "Remove \(albumHighlights.count) from Highlights",
                              systemImage: "circle.badge.minus")
                    }
                }
                if !library.pureTransferMode {   // pixel editing — not offered in Pure File Transfer
                Menu {
                    Button { bulkRotate(2) } label: { Label("Rotate 180°", systemImage: "arrow.clockwise") }
                    Button { bulkRotate(-1) } label: { Label("Rotate Left", systemImage: "rotate.left") }
                    Button { bulkRotate(1) } label: { Label("Rotate Right", systemImage: "rotate.right") }
                } label: { Label("Rotate", systemImage: "rotate.right") }
                Button { startRotatePhotos() } label: { Label("Rotate… (preview)", systemImage: "crop.rotate") }
                if selected.contains(where: { $0.kind == .image }) {
                    Button { startBatchCrop() } label: { Label("Crop…", systemImage: "crop") }
                }
                if library.copiedLook != nil || !library.editPresets.isEmpty {
                    Menu {
                        Button {
                            if let look = library.copiedLook { bulkApplyLook(look, name: "Copied Edits") }
                        } label: { Label("Paste Edits to Selection", systemImage: "doc.on.clipboard") }
                            .disabled(library.copiedLook == nil)
                        if !library.editPresets.isEmpty {
                            Menu("Apply Preset") {
                                ForEach(library.editPresets) { preset in
                                    Button(preset.name) { bulkApplyLook(preset.look, name: preset.name) }
                                }
                            }
                        }
                    } label: { Label("Edits", systemImage: "wand.and.stars.inverse") }
                }
                Menu {
                    Button { bulkUpscale(to: 1080, label: "1080p") } label: { Label("1080p", systemImage: "arrow.up.right.video") }
                    Button { bulkUpscale(to: 2160, label: "4K") } label: { Label("4K", systemImage: "arrow.up.right.video") }
                    Divider()
                    Button { bulkEnhance(to: 1080, label: "1080p") } label: { Label("AI Enhance to 1080p", systemImage: "wand.and.stars") }
                } label: { Label("Upscale Video", systemImage: "arrow.up.right.video") }
                if selected.contains(where: { $0.kind == .image }) {
                    Button { bulkUpscalePhotos() } label: {
                        Label("AI Upscale Photos (2×)", systemImage: "wand.and.rays")
                    }
                }
                if selected.contains(where: { $0.kind == .video }) {
                    Button { startBulkFrameExport() } label: {
                        Label("Export All Frames", systemImage: "square.stack.3d.down.right")
                    }
                    Button { startAudioExtract(selected) } label: {
                        Label("Extract Audio…", systemImage: "waveform")
                    }
                }
                if selected.filter({ $0.kind == .video }).count >= 2 {
                    Button { startCombine() } label: { Label("Combine Videos", systemImage: "film.stack") }
                }
                if selected.contains(where: VideoEditorModule.isEditable) {
                    // Video editor entry points (§2): selection order is timeline order.
                    let items = selected.filter(VideoEditorModule.isEditable).map(\.url)
                    Button {
                        DispatchQueue.main.async { videoEditorLaunch = .new(items: items); selecting = false; selection.removeAll() }
                    } label: { Label("New Video Project", systemImage: "film.stack.fill") }
                    Button {
                        DispatchQueue.main.async { videoEditorLaunch = .addTo(items: items); selecting = false; selection.removeAll() }
                    } label: { Label("Add to Video Project…", systemImage: "rectangle.stack.badge.plus") }
                    // The same items to Videoza (the separate editing app), in selection order; their tags go along.
                    Button {
                        DispatchQueue.main.async { library.sendToVideoza(items); selecting = false; selection.removeAll() }
                    } label: { Label(items.count == 1 ? "Send to Videoza" : "Send \(items.count) to Videoza", systemImage: "wand.and.stars.inverse") }
                }
                // Create AI Video: the selected photos and videos, together, as the references for a new video
                // made in Videoza's AI Director — in selection order. (A WebM can't be read there.)
                let references = selected.filter { $0.kind == .image || ($0.kind == .video && !isWebVideo($0.url)) }.map(\.url)
                if !references.isEmpty {
                    Button {
                        DispatchQueue.main.async { library.createAIVideo(references); selecting = false; selection.removeAll() }
                    } label: { Label("Create AI Video…", systemImage: "sparkles.rectangle.stack") }
                }
                }   // !pureTransferMode
                if selected.contains(where: { extraVideoExtensions.contains($0.url.pathExtension.lowercased()) }) {
                    Button { convertTransportStreams(selected) } label: { Label("Convert .ts to MP4", systemImage: "film.stack") }
                }
                Button { duplicateEntries(selected) } label: { Label("Duplicate", systemImage: "plus.square.on.square") }
                Button { compress(selected) } label: { Label("Compress to Zip", systemImage: "archivebox") }
                Button { showCopyPicker = true } label: { Label("Copy to Folder…", systemImage: "doc.on.doc") }
                Button {
                    moveNewFolderName = ""
                    // Defer so the Menu's dismissal doesn't swallow the alert (constraint #4).
                    DispatchQueue.main.async { showMoveToNewFolder = true }
                } label: {
                    Label("Move \(selection.count) Item\(selection.count == 1 ? "" : "s") to New Folder…",
                          systemImage: "folder.badge.plus")
                }
                if let tsRoot = taylorSwiftRoot {
                    Button { performMove(to: tsRoot) } label: { Label("Move to “Taylor Swift”", systemImage: "music.mic") }
                }
                if !library.pureTransferMode, let pair = selectedLivePhotoPair {
                    Button { makeLivePhoto(pair) } label: { Label("Make Live Photo", systemImage: "livephoto") }
                }
                Divider()
                Button { saveToPhotos() } label: { Label("Save to Photos", systemImage: "photo.on.rectangle") }
                Button { exportToFiles() } label: { Label("Save to Files", systemImage: "folder") }
            } label: {
                VStack(spacing: 2) {
                    Image(systemName: "ellipsis.circle")
                    Text("More").font(.caption2)
                }
            }
        }
        .disabled(selection.isEmpty)
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        // A floating glass bar (it was a flat strip of material across the bottom).
        .glassSurface(RoundedRectangle(cornerRadius: 26, style: .continuous))
        .padding(.horizontal, 10)
        .padding(.bottom, 4)
    }

    /// Rotates every selected photo/video in place (mainly a 180° turn to fix
    /// upside-down videos). Re-encodes each file and re-keys nothing — paths are
    /// unchanged. Runs under a background-task window so a brief backgrounding is OK.
    /// Collects the selected photos and videos and opens the preview sheet (deferred so presenting
    /// from the More menu isn't swallowed). The plain "Rotate" submenu still offers a quick,
    /// no-preview rotation.
    private func startRotatePhotos() {
        let media = selectedEntries().filter { $0.isViewable && ($0.kind == .image || $0.kind == .video) }
        guard !media.isEmpty else { resultMessage = "Select one or more photos or videos."; return }
        rotateTargets = media
        DispatchQueue.main.async { showRotatePreview = true }
    }

    /// Opens the Crop screen on the selected photos: one crop, drawn on the first, goes on all of them
    /// (BatchCrop.swift). GIFs and RAWs are left out. Deferred so presenting from the More menu isn't
    /// swallowed.
    private func startBatchCrop() {
        let photos = selectedEntries().filter { $0.kind == .image && BatchCrop.canCrop($0.url) }
        guard !photos.isEmpty else { resultMessage = "Select one or more photos (GIFs and RAWs can’t be cropped here)."; return }
        let req = CropRequest(photos: photos)
        DispatchQueue.main.async { cropRequest = req }
    }

    /// Rotates each selected item the same way, in place — the original file is replaced,
    /// preserving EXIF/GPS/capture date and HDR (photos via `applyPhotoInPlace`, which takes a
    /// 10-bit path for HDR sources; videos via `exportVideoInPlace`, an HDR-aware re-encode).
    /// Runs off-main under a background window; scoped to the set confirmed in the preview sheet.
    private func bulkRotateImages(_ targets: [Entry], quarters: Int) {
        guard !targets.isEmpty else { return }
        selecting = false; selection.removeAll()
        editLabel = "Rotating…"; editProcessing = true; editProgress = 0
        let bg = BackgroundTaskHolder(); bg.begin(name: "Rotate Media")
        Task {
            let full = CGRect(x: 0, y: 0, width: 1, height: 1)
            let n = targets.count
            var failed = 0
            for (i, e) in targets.enumerated() {
                let ok: Bool
                if e.kind == .video {
                    // Videos re-encode with per-frame progress; blend it into the overall bar.
                    ok = await MediaEditing.exportVideoInPlace(url: e.url, quarters: quarters, crop: full) { f in
                        Task { @MainActor in editProgress = (Double(i) + f) / Double(n) }
                    }
                } else {
                    ok = await Task.detached { MediaEditing.applyPhotoInPlace(url: e.url, quarters: quarters, crop: full) }.value
                }
                if !ok { failed += 1 }
                editProgress = Double(i + 1) / Double(n)
            }
            editProcessing = false; bg.end()
            if failed == 0 { resultMessage = "Rotated \(n) item\(n == 1 ? "" : "s")." }
            else { fail("Some Items Weren’t Rotated", "Rotated \(n - failed) of \(n); \(failed) couldn’t be saved.") }
            library.contentDidChange(under: url)
            await reload()
        }
    }

    /// Applies a saved/copied editor look to the selected photos in place (images only — a look is a
    /// tone/color/filter edit). Each photo re-renders through the same pipeline the editor uses
    /// (`PhotoEditorIO.save`), preserving metadata/HDR, and the original is overwritten. A container
    /// change (e.g. gain-map JPEG → HDR HEIC) lands as a sibling; the original is removed and its
    /// labels re-keyed. Runs off-main under a background window.
    private func bulkApplyLook(_ look: EditRecipe, name: String) {
        let targets = selectedEntries().filter { $0.kind == .image }
        guard !targets.isEmpty else { resultMessage = "Select one or more photos."; return }
        selecting = false; selection.removeAll()
        editLabel = "Applying \(name)…"; editProcessing = true; editProgress = 0
        let bg = BackgroundTaskHolder(); bg.begin(name: "Apply Edits")
        Task {
            let n = targets.count
            var failed = 0
            for (i, e) in targets.enumerated() {
                let recipe = EditRecipe().applyingLook(of: look)
                let src = e.url
                let format = PhotoEditorIO.format(forSource: src)
                let dest = PhotoEditorIO.overwriteDestination(for: src, format: format)
                let ok = await Task.detached {
                    PhotoEditorIO.save(recipe: recipe, sourceURL: src, to: dest, format: format)
                }.value
                if ok {
                    if dest != src {
                        try? FileManager.default.removeItem(at: src)   // container changed → sibling replaces it
                        library.itemMoved(from: src, to: dest)
                    }
                } else { failed += 1 }
                editProgress = Double(i + 1) / Double(n)
            }
            editProcessing = false; bg.end()
            if failed == 0 { resultMessage = "Applied \(name) to \(n) photo\(n == 1 ? "" : "s")." }
            else { fail("Some Photos Weren’t Changed", "Applied \(name) to \(n - failed) of \(n); \(failed) couldn’t be saved.") }
            library.contentDidChange(under: url)
            await reload()
        }
    }

    /// Opens the order-picker sheet for the selected videos; the sheet hands back the ordered URLs.
    private func startCombine() {
        let vids = selectedEntries().filter { $0.kind == .video }
            .sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        guard vids.count >= 2 else { resultMessage = "Select two or more videos to combine."; return }
        let req = CombineRequest(videos: vids)
        DispatchQueue.main.async { combineRequest = req }   // defer so the Menu dismissal doesn't swallow the sheet
    }

    /// Bulk "Export All Frames": every selected video, each into its own "<name> Frames" folder,
    /// exported concurrently on the blocking screen (so all the device's resources go to the task).
    private func startBulkFrameExport() {
        let vids = selectedEntries().filter { $0.kind == .video }
            .sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        guard !vids.isEmpty else { resultMessage = "Select one or more videos."; return }
        selecting = false; selection.removeAll()
        let req = FrameExportRequest(videos: vids)
        DispatchQueue.main.async { frameExportRequest = req }   // defer so the Menu dismissal doesn't swallow the cover
    }

    /// Concatenates the given videos (in the picked order) into one new "Combined" file in this
    /// folder, via `VideoComposer.stitch`. Originals are left untouched. Off-main under a background
    /// window with export progress.
    private func runCombine(_ orderedURLs: [URL]) {
        guard orderedURLs.count >= 2 else { return }
        selecting = false; selection.removeAll()
        editLabel = "Combining \(orderedURLs.count) videos…"; editProcessing = true; editProgress = 0
        let bg = BackgroundTaskHolder(); bg.begin(name: "Combine Videos")
        let dest = combinedDestination()
        Task {
            let ok = await VideoComposer.stitch(orderedURLs, to: dest) { p in
                Task { @MainActor in editProgress = p }
            }
            editProcessing = false; bg.end()
            if ok { resultMessage = "Combined \(orderedURLs.count) videos into “\(dest.lastPathComponent)”." }
            else { fail("Couldn’t Combine the Videos", "The combined video couldn’t be made or written to the drive.") }
            library.contentDidChange(under: url)
            await reload()
        }
    }

    /// A non-colliding "<folder name> combined.mov" in the current folder ("… combined 2.mov", etc.).
    private func combinedDestination() -> URL {
        let name = url.lastPathComponent
        var c = url.appendingPathComponent("\(name) combined.mov")
        var n = 2
        while FileManager.default.fileExists(atPath: c.path) {
            c = url.appendingPathComponent("\(name) combined \(n).mov"); n += 1
        }
        return c
    }

    private func bulkRotate(_ quarters: Int) {
        let targets = selectedEntries().filter { $0.isViewable }
        guard !targets.isEmpty else { resultMessage = "Select one or more photos or videos."; return }
        selecting = false; selection.removeAll()
        editLabel = "Rotating…"; editProcessing = true; editProgress = 0
        let bg = BackgroundTaskHolder()
        bg.begin(name: "Rotate Media")
        Task {
            let full = CGRect(x: 0, y: 0, width: 1, height: 1)
            var failed = 0
            for (i, e) in targets.enumerated() {
                let ok: Bool
                if e.kind == .image {
                    ok = await Task.detached { MediaEditing.applyPhotoInPlace(url: e.url, quarters: quarters, crop: full) }.value
                } else {
                    ok = await MediaEditing.exportVideoInPlace(url: e.url, quarters: quarters, crop: full) { _ in }
                }
                if !ok { failed += 1 }
                editProgress = Double(i + 1) / Double(targets.count)
            }
            editProcessing = false
            bg.end()
            if failed == 0 { resultMessage = "Rotated \(targets.count) item\(targets.count == 1 ? "" : "s")." }
            else { fail("Some Items Weren’t Rotated", "Rotated \(targets.count - failed) of \(targets.count); \(failed) couldn’t be saved.") }
            library.contentDidChange(under: url)
            await reload()
        }
    }

    /// The selected photos, AI-upscaled 2× in place (EXIF/date kept) — queued as background work
    /// (`Library.enqueueUpscale`, see UpscaleQueue.swift), so the grid stays usable; each gets the
    /// "upscaled" tag when done.
    private func bulkUpscalePhotos() {
        let targets = selectedEntries().filter { $0.kind == .image }
        guard !targets.isEmpty else { resultMessage = "Select one or more photos."; return }
        selecting = false; selection.removeAll()
        library.enqueueUpscale(.init(urls: targets.map(\.url), kind: .photo(scale: 2), folder: url))
    }

    /// Plain rescale of the selected videos to 1080p / 4K (HDR preserved), after the frame-rate prompt.
    private func bulkUpscale(to target: CGFloat, label: String) {
        askUpscale(selectedEntries().filter { $0.kind == .video }.map(\.url), target: target, label: label, enhance: false)
    }

    /// Like `bulkUpscale`, but each frame also goes through the Core Image enhancement pipeline
    /// (denoise + unsharp detail recovery); HDR sources fall back to the plain rescale.
    private func bulkEnhance(to target: CGFloat, label: String) {
        askUpscale(selectedEntries().filter { $0.kind == .video }.map(\.url), target: target, label: label, enhance: true)
    }

    /// "AI Upscale" a single photo (long-press): denoise + sharpen + a 1.5× bump, in place, queued.
    private func aiUpscale(_ entry: Entry) {
        library.enqueueUpscale(.init(urls: [entry.url], kind: .photo(scale: 1.5), folder: url))
    }

    /// "AI Upscale" a single video (long-press) — the enhance path, after the frame-rate prompt.
    private func aiUpscaleVideo(_ entry: Entry, to target: CGFloat, label: String) {
        askUpscale([entry.url], target: target, label: label, enhance: true)
    }

    /// Every 1080p / 4K upscale first asks for the frame rate (30, 60, or the source's), then goes to
    /// the background queue — the folder stays usable and the result arrives as a popup.
    private func askUpscale(_ urls: [URL], target: CGFloat, label: String, enhance: Bool) {
        guard !urls.isEmpty else { resultMessage = "Select one or more videos."; return }
        selecting = false; selection.removeAll()
        pendingUpscale = PendingUpscale(urls: urls, target: target, label: label, enhance: enhance)
        DispatchQueue.main.async { showFrameRateChoice = true }      // defer past the menu dismissal (constraint #4)
    }

    private func startUpscale(frameRate: Double?) {
        guard let p = pendingUpscale else { return }
        pendingUpscale = nil
        library.enqueueUpscale(.init(urls: p.urls,
                                     kind: .video(targetShort: p.target, label: p.label, frameRate: frameRate, enhance: p.enhance),
                                     folder: url))
    }

    private func startBulkMetadataEdit() {
        let media = selectedEntries().filter { $0.isViewable }.map(\.url)
        guard !media.isEmpty else { resultMessage = "Select one or more photos or videos."; return }
        metadataTargets = media
        selecting = false; selection.removeAll()
        showMetadataEditor = true
    }

    /// Favorite all selected (or un-favorite if every one is already favorited).
    private func bulkFavorite() {
        let sel = selectedEntries()
        let allOn = sel.allSatisfy { library.isFavorite($0.url) }
        library.setFavorite(!allOn, for: sel.map(\.url))          // one change, one save
        selecting = false; selection.removeAll()
    }

    /// To-AI all selected (or remove if every one is already labeled).
    private func bulkAI() {
        let sel = selectedEntries()
        let allOn = sel.allSatisfy { library.isAI($0.url) }
        library.setAI(!allOn, for: sel.map(\.url))
        selecting = false; selection.removeAll()
    }

    /// Toggles a Taylor Swift label in the filter (and leaves the other modes).
    private func toggleTSLabelFilter(_ name: String) {
        if tsLabelFilter.contains(name) { tsLabelFilter.remove(name) }
        else { tsLabelFilter.insert(name); tsNoLabel = false; showFavoritesOnly = false; showAIOnly = false; showEditedOnly = false }
    }

    /// Toggles a gallery category in the Categories filter (galleries must carry all selected).
    private func toggleCategory(_ name: String) {
        if categoryFilter.contains(name) { categoryFilter.remove(name) } else { categoryFilter.insert(name) }
    }

    /// Toggles the "No Label" filter (unlabeled photos/videos), clearing the others.
    private func toggleTSNoLabel() {
        tsNoLabel.toggle()
        if tsNoLabel { tsLabelFilter.removeAll(); showFavoritesOnly = false; showAIOnly = false }
    }

    /// Adds a Taylor Swift label to every selected item (or removes it if all
    /// already carry it) — the same all-or-nothing rule as Favorite / To AI.
    private func bulkToggleTSLabel(_ name: String) {
        let sel = selectedEntries()
        guard !sel.isEmpty else { return }
        let allOn = sel.allSatisfy { library.hasLabel(name, $0.url) }
        // One mutation + one persist — per-item setLabel re-encoded the whole
        // label store per selected item, which froze the app on big selections.
        library.setLabels(name, on: sel.map(\.url), !allOn)
        selecting = false; selection.removeAll()
    }

    private func barButton(_ title: String, _ icon: String, role: ButtonRole? = nil,
                           action: @escaping () -> Void) -> some View {
        Button(role: role, action: action) {
            VStack(spacing: 2) {
                Image(systemName: icon)
                Text(title).font(.caption2)
            }
        }
    }

    // MARK: - Actions

    private func tap(_ entry: Entry) {
        if selecting {
            if selection.contains(entry.url) { selection.remove(entry.url) } else { selection.insert(entry.url) }
        } else if entry.isFolder {
            library.path.append(entry.url)
        } else if ["html", "htm"].contains(entry.url.pathExtension.lowercased()) {
            htmlItem = PreviewItem(url: entry.url)      // custom viewer: links → in-app browser, remembered checkboxes
        } else if entry.isViewable {
            let media = mediaItems
            viewerPresentation = ViewerPresentation(items: media,
                                                    startIndex: media.firstIndex(of: entry) ?? 0)
        } else if entry.kind == .audio {
            audioEntry = entry
        } else if ["zip", "pbgallery"].contains(entry.url.pathExtension.lowercased()) {
            pendingArchive = entry                      // a zip → offer to extract (or preview)
        } else if entry.kind == .other {
            // An extension-less "data" tile is usually a download that lost its suffix. Sniff the
            // real type off-main: a zip → offer to extract; a photo/video/pdf → repair the extension
            // so it opens; anything else → Quick Look.
            let e = entry
            Task {
                let ext = await Task.detached(operation: { WebVideoDownloader.magicExtension(forFileAt: e.url) }).value
                if ext == "zip" { pendingArchive = e }
                else if let ext { await repairExtension(of: e, to: ext) }
                else { previewItem = PreviewItem(url: e.url) }
            }
        } else {
            previewItem = PreviewItem(url: entry.url)   // PDFs and other files open in QuickLook
        }
    }

    private func toggleAll() {
        let all = selectableEntries
        if selection.count == all.count { selection.removeAll() }
        else { selection = Set(all.map(\.url)) }
    }

    /// Re-orders the already-loaded entries **in memory** when the sort changes — no
    /// filesystem re-read. Re-reading the directory (via `reload`) on every sort change was
    /// the multi-second lag on large folders. Falls back to a full load when nothing is
    /// loaded yet. Age/likes/duration sorts are applied in `filtered`, so they only need
    /// the re-render this triggers; name/size/kind/smart/date sort the entries here.
    private func resort() async {
        guard loaded, !entries.isEmpty else { await reload(); return }
        // Sorted off the main thread (a locale-aware name compare over thousands of entries was a
        // visible hitch); a reload that lands meanwhile wins.
        let snapshot = entries, sort = library.sort, version = entriesVersion
        let sorted = await Task.detached(priority: .userInitiated) { Library.sortEntriesByCapture(snapshot, by: sort) }.value
        guard entriesVersion == version, library.sort == sort else { return }
        entries = sorted; entriesVersion &+= 1
        // Capture-date sorts refine the modified-date order with real EXIF dates.
        if [SortKey.smart, .dateDesc, .dateAsc].contains(sort) {
            if captureDates.isEmpty { captureDates = await library.captureDates(for: entries) }
            await applyCaptureDateOrder()
        }
    }

    /// Pull-to-refresh / "Force Refresh from Drive": for folders made outside the app (Finder on a
    /// Mac) that a normal re-listing doesn't show because iOS's external-drive layer serves a stale
    /// cached directory. Re-checks the drive and bookmark, drops cached listings, and re-lists with
    /// every reading strategy merged (`Library.thoroughContents`). Says so when that surfaced
    /// items the normal read was missing.
    private func forceRefresh() async {
        let before = Set(entries.map(\.name))
        library.prepareForceRefresh(of: url)
        thoroughNextReload = true
        await reload()
        let found = entries.filter { !before.contains($0.name) }
        if !found.isEmpty, !before.isEmpty {
            let folders = found.filter(\.isFolder).count
            resultMessage = folders == found.count
                ? "Found \(folders) folder\(folders == 1 ? "" : "s") the drive hadn't shown yet."
                : "Found \(found.count) item\(found.count == 1 ? "" : "s") the drive hadn't shown yet."
        }
    }

    private func reload() async {
        // Single-flight: `changeToken` can churn (e.g. every file a download commits), and this
        // handler spawns an unstructured Task per bump — without a guard the same folder ran
        // overlapping disk re-listings that piled up. Coalesce to one at a time; if more arrive
        // mid-reload, run exactly once more afterward so the final state isn't missed.
        if reloading { reloadPending = true; return }
        reloading = true
        defer {
            reloading = false
            if reloadPending { reloadPending = false; Task { await reload() } }
        }
        // Paint a cached listing instantly so re-opening a folder is snappy; we still
        // re-read from disk below and update if anything changed. On a cold launch any
        // folder falls back to its persisted snapshot so it appears immediately.
        if let cached = library.cachedListing(of: url), !cached.isEmpty {
            entries = cached; liveImageURLs = Self.detectLivePairs(in: cached); loaded = true; entriesVersion &+= 1
        } else if let saved = await library.persistedListing(of: url), !saved.isEmpty {
            // Cold launch: every folder (not just the root) paints its last-known
            // listing instantly; the live re-read below refreshes it.
            entries = saved; liveImageURLs = Self.detectLivePairs(in: saved); loaded = true; entriesVersion &+= 1
        } else {
            loaded = false
        }
        fileSpecs = [:]; folderYears = [:]
        let thorough = thoroughNextReload
        thoroughNextReload = false
        let list = await library.listing(of: url, sort: library.sort, thorough: thorough)
        if list.isEmpty, !FileManager.default.fileExists(atPath: url.path) {
            // The folder vanished under us — most likely the drive was unplugged (or
            // came back under a new mount path). Let the library re-resolve its
            // bookmark; while the drive is offline keep the last-known tiles instead
            // of blanking the grid.
            library.reconnectIfNeeded()
            if let root = library.rootURL, !FileManager.default.fileExists(atPath: root.path) { return }
        }
        library.cacheListing(list, for: url)
        entries = list; entriesVersion &+= 1
        liveImageURLs = await Task.detached(priority: .userInitiated) { Self.detectLivePairs(in: list) }.value
        // An empty listing is either a genuinely empty folder or one iOS's exFAT driver can't read
        // (macOS shows its contents). Tell them apart so the empty state can say which.
        if list.isEmpty {
            let folder = url
            unreadableReason = await Task.detached(priority: .utility) { Library.unreadableReason(for: folder) }.value
        } else {
            unreadableReason = nil
        }
        loaded = true
        // Warm the whole folder's thumbnails ahead of scroll so tiles pop in instantly.
        Thumbnailer.shared.prefetch(list, size: CGSize(width: 110, height: 110), scale: UIScreen.main.scale)
        // Capture dates are only loaded when the active sort/filters need them; on a
        // slow external drive, reading EXIF from every file otherwise starves the
        // thumbnails of disk bandwidth. Embedded captions load lazily (only while
        // searching). Media specs load on demand (resolution/HDR filter).
        // Skip the bulk capture-date read for very large folders — reading EXIF from tens of
        // thousands of files would re-introduce the same hang the lazy listing just avoided. Such a
        // folder falls back to name/modified order until the user narrows it down.
        let needsDates = ([SortKey.smart, .dateDesc, .dateAsc].contains(library.sort)
            || library.sort.isAge || yearFilter != nil || ageFilter != nil)
            && list.count <= 8000
        if needsDates {
            captureDates = await library.captureDates(for: list)
            // Now that real capture dates are in, re-order so "newest" reflects when
            // media was taken (the file's modified date is just when it was added).
            if library.sort == .smart || library.sort == .dateDesc || library.sort == .dateAsc {
                await applyCaptureDateOrder()
            }
        } else if list.count > 8000,
                  Library.isDateSort(library.sort) || library.sort.isAge || yearFilter != nil || ageFilter != nil {
            // A huge folder reads no dates (that's what keeps it opening), but uses every capture date
            // the store already holds — found through the index, since this listing has no sizes or
            // dates to key on. Files without one count as undated (last when newest-first), by name.
            captureDates = await library.knownCaptureDates(forUnstattedEntries: list)
            if Library.isDateSort(library.sort) { await applyCaptureDateOrder() }
        } else {
            captureDates = [:]
        }
    }

    /// Re-orders `entries` by true capture date, off the main thread; skipped if the listing changed
    /// while it sorted.
    private func applyCaptureDateOrder() async {
        let list = entries, dates = captureDates, sort = library.sort, version = entriesVersion
        let sorted = await Task.detached(priority: .userInitiated) {
            Library.sortedByCaptureDate(list, dates: dates, sort: sort)
        }.value
        guard entriesVersion == version, library.sort == sort else { return }
        entries = sorted; entriesVersion &+= 1
    }

    // MARK: - Caption / folder / move actions

    private func startCaptionEdit() {
        let sel = selectedEntries()
        captionDraft = sel.count == 1 ? effectiveCaption(for: sel[0]) : ""
        showCaptionEditor = true
    }

    private func applyCaption() {
        library.setCaptions(Dictionary(selectedEntries().map { ($0.url.path, captionDraft) },
                                       uniquingKeysWith: { a, _ in a }))      // one change, one save
        selecting = false; selection.removeAll()
    }

    private func createFolder() {
        let name = newFolderName.trimmingCharacters(in: .whitespacesAndNewlines)
        newFolderName = ""
        guard !name.isEmpty else { return }
        guard FileActions.createFolder(named: name, in: url) else {
            // Don't fail silently — tell the user why (usually a name clash or a non-writable drive).
            let id = library.beginActivity("New Folder")
            library.endActivity(id, result: "Couldn't create “\(name)”. A folder with that name may already exist, or the drive isn't writable right now.")
            return
        }
        library.contentDidChange(under: url)                       // refresh this folder's listing
        library.path.append(url.appendingPathComponent(name, isDirectory: true))   // open the new folder
    }

    /// Creates a new folder here, marks it as a "Reviews" folder (holds only highlight folders),
    /// and opens it. Its subfolders are then presented as large highlight bubbles.
    private func createReviewsFolder() {
        let name = newReviewsFolderName.trimmingCharacters(in: .whitespacesAndNewlines)
        newReviewsFolderName = ""
        guard !name.isEmpty else { return }
        guard FileActions.createFolder(named: name, in: url) else {
            let id = library.beginActivity("Reviews Folder")
            library.endActivity(id, result: "Couldn't create “\(name)”. A folder with that name may already exist, or the drive isn't writable right now.")
            return
        }
        let dest = url.appendingPathComponent(name, isDirectory: true)
        library.setReviewsFolder(true, for: dest)                  // mark it as a Reviews folder
        library.contentDidChange(under: url)                       // refresh this folder's listing
        library.path.append(dest)                                  // open the new Reviews folder
    }

    private func performRename() {
        if let target = renameTarget, let newURL = FileActions.rename(target.url, to: renameDraft) {
            library.itemMoved(from: target.url, to: newURL)   // keep labels/captions attached
        }
        renameTarget = nil
        Task { await reload() }
    }

    /// "Move N Items to New Folder…": create (or reuse) a subfolder of this folder, then send the
    /// selection through the normal move path — labels/captions follow, conflicts surface as usual.
    private func moveToNewFolder() {
        let name = moveNewFolderName.trimmingCharacters(in: .whitespacesAndNewlines)
        moveNewFolderName = ""
        guard !name.isEmpty else { return }
        let dest = url.appendingPathComponent(name, isDirectory: true)
        var isDir: ObjCBool = false
        if !(FileManager.default.fileExists(atPath: dest.path, isDirectory: &isDir) && isDir.boolValue) {
            guard FileActions.createFolder(named: name, in: url) else {
                fail("Couldn’t Create the Folder", "“\(name)” couldn’t be made. A file with that name may already exist, or the drive isn’t writable right now.")
                return
            }
        }
        performMove(to: dest)
    }

    // MARK: - Sibling-folder edge swipes

    /// Right edge + swipe left → next sibling folder (A→Z); left edge + swipe right → previous.
    /// Start-location and direction filters keep vertical scrolling and mid-screen pans inert.
    /// Horizontal edge swipes on the grid: from the **left** edge, swipe right → **go back** to the
    /// parent folder (the system back-swipe is disabled because the custom leading toolbar item
    /// replaces the back button, so this reinstates it); from the **right** edge, swipe left → the
    /// next alphabetical sibling folder.
    private var folderSwipeGesture: some Gesture {
        DragGesture(minimumDistance: 18, coordinateSpace: .global)
            .onEnded { v in
                guard !selecting, !isRoot else { return }
                let bounds = UIScreen.main.bounds
                let edge = bounds.width * 0.18
                let dx = v.translation.width, dy = v.translation.height
                // A short, mostly-horizontal flick is enough (was 70pt — too far).
                guard abs(dx) > 36, abs(dy) < abs(dx) * 0.75 else { return }
                // Back: ANY left-to-right swipe on the grid, anywhere on screen — the grid never
                // scrolls horizontally, so there's nothing else a horizontal swipe could mean.
                // Right-to-left from the right edge still hops to the next sibling folder.
                if dx > 0 { goBack() }
                else if v.startLocation.x > bounds.width - edge { goToSiblingFolder(offset: 1) }
            }
    }

    /// Pops the navigation stack back to the parent directory (the left-to-right back-swipe).
    private func goBack() {
        Haptics.light()
        _ = library.path.popLast()
    }

    /// Replace the top of the navigation path with the alphabetical neighbor of this folder
    /// (same parent). The `.id(url)` on the pushed FolderView gives the replacement a fresh
    /// identity, so the listing reloads — the same mechanism "Open Stories" uses.
    private func goToSiblingFolder(offset: Int) {
        let parent = url.deletingLastPathComponent()
        guard let root = library.rootURL,
              parent.path == root.path || parent.path.hasPrefix(root.path + "/") else { return }
        let currentPath = url.path
        let showHidden = showHiddenFolders
        Task {
            let siblings = await Task.detached(priority: .userInitiated) { () -> [URL] in
                let fm = FileManager.default
                let items = (try? fm.contentsOfDirectory(at: parent, includingPropertiesForKeys: [.isDirectoryKey],
                                                         options: [.skipsHiddenFiles])) ?? []
                return items.filter { (try? $0.resourceValues(forKeys: [.isDirectoryKey]))?.isDirectory == true }
                    .sorted { $0.lastPathComponent.localizedStandardCompare($1.lastPathComponent) == .orderedAscending }
            }.value
            let visible = siblings.filter { showHidden || !library.isHiddenFolder($0) || $0.path == currentPath }
            guard let i = visible.firstIndex(where: { $0.path == currentPath }) else { return }
            let j = i + offset
            guard visible.indices.contains(j) else { return }   // first/last folder — nowhere to go
            if library.path.isEmpty {
                library.path = [visible[j]]
            } else {
                library.path[library.path.count - 1] = visible[j]
            }
        }
    }

    private func performMove(to dest: URL) {
        // Surface same-name conflicts (which may be *different* files) and let the
        // user choose to skip them or keep both, instead of silently dropping them.
        let entries = selectedEntries()
        let collisionURLs = Set(FileActions.collisions(entries.map(\.url), in: dest))
        if collisionURLs.isEmpty { finishMove(to: dest, keepConflicts: []); return }
        // Defer so the move-picker sheet (or the Menu) finishes dismissing first.
        let conflict = MoveConflict(dest: dest, items: entries.filter { collisionURLs.contains($0.url) })
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { moveConflict = conflict }
    }

    /// Completes a move (off the main thread, with a progress bar). `keepConflicts`
    /// are the same-name items the user chose to move (renamed to keep both); any
    /// other conflicting item is left behind. Labels follow in one batched re-key.
    private func finishMove(to dest: URL, keepConflicts: Set<URL>) {
        moveConflict = nil
        let allURLs = selectedEntries().map(\.url)
        let skip = Set(FileActions.collisions(allURLs, in: dest)).subtracting(keepConflicts)
        let moveURLs = allURLs.filter { !skip.contains($0) }
        selection.removeAll(); selecting = false
        guard !moveURLs.isEmpty else { resultMessage = "Nothing to move."; return }
        editLabel = "Moving…"; editProcessing = true; editProgress = 0
        let bg = BackgroundTaskHolder(); bg.begin(name: "Move Items")
        Task {
            let outcome = await FileActions.moveItems(moveURLs, to: dest, renameOnCollision: true) { p in
                Task { @MainActor in editProgress = p }
            }
            library.itemsMoved(outcome.moved + outcome.relocated)   // labels follow (incl. files set aside as duplicates), one persist
            if !outcome.moved.isEmpty { library.setLastTransferDestination(dest) }
            editProcessing = false; bg.end()
            var msg = "Moved \(outcome.moved.count) item(s)."
            if !skip.isEmpty { msg += " Skipped \(skip.count) with matching names." }
            msg += Self.duplicateSummary(incomingDestinations: outcome.moved.map(\.to), relocated: outcome.relocated.map(\.to))
            resultMessage = msg
            await reload()
        }
    }

    /// Copy checks for same-name duplicates like Move: it surfaces conflicts so the
    /// user can keep both or skip them, instead of silently making extra copies.
    private func performCopy(to dest: URL) {
        let entries = selectedEntries()
        let collisionURLs = Set(FileActions.collisions(entries.map(\.url), in: dest))
        if collisionURLs.isEmpty { finishCopy(to: dest, keepConflicts: []); return }
        let conflict = MoveConflict(dest: dest, items: entries.filter { collisionURLs.contains($0.url) }, isCopy: true)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { moveConflict = conflict }
    }

    /// Completes a copy (off the main thread, with a progress bar). `keepConflicts`
    /// copy under a new name; conflicting items the user deselected are skipped as
    /// duplicates. Copies carry the originals' tags; other labels stay with the originals.
    private func finishCopy(to dest: URL, keepConflicts: Set<URL>) {
        moveConflict = nil
        let allURLs = selectedEntries().map(\.url)
        let skip = Set(FileActions.collisions(allURLs, in: dest)).subtracting(keepConflicts)
        let copyURLs = allURLs.filter { !skip.contains($0) }
        selection.removeAll(); selecting = false
        guard !copyURLs.isEmpty else { resultMessage = "Nothing to copy."; return }
        editLabel = "Copying…"; editProcessing = true; editProgress = 0
        let bg = BackgroundTaskHolder(); bg.begin(name: "Copy Items")
        Task {
            let outcome = await FileActions.copyItems(copyURLs, to: dest, skipCollisions: false) { p in
                Task { @MainActor in editProgress = p }
            }
            library.itemsMoved(outcome.relocated)               // destination files set aside as duplicates keep their labels
            library.copyTags(outcome.copied)                    // tags travel with the copies
            if !outcome.copied.isEmpty { library.setLastTransferDestination(dest) }
            editProcessing = false; bg.end()
            var msg = "Copied \(outcome.copied.count) item(s)."
            if !skip.isEmpty { msg += " Skipped \(skip.count) duplicate name(s)." }
            msg += Self.duplicateSummary(incomingDestinations: outcome.copied.map(\.to), relocated: outcome.relocated.map(\.to))
            resultMessage = msg
            if dest.standardizedFileURL == url.standardizedFileURL { await reload() }
        }
    }

    /// " 2 set aside in DUPLICATES, 1 in Duplicate PNGs." — the duplicate-detection tail of a
    /// move/copy result message (empty when nothing was set aside). Counts both incoming files
    /// diverted into a helper folder and destination files relocated there.
    private static func duplicateSummary(incomingDestinations: [URL], relocated: [URL]) -> String {
        var counts: [String: Int] = [:]
        for url in incomingDestinations + relocated {
            let parent = url.deletingLastPathComponent().lastPathComponent
            if DuplicateDetection.helperFolders.contains(parent) { counts[parent, default: 0] += 1 }
        }
        guard !counts.isEmpty else { return "" }
        var parts: [String] = []
        for name in [DuplicateDetection.duplicatesFolder, DuplicateDetection.duplicatePNGsFolder] {
            guard let n = counts[name] else { continue }
            parts.append(parts.isEmpty ? "\(n) set aside in \(name)" : "\(n) in \(name)")
        }
        return " " + parts.joined(separator: ", ") + "."
    }

    /// Everything selectable in this view — the grid plus the bubble folders (when shown).
    private var selectableEntries: [Entry] { showBubbles ? filtered + igBubbles : filtered }
    private func selectedEntries() -> [Entry] { selectableEntries.filter { selection.contains($0.url) } }

    /// Image URLs in `entries` that have a same-basename sibling video.
    nonisolated private static func detectLivePairs(in entries: [Entry]) -> Set<URL> {
        let videoBases = Set(entries.filter { $0.kind == .video }
            .map { $0.url.deletingPathExtension().lastPathComponent.lowercased() })
        guard !videoBases.isEmpty else { return [] }
        return Set(entries.filter {
            $0.kind == .image &&
            videoBases.contains($0.url.deletingPathExtension().lastPathComponent.lowercased())
        }.map(\.url))
    }

    /// Exactly one selected photo + one selected video — the input for Make Live Photo.
    private var selectedLivePhotoPair: (image: URL, video: URL)? {
        let sel = selectedEntries()
        guard sel.count == 2,
              let image = sel.first(where: { $0.kind == .image }),
              let video = sel.first(where: { $0.kind == .video }) else { return nil }
        return (image.url, video.url)
    }

    /// Pairs a photo + video into a Live Photo (shared asset id written into both),
    /// renaming the video to share the photo's base name so the pair is recognised.
    private func makeLivePhoto(_ pair: (image: URL, video: URL)) {
        selecting = false; selection.removeAll()
        makingLive = true
        let bg = BackgroundTaskHolder()
        bg.begin(name: "Make Live Photo")
        Task {
            let result = await FileActions.makeLivePhoto(image: pair.image, video: pair.video)
            makingLive = false
            bg.end()
            if result.ok {
                if let newVideo = result.newVideo, newVideo != pair.video {
                    library.itemMoved(from: pair.video, to: newVideo)   // labels follow the rename
                }
                library.contentDidChange(under: url)
                resultMessage = "Live Photo created. Touch and hold the photo to play it."
            } else {
                fail("Couldn’t Make a Live Photo", "Those two items couldn’t be paired.")
            }
            await reload()
        }
    }

    private func performDelete() {
        let targets = selectedEntries()
        Haptics.warning()
        selection.removeAll(); selecting = false
        // To the drive's Recently Deleted (recoverable for 30 days); labels stay keyed to the original
        // path so a restore reconnects them, and iOS Photos originals are left alone. The content
        // change it posts reloads this folder.
        library.trashItems(targets)
    }

    private func saveToPhotos() {
        let targets = selectedEntries()
        Task {
            let r = await FileActions.saveToPhotos(targets)
            selecting = false; selection.removeAll()
            if r.failed > 0 {
                fail("Some Items Weren’t Saved to Photos", r.note ?? "Saved \(r.saved); \(r.failed) couldn’t be saved.")
            } else {
                resultMessage = r.note ?? "Saved \(r.saved) to Photos."
            }
        }
    }

    private func exportToFiles() {
        exportURLs = selectedEntries().map(\.url)
        showExporter = true
    }
}

/// A highlight bubble's cover, decoded off the main thread. The old synchronous
/// `UIImage(contentsOfFile:)` decoded every bubble's JPEG on the main actor during
/// layout — a visible hitch when a row of bubbles appears on a slow drive.
private struct BubbleCover: View {
    let coverURL: URL?
    @State private var image: UIImage?

    var body: some View {
        ZStack {
            if let coverURL, GIFCover.isGIF(coverURL), image != nil {
                AnimatedCover(url: coverURL, still: image)      // a GIF cover moves in its bubble too
            } else if let image {
                Image(uiImage: image).resizable().scaledToFill()
                    .allowedDynamicRange(.high)     // HDR covers (10-bit HEIC) keep their headroom
            } else {
                Circle().fill(Color(white: 0.2))
                    .overlay { Image(systemName: "photo.stack").font(.title3).foregroundStyle(.secondary) }
            }
        }
        .task(id: coverURL) {
            guard let coverURL else { image = nil; return }
            // HDR-aware read — a plain UIImage(contentsOfFile:) would tone-map an HDR cover to SDR.
            image = await CoverImageLoader.load(coverURL)
        }
    }
}

/// Collects each visible cell's frame (in the grid's coordinate space) so a
/// drag can hit-test which cell the finger is over for swipe-to-select.
private struct CellFramesKey: PreferenceKey {
    static var defaultValue: [URL: CGRect] = [:]
    static func reduce(value: inout [URL: CGRect], nextValue: () -> [URL: CGRect]) {
        value.merge(nextValue()) { _, new in new }
    }
}
