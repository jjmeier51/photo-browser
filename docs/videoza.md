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

**Added Jan 1, 2027 (second round — the first build on an iPhone):**

| Tool | What it is |
|---|---|
| **Remove** | Paints something out of a clip on every frame (`VZEraseRegion`, §6c): a frame dragged over it on the video, round or box, filled **from nearby** (the picture from beside it, matched to its surroundings) or **smooth**; **Follow from Here** tracks a moving thing through the clip. On the graphics chip, in the video's own light — HDR stays HDR. |
| **Camera** | The camera turned after the fact (`VZCamera`, §6c): up / down, left / right, level, zoom — the change of perspective a turn makes, worked out exactly from the frame, enlarged to fill. Presets for a clip shot from above or below. |
| **Body** (more) | Seven whole-figure **presets** (Slimmer, Hourglass, Taller, Athletic, Curvier, Petite, As shot) to start from; new sliders **Tummy, Shoulders, Thighs, Calves, Feet** (`VZShapeExtra` — Videoza's own, added to the photo editor's mesh). A face or body missed for a frame is **held** from the last one found (up to 0.45 s) instead of the shaping snapping off and on. |
| **Face** (more) | **Slim face** (the jaw drawn in). |
| **Makeup** (more) | **Foundation, Contour, Highlighter, Gloss, Bright eyes** (`VZMakeupExtra`), and four more looks (Glam, Dewy, Sculpted, No-makeup). |
| **Skin & Hair** (more) | **Under-eye**; hair **Highlights** (a second colour toward the ends) and **Shine**; and the hair is now found **by its own colour**, read from above the forehead, so a collar or a shoulder of another colour is left alone. |
| **Audio** | Replaces Sound (`VZAudio.swift`): **Replace the Sound** (the clips' own sound muted, one piece run under the whole video, looping, faded out); **thirty pieces of music that come with the app** (`Music/`, made by `mac/videoza_music.py`); every sound on its own track with volume, start, skip, length, speed (pitch kept or not), fades, **repeat**, mute; all clips' volume together. |
| **Reorder** | Every clip as a row to drag into order (`VZReorderSheet`); one undo step. |
| **Export** (more) | **"≈ 84 MB · about 40 seconds"** at the top of the sheet, kept up to date — the time from how fast this iPhone exported before (`VZExportPace`), a rule of thumb until it has. |

**Every shape slider says which way is which** under its two ends ("smaller … bigger", "thicker … slimmer"), so
nobody has to try one to find out. One value is turned round from the photo editor's: there a positive `nose` is a
*smaller* nose; in Videoza `nose` is a size like eyes and lips (`VZRetouchRender` flips it on the way in — keep
that if the photo editor's convention ever changes). A background filter is applied before the clip's own Filter
and Adjust, which still cover the whole picture.

A strip under the timeline shows when each text and sticker is on screen; a tap selects one.

**Not built** (each is a CapCut feature, see the research file): transitions between clips, keyframes, overlay
(picture-in-picture) tracks, masks, chroma key, speed curves, auto captions, text-to-speech, voice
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
the device) and leans each look on the frame before it so shapes don't shimmer. The frame is drawn small **once**
for all three lookers (they used to be handed the frame's whole recipe and each drew it again), and the
person-outline request is kept from frame to frame while they follow one another.

**The mesh warp runs on the graphics chip** (`vzMesh` in `VZKernels.metal`; Jan 1, 2027 — it used to be off by
default). The kernel has still never run on a device, so it is **tried before it is trusted**: the first time it
is wanted, `VZKernels.meshCheck` warps a 32 × 32 test picture with a known mesh and reads the answer back — the
part that should have moved right and down must have. A kernel that didn't build, or moves things the wrong way,
fails there and the photo editor's own warp is used (Core Graphics on the processor, with the frame read back from
the chip and sent up again — tens of milliseconds at preview size, far more at 4K). *Settings ▸ Retouch* shows
which is in use and can turn the chip off. The person's outline is applied on the chip as well (it is a third
input of the kernel), so a shaped frame never leaves it.

- the **preview** does the retouch on a copy at most 960 px on its longer side (600 while a slider is held and
  only the slow warp is available — `VZFX.side`);
- the **export** does every frame at full size.

### The preview's short cut (`VZLive`, Jan 1, 2027)

Every change used to rebuild the whole composition and hand the player a new item — a tenth of a second's wait
and then a reload for **every step of a slider**, a sticker under a finger, a pinch on a clip. That, more than the
warp, was why body shaping trailed the finger.

Now `VEEditorSession.rebuildPreview` (the name is historical):

1. **publishes the document's current looks** — each clip's effects, filter, opacity, placement, crop and
   (non-picture) background, and the text and sticker layers — to `VZLive.shared`;
2. compares the project's **structure** (`VEProject.vzStructure`: the project with every look taken out) with
   what the player's item was built from (`VEPlayback.builtKey`, which also holds the proxy choice and the preview
   size). **Equal → nothing is rebuilt**: `VEPlayback.redraw()` asks for the frame under the playhead again.
   Different → the composition is rebuilt as before.

The preview's compositor reads `VZLive` for every frame in place of what its instructions were built with
(`VECompositor.compose`, `instruction.fast` only — an export or a cover never does). What is published is always
the newest document, so it can't be stale.

