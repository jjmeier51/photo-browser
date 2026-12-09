# Reframe — moving the camera after the photo was taken (research and plan, Dec 9, 2026)

> **Built (Dec 9): the Mac prototype, step 1 of §6** — `mac/reframe.py`, `mac/reframe_window.py`; what was
> done differently from this plan and what was measured is in `docs/feature-notes.md` §6cb (moves measured by
> on-screen slide, the budget 8 % rather than 12 %, a point-splat render instead of a triangle mesh — the same cut
> at depth edges — and a background-only fill). Steps 2–4 are not built.

Research and a build plan. It covers what Apple's Reframe does, how to make the same thing in Photo
Browser (iPhone) and Photo Browser for Mac with the pieces they already have, the parts that are hard, and an
order to build in. Sources are at the end.

---

## 1. What Apple's Reframe is

- **Where:** iOS / iPadOS / macOS 27 Photos ▸ Edit ▸ Tools ▸ **Reframe** (also called Spatial Reframing),
  announced at WWDC 2026 next to **Extend** and an upgraded Clean Up.
- **How it's used:** you drag the photo and the point of view moves, as if the camera had stood a little to one
  side. New picture is made **only where the move uncovers something the camera never saw**; the rest is the
  original.
- **Where it runs:** Apple's Private Cloud Compute, so it needs a connection and an Apple Intelligence iPhone
  (15 Pro or later). It works on photos from other cameras too, best on the iPhone's own.
- **Limits reviewers found:** small moves only. Big ones bend faces, and you can't pull back far (that's what
  Extend is for).

Apple hasn't said how it's built. The behaviour — a small parallax shift, new content only in uncovered areas,
faces bending on big moves — is what the three stages below produce.

---

## 2. The three stages, fitted to these apps

The suggested outline is right: (1) lift the photo into 3D, (2) render it from the new camera and mark what was
never seen, (3) fill only those holes. Here is how each stage maps onto what the two apps can actually use,
including where I'd do it differently.

### Stage 1 — lift the photo into 3D

**Recommended: depth + a layered mesh, not a Gaussian splat model, for the first version.**

| Option | Runs on | Licence | Fit |
|---|---|---|---|
| **The photo's own depth** (Portrait photos and many iPhone photos carry a depth/disparity map) | both: read with ImageIO (iPhone) or the pillow-heif auxiliary image (Mac) | — | Best when present: real measured depth, no model at all |
| **Depth Anything V2 Small** | iPhone: Apple's own **Core ML** conversion (≈50 MB, float16); Mac: ONNX through onnxruntime, which the Mac app already uses | Apache-2.0 for the **Small** model only (Base/Large are non-commercial) | Good relative depth, fast, small. Needs a field-of-view guess to turn into 3D |
| **MoGe / Depth Pro** (depth + camera intrinsics) | Mac (PyTorch); iPhone needs conversion | check each | Better 3D geometry. A later upgrade |
| **Apple SHARP** (one photo → Gaussian splats, under a second on a GPU; a community Core ML port runs ≈1.9 s on an M4 Max) | Mac; iPhone via Core ML | Apple AMLR: written for **research use** — read it before relying on it | Real parallax with view-dependent detail. Phase 3 |
| **InfiniSplat** (Aug 2026, SIGGRAPH Asia: surface-aligned splats, better at larger moves than SHARP) | Mac with a GPU (DINOv3 + Depth Pro + gsplat inside) | check the repository | The strongest single-photo splat method found. Heavy. Phase 3 |

Why depth + mesh first:
- It needs **no new code library on the iPhone**, only a Core ML model file, and the project's rule is Apple
  frameworks only.
- Reframe's moves are small, which is exactly where a depth mesh looks right.
- On the Mac it needs only onnxruntime, numpy and Pillow, which are already there, and it can be tested here.

How the depth becomes a mesh:
1. Use the photo's own depth when it has one; otherwise run the model. Depth Anything gives relative inverse
   depth, which is turned into distance with a field of view taken from the EXIF focal length (35 mm
   equivalent), or about 70° when the photo has none.
2. Unproject a grid of points (preview ≈ 512 px on the long side; save at full size) and join them into
   triangles.
3. **Cut every triangle that crosses a depth edge**: where neighbouring depths differ by more than a few percent
   of their distance. Those cuts are what make the "rubber sheet" stretch impossible; they become holes in
   stage 2 instead.
