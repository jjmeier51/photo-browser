# Videoza — the current interface, read from its source, and a heuristic usability audit

**How to read these notes.** Videoza has never been built or run (`docs/videoza.md:7-9`, `:242-245`), so every statement
here comes from reading the Swift source on Dec 31, 2026. Nothing was seen on a screen.

- **"Code:"** = what the source definitely does. **"Inferred:"** = what follows from SwiftUI / UIKit layout and
  event rules or from arithmetic on the code's numbers — likely, but to be confirmed on a device.
- Point sizes of text styles are iOS defaults at the standard text size (caption2 11 pt, caption 12, footnote 13,
  subheadline 15, body / headline 17, title3 20, title2 22). Device heights are from memory and approximate.
- Heuristic tags are Nielsen's ten: **H1** visibility of system status · **H2** match with the real world · **H3** user
  control and freedom · **H4** consistency and standards · **H5** error prevention · **H6** recognition rather than
  recall · **H7** flexibility and efficiency · **H8** aesthetic and minimalist design · **H9** help users recognise,
  diagnose and recover from errors · **H10** help and documentation.
- No redesign is proposed; a finding carries at most one line on what it implies.

**File key** (all under `/home/user/photo-browser`):
`EV` = `Videoza/Videoza/Engine/VEEditorView.swift` · `ES` = `Videoza/Videoza/Engine/VEEditorSession.swift` ·
`TL` = `Videoza/Videoza/Engine/VETimelineView.swift` · `PB` = `Videoza/Videoza/Engine/VEPlayback.swift` ·
`IP` = `Videoza/Videoza/Engine/VEImportPicker.swift` · `EX` = `Videoza/Videoza/Engine/VEExportSheet.swift` ·
`CR` = `Videoza/Videoza/Engine/VECropScreen.swift` · `DOC` = `Videoza/Videoza/Engine/VEDocument.swift` ·
`ZT` = `Videoza/Videoza/VZTools.swift` · `ZO` = `Videoza/Videoza/VZOverlayTools.swift` ·
`ZS` = `Videoza/Videoza/VZSession.swift` · `ZM` = `Videoza/Videoza/VZModel.swift` ·
`ZV` = `Videoza/Videoza/VZSave.swift` · `HM` = `Videoza/Videoza/VZHome.swift` · `HO` = `Videoza/Videoza/VZHost.swift` ·
`APP` = `Videoza/Videoza/VideozaApp.swift` · `BR` = `PhotoBrowser/VideozaBridge.swift` · `DV` = `docs/videoza.md`.

---

## 1. What each screen shows today (order, sizes, what is tappable)

### Takeaway
Videoza is one dark home screen, a full-screen editor (navigation bar → preview at 38 % of the height → a 44-pt
transport row → a 120–170-pt timeline → an optional text / sticker strip → a 72-pt scrolling tool bar that a tool
panel replaces), and a handful of sheets. The big tool buttons are 64 × 54 pt, but most other controls (✕ / ✓,
transport icons, chips, swatches, trim handles, panel-foot buttons) are 14–32 pt.

### Cited Findings

**Theme.** Accent `#6B5CFF`-ish violet (0.42, 0.36, 1.0), second accent pink (0.98, 0.30, 0.62), background near
black, surface white 0.11, raised white 0.17, a violet→pink gradient — `APP:37-46`. Dark mode is forced — `APP:22`,
`EV:81`.

**Home (`VZHome`).**
- Navigation bar: large title "Videoza"; leading an **icon-only** menu (`externaldrive.fill` or `iphone`) holding
  "Projects are kept: On …", "Use the Drive…" / "Choose Another Drive Folder…", "Use This iPhone"; trailing a gear
  (app Settings) — `HM:40-46`, `HM:188-207`. A search field "Search projects" and pull-to-refresh — `HM:47-48`.
- Body, top to bottom with 22-pt gaps and 16-pt padding — `HM:31-37`: (1) the **New Project** card: a 52-pt circle
  with a plus, "New Project" (title3 bold), a footnote line, on the gradient, 22-pt corners, full width — `HM:81-99`;
  (2) if the drive is gone, a footnote card saying so — `HM:101-107`; (3) **From Photo Browser** — one row per
  waiting hand-off: tray icon, the file name or "N videos", "Sent 2 minutes ago", an "Edit" capsule; the whole row
  is the button; long-press ▸ Remove is the only way to dismiss one — `HM:109-135`; (4) **Projects** header with the
  workspace name at the right (caption, grey), then an adaptive grid (minimum 150 pt → two columns on an iPhone) of
  cards: a 150-pt cover with a duration badge, the name (subheadline bold, one line), "3 clips · yesterday"
  (caption2), "Needs recovery" in yellow when unreadable — `HM:21`, `HM:137-186`.
- Project actions (Open, Rename, Duplicate, Delete) exist only in a long-press context menu — `HM:157-162`. Delete
  asks first, with an explanation of what is and isn't removed — `HM:66-73`. Rename is an alert with a text field —
  `HM:61-65`. Failures are an alert titled "Videoza" — `HM:74-76`.
- Empty state: film icon, "No projects yet", "In Photo Browser, open or select videos and choose Send to
  Videoza." — `HM:144-152`. Projects are always sorted newest-edited first; there is no sort control — `HM:23-26`.
