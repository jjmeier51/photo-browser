# Videoza — the video-editing app beside Photo Browser

*Written Dec 31, 2026, with the first version. What CapCut does, feature by feature, is in
[`videoza-capcut-research.md`](videoza-capcut-research.md); how the interface should be improved, in order, with
the open bugs, is in [`videoza-ux-research.md`](videoza-ux-research.md) (notes behind it in
`videoza-ux-research-notes/`); this file is what Videoza is, how it is put together,
how it talks to Photo Browser, and — plainly — what has and hasn't been tried.*

**Nothing in Videoza has been compiled by Xcode or run on an iPhone.** It was written on a machine with no Xcode.
What *was* run is listed in §8. Expect a round of compile fixes on the first build; §9 says where they are most
likely.

## 1. What it is

A separate iOS app (`Videoza/Videoza.xcodeproj`, bundle id `jayymei.Videoza`, iOS 17+) — a touch timeline editor
in CapCut's shape: a preview on top, a main track that never has gaps, a scrolling toolbar that changes with what
is selected, every tool a slider or a row of presets with ✕ / ✓.

It is its **own Xcode project** on purpose: nothing in `PhotoBrowser.xcodeproj` changed, so Videoza cannot stop
Photo Browser from building. Photo Browser gained two files (`VideozaLink.swift`, `VideozaBridge.swift`) and three
menu entries.

### First build

1. Open `Videoza/Videoza.xcodeproj`, choose the Videoza scheme and your iPhone, Run. Signing is automatic with the
   same team as Photo Browser.
2. The target has the **App Group** `group.jayymei.PhotoBrowser` (the one Photo Browser and its Share Extension
   already use) in `Videoza/Config/Videoza.entitlements`. If Xcode says the profile lacks it, open
   *Signing & Capabilities* once and let it repair the profile. Without the group the two apps cannot hand anything
   to each other (both say so rather than failing silently).
3. In Videoza, tap the drive button (top left of the first screen) ▸ **Use the Drive…** and choose **the same
   folder Photo Browser has open**. Once. From then on videos sent from Photo Browser are edited where they are.
   Without this step everything still works — the videos are copied across instead.

## 2. What is shared with Photo Browser, and what is not

| | |
|---|---|
| **Forked** (copied, then changed) | `Videoza/Videoza/Engine/VE*.swift` — Photo Browser's built-in video editor (`PhotoBrowser/VideoEditor/`) as of Dec 31, 2026: the document, the composition builder, the one Core Image compositor behind preview, export and covers, the UIKit timeline, the import picker, the export service. **A fix made in one is not in the other**; `diff -r PhotoBrowser/VideoEditor Videoza/Videoza/Engine` shows what Videoza changed. `VEHost.swift` is not in the fork (Videoza's host is `VZHost.swift`). |
| **Built from Photo Browser's own files** (by reference, unmodified — the project's "From Photo Browser" group) | `ChristmasArt.swift`, `StickerMaker.swift`, `PhotoEditorText.swift` (stickers, sayings, logos, the sticker maker, text effects, captions); `PhotoEditorModel.swift`, `PhotoEditorBrush.swift`, `PhotoEditorBody.swift`, `PhotoEditorMakeup.swift`, `PhotoEditorReshape.swift`, `PhotoEditorSkin.swift` (body and face shaping, makeup, skin tone); `DriveWriter.swift`, `SpareFolders.swift`, `Haptics.swift`; `VideozaLink.swift`. And the folders `PhotoBrowser/Stickers` and `PhotoBrowser/Fonts` as resources. |
| **Stood in for** (`VZShims.swift`) | The five names those files expect from files Videoza does *not* build: `Entry`, `FileKind`, `Thumbnailer` (the media picker), `PhotoEditorIO.context` (the mesh warp), and folder listing (`VZFiles.contents`). |

**The rule this creates:** a change to one of the shared files reaches Videoza. If one of them starts using a
type from another Photo Browser file, Videoza stops building — add that file to Videoza's "From Photo Browser"
group, or a stand-in to `VZShims.swift`. The stickers and fonts carry the same condition as in Photo Browser:
*take both folders out before either app is given to anyone else.*

## 3. How the two apps hand things over (`PhotoBrowser/VideozaLink.swift`)

Both apps build that one file, so the format cannot drift. They talk through the app group's folder
(`<group>/Videoza/Inbox|Outbox/<id>/`) and by opening each other.