`redraw()` hands the item a new instance of its video composition — Apple's documented way to have a paused frame
drawn again (QA1966) — at most thirty times a second, the last always landing. Because some developers have found
that this does *not* redraw, the first use checks that the player really asked for a frame (`VZLive.drawnCount`); if not it
tries a seek to the same time, and if neither draws, `redrawWorks` goes false and the editor rebuilds as it always
did. Requests the player drops are answered "cancelled" rather than drawn (`VECompositor`'s epoch), every preview
request goes through one queue whichever compositor it was made for (each redraw gets a new compositor), and the
two Core Image contexts are made once for the app. The short cut is not taken while the item in the player has
failed or was built with clips missing (`VEPlayback.canRedraw`) — then the next change rebuilds, as it always did.

**A new per-clip value that changes only how a clip looks goes in three places**: `VZLiveLook`, `vzLooks`, and
the list of things `vzStructure` blanks. Leave it out of the third and every change to it rebuilds the player
(slow, but right); leave it out of the first two with it blanked in the third and the preview never shows it.
`sh Videoza/tests/model/run.sh` checks which changes count as which.

**Compare** (the split-square button in a retouch panel's header, held down) publishes the selected clip without
its effects and filter — the clip as shot — and changes nothing.

### Standard-range pictures on HDR video (`VZHDR`, Jan 1, 2027)

Text and stickers looked faded on HDR video. An HDR project is worked on in linear light and written as HLG; a
sticker's white is 1.0 on that scale, and where the *video's* white sits depends on how Core Image reads HLG.
Apple's own descriptions differ (HLG decoded to 0…12, which puts 1.0 at HLG signal 0.5 — a mid-grey, a quarter
of the light of reference white; or reference white at 1.0), and the fault as reported — "white becomes grey"
over HLG — fits the first. So it is **measured on the device**: `VZHDR.referenceWhite` puts a patch of HLG
reference white (signal 0.75) through the compositor's own conversion and reads it back, and standard-range
pictures — text, stickers, **photos and colour backgrounds too** — are multiplied by that before they are laid on
(`VEInstruction.sdrLift`). If the reading is 1.0 nothing changes. *Settings ▸ HDR*: Match the video's white
(default) / Brighter (× 1.5) / Off. **Unmeasured until it runs on an iPhone** — if stickers are still dull there,
the reading came back 1.0 and Brighter is the setting to use; if they glare, Off.

**Hair colour is an approximation.** iOS gives a hair matte only for a photo as it is taken, so the hair is taken
to be: inside the person's outline, round and below the face, not skin, not the face's own middle. Clothes at the
shoulders can take some of the colour.

**The photo editor's shaping code is called from the render queue.** Those types are main-actor by default in
Photo Browser; calling their synchronous functions from a nonisolated context is a *warning* in Swift 5 mode
(expect a batch of them in `VZRender.swift`) and is sound — none of them touches shared state.

### Looking closer (the preview's zoom, Jan 1, 2027)

`VEPreviewUIView` shows its picture, selection frame and guides inside a `stage` view whose transform is the
zoom: **a zoom of the view only** — no crop, no change of shape, nothing saved, nothing in the export. Two
fingers zoom (up to 8×) about the point between them and carry the picture along; one finger moves it once
zoomed; two taps, or the badge that shows the zoom, put the whole picture back. With a clip or a sticker selected
a pinch still resizes *that*, so the **magnifier button** on the preview gives the gestures to the view instead
(`zoomLocked`); inside a retouch panel nothing has a frame, so a pinch zooms straight away. A closer look is
drawn with more pixels (the preview size reported is scaled by the zoom, up to the usual 1920 cap).

## 6c. Remove, Camera, and the tools added to Body, Makeup and Hair (Jan 1, 2027)

The order of a clip's first stage is now: **things painted out → lens correction → retouch → contort → camera
angle**, then crop, filter and Adjust as before. All of the new drawing is Core Image's own filters on the
graphics chip (`VZMoreRender.swift`): nothing is read back, nothing is clamped to standard range, so **an HDR clip
stays HDR through every one of them**.

**Remove** (`VZEraseRender`). The photo editor's object removal copies real patches of the photo into the hole on
the processor — a second or so a picture, and a different answer for every frame, which on video is a shimmer. So
video gets its own, steady way:

- **From nearby** (the default): the picture from just beside the region is moved over it (which side:
  `from`, or the side with the most room; how far: `reach`), and its light and colour are eased to the hole's
  surroundings — both are blurred right down and the moved picture is *multiplied* by how they differ. Real
  texture, the same on every frame.
- **Smooth**: the surroundings flowed in (`flow`: the picture with the hole cut out, blurred at five widths —
  a blur spreads only what is there — the sharper laid over the wider). Right for a plain wall, sky, skin.

It is good at something small against a fairly even background — a sign, a switch, a mark, a logo, a blemish — and
poor at something large against detail, where only a real content-aware fill (or a generative one) would do. A
region's place is fractions of the clip's own frame; **Follow from Here** (`VZTracker`: Vision's object tracker
over the file's frames, read once, from the playhead to the clip's end) keeps where the thing went as a `track`
by source time, so it holds through trims, speed changes and splits. On the preview the region is the selection
frame (`eraseGizmo` / `eraseTransform`): dragged and pinched like a clip.

**Camera** (`VZCamera`). A camera that only turns sees the same scene through a different window, and that window
can be worked out exactly from the frame (a homography) — no depth, nothing invented. The picture's middle is
kept in the middle (a bare turn slides the whole picture away: a 12° tilt by a third of its height), so what is
left is the change of perspective; the corners that swing in are hidden by enlarging just enough (`cover`, found
by bisection), plus or minus Zoom. It cannot show what the camera never saw, and it cannot move the camera
*sideways* — that needs to know how far away everything is (the Mac's Reframe does it for photos, from depth).

**Body and face** (`VZShapeExtra`). The photo editor's mesh has no shoulders, tummy, thighs, calves or jaw; these
are added to it — same conventions (a positive value draws in toward the part's own middle) — from the same pose
and face landmarks. Thighs and calves are tubes along hip → knee and knee → ankle, strongest at the limb's edge
and nothing at its middle line or its joints.

**Hair** (`hairMask`). There is still no hair matte for video. The mask is now *where hair can be* (inside the
person, round and well below the head, not skin, not the face) **and** *what this person's hair looks like*: the
colour is averaged from the band above the forehead and only what is near it is kept — except close to the head,
where the shape is trusted by itself. All on the chip (an area average and a difference; no read-back).

## 6d. A blur that can be barely there, a better outline and body, and Reverse (Jan 1, 2027, fourth round)

Asked for: finer steps in the background blur ("just barely blurred"), better body recognition, and clips that
play backwards.

**The blur's scale** (`VZBackdrop.blurSigma(side:)`, `blurCurve`). The first scale was a straight line with a
floor — radius = 2 px + blur × 4.5 % of the longer side — so the slider's lowest setting was already plainly
blurred and every step was a large one. The fine scale (`blurCurve` 2) is a curve with no floor:
radius = 5 % of the longer side × blur^2.2. Its lowest setting is nothing to speak of, "Barely" (0.12) is about a
pixel on a 1080p frame — the softness of a lens slightly open — and half the slider's travel is spent under a
fifth of the strongest blur; the top is as strong as before. Five named steps (`blurSteps`: Barely, Soft, Medium,
Strong, Most) sit above the slider. **A clip saved on the first scale keeps it** (a document without `blurCurve`
reads as 1) so it looks as it did, until its slider or a step is next touched; a clip with no blur starts on the
fine one. The radius is a part of the picture's size, so the preview's small copy and the export agree.

**The person's outline** — three faults, all in how the outline was *used*:

1. *It may not have counted at all.* Vision hands the outline over as a one-channel picture, which Core Image
   reads as **red only**. The blend, the multiplying of masks and the warp are written for a grey mask; given red
   alone a mask counts for a fraction of what it says, or for nothing — people left in with their background,
   blurred and filtered with it. `personMask` now makes it grey (`CIMaximumComponent`) as it is made. (Apple's own
   example uses the red-mask blend for this reason. Which of the two it was on the device is not known — nobody
   has looked; the grey mask is right either way.)
2. *Its edge was a fringe.* The outline is far smaller than the frame and fades from person to background over
   several of its own pixels; stretched over a 4K frame that was a soft band of unblurred background round
   everyone, in visible steps. For the background tools it is now enlarged smoothly (a bicubic with no ringing)
   and the fade made about twice as quick about its middle (`VZRetouchRender.edged`). The other users of the
   outline (the warp, skin, hair) want it soft and get it as before.
3. *The blur smeared people into the background.* Blurring the whole frame and laying the people back over it
   puts a ghost of each person round their edge. The background is now blurred **without the people in it**: they
   are cut out (made clear), what is left is blurred, and each pixel is made solid again — Core Image blurs colour
   and coverage together and the colour matrix divides one by the other as it sets coverage to 1 — with the plain
   blur underneath for the places no background reaches. Three blurs a frame where there was one.

The lookers are also given more to look at when an outline is wanted (a 960-pixel copy, not 720: the usual
outline is drawn at up to 960 × 540). **Settings ▸ Background ▸ Finer outline of people in exports**
(`VZRetouchRender.fineOutline`, off by default) uses Vision's most careful outline for an export's frames — hair,
fingers, the gap between arm and body — at several times the time per frame; the preview never does.

**The body** (`VZBodyFinder`; the photo editor's `BodyPose.detect` is untouched and no longer used by Videoza).
The editor's finder asks Vision once and takes the first body listed. In a video that went wrong four ways:

| What went wrong | What is done |
|---|---|
| With several people, "the first" is no one in particular and changes from frame to frame — the shaping jumped between people | every body is weighed (joints found, how sure, size, how central) and, once there is a body from the frame before, **the one nearest it** is kept to |
| A person small in the frame is a few dozen pixels tall to Vision; joints come out vague or missing | a body under about 45 % of the frame's height is **looked at again close up** — the frame cut to that person and drawn at the lookers' full size — and the surer look of each joint is used |
| A joint dropping out for a moment (a wrist behind a hip) switched that limb's shaping off | a joint not found is **carried over** from the frame before, moved with the body — for at most `mostCarried` (10) frames, so a limb that has left the picture stops being shaped |
| An even blend with the frame before shimmered on a still body and trailed a fast one | each joint is **steadied by how far it moved**: under ~1 % of the frame it mostly stays, over ~4 % it is followed at once (`steadied`) |

A joint now counts from a confidence of 0.2 (it was 0.1) and a body needs two of its shoulders and hips, with a
third joint or both shoulders (a head-and-shoulders shot is a body). A look is remembered under the frame's own
time in the video (`look(… frame:)`), not the time it was shown at — the two differ for a clip playing backwards.
It is still Vision's pose model: someone turned fully away, mostly hidden or tiny stays not found.

**Reverse** (`VZReverse.swift`). AVFoundation cannot play a track backwards — a player, a composition and an
export all read forwards — so, like every editor that has this, Videoza writes a **reversed copy** of the video
once (`VZReverser`): the frames decoded forwards a run at a time from the end of the file (a run is what fits in
about 320 MB — a dozen frames of 4K HDR, sixty of 1080p) and written out in the opposite order, HEVC, at the
original's data rate or more, 10-bit with its colour description when the video is HDR. The copy is
`media/derived/<media id>.reversed.mp4` in the project (`VEMediaSource.derived.reversed`); the original is only
read. A clip with `reversed` set is then built from the copy, its range counted from the copy's other end
(`VECompositionBuilder`: start = length − the range's end), and everything after that is an ordinary clip.

- **Tool bar ▸ Reverse / Forwards** (`toggleReverse`). The first time for a video shows "Reversing…" with a
  Cancel; after that it is one undo step and immediate, in either direction. Split clips of one video share the
  one copy, and the whole video is reversed — not the clip's stretch — so a clip can still be trimmed wider.
- **No sound.** The copy is the picture only: a clip playing backwards is silent (its toast says so). Reversed
  sound was left out deliberately; it can be added.
- **What knows about it**: `VEClip.sourceTime(atOffset:)` (freeze frame, the crop screen, a followed Remove
  region's gizmo) counts from the end of the range; the compositor gives the first stage `shotTime` — the frame's
  time in the video as shot — so a region that follows something is looked up where it was marked, while the
  lookers keep a time that runs forwards (their frame-to-frame steadying needs that) under a key of their own
  (`clipID + "<"`); Split gives the half before the cut the *later* part of the video; each trim handle trims
  the end of the video it is drawn at.
- **When the copy isn't there** — a video relinked to another file (its old copy is deleted,
  `forgetReversedCopy`), a copy that was stopped or failed — the clip is built playing forwards and reported
  (`VEBuiltComposition.unreversedClipIDs`); opening the project, or a relink, makes the missing copies again
  (`remakeReversedCopies`), and **an export refuses** until they exist (`VEExportService`: preflight and run)
  rather than write the clip forwards. **Forwards always works**, copy or no copy — it is the way out. A copy
  that is in its place but no longer noted on the media (an undo past the first Reverse takes the note back, not
  the file) is noted again, not made again (`adoptReversedCopy`); a duplicated project and a video found where it
  was moved to keep theirs. Clear Caches does not touch the copy (`media/derived` is not a cache folder).
- **While it is made** the screen is kept awake and iOS is asked for the short time it gives an app that is
  left; a long video left half-way fails cleanly ("Keep Videoza open while it works") and nothing is changed.
- **Trimming**: the timeline's limits for the two handles are swapped for a reversed clip (`VETimelineView`), and
  the session never lets its range run past the end of the video.
- Following (Remove ▸ Follow) is still not offered on a reversed clip.

## 6f. Two faults seen on the iPhone (Jan 1, 2027): a soft preview, and sliders under the home bar

**"The video in the player is low quality."** Two causes, both the preview's own economies:

1. *A retouched clip was worked at 960 pixels and enlarged.* Any clip with a retouch, a background, makeup or
   skin work on it goes through `VZRetouchRender`, which in the preview works on a smaller copy. That copy was
   960 on its longer side whatever the screen — about 40 % of the pixels an iPhone shows it at. It now works **as
   large as the preview draws** (`VZFX.side(… shown:)`, up to 1920; the compositor passes its render size):
   1440 at most while playing, full size when paused (a pause redraws the frame), and still 960 / 600 when bodies
   are shaped the slow way, off the chip.
2. *Footage was played from 720p stand-ins.* A "proxy" was made for every video over 1080p or over 30 frames a
   second, and used whenever the drive measured under 80 MB/s — which is every iPhone with a USB 2 port. An
   iPhone's 4K video needs about 12 MB/s. `needsProxy` now compares what the video itself needs with what the
   drive gave (with three times to spare); stand-ins are 1080p (`proxyName`), and the 720p ones already made are
   let go of when the project opens (`dropSmallProxies`). The stall detector still switches to stand-ins if
   playback really struggles, and says so.

**"The sliders are too far down — the iPhone thinks I'm switching apps."** A tool panel had its ✕ / title / ✓
row on top and its controls under it, so the lowest slider sat in the strip along the bottom edge where iOS
takes a sideways drag for "switch apps". The row is now **under** the controls (`VEToolSheet`): only taps are
down there. And the editor asks iOS to defer its bottom-edge gestures (`.defersSystemGestures(on: .bottom)`): the
first drag there goes to the app, a second one goes home — which also protects the tool rows, which scroll
sideways at the bottom.

**The real cause of the cut-off panel (found from a second screenshot, the same day).** Moving the row was not
the fault's cure. The panel was declared `.frame(minHeight: 72)`. In SwiftUI a minimum with no maximum does not
mean "at least 72, and as tall as my contents": it means "anything from 72 up to my contents, as you offer" — so
the view is *squeezable down to 72*. The picture above it has `layoutPriority(1)` and takes every point the rows
below don't insist on, and what the panel insisted on was 72. It was given 72, and its 170 points of controls
were drawn **centred on that slot**: fifty points up over the timeline and fifty down, past the home bar and off
the screen. (The screenshot shows exactly that: the knobs lying over the clip strip, ✕ / ✓ half off the bottom.)
Now `VEToolSheet` and the whole tool area are `.fixedSize(horizontal: false, vertical: true)` — "exactly what I
hold" — and the panel is told how much room the screen has (`toolArea(room:)` → `most`), scrolling inside that
when it holds more (its bar shows). With a panel open the picture may go down to 150 points, so a short iPhone
fits too. The crop screen got the same two protections.

Rules from these: **nothing under the picture in the editor may be squeezable** — no `.frame(minHeight:)`
without `.fixedSize` on a row or a panel there (give a true height, or `fixedSize`); **a control that is dragged
never goes in the bottom row of the editor** (taps only there);
the preview's working size follows what is shown — don't put a fixed number back; a stand-in is for a drive that
can't keep up, not for large footage.

## 6e. AI Director (Jan 1, 2027)

Video generation and editing through the owner's Astria.ai account — **its own document:
[`videoza-ai-director.md`](videoza-ai-director.md)** (where every fact about Astria's API comes from, the
architecture, what leaving the app does and doesn't stop, the money rules, what is not built, and what to try
first on the iPhone). In brief, for someone changing the editor:

- It lives in `Videoza/Videoza/AI/`. Three of its files are Foundation only and tested on Linux
  (`VZAICore`, `VZAIClient`, `VZAITimeline`); the rest is iOS.
- **One `VZAIDirector` for the app**, booted by `VZAppDelegate` at launch — not by the editor. Jobs are kept in
  `Application Support/AIDirector` (not in a project, not on the drive).
- **What it adds to a project** is ordinary: a result is copied into the project's `media/` and becomes a clip.
  Three things ride in a clip's `extra` (so the document format and older builds are untouched): `aiJob`,
  `aiOriginal` (the clip it took the place of — what **Original** puts back) and `aiSound`.
- **`aiSound` is the one engine change**: `VECompositionBuilder` plays, on a track of its own, the stretch of
  *another* video's sound that goes with the clip's stretch of the AI video (`VZAISound.range(for:)`), and leaves
  the clip's own sound out unless `keepOwn`. It is part of the clip, so it needs nothing from split, trim or speed.
- **Create AI Video** (from Photo Browser): a hand-off with `purpose` "ai" becomes a project whose media are
  *references* and whose timeline is empty (`VZHost.receiveReferences`, `VZNotes.aiReferences`); the editor
  opens with AI Director up and the references in it, each video trimmable (`VZAITrimSheet`); the result can go
  straight back to Photo Browser from Review (`VZSaver.handOver`). `videoza-ai-director.md` §12.
- In the editor: a gradient **AI** button **in the top bar**, always in sight (`openAI`: the selected video
  clip, else the one under the playhead, else new footage; the queue when a result is waiting — a green dot says
  so); **AI Director** in the project's tool row and **AI Edit** first in a video clip's tools; **Original** on a
  clip that replaced something. (At first it was only in the tool rows, and was not found.)

## 6b. Export (Jan 1, 2027)

**Leaving the app no longer ends an export.** iOS takes the graphics chip and the video encoder from an app the
moment it is not in front (`MTLCommandBufferError.notPermitted`; an `AVAssetWriter` fails with −11847 and, in
Apple's words, "there is no way to reliably pick up where you left off"). So:

- the timeline is written in **stretches** of at most two minutes (`VEExportService.stretch`), each its own file;
- on `willResignActive` the job **holds** the export (`VEExportGate`): the stretch under way is closed at the
  frame it has reached — while the encoder can still close it — and kept;
- on `didBecomeActive` it carries on from that frame. If closing failed because the encoder had already gone,
  only that stretch is made again;
- at the end the stretches are joined **without being encoded again** (a passthrough `AVAssetExportSession`),
  with the sound, which is encoded once for the whole timeline (it needs neither chip nor encoder);
- a video of two minutes or less that is never held is written in one go, picture and sound together, straight
  to its final file — exactly as before.

A notification says when it pauses ("open Videoza and it carries on") and, if the app is away, when it finishes.
Elapsed time and the time-left guess leave out the time spent waiting.

**With the app out of sight (rewritten Jan 1, 2027 (third round) — `VZBackgroundExport.swift`).** From iOS 26 an app can ask
for a *continued processing task* for work the person has just started; iOS shows its progress as a Live Activity
(Lock Screen, Dynamic Island, with a way to stop it) and lets it run on. Videoza asks for one at the start of
every export, and takes the best of three ways when the app is left (`VEExportJob.resignedActive`):

| | When | What happens |
|---|---|---|
| **With the chip** | the task was granted with the graphics chip — the device offers it (`BGTaskScheduler.supportedResources`, asked at run time: Apple publishes no list) and the app carries the **Background GPU Access** entitlement (now in `Videoza.entitlements`) | the export carries on at full speed |
| **On the processor** | the task was granted without the chip, and the project has no retouch and no lens correction | frames are drawn by Core Image's software renderer while the app is away (`VZRenderMode`, a second pair of contexts in `VECompositor`) — several times slower — and on the chip again the moment the app returns |
| **Held** | no task (iOS 17–25, or iOS refused); a project with a retouch and no chip (finding the face and body needs it, and a frame drawn without them would be *wrong*); or the processor's way failing | as before: stopped at a frame, what is made kept, carried on when the app is in front |

A task that iOS ends — the person stopping it from the Lock Screen, or iOS short of resources; the two can't be
told apart — *holds* the export rather than losing it. Force-quitting the app ends it. The Live Activity's second
line is the percentage and the time left. *Settings ▸ Exporting* says which of the three this iPhone gets.

**If the build fails with a signing error naming Background GPU Access**: add the capability under the target's
Signing & Capabilities (which registers it for the app's identifier), or delete the key from
`Config/Videoza.entitlements` — exports then use the second and third ways.

**The exports are the app's, not the editor's** (`VZExportCenter`). Export hands the job to a queue that lives for
the life of the app: the progress screen has **Hide** (carry on editing, or close the project — the export goes
on), a second export asked for meanwhile waits its turn, the editor's Export button shows the percentage while
its project is exporting, and **Home lists every export** — under way, waiting, or finished — where a finished
one keeps its three ways out (Photo Browser, Photos, Files) until it is cleared. What is exported is the project
as it was when Export was pressed (a copy of the document), so editing meanwhile doesn't change it. A project
can't be deleted while it is exporting.

**Faster**: the mesh warp on the chip and the single small drawing for the lookers (above) are where most of the
time went in a retouched export; the two Core Image contexts are shared; and the file is no longer "optimised for
network use", which wrote a large file out a second time at the end to move its index to the front.

Not done, and why: rendering straight into the encoder's own pixel format (4:2:0) instead of RGBA, letting the
chip finish a frame while the next is prepared (`CIRenderDestination`), and the encoder's speed-over-quality key.
Each is a real saving on paper; the first two risk wrong colours or torn frames that only a device shows, and an
unsupported encoder key is an exception that ends the app. They are listed in
[`videoza-performance-research.md`](videoza-performance-research.md) with their sources.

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
- **A change that is only a look must not rebuild the player** (§6, `VZLive`): a new per-clip look goes in
  `VZLiveLook`, `vzLooks` and `vzStructure`'s blanking; anything that changes *when* something plays, or the
  sound, stays structure. Anything that shows the document goes through `rebuildPreview()`.
- **No export frame may be drawn on the graphics chip while the app is in the background without the chip's
  grant** — it comes out as garbage, silently. Anything new in `VEExportJob`'s leaving-and-returning code has to
  keep that: the chip only with `backgroundHasChip`, else the processor (`VZRenderMode`, never for a retouched
  project) or the hold.
- **The export must be able to stop at any frame and carry on** (§6b): nothing in `VEExportService.encode` may
  assume it runs to the end, and nothing that needs the graphics chip or the video encoder may be started while
  `VEExportGate.isHeld`. Never go back to cancelling on a background-time expiry.
- **The editor has its own top bar** (`VEEditorView.topBar`); the navigation bar is hidden. Don't put its items
  back in `.toolbar` — on iOS 26 each becomes a glass capsule and a long project name is drawn over its
  neighbours (the first build's jumbled header).
- **A picture that is filled to a frame goes in an `.overlay` of the frame's shape, then `.clipShape`** — never
  in a stack with it (`VECoverThumb`): a filled picture asks for more room than its frame and the stack grows.
- **Glass** (`VZGlass.swift`) only on controls that float — top-bar buttons, badges over the video, a tool row's
  back button, the toast; never on tiles, the timeline, lists or panels, and never glass on glass
  (`docs/videoza-design-research.md`).
- Anything new in a clip's first stage must work in **linear, extended-range light** (no 8-bit rasters, no
  clamping to 0…1 on the way) — that is what keeps HDR clips HDR through Remove and Camera.
- **A person's outline is made grey where it is made** (`personMask`, `CIMaximumComponent`): Vision's is one
  channel and Core Image reads that as red only. Any new mask from a one-channel buffer needs the same.
- **The blur's scale is `VZBackdrop.blurSigma`** — never put the formula anywhere else, and never change what
  `blurCurve` 1 or 2 means (saved clips would change their look); a new scale is a new number.
- **A reversed clip plays from its reversed copy or not at all backwards** — there is no other way to play a
  track in reverse. Anything that turns a time on the timeline into a time in the video goes through
  `VEClip.sourceTime(atOffset:)` (or the compositor's `shotTime`), never `sourceRange.start + offset`; an export
  must never be written with a reversed clip whose copy is missing; and the original is only ever read.
- **AI Director** (`docs/videoza-ai-director.md` §5–§7): the request that costs money is sent **once per job** —
  `sendStarted` goes to disk before it, the prompt id the moment it is answered, and an answer that never came is
  *looked for*, never sent again by itself; nothing about Astria is written into the code that its catalog or its
  own tool doesn't state (no invented field, length, price or progress); a result is never applied by itself and
  never overwrites — a replaced clip is kept whole in `aiOriginal`; the key is in the Keychain and nothing in
  `AI/` logs. `sh Videoza/tests/ai/run.sh` before changing `VZAICore` / `VZAIClient`.
- The music in `Videoza/Videoza/Music/` is **generated** (`python3 mac/videoza_music.py`); never edit it by hand.
- The mesh kernel is trusted only through `VZKernels.meshWorks`; if `vzMesh`'s arguments change, `meshOnChip`
  and the trial change with it.
- Change `VideozaLink.swift` only in ways the other app's older build survives (new fields optional).
- `sh Videoza/tests/model/run.sh` and `sh Videoza/tests/handoff/run.sh` (with `SWIFTC` set) before changing the
  model, the notes, the hand-off format or Photo Browser's file work for it.

## 8. What was actually run

On Linux, with the Swift 6.2 toolchain and the app's own compiler flags (Swift 5 mode, default main-actor
isolation, member import visibility):

- **`Videoza/tests/model/run.sh` — 165 checks, all passing.** The engine's model with Videoza's additions, the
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

- **Jan 1, 2027 — live preview, zoom, export in stretches, HDR stickers** (§6, §6b). Run here: the model test,
  now **88 checks**, with the new ones on what is a look and what is structure (a retouch, a filter, a move, a
  sticker, a rename and a blurred background rebuild nothing; a trim, a speed or volume change, a removed clip,
  the frame rate, a background picture and the proxy choice do). Every changed file parses; an independent
  read-through of the changes was made and its findings fixed — two compile errors and ten behaviour bugs, among
  them: a short export held part-way would have had its first part overwritten by the join; Compare would have
  flashed instead of holding; a failed sound pass would have been delivered as a silent video; a part that grows
  (hips, a head) would have been cut off at the old outline on the chip; and redraws that overtook one another
  would have been drawn side by side. **Nothing else could be run**: the redraw, the
  kernel and its trial, the zoom's gestures, the HDR reading, the pause and resume of an export and the join of
  its stretches all need an iPhone.

- **Jan 1, 2027, second round — after the first build on an iPhone** (two screenshots: project covers spilling
  over their tiles on Home; Close, the project's name and Export drawn over one another in the editor, and a
  black band under the tools). Both layouts are fixed (§7's two rules say how). Run here: the model test, now
  **165 checks** — the camera's arithmetic (no turn changes nothing; a tilt narrows the top and keeps the middle;
  enlarged by `scale` the frame is covered again; a roll of 90° takes a corner where it should), a region's
  track (held at its ends, followed between), which side a fill comes from at each edge, the body presets,
  the new makeup / hair values, looping sounds, and the export's time guess; the hand-over test, now **51**
  (with the order of several videos: by date, by name, reversed, kept through the hand-over). The thirty music
  tracks were generated and checked by their generator (they decode, none clips, none is silent, no two alike) —
  **nobody has listened to them**. Everything else in this round is untried: see §9.
  An independent read-through of this round found no compile errors and eight behaviour bugs, all fixed: a tall
  tool panel squeezed the picture to almost nothing (panels now scroll past a limit and the picture keeps a
  minimum height); a second Replace the Sound stacked on the first; a cancelled picker left "replace" armed for
  the next sound added; the Feet slider ran backwards; a pinch couldn't make a painted-out region small; a
  stopped Follow could end a newer one; a followed region's fill could swap sides mid-clip; and the Retouch
  level of the tool bar could be left open behind a clip that had gone.

- **Jan 1, 2027 (third round) — background export, the export queue, and the rest of the design research** (§6b; the design
  list in `videoza-design-research.md`, all twelve now built: the glass rule — clear over the video only, solid
  on the editor's rows — the transport in CapCut's order, a music strip under the timeline with text and stickers
  above it, 22-point tool symbols over 11-point labels, stepped export controls). Tests unchanged (165 / 51) and
  passing; every file parses; an independent read-through of the export changes was made and its findings fixed —
  no compile errors, eleven behaviour bugs, among them: a task taken back with the app away could let one frame
  be drawn on the chip; a stretch lost in the background could end the export instead of holding it; the first
  export (whose notification question leaves the app inactive for a moment) and a queued one whose turn came in
  the background never asked iOS for a task; an export cancelled while its project was being saved stayed in the
  queue for good; every job was kept alive for ever by its own finish callback; and a tool panel on a short
  iPhone was pushed off the screen by the two timeline strips (they now step aside while a panel is open).
  **None of it has run**: whether this iPhone is offered the chip in the background, whether the processor's way
  is let work at all (the encoder may be refused there — then it holds), and how the Live Activity looks are all
  to be seen on a device.

- **Jan 1, 2027, fourth round** (blur, outline, body, Reverse — §6d). Run here: the model test, now **184
  checks** — the blur's fine scale (its bottom is no blur, Barely is about a pixel at 1080p, it only ever rises,
  its top matches the old top, it scales with the picture, an older clip keeps the first scale through a save),
  a reversed clip's arithmetic (where in the video it is at each moment, at any speed; which videos need a
  reversed copy; that turning a clip round is structure); the hand-over test (51); every Swift file parses.
  The reverser, the body finder, the outline and the cut-out blur are AVFoundation, Vision and Core Image: none
  of it could be run here.
  An independent read-through found no compile errors and eleven behaviour issues, all fixed: a reversed clip's
  trim handles limited by the wrong ends (and able to run past the video); looks remembered under a time that is
  not a frame's own on a reversed clip; Forwards unable to turn a clip forwards when its copy was missing; a
  quietly relinked video never getting its copy again; no keep-awake while reversing; the timeline's pictures
  wrong for a trimmed reversed clip; carried joints sliding when the hips dropped out; head-and-shoulders shots
  no longer counted as a body; copies re-made although the file was there; runs of thousands of frames when a
  file states no frame rate; and smaller things (Reverse offered on GIFs, a waveform on a silent clip).

- **Jan 1, 2027, fifth round — AI Director.** Run here: `sh Videoza/tests/ai/run.sh` (**167 checks**, the whole
  core against written Astria answers — no network, no credit) and the model test, now **227** with AI Director's
  timeline arithmetic. See `docs/videoza-ai-director.md` §9 for what each covers, and §10 for the order to try
  things in on the iPhone. Nothing was sent to Astria.

## 9. What has never been run — and where trouble is likeliest

**AI Director (fifth round): none of it has run on an iPhone or against Astria.** Start with
`docs/videoza-ai-director.md` §10 — the key and balance (free), then one short Seedance 2.5 Draft edit.

**From Jan 1, 2027 (fourth round) (blur, outline, body, Reverse) — none of it has run on an iPhone:**

- **Background ▸ Blur**: does "Barely" look barely blurred, and is the person now sharp with the background
  blurred — no ghost round them, no fringe? If the person's edge looks hard or eaten into, the number to change
  is `edged`'s `gain` (1.9; 1 is the old soft edge). If the background near a person looks dark or wrong in
  colour, the cut-out blur's colour-matrix step is the suspect (`backdrop`, `solid`).
- **A clip blurred before this round** should look exactly as it did until its slider is touched.
- **Body**: two people in the frame (the shaping should stay on one); a person far from the camera (their legs
  and waist should now be found); an arm passing behind the body (no blink). The closer look costs a second pose
  request on frames where the person is small — watch the preview's smoothness there.
- **Reverse**: the first reverse of a clip (does the copy get made, how long does it take, does the clip then
  play backwards, right way up, in the right colours — HDR especially); Forwards and Reverse again (immediate);
  trim and split a reversed clip; export it; duplicate the project and open the duplicate (Reversing should run
  again by itself). The reverser's writer settings and its run-by-run reading are the likeliest place for
  trouble: if it fails the toast says the video couldn't be reversed and nothing is changed.

**From Jan 1, 2027 (third round) (background export):**

- **Does it build?** The new entitlement is the likeliest thing to stop it — see §6b for the two ways out.
- **Settings ▸ Exporting** says what this iPhone offers. Start an export, go to the Home Screen: a Live Activity
  should appear. Come back after a while: the percentage should have moved (with the chip), moved a little (on
  the processor), or say Paused (held) — and in every case the finished video must be whole.
- **Two exports at once**: the second should say it is waiting, and start when the first ends.

**From the second round of Jan 1, 2027:**

- **Home and the editor's header** — the two layouts from the screenshots. If covers still spill, or the header
  is still crowded, a screenshot says more than anything else.
- **Remove** — if a "from nearby" fill comes out too dark or too bright, the two pictures handed to
  `CIDivideBlendMode` in `VZEraseRender.fill` are the wrong way round for this iOS (Apple's wording on which is
  divided by which is ambiguous): swap them. Otherwise the fill's look is the unknown: whether "from nearby" matches its surroundings, and whether the
  frame on the video sits exactly over the patch (with a lens correction or a camera angle on the clip they can
  sit slightly apart — §6c). Follow has never tracked anything.
- **Camera** — which way each slider turns the picture is by arithmetic, not by eye.
- **Shoulders / Tummy / Thighs / Calves / Slim face** — strengths are guesses; they may need to be stronger or
  gentler, and thighs depend on the knees being found.
- **Contour / Highlighter / Gloss / Bright eyes / Under-eye** — placed from landmarks by proportion; likely to
  need nudging on real faces.
- **Hair by colour** — may take too little on hair lit very unevenly, or too much on clothes the hair's colour.
- **The music** — synthesised, never heard by anyone: it may simply not be good enough.
- **Replace the Sound, looping** — a sound's joins when it starts again; two sounds now play together rather
  than one after the other.

**From Jan 1, 2027, in the order to look at them on the first run:**

1. **A retouch slider with a video paused** — the picture should follow the finger. If it only catches up after a
   pause, `redraw()` isn't drawing and the fallback (a rebuild) has taken over; *Settings ▸ Retouch ▸ In use*
   says whether the chip or the photo editor's method is warping.
2. **A shaped body or face that looks wrong** (torn, mirrored, moved the wrong way) — the mesh kernel passed its
   trial but is wrong on real frames: turn off *Shape bodies and faces on the graphics chip* and report it.
3. **Text on an HDR video** — see §6 for what each outcome means.
4. **Leave the app during an export, come back** — it should say Paused, then carry on; the finished video should
   play through the join without a jump, a repeated frame or a click in the sound. An export longer than two
   minutes is always joined, so check one of those even without leaving.
5. **The zoom** — a pinch with nothing selected, then with the magnifier on and a clip selected; one tap must
   still select when zoomed (it waits a moment for a second tap there).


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
