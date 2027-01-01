# Videoza: what slows it down, what iOS allows, and what was built (Jan 1, 2027)

Research behind the changes of Jan 1, 2027 (`docs/videoza.md` §6, §6b): Apple's documentation, WWDC sessions
and developer-forum answers on the four things asked for, a reading of Videoza's own render and export code, and
a list of what else was found. Where a fact could not be confirmed it says so. Nothing here has been measured on
a device — Videoza has never run on one.

## 1. Why the preview lagged behind a slider

**Found in the code (the main cause).** Every change to the document — each step of a slider, each move of a
finger on a sticker — called `rebuildPreview()`, which waited 120 ms, rebuilt the whole `AVMutableComposition`
and gave the player a *new item*, then sought back to the playhead. A drag was a string of reloads.

**Found in the code (the second cause).** The body and face warp read the frame back from the graphics chip,
drew some 3,200 triangles with Core Graphics on the processor and sent the result up again; the person's outline
was read back separately; and Vision's three lookers (body, face, person) were each handed the frame's whole
recipe and drew it for themselves.

**What Apple documents.**
- To have a paused frame drawn again, "you must set a new instance of AVVideoComposition to the player's current
  player item" — [QA1966](https://developer.apple.com/library/archive/qa/qa1966/_index.html).
- Developers report that doing so on every slider tick overloads the player, so it needs throttling
  ([forum 698204](https://developer.apple.com/forums/thread/698204)), and one found it did not redraw at all
  ([forum 675777](https://developer.apple.com/forums/thread/675777)) — hence the self-check in
  `VEPlayback.redraw`.
- Create one `CIContext`, with intermediates uncached for video, and use Metal kernels
  ([WWDC20 10008](https://developer.apple.com/videos/play/wwdc2020/10008/)).

**Built:** `VZLive` + `redraw()` (no rebuild for a look), the cancel epoch, shared contexts, the warp on the chip
behind a self-test, one small drawing for Vision.

**Not built:** drawing the paused frame directly into a Metal view from a kept source frame
(`AVPlayerItemVideoOutput` → `CIImage` → `MTKView`). It would be the fastest of all and is how Apple shows
filtered video being displayed, but it is a second display path to keep in step with the player's, and not worth
building before the simpler one has been seen on a device.

## 2. Zooming the preview

Nothing to research: it is a transform on the preview's own view. The one design point is who owns a pinch —
with a clip selected it already resizes the clip — answered with a magnifier button that hands the gestures to
the view.

## 3. Export: leaving the app

**What iOS does when an app leaves the front.**
- Metal work is refused: a command buffer committed in the background fails with
  `MTLCommandBufferError.notPermitted`, and that stops a Metal-backed `CIContext` too —
  [Preparing your Metal app to run in the background](https://developer.apple.com/documentation/metal/preparing-your-metal-app-to-run-in-the-background).
- The writer fails with `AVFoundationErrorDomain −11847` "Operation Interrupted". An Apple media engineer:
  "This is expected behavior. The asset writer must give up encoding resources when your app goes into the
  background, and there is no way to reliably pick up where you left off" —
  [forum 672056](https://developer.apple.com/forums/thread/672056).
- `beginBackgroundTask` buys time only; it lifts neither restriction.

**The new API (iOS 26): `BGContinuedProcessingTask`.**
- Request with `BGContinuedProcessingTaskRequest(identifier:title:subtitle:)`; the identifier must start with the
  bundle id and a wildcard entry is allowed in `BGTaskSchedulerPermittedIdentifiers`; it must be submitted from
  the foreground after a person's action; the handler may be registered at the time of use; a task that reports no
  progress is expired; user cancel and system expiry both arrive through `expirationHandler` and can't be told
  apart — [Apple's article](https://developer.apple.com/documentation/backgroundtasks/performing-long-running-tasks-on-ios-and-ipados),
  [WWDC25 227](https://developer.apple.com/videos/play/wwdc2025/227/),
  [forum 805088](https://developer.apple.com/forums/thread/805088).
- The graphics chip in the background needs `requiredResources = .gpu`, offered only where
  `BGTaskScheduler.supportedResources` contains it, and the entitlement
  `com.apple.developer.background-tasks.continued-processing.gpu` —
  [entitlement](https://developer.apple.com/documentation/bundleresources/entitlements/com.apple.developer.background-tasks.continued-processing.gpu).
  Apple publishes no device list ([forum 794072](https://developer.apple.com/forums/thread/794072)); developers
  report it absent on iPhone 15 Pro, 16 Pro and 16 Pro Max ([forum 816774](https://developer.apple.com/forums/thread/816774)).

**So:** on an iPhone an export cannot be made to run on in the background, with or without the new API. What can
be done is to make leaving harmless — hold at a frame, keep what is made, carry on — and that is what was built
(stretches, `VEExportGate`, the join). The continued-processing task is asked for where the chip is offered.

*Not confirmed:* whether `UIBackgroundModes` needs `processing` for a continued task (it has been added; it is
harmless if not needed); whether the hardware encoder works under a continued task without the chip; how long a
task may go without progress.

## 4. Export: speed

| Idea | Source | Done? |
|---|---|---|
| Warp on the chip instead of the processor | own code | Yes |
| One small drawing for Vision instead of three full ones; keep the segmentation request between frames | own code | Yes |
| One `CIContext` for the app | WWDC20 10008 | Yes |
| Don't "optimise for network use" (a second write of the whole file) | own code | Yes |
| Render straight into 4:2:0 (10-bit for HDR) instead of RGBA | [WWDC20 10009](https://developer.apple.com/videos/play/wwdc2020/10009/) recommends 10-bit biplanar buffers for an HDR compositor | **No** — a wrong matrix tag shifts every colour of every export, and only a device shows it |
| `CIRenderDestination` + `startTask`, so the chip finishes a frame while the next is prepared | WWDC20 10008 | **No** — a frame handed on before it is finished is a torn frame |
| `kVTCompressionPropertyKey_PrioritizeEncodingSpeedOverQuality` | [Apple](https://developer.apple.com/documentation/videotoolbox/kvtcompressionpropertykey_prioritizeencodingspeedoverquality); third-party reports of ~1.5× for HEVC | **No** — an unsupported key in `AVVideoCompressionPropertiesKey` raises an exception that ends the app ([forum 734885](https://developer.apple.com/forums/thread/734885)), and nothing documents a check for it |
| Passthrough for stretches of the timeline that nothing changes | [passthroughTrackID](https://developer.apple.com/documentation/avfoundation/avvideocompositioninstructionprotocol/passthroughtrackid) | No — rare in an editor whose point is changing the picture; worth it later for trim-only jobs |
| `kVTCompressionPropertyKey_RealTime = false` | Apple: it *permits* slower-than-real-time, it is not a speed-up | No |

The three marked **No** for risk are the next things to try once the app runs: each is a few lines, and each
needs a device and a careful look at the result.

## 5. Stickers and text on HDR video

- An HDR compositor should declare HLG / BT.2020 on the composition and work in a linear extended-range space
  ([WWDC20 10009](https://developer.apple.com/videos/play/wwdc2020/10009/)) — Videoza does.
- Where standard-range white lands in that space is **not consistently documented**: "HLG is decoded to the 0.0 to
  12.0 EDR range" ([WWDC21 10161](https://developer.apple.com/videos/play/wwdc2021/10161/)) puts it at HLG signal
  0.5; an Apple engineer in 2025: "HLG sets reference white at the 75% code value which makes the max HLG code
  decode to 4.96" ([forum 772917](https://developer.apple.com/forums/thread/772917)).
- The fault is reported by others with no answer — "white becomes grey" for overlays on HLG output
  ([forum 772904](https://developer.apple.com/forums/thread/772904)) — and is known from Final Cut's titles.
- ITU-R BT.2408 puts graphics white at HLG 75 % (203 nits on a 1000-nit display).

**Built:** the level of HLG reference white in the compositor's own working space is *measured* at run time and
standard-range pictures are raised by it; a setting gives Brighter or Off. If the measurement returns 1.0 the
first reading of Apple's scale was wrong for this path and nothing is changed — in which case the fault lies
elsewhere and needs a device to find.

Apple's own advice is that standard-range content shouldn't be *stretched* into HDR (WWDC21 10161). Raising it to
reference white isn't that: it puts white where white is, and adds no highlights.

## 6. What else was found, and what was done

| Found | Done |
|---|---|
| A sticker or a clip moved on the canvas rebuilt the player on every step | Fixed by `VZLive` |
| Photos and colour backgrounds in an HDR project were dim for the same reason as stickers | Raised too |
| A shaping slider that finds no face or body did nothing and said nothing | A line under the sliders says so (`VZFoundNote`) |
| No way to judge a retouch against the clip as shot | Compare, held, in retouch panels |
| The export's time-left guess counted time spent paused | Left out |
| An export ended by a background-time expiry posted "interrupted" and was lost | Replaced by hold and carry on |
| Vision analyses every frame of a 60 fps export | Not changed: halving it would lag the outline a frame behind the person |
| One face and one body per frame; no way to choose whose | Not changed — a design question (a person picker), in `videoza-ux-research.md` |
| An export can't be sent to the background *within* the app (the sheet stays up) | Not changed — it competes with the preview for the chip; worth doing with a progress pill once exports are seen to be fast |