**Photo Browser → Videoza.** *Send to Videoza* is in the viewer's ⋯ menu for a video, in a video's long-press
menu, and in the selection bar ▸ More (any mix of videos and photos, in selection order). Photo Browser writes a
`Handoff` — for each item its name, its place on the drive, its size and dates, and **its tags** — and opens
`videoza://handoff?id=…`.

- *Same drive folder in both apps* (told by a marker file Videoza keeps at `<drive>/Videoza/.videoza-workspace.json`
  — the same id seen by both proves it): mode `reference`. The videos are only named; Videoza reads them where
  they lie. Nothing is copied.
- *Otherwise* (a folder kept on the iPhone, or Videoza not given the drive): Photo Browser **asks first**, saying
  how much will be copied and how to avoid it, then copies into the shared folder; Videoza copies from there into
  its project and removes the hand-off.

**Sending is reading.** Neither app writes to a video that is sent: no rename, no metadata, no tags, no dates.
Videoza's engine references a drive file by path (`drive://…`) and only ever opens it for reading; its own files
(projects, proxies, thumbnails, exports) live under `Videoza/`.

**What Videoza writes down on arrival** (`VZNotes`, in the project document's `extra` — outside the edit state, so
no undo or redo can lose it): each source's tags and drive-relative path, and the folder they were sent from.

**Videoza → Photo Browser.** After an export the finish screen offers *Save to Photo Browser*, *Save to Photos*,
*Save to Files*. For Photo Browser, Videoza writes a `Result` — the file, the tags, the cover, where the sources
were — and opens `photobrowser://videoza/receive?id=…`. Photo Browser shows **From Videoza**: the video, the tags
it will have, and the folder — *the folder its clips came from is offered first*, **Choose Another Folder…** opens
Photo Browser's own folder picker. Saving places the file through `DriveWriter` (a rename when both apps are on
the drive, a copy from the shared folder otherwise), applies the tags through `Library.addTag`, puts the file's
dates back after a cross-volume copy, sets the cover as the item's thumbnail, and removes the note. A result whose
address was missed is offered the next time Photo Browser comes forward.

### Tags, metadata, dates — the three promises

- **Tags.** The finished video's tags are *every used source's tags, joined* (each once, case-blind, in timeline
  order — a clip deleted from the timeline takes its tags with it), plus any typed in the export sheet. They go to
  Photo Browser in the `Result`, and **inside the file** as Photo Browser's own `com.photobrowser.tags` attribute
  (APFS / HFS only), so a copy that reaches the drive by Files or AirDrop is adopted and tagged there too.
- **Metadata.** `VEExportMetadata.collect` (the engine's): the video that holds the oldest capture date donates
  its metadata — camera make and model, location, everything with an identifier — and the capture date written
  is that oldest date. Photos' GPS is used when no video has a location.
- **Dates.** The exported file's creation and modification dates are set to that same oldest date, so Photo
  Browser's date sort, year filter and Age treat it as the footage it came from.
- **Cover.** Chosen in the editor (Cover); embedded in the file as artwork, and handed to Photo Browser as the
  video's thumbnail.

## 4. The app

- `VideozaApp.swift` — entry, `videoza://` handling, the look (`VZTheme`).
- `VZWorkspace.swift` — where projects live: `<drive>/Videoza/` (a security-scoped bookmark to the folder chosen
  once) or `Documents/Videoza/` on the iPhone (shown in the Files app). A drive that goes away is noticed; one
  that comes back is reopened.
- `VZHome.swift` — New Project, what Photo Browser sent ("From Photo Browser"), the projects, Settings.
- `VZHost.swift` — opens a project or a hand-off behind a progress screen.
- `Engine/` — see §2.
- `VZModel.swift` — what Videoza adds to the document. **All additive and lenient**: a clip's effects are one
  object (`VEClip.fx`, saved as `"vz"`), text and stickers are `VETracks.vzOverlays`; every type decodes field by
  field, so a document from an older or a newer build opens with everything else intact.
- `VZRender.swift`, `VZOverlayRender.swift`, `VZKernels.metal` — drawing (§6).
- `VZSession.swift` — the commands (one undo step each; one per tool panel while a panel is open).
- `VZTools.swift`, `VZOverlayTools.swift` — the panels.
- `VZSave.swift` — the three ways out.

On a drive, the `Videoza` folder shows in Photo Browser (and Photo Browser for Mac) like any other folder —
`Exports` is the part worth opening; `Projects` holds each project's package (its document, the copies it made of
imported files, proxies, thumbnails). It can be hidden there like any folder. It is the same arrangement as the
built-in editor's `VideoEditor` folder.

