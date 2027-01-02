# CLAUDE.md

Guidance for AI assistants working in this repository.

> **Photo editor:** for a full description of the in-app photo-editing module
> (every tool, how it's built, and the invariants), see
> [`docs/photo-editor-capabilities.md`](docs/photo-editor-capabilities.md). Read it
> before changing anything under `PhotoBrowser/PhotoEditor*.swift`.

> **Feature & change notes:** for in-depth notes on the cloud AI (Astria) features,
> Find Duplicates, Compare PNGs, exFAT/large-folder reading, Drive Health, Storage, folder
> filters, and the downloaders — with the *why* behind each and the hard-won
> constraints — see [`docs/feature-notes.md`](docs/feature-notes.md). Read it before
> touching `AIExtend.swift`, the AI views, `DuplicatesView.swift`,
> `coordinatedContents`/`listing` in `Library.swift`, or the downloaders.

> **Mac UI ideas from Spotify and Apple Wallet** (research, Dec 8):
> [`docs/mac-ui-ideas-spotify-wallet.md`](docs/mac-ui-ideas-spotify-wallet.md) — a cover-coloured folder header,
> a library sidebar with pins and chips, one activity bar, downloads and drives as Wallet cards, ranked. Built so far:
> the folder header (§6bz) and the browse page (§6ca).

> **Reframe** (research and plan, Dec 9): [`docs/reframe-plan.md`](docs/reframe-plan.md) — Apple's
> iOS 27 Reframe rebuilt from depth (the photo's own, else Depth Anything V2 Small) → a cut mesh → a hole mask → a fill
> of the holes only (Astria **Flux** takes a mask; **Seedream takes none** — fill and paste back the holes only).
> **The Mac prototype is built** (`mac/reframe.py`, `mac/reframe_window.py`, Edit ▸ Reframe…; `docs/feature-notes.md`
> §6cb): moves are measured by on-screen slide, the move stops at `BUDGET` (8 %) made up, holes are filled with
> PatchMatch that never copies from nearer things (`inpaint`'s `avoid`) and only the holes are replaced. iPhone: later.
> **Camera Angle / Level** (§6cb-2) is the tool for people shot from above: a turn to level (the iPhone's tilt read
> from its maker note, `reframe.gravity` / `looked_down`) gives a standing person their true proportions with nothing
> made up — the edges it opens are cropped (`crop_box`); up/down is a camera height with a shift, not an orbit.
> Deep HDR HEICs are reframed at their own depth (`batch_crop.encode_deep_like`); a gain map moves with the picture
> but is only written where `gainmap_helper.swift` is built — otherwise Save asks before standard range.
> **Edges (§6cb-3)**: change edge handling only against the known-answer measure there (`EDGES` / `SEPARATE` colour
> placement measured *worse* and are off); a pixel that disagrees looks again before it's a hole; fills go a tile at a
> time at full size. **Layers (§6cb-4)**: a move of the camera renders the subject (BiRefNet matte + Forte–Pitié colours,
> `mac/matte.py`) over the background with it taken out and filled behind by **LaMa** (`mac/lama.py`) — never let a
> hole under the opaque subject be a fill's source (`Rendered.hidden`); a pure turn stays one layer (exact). Model
> sessions give their memory back (`session_for`, `release()`).

> **Video editor (`PhotoBrowser/VideoEditor/`, all `VE*` types):** the CapCut-style
> non-destructive editor that keeps every byte under `<DriveRoot>/VideoEditor/`.
> See `docs/feature-notes.md` §11 for the architecture (document → composition builder →
> one Core Image compositor shared by preview, export and covers), the storage rules
> (nothing in the sandbox, atomic saves, drive-loss handling) and the phase plan before
> changing it. Entry points live in `FolderView` ("Edit in Video Editor", "New Video
> Project", "Add to Video Project…", Library ▸ Video Projects).

> **Videoza** (Dec 31, 2026): a **separate iOS app** — a CapCut-style video editor — in `Videoza/`, with its own
> project (`Videoza/Videoza.xcodeproj`; `PhotoBrowser.xcodeproj` is not touched by it). Read
> [`docs/videoza.md`](docs/videoza.md) before changing anything under `Videoza/`, or `VideozaLink.swift` /
> `VideozaBridge.swift` here. What matters from this side: **(1)** its engine (`Videoza/Videoza/Engine/VE*.swift`) is
> a *fork* of `PhotoBrowser/VideoEditor/` — a fix in one is not in the other; **(2)** Videoza builds these Photo
> Browser files *by reference*: `ChristmasArt`, `StickerMaker`, `PhotoEditorText`, `PhotoEditorModel`,
> `PhotoEditorBrush`, `PhotoEditorBody`, `PhotoEditorMakeup`, `PhotoEditorReshape`, `PhotoEditorSkin`, `DriveWriter`,
> `SpareFolders`, `Haptics`, `VideozaLink` (+ the `Stickers` and `Fonts` folders) — **a change to one of them
> reaches Videoza, and making one depend on another Photo Browser type breaks Videoza's build** (add that file to its
> "From Photo Browser" group or a stand-in to `VZShims.swift`); **(3)** the two apps talk through the app group's
> folder and by opening each other (`VideozaLink`: `Handoff` one way, `Result` the other) — `Library.sendToVideoza`
> (viewer ⋯, a video's long-press, selection bar ▸ More) and `handleVideozaURL` / `videozaCameForward` /
> `VideozaReceiveSheet`; **sending only ever reads the videos**, and the finished video comes back with every source's
> tags joined, its source's metadata and dates, and its cover as its thumbnail, filed through `DriveWriter` into the
> folder chosen in Photo Browser. Change `VideozaLink.swift` only so that the other app's older build survives (new
> fields optional). `sh Videoza/tests/model/run.sh` and `sh Videoza/tests/handoff/run.sh` (with `SWIFTC`) check the model, the tags, the
> hand-off format and this app's file work for it.
> How its interface should be improved — a ranked
> plan from other editors, Apple's guidance and an audit of its own screens (whose fifteen functional slips are
> all fixed; the look-and-feel steps are not built) — is [`docs/videoza-ux-research.md`](docs/videoza-ux-research.md); read it before reworking Videoza's
> toolbars, panels or timeline. In the editor **a tool panel is one undo step, ended only by its ✓ / ✕**, and nothing
> may change the selection while one is open (`document.inTransaction`).
> **Since Jan 1, 2027 (`docs/videoza.md` §6, §6b):** **(a)** a change that only alters how a clip *looks* must not
> rebuild the player — the editor publishes looks to `VZLive` and redraws the frame (`VEPlayback.redraw`); a new
> per-clip look goes in `VZLiveLook`, `vzLooks` **and** `vzStructure`'s blanking (the model test checks which is
> which); **(b)** the mesh warp runs on the graphics chip only through `VZKernels.meshWorks` (a self-test — change
> `vzMesh`, `meshOnChip` and the trial together); **(c)** an export is written in **stretches**, held at a frame
> when the app leaves the front and carried on when it returns (`VEExportGate`, `VEExportService.run`) — never
> cancel it on a background expiry, and nothing in `encode` may assume it runs to the end; the "Background GPU
> Access" entitlement was left out until Jan 1, 2027 (third round) (see (m)); **(d)** standard-range pictures in an HDR
> frame are multiplied by `VZHDR.lift`, a factor measured on the device — don't hard-code it; **(e)** the preview's
> zoom is a transform of `VEPreviewUIView.stage` only and must never reach the document.
> **The app was first built and run on an iPhone on Jan 1, 2027** (two screenshots; `docs/feature-notes.md` §15.3) —
> what followed it has *not* been run. From that round: **(f)** the editor draws **its own top bar**
> (`VEEditorView.topBar`; the navigation bar is hidden — items in `.toolbar` overlap on iOS 26); **(g)** a picture
> filled to a frame is an `.overlay` of the frame's shape then `.clipShape`, never in a stack with it
> (`VECoverThumb`); **(h)** glass (`VZGlass.swift`) only on floating controls, never tiles / lists / panels
> (`docs/videoza-design-research.md`); **(i)** a clip's first stage runs **erase → lens → retouch → contort →
> camera** (`VZFX.shape`), all in linear extended-range light so HDR survives — no 8-bit raster or 0…1 clamp there;
> **(j)** `Videoza/Videoza/Music/` (30 tracks + `vzmusic.json`) is **generated by `python3 mac/videoza_music.py`**
> — never edit by hand; **(k)** Photo Browser asks the **order** before sending several videos
> (`VideozaOrderSheet`; `VideozaSend.arrange` is tested) and the order must survive to Videoza's timeline.
> **Jan 1, 2027 (third round) (`docs/videoza.md` §6b):** **(l)** exports belong to the app (`VZExportCenter`, a queue), not to the
> editor — `VEExportProgressView` takes a project copy, package and store, never the session; **(m)** an export
> asks for a `BGContinuedProcessingTask` (`VZBackgroundExport`; the Background GPU Access entitlement **is** now in
> `Videoza.entitlements` — if signing fails on it, add the capability in Xcode or delete the key) and, when the
> app is left, carries on **with the chip**, else **on the processor** (`VZRenderMode`; never a retouched project),
> else **holds** — **no export frame may be drawn on the chip in the background without its grant**; **(n)** in
> the editor glass is only over the video (clear, dark layer beneath) — its own rows' buttons are solid.
> **Jan 1, 2027 (fourth round) (`docs/videoza.md` §6d):** **(o)** a person's outline is **made grey where it is
> made** (`personMask`: Vision's one-channel mask is red-only to Core Image) and, for the background tools, drawn in
> by `VZRetouchRender.edged`; the background is blurred *without the people in it* (`backdrop`); the blur's radius is
> `VZBackdrop.blurSigma` only — never change what `blurCurve` 1 or 2 means (saved clips keep their look), a new scale
> is a new number; **(p)** Videoza finds bodies with `VZBodyFinder` (the same person kept to, a closer second look,
> lost joints carried ≤ `mostCarried` frames, per-joint steadying) — Photo Browser's `BodyPose.detect` is left as it
> is; **(q)** a clip plays backwards only from its **reversed copy** (`VZReverser` → `media/derived/<id>.reversed.mp4`,
> picture only, the original only read): a timeline time becomes a video time through `VEClip.sourceTime(atOffset:)` /
> the compositor's `shotTime`, never `sourceRange.start + offset`; a missing copy is made again on opening
> (`remakeReversedCopies`) and **an export refuses rather than write the clip forwards**.
> **AI Director (Jan 1, 2027, fifth round) — read [`docs/videoza-ai-director.md`](docs/videoza-ai-director.md) before
> touching `Videoza/Videoza/AI/`.** Video generation / editing through the owner's Astria account (Seedance 2.6
> default; the edit families; Seedream 5.5 for frames — all from Astria's live catalog, `GET /cli/models`).
> **(r)** nothing about Astria is in the code that its own CLI, catalog or docs don't state — no invented field,
> output length, price or progress (those three aren't published: the screen says so); **(s)** files go by Astria's
> direct upload (`POST /api/direct_uploads` → `PUT` → `signed_id`) through iOS background transfers
> (`VZAITransfers`), never inside the request and never to a public address; **(t)** the request that costs money
> (`VZAIDirector.send`) goes **once per job**: `sendStarted` on disk before it, the prompt id the moment it answers,
> the job's own `Idempotency-Key` on it and on any repeat, and an answer that never came (`.unknown`, or a relaunch
> with `sendStarted` and no id) is *looked for* at Astria and **never sent again by itself**; **(u)** a result is
> never applied by itself and never overwrites: it is copied into the project's `media/`, and a clip that replaced
> something keeps that clip whole in `extra` (`aiOriginal`; **Original** in the clip's tools) with the original's
> sound linked (`aiSound`, played by `VECompositionBuilder` on its own track); **(v)** the key is in the Keychain
> (`VZAIKeychain`), nothing in `AI/` logs, and Photo Browser is not depended on (its one way in is Create AI Video, below); **(w)** `VZAICore`,
> `VZAIClient` and `VZAITimeline` are Foundation only and tested on Linux — `sh Videoza/tests/ai/run.sh` and the
> model test — keep them so; **never test against Astria without the owner's say (it spends their balance).**
> Not built: an overlay track / masked compositing, a Live Activity. **First run on the iPhone against Astria on
> Jan 1, 2027: the whole path worked up to the download** (`docs/videoza-ai-director.md` §11) — **a prompt's `images`
> is everything it made, not "the video"**: choose with `VZAIReply.candidates`, judge the file by its own bytes
> (`sniff`) and name it for what it is, never take `images[0]` or trust an address's ending.
> **Create AI Video (Jan 1, 2027; `docs/videoza-ai-director.md` §12)** — the one thing Photo Browser has for AI
> Director: selection bar ▸ More / a photo's or video's long-press / viewer ⋯ → `Library.createAIVideo` — Send to
> Videoza with `VideozaLink.Handoff.purpose = "ai"` (optional field; Photo Browser still sends nothing to Astria and
> only reads the files). In Videoza the items become a project's **media, not clips** (`VZHost.receiveReferences`,
> `aiImportReferences` → `document.updateMedia`, no undo step; `VZNotes.aiReferences`), the editor opens with AI
> Director up (`opensAI`) and the form fills its references itself (`VZAIFormModel.readReferences` — a video is
> **read where it is**, never copied or cut). **A reference video is a stretch** (`VZAIPicked.start` / `seconds` /
> `full`, `VZAITrimSheet`, staged as `VZAIDraft.Stage.stretch`): don't go back to copying the file whole. A model
> is only ever pre-chosen **with its reason shown** (`takeReferences`, `familyNote`) — never after the person chose
> one. The result goes back as the file it is (`VZSaver.handOver`, Review ▸ Save to Photo Browser; references' tags
> + "AI"). None of these screens has been run.
> **Mimic All Metadata / Make HDR (Jan 2, 2027; `docs/feature-notes.md` §15.11)** — Photo Browser,
> `MediaMimic.swift` over `MimicMath.swift` (Foundation only, tested: `sh docs/mimic-tests/run.sh`): a video new to
> the drive (from Videoza — `VideozaReceiveSheet`; from the Astria.ai Browser, which now lists, plays and downloads
> **videos** — `AstriaVideoSheet`, `AIExtend.downloadVideo` / `placeVideo`, named by its own first bytes) is made
> like a file the person picks (`MimicOptions`, `MimicFilePicker`). **The video is filed first, as it arrived, and
> changed there** (`Library.applyMimic`: temp beside it → `replaceInPlace`, or renamed in when its container must
> change — an MP4 mimicking a `.mov` becomes one; HDR is always `.mov`) — never make-then-file, and a failure
> leaves it as it arrived. Mimic is a **pass-through** (never a re-encode) and never copies a Live Photo's pairing
> (`MimicMath.drops`) or Favorite / To AI; the reference is only read. Make HDR needs an HDR **video** as the
> reference, re-encodes through Core Image in half-float linear light (no 0…1 clamp anywhere in `HDRMaker`), takes
> the reference's white (**measured**, `HDRMaker.white`) and peak (`tone`), and **is called HDR only if the written
> file's own track says so**. Change the curve only in `MimicMath.Tone` (its `polynomial` is what Core Image is
> handed; the test checks they are one curve). A video that is HDR already is never "made HDR" again, and
> `MediaMimic.place` replaces in one step or not at all (the video may be the only copy by then). An Astria entry
> that doesn't say what it is is asked for its **first bytes only** (`AIExtend.leadingBytes`) and a video's poster
> has its own cache file (`.video.jpg`). In Videoza, Review ▸ **Edit It First…** puts a result in the editor
> (`VZLaunch.ai`, `pendingAIEdit`, `VZAIReviewHooks.leave`) so Export's size and frame rate apply before Save to
> Photo Browser (`docs/videoza-ai-director.md` §13). None of it has been run.
> **Two faults seen on the iPhone (`docs/videoza.md` §6f):** **(x)** the preview's retouch works at the size the
> preview draws (`VZFX.side(… shown:)`) — never a fixed small size again — and a proxy is only for a drive that can't
> deliver the video (`needsProxy`), at 1080p; **(y)** in a tool panel the ✕ / title / ✓ row is **under** the controls
> (`VEToolSheet`) and the editor has `.defersSystemGestures(on: .bottom)`: nothing that is *dragged* goes in the
> bottom row of the screen (iOS takes a drag there for "switch apps"); **(z)** **nothing under the editor's picture
> may be squeezable**: the picture has `layoutPriority(1)` and takes every point the rows below don't insist on, and
> `.frame(minHeight: N)` means "N will do" — the tool panel was given 72 pt and drew its controls centred on that,
> over the timeline and off the screen. A row or panel there has a true height or
> `.fixedSize(horizontal: false, vertical: true)` (`toolArea(room:)`, `VEToolSheet(most:)`); **AI Director's way in
> is the gradient AI button in the top bar** (`openAI`), besides the tool rows.

## What this is

**Photo Browser** is a native iOS/iPadOS app (SwiftUI) for browsing and managing
photos and videos that live in a **folder on an external drive** (or any
file-provider location), rather than in the system Photos library. You point it
at a root folder; it walks subfolders like albums, generates thumbnails, lets
you view/zoom/scrub media, edit metadata, label items (Favorites / "To AI"),
import from and export to the Photos library, and move whole folders between
drives — all while keeping per-item labels and captions attached.

There are no third-party dependencies — it is pure Apple frameworks. A core
design value is **offline, on-device, privacy-preserving** browsing: nothing is
ever uploaded, and the app reads only the one folder the user explicitly grants
access to. The network exceptions are both opt-in and *download-only* (never
upload): "Add from MEGA" pulls photos/videos from a user-pasted public MEGA
folder link, and "Browse taylorpictures.net" browses that public Coppermine
gallery and downloads whole albums into a drive folder. Outside those explicit
actions the app makes no network calls.

> History note: the project grew over ~50 commits from a simple browser into a
> Photos-like app. An earlier repo layout kept the app under an `ios-app/`
> subdirectory (built with XcodeGen, bundle id `com.example.photobrowser`) and
> also contained an unrelated Python forum-crawler. **This repo is the cleaned-up
> version** — the iOS app is at the root, built from a committed `.xcodeproj`
> (no XcodeGen), bundle id `jayymei.PhotoBrowser`.
> If you see references to `ios-app/` or `project.yml`, they are stale.

> **Mac companion (`mac/`): *Photo Browser for Mac*** — a separate Python/PySide6 desktop app
> (`mac/photo_browser.py`, menus in `mac/menubar.py`): a Finder-like window onto the same SSD, sharing tags,
> labels, covers and folder options with the iPhone through files on the drive. **It was called "Safe Finder"
> until November 2026** — older notes, commit messages and a few on-disk names still say so. Its name, settings
> and data folders live in one place, `mac/app_identity.py`, which also carries over what the app kept under
> the old name (settings, `~/Library/Application Support/Safe Finder`, logs, thumbnails, the Astria Keychain
> entry) and still reads the old on-drive folders (`.Safe Finder Staging`, `.Safe Finder Checksums`) and
> `"by": "Safe Finder"` — **never hard-code the app's name, a `QSettings(...)` or a Library path: use
> `app_identity.APP_NAME` / `.settings()` / `.support()` / `.logs()`.** Launch: `mac/Photo Browser for Mac.command`
> or `sh mac/build_app.sh` (icon: `mac/photo_browser_icon.png`, drawn by `mac/make_icon.py`). The first, smaller
> companion that used to have this name is `mac/bulk_editor/` ("Photo Browser Bulk Editor", `./run.sh
> --bulk-editor`). The Mac apps share no code with the iOS app — see `mac/README.md`. They are the only Python
> in the repo; keep it under `mac/` and don't add Python elsewhere.

### Feature surface (so you know where things live)
- **Browsing** — pick a folder → recursively scans it; square thumbnails for
  photos/videos; New Folder / rename / move; name search; sort by
  name/date/size/age; filters for type, media type (Selfies, Live Photos, Slo-Mo… — `MediaTypes.swift`), year (EXIF date), location (GPS reverse-geocoded to
  "City, ST" / "City, Country" with counts, via the place index), tags (recursive, with
  counts; several at once — a file must carry all of them, or any one with "Match any"; "No Tags"
  for what's untagged), resolution/HDR, age; the chip bar runs Favorites, Type, Format, Sort, Year,
  then the rest; **at Home every one of these filters looks through the whole drive** (the full
  index — `deepFilterActive` in `FolderView`), not just the top level;
  **"Videos at the Top"** — a folder's own choice (Sort menu tick, both apps): its videos listed before its photos,
  folders/highlights still first, each group in the sort's order. `Library.videosFirst` (path → stamp, + on / − off)
  ↔ the drive's `.Photo Browser Metadata/folder-options.json`, which Photo Browser for Mac reads and writes too
  (`FolderOptions.swift`, `mac/folder_options.py`; later stamp wins; `FolderView.filtered` ends in
  `Library.videosAhead`) — `docs/feature-notes.md` §6af.
  Favorites / "To AI" modes; a **Categories** filter on folders whose subfolders hold
  `gallery.json` sidecars (from `mac/pornpics_*.py` and `mac/imagefap_downloader.py`) — galleries
  must carry every selected category; the sidecars (`gallery.json`, `pornstar.json`, `search.json`)
  are hidden from listings.
  (`FolderView`, `GalleryCategories`)
- **Viewer** — photo pinch + double-tap zoom; custom `AVPlayer` video page with
  zoom, ms-precision scrubber, looping, HDR/res badge. Gestures: swipe L/R =
  prev/next, down = exit, up = info. Video double-tap zones: left/right third =
  ∓15s, center = zoom, lower-third left/right corners = step one frame
  back/forward (via `AVPlayerItem.step(byCount:)`; the lower-middle is excluded).
  Long-press the video center = Slo-Mo mode (4×/8× slower via `player.rate`;
  long-press again to turn off). **Right-edge thumb zone** (the last 44 pt of the width — the very edge only, `thumbEdge`; was 22 % — between the top
  buttons and the bottom bars — one-handed use): single tap = play/pause (a double tap there is still
  +15 s, so the tap waits out the double-tap); drag up/down = a truly invisible fine scrubber — nothing
  drawn on the video, only haptic ticks per second, and the player controls and viewer buttons fade away
  as it starts (a tap brings them back) (up = forward, ~1 frame per point, up to 4× on a quick
  flick; pauses while dragging, resumes after); a hold there does nothing; swipe up/down stand aside there, swipe
  left/right and the double-taps still work (`inThumbZone`, `handleThumbScrub` in `VideoPage`; AVPlayer
  pages only, not WebM). The camera button saves the frame to a "Screenshots" folder beside the video
  (HDR video → 10-bit HDR HEIC); **press and hold it for a standard-range PNG** instead — never HDR or
  HEIC (`AVAssetImageGenerator`'s SDR tone mapping, 8-bit sRGB, up to 4K, metadata kept;
  `FileActions.saveStandardRangePNG`). Slideshow mode. **WebM** (`.webm`) — which AVFoundation can't
  open — plays in a `WKWebView` `<video>` fed by a Range-capable `pbmedia://` scheme handler,
  and gets WebKit-drawn grid posters. (`ViewerView`, `ZoomableImageView`, `VideoPage`,
  `WebMPlayer`)
- **Info panel** (swipe-up) — date, device, dimensions, size, GPS →
  reverse-geocoded place, "Saved from" (xattrs), Age, inline caption edit, tags (one at a
  time, with suggestions). Tags are also applied from a thumbnail's long-press menu and the
  selection bar (`tagMenu`: "Add Tag…" first, then every tag alphabetically, `.menuOrder(.fixed)`).
  **Folders carry tags of their own** (long-press Tags menu, selection bar, folder Get Info): tagging or
  untagging a folder asks whether the items inside change too (`FolderTags.swift`; Photo Browser for Mac asks the
  same, `ask_inside`) — `docs/feature-notes.md` §6j.
- **Tags shared with Photo Browser for Mac** — the drive's `.Photo Browser Metadata/shared-tags.json` holds
  the tags by drive-relative path; Photo Browser for Mac (`mac/shared_tags.py`, ⌘T / sidebar Tags) edits it
  directly while the drive is on the Mac, and the app three-way merges it with `Library.tags`
  whenever it opens or gets the drive back, returns to the foreground, or a tag changes — base kept
  by the file's id (`tagSyncBase`), so removals cross too and a lost file never wipes anything.
  Every tag change must reach `noteTagsEdited()` (the tag setters and `persistAllPathKeyed` call
  it). **Favorites and To AI ride in the same file** (`labels`: path → ["favorite", "ai"]), merged three ways the same
  way — Photo Browser for Mac edits them too (right-click / ⇧⌘F / ⇧⌘A / sidebar Labels); every favorite/To AI change calls
  `noteTagsEdited()`; copies don't get them, moves carry them (§6h). **Tags also travel inside each file** (not on exFAT) in a private attribute
  (`com.photobrowser.tags`: path + tags when written — deliberately *not* Finder's tags, which are the
  user's and are left alone). A file new to the index (moved/copied in by Finder or Files) is squared
  with the store (`adoptCarriedTags` → `SharedTags.reconcile`): its tags are adopted, a move drops the
  old path's entry, a put-back file gets its tags back. **Anything that rewrites a file in place must
  keep the attribute** — `SharedTags.carriedAttributes` before the replace, `restoreAttributes` after
  (`replaceInPlace`, the metadata writers and `PhotoEditorIO.promote` do). **A new file made from one
  gets its tags** (`Library.copyTags`): copies, photo-editor Save as New, Edit/Extend with AI results
  (review, recovery, and Astria.ai Browser saves via `astriaPromptSources`). AirDropped `.pbgallery`
  archives carry a `.photobrowser-tags.json` sidecar (`applyArchiveTags`). Metadata backups sync with the
  drive first. (`SharedTags.swift`, `docs/feature-notes.md` §6h)
- **Editing** — crop/rotate saved **in place** over the original (no duplicate),
  preserving EXIF/creation metadata, under a best-effort background-task window;
  bulk **rotate** (180°/left/right, mainly to fix upside-down videos) on a
  multi-selection; metadata editor (capture date + location, photos & videos),
  album covers (from a photo or a video frame, with cropper), captions (app
  overrides + pull-in of embedded IPTC/EXIF). (`MediaEditor`) **Upscales** (1080p / 4K video, AI
  photo) run as background activities through `Library.enqueueUpscale` (`UpscaleQueue.swift`):
  a video upscale first asks for the frame rate (30 / 60 / source — the composition is retimed,
  no interpolation), everything that comes out upscaled gets the "upscaled" tag, and the outcome
  is an activity popup. Duplicate copies the original's metadata (labels, caption, tags) to the copy
  via `duplicateMetadata`. **Batch crop** (selection ▸ More ▸ Crop…, `BatchCrop.swift`): one crop drawn
  on a photo goes on every selected photo in place — as fractions of each photo (a fixed ratio keeps its
  shape) — and each gets the "cropped" tag; the Edit screen and the photo editor tag their crops too and
  remember them for "Last Crop". Photo Browser for Mac's twin: right-click ▸ Crop… (`mac/batch_crop.py`,
  `mac/crop_window.py`, same arithmetic — `docs/feature-notes.md` §6i). **Crop Out Screenshot Bars** (photos or a
  folder; `mac/smart_crop.py`, `mac/smart_crop_window.py`, §6bo): the picture inside a screenshot found by itself
  (`find`: the bar's own flat black read off the screenshot, lines mostly not that = the body, grown outward to
  the first run of nothing; JPEG ringing left off; rounded corners — a quarter-circle's black — trimmed; **black
  bars only**), every crop shown before it's written, the unsure ones (`Found.sure` — black on one side only, more
  than a bar coming off) unticked; Replace (one undo) or Save as new; cropped by `batch_crop.render`. **Change the
  detector only against the 2,500-screenshot trial's measures (§6bo-2)** — each "obvious" fix there broke
  something else first. In-place edits put created + modified dates back through `clone_drive.put_dates`
  (`batch_crop.restore_dates`). **A crop is only a crop (§6bo-3, measured on real iPhone HEICs)**: a HEIC crop
  begins on an even pixel (`batch_crop.on_colour_grid` — its colour is stored at half size; an odd start costs
  10–15 dB), a 10/12-bit HEIC keeps its depth (`_render_deep`), and `render(…, keep_hdr=True)` raises rather
  than save an HDR photo in standard range when its gain map can't be written back (`smart_crop.crop` passes
  it; the window lists such photos unticked; the other crop paths still fall back). `gainmap_helper.swift` has
  still never been compiled — don't assume HDR is kept. Photo Browser for Mac also has
  right-click ▸ **AI Upscale 2×** — real Real-ESRGAN (Upscayl's engine) on the Mac, in place or saved as a
  new "name (upscaled)" photo with the same metadata, dates and tags, tagged "upscaled" (`mac/ai_upscale.py`;
  photos over 12 MP too, in tiles, after a warning of how big they'll be — §6l); the iPhone's "AI Upscale"
  is Lanczos + denoise + sharpen. And right-click ▸ **Erase Area…** — boxes
  drawn once over a watermark/stamp on one photo, erased from every selected one (see-through marks taken
  back out, the rest filled; Save as New or Replace; tagged "retouched" — `mac/retouch.py`, §6o).
  And right-click photos or folders ▸ **Remove Watermark…** — the person's own see-through watermark, anywhere on
  each piece, once or many times, with words that change every piece ("2025 n498rfhd", "34987h34rtf98"): learned
  from a box round one copy, kept in a library (`~/Library/Application Support/Photo Browser for Mac/Watermarks`), then found
  by itself on later pieces **by its look** (ink, see-through strength, letter size, slant — `detect`), or exactly
  by template when the words repeat; every copy un-blended, so what's under it comes back; Save as New
  "(no watermark)" or Replace; tagged "retouched" (`mac/watermark.py`, `mac/watermark_window.py`, §6x).
  And right-click ▸ **Remove Objects…** — TouchRetouch-style: lasso/brush round anything and it's filled from the
  photo itself (multi-scale PatchMatch completion, `mac/inpaint.py`; window `mac/remove_window.py`; §6t).
  Photo Browser for Mac's **Send to CapCut** (⇧⌘K / right-click / a folder's CapCut ▸; `mac/capcut.py`, `mac/capcut_window.py`):
  CapCut opened and a floating tray beside it with the clips in timeline order to drag in at once (never writes
  CapCut drafts — encrypted and version-bound); the tray (and Import from CapCut…) brings CapCut's exports back into
  the clips' folder, tagged "capcut" + the clips' tags, optionally dated like the earliest clip — §6y.
  Photo Browser for Mac's **Convert WebP to JPEG** (right-click a folder / selected WebPs / Photos menu; `mac/webp_convert.py`,
  `mac/webp_window.py`): full resolution, quality 95, 4:4:4, ICC/EXIF/XMP and file dates kept, transparency onto
  white, animated left, never overwrites ("name 2.jpg"); originals to the Trash only if asked and after the JPEG
  checks out — then tags and Favorites/To AI move to the JPEG (`carry` + `carry_labels` + `forget`) — §6z.
  Photo Browser for Mac's **Photos view** (⌘3, the iPhone's square grid with video lengths) and its **viewer** (double-click:
  the window is the full height of its display and takes each item's shape at that height, bars above/below the
  picture — never over it — a resolution + HDR badge top right, ♡/✦ labels, zoom for photos and videos, a
  click-anywhere scrubber + play/pause; photos zoom, videos loop with Slo-Mo/frame step, Info panel, Save Frame,
  slideshow — `mac/media_viewer.py`, `mac/media_info.py`; **videos and HDR photos are drawn by macOS itself**
  — AVFoundation/AppKit through `mac/viewer_surface.swift`, a Swift library loaded with ctypes — so HDR looks as in
  QuickTime/Preview; Qt's player is only the fallback, §6p) and **Export All Frames** (`mac/frame_export.py` + `video_helper.swift` `frames`; same names,
  rates and standard-range/HDR choice as the iPhone; resumes only the same export, else "<name> 2") — §6p.
  Photo Browser for Mac's **thumbnails are made in the screen's colours** (`mac/thumb_color.py`, from `_ThumbJob._load`; Qt does
  no colour management): PQ/HLG photos tone-mapped to standard range, Display P3 converted by profile; the HDR curve
  is read from the **main picture's** colour box only (a gain-map photo's other items say PQ — never scan the file
  for it); `thumb_helper.swift` writes 8-bit sRGB; `thumb_key` versions HEIF/AVIF/JXL (no file reads there) — §6ag.
  **Its caches persist** (§6aq): thumbnails in Application Support/…/Thumbnails (`app_identity.thumb_cache`, **not
  Caches** — macOS empties that when space runs low), kept under 20 GB by `prune_thumbs` (least recently used first,
  daily); **View ▸ Cache All Thumbnails…** / a folder's Cache Thumbnails… makes them ahead
  (`mac/thumb_cache_window.py` → `Thumbnails.warm`; which files need one is decided on the walk's thread — §6aw); folder covers found by scanning and video lengths in `facts.sqlite` (`mac/facts_store.py`, `_Facts(kind=…)`)
  — every key carries a modified time, a cover is re-checked when handed out, "nothing found" is never kept.
  **In-place photo edits are undoable** (§6as): `batch_crop.write_in_place(path, data, label=…)` keeps the original
  first (`mac/edit_undo.py`, on the Mac) and the main window turns each finished job into an undo step — so any new
  in-place edit must go through `write_in_place` with a label, and a loop over many photos inside
  `edit_undo.batch()` / `batched(work)`.
  **Highlight folders** (the iPhone's bubbles — §6ar): `mac/highlights.py` says which folders are (profile records,
  the iPhone's backup, `folder-options.json` → `highlight` / `reviews`), `mac/highlight_strip.py` draws them above the
  file view (`Pane._load_bubbles`, read off the window's thread); the iPhone shares album highlights and Reviews
  folders through `FolderOptions.swift` (`albumHighlightStamps`, `reviewsStamps` — stamp them in any new setter).
  **Several folders at once**: `Pane.set_highlights` (one undo; `highlightable` leaves out profiles' folders) /
  the iPhone's selection bar ▸ More (`bulkAlbumHighlight` → `Library.setAlbumHighlights`).
  **A folder that's a bubble isn't also listed below** (§6bh, the iPhone's rule): `PaneModel.bubbled` ←
  `_show_bubbles` (not in a Reviews folder; View ▸ Highlight Folders in the List Too puts them back), so a bubble's
  right-click menu is the folder's whole menu (`_bubble_menu` → `_item_menu`, with `Pane._acting_on` standing in
  for the selection). Bubbles are a size up at the drive's top (`Listing.top`, `highlight_strip.HOME`) and play
  GIF covers (the delegate passes its tile to `folder_picture`).
  **Thumbnails arrive softly** (§6bj): a tile waiting for its thumbnail draws `draw_placeholder` (the file icon
  only when `Thumbnails.failed`), the picture fades in over `Thumbnails.FADE` (`opacity`; repaints through the
  `fading` signal, never `ready`; off with Reduce Motion — `reduce_motion()`); pinch / ⌘-scroll on the grid
  move the size slider (`Pane.zoom_gesture`, `resize_thumbnails`); the icon view's pointer tile is hovered.
  **Export All Frames warms the cache as it goes** (`export_all(on_frames=)` → `Thumbnails.warm`, own 2-thread pool,
  disk only; the window says "Thumbnails ready.") — §6aq-2.
  **HDR Videos** in the sidebar (`mac/hdr_videos.py`, collection `HDR`): every HDR video on the drives, by folder,
  kept on the Mac by path + mtime + size so later scans read only what changed.
  **The sidebar's sections fold** (a heading's click; `Sidebar.toggle_section`, `sidebar/collapsed` by `SECTION_ROLE`;
  HDR Videos and Empty Folders start folded) — never `expandAll` in a rebuild (§6cc).
  **Hide from Photo Browser** (⇧⌘J / right-click / Hide in Find Duplicates and Find Duplicate PNGs; `mac/hidden_items.py`):
  kept on the drive, out of sight — `folder_options` option `hidden` (path → stamp, later wins), left out by
  `PaneModel.filterAcceptsRow` unless View ▸ Show Hidden Items; Library ▸ Hidden Items (`HIDDEN`) shows them again;
  renames carry it (§6cc). **Find Duplicates' fingerprints are in SQLite** (`HashCache`, `dhash.sqlite` in Application
  Support — never back in Caches), exact groups are shown before the look-alikes (`scan(early=)`), and the last look
  is shown at once (`last_look`, `LOOK_VERSION`). **A dHash match is only a candidate** (§6ce): the same picture is
  confirmed at 32×32, evened out (`duplicates.fingerprint` / `same_picture`, ≥ 0.97 alike, ≤ 2 % apart) — always in
  Find Duplicate PNGs (`Match.close`), at Strict / Normal in Find Duplicates (Loose = the hash alone); the iPhone's
  Compare PNGs the same (`PerceptualHash.samePicture`, `PNGMatching.confirmed`) — keep the two in step.
  **The sidebar's Tags follow the active pane's folder** (§6ce: `Sidebar.show_tags_for`, `TagStore.under`): a click
  narrows the listing (`Pane.tag_filter` → `PaneModel.tag_hits`; several = all of them, or Matching: Any), kept going
  into folders inside, cleared elsewhere; in a collection / search it's every tag and a click shows its files.
  **Sort ▸ Video Length** (`"length"`: videos first by `facts()[0]` lengths, the order catching up as they're read).
  **Liquid Glass** (`mac/glass.py`, §6cd; Settings ▸ Look, `look/glass`, on by default): the sidebar an inset panel
  (`#SidebarGlass`), header tools in glass capsules (`Pane._glass_group` — put a new related tool button in its group),
  capsule buttons and search, a glass toast; imitated with gradients (Qt has no blur) — with it off, the old look exactly.
  **Settings… (⌘,) ▸ Sizes** (`mac/settings_window.py`, `mac/ui_sizes.py`): Text size (font + `scaled_sheet`), Tile size
  (`Pane.tile_px` — use it, not `icon_px`, for a tile's size), Interface size (`QT_SCALE_FACTOR` at launch, Relaunch Now —
  anything handing Qt coordinates to a native view multiplies by `viewer_surface.qt_scale()`), HDR photos and videos
  (Toned Down default / Full HDR / Standard Range — `viewer_surface.hdr_mode`, `Surface.setDynamicRange`).
  A Photo Grid folder's name is centred, wrapped (`wrapped`, ≤3 lines) and 5 % smaller (`NAME_SCALE`).
  Photo Browser for Mac's **true grid**: the Photo Grid (⌘3) and icon view at minimum spacing (`Pane.tight()`, View ▸ Tight
  Icons) fill the width in whole columns with pictures cropped square — `picture_px()` is a tile's picture side (not
  `icon_px`); the grid keeps its scroll-bar strip there (a `QListView` lays out a bar's width short otherwise).
  **GIF folder covers** (§6bf, both apps): a cover whose file is a `.gif` moves — same store, same
  `folder-covers.json`, told by the extension alone. Made by **Create GIF Cover…** (3–5 s of a video, 480 px, 12 fps):
  Mac — right-click a video / Video menu / viewer ⋯ (`mac/gif_cover.py` ffmpeg palette pass, `mac/gif_window.py`,
  `folder_covers.set_gif`; tiles play through `photo_browser.CoverMovies` — ≤14 on screen, View ▸ Animate GIF
  Covers); iPhone — viewer ⋯ / a video's long-press (`GIFCover.swift`: `makeCover`, `GIFCoverEditor`,
  `Library.setCover(gif:for:)`; `AnimatedCover` in `ThumbCell` / `BubbleCover`, frames at tile size, ≤10 moving —
  `AnimatedCoverSlots`). Keep cover GIFs small: both apps load a cover whole. **A moving cover takes no touches, so
  whatever holds it needs a `.contentShape`** (`AnimatedCover`, `bubble`) — without it a playing GIF bubble ignored taps. **A cover GIF is a square of the
  frame** (§6bi): `Framing(cx, cy, zoom)` — the same arithmetic in `gif_cover.py` and `GIFCover.swift` — chosen in
  the editor (Mac: drag the lit square, zoom by slider / wheel / pinch, "As a thumbnail" and "As a highlight
  bubble" previews cut from the playing frame; iPhone: pinch and drag inside the square, Tile / Bubble switch) and
  cut from the video's own pixels before shrinking; Mac's Save GIF… stays the whole frame. **HDR → standard range
  by ffmpeg is `mac/hdr_lut.py`** (a 3D LUT through `scale` + `lut3d`, in every ffmpeg — never `zscale`, which needs
  zimg and without it let HDR through unmapped and pale); `frame_export._ffmpeg_filters` uses it (§6bk).
  **The app opens on the "Extreme SSD" when it's plugged in** (`launch_drive`, Go ▸ Drives ▸ Open on Extreme SSD at
  Launch). **Anything under `mac/` read at run time needs an `--add-data` line in `build_app.sh`** — the built app
  has only what's listed (the Nebraska list wasn't, and the command silently did nothing).
  **Folder covers** (`mac/folder_covers.py` ↔ `FolderCovers.swift`): chosen cover, else first photo inside; shared
  through the drive's `.Photo Browser Metadata/folder-covers.json` + `covers/` (later `at` wins; `""` = removed,
  `at` 0 = automatic); the iPhone stamps chosen covers (`coverStamps`, `noteCoverChosen`) and merges in
  `syncFolderCovers` (from `syncDriveTags`). **Themes** (`mac/themes.py` mirrors `AppTheme.groups` — keep in step:
  Everyday, Nature, Vivid, Halloween, Thanksgiving, Christmas, Holiday — 84 looks, 27 typefaces; a look may carry a
  **wallpaper** (Santa, snowflakes, candy canes, trees, ornaments, presents, holly, gingerbread, stars) drawn once in
  `mac/wallpapers.py`, which writes `PhotoBrowser/Wallpapers.swift` (`python3 mac/wallpapers.py --swift` — never edit
  that file by hand); `Theme(dark, look)`, `THEME.on_accent` for anything drawn
  on the accent; `derive` keeps text / grey text / on-accent text above contrast floors — don't bypass it. Mac only:
  My Themes (`my_themes`), Follow the Seasons (`themes.seasonal`, `chosen_look` vs `current_look`), Surprise Me). **Search** (`mac/search_query.py`):
  phrases, `-not`, `tag:`/`#`, `is:`, `in:`, `date:`/`before:`/`after:`, accent- and separator-blind, words match
  tags too; names kept ~2 min (`NAMES`) so results follow the typing — forget them when files change. §6ah.
  Photo Browser for Mac's **Find Duplicates** (right-click a folder; `mac/duplicates.py`, `mac/duplicates_window.py`): the
  iPhone's exact / visually similar / similar-name groups, plus an Identical (SHA-256) check; a **keep rule**
  (`duplicates.keeper`: best / largest / resolution / oldest / newest, + a preferred folder) marks the copy to keep
  and drives Select Extra Copies (identical / exact / all shown); look-alike strictness; other files by bytes;
  several folders as one; trashed copies' tags and labels pass to the kept copy (`DupHooks.inherit`). It ticks,
  the person trashes — §6q, §6ak.
  **Smart Merge** (§6by; Tools ▸ Smart Merge Across the Drive… / a folder's Smart Merge Folders Inside…;
  `mac/content_merge.py`, `mac/content_merge_window.py`, `Pane.content_merge`): folders sharing enough identical
  files grouped (size → 64 KB ends → SHA-256 before any Trash), one recommended to keep everything (a downloader's
  record first, then a non-copy name, then the most); the person picks or changes it; groups start unticked, Select All / Deselect All covers every group found. Moves through
  `rename_tools.apply`; copies pass their tags on and go to the Trash with emptied folders — **every Trash item
  listed with its reason before the person agrees**, one Undo for all.
  **Places** (Go ▸ Places… ⇧⌘L; `mac/places_window.py`, `mac/geo_names.py`, `mac/places.py`, data in `mac/geo/`
  built by `mac/make_geo_data.py` — GeoNames CC BY 4.0, credit it): every GPS bin named offline by the nearest
  town; label order iPhone's (drive) → Apple's (optional, `places/refine`) → the table's, and **offline names are
  never written into the index**; search `place:` `city:` `state:` `country:` `near:` `is:located` (only these
  read GPS — `bin_now`; a plain word matches places already read); filter Country ▸ State ▸ City (`@cc:FR`,
  `@region:US.NY`); a self-drawn map (Natural Earth, no tiles). **People** (Go ▸ People… ⇧⌘E;
  `mac/people_window.py`, `mac/people.py`, `mac/faces.py`): YuNet + SFace through onnxruntime (models downloaded
  on first use, SHA-checked; detector BGR, embedder RGB), SQLite store **on the Mac only** (biometric data — never
  on the drive, never uploaded; the app never names anyone), grouping in `Store.cluster` with thresholds in
  `people.TUNING` (untried on a real library); confirmed faces, rejects and `apart` are the person's word and
  are never undone by grouping; a person has an id, the name is a column. Both are list-backed collections
  (`COLLECTIONS`, `PLACE`, `PERSON`) — add another kind the same way. Touch the People store only when its file
  exists (`_people_do`): the feature must cost nothing until used. §6al.
  **The viewer's controls fade** (`media_viewer._Chrome`: bars stay *outside* the picture — a widget over the
  native video view is never drawn — and the mouse is polled, not listened for). §6al.
  **Downloads go through `mac/net_fetch.py`** (`simpcity.fetch` wraps it): length-checked, resumable, retried
  with backoff, no cookies across hosts; records keep a `.bak`; a finished file reaches the drive via
  `net_fetch.put`. Don't add a bare `urlopen(...).read()` loop for a file. §6al.
  **Filters in force are chips** (§6bg): `Pane.active_filters()` is the one list of (name, how to take it off) the
  chip bar under the header is drawn from — a new filter gets a line there (and in `filter_summary` / `any_filter`
  / `clear_filters`). Back / Forward open their history when held (`_history_menu`, `go_steps`, `place_name`);
  Go ▸ Recent Folders (`recent_folders`, noted by `go(record=True)`).
  **How the Mac window talks to the person** (`mac/ui_extras.py`, §6ak): results go through `Pane.note(text,
  "Undo", fn)` (a toast; `_airdrop_noted` for steps still under way, ending in "…") — not a `QMessageBox` unless
  it's an error; anything reversible pushes onto `MainWindow.undo` (`Pane._undoable` / `_renamed`); an empty view
  explains itself (`Pane._update_empty`); every command is a menu-bar action (so it's in Find a Command… ⇧⌘P and
  Help ▸ Keyboard Shortcuts) built with `act(...)` — submenus with `submenu(...)` — and `QAction.MenuRole.NoRole`.
  Photo Browser for Mac's **taylorpictures.net** window (right-click the Taylor Swift folder; `mac/taylor.py`,
  `mac/taylor_window.py`): first a pass of the whole site against the whole folder (resumable; "N of your
  photos are on the site", albums you have all/some/none of), then the iPhone's browser with "already here"
  marks (by name, then by picture) and Download Missing; both apps share `Taylor Swift/.taylorpictures.json`
  (`TaylorRecord.swift`) — §7.4c. **The folder is one fixed place**: `Taylor Swift` at the top of the drive
  (`taylor.home`; `Pane.open_taylor(near=None)` — never the folder that was clicked). A photo is fetched until
  it's whole (`fetch_image`: 3 tries, `whole()`), failed albums stay on Try Failed Again, `download_album(only=…)`
  takes chosen photos, a missing photo opens in `taylor_window.Preview`, Newest Albums / `SiteIndex.new_since`
  (walks read the site afresh — `browse(fresh=True)` — and `refresh_recent` re-reads the newest albums), Return
  searches the whole site (`SiteIndex.find`), downloads tagged "taylorpictures.net" — §7.4c-2.
  Photo Browser for Mac's **Edit with AI / Create with AI / Astria.ai Browser** (`mac/astria.py`, `mac/ai_window.py`): the
  iPhone's Astria request path field for field (keep the two in step), key in the Mac's Keychain — §1.13.
  **Every Astria API call goes through `Client._send`** (never `self.t.send` to `BASE` directly): one `Gate` spaces
  them and holds them all when Astria's front door says wait; a refusal is named by `explain()` (a real Cloudflare
  check ≠ rate limit ≠ 413 ≠ gateway timeout ≠ Astria's JSON) and logged to `astria-requests.log`; a POST is sent
  again only when it can't have reached Astria (after a gateway answer, `find_recent_prompt` first) — §1.13-b.
  **Two ways to Astria** (`AutoTransport`): Python's networking, and — when the front door answers that with its
  browser check — the same request through the Mac's own curl (`CurlTransport`; key never on a command line);
  never make a request look like a browser's. **When both are checked it's the address**: the third way is
  `mac/astria_door.py` — a window with a real browser on api.astria.ai where **the person** answers Cloudflare's
  check, the requests then made by that browser (`AutoTransport.browser`, `set_browser_route`, made by
  `ai_window._door()`; never answer or skip the check in code) — §1.13-e. **Result pictures are on
  `mp.astria.ai`**, the same front door: when checked they come by that browser's own download (`Door._file`,
  `AutoTransport.hosts`), and a picture that can't be fetched says why (`Client.download_problem`) — §1.13-f. Astria Settings ▸ **Check Connection**
  (`check_connection`) says what each way gets and opens that window when it's needed. **Seedream 5.5** (tune 6000082) is the default on both apps, **pinned at 2K** like 5.0 Pro
  (`MODELS[...][2]`, `AIModel.fixedResolution`; there is no 3K tier) — §1.13-c. Mac only: the form's **Upscale
  results 2× (Lanczos)** (`astria.upscale_2x`, `Job.upscale`, kept in the pending record so a recovery enlarges
  too; saved files tagged "upscaled" via `_tag_upscaled`) — pure Lanczos, nothing added — §1.13-d.
  **Save / Save All and Run Again close the results window** (said in a toast; kept-but-unsaved results are asked
  about once on Run Again, `ai/run_again_unsaved`).
  **Results are saved or discarded in the viewer too** (§6ba): a double-click opens them with **Save / Discard**
  in the bar — `media_viewer.Review` via `Hooks.review`, owned by the results window (`ai_window._Reviewed`:
  `_save_tile`, `_tile_saved`; tiles carry `saved_to`, and Save / Save All skip those). Every save writes the
  prompt **as typed** (`ai_window.said_prompt`; the pending record's `said`) — UserComment "AI-generated · Prompt:
  …" + Software "PhotoBrowser AI — <model>", the iPhone's two tags; `media_info.image_info` reads them back
  (`ai_prompt`, `ai_model`) for the viewer's Info. A done job's pending note is dropped once every result is
  saved or left out. **A batch's prompts are bulk** (`Job.bulk` → `astria.note_bulk`; older runs guessed by
  `bulk_guess`; `set_bulk` = the person's word) and the Astria.ai Browser's **Hide Bulk Edits** leaves them out.
  **Results can be edited before they're saved** (§6bx): a tile's pencil / right-click opens the full photo editor
  in **draft mode** (`EditorWindow(..., draft=fn)`: the result in `AI Drafts` on the Mac, **Use This Edit** hands
  the bytes back, nothing written to the drive); the tile's `data` is replaced (`original` kept for Take Back the
  Edit) and the edit's tags go on after the save (`_Result.on_saved`).
  **Never `QImage.fromData` a result** (§6bd): Qt silently returns nothing for a picture over 256 MB decoded (a 4K
  result with Upscale 2× is 11008×6144) — use `ai_window.decode_picture(data, max_side)` (ceiling raised, read at
  size, Pillow fallback); result tiles make their pictures off the window's thread.
  **Several photos, one prompt** (select photos ▸ Edit N Photos with AI…): a job per photo with the same prompt and
  settings, four at a time (`ai_window.LANES`), one `BatchResultsWindow` with every photo's results, Save All once
  they're all back (each into the "AI" folder beside its own photo), Try Again per failed photo. Photo Browser for Mac only.
  Photo Browser for Mac's **Astria.ai Browser** (`mac/astria_browser.py`): one painted, virtualised grid (`BrowserView`) by
  prompt or as All Pictures; listing paged and cached; search via `search_query`; a viewer with ← →; downloads
  four at a time with Retry, to a remembered `Destination` (this folder — live from `AIHooks.current_folder` — its
  AI folder, or a chosen one). **A download is the file as Astria made it** (`astria.save_download`: bytes
  untouched, the prompt / model / date / AI-made label added to its metadata only where missing — ExifTool, else a
  lossless JPEG/PNG splice) and gets the **AI** tag (`AIHooks.add_tags`). Don't re-encode browser downloads. §6aj.
  Photo Browser for Mac's **AI models** (`mac/ai_models.py`, `mac/ai_models_window.py`; Make AI Model… / AI ▸ AI Models…): a
  person, pet, object or style kept as its best varied photos (`curate`: 5–500 in, ~30 kept — blur, tiny and
  near-copies out, farthest-first), drawn by (1) **this Mac** — `mac/local_ai.py`: FLUX.2 klein 4B through **mflux
  pinned at 0.24.0** in its own uv-made environment, a child process per batch, the model's photos as reference
  images, settings by the Mac's memory (`plan`: 16 GB generates, **training needs 32 GB and isn't built**), every
  flag taken from that version's parser; (2) Seedream / Nano Banana on Astria — Create with AI opened with the
  photos as references (`Pane.ai_create(folder, settings)`); (3) a Flux LoRA trained on Astria
  (`astria.Client.create_tune`, the iPhone's `createTune`). A person's model records consent; outputs are marked
  AI-made. `AIModel.nanoBananaPro` / "Nano Banana Pro" added to both apps' lists — §6ai.
  **Randomized Clean Up** (right-click a folder / Photos menu ⇧⌘U; `mac/cleanup.py`, `mac/cleanup_window.py`, §6bb)
  — the iPhone's, run **in the viewer** with a bar under the picture (`media_viewer.Triage` via `Hooks.triage`:
  Delete ⌫ · Keep → · Favorite F, Back, Undo ⌘Z, Done). **A "delete" there is a mark, never a deletion**: files
  go to the Trash only from the finish screen (`cleanup_window.Finish` → `Pane._trash_now`), after the person has
  seen them and pressed Move N to Trash — keep it that way. Answers and marks are remembered per folder on the
  Mac (`cleanup.Store`); a favorite is the shared Favorite label, taken off again on undo only if Clean Up put it on.
  **The Dock icon** (`photo_browser.on_app_state`, §6ba): "active" reported while already active is a Dock click
  (a reopen) → `raise_all_windows()` always; the pointer test is only for inactive → active. Don't go back to
  deciding by the pointer alone — a hidden Dock's icons sit over our windows.
  Photo Browser for Mac's **menu bar** (`mac/menubar.py`) holds every command and its ⌘ shortcut (one binding per key —
  panes keep only Return/Space); the right-click menu groups a folder's tools under Download ▸ / AI ▸.
  Photo Browser for Mac's **Edit Metadata** (right-click ▸ Edit Metadata… / ⌘I; `mac/metadata_edit.py`, `mac/metadata_window.py`):
  capture date (set / shift / from name / from file date / to file dates), location, caption, title, keywords,
  creator, copyright, rating, camera, any ExifTool tag, strip — for many photos and videos or whole folders, written
  with ExifTool in place in the tags the iPhone reads (the downloaders' tags) — §6s.
  Photo Browser for Mac's **funnel** holds the iPhone's **Type / Format / Location** filters beside Size (`Pane._filter_menu`;
  Location via `mac/places.py`, keyed like the iPhone so the drive's `.Photo Browser Metadata/places.json` names
  photos without asking again; new places through `mac/geocode_helper.swift`, CLGeocoder) — §6u.
  **Media Types** (§6bw, both apps) — the Photos app's Selfies / Live Photos / Portraits / Panoramas / Slo-Mo /
  Bursts / Screenshots / Screen Recordings / RAW as a filter, each **read from the marks the camera left in the
  file** (front-camera lens, maker-note burst / capture type, CustomRendered, frame rate, "Screenshot" comment,
  names, RAW extension) — never guessed from the picture. The rules are `mac/media_types.py` and
  `PhotoBrowser/MediaTypes.swift`: **keep the two in step**. Mac: funnel ▸ Media Type (`media_kinds()` — facts
  "media-types", off the window's thread; `is:selfie` … in search via `Query.media`); iPhone: the Media Type chip
  after Year (`FolderView.mediaType`, `MediaTypes.types(for:)`, kept in `mediaTypes.json`; drive-wide at Home).
  Untried on real iPhone files.
  It also holds the iPhone's **Video Resolution / Photo Resolution / HDR Only** filters (§6ay): same bands as
  `VideoRes` / `ImageRes` (video by long side, photo by pixels; 12MP+ / 48MP+ are Mac extras), combined by
  `photo_browser.res_passes` (= the iPhone's `passesAdvanced` — keep the two in step); numbers from
  `media_info.spec` (header reads; ffprobe for WebM/MKV; None = unknown, never "Low-Res"), read off the window's
  thread and kept by `specs()` (`_Facts(kind="spec", lookup_off_thread=True)`, keyed path + modified time); the
  listing catches up on a timer (`Pane._specs_in`). Nothing is read until one of them is chosen.
  **Year** is in the funnel too (§6bl) — the iPhone's: `YearPass` counts every file's year under the folder
  (`year_of_file` = `taken_of`'s year), the listing shows that year's files and the folders holding any
  (`PaneModel.year` / `years`; unknown folders stay, unread files go by their file date); kept across folders
  (`_years_follow`); "in Subfolders Too" = the search `year:N` (`year_ranges`, `_matches_year`).
  **Age** is in the funnel too (§6be) — the iPhone's: opening it counts the ages under the folder, subfolders
  included (`AgePass`, off the window's thread), and choosing one runs the scoped search `age:N` (`Query.ages`;
  also typed: `age:20-25`, `age:>=30`). `age_of_file` = folder birthday → `taken_of` (the date inside, else the
  file's; kept in facts "taken"); a file with no birthday above it is never read. Signals that carry a dict keyed
  by numbers must be `Signal(object)`.
  The funnel opens with **Show: Favorites / Tagged / Not Tagged** (`PaneModel.labelled` — files and folders of the
  listing by the Favorite label or by carrying any tag; "… in Subfolders Too" runs the scoped search
  `Pane.search_here("is:favorite" / "is:tagged")` — §6bc), then **Folders: Show Favorites / Hide Favorites**
  (`PaneModel.folder_favs` — folders only, by the Favorite label; files are never touched), and Sort ▸ **Show Size** (View menu too) draws each
  folder's size after its name — "Ireland (2.1 GB)" — through `PaneModel.shown_name` / `size_suffix`: **draw names
  with `shown_name`, do everything else with `fileName`** (§6az).
  Photo Browser for Mac's **PDF viewer** (double-click a PDF; `mac/pdf_viewer.py`, QtPdf) has **Optimize for iPhone** (new
  "<name> (for iPhone).pdf": iPhone 17 Pro Max-shaped pages, margins trimmed, two-column pages read a column at a time,
  cut only between lines) and **Optimize for Mac** (trimmed pages, blanks dropped) — `mac/pdf_optimize.py`
  plans, `mac/pdf_helper.swift` draws vectors (Qt pictures as fallback) — §6v.
  Photo Browser for Mac's **Make Book PDF** (right-click a .txt/.md/.rtf, or File menu; `mac/book_window.py` → the person's
  `mac/bookify.py`, ReportLab): the text typeset like a printed book beside it, incl. an iPhone-screen page size — §6w.
  **Make Book asks "add pictures?" first, makes the book, then opens the Pictures window**
  (`mac/book_pictures.py` `PicturesDialog`): a picture goes **anywhere** — beside the text with the paragraphs
  flowing round it (`where: "beside"`, `side`; `bookify.Beside` = ReportLab's `ImageAndFlowables`), between two
  paragraphs, a page of its own after any paragraph, the front, a chapter's start/end, the end — at **any width**
  (`width`, a part of the text's width; ≤ `FLOAT_MOST` beside the text), with a caption. The window shows **the
  page as it will be** (`bookify.Draft.page`: the stretch of the book from that page's first element, set in
  ~0.1 s, with every paragraph's and picture's box — `el_boxes`, `pic_boxes`): click a paragraph, drag the picture,
  drag a corner. A picture is tied to its *paragraph* (element index), never a page. The book is then set again in
  place (`BookHooks.replace`; `bookify.make_book(pictures=…)`). Anything new that lays text out must keep
  `BookDoc._seen` fed (it's how pages and boxes are known). bookify's contents entries are links and the chapters
  are the PDF outline. §6w-3.
  **The PDF viewer follows a click on a contents entry** — real links itself (`follow_link`: this Qt's `QPdfView`
  doesn't), and contents pages that are only text by reading the clicked line and resolving the printed number
  (`mac/pdf_contents.py`: labels, folio offset, the chapter's title); a **Contents** list, a chapter menu, `[`/`]`,
  ‹ Back, ⌘G. The viewer re-derives `QPdfView`'s page layout (`_page_rects`) to map clicks — §6w-2.
  **The folder header** (§6bz; `mac/folder_header.py`, `Pane._update_folder_header`): a band in the theme's own
  colours (`band_colours`: its accent over its background, text kept at 7:1; `listing_top` so it fades seamlessly) with the cover, name, counts, Play / Shuffle (a
  slideshow), Favorite and ⋯ (`_here_menu`); off with View ▸ Folder Header (`view/folder_header`).
  **The browse page** (§6ca; `mac/browse_page.py`, `Pane.show_browse`): the empty search field's focus (or Go ▸
  Browse… ⌥⌘B) lays tiles over the listing — Albums (the drive's top as icons), the drive's highlight bubbles,
  recent searches, Media Types, Years, Places, People, Tags — each a whole-drive search; typing / Esc / going
  anywhere puts the listing back; Back or ‹ Browse returns to it (`back_to_browse`); off with View ▸ Browse Page When Searching (`view/browse_page`).
  **A folder come back to is where it was scrolled** (§6bv): `Pane.go` keeps each left folder's scroll value
  (`_scroll_at`) and `_restore_scroll` puts it back once the listing is long enough — on Back / Forward / up from a
  folder inside only; anything new that calls `scrollToTop` after `go` would undo it.
  Photo Browser for Mac opens as **one window**; **Split View** (header button, View ▸ Split View ⌘\\, remembered; `--to`
  forces it) adds the To pane and the Move/Copy bar for transfers (`MainWindow.set_split` — §6r); **Swap Sides**
  (⇄ in each pane's header, ⇧⌘\\ — `MainWindow.swap_sides`) trades what the two panes show. The viewer's ⋯ menu has
  **Edit with AI…** (`Hooks.edit_with_ai`) and **the pane's highlight follows the viewer** (`Hooks.shown` →
  `Pane._follow_viewer`) — §6at. **An HDR photo is never shown in standard range first** (`MediaViewer._held`,
  `HDR_HOLD_MS`; Qt's picture only when macOS's can't be had) — don't `show_image` a photo that's held — §6au.
- **PhotoKit** — browse iOS albums in-app, import into the drive folder,
  "Add from iOS Album" (import then delete the iOS originals), save drive media
  to Photos, capture/export HDR-preserving video frames. (`PhotosLibraryView`,
  `FileActions`)
- **Drive-to-drive transfer** — "Move Here from Another Drive…" recursively
  copies (4 concurrent), deletes originals, migrates Favorites/covers/captions
  to the new paths under a background-task window; "Re-link Favorites from a
  Drive…" re-attaches labels. (`DriveTransferView`, `FileActions`)
- **Copy** — "Copy to Folder…" (single item via long-press, or bulk via the
  selection bar's More menu) copies into a picked folder; copies are fresh files
  and carry *no* labels (the originals keep theirs) — except tags, which go with the copy
  (`Library.copyTags`). (`FileActions.copy`)
- **Pure File Transfer mode** — a switch on the pre-drive screen (and Settings) that
  turns the app into a plain phone→SSD conduit: thumbnails become memory-only (no
  disk cache), the downloaders / AI / pixel editors are hidden, background jobs are
  skipped; all file management (move/copy with duplicate detection, rename, delete,
  metadata, captions, labels) stays. (`Library.pureTransferMode`, see
  `docs/feature-notes.md` §5c.)
- **Appearance** — Settings ▸ Appearance: ready-made themes (everyday, Halloween, Thanksgiving, Christmas, Holiday
  sets) or a custom background (solid / gradient), accent colour, typeface and light/dark chrome;
  `AppTheme` (persisted by `Library.theme`), drawn by `AppGradient`, applied at the app root
  (`.tint`, `.preferredColorScheme`, `.fontDesign`, default font) and in the chip bar.
  (`AppTheme`, `AppearanceView`)
- **Home's highlight folders scroll with the page** (§14.6): `albumHighlightGrid` is the first thing inside
  `FolderView.grid`'s scroll view (`bubblesScrollWithPage`), not a band fixed above it — don't move it back into the
  fixed column (it isn't lazy there). Other folders' bubbles are as they were.
- **iPhone UI/UX pass (Dec 6, §14)** — a grid tile is one VoiceOver element (`EntryCell.spokenName` — add any new
  badge's words there, and to its `==`); Reduce Motion is honoured (`ContentView.arriving`, GIF covers stay still);
  a custom item thumbnail loads through `CoverImageLoader`, never on the main actor; the grid dismisses the keyboard
  on scroll. **Don't put `.autocorrectionDisabled()` / `.textInputAutocapitalization` on the folder screen for the
  search field's sake — it reaches every text field there.** §14.4 lists what needs a device (the SwiftUI
  instrument on `FolderView`, image decoding while scrolling, Dynamic Type, Undo in the toast). **Liquid Glass
  (§14.5)**: floating controls use `glassSurface` / `glassOverMedia` / `GlassGroup` / `translucentSheet`
  (`Glass.swift` — the system's glass on iOS 26, the old material before); not on grid tiles (hundreds of passes).
- **Local Folders — folders of the drive kept on the iPhone, and Sync Now** (`LocalSync.swift`, `LocalSyncView.swift`,
  `docs/feature-notes.md` §13 — **§13.2f is the current design**; research in `docs/local-sync-research.md`).
  `Documents/Local Folders` is a second root the app opens exactly as it opens the SSD (`Library.openLocalFolders` /
  `reopenDrive`, `isLocalRoot`), a pair's folder sitting there under its drive-relative path. Per pair
  (`Local Folders/.Photo Browser Sync/<id>/`): `manifest.json` (+ `manifest-before.json`) and `base-local.json` /
  `base-drive.json` = both sides **as they last agreed**; a change is what differs from that.
  **One command, Sync Now — both ways, per folder, only when its button is pressed. Nothing syncs by itself** (the
  owner's word, twice: don't bring back a schedule or a switch; what runs unasked is read-only — `Standing`,
  `refreshLocalStanding`, so each row's line is true). The button is in each Local Folders row, in `KeptFolderBar` at
  the foot of a kept folder's screen, and in its menus; several folders go one after another (`syncLocalNow` →
  `advanceLocalSyncQueue`, a review answered → `localSyncAnswered`). **One sync at a time** (`localSyncBusy`, press →
  last answer; every path out of `syncLocalNow` / `startLocalSync` clears it); a plan to ask about goes to
  `localSyncPending` and is shown by the screen in front (`FolderView.takeWaitingSync`, or the Local Folders sheet).
  **The rules are one table, the same both ways (`LocalSync.plan`)**: new → copied across; edited → replaces the other
  side's (older version to *that side's* Recently Deleted); changed on both → both kept, unless they are the same bytes
  (`identicalPairs` → `retimes`); **a deletion only ever travels to a file the other side left exactly as it was** —
  delete vs. edit keeps the edit; moves are moves (`matchMoves`), a renamed folder is one rename (`foldFolderMoves`).
  **The file work is `LocalSync.execute(plan, removing:, removingHere:, signal:, hooks:)` — no app in it — and it is
  run**: compiled with Swift on Linux against real folders, 56 checks incl. 240 rounds of random changes to both sides
  that must end identical with nothing added or edited lost. **Change a rule in `plan` / `execute` only against
  that** (`sh docs/local-sync-tests/run.sh`, with `SWIFTC` set — the engine with stand-ins, no Xcode needed). The app's side
  (`performLocalSync`) adds the drive's Recently Deleted (`trashForSync` → `trashItems`), the notes, the records.
  **Nothing is removed from the drive — or from this iPhone — without being shown and agreed to (§13.3a, §13.2f)**:
  a plan that `needsReview` goes to `LocalSyncReview` — every item with its reason (`explain`, `explainLocal`), each
  with a tick — and `performLocalSync(_:removing:removingHere:)` removes only what it is handed (no defaults; `[]`
  from any caller that hasn't shown the sheet). More than half a folder leaving one side → `alarm`: said first,
  nothing ticked. A run that removes nothing asks nothing.
  **Keep the guards**: `scan` builds paths **from names, never by comparing path strings** (the container is spelled
  `/var/…` and `/private/var/…`: a prefix test made a full copy scan as empty — that was "0 KB", and the sync not
  syncing); a scan that fails stops the run; a vanished local copy means "no base" (never "all deleted");
  `driveAnswers` before anything is taken as gone, `Outcome.lostDrive` writes nothing down; nothing leaves either
  side except via its Recently Deleted; a failed step keeps its old manifest entry; sizes on screen are **measured**
  (`LocalSync.measure`), unknown ≠ 0; file operations use each side's own spelling of a name (`actual`).
  Metadata: `makeMetadataSnapshot(root: folder)` of each side merged three ways as JSON (`LocalSync.merged`, mine
  wins) and put back by `replaceMetadata` — **its list of stores mirrors `restoreMetadata`: a new path-keyed store
  goes in both** — then `syncDriveTags()` carries it into the Mac's shared files. `refusals.json` / `folder-info.json`
  are merged file to file (`mergeRootRecord`). **A Not Her decided locally reaches her other copies on the drive at
  the sync that carries it** (`newRefusals` → `Refusals.copies`): her tag comes off each, and one in another of her
  folders is listed in the review (`LocalSync.adding`, a `Removal` with `outside`) — the same as `Library.notHer`
  does on the drive, keep the two alike. Covers, item thumbnails and "Videos at the Top" go by their stamps
  (`syncChosenPictures`). Thumbnails need no copying (the cache key is parent + name + mtime + size — a copy keeps
  both dates). **De-sync (§13.2e)**: `DesyncSheet` (checks `LocalSync.unsent`, offers Sync First) → `Library.desync`:
  the iPhone's copy deleted, the drive never touched. `rekeyRootIfRemounted` remembers the last path per root
  (`LocalSync.rootID`). **The app side and the screens have never been compiled or run on an iPhone.**
- **Christmas in the photo editor** (`docs/photo-editor-capabilities.md` §14a) — 50 stickers and 30 frames, drawn as
  vector shapes: `PhotoBrowser/ChristmasArt.swift` is **generated by `python3 mac/christmas_art.py --swift`** (drawings
  in `mac/christmas_art.py`, Swift drawing code in `mac/christmas_art.swift.in`) — never edit it by hand; the Python
  `frame_image` and the Swift `drawFrame` do the same steps, keep them in step. A frame is a list of layers drawn for
  the photo's own shape, carried through the pipeline as an `EditSticker` with `frameKey`. 22 festive fonts are
  bundled (`PhotoBrowser/Fonts/`, licences beside them — keep that file) and registered at run time
  (`TextRender.festiveReady`); 24 ready-made greetings and five Christmas text effects (`TextEffect.festive`).
  The same generator holds the **Cheeky pack** (22: bras, thongs, kisses, sparkles… — a sticker's `pack` field,
  `ChristmasArt.cheeky`, `ChristmasStickerPicker(title:stickers:)`; 66 drawings — lingerie, lace (`lace` / `dotted` / `scallops`), swimwear,
  and the girls, the `GIRLS` list drawn by `kiss_girl`: eight winking with a kiss, twelve with tongues out). It opens with **wordmark stickers** (four with sparkles: Victoria's
  Secret ×2, PINK, Aerie; nine plain: VS ×2, VS Fashion Show, Skims, PrettyLittleThing, ASOS, American Eagle,
  Lululemon, Nordstrom; plus 42 dressed in hearts / stars — `DRESSED` × `HEART_WAYS` / `STAR_WAYS`, six of each —
  the owner's request, private use): pictures, not drawings — a sticker's
  `image` names a PNG in `PhotoBrowser/Stickers/`, made by `python3 mac/christmas_art.py --pictures` from
  `mac/sticker_art/` (Wikimedia Commons' files, see `SOURCES.txt`). **213 sayings** (`SAYINGS`, `saying_image`:
  words in the bundled fonts, eight styles) are picture stickers too (`kind` "saying"); the picker switches between
  Stickers / Sayings / Logos and **its search field finds any sticker of any pack** (`ChristmasArt.search` over each
  sticker's `words`, made by `search_words` — add a line to `ALSO` for another word a sticker should be found by). Picture stickers are palette PNGs except the neon and gold sayings. **Effects** = the hearts / stars / sparkles round a saying or
  wordmark: each such sticker has a `plain` picture without them (`plain_name`, `plainRatio` keeps the words' size),
  switched in the picker and on a placed sticker (`setStickerEffects`). **Opacity** per placed sticker (both apps; iPhone `StickerItem.opacity` → `EditSticker.opacity`, faded in the pipeline; Mac the Text tab's Opacity slider). **Sticker
  handling** (`StickerOverlay`): drag to move; pinch / twist on the sticker or — with one selected — anywhere; a ✕
  and a one-finger resize-and-turn handle on the selected one; a 44-pt grab square; pack stickers are
  standard-range sRGB so they sit at ordinary white on an HDR photo (`preferredRange = .standard`,
  `ChristmasArt.pictureData`). **Stickers of one's own from free text**:
  iPhone `StickerMaker.swift` (`StickerRecipe`, `render` — Core Text outlines + path work + a Core Image edge; kept
  in Application Support/`myStickers.json`, the pickers' Mine part; never compiled); Mac `mac/sticker_pack.py`
  (packs, search, My Stickers — `saying_image` itself) and `mac/sticker_window.py` (picker + maker), a sticker being
  a `photo_text` layer with a `sticker` key. **Snapchat captions** (both apps, `docs/photo-editor-capabilities.md` §14b): Text ▸ Snapchat
  Caption — white words on a 60 % black bar right across the photo, in the bundled **Public Sans** (stand-in for
  Snapchat's own face), moved up and down only; sized by the photo's width — iPhone `SnapCaption` (drawn at the saved
  photo's own width in `stickerStage`, `EditSticker.caption`), Mac `photo_text` `SNAP_*` / `snap: True` — keep the
  numbers in step. The Mac build carries `PhotoBrowser/Stickers` and `Fonts`
  (`--add-data … :stickers` / `:fonts`; `christmas_art.FONTS_AT` / `STICKERS_AT`). **Take both folders out before the app is ever
  given to anyone else; no other companies' characters or artwork go in.**
- **Add from MEGA** — "Add from MEGA…" downloads the media inside a public
  `mega.nz/folder/…` link into a subfolder of the current folder, preserving
  structure. Pure-Swift implementation of MEGA's encrypted client protocol (no
  SDK). (`MegaImportView`, `MegaDownloader`, `MegaCrypto`)
- **Download from SimpCity** — on a person's folder (iPhone download menu; Photo Browser for Mac right-click):
  a simpcity.cr thread's goonbox photos (full size, via goonbox's `/api/images/<id>`), **pixhost** photos (thumbnail
  `t<N>`→`img<N>` when that server answers, else the show page's `image-img`; gallery links listed into their
  images — `SimpCityPixhost.swift` / `simpcity.pixhost_*`; kind "pixhost", `pixhost-<id>.<ext>`) and — with
  "Download videos" on — turbo videos plus the videos its posts link on pixeldrain, gofile, cyberdrop,
  bunkr, filester and fileditch (`SimpCityHosts` / `mac/filehosts.py`: host APIs, else the host's page in
  the browser; **gofile only through its own site** — never sign a gofile API request yourself, a stale
  token gets the IP banned; pixeldrain's hotlink-locked files come from another host or the person
  presses Download in the window) into `<person>/simpcity`, tagged "simpcity", own capture date kept else the post's date
  (XenForo's `data-timestamp` — `data-time` is a label); WebP → JPEG, photos under 250 KB upscaled 2×
  (Lanczos, tagged "upscaled"); **WebM → MP4 on the Mac** (`video_tools.webm_to_mp4`: ffmpeg, H.264 + AAC —
  AVFoundation can't open WebM, so the iPhone keeps its WebMs and Photo Browser for Mac's next run converts them); earlier
  downloads brought up to these rules once (`made`). **Zips** on pixeldrain/cyberdrop/bunkr (Mac only) are
  downloaded and unpacked as the run goes — photos and videos in as `<host>-<id>-<path in zip>`, the zip
  recorded with its `files`, never fetched again. **A video
  posted on several hosts is downloaded once** (`Dedup`: hosts' sizes up front, the server's size as a
  download starts, SHA-256 once in; other copies recorded `same_as`). Read in a real browser the person
  can see (DDoS-Guard/Cloudflare checks and the SimpCity login are answered there). **The record is on
  the drive** — `<person>/simpcity/.simpcity.json`, shared with Photo Browser for Mac — so neither app
  re-downloads what the other has. **Reaction scores**: each page read notes every media post's reaction
count (its reactions bar, not the member's sidebar "Reaction score") into the record by post; sort by
"Reaction Score" (Photo Browser for Mac) / "Most reactions" (iPhone, `SimpCityScores`); Photo Browser for Mac's right-click ▸
Get Reaction Scores re-reads a folder's threads for them alone. Page scripts are identical in Swift and
Python. **On the iPhone a downloader page's video must stay in its page** (`SimpCityPage.inlineVideoScript`, injected
before the site's scripts: the page scripts start a host's video to read its address, and a `<video>` without
`playsinline` takes the whole screen on an iPhone — each saved video "played" for a moment; §7.4d-5) — keep it when
touching `SimpCityPage`'s configuration, and don't fix such a thing by changing the shared page scripts. **Paced from each request's start** (`tiktok.Resolver.pace`, SimpCity `_pages`; limits still back off), dates
written through `simpcity.ExifPool`, saves every 60 s — §7.4b-3. First on the Mac (the iPhone since §7.4d-4): **Download: Everything / Photos only / Videos only**
(left-out kinds noted in `failed`, zips wait with the photos), a **Smallest file** size (`TooSmall`; left out =
`failed` + `small`, not fetched again while the minimum stays), and videos **already anywhere in the person folder**
skipped by exact size or by size ±1 % + length ±0.1 s (`FolderVideos`, `add_present`) — §7.4d-3. The minimum is
checked again on the file as saved (a WebM's MP4) and in Finder's megabytes (`sc.MB`). **Tags by the posts' words**
(Tags line; `POSTS_JS` = the shared script + `parts`, `near_texts`, `tags_in`) on new downloads, and on earlier ones
by **Get Reaction Scores and Tags…** or the window's **Get Tags** button (`get_tags`; `downloaded_tags` — never a download). Pixeldrain's hotlink captcha is the person's — never solved
in code. **Downloads per site** (Dec 21): lanes only resolve and hand files to `_pump`, which starts
them through `simpcity.SiteGates` — each site its own number at once and gap between starts (`SITE_POLICY`), grown
while it pays, halved with a pause on any 429/503 (§7.4d-3). Never speed up the page reading. A page read counts only when it is of the thread asked for (`showing` — the
browser still showing the home page had made a new folder's first run "Nothing new"). **Its temporary files are cleaned** (Dec 21): a run's end empties its temp folder
(`empty_dir`); launch sweeps leftover `simpcity-…` folders (`sweep_temp`, `LIVE_TEMP`) and its page cache over 512 MB
— **SimpCity's only**: never the thumbnails, the records, or other downloaders' caches (the person's word). **Since Dec 31 (§7.4d-4) the iPhone has the Mac's options too**: Download everything /
  Photos only / Videos only (`SimpCity.Kinds`), the smallest size, videos already in the person folder
  (`SimpCity.FolderVideos`), tags by the posts' words + Get Tags (`postsScript` — **identical to the Mac's
  `POSTS_JS`**; `nearTexts` / `tagsIn` / `downloadedTags`), and a smaller per-site pacer (`SimpCity.SitePacer`); the
  rules are `SimpCityExtras.swift` ↔ `mac/simpcity.py` — **keep the two in step**; zips and WebM → MP4 stay Mac only.
  **The threads are one shared list** (`mac/simpcity_threads.py` ↔ `SimpCityThreads.swift`): person folder → thread
  addresses (title, last page read, when) + the folder's Tags line, in the drive's
  `.Photo Browser Metadata/simpcity-threads.json` **and** on the Mac (`Application Support/…/SimpCity/threads.json`,
  merged with the drive's on every look — `Threads.sync`); later `at` wins thread by thread, a removal is a
  `"gone"` entry; only addresses, titles and page counts — never anything from a page. Mac: File ▸ Download ▸
  SimpCity Threads… (`simpcity_threads_window.py`); iPhone: download menu ▸ SimpCity Threads…
  (`SimpCityThreadsView`). Renames carry it on both. `sh mac/tests/simpcity/run.sh` (with `SWIFTC`: the iPhone's
  two rule files compiled on Linux and run against the Mac's Python). The iPhone's downloader and screens with
  these changes have never been compiled or run. (`SimpCityService`,
  `SimpCityRecord`, `SimpCityHosts`, `SimpCityImportView`, `mac/simpcity.py`, `mac/filehosts.py`,
  `mac/simpcity_downloader.py`; `docs/feature-notes.md` §7.4d)
- **Download from a Link (Mac)** — right-click a folder ▸ Download ▸ Download from a Link… (`mac/link_download.py`,
  `mac/link_download_window.py`, §7.4m): any address — a file-host file/folder, turbo, goonbox, pixhost, a file, any
  page — looked at, **every** file behind it listed (`filehosts.expand(…, every=True)`; the default stays videos and
  zips for SimpCity), the ticked ones downloaded into that folder **byte for byte under their original names**
  (`original_name`; the folder's `.link-downloads.json` + same name and size = "already here", else "name 2.ext"), optionally dated first (only files with no
  date of their own, or every file — `write_date`). `LinkWindow` subclasses `SimpCityWindow` without its `__init__`
  and reuses its browser/download methods — **a change there reaches this window too**. It has its own `_host_url` / `_host_file`
  (any kind of file, not SimpCity's videos only), bunkr's API asked from bunkr's own download page when refused
  (`_bunkr_api`), and gofile's subfolders rebuilt (`Entry.subdir`) — §7.4m-2. Look runs four links side by side
  (`look_queue`); downloads six at once, ≤4 per site, two tries each + a second pass (`_fetch_one`) — §7.4m-3.
- **Instagram / Facebook profiles in Photo Browser for Mac too** — right-click a folder ▸ Download Instagram/Facebook
  Profile… (`mac/social_downloader.py`, `mac/instagram.py`, `mac/facebook.py`, `mac/social.py` — ports of
  `InstagramService`/`FacebookService` reading the sites through `fetch()` from a hidden page in a logged-in
  Qt WebEngine browser). Facebook takes every uploaded and **every tagged** photo (walks stop early only after a
  full walk recorded in the record's `walked`; empty pages are re-read), upscales photos under 200 KB 2×
  automatically, and dates each file with its own upload time (`created(page, id)`, with the time zone); a run
  reads only what's new in an album it read to the end before (record `albums`: head/tail) and paces itself
  adaptively under 50 pages a minute (earned up to 75; spaced evenly from each read's start). **Meta's counted requests
  are never made faster than their limits** — speed comes from reading less and downloading wider (§7.4e-2; Nov 24:
  12 download lanes, 4 ExifTool sessions, the faster pace earned after 90 good reads — §7.4h-5). **Instagram (Nov 19, §7.4e-3)**: a run whose account number is known (`ig.known_user_id`: the record, else the iPhone's backup) makes no lookup call; a limited feed still gives the newest posts from the unscrolled page; a scrolled page stops at posts already here (`Enough`, the visit's `stop`); read usernames with `uname` / `text_of`, never `.lower()` on what Instagram sent. **Stories only** (Mac, Dec 19, §7.4e-4): stories and highlights,
no posts / tagged / reels, and the record's `last_updated` left as it was (`Record.save(stamp=False)`). Same
  file names and folders as the iPhone; files tagged "instagram"/"facebook"
  on **both** apps now; options to upscale photos 2× and videos to 1080p (`mac/video_tools.py`,
  `mac/video_helper.swift` = the iPhone's mux/upscale code, ffmpeg fallback). **The profile folder's
  `.instagram.json` / `.facebook.json` is the shared record** (`SocialRecord.swift` / `social.Record`):
  both apps read its ids into "already downloaded" and merge theirs in after a run, so neither re-downloads
  the other's posts — or ones deleted since. `docs/feature-notes.md` §7.4e.
- **Threads profiles in Photo Browser for Mac** (Mac only) — right-click a folder ▸ Download ▸ Download Threads
  Profile… (`mac/threads_downloader.py`, `mac/threads.py`): every photo and video a profile posted. **It asks Threads
  nothing itself** (the Depop way, not the Instagram API way): a browser the person signs in to, `fanfix.HOOK_JS`
  keeping what the page loads, `threads.Reader` looking for anything shaped like a post — an Instagram media object,
  read with `instagram.media`, **told by what it holds, never its type number**. Only posts whose own `user` is the
  profile's (replies' parents, quoted posts and suggestions aren't; reposts only if ticked, into `Reposts/`). Tabs
  are read from the page's own links and gone through Media → Threads → Replies, one scroll step per 1.5 s tick; a
  tab ends when it stops giving (`Reader.every`, the scroll no longer moving) or at `SEEN_RUN` posts in a row
  already known. Into `<folder>/Threads/<handle>/<code>[_n].jpg|mp4` (**not** `<folder>/<handle>` — the Instagram
  folder), tagged "threads", record `.threads.json` (a post is recorded only when all its files are in; `walked` =
  gone through to the end, what lets later runs stop early). File requests name the app (`threads.HEAD`), never a
  browser; refused ones go by the window's browser. Parsing is on the one reading thread — never touch the `Reader`
  from the window while `parsing`. Save Page Report writes the **layout** of what the page loaded
  (`threads.shape`), never values. **Never run against Threads** — the tab addresses, the signed-out wall and the
  data's exact shape are unconfirmed. §7.4l.
- **TikTok in Photo Browser for Mac too** — right-click a folder ▸ Download ▸ Download TikTok Profile… / Get New TikTok Videos
  (`mac/tiktok.py`, `mac/tiktok_downloader.py` — a port of `TikTokService`: tikwm, the same `<post id>.mp4` /
  `_<n>.jpg` names in the same `@handle` folder; a Cloudflare block is answered in a small browser in the window).
  A profile folder is recognised by its **shared record `.tiktok.json`** (`SocialRecord.Kind.tiktok`: ids +
  `likes` by post id — both apps read and write it), by the app's backup on the drive (`metadata.json` →
  `tiktokFolders`/`tiktokLikes`), or as an `@folder` of TikTok-id files. **Photo Browser for Mac lists the whole profile on
  every run so every video's like count is read again**; sort "Reactions / Likes", viewer Info ▸ Likes. Files
  tagged "tiktok" on both apps. `docs/feature-notes.md` §7.4b-2.
- **Photo Browser for Mac Rename / Remove Leading Spaces / Duplicate / Rotate** (`mac/rename_tools.py`, `mac/rename_window.py`):
  Rename… (F2); **Rename N Items… / Rename Files Inside…** — many at once by a pattern (`{n}` `{name}` `{date}`
  `{time}` `{folder}` `{camera}`…) numbered in an order (**capture date**, name, file dates, size), Find → Replace,
  every new name previewed, blocked when a name is taken outside the batch; names may trade places (`bulk_plan`,
  `apply_bulk` — two steps through passing names, with a consistent roll-back; §6ae); **Rename as IMG_ and MOV_ by
  Date…** (a folder's menu / File; §6cl) — `camera_plan` + `CameraRenameDialog`: photos `IMG_0001`…, videos
  `MOV_0001`…, the oldest first by the date inside each file, only names changed (bytes, dates, attributes kept;
  tags etc. via `apply_bulk`), a Live Photo's movie / a RAW+JPEG / `.aae` `.xmp` sidecars / a video's `-Cover`
  picture keeping the number of what they belong to — **don't number those separately**; right-click a folder ▸
  Remove Leading Spaces from Names… (files and folders, listed first, never onto a taken name); Duplicate (⌘D); Rotate ▸ Left/Right/180° (photos via `batch_crop`, videos by display
  rotation with `ffmpeg -c copy` — no re-encode). **Any rename Photo Browser for Mac makes must go through
  `rename_tools.apply` / `apply_bulk`**: it re-keys the shared tags/labels (`TagStore.renamed`) and appends to the drive's
  `.Photo Browser Metadata/renames.json`, which the iPhone applies to its path-keyed stores on the next drive open
  (`RenameJournal.swift` → `applyMacRenames` → `itemsMoved`, called from `syncDriveTags`). §6aa.
- **Photo Browser for Mac Upscale Video** — right-click videos ▸ Upscale Video… : 1080p or 4K (never down), source / 30 / 60 fps,
  replace or save as new "name (1080p).mp4", tagged "upscaled" (`video_tools.upscale`, `mac/video_upscale_window.py`;
  the helper's AVFoundation code, else ffmpeg with HDR kept as 10-bit HEVC). §6ab. **4K is HEVC; the Mac's video
  hardware first** (`encoders()`: VideoToolbox, then x264 "faster"); an attempt that fails early hands on, one that
  fails late never restarts; no faststart; a free-space check (`estimate`, `_room`); caffeinate; a window of its
  own — §6ab-2.
- **Photo Browser for Mac photo editor** (⌘E / right-click ▸ Edit ▸ Photo Editor… / viewer ⋯; `mac/photo_edit.py` the
  arithmetic, `mac/photo_text.py` text layers drawn with Qt, `mac/photo_editor_window.py`): one `Edit` (dataclasses →
  dict) rendered on a small copy by a worker thread and on every pixel at save — **radii are fractions of the long
  side**, order fixed (strokes → face → geometry → look → adjust → blur → frame → text), strokes stored in the
  original's coordinates. 52 filters are recipes of the sliders (`LOOKS`); brushes incl. Heal (`inpaint`) and Reshape
  (`_Warp`, one resampling); face tools from `faces.detect`'s five points; numpy + Pillow only. **Saving goes through
  `batch_crop.encode_like` + `write_beside` / `write_in_place`** (HEIC stays HEIC, profile, EXIF, GPS, dates, xattrs
  kept) — never another way; tags carried, tagged "edited". Save as New / Overwrite Original / Save and Upscale
  (`UpscaleChoice`: model, 2–4×, texture → `UpscaleRun(factor=…)`). HDR photos are saved in standard range. §6am.
- **HDR gain maps stay with an edited iPhone photo** (`mac/gainmap.py`, `mac/gainmap_helper.swift`): read in
  Python (pillow-heif aux image; a JPEG's second picture), written by ImageIO through the helper (its own file;
  **never compiled yet**), carried by **`batch_crop.encode_like(src, im, gain=…)`** — `"same"` (pixels didn't
  move), `"local"` (things were removed: the map is filled in there), or a function that does to the map what was
  done to the picture (`photo_edit.gain_through`); `None` drops it. **Anything that moves pixels must pass the
  function, never "same".** Falls back to the plain save (`src.gain_kept` False). The editor also has Edits ▾ —
  Copy / Paste Edits, My Looks (`photo_edit.transferable` / `apply_to_file`, `Pane.paste_edits`) — and a
  histogram. Menu commands are disabled only while their menu is open (`menubar.rest`) and re-check when run; a
  long job's window sets `running` / `saving` / `working` / `busy` so Quit asks (`MainWindow.busy_windows`).
  Shared JSON on the drive is read with `net_fetch.load_json` and backed up before a write. §6an.
- **Mac follow-ups (Nov 15, §6an-2)**: a **Heal is decided once, on the copy shown** — anything that renders
  strokes on the full photo passes `guide=pe.guide_of(image)` to `photo_edit.render` / `retouched`
  (`inpaint.remove_region_as` carries the fill; `_Renderer._stroked` does the same for the preview sizes).
  **Edits can be opened again**: Save as New keeps the `Edit` on the Mac (`mac/edit_history.py`, by the copy's
  path, valid only while copy and original are unchanged); Edits ▾ ▸ Edit Again from the Original, then
  "Update the Edited Copy". **Batch rename**: `apply_bulk` makes one rename and one journal line per file
  (`_units`: paths in a safe order; only a true swap uses a passing name, and a swap that fails is put back
  whole); names are compared with `rename_tools._key` (NFC + case) and `samefile`. **Find Duplicates**: exact =
  size + dimensions + first/last bytes; a numbered series isn't a name group (`named_as_copies`); `Group.changed`
  is checked before the Trash; bulk ticking only of `Group.bulk` groups already listed. **People** follows
  transfers and a re-rooted drive (`Store.note_drive`, `_people_drives`). **Places**: `@bins:…` collection
  argument for a clicked circle; `near:` a country/state means in it; `-near:`. **Long-running programs** are
  started with `children.OWN_GROUP` and `children.track`/`tracked` (never a bare `Popen` for ffmpeg, mflux or a
  helper); `video_tools.upscale` falls back from the helper to ffmpeg and keeps both dates.
- **Photo Browser for Mac collages** (select 2–9 photos ▸ Make Collage…; `mac/collage.py`, `mac/collage_window.py`): generated
  row/column layouts (≤40 per count), 32 shapes, sRGB out (JPEG/HEIC/PNG); takes the oldest photo's date and place
  and every photo's tags + "collage". **Stitch Videos** (select ≥2 videos; `mac/video_stitch.py`,
  `mac/stitch_window.py`): stream copy when the clips are the same kind, else re-encoded onto one canvas; the result
  takes the **oldest dated clip's date** (metadata + file dates), the place, that clip's camera details, and every
  clip's tags + "stitched"; ffmpeg first, `mac/stitch_helper.swift` (separate from `video_helper.swift` on purpose,
  never compiled yet) without it. §6am.
- **Receive from iPhone** (File menu ⇧⌘I; `mac/airdrop_receive.py`, `mac/airdrop_window.py`): AirDrops land in
  ~/Downloads, recognised by the quarantine agent `sharingd`; moved into the drive's existing "From iPhone" folder
  (`find_destination` — found, remembered, never created unasked) via `net_fetch.put`, **read back and SHA-256
  compared before the original goes to the Trash**; `Watcher` in `MainWindow` offers new arrivals in a toast
  (`airdrop/auto` moves them). The viewer steps frames with buttons / `,` `.` / ⇧←→ and has ⋯ ▸ Use as Album Cover
  (a video's current frame, `Pane.cover_from_viewer`). §6am.
- **Clone Drive to a New SSD** — File menu / `mac/clone_drive.py OLD NEW --apply`: the whole drive copied to a new
  (APFS) one, old drive read-only, every file read back and checksummed before it gets its name; creation dates
  (`setattrlist`), mtimes, xattrs, flags kept; dot-records (`.Photo Browser Metadata`, download records, `.Trash`)
  copied, macOS junk and exFAT workarounds not; resumable, never overwrites (only brings its own outdated copies up
  to date); `compare` (+ `--deep`, re-copy) and a report with the iPhone steps (Back Up Metadata Now before, same
  drive name → `rekeyRootIfRemounted`, else Restore from the Drive's Backup). **Dates go on through `put_dates`**
  (creation + modification in one `setattrlist`; a bare `utime` after a creation date pulls it back to the
  modification date on macOS — never add one); "COPIED, but not with the same …" items are there, only a date or
  attribute differs — **Match Dates and Attributes** / `--match-dates` (`match_details`) puts them right. The clone
  keeps each written file's checksum on the new drive (`.Photo Browser Checksums/checksums.tsv` — APFS has none for
  file contents); **Check Files** / `--check` (`check_drive`) finds files gone bad, `--record` covers new ones;
  `keep_awake()` (caffeinate) wraps every long run. §6ac.
- **Fanfix in Photo Browser for Mac** (Mac only) — right-click a folder ▸ Download ▸ Download from Fanfix… (`mac/fanfix_downloader.py`,
  `mac/fanfix.py`): the person's own purchased content from Fanfix creators, from a logged-in Qt WebEngine browser,
  **everything through that browser** (fanripper's documented model — its code is closed and its licence forbids
  taking it apart; don't): a script injected at document creation keeps every data answer the page loads (JSON
  *and* Next.js RSC streams / inline `__next_f` chunks; Firestore values made plain), the page is reloaded and
  scrolled to its end while what it *shows* is noted too, and **files download through Chromium's own download
  manager** (Cloudflare's clearance is the browser's — `urllib` gets the "Just a moment…" page; a web page that
  comes down is refused). Bought beats locked (`isPurchased` over `isLocked`). Creator pages are `/@handle`; Home
  Feed / Purchases (`/gallery`) / Messages sort into each creator's folder. Named by media id, tagged "fanfix",
  record `.fanfix.json`. **Fanfix's own media objects first** (`_take_asset`, learned from a real troubleshooting
  file: `messageAssets[].asset` with `sourceUrl` = the original; data via Next.js server actions): a chat is read
  upward through its whole history, Messages ▸ Download reads every chat; avatars (`static.fanfix.io/Public`,
  chat-list `imageUrl`, `/@` links, `_thumbnail`) are never media, and the earlier version's avatar files are offered
  for the Trash. **Bought pay-per-view is delivered only as FairPlay/Widevine DRM (photos too): counted, never
  downloaded — DRM is never worked around** (also DRM playlists and `encv`/`pssh` MP4s). §7.4f.
- **Exclusive content + To Delete (Mac, Nov 16)** — the Mac's Instagram and Facebook downloaders take subscriber-only
  ("Exclusive") content the login subscribes to and tag it **"exclusive"** (`social.Item.exclusive`): Instagram posts
  without a shortcode or flagged by their own keys, and the subscriber story reel; Facebook's **Subscriber Hub**
  (the iPhone's `collectSubscriberHub`, ported: `facebook.hub_urls`). Detection (`social.is_exclusive` /
  `is_locked` / `exclusive_in_text`) reads only the post's own keys, never a nested person's; a locked preview is
  never downloaded; earlier downloads are tagged when met again (`("tag", paths, tags)`). Not run against the real
  sites. **Facebook's hub is read first** (the profile's subscriber tab found and opened in the window's browser, the
  watcher on run-opened pages marked `#pbwatch`), **Only exclusive** stops there; the run's generator steps on its own
  thread (`_Runner`) and saves are one `add_each` every 90 s (retags of earlier downloads wait for it too) — never
  parse or save per item on the window's thread; from the hub only posts' sets (`pcb.`) are walked, never an album
  (§7.4h-2, §7.4h-3). **Most profiles have no hub and the run must reach their photos anyway** (§7.4h-4): the hub
  is a choice (`Options.exclusive` ← the "Exclusive content" box), `_hub` returns None for "none" (kept in the
  record's `hub`, not looked for again for `HUB_RECHECK`), a guessed address is looked at before it's scrolled
  (Facebook serves the plain profile under some), and no error or wall inside the pass ends the run. **To Delete** (beside Favorite: viewer bin, right-click, Photos menu, ⇧⌘X; **D in the viewer** (⌘D too) —
  `MediaViewer._cmd_d`, which is Discard instead on unsaved AI results) = the **"to-delete" tag**.
  **The viewer claims its ⌘ keys from the menu bar** (`MediaViewer.event`: ShortcutOverride accepted for
  `_cmd_keys`, the slot run there, once per press) — on a Mac the main window's menu gets a ⌘ key first, so ⌘D
  duplicated the file behind the viewer and ⌘Z would have undone something in the main window; any new ⌘ key in
  the viewer goes through `_shortcuts` so it's claimed too (§6bd-2)
  (`TO_DELETE_TAG`, `Pane.set_to_delete`, undoable; red bin mark on tiles) — nothing is deleted by it. §7.4h.
  **Find Jersey Number** (right-click a folder / Photos menu; `mac/jersey.py`, `mac/jersey_window.py`, §6bm): photos
  of someone wearing a number (27 by default) from three kinds of evidence — the caption giving the number
  (`says_number`), a name the captions give it (`names_for`), the number read in the picture (`PictureReader`:
  PP-OCRv4 ONNX, downloaded + SHA-checked like the face models; `VisionReader`: `mac/ocr_helper.swift`, never compiled
  yet) — combined into a confidence (Sure ≥ 85 / Likely ≥ 60 / Check ≥ 15); the person confirms the Check ones
  (`Decisions`), Tag goes through `Pane.set_tag` (the tag "27", shown #27). Readings kept in facts "jersey-read".
  **Identify Players** (right-click a folder / Photos menu; `mac/players.py`, `mac/players_window.py`, §6bn): who on
  the Nebraska volleyball roster is in each photo — rosters ship as data (`mac/nebraska_volleyball_roster.json`,
  2023 on; `fetch_season` re-reads the site), **matched by the photo's season** (numbers change hands). Evidence:
  caption names her, her face (roster photos + faces the albums vouch for — `References`: `numbered`, `anchors`,
  `more_anchors`, `confident`, the person's Yes; weeded by `weed`; kept between runs by `Learnt`), her number on a
  jersey (**never past Check alone** — opponents wear numbers), and **number and face on the same body**
  (`under_faces` → `match`). A caption's number counts only when it isn't given to another name (`number_owner`).
  Faces, roster photos and learnt faces stay on the Mac (facts "player-faces", Application Support/…/Players).
  Tag = first name lower case (`Player.tag`) via `Pane.retag` (put on + taken off the ones turned down, one undo).
  **Change a threshold only against the measures in §6bn-2** (found without the caption, off-roster players, the
  number under the face). The window (§6bn-3): findings kept per folder on the Mac (`players.Results`; answers
  stay in `jersey.Decisions` and are read at load), one player tagged at a time (`tag_player`), "tagged" read
  from the real tags (`PlayersHooks.carries`), several photos answered at once (`picked`, `put_many`), every
  count from `_tally` — never walk `found` per click, an album holds tens of thousands.
  **One-key tags in the viewer**: A = "andi", B = "bergen", H = "harper" (`media_viewer.QUICK_TAGS`,
  `toggle_tag`, `Hooks.set_tag` → `Pane.set_tag`, undoable); pressed again, off; H stays Favorite in Clean Up.
- **Not Her (Mac, §6bt)** — photos in a folder named for a roster player (or a two-word name that's a tag) that
  aren't her: right-click ▸ Not <Name> — Remove and Remember… / Photos menu / the fourth answer (N) in Randomized
  Clean Up (`mac/refusals.py`, `Pane.not_her`, `cleanup.NOT`, `media_viewer.Triage.extra`). To the Trash, her tag
  off them **and off every copy that carries it**, and remembered **by the picture** (`picture_key`: a JPEG
  without metadata segments — so copies, renames and metadata edits are the same picture; re-encodes are not, on
  purpose) in the drive's `.Photo Browser Metadata/refusals.json`. Asked by Identify Players
  (`PlayersWindow._decision`), Find Jersey Number (`refusals.number_refuser`) and the downloader (`Record.have` —
  a photo taken out on purpose isn't fetched again). One undo (`_trash_now(…, also=)`); tagging her by hand or
  answering Yes takes the memory back (`tagged_by_hand`). In Clean Up it is a mark until the finish screen, like
  Delete. **A folder is a person's only by the roster or a two-word tag name** — any-ancestor-that's-a-tag made
  "Not Trip" appear under a folder called Trip. **The iPhone has it too (§6bt-2)**: `Refusals.swift` reads and
  writes the same file with **the same picture key — keep `pictureKey` / `pictureLength` byte for byte with
  `picture_key` / `picture_len`**; long-press / selection bar ▸ Not <Name>… (`notHerButton`, `.notHerPrompt`),
  swipe right or the orange button in Clean Up, `Library.notHer`. Players' names come from
  `PhotoBrowser/RosterNames.swift`, **generated by `python3 mac/refusals.py --swift` — never edit it by hand, and
  run it again when the roster changes**. A tag put on "a folder and the items inside" leaves remembered photos
  out on both apps (`Refusals.withoutRefused`, `refusals.kept_out`); `Library.refusedTags` keeps the hooks free.
- **Find Duplicate PNGs (Mac, §6bs)** — right-click a folder / Photos menu (`mac/png_duplicates.py`,
  `mac/png_duplicates_window.py`): PNGs their own folder also has as a JPEG / HEIC / RAW, by the iPhone's
  `PNGMatching` rules (keep in step: dHash ≤ 7 + shape within 1 %, `similar_names`, frames never, each folder by
  itself); the confirmed ones are **moved** into `Duplicate PNGs/` beside them through `rename_tools.apply`
  (tags follow, one undo — `set_aside` / `put_back`), never deleted. Only "same picture and the PNG no larger
  than the photo" comes ticked: **a larger PNG is an upscale made on purpose** (`Match.larger`) and a name-only
  match is the person's call. RAW is hashed through its preview (`raw_hash`; untried on a real RAW).
- **Find RAW Photos / Find Screenshots (Mac, §6ci, §6ck)** — right-click a folder (or several) / Tools: every one
  in it and the folders inside, as a results page named for it with a closing toast (count and size) —
  `Pane.find_media(folders, kind)` + `Pane.FINDS` (add another kind there), a `SearchRun` with `named` / `done`.
  RAW is told **by the extension alone** (`media_types.RAW_EXTS`; `is:raw` opens no file; `kind:raw` knows them
  all). A screenshot is the Media Type filter's rule (`media_types.photo_types` — don't add a second definition);
  `Query._matches_media` answers without opening a file where it can (`ONLY_PHOTOS` / `ONLY_VIDEOS`,
  `named_screenshot`), else reads the header once and keeps it (facts "media-types").
- **Locations and street names in the search (Mac, §6cj)** — `mac/streets.py` (no Qt), `mac/streets_window.py`:
  Tools ▸ / a folder's **Read Locations and Street Names…** reads each file's GPS once (which also fills `places`;
  nothing leaves the Mac) and, on its second button only, names each **spot** (GPS to three decimals, ~110 m) —
  street, neighbourhood, landmarks, postcode — through `geocode_helper.swift streets` (CLGeocoder, 1.2 s apart, most
  photos first, refusals waited out, resumable). **Only a spot's rounded coordinates are ever sent, only from that
  button, and the window says so first; a search never asks the geocoder; no house numbers; `streets.json` stays on
  the Mac, never the drive.** Search: `street:` `area:` `landmark:` `zip:` (`STREET_KEYS`), `place:` and plain
  words take them too (`_words_in_streets` — names already read only); `streets.in_use()` before the store is
  touched, so it costs nothing unused. The search field suggests places, streets and landmarks as typed
  (`Pane._load_where` off the window's thread → `_fill_suggestions`), the filters menu has Place ▸ / Street ▸.
  The helper's `streets` mode has never run on a Mac.
- **Clip Video (both apps, §6ch)** — a stretch of a video as a **new video beside it** ("<name> (clip)", tagged
  "clipped", the video's tags, dates and capture date kept; the original never touched): any length, a free or shaped
  crop, the shorter side (As Cropped / 720p … 4K), the frame rate, sound, **the photo editor's stickers**. Mac:
  right-click a video / Video menu / viewer ⋯ — `mac/video_clip.py` (one ffmpeg pass; the sticker PNG converted by
  **the video's own matrix**, the video's numbers never converted) and
  `mac/clip_window.py` (the player's frames painted by the window through `QVideoSink` — a video widget can't be
  drawn over; ⌘Z claimed from the menu bar). iPhone: viewer ⋯ / a video's long-press — `VideoClipEditor.swift`
  (**never compiled**): `VideoClip` (`nonisolated`, `@concurrent`; a layer instruction without stickers, a Core Image
  handler with them), the stickers drawn once by `EditPipeline.stickerStage` over a clear picture, the screen built
  from the photo editor's own `StickerOverlay` / `TextOverlay` / `CropOverlay` / pickers — **a change to those reaches
  the clip editor**. The crop is fractions of the picture as shown, stickers fractions of the *cropped* picture, the
  size worked from the shape as drawn (`out_size` / `outSize`) — **keep the two apps' arithmetic in step**. On both, **HDR is kept only when nothing is drawn on the
  clip** (`keeps_hdr` / `keepsHDR`) and the longer side is held to 8192 (HEVC past 4096).
- **Identify Outfits (Mac, §6cg)** — right-click a folder / Tools: which photos and videos show Taylor Swift's Lover,
  Midnights or Reputation bodysuits (Eras Tour) or the Reputation tour's, for tagging ("Lover Bodysuit" + "The Eras
  Tour", … "Reputation Tour" — `outfits.OUTFITS`). **Clothes, never a face**: CLIP ViT-B/16's image half (345 MB,
  downloaded, SHA-checked) reads the whole picture and the body under each face (`bodies`, the face *finder* only);
  a small classifier (`outfits._train`, softmax regression made at each Find) learnt from hand-labelled reference
  photos kept as numbers (`outfit_refs.npz` ← `make_outfit_refs.py`, credits and each Lover / Midnights version in
  `outfit_refs_sources.json`) and the person's own Yes / No (`Learnt`, on the Mac) says what they show. **Nearest-
  neighbour votes were tried first and failed on close-ups** (a purple Lover bodysuit came out Midnights) — don't go
  back. A tour's name on a folder rules the other tour out; a date only supports. The window is Identify Players'
  (Sure / Likely / To Check, Yes / No, `Pane.retag`, one undo). A photo with no body found is never Sure (`NO_BODY` < `SURE`, §6cg-6). A file carrying an outfit's own tag is left out of a Find — not read — unless Already tagged too is ticked (`outfits.settled`, read from the real tags; `to_untag` goes by the kept answers, §6cg-7). **A Find is a pipeline (§6cg-8)**: worker threads make files ready, one thread runs the model in batches; a picture's bodies are read only when its whole reads ≥ `SKIP_BODIES` (kept `partial` otherwise — raise that cut only against its measure); the model runs on the Mac's graphics chip only after `outfits.choose`'s trial shows Core ML both agreeing with the processor and faster (never run on a Mac); Look at: Photos / Videos / Both. **Leave Out… (§6cg-9)**: subfolders, single videos, videos over N minutes or outside a span of dates (`outfits.LeaveOut`, `outfits_leave.py`, kept by folder on the Mac); a video of a minute or more has its frames taken at the next key frame (`frame_image(near=)` — `-noaccurate_seek` measured slower, don't); the chip trial takes the faster of GPU and Neural Engine. **Change a threshold, `PROBE_C` or the references
  only against §6cg-3's measures**; the quantized model measured worse; a version ("blue and gold") is named only
  when one clearly leads. Never run on the real library.
- **Find iOS Errors (Mac, §6cf)** — right-click a folder / Tools: photos that are only iOS's stand-in ("iOS cannot
  supply the full resolution image" on a black band) found by the band (`ios_errors.band`: true-black rows at the edge,
  centred white lines) **and its words** (`says_ios`, read by PaddleOCR via `jersey`, else Apple's reader; unread =
  unticked "Check"; other words = left alone), moved into "iOS Errors" (one here or one beside each) through
  `rename_tools.apply`, one Undo. Untried on real stand-ins.
- **Restore and Upscale to PNG (Mac, §6br)** — small, compressed photos made larger and clearer **without the AI
  look**, in bulk, each a new "name (upscaled).png" with the original's EXIF block byte for byte (only orientation
  + pixel size patched), ICC, XMP, xattrs, both dates and tags + "upscaled" (`mac/photo_restore.py`,
  `mac/photo_restore_window.py`; right-click photos ▸ Edit ▸ / a folder ▸ Photos Inside ▸ / Photos ▸ Retouch ▸).
  A restoration network (SCUNet) cleans only in part — colour fully, brightness by measured blockiness
  (`cleaned_mix`, `clean_for`) and **mostly withheld beside edges** (`FEATURE_SPARE`, §6br-4: teeth, lashes and
  lettering sit there, and cleaning harder beside edges had turned a row of teeth into a white bar; don't
  "boost" fine detail either — at that size it is the same as the compression noise) — and the upscaling network (Real-ESRGAN general) is only a source of detail:
  made to agree with the photo, a share of its detail taken, every pixel clamped to the photo's local range
  (`fuse`). **Never let a network's output through unfused, never add sharpening or a face model, and change a
  threshold or model only against §6br's table** (the network alone measured 1.6 dB *worse* than Lanczos).
  **Grain (§6br-3)**: an enlargement is smooth between the small photo's pixels ("too clean", flat skin), so
  `add_grain` lays a camera's grain over the whole result — **evenly: never gated or shaped by the picture's
  content (edges, texture, regions), only by brightness** — with the reach and tone measured on real phone photos
  (`GRAIN_*`); Grain: None / Light / Natural / Heavy in the window. A content-adaptive "texture" step (§6br-2)
  matched real photos' statistics and looked fake — rough, and missing on hair; don't bring it back.
  Models downloaded on first use (82 MB, SHA-checked, onnxruntime), else "the plain way".
  `batch_crop.write_beside(…, ext=)` saves a result in another format. **Never name a `QDialog` attribute `done`**
  (it replaces `QDialog.done()` and the dialog can't close — `webp_window.py` had it).
- **Folder Info — a folder's links** (`mac/folder_info.py`, `mac/folder_info_window.py` ↔ `FolderLinks.swift`, §6bq):
  Instagram / TikTok / Facebook profile, SimpCity thread, LinkedIn, free-text More, per folder, in the drive's
  `.Photo Browser Metadata/folder-info.json` (`folders` → rel → field → `{"value", "at", "auto"}`; **later `at` wins
  field by field**, every write re-reads the file first). Mac: right-click a folder ▸ Folder Info… (⌥⌘I), Open
  buttons (`links`), undoable; **opening it fills unset fields from the downloaders' records** (`known`: the folder and
  the folders directly inside it, plus the iPhone's backup tables — files on the drive only, off the window's
  thread) as `auto` values with `at` 0: typed text always wins, a cleared field stays cleared. iPhone: Get Info ▸ Links
  (`FolderLinksSection`), no `Library` copy — reads/writes the drive's file directly; `itemsMoved` →
  `FolderLinks.moved`. Keep `folder_info.FIELDS` and `FolderLinks.fields` in step.
- **A video's own cover** (`mac/item_covers.py` ↔ `ItemCovers.swift`, §6bp) — what its tile shows, apart from the
  folder's cover; the iPhone's "Set as Thumbnail" (`Library.itemThumbnails`), now shared through the drive's
  `.Photo Browser Metadata/item-covers.json` + `itemThumbs/` (`ItemCovers` = `FolderCovers` with other file names;
  later `at` wins, `""` = removed; the iPhone stamps in `itemCoverStamps` — **any new setter calls
  `noteItemThumbnailChanged`**; merged in `syncItemCovers` from `syncDriveTags`). Mac: viewer ⋯ ▸ Use as Video Cover,
  right-click ▸ Video Cover ▸, one video + one photo ▸ Use Photo as the Video's Cover; undoable. **Every thumbnail is
  asked for through `photo_browser.shown_as(path, mtime)`** (key, source file, how) — never `thumb_key` alone for a
  file's tile: chosen cover → a picture beside the video named `-Cover` → artwork inside the file (`embedded`: `covr` /
  QuickTime artwork) → the first frame of a video tagged "capcut". Found off the window's thread (facts "video-art",
  "video-sides"). Covers follow renames (`rename_tools._item_choices`), copies and moves (`ItemCovers.carry`) and
  Import from CapCut (`capcut.cover_of`). **How CapCut stores a cover is unconfirmed** — don't narrow the three
  automatic sources to one without seeing a real export.
- **Set Dates from File Names / Restore Capture Dates (Mac, Nov 16)** — right-click ▸ Dates ▸ … / Photos menu
  (`mac/name_dates.py`, `mac/name_dates_window.py`): the date in a name (`name_2026_11_16_<id>`, camera names,
  `metadata_edit.date_from_name`; no time = noon) becomes the file's created + modified date (`clone_drive.set_dates`)
  and, optionally, its capture date inside (ExifTool); Restore = the iPhone's `restoreCaptureDates` (name, else
  the date inside). Undoable (file dates). The iPhone's `dateFromFilename` keeps a date followed by an id now.
  **`simpcity.ExifSession` numbers each command** (`-execute<N>`): with `-q`, a bare `-execute` gets no
  `{ready}` and every call waited out its timeout. §6ao.
- **Folder birthdays shared (Nov 16)** — the iPhone's birthdays/Age are on the Mac too and synced through the drive's
  `.Photo Browser Metadata/birthdays.json` (`{"birthdays": {rel: {"date": ts | null, "at": stamp}}}`, later `at`
  wins, null = removed). iPhone: `SharedBirthdays.swift`, `Library.birthdayStamps` (stamped in `setBirthdays`,
  re-keyed/pruned/persisted with `folderBirthdays`), `syncBirthdays()` in `syncDriveTags`. Mac: `mac/birthdays.py`
  (falls back to the phone's `metadata.json` backup), right-click a folder ▸ Set Birthday…, viewer Info ▸ Age,
  Go ▸ Folder Birthdays…; renames carry them. **Any new birthday setter on the iPhone must stamp
  `birthdayStamps`.** §6ap. **The Age is shown just left of the resolution in both viewers** (§6bu): iPhone —
  `ViewerBadges(age:quality:)` in the photo, video and WebM pages, the age worked out once per page by `PageView`
  (no file read unless a folder above has a birthday); Mac — `MediaViewer.age_badge` from `Hooks.age`.
- **Live Photos on the Mac** (`mac/live_photo.py`, `mac/live_window.py`, `mac/live_helper.swift`; §6ax) — the
  iPhone's arrangement (`FileActions.makeLivePhoto`): a still + a same-named `.mov` with **matching identifiers**
  (maker note 0x0011 / `com.apple.quicktime.content.identifier`); names alone never make a pair. Such a pair is
  **one item**: the movie isn't listed (`PaneModel.hide_motion`, `LIVE` = `live_photo.Index`; View ▸ Show Live Photo
  Videos), the tile is marked, the viewer plays it (◉ LIVE: rest on it, **press and hold the photo**, or Space —
  `MediaViewer._live_tick` polls the mouse). **Make Live Photo** (one photo + one video selected) writes
  `<photo>.mov` = the video's bytes + identifier + still-image-time track (`write_video`: old `moov` → `free`, new
  one appended — pure Python, nothing re-encoded) and the photo's identifier (ImageIO helper → lossless JPEG splice
  → ExifTool → an xattr); **the video as it was is kept in the hidden `.Live Photo Originals`** (`kept.json`),
  never deleted; `separate` puts it back. **Find Live Photos…** (a folder): same-named pairs side by side, ticked
  when likely, made in bulk. Whatever moves, renames or trashes a photo must take its movie along
  (`with_live_movies`, `Pane._live_follow`).
- **Google Drive in Photo Browser for Mac** — right-click a folder ▸ Download ▸ Download from Google Drive…
  (`mac/gdrive.py`, `mac/gdrive_window.py`): files and whole folders ticked in a tree of the person's Drive (My
  Drive / Shared with me / Starred / Shared drives / search) or pasted as links, into that folder with the tree
  rebuilt. **Not the iPhone's embedded-browser way**: Google's own OAuth sign-in in the Mac's browser (loopback +
  PKCE, `drive.readonly`) and the Drive API, with **the person's own Google Cloud client** (Set Up…; secret and
  token in the Keychain) — never sign in to Google in a Qt browser or dress a request as another browser's. An API
  key alone covers "anyone with the link" items; with nothing set up one public file still comes
  (`public_item`). **Bytes are Drive's** (`alt=media`, checked against Drive's size + MD5, never re-encoded — so
  EXIF is untouched), dates are Drive's (`put_dates`: modified = `modifiedTime`, created = the earlier of that and
  `createdTime`; folders dated last); never overwrites, skips what's here (`here_as`); Google's own documents are
  counted and left. Not run against Google. §7.4i.
- **Depop shops in Photo Browser for Mac** (Mac only) — right-click a folder ▸ Download ▸ Download from Depop…
  (`mac/depop_downloader.py`, `mac/depop.py`): the shop's page in a browser, every listing photo as a tile to select
  (double-click = the listing), **Download** takes each at its largest — `depop.fetch_best` fetches `P0` and
  *measures* it, and takes the widest version the data names only if that claims more — optionally **upscaled 2×**
  (`social.settle`; Real-ESRGAN when installed, else Lanczos). **It asks Depop nothing itself**: `fanfix.HOOK_JS`
  keeps what the page loads and `depop.Shop` looks for anything shaped like a listing (a `slug` + pictures) — don't
  hard-code Depop's API addresses; a listing's other photos come from its own page, fetched by the page, one every
  1.6 s. Other sellers' listings (slug doesn't start with the shop) and `U<n>` avatars are left out. Into
  `<folder>/Depop/<shop>/<slug>_<n>.jpg`, tagged "depop", record `.depop.json`. **Sold items too**: the page's own
  Sold tab is clicked (`depop.SOLD_TAB_JS` — Sold Items button, or Load Whole Shop with "Include sold items"); a
  listing is sold by its data, the tile's "Sold" badge, or being first met while that tab is open
  (`Shop.sold_view`); SOLD band, Show For sale / Sold filter, tagged "sold". **Upscaling is a choice**
  (`mac/upscale_methods.py`: each AI model of the installed upscaler, or Clean / Sharp / Soft; 2–4×; texture kept;
  Preview… side by side) — `social.Options.method/factor/texture`. Never run against depop.com. §7.4g, §7.4g-2, §7.4g-3.
- **Nebraska Volleyball photos in Photo Browser for Mac** (Mac only) — File ▸ Download ▸ / a folder's Download ▸
  **Download Nebraska Volleyball Photos…** (`mac/nebraska_volleyball.py`, `mac/nebraska_volleyball_window.py`): every
  gallery on **the list that ships as data** (`mac/nebraska_volleyball_galleries.json`: 440 galleries 2023–2026 in
  four groups — Nebraska's own, opponents', the university archive, media; add a gallery by adding a line) gone
  through, each photo into the one `Nebraska Volleyball` folder at the top of the drive (`nv.home`), tagged
  "volleyball", named `<date> <event> - <outlet> NNN`. **Pages are read by what they are** (`read_page`: the
  huskers-style site's own gallery data, schema.org gallery data, one `<figure>` per photo, the archive's grids,
  else the data a script-built page was sent) — don't add a reader for one site's markup. **Highest resolution =
  the original the address names first** (`bare`: a resizer's base64 source, transforms / size suffix / resize query
  dropped), then the widest listed, measured (`Run.fetch`); never re-encoded. **Keep, else fill in**: a file's own
  capture date and caption stay; a missing one is written — match date from the list, else the gallery's; the
  gallery's caption (`keep_caption`, then `simpcity.apply_date`). Requests say who they are (`HEAD`) — never a
  browser's name; a site that refuses is read in the window's browser panel, where **the person** answers any
  check. Record `.nebraska-volleyball.json` (photo → file; galleries read whole). Sidearm sites' real data has not
  been seen. §7.4k. **Three galleries at once** (`GALLERIES`, `Run.run`'s pool; pacing stays per host across all of
  them — never per worker), an `ExifPool` (one session per worker), `Record.saving`; the window's **up to three
  browsers** are `_Slot`s fed from one queue (`_dispatch`), downloads matched to the slot by their page — §7.4k-2.
- **HotWifeRio in Photo Browser for Mac** (Mac only; the iPhone's general browser has its date/caption reading) —
  right-click a folder ▸ Download ▸ Download from HotWifeRio… (`mac/hotwiferio.py`, `mac/hotwiferio_downloader.py`,
  §7.4n): the site in a browser whose **Basic sign-in box the window answers** (`LoginBox`; Remember on this Mac → the
  Keychain via `security -i`, never on a command line); the updates a page lists beside it; Download This Update /
  Selected / All (See More followed). **Best video only** (`hotwiferio.rank` / `best`: height from words + address, then
  stated size, then MP4; trailers last; every part when the best comes in parts), the best **zip unpacked and deleted**
  (else the gallery's full-size photos); each file dated (own EXIF date kept, else the post date), captioned, titled
  and keyworded inside (`describe`), tagged "hotwiferio" + the site's tags; into `<folder>/<Title>/` (no date — older dated folders still used, `_here_dated`; **Remove Dates from Names…** renames them through
  `rename_tools.apply`, shown first),
  record `.hotwiferio.json` (`key_of`: set id or slug). **The login goes only to hotwiferio.com over https.** Read by
  what things are — the members' pages have never been seen; Save Page Report… is how it gets fitted. The site's
  caption replaces one the file carried; **the listing's picture** (a tile's `img.update_thumb` — not the update
  page's large one; `note_thumbs` / `thumb_seen`) becomes the folder's cover (`_cover`; never over a chosen one, its
  own earlier covers replaced — `cover_at`); an update's page is read whole too, skipping other updates' tiles
  (`own_update`, `TILES`); a folder already downloaded is reused (`folder_of`) **only when it's named for that
  update** — an update's record name is never a bare script name (`GENERIC_PAGES` → `url:` path + query) and an entry
  counts only when set id, page or title agree (`Record._agrees`); entries shared by an earlier version are set aside
  (`Record.shared`, `_say_leftovers` names the strays — nothing deleted); `SCROLL_FIX_JS` gives a page its
  scrolling back. **The blog** (`read_blog`, `_fill_blog`, `_run_blog`): on a `.blog_entry` page the list is its photos
  (thumbnails, multi-select across entries); each at its largest (`BlogPhoto.sources`: link → un-`_thumb`ed → shown),
  its **own entry's** words as caption and `.blog_date` as capture date (`write_date`, over the file's own), into
  `<folder>/Blog/`, tagged "hotwiferio" + "blog"; **links resolve against `document.baseURI`** (the blog has a `<base>`);
  photos are picked **in the page** (`PICK_JS`: ticks, a bar with Select All / Clear / Download, in step with the list);
  a blog photo is a **link straight to a picture** — a picture in a link to a page (an advert) or a lone one isn't, and
  ones an earlier version took are offered by Remove Extra Photos… (to the Trash, Undo). Pages are read in their own script world (`WORLD`), a still-loading
  page after `LOAD_PATIENCE`, and the remembered login is given to every address that asks (only the same address asking
  again = refused; one box at a time) — the box over a busy page had held it unread. **The Mac viewer's Info reads a video's caption and
  title** (`media_info` — QuickTime keys, `ilst`, `©des`/`dscp` user data).
- **Caitlin Clark photos (Mac, §7.4k-3)** — File ▸ Download ▸ / a folder's Download ▸ **Download Caitlin Clark
  Photos…**: the Nebraska engine and window run as **collections** (`nebraska_volleyball.Collection`: `NEBRASKA`,
  `CLARK` — folder, tag, record, list file, groups; Nebraska's values and settings keys unchanged) over
  `mac/caitlin_clark_galleries.json` (410 galleries, **only those whose captions name her and whose photos of her
  measure ≥ 1920 px** — Iowa 2020–24, Hawk Central/SI, the Fever 2024–26, Team USA, off the court) into `Caitlin Clark`,
  tagged "caitlin clark".
  SNO WordPress slideshows are read by media id through the site's media API (`media_ids`, `wp_photos`); Substack's
  resizer is unwrapped by `bare`. Hawk Central / IndyStar refuse plain requests — read in the window's browser.
- **WeAreHairy in Photo Browser for Mac** (Mac only) — right-click a folder ▸ Download ▸ Download from WeAreHairy…
  (`mac/wearehairy_downloader.py`, `mac/wearehairy.py`): a model's photo sets and movies from the person's own
  membership. **A browser they sign in to themselves; every file by that browser's own download** (the Fanfix rules:
  no request made any other way, nothing streamed-only or protected worked around, never a disguise). A model's
  address or name → the sets her page lists; Download All (follows the listing's pages, skips sets taken), Download
  Selected, Download This Photo Set / This Movie on a set's own page (asked by name = gone through again). **Read by
  what things are, not the site's markup** (`HARVEST_JS` → `read_listing` / `read_set`) — it was written without the
  site; Save Page Report… is how it gets fitted. **Super Hi-Res**: the largest size named is taken (`SIZE_WORDS`,
  `best_size` — the Super Hi-Res page or zip; a smaller zip is left for the page's photos). Downloads are *begun* one
  at a time (`_start_gate`: redirects make address matching useless) and run three abreast. Into
  `<folder>/<Model>/<Set Title>/…`, movies `<Model>/Movies/<Title>.mp4`; own EXIF date kept, else the posting date
  (`simpcity.apply_date`); never re-encoded; tagged "wearehairy"; record `.wearehairy.json`. §7.4j.
  **Its real layout (public pages, §7.4j-2)**: sets are cards (`[data-post-id]`, camera / play icon, "110 photos" /
  "14:17", the date); **a set's page has no heading of its own — every `<h1>` there is another set's tile**; its
  title and date are in the breadcrumb `<h6>` (`own`); sizes are `a._zip_generate` buttons, a movie's are
  "1920I - Full HD Download" links. **The list is the page's cards and nothing else** (cleared on leaving a page,
  re-read every 2.5 s, replaced never extended; a set's page lists that one set). **Downloads press the site's own
  largest button in the reader page** (`click_js` → `_click_fetch`; `best_button`, `video_rank`) — never build one
  of the site's addresses; buttons leading to `/join` = signed out. Signed-in pages have still not been seen.
  **A post id on an element doesn't make it a tile** (§7.4j-3): the site puts `data-post-id` on a page's own
  controls, so only buttons *inside* a tile (`isTile`: a set link, a picture, ≤6 links) are left out — never
  `closest("[data-post-id]")`, which matches the button itself. A set that gives nothing to press writes its page
  to `<logs>/wearehairy-failed-page.json` and into Save Page Report… (`_keep_failed`).
  **The working page is shown and pressed for real** (§7.4j-4): the reader has its own small view during a run
  (an unseen page is a background tab — slowed timers — and a scripted `click()` isn't a person's press); the press
  is a real mouse click at the button (`spot_js`), scripted only if that didn't land. `WATCH_JS` notes what the page
  is answered after the press; a zip the site names but doesn't start is taken from that answer (`file_named`);
  a press that leads nowhere is explained (`what_happened`) and kept (`after_press`).
- **Receive from the Mac (AirDrop / Share sheet)** — the app opens `.pbgallery` archives (its own
  type, made by `mac/airdrop_to_iphone.py`; also offered by the pornpics browser, the star
  downloader's `--airdrop`, and Photo Browser for Mac's context menu) and, as an Alternate handler, **any
  file** (`public.data`: a folder AirDropped from Finder arrives as a zip; PDFs, videos, documents):
  an AirDropped one arrives via "Open with Photo Browser" (`onOpenURL` file URL → `ArchiveIntake`
  staging), the **Received** sheet (`ReceivedArchivesView`) lists the batch, you pick the drive
  folder, and each archive unpacks into its own folder there (single top folder dropped, sidecars
  kept; merge or keep both) while any other file is placed as it is (identical file skipped, never
  overwritten). Loose photos/videos AirDropped to an iPhone go to the Photos app — iOS decides that
  before any app is asked; "Add from iOS Album" brings them over. The Share Extension also takes
  archives and other files (and several items at once) and routes them to the same sheet. Document
  types live in `Config/Info.plist`. (`ArchiveIntake`, `ReceivedArchivesView`,
  `Archiver.peek`/`unzip(dropTopFolder:)`, `DriveWriter.moveItem`)

## Build / run

- **This is an Xcode project** (`PhotoBrowser.xcodeproj`), not a Swift Package.
  Open it in Xcode and build/run the `PhotoBrowser` scheme on a device or
  simulator. The scheme is autogenerated (none checked in).
- No `Package.swift`, no CocoaPods/Carthage, no SwiftPM dependencies.
- **No test target and no CI.** There is nothing to run for `swift test` /
  `xcodebuild test`; changes are verified by building and exercising the app.
- Command-line build (no signing) example:
  `xcodebuild -project PhotoBrowser.xcodeproj -scheme PhotoBrowser -sdk iphonesimulator -destination 'generic/platform=iOS Simulator' build`

### Key build settings (`PhotoBrowser.xcodeproj/project.pbxproj`)
- Deployment target: **iOS 17.0** (`IPHONEOS_DEPLOYMENT_TARGET` on the target).
  Note the *project-level* base config lists `26.5`; the **target** value (17.0)
  is what the app ships against — prefer APIs available on iOS 17+.
- `SWIFT_VERSION = 5.0`; `TARGETED_DEVICE_FAMILY = 1,2` (iPhone + iPad).
- Bundle id `jayymei.PhotoBrowser`. Info.plist is generated
  (`GENERATE_INFOPLIST_FILE = YES`) — Info keys (e.g. Photos usage strings) live
  as `INFOPLIST_KEY_*` build settings in the pbxproj, **not** in a standalone
  Info.plist file. Add new usage descriptions there. Both
  `NSPhotoLibraryUsageDescription` and `NSPhotoLibraryAddUsageDescription` are
  required — **PhotoKit APIs hard-crash without them**, so never remove these.
- A bridging header (`PhotoBrowser-Bridging-Header.h`) imports
  `<CommonCrypto/CommonCrypto.h>` — MEGA downloads need AES in ECB/CBC/CTR modes,
  which CryptoKit doesn't expose. Add other C interop imports here if needed.
- **The app group is a `PBXFileSystemSynchronizedRootGroup`** (Xcode 16,
  `objectVersion = 77`): the whole `PhotoBrowser/` folder is auto-synchronized
  into the target. **New `.swift` files are picked up automatically — you do NOT
  edit `project.pbxproj` to add files** (there is no XcodeGen and no per-file
  build entries to maintain).

## Architecture

Single-window SwiftUI app. Entry point `PhotoBrowserApp.swift` injects one
shared `Library` into the environment, forces dark mode, and restores the last
folder on launch.

### State model — `Library.swift`
The one source of app-wide state: `@Observable @MainActor final class Library`.
It owns the chosen `rootURL` (with a security-scoped bookmark persisted to
`UserDefaults` so access survives relaunch), the navigation `path`, the current
`sort`, and all user-attached metadata. It also performs the filesystem work
(directory listings, recursive search, folder stats, the full index) on detached
background tasks. Most of these methods are `nonisolated` + `Task.detached` so
heavy I/O on a slow external drive never blocks the main actor.

Persistence is keyed by absolute file path, in three places — **never add a growing store to
`UserDefaults`** (it rejects any value ≥ 4 MB and corrupts the prefs):
- **Bulk JSON files** (Application Support/`bulkStore`, `Library.loadBulk`/`saveBulk`): favorites,
  To AI, captions, tags, people, Clean Up progress, photo origins, the trash records… Stores changed
  by a single tap save through `scheduleBulkSave` (≈1 s later, off the main thread, coalesced);
  `flushBulkSaves(wait:)` runs when the app backgrounds and `persistAllPathKeyed` drops pending ones.
- **`FilePrefs`** (Application Support/`prefs/<key>.plist`, same API as `UserDefaults`): the path-keyed
  collections that used to be `UserDefaults` keys — folder covers, item thumbnails, birthdays, hidden
  folders/files, highlight/reviews/frames folders, bubble order, story links, the downloaders'
  per-folder records, AI prompts, Messages archives. A key moves over from `UserDefaults` on first read.
- **`UserDefaults`** only for small settings (`thumbSize`, `folderBookmark`, `theme`, …).

Keys are all under the `photoBrowser.*` namespace:
- `favorites`, `ai` — labeled item paths (Sets of path strings)
- `captions` — app caption overrides (path → text)
- `tags` — per-file tags (path → [tag]), bulk JSON store; the Tags chip filters a folder's
  subtree by them. `tagSyncBase` (bulk) — what the store and each drive's shared tag file last
  agreed on, by the file's id (see `SharedTags`)
- (not UserDefaults) the place index `placeIndex.json` — per-file GPS bins + per-bin names for
  search and the Location filter; backed up as `places.json` with every metadata backup
- `folderCovers` — folder path → cover image filename (images stored in
  Application Support/`folderCovers`)
- `photoOrigins` — imported file path → originating Photos asset id
- `birthdays` — folder path → Unix timestamp (drives the per-file "Age" feature)
- `thumbSize`, `folderBookmark`
- `theme` — the Appearance choice (`AppTheme` JSON: background, accent, typeface, light/dark)
- `lastArchiveDest` — where the last AirDropped/opened archives were unpacked (the Received sheet's default)

Because everything is keyed by path, **moving/renaming must re-key this data.**
When you add code that moves or renames files/folders, call
`library.itemMoved(from:to:)` (single item / subtree) or, for cross-drive
copies, `library.migrateMetadata(...)`. Forgetting this silently orphans
Favorites, captions, covers, and birthdays.

Change-notification counters that views observe:
- `changeToken` / `contentDidChange()` — bump to force the current folder to
  reload (used after edits made outside the folder view, e.g. saving a crop). Only the folder on
  top of the navigation stack reloads at once; the others reload when they're back on top. Pass
  the folder (`contentDidChange(under:)` / `underFolders:`) whenever you know it — it also re-reads
  just that folder into the drive index; the bare form re-walks the drive (unchanged folders reused).
- `labelsVersion` — bump on any label/birthday change so label-derived views
  re-query even when the count is unchanged.
- `indexRevision` — bumped whenever the whole-drive `index` changes. Key anything derived from the
  index on it (not `index.count`: a rename or move keeps the count). The index is kept current
  during a session (`noteIndexChange`, `remapIndex` from `itemsMoved`), not just rebuilt at launch.

**Deleting:** every Delete goes through `library.trashItems(_:)` — the drive's 30-day Recently
Deleted, labels kept for a restore, iOS Photos originals untouched; `restoreTrashed` puts items
back (a renamed restore keeps its labels). Never `FileActions.delete` from a screen.

**Results:** a success is `library.showToast(_:)` (or `resultMessage` in `FolderView`, shown as a
toast); a failure is `library.postNotice(title, message)` — an alert titled with what failed.
Activities (`beginActivity`/`endActivity`) route their result the same way; pass `cancellable: true`
and check `isActivityCancelled` between items to offer Stop in the activities sheet.

### Core data types — `Models.swift`
- `FileKind` (folder/image/video/pdf/other) and `classify(url:isDirectory:)`
  using `UTType` conformances.
- `Entry` — one directory item (`url`, `name`, `kind`, `size`, `modified`);
  `id == url`; helpers `isFolder`, `isViewable`, `isScreenshot`.
- Filter enums: `TypeFilter`, `VideoRes`, `ImageRes`, `LabelKind`, `SortKey`.
- `MediaSpec` (dimensions/HDR for res filters), `FolderStats` (Get Info).
- `Int64.sizeString` for human file sizes.

### View layer
- `ContentView.swift` — `NavigationStack` bound to `library.path`; shows
  `EmptyState` (add folder / add Photo library) until a root is chosen, then
  `FolderView` for the root and each pushed folder URL.
- `FolderView.swift` — **the main screen and by far the largest/most complex
  file (~1000 lines).** The grid of `ThumbCell`s plus every filter, the search
  field, multi-select with drag-to-select + auto-scroll, the toolbar menus, and
  presentation of all the sheets/covers (viewer, info, editors, pickers). The
  Favorites / "To AI" / Library "modes" are filtered presentations driven off
  `Library` data. When adding folder-level features this is usually where they
  land.
- `ThumbCell.swift` / `Thumbnailer.swift` — tiles and the thumbnail engine.
  `Thumbnailer` is a singleton with memory (`NSCache`) + disk
  (Application Support/`thumbs`, excluded from backup) caching, in-flight
  de-duplication, and QuickLook generation off the main thread. Disk cache key =
  SHA256 of `path|mtime|size`. The disk cache lives in Application Support (not
  Caches) on purpose: iOS auto-purges Caches under storage pressure, which was
  making the whole library re-thumbnail itself a few times a day. **Cache All Thumbnails**
  (`Library.startThumbnailCaching` → `Thumbnailer.precache`) must store exactly what a tile's `produce`
  would — same key, standard range (an HDR-tagged JPEG is deleted on sight) — and an `Entry` from a huge
  folder's listing has no size/date, so `produce` takes the disk key from the file (`statless`);
  `docs/feature-notes.md` §6aw.
- `ViewerView.swift` — full-screen one-item-at-a-time viewer; swipes are handled
  inside each page (UIKit) for reliability over the zoom scroll view.
  `ZoomableImageView.swift` (photos) and `VideoPage.swift` (Photos-style player)
  are the pages. `InfoPanel.swift` is the swipe-up details card.
- `MediaEditor.swift` / `AlbumCoverCropper.swift` / `ZoomableImageView` — crop &
  edit UI. `MetadataEditorView.swift` + `BirthdayEditorView.swift` /
  `FolderInfoView.swift` — metadata, birthday, and Get-Info editors.
- Pickers / transfer: `FolderPicker.swift`, `PhotosImportPicker.swift`,
  `PhotosLibraryView.swift` (browse the system Photos library/albums),
  `DriveTransferView.swift` (drive-to-drive folder move with progress).

### Services / helpers (non-View)
- `MetadataLoader.swift` — read-only metadata: EXIF/AVAsset capture dates,
  dimensions/HDR, RAW/48MP badges, embedded captions, reverse-geocoded place
  names, and "saved from" source via extended attributes. All reads are off the
  main actor and **time-boxed** (`withTimeout`) so a slow/corrupt file on an
  external drive can't hang the UI. Capture dates, captions and media specs
  (and video durations in `ThumbCell`) are **cached per file**, keyed by
  `path|mtime|size` — the thumbnail-cache scheme, so in-place edits invalidate
  naturally — meaning re-opening a folder doesn't re-read EXIF/AVAsset per item.
- `FileActions.swift` — all mutating filesystem operations and Photos-library
  I/O: delete/duplicate/rename/**move/copy**/createFolder, write metadata back
  into files, import from / save to Photos, cross-drive transfer with progress,
  plus video-frame export (SDR/HDR), the `BackgroundTaskHolder` (best-effort
  background window), and the `FilesExporter` / `QuickLookPreview`
  `UIViewControllerRepresentable` wrappers.
- `MediaEditor.swift` — the crop/rotate UI plus `MediaEditing`, which does the
  pixel work and writes the result **in place** over the original
  (`applyPhotoInPlace` / `exportVideoInPlace` → temp file → `replaceInPlace`),
  carrying metadata across. Reused by the folder view's bulk-rotate.
- `MegaDownloader.swift` / `MegaCrypto.swift` — pure-Swift MEGA folder-link
  downloader. `MegaDownloader` speaks MEGA's client API (node tree, per-file
  download URLs) and streams files to disk; `MegaCrypto` wraps CommonCrypto for
  the AES ECB/CBC/CTR steps. Both are entirely `nonisolated` (network + crypto +
  file I/O must stay off the main actor). The protocol is unofficial — treat it
  as best-effort and keep failures non-fatal.
- `CoverFrameSource.swift`, `MetadataEditorView.swift` — small supporting types.

## Conventions to follow

- **Match the existing style.** Swift API Design Guidelines, 4-space indent.
  Files carry a `///` doc comment at the top explaining their role and the *why*
  behind non-obvious choices (concurrency, isolation, timeouts) — keep that up
  and write comments at the same altitude (intent, not narration).
- **Concurrency / isolation:** the project relies on default-MainActor
  isolation. `Library` is `@MainActor`; anything doing real filesystem or
  AVFoundation/ImageIO work runs via `Task.detached(priority: .utility/.userInitiated)`
  and is marked `nonisolated`. Preserve this split — never add blocking I/O on
  the main actor, and bound fan-out work (the codebase uses a `maxConcurrent = 8`
  task-group pattern; reuse it rather than spawning unbounded tasks).
- **State changes go through `Library`**, not ad-hoc `UserDefaults` access in
  views. Persist with the existing `photoBrowser.*` keys and bump the right
  counter (`changeToken` / `labelsVersion`).
- **Path-keyed metadata must be re-keyed on move/rename** (see above).
- **Security-scoped access:** the root is opened via a bookmark and
  `startAccessingSecurityScopedResource()`. Don't assume raw filesystem access
  to arbitrary paths.
- **No new dependencies.** Stick to Apple frameworks (SwiftUI, UIKit, ImageIO,
  AVFoundation, PhotosUI, QuickLook, CoreLocation, CryptoKit). Adding a package
  would be a notable architectural change — confirm before doing so.
- **Privacy:** this app handles personal photo data and writes metadata back
  into user files. Be conservative with anything that deletes, overwrites, or
  exfiltrates user files; the existing destructive paths are gated behind
  confirmations.

## Hard-won constraints (don't relearn these)

These were discovered the painful way; the current code already respects them.

1. **Default-MainActor isolation is ON.** Heavy I/O (AVFoundation, CoreLocation,
   xattrs via `getxattr`, `CGImageSource`) **must** run `nonisolated` /
   `Task.detached`, or it freezes the UI on a slow external drive. This is the
   single biggest source of "the app froze" bugs. Beware: it applies to
   **unmarked classes too** — methods of a plain `final class` are MainActor-
   bound, so even `Task.detached { await self.work() }` hops back to the main
   thread (this silently put `Thumbnailer`'s disk I/O on main until the class
   was marked `nonisolated`).
2. **One `.fileImporter` per view.** Multiple importers/`.confirmationDialog`s
   conflict. Use a single importer driven by a purpose enum
   (`ImportPurpose { open, transfer, relink }` in `FolderView`) and push
   secondary flows into their own `.fullScreenCover(item:)` / `.sheet`.
3. `.fileImporter(isPresented:)` needs a **plain `@State Bool`** — custom
   `Binding`s don't fire it.
4. **Presenting from a `Menu` button can be swallowed** — defer the present with
   `DispatchQueue.main.asyncAfter` (or set the item in the next runloop tick).
5. **Invalid GPS coordinates crash uncatchably** in `CLLocation`/`CLGeocoder`.
   Always guard `CLLocationCoordinate2DIsValid` + finite + not `(0,0)` before
   constructing a location or geocoding (see `MetadataLoader.reverseGeocode`).
6. **Cross-volume moves are copy-then-delete**, under security-scoped resource
   access — there is no atomic move across drives.
7. **iOS background limits:** `beginBackgroundTask` lasts only minutes and
   nothing runs once the app is terminated — long transfers can't fully
   background. Don't promise durable background work.
8. **Video frame stepping** uses `AVPlayerItem.step(byCount:)` — pause first and
   check `canStepForward`/`canStepBackward`.
9. Metadata reads are **time-boxed** (`MetadataLoader.withTimeout`) so a slow or
   corrupt file on an external drive can never hang the info panel — keep new
   per-file metadata work behind the same pattern. (The info panel loads its
   three sources concurrently and each bounded — image, video, caption and
   "saved from" are all behind a timeout.)
10. **Edits replace the original in place** (write to a sibling temp file, then
    `replaceItemAt`). Preserve metadata when re-encoding (carry over EXIF/GPS for
    photos via `CGImageDestination` properties; set `export.metadata` for video)
    or you'll silently strip capture date / location and break Age/year/place.
    Don't manually evict thumbnails afterward — the cache key is
    `SHA256(path|mtime|size)`, so an in-place edit naturally misses the old entry
    and regenerates once the folder reloads (`changeToken`).
11. **MEGA crypto needs raw AES modes (ECB/CBC/CTR)** that CryptoKit doesn't
    provide — that's why CommonCrypto is bridged in. Keep all MEGA work
    `nonisolated`/off-main (it's network + crypto + large file writes), and treat
    the reverse-engineered protocol as best-effort: surface failures as notes.
12. **Every write to the drive goes through `DriveWriter`.** The SSD was exFAT (no
    journal) until Oct 20, 2026 — **the library now lives on a 4 TB APFS SSD**, and everything
    exFAT-specific below (F_FULLFSYNC, the 2.2 TB line, spare folders, the Mac relocate/inspect
    tools, iOS-safe name adjustment in Photo Browser for Mac) is gated on `DriveWriter.syncMode == .full` /
    `spare_folders.on_exfat` and stands down on APFS; keep it, the old drive still exists. Hidden
    folders on an APFS drive: `.Photo Browser Metadata` (keep — the backups), `.Spare Folders`
    (unused there; delete), `.Photo Browser Staging` (Photo Browser for Mac's crash note; harmless).
    On exFAT: a folder created with a bare `createDirectory`, a file written straight
    to its final path, or a write still in flight when iOS suspends the app leaves a
    torn directory that `fsck_exfat` later reports as "zero length directory",
    "cluster chain overlaps" or "unexpected critical primary directory entry" (the
    AI-folder corruption). Rules: create folders with `DriveWriter.createDirectory`,
    place files with `DriveWriter.shared.writeData` / `writeDataUnique` / `commit`
    (temp → fsync the file → rename, serialized) or the sync `writeDataSync`, never
    `Data.write`/`CGImageDestinationCreateWithURL` to a final drive path, and hold a
    `BackgroundTaskHolder` across the write when the user may have left the app (see
    `docs/feature-notes.md` §12).
    **Folders iOS can't open ("opendir errno 22") or that look empty — SOLVED Oct 11, 2026: it's
    where the folder's list sits on the drive.** The iPhone's exFAT driver misreads a folder's *list
    of contents* (its directory clusters) when it lies past 2^32 × 512 bytes = 2.20 TB into the
    volume (the SSD is 8 TB): depending on what sits 2.20 TB earlier it fails with EINVAL, lists
    nothing, or lists stale/other items. File data past the line reads fine; macOS reads everything.
    Proof: moving just the lists below the line (`mac/relocate_folders.py`, 179 folders) made every
    folder load on the iPhone — Kendall, Kylie, Kim, all of `Leaks`, the Porn folders. Nothing else
    was wrong with them. **Standing rule:** nearly all free space is past the line, so any new folder
    (made on the Mac *or* the iPhone) or any list that grows a cluster can land there and break —
    after adding folders, run `sudo python3 mac/relocate_folders.py "/Volumes/<SSD>"` (dry run; read
    only) and `--apply` if it lists anything. **Drive Health only flags errors**: a folder that reads
    as empty (and everything under it) never appears there — the Mac dry run is the complete list;
    `mac/exfat_inspect.py` shows where any folder sits. The app's "can't read this folder" and
    "empty folder" states and Drive Health's advice point to the tool.
    **New folders come from spares (Oct 11).** Neither iOS nor macOS lets a program choose where a new
    folder's list goes, but renaming/moving a folder never moves its list. `relocate_folders.py
    --spares N` keeps N empty folders in `<drive>/.Spare Folders` with their lists below the line;
    `DriveWriter.createDirectory` (via `SpareFolders`) and Photo Browser for Mac (`mac/spare_folders.py`) make
    each new folder by renaming a spare into place (POSIX `rename`), falling back to a plain mkdir —
    counted, shown in Drive Health ▸ New folders — when none are left. So: **create every folder on the
    drive with `DriveWriter.createDirectory`** (never `FileManager.createDirectory`, and never
    `copyItem` a folder onto the drive — `DriveWriter.copyItem` builds folders from spares, and
    `DriveWriter.moveItem` does cross-volume moves through it). The pool sits at the root the app
    browses, which must be the drive itself. Lasting fix if it keeps
    recurring: partitions under 2.2 TB, or APFS. Dead ends on the way (don't revisit): directory
    fsync, moved files' records, renames, write method, 32-bit ID twins, "cache issue" — and copy
    rebuilds only "worked" when the copy happened to land below the line. Hygiene rules that stay:
    never fsync a directory (`DriveWriter.fullSync` refuses them; `quiesce` uses `sync()`), and the
    Mac tools write like the copy rebuild (no renames, no fsync).
13. **`nonisolated async` is not "off the main thread".** The target builds with
    `SWIFT_APPROACHABLE_CONCURRENCY` (NonisolatedNonsendingByDefault), so a plain
    `nonisolated async func` runs on whatever actor *awaited* it — awaited from a
    `@MainActor` type's `Task { }`, it runs on main. That silently put the video
    editor's imports, composition builds and export pre-flight on the main thread.
    Mark heavy async entry points `@concurrent` (or call them from `Task.detached`);
    synchronous `nonisolated` work still needs `Task.detached`.

14. **A listed item iOS can't stat is not a 0-byte file.** Damaged exFAT folder entries (old
    "zero length" AI folders) are listed by their parent but fail every stat on iOS. Classify with
    `Library.directoryStatus` and keep them flagged (`Entry.unreadable`) — never let them fall into
    the "hide 0 KB files" rule. Create named save folders ("AI", "Screenshots", …) with
    `DriveWriter.usableDirectory(named:in:)`, not `fileExists` + `createDirectory` with the error
    swallowed: an unreadable entry holding the name makes that combination fail every save
    (see `docs/feature-notes.md` §3.5).

15. **iOS 27 / Xcode 27** (`docs/feature-notes.md` §11b): `@State` is a macro — a state with a default value must
    not also be assigned in `init` (`_x = State(initialValue:)` only for states declared without one); an
    unannotated `nonisolated async` function that does file work inline needs `@concurrent` (#13 again — five were
    found on the main thread); `AVPlayer` is left paused after Notification Center, so `VideoPage` resumes on
    `didBecomeActive`. Not yet adopted in Photo Browser, on purpose (they need a device): `BGContinuedProcessingTask`
    (Videoza uses it for exports — `Videoza/Videoza/VZBackgroundExport.swift`), `MKReverseGeocodingRequest`, the new export API.

## Git workflow

- **Commit changes directly to `main`.** This is the repo owner's standing
  preference: commit with clear messages and push straight to `main`. Don't
  create feature branches or open pull requests for routine work unless the user
  explicitly asks. After pushing, verify `main` actually contains the change.
- `xcuserdata/` and other Xcode user files are gitignored.
