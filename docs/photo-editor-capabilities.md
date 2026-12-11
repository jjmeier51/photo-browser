# Photo Editor — Capabilities Reference

A complete description of the in‑app photo editor inside **Photo Browser** (native
SwiftUI iOS/iPadOS app). This document is written to be consumed by an AI assistant:
it describes *what every tool does*, *how it is implemented*, and *the invariants that
must not be broken*. It is generated from the source under `PhotoBrowser/PhotoEditor*.swift`.

> Scope note: this is a **module inside an existing browser app**, not a standalone app.
> The editor is reached from the photo viewer's "Edit Photo" action. It is built per the
> `Photo_Editor_PRD.md` spec, whose defining constraint is **metadata preservation**.

---

## 1. Design invariants (non‑negotiable)

These hold for every tool below; violating them is a bug.

1. **Temp‑file writes, user‑chosen destiny.** Every save renders to a temp file first; the
   user picks **Save as New** (a new "`<name> edited.<ext>`" beside the untouched original)
   or **Overwrite** (atomic swap over the original via `replaceItemAt`; labels/captions stay
   attached, and a container change re‑keys via `library.itemMoved`). Editing is a pure
   function of `(original pixels, EditRecipe, masks/landmarks, stickers)`.
2. **Metadata‑preserving.** Every saved edit carries the original's full metadata —
   EXIF (incl. `DateTimeOriginal`), TIFF, GPS, IPTC, color profile — with the **capture
   date byte‑for‑byte unchanged** (so the browser's timeline/sort is undisturbed).
   Orientation is baked into the pixels exactly once and the tag reset to 1.
   All writes go through `PhotoEditorIO` (`CGImageSource`/`CGImageDestination`), never
   `UIImageJPEG/PNGRepresentation`.
3. **On‑device only.** No network in the editing pipeline. The only "AI" features are
   **background removal** and **object removal**, both on‑device (Apple Vision + Core Image).
4. **HDR‑preserving.** HDR sources (gain‑map / PQ‑HLG / RAW) save as 10‑bit HDR HEIC with
   headroom intact. Most stages are pure Core Image filters that preserve extended range;
   the warp stages route through a 16‑bit float wide‑gamut raster on the HDR path.
5. **Apple frameworks only.** No third‑party dependencies (SwiftUI, UIKit, Core Image,
   Vision, ImageIO, PhotosUI, CoreLocation, CommonCrypto).

---

## 2. Architecture in one minute

- **`EditRecipe`** (`PhotoEditorModel.swift`) is the single source of truth — a `Codable`
  struct of all operations + parameters. A fresh recipe is the identity edit.
- **`EditPipeline.render`** (`PhotoEditorPipeline.swift`) is a pure function applying the
  recipe in a fixed order (see §13). The same function renders the live proxy preview and
  the full‑res export, so they match.
- **`PhotoEditorIO`** is the *only* component that writes files (keeps metadata
  preservation in one place). Handles the SDR and HDR (`heif10Representation`) save paths,
  upscaling, and format selection.
- **`PhotoEditorView.swift`** is the editor UI: a top bar (compare/undo/redo/reset/save),
  a live preview area, and a scrollable **tab bar** of tools.
- Live preview renders on a **downscaled proxy** (2200 px; a 1000 px "fast" proxy during
  warp drags) for interactive framerates; full resolution is rendered only on save, off
  the main thread, with a progress indicator.

**Session‑wide controls (all tools):**
- **Undo / Redo** — step‑wise across every operation (recipe snapshots, depth 40).
- **Reset** — revert to the original, clears the stack.
- **Hold‑to‑Compare** — press to flash the unedited original over the preview.
- **Pinch‑to‑zoom / two‑finger pan** in the preview for precise work (reshape, brushes,
  body, makeup).

---

## 3. Tabs overview

The editor exposes these tools as tabs (scrollable bar):

`Adjust · Filters · Crop · Reshape · Retouch · Smooth · Paint · Teeth · Body · Makeup · Skin · Cut Out · Stickers`

Each is detailed below.

---

## 4. Adjust — light & color (`FR-ADJ-01`, partial `FR-ADJ-02`)

A chip strip of independent, resettable sliders. Each has a numeric readout and a
center‑zero track for bipolar controls. Implemented with Core Image
(`CIExposureAdjust`, `CIColorControls`, `CIToneCurve`, `CIVibrance`,
`CITemperatureAndTint`, etc.) in `EditPipeline.toneColor / detail / effects`.

| Control | Range | Notes |
|---|---|---|
| Exposure | −1…1 | brightness / EV |
| Contrast | −1…1 | |
| Highlights | −1…1 | bidirectional via tone curve |
| Shadows | −1…1 | bidirectional via tone curve |
| Saturation | −1…1 | |
| Vibrance | −1…1 | protects skin tones / already‑saturated pixels |
| Warmth | −1…1 | temperature, warm↔cool |
| Tint | −1…1 | green↔magenta |
| Sharpen | 0…1 | `CISharpenLuminance` (also under Detail) |
| Structure | −1…1 | mid‑tone local contrast / clarity (`CIUnsharpMask`) |
| Vignette | −1…1 | dark↔light corners |
| Grain | 0…1 | film grain |
| Fade | 0…1 | lifted‑blacks film fade |

- **Auto** — one‑tap baseline. Derives exposure/contrast/vibrance/shadows/highlights from
  the image's average luminance, then the user can tweak.
- *Still open from `FR-ADJ-02`:* full **tone curve** (RGB + per‑channel) and **HSL**
  (per‑color hue/sat/lum) are not yet implemented.

---

## 5. Filters (`FR-FILT-01`, `FR-FILT-02`)

- **42 preset looks** rendered as `CIFilter` chains, each with a **live thumbnail** of the
  current image. Per‑filter **intensity** slider (0–100%, cross‑dissolve from original).
- Looks: *Vivid, Warm, Cool, Film, Faded, Lo‑Fi, Chrome, B&W, Noir, Silver, Teal, Sunset,
  Vintage, Matte, Crisp, Moody, Golden, Pastel, Drama, Cinema, Sepia, X‑Pro, Frost, Ember,
  Olive, Rose, Azure, Mocha, Honey, Slate, Punch, Velvet, Dusk, Bloom, Retro, Ivory,
  Carbon, Coral, Mint, Plum, Lush, Smolder.*
- **Background‑only filter** — apply the chosen look *only behind the subject* (uses the
  Vision subject mask), leaving the person ungraded.
- **Search** — filter the preset list by name.
- **Favorites** — star any filter; favorites sort first and persist across sessions.
- Filters compose with manual adjustments in the fixed pipeline order.

---

## 6. Crop & geometry (`FR-CROP-01`, `FR-CROP-02`)

- **Crop** — Freeform drag, plus fixed ratios **1:1, 4:5, 3:2, 16:9, Original**.
  Interactive box on the preview (drag interior to move, corners to resize, and in Freeform the
  side handles to trim one side). The box (`CropOverlay`) is shared with the batch Crop screen
  (`BatchCrop.swift`). A save whose crop trims the frame tags the photo "cropped"; a plain crop
  (no turn/flip/straighten/keystone) becomes the batch Crop screen's "Last Crop".
- **Rotate** 90° left/right; **Flip** horizontal/vertical.
- **Straighten** — fine angle slider ±45° with auto‑crop to valid bounds (largest inscribed
  rectangle, no blank corners).
- **Perspective / keystone correction** — **Vertical** and **Horizontal** sliders
  (−1…1). Converges the top/bottom or left/right edge via `CIPerspectiveTransform`, then a
  computed cover‑zoom refills the frame so no blank corners show.
- Orientation is handled correctly and never double‑applied on export; crop updates pixel
  dimensions consistently while leaving date/GPS intact.

---

## 7. Reshape — manual liquify (`FR-RESH-01`)

- **Push/warp brush**: drag on the photo to locally push pixels, mesh‑based and smooth.
- **Brush Size** (0.02–0.4 of image width) and **Strength** (0.1–1.0) sliders. The mesh is
  61×61 for the manual tool so a small brush can localize to a tiny area.
- **Size preview** — dragging the Size slider flashes a sized ring on the photo.
- **Pinch‑zoom + two‑finger pan** while reshaping; one‑finger drag is the brush.
- Stored as a normalized displacement mesh (`ReshapeField`) in the recipe; warp is a
  piecewise‑affine `ReshapeWarp` (16‑bit float path on the HDR save so headroom survives;
  high‑quality interpolation on export, faster interpolation during the drag).

---

## 8. Body & face shaping (`FR-RESH-02`)

Vision body/face landmark‑driven warps (`VNDetectHumanBodyPoseRequest`,
`VNDetectFaceLandmarksRequest`). Each is a small, smooth, landmark‑anchored mesh
contribution, **confined to the subject** via the Vision subject mask so the background
stays still. Chip + slider per control; pinch‑zoom supported.

- **Body (needs a detected body):** Slim, Waist, Hips, Butt, Breasts, Legs, Height, Arms,
  Ankles, Feet, Neck, **Torso** (shorten — brings the waist up toward the chest).
- **Face (needs a detected face):** Head, Forehead, Eyes, Nose, Ears, Chin, Lips, Smile.
- Only the chips whose landmarks were detected are shown. Effects are deliberately
  conservative and isolated (e.g., torso compresses only the chest→hip band; waist/hips are
  confined to the torso column so arms aren't dragged; butt rounds via a radial bulge that
  also works on straight‑on shots).
- *Limitation:* isolation quality depends on the Vision subject mask; low‑contrast subjects
  can bleed slightly. No clothing segmentation (Apple exposes none on‑device).

---

## 9. Retouch — object removal (`FR-CUT-02`)

- **TouchRetouch‑style magic eraser**: brush over an unwanted object; the region is filled
  to blend with its surroundings. Brush size slider; per‑stroke Undo.
- **Optional CoreML tier**: if a converted LaMa inpainting model is bundled (drop
  `Inpainting.mlpackage` into `PhotoBrowser/`; see `docs/ml-inpainting.md`), removals run
  through the generative network first — it understands structure (railings, skin, fabric)
  that patch copying can only approximate. Any failure falls through to exemplar synthesis;
  without a model the app builds and behaves identically.
- On‑device **exemplar‑based patch synthesis** (the TouchRetouch / Content‑Aware‑Fill
  approach): real 9×9 patches of the surrounding image are copied into the hole
  (best‑match SSD search, onion‑peel fill order, locality bias), so the fill carries
  genuine texture and structure. Runs on the CPU in a resolution‑capped window around the
  mask; only the hole plus a feathered seam is composited back. Degenerate cases (mask
  covering most of the image) fall back to the older diffusion fill.
- Resolution is preserved everywhere except the masked hole.

---

## 10. Brush tools — Smooth / Paint / Teeth (`FR-ADJ-03`‑adjacent)

Freehand brushes whose strokes are stored normalized in the recipe (resolution‑independent,
undoable, re‑rendered identically at proxy and full‑res). Applied over the final image,
under stickers. Live on‑photo stroke preview in the tool's color.

- **Smooth** — brush over skin to remove detail/roughness (Facetune‑style: median + gentle
  blur, only where painted). **Size** + **Intensity**.
- **Paint** — paint **any color** (system color picker) with **Size** + **Opacity**, plus a
  built‑in **Eraser** that restores the underlying pixels in the brushed area.
- **Teeth** — brush to **whiten** (cools the yellow cast, drops saturation, lifts
  brightness). **Size** + **Whiten** amount.

---

## 11. Skin tone (pale ↔ tan)

- A single bipolar **Skin Tone** slider: left = paler, right = more tan.
- Skin is isolated **by color** (a precomputed skin‑probability `CIColorCube`) and
  intersected with the Vision **subject mask** so the background is never touched. A
  warm/darker/saturated (tan) or cool/lighter/desaturated (pale) shift is blended only over
  skin, under makeup. *Limitation:* color‑based, so skin‑colored clothing can be caught.

---

## 12. Makeup (face‑landmark overlays)

Landmark‑anchored overlays on the primary detected face. Categories (chip + slider/palette):

- **Looks (10 presets):** Natural, Glam, Bold, Sweet, Smoky, Gothic, Bronze, Vintage, Doll,
  Editorial — each sets a bundle of the controls below, with an overall **Strength** slider.
- **One‑offs:** Lips (color palette + amount), Blush (palette + amount), Eyeshadow (palette +
  amount), Eyeliner, Lashes, Brows.
- **Freckles:** 5 density levels (barely any → full coverage), drawn as tiny soft warm specks
  biased to the nose/cheek band.

Rendered as a feathered SDR overlay composited over the base (`CISourceOverCompositing`), so
an HDR base keeps its headroom everywhere except the painted makeup pixels. Landmarks for
the HDR save path are detected on a clamped SDR copy so detection stays accurate.

---

## 13. Background removal / Cut Out (`FR-CUT-01`)

- On‑device subject mask (`VNGenerateForegroundInstanceMaskRequest`).
- Background options: **Transparent** (PNG), **Blur**, **White**, **Solid black**.
- The same subject mask drives background‑only filter, body‑shaping confinement, hair/skin
  masking, etc.
- *Open from the PRD:* a manual mask‑refine brush (add/remove + edge feather) is not yet
  implemented.

---

## 14. Stickers (image overlays)

- Import another image **from Photos** or **from in‑app folders / Files**; place **multiple**.
- **Move, pinch‑scale, rotate** each sticker on the canvas; delete individually.
- **Handling (Dec 6 — `StickerOverlay`, never run on a device)**: touching a sticker selects it and a drag
  moves it. A pinch resizes and a twist turns it — on the sticker **or, once one is selected, anywhere on
  the photo** (the background carries the same `pinch` / `twist` gestures for the selected one; two
  fingers rarely fit on a small sticker). The selected sticker carries a **✕** at its top-left corner
  (delete) and a **handle** at its bottom-right that resizes and turns with one finger (`handle`: the
  drag is measured from the sticker's middle, in the overlay's named coordinate space — distance is
  the size, angle the turn). A sticker drawn smaller than 44 points still has a 44-point square to be
  grabbed by. A tap on bare photo lets go. The panel has Duplicate, Bring to Front, Send to Back and
  Delete (stickers are drawn and saved in list order, last on top). The selection outline is put on
  *before* `.rotationEffect`, so it turns with the sticker (it used not to; the text overlay had the
  same slip).
- **Stickers and HDR photos**: the preview shows stickers as views over a standard-range picture; the
  save composites them in the pipeline (`stickerStage`, source-over, in Core Image's working space).
  Pack stickers are **standard-range sRGB** on purpose — drawings are rendered with
  `preferredRange = .standard` (a default renderer format on a wide-colour iPhone makes extended-range
  pixels), picture stickers go in as their own bundled file (`ChristmasArt.pictureData`, not a
  re-encode) — so in an HDR photo a sticker's white is ordinary white, not the display's peak, and the
  photo's own highlights and gain map are untouched round it. Only a sticker imported from an HDR
  photo keeps headroom (`StickerImaging.hdrImage`).
- **Cut out** a sticker's background (Vision subject mask) so only the subject overlays.
- **HDR‑preserving**: the sticker is re‑decoded from its original data in HDR (`expandToHDR`)
  for the final composite, so imported HDR stickers keep their headroom.

### 14a. Christmas stickers, frames, fonts and text (Dec 6, 2026)

- **50 Christmas stickers** (Stickers tab ▸ *Christmas Stickers*): trees, Santa, reindeer, snowmen,
  snowflakes, candy canes, presents, ornaments, stars, holly, wreaths, bells, stockings, gingerbread,
  cocoa… A tap places one like any image sticker (move / pinch / rotate / shadow / glow / delete).
  They are **vector drawings**, not pictures: `ChristmasArt.image(_, side: 1024)` draws one from plain
  shapes (polygons, circles, strokes) each time, with a die‑cut border so it reads on any photo.
- **30 Christmas frames** (Stickers tab ▸ *Christmas Frame*; "None" takes it off): candy‑cane and
  plaid borders, holly / wreath / poinsettia corners, strings of lights, snowfall and frosted edges,
  presents along the bottom, ornaments hanging from the top… A frame is **not a picture** — photos
  come in every shape — but a short list of layers (`band`, `stripes`, `line`, `dots`, `corners`,
  `edge`, `scatter`, `snow`, `garland`, `frost`), every measure a fraction of the photo's short side,
  drawn for the photo's own size. In the pipeline it rides as one `EditSticker` with `frameKey` set
  (`EditSticker.frame(_:)`): `stickerStage` draws it over the whole rendered extent
  (`ChristmasArt.frameOverlay`, up to 4096 px on the long side, then enlarged), so it fits whatever the
  crop made of the photo; it goes first, with stickers and text on top. The preview shows it as a
  `ChristmasFrameView` over the image (every tab but Crop, which shows the photo before the crop).
  The frame isn't part of undo (stickers and text aren't either); Reset takes it off.
- **Where the drawings come from**: `PhotoBrowser/ChristmasArt.swift` is **generated** — by
  `python3 mac/christmas_art.py --swift`, from the drawings in `mac/christmas_art.py` and the Swift
  drawing code in `mac/christmas_art.swift.in`. Never edit the generated file. The Python file renders
  the same shapes (`--sheet DIR` writes contact sheets), which is how they were looked at; its
  `frame_image` and the Swift `drawFrame` do the same steps in the same order — change one, change
  the other. `scatter` layers share a tiny number generator (`Rand`) so both strew alike. Twelve more
  drawings exist only for frames to use (`FRAME_ONLY`).
- **The Cheeky pack** (Stickers tab ▸ *Cheeky Stickers*, 66 drawings + 213 sayings + 55 wordmark stickers): pink and black-lace bras, pink and red
  thongs, a bra-and-thong set, a lace garter, a girl blowing a kiss, a kiss mark, glossy lips, lipstick,
  a high heel, perfume, a striped shopping bag, a sparkle heart, gold and pink sparkle clusters, angel
  wings, a little devil heart, XOXO, a peach, cherries, fuzzy handcuffs. Same generator, same file: every
  sticker carries a `pack` ("christmas" / "cheeky"), `ChristmasArt.stickers` is the Christmas picker's
  list and `ChristmasArt.cheeky` this one's, and `ChristmasStickerPicker(title:stickers:)` shows either
  (a new pack = a `pack` name in `christmas_art.py`, a list in the template's `Book`, a button). They
  are placed by the same `addChristmasSticker`. The three pack buttons sit in a row that scrolls
  sideways.
- **Wordmarks in the Cheeky pack** (Dec 6, at the owner's request, for their own use): Victoria's Secret
  (pink and black), PINK and Aerie, each with gold sparkles and a white die-cut edge. These are
  **pictures, not drawings**: a sticker with an `image` names a PNG bundled from
  `PhotoBrowser/Stickers/` (2000 px across), and `ChristmasArt.image` hands that back (shrunk for the
  picker, which gives pictures wider tiles of their own, first). They are put together by
  `python3 mac/christmas_art.py --pictures` from the files in `mac/sticker_art/` — the wordmarks as
  Wikimedia Commons has them (marked public domain there as text-only logos; `SOURCES.txt` beside them
  says which file each is) — with the sparkles' places in `PICTURES`. A picture missing from the build
  just isn't offered (`parse` drops it). **They are the brands' trademarks and are here for private use
  only: take `PhotoBrowser/Stickers/` and `mac/sticker_art/` out before the app is ever given to anyone
  else**, and don't add other companies' characters or artwork (a wordmark is only lettering; a
  character is someone's drawing). Never seen in the app — the PNGs were looked at as files.
- **Plain wordmarks** (nine more, nothing added — no sparkles, no edge, a clear background): Victoria's
  Secret (black, pink), Victoria's Secret Fashion Show, Skims, PrettyLittleThing, ASOS, American Eagle,
  Lululemon (its round mark), Nordstrom. A `PICTURES` entry without `sparkles` is one of these. Two
  aren't Commons' own files (`SOURCES.txt` says how each was made): the Fashion Show one is the
  one-line wordmark with FASHION SHOW set beneath it here, and PrettyLittleThing's is a small file from
  English Wikipedia, enlarged. Most are black lettering, so the picker shows every picture on a pale
  card (its sheet is dark), and **on a dark photo they need the sticker's Glow or a lighter spot** —
  there are no white versions. A wide one goes on at half the photo's width, a square one at 0.28.
- **Wordmarks dressed in hearts and stars** (42): PrettyLittleThing and ASOS with stars and with
  hearts, Victoria's Secret (black, and pink) and Aerie with hearts — six of each (`DRESSED` × `HEART_WAYS` /
  `STAR_WAYS` in the generator, drawn by `dressed_image`, 1600 px across, white die-cut edge). The six
  ways: strewn (two colourings; for stars also five-pointed), a row beneath, an arch above, confetti,
  and — hearts only — one large heart at each end. Strewn ones are placed by `_strewn`, which keeps
  every glyph clear of the letters and of each other, so they also land in a wordmark's own gaps; a
  `seed` per sticker keeps a rebuild the same. Another brand or another way is one line in those
  lists. The picker keeps the shrunken pictures (`ChristmasArt.shrunk`) instead of reading every file
  again on each redraw.
- **Stickers of one's own, from free text** (Dec 6; `StickerMaker.swift`, never compiled): Stickers tab ▸
  *Make a Sticker* (and the Mine part of either picker). A `StickerRecipe` is the words, a font (the
  bundled festive ones and a few of the system's), one of the sayings' eight styles, a colour or two, and
  an effect (hearts, sparkles, stars) or none. `StickerMaker.render` turns the words into outlines with
  Core Text, so each style is path work; effects are placed clear of the words and of each other
  (`strewn`, the generator's search and its number sequence); the die-cut edge is grown with
  `CIMorphologyMaximum` (not for neon). The maker's preview is the sticker itself, drawn off the main
  actor after a short pause in typing. **Add** places it (`addOwnSticker`) and, unless switched off, keeps
  the recipe in Application Support/`myStickers.json` — "My Stickers": the pickers' **Mine** part (long
  press to delete), found by their search (`StickerMaker.matches`). A placed one keeps its recipe, so its
  Effects switch draws it again without them, the words the same size (`plainRatio`). It is the Mac's
  `saying_image` done again with Apple's drawing: alike, not identical, and recipes aren't shared between
  the two apps yet.
- **The Mac editor has all of it too** (`mac/sticker_pack.py`, `mac/sticker_window.py`; **run Dec 7** under Qt
  offscreen on Linux — not on a Mac: the picker over every part, search, effects off, the maker, My Stickers, and
  in the real `EditorWindow` adding, moving, the corner handle, the effects box, duplicate / order / delete and the
  full-size drawing a save makes; a repaint with three stickers took 10 ms, a tile 11 ms. After that run: new
  stickers step along instead of piling up, a sticker's Size / Turn / Opacity sliders stay live (the rest of the
  text box stands down), `styled` keeps a layer's `sticker`, tiles are kept once made and the ones on screen are
  made first, the picker reopens on the part it was left on, and My Stickers' list is read once, not per repaint): Text tab ▸
  *Stickers…* opens every pack (Christmas, Cheeky, Sayings, Logos, My Stickers) with the same search and
  Effects switch; *Make a Sticker…* is the maker (it calls the generator's own `saying_image`). A sticker
  is a layer like text (`photo_text`: a layer with a `sticker` key is laid out and painted as that picture,
  `size` × `PICTURE_SPAN` of the short side wide) — moved, sized, turned, ordered, duplicated and deleted
  like any other. The pictures are the iPhone's files (`PhotoBrowser/Stickers`, and `Fonts` for the
  maker), carried in the built app by two `--add-data` lines; My Stickers live in Application
  Support/…/My Stickers.
- **What the sayings don't include** (Dec 6, decided when a long list was asked for): nothing about a real
  person or a real kind of person in the owner's life (a coworker, a team's players), no race-, nationality-
  or ethnicity-based sexual labels, nothing sexual about family members or that reads young, nothing built on
  hurting or humiliating the person pictured, and no graphic sex acts beyond the few already in the list.
  The sayings are general phrases; they are not for captioning photos of people who haven't agreed to it.
- **Effects, and turning them off** (Dec 6): the hearts, stars and sparkles strewn round a saying or a
  wordmark are its **effects** (the word is the app's; not to be confused with a placed sticker's
  shadow / glow, `StickerEffectKind`). Every sticker that has them also has a picture **without** them —
  just the words, or the wordmark with its die-cut edge: `Sticker.plain` names it (`Saying07Plain`; a
  brand's sparkle and hearts / stars stickers share one — `PlainVSPink`, `PlainAerie`, `PlainPLT`…), made
  by `--pictures` (`saying_image(…, effects=False)`, `plain_logo_image`). The picker has an **Effects**
  switch wherever something on show has effects (remembered while the app runs — `ChristmasArt.effectsOn`;
  off, a brand's six ways show once), and a placed sticker has the same switch in the sticker panel
  (`setStickerEffects`): the other picture takes its place. **The words keep their size on the photo
  either way** — the plain picture is only as wide as the words, so its placed width is the full one's
  times `plainRatio` (`plain_ratio`: for a saying the two files' widths; for a wordmark the share of
  each picture the lettering takes). A wordmark whose effects sat above or below it (arch, row) shifts
  by a few hundredths of its width when switched; a saying doesn't. The plain pictures roughly double
  the sayings' files: `PhotoBrowser/Stickers` is about 23 MB.
- **Search finds every sticker** (Dec 6): both pickers have a search field, and it looks through *all* the
  packs at once, whichever was opened (`ChristmasArt.search`). Each sticker carries `words` — made in the
  generator by `search_words`: its name, its key, its pack, what kind it is ("sticker drawing", "saying
  text words quote", "logo brand wordmark"), what is strewn round it (hearts, stars, sparkles), a
  saying's style, and the other words in `ALSO` (bra → lingerie underwear; bikini → swimwear swim beach;
  tree → christmas pine fir…) — kept lower case with accents and punctuation off (`_plain`). A query is
  read the same way and every word of it must be found, as a whole word or part of one, so "kis" finds
  Kisses and "I'm hot" / "im hot" find the same sticker. Results show drawings, then sayings, then
  logos, with a count; nothing found is the system's "no results" view. Typing lifts the sheet to full
  height. **A sticker that should be findable by another word gets a line in `ALSO`.**
- **213 sayings** (fifty, sixty more, twenty-one, sixteen, fifteen, then fifty-one — that last batch only in
  pink, red, light orange or red-and-green, effects included, as asked: `_PEACH`, `_PEACHES`, `_XMAS` — the same words may come in two looks; `SAYINGS`
  is checked for repeats by words + font + style — "Lingerie Haul", "Merry Xmas", "I Love You",
  "How Do I Look?", "Mirror Selfie", "Let It Snow"…): the first fifty ("Naughty or Nice", "Get Ready With Me", "Try-On Haul", "Strike a Pose", "Ho Ho Ho",
  "Babydoll"… — `SAYINGS` in the generator): words set in the bundled festive fonts and saved as picture
  stickers (`saying_image`, 1400 px across, `kind` "saying"), each with hearts, sparkles or stars strewn
  clear of the letters. Eight styles: pop (white outline, drop), retro (extruded), gold (gradient), neon
  (glow, no die-cut edge), candy (letters in two colours in turn), badge (on a pill), script (soft
  shadow), outline (hollow letters). A new saying is a line in `SAYINGS`, then `--pictures` and
  `--swift`.
- **The picker has parts** when a pack holds more than drawings: a Stickers / Sayings / Logos switch
  (`ChristmasStickerPicker.Part`; a sticker's `kind` says which). The Christmas pack shows no switch.
- **Picture stickers are palette PNGs** (255 colours with transparency — a fifth of the size, no visible
  change on flat colour); the neon and gold sayings stay full colour, since a glow or a gradient bands
  in a palette. All 105 files come to about 5 MB.
- **Eight more lace and red pieces**: black and pink lace bras, a pink lace thong, an emerald lace set;
  a red satin bra, a red lace thong, a red lace bralette, and a red set with white trim.
- **Eight more girls winking and blowing a kiss** (`kiss_girl` in the generator: skin, hair colour, a
  back-hair style — long, waves, bob, straight, pigtails, puffs, buns, ponytail — a fringe, eye and lip
  colours, and extras: bow, flower, hoops, studs, pearls, freckles, beauty mark, horns, halo; `mirror`
  turns her the other way). Our own drawings, not anyone's characters.
- **Twelve with their tongues out** (`kiss_girl(…, mouth="tongue")`: an open laughing mouth, teeth, the
  tongue over the lower lip leaning left, right or straight — `lean`; sparkles instead of hearts; `eyes`
  "wink", "open" or "squeezed"). The girls are now one list, `GIRLS` (key, name, look): the first eight
  make the winking set, all twelve the tongue set — the eight, the first brunette, and three more
  (lilac waves, ginger bob, headband). A new girl is a line there.
- **Lace and swimwear** (16): lace bras in red, white and lilac; lace thongs in black, white and lilac;
  red and black lace sets; a lace bralette; a polka-dot set; a string bikini top, side-tie bottoms, a
  dotted string bikini, a one-piece, a retro polka-dot two-piece and a striped bandeau bikini. Lace is
  drawn, not a texture: `lace(shape, colour)` lays small rings in staggered rows wherever a ring fits
  inside the shape (`_spots` — a point-in-shape test done in the generator, since the shape format has
  no clipping), `dotted` does the same with polka dots, and `scallops` puts half-moons along an edge
  (drawn before the piece, so only their outer halves show). A lace sticker is 120–300 shapes.
- **22 festive fonts** ship with the app (`PhotoBrowser/Fonts/*.ttf`: Mountains of Christmas, Festive,
  Great Vibes, Berkshire Swash, Emilys Candy, Snowburst One, Cinzel Decorative, Spicy Rice… — open
  licences, SIL OFL 1.1 or Apache 2.0, printed in `Fonts/FestiveFonts-Licenses.txt`, which must stay
  beside them). iOS has no Christmas typefaces of its own. They're registered with the system the first
  time the Text tool is used (`TextRender.festiveReady` → `CTFontManagerRegisterFontsForURL`; no
  Info.plist entry), listed first in the font menu, and looked up by their PostScript names
  (`TextRender.fontName(for:)`). A font that didn't register falls back to the system font.
- **Christmas text**: a row of 24 ready‑made greetings ("Merry Christmas", "Ho Ho Ho!", "Let It
  Snow"…) in the Text panel — a tap places one in its own festive font, colour and effect
  (`TextRender.festiveTexts`) — and five new effects (20 in all): **Candy Cane** (striped letters),
  **Red & Green** (alternating letters), **Holly**, **Snowy**, **Noel** (gold in a deep‑red edge).

### 14b. Snapchat captions (Dec 11, 2026)

Text panel ▸ **Snapchat Caption** (both apps): Snapchat's classic caption — white words, centred, on a see‑through
black bar right across the photo. Type the words (they wrap, and the bar grows a line at a time); drag the bar up or
down. It is never sized, turned or styled: it looks only one way.

- **Font**: Snapchat's caption face is its own and not licensable, so it is set in **Public Sans** — the open face
  the font guides name as its stand‑in (SIL OFL 1.1; `Fonts/PublicSans-Regular.ttf`, licence appended to
  `Fonts/FestiveFonts-Licenses.txt`). Registered with the festive fonts (`TextRender.festiveReady`); the Mac loads
  it from the same folder (`photo_text.snap_family`). Helvetica Neue if it can't be had.
- **Look, as parts of the photo's width** (Snapchat's are of the screen's: about 18 pt words on a 390‑pt screen, the
  bar a line plus 8 pt above and below): words `0.046`, bar padding `0.021` above and below, `0.035` kept at each side
  before a line wraps, black at **60 %**. iPhone `SnapCaption` (`PhotoEditorText.swift`), Mac `SNAP_*`
  (`mac/photo_text.py`) — **keep the two in step**.
- **iPhone**: a `TextOverlayItem` with `caption` — shown at a phone screen's width (1170 px) scaled to the preview,
  dragged vertically only (`TextOverlay.captionView`); saved as an `EditSticker` with `caption` set, which the
  pipeline's `stickerStage` draws **at the rendered photo's own width** (`SnapCaption.image`) — sharp at any size and
  right across even after a crop. Standard range, like the pack stickers. An empty caption isn't saved.
- **Mac**: a layer with `snap: True` (`photo_text.caption_layer`), laid out and painted by `_Block` / `paint` (the same
  call for preview and save), level and centred whatever its `x` / `angle`; the window drags it up and down only, draws
  no corner handle, and stands every style control down but the words (`add_caption`, `_layer_name` → "Caption: …").
- Untried on an iPhone (nothing Swift is compiled here). The Mac's was drawn onto test pictures and saved through the
  editor.

---

## 15. Save & export (`FR-SAVE-01`, partial `FR-SAVE-02`)

- **Four save choices**: Overwrite Existing Photo · Overwrite + 2× AI Upscale · Save as New
  Photo · Save as New + 2× AI Upscale. Save‑as‑New writes a fresh file beside the untouched
  original; Overwrite atomically replaces it (temp file + `replaceItemAt`, so a failed save
  can't destroy the original) keeping its file dates, labels and captions. When Overwrite
  changes container (gain‑map JPEG → HDR HEIC), the new extension lands beside the original,
  the original is removed, and path‑keyed metadata is re‑keyed (`library.itemMoved`).
- **Metadata preserved** incl. capture date (see §1). Format auto‑matches the source
  (HEIC / JPEG / PNG); a transparent cut‑out forces PNG.
- **HDR retention** — HDR sources save as 10‑bit HDR HEIC (`heif10Representation`,
  Display P3 PQ) with headroom intact.
- **2× AI Upscale** — Lanczos + light denoise + sharpen at save time.
- Saved files are tagged in the library so a folder's **"Edited" filter** can list
  in‑app‑edited photos. **Save as New** gives the new photo the original's Photo Browser tags
  (`library.copyTags`); Overwrite keeps the file's own (re‑keyed by `itemMoved` on a container change).
- *Open from the PRD:* an explicit export‑controls sheet (format/quality picker +
  share‑sheet) beyond the current options.

---

## 16. Pipeline order (deterministic)

`EditPipeline.render` applies operations in this fixed order so the proxy and export match:

```
cutout (background)  →  skin tone  →  makeup  →  body/face shaping  →  geometry
(rotate/flip/straighten/perspective/crop)  →  tone & color  →  filter  →  detail
(sharpen/structure)  →  effects (fade/grain/vignette)  →  reshape (manual liquify)
→  brush strokes (smooth/paint/teeth/erase)  →  stickers
```

Object‑removal inpainting is applied to the source *before* the pipeline; the subject mask
and face/body landmarks are computed once and supplied to the render.

---

## 17. PRD status summary

**Done:** non‑destructive session + undo/redo/revert (`FR-SESS-01/02`); crop/rotate/
straighten/flip + perspective (`FR-CROP-01/02`); core adjustments + Auto (`FR-ADJ-01`);
sharpen/structure (`FR-DET-01`); preset filters + intensity + thumbnails + favorites/search
(`FR-FILT-01/02`); manual reshape (`FR-RESH-01`); face/body landmark shaping (`FR-RESH-02`);
background removal core (`FR-CUT-01`); object removal (`FR-CUT-02`); metadata‑preserving save
(`FR-SAVE-01`). Plus extras beyond the PRD: skin tone, smooth/paint/teeth brushes, stickers,
HDR retention, save‑time upscaling.

**Outstanding (P1/P2):**
- `FR-ADJ-02` — **Tone Curve** (RGB + per‑channel) and **HSL** (per‑color H/S/L). The
  effects half (vignette/grain/fade/clarity) is done.
- `FR-ADJ-03` — a true **selective adjustment brush** (paint exposure/contrast/etc. onto a
  region). Partly anticipated by the Smooth/Paint/Teeth brushes.
- `FR-CUT-01` — manual **mask‑refine brush** (add/remove + edge feather).
- `FR-SAVE-02` — explicit **export controls** (format/quality picker + share sheet).

---

## 18. Source map

| File | Responsibility |
|---|---|
| `PhotoEditorModel.swift` | `EditRecipe`, `BodyShape`, `MakeupRecipe`, `ReshapeField`, enums |
| `PhotoEditorPipeline.swift` | `EditPipeline.render`, `EditFilter.all` (42), geometry/tone/filter/effects/perspective |
| `PhotoEditorIO.swift` | load/save, HDR (`heif10Representation`), upscaling, metadata preservation, landmark/mask detection |
| `PhotoEditorView.swift` | editor UI: tabs, panels, preview, canvases, save flow |
| `PhotoEditorBody.swift` | Vision body/face landmarks, `BodyWarp` (body/face shaping) |
| `PhotoEditorMakeup.swift` | `MakeupRenderer` (overlays, freckles) |
| `PhotoEditorSkin.swift` | `SkinRecolor` (skin‑color cube + tone shift) |
| `PhotoEditorBrush.swift` | `BrushStroke`, `BrushMask`, `BrushRender` (smooth/paint/teeth/erase) |
| `PhotoEditorRetouch.swift` | `RetouchMask`, `ObjectRemoval` (optional ML tier → exemplar patch synthesis → diffusion fallback) |
| `MLInpainter.swift` | Optional CoreML (LaMa‑class) inpainting engine; no‑op unless a model is bundled |
| `PhotoEditorCutout.swift` | subject mask (`VNGenerateForegroundInstanceMaskRequest`) |
| `PhotoEditorSticker.swift` | `EditSticker`, HDR sticker decode + cutout |
| `PhotoEditorText.swift` | `TextRender` (fonts incl. the bundled festive ones, 20 effects, Christmas greetings), `SnapCaption` (§14b) |
| `ChristmasArt.swift` | **generated** (`mac/christmas_art.py --swift`): the Christmas stickers and frames, their drawing code and pickers |
| `Fonts/` | the festive fonts and their licences |

*(Hair recoloring was implemented and later removed — it did not work well.)*

**Sticker opacity (Dec 9).** Every placed sticker — a pack sticker, a picture, or one of the person's own — has an
**Opacity** slider (5–100 %). iPhone: in the sticker panel when a sticker is selected (`StickerItem.opacity` →
`EditSticker.opacity`; the pipeline scales the placed sticker's alpha with `CIColorMatrix`, its shadow / glow with
it — `PhotoEditorPipeline.faded`; the on-photo preview uses `.opacity`, the selection marks stay solid; Duplicate
keeps it). Mac: the Text tab's **Opacity** slider, live for a selected sticker alongside Size and Turn
(`photo_text.paint` multiplies the painter's opacity by the layer's `opacity`) — it was there already; checked under
Qt (40 % draws at 40 %).