- **Settings sheet** (Form; "Done"): Workspace (three read-only rows + a long footer), Retouch ("Faster body and
  face shaping" switch + footer), About — `HM:270-303`.

**Opening screen (`VZEditorHost`).** A centred film icon (40 pt), a headline label ("Getting ready…", "Reading
what Photo Browser sent…", "Creating the project…", "Bringing the videos in…", "Loading media…", "Building the
preview…"), a progress bar ≤ 320 pt, a one-line detail (the file's name), and a percentage — `HO:230-249`,
`HO:65-67`, `HO:88`, `HO:145-152`, `HO:208`. There is **no Cancel / Close button** while it runs; a Close button
(and "Rebuild from Media" for a corrupt project) appears only on the failure screen — `HO:36-46`, `HO:52-63`.

**Editor (`VEEditorView`), portrait.**
- *Navigation bar* (inline, background white 0.08) — `EV:53-79`: leading text button **Close**; centre the project
  name as a button (headline, one line) that opens a Rename alert; trailing a **resolution capsule** (project
  resolution, caption bold, 6 × 3-pt padding ≈ 40 × 22 pt) that opens Project Settings, then **Export**
  (bordered-prominent; disabled when the project is empty or read-only).
- *Preview* — height `max(200, 0.38 × available height)` — `EV:42`. Over its top edge: "Proxy" and "HDR" capsules
  (caption2 bold), a small spinner while the composition is being rebuilt, and at the right a yellow "Missing media"
  capsule when files are missing (opens a dialog of "Relink …" buttons) — `EV:124-150`. Over its bottom edge a red
  caption box when a save fails — `EV:152-154`. With a clip or overlay selected, a 1.5-pt white frame with four
  10-pt corner dots is drawn round it; yellow centre lines appear while a move snaps — `PB:301-321`.
- *Transport row* (background white 0.1, padding 14 × 8) — `EV:185-207`: time "current / total" (caption,
  monospaced, grey, ≥ 110 pt wide), then **Undo, Redo, frame back, Play / Pause (title2), frame forward**, then the
  **full-screen** toggle. All are bare SF Symbols in body size, 18 pt apart, with no frame or padding.
- *Timeline* — a UIKit view given 120–170 pt — `EV:222-224`. Of that, content uses 18 pt of ruler + 6 + a 58-pt
  clip row = 82 pt — `TL:89-90`, `TL:179-180`. It draws: a ruler (9-pt labels, ticks ≥ 60 pt apart) — `TL:502-526`;
  a **Cover** tile (44 × 58, photo icon + 9-pt "Cover") left of the first clip and a **+** tile (44 × 58) after the
  last — `TL:100-101`, `TL:181-182`; each clip as a filmstrip with a blue waveform on its lower 30 %, a 10-pt
  duration pill and text badges (speed "2.0x", "↺", "🔇", "❄︎"), and "Missing: name" for a missing file —
  `TL:604-670`; a 14 × 14-pt white square on every cut — `TL:220-235`; a fixed 2-pt white playhead in the middle —
  `TL:158`. A selected clip gets a 2-pt white frame and two 16-pt white trim handles — `TL:672-685`.
- *Overlay strip* (`VZOverlayLane`) — only when there is at least one text or sticker — `ZO:183`. Height
  `min(3, count) × 20 + 6` pt (26 / 46 / 66) — `ZO:213`. Each overlay is a pill 18 pt high, at least 14 pt wide,
  violet for text and pink for stickers (55 % opacity unless selected), with a 9-pt icon and a 10-pt label; rows
  cycle `i % 3` — `ZO:187-208`. It spans **the whole video across the screen's width** with its own 1.5-pt
  playhead line — `ZO:185-190`, `ZO:209-210`.
- *Tool area* (background white 0.08) — `EV:231-247`: a tool panel if one is open; else the overlay bar if a text
  or sticker is selected; else the clip bar if a clip is selected; else the top bar. Each bar is a horizontal
  scroll view **72 pt high with scroll indicators hidden**; buttons are an 18-pt symbol over a caption2 label in a
  **64 × 54-pt** frame, 4 pt apart, 8 pt of padding — `EV:271-296`, `EV:361-371`.
- *Tool panel* (`VEToolSheet`) — a header row with **✕** at the left, the title (subheadline bold) centred, **✓**
  at the right (both bare `.headline` symbols, 16 pt in from the edges), then the tool's content; 10 pt of vertical
  padding, minimum height 72 — `EV:426-439`. It slides up over the bar's place (0.15 s) — `EV:235`, `EV:246`.
- *Other layers*: toasts (footnote text on thin material, 90 pt above the bottom edge, gone after 4 s) —
  `EV:375-386`; an "Importing name…" card 260 pt wide with a progress bar — `EV:388-398`.

**Editor, landscape.** Used only when width > height **and** width > 700 pt: preview + transport take 55 % of the
width, timeline + tool area the rest — `EV:31-39`. The app allows landscape on iPhone and every orientation on iPad
— `Videoza/Videoza.xcodeproj/project.pbxproj:352-353`, `:371`.

**Sheets and covers from the editor.**
- *Add Media* (`VEImportPicker`): a segmented control Drive / Files / Photos; Drive is a folder browser (adaptive
  grid, tiles ≥ 92 pt, numbered 22-pt selection badges in pick order, a video glyph on videos); Files and Photos are
  each a paragraph and one button that opens the system picker; toolbar Cancel / "Add (n)" — `IP:28-69`, `IP:80-100`,
  `IP:194-287`.
- *Sound* (`VZAudioSheet`, Form, medium / large, "Done"): "Mute the videos' own sound" switch; then per music clip a
  row with name, a trash button, sliders Volume (0–300), Starts at, Fade in, Fade out (0–5 s) and a "Muted" switch;
  then "Add Music or a Sound…" — `ZO:256-323`.
- *Sticker pickers* (the photo editor's): tabs Stickers / Sayings / Logos / Mine, a search field, an effects switch;
  a tap adds the sticker and closes the sheet — `ZO:229-251`, `PhotoBrowser/ChristmasArt.swift:596-622`.
- *Cover* (medium / large): the current cover or "No cover yet", a footnote, one prominent button "Use the frame
  at 0:03.2", and "Done" at the leading side — `EV:733-763`.
- *Project Settings* (Form; Cancel / Done): Resolution, Frame rate, Canvas size, Aspect ratio, HDR (3 rows + long
  footer), three default durations (steppers), Proxy playback, Snapping, Haptics, Diagnostics log, "Clear this
  project's caches" — `EV:766-850`.
- *Crop* (full screen; Cancel / Done): the frame with a dimmed surround, rule-of-thirds grid and four 22-pt corner
  circles; a straighten slider (−45°…+45°) with its number and "Reset"; preset chips Free, 9:16, 16:9, 1:1, 4:3,
  3:4 — `CR:19`, `CR:93-141`, `CR:184-206`.
- *Export* (Form; Cancel / Export) — sections Video (Resolution, optional "Sharpen what is enlarged", Frame rate,
  Quality, Bitrate or a custom slider 1–120 Mb/s, Codec, HDR), File (name, "Kept in Videoza/Exports", capture
  date), Tags (removable chips in a sideways scroller + "Add a tag"), a summary (estimated size, free space,
  duration, output, blockers in red, warnings in yellow) — `EX:65-161`.
- *Export progress* (full screen, cannot be swiped away): thumbnail, "Exporting 43%", bar, elapsed / remaining,
  "Keep the app open while exporting", Cancel (asks first once past 10 %) — `EX:279-306`, `EX:174`.
- *Export finish*: thumbnail, file name, a facts line, the tags, then **Save to Photo Browser** (prominent),
  **Save to Photos**, **Save to Files** (bordered, each full width up to 340 pt), a spinner while busy, a footnote
  note, then "Play" and "Done", and "The export is in Videoza/Exports." in tertiary caption2 — `EX:309-351`.
- *Drive disconnected* (medium detent, cannot be dismissed): icon, title, explanation, "Last saved …", a spinner —
  no buttons — `EV:94-97`, `EV:712-730`.

**The two sheets in Photo Browser.**
- *Send to Videoza* (`VideozaCopySheet`, medium / large): a title3 question ("Copy these N videos to Videoza?"), why
  a copy is needed and its size, how to avoid copying next time (footnote), "The originals aren't changed either
  way.", a yellow warning when there isn't room, a "Copying…" bar, an error in red, and a full-width prominent
  "Copy to Videoza"; Cancel in the bar stops the copy — `BR:283-322`.
- *From Videoza* (`VideozaReceiveSheet`, Form): an 84-pt cover with name and "Made in Videoza …"; "Tags it will
  have" (read-only, joined with " · "); "Save into" with the folder and "Choose Another Folder…"; an error in red;
  "Don't Save It Here" (destructive, confirmed); toolbar "Not Now" / "Save Here" (a spinner while saving) —
  `BR:397-471`.

**Tap-target sizes found in the code.**

| Control | Size (pt) | Source |
|---|---|---|
| Tool-bar button | 64 × 54 | `EV:367` |
| Knob chip (Adjust / Face / Body) | 64 wide, 42-pt circle + label | `ZT:72-80` |
| Filter chip | 64 wide, 56 × 56 picture + label | `EV:618-623` |
| Edit-row item (Crop, Rotate…) | 64 × 50 | `EV:565` |
| Text chip (`VZChip`) | text + 12 / 8 padding ≈ 32 high | `ZT:121-123` |
| ✕ / ✓ of a tool panel | a bare `.headline` symbol, ≈ 20 × 20 | `EV:429`, `EV:433` |
| Transport icons | bare body-size symbols, 18 pt apart | `EV:187-203` |
| Resolution capsule | ≈ 40 × 22 | `EV:70-72` |
| Panel-foot text buttons (Enhance / Reset / Apply to all clips) | caption text, no padding ≈ 16 high | `ZT:144-147` |
| Colour swatches | 26 (text), 30 (canvas), 32 (background), 34 (hair) | `ZO:89`, `EV:687`, `ZT:449`, `ZT:298` |
| Trim-handle grab zone | 24 × 58 (handle 16 + 8) | `TL:92`, `TL:598-600` |
| Cut square | 14 × 14 | `TL:230` |
| Overlay-strip pill | ≥ 14 × 18 | `ZO:189`, `ZO:201` |
| Crop corner | 22 × 22 | `CR:130` |
| Tag remove (✕ in a chip) | footnote-size symbol ≈ 15 | `EX:121` |

### Inferences
- A `Button`'s hit area is its label's bounds, so ✕ / ✓, the transport icons, the resolution capsule, the swatches
  and the panel-foot text buttons are all well under 44 pt in at least one dimension. (H7, H5)
- ✕ and ✓ sit 16 pt from the left and right screen edges in the lower third of the screen; Export and Close sit
  in the navigation bar at the very top — the two most-used endings of a session are at opposite extremes of reach.

### Gaps
- Exact rendered heights (transport row, sliders, bordered buttons) are not in the code; the ≈ figures above and
  in §6 are estimates from default control metrics.

---

## 2. Task walkthroughs — taps, and where the person must look

### Takeaway
Core cutting (trim, split, delete, speed) is 2–4 taps and close to CapCut's shape. Everything Videoza added is
further away: reached by scrolling a 20-button bar that restarts at its left end each time, with the clip's tools
for body, skin, lens and colour sitting 87–960 pt off-screen, and with no undo inside a panel.

### Cited Findings
"Slot n" = the nth button of the bar; on a 393-pt-wide iPhone slots 1–5 are fully visible and slot 6 is 70 %
visible (§3). Clip-bar slots below are for a video clip with sound.

1. **Trim a clip.** Tap the clip in the timeline (selects it; light haptic) — `TL:326-329`, `ES:371-375`. White
   handles appear. Drag a handle sideways: the drag only starts on a *selected* clip, within 24 pt of its end, and
   only if the finger moves more sideways than up — `TL:475-483`. A white bubble above the clip shows the new length
   and the change ("3.2s  −0.8s") — `TL:380`, `TL:589-593`. The edge snaps to the playhead, the start and other
   clips' edges within 8 pt, with a selection haptic — `TL:367-375`, `TL:399-410`. One undo step ("Trim") —
   `ES:377-413`. **1 tap + 1 drag.**
2. **Split and delete a part.** Scrub to the first cut; tap the clip; **Split** (slot 1); scrub to the second cut;
   **Split**; tap the middle piece; **Delete** (slot 5) — `EV:308`, `EV:313`, `ES:167-210`. **≈ 5 taps + 2
   scrubs.** Split is disabled within one frame of a clip's ends, with no explanation — `ES:159-164`. Delete is
   immediate, without confirmation or toast — `ES:202-210`.
3. **Slow a clip down.** Tap the clip; **Speed** (slot 2); drag the slider left of "1.00x"; **✓** — `EV:309`,
   `EV:480-491`. **3 taps + 1 drag.** The slider is logarithmic from 0.1x to 100x (`−1…2`), so 1x lies one third of
   the way along and all slow motion lives in the left third; there are no preset speeds and the clip's new length
   is not shown — `EV:452-462`, `EV:485`. Next to it is an unlabelled switch, explained by a caption underneath
   ("Pitch is kept when the switch is on") — `EV:486-489`.
4. **Add text, restyle it, time it.** **Text** (slot 4) adds an overlay reading "Your text" at the playhead for up
   to 3 s and opens the panel on **Words** — `EV:278`, `ZS:105-122`. Tap the text field (it is not focused for you:
   `@FocusState typing` is declared and bound but never set — `ZO:11`, `ZO:48`); delete "Your text"; type. Tap
   **Style**: one sideways row of every font — the bundled festive ones followed by at least 47 system faces
   (`PhotoBrowser/PhotoEditorText.swift:79-86`, `:99`) — each a 58 × 38 tile reading only "Abc", with no name shown
   (about 70 tiles ≈ 4,400 pt, eleven screen-widths); a row of 20 effect chips; a colour well + 7 swatches +
   **B** / **I** — `ZO:59-100`. Tap **Timing**: sliders "Starts" and "Lasts" (seconds, one
   decimal) and three buttons "Start at playhead", "End at playhead", "Whole video" — `ZO:102-124`. **✓**. Place it
   by dragging / pinching / twisting on the video (allowed while this panel is open — `EV:173`). **≈ 8–9 taps +
   typing.** Motion (in / out: None, Fade, Pop, Slide; opacity) and Arrange (Centre, Straighten, Mirror, Size) are
   two more tabs — `ZO:134-170`.
5. **Add a sticker.** **Stickers** (slot 6, partly off-screen) opens a three-item *menu* (Stickers, Sayings and
   Logos · Cheeky Pack · Make a Sticker…) — `EV:280-285`; pick one; tap a sticker in the sheet: it is added at the
   playhead for up to 3 s at 35 % scale with a "pop" entrance, selected, and the sheet closes — `ZS:124-132`,
   `ZO:236-240`. **3 taps.** Its time is then under **Timing** (slot 1 of the overlay bar) — `EV:340`.
6. **Add music and set its volume.** **Sound** (slot 3) → **Add Music or a Sound…** → the Sound sheet closes and,
   0.4 s later, the general *Add Media* picker opens — `ZO:294-297`. Find the file (Drive tab, or Files ▸ "Choose
   from Files…") → **Add (1)**. The editor returns with nothing new on the timeline; open **Sound** again, drag the
   clip's **Volume** slider, **Done** — `ZO:284`. **≥ 6 taps + 1 drag, two visits to the same sheet.**
7. **Apply a filter to all clips.** Scroll the top bar; **Filters** (slot 7) selects the clip under the playhead and
   opens the panel — `EV:286`, `EV:257-267`; tap a look (17 looks + None as 56-pt previews of the clip itself —
   `EV:583-592`, `Videoza/Videoza/Engine/VEFilters.swift:18-51`); **Apply to all** (a caption-size text button right
   of the intensity slider — `EV:602`); **✓**. **1 scroll + 4 taps.** Nothing confirms that the others changed
   (§4).
8. **Brighten one clip.** Either tap the clip and scroll the clip bar to **Adjust** (slot 15 — its left edge is
   960 pt in), or leave nothing selected, park the playhead on the clip and scroll the top bar to **Adjust** (slot
   8) — `EV:287`, `EV:323`. The panel opens on Brightness; drag; **✓** — `ZT:157-163`. **1 scroll + 2 taps + 1
   drag.**
9. **Slim a waist.** Tap the clip; scroll to **Body** (slot 7); tap the **Waist** chip (second); drag; **✓** —
   `EV:315`, `ZM:116-118`. **1 scroll + 4 taps + 1 drag.** The top bar's **Retouch** opens *Face* only; Body has no
   route from the top bar — `EV:288`. The slider runs −100…100 with nothing saying which way is slimmer —
   `ZT:96-112`, `ZM:23`.
10. **Whiten teeth.** Tap the clip; scroll to **Skin & Hair** (slot 9); tap the **Teeth** chip; drag; **✓** —
    `EV:317`, `ZT:278-289`. **1 scroll + 4 taps + 1 drag.** Neither the bar label nor the panel title mentions
    teeth.
11. **Correct a fisheye.** Tap the clip; scroll to **Lens** (slot 11); tap a preset (Off, Phone 0.5×, Action wide,
    Action superview, Fisheye) or drag **Straighten**, then **Zoom**; **✓** — `EV:319`, `ZT:406-426`,
    `ZM:277-279`. **1 scroll + 3–4 taps.** A three-line explanation is in the panel — `ZT:421-422`.
12. **Set a cover.** Scrub to the frame; **Cover** — slot 11 of the top bar (scroll), or the Cover tile at the very
    start of the timeline (on screen only when the playhead is within about half a screen-width of the start —
    `TL:181`); **Use the frame at 0:03.2** (sets it and closes the sheet) — `EV:748-751`. **2 taps (+ a scroll).**
    The sheet shows the *current* cover, not the frame about to be used — `EV:741-745`, `EV:759`.
13. **Export at 4K with tags and save to Photo Browser.** **Export** (top right) → Resolution ▸ "4K (2160p)" (or
    "4K (2160p) · upscales") → scroll to Tags, type, **Add** → **Export** (top right) → wait on the progress screen
    → **Save to Photo Browser** → *Photo Browser comes forward* with **From Videoza** → **Save Here** —
    `EX:69-73`, `EX:130-135`, `EX:159`, `EX:322-325`, `ZV:23-48`, `BR:447-450`. Videoza is left on its finish screen
    showing "Handed to Photo Browser — choose the folder there."; coming back, **Done** — `ZV:43-45`, `EX:343`.
    **≈ 8–9 taps + typing, across two apps.**
14. **Undo a mistake made inside a tool panel.** Undo and Redo are disabled while any panel is open —
    `EV:192-193`; the document refuses undo during a transaction anyway — `DOC:253-254`. What is left: drag the
    slider back by eye; the panel's **Reset** (clears *every* value of that panel — `ZT:164`, `ZT:187-189`,
    `ZT:261`, `ZT:319`, `ZT:423`, `ZT:460`); **✕** (discards everything done since the panel opened, without
    asking — `EV:429`, `ES:321`); or **✓** then **Undo** (also takes back the whole panel as one step —
    `ES:319-320`). There is no single-step undo, no per-slider reset, and no before / after compare.

### Inferences
- Each bar is a new scroll view whenever the tool area switches branch (`EV:233-242`), so after ✓ or ✕ the clip bar
  is very likely back at its left end: doing Body, then Skin & Hair, then Lens means three separate scrolls of
  87, 223 and 359 pt or more. (H7)
- Walkthrough 4: with the keyboard up the text field itself is probably pushed under the keyboard (§6); the words
  would still be seen changing on the video.
- Walkthrough 6: music cannot be seen, moved or trimmed anywhere but the Sound sheet (§4), so "where does it
  start?" is answered only by a "Starts at" number.

### Gaps
- Whether iOS shows an "Open in Photo Browser?" prompt at the hand-over, and how long the switch takes, is device
  behaviour the code can't show (`DV:249-250` lists it as untried).

---

## 3. The three tool bars — how many tools, what shows, grouping, names, icons

### Takeaway
The top bar has 12 tools, the overlay bar 6, and the clip bar 17–20 in one ungrouped row of which five and a
fraction show at once; there is no grouping, search, back level or scroll indicator. Several names mean two or three
things ("Edit", "Fade", "Background" / "Canvas", "Settings", "Done" / ✓).

### Cited Findings

**Counts and order.**
- **Top bar (nothing selected) — 12:** Add, Edit, Sound, Text, Caption, Stickers, Filters, Adjust, Retouch, Ratio,
  Cover, Settings — `EV:273-291`.
- **Clip bar — 20 for a video with sound:** Split, Speed, Volume, Fade, Delete, Face, Body, Makeup, Skin & Hair,
  Contort, Lens, Background, Edit, Filters, Adjust, Opacity, Freeze, Copy, Canvas, Done. **18** for a video without
  sound (no Volume, Fade). **17** for a photo (Duration instead of Speed; no Volume, Fade, Freeze) — `EV:308-328`.
- **Overlay bar — 6:** Edit (text) or Timing (sticker), Copy, To Front, To Back, Delete, Done — `EV:340-345`.
- For comparison, Photo Browser's built-in editor — the engine Videoza forked — has a 10-button clip bar (Split,
  Speed, Volume, Delete, Edit, Filters, Opacity, Copy, Canvas, Done) — `PhotoBrowser/VideoEditor/VEEditorView.swift:255-265`.
  Videoza's ten additions (Fade, Face, Body, Makeup, Skin & Hair, Contort, Lens, Background, Adjust, Freeze) were
  inserted into the same single row, doubling it.

**What shows on a 393-pt-wide iPhone.** A button occupies 64 pt + 4 pt gap after 8 pt of leading padding
(`EV:272-273`, `EV:293`, `EV:367`), so button *k* spans `8 + 68(k−1)` to `+64`: buttons 1–5 end at 344 pt and button
6 spans 348–412, i.e. **5 whole buttons and 45 of 64 pt of the sixth**. (375 pt wide: 5 and 27 pt of the sixth;
440 pt: 6 and 24 pt of the seventh.)

| Bar | Content width | Screens' worth at 393 pt |
|---|---|---|
| Top (12) | 828 pt | 2.1 |
| Clip, video with sound (20) | 1372 pt | 3.5 |
| Clip, photo (17) | 1168 pt | 3.0 |
| Overlay (6) | 420 pt | 1.07 — "Done" is cut at the edge |

**Scroll affordance.** `showsIndicators: false` on every bar; no fade, arrow, page dots, group headings, search or
"«" back level — `EV:271`, `EV:306`, `EV:338`. The only cue that a bar scrolls is the cut-off sixth button.

**No grouping.** The clip bar interleaves cutting (Split, Delete, Copy, Freeze), sound (Volume, Fade), retouch
(Face, Body, Makeup, Skin & Hair), distortion (Contort, Lens), picture (Background, Edit, Filters, Adjust, Opacity,
Canvas) and a dismiss button (Done) in one row — `EV:308-328`. CapCut, per the project's own research, puts Face
and Body under one **Retouch** entry — `docs/videoza-capcut-research.md:64`.

**Naming.**
- **"Edit" = three things.** Top bar "Edit" (scissors) only selects the clip under the playhead — `EV:274-276`;
  clip bar "Edit" (crop.rotate) opens Crop / Rotate / Mirror / Fit / Fill / Reset — `EV:321`, `EV:547-552`; overlay
  bar "Edit" (text cursor) opens the text panel, whose title is "Text & Sticker" — `EV:340`, `ZT:20`. (H4)
- **"Fade" = five things.** Clip tool Fade = the clip's sound — `EV:311`, `ZT:478`; Adjust ▸ Fade = a washed-out
  picture — `ZM:78`; a filter named "Fade" — `Videoza/Videoza/Engine/VEFilters.swift:35`; overlay Motion ▸ Fade = an
  entrance / exit — `ZO:135`; Sound ▸ Fade in / out = music — `ZO:288-289`. (H4)
- **"Background" vs "Canvas".** Background = blur or replace what is behind the *people* — `EV:320`, `ZT:458`;
  Canvas = what fills the frame *round the clip* (Blur 1–4 or 20 colours) — `EV:327`, `EV:677-691`. Both offer
  "Blur" and colours, and the difference is explained only inside Background's panel. Top-bar **Ratio**, clip-bar
  **Canvas**, and Project Settings rows "Canvas" (a pixel size) and "Aspect ratio" overlap as words —
  `EV:289`, `EV:786-787`. (H4, H2)
- **"Retouch"** (top) opens a panel titled **"Face"**; the other retouch tools are only in the clip bar —
  `EV:288`, `ZT:12`. (H4, H6)
- **"Lens"** (bar) → **"Lens Correction"** (panel title) — `EV:319`, `ZT:17`. **"Skin & Hair"** also holds
  Teeth — `ZT:279-282`.
- **"Settings"** in the editor = *project* settings, also opened by the resolution capsule — `EV:291`, `EV:69`;
  Home's gear = *app* settings — `HM:44`. (H4)
- **"Copy"** duplicates in place (clip or overlay); there is no clipboard — `EV:326`, `EV:341`, `ES:213-219`. (H2)
- **"Caption"** (icon `captions.bubble`) adds a Snapchat-style bar of typed text — `EV:279`, `ZS:114-122`; in
  CapCut "Captions" means automatic subtitles — `docs/videoza-capcut-research.md:81-84`. (H2)
- **"Done" / ✓.** The clip and overlay bars end in a button "Done" drawn with `checkmark`, which *deselects* —
  `EV:328`, `EV:345`; the same glyph in a panel header *confirms changes* — `EV:433`. (H4)
- **"Apply to all"** (Filters) vs **"Apply to all clips"** (Canvas, Videoza's panels) — `EV:602`, `EV:694`,
  `ZT:147`.
- **Duplicated entries.** Add: top-bar button and the + tile — `EV:273`, `TL:332`. Cover: top-bar button and the
  Cover tile — `EV:290`, `TL:331`. Filters and Adjust: in both the top and clip bars. Project settings: bar button
  and resolution capsule.

**Icons** (SF Symbol names as written in the code).
- Same glyph, two tools: `scissors` = top "Edit" and clip "Split" — `EV:274`, `EV:308`; `face.smiling` = Stickers,
  Face, the Head knob, the Smile knob and sticker pills — `EV:285`, `EV:314`, `ZM:127`, `ZM:134`, `ZO:196`;
  `timer` = Duration and Timing — `EV:312`, `EV:340`; `checkmark` = Done and ✓; `circle.lefthalf.filled` = Opacity
  and the Contrast knob — `EV:324`, `ZM:68`; `figure.stand` = Body and its Slim knob — `EV:315`, `ZM:117`;
  `arrow.up.to.line` = Neck and Forehead — `ZM:125`, `ZM:136`; `sparkles` = Retouch and Vibrance — `EV:288`,
  `ZM:76`.
- Glyphs that suggest something else: Fade (sound) = `waveform.path.ecg`, a heartbeat trace — `EV:311`; Makeup =
  `paintbrush.pointed` — `EV:316`; Contort = `tornado` — `EV:318`; Sharpen = `triangle`, Tint = `eyedropper`,
  Exposure = `plusminus.circle`, Denoise = `waveform.path` — `ZM:70-80`; Hips = `oval`, Butt =
  `circle.bottomhalf.filled`, Chest = `circle.grid.2x1`, Torso = `rectangle.portrait` — `ZM:121-126`; Lashes =
  `eyebrow` while Brows = `line.diagonal` — `ZT:210`.
- Existence: an unknown symbol name draws nothing and raises no error. Names that appear **only** in Videoza's own
  files (not in Photo Browser's device-tried sources) and so have never been seen to render: `tornado`,
  `plusminus.circle`, `circle.bottomhalf.filled`, `circle.grid.2x1`, `oval`, `line.diagonal`, `dial.medium`,
  `scope`, `level`, `tray.and.arrow.down.fill`, `xmark.bin`, `square.and.arrow.up.on.square` — checked by searching
  `PhotoBrowser/*.swift` for each.

**Model fields with no control.** `VZShape` stores `ankles` and `feet` (`ZM:92`, `ZM:105-110`) but the Body knob
list has no entry for either — `ZM:116-128`; the Face list has Eyes, Nose, Lips, Smile, Chin, Forehead, Ears —
`ZM:130-138`.

### Inferences
- With "Done" at slot 20 the labelled way out of a clip's tools is 979 pt of scrolling away; the nearer ways
  (tap the clip again, tap empty timeline, tap the video) are unlabelled gestures (§8).
- To the best of my knowledge every symbol in the "only in Videoza" list exists in SF Symbols 4–5 (iOS 16–17),
  but that is memory, not a check against the SF Symbols catalogue.

### Gaps
- Whether caption2 labels such as "Skin & Hair" and "Background" fit 64 pt without shrinking (`minimumScaleFactor
  0.8`, `EV:365`) needs a device.

---

## 4. Feedback and state

### Takeaway
State is shown well *inside* a slider panel (a pink dot on changed knobs) and for trimming (a live bubble, snaps,
haptics), but hardly anywhere else: nothing on a clip or its tool buttons says which effects it carries, music is
invisible on the timeline, a retouch that finds no face or body says nothing, and long waits (closing, opening)
have no way out.

### Cited Findings

**What says a tool is active on a clip.**
- In Adjust / Face / Body, a chip whose value isn't 0 carries an 8-pt pink dot at its top right — `ZT:69-77`.
- Nowhere else: Makeup's part chips and Skin & Hair's chips have no dot — `ZT:226-236`, `ZT:278-283`; a makeup
  look chip lights only when the makeup *exactly equals* that look — `ZT:219`; the tool-bar buttons never change
  with the clip's state — `EV:361-371`. (H1, H6)
- On the timeline a clip can show only speed, reversed, muted and freeze badges — `TL:656-660`. Filter, Adjust,
  retouch, lens, background, opacity and volume changes leave no mark. (H1)
- **Music is not drawn on the timeline at all**: the timeline's model has main-track clips only — `TL:23-30`,
  `ES:133-149`. A music clip exists only as a row in the Sound sheet — `ZO:275-293`. (H1)
- Text and stickers get the strip of pills, but on a different time scale from the timeline above it (whole video
  = screen width, while the timeline zooms and scrolls under a fixed playhead) — `ZO:185-190`, `TL:148-153`. (H4)

**While something is being computed.**
- A small spinner at the preview's top left while the composition is rebuilt — `EV:134`, `PB:62-66`. Nothing is
  shown for the per-frame retouch itself, nor that the preview works on a reduced copy (≤ 960 px) and plays
  below full speed with a retouch on — stated only in `DV:177-179`. (H1)
- Face / Body carry a caption: "Follows the face found in each frame. Play the clip to check it holds." —
  `ZT:33-36`. If no face or body is found, nothing says so: `VZRender.swift` and `VZTools.swift` contain no such
  message (searched), so the slider simply has no effect. (H1, H9)
- Filter previews are rendered off the main thread and appear when ready; grey squares until then —
  `EV:615-616`, `EV:629-657`.
- **Closing:** Close awaits `session.close()`, which may re-render the cover through the whole composition and
  save; the only sign is that the Close button is disabled — `EV:400-408`, `ES:98-108`. (H1)
- **Opening / hand-over:** a labelled progress bar with percentage, but no Cancel — `HO:230-249`. (H3)
- **Importing in the editor:** a progress card with the file's name; no Cancel; the editor stays usable around it
  — `EV:388-398`.
- **Export:** percentage, bar, elapsed, "About m:ss left", a thumbnail; the screen stays awake —
  `EX:279-306`, `Videoza/Videoza/Engine/VEExportService.swift:163`.

**Errors, toasts, alerts.**
- Toasts (4 s, bottom, cannot be tapped away or re-read): "Add a video first.", "Applied to every clip", "Put the
  playhead on a video clip to freeze its frame.", "That frame couldn't be read.", "The still couldn't be saved /
  added.", "Transitions aren't in Videoza yet.", "Relinked N moved files.", "That file isn't the same kind of
  media.", the proxy switch notice, the restored-backup notice, and the read-only reason — `EV:260`, `ZS:38`,
  `ZS:53-79`, `ES:72`, `ES:87-88`, `ES:442`, `ES:664`, `ES:678`. Errors and confirmations share the one style.
  (H9)
- Alerts: Rename, "Some files were skipped" (first five, name: reason) — `EV:98-107`; Home's generic "Videoza"
  alert — `HM:74-76`.
- Persistent: the red save-error box in the preview — `EV:152-154`; the yellow Missing media capsule —
  `EV:136-148`.
- A read-only project announces why in a 4-second toast, after which every tool is simply greyed —
  `ES:88`, `EV:370`, `EV:76`. (H1, H9)
- `session.error` is declared but nothing sets or shows it — `ES:22` (searched `EV`, `ES`, `ZS`).
- Export's blockers are listed in the **last** section of a long form while the disabled Export button is in the
  navigation bar — `EX:144-146`, `EX:159`. (H9)
- On the finish screen a failure ("Photo Browser didn't open…", "Videoza isn't allowed to add to Photos…") is
  the same grey footnote as a success ("Saved to Photos…") — `EX:338-340`, `ZV:43-45`, `ZV:94`, `ZV:103-105`. (H9)
- Things that fail silently: top-bar "Edit" with no clip under the playhead — `EV:274-276`; "End at playhead" when
  the playhead is before the overlay's start — `ZO:115-118`; Split when disabled — `EV:308`.

**Haptics** (all behind Project Settings ▸ Haptics — `EV:808`): selecting *or deselecting* a clip in the timeline
(light) — `ES:374`; a trim edge snapping — `TL:372`; lifting a clip to reorder (medium) and each change of drop
slot — `TL:420`, `TL:439`; a canvas move snapping to centre or a right angle — `PB:352`. None on Split, Delete,
✓ / ✕, a two-way slider settling on 0, switches, an export finishing, or an error.

**Empty states.** Home — yes (`HM:144-152`). Sound — "No music or sounds yet." (`ZO:272-274`). Drive browser —
"Nothing here" (`IP:199`). Contort — an instruction (`ZT:392-393`). Cover — "No cover yet" (`EV:744`). Export tags
— "No tags" (`EX:113-114`). **The editor with no clips has none**: a black preview, the Cover and + tiles and the
tool bar — `EV:114-158`, `TL:181-182`.

**Undo labels.** Every edit is stored with a label ("Split", "Trim", "Reshape", "Makeup"…) — `DOC:211`, `DOC:240` —
but no view displays it: Undo and Redo are two arrows with no "Undo Split" text or toast — `EV:192-193`. (H1)

### Inferences
- "Applied to every clip" appears the moment the button is tapped, but the change is still inside the panel's
  step: ✕ afterwards takes it back from every clip (`ZS:32-38`, `ES:321`) — the toast overstates what is final.
- The toast sits 90 pt above the screen's bottom (`EV:380`), so while a panel is open it probably covers part of
  the panel for 4 s.

### Gaps
- How slow the preview is with a retouch on, and whether the missing feedback matters in practice, needs a device
  (`DV:251-254`).

---

## 5. Consistency — confirm / cancel, sliders, reset, "apply to all"

### Takeaway
There are at least six different ending conventions across the panels and sheets, and the ✕ / ✓ promise ("✕ takes
all of it back") is not kept by every panel. Sliders show bare numbers on five different scales; reset and
apply-to-all exist in some panels only and sit in different places.

### Cited Findings

**Ending conventions.**

| Surface | How it ends | When changes apply | Source |
|---|---|---|---|
| Tool panels | ✕ / ✓ icons, in the panel | live; ✓ = one undo step, ✕ reverts | `EV:428-434` |
| Sound sheet | "Done" (trailing) | at once; each slider drag = one undo step | `ZO:304`, `ZO:317-320` |
| Project Settings | Cancel / Done | on Done | `EV:826-838` |
| Cover sheet | "Done" in the *leading* (cancel) place; the main button applies and closes | on the button | `EV:748-758` |
| Crop | Cancel / Done, full screen | on Done | `CR:48-59` |
| Export | Cancel / Export | — | `EX:157-160` |
| App Settings | Done | at once | `HM:299` |
| Sticker picker | picking one applies and closes | at once | `PhotoBrowser/ChristmasArt.swift:619-622` |
| Add Media | Cancel / "Add (n)" on the Drive tab; Files and Photos add as soon as the system picker returns | — | `IP:44-57` |
| From Videoza (Photo Browser) | "Not Now" / "Save Here" | on Save Here | `BR:444-450` |
| Clip-bar actions Split, Delete, Copy, Freeze | no panel, no confirmation | at once | `EV:308-326` |

**Where ✕ does not take everything back** (the rule is stated at `ZT:3-5` and `DV:199-200`).
- **Edit panel.** Rotate, Mirror, Fit, Fill, Reset and Crop each run with `commit: true` — `ES:249-276`; with a
  panel's step open that *commits the step* — `ES:302-307`. After the first one, ✕ has nothing to cancel
  (`DOC:244-245`) and ✓ / ✕ do the same thing; later presses are separate undo steps — `ES:308-310`.
- **Moving the picture while the Edit panel is open.** The frame and gestures are live for a clip only with no
  panel or the Edit panel — `EV:178`; the gesture's end commits unconditionally — `ES:289-295`. (The overlay
  version guards against exactly this with `vzGestureOwnsStep` — `ZS:210-221`; the clip version does not.)
- **Volume panel's mute button** commits the same way — `EV:496`, `ES:231-235`.
- **Text / Caption from the top bar.** The overlay is added as its own committed step *before* the panel opens —
  `EV:278-279`, `ZS:144-150`; ✕ reverts what was typed but leaves a "Your text" / "Caption" overlay on the video.
  (H3, H4)

**Sliders — what the number means.**

| Control | Range shown | Unit shown | Source |
|---|---|---|---|
| Adjust, Face, Body (`VZSlider`) | −100…100 (0…100 for Sharpen, Fade, Vignette, Denoise, Torso) | none | `ZT:105`, `ZM:66-80`, `ZM:126` |
| Lens Zoom | −50…100 | none | `ZT:418` |
| Contort Across / Down / Size / Strength | 0…100, 3…80 | none | `ZT:375-378` |
| Speed | 0.10x…100.00x, logarithmic | "x" | `EV:483-485` |
| Clip Volume | 0…1000 (100 = as recorded) | none | `EV:494-495` |
| Music Volume | 0…300 | none | `ZO:284` |
| Opacity (clip) | 0…100 | none | `EV:503-504` |
| Opacity (overlay) | 5…100 (floor 0.05) | none | `ZO:147` |
| Fades, Duration, Starts, Lasts | seconds, one decimal | "s" | `ZT:487-488`, `EV:509`, `ZO:129` |
| Filter intensity | 0…100 | none | `EV:595-596` |
| Straighten (crop) | −45.0°…+45.0° | "°" | `CR:187-188` |

- A two-way slider settles on 0 within ±2 — `ZT:108-109`; it is a plain `Slider` with no centre mark. No slider
  can be reset by a tap or double tap, and none has its value typed in.
- Number placement differs: left of the slider at widths 36, 38, 44, 48, 52 or 56 pt depending on the panel —
  `EV:595`, `ZT:105`, `EV:494`, `ZO:316`, `ZO:129`, `EV:483`.
- The clip Volume slider gives the normal range 0–100 a tenth of its length and has no mark at 100 — `EV:495`.
- Overlay "Size" stops at 300 while a pinch allows 1000 — `ZO:161`, `PB:383`.

**Reset.**
- A "Reset" text button in a panel foot: Adjust, Face, Body, Makeup, Skin & Hair, Lens, Background —
  `ZT:164`, `ZT:187`, `ZT:261`, `ZT:319`, `ZT:423`, `ZT:460`. It clears the whole panel, immediately, with no
  confirmation; in Adjust it sits 14 pt from "Enhance" — `ZT:143-145`.
- Different or absent elsewhere: Contort has "Remove this point" and "Remove all" instead — `ZT:381-389`; Filters
  has a "None" chip — `EV:585`; Edit has a "Reset" *tool button* (transform only) — `EV:552`; Crop has "Reset"
  beside its slider — `CR:189`; Speed, Volume, Opacity, Duration, Fade, Canvas, Ratio and the overlay panel have
  none. Canvas has no "none" choice at all — `EV:677-691`.

**"Apply to all".**
- Right end of the foot, with a toast: Adjust, Face, Body, Makeup, Skin & Hair, Lens, Background — `ZT:147`,
  `ZS:38`.
- Right of the intensity slider, labelled "Apply to all", **no toast**: Filters — `EV:602`, `ES:538-546`.
- Centred under the swatches, **no toast**: Canvas — `EV:694-699`.
- Absent: Contort, Fade, Speed, Volume, Opacity, Edit / Crop.
- "Enhance" replaces every Adjust value with a fixed preset in one tap, without asking — `ZT:166`.

**Selection highlight.** Chips use the violet accent — `ZT:123`; Ratio, Crop and Canvas's blur chips use the
system accent colour name `Color.accentColor` — `EV:525`, `EV:681`, `CR:199` (the same violet only because the app
root sets the tint, `APP:21`); swatches use a white ring — `EV:688`, `ZT:299`, `ZT:450`; text-colour swatches show
**no** selected state — `ZO:88-91`; font tiles use a violet fill — `ZO:67`.

**Two "resolutions".** The capsule beside Export shows the *project's* resolution — `EV:70`; the export sheet
starts from the *last export's* resolution in the editor's saved settings, not the project's — `EX:180-182`. (H4,
H1)

**Split and Freeze act on the clip under the playhead, Delete and every panel on the selected clip.** `split()`
and `freezeFrame()` look up `mainClip(at: playback.currentTime)` — `ES:167-169`, `ZS:50-52`; `deleteSelected()`
and `applyToSelected` use `selectedClipID` — `ES:202-203`, `ES:300-301`. With clip A selected and the playhead over
clip B, Split cuts B. (H4, H5)

**The cover's explanation is out of date.** The sheet says "The cover is the thumbnail on the Projects screen. It
doesn't add a frame to the exported video." — `EV:746`; the cover is also embedded in the exported file and
becomes the video's thumbnail in Photo Browser — `EX:229`, `DV:90-91`. (H2, H10)

### Inferences
- After a Rotate or a mute inside a panel the transport's Undo / Redo stay disabled (`tool != nil`, `EV:192-193`)
  although nothing is open to cancel, so that change can't be taken back until the panel is closed.

### Gaps
- None beyond device confirmation of the above.

---

## 6. Layout risks

### Takeaway
By the code's own numbers the portrait editor does not fill its height — roughly 90–220 pt would be left empty
below the tool bar — while the tallest panels do not fit an iPhone SE, the keyboard very probably covers the text
field, and iPhone SE landscape and the full-screen toggle in landscape are unhandled.

### Cited Findings (the numbers the arithmetic rests on)
- Portrait stack, no spacing: preview `max(200, 0.38 H)`; transport; timeline `120…170`; overlay strip `0 / 26 / 46
  / 66`; tool bar `72` or a panel of its own height — `EV:41-48`, `EV:224-225`, `EV:295`, `EV:439`, `ZO:213`.
- The stack sits in a `GeometryReader` and none of its parts is told to fill the remaining height — `EV:30-51`.
- The same proportions (0.38, 120–170, 72) are in Photo Browser's built-in editor —
  `PhotoBrowser/VideoEditor/VEEditorView.swift:41`, `:206`, `:247`.
- Panel contents, from the code: header ≈ 22 + 8 spacing + 20 padding (`EV:427-438`); knob row = 42 + 4 + label
  (`ZT:72-78`); each slider one row; captions of one to three lines (`ZT:186`, `ZT:314-315`, `ZT:421-422`).
- Landscape layout only above 700 pt of width — `EV:31`; its branch never reads `fullScreen` — `EV:33-39`, though
  the toggle is always in the transport row — `EV:199-201`.
- No vertical scroll view anywhere in the tool area — `EV:231-247`, `EV:426-438`.
- Fixed frames with one-line text: tool button 64 pt with `minimumScaleFactor(0.8)` — `EV:365-367`; knob chip
  64 pt, no scale factor — `ZT:78-80`; makeup part 62 pt — `ZT:231-233`; hair colour 60 pt — `ZT:301-303`; the
  overlay panel's five tabs and Skin & Hair's four chips are plain rows that cannot scroll — `ZO:22-30`,
  `ZT:278-283`.

### Inferences (arithmetic; H = screen height − top inset − 44-pt navigation bar − bottom inset)

**Empty space under the tool bar** (preview + 44 transport + 170 timeline + 72 bar, no overlay strip):

| iPhone (approx.) | H | Used | Left empty at the bottom |
|---|---|---|---|
| SE, 375 × 667 | ≈ 603 | 229 + 44 + 170 + 72 = 515 | ≈ 88 |
| mini, 375 × 812 | ≈ 684 | 260 + 286 = 546 | ≈ 138 |
| 393 × 852 | ≈ 715 | 272 + 286 = 558 | ≈ 157 |
| 440 × 956 | ≈ 816 | 310 + 286 = 596 | ≈ 220 |

A `GeometryReader` places its content at the top; the stack is only as tall as its parts. So the tool bar would
float above a black band rather than sit at the bottom edge, and a panel would grow downward into that band. The
built-in editor shares the numbers, so if this is wrong it is wrong there too. (H8)

**Panel heights** (my estimates at the standard text size; header and padding included):

| Panel | ≈ Height |
|---|---|
| Ratio 82 · Speed 98 · Edit 100 · Canvas 104 · Fade 137 · Filters 159 · Background 167 · Adjust 172 | |
| Words 132–176 · Timing 188 · Face / Body 193–206 · Motion 201 · Makeup 205 · Style 210 · Arrange 219 | |
| Lens 225 · Skin & Hair (Hair colour) 237 · Contort (a point chosen) 244 | |

**Space for a panel** = H − preview − 44 − 120 (timeline at its minimum) − strip:

| iPhone | No strip | One-row strip (any text / sticker) | Three-row strip |
|---|---|---|---|
| SE (H ≈ 603) | ≈ 210 | ≈ 184 | ≈ 144 |
| mini (H ≈ 684) | ≈ 260 | ≈ 234 | ≈ 194 |
| 393 × 852 | ≈ 279 | ≈ 253 | ≈ 213 |

- **On an SE**: Contort, Skin & Hair's hair tab, Lens and Arrange exceed 210; and since the overlay panel always
  has at least one strip row, its Style, Motion, Timing and Arrange tabs all exceed 184. The overflow runs off the
  bottom of the screen — the foot row (Reset / Apply to all clips) or the last slider goes first. (H8, H5)
- **On a mini with three strip rows**: Style, Motion, Arrange, Makeup and the taller retouch panels exceed 194.
- **Keyboard.** With the keyboard up the available height falls to roughly 410 pt on a 393 × 852 iPhone; the
  parts' minimums are 200 (preview floor) + 44 + 120 + 26 + ≥ 132 (Words) = 522. The text field is the last thing
  in the stack, so it is the part pushed under the keyboard. The same sum exceeds the space on a 440 × 956 iPhone
  too. There is also no keyboard "Done": Return adds a line (`ZO:46-47`), so the keyboard goes away only by
  switching tab or ending the panel.
- **iPhone SE in landscape** (667 pt wide, under the 700 threshold) gets the *portrait* stack in ≈ 340 pt of
  height: 200 + 44 + 120 + 72 = 436 — the tool bar is off-screen.
- **Other iPhones in landscape** get the two-column layout with ≈ 340 pt of height: 120 timeline + a 205–244-pt
  panel does not fit. The full-screen toggle changes nothing there.
- **iPad** portrait uses the phone stack (preview 38 %, timeline capped at 170, bar 72): by the same arithmetic
  several hundred points stay empty; nothing is adapted to the width beyond the grid on Home.
- **Dynamic Type.** Text styles scale but the frames above do not: at larger sizes one-line labels in 60–64-pt
  frames truncate and panels grow taller into the limits above. The tab rows that cannot scroll (≈ 332 pt wide at
  the standard size) would not fit 375–393 pt at larger sizes.
- **Truncation at the standard size.** Overlay pills as narrow as 14 pt show a 10-pt label cut to nothing
  (`ZO:189`, `ZO:197`); a sticker's pill shows its internal key (`ZM:393`). The clip's duration pill is dropped
  under 20 pt of width (`TL:663-664`). Project names are one line in a ≈ 173-pt card (`HM:177`).
- **Horizontal scrollers stacked in the bottom area.** Makeup has two (looks, parts); the text Style tab has two
  (fonts, effects); Filters, Lens, Contort, Canvas, Ratio, Adjust, Face, Body one each — directly under the
  timeline, itself a horizontal scroller, with the 18–66-pt strip between — `ZT:216-239`, `ZO:61-82`. A sideways
  drag a few points too high scrubs the video instead of the chips. (H5)
- **Reach.** Close (top left) and Export (top right) are the furthest controls from a thumb; undo / redo / play
  are mid-screen (just under the 38 % preview); ✕ / ✓ are at the panel's top corners.

### Gaps
- All heights are estimates; the first device run should measure the empty band, the SE overflow and the keyboard
  case before anything is concluded from them.

---

## 7. Accessibility

### Takeaway
The app has one accessibility label in all its own files. The timeline — the centre of the editor — is custom
drawing with no accessibility elements, selection is shown by colour alone, several fonts are fixed at 9–11 pt, and
neither Reduce Motion nor Dynamic Type is considered anywhere.

### Cited Findings
- **Labels.** The only `accessibilityLabel` in `Videoza/Videoza` is on the font tiles (which all read "Abc") —
  `ZO:70` (searched the folder). The shared sticker picker labels its tiles — `PhotoBrowser/ChristmasArt.swift:631`.
- **Icon-only buttons with no label**: Undo, Redo, frame back / forward, Play, full screen — `EV:192-201`; ✕ / ✓ —
  `EV:429`, `EV:433`; Home's drive menu and gear — `HM:44`, `HM:205`; the Volume panel's mute — `EV:496-498`; the
  Sound sheet's trash — `ZO:281`; tag remove — `EX:121`.
- **Controls with no accessible name at all**: every colour swatch (canvas ×20, text ×7, background ×5) —
  `EV:684-689`, `ZO:87-92`, `ZT:447-452`; the colour wells (`ColorPicker("")` with the label hidden) — `ZT:244`,
  `ZT:307`, `ZT:454`, `ZO:84-86`; every `VZSlider`, whose `Slider` has no label and whose name is on a chip
  elsewhere — `ZT:106-110`; the speed, volume, opacity, duration and filter sliders — `EV:485`, `EV:495`, `EV:504`,
  `EV:510`, `EV:596`.
- **The timeline** is `UIView` drawing: clips (`VEClipView.draw`), trim handles, badges and the ruler are pixels,
  with no `isAccessibilityElement`, labels, traits or custom actions — `TL:561-686`; the + tile has no label and
  the cut squares none — `TL:101`, `TL:224-231`. Selecting, trimming and reordering are gesture-only —
  `TL:194-202`.
- **The canvas**: moving, scaling and turning a clip are gestures only — `PB:260-266`; for an overlay the Arrange
  tab offers Centre, Straighten, Mirror and a Size slider — `ZO:155-162`; a clip has Fit / Fill / Rotate / Reset —
  `EV:548-552`. Nothing else positions a clip.
- **Selected state by colour only**: chips, knob circles, font tiles, pills, swatch rings — no selected trait is
  added — `ZT:74`, `ZT:123`, `ZO:67`, `ZO:202-204`. The "changed" mark is an 8-pt pink dot — `ZT:76`.
- **Fixed font sizes**: tool icons 18 pt — `EV:354`, `EV:364`; knob icons 17 pt, makeup 15 pt — `ZT:72`, `ZT:229`;
  strip pill text 10 pt and icon 9 pt — `ZO:196-197`; ruler 9 pt, clip pill 10 pt, trim bubble 11 pt, Cover tile
  9 pt — `TL:508`, `TL:653`, `TL:578`, `TL:546`; font tiles 17 pt — `ZO:65`. Everything else uses text styles
  (which scale) inside fixed frames (§6).
- **Contrast.** Secondary grey on the near-black surfaces is used for every explanation and the time read-out —
  e.g. `EV:189`, `ZT:186`. "The export is in Videoza/Exports." is tertiary at caption2 — `EX:345`. Unselected
  pills are at 55 % opacity — `ZO:202`.
- **Reduce Motion / Dynamic Type / Differentiate Without Colour**: no reference to any of them in
  `Videoza/Videoza` (searched for `reduceMotion`, `dynamicTypeSize`, `sizeCategory`, `UIFontMetrics`). Animations
  present: the panel sliding up, the toast fading, the full-screen toggle, clip lift / drop — `EV:235`, `EV:246`,
  `EV:385`, `EV:199`, `TL:421-424`.
- **Toasts** are plain views with no announcement — `EV:375-386`.

### Inferences
- SwiftUI gives an image-only button a spoken name from its symbol, so these are not silent, but the names are the
  symbol's ("arrow.uturn.backward" → probably "Undo"; "backward.frame", "tornado", "comb" less usefully).
- Rough contrast by calculation: secondary label on white-0.08 ≈ 6:1 (passes for small text); tertiary on black
  ≈ 2:1 (does not); white on the violet accent ≈ 4.6:1; violet accent text on white-0.08 ≈ 4:1 at 12–17 pt.
  Computed from the colour values in `APP:38-42` and iOS's standard label alphas — not measured.
- With VoiceOver the editor's central tasks (select a clip, trim, reorder, place a picture) appear to be
  unreachable.

### Gaps
- No device audit (VoiceOver rotor order, Dynamic Type at the accessibility sizes, Increase Contrast) is possible
  from the code.

---

## 8. Discoverability — gestures and features nothing explains

### Takeaway
There is no onboarding, tip or help screen anywhere in the app, and at least a dozen behaviours exist only as
gestures: the only two written hints are inside the fifth tab of the text panel and in the caption panel.

### Cited Findings
- **No help.** No first-run screen, tips, coach marks or help entry in `HM`, `HO`, `EV` or Settings — `HM:28-77`,
  `HM:276-296`. The written hints that exist are captions inside panels (`ZT:33-36`, `ZT:287`, `ZT:314`,
  `ZT:392`, `ZT:421`, `ZT:458`, `ZT:478`, `ZO:53`, `ZO:168`). (H10)
- **Gestures with no visible cue.**
  - Pinch the timeline to zoom (from one minute per screen to 20 pt per frame); there are no zoom buttons —
    `TL:152-153`, `TL:286-309`.
  - Long-press (0.35 s) a clip to lift and reorder it — `TL:199-202`, `TL:414-451`.
  - Long-press the + tile to insert at the playhead instead of at the end — `TL:130`, `TL:333-335`.
  - Tap a selected clip again, or empty timeline, to deselect; tap empty timeline with nothing selected to move
    the playhead — `TL:315-329`.
  - Tap the video: first tap lets go of whatever is selected; with nothing selected it takes the top text /
    sticker on screen at the playhead, else the clip — `EV:162-168`.
  - With a clip selected and no panel open, a **one-finger drag anywhere on the video** moves the clip, a pinch
    scales it (0.05–10×), a twist turns it; snaps at centre and right angles — `PB:260-266`, `PB:358-403`,
    `EV:178`. The same on a selected text or sticker — `EV:120-122`. The corner dots of the frame are decoration:
    nothing hit-tests them — `PB:309-311`.
  - A sideways drag of 60 pt on the transport row = undo (leftward) / redo (rightward) — `EV:206`, `EV:212-216`.
  - The project's name in the navigation bar is a Rename button — `EV:61-65`.
  - The resolution capsule opens Project Settings — `EV:69-73`.
  - Long-press a project card, or a "From Photo Browser" row, for its menu — `HM:130-132`, `HM:157-162`.
  - Pull down on Home to reload — `HM:48`.
- **No double-tap anywhere** (no `numberOfTapsRequired` or `onTapGesture(count:)` in `Videoza/Videoza`, searched):
  none to edit a text, reset a slider, or zoom.
- **Fonts are chosen without their names**: each tile shows "Abc" in the face; the name is given only to
  VoiceOver — `ZO:63-71`. (H6)
- **The hint for placing text** — "Drag, pinch and twist it on the video to place it." — is in the Arrange tab,
  the last of five — `ZO:168`.
- **Features reachable from one place only.** Body, Makeup, Skin & Hair (teeth, hair colour), Contort, Lens,
  Background, Opacity, Freeze, Canvas, Speed, Volume, Fade: clip bar only — `EV:308-327`. "Mute every clip": Sound
  sheet only — `ZO:266`. Insert at playhead: the + tile's long-press, or the route through Sound — `TL:333`,
  `ZO:296`. Hearts and sparkles on a placed sticker: Arrange tab — `ZO:164-167`. Sticker maker: the Stickers menu
  or the picker's Mine part — `EV:284`, `ZO:239`. The drive setup: Home's unlabelled drive icon — `HM:188-207`.
  "Faster body and face shaping": Home ▸ gear — `HM:286`.
- **A canvas tap can't choose between two overlays on screen together**: it always takes the one drawn last —
  `ZS:226-228`, `EV:166`; the other is reachable only through its pill in the strip.
- **Contort points are placed by number.** "Across" and "Down" sliders (0–100) are the only way; no marker is
  drawn on the video and no touch on the video places one (no frame or gesture exists for that panel) —
  `ZT:375-376`, `EV:170-181`. (H2, H6)
- **Overlay timing cannot be dragged.** The strip's pills are buttons that only select — `ZO:191-194`; time is set
  by two sliders spanning the whole video or by the three playhead buttons — `ZO:105-120`.
- **Tabs reset.** The overlay panel always opens on Words (Timing for a sticker), Skin & Hair on Smooth, Makeup on
  Lipstick, Adjust on Brightness — `ZO:10`, `ZT:271`, `ZT:203`, `ZT:157`.
- **The "From Photo Browser" flow.**
  - Sending opens Videoza straight into the opening screen for that hand-off — `APP:23-28`, `HM:51-52`,
    `HM:211-216`.
  - If a project is already open in Videoza, the new hand-off only joins Home's list *behind* the open editor;
    nothing in the editor says videos have arrived — `HM:214-215`. (H1)
  - The row says "N videos" even when photos were sent — `HM:117`.
  - Avoiding the copy depends on a one-time setup ("Use the Drive…") that Videoza itself mentions only in its
    Settings footer and in error texts — `HM:283`, `HO:111`, `ZV:143`; the clearest instructions for it are in
    *Photo Browser's* copy sheet — `BR:293`.
  - Error texts call the control "Home ▸ the folder button" — `HO:111`, `ZV:143` — but the button shows a drive or
    an iPhone glyph — `HM:205`. (H2)
  - After Save to Photo Browser the person is left in the other app; Videoza's finish screen waits with its
    buttons still live — `ZV:42-45`, `EX:321-335`.
- **Cut squares look like transition handles and are not**: tapping one answers "Transitions aren't in Videoza
  yet." — `TL:219-234`, `ES:442`. (H8, H2)

### Inferences
- A person who drags on the video intending nothing in particular, while a clip is selected, moves the clip
  off-centre; the only signs are the frame moving and an entry on the undo stack labelled "Move" (`ES:283`).
- The Drive tab is the Add Media picker's default (`IP:19`); with projects kept "On This iPhone" its root is the
  app's own Documents folder (`Videoza/Videoza/VZWorkspace.swift:6`, `:18`), so a first-time user probably meets
  "Nothing here" (or only the Videoza folder) before finding Photos.

### Gaps
- How many of these a newcomer finds unaided is a usability-test question, not a code one.

---

## 9. What looks like a functional UX bug from the code

### Takeaway
Fifteen behaviours read as defects rather than design: the most serious are that a tap on the timeline while a
panel is open silently disconnects the panel from its clip, that three screens can hold the person with no way
out, and that ✕ does not undo everything in three panels.

### Cited Findings (each is what the code does; severity is my reading)

1. **A panel left open with nothing selected.** Timeline taps are not blocked while a panel is open: tapping the
   selected clip deselects it, tapping empty timeline deselects — `TL:315-329`, `ES:371-375` (no check of the open
   tool). The tool area keeps showing the panel because it tests the tool first — `EV:233-235`. Every control then
   does nothing: `applyToSelected` returns when nothing is selected — `ES:300-301`, and the panel shows default
   values — `ZS:10`. Tapping a *different* clip instead makes the open panel edit that one; the Speed / Volume /
   Opacity / Duration sliders keep the first clip's numbers, read once on appear — `EV:440-447`. (H5, H1 — high)
2. **The text panel can be emptied the same way.** Selecting a clip clears the overlay selection — `ES:373`; the
   open panel then reads "Nothing selected" with only ✕ / ✓ — `ZO:39-41`. A pill tapped during a clip panel
   clears the clip selection — `ZO:192`.
3. **✕ does not take back** Rotate / Mirror / Fit / Fill / Reset / Crop, a move of the picture during Edit, or a
   mute in Volume — §5; `ES:249-263`, `ES:289-295`, `ES:302-307`, `EV:496`. (H3 — high)
4. **✕ after Text or Caption leaves a "Your text" / "Caption" overlay** on the video — `EV:278-279`,
   `ZS:144-150`. (H3)
5. **Drive disconnected: no way out.** The sheet cannot be dismissed and has no button; Close is behind it —
   `EV:94-97`, `EV:712-730`. The person waits or force-quits. (H3 — high)
6. **Opening: no way out.** No Cancel on the progress screen; a long copy from Photos or Photo Browser must
   finish — `HO:36-46`, `HO:230-249`. The wait for the workspace is an unbounded loop — `HO:72`. (H3)
7. **Closing looks like a hang.** Only the Close button's disabled state shows that a save and a cover render are
   under way — `EV:400-408`, `ES:105`. (H1)
8. **A new project exists before anything is picked.** `create` writes the project and then asks the editor to
   show the picker — `HO:145-156`. Inferred from that: cancelling the picker leaves an empty editor and, after
   Close, an empty project on Home. (H5)
9. **Music is picked blind.** "Add Music or a Sound…" opens the general picker with no audio filter (`mode: .add`,
   `kindFilter: nil` — `EV:83-85`, `IP:36`); a file tile shows **no file name** — every audio file is the same grey
   waveform glyph — `IP:272-287`, `IP:298`. Picking a video there adds it to the timeline instead — `ES:501-517`.
   (H6, H5 — high)
10. **A Drive selection is dropped by Files or Photos.** Those tabs confirm with only what the system picker
    returned and close the sheet — `IP:50-57`, `IP:102-111`.
11. **Save buttons can be pressed again.** After a successful hand-over or Save to Photos only `busy` is reset —
    `ZV:36`, `ZV:107`; a second tap hands over or saves a duplicate — `EX:322-335`. (H5)
12. **The export progress view is rebuilt twice a second** (`.id(tick)`), and its cancel confirmation is attached
    inside that rebuilt view — `EX:251`, `EX:271`, `EX:296-305`. The dialog may flicker or close by itself.
13. **The full-screen toggle does nothing in the landscape layout** — `EV:33-39`, `EV:199-201`.
14. **The speed slider's "1x in the middle" is not in the middle.** The range is −1…2 in log₁₀, so 1x is at one
    third — `EV:452`, `EV:484-485`.
15. **A cut square can take the touch meant for a trim handle.** Cut squares are added after, and so above, the
    clip views, 14 × 14 pt centred on the cut at mid-height — `TL:219-234`; the selected clip's grab zone is the
    24 pt inside the same edge — `TL:598-600`.

Smaller ones:
- The Stickers menu is not disabled in a read-only project, unlike every tool button — `EV:280-285` vs `EV:370`;
  a sticker "added" there selects an overlay that was never created — `ZS:144-150`, `DOC:201-202`.
- The export frame-rate picker hides 50 / 60 fps at 4K on smaller devices without changing a selected 60 —
  `EX:77-80`.
- With more than three overlays the fourth shares the first's row and can cover it — `ZO:207`.
- A clip narrower than 24 pt can only be trimmed from its left — `TL:598-600`.
- The toast's 4-second timer belongs to the text shown (`EV:377-382`); inferred: the same message posted again
  while it is up does not restart it.
- Text and Caption can be added to a project with no clips — `EV:278`, `ZS:105-111`.
- The Add Media picker nests one `NavigationStack` inside another — `IP:29`, `IP:175`.

### Inferences
- Item 1 is easy to trigger: the timeline is directly above the panel and stays live so that the playhead can be
  moved while adjusting.
- Item 12 and the nested navigation stacks are inherited from the built-in editor, which has run on a device; they
  may be harmless in practice.
- Item 15 depends on how UIKit splits the touch between the button and the clip's pan recogniser.

### Gaps
- None of these has been reproduced — there is no build. Each needs one device pass to confirm or dismiss.