Videoza's projects are kept apart from the built-in editor's (`Videoza/Projects` vs `VideoEditor/Projects`); the
two read the same format but never the same files.

## 5. What it does

**From the engine (already device-tried in Photo Browser):** several videos and photos on one timeline; split,
trim by dragging an edge, delete, copy, reorder; speed 0.1×–100× with the pitch kept or not (slow motion and
speed-up); volume 0–1000 and mute; opacity; crop with fixed ratios and a straighten dial, rotate, mirror, fit /
fill; canvas ratio and background (colour, blur, image); filters with intensity and "apply to all"; HDR projects;
proxies for heavy footage; undo / redo; autosave; a cover; export at 480p–4K, 24–60 fps, H.264 / HEVC, named
bitrates or a number, a file name, an estimated size.

**Added by Videoza:**

| Tool | What it is |
|---|---|
| **Adjust** | Brightness, contrast, saturation, exposure, sharpen, highlights, shadows, temperature, tint, vibrance, hue, fade, vignette, denoise — the photo editor's arithmetic, so a number means on a video what it means on a photo. *Enhance* is a fixed mild lift (it does not read the picture). |
| **Face** | **Eye size, nose size and lip size — each bigger or smaller on one slider** — then smile, chin, forehead, ears: the photo editor's face shaping, from the face Vision finds in each frame. |
| **Body** | Slim, waist, long legs, slim legs, **slim arms, slim neck, slim ankles**, hips, butt, chest, torso, head — the photo editor's body shaping from the pose found in each frame; only the person moves, the background stays still. |
| **Makeup** | Eight looks; lipstick, blush and eye shadow with colours; eyeliner, lashes, brows, freckles; overall strength. The photo editor's renderer on every frame. |
| **Skin & Hair** | Smoothing (eyes, brows and lips keep their edges), skin tone (the photo editor's), teeth whitening, **hair colour** — 15 colours or any. |
| **Contort** | Bulge, pinch and twirl points, each with place, size and strength. |
| **Lens Correction** | De-fisheye: Straighten and Zoom, with presets (Phone 0.5×, Action wide, Action superview, Fisheye). *CapCut has no such tool.* |
| **Background** | The people are found in every frame and kept as shot; what is behind them is blurred, replaced by a colour, or **given a filter of its own** (any of the clip looks, with an amount — e.g. the person in colour on a black-and-white background). |
| **Fade** | A clip's own sound up from, and down to, silence. |
| **Freeze** | The frame under the playhead as a still clip (the project's own file; the video is only read). |
| **Text** | Any of the photo editor's fonts (22 festive ones bundled + the system's), 20 effects, colour, bold / italic; timed; fade / pop / slide in and out; opacity; drag, pinch, twist on the video. |
| **Caption** | Snapchat's bar: white words on a dark band right across, moved up and down only. |
| **Stickers** | The photo editor's packs (stickers, sayings, logos, the Cheeky pack) with its search and its sticker maker; with or without their hearts and sparkles. |
| **Sound** | Mute every clip's own sound; music and sounds from the drive or Files under the video, each with volume, start, fades, mute. |
| **Export** | As above, plus **tags** (shown, removable, addable), sharpening for what an upscale enlarges, the cover inside the file, and the three ways out. |

**Every shape slider says which way is which** under its two ends ("smaller … bigger", "thicker … slimmer"), so
nobody has to try one to find out. One value is turned round from the photo editor's: there a positive `nose` is a
*smaller* nose; in Videoza `nose` is a size like eyes and lips (`VZRetouchRender` flips it on the way in — keep
that if the photo editor's convention ever changes). A background filter is applied before the clip's own Filter
and Adjust, which still cover the whole picture.

A strip under the timeline shows when each text and sticker is on screen; a tap selects one.

**Not built** (each is a CapCut feature, see the research file): transitions between clips, keyframes, overlay
(picture-in-picture) tracks, masks, chroma key, speed curves, reverse, auto captions, text-to-speech, voice
effects, noise reduction for sound, stabilising, auto reframe, video effects, templates, beat markers.

**Upscaling** is the export's resolution: choosing one larger than the footage (2K and 4K say "· upscales" when no
source is that large) enlarges each clip and, with *Sharpen what is enlarged* on (the default), gives back some of
the edge that enlarging softens — more the further a clip is stretched. It is sharpening; nothing is invented, and
it is not an AI model.

## 6. How a frame is drawn

`VECompositor.compose` (preview, export and covers all go through it), per clip:

1. the decoded frame, oriented, at the source's size;
2. **`VZFX.shape`** — lens correction, then the retouch (background, skin, hair, makeup, shape), then the contort
   points — on the whole frame, before the crop;
3. crop and straighten; the filter; **`VZFX.colour`** (Adjust);
4. placed on the canvas, opacity, over the background;
5. after all clips, **`VZOverlayRender.draw`** lays the text and stickers on.

**Text and sticker pictures are made when the composition is built**, on the main actor (where the photo editor's
drawing code lives), and ride inside the compositor's instructions: the render queue only places finished
pictures.

**The retouch looks at every frame** (`VZAnalyzer`: body pose, face landmarks, person segmentation — Vision, on
the device) and leans each look on the frame before it so shapes don't shimmer. That and the photo editor's mesh
warp (Core Graphics, on the processor) cost tens of milliseconds a frame, so:

- the **preview** does the retouch on a copy at most 960 px on its longer side, and plays below full speed while a
  retouch is on (pausing shows the true frame at once — looks are kept per frame);
- the **export** does every frame at full size and takes correspondingly longer.

*Settings ▸ Faster body and face shaping* moves the mesh warp to the graphics chip (`vzMesh` in `VZKernels.metal`).
It is off by default because the kernel has never run on a device — see §9.

**Hair colour is an approximation.** iOS gives a hair matte only for a photo as it is taken, so the hair is taken
to be: inside the person's outline, round and below the face, not skin, not the face's own middle. Clothes at the
shoulders can take some of the colour.

**The photo editor's shaping code is called from the render queue.** Those types are main-actor by default in
Photo Browser; calling their synchronous functions from a nonisolated context is a *warning* in Swift 5 mode
(expect a batch of them in `VZRender.swift`) and is sound — none of them touches shared state.

## 7. Rules for changing it

- **Never write to a source.** Anything new that needs a file (a freeze frame, a sticker's picture) makes its own
  under the project's package.
- New clip effects go in `VZClipFX` with a field-by-field decoder; new overlay fields likewise. Don't rely on a
  synthesized decoder — one missing key would reset the whole tool for every older project (the model test checks
  this).
- **A tool panel is one undo step, ended only by its ✓ or ✕.** Everything inside it joins that step: sliders
  (`commit: false`), one-tap actions (`applyToSelected(commit: true)` no longer commits while a step is open), a
  canvas gesture (`vzGestureOwnsStep`), a text added by the button that opens the panel (`beginTool` first).
  And nothing may change the selection while it is open (`timelineDidSelect`, the strip's pills) — check
  `document.inTransaction` in any new way of selecting.
- A value that changes the *picture* of a text or sticker must be in `VZOverlay.imageKey`.
- Change `VideozaLink.swift` only in ways the other app's older build survives (new fields optional).
- `sh Videoza/tests/model/run.sh` and `sh Videoza/tests/handoff/run.sh` (with `SWIFTC` set) before changing the
  model, the notes, the hand-off format or Photo Browser's file work for it.

## 8. What was actually run

On Linux, with the Swift 6.2 toolchain and the app's own compiler flags (Swift 5 mode, default main-actor
isolation, member import visibility):

- **`Videoza/tests/model/run.sh` — 77 checks, all passing.** The engine's model with Videoza's additions, the
  notes and the hand-off format are compiled from the app's own source files and run: a project with every effect
  and overlays survives save → load byte for byte; a document without Videoza's keys opens; sparse and
  future-shaped effects keep their values; the result's tags are the used sources' union; a clip removed takes its
  tags; restoring an edit state leaves the notes alone; overlay fades and motion; a hand-off and a result read back
  as written; which source each handed-over item became (two items that are the same bytes share one source and
  both their tags); ids cannot step out of the shared folder; the two apps' addresses are not taken for each other's or
  for the Share Extension's.
- **`Videoza/tests/handoff/run.sh` — 31 checks, all passing.** Photo Browser's file work for the hand-over (the
  `nonisolated` parts of `VideozaBridge.swift`, taken from the app's own file) run against real folders: what a
  send comes to (named when both apps share the drive folder, copied otherwise — and never taken for shared on a
  different marker), the copies and their names, a stopped copy sending nothing, a finished video moved in on one
  drive or copied in from the shared folder, its date kept, a taken name never overwritten, another drive's video
  refused — and **the source files' bytes and dates checked unchanged at the end**. (It found one slip: a video at
  the very top of the drive offered no folder, because a folder's address can end in a slash. Fixed.)
- A small stand-in for the one unusual thing `VZRender.swift` does — a main-actor-by-default type's synchronous
  function called from a queue of its own — under these flags: it compiles with warnings and runs. (The real
  files need the iOS SDK.)
- The project file parses as a property list with no dangling or unused references; `Info.plist`, the
  entitlements and the asset catalog parse.
- No type is declared twice across Videoza's target; nothing in the fork still names a Photo Browser type it no
  longer has.

- **A second, independent read of every new file** against the real declarations (with the same toolchain for
  the parts that compile here) found no compile error it could confirm, and six behaviour slips, all fixed: the
  looks kept for a frame ignored a change of lens correction; the Stickers menu could swallow its sheet; folder
  listings didn't leave hidden files out (a `._Name.vep` would have shown as a broken project); a hand-off "by
  reference" wasn't checked against this workspace's marker; Photo Browser repeated a notice on every return with
  no folder open; a sound slider's undo step could stay open if its sheet closed mid-drag. The workspace now also
  looks for the remembered drive off the main actor (`VZWorkspace.ready`).

- **A usability audit of every screen, from the code** (Dec 31; part of the interface research,
  [`videoza-ux-research.md`](videoza-ux-research.md)) listed fifteen likely functional slips and a handful of
  smaller ones. **All were put right the same day** (none tried on a device):
  - with a panel open a tap on the timeline or the text strip no longer changes what is selected; one-tap
    actions inside a panel (Rotate, Mirror, Fit, Fill, a crop, Mute, a move on the canvas) join the panel's undo
    step, so ✕ takes them back; Text / Caption followed by ✕ leaves no text behind;
  - the drive-disconnected sheet has **Close Without Saving…** (`VEEditorSession.abandon`); the opening screen
    has **Cancel** (the half-made project is removed); closing shows "Saving…"; a project made by this launch
    and closed empty is removed (`VZEditorHost.closed`);
  - **Add Music or a Sound** opens the picker for audio only (`VEImportRequest.audioOnly`) and a sound's tile
    shows its name; what was ticked on the Drive tab is kept when Files or Photos adds more;
  - a Save button that has done its job can't be pressed again; the export screen remakes only its two times
    each tick (the cancel question no longer sits in a view rebuilt twice a second); 50 / 60 fps is dropped to
    30 when 4K is chosen on an iPhone that can't offer it;
  - sideways, full screen works; the speed slider's 1x is its centre (each half has its own scale); the cut
    squares are not drawn until transitions exist (`VETimelineView.showsCutHandles`); a very narrow clip can be
    trimmed from both ends;
  - **Split and Freeze act on the selected clip** when there is one (Split is greyed, Freeze says so, when the
    playhead isn't on it); Text, Caption and Stickers need a video first; the Stickers menu is greyed in a
    read-only project; texts and stickers are laid on rows of the strip so that none on a row overlap in time
    (`VZOverlay.rows`); a message repeated while it is up gets its full time again.

## 9. What has never been run — and where trouble is likeliest

1. **Everything on screen and everything that touches AVFoundation, Core Image, Vision, Photos or UIKit.** None of
   it has met a compiler with the iOS SDK.
2. **`VZKernels.metal`.** If the Metal step fails the build, the quickest way on is to remove the file from the
   target: lens correction then falls back to a built-in pinch (the right direction, not the right curve) and the
   fast warp simply stays unavailable.
3. **The hand-over in practice**: that a second app on the same team is granted the app group; that both apps see
   an external drive at a path where the marker can be read; the timing of `open(_:)` between the two.
4. **Retouch quality on moving people**: how steady Vision's landmarks are from frame to frame, and whether the
   leaning (0.55 toward each new frame) is too much or too little.
5. **Embedded artwork**: whether `AVAssetWriter` keeps a `commonIdentifierArtwork` item in an MP4.
6. **Export times** with a retouch on (the mesh warp at 4K is slow by design).