4. **Clean edges around people**: hair and fingers are the hard part. Apple's Vision framework (iOS 17+ and
   macOS, on the device) gives a person/subject mask (`VNGenerateForegroundInstanceMaskRequest`). Snap the depth
   edge to that mask's outline and widen the cut by a few pixels there, so the fill redraws a ragged edge rather
   than leaving it smeared.

### Stage 2 — render from the new camera, and mark what was never seen

- **iPhone:** draw the mesh with Metal, an Apple framework, so no splat renderer is needed (MetalSplatter is
  MIT-licensed but would be a package). The mesh is a few hundred thousand triangles at preview size, so it
  redraws on every drag frame.
- **Mac:** draw it in numpy with a depth buffer: forward-project the points and keep the nearest at each pixel.
  That's fast enough at preview size. Qt's OpenGL widget could take over if it isn't.
- **The visibility mask** marks a pixel as a hole when no triangle covers it, or when the triangle covering it
  was stretched past a limit (the rubber-sheet check, a second guard behind the edge cuts). Grow it by 2–3 px so
  the fill blends in.
- **Keep the move small.** As you drag, the app adds up the hole area. Past about 12% of the photo, the drag
  stops, an edge glow shows the limit, and a note says "Bigger moves would mean inventing too much — try Extend
  for more room". That's Apple's limit too, made visible.

### Stage 3 — fill only the holes

This is the stage that matters most, and one detail changes the suggested plan.

**Seedream 5.5 on Astria takes no mask.** The app's own code says so (`AIExtend.swift`: the partner edit models
"take no mask"). Only the **Flux** tune takes `mask_image`, and the iPhone's **Extend with AI** already uses
exactly that: white where new picture goes, black over what's kept (`AIService.generateOutpaint`). So:

- **Fill A, the default: Flux masked fill on Astria.** The same request as Extend with AI, which both apps
  already know how to send: the rendered view, the hole mask, and a short prompt. Optionally the prompt says
  what's at the hole's depth ("background wall", "sky"), read from the depth map.
- **Fill B: Seedream, then pasted back.** Send Seedream the rendered view with the holes shown plainly and an
  instruction ("fill in the empty areas to match the scene; change nothing else"). Keep **only** the hole pixels
  from its answer, blended across the grown border. This takes Seedream's better picture quality while making
  sure it can't alter anything else.
- **Fill C: on the device, for small holes.** The Mac already has PatchMatch completion (`mac/inpaint.py`, used
  by Remove Objects…). Thin slivers at depth edges, which are most of a small move's holes, fill well that way,
  offline and free. The iPhone would need that code ported to Swift (later).
- **The original pixels are never redrawn.** Whatever fills the holes, the saved picture is the rendered view
  with only the masked pixels replaced. A check compares the kept pixels with the warp and refuses to save if
  anything else changed.
- **Matching light and grain:**
  - Before blending, the fill is shifted to the mean and spread of colour in a ring around each hole.
  - The photo's own noise is measured and laid over the fill. The Mac has this already (`photo_restore.add_grain`,
    tuned on real phone photos). A filled area that's smoother than the photo around it is the giveaway.

### Saving

- **Save as New** "name (reframed)", tagged "reframed", through each app's existing save path:
  - **Mac:** `batch_crop.encode_like` + `write_beside`, so HEIC stays HEIC and EXIF, GPS, dates and tags are kept.
  - **iPhone:** the photo editor's own save, through `DriveWriter`.
- **HDR:** on the Mac, the gain map goes through the same mesh warp as the picture (`gain=function`, the rule
  for anything that moves pixels). Its holes take the nearest kept value.
- **Recording what was done:** the move (yaw, pitch, shift) goes in the file's metadata, and an "AI-generated"
  note is added when a cloud fill was used, as both apps already do for AI results.

---

## 3. Where it goes in each app

- **iPhone — the photo editor, a Reframe tool:**
  - Drag to move the viewpoint, pinch to step closer or back. Holes show as a checker pattern during the drag.
  - **Fill** (offers Astria Flux or Seedream), then Save.
  - The live preview needs only the on-device depth and Metal. The cloud is asked once, at Fill.
- **Mac — Edit ▸ Reframe… (and in the photo editor):** the same drag on the canvas, arrow keys for fine moves,
  and a Holes overlay switch. Fill offers **On This Mac** (PatchMatch, small holes) or **Astria**
  (Flux / Seedream). Save as New.
- **Both:** a reset button, and a "how far" meter showing the hole budget filling up.

---

## 4. Hard parts, and what to do about each

| Problem | What to do |
|---|---|
| Hair, fingers, glass: depth is soft at edges | Snap edges to Vision's person/subject mask; widen the cut there; let the fill redraw the edge band |
| Faces bend on bigger moves | Cap the move by hole area. Optionally treat a detected face as one rigid piece (one depth for the whole face), so it shifts but doesn't warp |
| The fill doesn't match | Colour matched to the hole's surroundings; the photo's own grain laid over it; send the fill a crop around the hole at good resolution, not the whole photo shrunk |
| Depth is relative, not metric | Use the photo's own depth when present; else the field of view from EXIF; keep moves small so scale errors don't show |
| Cost and privacy | Preview and depth stay on the device; only Fill goes to the cloud, and only when chosen, as with Edit and Extend with AI now |

---

## 5. Bigger moves later

For moves beyond about 12% holes, the suggestion is right: a camera-conditioned video or multi-view diffusion
model that draws the new view outright, or a splat model (SHARP, InfiniSplat) followed by a fill. These are much
slower, change pixels outside the holes, and run only on a GPU in the cloud or on a big Mac. They're worth it
only once the small-move version is good. On the Mac, InfiniSplat could run in its own environment the way mflux
does for the AI models (§6ai), if its licence allows.

---

## 6. Order to build

1. **Mac prototype (M–L), testable here:**
   - Depth Anything V2 Small (ONNX, downloaded on first use, SHA-checked like the face models)
   - The photo's own depth when present
   - The numpy mesh warp, the hole mask and the hole budget
   - The PatchMatch fill for small holes
   - Save as New
   - Measured on a set of real photos: hole area per degree of move, edge artefacts, and the kept pixels
     confirmed exactly unchanged.
2. **Mac fills from the cloud (S):** Astria Flux with a mask, through `Client._send` like everything else on
   Astria, plus the Seedream fill pasted back over the holes only.
3. **iPhone (L):**
   - Core ML depth (Apple's conversion, downloaded on first use rather than bundled, about 50 MB)
   - The photo's own depth first
   - The Metal mesh preview in the photo editor
   - Fill through the existing `generateOutpaint`
   - Needs a device to tune. None of the Swift can be compiled here.
4. **Later:** a Swift port of PatchMatch for offline fills on the iPhone; SHARP or InfiniSplat on the Mac for
   bigger moves.

---

## Sources

- [MacRumors: Apple to bring AI reframing and editing tools to Photos](https://www.macrumors.com/2026/06/08/apple-ai-reframing-and-editing-tools-in-photos/)
- [PhotoWorkout: Apple Photos can now reframe a shot after you took it](https://www.photoworkout.com/apple-photos-ai-reframe-extend/)
- [iDownloadBlog: How to change the camera angle of existing photos in iOS 27](https://www.idownloadblog.com/2026/08/26/reframe-photo-ios-mac/)
- [iDropNews: iOS 27's new Reframe feature](https://www.idropnews.com/ios-27/ios-27-reframe-photos-ai-beta/264094/)
- [Beebom: How to use Reframe in the Photos app](https://gadgets.beebom.com/guides/how-to-use-reframe-in-photos-app-on-iphone)
- [BGR: New features in the iOS 27 Photos app](https://www.bgr.com/2263939/ios-27-photos-app-new-features/)
- [Yahoo Tech: Apple's iOS 27 photo editing tools](https://tech.yahoo.com/ai/apple-intelligence/articles/apple-added-suite-photo-editing-041500407.html)
- [iPhoneLife: How to use Spatial Reframing](https://www.iphonelife.com/content/how-to-use-spatial-reframing-to-fix-photo-composition)
- [findskill.ai: What is Spatial Reframing?](https://findskill.ai/learn/spatial-reframing/)
- [InfiniSplat (arXiv 2608.02437)](https://arxiv.org/abs/2608.02437) · [model page](https://huggingface.co/PLUS-WAVE/InfiniSplat)
- [Apple ml-sharp](https://github.com/apple/ml-sharp) · [apple/Sharp model](https://huggingface.co/apple/Sharp) · [Sharp Core ML port](https://huggingface.co/pearsonkyle/Sharp-coreml/blob/main/README.md) · [9to5Mac on SHARP](https://9to5mac.com/2025/12/17/apple-sharp-ai-model-turns-2d-photos-into-3d-views/)
- [Apple Core ML Depth Anything V2 Small](https://huggingface.co/apple/coreml-depth-anything-v2-small) · [Depth Anything V2 licences (Roboflow)](https://roboflow.com/model-licenses/depth-anything-v2)
- [MetalSplatter](https://github.com/scier/MetalSplatter) · [gsplat-mps (AGPL)](https://github.com/iffyloop/gsplat-mps)
