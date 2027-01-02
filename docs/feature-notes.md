# Photo Browser — Feature & Change Notes

In-depth notes on the features and non-obvious engineering decisions layered onto the app,
written for a future Claude (or human) who needs to understand *why* the code is shaped the
way it is — not just what it does. Read this alongside `CLAUDE.md` (architecture + hard-won
constraints) and `docs/photo-editor-capabilities.md` (the photo editor).

Each section names the **key files/symbols** and the **reasoning**, and calls out the
gotchas that were discovered the painful way, so they aren't relearned.

---

## 1. Cloud AI (Astria) — Edit / Create / Extend / Tunes

The app has an opt-in cloud AI feature set backed by **astria.ai**. Everything is gated on
the user's API key (Settings); with no key the app is fully offline. All networking/parsing
is `nonisolated` and off the main actor.

### 1.1 Core file: `AIExtend.swift`

`enum AIExtend` is the whole Astria client + config. Key pieces:

- **`AIModel`** (`seedream5Pro`, `seedream5Lite`, `seedream45`, `nanoBanana21`, `nanoBanana2`, `flux`):
  - `partnerModels` = the five closed gallery models. Used in Settings (default-model picker,
    tune-id overrides) which must **exclude Flux** (Flux has its own "Flux (extend)" tune field).
  - `composesLoRA` is true only for `.flux` — Flux is the only base that can run a user LoRA
    composed into the prompt via `<lora:id:weight>`.
  - `tuneID(for:)` maps a model to its Astria gallery tune id (editable in Settings; Flux
    shares the single editable Flux tune). Fallbacks: 5.0 Pro 5236038, **5.0 Lite 4160332**
    (from its public gallery URL), **4.5 3691308** (the id the app shipped with before 4.5 was
    dropped — now back), **Nano Banana 2.1 4180298, Nano Banana 2 5850983**. "Nano Banana Pro"
    stays removed. (Oct 2026: Astria upgraded gallery tune 4180298 — until then this app's "Nano
    Banana 2" — to **2.1 in place** and gave the "Nano Banana 2.0" card its own id, 5850983.
    `tuneID(for:)` clears a stored "Nano Banana 2" override that still names 4180298, once, so it
    doesn't silently run 2.1; 2.1 supports the 1K/2K/4K `resolution` tiers like the others.)
  - **`maxReferenceImages`**: 14 for Seedream 4.5 / 5.0 Lite / Nano Banana 2 / 2.1 (2.1's limit per
    Astria's launch banner), 10 for Seedream 5.0 Pro, 0 for Flux.
  - **`fixedResolution`**: Seedream 5.0 Pro → `.k2` (2K is the most Astria supports for it), else
    nil. Edit and Create pin the Resolution picker to it (disabled, with a footer) whenever that
    model is selected and send it regardless of what the picker last held. **How references actually work on Astria (verified against
    docs.astria.ai and Astria's own CLI, astria-claude-skills `bin/astria --reference`):** image
    prompts take *no* raw reference images — `prompt[image_references][]` is video-only and image
    prompts fail with "video_first_frame, video_last_frame, audio_reference and image_references
    can only be used with a video prompt" (field-confirmed); `prompt[input_images][]` doesn't
    exist. A reference is an instant **faceid tune**: `POST /tunes` with `tune[model_type]=faceid`,
    `tune[base_tune_id]=<generating model>`, `tune[name]=image`, `tune[images][]=<jpeg>`, then
    `<faceid:ID:1> image` at the start of the prompt text. `AIExtend.referenceMentions` does this,
    caching `base|path|mtime|size → id|name` (`photoBrowser.astriaReferenceTunes`) so a photo is
    turned into a tune once per model; waits ≤ 2 min if `trained_at` isn't set; a reference that
    can't be made is left out with a note on the results screen (never fails the job); a rejected
    prompt that reused cached tunes forgets them. Reference tunes are titled
    `AIExtend.referenceTitlePrefix` ("Photo Browser reference · …") and filtered out of
    `Library.loadAITunes`, so they never show in the tune pickers.
  - **Reference picker UI** (`AIGenerators.swift`): `ReferenceImagesPicker` (a mini folder
    browser: opens in the folder the sheet came from, lists subfolders above the photo grid, an
    Up bar climbs to the drive's top, so references come from **any folder on the drive**; photos
    numbered in pick order across folders, capped at the model's limit; the Edit flow excludes its
    source photo), `ReferenceImagesStrip` (chosen thumbnails with ✕) and
    `ReferenceThumb`. Both Create and Edit show a "References" section under Model & Tunes;
    switching to a model with a smaller limit keeps the first N. `RunSettings.referencePaths`
    remembers them (missing files dropped on restore). `Library.encodeReferences` JPEG-encodes
    them off-main (≤ 2048 px, 4 at a time) and `startAIEdit`/`startAICreate` pass them to
    `generate(referenceImages:)`. `TuneBaseModel` offers the two new Seedreams as FaceID bases.

- **`OutputResolution`** (`k1`/`k2`/`k4` → "1K"/"2K"/"4K"): sent as Astria's
  `prompt[resolution]` **size tier**. This is the documented way to actually reach 4K on the
  newer models. IMPORTANT: `prompt[resolution]` is **only accepted by the newer partner
  models**; any **Flux** base rejects it with a validation error. See resolution gating below.

- **`OutputAspect`** (`original`/`square`/`portrait`/`story`): sent as `prompt[aspect_ratio]`.
  `.original` → nil → `generate` derives the nearest supported ratio from the (upright) source
  dimensions. Astria's tunes reject the literal `"auto"` and default a blank value to
  landscape, so we always send a concrete ratio.

- **Two dedicated URLSessions** (perf): `apiSession` (small/timely calls) and
  `downloadSession` (result-image fetches, `networkServiceType = .background` so it yields to
  interactive traffic). Both cap `httpMaximumConnectionsPerHost`. This replaced
  `URLSession.shared`, which made the UI hitch while several edits generated at once.

### 1.2 Generation: `generate(...)`, `resolveGeneration(...)`, `Generation`

- **`generate(tune:token:prompt:imageData:count:width:height:aspect:resolutionTier:onPrompt:)`**
  is the unified img2img (Edit; `imageData` present) / text2img (Create; `imageData` nil) call.
  It POSTs a multipart prompt to `/tunes/{tune}/prompts`, then `poll`s the prompt id until its
  `images` array is populated, then downloads via `downloadPromptImages` (concurrent
  `withTaskGroup`, `downloadSession`, 2xx-only bodies).
  - Token/trigger injection: `token` is the **full trigger phrase** (e.g. `ohwx woman`), and
    `generate` prepends it when the prompt doesn't already contain its first word. See 1.4.
  - `resolutionTier` is only sent when non-nil (resolution gating, see 1.4).

- **`resolveGeneration(model:tunes:)`** turns the picked model + selected tunes (0…`maxTunes`,
  `maxTunes = 10`) into a `Generation { tuneID; promptPrefix; token; label; supportsResolution }`:
  - **No tune** → the model's own gallery tune; `supportsResolution = (model != .flux)`.
  - **One tune** (`resolveSingle`): Flux → `<lora:id:1>` prefix on the Flux base,
    `supportsResolution = false`; a partner model → POST to the tune's own id,
    `supportsResolution = !tune.isFluxLoRA`.
  - **Multiple tunes** → *stacked*: Flux → several `<lora:id:1>` tags + each subject's trigger
    phrase, on the Flux base; a partner model → several `<faceid:id:1>` tags on the partner
    gallery model.
  - `Generation.supportsResolution` is threaded to `startAIEdit`/`startAICreate` so the tier is
    omitted (`resolutionTier: nil`) whenever the effective base is Flux.

### 1.3 Tunes (the account's own fine-tunes)

- **`AstriaTune`** (Identifiable/Sendable/Hashable): `id, title, name (class), branch,
  modelType, token, ready, baseTuneID`. `isFluxLoRA` = `branch == "flux1"`. `triggerPhrase`
  = `"<token> <class>"` (nil for FaceID tunes, which have no token). `baseTuneID` is parsed
  from Astria's `base_tune_id` and used for compatibility matching.
- **`listTunes`** — keyset pagination over `/tunes`. Cached ~2 min in `Library.loadAITunes`.
- **`tunes(_:compatibleWith:)`** — the picker only offers tunes that can run on the chosen
  model: Flux shows `flux1` LoRAs; a partner model shows tunes trained on it (matched by
  `baseTuneID`, else any non-Flux tune). This prevents building an impossible pair (a Flux LoRA
  can't run on Seedream/Nano and vice-versa), which otherwise produced a cryptic Astria error.

### 1.4 Two Astria constraints that caused real bugs

- **Trigger phrase must be `"<token> <class>"`.** When you POST to a LoRA/PTI tune (or compose
  it), Astria rejects the prompt unless it contains e.g. `ohwx woman`. We inject the full
  phrase from `tune.triggerPhrase`, testing membership on the first word so we don't duplicate
  it if the user typed the subject. (Symptom fixed: `{"text":["must include \`ohwx woman\`"]}`.)
- **`prompt[resolution]` is Flux-incompatible.** Any Flux base returns a validation error listing
  the models that support it. `resolveGeneration.supportsResolution` gates it off for Flux.
  (Symptom fixed: `{"resolution":["only supported for … Seedream 5.0 Pro …"]}`.)

### 1.5 Creating tunes: `CreateTuneView.swift`, `TuneBaseModel`, `startCreateTune`, `createTune`

- **`TuneBaseModel`** (in `AIGenerators.swift`): `nanoBanana21, nanoBanana2, seedream5Pro, seedream5Lite, seedream45, flux, sdxl, sd15`.
  - `branch`: `flux1`/`sdxl1`/`sd15`, or **nil** for partner models (branch inherited from the
    base gallery tune).
  - `baseTuneID`: Flux → `trainingBaseTune`; partner → `tuneID(for:)`; SDXL/SD1.5 → nil.
  - `modelType`: partner → **`faceid`**, else `lora`.
  - `usesToken` = `modelType != "faceid"`. FaceID has **no subject token**.
  - `minPhotos`: **FaceID → 3, LoRA/PTI → 4** (the Train button's minimum is base-aware).
- **`createTune`** sends `tune[model_type]`, `tune[branch]` (only if non-nil), `tune[base_tune_id]`,
  and `tune[token]` **only when `modelType != "faceid"`** (FaceID rejects a token —
  `{"token":["not allowed for FaceID"]}`).

### 1.6 Critical conceptual point (documented for the user, must persist)

- Partner models (Seedream 5.0 Pro, Nano Banana 2 / 2.1) are **closed** models. You **cannot** LoRA-
  train them; the only personalization is **FaceID**, which is embedding-based and uses only
  ~3 reference faces regardless of how many you upload. To train on *all* of many photos you
  must use a **Flux LoRA** (or SDXL/SD1.5). This is why `TuneBaseModel.note` and
  `CreateTuneView`'s footer spell out the FaceID-vs-LoRA tradeoff, and why `minPhotos` differs.
- A **Flux LoRA cannot be applied to a Seedream/Nano generation** — different architectures.
  Multi-tune stacking composes `<lora:>` (Flux) or `<faceid:>` (partner) *within one family*.

### 1.7 Multi-tune selection UI: `AIGenerators.swift`

- **`AIModelTunePicker`** — a Model menu picker + a **`NavigationLink` to `TuneMultiSelectView`**
  (a checklist of the compatible tunes, cap `AIExtend.maxTunes = 10`, showing layering order).
  Switching model drops now-incompatible selections.

### 1.8 The two flows: `AICreateView.swift`, `AIEditView.swift`

Both pre-fill from remembered `RunSettings` (per flow), show the model/tune picker + a
`comboNote`, resolution/aspect/count, the **Reusable Prompts** section (1.11), and a prompt
history. On generate they save `RunSettings`, call `resolveGeneration`, then
`library.startAICreate`/`startAIEdit`.

- **`RunSettings`** (in `AIExtend.swift`): `prompt, model, tuneIDs:[Int], resolution, aspect,
  count`. Custom **lenient `Codable`** — tolerates older blobs (a single `tuneID`, or missing
  keys) so the rest of the remembered settings survive an upgrade. Persisted under
  `photoBrowser.aiRun.create` / `.edit`.
- **One-shot restore fix (important):** `.task` restores `selectedTunes` from `pendingTuneIDs`
  **then clears `pendingTuneIDs`**. Without clearing, `.task` re-runs when returning from the
  tune picker and re-restored the old selection — which made "set to No Tunes" impossible.

### 1.9 Background jobs, durability, results: `Library.swift`, `AIResultsView.swift`

- `startAIEdit` / `startAICreate` run app-wide behind the activity-pill system
  (`beginActivity`/`setActivity`/`endActivity`, `BackgroundTaskHolder`), plus an
  `AIProgressActivity` live activity and completion notification. `beginAIJob` marks the job
  live in `activeAIJobIDs`; `deliverAIResult` is the single completion path for both flows.
- **Durability:** the moment Astria accepts a prompt, `onPrompt` (built by `pendingRecorder`)
  persists a `PendingAstriaJob` (jobID, promptID, tune, paths, prompt, model, startedAt, plus
  `count`, `isCreate`, `attempts` — optional, so older records still decode) to
  `photoBrowser.pendingAstria`. **Both** Edit and Create are recorded (Create used not to be —
  a Create job killed mid-generation was simply lost).
- **Recovery — `resumePendingAIEdits()`** re-polls each record and saves the images straight into
  the "AI" folder (there's no review session to hand them to after a relaunch), then posts the
  ready alert (tap → that folder). Like a kept result, each saved image is marked AI-generated (model
  + prompt) and an edit's images get the original photo's tags (Oct 26 — before, recovered images had
  neither). It runs at **launch, on every return to the foreground, on a
  notification tap, and once ~1 min after an in-process failure** — the old launch-only pass left
  a job stranded until the next cold start whenever the app was merely suspended. It skips jobs
  in `activeAIJobIDs` (live in this process) and `recoveringAIJobIDs` (a pass already running),
  so nothing is ever double-polled or double-saved.
- **Recovery is quiet and bounded** (the "it keeps retrying hours later and the pop-up is
  annoying" fix). The only thing a pass may announce is success. Every other outcome — prompt not
  done, offline, drive unplugged, Astria failed the prompt, job abandoned — is **silent**: no
  alert, no `activityResults` pop-up. Limits, all in `Library`: a pass per job at most every
  `aiRecoveryCooldown` (10 min; `lastAttemptAt` on the record), **every pass counts** toward
  `maxAIRecoveryAttempts` (4) — including "images arrived but couldn't be written", which before
  retried every 2 min for 6 h with an alert each time — each pass polls at most
  `aiRecoveryPollTicks` (30 ≈ 90 s; `resumePrompt(maxTicks:)`) instead of 25 min, a job older than
  `maxAIJobAge` (2 h) is dropped unexamined, a job whose folder isn't reachable (drive away) is
  skipped without spending a pass or showing a pill, and **a pass never schedules another pass**.
  The attempt is counted *before* the poll so a kill mid-pass still counts. Settings → "AI jobs in
  progress" shows `pendingAIJobCount` with **Stop Waiting for Them** (`cancelPendingAIJobs`): the
  user's off switch. Nothing is lost by dropping a job — whatever Astria made is in the account and
  in the Astria.ai Browser.
- **Failure semantics** (`AIExtend.AIError`): `.timedOut` / `.network` mean "our wait ended,
  Astria may still deliver" → the record is **kept** and recovery takes over (the user is told the
  images will land in the "AI" folder, not "failed"). `.generationFailed` (Astria reported the
  prompt failed, e.g. moderation) and `.server` (request rejected) are terminal → record dropped.
- **Presentation — `ModalPresenter.swift`:** results (and the creator reopened after review) are
  presented with UIKit on the **top-most** view controller, not via a `.sheet` on `ContentView`.
  A root-view sheet silently failed to appear whenever the viewer's full-screen cover (or any
  modal) was up — exactly when most edits are started and finish — which stranded finished images
  in memory. The presenter retries on a short timer while the top controller is mid-transition or
  is an alert, so a presentation is delayed, never dropped. `ContentView` no longer observes an
  `aiResultPresentation`/`aiCreatorReopen`; the viewer no longer tears itself down for results.
- **`AIResultsView`** — Keep/Delete review of each result. `AISaveTarget` is `.edit(original:)`
  (saves into an "AI" subfolder beside the source, inheriting EXIF/date) or `.create(folder:)`.
  Results are **decoded downsampled OFF the main thread** via ImageIO (`downsample`,
  `maxPixel 1400`) so reviewing a batch of up to-4K images doesn't hitch; the full-res `Data`
  is still what gets saved. An optional `note` ("Astria returned 3 of 4 images") is shown when a
  batch came back short. After finishing, `reopenCreator(after:)` reopens the creator with the
  same settings.
- Upload encodes (`uploadJPEG`) run at **`.utility`** priority (CPU-heavy tone-map/JPEG must
  yield to scrolling when several edits run at once).

### 1.9a The Astria request path (speed + consistency): `AIExtend.swift`

Every item here was a real symptom ("no results", "partial results"):

- **`createPrompt`** — the prompt POST retries **safe** transient failures (429/5xx/52x, or a
  connection that never got established: `isPreSendFailure`) with backoff + jitter honouring
  `Retry-After`. An **ambiguous** failure (timeout / connection lost after the upload may have
  landed) is reconciled via `findRecentPrompt` — list the tune's newest prompts, adopt the one
  with our exact text created since we started — so a prompt Astria created but whose response
  we never saw is still polled instead of orphaned. Only a definitive "not found" allows a
  re-POST; a listing failure returns `.network` rather than risk a duplicate (billed) prompt.
- **Progressive `images`.** Astria fills a prompt's `images` array **one at a time**; the old
  "first non-empty array wins" returned partial batches. `downloadPromptImages` waits for
  `expected` (`num_images` — from the request, or the prompt itself on recovery) and only accepts
  fewer once the list has stopped growing for `stableTicks` (20) polls.
- **Downloads start the moment each URL appears** (a task group fed from inside the poll loop),
  overlapping fetches with the rest of the generation. Each download **retries** (3×) and is
  validated with ImageIO (`downloadImage`) — an error page or a fetch truncated by suspension is
  never saved as a "result".
- **Poll budget is counted in polls, not wall-clock** (`maxTicks` 320 at an adaptive 2s→4s→6s
  cadence ≈ 25 min active), so a suspended app resumes where it left off instead of "timing out"
  on return. The old cap (130 × 3 s ≈ 6.5 min) was routinely exceeded by Seedream 5.0 Pro at 4K.
- A prompt-level `error` from Astria (with no images) → `.generationFailed(message)`.
- Both sessions cap `timeoutIntervalForResource`: with `waitsForConnectivity` on, a request made
  while offline otherwise waits up to the default *week* for connectivity, pinning a job.
- `heartbeat(ready, expected)` fires every poll tick → the pill shows "2 of 4 images ready —
  downloading…" and the fallback alert is re-armed (see 1.10).

### 1.10 Completion notifications: `AILiveActivity.swift`

- `AINotifications` installs a retained `ForegroundPresenter` (`UNUserNotificationCenterDelegate`)
  **at launch** so alerts appear even while the app is foregrounded, and requests authorization
  at launch. Tapping an alert routes `(jobID, folderPath)` via `tapHandler` → `presentAIResult`:
  a job still in memory reopens its results; otherwise (relaunch, or still pending) it navigates to
  the folder's "AI" subfolder and kicks a recovery pass — previously an unknown id did nothing,
  which read as "the notification is broken". A tap that *launched* the app arrives before the
  handler is installed and is held in `pendingTap` until it is.
- **Suspended-app reminder (opt-in):** a local alert can only be *posted* while the app runs,
  so a job finishing after iOS suspends the app never notified until reopen. `armFallback` schedules
  a **time-triggered** notification (delivered even while suspended). It is a **dead-man's
  switch**: `heartbeat()` re-arms it (~150 s ahead, throttled to every 30 s) on every poll tick, so
  while the process is alive and polling it never fires; it lands only once the process stopped
  (suspended/killed). Wording: "AI images still in progress — the app was paused… open it to
  finish"; `finish()` cancels it (`notify: false` cancels without posting).
  **It nagged** (a reminder on every app switch, for days) because recovery passes armed it too and
  nothing capped it per job, so now: it is **off by default** (Settings → "Remind me if the app is
  paused mid-generation", `AINotifications.pauseRemindersEnabled`); only a job started in this
  session arms it — `resumePendingAIEdits` never does; it fires **at most once per job**
  (`reminderAlreadyFired`: the scheduled due time is persisted and, once past, the job is done
  reminding); stale scheduled reminders are removed at launch (`clearStaleReminders`); and a job
  older than `maxAIJobAge` (2 h) is dropped as stuck instead of being re-polled for 48 h. (True
  "server pushed the instant it's done" delivery would need a push server or a BackgroundTasks
  capability — not added.)

### 1.9b Results survive the review — record lifetime

The recovery record is **not** dropped when the images arrive; it stays until the review sheet
finishes (`AIResultsView.finish` → `Library.aiReviewFinished`). The job also stays in
`activeAIJobIDs` and `aiJobsUnderReview` meanwhile, so a foreground recovery pass never re-saves
what's on screen and a notification tap never stacks a second sheet. If the process is killed with
results on screen (or before they were shown), the next pass re-fetches them from Astria and saves
them to the "AI" folder. `downloadPromptImages` also runs a **second sweep** for any image the first
pass lost, against URLs re-read from the prompt (result URLs are signed and can expire).

### 1.12 Astria.ai Browser — `AstriaBrowserView.swift`

> **Videos too, since Jan 2, 2027** — tiles with a play mark, a player, and a download with Mimic All Metadata /
> Make HDR: §15.11.

Folder menu → **"Astria.ai Browser…"** (full-screen cover, `currentFolder` = the folder it was
opened from). Lists **every** prompt on the account newest first (`AIExtend.listPrompts`: the
cross-tune `/prompts` listing, offset-paginated; if that endpoint fails it's assembled per tune —
gallery models the app uses + the account's tunes — so the browser is never empty because one
endpoint changed), grouped by prompt with model name (`modelName(forTune:tunes:)`), date and text.

- **Thumbnails**: `AstriaImageCache` (all `nonisolated`) — memory `NSCache` + disk
  (Caches/`astriaThumbs`, SHA-256 of the image URL, ≤ 480 px JPEG); full images cached in memory
  by cost. Downloads go through `AIExtend.downloadImage` (retries + ImageIO validation). The disk
  cache is listed/clearable in Storage.
- **Search**: a `.searchable` field (always shown) filters prompts by free text — every typed word
  must appear in the prompt text or the model/tune name, case-insensitively, in any order
  (`filteredPrompts`); the grid, selection and Save-all follow the filtered set, and a line above
  the grid reports how many prompts/images match.
- **Preview** (`AstriaImagePreview`): full-size decode at ≤ 2200 px off-main, prompt/date/model,
  Copy Prompt, and the two save buttons.
- **Saving**: single (preview / context menu) or **Select** + per-prompt Select All → bottom bar.
  Destination is either **"Save to “<last folder>”"** (one tap; `Library.astriaSaveFolder`,
  persisted under `photoBrowser.astriaBrowser.lastFolder` and set on every save) or **"Save to
  Folder…"** (`FolderPicker`, opened at the remembered folder, else the current folder). Files are
  written **directly into the chosen folder** (`saveGeneratedToFolder(… intoAISubfolder: false)`)
  stamped with the prompt's `created_at` and provenance, marked AI-generated, and remembered in
  `Library.astriaSavedImages` (image URL → path) so the grid badges what's already on the drive.

### 1.13 Photo Browser for Mac's twin — `mac/astria.py`, `mac/ai_window.py` (Nov 3, 2026)

A field-for-field port of the request path above, so both apps send identical prompts: `createPrompt`'s
retries and `findRecentPrompt` reconciliation (the transport raises `PreSend` vs `Ambiguous` — urllib's
`URLError` with a DNS/refused/SSL reason is pre-send, anything after the connection is ambiguous), the
progressive poll (2/4/6 s, 320 ticks, 20 quiet ticks, a second sweep on fresh URLs), downloads validated by
Pillow, `resolveGeneration`'s single/stacked rules, `compatible` tunes, faceid reference tunes cached per
`base|path|mtime|size` (forgotten when a prompt that used them is refused), the model table, 5.0 Pro pinned
to 2K, Flux without `prompt[resolution]`, the nearest supported `aspect_ratio`, and the trigger phrase
prepended after the prefix — so a Flux LoRA prompt reads "ohwx woman <lora:11:1> …" on both.
- **Where things live**: the key in the Keychain (`security add-generic-password -s "Photo Browser for Mac Astria"`;
  off a Mac a 0600 field in the store), everything else in `~/Library/Application Support/Photo Browser for
  Mac/astria.json` (tune overrides, `run_edit`/`run_create`, history + favorites — not shared with the
  iPhone's — reference tunes, saved browser images by URL, the last save folder, pending jobs).
- **Saving** is `_encode` (Pillow): the result made upright (Astria can return an orientation-flagged JPEG),
  the source's EXIF/GPS carried (pointer tags, orientation, sizes and maker notes dropped), the capture date
  forced, `Software` "PhotoBrowser AI — <model>" written as UTF-8 bytes (a `str` gets squeezed to ASCII,
  "AI ? model") and `UserComment` with the prompt; then `_place` — `sc.write_file` (exFAT: in place) under a
  unique name, file dates = capture date. Edit results get the source's tags (`tag_store().carry`).
- **Upload**: Pillow's HEIC decode is the SDR base (no gain map), so the iPhone's HDR soft-clip isn't needed;
  upright, ≤ 2048 (1024 for 1K), JPEG 92.
- **Durability, simplified**: a pending record is written the moment Astria accepts the prompt and dropped
  when the results are saved or discarded, or the error is final. `Jobs.resume` runs once per Photo Browser for Mac
  run (first AI use): jobs < 2 h old, < 4 tries, 30-tick polls, saved straight to the folder, and only a
  save is reported. No notifications — a Mac process isn't suspended mid-job the way iOS's is.
- Not ported: Surprise Me, Extend with AI (Flux outpaint), creating tunes, live activities.

**Nov 11 — several photos, one prompt (Photo Browser for Mac).** "Select 5 photos, prompt 'Remove the bookshelf behind
Johnny' for all 5, send them to Astria and get them back together." Astria has no batch call — an edit is one
prompt with one `input_image` — so a batch is **a job per photo** with the same text, tune and settings:
`RequestWindow` takes a list (`targets`; the form shows the photos and "5 photos × 2 = 10 images"), `generate`
makes the jobs and opens one `BatchResultsWindow` for them. `Jobs._run` now takes a lane first
(`LANES = 4` at once; the rest say "Waiting its turn…") — a 30-photo batch doesn't open 30 uploads. The window
has a section per photo (original, state, its result tiles as they arrive, **Try Again** on a final failure —
a new job in the same place; a recoverable one is left to the recovery), a bar counting photos back, and
**Save All** only once every job is done — "back together" — which runs `save_edit` per photo (its own "AI"
folder, EXIF and tags) and drops each pending note. Each job still writes its own pending note, so a quit
mid-batch is finished by the existing recovery. Reference photos shared by a batch are prepared once
(`_REF_LOCK` round `reference_mentions`: the first job makes the reference tunes, the rest find them
remembered). More than `BATCH_ASK` (20) images asks first. Not on the iPhone yet (its Edit with AI is one
photo at a time). Tested against a stand-in client: five photos, one prompt, ≤ 4 at once, one refused then
tried again, a result left out, nine files saved beside their photos with tags carried.

**Nov 9 — "moderated" in Astria, nothing back in Photo Browser for Mac.** An SFW edit showed "moderated" on Astria while
Photo Browser for Mac waited and got nothing. The two apps' requests are field-for-field the same (fields, model ids,
pinned 2K, upload sizes, prompt composition), so the moderation itself is Astria's or its partner model's
(Seedream is ByteDance's, Nano Banana Google's, each with its own filter, and a run can trip it one time and
not the next). Two things were Photo Browser for Mac's own, both fixed:
- **It couldn't see the refusal.** Astria's API documents no failure field for a prompt (docs.astria.ai: no
  status, no moderation flag); both apps read only `error`, so a prompt stopped some other way was polled for
  ~25 minutes and then reported as "still working". `astria.prompt_failure` (and the iPhone's
  `AIExtend.promptFailure`, the same rule) also takes any value saying moderated / nsfw / flagged / censored /
  blocked, or a true flag so named — never the prompt's own words — and ends the job at once, terminal (not
  recovered later). A job that brings nothing back saves Astria's answer to
  `~/Library/Logs/Photo Browser for Mac/astria-prompt-<id>-<time>.json`, so a new kind of refusal can be read.
- **Its photo wasn't the iPhone's.** Pillow sent the photo's numbers with no colour conversion and no profile
  (Display P3 / Adobe RGB read as sRGB: duller, shifted skin tones), and a transparent PNG's clear pixels as
  black. `upload_jpeg` now does what the iPhone's Core Image encode does: converts from the photo's embedded
  profile to sRGB (perceptual) and tags it sRGB, lays transparency on white, brings 16-bit down properly.

### 1.11 Reusable Prompts, prompt history with hearts, prompting reminder — `AIPromptSections.swift`

The prompt-helper sections are shared views (one file) used by both `AICreateView` and
`AIEditView`, in this order under the prompt box: `PromptingReminderSection`,
`ReusablePromptsSection`, `PromptHistorySection`.

- **Prompting reminder** — one fine-print row (`.caption2`, secondary, lightbulb) right under the
  prompt: "Order: subject → wardrobe → scene → framing (crop and camera position) → camera details
  (natural sensor noise, slight handheld imperfections, subtle HDR). Add imperfection keywords;
  ban beauty filters for realistic, non-plasticky skin." (`PromptingReminderSection.text`).
- `AIExtend.reusablePrompts: [String]` — a shared list surfaced as **"Reusable Prompts"** with
  one-tap **Use** (fills the prompt field) and **Copy** (UIPasteboard). Extend by appending to
  the array; both views update. Currently: the 8-heads-tall full-body portrait, and the
  braided-hair description ("long hair with a soft center part … three-strand braid draped over
  the right shoulder …"). The Use/Copy pair is `PromptActionButtons`: **plain-style buttons with
  explicit capsule padding, centred** — the stock `.borderedProminent` inside a Form row rendered
  Use as a tall, off-centre block.
- **Prompt history with hearts** — `Library.favoriteAIPrompts` (`photoBrowser.aiPromptFavorites`,
  a subset of `aiPromptHistory`; `isFavoriteAIPrompt` / `toggleFavoriteAIPrompt`). Each history
  row has a ♥ button (and Favorite/Unfavorite in its context menu); a segmented **All /
  Favorites** filter at the top of the section shows only hearted prompts. Hearted prompts are
  **never evicted** by the 50-prompt cap (`recordAIPrompt` drops the oldest unhearted ones), a
  re-run under different casing keeps its heart, and "Remove from History" also unhearts.

### 1.11b Surprise Me — `SurprisePrompts.swift`, `SurpriseMeSection`

A section under the prompt box in both Edit and Create: a **mood** picker (Any / Alluring / Sexy,
remembered in `photoBrowser.surpriseMood`) and two buttons. **Surprise Me** fills the prompt with
`SurprisePrompts.random(mood:flow:model:references:)` and calls the screen's normal `generate()`
at once — so the user's references, resolution, aspect, count, model and tunes all apply exactly
as for a typed prompt (the FaceID reference mentions are prepended by `AIExtend` as usual).
**Fill In a Random Prompt** only fills the field.
- **Banks** (all a woman posing for a photo): ~30 subjects (used only for Create with no
  references), ~160 looks tagged alluring / sexy **and by tier** — `clothed` (anything a model
  will take: tight workout sets, bodycon, swimwear, tight jeans, wedding dresses, sundresses,
  pyjamas, tailoring…) or `intimate` (bra-and-brief sets, thongs, slips, lace, sheer layers).
  **`allowsIntimate(model)`** gates the intimate tier to the Seedream family (Flux too): Nano
  Banana (Gemini) refuses underwear / see-through, so its sexy draws stay clothed. Glamour-shoot
  wardrobe only — no nudity and no sexual acts (the app composes these with real people's
  reference photos and FaceID tunes, which is why that line is fixed). ~70 settings, ~60 poses
  (sexy poses only for the sexy mood; alluring poses for both), 30 lights, 20 cameras, 12
  finishes, 12 hair notes, and ~60 hand-written **signature** scenes (`{subject}` placeholder, one
  draw in four; tiered the same way). Composed combinations run into the millions; the signatures add shots a recipe
  can't make.
- **Per-model voice** (`voice(for:)`): Nano Banana 2 / 2.1 get one flowing paragraph — a described
  moment with the light and camera in sentences (what Gemini-family image models answer best);
  Seedream 5.0 Pro (and Lite / 4.5 / Flux) get subject-first labelled sentences
  (`Subject / Outfit / Scene / Pose / Lighting / Camera / Style`) with explicit style words. Both
  end with the realism tail (real skin texture, no beauty-filter smoothing, grain, no text or
  watermark) matching `PromptingReminderSection`.
- **Flow**: Create with references → "the woman from the reference image(s), her face and features
  exactly as shown"; Create without → a random subject description; Edit → an edit lead-in that
  keeps the woman's identity (face, features, hair colour, skin, body) and restyles everything else.
- **The banks live on the drive — `Surprise Prompts.json` at the drive root** (`SurprisePrompts.fileName`,
  `load(root:)`). The first Surprise Me tap with a drive open writes the file with the whole built-in
  bank (`Bank.builtIn`, pretty-printed, through `DriveWriter.writeDataSync`); from then on the file is
  the bank: edit, add or delete freely in any text editor. Shape = `Bank` (`subjects`, `looks`
  `{heat,tier,text}`, `settings` `{text}`, `poses` `{heat,text}`, `lights`, `cameras`, `finishes`,
  `hair`, `signatures` `{heat,tier,text}` with `{subject}`), decoded leniently (missing key → empty
  list, missing `heat` → alluring, missing `tier` → clothed); a list left empty falls back to the
  built-in list (`filled()`), and a mood/model combination the user's list can't serve (only intimate
  looks on Nano Banana) draws that slot from the built-in list rather than failing. Unreadable or empty
  file → built-in bank plus a note under the section explaining why (`Loaded.note`). Reads happen off
  the main actor (`Task.detached` in the views' `surprise(send:)`) and are cached by the file's
  size + mtime (`LoadCache`), so a tap re-reads only after an edit. The file is hidden from the grid
  via `GalleryCategories.sidecarNames`. No drive open → built-in bank. A copy of the built-in bank
  in the file's exact shape is kept at `prompts/surprise-prompts.json` (exported from the Swift
  banks; regenerate it whenever the banks change) — a seed to edit and copy to the drive by hand.
- Astria's moderation still applies to whatever is sent; a refused prompt surfaces like any other.

### 1.11a Negative Prompt

- A **"Negative Prompt" switch** (`NegativePromptField`, in `AIEditView.swift`) sits directly
  under the prompt box in both Edit and Create. On, it reveals a text field. On Generate the text
  is appended to the prompt **as free text** — the user's prompt, a blank line, then
  `Negative Prompt: <text>` (`AIExtend.composePrompt(_:negative:)`) — because the partner models
  (Seedream, Nano) have no separate negative field. Example of what Astria receives:
  "A cinematic photo of a man carrying an umbrella in the dark.⏎⏎Negative Prompt: light, woman,
  no umbrella." Off (or blank), the prompt is sent untouched; the text is kept for next time.
- Plumbing: `startAIEdit`/`startAICreate` take `negativePrompt: String?`; the **history** records
  the bare prompt (so reusing a past prompt never drags "Negative Prompt:" into the field), while
  the job's `prompt` — and therefore the saved files' provenance — is the full text sent. The
  `<lora:…>` prefix still goes in front of everything. `RunSettings` remembers `negativeEnabled`
  and `negativePrompt` per flow (lenient-decoded like the rest).

---

#### 1.13-b "Blocked at its Cloudflare check", again and again (Mac, Nov 19, 2026)

The Mac showed "Astria's service blocked the request at its Cloudflare check (a "Just a moment…" page came back …)
check the API key" repeatedly. What was found, in `mac/astria.py`:

- **The message was a catch-all.** `_message` said it for *any* answer that wasn't JSON: a real Cloudflare browser
  check, but also its rate-limit page (error 1015), its outright block (1020), "413 Request Entity Too Large",
  a gateway timeout (502/504/52x) and Astria's hosting error page (Heroku's "Application Error", 503). Five problems
  with five different answers, one message — and the advice ("check the API key") was wrong for all of them: one
  unauthenticated request from here showed a missing/wrong key gets Astria's own JSON 401 straight through
  Cloudflare, to Python's urllib with the app's User-Agent, even from a datacentre address. So the front door does
  not turn this client away as such; a check that keeps coming is about the network (a VPN/proxy) or the number of
  requests.
- **Nothing backed off together.** Every job polled on its own clock (four at once, every 2 s), reference photos
  became one `POST /tunes` each, the Astria.ai Browser answered a failed first page by listing every model's
  prompts "the long way round" — dozens of requests — and a refused poll just came back `None` and was asked again
  2 s later. Whatever started a pause, the app kept knocking through it.

Now: `explain(response)` → a `Refusal` (`challenge` / `limited` / `blocked` / `too_large` / `gateway` / `html` /
`api`) from the status, `cf-mitigated` / `cf-ray` / `Retry-After` and the page, each with its own words (and the
Ray number); every refused request is a line in `~/Library/Logs/<app>/astria-requests.log` (method, path, status,
kind, the front door's headers, the start of the page — never the key). All API calls go through `Client._send` and
one process-wide `Gate` (`GATE`): 0.3 s apart whatever the thread, and after a `challenge` / `limited` answer
**everything** holds for the pause asked (Retry-After, else 15 → 30 → 60 → 120 s; calls already on their way when
it began don't lengthen it; any success resets it). Quick calls (polls, listings) aren't sent during a pause longer
than 8 s — they return "not now" as an unreachable Astria does. `create_prompt` / the tune POSTs are sent again
after the pause (up to four / three times — a request the front door turned away never reached Astria), the job's
status line saying so (`generate(..., wait=)`). A **gateway** answer is different: Astria may have taken the
request, so the tune's newest prompts are looked through first and nothing is posted twice (the iPhone still
re-posts on any 5xx — worth porting). The browser says what the pause is instead of going the long way round.
First polls are 3 s apart (were 2).

Deliberately not done: making the app look like a web browser to Cloudflare. Astria's API is for programs and
answers this one; if a network is being checked, the answer is waiting, another network, or Astria (with the Ray
number).

Tests: `astria_cf/t.py` in the session scratchpad (scripted answers). Not run against Astria beyond the single
unauthenticated request above. The iPhone's `AIExtend.message(from:)` still has the old catch-all wording.

#### 1.13-c "Nothing is getting sent" — a second way to Astria, a connection check, Seedream 5.5 (Nov 20, 2026)

After §1.13-b the Mac still couldn't generate: each request met Cloudflare's browser check, the app waited and
tried again, and nothing reached Astria. What could be established from outside the person's Mac:

- **The request itself is fine.** The app's real client and transport, with a made-up key, reached Astria every
  time (its plain-text `401 HTTP Token: Access denied.`): a listing, a multipart prompt with a 2 MB photo, prompts
  carrying `<faceid:…>` / `<lora:…>` mentions, quotes and script-like words, a reference tune. Nothing in the
  headers, the User-Agent or the content draws the check.
- **What that test can't show** is the connection underneath: the sandbox's requests leave through a proxy that
  makes its own TLS connection, so Cloudflare never saw this Python's TLS. On the person's Mac it sees the venv's
  Python (possibly Apple's `/usr/bin/python3`, LibreSSL 2.8) — a client Cloudflare can tell apart, and the one thing
  that differs besides the network itself. (An earlier note here said the test showed Cloudflare "does not turn
  this client away as such" — it showed that for the request, not for the connection.)

So `mac/astria.py` now has **two ways to Astria** — `AutoTransport`, the app's one transport (`default_transport`):
Python's networking first; **when the answer is the browser check, the same request once more through the Mac's own
curl** (`CurlTransport`: `/usr/bin/curl --config -`, the request as a config on stdin so the key is never on a
command line, the body a file in a private temp folder, the last header block parsed, curl's "never connected" exit
codes → `PreSend`). A request the front door turned away never reached Astria, so nothing is made twice. Whichever
got through is used from then on (remembered 7 days in astria.json → `route`, then Python's is tried again). The
request is the same either way — this app's User-Agent, the person's key, Astria's documented API (whose own examples
are curl commands): nothing is made to look like a browser, and a check that comes back **both** ways
(`Response.route == "python+curl"`) is reported as what it then is — the network or address being checked — with
the pause as before.

**Astria Settings ▸ Check Connection** (`astria.check_connection`, `SettingsDialog._check`): one small GET each way,
then plain lines — Python / TLS library / macOS versions, whether a key is saved (its length, never the key), what
each way got, which the app is using, and what that means (works / only curl works → switched / both checked → the
network / the key refused / Astria down), with Copy. The first thing to ask for when Astria "isn't working".
Also: Astria's wrong-key answer is plain text, not JSON — `explain` now says "Astria didn't accept the API key" for
any non-HTML 401.

Untested where it matters: on a Mac whose Python is being checked. If curl is checked there too, the message and
the check say so and the fix is outside the app (network, VPN, or Astria with the Ray number).

**Seedream 5.5** (both apps): gallery tune **6000082** — read from Astria's public listing
(`astria.ai/gallery/tunes.json?title=seedream`: "Seedream 5.5", `partner-1`, added Oct 30 2026); Astria's docs and
changelog don't mention it yet. It's the default now, once: `astria.default_model()` (flag `default_is_55`) and the
iPhone's `adoptSeedream55Once()` move the saved default **and** the model the Edit / Create forms remember from
their last run (which is what they reopen on; a form left on Flux stays). **It makes 2K only** — pinned, exactly as
5.0 Pro is (`MODELS["Seedream 5.5"][2] == "2K"`, `AIModel.fixedResolution`); the first version of this offered
1K / 2K / 3K on the word that it went to 3K, which was corrected the same day — the 3K tier, `OutputResolution.k3`,
`AIModel.resolutions` / `fitted` and the Mac's "3K refused → 2K" retry are gone again, and the iPhone's Edit / Create
views are back to what they were. `astria.resolutions` / `fit_resolution` stay (a remembered 4K on a pinned model
→ 2K). Reference limit taken as 5.0 Pro's (10). Added to the iPhone's tune bases too (`TuneBaseModel`). The Swift
is not compiled here.

#### 1.13-d Upscale results 2× (Lanczos) — Mac (Nov 20, 2026)

With the default model fixed at 2K, the Edit / Create forms have a tick under "How many": **Upscale results 2×
(Lanczos)** (`RequestWindow.upscale`, remembered as `upscale2x` in the run's settings). `Job.upscale` → in
`Jobs._generate`, once Astria's pictures are in, each is replaced by `astria.upscale_2x(data)` (the job's status
says "Enlarging the results 2× — 1 of 4…"), so the results window shows, and Save writes, the enlarged picture.

- **Pure Lanczos**, as asked: `Image.resize((2w, 2h), Image.Resampling.LANCZOS)` and nothing else — not
  `upscale_methods`' Clean / Sharp (those smooth or sharpen), no AI. A PNG stays a PNG; anything else comes back a
  JPEG at quality 98, 4:4:4, so the save's own JPEG step (`_encode`, 95) is the only real loss; a JPEG with a
  rotation flag is turned upright first; colour profile and EXIF carried.
- One that can't be enlarged is kept as Astria made it and the job's note says how many.
- The pending record carries `upscale`, so results picked up after a quit (`resume_pending`) are enlarged too.
- Saved files get the **"upscaled"** tag (`_tag_upscaled` → `AIHooks.add_tags`, at the three save sites) — not the
  recovered ones, which are saved without the window's hooks.
- The Astria.ai Browser's downloads are untouched (they stay the file as Astria made it, §6aj).

Tests: `astria_live/t6.py` in the session scratchpad (the result compared with Pillow's Lanczos pixel for pixel).

#### 1.13-e Both direct ways checked: a browser window where the person answers (Mac, Nov 20, 2026)

Check Connection from the person's Mac (Python 3.14.7 / OpenSSL 3.6.4, macOS 27.0.1): **both** ways — Python's
networking and the Mac's curl — got Cloudflare's "Just a moment…" check (HTTP 403, Ray …-ATL). So it isn't Python's
TLS (curl is the system's): Cloudflare is checking **the network's address**, and that check is one only a person in
a browser can answer. The app can't and mustn't answer it — but the person can.

`mac/astria_door.py` — the third way (`AutoTransport.browser`, handed over by `astria.set_browser_route` once Qt is
up; `astria.py` stays Qt-free). A small window, "Astria — Cloudflare's check", holding a real browser (Qt WebEngine,
its own persistent profile "astria") on `api.astria.ai`:

- When python **and** curl are both checked (`route "python+curl"`), the request goes to the door. It asks a small
  question without the key (`PROBE`: `fetch(/tunes?limit=1)` from the page); if that's the check, the window comes
  up with the check in it and one line of explanation, and the probe repeats every 1.5 s. **The person answers the
  check**; the window hides itself and the request is sent — by that browser (`fetch` from its page: its own
  connection, cookies and User-Agent, the person's key as the Authorization header), the body carried over in
  ~384 KB pieces, the answer back as status + headers + base64. From then on the browser way is the app's
  (`_prefer("browser")`, remembered 7 days); when the clearance runs out the window simply asks again.
- **Not Now** / closing the window / no answer in `CHECK_WAIT` (3 min): the check's own answer is handed back
  (`route "python+curl+browser"`), `create_prompt` stops there instead of pausing and asking three more times, the
  message says to answer the check via Check Connection or use another network, and the window doesn't offer itself
  again for `DECLINED_FOR` (2 min) unless Check Connection `insist`s.
- **Check Connection** goes on to this window by itself when both direct ways are checked, and reports the third
  line ("Through the browser window: …").
- Details that matter: the page sits on `/tunes?limit=1` (Astria's own short answer — never `/`, which may redirect
  off the origin; `MAX_LOADS` stops a loop); scripts run in Qt's *application world* so the key isn't readable by
  the page's scripts; `User-Agent` is not set (the browser's own stands — nothing is made to look like something
  else); one request at a time, from the jobs' threads only (`BrowserTransport.send` refuses the window's own
  thread rather than wait on itself); only `astria.BASE` addresses go this way — result pictures are fetched as
  before; a failure after the fetch started is `Ambiguous`. `Gate.passed()` now also ends a pause still running.
- The door is made by `ai_window._door()` (from `jobs()`, Astria Settings, the Astria.ai Browser, Train on Astria)
  and costs nothing until a request needs it.

Why this is all right: it's what the app's downloaders already do with a site's check — the person answers it, in
a browser they can see — here for the person's own paid API account. What it doesn't do: solve or skip the check,
or dress the app's requests up as a browser's.

Tests: `astria_door_t/t.py` in the session scratchpad — a stand-in front door that hands out the check until a
button in the page is pressed (the window comes up, the press lets the request through, a 2.3 MB multipart upload
arrives byte for byte, clearance running out brings the window back, Not Now, Check Connection). **Not tried
against Cloudflare itself**: whether its real check completes inside Qt WebEngine is unknown (tikwm's did not, for
the TikTok downloader). If it doesn't, what's left is outside the app: another network, or Astria's support with
the Ray numbers. Likely cause of the address being checked at all: Cloudflare scores an address across every site
it fronts, and this one has done a great deal of automated downloading.

#### 1.13-f The pictures were made but never came (Mac, Nov 20, 2026)

First real use of the browser window (§1.13-e): the check was answered, the prompt reached Astria, the pictures were
generated — and the job ended with "Couldn't reach Astria…". **Astria's result pictures are on another host,
`mp.astria.ai`** (seen in its public gallery data), behind the same Cloudflare zone; the window's route took only
`api.astria.ai` addresses, so every picture was still fetched the direct ways, checked, and dropped — silently
(`Client.download` returned None for any non-2xx without a word, and the job's error was the generic "network").

- **Files on other hosts go through the window too** (`astria_door.Door._file`): a GET that isn't the API is a
  *file* — fetched by the browser's own download (`QWebEnginePage.download` → the profile's `downloadRequested`,
  only the download this door asked for is accepted, into a private temp folder), which carries the clearance and
  needs no cross-origin permission. If the host turns the download away or sends a page, the picture's address is
  opened in the window once: if it's that host's own check the person answers it (`_file_watch` sees the picture
  itself showing) and the download is made again; if it's some other page (a missing picture) it's handed back as
  a plain refusal. The window returns to the API's address on the next request (`_on_origin` → `_load`).
- **`AutoTransport` decides per host** (`hosts`): a picture host is tried the direct ways first (they're faster and
  run in parallel); when both are checked it goes to the window, and from then on that host goes straight there for
  the rest of the run.
- **A failed picture says why**: `Client.download_problem`, a line in `astria-requests.log` ("picture on
  mp.astria.ai" — never the picture's address, which is a private link), and the job's message is now "Astria made
  N pictures but they couldn't be downloaded — <why>. They're kept on Astria: … next time, and in the Astria.ai
  Browser" (`AIError.describe` for a "network" error that carries a message). Still recoverable: the pending job
  is picked up next time.

Tests: `astria_door_t/t.py` §7–10 (a host the browser is let straight into; a host with its own check; a missing
picture; the person declining). As before, not tried against Cloudflare itself.

## 2. Find Duplicates — `DuplicatesView.swift`, `PerceptualHash.swift`

Non-recursive scan of one folder. Three **independent** match kinds (never chained across each
other, which previously produced nonsense groups):

- **Exact** — identical `size + longSide + pixels`. Video-frame screenshots ("Frame 2.png", …)
  are only grouped exact when the name matches too, so different frames of one video don't pair.
- **Visually similar** — a dependency-free perceptual **dHash** (`PerceptualHash.dHash`: 9×8
  grayscale via ImageIO, 64-bit) clustered by Hamming distance with union-find. Images only
  (videos can't be hashed here). Hashing + the O(n²) clustering run **off the main actor** in a
  detached task. **Threshold = 6** bits — deliberately tight so a photoshoot of similar poses
  doesn't chain into one giant group (an earlier threshold of 10 produced a "791 visually
  similar" blob).
- **Similar name** — names that normalize the same (`normalizedBaseName` strips " (1)", " copy",
  "-1"/"_1", trailing " 2", extension).

`DuplicateMatchKind` = `exact/similar/name` with a `rank` for sorting (exact → similar → name,
then largest first). `DuplicateGroup` carries display helpers `kindNoun/kindLabel/kindIcon/
kindColor` and **`typeLabel`** (the file type(s), e.g. "JPG" or "JPG/PNG").

UI:
- Rows show count, size · dimensions · **file type(s)**, a colored kind badge, a › that opens
  Compare (`navigationDestination(item:)`), and **every file of the group as a tile**. Tapping a
  tile ticks that specific copy for deletion (red ring + trash badge); the bottom bar's **"Delete
  Selected (N)"** removes exactly the ticked files behind a confirmation. There is deliberately
  **no "keep the largest" bulk delete** — the user chooses which copy goes. `toggle` refuses to
  tick the last unticked file of a group, so one file per group always survives. **Not
  Duplicates** is a swipe action / context-menu item on the row (`library.markNotDuplicates`).
- **Oldest / Newest markers**: `DuplicatesView.loadCaptureDates` reads a **millisecond-precise**
  date for every file in the result off-main (`preciseDate`: `DuplicateDetection.readFacts` →
  EXIF `DateTimeOriginal` + `SubSecTimeOriginal` as a decimal fraction; file mtime as fallback,
  which also carries fractions). The whole-second capture-date cache is deliberately not used —
  burst shots and re-saves differ only in sub-seconds. Each row's `ages` marks the oldest tile
  (orange "Oldest") and newest (cyan "Newest") when the spread is ≥ 1 ms, and the tiles then show
  the day plus `HH:mm:ss.SSS` instead of the size.
- **Full-size viewing**: tapping a tile's picture (or a column thumbnail in Compare) opens the
  group's files in the normal `ViewerView` (`DuplicateViewerPresentation`, a nested
  `fullScreenCover`) starting at that file, so the copies can be swiped between and zoomed. The
  tick circle and the caption are separate buttons, so a tap never does the other thing. On
  dismiss, `pruneMissingFiles` drops anything the viewer deleted/moved from the groups and the
  remembered result.
- **Multi-select has full rein**: any number of a group's files can be ticked, including all of
  them (`toggle` no longer keeps one); the confirmation says how many groups would lose every
  copy. The row's context menu adds "Select All Copies" / "Deselect Group".
- **"Leave out “Frame” files"** toggle (`@AppStorage photoBrowser.duplicatesExcludeFrames`):
  video-frame screenshots are hundreds of visually similar, never-duplicate images. On, frame
  files are dropped from the scan itself (no hashing) *and* filtered out of remembered results
  (`withoutFrames`; a group left with one file disappears). Turning it off reloads: the
  remembered fingerprint keeps the skipped files' entries so this doesn't read as "new files"
  unless the frames were never scanned, in which case it rescans.
- **Results are remembered** — `DuplicateScanCache` (one JSON per folder in Application
  Support/`duplicateScans`, listed in Storage): the groups as paths plus a `size|mtime`
  fingerprint of every file the scan covered. On open, `load(force:false)` lists the folder and
  compares fingerprints: if no file is new or changed, the stored groups are rebuilt against the
  current listing (vanished files drop out, dismissed pairs are skipped) and shown instantly;
  otherwise a full scan runs. Deleting, renaming (Compare's `onRename` keeps the file in its
  groups under the new name) and Not Duplicates all update the record in place (`persist()`), so
  nothing re-scans until files actually change or the user taps ↻ Rescan. `.task(id: folder)` is
  guarded by `loaded`, so returning from Compare never triggers a scan either.
- **Compare view** (`DuplicateCompareView`): side-by-side of two items with a same/different
  metadata breakdown, per-item edit menu (rename/date/caption/labels), per-side delete, a
  **"Delete files" multi-select checklist** (tick several, delete together), and "Not Duplicates".
- Deletions re-key labels/origins (`clearLabels`/`clearOrigins`) and call `contentDidChange()`.

## 2a. Compare PNGs — `PNGMatchesView.swift` (+ `PNGMatching`, `PNGMatchScanCache`)

Folder menu → Maintenance → **Compare PNGs**. Built to look and work like Find Duplicates, but
asks one narrower question: *which PNGs here are another photo in this folder?* Every group has at
least one PNG; two JPEGs are never compared (that's Find Duplicates).

Rules — `PNGMatching`, a `nonisolated enum` of **pure** functions over `Candidate` values
(url, isPNG, isFrame, nameKey, aspect, hash), unit-tested in `PhotoBrowserTests/PNGMatchingTests.swift`:
- **Same name** (`Reason.name`): `nameKey` = lowercased, extension off, " (1)" / " copy N" stripped
  (numbers in the name are *kept* — `Frame 97` must not become `Frame`). `similarNames` = keys
  equal, or one is the other plus `_`/`-` + a tag that contains a letter (`img_2225_402c6dbe`,
  `frame 97_xhdn3`) or is ≤ 2 digits (`img_2225_1`). A bare space is **not** a separator and an
  all-digit tag of 3+ digits is **not** a match, so `Frame` ↔ `Frame 97` and `frame 9` ↔ `frame 97`
  stay apart.
- **Look alike** (`Reason.visual`): `PerceptualHash` dHash distance ≤ `maxHashDistance` (7) **and**
  aspect ratios within 1% (unknown aspect never blocks). Hashes come from the shared persistent
  `DuplicateDetection.HashCache` (`name|size|mtime`), so a folder is hashed once across this
  screen and the move/copy dedupe.
- **"Frame" files** (name contains "frame", any case) are **name-only, PNG-to-PNG**: never hashed
  (not even opened with ImageIO — `candidate(for:)` returns before `readFacts`), never paired with
  a JPEG/HEIC, never paired with a non-frame PNG by look. This is the user's rule: a folder of
  frames from one video is hundreds of look-alike, not-the-same images.
- `pairs` iterates PNGs × files (not files²); `cluster` is union-find with reasons merged per
  cluster. Dismissed pairs are filtered **on the main actor** between `pairs` and `cluster`
  (`Library.areNotDuplicates` — the same store as Find Duplicates, so "Not the Same Photo" here
  and "Not Duplicates" there agree).

UI (`PNGMatchesView`, full-screen cover from `FolderView.showPNGMatches`):
- Segmented filter All / Same name / Look alike. Rows: "IMG_2225.png ↔ IMG_2225.jpg" (or "↔ N
  photos"), count · types, a colored kind badge (green = both reasons, orange = name, blue = look),
  › to Compare, and every file as a tile with an extension capsule (purple PNG / grey other).
- **Tap the picture** → the group's files in `ViewerView` (swipe between, zoom); **tap the circle /
  caption** → tick; **long-press the picture** → Hide File / Unhide File, Mark for Deletion.
  Bottom bar: Clear · **Hide (N)** · **Delete (N)** (delete behind a confirmation that says how
  many groups lose every file). Swipe / context menu → **Not the Same** (`markNotDuplicates`),
  Select All in Group / Deselect Group.
- **Hide** = the app's existing per-file hide (`Library.setFileHidden`): the file leaves the grid
  (unless Show Hidden Items) and leaves future scans here, but stays on the drive. Within the
  visit the tile stays, dimmed with an eye-slash "Hidden" badge, so the choice can be undone.
  Deleting a hidden file clears its hidden mark. Hidden files are excluded from the scan
  (`!library.isHiddenFile`), which is how a pair settled by hiding stays settled.
- Compare reuses `DuplicateCompareView` (made internal, with a `dismissLabel` parameter — "Not the
  Same Photo" here) via `PNGMatchGroup.asDuplicateGroup`; its Edit menu gained **Hide File /
  Unhide File** (so Find Duplicates has it too). Renames flow back through `onRename` and keep
  the file in its group under the new name.
- **Remembered results** — `PNGMatchScanCache` (Application Support/`pngMatchScans`, listed in
  Storage as "PNG comparison results"), identical in shape and logic to `DuplicateScanCache`:
  groups as paths + a `size|mtime` fingerprint of every candidate; on open, if nothing is new or
  changed the record is rebuilt against the current listing (gone/hidden files drop out, dismissed
  groups skipped, groups left with one file or no PNG vanish) and shown instantly; the fingerprint
  keeps entries for files now hidden so unhiding one doesn't read as "new". Delete / hide / rename
  / Not the Same update the record in place. `.task(id:)` is `loaded`-guarded; ↻ forces a rescan.
- Scan work (ImageIO property reads + hashing) runs in a detached task with fan-out 8, and the
  hash cache is flushed once at the end of the scan.

---

## 3. External / exFAT drive reading — `Library.swift`

This app's media lives on an external (often **exFAT**) drive reached through iOS's file
provider via a security-scoped bookmark. Several hard problems and their fixes:

### 3.1 `coordinatedContents(of:keys:)` — the robust directory reader

Escalating fallback chain used by the grid listing, subfolder scans, and Drive Health:
1. **`NSFileCoordinator` coordinated read** — so files another app (Finder) added to the volume
   are reconciled before enumeration (an uncoordinated read can return the provider's *stale*
   cache, so externally-copied folders sometimes never appeared).
2. plain `contentsOfDirectory` (coordination unavailable),
3. plain read with **no resource prefetch** (prefetch can choke on huge folders),
4. **shallow `FileManager.enumerator`** (`.skipsSubdirectoryDescendants`) — a lazy stream that
   survives very large directories where the all-at-once read fails,
5. raw **POSIX `opendir`/`readdir`** (`posixContents`) — last resort; note it returns EINVAL on
   this iOS file provider in practice, so it rarely helps, but it's harmless.

### 3.2 Large-folder listing must be lazy — `listing(of:sort:)`

The real cause of "huge folders won't open" was **ours, not iOS**: after enumerating, `listing`
used to `resourceValues`-stat **every** entry (32 concurrent) before painting the grid. For a
~90k-item folder that's ~90k file-provider round-trips up front → appears to hang, while the
Files app (lazy) opens it instantly.
- Fix: prefetch `.isDirectoryKey` during enumeration, and for folders **> 8000 entries** build
  the grid straight from the enumeration (classify folder-vs-file from the cached directory
  flag / trailing-slash URL, **defer size/date**) instead of statting every file.
- `FolderView.reload()` also **skips the bulk EXIF capture-date read** for folders > 8000 (a
  date/smart sort would otherwise re-introduce the same tens-of-thousands read). Such folders
  fall back to name order.
- The `> 8000` threshold: ~12k folders open fine via the enumerator; ~90k did not — 8000 leaves
  margin.

### 3.3 Coordinated reads elsewhere

The grid `listing` retries once (400 ms) when a coordinated read returns empty but the folder
exists (the provider can still be materializing right after a remount).

### 3.4 Force Refresh from Drive — `Library.thoroughContents`, `FolderView.forceRefresh`

Folders created on the SSD in Finder (Mac) could still fail to appear even after a normal
re-listing: the coordinated read returned a non-empty but **stale** enumeration, and because
`coordinatedContents` stops at the first strategy that returns anything, no other path was asked.
Pull-to-refresh and ⋯ ▸ This Folder ▸ "Force Refresh from Drive" now:
- re-check the drive / re-resolve the bookmark (`prepareForceRefresh` → `reconnectIfNeeded`, a
  fresh security-scoped open) and drop the folder's cached listings so nothing stale paints first;
- list with `thorough: true`: drop cached URL resource values, `F_FULLFSYNC` the directory on a
  read-only fd (**nothing is written** — no probe files on the exFAT drive), then **union** the
  coordinated, URL, path-based, shallow-enumerator and POSIX listings by name;
- alert "Found N folders the drive hadn't shown yet" when the merge surfaced anything, so we learn
  whether this path is what fixed it. The normal (non-forced) listing is unchanged — the merge
  costs several directory reads.

### 3.5 Folders iOS can't stat — `Entry.unreadable`, `Library.directoryStatus`, `DriveWriter.usableDirectory`

**Symptoms (Oct 2026):** some folders visible in Finder never appeared in the grid (small ones
too); new video-frame captures didn't create a "Screenshots" folder and new AI results didn't
create an "AI" folder — "in certain folders" only. `rebuild_exfat_folders.py` didn't help.

**Cause (ours, on top of drive damage).** Old damaged exFAT folder entries (§12: "Directory
/X/AI has zero length", cross-linked clusters) are still listed by the parent directory, and macOS
shows them, but iOS can't stat them. Three code paths turned that into silent failure:
1. `listing` classified an item whose stat failed as a **file**; with size 0 it was then hidden by
   `applyHidden`'s "0 KB file = broken download" rule → the folder vanished. (Drive Health filed it
   under "unreadable files" and never offered Rebuild.)
2. `DriveWriter.createDirectory` / `FileActions.screenshotsFolder` asked `fileExists` → "no" for
   the damaged `AI`/`Screenshots` entry → `createDirectory` failed with "file exists" → the error
   was swallowed (`try?`) → every save into that folder failed ("Couldn't save" / no AI folder).
3. The grid read stopped at the first strategy that returned anything; the coordinated read can be
   stale (§3.4), so even a folder the app itself had just created could be missing.

**Fix.**
- `Library.directoryStatus`: stat → `fileExists` → `lstat` → the enumeration's directory flag →
  "extension-less ⇒ folder"; anything past the first two is flagged `Entry.unreadable` (optional,
  so old listing snapshots decode). `applyHidden` never hides an unreadable entry; `ThumbCell` draws
  it as an orange "Can't read on iOS" folder; opening it shows an explanation with the Mac repair
  (`Library.unreadableReason`). Names that only resolve under the other Unicode normalization
  (Finder can write decomposed accents) are retried via `normalizationVariant`.
- `Library.mergedContents`: the normal listing = coordinated read ∪ one plain read (names only the
  plain read sees must `fileExists`; skipped above 8000 entries). Force Refresh's union applies the
  same existence rule, so stale caches can't add ghosts.
- `DriveWriter.usableDirectory(named:in:)`: returns a readable existing folder or creates it; a name
  held by an unreadable entry falls through to "AI 2" / "Screenshots 2"…, so saves land somewhere
  visible. Used by `AIExtend.aiFolder` (both AI save paths; last resort = the source folder) and
  `FileActions.screenshotsFolder`.
- Drive Health reports a folder-shaped unreadable entry as an **unreadable folder**; the search walks
  (`search`, `enumerateAll` → the index) classify with `directoryStatus` too.
- **Force Refresh no longer undoes itself:** `prepareForceRefresh` used `contentDidChange`, whose
  `changeToken` bump queued a *normal* reload behind the thorough one; that stale re-list then
  overwrote the merged result. It now only evicts the cached listing (`evictListing`).
- **Huge folders:** the > 8000 path defers size/date (size 0, `modified == .distantPast`), and the
  0 KB rule was hiding *every file* there. `applyHidden` now only hides 0 KB files that were actually
  stat'd. Extra-read entries are dropped only on ENOENT (`existsOrDamaged`), so a damaged folder
  only one read reports is kept (flagged), while a stale cache can't add deleted items.
- **AI saves:** `AIResultsView` used to mark a result "Saved" before writing, never checked the
  outcome and then dropped the job's recovery record — so every failure above looked like "no AI
  folder". It now shows Saving… → "Saved to “<folder>”" or "Couldn't save" + Try Again, only
  auto-closes when everything is really saved/discarded, asks before leaving with failures, refreshes
  the grid per save, and `finish()` runs once. `usableDirectory` creates only the leaf (missing
  parent ⇒ fail visibly; it used to rebuild a phantom copy of a renamed folder or of the old mount
  path). A source already in an "AI" folder saves beside itself (no AI/AI); result names are capped
  for exFAT's 255-unit limit; `sanitizeName` strips control characters. `applyRemap` (moves, renames,
  remounts) now re-keys pending Astria jobs and the Astria browser's save folder.
- **Field result after a clean `fsck_exfat` (Oct 2026):** 24 folders still failed on iOS with
  `NSCocoaErrorDomain 256` + `opendir errno 22 (EINVAL)` although fsck found nothing. This matches a
  known bug in Apple's FSKit-based exFAT driver (macOS 15+/iOS): it returns "Invalid argument" for
  some valid directories that other exFAT drivers (Windows, exfat-fuse) read fine. Common thread in
  the list: heavily churned folders (AI, Screenshots, Duplicate PNGs, NO EXIF DATA, Today's Instagram
  Stories — files repeatedly moved in/out, leaving deleted entries). Writing the directory fresh is
  the fix available to us: `rebuild_exfat_folders.py --list <Drive Health export> --root <drive>`.
  A name with "/" (stored by macOS as ":") can never be opened on iOS — rename it.
- Drive Health's "contents don't match the extension" now says what the bytes really are ("Named
  HEIC but it's really a JPEG — it still opens fine"); `.mov` accepts classic QuickTime atoms
  (`moov`/`mdat`/`wide`/`free`), which were false alarms.
- The real repair is on the Mac: `mac/repair_drive.sh` (`diskutil verifyVolume` → confirm →
  `diskutil repairVolume`, i.e. fsck_exfat / Disk Utility First Aid). Copying folders can't mend a
  damaged parent directory or a cross-linked FAT.

### 3.6 Huge folders iOS stopped opening (Kardashians, Oct 2026)

**State after rebuilding:** Drive Health went from 24 unreadable folders to 5 — `Kardashians/Kendall
Jenner` (46,435 photos + 46,435 `._` sidecars), `Kardashians/Kylie Jenner` (32,807 + 32,807), one
`Duplicate PNGs` and two star folders downloaded on the Mac since (`…/Nina Hartley/Nina Hartley`,
`…/Sasha Grey/Kelly Wells`). Same error as the rest: `NSCocoaErrorDomain 256` + `opendir errno 22`.

**Not a size limit.** The Kardashian folders opened fine before (and §3.2's lazy listing was built
on a ~90k-entry folder that the Files app opened instantly), and iOS itself wrote both the photos
and their `._` sidecars. The copy rebuild that fixed the other folders was simply never run on them
— it needs free space for a second copy of 46k photos.

**What we know about them:** Access Kardashian wrote every photo straight to its final path — `Data
.write(options: .atomic)` or `CGImageDestinationCreateWithURL` on the drive — from 22 concurrent
download slots, i.e. tens of thousands of uncoordinated directory updates to one exFAT folder
(CLAUDE.md #12's exact failure mode). Kendall's folder still holds `<name>.jpg.sb-xxxxxxxx-XXXXXX`
leftovers of interrupted atomic writes, each with its own `._` sidecar.

**Fixes:**
- `AccessKardashian.saveImage` now embeds date/GPS in memory (`CGImageDestinationCreateWithData`)
  and places every file through `DriveWriter.shared.writeData` (controlled temp → flushed → renamed,
  one commit at a time; downloads stay concurrent). Its log file is created with
  `DriveWriter.writeDataSync`.
- `mac/rebuild_exfat_folders.py --move` (first version, Oct 8) renamed every item into a fresh
  hidden sibling instead of copying. **Superseded on Oct 10 by `--low-space`** (fresh copies, each
  original deleted once its copy checks out — see "Same day, contradicting test" in §12): moving
  files out of a broken folder carried the breakage into the new folder.
- `mac/exfat_inspect.py`: the evidence step — reads a folder's directory entries **off the raw
  device** (read-only, `sudo`) and checks every exFAT field: set checksums, NameHash (with the
  volume's up-case table), SecondaryCount vs name length (incl. stale name entries — the
  "rename to a shorter name" bug class a 2026 Linux exfat patch addresses), names (forbidden chars, invalid
  UTF-16, private-use stand-ins), timestamps / 10 ms / UTC-offset bytes, attributes and reserved
  bytes, ValidDataLength / allocation flags / first cluster vs the bitmap, the folder's own cluster
  chain, entries after the end marker, duplicate up-cased names, and the folder's *own* entry in its
  parent; plus layout facts (deleted entries, pieces on disk, entry sets split across clusters).
  Compares the listed folders with a breadth-first sample of the rest and names any finding that
  separates them. `diagnose_ios_unreadable.py` only saw names as macOS's driver presents them.
  Tested against a synthetic image with each defect planted.
- Drive Health's unreadable-folder detail now appends the whole `NSUnderlyingError` chain, so the
  next report says whether iOS answered EINVAL, a timeout, or a file-provider error.

---

## 4. Drive Health — `DriveHealthView.swift`, `DriveRepair.swift`, `MetadataSnapshot.swift` (Settings → Maintenance)

Recursively scans the SSD and flags **unreadable folders**, **unreadable files** (attributes
won't stat), **empty (0-byte) media** (the hallmark of an interrupted exFAT copy) and — with the
**"Also check file contents"** toggle (`photoBrowser.driveHealthDeepCheck`) — **files with no
data** (first 16 bytes all zero: exFAT allocated the size, the copy never landed) and **contents
that don't match the extension** (magic-number check for JPEG/PNG/GIF/HEIC/MP4/MOV/WebP/TIFF-RAW;
flagged yellow as "often just mislabelled"). `DriveRepair.probeHeader` does the 16-byte read;
probes fan out 8 at a time per folder.
- Uses the same `coordinatedContents` chain; a folder is only flagged after retries with
  backoff (external drives **throttle** a fast full-tree walk, and a single transient failure
  must not be reported as corruption — an early over-aggressive version cried wolf on 223
  perfectly-good folders).
- Captures the real error (`NSCocoaError` domain/code + `opendir` errno) into the row for
  diagnosis. (Field lesson: `opendir` returning `errno 22 (EINVAL)` here was a **red herring** —
  POSIX doesn't work on this provider; the true signal was directory *size*, see 3.2.)
- The scan returns a `ScanResult`: issues, folder/file counts (shown live while scanning), the
  set of **every path seen**, a **name → paths** table and the unreadable-folder list — so the
  metadata audit below needs no second walk. `complete` is false if the 200k-folder safety bound
  stopped it (the audit is then skipped rather than crying orphan).
- **Share button** exports the unreadable-folder paths (drive-relative, shallowest-first) as
  text, for a Mac-side rebuild/split script.

### 4.1 Metadata safety (the "fixing a drive must keep everything" rules)

The app's metadata is keyed by **absolute path**, so a fix that keeps names and places loses
nothing, and a fix that doesn't needs help. Three layers now guarantee it:

1. **Every store follows every move.** `Library.applyRemap` (in-app moves/renames, remounts)
   and the new shared `transferMetadata` behind `migrateMetadata` (cross-drive move, "Re-link
   Favorites from a Drive…") and `duplicateMetadata` (backup copy) cover the **whole** list:
   Favorites, To AI, custom labels, captions, covers, custom item thumbnails, Photos origins,
   birthdays, hidden folders/files, frames / reviews / Kardashian / highlight folders, bubble
   order, Instagram / Facebook / TikTok / VSCO / **OF** profile records and their last-handle
   prefills, Facebook URL prefill, likes, posted-by, story links, Messages archives, AI
   provenance (`aiGenerated`, `aiGenerations`, `editedInApp`), Clean Up progress,
   Not-Duplicates pairs, People faces (+ `FaceStore`), Access Kardashian state. Before this
   audit `migrateMetadata` carried only seven of these (a drive-to-drive move dropped every
   linked profile), and `applyRemap` missed OF records, OF/Facebook prefills and Messages
   archives. `persistAllMetadataNow()` writes everything at once (used by restore).
2. **Backup / restore — `MetadataSnapshot`.** `Library.makeMetadataSnapshot(root:)` serialises
   every store with **drive-relative** keys (so a reformat, rename, re-copy or reinstall that
   changes the mount path still matches); `MetadataBackup.write` stores `metadata.json` plus
   copies of the referenced cover / thumbnail / Messages-archive files, into the app container
   (Application Support/`metadataBackups/<timestamp>`, last three kept, listed in Storage) and,
   on request, into **`.Photo Browser Metadata/` at the drive root** (dot-prefixed: invisible to
   every listing and scan; travels with the photos). `restoreMetadata` **merges**: adds what's
   missing under the current root, never overwrites, copies image files in by their UUID names.
   Drive Health → "Metadata safety" shows both backup dates with Back Up / Restore buttons; a
   Rebuild takes an automatic container backup first.
3. **Orphan audit + Re-link by Filename.** After a scan, `Library.metadataPaths(under:)` is
   checked against the paths seen; entries whose item is gone are listed by `MetadataCategory`
   ("Metadata pointing at missing items"). Paths under unreadable folders are *unknown*, not
   orphaned, and so are the original paths of items in **Recently Deleted** (their entries stay
   under the original path on purpose so a restore reconnects them — they used to be counted).
   **Re-link by Filename** ranks every same-named item elsewhere on the drive
   (`DriveHealthView.rankedCandidates`: most parent-folder names in common counted up from the
   item, then longest shared leading path) and re-keys through `Library.itemsMoved` — the exact
   machinery an in-app move uses — when there's a single candidate or the best one shares strictly
   more parent folders than the next. Tapping a category opens `OrphanListSheet`: every missing
   entry with its ranked matches to re-link by hand, or **Forget** (also "Forget All" per category
   and for everything). Forget = `Library.forgetMetadata(where:)`, which removes the entry from every
   audited store (plus Clean Up progress / Not-Duplicates pairs / FaceStore) and deletes cover and
   custom-thumbnail images no other entry names; Drive Health takes one automatic container
   backup per visit before the first Forget, so Restore undoes it.
4. **Purged trash forgets its metadata.** Deleting from Recently Deleted (one item, Empty, or the
   30-day expiry) used to leave every entry under the original path forever — one source of the
   35 "folder covers pointing at missing items" (Oct 2026). `Library.forgetPurgedMetadata` now
   forgets the purged originals' entries (subtree for folders), unless something new has since
   taken the original path.
5. **Reconnect Profile Folders — `Library.reconnectProfileFolders` (`ProfileReconnect.swift`).**
   The Instagram / TikTok records (`instagramFolders` / `tiktokFolders`) are what give a download
   folder its bubble, "@handle" subtitle, "Get New Posts / Videos" and the stories sweep; they are
   pruned with everything else by Forget while their folders are unreadable (a list past the 2.2 TB
   line reads as missing), and a partial restore can lose them too — the folders stay full, the app
   just no longer knows whose they are. The button (Metadata safety) re-attaches them without
   touching the drive: first from the backups, newest first (the drive's `.Photo Browser Metadata`
   and the phone's snapshots), merging only a **profile slice** — `profileSlice(of:)` keeps the
   records whose folder exists today and what belongs to those folders (highlights, posted-by,
   likes, handle prefills, covers, bubble order) and hands it to the normal `restoreMetadata`
   merge; then, for folders no backup knows, from the **files themselves** (`scanProfileFolders`: a
   bounded coordinated walk, 8 levels / 60k folders, hidden folders skipped; TikTok = an `@handle`
   folder with `<15–20 digit id>(.mp4|_n.jpg)` files; Instagram = posted-by entries, the handle
   remembered on the parent, a highlight already marked inside, or a handle-shaped name over
   shortcode / story-pk-named files). A rebuilt record carries the ids on disk (so "Get New" dedups
   and backfills — and every run also skips whatever is in the folder, so a record from an older
   backup can't cause re-downloads either: §7.4), `lastUpdated` = newest file date, blank user id / secUid (resolved by the next
   run), subfolders re-marked as highlights, the handle prefilled on the parent. Known profile,
   highlight, Facebook / OF / VSCO folders are never re-classified or entered.

### 4.2 Rebuild Folder in place — `DriveRepair.rebuildFolder`

Swipe an unreadable folder → **Rebuild**. The folder is inventoried through the full fallback
chain (coordinated → plain → enumerator → POSIX; a tree that can't be listed at all is refused
with a "re-copy from the Mac, keep the name and place" message), free space for a second copy is
checked, every file is copied into a hidden sibling `.<name>.rebuilding` with its **modification
date carried over** (keeps the `path|mtime|size` caches warm) and verified by size, and only if
*every* item copied are the two swapped: original → `<name>.damaged` (parked, never deleted),
rebuilt → the original's exact name and path. **The path never changes, so every piece of
metadata stays attached with no re-keying at all.** Parked originals show up in later scans as
"Parked originals from rebuilds" with a confirmed Delete. Any failure removes the temp copy and
leaves the original exactly as it was.

- Bad files can be deleted in place; unreadable folders get Rebuild or the re-copy guidance
  (same name, same place, clean eject).

### 4.3 Companion Mac scripts

- **`mac/rebuild_exfat_folders.py`** (in the repo) — the fix for folders iOS lists but shows as
  **empty** or can't open (Files app too) while Finder shows their contents: the iOS exFAT driver
  can't read directory entries macOS tolerates. Nothing on the iOS side can read past that (Force
  Refresh, 3.4, doesn't help — the folder *is* listed, its contents read as empty). The script
  copies the folder to a hidden sibling, verifies sizes, Trashes the original via Finder (or parks
  it as hidden `.<name>.original`), and swaps the copy in under the same name/path — metadata stays
  attached. `--low-space` does it with almost no free space (3.6). `--since DAYS` finds recently created folders;
  `--list` takes Drive Health's export; dry run unless `--apply`.
- **`mac/exfat_inspect.py`** — read-only raw-device check of what's actually stored (3.6). Run it
  before a rebuild; the rebuild erases the evidence.

- `fix-exfat-folders.sh` — rebuilds folders iOS can't open by re-copying them in place (rewrites
  clean exFAT directory entries). v2 counts only **real** files (ignores `._` AppleDouble
  sidecars macOS creates on exFAT, which had caused false "MISMATCH").
- `split-large-folders.sh` — splits folders with too many files into `part_NNN` subfolders. This
  was the *fallback* before we found the lazy-listing fix (3.2) made splitting unnecessary; kept
  for reference.

---

## 5. Storage screen — `StorageView.swift` (Settings → Maintenance)

Lists everything the app keeps **in its own container** (not the SSD), split into **Your data**
(labels/captions/covers/custom-thumbnails/message-archives — path-keyed, lost on reinstall but
re-linkable) and **Caches** (thumbnails, per-file metadata JSON, folder-listing snapshots,
download staging) with per-category sizes and a one-tap **Clear Caches**. Sizing/clearing run
off the main actor. See `StorageView.catalog()` for the exact on-disk locations (Application
Support subdirs + Caches/listings). Useful because sideload reinstalls wipe the container.

---

## 5a. Folder Birthdays mapping — `BirthdayMappingView.swift` (Settings → Library)

One screen mapping every **top-level folder** (`library.subfolders(of: root)`) to a birthday.
Edits are **staged** in a `draft` dictionary and written together on Save via
`Library.setBirthdays(_:)` (one UserDefaults write + one `labelsVersion`/`changeToken` bump —
`setBirthday(_:for:)` now delegates to it). Rows: inline compact `DatePicker` (or "Add"), swipe to
Clear / Revert, an unsaved dot; filters All / Missing / Set + search; Cancel confirms discarding.
Bulk tools:
- **Paste a List of Birthdays…** (`BirthdayTextImportView`): one folder per line; the date is
  found anywhere in the line (a hand-parsed ISO `yyyy-mm-dd` first, then `NSDataDetector` for
  numeric / written-out forms), the rest is the name, matched case-insensitively to a folder —
  exact, else a *unique* prefix/containment match. A name with no date **clears** that folder.
  Shows matched/unmatched before "Use N".
- **Copy Mapping as Text**: `Name = yyyy-MM-dd` per folder (blank when unset) to the clipboard,
  in list order — the same shape the importer reads, so the whole mapping round-trips through
  Notes.
- **Clear All Birthdays** (staged, confirmed).

## 5c. Pure File Transfer mode — `Library.pureTransferMode`

A switch on the pre-drive screens (`EmptyState`, `WaitingForDrive` → `PureTransferToggle` in
`ContentView.swift`) and in Settings, persisted under `photoBrowser.pureTransfer`. Its purpose:
use the app as a plain conduit for moving files from this phone onto the exFAT SSD, leaving
nothing behind on the phone and nothing else in the way.

- **Thumbnails are memory-only**: `Thumbnailer.diskCacheEnabled` (set by
  `Library.applyPureTransferMode`, also at launch) skips the Application Support read/write and the
  legacy-key adoption in `produce`. Tiles still render — the grid, the pickers and duplicate
  review need them — they just aren't persisted.
- **Hidden UI** (all behind `if !library.pureTransferMode`): the toolbar Safari button, "Import Your
  Text Messages", the whole "Download from the Web…" submenu, Create with AI / Astria.ai Browser /
  Create AI Tune, People / Places / On This Day, Cache All Thumbnails, the text and location
  indexers; the pixel editors in the item context menu (Crop & Rotate, Edit Photo, Resize/Extend,
  Edit with AI, AI Upscale), in the selection bar (Rotate, Rotate preview, Edits, Upscale Video,
  AI Upscale Photos, Export Frames, Extract Audio, Combine Videos, Make Live Photo) and in the
  viewer menu.
- **Kept**: browsing, select, Move/Copy (with duplicate detection), rename, delete, New Folder,
  Get Info, Edit Metadata, captions, Favorites/labels, Save to Photos/Files, Add from iOS Album /
  Photos Library, Drives & Backup, Recently Deleted, Find Duplicates, Restore Capture Dates,
  Check if on iPhone, Clean Up, Settings.
- **No background jobs**: `PhotoBrowserApp` skips `refreshPendingShares`, `resumePendingAIEdits`
  and `processPendingTikTok` at launch and on foreground while the mode is on.

## 5b. Move/copy duplicate detection — `DuplicateDetection.swift`, `FileActions.moveItems/copyItems`

Before each photo is written into a destination folder, `FileActions.moveItems` / `copyItems`
(the batch paths behind the grid's Move/Copy and the viewer's) ask `DuplicateDetection.plan` what
to do; everything the rules don't touch (videos, unmatched files, same-name-different-picture)
follows the pre-existing path verbatim. Callers opt out with `detectDuplicates: false`.

- **Same photo** (`samePhoto`, all must hold): aspect within 1% either orientation; capture date
  equal to the second when both have one (sub-second too when both carry it); make/model equal and
  exposure/f-number/focal/ISO within 5% when both have them; dHash Hamming ≤ 8. A side that can't
  be hashed downgrades to `.same(verified: false)` and is logged as unverified. Name alone never
  matches. Capture date is EXIF `DateTimeOriginal` → `DateTimeDigitized` → TIFF `DateTime` via
  ImageIO with `kCGImageSourceShouldCache: false` — never the file's mtime.
- **Stem**: name minus extension, lowercased; PNGs also lose a trailing `_` + 6–12 hex chars
  (upscaler suffix).
- **Rules** (`plan(incoming:candidates:)`, pure, unit-tested): A — incoming ORIGINAL vs existing
  ORIGINAL: same byte size and not newer → existing to `DUPLICATES/`, incoming takes its place;
  else incoming to `DUPLICATES/`. B — incoming ORIGINAL vs PNG(s): incoming goes in, every
  matching PNG to `Duplicate PNGs/` (A before B when both apply). C — passthrough. An incoming
  PNG matching an ORIGINAL → `Duplicate PNGs/`; PNG vs PNG unchanged.
- **Candidates** = destination top-level files with the same stem ∪ same capture second
  (`DestinationIndex`, built **once per batch**, bounded fan-out of 8, off-main; helper folders
  and subfolders are never scanned). Hashes are computed **lazily** only for pairs that already
  pass rules 1–3, through `HashCache` (JSON in Application Support, key `name|size|mtime`).
- **Execution**: `relocateExisting` moves a destination file into the helper folder (created on
  first use, `_1`/`_2`… on clash — `uniqueURL`), `divertIncoming` moves/copies the incoming file
  there, `placeIncoming` is the old code path (collision rules intact). Files are only ever moved
  with `FileManager.moveItem` / cloned-copied — never re-encoded. Outcomes carry `relocated`
  (callers pass them to `library.itemsMoved` so labels follow) and `duplicateLog` (also written to
  the unified log, category "Duplicates").
- Tests: `PhotoBrowserTests/DuplicateDetectionTests.swift` (see its README for adding the target).
- The whole enum is `nonisolated` — it runs inside the batch's detached task.

## 5d. Video delay for CarPlay — `PlaybackSettings`, `VideoPage.swift`

Settings → Playback → **Delay video** (Off / 1 s / 2 s / 3 s, `photoBrowser.videoDelay`). CarPlay
and Bluetooth add audio latency the phone can't measure, so sound trails the picture. With a delay
set, `ZoomableVideoController` plays an `AVMutableComposition` instead of the file: audio tracks
inserted at 0, the video track inserted at `delay` (`delayedItem`), so the picture is held back by
that much and lines up with the late audio. No re-encode, orientation carried over, the first
`delay` seconds are black. The player is created empty and the composition built async (asset
loads must not block the main thread on an external drive); everything that hangs off the item
(looping notification, frame-capture output, pitch, orientation, ready observation) moved into
`attachItem()`, called immediately for a plain file or after `replaceCurrentItem`. Frame capture,
stepping and Slo-Mo all work on the composition item.

## 6. Folder file-format filter — `Models.swift`, `FolderView.swift`

`FormatFilter` (`all/jpeg/png/heif/raw/gif/mov/mp4/avi`) matches on file **extension** (RAW
covers the common camera formats: DNG, CR2/CR3, NEF, ARW, RAF, RW2, ORF, …). Applied in
`FolderView.filtered` via `applyFormat` (hides subfolders while active), so it works across
normal/search/age/label views. It's added to the filter menu next to "Type", to the Clear
action, the "filters active" checks, and the empty-state ("No matches for this filter").

---

## 6b. Location filter — `FolderView.swift`, `MetadataLoader.swift` (place index), `Library.placeLabels`

A "Location" chip next to Year lists every place the folder's photos and videos were taken, with
counts ("Hauppauge, NY (53)", "Limerick, Ireland (50)", "London, UK (40)"), most first, plus "No
Location (n)". It rides on the **place index** search already used: each file's GPS (EXIF for
photos, the QuickTime ISO-6709 tag for videos — v2 of the index; v1 never read videos, so loading
it drops their "no GPS" verdicts) reduces to a ~1 km bin, cached on disk by `path|mtime|size`, and
each *bin* is reverse-geocoded once. The index now stores a **label** per bin alongside the
lowercased search text: `shortLabel` gives "City, ST" in the US (`administrativeArea` is the
abbreviation), "City, UK" for GB, "City, UAE", else "City, Country", falling back through county /
region / country when there's no town. Bins named before labels existed get re-geocoded once for
their label; a geocoder *error* (offline, throttled) stores nothing so the bin is retried, while a
spot the geocoder has no name for stores "" ("Unnamed place").

Loading is lazy — opening the menu or an active filter runs `Library.placeLabels`: bounded GPS
reads (12 concurrent, time-boxed, a timeout isn't cached), then the distinct unlabelled bins are
geocoded serially at 1.2 s each (`geocodeBins`), at most 60 per load, so a never-indexed travelled
folder shows what it can and names the rest next time; the menu shows "Reading locations… n of m" /
"Naming places… d of t" meanwhile. Same 8000-file ceiling as the capture-date pass. The filter
keeps subfolders visible (naming every place under every subfolder would geocode the whole
subtree); "Index Locations" (the search pass) now covers videos too.

**Caching and backup (Oct 18).** Three layers: the per-file GPS bins and per-bin names are the
persisted place index (`placeIndex.json` in Application Support, keyed by drive-relative
`path|mtime|size`, so they survive remounts and relaunches and never re-read or re-geocode); a
folder's *finished* Location result is kept in `Library.placeLabelsCache` (memory, keyed by
folder path + the exact file set, cleared with the listing cache on `contentDidChange` /
`evictListing`, and only stored when every located file got a name, so a partial offline result
is retried) — reopening the menu is instant; and every metadata backup now writes the whole index
as **`places.json`** beside `metadata.json` (`MetadataLoader.placeIndexForBackup`), which Restore
merges back (`restorePlaceIndex` — adds unknown files and unnamed bins, never overwrites, then
`contentDidChange` so menus refresh). Backups without the file (pre-Oct 2026) restore as before.
Tags need no extra cache: `Library.tags` is in memory and in the bulk store, and the Tags menu's
counts are a scan of that dictionary; they're in `metadata.json` since the tags commit.

---

## 6c. Tags — `Library.tags`, `InfoPanel.tagsSection`, the Tags chip in `FolderView`

Per-file tags, added one at a time in the info panel's "Tags" section just below the caption:
the file's tags as chips (✕ removes one), a field + Add (Return adds too), and one-tap suggestions
from tags already in use anywhere (prefix-matched to what's typed). `Library.tags` is
`path → [tag]` in the bulk JSON store ("tags"), with `normalizedTag` (trimmed, inner whitespace
collapsed, no leading "#") and case-insensitive uniqueness per file. It has full parity with
captions: re-keyed by `applyRemap` / `itemsMoved` (`moveDict`) / `forgetMetadata` (`pruneKeys`),
persisted in the remap block, in the metadata backup (`MetadataSnapshot.tags` — *optional* so
backups made before tags existed still decode; `MetadataCategory.tags` for Drive Health's orphan
list), and matched by the index search. Changes bump `labelsVersion`.

The **Tags chip** (after Location) lists every tag under the folder *and its subfolders* with
counts (`tagCounts(under:)`, case-insensitive merge, most used first). **Several tags can be on
at once** (`tagFilters: Set<String>`, toggled by `toggleTag`); a file must carry **all** of them
(`taggedPaths(under:tags:)`), like the Categories filter, and while any are selected the menu's
counts come from `tagCounts(under:having:)` — what each further tag would narrow the selection
to (selected tags stay listed; others at zero drop out). Tags are a mode like Favorites:
`labeledEntries` gathers the tagged files from the whole subtree (the "labels" task), honouring
Type and the search box; the other modes step aside, and Favorites / To AI / Edited clear it.
Header subtitle "Tag: x" / "Tags: x, y"; chip "Tag: x" / "Tags: 2"; "Clear Tags" at the top of
the menu; the chip-bar Clear resets it too. **"No Tags"** (first menu item, `noTagsFilter`) shows
every photo/video under the folder with no tag yet — `unlabeledMedia(under:labeled:)` with
`taggedPathSet`, the same walk as the labels' "(No Label)" — so untagged work is easy to find.
The editor itself is `TagEditor` (chips + field + suggestions, a `Group` of rows), shared by the
info panel and both clean-up screens (`FrameCleanupView.tagRow`, under the card, keyed on the
item), so tags can be added while swiping through. Folders can be favorited too: the folder
context menu has Favorite/Unfavorite (Get Info had it already), the tile shows the heart, and the
Favorites mode lists them (its Folders sub-filter).

**Bulk tagging:** in selection mode, More ▸ **Tags** has "Add Tag…" (an alert with a text field,
presented deferred per constraint #4) that tags every selected item at once, plus the existing
tags (`allTags`, first 30) as toggle rows — checked when every selected item carries one; tapping
adds it to all, or removes it from all when they all have it. `Library.addTag(_:to:)` /
`removeTag(_:from:)` take `[URL]` and save once per batch; folders can be tagged too.

**Chip bar order (Oct 18):** Favorites, Type, Format, Sort, Year, To AI, Edited, Labels, then
Age / Categories / Location / Tags / Clear (or "Show:" in a label mode). Sort moved from the
toolbar into the bar — on a phone the toolbar overflowed it into "…". Type now applies in the
Favorites / To AI modes too (it's always visible); Year stays hidden in those modes, which don't
apply it.

---

## 6h. Tags shared with Photo Browser for Mac — `SharedTags.swift`, `mac/shared_tags.py` (Oct 26, 2026)

The app's tags and Photo Browser for Mac's are one set. **Where:** `<drive>/.Photo Browser Metadata/shared-tags.json`
(the metadata-backup folder at the app's root), `{"format", "version", "id", "updated", "by",
"files": {drive-relative path: [tag]}}` — the same key for a file on the Mac (`/Volumes/SSD/…`) and
here (`…/userfsd/<UUID>/SSD/…`). Tags are stored as `normalizedTag` makes them and compared ignoring
case on both sides; hidden paths (`.Trash`…) are never in it; Photo Browser for Mac writes keys NFC (Swift's
String equality is canonical, so NFD keys here match).

**Why a file on the drive, merged three ways.** The SSD is plugged into one device at a time, so
there is never a second writer to race. Photo Browser for Mac edits the drive's file directly — while the
drive is on the Mac it *is* the copy of record. The app keeps its own `Library.tags` (everything
else reads it) and `syncDriveTags` merges: for each path, a side that left the last-agreed state
alone takes the other side's tags; when both changed, removals from either side go and additions
from both stay (`SharedTags.merge`). The last-agreed state (`tagSyncBases`, bulk store
"tagSyncBase") is kept **by the file's `id`**, not by root path — the root path changes on every
replug (new mount UUID), which would have turned every sync into a no-history union and stopped Mac
removals from ever reaching the phone. No base for the file's id (new file, a drive never synced,
Photo Browser for Mac restarted a damaged file with a new id) → plain union, never a removal: a lost file can't
wipe tags. Timestamps were considered and rejected: last-writer-wins per path loses one side of a
both-changed file and depends on two clocks.

**When the app syncs:** `chooseFolder` / `restoreLastFolder` / a reconnect under a new mount path
(1 s later), every return to the foreground (the drive may have been on the Mac), 2 s after any tag
change (`noteTagsEdited` — from `addTag`/`removeTag` and from `persistAllPathKeyed`, which covers
moves, renames, prunes and backup restores), and on the way to the background (`flushTagSync`, under
a background-task window, saving the base before it closes). Coalesced (`scheduleTagSync`); one at a
time (`tagSyncRunning` / `tagSyncAgain`); an entry edited while a sync was reading is left for the next
one. Reading/merging/writing is detached; the write goes through `DriveWriter.writeDataSync`. A sync
that brings changes shows a toast ("Tags from Photo Browser for Mac: 12 files updated") and bumps
`labelsVersion`. Drive Health ▸ Metadata safety has **Sync Tags with Photo Browser for Mac** and the last
result (`tagSyncStatus`).

**Photo Browser for Mac** (`shared_tags.TagStore`): a drive file's table is found per folder by walking up to
the nearest folder holding `.Photo Browser Metadata` (else the volume root), cached per folder; files
on the Mac's own disk go into `~/Library/Application Support/Photo Browser for Mac/tags.json` (absolute keys)
and travel with Move/Copy (`Transfer` now reports `placed` (original → where its copy landed, incl.
"name (1)" and a renamed `.incoming` folder) and `trashed_paths`; `MainWindow._carry_tags` copies tags
over and drops the trashed originals'). The file is re-read when its mtime/size change (checked at most
every 2 s, forced before every edit). Writing: APFS temp + fsync + `os.replace`; exFAT in place (Mac tools
never rename or fsync there) — a torn file reads as damaged and is restarted with a new id. UI: ⌘T /
header button / right-click ▸ Tags ▸ Add Tags… open `TagDialog` (type, commas, completer for the last
segment; chips toggle on all / ✕ off all / "3/12" partial); right-click ▸ Tags lists every tag with
ticks; folders in a selection expand to their files on a thread (`expand_files`, hidden/bundles/
sidecars skipped); the sidebar's Tags section (counts, colour dot from a CRC of the folded name) opens
`photo-browser://tag/<name>` (a `TagScanner` collection), takes file drops, and renames / removes a tag
everywhere; `tag:x` / `#x` in a search field opens the same collection; tiles show a pill (dots + first
tag), list rows chips, the status line a single selection's tags; Move to Trash drops the tags.

**Sticky tags — they travel inside the file (Oct 26, 2026).** Path-keyed tables lose a file's tags
when something else moves or copies it (Finder, the Files app, `cp`). So each file also carries its tags
in a **private extended attribute**, `com.photobrowser.tags` (JSON `{"path": drive-relative key (absolute
for the Mac's own disk), "tags": [...]}`: where the file was and what it carried when last written) —
never on exFAT, where macOS writes `._` files. Finder, the Files app, cp/mv and ditto keep any extended
attribute through a copy or move; iCloud Drive and some cloud folders keep only a whitelist (Finder tags
yes, a private one no) — accepted. **Why private, not Finder's tags:** the first cut wrote Finder's own
`_kMDItemUserTags` too (Finder/Spotlight visibility, Finder edits flowing in), but that made every
existing Finder tag ("Red", "Work") a Photo Browser tag and put Photo Browser's tags all over Finder; the
user chose a private field the same day. Finder's tags are now never read except to take off ones that
build wrote (`ours_in_finder` / `isOursInFinder`: exactly the marker's tags, none coloured), and kept
across in-place rewrites like any other attribute. The marker is what tells the cases apart
(`SharedTags.reconcile` / `TagStore.apply_carried`, kept identical — `test_reconcile_parity.py` checks them
against each other): marker at another path → the file arrived from elsewhere: adopt its tags (union with
any here), and if nothing is at the old path any more it was a move, so drop the old entry; marker for this
very path on a file the store has nothing for → it came back (Put Back from a Trash, which dropped its
tags): restore them — only for an *arriving* file (`arrived:`), never while a sync writes out the store's own
removals; otherwise the store is the record and the marker follows it. **Who writes:** Photo Browser for Mac on
every edit (`TagStore._edit`, so a removal clears the marker at once) and when a folder is opened
(`check_carried` reads on a thread, applies on the UI thread); the app at each sync for every key whose
tags changed since the base — all of them once (`Base.markers`, nil in bases from the Finder-tag build, so
that pass also takes those Finder tags off) — and for files new to the index after a walk or patch
(`adoptCarriedTags`, diffing old vs new index, only under the patched folders for a patch; skipped with
no earlier index, so a first-ever walk never reads the whole drive). In-place rewrites keep the attributes (`carriedAttributes`/`restoreAttributes` around `replaceItemAt` in
`MediaEditing.replaceInPlace`, the capture-date/location writers, `PhotoEditorIO.promote`); the Mac
companion's ExifTool now writes with `-overwrite_original_in_place`, which keeps them too. Python has
no `os.getxattr` on macOS — `shared_tags` calls libc through ctypes (Linux tests use `user.*`).

**Copies and edits carry tags.** The app's copies (Copy to Folder, the viewer's copy, Clean Up's copy)
now get the original's tags (`Library.copyTags`; a copied folder's files theirs) — the one label that goes
with a copy. So do new photos made from one: the photo editor's **Save as New** (`PhotoEditorView.performSave`;
Overwrite keeps the file, or re-keys it with `itemMoved` on a container change), **Edit / Extend with AI**
results kept from the review (`AIResultsView.keep`, `.edit(original:)`) or saved later by recovery
(`resumePendingAIEdits`, which now also marks them AI-generated with model and prompt — it didn't, so
recovered images had no AI badge), and images saved from the **Astria.ai Browser** whose prompt was an
edit started here (`astriaPromptSources`: prompt id → original path, noted when Astria accepts the prompt
in `pendingRecorder`, remapped with moves; prompts from Astria's website, Create, or before Oct 26 have
no source). Crop/rotate/resize, upscales and metadata writes replace the file in place, so its tags stay. Photo Browser for Mac's transfers already did (`carry`). **AirDrop:** `airdrop_to_iphone._add_tags` puts
`<top>/.photobrowser-tags.json` (the tables' tags + Finder tags, keyed inside the top folder) in the
`.pbgallery`; `ReceivedArchivesView` → `Library.applyArchiveTags` applies and removes it (`Archiver.peek`
doesn't count it).

**Backups.** The metadata backup (`backUpMetadata`, manual and automatic) syncs with the drive's tag
file first, so Photo Browser for Mac's latest tags are in it (they were already in the snapshot's `tags`; the
drive copy sits in the same `.Photo Browser Metadata` folder). Photo Browser for Mac keeps a copy of each tag
table before its first change of a day in `~/Library/Application Support/Photo Browser for Mac/Tag Backups/<drive or
This Mac>/` (last 14).

---

**Favorites and To AI ride along (Nov 3, 2026).** The shared file has a second table, `labels` (drive path →
["favorite", "ai"]) — the app's `favorites` / `aiLabels` — merged by `SharedTags.sync` three ways against the same
base (`Base.labels`, nil for bases saved before → the first sync combines and removes nothing), written whenever
either table differs, applied back to the sets in `syncDriveTags` (an item edited during the sync waits for the
next). Every favorite/To AI setter calls `noteTagsEdited()` so the drive follows. Deliberately *not* reserved tags:
those would surface in every tag list, count and filter on both sides. Not carried in the file's own marker xattr,
so a Finder move leaves them behind (as it always did on the iPhone). Photo Browser for Mac: `TagFile.labels` (hidden keys
skipped on read), `TagStore.labels / set_label / files_labelled / label_count / carry_labels`, `forget` drops them;
transfers carry them only for items that were moved (`_carry_tags`: originals that went to the Trash, or inside
one), never for copies — the app's rule. UI: right-click Favorite/To AI, Photos ▸ ⇧⌘F/⇧⌘A (toggle: off when all
have it), sidebar **Labels** (counts; drop to add), `LABEL` collections (`LabelScanner`), tile badges
(`draw_labels`: grid top-right of the picture, Photos view bottom-left past a video's length), the viewer's buttons.

## 6i. Batch crop — `BatchCrop.swift`, `mac/batch_crop.py`, `mac/crop_window.py` (Oct 29, 2026)

Crop one photo, put the same crop on many, and tag every one of them "cropped" — on the iPhone and in
Photo Browser for Mac.

- **iPhone.** Select photos ▸ More ▸ **Crop…** opens `BatchCropView`: the crop box (`CropOverlay`, the
  photo editor's — now shared, with side handles in Freeform so one side can be trimmed alone) over the
  first photo, the editor's ratios (Freeform, Original, 1:1, 4:5, 3:2, 16:9), quarter turns, **Last
  Crop**, and a strip of the selection — tap one to see the same crop on it. **Crop All** writes each in
  place through `MediaEditing.applyPhotoInPlace` (EXIF, capture date, HDR and the carried tag attribute
  kept, as for any crop), tags them "cropped", and remembers the crop. GIFs (animation) and RAWs (no RAW
  writer) are left out.
- **The crop travels as fractions** (`CropSpec`: turn + normalized top-left rect within the turned
  photo, the convention of `applyPhotoInPlace` and `EditRecipe.cropRect`), so it lands on the same spot
  of a photo of another size. A fixed ratio (`keepsShape`) keeps its own pixel shape on a photo shaped
  differently from the one it was drawn on: same center, as large as the fractions allow, kept inside.
  `CropSpec.rect(forWidth:height:)` and `batch_crop.CropSpec.rect_for` are the same arithmetic — change
  both or neither.
- **"cropped" everywhere a crop is saved.** The Edit screen (`MediaEditorView`, photos and videos) and
  the photo editor (overwrite or Save as New) also tag a file "cropped" when the crop trims something
  (a box within 0.4% of every edge is no crop), and a photo's crop becomes `Library.lastCrop` (bulk
  store `lastCrop`). The photo editor only offers a crop with no turn, flip, straighten or keystone as
  the Last Crop — its own turn runs the other way round in Core Image's Y-up space, so it isn't carried.
- **Photo Browser for Mac.** Right-click photos ▸ **Crop…** / **Crop N Photos…**: the same box, ratios, turns and
  Last Crop (kept in Photo Browser for Mac's settings), ‹ › to step through the selection. Pillow (pillow-heif for
  HEIC) rewrites each photo: upright first (EXIF orientation baked in, then 1), turn, crop, saved in its
  own format with its EXIF (pixel size updated), ICC profile and XMP (orientation and size fixed); a
  TIFF keeps its descriptive tags. The new bytes are made and decoded again in memory first, so a photo
  that can't be read or encoded is untouched. APFS: hidden temp beside it + its extended attributes
  (the carried tags, "where from") + rename; exFAT: written into the file in place (no rename on exFAT,
  CLAUDE.md #12). The modified and created dates are put back, so Photo Browser for Mac drops those thumbnails
  itself (`Thumbnails.forget` — its cache key is path + modified date). Not carried by Pillow: HDR gain
  maps (HDR photos come out standard range on the Mac) and a JPEG's extra MPF pictures.

## 6j. Folder tags — `FolderTags.swift`, `mac/photo_browser.py` (Oct 29, 2026)

A folder carries tags of its own. Its path is a key in `Library.tags` and in the drive's shared tag file
like any file's, so nothing new had to be built for it to sync, re-key on move/rename (`itemsMoved`
re-keys a folder's own path as well as its subtree), survive the trash, or show up in the Tags filter
(`taggedPaths` → `labeledEntries` hands back folder entries from the index; tap one to open it).

- **The question.** Whenever a tag goes on folders — or comes off — the person is asked whether the files
  inside them (any depth; hidden files and the downloaders' sidecars left out) change too: "Folder and
  Items Inside" / "Folder Only" / Cancel. Only the files the change would touch are counted, and when there
  are none nothing is asked. iPhone: `Library.folderTagQuestion` + the `folderTagPrompt` alert, from the
  folder long-press Tags menu, the selection bar, "Add Tag…" and the folder's Get Info (`TagEditor`'s
  `onChange`); files inside come from the drive index (`filesInside`), else a walk. Photo Browser for Mac:
  `ask_inside` from the right-click Tags menu, ⌘T (asked before the window opens — it then works on the
  folder, or the folder and its files), Remove All Tags and drops on a sidebar tag.
- **Carried.** A folder carries the `com.photobrowser.tags` marker like a file (not on exFAT), so a folder
  moved by Finder or Files keeps its tags: Photo Browser for Mac squares folders too when a folder is opened
  (`check_carried`, `read_folder`), and the app's `adoptCarriedTags` now includes folders new to the
  index. Photo Browser for Mac's transfers report placed folders (`Transfer.placed`), so a moved or copied folder
  — and its subfolders — keep their own tags.
- **Shown.** Photo Browser for Mac: the tag pill on folder tiles, chips in the list view, the status line, the
  sidebar counts and tag collections. iPhone: checked in the Tags menu, in folder Get Info, counted in
  the Tags chip, and listed in the Tags filter. (iPhone tiles show no tags for files either.)

## 6k. Photo Browser for Mac video thumbnails — `mac/thumb_helper.swift` (Oct 29, 2026)

Video thumbnails used to come only from `qlmanage`, a dozen files per run on one thread: Quick Look
started afresh for every run and nothing appeared until the whole dozen was done, so a folder of videos
filled in slowly. Now `_FrameRunner` keeps `thumb_helper.swift` running (built once with `xcrun swiftc
-swift-version 5` into `~/Library/Caches/PhotoBrowser/`, like the AirDrop helper; bundled as a resource in
the .app) and talks to it in JSON lines: AVFoundation frames (a tenth of the way in, at most 1 s; HDR
tone-mapped) and ImageIO previews (RAW), written as JPEGs straight into the thumbnail cache.

- At most 4 in flight; each result shows at once. On-screen requests go first, newest first; prefetches
  wait 0.2 s (so a fresh listing's first paint beats a prefetch queued before it) and are dropped once
  their listing is left. A prefetch that becomes visible is promoted.
- Fallbacks to Quick Look (now 4 files a run, so it streams too): while the helper builds, without
  Xcode's tools, for a file the helper can't read, after 30 s on one file, or when the helper keeps dying
  (10 restarts). Files in flight when it died are retried one at a time, so only the culprit goes without.
- Tested with a stand-in speaking the same protocol (`PHOTO_BROWSER_THUMB_HELPER` names one); the Swift
  itself is built on first use on the Mac.

## 6l. Photo Browser for Mac AI Upscale 2× — `mac/ai_upscale.py`, `mac/upscale_window.py` (Oct 30, 2026)

True AI upscaling on the Mac: Real-ESRGAN (realesrgan-ncnn-vulkan, Vulkan via MoltenVK on the GPU), local
only. The engine isn't shipped — it's found in the free Upscayl app (searched inside the bundle for
`upscayl-bin` and any folder of `.param`/`.bin` models, since Upscayl's layout isn't documented), in
`~/Library/Application Support/Photo Browser for Mac/Real-ESRGAN`, on the PATH, or picked by hand (QSettings
`upscale/engine`). Model: `PREFERRED` order (upscayl-standard-4x, realesrgan-x4plus, …), never anime /
digital-art. The network's 4× result is Lanczos'd to exactly 2× (`-s` must match the model's own factor).
Saved through `batch_crop.open_upright` / `encode_like` / `write_in_place` (split out of the crop's
`render` for this), so format, EXIF, ICC, XMP, the tag marker and dates are kept; tagged "upscaled".
Over 12.3 MP is skipped (the 4× pass would be ~200 MP).

Asked first (`upscale_window.ask_how`, QSettings `upscale/save`, Save as New the first time): **Replace** (in
place) or **Save as New** — `batch_crop.write_beside` writes "name (upscaled).ext" / "(upscaled 2)" next to the
original, never replacing anything (temp + fsync + `os.link`, which fails on a taken name; exFAT: created
under its name, no attributes copied since they'd become `._` files), with the original's xattrs *except* the
tag marker, its mode and its created/modified dates; Photo Browser for Mac then `carry`s the original's tags to it
and adds "upscaled" (the marker is rewritten by the store for the new path).

Options (Oct 30, `UpscaleOptions`; QSettings `upscale/model`, `upscale/texture`): the model (`photo_models`,
`MODEL_NOTES`, `with_model`) and **Keep texture** — `Image.blend` of the network's 2× with a Lanczos 2× of
the original (default 0.25): the networks are trained to denoise, so grain goes; blending puts that share of
the original's grain back while keeping most of the hallucinated sharpness (adding only the original's
high-pass instead would double edges). Speed: the 4× intermediate comes back as `-f jpg` (stb, quality 100,
no chroma subsampling) for opaque photos — PNG write + read of 192 MP was as slow as the pass — and
`draft()` decodes it at half size (= the 2× target) in the JPEG decoder; the input PNG is `compress_level=1`;
`-t` 256/400/512 by RAM (the engine's auto pick tops out at 200), retried once at auto (`_tile_failed`, for
the session) on failure or a black result (`_looks_blank`); `lanes()` = 2 with ≥ 15 GB and several photos —
`UpscaleRun` runs that many worker threads off one queue, the bar sums the photos in hand.

Progress (Oct 30): the engine runs under `Popen` with stderr read line by line — realesrgan-ncnn-vulkan /
upscayl-bin print "NN.NN%" per tile (what Upscayl's own UI reads). `upscale` reports stages per photo —
read (0–4%), the pass (4–92%, by those percentages), save — and the window's bar (0–1000) shows
(photos done + this one's fraction) / n, never backwards within a photo, with the time left after 3 s.
An engine that prints no percentages gets a time-based estimate (mean of the passes timed so far, 30 s
for the first, capped at 95% of the pass). Stop kills the engine at once (`Stopped`, photo untouched)
instead of waiting for the photo in hand.

Considered and not used: Apple's VideoToolbox ML super-resolution (`VTSuperResolutionScalerConfiguration`,
input type image) — built in, but stills are limited to 1920 px tall on macOS (tiling needed) and its API
couldn't be checked from the sandbox this was written in; worth revisiting for a no-install path (and for
the iPhone, whose "AI Upscale" is Lanczos + denoise + sharpen, not a network).

**Large photos (Nov 3, 2026).** Over `MAX_PIXELS` (12.3 MP) was a hard skip; now it's "already large",
skipped unless `allow_large` (the options window: a warning from header sizes — `size_of`, `estimate` =
output pixels × a per-format rate at the saved quality (JPEG 0.9, HEIC 0.35, WebP 0.6, PNG 2.4 B/px), at
least 2× the original — and, for a mixed selection, an "Upscale the N large photos too" box; a single photo
picked with the warning showing is a yes). Large ones go through `_tiled`: 3,000 px cores with 48 px of the
photo around each for context, only the core kept, texture blended per tile — measured identical to a
one-pass upscale within 1.5/255 mean on a test photo (`test_upscale_large`), so no seams. Hard limits
(`too_large`): result ≤ 400 MP (the canvas plus `encode_like`'s verifying decode ≈ 2.4 GB) and sides ≤ 65,500
(JPEG) / 16,383 (WebP). **A bug this found**: Pillow refuses images over 2 × `MAX_IMAGE_PIXELS` (≈179 MP)
as decompression bombs, and a 12 MP photo's 4× pass is ~195 MP — so the engine's result for a full-size
iPhone photo didn't open. `ai_upscale` raises the limit to 600 M (our own photos and the engine's output,
never downloads). A very wide panorama's 4× pass would also pass JPEG's 65,500 px: `_network` asks the
engine for PNG then. Social downloads (`social.upscale_photo`) still leave large photos alone.

## 6m. Photo Browser for Mac: each folder's own look, and the freeze in big moves — `mac/photo_browser.py` (Oct 30, 2026)

**View memory (`FolderViews`).** Every place a pane shows keeps the look it was last shown in — mode
(icons/list) and sort — recorded when a pane leaves it (and on every explicit change), restored when a
pane arrives (`Pane.go` / `_show_results` → `_restore_view`). Recording on *leave* is the point: a folder
whose look was only inherited still has to come back that way after Back, which "remember explicit
choices only" gets wrong. A place never shown inherits the look on screen. One store for both panes,
in QSettings `views` (JSON, last 1,000, LRU; search results session-only); collections keep the
results sort, folders the folder sort. `{role}/mode` / `{role}/sort` stay as the pane's current look.

**The freeze.** Moving many *loose* selected files: each top is trashed as it finishes, every removal
shrank the selection, and each `selectionChanged` ran `update_actions` + `update_status` synchronously
— both re-reading the whole selection (`os.path.isfile`/`getsize` per item, plus an O(n²)
`p not in files`). Measured offscreen, 1,500 selected 2 KB files: the window couldn't take an event for
**44.8 s** (the copy itself took 14 s); now the longest stall is ~0.3–0.9 s and the run takes ~6 s.
Fixes: `selection_changed` is coalesced (60 ms); `Pane.selection()` reads paths, kinds and sizes from
the model in one pass over the selection's row ranges (no disk); a move clears its originals from the
selection when it starts (`MainWindow._deselect`); transfer progress and log lines are batched to the
panel (200 ms — `QProgressBar.setValue` repaints the whole window synchronously); free space is read
at most every 3 s; a folder's sizes/thumbnail prefetch run once per burst of `directoryLoaded` (which
QFileSystemModel emits on every re-list of a changing folder — once a second while `TRANSFERRING`);
folder-size results re-sort/re-filter once per burst, not per folder; `check_carried` stands aside
while a transfer runs (re-run after); `TagStore.forget` makes one pass per table (5,000 trashed paths
against a 22,500-key table: 4 s → 44 ms, on the UI thread at the end of a move). What's left under a
~300 files/s stress is Qt re-listing and repainting both panes; real photos arrive far slower.
Checked and ruled out offscreen: the thumbnail pool and the GIL switch interval made no measurable
difference.

## 6n. Photo Browser for Mac selection box — `BoxSelect` in `mac/photo_browser.py` (Oct 30, 2026)

Qt only starts a rubber band where `indexAt` finds nothing, and a grid tile's item rect is its whole cell,
so with tiles reaching their neighbours the only place a box could start was the leftover strip at the
right edge (and the list view, a QTreeView, never draws one). `BoxSelect` (a mixin on `GridView` and
`ListView`) takes left presses off the item's *body* — for a tile, where `GridDelegate` last drew its
picture and name (`bodies`, relative to the cell; the icon-and-name column until painted); for a row,
the name column up to the end of the name — and draws its own `QRubberBand`, selecting whole rows whose
`box_rect` it touches (a tile's picture-and-name column; a row's full width), ⇧ = Select / ⌘ = Toggle
against the selection at the press, auto-scrolling past the edges. Item rects are cached once per box
(content coordinates via `horizontalOffset`/`verticalOffset`; re-cached if the row count changes).
A press in a tile's blank space that never becomes a box is replayed to Qt as a click, so it still
selects that tile; double-click, the context menu, drops (whole cell) and drags from a body are Qt's.
Not overriding `indexAt` is deliberate: `QTreeView::setSelection` and drop targeting call it.

## 6o. Photo Browser for Mac Erase Area — `mac/retouch.py`, `mac/erase_window.py` (Oct 30, 2026)

For watermarks the person added by mistake (and stamps, blemishes): boxes as fractions (`EraseSpec`, like
`CropSpec`), so one set fits a batch. It erases what's boxed — there's deliberately no detection of
watermarks on its own.

**Finding the mark** (`_find`): luminance vs a background median taken at 1/`_scale` (side // 300) over 9 coarse
pixels (~36 px at 1200 px — a median at full scale with a stroke-sized window missed bold strokes'
centres); only the dominant sign counts (a white mark is lighter; a photo edge strays both ways); then up to
4 rounds of re-estimating the background from what isn't the mark (membrane fill across it, box-blurred so a
missed island stands out — unblurred, a known pixel is its own background and the loop does nothing), grown
by side // 400 px for the soft edges. Threshold 40 − 32 × sensitivity, default 0.35: on a busy synthetic
photo 0.5 took 17 % of the box as "mark" vs 11 % at 0.35, with the whole mark caught either way.

**Taking it out** (`_take_out`): a one-colour mark at opacity α left `(1 − α)·photo + α·ink` (ink 255 or 0 by
the sign); α = median of (pixel − bg)/(ink − bg) over the stroke centres (eroded 1 px), kept when
0.06 < α < 0.85 and the un-blended centres sit closer to the background than the marked ones did — those
pixels are then the photo itself, not a fill. Measured on synthetic white 59 % text: mean error in the box
15.5 → 1.5 with fill only → 0.8 with un-blending.

**Filling** (`fill`): membrane (Laplace) fill, coarse to fine — 2×2 averages of known pixels down, the
coarse answer up, 30 Jacobi passes per level — on the area around the marks only; then the photo's own grain
(`_grain`: high-pass beside the hole, above/below/sides, clipped to 2.5× its robust spread so no edge comes
along). Synthetic noise of the right strength still looked plastic; copied grain doesn't.

Saving through `batch_crop` (`encode_like`, `write_in_place` / `write_beside` "… (retouched)"); Photo Browser for Mac
carries tags to new photos and adds "retouched". numpy is new in `mac/requirements.txt` (the launchers now
check for it; the menu says how to install it into an older `.venv`).

## 6p. Photo Browser for Mac Photos view, viewer and Export All Frames — `mac/media_viewer.py`, `mac/media_info.py`, `mac/frame_export.py` (Nov 3, 2026)

**Photos view** (`PhotoDelegate`, mode "photos" in `Pane`): the same `GridView` and model as Icons with
another delegate — no second view to keep in step. `cell_size` makes the columns fill the viewport
(`cols = round(width / slider px)`, side = width // cols), and `resizeEvent` re-lays out, so there's never a
ragged right edge. Folder covers and video lengths are `_Facts` — a small thread pool keyed by (path, mtime)
that signals `ready`, after which the grid repaints; painting never touches the disk. Drag-select from an
unselected tile (`on_body` is "is it selected" in this mode): with tiles edge to edge there's no blank space
to start a box from, which is what Icons relies on.

**Viewer** (`MediaViewer`): a top-level window per open, holding a path list (the listing's photos and videos,
or the selection when several are picked). It never touches files: `Hooks` carries trash / tags / reveal /
export / save frame from the pane, so search results and collections work the same. Photos decode on worker
threads (`_ImageLoader`, Qt's reader, then Pillow for what Qt can't) with an LRU of neighbours. Video is
QtMultimedia; PySide6 wheels without it (and this sandbox) get the poster and Open With. The Info panel's
labels are taken off the panel at once (`setParent(None)`), not left to `deleteLater` — otherwise a refill
before the event loop ran drew both sets on top of each other.

**`media_info`** reads MP4/MOV boxes by seeking (mvhd length/date, the video `tkhd` size and turn, mdhd+stts
frame rate, QuickTime's `creationdate` with its zone), so a 4 GB file costs a few small reads, and Pillow EXIF
for photos. Cached by (path, mtime_ns, size).

**Frames** port `FileActions.exportAllFrames` / `encodeFrame` / `standardRangeFrame` into `video_helper.swift`
(`frame`, `frames`: CIToneMapHeadroom on macOS 15+, else the iPhone's softened HDR curve; 1.5× Lanczos; HEIC;
capture date). Output is line-based ("total N", "progress i N", "error …") for the window's bar. ffmpeg is the
fallback (JPEG, `zscale`+`tonemap` when built in). **Resume differs from the iPhone on purpose**: iOS keeps a
per-video checkpoint and otherwise writes into the same-named folder, skipping names already there — so a
second export at another rate kept the first's frames under its indexes and added its own after them, two
rates mixed in one folder. Here the folder carries `.frames-export.json`
(video name + size, rate, colour) while an export runs; only an exact match resumes (`_resume_index`: the
unbroken run from 0, less two that may have been mid-write), anything else goes to "<name> 2". On exFAT the
helper writes frames in place (`direct`, no rename — CLAUDE.md #12); elsewhere temp → rename.

**The viewer, reworked (Nov 3, 2026).** The bars were translucent overlays: they hid the top and bottom of every
photo, and on the Mac `QVideoWidget` is a native surface Qt draws *above* any widget laid over it — so a video's
scrubber and play/pause, though built, were never seen. Now the bars are in the layout, above and below the
stage. The window fits each item (`_fit_to`): within `box` — Photo Browser for Mac's window geometry, passed by
`view_media`; the size a hand resize leaves (`resizeEvent`: a size that isn't our `_fit_target`) — minus the bars
and the Info panel, keeping its centre (first time: Photo Browser for Mac's), kept on screen (`available_geometry`,
patchable for tests). The bars' minimum widths limit how narrow it can go (top ≈ 382 px, bottom ≈ 333): All
Frames moved into ⋯ and the video controls are two rows (full-width scrubber, then buttons) so a 9:16 video in an
820-px-tall window fits without side bars. Photos fill the stage (the old 100 % cap left small photos framed).
Video zoom: fitted, `QVideoWidget` (fast); zoomed, the player's output moves to a `QGraphicsVideoItem` in a
`QGraphicsView` (scaled/dragged like a photo) and back at fit — untested here (no QtMultimedia in the sandbox).
The scrubber (`_Scrubber`) jumps to a click, pauses while dragged, tooltips the time. Badges: `media_info.res_label`
(long side: 8K ≥ 7680, 4K ≥ 3840, 1440p ≥ 2560, 1080p ≥ 1920, 720p ≥ 1280, 480p ≥ 854) and HDR from the video
track's sample entry (`colr` nclx transfer 16/18, Dolby Vision boxes) or a photo's first megabyte (Apple / ISO /
Ultra HDR gain-map markers, nclx 16/18), off the main thread. Notes go in the count line (`say`), never over the
picture. ♡ / ✦ through `Hooks.labels_of` / `set_label`.

**HDR drawn by macOS, and full-height windows (Nov 3, 2026).** An HDR (HLG) iPhone video looked brighter and
harsher in the viewer than in QuickTime Player: since Qt 6.5, Qt Multimedia on the Mac decodes with **FFmpeg**,
not AVFoundation, and maps HDR to standard range with its own shaders; Qt's HEIC reader also gives only an HDR
photo's standard-range base picture. Tuning Qt can't reach QuickTime's look, so the picture is now drawn by
macOS: `viewer_surface.swift`, a Swift **library** (`swiftc -emit-library`, the first in-process one — the other
helpers are separate processes) built in the background at launch (`viewer_surface.prepare()`) into
`~/Library/Caches/PhotoBrowser/libviewer_surface.dylib` and loaded with **ctypes** (no PyObjC). Python calls a C
interface (`pbv_*`); every call is on Qt's thread, which is the main thread AppKit needs (`MainActor.assumeIsolated`
in each entry point — it traps rather than race if that's ever broken).

- **How it sits in Qt.** `_NativeStage` is a widget made native (`winId()`, with `WA_DontCreateNativeAncestors`
  so only it is); its NSView gets a `PassThroughView` subview holding an `AVPlayerLayer`-backed view and an
  `NSImageView`. `hitTest` returns nil, so clicks, drags, scrolls and pinches all land on Qt's view — taps,
  double-clicks, swipes and zoom stay in Python. Qt keeps the geometry (`picture_rect`: fit, zoom about a point,
  pan with the edges clamped) and sends the rect (`pbv_set_rect`); the surface never decides layout.
- **Videos**: `AVPlayer` + `AVPlayerLayer` — QuickTime's own path, HDR (EDR) where the display has headroom,
  tone-mapped by the system where not. Exact seeks are chased one at a time (`nextSeek`, a generation number so a
  seek cancelled by a video change can't wedge it); loop is done natively at the end notification; the frame
  step is `AVPlayerItem.step(byCount:)` (as the iPhone, CLAUDE.md #8). A 50 ms timer (`_VideoStage._tick`) reads
  position/length/playing/ended for the bars. **Qt's player stays as the fallback**: MKV/WebM/AVI/WMV/FLV go
  straight to it (`QT_ONLY`), anything AVFoundation reports `failed` is handed over, and so is everything while
  the library isn't built (or the Command Line Tools are missing, or the build failed — `viewer_surface.log`,
  not retried until the source changes). Qt's player signals are ignored unless it's the one playing — a late
  "stopped" from the previous video otherwise flipped the play button while macOS played the next.
- **HDR photos**: `media_info.image_hdr` (unchanged) decides; Qt's standard-range picture shows first, then the
  surface's — `CIImage(contentsOf:, [.expandToHDR])` (gain map applied, macOS 14+; HLG/PQ read as extended range),
  scaled to ≤ 24 MP (`MAX_HDR_PIXELS`: it's held as half floats, 8 bytes a pixel), rendered extended-linear
  Display P3, shown by an `NSImageView` with `preferredImageDynamicRange = .high` (set by KVC after `responds(to:)`,
  so the library still builds — and videos still work — with an SDK or macOS that lacks it). A photo zoomed
  before its HDR version arrived stays on Qt's. SDR photos stay on Qt (the read-ahead cache).
  **Fixed Nov 5 — HDR photos "extremely overexposed".** The full-headroom rendition (an iPhone gain map lifts
  highlights several times past SDR white) was handed to the display as it was; a Mac only shows as much as its
  *current* EDR headroom (often < 2× at normal-to-high brightness) and cut the rest off — walls, a white dress,
  window light went flat white. Now, like Preview's adaptive HDR: `loadHDR` reads the photo once into an
  `HDRSource` (CIImage + its `peak`, measured with CIAreaMaximum in the linear working space), `renderHDR` makes it
  for the screen's `maximumExtendedDynamicRangeColorComponentValue` with **CIToneMapHeadroom** (by name — macOS 15+;
  source = peak, target = headroom; highlights eased in, never clipped), and a 0.75 s timer re-makes it when the
  headroom moves by > 10 % (brightness, another display, or macOS granting the layer's EDR request — the layer asks
  outright via KVC `wantsExtendedDynamicRangeContent`, since the first picture may be made for headroom 1). Without
  the filter (macOS 14) the gain map isn't applied and an HLG/PQ photo that would need clipping isn't shown natively
  (Qt's stays) — a standard-range picture, never a clipped one. Untested on a Mac (no compiler here).
- **Window size**: by default each item is fitted within the **whole display** the viewer opens on (the screen
  under Photo Browser for Mac's window, `setScreen`), its full available height less the title bar — `_room`. A hand resize
  still sets `box`. The frame is placed from the computed outer size (the title bar isn't known until the window
  is up: 28 pt assumed, corrected by a refit 80 ms after the first show), and resizes the system makes while
  placing the window or leaving full screen (`_settling`) aren't taken for hand resizes.
- Untestable in the Linux sandbox: the Swift (no compiler there) and the native view itself. The Qt side was
  checked offscreen with a stand-in surface (full-height sizing, zoom/pan/clamp, controls, end, the fallbacks,
  the HDR swap-in, teardown).

**Save Frame / Export All Frames and HDR (Nov 4, 2026).** Asked whether the Qt/FFmpeg problem also made the
frames look different: no — both run in `video_helper.swift` (AVFoundation + Core Image, the iPhone's code), and
only the ffmpeg *fallback* tone-maps the FFmpeg way. What was actually wrong, Mac-side:
- **Save Frame could tone-map twice.** `isHDRSpace` also called any colour space whose *name* mentions 2020 HDR.
  `AVAssetImageGenerator` already hands back an HDR video's frame in standard range; tagged BT.2020, it went
  through `CIToneMapHeadroom` (4.93 → 1) again — darker and duller than the video. Now HDR means an HLG/PQ curve
  or extended range only (`CGColorSpaceUsesITUR_2100TF` / `UsesExtendedRange`), which is exactly the iPhone's
  `standardRangePNG` check. (The iPhone's `encodeFrame` still has the 2020 name test; its input is the reader's
  HLG/PQ buffer, so it doesn't misfire there.) An HDR frame that can't be written 10-bit is tone-mapped before
  the 8-bit encode instead of clipped.
- **The viewer showed HDR HEIC frames flattened** (Qt reads standard range only). The native HDR path needs
  `media_info.image_hdr` to say HDR; it only knew `nclx` boxes and gain maps, so frames whose HLG/PQ curve is in
  an **ICC profile's `cicp` tag** (or a PNG's `cICP` chunk) were missed. Both are recognised now.
- **The ffmpeg fallback was silent and its "HDR" choice unmapped.** If `video_helper.swift` doesn't build (an
  older SDK lacks `CIToneMapHeadroom`, say) everything falls to ffmpeg — Hable tone mapping, a different look —
  with no sign. Now a failed build leaves `video_helper.log` (`video_tools.problem` says why), the frames
  window and the viewer's Save Frame note "made with ffmpeg, not the Mac's own tools — <why>"
  (`frame_export.engine_note`, through `Hooks.extra["frame_note"]`), and ffmpeg frames are always tone-mapped:
  they're JPEGs, and an HLG picture written into one unmapped comes out flat.
- **Not fixed, by design:** a still frame keeps none of the Dolby Vision metadata the player tone-maps an
  iPhone video with, so it can't match QuickTime exactly; standard-range frames are standard range; HDR frames
  keep the iPhone screenshots' look (headroom 3, −0.15 EV — `FileActions.hdrFrameHeadroom`, §6g).


**Dec 12 — "HDR videos appear a tad dark."** Only the photo view's layer asked macOS for EDR
(`wantsExtendedDynamicRangeContent`), and it is hidden while a video plays; macOS gives a window HDR headroom only
once a layer in it asks, so an HDR video could be tone-mapped into standard range — flatter and a little darker than
in QuickTime Player. The player's own layer (`PlayerView`) now asks too. The **HDR badge's tooltip says how the item
is drawn now** (`_HDRBadge`, `MediaViewer._hdr_tip`): macOS in HDR with the screen's headroom at that moment
(`pbv_headroom` → `Surface.headroom`), macOS tone-mapped because the screen has none, or Qt's player in standard
range (no Swift toolchain — `xcode-select --install`). Not seen on a Mac: whether the darkness was this.


**Dec 14 — rewind, fast forward, Slo-Mo.** ⏪ / ⏩ beside Play: a click jumps 15 s (J / L, as before); **held**
(`SCAN_HOLD_MS`) they scan — forward by playing at `SCAN_RATE` (4×), back by stepping `SCAN_BACK` s every `SCAN_TICK`
ms (≈5× backwards; done by seeking, so it works on both players — not every video can play in reverse) — and on
release it carries on as it was (`_scan_begin` / `_scan_end`). A **Slo-Mo** button (¼×, `\`) and the speed menu
⅛× … 8× (`SPEEDS`, `[` slower / `]` faster, `set_speed`); a new video starts at 1× and the label says so (the
players reset it). Tried offscreen on Qt's player; macOS's player takes the same calls (`set_rate`, `skip`).


**Dec 14 — folder names in the Photos view, and Settings ▸ Sizes.** A folder's (album's) name on its Photo Grid tile
is **centred, wrapped** onto up to three lines (`wrapped`: between words or at `_ - . , /`, a word too long for a
line broken inside it, "…" only when the third line still doesn't hold the rest) and **5 % smaller** than the tile's
other words (`NAME_SCALE`, `NAME_LINES`); the band behind it grows with the lines. **Settings…** (⌘, — View menu,
and the app menu by its Preferences role; `mac/settings_window.py`, `mac/ui_sizes.py`, keys `sizes/…`): **Text
size** 80–160 % (the app's font in `apply_theme`, and the stylesheet's own pixel sizes through `scaled_sheet` — the
font is now set *before* the stylesheet so every widget is polished at the new size), **Tile size** 60–200 % (on top
of each window's slider — `Pane.tile_px`, used by `picture_px` / `cell_size`), both applied at once; **Interface
size** 85–150 % (Qt's `QT_SCALE_FACTOR`, set in `main` before the app exists — `apply_interface_scale`; a change offers
**Relaunch Now**, `relaunch_app`, which closes the window as Quit does first). Standard Sizes puts all three back.
Tried offscreen (text 130 %, tiles 140 %).


**Dec 14 — HDR Videos in the sidebar** (`mac/hdr_videos.py`, `Sidebar._fill_hdr` / `refresh_hdr`, collection `HDR`):
every HDR video on the connected drives (HLG, PQ or Dolby Vision — read from the video track's colour box, the
viewer badge's test, `media_info.video_info`), **by the folder it's in**: "All HDR Videos (N)", then each folder
holding any with its count (40 shown, "… and N more"); a row opens those videos like Places / People (a
list-backed collection, `HDR + folder`). Scanned in the background once the window is up and again when a drive
comes or goes; right-click ▸ Look for HDR Videos Again. **What each video was is kept on the Mac**
(`<support>/hdr-videos.json`, by path + modified time + size; drives not connected keep their entries), so a later
scan reads only new or changed videos — the rest is a folder walk. Hidden folders (Recently Deleted, the metadata
folder, `.Live Photo Originals`) are left out. Tried offscreen against a test folder standing in for a drive.


**Dec 14 — Save Frame of an HDR video is an HDR HEIC** ("the screenshots of HDR videos are coming in as PNGs"): the
single frame was made by `AVAssetImageGenerator`, which hands an HDR frame back already tone-mapped, so it could only
ever be a standard-range PNG. Now the helper's **`hdrframe`** (`video_helper.swift` `saveHDRFrame`) reads the frame on
screen at that moment with an asset reader, 10-bit, as Export All Frames does, and writes it through the same
`encodeFrame` as a 10-bit HDR HEIC with the iPhone tap screenshot's look (`softened`), doubled up to a 4K long side,
the capture date kept — "Screenshot <date> at <time>.heic". **⌥-click** on the camera (the iPhone's press-and-hold)
gives the standard-range PNG; a standard video's frame is a PNG as before. Without the helper (no Xcode tools), or
for a video macOS doesn't call HDR (exit 3), it falls back to the PNG. The HEIC path hasn't been run on a Mac yet.


**Dec 14 (later) — black bars at other interface sizes; HDR too saturated.** (1) The viewer handed macOS's view its
place in Qt's coordinates; with Settings ▸ Interface size (Qt's scale factor) those aren't macOS's points, so the
picture was drawn too small (bars beside it) or too large. `viewer_surface.Surface.set_rect` multiplies by
`qt_scale()` now. (2) **Settings ▸ HDR photos and videos**: *Toned Down* (the default, like Photos' limited HDR —
highlights to twice SDR white), *Full HDR* (like QuickTime Player) or *Standard Range* (`viewer/hdr`,
`viewer_surface.hdr_mode`, `Surface.setDynamicRange` → `pbv_set_dynamic_range`): on macOS 15+ each view's own
preferred dynamic range (`CALayer.preferredDynamicRange` for the video, `NSImageView.preferredImageDynamicRange`
for the photo), and the photo made for the capped headroom (`currentHeadroom`); before macOS 15 only Full HDR asks
the video layer for EDR. The Dec 12 change had asked for full EDR on every video. Applied to open viewers at once
(`media_viewer.apply_hdr_setting`); the HDR badge's tooltip says which is in force. Not seen on a Mac.

## 6u. Photo Browser for Mac Type, Format and Location filters — `mac/places.py`, `Pane._filter_menu` (Nov 4, 2026)

The iPhone's `TypeFilter`, `FormatFilter` and Location filter, in the funnel menu beside the size filter (now
four submenus titled with their values; **Show Everything** clears them). `PaneModel.filterAcceptsRow` applies
them to the listed folder's own rows or to every results row, like the size filter. Same rules as the iPhone:
Type/Format show **files only** (a screenshot is a PNG or a name with "screenshot"); Location keeps folders;
a file whose place isn't known yet is hidden while a Location is chosen. Type, Format and Size persist across
navigation (as Size did); Location is cleared on leaving the listing (`_leave_places`) since its options are the
listing's.

**Places** (`places.py`) copy the iPhone's two-layer index (`MetadataLoader.PlaceIndex`): file key → ~1 km bin
("%.2f|%.2f", the iPhone's `binString`), bin → label ("Hauppauge, NY") and search text. **Keys are the
iPhone's** — `<path inside the volume>|<int mtime>|<size>` (its `stableCacheID` is volume-relative) — so the
drive's `.Photo Browser Metadata/places.json`, which every iPhone metadata backup writes, is read as it is
(read-only; nearest metadata folder up to the volume, reloaded when its mtime changes; an NFC/NFD retry for
accented names). Photo Browser for Mac's own finds go to `~/Library/Application Support/Photo Browser for Mac/places.json` (same
shape, atomic writes on the Mac's disk). Lookups (`label`) never read the disk — they run in `filterAcceptsRow`.
**Opening the Location submenu** starts a `PlacePass` (worker thread, `Places.locate`): GPS for unknown files
(8 at a time; photos' EXIF via `media_info.image_info`, videos' place now read by `media_info` from QuickTime
`keys`/`ilst` `com.apple.quicktime.location.ISO6709` — plain `moov/meta` or full-box `udta/meta` — `©xyz`, or
3GPP `loci`), then names for unnamed bins, at most `NAME_LIMIT` = 60 a pass, through `geocode_helper.swift` — its own
helper, so a geocoder that won't compile can't take Save Frame and Export All Frames down with it — (CLGeocoder, the iPhone's `shortLabel`/`searchText`, 1.2 s apart, 4 s timeout; "none" = unnameable, recorded as
""; errors left for next time). The helper **awaits** the async API: in an async `main` the main queue
is served by the run loop only while the main task is suspended, so blocking and pumping the run loop could
starve CLGeocoder's main-queue reply. The menu fills in live while open; it's re-run when the listing's file
count changes, or if places are still unknown 30 s after the last pass. Over 8,000 files → "open a subfolder"
(the iPhone's cap). Tested offscreen with a real pane (temp "drive", fake geocoder): type/format/location
results, the iPhone's names used without asking, keys, persistence across navigation. CLGeocoder itself (and
the Swift) couldn't be run in the Linux sandbox.

## 6v. Photo Browser for Mac PDF viewer and Optimize for Mac / for iPhone — `mac/pdf_viewer.py`, `mac/pdf_optimize.py`, `mac/pdf_helper.swift` (Nov 4, 2026)

**Viewer**: QtPdf (`QPdfDocument` + `QPdfView`, PySide6 ≥ 6.6, no new dependency) in MultiPage / FitToWidth, the
photo viewer's chrome (`media_viewer.VIEWER_STYLE`, `_bar_button`, full display height). Search is
`QPdfSearchModel` + `QPdfView.setSearchModel`; the model fills in incrementally, so the first hit is jumped to on
`rowsInserted` and "no matches" is only said after a page-count-based delay. Thumbnails render on the GUI thread
a few per tick (one QPdfDocument per thread — the optimizer opens its own). Panes route `.pdf` there
(`Pane._pdf_viewer_ok` / `view_pdf`) when QtPdf is present, else Preview as before. `PdfHooks`: `place`
(= `simpcity.place`, drive-safe, never overwrites), `carry_tags` (`TagStore.carry`), `reveal`, `airdrop`
(`airdrop.send` of the raw PDF — the iPhone app takes any file), `made` (refresh the listing).

**Optimize** never reflows or retypes — it cuts the original's own drawing and places it:
1. *Read* (`read_page`): each page rendered at 2 px/pt, ink = |pixel − paper| > 48, paper = the edge's median
   unless the edge varies (a full-bleed picture: then the whole page is ink and is kept whole). The ink box, then a
   **column gutter**: in the middle 38–62 % of the box, the band of 8-pt windows that the fewest rows touch.
   *Dead ends, kept out on purpose:* per-pixel-column ink counts (a full-width line's word gaps make fake minima);
   5-pt windows (a 16-pt title's word space is ~5 pt — the gutter came out as the title's gap, and the title was cut
   in two); a wide tolerance on the score (it swallows a ragged-right column's line ends, so those lines read
   across); splitting two-column stretches at every full-width white gap (paragraph breaks that line up across the
   columns would interleave them). What holds: 8-pt windows (wider than any word space), tolerance 1 % of the page,
   **crossing tested on the gutter's middle 4 pt only**, columns split at the gutter's middle, and only short bands
   (< 40 pt) at the *ends* of a two-column stretch peeled off as full width (a heading over the columns). A stretch
   counts as two columns when it's ≥ 40 pt tall with ink on both sides in ≥ 25 % of its rows.
2. *Blocks* in reading order — full-width stretches and left/right columns — each with its **atoms** (runs of ink
   rows, joined across < 1 pt) and its own ink extent (`side` says which column; a column keeps the page's trim on
   its outer edge only).
3. *Plan* — iPhone (`plan_iphone`): 440 × 956 pt pages (the 17 Pro Max's 1320 × 2868 at 3×), 12 pt sides, 18 pt
   top/bottom; a full-width block scales to the page's common trim width (`_common_boxes`: the median ink box per
   page size and odd/even side, grown per page — one text size throughout), a column to its own width, at most
   2.4×; atoms flow down, consecutive atoms of one block on one new page are **one piece** (so a phone page draws the
   original page a few times, not once per line); a page break only between atoms; an atom taller than the page is
   shrunk alone onto a page (≤ 1.5 pages) or cut into page-high slices. Photo Browser for Mac (`plan_mac`): one piece per page,
   the common trim box + 14 pt; blank pages dropped.
4. *Compose*: `pdf_helper compose` (CGPDFDocument → CGContext PDF: per piece clip, scale, translate,
   `getDrawingTransform(.cropBox, rect: shown size)` for /Rotate, `drawPDFPage` — vectors, text stays text; password
   via `PDF_PASSWORD`). Fallback `compose_with_qt`: whole-page renders cropped (cached per page and scale, ≤ 60 MP)
   into 3 px/pt pictures via `QPdfWriter`. **`QPdfDocumentRenderOptions.setScaledClipRect` doesn't put the part where
   it says** (checked: no offset matched) — never render parts with it.
5. Written to a temp file, then `simpcity.place` beside the original as "<name> (for iPhone|Photo Browser for Mac).pdf".

Tested in the sandbox (Qt path): a synthetic five-page PDF (single column, blank, two columns with a title, an
abstract and a figure across them, a scan, a coloured slide) and a real-text two-column paper — pages inspected as
pictures; the viewer driven offscreen (open, paging, zoom, search, thumbnails, both Optimizes, Back to Original,
AirDrop hook); a pane's double-click → viewer → placed file + tags. The Swift composer couldn't be compiled here.

## 6w. Photo Browser for Mac Make Book PDF — `mac/bookify.py`, `mac/book_window.py` (Nov 4, 2026)

`bookify.py` is the person's own script (ReportLab book typesetting), brought in as it was and kept a working CLI;
the changes are only what a UI needs: `main()` split into **`make_book(src, out, **options, progress, stop)`**
(returns a summary; raises instead of `sys.exit`), `detect_title` and `preview` (title/author/chapter count without
typesetting, for the window), a ReportLab-less import **raises ImportError** instead of exiting (only `__main__`
exits), `locate_fonts(note=)` for the download message, progress through ReportLab's
`setProgressCallBack` ("PAGE" events), and **Stop by raising `Stopped` from that callback** (ReportLab has no other
way in). Checked: the refactored CLI's text output is identical to the original's (`pdftotext` compare).

**iPhone size** (`--size iphone`, `SCREEN_SIZES`): 4 × 8.69 in (the 17 Pro Max's 1320:2868), 10 pt from bookify's
own size formula (≈ 15 pt on the phone, which fits the page width to the screen), equal 7.5 % side margins, 7/8 %
top/bottom, **no recto starts at all** (the first chapter and the contents forced a right-hand page → blank pages
on a phone) and **no spine shadow** in the paper texture (`make_paper(gutter_shadow=False)`).

**Window** (`BookWindow`): every CLI option, remembered in QSettings (`book/*`); the iPhone size shows Equal margins
ticked and Right-hand pages unticked, both greyed, and gives the person's own back on another size (`_own`, also
what's saved). One worker thread per run, files one after another, each typeset into a temp folder then
`simpcity.place`d beside its text ("<stem>.pdf" / "<stem> (for iPhone).pdf", never over a file); tags carried
(`TagStore.carry`); Open → `Pane.view_pdf`. bookify is imported through a plain `import` in `_bookify()` (so
PyInstaller takes it in — `importlib.import_module` would hide it); `--collect-all reportlab --collect-data pyphen`
in the app build. **Dependencies**: `reportlab>=4.0`, `pyphen>=0.14` added to `requirements.txt`; `Photo Browser for
Mac.command` installs them into an existing `.venv` quietly and non-fatally (Photo Browser for Mac must still open
offline). **Bug found in use (Nov 4): "Make Book" greyed out** in the built app — `build_app.sh` only
installed requirements into a *new* `.venv` (or one missing PySide6/numpy), so an existing one never got ReportLab,
`--collect-all reportlab` collected nothing, and the window disabled the button with a grey line saying "build it
again" (which would have done the same). Now the build pip-installs `requirements.txt` every time and warns if
ReportLab/pyphen still won't import; and the window never shows a dead button: without ReportLab its Primary button
*is* **Install ReportLab** (bold notice above it). From source: pip into `sys.executable`. **Built app:** a Python on
the Mac with pip (Homebrew, python.org, or Apple's once the Command Line Tools are there — `xcode-select -p` first,
the stub would pop an installer) runs `pip install --target ~/Library/Application Support/Photo Browser for Mac/python
--no-deps --only-binary=:all: --implementation py --python-version <the app's>` of reportlab, pyphen and
charset-normalizer — all `py3-none-any`, so the pip's own Python version doesn't matter; Pillow (ReportLab's other
need) is already in the app. `book_window` appends that folder to `sys.path` at import. Tested with a clean
interpreter as the "app": install → `import bookify` → a book, hyphenated.

**Save in (Nov 4)**: `BookWindow.dest` ("" = beside each text, else a folder; QSettings `book/dest`), shown in the
form and in the window's subtitle so a remembered folder never surprises. Checked at Make Book (`os.path.isdir`) —
an unplugged drive's folder is said, nothing made; choosing the text's own folder stores "" (so it follows the
text). Still `simpcity.place` into the folder (drive-safe, never over a file — "story 2.pdf"), tags carried from the
text to wherever the book went; the result line names the folder when it isn't the text's.
Tested offscreen through a pane: preview, an iPhone book, two files at 5 × 8, Stop mid-book (no file left), the
install path, Open in the PDF viewer.

**Mouse-wheel zoom (Nov 5).** In the viewer a mouse's wheel zooms photos and videos (`_ImageStage`, `_NativeStage`,
and Qt's player — `_VideoStage.wheelEvent` plus an event filter on the zoomed `QGraphicsView`'s viewport, which
would otherwise scroll) about the pointer, 1.0015^angleDelta (≈ 1.2× a notch), out no further than the fit.
`wheel_zooms` tells a wheel from a trackpad by **`QWheelEvent.phase() == NoScrollPhase`** (macOS gives trackpad
and Magic Mouse scrolls begin/update/end/momentum phases), so two-finger scrolling keeps swiping to the next item
and panning a zoomed picture; ⌘/Ctrl-scroll zooms from either.

## 6w-2. Books with pictures and a clickable contents; getting around a PDF — `mac/bookify.py`, `mac/book_window.py`, `mac/pdf_contents.py`, `mac/pdf_viewer.py` (Nov 11, 2026)

Asked for: click the numbers in a table of contents to go to that page; get to any page or chapter easily; and
Make Book should ask about pictures, make the book, then ask which pictures and where.

**bookify.**
- *Contents that link.* Each chapter's `Mark` now carries a key (`chapter-<n>`): `Mark.draw` calls
  `bookmarkPage(key, fit="XYZ", left=0, top=<page height>, zoom=0)` and `addOutlineEntry`, and `afterFlowable`
  passes the key in the `TOCEntry` notification — ReportLab then makes the entry's text *and* its page number
  links. (`fit="Fit"` gives a destination with no place on the page; Qt logs "link with invalid location and/or
  zoom" for every one. XYZ with zoom 0 = "leave the zoom".) The chapters are the PDF's outline.
- *Where things landed.* `BookPara` (a `Paragraph` whose split pieces keep `_book_el`, the element's index) lets
  `afterFlowable` record each paragraph's first and last page (`state.el_pages`); chapters record (title, page).
  `make_book` returns `chapter_list` and `el_pages` — what a picture's "on page N" is resolved against.
  `with_opening` (the untitled first chapter) now runs in `make_book`, before the story, so the indices mean the
  same in every build.
- *Pictures* (`pictures=` / `--picture FILE@WHERE[,SIZE][,CAPTION]`): `where` front / chapter_start / chapter_end
  (`index` = chapter from 0) / after (`index` = element) / page (`index` = a page of the book *without* the
  page-placed pictures: one silent build first, then `element_for_page`: a page of its own goes after the last
  paragraph ending before page N, one in the text after the first paragraph ending on N or later) / end; `size`
  page / wide / half. `prepare_picture`: upright, RGB (alpha on white), ≤ 220 dpi for the page, JPEG in the temp
  folder (Pillow; HEIC when pillow_heif is there). `Picture` (a Flowable) keeps the proportion and draws the
  caption; a full page is `NewPage, Mark("blank"), Picture(full), NewPage` — no running head or folio. A "page"
  picture at a chapter's start goes *before* the chapter's page break (a plate facing the opening); an inline
  one goes under the heading.

**Make Book window.** `start()` asks first (`ask_about_pictures`: Add Pictures / No Pictures / Cancel — Cancel
makes nothing). The book is made and placed as before; with a yes, `_finished` queues `PicturesDialog` for each
book made. A row per picture: where (chapter choices only when the book has named chapters), the chapter or the
page, the size, a caption. `placement()` turns "on a page" into `after` + the element (so the choice survives
re-builds); a kept "after" row shows the page that paragraph is on *now* and keeps its element unless the page or
size is changed. `_add_pictures` builds to a temp file and `BookHooks.replace` puts it over the book made a moment
ago (Photo Browser for Mac's: temp → fsync → rename with the carried attributes copied on; straight in on exFAT). Choices
are kept per text in `book/pictures/<sha1 of the path>` and in the window (`Pictures…` reopens). A picture that's
gone is said and the book left as it was.

**The viewer.**
- *This Qt's `QPdfView` doesn't follow links* (6.12: a click on a link does nothing), so the viewer does:
  an event filter on the viewport; a click (press and release within 5 px) → `follow_link` (the page's
  `QPdfLinkModel.linkAt`; an internal link jumps through the navigator, a web link opens in the browser).
- *Viewport ↔ page.* `QPdfView` doesn't say where it draws pages, so `_page_rects` works its layout out again
  (from Qt's `calculateDocumentLayout`: sizes by zoom mode — Custom = points × dpi/72 × zoom, FitToWidth scaled to
  the viewport less the margins, FitInView scaled into it — stacked `pageSpacing` apart inside `documentMargins`,
  centred); `page_point` / `viewport_pos` convert. **If a Qt update changes that layout, clicks will land off** —
  the viewer test clicks by `viewport_pos` at fit-width and at 160 %, which would show it.
- *Contents pages that are only text* (`pdf_contents.Reader`): `entries(page)` reads the page's text lines for
  "title … number" (dot leaders or a gap; the number on its own line at the same height is paired with the line
  before; roman numerals only after leaders — "…said I" isn't a page), with each line's rectangle from
  `getSelectionAtIndex` (indices in UTF-16 units); a page is a contents page with ≥ 3 such lines whose numbers
  rise. `resolve(title, number)`: the PDF's page labels when they're real; else `number − 1 + offset()` — the
  offset voted by the folios (first/last line of a page that's only a number) on a spread of pages; then the
  earliest page within ±3 whose first 700 characters hold the title (whole, or without its "Chapter 3"), which
  mends an offset that's slightly out and never picks a contents page. A click on such a line jumps and says
  "‹ Back returns to the contents".
- *Chapters.* `Reader.chapters()` = the outline (`QPdfBookmarkModel`, nested), else the resolved entries of the
  contents pages in the first 40 pages. The **Contents** button shows them in a tree beside the pages (page
  numbers right-aligned, the current chapter selected as you scroll); the bottom bar's chapter button is a menu of
  them; `[` / `]` step chapters; **‹ Back** / ⌘[ and ⌘] use the navigator's history; ⌘G focuses the page box,
  which takes labels via `pageIndexForLabel`; Home / End.

Tested offscreen: bookify (outline pages = chapter pages; 12 links on the contents page; seven pictures in every
kind of place, captions, plates with no text, contents renumbered; bad pictures refused), the reader on PDFs made
without links or outline (leaders with 4 front-matter pages; no leaders with 6; a wrong offset mended by the
title), the viewer (real mouse clicks on numbers and titles at fit-width and zoomed, Back, the list, the menu,
chapter steps, the page box) and the window's whole pictures flow.

## 6ax. Live Photos on the Mac — `mac/live_photo.py`, `mac/live_window.py`, `mac/live_helper.swift`, `mac/media_viewer.py` (Nov 24, 2026)

**Asked for:** make Live Photos in the Mac app from a selected photo + video; play them in the viewer "similar to
how iOS Photos does it"; a **Find Live Photos** for an album that pairs same-named files (`IMG_1234.jpeg` +
`IMG_1234.mov`), shows both thumbnails before anything is made, and makes them in bulk; and "when the Live Photo
is created, hide, don't delete, the previously separate photo and video."

**What a Live Photo is here: the iPhone app's (and Apple's) arrangement, unchanged.** A still and a movie side by
side with the same base name, with the same identifier in each — the still's Apple maker note tag 0x0011
(ImageIO's `{MakerApple}` "17"), the movie's `com.apple.quicktime.content.identifier` — and, in the movie, a
`com.apple.quicktime.still-image-time` timed-metadata track. The iPhone app already makes these
(`FileActions.makeLivePhoto`) and plays only pairs whose identifiers agree (`ZoomableImageView.findLivePair`); the
Mac now does the same, so a pair made on either plays on both, and a pair exported from an iPhone is a Live Photo
on the Mac with nothing done to it. **The identifiers decide, never the names alone** (galleries are full of
`001.jpg` + `001.mp4`).

**Reading** (`image_id`, `video_id`) opens only what holds the answer: a JPEG's APP1, a PNG's `eXIf`, an HEIC's
Exif item found through `meta` → `iinf` / `iloc` (not a scan of the file), a movie's `moov` (top-level atom
headers, then that one atom). `Index` keeps a folder's pairs while the folder's modified time stands, and each
pair's answer in `facts.sqlite` (kind "live", keyed by both files' times) — a folder of thousands isn't read
through on every visit. Paths are compared in NFC.

**Writing the movie — pure Python, nothing re-encoded, nothing moved** (`write_video`). The new file is the video's
bytes exactly; the old `moov` stays where it is with its type changed to `free` (so no chunk offset anywhere
changes), and after everything come a 17-byte `mdat` holding the track's one sample and the new `moov`: the old
one with `mvhd`'s next-track number raised, a `trak` (handler `meta`, sample entry `mebx` with one key
`mdta`/still-image-time of type 65 — a signed 8-bit number — one sample `[9][1][0]` spanning the movie), and
`moov/meta` with the identifier (QuickTime form: `hdlr` mdta, `keys`, `ilst`; an existing one is merged into, in
the form it has — with or without the 4 version bytes). Checked here with ExifTool (`[Keys] ContentIdentifier`,
`[Track3] StillImageTime`) and ffprobe (same frames; an md5 of the copied streams is identical; one `mebx` data
stream). **Not checked: that Apple's Photos imports the pair as a Live Photo** — the iPhone app's own files are
made by AVAssetWriter, and this writes the same atoms by hand; if Photos is ever picky, `_still_track` is where.

**Writing the photo's identifier** (`make` → `_image_bytes_with_id`), in order: it already has one (an iPhone
photo taken with Live on) → used, the photo untouched; `live_helper.swift` (ImageIO, the iPhone's
`writeAssetIdentifier` — built once with swiftc; **never compiled yet**); a JPEG → `jpeg_with_id`, a lossless
splice: the Exif block gets a new maker note at its end and the two directories that point to it are written
again there (`_tiff_with_note`), every other byte of the block and all of the picture left as they are — another
camera's maker note is never replaced; ExifTool (adds to an Apple maker note that exists); else the identifier
goes into an extended attribute on the photo (`XATTR`, not on exFAT), which `image_id` reads — a Live Photo on
the Mac only. The attribute is set beside a maker-note write too, so undoing the photo's edit (it goes through
`batch_crop.write_in_place`, label "Make Live Photo") doesn't break the pair.

**"Hide, don't delete."** The Live Photo's movie is a new file, `<photo's name>.mov`. The video as it was is moved
into `.Live Photo Originals` beside the photo (hidden in both apps and Finder; `kept.json` there notes which
movie it's for and where it was) — on APFS the new movie is a clone of it, so the two cost the space of one.
`separate` deletes the Live movie and moves the original back to where it was. The photo isn't copied: its
pixels are untouched and the one added line of metadata is undoable. In listings the pair is **one item**:
`PaneModel.filterAcceptsRow` drops a movie the index knows as a Live Photo's (`hide_motion`; View ▸ Show Live
Photo Videos), the tile gets the "live" mark (`marks_of` / `draw_labels`), the list's Kind says "Live Photo".
What's done to the photo is done to its movie: Trash and transfers take it along (`with_live_movies`), a rename
renames it (`Pane._live_follow`, from `_names_changed` — so Undo and bulk renames too — through
`rename_tools.apply`). **Not carried: a drag out of the window, Duplicate, and the hidden original when a Live
Photo is moved to another folder** (Separate there renames the movie "<name> (video).mov" instead).

**The viewer** (`MediaViewer._live*`): `Hooks.live_motion` gives the photo's movie; a ◉ LIVE button shows. Three
ways to play, the first two the platforms' own: the pointer resting on LIVE (Photos on the Mac) plays once;
**press and hold on the photo** (iPhone) plays, looping, until let go; a click on LIVE or Space plays once. The
movie plays on the video stage in place of the photo and the stack goes back when it ends. The mouse is
**polled** (`_live_tick`, 60 ms), as the fading chrome's is: the stage under the pointer changes mid-press and
macOS's own views take the events; a hold is a press that began on the fitted photo and hasn't moved 6 px in
0.32 s, and the release that ends it isn't taken for a click (`_no_tap_until`).

**Find Live Photos** (`live_photo.candidates`, `LiveFindWindow`): same-named photo + video pairs in a folder
(optionally its tree), those already Live counted apart. Each row is painted (thousands open at once): tick,
photo, video's picture with its length, names, and what's known — "likely" (ticked) unless the video is over 6 s,
the files are dated more than two minutes apart, or each already belongs to another Live Photo, with the reason
shown. Made one after another on a thread (Stop between), inside `edit_undo.batched`.

Tests (scratchpad): `live/t_engine.py` (ffmpeg-made videos — plain, faststart, silent, with their own metadata;
JPEGs with / without Exif and with another maker note; an HEIC; a PNG; make / find / index / separate, byte for
byte) and `ui2/t_live.py` (in the app: listing, mark, viewer play / hold / end, rename, Show Live Photo Videos,
the Find window, bulk make, Separate, menus). **Not tried on a Mac**: the ImageIO helper, video thumbnails in the
Find window (they come from the Mac's own thumbnailer), the feel of press-and-hold, and Apple Photos' import.

## 6ay. Resolution and HDR filters on the Mac — `media_info.spec`, `photo_browser.res_passes`, `Pane._filter_menu` (Nov 24, 2026)

**Asked for:** the iPhone's video-resolution and image-resolution filters, in the Mac app.

**What the funnel has now** (between Format and Location): **Video Resolution** — All / 4K / 1080p / 720p /
Low-Res; **Photo Resolution** — All / 48MP+ / 12MP+ / 2MP+ / Low-Res; and a tick, **HDR Only**. The video bands
and 2MP+ / Low-Res are the iPhone's exactly (`VideoRes`, `ImageRes`, `MediaSpec` in `Models.swift`), so the same
choice shows the same files on both: a video goes by its **long side** — 4K is 3840 and up (so 8K too), 1080p
1920–3839, 720p 1280–1919, Low-Res under 1280 (`media_info.video_res`) — and a photo by its **pixel count**, 2MP+
being 2,000,000 and up (`media_info.LOW_RES_PIXELS`). 12MP+ and 48MP+ are the Mac's own ("at least" floors,
`IMAGE_RES_FLOOR`), for telling full-size camera photos from saved copies.

**How they combine** is the iPhone's `passesAdvanced`, in one pure function, `photo_browser.res_passes(kind, spec,
video_res, image_res, hdr_only)`:

- only photos and videos get through — folders and other files are hidden while any of the three is on;
- a file whose size hasn't been read yet is hidden, and appears when it has been;
- a video resolution alone shows only videos, a photo resolution alone only photos, **both together show both
  kinds**, each by its own choice;
- HDR narrows whatever else is chosen (HDR alone = every HDR photo and video).

They stack with Type, Format, Location and Size like the other filters, apply to a folder's listing and to search
results / collections alike, stay on from folder to folder, and are cleared by Show Everything. The status line
says what's on ("14 items (2 shown — 4K videos)").

**Where the numbers come from.** `media_info.spec(path, kind)` → `(long side, pixels, HDR)` or None, from the
file's header only:

- **videos**: the MP4/MOV boxes `video_info` already reads (track size as shown, HLG/PQ/Dolby Vision = HDR); a
  container it can't read (WebM, MKV, AVI, MTS) is asked of **ffprobe** when ffmpeg is installed — one short call,
  size and transfer curve;
- **photos**: Pillow's header read (HEIC through pillow-heif) — nothing is decoded, and the orientation isn't
  needed, since turning a picture changes neither number; **RAW** files (DNG, NEF, ARW, CR2, ORF, RW2, …) are
  TIFF-shaped with a small preview first, so `_raw_size` walks every IFD, sub-IFD and the EXIF block and takes the
  largest picture listed; CR3 by its picture track; a photo too big for Pillow to open is sized from Pillow's own
  refusal. HDR is `image_hdr` — the same test as the viewer's HDR badge (a gain map, or an HLG/PQ curve);
- **None** — a damaged file, a RAF, a WebM with no ffprobe — means *not known*: the file is left out of every
  resolution/HDR filter rather than called Low-Res (the iPhone files an unreadable one under Low-Res; the Mac
  doesn't guess), and since "nothing found" is never kept it's asked again on a later launch.

**Reading and keeping them.** `photo_browser.specs()` is a `_Facts(kind="spec")` like the video lengths: four
worker threads, keyed `(path, modified)`, kept in `facts.sqlite` between launches — a file is read **once**, and
again only when it changes (an in-place crop or upscale gets a new modified time, so it moves band by itself).
Two things are different from the other facts, because a filter asks about a *whole listing* at once rather than
the tiles on screen:

- `_Facts(lookup_off_thread=True)`: the store lookup happens on the workers too (`_kept` from `_work`), so
  choosing a filter in a 20,000-file folder doesn't make 20,000 SQLite queries on the window's thread;
- the listing catches up on a timer (`Pane._specs_in` → `_spec_soon`, 300 ms → `invalidateFilter`), not once per
  batch — re-filtering a big listing on every batch would be quadratic.

While sizes are still being read the status line says so ("0 shown — 4K videos; reading 1,204 more…",
`Pane.filter_note` / `specs_left` ← `_Facts.left()`), and an empty view reads **Reading Resolutions…** instead of
"Nothing Matches the Filter". Nothing is read, and no thread or timer exists, until one of the three filters is
first chosen (`specs()` is made on first use; `Pane._specs_wired`).

**Tested offscreen** (`ui2/t_res.py`, 31 checks): the rule's truth table; a folder of made-up media — photos of
54, 12.2, 12, 2.0, 1.92 and 0.48 MP (JPEG, PNG, HEIC), one flagged HDR; videos at 3840×2160, 1080×1920 (portrait),
1280×720 WebM, 640×360 MKV and a PQ HEVC 4K — through every choice and combination, with Type on top, in search
results, Show Everything, each file read once, a photo shrunk in place moving to Low-Res, and the numbers
answered from the store on a "second launch". Also a made-up DNG whose first IFD is a 256×171 preview.
**Not tested:** on a Mac; on real camera RAW files (the walker is written from the TIFF layout — if a maker's
file lists a larger size than its picture, it would land a band too high); on a real iPhone gain-map HEIC (the
HDR test is the viewer's existing one); on a very large folder over a slow drive (reads are header-sized, four
at a time, but the first pass over tens of thousands of files will take a while — the status line counts it
down).

## 6az. Favorite-folder filter and "Show Size" on the Mac — `PaneModel.folder_favs`, `PaneModel.shown_name` (Nov 24, 2026)

**Asked for:** in the filters, "Show Favorites" and "Hide Favorites" that apply to folders only; and a "Show
Size" toggle beside Videos at the Top that puts each folder's size right after its name — "Ireland (2.1 GB)".

**Folders: All / Show Favorites / Hide Favorites** — the funnel's first submenu (`FOLDER_FAV_FILTERS`,
`Pane.set_folder_favs` → `PaneModel.set_folder_favs`). In `filterAcceptsRow` it looks at **folders only**: Show
Favorites keeps, of the folders, the ones carrying the Favorite label (`labels_of` — the heart shared with the
iPhone through `shared-tags.json`); Hide Favorites keeps every folder but those. Files in the listing are never
touched by it, favorite or not. It stacks with the other filters (a Type / Format / resolution still hides all
folders, as before), stays on from folder to folder, shows in the status line ("favorite folders only" /
"favorite folders hidden") and is cleared by Show Everything. A folder favorited or unfavorited while it's on
comes or goes at once (`Pane.on_tags_changed` re-runs the filter).

**Sort ▸ Show Size** (right after Videos at the Top; also View ▸ Show Size). `PaneModel.name_sizes` →
`shown_name(index)` = the name + `size_suffix(index)` (" (2.1 GB)", the same `human()` wording as the Size column),
for folders in a folder's listing once the size has been added up — until then just the name. Drawn in all three
views: the icon tiles (`two_lines`), the list's Name column (the proxy's DisplayRole for column 0) and the Photo
Grid, where a tile too narrow for both puts the size whole on the line under the name rather than cutting it.
**Only what's drawn changes**: `fileName`, paths, sorting, rename and drag all still go by the real name. It's a
view setting for the pane (`<role>/name_sizes`, remembered), not a per-folder option like Videos at the Top. It
needs the sizes, so turning it on turns **Calculate Folder Sizes** on, and turning that off turns this off;
`size_known` now repaints the name cell too. Sizes are the sizer's (added up in the background, as for the Size
column) — a folder whose contents change shows its new size when the listing is next read.

Tested offscreen (`ui2/t_favsize.py`, 20 checks; screenshots of all three views). Not run on a Mac.

## 6ba. Mac: the Dock icon (again), results saved or discarded in the viewer, the prompt in the file, bulk edits hidden (Nov 25, 2026)

**Asked for:** the Dock icon still doesn't bring every window (Edit with AI, say) forward; double-click a result
Astria sent back and save or discard it there, in the photo viewer; make sure the AI prompt goes into the
photo's metadata as on the iPhone; and a way to hide all the bulk Edit with AI prompts in the Astria.ai Browser.

### The Dock icon — `photo_browser.on_app_state`

§6ad's version decided "was that a Dock click or a click on a window?" from **where the pointer was**: over one
of our windows and away from the screen's edge meant a window click, so nothing was raised. With the Dock hidden
(or magnified, or a window under it) its icons sit *over* our windows — `availableGeometry` doesn't leave a
hidden Dock out — so a Dock click read as a window click and did nothing. That's the likely reason it "still
doesn't" work.

The two cases don't need telling apart by the pointer. `on_app_state` now keeps the last state it was told
(`_APP_STATE`):

- **"active" arriving when the app was already active** is, in Qt, only ever a *reopen* — the Dock icon clicked
  (or the app opened again from Finder) with the app in front; Qt forces that report through
  (`applicationShouldHandleReopen`), and a click on a window never produces it. That's exactly the case macOS
  does nothing for by itself. → `raise_all_windows()`, unconditionally.
- **inactive → active**: brought forward by the Dock / ⌘-Tab (macOS raises the windows itself; we do too), or by
  a click on one of our windows — then only that one should come, so the pointer test is kept for *this* case
  only.

Window ▸ **Bring All to Front** is the same `raise_all_windows`. Checked offscreen as a sequence of states (with
the pointer "on a window" throughout). **The Dock itself can't be clicked here** — if it still misses on the
Mac, Window ▸ Bring All to Front tells the two halves apart: if that works, the report isn't arriving; if it
doesn't, the raising is at fault.

### Save / Discard in the viewer — `media_viewer.Review`, `ai_window._Reviewed`

A double-click on a result already opened the viewer on temporary copies; it could only look. Now
`media_viewer.Hooks.review` (a `Review`: `state(path)` → "keep" / "discard" / "saved", `save(path)`,
`discard(path, leave)`) puts **Discard** and **Save** in the viewer's bar (⌘D / ⌘S), in place of the ♡ / bin / ✦
buttons (labels are for files that are kept):

- **Save** saves that one result now — into the "AI" folder beside its photo (a creation: the folder's AI
  folder), through the same `save_edit` / `save_created` as the window's Save, with the photo's tags and the
  "upscaled" tag where due — and moves on to the next result nobody has decided about.
- **Discard** leaves it out (the tile's red ✕ — nothing is deleted, it just isn't saved) and moves on; on a
  discarded one the button reads **Discarded**, and pressing it keeps it after all.
- A saved one says "Saved ✓"; the title says "— saved" / "— won't be saved".

The window is the owner: `_Reviewed` (mixed into `ResultsWindow` and `BatchResultsWindow`) keeps temp file →
tile, hands the `Review` to `AIHooks.review` (→ `Pane.view_media(..., review=)`, which now returns the viewer)
and closes those viewers when it closes. Tiles know `saved_to` (blue ✓, "Saved", no longer toggled by a click);
`_update` counts kept-and-unsaved ("Save 1 … 1 already saved."); **Save / Save All skip what the viewer already
saved** (the batch's Save didn't check before). In a batch the viewer runs through every photo's results and
each Save goes beside its own photo.

A fix that came with it: a job's "fetch this later" note (`pending`) was only dropped by Save or "Don't Save".
Un-keeping every result and closing asked nothing and dropped nothing — so the next launch fetched and **saved
the lot**. Closing with every result dealt with (saved, or left out on purpose) now drops the note, per job.

### The prompt in the file

It was already written — `astria._encode`: EXIF **UserComment** "AI-generated · Prompt: …" and **Software**
"PhotoBrowser AI — <model>", exactly the iPhone's two tags (`AIExtend.swift`) — checked again with ExifTool on
edits, creations and the batch. Two gaps closed:

- a generation finished after a quit (`resume_pending`) wrote the text *as sent* (model prefix + negative
  prompt) instead of the prompt as typed: the pending record now carries `said`, and every save goes through
  `ai_window.said_prompt(job)` (the form's prompt; the sent text only when there's none);
- nothing on the Mac *showed* it. `media_info.image_info` now returns `ai`, `ai_prompt`, `ai_model`
  (`user_comment` decodes ASCII / UTF-16 either way round; Pillow hands Software back as Latin-1, re-read as
  UTF-8) and the viewer's Info has **AI Model** and **AI Prompt** — for the iPhone's AI photos too.

### Hide Bulk Edits — `astria.bulk_ids`, the Astria.ai Browser

"Edit N Photos with AI" makes one Astria prompt per photo. The browser has a **Hide Bulk Edits** tick (second
row, remembered: `browser_hide_bulk`); the status line says how many prompts it's hiding. What counts:

- **recorded** — from now on every prompt a batch makes is noted by its Astria id as it's created (`Job.bulk`,
  set by `BatchResultsWindow`, → `astria.note_bulk` in the job's `on_prompt`; `bulk_prompts` in the AI store);
- **guessed** (`bulk_guess`) for runs made before that, and on the iPhone: prompts with the same words for the
  same model where at least two were created within 12 s of each other — a batch sends several at once, which
  Run Again can't — plus the rest of that chain (each within 15 minutes of the one before: the photos that
  waited their turn). Run Again on one photo, minutes apart, isn't caught;
- **your word** — right-click a picture ▸ *Mark as Bulk Edit* / *Not a Bulk Edit* (`set_bulk`), over both.

The guess reads only what the listing already holds (text, model, time): nothing more is asked of Astria. It's
a guess — two single edits sent with the same prompt seconds apart would be taken for a batch (right-click
puts that right).

**⌘D in the viewer (Nov 25, later):** asked for as the shortcut that tags the photo or video "to-delete". It
now does (`MediaViewer._cmd_d` → `toggle_to_delete`, so a second press takes the tag off; ⇧⌘X still works; the
bin's tooltip says ⌘D). On results that aren't files yet — the Save / Discard viewer above — ⌘D stays Discard:
there's nothing to tag, and Discard is what it means there. The main window's ⌘D (Duplicate) is that window's
own and doesn't fire while the viewer is in front.

**Tested offscreen** (`ui2/t_aireview.py`, 45 checks; the earlier batch test still passes): the viewer's
buttons through keep / discard / saved on one photo and on a batch, files and tags and metadata read back with
ExifTool, Save not saving twice, the windows closing their viewers, the pending note, the recovery path, Info,
the bulk rule and the browser's tick and menu, and the Dock's sequence of states. **Not run on a Mac**, and
nothing was sent to Astria (the browser's filter was fed made-up prompts).

## 6bb. Randomized Clean Up on the Mac — `mac/cleanup.py`, `mac/cleanup_window.py`, `media_viewer.Triage` (Nov 25, 2026)

**Asked for:** the iPhone's Randomized Clean Up, built into the Mac app — "slicker and more intuitive".

**The iPhone's** (`FrameCleanupView`): a stack of cards — a folder's photos and videos one at a time, shuffled;
swipe left = delete (straight to Recently Deleted), up = keep, down = favorite; what's been decided is
remembered per folder (`cleanupReviewed`) so a later run resumes; the card can be moved or copied elsewhere and
tagged.

**The Mac's** keeps the three answers and the memory and changes the one thing a desktop can do better: **a
"delete" is a mark, not a deletion.** Nothing leaves the folder while you go through it, so every answer can be
taken back, and one screen at the end shows exactly what's marked before a single press moves it to the Trash.

- **Where:** right-click a folder (or a folder's empty space) ▸ **Randomized Clean Up…**; Photos ▸ Randomized
  Clean Up… (⇧⌘U) for the folder selected or the one you're in. → `Pane.clean_up(folder)`.
- **It runs in the viewer** — the real one, so HDR photos, videos (playing, with the scrubber), Live Photos, zoom
  and Info are all as usual — with a bar under the picture (`media_viewer.Triage` through `Hooks.triage`,
  `MediaViewer._triage_bar`): a thin progress line, **Back** and **Undo**, the three answers as big buttons that
  say their keys — **Delete ⌫ · Keep → · Favorite F** — "12 of 240 · 3 to delete", ⋯ and **Done**. The bar never
  fades (the other bars still do). The ♡ and bin buttons at the top are hidden there: the bar's are the ones.
- **Keys:** Delete = ⌫ (also X, 1, ⌘D); Keep = → (also K, 2, Space on a photo, a swipe on); Favorite = F (also H,
  3); ← = back to the one before, to look again or change its answer (it shows the answer it has); ⌘Z = undo the
  last answer, with that item back on show. After an answer the viewer goes to the next item *without* one. → on
  an item that already has an answer just passes it. (F is Full Screen in an ordinary viewer; in Clean Up that's
  in ⋯ and the green button. 1 / 2 / 3, K, X, H, ⌫ and ⌘Z do nothing in an ordinary viewer.)
- **Favorite** is the app's Favorite label (shared with the iPhone), set at once and quietly; undoing or
  changing the answer takes it off again only if Clean Up put it on (`Session._ours`).
- **The finish** (`cleanup_window.Finish`) comes from Done, from closing the window, or by itself when the last
  item is answered: "20 kept · 5 favorites · 12 marked for the Trash · 203 still to look at", the marked ones as
  thumbnails, each ticked — click any to keep it instead — and **Move N to Trash** (the app's own Trash:
  `Pane._trash_now`, split out of `_viewer_trash` — Live Photo movies go along, tags and labels are kept for
  the put-back, a toast with **Undo**). **Keep Reviewing** goes back; **Not Now** closes and *keeps the marks
  with the folder* for next time; **Review Again** (when everything's been looked at) starts the folder afresh.
  With nothing marked and items left, closing just pauses — no screen, a line saying where it stopped.
- **It resumes.** `cleanup.Store` (`cleanup.json` in the app's Application Support, by folder): what was kept or
  favorited isn't shown again; what was marked and not acted on is carried into the next finish screen ("3
  marked last time"). Files that have gone are forgotten. It's the Mac's own record — the iPhone's
  `cleanupReviewed` lives in the phone and isn't shared, so each app remembers its own progress.
- **⋯ options** (remembered): **Include Subfolders** (default off — the iPhone's is the folder's own items; a
  folder that holds only folders looks inside them without being asked), **Random Order** (off = by name, the
  folder's own first), **Start Over…**. Changing one gathers again; answers so far stay.
- Hidden items and files that aren't photos or videos are never in it; a Live Photo's movie isn't an item (it
  goes with its photo). The gather runs off the window's thread.

Code: `cleanup.py` is the arithmetic with no windows (`Session`: queue, answers, undo, `marked`, `next_open`,
`counts`, `gone`, `start_over`; `Store`; `gather`). `cleanup_window.CleanupRun` runs one Clean Up (gather →
session → viewer → finish) and is kept in `photo_browser._CLEANUPS` while alive; asking again for a folder that
has one open brings its window forward. The viewer's `closeEvent` hands a Clean Up's close to `triage_done`, and
`end_triage()` is how the run lets the window go.

**Not carried over from the iPhone:** Move / Copy the current item to another folder from inside Clean Up (the
Mac's move goes through the transfer engine and its bar — not wired in here); the iMessage quick-sort chips.
Tags are there as in any viewer (⋯ ▸ Tags…, ⌘T).

**Tested offscreen** (`ui2/t_cleanup.py`, 43 checks, with screenshots of the bar and the finish): the
arithmetic (shuffle, answers, undo, favorites put on and taken off, carried marks, resume, Start Over), then the
whole flow in the app on a folder of photos and a video — every key, Back and changing an answer, Done part-way
with one unticked, the Trash, resuming, pausing by closing, the automatic finish, Not Now, Review Again, the
options, a folder of folders, an empty one — and that an ordinary viewer is unchanged. **Not run on a Mac.**

## 6bc. Mac: just the Favorites, or just the tagged items, of a folder — `PaneModel.labelled`, `Pane.search_here` (Nov 25, 2026)

**Asked for:** a way to see just the Favorited items or the Tagged items inside a folder.

The funnel's first submenu is now **Show: Everything / Favorites / Tagged / Not Tagged** (`LABEL_FILTERS`,
`Pane.set_label_filter` → `PaneModel.set_labelled`; in `filterAcceptsRow` before everything else):

- **Favorites** — only what carries the Favorite label (`labels_of`), **files and folders alike**;
- **Tagged** — only what carries any tag (`tag_store().tags`; "to-delete" is a tag like any other);
- **Not Tagged** — the rest (added along the way: it's the same test turned round, and it's how you find what
  still needs tagging).

It filters *the listing* — or a search's or collection's results — stacks with the other filters, stays on from
folder to folder, shows in the status line ("7 items (2 shown — favorites)") and is cleared by Show Everything.
Favoriting, unfavoriting, tagging or untagging something while it's on makes it appear or go at once
(`on_tags_changed` re-runs the filter). It's separate from **Folders: Show / Hide Favorites** (§6az), which only
ever touches folders.

A listing filter doesn't look inside the folders it lists. For that the same submenu has, under a line,
**Favorites in Subfolders Too** and **Tagged Items in Subfolders Too** (`Pane.search_here("is:favorite")` /
`("is:tagged")`): the ordinary search, scoped to this folder, with those qualifiers — every favorite or tagged
item anywhere under the folder as a results list, Back to return. (That's the iPhone's Favorites chip, which
looks through the folder's whole subtree.) They're greyed on a page that isn't a real folder.

Tested offscreen (`ui2/t_labels.py`, 16 checks). Not run on a Mac.

## 6bd. Mac: large AI results had blank thumbnails — `ai_window.decode_picture` (Nov 25, 2026)

**Reported:** "The Astria.ai results viewer isn't showing large photos in the thumbnails — for example, 4K
photos that were generated by Nano Banana 2."

**What was found.** The result tiles (and the Astria.ai Browser's grid and viewer) made their pictures with
`QImage.fromData(bytes)`. Qt 6 refuses to decode any picture that would take **more than 256 MB** once decoded
(`QImageReader.allocationLimit()`), and says so only on stderr — `fromData` just hands back a null image, and
the tile stayed an empty grey square. Reproduced here: 4K results themselves (3840×2160, 4096×4096, 5504×3072;
JPEG, PNG, WebP) decode; **a 4K result enlarged by the form's "Upscale results 2×" — 11008×6144 — does not**
(67.6 MP × 4 bytes = 270 MB). So the confirmed case is 4K + Upscale 2×. Whether a plain 4K result also failed on
the Mac couldn't be checked from here (Qt's readers differ a little by platform — a 16-bit or CMYK result takes
twice the memory); the fix below doesn't depend on which it was.

**The fix.**

- `ai_window.decode_picture(data, max_side=0)` → `(QImage, its own size)`: Qt's ceiling raised
  (`allow_big_pictures`, to 4 GB), the picture read **at about the size wanted** (`QImageReader.setScaledSize` —
  a JPEG is decoded small: an 11K one for a tile in under 0.1 s), turned upright, and **Pillow when Qt still
  can't** (a kind it has no reader for). Null only when neither can.
- **Result tiles** (`_Result`) use it — and make their picture **off the window's thread** (`_thumbs_pool`, three
  workers): reading a 4K or 8K PNG takes a second or more, and a window of results used to stand still for all of
  them. A tile says "Loading…" until its picture is in, and "Can't be previewed here — it will still save" if
  nothing can draw it, rather than sitting blank. Saving never depended on the preview.
- **The Astria.ai Browser**: `_got_thumb` (when the small cached copy couldn't be made and the whole download is
  shown) and its viewer's `_show` (read at up to 6000 px a side; the true size still said beside it) use it too.
- `photo_browser.main()` raises the same ceiling for the whole app, so the main viewer and thumbnails read very
  large pictures (big panoramas, 8K results once saved) by Qt directly instead of by the slower fallback.

Tested offscreen: the 11008×6144 JPEG and an 8192×8192 PNG that Qt alone refuses now give tiles; a turned
picture; non-pictures; the Pillow fallback; the results window up in 0.15 s with four huge results; the browser's
grid and viewer. Not run on a Mac, and not against real Nano Banana 2 output.

## 6bd-2. Mac viewer: D tags "to-delete"; ⌘ keys no longer go to the main window's menu (Nov 25, 2026)

**Reported:** ⌘D in the viewer "is only duplicating, not adding tags" — and asked for the plain **D** key
instead.

**D** now does it: `("D", self._cmd_d)` in `MediaViewer._shortcuts` — the "to-delete" tag on the photo or video
on show, off again on a second press (in Clean Up it's that screen's Delete; on unsaved AI results, Discard).
The bin's tooltip says D.

**Why ⌘D duplicated** — and what else that meant. I'd assumed a window's own shortcut wins over the menu bar.
On a Mac it's the other way round: for a ⌘ key AppKit asks the **menu bar** first, and Qt lets a menu item's key
through to the window only if whatever has the keyboard there *accepts a ShortcutOverride* for it (Qt's menu
delegate, `menuHasKeyEquivalent`). A `QShortcut` doesn't count. So with the viewer in front, ⌘D ran File ▸
Duplicate on the main window's selection — which follows the viewer, so it duplicated the very file on show —
and never reached the viewer. The same was true of every ⌘ key the two share: **⌘Z** in Clean Up would have run
the main window's Undo (taking back some earlier move or rename) instead of taking back an answer; **⌘⌫** went to
the main window's Move to Trash; ⌘T, ⇧⌘F/A/X only looked right because the menu's version acted on the same file.

**Fix:** `MediaViewer.event` accepts the ShortcutOverride for each of its ⌘ shortcuts (`_cmd_keys`, filled by
`_shortcuts`) and runs the slot itself — once per press (the menu bar and then the key can each ask; a held
key's repeats are ignored). The override reaches the window from whichever widget in it has the keyboard, or
from the window itself when none has. So ⌘D now tags and no longer duplicates; ⌘Z, ⌘S, ⌘T, ⌘⌫, ⇧⌘F/A/X are the
viewer's own while it's in front.

Tested offscreen: D on a photo and a video; a ShortcutOverride for ⌘D sent to the viewer (twice, as a Mac does)
tags once and is accepted; ⌘Z in Clean Up; keys the viewer doesn't own aren't claimed. **The menu bar's side of
this is macOS's and couldn't be run here** — if ⌘D still duplicates on the Mac, D is unaffected by any of it.

## 6be. Mac: filter by Age — `photo_browser.age_of_file`, `AgePass`, `age:` in search (Nov 30, 2026)

**Asked for:** "In the Mac app, allow the user to filter by age, as well as video resolution and image
resolution." The two resolution filters (and HDR Only) were already in the funnel since §6ay — **Video
Resolution** and **Photo Resolution**, between Format and Age. Age is new.

**The iPhone's** (`FolderView.ageFilter`, `Library.agedMedia`): on a folder with a birthday above, in or under
it, an Age chip; opening it counts every photo's and video's age *under the folder, subfolders included*, lists
"Age N", and choosing one shows those files. The age is whole years from the birthday to the capture date.

**The Mac's** is the same, built on what was there:

- `taken_of(path)` — when it was taken: the date inside (EXIF; the movie's own), else the file's modified date,
  exactly as the viewer's Info ▸ Age reckons it. Read once and kept (`facts.sqlite`, kind "taken", by path +
  modified time; 0 = "looked, says nothing itself"). `age_of_file(path)` — `birthdays.for_file` first, so **a
  file with no birthday above it is never read**.
- **Funnel ▸ Age** (`Pane._age_menu_opened`): opening it starts an `AgePass` — a walk of the folder's whole
  subtree off the window's thread, dates read four at a time — and the menu fills in as it goes: "Calculating
  ages… 1,240 looked at", then **Age 18 (42)**, **Age 19 (117)**… A folder with no birthday in reach says "No
  birthday set here — right-click a folder ▸ Set Birthday…". Counts are kept for 20 s (a birthday may change).
- **Choosing an age** runs the search `age:N` scoped to the folder (`set_age_filter` → `search_here`): every
  photo and video under it taken at that age, as a results list — which is how the iPhone's works (recursive),
  and why it isn't a listing filter like Type. The funnel then reads **Age: 19**; **All Ages** goes back to the
  folder. Other filters (Type, resolution, Favorites…) apply to the results as usual.
- **`age:` is a search qualifier** in its own right: `age:27`, `age:20-25`, `age:18,21`, `age:>=30`, `age:<10`,
  `age:30+`, `-age:19` (`age_ranges`, `Query.ages` / `not_ages`, `_matches_age`). Files only; a file with no age
  matches no `age:`.

Signals carrying the counts are `Signal(object, int)`: a dict keyed by numbers comes through a `Signal(dict)`
empty (Qt maps want string keys) — found by the test.

Tested offscreen (`ui2/t_age.py`, 15 checks): ages by EXIF date and by file date, before the birthday, no
birthday above; nothing read twice; the search forms; the menu's counts across subfolders; choosing ages from the
folder and from a results page; All Ages; a folder with no birthday; a folder *above* the birthday one. Not run
on a Mac.

## 6bf. GIF folder covers, and Create GIF Cover — `mac/gif_cover.py`, `mac/gif_window.py`, `GIFCover.swift` (Nov 30, 2026)

**Asked for:** "allow GIFs to be set as album/folder covers in both the iOS app and Mac app. In the video viewer,
or when right clicking on a video, show a Create GIF editor that allows you to select a 3-5 second clip from the
video to use as the album/folder cover/folder thumbnail."

**Nothing about the cover store changed.** A folder's cover is still one file — in the iPhone's `folderCovers`
directory, on the drive in `.Photo Browser Metadata/covers/`, named in `folder-covers.json` (§6ah) — and **a
cover whose file is a `.gif` is a moving cover**. Both apps go by the extension, so a GIF set on either moves on
the other after the usual cover sync, with no new field and nothing for an older build to trip over (it shows
the first frame, or the folder icon).

**A cover GIF is small on purpose**: 480 px on the long side, 12 frames a second, 3–5 seconds — about 1–4 MB
from the Mac's ffmpeg (a palette worked out for the clip), more from the iPhone's ImageIO (a palette per frame).
Over 12 MB it's made again at 360 px / 10 fps. Both apps load a cover whole, and a grid may show dozens.
`clamp(start, length, duration)` keeps the stretch inside the video and inside 3–5 s on both (a video shorter
than 3 s gives all of itself).

**Mac** — engine `gif_cover.py`, window `gif_window.py`:

- `make(video, start, length, shape)`: ffmpeg in one pass (`palettegen=stats_mode=diff` → `paletteuse`, HDR
  tone-mapped by `frame_export._ffmpeg_filters` as Save Frame does), started with `children.OWN_GROUP` and
  tracked; without ffmpeg, the app's own frame tool a frame at a time, put together by Pillow. `make_cover`
  adds the smaller second try. `shrink(data)` is for a GIF the person already has (Choose Cover… on a `.gif`
  keeps it a GIF — small ones byte for byte).
- **Create GIF Cover…** — right-click one video, Video menu, or the viewer's ⋯ (opening on the moment the video
  is at; `Hooks.gif_cover`). One looping preview — a small quick GIF of exactly the chosen stretch
  (`PREVIEW`), remade off the window's thread 0.3 s after the last change — a Start slider (tenths; ← →, ±0.1,
  ±1 s) and Length 3 / 4 / 5 s. **Set as Folder Cover** (`folder_covers.set_gif`) or **Save GIF…** beside the
  video. The window sets `running` while the real one is made.
- **Tiles play them** (`photo_browser.CoverMovies`): a `QMovie` per GIF cover *on screen*, at most 14, scaled
  to 420 px, each frame change repainting just its tile; a movie no tile has asked for in 2.5 s is dropped.
  `folder_picture(path, mtime, tile=…)` hands the delegate the current frame. **View ▸ Animate GIF Covers**
  turns it off (first frames only). `covers_changed()` forgets the movies.

**iPhone** — all in `GIFCover.swift`:

- `GIFCover.makeCover(video:start:length:)` (`@concurrent`): frames from `AVAssetImageGenerator` — which
  tone-maps HDR video to standard range, the reason Save Frame's PNG uses it — at half a frame's tolerance
  (zero tolerance decodes from the previous keyframe every time), redrawn as 8-bit sRGB, written by ImageIO
  as a looping GIF. `Library.setCover(gif:for:)` stores it like the JPEG and HEIC setters (and stamps it with
  `noteCoverChosen`, so it reaches the drive).
- **Create GIF Cover…** — the viewer's ⋯ on a video (opens on the moment it's at; the video behind is paused
  through the Info panel's pause, `infoShown`) and a video's long-press menu. `GIFCoverEditor`: the video
  itself, muted, looping over exactly the chosen stretch (`ClipLoopView` — a periodic time observer seeks back
  at the end of the stretch or of the video), a Start slider with ± 0.1 s, Length 3 / 4 / 5 s, and the folder
  it's for (the video's own; Change opens the folder picker). Not offered for WebM (AVFoundation can't open it).
- **Tiles and bubbles play them** (`AnimatedCover`, from `ThumbCell` and `BubbleCover`): frames decoded once,
  off the main actor, at ≤ 320 px and ≤ 40 of them (a 480 px GIF kept whole is ~25 MB decoded), in a
  `UIImageView` inside a plain container (an image view alone reports the image's size and SwiftUI lays the
  tile out to it). **At most ten move at once** (`AnimatedCoverSlots`); a cover with no slot shows its first
  frame — which is also what shows while the frames load.

**Not checked:** the Swift was written without a compiler or a device — the editor's looping, the tile's
animation in a scrolling grid and memory with many GIF covers all want a look on the iPhone. The Mac side ran
offscreen (GIF made by ffmpeg and by the frame fallback, set as a cover, played on a tile, turned off).

**Taps on a moving cover (Dec 10).** "Sometimes I tap a highlight folder and nothing happens": the moving GIF is a
UIKit view that takes no touches (`allowsHitTesting(false)`, so it can't swallow the tile's own), and while it plays
it *replaces* the still — so nothing in the middle of a bubble (whose ring is only a stroke) or a tile counted as
tappable; only the ring's line or the name did. It happened only to covers holding one of the ten animation slots,
hence "sometimes". `AnimatedCover` now has `.contentShape(Rectangle())` and the bubble its whole area — a new view
over a cover that takes no touches needs the same.

## 6bg. Mac: filter chips, Back/Forward history menus, Recent Folders (Nov 30, 2026)

**Asked for:** "Do research on what can be improved with the UI/UX, look & feel, and usability of the Mac app,
and implement those improvements." (Also asked again: resolution filters — they've been in the funnel since
§6ay; the chips below are what makes them, and every other filter, visible.)

**What the research said.** Filtering guidance is consistent (Baymard's applied-filters studies, Visa's and
Alberta's design systems): the filters in force should be *seen without opening the filter control*, each one
removable where it's shown, with one Clear All — people scrolling a filtered list forget it's filtered and
read missing items as lost. The Mac app said what was filtered only in the funnel's tooltip, its menu titles
and a clause in the status line. Finder's own conventions supplied the other two: Back/Forward that open
their history when held, and Go ▸ Recent Folders.

**Filter chips** (`Pane.chipbar`, `active_filters`, `_update_chips`): a strip under the header, there only
while something is filtered — "Showing only: [Photos ✕] [4K videos ✕] [HDR ✕] [Age 19 ✕] … Clear All". One
chip per filter in the funnel's order (Show, Folders, Type, Format, Video Resolution, Photo Resolution, HDR,
Age, Location, Size); clicking a chip takes just that filter off; **Clear All** (two or more, or an Age page)
is `clear_all_filters` — the listing filters, and an Age search back to its folder. `active_filters()` is
the one list of (name, how to remove): **a new filter gets a line there** and it has a chip. The bar is
rebuilt only when the set of chips changes (`_chips_shown`), from `_filters_changed` and `update_status` (an
Age page is a place, not a filter state, so navigation has to refresh it too). A chip's removal runs on the
next turn of the loop — it deletes the chip that was clicked.

**Back / Forward history** (`Pane._history_menu`, `go_steps`, `place_name`): press and hold either button
(`DelayedPopup`), or right-click it, for the places it would go through, nearest first, up to fifteen — a
folder's name, "#tag", "Favorites", a search's words. Choosing one goes there in one step and keeps the ones
passed over (they move to the other stack, as repeated Back would have). Plain clicks and ⌘[ / ⌘] are
unchanged. The menu arrow Qt would draw on those two buttons is styled away (`[history="true"]`).

**Go ▸ Recent Folders** (`recent_folders`, `note_recent_folder`, `clear_recent_folders`): the last fifteen
real folders opened (not Back/Forward steps — `go(record=True)` only), latest first, the current one left
out, folders that are gone left out, two with the same name told apart by their parent ("x — Trip"); Clear
Menu. Kept in the app's settings (`recent/folders`).

**Not done from the research:** counts beside each filter option (Type and Format would need the listing
classified up front; Age already has them), and filters remembered per folder.

## 6bh. Mac highlights: larger at the drive's top, GIF covers play in them, and a highlight isn't listed twice (Nov 30, 2026)

**Asked for:** "make the highlight folders on the main page/root slightly larger, and also allow highlight
folders to be able to play the GIF covers as well. Also, similar to the iOS app, when an album is added as a
highlight album, remove it from the bottom album section - it should only be available in the highlights
section."

**Larger at the top** (`highlight_strip.HOME` = 84 px, between `SMALL` 64 and a Reviews folder's `LARGE` 108):
`highlights.Listing.top` says the folder is the drive's top — the folder that holds `.Photo Browser Metadata`,
the iPhone's Home — and `HighlightStrip.set_listing(top=…)` takes the size from it. Folders below keep 64.

**GIF covers play in bubbles**: the strip's delegate now asks for its picture the way a tile does —
`picture(path, mtime, (the list's viewport, the bubble's rectangle))` — so `folder_picture` hands it the frame
the GIF is on and `CoverMovies` repaints that rectangle when the frame changes (§6bf; the same fourteen-at-once
ceiling and View ▸ Animate GIF Covers). `covers_changed()` refreshes the strips as well as the grids — a cover
set on a highlight used to wait for the next repaint.

**A highlight is its bubble only** (`PaneModel.bubbled`, `set_bubbled`): the iPhone's grid leaves out every
folder that's a bubble (`FolderView.filtered`: `!($0.isFolder && isBubbleFolder($0.url))`), and the Mac listed
them in both places. Now `_show_bubbles` gives the model the strip's folders (NFC — Qt's names are, the disk's
may not be) and `filterAcceptsRow` drops those rows. Every kind of bubble, as on the iPhone: album highlights,
profile folders, an Instagram profile's highlights.

- **Not in a Reviews folder** (Show Files there means all of it), not when View ▸ Show Highlights is off (then
  nothing is a bubble and everything is listed), and not when **View ▸ Highlight Folders in the List Too** is on
  — the way back for anyone who wants to drop files onto a highlight folder in the same pane: the strip isn't
  a drop target.
- **The bubble's right-click menu is the folder's whole menu** (`_bubble_menu` → `_item_menu`): Rename, Tags,
  Favorite, Download ▸, Remove from Highlights, Move to Trash… It was four items, which was fine while the
  folder was also in the list. The commands that go by "what's selected" (Open, Quick Look, Move to Trash,
  Move/Copy) are pointed at the folder while the menu is up — `Pane._acting_on`, read first by `selection()`.
- **No flash**: the folders that were bubbles in a folder last time are left out from the moment it's opened
  (`_bubbled_before`), not once the strip's reading thread answers; that answer then corrects it.
- The status line counts what's listed; a folder holding only highlights shows no "empty" note; the strip is
  read again when a folder is made, renamed or trashed in the listing (`rowsInserted` / `rowsRemoved`).

Tested offscreen (`t_hl.py`). Not run on a Mac.

## 6bi. Create GIF Cover: zoom, framing, and previews as a thumbnail and as a highlight bubble (Nov 30, 2026)

**Asked for:** "in the GIF editor, viewer, allow the user to zoom in and zoom out, and show a preview of what the
thumbnail will look like. Also, add in an option to show a preview of what it will look like in the bubble of
the highlight folder thumbnail."

**What a cover actually shows.** A folder's tile draws its cover cropped to a square, and a highlight bubble
cuts a circle out of that square — on both apps. The first editor made a GIF of the whole frame and left the
cropping to the tile, so there was no saying which part showed, and no getting closer to it. Now **the cover is
the square**, and the editor is about choosing it.

**`Framing` (cx, cy, zoom)** — the same three numbers on both apps (`gif_cover.Framing`, `GIFCover.Framing`;
keep the arithmetic in step): the square's centre as fractions of the frame's width and height, and a zoom
where 1 is the largest square that fits and 4 (`MOST_ZOOM` / `mostZoom`) the closest. `clamped` keeps the zoom
in range and the square inside the frame; `box(w, h)` is the square in pixels.

**The square is cut before the frames are shrunk** — from the video's own pixels — so a cover zoomed to 3× of
a 4K video is as sharp as one at 1×. Never enlarged: a small video zoomed far in gives a smaller GIF, which the
tile scales up like any small cover. A framed cover is 400 px (`SQUARE`; 320 px / 10 fps when it's over 12 MB):
all of it is shown, where a whole-frame GIF spent a third of its bytes on what the tile cropped away.

**Mac** (`gif_window.py`):
- The preview (`_Stage`) is still the whole frame, looping — with the square lit and the rest dimmed. **Drag
  the square** (a click outside it brings it there); **zoom** with the slider, − / +, the scroll wheel or a
  trackpad pinch over the preview, or the + and − keys; **Reset** is 1×, centred.
- Beside it (`_Look`): **As a thumbnail** — the rounded tile with the folder's name — and, with **Show it as a
  highlight bubble too** ticked (remembered), **As a highlight bubble** — the ring and circle the strip draws —
  plus a dashed circle inside the square on the stage. Both are cut from the frame that's playing, so they
  follow zooming and dragging at once; nothing is made again for them. (The preview GIF went from 260 to 360
  px so a zoomed-in look isn't mush.)
- ffmpeg does the cut (`_crop`: `crop=min(iw,ih)/Z…` on the frame as decoded, rotation applied), the frame
  fallback with Pillow. **Save GIF…** is unchanged: the whole frame, whatever the zoom.

**iPhone** (`GIFCoverEditor`): the editor *is* the square — the video is laid out inside it at the zoom and
slid to the framing's centre (the player view is given the size the whole frame has at that zoom; a
`resizeAspectFill` layer would have cropped what you need to drag to). **Pinch** or the − / + buttons zoom,
**drag** moves; **Tile / Bubble** switches the square between the folder's tile (rounded, its name on the
frosted capsule) and a highlight's ring and circle. `GIFCover.make` asks the image generator for frames large
enough that the square is 400 px across (`maximumSize` = 400 × zoom × the frame's long-to-short ratio) and
`square(_:framing:side:)` cuts and redraws each. The sheet can't be swiped away any more (a drag frames the
cover) — Cancel closes it.

Tested on the Mac side offscreen with a four-colour clip (the cover is the corner that was framed; the tile
and bubble previews show it; Save GIF keeps the whole frame). The Swift is uncompiled, as before.

## 6bt-2. Not Her on the iPhone, sharing `refusals.json` — `Refusals.swift`, `RosterNames.swift` (Dec 4, 2026)

**Asked for:** the same in the iOS app, reading `refusals.json` too.

**The same record, the same key.** `Refusals` (a `nonisolated enum`, all file work, called from `Task.detached`)
is `mac/refusals.py` again: `pictureKey` / `pictureLength` step over a JPEG's segments and a PNG's chunks exactly
as `picture_key` / `picture_len` do, and read and write `<drive>/.Photo Browser Metadata/refusals.json` in the
same shape (re-read before every write, through `DriveWriter.writeDataSync`). **Change one side's key and the
other's must change with it** — it is one key in one file.

**Whose folder.** The iPhone has no roster of its own, so the names are generated for it:
`python3 mac/refusals.py --swift` writes `PhotoBrowser/RosterNames.swift` (slug, name, known-as for every player —
never edited by hand, like `Wallpapers.swift`; a check on the Mac side fails when it's stale). `Refusals.person`
then gives a player's folder the Mac's `who` ("player:harper-murray") and tags; a folder that isn't a player's
counts only as a two-word name that is a tag in use, as on the Mac. `Library.refusalPerson(forFolder:)` keeps
what it found while `labelsVersion` stands (a long-press menu asks for every tile).

**Where it is.**
- A photo's long-press menu and the selection bar's More menu: **Not Harper…** (`FolderView.notHerButton`) — only
  when every item is a file in one person's folder. Asked once (`NotHerQuestion` / `.notHerPrompt`).
- **Randomized Clean Up** (and Clean Up) in such a folder: a fourth answer — swipe **right**, or the orange button
  (`CleanupDecision.notHer`). As with that screen's delete there is no further question; a right swipe used to do
  nothing there.

**What it does** (`Library.notHer`): remembers the pictures on the drive first (nothing is removed if that can't
be written); takes her tag — every way it's written — off the photos and off every file carrying it that is the
same picture (looked for among `Library.tags`' paths with her tag, by length then key, off the main actor); sends
the photos to Recently Deleted (`trashItems`), and with them a copy sitting in another folder of hers. Putting
one back from Recently Deleted brings it back without her tag, still remembered.

**What reading it changes on the iPhone.**
- A tag put on "a folder and the items inside" (`Library.folderTagQuestion`) leaves out photos remembered as not
  the person that tag names (`Refusals.withoutRefused`) — and the Mac's same question does now too
  (`refusals.kept_out`; before, it re-tagged them *and* took the memory back).
- Putting her tag on a remembered photo by hand takes the memory back (`Library.tagPutOnByHand`, from both
  `addTag`s) — the later word wins, as on the Mac.
- Both are free unless something is remembered for that tag: `Library.refusedTags` (the folded tags with anything
  remembered) is read at each drive sync (`refreshRefusedTags`, from `syncDriveTags`).
The iPhone has no Identify Players, jersey reader or volleyball downloader, so those uses are the Mac's alone.

**Not verified.** None of the Swift has been compiled or even parsed — fetching a Swift toolchain into the
sandbox for a syntax check was not allowed. The Mac side of the shared pieces is tested (the generated names are
current; what the iPhone writes is read; `kept_out`). The two apps' keys have not been compared on a real file.

## 6bu. Both apps: the Age beside the resolution in the viewer (Dec 4, 2026)

**Asked for:** for folders that have a birthday, the age shown just to the left of the resolution, in the photo
viewer and the video viewer.

- **iPhone.** `ViewerBadges(age:quality:)` (VideoPage.swift) is now the one top-right badge row of the photo
  page (`ZoomableImageView`), the video page (`VideoPage`) and the WebM page: "Age 24", then the quality badge the
  page already had ("4K HDR", "1080p", "RAW", "48MP") — either may be missing. `PageView` (ViewerView.swift) works
  the age out once per page: only when a folder above the file has a birthday (`Library.birthdayForFile`, no file
  read otherwise), from `MetadataLoader.captureDate(for:)` (cached per file, time-boxed) through
  `Library.age(forFile:captureDate:)` — the info panel's Age. Keyed on the item and `labelsVersion`, so a birthday
  set while the viewer is open shows. A photo's quality badge is only ever RAW / 48MP and a video's needs 720p,
  so on many items the age is the only badge there.
- **Mac.** `MediaViewer.age_badge` ("ViewerAge"), in the top bar just before `res_badge`; filled in
  `_show_badges` from `Hooks.age` = `photo_browser.age_of_file` (birthday above → `taken_of`).
- No age when the file was taken before the birthday, has no capture date (iPhone), or no folder above it has one.

Tested on the Mac side offscreen (a photo, a video, a photo from before the birthday, a folder without one; the
badge sits immediately left of the resolution). **The Swift is uncompiled.**

## 6bt. Mac: Not Her — a photo out of a player's folder, and remembered — `mac/refusals.py` (Dec 4, 2026)

**Asked for** (the volleyball photos): in a folder called Harper Murray, holding photos tagged as hers, be able to
remove photos that aren't her — delete from the folder, take the tag off, and *remember* that the photo isn't to
be associated with her; update copies in other folders; so that downloading, face identification and jersey
numbers don't bring it back. For one photo, a selection, and inside Randomized Clean Up.

**The command.** Right-click photos in a person's folder ▸ **Not Harper — Remove and Remember…** (Photos menu
too; the title follows the folder). Asked once, saying what will happen; then, as one undo step:
1. remembered (`refusals.Store.add`);
2. her tag — every way it's written ("harper", "Harper Murray") — off the photos *and off every copy of them
   that carries it*, wherever it is;
3. a copy sitting in another folder of hers goes to the Trash as well;
4. the faces Identify Players learnt for her from these photos are forgotten (`players.Learnt.drop`);
5. the Nebraska downloader's record notes them as taken out on purpose (`Record.set_removed` / `have`) — before,
   a photo whose file was gone was simply fetched again;
6. the photos go to the Trash (`Pane._trash_now`, which now takes a line of its own and more to undo).
Undo puts the photos back, the tags back on them and their copies, and takes the memory and the downloader's
note back. (Forgotten learnt faces aren't restored; they're relearnt.)

**Remembered by the picture, not the file** (`refusals.picture_key`): a SHA-256 of the picture data — a JPEG
without its APPn / comment segments, a PNG's own image chunks, any other file whole. So a copy is recognised
under any name in any folder, and after its caption, date or other metadata was edited. `picture_len` — the
length of that data, found by stepping over the file's segments without reading them — makes asking cheap: only
a file whose length matches a remembered one is read through. A *re-encoded* copy (resized, saved again) is a
different picture to this and isn't recognised; that's deliberate — a look-alike test would also catch the next
frame of a burst, where she may well be.

**Copies are looked for among the files that carry her tag** (`TagStore.files_with`) — those are the ones that
need changing; an untagged copy needs nothing, the memory already covers it. No walk of the drive.

**Whose folder** (`person_for`): the nearest folder above the photo named for a roster player (her name as the
roster or the site has it — "Bekka Allick" for Rebekah) → `who` "player:<slug>", which is what binds Identify
Players and Find Jersey Number; else a folder whose name is a tag in use and reads like a person's (two words or
more) → "tag:<tag>". The first version took *any* ancestor folder that was also a tag: under a folder called
"Trip" every Clean Up offered "Not Trip" (the existing Clean Up test caught it).

**The record is on the drive**: `.Photo Browser Metadata/refusals.json` — `who` → label, tags, `photos` → key →
`{len, name, at, from}`. Read with `net_fetch.load_json`, re-read before every write, `.bak` kept. It is the
person's word about their photos, like a tag; nothing about a face is in it (learnt faces stay on the Mac).

**Who asks it.**
- Identify Players: `PlayersWindow._decision` — an answer given in the window first, else "not her" from the
  record (asked only for players who have something remembered). So she isn't tagged on it, the Tag step takes
  her tag off it, and its face doesn't teach.
- Find Jersey Number: `refusals.number_refuser(folder, number)` → not the player who wore that number in the
  photo's season (None, and no photo looked at, when nothing is remembered about anyone who wore it).
- The downloader: `Record.have`.
- **The later word wins**: saying Yes in Identify Players, or putting her tag on a remembered photo by hand
  (`tagged_by_hand`, from `Pane.set_tag`, the Tags menu and the Tags dialog), takes the memory back.

**In Randomized Clean Up** (§6bb): in a person's folder the bar has a fourth answer, **Not Harper** (N)
(`media_viewer.Triage.extra`, `cleanup.NOT`). Like Delete it is only a mark — kept with the folder between runs
(`Store.get_not`) — and nothing happens until the finish screen, which lists both kinds, says how many will be
remembered, and on its one press sends the plain ones to the Trash and the others through `Pane.not_her(…,
ask=False)`.

**Tested** in the sandbox: 32 engine checks; the app offscreen end to end (the question, one photo, copies under
another name / with edited metadata / in another folder of hers, the tag written two ways, learnt faces, the
downloader's record, Identify Players' and Find Jersey Number's answers, Undo, two at once, re-tagging by hand,
Clean Up with N and the finish screen, and no fourth answer elsewhere). **Not run on a Mac or against the real
library.** A photo downloaded again *at another size* isn't recognised. (The iPhone side: §6bt-2.)

## 6bs. Mac: Find Duplicate PNGs — `mac/png_duplicates.py`, `mac/png_duplicates_window.py` (Dec 4, 2026)

**Asked for:** what the iPhone app does about duplicate PNGs, on the Mac — find where there is a PNG and also a
JPEG, HEIC or RAW of the same picture (exact or similar), and when confirmed put the PNG into a Duplicate PNGs
folder.

**Where.** Right-click a folder ▸ **Find Duplicate PNGs…** (several folders selected: "… in These N Folders";
right-click empty space: "… in This Folder"), Photos ▸ Find Duplicate PNGs….

**The rules are the iPhone's** (`PNGMatching` in PNGMatchesView.swift, §2a — keep the two in step), asked one
way round: a PNG against the *photos* of its own folder, never PNG against PNG.
- *Look alike*: dHash (duplicates.dhash) within `MAX_DISTANCE` 7 bits and the shapes within 1 %.
- *Same name*: `name_key` + `similar_names` — "(1)" / "copy" off; one name the other plus `_`/`-` and a tag with
  a letter in it or ≤ 2 digits. "Frame" and "Frame 97" stay apart.
- Names with "frame" in them are never paired with a photo.
- Each folder by itself (with Include subfolders too: "IMG_0001" is in every folder). Folders called
  "Duplicate PNGs" / "DUPLICATES" and hidden ones aren't looked in.
- **Not the Same Picture** is remembered in Find Duplicates' own list (`duplicates.NotDuplicates`).

**What comes ticked** (`Match.sure`): the same picture *and* the PNG no larger than the photo. Listed but not
ticked: a PNG with more pixels than its photo (`LARGER` 1.10×) — that's an **upscale**, made on purpose (Restore
and Upscale to PNG, §6br, makes exactly these, beside the photo and under its name; ticking them would undo that
work) — and a match by name only (the pictures differ, or the photo couldn't be looked at).

**RAW** (`raw_hash`, cached like every other dHash through `HashCache.get(path, how=)`): Pillow when the file is
a TIFF inside and what it opens isn't a postage stamp, else the preview ExifTool finds in it, else macOS's
`sips`; when nothing reads it, it can still match by name ("Same name only", unticked).

**Confirming = Move to Duplicate PNGs** (`set_aside`): each ticked PNG into `Duplicate PNGs/` beside it (the
iPhone's folder name, `DuplicateDetection.duplicatePNGsFolder`), made by `spare_folders.make_dir`, never onto
another file ("name 2.png"), moved by `rename_tools.apply` — so tags, labels, a video cover and the note for the
iPhone follow. Nothing is deleted. One undo step (`put_back`: back beside the photo; a folder made for the move
is removed again when it's empty — `rmdir`, which refuses anything else). A pair whose files changed since they
were compared (`Match.changed`) isn't moved.

**Tested** in the sandbox: 26 engine checks (the rules, HEIC, a TIFF standing in for a DNG, an unreadable RAW,
subfolders, taken names, undo) and the window end to end in the app offscreen (menus, ticks, filter, Not the
Same, move with a tag, Undo). **Not run on a Mac, and not on a real camera RAW** — the ExifTool and `sips` paths
are untried.

## 6br-4. Restore and Upscale: small features kept — the clean-up withheld beside edges (Dec 4, 2026)

**Asked:** "add back in certain features, but do so gently" — in the photo of two women, "their teeth are smoothed
out, and look like a solid white bar. Ideally you can see their actual teeth, at least a little bit."

**Where they went** (the mouths followed through every stage, and the pixel values read): the photo is 360 × 480
and a row of teeth in it is **2 px tall and about 12 wide**. In one of them the photo does hold the teeth — a dip
of 24 levels between two of them (…200 **222 198** 215…) — and the *clean-up* halved it (…206 **219 206** 215…):
the restorer took it for the smear compression leaves beside an edge, and §6br had it clean **harder** exactly
there (`edges_for`, up to 0.6 beside edges on a blocky photo). The enlarging network and the fuse then had a
flat bar to work from. The share of the network's detail (`Look.detail` 0.6 / 0.35 / 0) made no difference to it.

That "harder beside edges" rule was the wrong way round for people: teeth, lashes, the rim of an eye, an earring,
lettering all sit beside strong edges. And it had bought almost nothing (§6br's table: +0.01 dB on the
hard-compressed kind, a loss on the others).

**Now** (`cleaned_mix(a, cleaned, share, spare)`, `Plan.spare`, `FEATURE_SPARE` 0.7; `edges_for` and `EDGE_SHARE`
are gone): the brightness cleaning is `share` in the open — skin, walls, sky, where blocks show and nothing
small is lost — and only `share × (1 − 0.7)` beside edges (`edge_zone`). Colour is still cleaned everywhere.
Clean-up ▸ Strong still cleans everything, edges included.

| 18 cases | PSNR | SSIM | halo |
|---|---|---|---|
| plain enlargement | 27.23 | 0.7595 | 0.38 % |
| before (edges cleaned harder) | 27.81 | 0.7728 | 0.09 % |
| **now (edges spared)** | 27.78 | 0.7705 | 0.21 % |
| now + Natural grain | 27.65 | 0.7576 | 0.27 % |

The cost is all on the hard-compressed kind (27.17 → 27.05 dB, halo 0.19 → 0.53 % — a plain enlargement has
0.90 %); the other two kinds don't move.

**Tried and not kept — a boost of the photo's own finest detail** (so the teeth would show *more* than the photo
has them): everywhere, only beside edges, only right beside strong edges, each soft-limited so strong edges got
nothing. Against the truth it helped the soft, twice-resized kind (+0.11 dB at a gain of 0.3) and hurt the other
two; on the example it showed the teeth marginally more and roughened the skin and the jaw line, because at 2 px a
tooth gap and compression noise are the same size and strength. **Don't add one**: a photo's features can be
kept, not amplified, without amplifying its damage.

**What this can't do:** the second mouth in that photo is a flat 228–232 across its teeth *in the photo* — nothing
was recorded, so nothing comes back. Showing teeth there would mean a face model drawing teeth that aren't
theirs, which this tool doesn't do (§6br).

## 6br-3. Restore and Upscale: grain like a camera's, evenly — the "texture" step replaced (Dec 4, 2026)

**Said of §6br-2's texture:** "The texture looks unnatural and too rough. Also, it wasn't applied to areas like
hair, so it looks weird."

**Why, both from one design mistake.** §6br-2 gave each place the grain it was "short of" against a table of
real photos' band strengths. (1) *Uneven*: a place that already varied — hair, any edge — was short of nothing
and got none, while skin and walls beside it got plenty. A sensor doesn't choose; grain that sits on some
surfaces and not others is exactly what reads as fake. (2) *Rough*: it filled three bands of detail, the
coarser two being blobs 4–12 px across — in a real photo that variation is structure (pores, weave), and made
as noise it is orange peel.

**What a real photo's grain is — measured** (11 phone photos at their own pixels, the calmest tenth of 16 px
blocks, each block's slope taken out):
- strength: 1.1–1.7 levels (medians by brightness; single photos 0.3–5);
- **reach**: one pixel's grain is found 0.68 / 0.35 / 0.13 in the pixels one / two / three away — soft, a camera
  has demosaiced and denoised it (the first version's grain reached 0.5 / 0.06: a speckle too fine to read as
  anything, which is why it "wasn't grainy at all" at about the right strength);
- by brightness: strongest in mid-tones (1.67), about two thirds in shadows (1.11) and highlights (1.07).

**`add_grain` now** (replacing `add_texture`, `_texture_here`, `_spill`, `_bands`, `_strength` and the tables —
all gone): one field of grain over the whole picture, **never looking at what is in it** — a fine part (blur
`GRAIN_FINE` 0.7 px) with a softer one under it (`GRAIN_SOFT` 1.5 px, `GRAIN_SOFT_SHARE` 0.38), which reaches
0.70 / 0.32 / 0.15; brightness only; scaled by `(4y(1−y))^GRAIN_TONE` (0.64 of mid-grey at level 30, measured
0.66); seeded per photo. The choice in the window is **Grain**: None / Light (1.3 levels at mid-grey) /
**Natural** (2.0, the default) / Heavy (3.0) — `GRAINS`, `restore/grain`.

| Grain | PSNR | SSIM |
|---|---|---|
| None | 27.81 | 0.7728 |
| Light | 27.76 | 0.7672 |
| **Natural** | 27.69 | 0.7597 |
| Heavy | 27.53 | 0.7444 |
| (plain Lanczos) | 27.23 | 0.7595 |

Natural costs 0.12 dB (§6br-2's cost 0.30) and stays above a plain enlargement on both.

Also looked at, and left: Clean-up "Colour only" as the default (keeps all the photo's own brightness mottle).
With grain on, Auto looks cleaner *and* as natural; Colour only leaves compression's blocks showing on walls.

**Constraints.**
- **Grain is even. Never gate, scale or shape it by the picture's content** (edges, texture, faces, regions) —
  only by brightness. That was the whole of what went wrong.
- Nothing coarser than `GRAIN_SOFT`: variation at 4 px and up must be the photo's own.
- Change the shape only against the reach and tone measured above; the strength is taste (the default was
  judged by eye on the seven examples — None read as too clean, 3.0 as clearly grainy).
- Still brightness-only, after the fuse, never fed to a network.

**Not verified:** on a Mac. The measured photos are recent iPhones and one Samsung — older phones' grain is
coarser and stronger.

## 6br-2. Restore and Upscale: the results were too clean — what was measured (Dec 3, 2026; its fix replaced by §6br-3)

**Said of the first version:** "a little too clean … the photos lose a lot of their natural texture. Skin looks
flat and too smooth, and not grainy or textured at all."

**Measured, and true.** On the 18 cases with a known large photo, brightness was split into bands of detail
(blurs of 0.7 / 1.4 / 2.8 / 5.6 px of the result) and each band's local variation read in the calm areas (away
from edges), in 8-bit levels: the real large photo 1.25 / 0.78 / 0.79 / 0.99, the fused result before any grain
**0.13** / 0.19 / 0.47 / 0.86. A small photo holds nothing finer than its own pixels, so anything enlarged from
it is smooth between them, and the fuse step (rightly) refuses the detail a network would invent there.

**The fix tried then — withdrawn.** `add_texture` filled each band, place by place, up to a table of what real
photos have beside the same coarse texture. It matched the numbers and looked wrong: see §6br-3. **Don't bring
it back**: matching band statistics is not the same as looking like a photo.

**Kept from it:** `CLEAN_MOST` 0.7 → 0.5 (the first table's "blocks × 0.5" row: the same closeness, more of the
photo's own texture left).

## 6br. Mac: Restore and Upscale to PNG — small, compressed photos made larger without the AI look — `mac/photo_restore.py`, `mac/photo_restore_window.py` (Dec 3, 2026)

**Asked for:** seven example photos (360 × 374 … 768 × 1022: copies handed back by a social site, saved more than
once) and "the best quality bulk upscaling technique that makes the photos higher quality and clearer, without
being too sharp or AI-looking", as a high-res PNG that keeps every date, the EXIF and the tags.

**Where.** Right-click photos ▸ Edit ▸ **Restore and Upscale to PNG…**; right-click a folder ▸ Photos Inside ▸ the
same (with "Include subfolders"); Photos ▸ Retouch ▸ the same. One window for the whole batch: Size (Auto / 2× /
3× / 4×), Look (Faithful / Natural / Crisp), Clean-up (Auto / Colour only / Strong), and **a piece of a photo both
ways before anything is written** — plainly enlarged beside the result, the piece movable on a thumbnail, ‹ ›
through the batch. Each photo becomes "name (upscaled).png" beside it; the original is never touched; the new
file gets the original's tags and "upscaled".

**What was measured first** (six iPhone photos shrunk and compressed three ways — a big copy saved at q78 then
shrunk and re-saved; shrunk then saved at q62 and re-saved; shrunk twice with a low-quality save between — so the
true 4× picture is known; 18 cases; PSNR of brightness, SSIM, and "halo" = pixels outside the truth's local range):

| | PSNR | SSIM | colour PSNR | halo |
|---|---|---|---|---|
| plain Lanczos enlargement | 27.23 dB | 0.7595 | 33.34 | 0.38 % |
| the upscaling network alone (Real-ESRGAN general ×4) | 25.59 | 0.7389 | 34.05 | 4.29 % |
| Real-ESRGAN x4plus alone | 25.65 | 0.7166 | | 3–5 % |
| restorer at full strength, then the engine | 27.50 | 0.7598 | 35.54 | 0.04 % |
| colour-only cleaning, then the engine | 27.74 | 0.7687 | 35.57 | 0.29 % |
| **the engine as shipped (Auto, Natural)** | **27.81** | **0.7727** | **35.57** | **0.08 %** |
| Auto, Faithful / Crisp | 27.79 / 27.58 | 0.7730 / 0.7674 | | 0.07 / 0.16 % |

So: a super-resolution network by itself is *further* from the true picture than a plain enlargement — it drifts
from the photo and draws halos, which is exactly the "AI look" (hair in strokes, waxy skin, a bright line round
dark edges). And a restoration network at full strength removes real fine detail (freckles went on one example).
Both are useful only held on a short lead.

**The algorithm** (`enhance`):
1. **Restore** at the photo's own size with SCUNet "real PSNR" (trained for fidelity; it removes, it doesn't
   invent) — but only in part (`cleaned_mix`): the **colour** entirely (colour blotches are never detail: +2 dB of
   colour accuracy on every kind), the **brightness** by how much the photo's 8 × 8 blocks show (`blockiness` →
   `clean_for`: nothing on a photo without them, at most `CLEAN_MOST` — 0.7 here, 0.5 since §6br-2), and — since §6br-4 —
   mostly *withheld* beside edges (`edge_zone`, `FEATURE_SPARE`), where a photo's small features are. (At first it
   cleaned harder there; that flattened teeth and lashes.)
   The file's own JPEG quality is useless for this (the examples were last saved at q ≈ 92–95 with the damage
   already in), so the damage is measured from the pixels. `blockiness` caps each step (`BLOCK_STEP`) so a real
   edge on a block line doesn't read as a block.
2. **Enlarge twice**: Lanczos (faithful, soft) and Real-ESRGAN general ×4 (crisp, drifts).
3. **Tame the network** (`fuse`): its picture is made to agree with the photo (shrunk back, the difference
   enlarged and added); the result is the plain enlargement plus a share (`Look.detail`) of what the network adds
   over it; every pixel is kept within the range of the photo's own pixels around it (± `Look.margin`) — nothing
   can ring. 2× and 3× are cut from the 4×.
4. **Grain** (`add_grain`): a camera's fine grain, evenly over everything — §6br-3 (the third version of this
   step: the first was too fine to see, the second uneven and rough).

No sharpening filter anywhere. **No face model, on purpose**: face restorers redraw a face from what faces look
like; this keeps the person's face as the photo had it.

**Per photo** (`read` → `plan`): Auto size brings the long side nearest `TARGET_LONG` (2,800 px: 360 × 480 → 4×,
768 × 1022 → 3×, 665 × 1182 → 2×); a photo over `MAX_SOURCE_PIXELS` (4.2 MP) is "already large" and left out.

**The models** (`MODELS`, both permissively licensed — SCUNet Apache-2.0, Real-ESRGAN BSD-3) are downloaded on
first use from huggingface.co — 82 MB, once — pinned by commit, each checked against its SHA-256, into Application
Support/…/Restore Models; they run through onnxruntime (already there for People) on the Mac's processor. Nothing
is uploaded. Without them (or onnxruntime) the window offers **the plain way**: guided-filter clean + Lanczos,
nothing sharpened — and says so in the result.

**What the PNG keeps** (`png_bytes`): the EXIF block *as it is in the file* in the PNG's `eXIf` chunk — every
tag, maker note, GPS, time zone — with only the orientation (pixels are upright now; the embedded thumbnail is
unlinked when the photo was stored turned) and the stated pixel size changed in place; the ICC profile; the XMP
(its pixel size fixed — or made from the EXIF when the photo had none: date with zone, GPS, camera, caption, so a
reader that ignores EXIF in a PNG still finds them); PNG text. Then `batch_crop.write_beside(…, ext=".png")`
(new `ext=`): the original's extended attributes and created + modified dates. Tags: `tag_store().carry` +
"upscaled".

**Constraints.**
- Change `CLEAN_MOST`, `BLOCKS_*`, `EDGE_*`, a `Look`, or swap a model only against the table above (the cases and
  scripts weren't kept in the repo — rebuild them the same way: known large photos, three kinds of damage).
  Looking sharper is not the measure; closer to the truth with no halos is.
- Never let the network's output through unfused, and never add a sharpening pass or a face model.
- **Never name a `QDialog` attribute `done`** — it replaces `QDialog.done()`, which close / Cancel / Esc go
  through, and the dialog can't be closed. Found here; **`webp_window.py` had it** (its Cancel and close button
  did nothing) — fixed (`on_done`).
- A dialog with word-wrapped notes under fixed-size pictures must keep itself tall enough
  (`RestoreDialog._fit`): Qt sizes it from the layout's minimum, which counts a wrapped note as one line.

**Speed** (here, 4 slow cores): 5–11 s for a 360-px photo, about 40 s for 768 × 1022. Not measured on a Mac.

**Not verified:** nothing was run on a Mac — the model download through `net_fetch` there, onnxruntime inside the
built app, the created date (`put_dates` is macOS-only), speed. Whether the iPhone shows a PNG's `eXIf` date and
place wasn't tested on a device (the XMP is the second way in). The measurements used landscape, food and object
photos; photos of people were judged by eye on the seven examples.

## 6bq. Folder Info — a folder's links — `mac/folder_info.py`, `mac/folder_info_window.py`, `FolderLinks.swift` (Dec 3, 2026)

**Asked for:** a section in each folder's info holding its Instagram, TikTok and Facebook profiles, SimpCity
thread, LinkedIn profile and a free-text "More" — editable, and filled in on the Mac from what's already known.

**The panel (Mac).** Right-click a folder ▸ **Folder Info…** (first in the folder's cover / birthday group),
Photos ▸ Folder Info… (⌥⌘I — the folder selected, else the one you're in). One line per link with an **Open**
button (`folder_info.links`: a full address, `site.com/…`, or for the profile fields a bare `name` / `@name`;
several separated by commas → "Open 2"), **More** as a box, Save / Cancel (⌘S). Save is one undo step
(`Pane.folder_info` → `FolderInfo.put` / `restore`) and a toast naming the fields saved.

**Filled in from what's known** (`folder_info.known`, run off the window's thread when the panel opens — a
record can be megabytes): the downloaders' own records in the folder **and the folders directly inside it** (a
person's folder holds one folder per profile) — `.instagram.json` / `.tiktok.json` `handle`,
`.facebook.json` `profile_url` (else `profile_id`), `.simpcity.json` threads (most recently read first) — and the
iPhone app's backup on the drive (`metadata.json` → `instagramFolders`, `tiktokFolders`, `facebookFolders`,
`igLastHandle`, `lastTikTokHandleByFolder`, for the folder and its direct children). Stored as full addresses.
**Only files on the drive are read; no site is asked anything.** LinkedIn has no downloader and is never filled.
A filled field says "From the Instagram download — type over it to change it."

**The rules of a found value** (`FolderInfo.fill`): kept with `"auto": true` and `at` 0. So: anything typed —
on either device — replaces it; it follows its record if that changes (a new handle) while nobody has typed;
a field **cleared by hand stays empty** (an empty value with a time), and what was typed is never overwritten
by a later look. Fill happens when the panel is opened, per folder — there is no whole-drive pass (nothing
would show for it; say if one is wanted, e.g. for searching by profile).

**The store**: `<drive>/.Photo Browser Metadata/folder-info.json`

    {"format": "photobrowser-folder-info", "version": 1,
     "folders": {"People/Jane": {"instagram": {"value": "https://www.instagram.com/jane/", "at": 0, "auto": true},
                                 "more": {"value": "…", "at": 1764770000.0}}}}

**later `at` wins field by field** — every write re-reads the file first (`_change`), so a field the other app
set meanwhile is kept. Read with `net_fetch.load_json`, `.bak` kept before a write, exFAT written in place.
Off such a drive: settings (`folderInfo/local`) by full path. Renames: `rename_tools._folder_choices` →
`FolderInfo.renamed`.

**iPhone** (`FolderLinks.swift`, not compiled): Get Info gets a **Links** section (`FolderLinksSection` in
`FolderInfoView`) — the same six fields, an open button beside each profile, "From the download" under a value
the Mac found; saved on submit, with Save Links, and when Get Info closes. No copy in `Library` and no sync
step: it reads the drive's file when Get Info opens and `FolderLinks.write` re-reads, changes the edited fields
and writes back (`DriveWriter.writeDataSync`, under a `BackgroundTaskHolder`). `Library.itemsMoved` →
`FolderLinks.moved` re-keys the file when a folder is renamed or moved on the phone. The iPhone does not fill
anything in itself — that's the Mac's job (the phone's own tables reach the Mac through its backup).

**Tested** (`t_finfo.py`, 26 checks, offscreen): `known` from records and from the backup; nothing for folders
without downloads; `links`; the panel filling four fields and saying where from; the drive's file; Open;
type → Save → kept as typed; a later look not overwriting; ⌘Z; a cleared field staying cleared; a found value
following its record; a value written by the other app kept across a save; rename; off-drive; menus.
**Not tested:** the Swift; real download records from a real drive (the test's records are written to the
documented shapes: `handle`, `profile_url` / `profile_id`, `threads`).

## 6bp. A video's own cover — `mac/item_covers.py`, `ItemCovers.swift` (Dec 3, 2026)

**Asked for:** the Mac app should show the cover chosen for a video made in CapCut (it showed a frame from a
moment in instead), and a "Use as Cover" for a video's *own* thumbnail, apart from the album's cover.

**What a video's tile shows now** (`photo_browser.shown_as(path, mtime)` → cache key, the file the picture is
made from, how — asked for every tile; nothing is read on the window's thread):

1. **A cover chosen for it** ("cover"). Viewer ⋯ ▸ **Use as Video Cover** (the frame on screen) / Remove Video
   Cover; right-click a video ▸ **Video Cover ▸** Choose Picture… / Use First Frame / Remove Video Cover; one
   video + one photo selected ▸ **Use Photo as the Video's Cover**; the same four in Photos ▸ Video. Each is one
   undo step (`Pane._video_cover_set`; the store's `entry` / `put_back`).
2. **A picture beside it named as its cover** ("side"): `clip.mp4` + `clip-Cover.jpg` (also `_cover`, ` cover`,
   `.cover`, `thumb`, `thumbnail`, `poster`, `封面`; JPEG / PNG / HEIC / WebP) — `item_covers.sidecars`.
3. **Artwork inside the file** ("art"): an MP4's `covr` item or QuickTime's `com.apple.quicktime.artwork`,
   read by walking the file's boxes with seeks (`item_covers.embedded` — a handful of small reads, the artwork
   itself the only large one). Checked against ffmpeg-made (`attached_pic`) and ExifTool-made
   (`ItemList:CoverArt`, `Keys:Artwork`) files.
4. **Its first frame, for a video tagged "capcut"** ("first") — one brought back by Import from CapCut. CapCut's
   phone app puts a chosen cover at the very start of the video (Photos shows a video by its first frame), and
   our tiles are otherwise made a second in — never the cover.

**How CapCut stores a cover is not documented and was not checked against CapCut** (no Mac here). Forum reports
say the desktop app saves the cover as a separate picture beside the export; 2–4 cover the three ways it could
be. Whichever it is, 1 always works. If CapCut's covers still don't show, the thing to look at is what CapCut
leaves in its export folder next to the video (and its name) — `COVER_WORDS` / `cover_beside` is where a new
name goes.

**The store** is `FolderCovers` with other file names — `folder_covers.FolderCovers` got class attributes
(`FILE`, `DIR`, `DOC`, `LOCAL_KEY`, `LOCAL_DIR`, `BACKUP_KEY`) and `_base` → `_drive` so `ItemCovers` can look
from the folder a file is in. On a drive the iPhone has opened: the picture in
`.Photo Browser Metadata/itemThumbs/<name>` (where the iPhone's backups already keep its custom thumbnails),
the choice in `.Photo Browser Metadata/item-covers.json` (`photobrowser-item-covers`; file, drive-relative →
`{"file", "at"}`; later `at` wins; `""` = removed). Off such a drive: settings + Application Support/…/Item
Covers. **The iPhone already had this** — viewer ⋯ ▸ Set as Thumbnail / Reset Thumbnail
(`Library.itemThumbnails`) — but only in its sandbox. Now:

- The Mac reads the iPhone's backup list (`metadata.json` → `itemThumbnails`) until the shared file exists, so
  thumbnails set on the iPhone show on the Mac with no change on the phone (photos too).
- `ItemCovers.swift` merges the phone's thumbnails with `item-covers.json` in `syncDriveTags` (after
  `syncFolderCovers`), copying the pictures each side lacks. `Library.itemCoverStamps` (path → +set / −reset
  time, re-keyed in `itemsMoved`) — **any new setter must call `noteItemThumbnailChanged`**. A thumbnail from
  before stamps counts as chosen long ago (`unstamped` = 1). Entries for files that are gone are dropped.
  **Not compiled.**

**Thumbnails.** A chosen cover or a picture beside the video is cached *as that picture* (its own path and
date: nothing to invalidate when it changes); artwork and first frames are cached under the video's key +
`|art` / `|first`, so a video found to have one is made again once and every other video keeps the thumbnail
it had. What isn't known is found off the window's thread and kept in `facts.sqlite`: "video-art" by (file,
modified), "video-sides" by (folder, the folder's modified — so a cover saved beside a video later is noticed).
`_ThumbJob` takes `how`; `Thumbnails.forget` drops all three keys; `Pane.cover_picture` (Use as Album Cover from
a video) uses the video's own cover.

**Following the file.** `rename_tools.apply` / `apply_bulk` → `_item_choices` (every rename, not only folders);
copies and moves → `ItemCovers.carry` from `_carry_tags` (across drives the picture is copied); **Import from
CapCut** looks for the export's cover before the video is moved (`capcut.cover_of` → `item_covers.cover_beside`:
the named one, else a "cover" picture made within ten minutes and not another video's) and keeps it as the
video's chosen cover (`CapCutHooks.cover`) — the picture itself stays on the Mac.

**Tested** (`t_vcover.py`, 37 checks, offscreen): each of the four sources by the colour of the tile it makes;
chosen beats beside; undo; the drive's file and picture; the folder's cover untouched; menus and menu-bar
commands; rename; copies on and off the drive; CapCut's cover found and carried; the viewer's two entries.
**Not tested:** anything against CapCut itself; the Mac's own frame maker (the sandbox has none — plain video
tiles can't be made here, so only which picture is *chosen* was checked for them); the Swift.

## 6bo-3. Crops of HEIC and HDR photos: only a crop — measured on real iPhone files (Dec 3, 2026)

**Asked for:** "Can you please test HEIC / HDR photos? To ensure you are just cropping them and not altering their
colors."

**The files.** Eleven real HEICs from a public-domain codec test corpus (imazen-26 — its camera photos keep
"colour and HDR structure as the camera wrote it"): iPhone 13 Pro ×3, 15 Pro, 16 Pro ×2, 17 Pro ×3, 8 Plus, and a
Galaxy S23 Ultra. All 8-bit with a Display P3 profile (the Samsung: DCI-P3); **nine are HDR** — Apple gain maps,
version 1 on the 13 Pro and version 2 (with `HDRGainMapHeadroom`) from the 15 Pro on; the 16 / 17 Pro ones also
carry a linear thumbnail, sky / skin / portrait mattes and a style delta map. Plus a made 10-bit PQ / BT.2020 HEIC
(the other kind of HDR), and the eleven photos re-shot as HEIC "screenshots" with black bars.

**What a crop did to them, as the code stood — three things wrong:**
1. **Colour detail was resampled** (not a cast — the mean of each channel moved < 0.1 of 255 — but 40–48 dB like
   the original, mean ΔE up to 1.8). Not the quality setting: *lossless* gave the same 40.1 dB. A HEIC stores
   colour at half size, and a crop begun on an odd pixel makes every colour sample be worked out anew.
   **`batch_crop.on_colour_grid`**: a HEIC crop begins on an even pixel (in by one at most, never out) → 56–62
   dB, mean ΔE 0.04–0.15. For every crop of a HEIC, not just this window. (JPEG gains nothing from it — 42.5 dB
   against 42.3; its loss is the 8-pixel blocks being cut afresh — so it isn't done there.)
2. **A 10-bit HDR HEIC came out 8-bit** (Pillow's plugin flattens it on opening; its PQ / BT.2020 description
   survived, its depth didn't). **`batch_crop._render_deep`**: cropped in the decoded 16-bit array and written
   back at its depth with its colour description, profile, EXIF and XMP — values move 0.2 of 65,535.
3. **An HDR photo lost its gain map without a word** wherever it couldn't be written back — which is everywhere
   but a Mac whose `gainmap_helper.swift` builds, and **that helper has never been compiled**. The picture's
   colours were untouched, but it was no longer HDR. Now **`render(…, keep_hdr=True)`** (what
   `smart_crop.crop` passes) raises instead — the photo is left as it was — and the window puts such photos
   under Check First, unticked, saying why; ticking one is the person's word to crop it in standard range.
   Where the helper is there, the map is cropped with the picture (checked with a stand-in writer on the nine
   real maps: what's handed over is the original map's own crop of the same part, to 0.7 of 255, at half the
   cropped picture's size).

**After**: the eleven as HEIC screenshots — every crop on the photo (one loses 13 rows of its own near-black
top, as a re-saved screenshot's ringing would look); no channel moves more than 0.03 of 255 on average; mean ΔE
≤ 0.25; profile byte for byte; 8 bits; model and capture date as they were. Replace + undo on a HEIC: byte for
byte. Checks: `t_heic.py` (13) and `t_smartcrop_hdr.py` (5, the window) in the scratchpad.

**What a crop still can't keep, and what isn't tested**
- **Whether HDR is really written back on a Mac** — the helper's own code (ImageIO) has not run anywhere. On the
  Mac the window says which it is: "their HDR is kept", or the photos are under Check First.
- The 16 / 17 Pro **mattes, linear thumbnail and style delta map** go in any re-save (they matter to re-editing
  a Photographic Style or Portrait in Apple's Photos, not to how the photo looks).
- A crop re-saves the picture (quality 92): very close, not bit-identical. A truly lossless HEIC crop exists in
  the format (a `clap` box — no re-encoding, every extra kept) but needs every item in the file given its own,
  and nothing here can check how Apple's reader takes it; not attempted.
- The ordinary **Crop…**, Rotate and the photo editor get fixes 1 and 2, but still save standard range when the
  gain map can't be written (their old rule, `keep_hdr=False`) — only Crop Out Screenshot Bars refuses.
- Colours were compared with one decoder (libheif) before and after; Apple's reading of the re-saved file
  isn't checked here.

## 6bo-2. Crop Out Screenshot Bars: 50 runs of 50 screenshots, four iPhones (Dec 3, 2026)

**Asked for:** "Can you run 50 tests of 50 screenshots? All from an iPhone 13 Pro Max, iPhone 14 Pro Max, iPhone 11,
and iPhone 17 Pro Max. Also, ensure that the output does not alter the original capture, creation date, EXIF data,
tags, etc."

**What the screenshots were.** There are no real captures from those phones here (the four real ones the person
sent are 1242×2688 and 1186×2576), so 2,500 were **made**, at each phone's own screenshot size — iPhone 11
828×1792, 13 Pro Max 1284×2778, 14 Pro Max 1290×2796, 17 Pro Max 1320×2868 (taken to be the 16 Pro Max's) — with
the black chrome each kind of screen has and a real photo inside (418 arena photos, many with dark edges — the
hard case), where the picture was put being known exactly: the Photos viewer upright (35%) and on its side (8%), a
story with rounded corners (25%) and without (7%), another app's viewer with a title and a tab bar (15%), and
photos with no bars at all (11%), which must be left alone. 61% PNG as an iPhone writes them, 39% re-saved as JPEG
(quality 70–95, both chroma samplings). Each carried capture metadata: EXIF (make, model, software, dates with
offset and sub-seconds, user comment, colour space, a caption on some, GPS on 30%), a colour profile, an XMP
packet, a PNG text chunk, a file date set to the capture, and three extended attributes (the app's tag marker,
Finder tags, one more). Every screenshot was looked at, cropped as a new photo, cropped in place inside one undo
batch, and the batch undone.

**Nothing about the capture changed — 2,231 crops, both ways, no exceptions.** Compared by reading back with
Pillow and, independently, with ExifTool (every tag it reports, file facts and pixel size apart): EXIF identical
but for the pixel-size tags, which say the new size; profile, XMP (its pixel size updated), text chunk, dpi, a
JPEG's sampling and progressive flag identical; file modified date identical to the nanosecond; extended
attributes all there (a new photo deliberately doesn't get the tag marker — its tags go through the tag store,
which the window test checks: the screenshot's tags and "cropped"). Save as new left every original byte for
byte and date for date; each of the 50 in-place batches was **one** undo step, and undoing it put every
screenshot back byte for byte with its date and attributes. PNG crops are the screenshot's pixels exactly; a
JPEG has to be re-saved to be cropped (quality 95, its own sampling): 46.8 dB against the screenshot at the
median, 37.6 dB at worst.

**Where the crops landed — and what the runs changed.** The first run found real weaknesses; they were fixed and
the whole 2,500 run again, four times:

| run | right, of 2,235 with bars | bar-less photos that would be cropped, of 265 |
|---|---|---|
| as shipped | 2,161 (96.7%) | 2 |
| + the bar's own black told from a photo's dark edge | 2,188 (97.9%) | 1 |
| + JPEG ringing, corners only with bars, "more than a bar" check | 2,190 (98.0%) | 0 |
| + rounded corners measured as a quarter-circle, agreeing corners outvote a dark one | **2,227 (99.6%)** | **0** |

On square pictures every edge is within 2 px (96% exact). Per phone: 574/577, 550/552, 558/558, 545/548. The
fixes, in `smart_crop.py`:
1. **A narrow picture on a wide screen** (a portrait photo, phone on its side) was missed — no row is half
   full. The body is now lines at least half as full as the *fullest* lines, and rows and columns are each
   re-measured within the other.
2. **A photo's dark edge was taken for bar** (an arena ceiling, a night shot): 50 lost their tops. A bar is one
   flat black; a dark photo is near-black with grain. The bar's level is read off the screenshot (the commonest
   dark value) and anything more than `MARGIN` (6) from it is picture.
3. **JPEG ringing** then counted as picture (9–15 px of black left on low-quality re-saves): lines at the edge
   with nothing bright and only sparse, faint dim pixels — up to a JPEG block's worth — are left off; a line dim
   right across is the photo's and stays.
4. **Rounded corners**: missed when one corner of the photo was dark, and falsely found on square or night
   pictures. A corner now counts when its black is a quarter-circle's (measured a third and two thirds of the way
   in), corners that agree on a radius outvote one that doesn't, and corners are only looked at when there are
   bars.
5. **A safeguard**: a crop that would take off a solid band of picture (lines half full, 8+ together — more than
   any bar's furniture; a real story's text-field outline is 4) is listed unticked.

**The eight still wrong** are pictures that are the bar's *exact* black at their edge (a story whose top is pure
black under its progress bars: the crop starts below them), two dim stories whose corners weren't recognised as
round, and one very dark night photo. All show as such in the preview.

Also changed: `batch_crop.restore_dates` now puts the created and modified dates back together through
`clone_drive.put_dates` on a Mac (setattrlist, read back). The old way was right when the created date is no
later than the modified one, but a photo copied onto the drive after it was taken would have had its modified
date become its created date — for every in-place edit, not just this one.

**Not tested, and why**: real screenshots from these phones (none here — the layouts are drawn from the four real
examples and Apple's point sizes); the **created date** (this sandbox is Linux, which has none to set — the Mac
path is checked only as far as that it's taken); HEIC; white bars. The harness (generator, runner, summary) lives
in the session's scratchpad, not the repo.

## 6bo. Mac: Crop Out Screenshot Bars — the picture inside a screenshot (Dec 3, 2026)

**Asked for:** "Add a smart bulk cropping feature to the Mac app, that automatically detects where an image inside
of a screenshot starts and ends, and crops out the black boxes of the screenshot" — with four examples: two photos
in the Photos viewer (black above and below, saved as JPEG) and two Instagram stories (status bar above, "Reply
to…" field and home bar below, the story with rounded corners).

**Finding it** (`mac/smart_crop.py`, `find(image) → Found(rect, size, trimmed, rounded, note)`), rows first, then
columns inside those rows. Black = no channel above 28 (a JPEG's black isn't 0, and rings beside anything bright).
1. *The body*: lines at least half not-black, in runs ≥ 4% of the side. That's what leaves the bars' furniture
   out — the clock and battery are a few bright pixels a row, the home bar a third of the width, a text field's
   outline a whole row but two pixels tall. Every run counts, first to last, so a black band across a photo's
   middle doesn't cut it in two.
2. *Its edges*: outward from the body while a line holds anything (> 2% not black), stopping at 0.4% of the side
   (≥ 3 lines) of nothing. That keeps the photo's own dark edge — the black chair along the bottom of the desk
   photo is three-quarters black, and belongs to the photo.
3. *Rounded corners*: all four corners black to much the same depth along the diagonal (≥ 2 px, ≤ 8% of the
   side, none more than twice another + 3) → the rectangle is taken in by that depth, which is exactly what
   clears a circular corner (0.29 × the radius).

Done at full size up to 4,096 px a side (every phone and tablet screenshot; ~0.17 s each); bigger ones on a
smaller copy, the crop then taken in a pixel so no black is left.

**How sure** (`Found.sure`): nothing to trim / what's left under 12% of the screenshot / mostly black → not
cropped; black on **one side only** (bars come in pairs — a night sky is the photo's own) or only a sliver → found
but listed under Check First, unticked.

**The window** (`mac/smart_crop_window.py`): photos and folders (walked off the window's thread), each found
screenshot a tile with the kept part lit; before / after large; Trim rounded corners (both answers are worked out
once, so the switch is instant); Replace (`batch_crop.write_in_place` with a label, the loop inside
`edit_undo.batched` → one undo step for the batch) or Save as new (`write_beside`, tags carried); results tagged
"cropped" by `Pane.crop_screenshots`. The cropping itself is `batch_crop.render` — format, profile, EXIF, dates,
xattrs and an HDR gain map handled as for any crop. Only a small JPEG of each screenshot is kept while a folder
is gone through, and tiles are made for 1,500 at a time.

**Tested**: the four examples (all right: 1186×2576 → 1186×1582 and 1186×1507; the stories 1242×2688 → 1220×2183
and 1226×2192 inside their corners); 13 made-up cases (no bars, side bars, bars with a clock / field / home bar,
a dim night photo, a black band, a black bottom edge, rounded corners, one side only, all black, a tiny picture,
a 3000×6500 screenshot); the window end to end, offscreen (22 checks: found, previewed, saved as new with tags,
replaced, one ⌘Z putting all four back byte for byte). **Not tested**: on a Mac; HEIC screenshots; other apps'
screenshots (TikTok, Snapchat, a browser) — anything whose bars aren't black isn't found, and white bars aren't
looked for.

## 6bn-3. Identify Players: results kept, one player at a time, several photos at once (Dec 2, 2026)

**Asked for:** "I want what it has already learned to be remembered. Also, I want to be given the option to tag/finish
each player individually. Right now I am just given the option to 'Tag 19,303 photos of 29 players' … Also, allow
me to multi-select multiple photos to confirm that it is that person, or say that those photos are NOT that
person." (Before: faces, numbers, learnt faces and answers were kept, but the list itself wasn't — the window
opened empty.)

- **The findings are kept** — `players.Results` (Application Support/…/Players/results/<hash of the folder>.json,
  on the Mac only): every finding with a band or an answer, its evidence, captions once per photo. Written when a
  whole run ends (not a stopped one); the window loads it as it opens (`_open_kept`) and says when it's from.
  **Answers aren't in the file** — they're read from `jersey.Decisions` at load, so one given since counts.
  20,000 findings: 7 MB, saved in 0.13 s, opened in 0.19 s.
- **One player** — `PlayersWindow.tag_player` (button "Tag Harper's N Photos", for the player chosen on the left)
  beside Tag All; both through `_tag(slug)`. **Whether a player is tagged is read from the tags**, not remembered
  (`PlayersHooks.carries` → `_tally`'s "tagged" / "undo"): "✓ tagged", or "◐ 9 tagged — 2 more to tag, 1 to
  untag". So an undo in the main window, or a tag put on by hand, shows (the window re-counts when it comes
  forward — `changeEvent`).
- **A No takes her tag off** — Tag also removes the player's tag from photos the person turned down
  (`to_untag`, unless another finding in the photo keeps that tag), in the same undo step: `Pane.retag(add,
  remove)` (`set_tags_many` is now that with nothing to remove).
- **Several photos, one answer** — the grid is extended-selection; `picked()` is everything selected (else the
  photo shown); `decide` answers them all and writes once (`jersey.Decisions.put_many` — it used to rewrite the
  file per answer). Answered photos leave a list of the unanswered and the next lot of a long list comes in.
- **Counts come from one pass** (`_tally`, redone only when a finding, an answer, a tag or the tag style
  changes): the buttons are refreshed on every click, and the old code walked every finding each time — three
  times over — which at 19,000 findings is what made the window sluggish.
- The tag style is remembered when it's changed (it was only saved by Find).

Tested offscreen on the 35-photo album (37 checks: one player tagged alone, three and then all of a player's
photos answered at once, a No taking the tag off and ⌘Z putting it back, close and reopen with everything
there). Not run on a Mac or on the real 19,000.

## 6bn-2. Identify Players: a measured pass for accuracy (Dec 2, 2026)

**Asked for:** "do another pass through the code and tests to see if there's anything that could be improved to make
the player recognition more accurate."

**A test album worth measuring on** (the first one was 35 photos): 383 of the team's own photos, 32 from each of 12
matches, three a season 2023–2026, downloaded with the app's own downloader (so captions and dates as a real
library has them): 3,539 faces, 303 photos whose caption names someone, 313 (photo, player) pairs. Three
measures, all of `players.identify` itself:
* **found without the caption** — of the 313 named pairs, how many the picture alone (face, number) makes Likely
  or Sure. The caption is the answer key, not the evidence;
* **off-roster players** — every season's roster is given the players who weren't on the team within a year of
  it (11 / 3 / 4 / 9 of them). Anything found for one of them is false (bar an alumna in the stands);
* **the number under the face** — where a confidently matched face has a jersey number read under it, does it
  agree; and faces whose owner is known (caption names her *and* her number is under the face): right, given to
  a team-mate, or unmatched.

| | before | after |
|---|---|---|
| named players found without the caption (captioned album) | 62% | 65% |
| … with every caption hidden (album teaches itself) | 41% | 58% |
| … one match alone, captions hidden — nothing kept / with what the other 11 taught | — | 45% / 60% |
| off-roster players at Likely or Sure / To Check | 3 / 34 | 3 / 16 |
| claims a caption doesn't make, left in To Check | 405 | 269 |
| confident faces whose jersey number reads otherwise | 11 of 124 | 0 of 111 |
| known faces given to a team-mate | 2 of 63 | 0 of 63 |
| a player tagged from a caption naming someone else's number | 2 | 0 |

(The last three rows are partly by construction — the new code uses the number under the face — the first five
aren't.)

**What was wrong, and what changed** (`players.py`):
1. **A caption's number was taken for a player's whoever it was given to** — "Nebraska Cornhuskers guard Ramel Lloyd
   Jr. #2" (a basketball player in the stands) made two photos Likely Bergen Reilly, and "Wisconsin's Sarah
   Franklin (13)" would have done it for #13. `number_owner`: the name beside the number decides — hers (0.95),
   someone else's (not taken), nobody's (0.62, as before).
2. **Number and face were added up wherever they were in the picture.** `under_faces` ties a read number to the
   face it's under (measured on faces already known: the number's middle is 0 ± 0.3 face-widths across and
   1.5 ± 0.2 face-heights below the chin, its box about 0.6 of the face's height → `ZONE`). `match` then: her
   number under a face ≥ 0.25 like her is the same body (0.50 + 0.28c — Likely by itself, Sure with the face);
   another number under the face (read ≥ 0.8, and not half of hers: "5" under #15) halves the face; her number
   under a clear face < 0.10 like her, when she's well known, is the other team's and is left out.
3. **The album's best lesson wasn't used**: a caption names her and her number is under a face (`numbered`). On
   faces known that way, learning from "caption names one player + one big face" alone (what there was) matched
   69% at likeness ≥ 0.45; adding these, 83%. And "one big face" lessons were noisy — 27 of 69 didn't resemble the
   player's other faces — so `References.weed` now drops a learnt face unlike her others (< 0.28) or more like
   another player's, and `anchors` / `more_anchors` skip a face over someone else's number.
4. **Every season's roster photo** is a reference (15 of 29 players have more than one), not just the latest.
5. **One face, one player** (`match` pairs them likeliest first), and **nothing is offered under SFace's own line**
   (0.363): with learnt references, real matches are either above 0.40 or far below it, while 0.30–0.36 was
   where strangers landed — that band was most of the To Check flood. `FACE_STEPS`: Check to ~0.44, Likely from
   there, Sure from ~0.51; `LEAD` 0.05.
6. **Learnt faces are kept** (`Learnt`: Application Support/…/Players/learnt.json, on the Mac only, 40 a player,
   surest kinds kept when full) and **an uncaptioned album teaches itself** (`confident`: a face ≥ 0.58 like her
   and 0.15 ahead of the next player, or ≥ 0.42 over her number). The person's Yes is the surest reference; a No
   un-teaches that photo. Window: "Remember faces between albums", "Forget Learnt Faces…".
7. Small: a date in a folder's name gives the season when the file has none; a caption written into a file twice
   (EXIF and XMP, with `&#xA;` line breaks) is read once.

**Tried and dropped** (measured, no gain): reading the jersey again in a crop under each face (16 right of 43
against 20 for the whole photo, plus new misreads); averaging each face with its mirror image (rank-1 90% → 91%,
nothing at the thresholds); other likeness rules (top-1, top-2, top-5 — each buys 1–2 points of recall for twice
the off-roster matches); a wider or tighter lead, weeding line or reference limit (no change).

**What limits it now**: the face model. Of the 114 named pairs still not found without the caption, 10 photos show
no face at all, 27 have no face even 0.25 like her (turned away, hidden), and 69 have her face at 0.25–0.45 —
SFace, a small model, on small turned faces. A stronger face model would be the next real step (and a different
licence and download); numbers read by Apple's reader on the Mac (`ocr_helper.swift`, still never compiled) may
well beat the bundled one, which reads her number in about half the photos it's visible in.

**Not tested**: nothing on a Mac, nothing at a real library's size (440 galleries), no album from another outlet
(their caption styles are only covered by the made-up captions in the checks), and "off-roster" is a stand-in for
the real question (opponents and crowd), which it measures only as far as they look no more like the players
than former players do. Checks: `t_unit.py` (22) and the window test (20) in the scratchpad.

## 6bn. Mac: Identify Players — captions, faces and jersey numbers against the roster (Dec 2, 2026)

**Asked for:** "use the number recognition + facial recognition to identify all Nebraska Volleyball players in a
given album, dating back to 2023" (with the four roster pages: current, 2025, 2024, 2023).

**The rosters** are data: `mac/nebraska_volleyball_roster.json` — per season (2023: 14, 2024: 14, 2025: 17, 2026:
16; 29 players in all) number, name, slug, position and the site's address of the player's photo, read from the
roster pages' own data (`__NUXT_DATA__`, key `roster-<id>-players-list` — `players.read_roster_page`, which
`fetch_season` / **Update Rosters** uses to read a season again; kept in Application Support/…/Players/roster.json
and laid over what ships). The slug gives the name she goes by: "bekka-allick" for Rebekah Allick — the captions
say Bekka (`Player.known_as`, both forms are matched).

**Season first** (`taken_year`: EXIF date, else the date in the name, else the file's): a number or a face is only
matched against that year's roster — #10, #11, #3, #8, #9 and #14 all change hands between 2023 and 2026.

**Evidence** per (photo, player) → `Sighting` (best of each kind, `jersey.combine`, the same Sure / Likely / Check):
caption names her 0.97; caption gives only her number (and says Nebraska) 0.62; a face (`from_faces`): each face's
likeness to each player = mean of its three best cosines to her references, mapped by `face_score` (0.30 → 0.16,
0.363 → 0.42, 0.45 → 0.74, 0.55 → 0.92; × 0.55 when the next player is within 0.04), one face per player; a number
read on a jersey (`from_numbers`) 0.34 + 0.24c for two digits, 0.20 + 0.18c for one — **never past Check alone**
(opponents wear numbers), Likely/Sure with a face.

**References** (`References`): the roster photo's face, plus the album's own — `anchors` (caption names one player,
photo shows one face or one far larger than the rest) and `more_anchors` (caption names players; the face most
like each, ≥ 0.40 and more like her than like the others named) — up to 30 a player. A photo's own face is left out
when it's judged (`likeness(but=path)`). Faces come from `faces.analyse` (YuNet + SFace, the People models) and are
kept in the facts store ("player-faces": box, quality, the 128 numbers as float16) — **on the Mac only**, like the
roster photos (Application Support/…/Players/headshots); nothing about a face is written to the drive.

**The window** (`players_window.py`): players on the left with counts (keyed by slug — one row across seasons),
her sightings in a grid most-likely-first (rebuilt from `found` on a 0.7 s timer while the run streams; 1,500
tiles at most, small pictures made by a three-thread pool, the large one loaded when chosen), preview with the
face/number boxed, Y / N (remembered: `jersey.Decisions` under "player:<slug>"), Tag → `Pane.set_tags_many({tag:
paths})` — one undo step; tags are first names in lower case (`Player.tag`: "harper", "bekka") or whole names;
Save Report… (`write_report`).

**Measured** on 35 real photos (2023 Utah State, 2026 Minnesota, three archive photos): captions named players in
33; faces alone were Likely-or-better 15 times — 9 agreeing with the caption, 5 pointing at someone the caption
didn't name, and of those 5 the jersey under the face was readable in 4 and agreed each time (#27, #2 ×3); of the
players the captions named, only about a quarter had a face matched that confidently (action shots: faces turned,
small). 13 album faces were learnt as references. Whole run 28 s, 0.5 s the second time.

**Not tested / limits**: nothing at the size of a real album, where the self-taught references should lift the
face recall — or, if a caption is wrong, teach a wrong face (they're capped and averaged, but watch the first
real run); no album without captions; other outlets' caption styles; Apple's reader (`ocr_helper.swift`) still
never compiled. Rosters before 2023 aren't included.

## 6bm. Mac: Find Jersey Number — photos of someone wearing #27, with confidence, review and tagging (Dec 2, 2026)

**Asked for:** "a function/action that finds all photos in a given folder … of an Individual wearing the number 27.
Then, produce a report/output of the findings, and also assign confidence scores. Allow the end user to review the
photos that are low confidence to confirm if the jersey number is #27 or not. Then, once the user confirms, tag all
of the photos in the results/output with '#27'." (Six crops of 27 on red, white and black jerseys came with it.)

**What was measured first.** An open text model (PaddleOCR PP-OCRv4 mobile, via onnxruntime) read banner text
well but its text *finder* gives jersey numbers on moving bodies almost no weight — on a real Huskers photo with a
large red 27 its probability there was 0.0. Where it does find them it reads them well (four of the six crops,
and one of two real game photos with #27 showing). Captions, on the other hand, carry the numbers on every
Nebraska-site photo ("Nebraska outside hitter Harper Murray #27"). So: three kinds of evidence, weighed.

**Evidence → confidence** (`mac/jersey.py`): caption gives the number (`says_number`: "#27", "No. 27", "number 27",
"jersey 27", "(27)"; never a bare 27 — a score, an age) 0.97; a caption naming someone the folder's captions give
the number to (`names_for`, e.g. "Harper Murray #27" → "Harper Murray"; typed names too) 0.80; the picture: a
clean "27" 0.50 + 0.42 × the reader's confidence, "27" inside a longer reading 0.35 + 0.25c, a look-alike ("Z7",
"2T") 0.20 + 0.15c, a lone "2"/"7" read surely 0.16. The best of each kind only (the same 27 read at two sizes is
one piece of evidence), combined as 1 − Π(1 − s). Bands: **Sure** ≥ 0.85, **Likely** ≥ 0.60, **Check** ≥ 0.15.
`Finding.tagged`: the person's answer, else Sure or Likely.

**Readers.** `PictureReader`: PP-OCRv4 det + rec ONNX (RapidOCR's export on Hugging Face, `SWHL/RapidOCR`,
SHA-256 pinned, ~15 MB into Application Support/…/Text Models — the People models' way), numpy + Pillow around
onnxruntime (no OpenCV): finder at 960 and 1600 px (small pictures enlarged), flood-filled at half size, boxes
widened (the DB "unclip"), each read at 48 px high, CTC-decoded with the character list the model carries; only
readings with digits (or Z/T) are kept. `VisionReader`: Apple's `VNRecognizeTextRequest` (accurate, no language
correction, three candidates each) through `mac/ocr_helper.swift`, kept running (a path in, a JSON line out),
built with swiftc like the geocoder — used beside PaddleOCR when it builds. Readings are kept in the facts store
("jersey-read", path + modified time + reader + `VERSION`).

**The run** (`jersey_window.JerseyWindow._work`, a worker thread): photos under the folder (`photos_under`); every
caption (Pillow: EXIF ImageDescription, IPTC 2:120, XMP dc:description — no ExifTool, four at a time); names
learnt and shown; caption evidence; then the pictures of photos the captions didn't make Sure, two at a time.
Findings stream into the grid, kept most-likely-first; pictures for the tiles and the preview are made off the
window's thread.

**Review and tag**: Show (Everything / Sure / Likely / To Check / Confirmed / Turned Down); the preview boxes the
reading; Y / N (and Clear My Answer) — remembered per folder and number in Application Support/…/jersey-reviews.json
(`Decisions`); in To Check it moves to the next. **Tag** goes through `Pane.set_tag` (undoable; tags are stored
without "#" — `shared_tags.normalized` — so it's the tag "27", shown #27 on both apps) and asks first while some
are still unchecked. **Save Report…**: `write_report` CSV.

Tested offscreen (`t_jersey.py`) on the real Nebraska photos fetched earlier plus the six crops: both captioned #27
photos Sure (97%), the Iowa photo that only names Harper Murray Likely (80%), Laney Choboy's #6 photo not listed,
four crops read 27 (85–92%), the folded crop To Check (16%); review, remembered answers, turned-down Likely not
tagged, Tag and ⌘Z, the report, a second run in 0.3 s. **Not run on a Mac**: `ocr_helper.swift` has never been
compiled, so Apple's reader is untested; PaddleOCR misses most jersey numbers it isn't shown up close (two of the
six crops — the folded one and a dark, small one — weren't read as 27), so a folder without captions will lean on
the review.

## 6bl. Mac: filter by Year, like the iPhone — `YearPass`, `PaneModel.year`, `year:` in search (Dec 1, 2026)

**Asked for:** "Allow the user to filter by year in the Mac app, similar to the iOS app."

**The iPhone's rule, kept** (`FolderView.filtered`, `year(of:)`, `folderYears`): a file's year is its capture date
(EXIF / the movie's own), else its modified date; with a year chosen the folder shows that year's files and the
folders that hold anything from it, a folder not yet looked through stays until it's known, and the choice is the
folder view's (it stays as you move about). The years offered are counted, newest first.

**Mac** (`photo_browser.py`): Filter ▸ **Year** sits after Format (the iPhone's chip order: Type, Format, Sort, Year).
- `year_of_file` = `taken_of` (the facts cache "taken", by path + modified time — the same reading Age uses, so
  a folder counted for one is quick for the other) → its year.
- `YearPass` (worker threads, four reads at once, capped at 250,000 files): the folder's own files first, then
  each folder inside it, whole; sends ({year: count under the folder}, {path → a file's year, or a folder's
  frozenset once its whole tree is read}, files looked at) every 0.4 s. Every file's year is sent, not only the
  folder's own — a search's results under the folder are filtered by the same years.
- `PaneModel.year` / `years` / `add_years`: the listing filter — a folder hidden only once its set is known and
  lacks the year; a file not read yet goes by its file date until it is (keys NFC, as `bubbled`).
- `Pane.year_filter`, `_count_years` (started by opening the menu, setting a year, or opening another folder with
  a year set — `location_changed` → `_years_follow`; a run for another folder is stopped; recounted after 20 s),
  `_fill_year_menu` (All Years, "Counting years… N looked at", each year with its count, then **All of N in
  Subfolders Too** → `search_here("year:N")`), the chip ("2024"), `filter_summary` ("taken in 2024"),
  `any_filter`, `clear_filters`, the menu title.
- Search: `year:` / `taken:` (`year_ranges`: "2024", "2020-2023", "2019,2021", ">=2020", "<2015"; `-year:`),
  matched per file by `_matches_year`; like `age:`, never a folder. `date:` is unchanged (the file's modified date).

Tested offscreen (`t_year.py`): a file dated only inside it and one dated only by its file, counts with
subfolders, newest first, each year's listing (a folder kept for a photo two levels down), the year kept into a
folder, the chip, the deep list, `year:` parsing; the Age, Show and chip tests still pass (the Age test's funnel
order now has Year). Not run on a Mac or a real library.

## 6bk. Mac: HDR videos make proper GIF covers; the app opens on the Extreme SSD; the Nebraska window opens from the built app (Dec 1, 2026)

**Asked for:** "Update the highlight folder thumbnails' GIFs to properly support HDR videos on the Mac app. Right now
the GIFs from HDR videos look super washed out and over exposed. Also, if the "Extreme SSD" drive is plugged in,
that should be the default view/screen that the Mac app goes to when it is opened up." — and, while that was under
way: "when I click on "Download Nebraska Volleyball Photos.." in the Mac app nothing happens".

**HDR → GIF** (`mac/hdr_lut.py`; `frame_export._ffmpeg_filters` now uses it, so GIF covers, the GIF editor's
preview, Save Frame's and Export All Frames' ffmpeg way all change together). Before: the tone map was `zscale` +
`tonemap=hable`, used **only when ffmpeg had zimg** — Homebrew's isn't always built with it, and then the HDR signal
went through unmapped: BT.2020 colours read as BT.709 and the HLG/PQ curve as ordinary gamma, flat, grey and pale.
Where zscale was there, measured on a synthetic HLG clip, reference white (signal 0.75) came out 159 of 255 and the
top of the range crushed together. Now a 3D LUT made here, applied by `scale` (BT.2020 YUV → full-range RGB, 16-bit)
+ `lut3d` — both in every ffmpeg: PQ EOTF or HLG inverse OETF + BT.2100 OOTF (1000-nit display) → nits; BT.2020 →
BT.709 with out-of-gamut colours pulled toward their own grey; tone mapping on each pixel's largest channel (hue and
saturation kept): unchanged below 55% of reference white (203 nits), a Reinhard shoulder that makes 1000 nits
exactly white above it; the sRGB curve. Measured on the same clip: HLG greys 0 / .25 / .5 / .6 / .75 / .85 / 1.0 →
1 / 60 / 138 / 172 / **233** / 246 / 255; a PQ clip's reference white 236. 65³ points, one file per kind, written
once to Application Support/…/luts (`VERSION` in the name). HDR is found by ffprobe beside ffmpeg (the old code
built its path by replacing "ffmpeg" everywhere in ffmpeg's path), else on the PATH, else from `ffmpeg -i`'s stream
line. Standard-range videos get no filter at all. **Covers made earlier stay as they were: make them again.**

**Opens on the Extreme SSD** (`photo_browser.launch_drive`, `LAUNCH_DRIVE`): at launch, when `/Volumes/Extreme SSD`
(or a renumbered "Extreme SSD 1") is there, the main pane opens at its top instead of the last folder; `--from`
still wins. Go ▸ Drives ▸ **Open on Extreme SSD at Launch** (setting `launch/drive`, on by default) turns it off;
`launch/driveName` would name another drive.

**"Download Nebraska Volleyball Photos…" did nothing** in the built app: `build_app.sh` (PyInstaller) packs only the
data files it's told about, and `nebraska_volleyball_galleries.json` wasn't one — the window's `load_list` failed
inside a menu command, where an exception is printed to a console nobody sees. Now the list is added to the bundle,
looked for in `_MEIPASS` too (`nebraska_volleyball._list_file`), and `open_nebraska_volleyball` shows any failure in
a warning. Two Swift helpers missing the same way were added: `gainmap_helper.swift` (HDR gain maps kept through
Mac edits fell back to the plain save in the built app) and `stitch_helper.swift`. **Anything new under `mac/` that
a module reads at run time must get an `--add-data` line in `build_app.sh`.**

Tested: the HDR clips above (and the ffmpeg-only HDR detection, and an SDR clip left alone); the launch drive
(found, opened on, turned off, renumbered, absent) and the Nebraska error and normal paths offscreen; the earlier
GIF tests still pass. **Not tested:** a real iPhone HDR (Dolby Vision 8.4 / HLG) video on a Mac, and the app built
with `build_app.sh` (PyInstaller isn't run here).

## 6bj. Mac: thumbnails arrive softly, pinch to resize, hover on tiles (Dec 1, 2026)

**Asked for:** "Research UI/UX improvements to modernize the Mac app and enhance its UI/UX, look & feel,
usability and performance."

**What the research said.** Two threads. (1) Perceived speed in an image grid comes from reserving each
picture's place and showing a quiet stand-in until it loads — the dominant-colour / placeholder technique
(WordPress's performance team, Drupal's Color Thief module, image-placeholder guides: "a CSS shimmer skeleton
for grids", "set width and height to prevent layout shift"). The Mac grid drew each file's generic Finder icon
until its thumbnail came and then swapped it for the photo — a different shape and colour, so a fresh folder
flickered tile by tile. (2) Current macOS (Tahoe reviews in MacStories and Six Colors; Apple's WWDC25 design
talk) keeps Finder's and Photos' look restrained — the modern feel is in quiet hover states, soft transitions
and direct manipulation (Photos' pinch to resize the grid), not glass for its own sake. The app already had
the rest of the list from earlier rounds (toasts and undo §6ak, filter chips and history §6bg, type-to-select —
Qt's own, confirmed working).

**A placeholder where a thumbnail is coming** (`draw_placeholder`): icon view draws a faint rounded square the
size of the picture's square (2 px corners in a tight grid) instead of the file icon; the Photos view's tile
grey already is one, so it no longer draws an icon there. A file that was tried and has no thumbnail —
`Thumbnails.failed`, a cached `None` — still gets its file icon, so "coming" and "can't" look different.

**Fade-in** (`Thumbnails.opacity`, `_arrived`, `fading`, `FADE` = 0.18 s eased): `_done` notes when a
thumbnail arrives; the delegates draw it at that opacity over the placeholder; a 16 ms timer emits `fading`
— connected only to the panes' grid viewports, never `ready` (which also refreshes the highlight strips) —
and stops as soon as nothing is fading. At most 400 arrivals are tracked at once (a huge prefetch simply
appears). Folder covers don't fade. **Reduce Motion** (`reduce_motion()`: `defaults read
com.apple.universalaccess reduceMotion`, read once; `PHOTO_BROWSER_REDUCE_MOTION` forces it) turns the fade off.

**Pinch and ⌘-scroll to resize** (`Pane.zoom_gesture`, `resize_thumbnails`): on the grid's viewport, a trackpad
`ZoomNativeGesture` accumulates until it's worth a step (`PINCH_STEP` 0.06 → 12 px of the size slider); ⌘ +
wheel (Qt's Control modifier) steps 12 px a notch. Both move **the size slider** — so the size is remembered
per pane and ⌘+ / ⌘− stay in step — and keep the tile under the pointer in view. Plain scrolling is untouched;
list view ignores it.

**Hover** (`GridView`: mouse tracking + `WA_Hover`): icon view backs the pointer's tile with a faint rounded
square like the selection's, not in a tight grid (tiles touch there) and not over a drop target.

Tested offscreen (`t_motion.py`: fade curve and timer stop, failed vs pending, pinch and ⌘-scroll steps, the
limit, the size remembered, plain scroll unchanged, Reduce Motion; `t_ux.py`, `t_hl.py`, `t_gif.py` still
pass). **Not on a Mac**: a real trackpad's pinch values (the step may want tuning), the hover on real
hardware, and Reduce Motion read from System Settings.

## 6w-3. Make Book: pictures beside the text, placed and sized freely, on a live page — `mac/bookify.py`, `mac/book_pictures.py` (Nov 23, 2026)

**Asked for:** "allowing the user to embed pictures next to text/paragraphs. Give the user full autonomy as to
where the pictures go, giving them previews, and allowing them to free form modify the size of the pictures."
Before this a picture could be a page of its own, across the text or half its width, placed by chapter or by a
typed page number, with no picture of the result until the book was made again.

**The typesetter (`bookify.py`).**

- **Text flowing round a picture.** `where: "beside"` + `index` (the paragraph) + `side`. `beside_flowable`
  builds a `Beside` — ReportLab's `ImageAndFlowables` — from a `FloatPicture` (a compact flowable: the picture at
  exactly the asked width with its caption under it; it answers the `_restrictSize` / `_unRestrictSize` /
  `_oldDrawSize` that class asks of an Image) and a list of paragraphs: the picture's own paragraph and up to
  `FLOAT_REACH` (14) after it. `ImageAndFlowables` splits them itself: what fits beside the picture is set to the
  width that's left, the rest across the page, over a page break if need be. `build_story` gathers the
  paragraphs (`floating`, `settle()`): a chapter, section, scene break, drop-cap opening or another picture ends
  the gathering. A chapter's first paragraph with a picture beside it loses its drop cap (`opening_paragraph(…,
  dropcap=False)`): text can flow round one thing. Two pictures beside the same paragraph: the first floats, the
  second goes under it (known; the window doesn't prevent it).
- **Any width.** `width` — a part of the text's width, 0.08–1 (`picture_width`; `size: "free"`); beside the text
  at most `FLOAT_MOST` (0.7). `align` left / center / right for a picture between paragraphs. A width asked for
  outright may use 90 % of the page's height (the old "wide" / "half" keep 62 %); a float 85 %. A picture too
  tall for its width is drawn as large as fits — the window says so. Captions sit under the picture at its width,
  not across the page.
- **Where everything landed.** `BookDoc.afterFlowable` → `_seen` records, per paragraph, its pages *and boxes*
  (`state.el_boxes`: page, x, y, w, h in points) — for the pieces inside an `ImageAndFlowables` too (`_C0` beside
  the picture, `_C1` under it; a piece after a page break is a plain `ImageAndFlowables`, which is why the test is
  for that class). Pictures note their own box when drawn (`_note_picture` → `state.pic_boxes`).
- **`Draft` — one page, fast.** The text is read once (`_setup`, shared with `make_book`); `Draft.page(pictures,
  top, out, real_page=, head=, follow=, follow_el=)` sets the stretch from element `top` (`build_story(span=…)`:
  no title page or contents; the state before the stretch — chapter count, opening / after-a-break — is walked
  through so the first lines look as they will) and returns the page's boxes. A left-hand page gets one blank
  page before it so its margins are that side's; `folio_offset` makes the folio the real one; `Mark("head")`
  gives the running head. `follow` / `follow_el`: when the picture (or paragraph) was carried on to one of the
  next three pages, that page is the one described (`pushed`). Pictures are read and sized once per draft
  (`_prepared`). The paper is flat (the texture is the slow part). ~0.1 s a page on the test text. `Draft.plate`
  is a page-of-its-own picture.

**The window (`book_pictures.py`; `book_window.py` only opens it, with `options=self.options()` so the draft is
set as the book is).** Left: the pictures (what each is, where) and the selected one's choices — Where (7 kinds),
Paragraph (◀ Earlier / Later ▶), Chapter, Side / Place, Width (slider + box), Caption. Right: `PagePreview` — the
page image (QtPdf) with the boxes to take hold of:

- click a paragraph → the picture goes there (`picked`); drag the picture → dropped on a paragraph, at the side
  of the half it's dropped on (`moved`); drag a corner → `width_for`: the opposite corner stays, shape kept, the
  larger of the across / up-down pulls counts (`resized`); click another picture → it's selected (`chose`);
- ◀ ▶ / the page box go through the pages of the book as made that have text (`page_tops`: page → the element it
  starts with; a chapter heading, section heading or scene break right before it is included — `_top_for`); Find
  goes to a paragraph with the words and marks it;
- every change re-sets the page on a worker thread (`_typeset`, one at a time, the latest wins; 70 ms debounce);
- new pictures land beside the text on the page in view, one paragraph after another, right then left.

`placements()` gives `make_book` entries; `_from_placement` reads them back, old-style ones too ("wide" → 100 %,
"half" → 50 %, "on page N" → the paragraph there). Buttons are not auto-default: Return in Find or the caption
presses nothing.

**Limits, said plainly.** The preview page starts at the paragraph that begins that page *in the book as made*;
a paragraph that began on the page before is shown whole, and with several pictures on earlier pages the real page
breaks drift — the picture stays with its paragraph regardless, and the made book is the truth. Not tried on a
Mac: the dragging (tested by sending the mouse events offscreen), and how it feels on a long novel.

Tests (scratchpad `book2/`): `t_engine.py` (flow round, widths, sides, the page preview's boxes and speed, the
old kinds), `t_window.py` (place by click, drag, corner-resize, slider, Find, kinds, reopen), `t_flow.py` (Make
Book → Pictures → the book set again; remembered), and the earlier `book/test_bookify.py` / `test_contents.py`.

## 6q. Photo Browser for Mac Find Duplicates — `mac/duplicates.py`, `mac/duplicates_window.py` (Nov 3, 2026)

A port of §2 (same three kinds, kept apart, same threshold 6, same normalized names, same Oldest/Newest from
millisecond dates, same "Frame" toggle), with deliberate differences:

- **Subsets aren't listed again.** iOS dedupes identical sets only, so "IMG_1 / IMG_1 (1)" showed as a name
  group beside the exact group already holding both. Here a group wholly inside one already listed is
  skipped.
- **Similar name keeps photos and videos apart** — `IMG_0001.HEIC` + `IMG_0001.MOV` is a Live Photo. With
  subfolders, a name group is per folder (every camera folder has an `IMG_0001`).
- **Identical (SHA-256) for exact groups**, in the background, and only identical groups are offered to
  **Select Extra Copies** — the one bulk pick. iOS deliberately has no bulk delete ("the user chooses which
  copy goes"); this keeps that spirit: it only *ticks* (keeper: most tags, plain name, oldest birth time,
  shortest path), the person still presses Move to Trash and confirms, and it never touches groups that
  aren't byte-identical.
- **Subfolders** optional (iOS: one folder). Pairing uses 7 bands over the 64 bits (pigeonhole: within 6
  bits ⇒ one band equal) instead of all pairs, so a drive-sized scan stays fast; `test_duplicates_core`
  checks it finds exactly what the all-pairs compare does. A band bucket over 5,000 (flat colour) is skipped.
- **No remembered result** (iOS's `DuplicateScanCache`); instead dHashes are cached on disk
  (`~/Library/Caches/PhotoBrowser/dhash.json`, by path|mtime_ns|size) and only files sharing a byte size are
  opened for dimensions, so a rescan is quick. Not Duplicates is this Mac's own
  (`~/Library/Application Support/Photo Browser for Mac/not-duplicates.json`) — not shared with the iPhone's.

The window never deletes: Photo Browser for Mac's `find_duplicates` hands it `DupHooks` (thumbnails from the shared
engine, the Trash with tags forgotten, the viewer — whose own Move to Trash prunes the groups — and reveal).
A double-click opens without leaving a tick (`Tile.restored` puts it back as it was before the clicks).

## 6r. Photo Browser for Mac: one window, Split View on a toggle — `mac/photo_browser.py`, `mac/menubar.py` (Nov 3, 2026)

Photo Browser for Mac opens as **one pane**, like Finder; the From/To pair is **Split View**, for transfers. The window
still holds both panes (`src`, `dst`) in the `panes` splitter — `MainWindow.set_split(on)` only shows or hides
the To pane, the Move/Copy bar (`action_bar`) and the FROM chip, so a transfer's code paths are unchanged.
Toggles: the split button at the end of the From pane's header (`Pane.split_btn`, hidden on the To pane),
View ▸ Split View (⌘\\, the one binding — in `menubar.py`, checkable) and, on the From pane's right-click
menu outside Split View, "Move or Copy in Split View…" in place of the Copy/Move entries (the selection is
kept). Opening it splits the width evenly (again on the next tick, after the From pane's minimum width has
settled).
- **The To pane loads lazily** (`_dst_ready`): nothing is listed on the SSD until Split View first opens, then
  it goes to `--to`, else its last folder (`To/location`), else the first external volume, else home. Only
  `Pane.go` writes `To/location`, so an unopened pane can't wipe it.
- **Remembered** in QSettings `split`; `--to` on the command line forces it on (without saving), which is why
  every older offscreen test, all passing `start_to`, still runs split. The launchers pass no `--to`.
- **Closing it moves the focus to the From pane** (`active_pane` is the From pane whenever the window isn't
  split, so menu commands never act on the hidden pane), and outside Split View File ▸ Copy/Move to the Other
  Side (⇧⌘C / ⇧⌘M, `transfer_selection`) open it rather than sending files into a folder you can't see — a
  To pane closed after use still has one. Drags from Finder onto the one pane still transfer, as before.

## 6t. Photo Browser for Mac Remove Objects — `mac/inpaint.py`, `mac/remove_window.py` (Nov 3, 2026)

TouchRetouch-style removal: a lasso/brush mark, filled from the photo itself by **multi-scale exemplar
completion** (Wexler, Shechtman & Irani 2007 + PatchMatch, Barnes et al. 2009 — Content-Aware Fill's method),
numpy only. Erase Area's membrane fill (`retouch._membrane`) is the coarsest level's first guess; its
`_grow`/`_box_blur` are reused.
- **Levels**: halve (known-only 2×2 averages; a block is unknown if any of its pixels is) until the hole's long
  side ≤ `COARSEST` (20). Per level: targets = every 7×7 patch touching the hole; sources = patches wholly
  outside it (and off the edge). EM: PatchMatch search (propagation from neighbours 8/4/2/1 px away, then random
  search in halving circles; all patches at once), then voting (each hole pixel = weighted average of covering
  patches, weight exp(−d/2σ²) × `CONFIDENCE`^depth — patches deeper in the hole count less, so structure enters
  from the edges). Distances on all 49 pixels below `FULL_PATCHES` targets, else on every other one.
- **A finer level starts from its own pixels along the coarse matches** (`init_from` → a vote with flat weights),
  not from the enlarged coarse image. That was a real bug: matched against the blurred upscale, a thin line came
  out a row off and each level doubled it (a horizon ended 15 px high). Measured fix, not a guess (tests carry it).
- **Last pass at full detail** copies each hole pixel from its match's centre (`copy_centres`) after one more
  search — averaging the votes had visibly softened grass/noise.
- **Big holes** (long side > `HOLE_MAX` 280) are worked at a smaller size; `_to_full` copies the original's
  pixels along the matches scaled up (averaged over the 3×3 neighbours' matches, so seams between matches blend)
  and adds the worked result's low frequencies over a wide box (6/scale) — wide on purpose: narrow, it imprinted
  the small result's soft stripes.
- **Region only**: `remove_region` works on the hole's bounding box + a margin (1.5× its size, ≥ 64 px) and
  returns (y0, x0, patch) — float work never touches the rest of a 48 MP photo; the window's undo steps are those
  patches. The mask is grown by max(2, 0.25 % of the short side) first; the hole's outer 2 px are blended 60/40.
- Synthetic benchmark (sky gradient, 3-px fence line, striped noisy grass): mean error vs. the hidden truth
  7.3 (smooth fill 17.5), grain std 39.3 vs. truth 39.4; ~4 s for a person-sized hole, ~7 s for a 700×300 one on
  the sandbox CPU.
- **Window**: the mark is an ARGB overlay ≤ 4096 px (scaled up for the removal); lasso fills on release, brush /
  eraser paint with Source / Clear composition; "Remove as I draw" (remembered) runs on release; work on a
  thread with a bar, Esc cancels between rounds. Saving is batch_crop's (`encode_like` + `write_in_place` /
  `write_beside`, label "retouched"); Photo Browser for Mac carries tags to a new photo, adds "retouched", forgets the
  thumbnail and tells open viewers to `reload`.
- Not done: a learned inpainting model (LaMa-style) would do better on unique structure; it would need a model
  download and an ML runtime, and couldn't be tested from here.

## 6x. Photo Browser for Mac Remove Watermark — `mac/watermark.py`, `mac/watermark_window.py` (Nov 6, 2026)

Two ways in, one result: **by look** (any words, any number of copies — the batch path after one box) and **by template** (a box, or the same words again — exact when copies repeat). Both un-blend.

For the person's own art signed with a see-through watermark repeated across each piece (their example: "John
Meier artwork" ~12× over a 1104×2000 WebP, white at α ≈ 0.16), whose originals are lost. Erase Area (§6o) was
the wrong tool: its boxes take everything that stands out in them — on art, the stars and sparks too — and
the copies sit somewhere else on every piece. Here the mark is learned and every copy is *un-blended*:
art = (pixel − α·ink)/(1 − α).

**What the example taught (don't relearn):**
- Copies on one piece are **not** one stamp tiled: the top row was 13 % bigger and turned 2°, and missing from
  the middle of the piece. Hence a similarity transform per copy (`Copy`: centre, scale, angle), found by
  masked NCC over a size × turn grid at a coarse scale (`_coarse`, Padfield's masked NCC, so copies running off
  the edge count) and refined by pattern search at full scale (`_refine`, on the support pixels only).
- A copy at another size is **not the template scaled**: the top copies' "John" sat 15 px further along the
  line (word spacing changes with size). Hence per-word placement (`_parted` cuts the template into words —
  long words into ~3-letter pieces — and `_shifts` searches each ±⅔ letter height along the line, ±⅙ across,
  vectorized over the grid then to 1/20 px); a steady drift across ≥4 parts is folded back into the copy's
  scale/turn (`_bend`). Before this, "artwork" came out clean and "John Meier" left a dark double.
- **Even then, edges are off by ~1 px letter to letter**, and un-blending a template that's off by a pixel
  leaves dark outlines. Hence `matte`: each copy's opacity is *read from the copy* — (pixel − bg)/(ink − bg),
  bg a membrane fill under the strokes — clamped between the template's 3×3 min ×0.8 and max ×1.2: free at
  the edges, held inside the strokes (where a star under a stroke would otherwise read as "more mark").
- One row of copies was a **warmer white** (blue channel at 0.7× the red's strength): strengths are read per
  channel (`_strengths`: the median of measured/template opacity inside the strokes — robust to stars,
  unlike the least-squares fit, which the star field fooled).

**Learning** (`_relearn`, 3 rounds): read every copy (`_readings`), map into the template frame, per-pixel
median — the art differs under each copy and drops out. A pixel needs ≥ half the copies to see it (`need`):
where only one or two copies reach (the rest off the photo) the basketball net's strings became "mark". The
frame gets room each round so strokes the first template lacked (the "J") can grow in, then `_main_block`
crops to the block of strokes joined *along the line* (`_grow_along`: words join, neighbouring copies on
other lines don't) that overlaps where it started (`focus`). Letter height for all of this is the narrowest
band holding 80 % of the starting strokes (`_shape`) — the full spread was inflated 9× by neighbouring copies.

**The first template** (`rough`): what's lighter than a coarse median inside the person's box, specks dropped —
and **straight thin strokes dropped** (`_line`): a bright line in the art crossing the box matches itself all
along every line, and the "mark" learned became the line (40 false copies on a synthetic piece). A learned
template that is a line is refused.

**Different words on different pieces — found by look (Nov 6, 2026, second pass).** The person's marks also
come as random strings ("2025 n498rfhd", "34987h34rtf98"), one to a few per piece, anywhere: no word is shared
and a piece may hold one copy, so neither the kept templates nor a median over copies can work. (A first
attempt split kept marks into *words* and grew each piece's mark from a shared word; it's gone — useless for
random strings and slow.) What *is* shared is the look, `Style` (`style_of` a learned mark: ink, solid-stroke
opacity, stroke width = 2·area/outline, letter height = `_shape`'s band, slant on screen). `detect`:
- every pixel read as (L − median)/(ink − median) on luminance (median over a window a bit wider than the
  strokes, `_median`, PIL's; a second pass with anything brighter than a mark can be swapped out — lines and
  stars lift the median beside them); core = reading within ×0.55–1.9 of the look's opacity and lifted >3
  levels, where the background is ≥ 35 levels from the ink (nearer, texture reads as "mark": a pale piece
  "found" a line of smooth bumps at 0.11);
- **lines in the art first** (`_straight`: pixels on straight runs ≥ 1.4 × the largest letter height at any
  angle but the marks' own ±8°, on the mask thickened 1 px; by doubling — a run of 2s is a run of s and
  another s further, 12 ops an angle instead of 120 — and once for the whole photo, not per candidate:
  173 s → 13 s on the example). A run only counts where strokes don't also reach 5 px out on *both* sides
  across it: close-set letters thickened merge into a band with runs of its own, and without that test the
  middle of "q6eqzh" was cut out as a line;
- candidates: core joined at ⅓ letter height; a group bigger than a line (three copies joined by an art
  line into one 1032 × 525 group) is split into bands one letter tall at the looks' angles ±6° (`_bands`);
  each is stretched along itself over gaps ≤ a letter (`_extend`: "2019" sits apart from "q6eqzh") and
  gathers the strokes in its turned rectangle (`_in_rect`), minus pixels already taken (with a margin of
  0.4 letter height — else another look made a "line" of one's soft edges);
- a line passes with: band height in range, length ≥ 5 × height (a highlight along a pole was 3.7 ×), slant
  within 12°, stroke width ≤ 1.8 × the look's, density 0.08–0.75, ≥ 4 pieces of ≥ 0.07 × (the *look's* letter
  height)² — a row of star dots measured its own height small and passed by it — median lift ≥ 5 levels, and
  channels agreeing on one opacity against a membrane fill (`_line_alpha`: core held ±30 % of the line's
  level per channel, edges free);
- looks alike are merged (`_looks`), each searched with its own ranges, sharing the median cache and `taken`
  — pooled ranges of a 0.13 and a 0.30 mark let a 0.06 "line" of texture through.
`by_look`: with ≥ 3 lines of one length, the clearest becomes a box for `from_box`, kept if its copies cover
≥ 70 % of them (repeated words: median template beats per-line reading, 8–13 → 3.4–5.5 on the shared-words
set; on random strings with few copies it isn't kept). `auto`: the last 4 kept marks (same words, `_grown`
check for extra words), then `by_look` with every kept mark's look. Only box (and grown) results go in the
library. `clean` re-detects lines at full size when the photo was worked smaller (`factor`), keeping those
near the ones found.
**Measured**: random-string set (8 pieces, 1–4 copies, 0.2–0.35 opacity, sizes ×0.85–1.3, WebP) after one box
on the first: every other piece found automatically, error on the mark 21–50 → 3.7–12 (most 4–7), no false
lines; 5 plain pieces (incl. a pale one) untouched; ~9 s a look a piece (1100 × 1900). The example by look: all
7 readable copies, nothing on the net, sparks or stars. A 2× piece: worked at 3000, saved at full size, 35 → 6.7.
Box-learning guards added on the way: `_line` / `_straight` in `rough` (an art line in the box became the
"mark" and found 40 "copies" along every line), `_unlined` on each round's template — at 2.6 × letter height,
not 1.5: the person's "J" and "h" stems are ~1.5 × the band and were cut, leaving their ghosts on every copy.

**Same words seen before** (the first pass): every mark learned goes in the `Library` (one `.npz` each, 40
kept, least recently used dropped). A kept-mark match is re-read with room round it (`_grown`) — if the
template grows (>15 % more strokes) it was new words beside familiar ones, else "same". Growing is guarded:
≥ 2 seeds, keeps the seed's strokes, peak opacity ×0.5–2 and ink within 45 levels of the seed's. A hit is a
copy only with NCC ≥ 0.2 (and ≥ ¼ of the best) and strength ≥ 0.45.

**Speed** (template path): per piece ~20–40 s on the sandbox CPU at 1100×2000 (a box), ~4–35 s from the library. What got it there: the per-part search vectorized (98 k separate evaluations → batches),
fits only for hits that pass the score check, `_fill` (normalized box averages) instead of the membrane for
internal readings, no per-call padding in `_bilinear`, the coarse photo capped at 560 px (words are small:
a word search at near full size took 12 s per word). Photos over 3000 px are worked at 3000 and the copies
scaled up for the save (`scaled`).

**Measured**: the example — every copy found except one ~invisible white-on-white copy and edge slivers; zooms
show the stars kept and no outlines. Synthetic (DejaVu text at α 0.3, jittered 2–12 % in size, ±2°, WebP q88,
five wordings): mean error on the mark 30–36 → 3.4–6.5 for four pieces (one learned from a box, three grown
from the library), 10.6 for one where a 6 %-bigger row was partly missed; a plain piece left alone; changes off the
mark ≤ ~30 pixels per piece (specks next to strokes).

**Window**: one worker thread does all pixel work, priority box > Look Again > save > the piece on screen >
looking ahead (`_next_job`); a new want sets `_preempt`, which the engine's `cancelled` turns into `Stopped`
and the job is simply picked up again later. The library is touched only by the worker. Saving re-opens each
photo at full size and applies the copies found (`clean`, through `batch_crop`); Photo Browser for Mac carries tags to
new photos and adds "retouched". Smoke-tested offscreen (box → learn → step → box → plain piece → Save as New).

## 6y. Photo Browser for Mac ↔ CapCut — `mac/capcut.py`, `mac/capcut_window.py` (Nov 8, 2026)

Clips out to the CapCut desktop app, finished videos back onto the drive. Entry points: right-click ▸ **Send to
CapCut** (a selection with photos/videos or folders; ⇧⌘K in the menu bar — the context menu only shows the key), a
folder's **CapCut ▸** submenu (`_folder_tools`: Send Photos & Videos Here / Import from CapCut…), Photos ▸ both.
`Pane.send_to_capcut` / `import_from_capcut` / `_capcut_hooks` (thumbnails, tag store, settings, a status-line note).

**Why not write CapCut projects.** Drafts live in `~/Movies/CapCut/User Data/Projects/com.lveditor.draft/<name>/`
(third-party reports, CapCut 5.7), but JianYing/CapCut 6+ store `draft_content.json` encrypted, community tools
report later builds (8.4–9.3) rejecting drafts made from older templates, and none of it is documented. A draft
written here would break on the next update or damage the person's drafts. So the hand-off is what every version
takes: **file drags**. `open -b com.lemon.lvoverseas` opens it (CapCut for Mac's bundle id; then `open -a
CapCut`, then mdfind); handing files to `open -b … file.mp4` is deliberately not done (if CapCut doesn't claim the
type, macOS shows an error).

**The tray** (`CapCutTray`): a `Qt.Tool | WindowStaysOnTopHint` window with `WA_MacAlwaysShowToolWindow` — a tool
window on macOS hides when its app deactivates, which is exactly when the person is in CapCut. Clips ordered on a
worker (`capcut.order`: "taken" reads each file's own date — `media_info` mvhd / EXIF — falling back to the
file's date; "name" natural; "selected"); `ClipList.mimeData` and `DragTile` give `text/uri-list` in list order
(CapCut lays a multi-file drop on the timeline in that order). "Copy to this Mac first" (`capcut.stage`) copies into
`~/Movies/Photo Browser for CapCut/<session>/` as "01 name.mp4"… (Import + Finder's name order keep the order); not
remembered between sends (it would silently copy gigabytes). Each send is a `Session` (id, name, start, clips in
order, the clips' commonest folder, copies) in `~/Library/Application Support/Photo Browser for Mac/capcut.json` (last 60).

**Finding exports**: CapCut's Export panel reuses the last folder and no default is documented (sources disagree:
Movies, Downloads…). `candidate_folders`: the remembered folder, `~/Movies/CapCut` + its subfolders except
`User Data`, `~/Movies`, Desktop, Downloads, Documents, and the same under
`~/Library/Containers/com.lemon.lvoverseas/Data` (App Store sandbox) — never the staging folder. `exports()`
lists .mp4/.mov/.m4v directly in them, newest first; one written to in the last 4 s is still exporting
(`Export.busy`). The tray polls every 2 s for exports since its session started (a file that grew is the same row);
the import window lists all (or since the last send), greying ones in the record's `imported` (path|size|mtime
→ dest). The first import remembers its folder as `exports`.

**Bringing one in** (`bring_in`, on a worker): unique name ("name 2.mp4"), `sc.make_folder`, copy temp → fsync →
rename (straight in on exFAT, CLAUDE.md #12), size checked, mtime kept; Move = `os.remove` after the checked copy
(a plain rename on the same non-exFAT disk). Optional date = the session clips' earliest capture date via
`social.write_meta` (QuickTime tags + file dates; just the file dates without ExifTool). Tags on the GUI thread:
"capcut" + the union of the clips' tags (the copyTags rule — a new file made from files gets their tags). An export
is matched to the latest session started before it (60 s grace, 14 days max): its folder is the destination and its
clips give the tags and date.

**Tested** offscreen (no CapCut here): ordering, drag data order, staging, an export appearing while "exporting…"
then importable, moved into the clips' folder with "capcut" + the clips' tags, the import window copying into
another folder and greying it after; inside Photo Browser for Mac the menu lines, ⇧⌘K, the status-line note.
**Untested with the real CapCut** — the drag itself (CapCut takes Finder drags; Photo Browser for Mac's drags are the same
file URLs) and the export folder, which the window lets the person pick.

## 6z. Photo Browser for Mac Convert WebP to JPEG — `mac/webp_convert.py`, `mac/webp_window.py` (Nov 8, 2026)

Right-click a folder / its empty area / selected `.webp` files, or Photos ▸ Convert WebP to JPEG… (`Pane.convert_webp`).
`webps_in` finds `.webp` (any case, not hidden; `os.walk` for subfolders, skipping hidden and the drive's own folders).
`jpeg_bytes`: Pillow decodes; **quality 95, `subsampling=0` (4:4:4), `optimize`**, never resized; ICC
(`icc_profile`), EXIF (`getexif().tobytes()` — normalised with its `Exif\0\0` header, which WebP's raw chunk may lack)
and XMP passed through; RGBA/LA/P-with-transparency flattened onto white; animated (`n_frames > 1`) refused; a JPEG
only named `.webp` returned byte for byte. `to_jpeg`: `target` = "name.jpg", else "name 2.jpg"… (never overwrites),
`simpcity.write_file` (temp → fsync → rename; straight in on exFAT), read back (`verify` + same size), file
dates copied (`os.utime`). `convert`: four at a time (Pillow releases the GIL while coding), `trash(path)` per
original only after its JPEG checked out — `trashed` / `untrashed` (the Trash refused: the original stays) —
progress and Stop. Photo Browser for Mac's `done`: `carry` the tags to every JPEG; for trashed originals `carry_labels` then
`forget` (a replacement is a move: Favorites / To AI follow); kept originals keep their labels (copy rule).
Tested: a 3000×2000 photo with EXIF date/camera + sRGB ICC (all kept, 4:4:4, PSNR 39.6 dB against heavy synthetic
noise — the worst case for JPEG), transparency onto white, animated left, a clash → "clash 2.jpg" with the old
untouched, a misnamed JPEG byte-identical, a corrupt file reported, subfolders only when asked; inside Photo Browser for Mac
(offscreen) the menu lines, the count, the conversion, the originals to the Trash and the tags + Favorite on the JPEG.

## 6aa. Photo Browser for Mac Rename, Remove Leading Spaces, Duplicate, Rotate — `mac/rename_tools.py`, `mac/rename_window.py`, `RenameJournal.swift` (Nov 10, 2026)

Photo Browser for Mac had no way to rename anything; the person asked for "a function to remove spaces at the very
beginning of file names for an entire folder", and Duplicate / Rotate are the iPhone's that were missing.

- **Remove Leading Spaces from Names…** (right-click a folder, the empty area, or File menu): `leading_space_plan`
  walks the folder (subfolders too — a checkbox) for names that start with whitespace — a space, tab, no-break
  space, or a zero-width character (`INVISIBLE`; Python doesn't call those spaces) — files **and folders**. The
  window lists `old → new` before anything is touched. Never onto a taken name (`free_name`: "a 2.jpg",
  compared without case), never to a hidden name (" .x" is left) or an empty one; deepest items first so every
  old path is still valid when its turn comes. Also `python3 mac/rename_tools.py <folder> [--apply] [--top]`.
- **Rename…** (F2): one file or folder (`single` — no "/" or ":", exFAT's characters refused on exFAT, a
  capitals-only change goes through a two-step rename).
- **What follows a rename** (`apply`): `TagStore.renamed(pairs)` re-keys tags *and* labels in the shared tag
  file — a folder's whole subtree, merged into anything already at the new key, the carried attribute rewritten —
  and **the rename journal**: every rename is appended to `<drive>/.Photo Browser Metadata/renames.json`
  (`{"renames": [{"id", "from", "to", "dir", "at"}]}`; drive-relative, NFC; `from` = the path before the batch,
  `to` = where it ended up after the folders above it were renamed too; last 20,000 / 180 days).
  **Why the journal:** everything the iPhone keeps *on the phone* is keyed by path (captions, covers, birthdays,
  hidden items, profile records, likes); a rename on the Mac orphaned it, as one in Finder does. Now
  `Library.applyMacRenames()` (`RenameJournal.swift`), called at the top of `syncDriveTags` (drive opened / back /
  foreground), reads the entries this phone hasn't applied (`photoBrowser.appliedRenames` in `FilePrefs`), folds
  chains (a→b then b→c; a folder renamed after its contents), and puts them through one `itemsMoved` — longest
  paths first, because `itemsMoved` takes the first folder prefix that matches. Applied whether or not the item
  is still there (the rename happened; re-keying to a path since gone is no worse than the old key).
- **Duplicate** (⌘D): `rename_tools.duplicate` — "name copy.ext" (then "copy 2"), temp → fsync → rename (straight
  in on exFAT), attributes and dates kept; tags and Favorites/To AI go to the copy (`carry` + `carry_labels`).
- **Rotate ▸ Left / Right / 180°** (`Pane.rotate_items`): photos through `batch_crop.apply(CropSpec(quarters=n))`
  (the crop path: re-encoded like the original, metadata kept, in place); videos through `video_tools.rotate` —
  **no re-encode**: ffmpeg rewrites the file with `-c copy` and a new `-display_rotation` (the current one from
  ffprobe, minus 90° per clockwise quarter), every track kept where the container allows (else picture + sound),
  metadata/dates/attributes kept. MP4/MOV/M4V only (a WebM has no such note); needs ffmpeg.

Tested offscreen: the plan (taken names, hidden, all-space, nested folders), tags/labels/journal after the
renames, a failed rename reported with the rest going on; the window and the menus in Photo Browser for Mac; rotate
(photo pixels, video display size and rotation back to 0 after right + 180° + right, size unchanged = not
re-encoded) and duplicate. The Swift side is read, not built (no compiler here).

## 6ad. Photo Browser for Mac: the Dock icon brings every window forward; the volume slider takes a click (Nov 10, 2026)

- **Dock icon.** "It just brings the main Photo Browser for Mac to the forefront." macOS brings all of an app's windows
  forward when a Dock click *activates* it — but a click on one window brings only that window, and a Dock
  click on an app that's already in front does nothing more, so a viewer or Edit with AI stayed behind another
  app's windows. Qt reports every Dock click as `applicationStateChanged(ApplicationActive)` — forced through
  even when already active (its `applicationShouldHandleReopen`). `photo_browser.on_app_state` answers it with
  `raise_all_windows()`: every visible, un-minimized top-level window (`app_windows` — not pop-ups or tooltips)
  raised, the main window first and the window in use last so it stays on top with the keyboard. The same
  signal fires when a click *on a window* activates the app; then only that window should come forward, so
  nothing is raised when the pointer is over one of our windows and away from the screen's edge
  (`_pointer_on_a_window` — the Dock and a hidden Dock's edge are outside `availableGeometry` less a margin).
  Window ▸ **Bring All to Front** calls the same, and the Window menu now lists every open window (it listed
  only viewers). Minimized windows stay minimized.
- **Volume.** The slider was a plain `QSlider`: a click off the handle only paged a step. It's now
  `_JumpSlider` — the scrubber's click-to-jump pulled into a base class (`_Scrubber` inherits it): a press
  anywhere sets that value, and since the handle is then under the pointer the same press carries on as a drag.

Checked offscreen (clicks and a drag on the slider; which windows are raised and in what order; the pointer
rule). The Dock behaviour itself is macOS's and wasn't run here.

## 6ae. Photo Browser for Mac Rename Files… (many, by a pattern) — `mac/rename_tools.py`, `mac/rename_window.py` (Nov 11, 2026)

"Bulk rename files, and rename them based on certain attributes — by Capture Date: Photo-11:01:23.jpg to be '1'
and 11:01:26.jpg to be '2'." Select ≥ 2 items ▸ Rename N Items… (F2), a folder ▸ Rename Files Inside… (its files,
not its folders), File ▸ Rename Files….

- `facts(path)`: stem, extension, folder, sizes, file dates and — through `media_info` (Pillow's EXIF
  `DateTimeOriginal`, a video's own creation date; no ExifTool run) — the **capture date**, with the file's
  modification date standing in when there's none (`has_capture` False; the window says how many). Read once per
  window on a thread.
- `bulk_plan(items, pattern, order, descending, start, digits, find, replace)`: `ordered` sorts by capture / name
  (natural: IMG_9 before IMG_10) / modified / created / size / as given, ties by name; `render` fills `{n}`
  `{name}` `{date}` `{time}` `{year}` `{month}` `{day}` `{hour}` `{minute}` `{second}` `{folder}` `{camera}`
  `{width}` `{height}` (time as `14.30.05` — a ":" can't be in a name; `clean_name` turns any that a pattern
  makes into "-"). The extension is always kept. Same name twice in the batch → " 2", " 3" in order. **A name
  held by something outside the batch, an empty or hidden name, an unknown token → `problems`, and the window
  won't rename.** Unchanged names aren't renamed.
- `apply_bulk`: when no new name is another item's old one it's `apply`. When names trade places it goes in
  two steps — every item to a passing name (`renaming-<id>-<n>.ext`, deliberately *not* hidden: the tag file has
  no keys for hidden paths), then each to its new name. Before the second step it works out who can't have
  their name (held by something that didn't move) **and, in turn, whoever was to take the name such an item goes
  back to**, and those all go back to the names they had — found by a test where 4→5 was blocked and 3→4 had
  already been promised 4's name. Tags/labels (`TagStore.renamed`) and the journal are given the same two
  steps: an exchange can't be written as one simultaneous pair for the sequential re-key, and the iPhone's
  `RenameJournal.pending` folds a→passing, passing→b back into a→b.
- `BulkRenameDialog`: presets + the pattern field (typing a pattern selects "My own pattern"), order + "Last
  first", start + digits, Find → Replace, and a three-column list (Now / Becomes / Capture date) rebuilt 120 ms
  after a keystroke; choices remembered (`bulkRename/*`).

Tested: the plan (the example: three photos named by clock time → 1, 2, 3 by capture date; padding, dates,
folder/camera, find/replace, duplicates, a taken name), straight renames with tags + journal, a full exchange,
a block mid-batch (everything back, no passing names left), a stop mid-exchange; and the window in Photo Browser for Mac.

## 6af. Videos at the Top — a per-folder choice in both apps — `FolderOptions.swift`, `mac/folder_options.py` (Nov 11, 2026)

"For each folder, an option for 'Videos at the top': videos are the first files shown underneath the folders,
then photos. Folders and folder highlights still first. Both Photo Browser for Mac and the iOS app, remembered for that
folder."

- **One store both apps read**: `<drive>/.Photo Browser Metadata/folder-options.json` —
  `{"format": "photobrowser-folder-options", "videos_first": {"<folder, drive-relative; "" = the drive>": stamp}}`.
  A **stamp** is the Unix time the choice was made, **positive = on, negative = off**; a merge keeps, per
  folder, the stamp with the larger magnitude (`merged` — the same four lines in Swift and Python). That gives
  last-change-wins across the two apps with no base to remember (the tag file needed one; a single switch
  doesn't), and "off" survives the other side's older "on".
- **iPhone**: `Library.videosFirst` ([path: stamp], `FilePrefs` `photoBrowser.videosFirst`; re-keyed in
  `applyRemap`, so renames, moves and a new mount carry it). `setVideosAtTop` stamps and schedules the tag sync;
  `syncDriveTags` now also runs `syncFolderOptions` (after `applyMacRenames`): local entries under the open drive
  → relative, merged with the file off the main actor, the file written only when it lacks something, and
  anything newer from the file taken in. **Ordering**: `FolderView.filtered` — the one list every sort ends in —
  finishes with `Library.videosAhead` (a stable three-way split: folders, videos, the rest) when the folder has
  the choice; the flag is in `filterKey` and `filterSignature` (the memo and the paging). The highlight bubbles
  are drawn above the grid and aren't in this list. The Sort chip's menu has the tick ("Videos at the Top") and
  the chip reads "Sort: … · Videos first".
- **Photo Browser for Mac**: `folder_options.FolderOptions` — the drive file for a folder under a `.Photo Browser Metadata`
  (re-read when its mtime/size changes; a save re-reads first), else Photo Browser for Mac's settings by full path (a Mac
  folder, or a drive the app never opened — no metadata folder is created for it). `PaneModel.videos_first` adds
  a group to the sort key (0 folder, 1 video by extension, 2 other), which `lessThan` already keeps in place
  whichever way the order runs. `Pane._apply_videos_first` on arriving at a folder; the Sort menu and View menu
  have the tick; a results list (search, tags, All Videos) has none. `rename_tools` carries a renamed folder's
  entry (`renamed`, subfolders too); the iPhone re-keys its own copy from the rename journal.

Tested (Mac): the file and settings stores, the merge, a later "off"/"on" from another writer picked up, renames;
panes — a remembered folder opens videos-first, both sort directions, off again, another folder untouched, the
menu-bar tick, a new file landing in the right group. The Swift is read, not built.

## 6ag. Photo Browser for Mac thumbnails of HDR and wide-colour photos — `mac/thumb_color.py`, `mac/thumb_helper.swift` (Nov 11, 2026)

**What was wrong.** The viewer showed HDR photos properly (macOS draws them, §6p) but their tiles in the grid
didn't. A tile is a small JPEG Photo Browser for Mac makes itself and Qt draws — and Qt shows a picture's numbers as
they are, with no colour management. `_ThumbJob._load` took Pillow's pixels straight (`im.convert("RGBA")`):

- a photo stored with an **HDR curve** (PQ or HLG — the 10-bit HEICs from the iPhone's Save Frame / Export All
  Frames on HDR video, HDR AVIFs, `cICP` PNGs) has numbers that aren't screen brightness: mid grey sits at
  130/255 in PQ where sRGB wants 188, white at 148. So: flat, grey, dull;
- a **Display P3** photo read as sRGB loses saturation (mild, but every iPhone photo);
- what `thumb_helper.swift` made (RAW, anything Pillow can't open, video frames) was written as a JPEG *in the
  image's own colour space* with the profile embedded — which Qt ignores.

**What it does now.**
- `thumb_color.standard(im, path)` runs on the thumbnail-sized picture (≤ 512 px: ~30 ms for HDR, ~12 ms for P3).
  `curve_of` decides whether the pixels are PQ/HLG; if so `tone_mapped` (numpy): curve undone to light (PQ EOTF;
  HLG inverse OETF + the 1.2 system gamma for a 1000-nit display), ÷ 203 nits (standard white, BT.2408),
  BT.2020/P3 → sRGB matrix, a shoulder by the brightest channel (identity below 0.75 of white, eased to white
  above — hue kept), sRGB curve. Otherwise `from_profile`: the embedded ICC profile → sRGB with LittleCMS
  (skipped when the profile is sRGB).
- **Only the main picture's colour counts** (`heif_curve`): `meta` → `pitm` → `ipma`/`ipco` → that item's `colr`
  (its first tile's, for a grid without one). An iPhone HDR photo is a standard-range picture plus a gain map,
  and iOS 18+ files also hold a "tone-mapped" item whose colour box says PQ/HLG — scanning the file for any
  `nclx` 16/18 (what `media_info.image_hdr` does, rightly, for the *badge*) would tone-map every one of those
  standard pictures into a dark tile. Don't reuse `image_hdr` for this. The curve is also taken from an ICC
  profile's `cicp` tag or its name ("ITU-R BT.2100 HLG", "Display P3; PQ" — macOS writes these; LittleCMS can't
  convert them usefully), and from a PNG's `cICP` chunk.
- A gain-map photo's tile is its standard picture (P3 → sRGB) — what Finder shows. The viewer shows the HDR.
- `thumb_helper.swift` renders everything through Core Image to 8-bit sRGB before writing (`standardRange`:
  `CIFilter.toneMapHeadroom` 4.93 → 1 on macOS 15+ when the space is a real HDR one — `isHDRSpace`, the same test
  as `video_helper.swift`, so a frame the generator already tone-mapped but tagged BT.2020 isn't mapped twice).
- `thumb_key` carries a version (`|c2`) for `.heic/.heif/.hif/.heics/.avif/.jxl`, so those are made again once.
  JPEG/PNG keys are unchanged on purpose — re-making every thumbnail in the library for P3's mild shift isn't
  worth it; a P3 JPEG gets the right colours whenever its thumbnail is next made. `thumb_key` runs on every
  paint: keep it free of file reads.
- `build_thumb_helper` now compiles beside the helper in use and swaps it in only on success, so a source this
  Mac's Swift rejects leaves the working helper (video thumbnails) instead of dropping to Quick Look.

**Checked** (Linux, synthesised files): 10-bit PQ and HLG HEICs (x265, `nclx`), a two-picture HEIF whose second
picture is PQ (not taken for the main one), a `cICP` PNG, an HLG-named ICC on a JPEG, a hand-built Display P3
profile; a grey ramp comes back within 2/255 of sRGB below the knee, white → 244, 5× white → 255; the whole
`Thumbnails` pipeline offscreen. **Not checked:** real iPhone files, and the Swift (not compiled here).

## 6ah. Photo Browser for Mac: a true grid, folder covers, themes, search (Nov 14, 2026)

**The grid.** "The thumbnails never get close together." Two causes, both real:
- The **Photo Grid** (⌘3, `PhotoDelegate`) left a blank column at the right. `QListView` in icon mode lays out
  a scroll bar's width short of the viewport when the bar is "as needed" (it reserves the room so the bar
  appearing can't re-wrap the rows), while `cell_size` divided the whole viewport width — one column too few
  fitted. Now the grid keeps its scroll-bar strip in the two justified looks (`_relayout` sets
  `ScrollBarAlwaysOn`) and `_columns(want)` gives whole columns across what's left. Its spacing slider is
  now live there too (`photo_gap`, 0–12 px; 2 is the iPhone's).
- **Icon view** at minimum spacing still showed each picture *fitted* inside its square (portrait photos
  with air either side) in fixed-width cells with whatever was left over at the right. At spacing ≤
  `Pane.TIGHT_GAP` (8) it's now a true grid with names (`tight()`): pictures cropped to fill their squares
  (`_draw_thumb(fill=True)`), whole columns across the width, `gap` px between. `picture_px()` is the side
  of the square a tile draws in — use it, not `icon_px`, for geometry. View ▸ Tight Icons toggles between 2
  and the spacing it had.
- View ▸ **Use This View for Every Folder** (`FolderViews.set_all`): folders remember their own view, which
  made a newly chosen grid seem not to stick.

**Folder covers — `mac/folder_covers.py`, `FolderCovers.swift`.** Folders show a picture in icon view and
the Photo Grid: the cover chosen for them, else the first photo or video inside (`first_media`: by name,
into subfolders when the folder holds only folders, bounded). Right-click a folder ▸ Choose Cover… / Remove
Cover; a photo or video ▸ Use as Cover of “<its folder>”. View ▸ Folder Covers turns them off.
- **Shared with the iPhone app** through the drive: image in `.Photo Browser Metadata/covers/<random
  name>` (the folder the app's backups already use), choice in `.Photo Browser Metadata/folder-covers.json`
  — `{"covers": {"<folder, drive-relative, NFC>": {"file": name, "at": unix time}}}`. Later `at` wins.
  `"file": ""` = removed then; `"at": 0` = automatic (the iPhone's random pick), which any chosen cover
  replaces. File names are checked to be plain names on both sides (never a path out of `covers/`).
- iPhone: `Library.coverStamps` (path → when chosen; FilePrefs `photoBrowser.coverStamps`, re-keyed in
  `applyRemap`), stamped by both `setCover` variants via `noteCoverChosen`; `syncFolderCovers` runs in
  `syncDriveTags` after `syncFolderOptions`. `FolderCovers.merge` (off-main): mine-later → copy the image to
  the drive, write the entry; theirs-later → copy the image into the app, adopt. Automatic covers go out at
  most 250 images a sync (a library has thousands; the backup has usually put them there already). A
  removal from the Mac only removes a cover *chosen* here — an automatic one is what "no cover" looks like
  in the app, and removing it would only have `ensureRandomCover` pick again, forever. Entries for folders
  that no longer exist are dropped.
- Until the iPhone app has written the shared file, Photo Browser for Mac shows the app's covers from its last
  backup (`metadata.json` → `folderCovers`). Folders not on such a drive: `~/Library/Application
  Support/Photo Browser for Mac/Folder Covers` + settings.
- Renames: `rename_tools._folder_choices` → `FolderCovers.renamed` (which also brings the backup-only
  covers of the moved folders into the shared file, so they follow).

**Themes — `mac/themes.py`, `mac/theme_window.py`.** View ▸ Theme: Match macOS (the Finder look, as
before), the iPhone app's presets (`themes.PRESETS` mirrors `AppTheme.groups` — keep the two in step), or
custom (one or two background colours + direction, accent, typeface, light). `themes.derive(look)` works
every chrome colour out from the background and accent (dark: lifted towards white in steps, sidebar sunk;
light: the reverse), `Theme(dark, look)` takes them. New `Theme.on_accent` (black on light accents —
Candy Cane's is white) replaces the hard-coded white wherever text or a mark sits on the accent; the file
views get the gradient (`content_css`), everything else the average. Typefaces map to macOS families
(`TYPEFACES`; the system's rounded/serif/mono are `.AppleSystemUIFont…` names with fallbacks — unverified
here). Stored as JSON in the settings (`theme`; empty = Match macOS). `set_look` applies at once to every
window.

**Search — `mac/search_query.py`, `Query`, `FileScanner`.** Was: words in the name, extension, kind, size,
on Return. Now:
- Language: `"a phrase"`, `-not`, `tag:x` / `#x` (`tag:x*` = starts with), `is:favorite|ai|tagged|untagged`,
  `in:folder`, `date:2020|2020-06|2020-06-20|today|yesterday|week|month|year`, `before:` / `after:` (the
  file's modified date), plus the old ones. Plain words also match a file's **tags** — but the tags are only
  looked at when some tag in use contains the word (`_words_in_tags`), so an ordinary search costs nothing
  extra.
- Matching ignores case, accents, Unicode form (NFD names vs typed NFC) and separators (`forms`, `has`):
  "img 1003" / "img1003" find `IMG_1003.jpg`.
- **Names kept between searches** (`search_query.NAMES`, 150 s, ≤ 800k entries, names only): a search's
  walk records every folder's names; the next search of the same place filters them in memory and stats
  only what matches. That makes the **results follow the typing** once a search is up (`_live_search`: only
  when the names are fresh — a search that would read the drive again still waits for Return), in place,
  without a new Back step. Dropped on delete, rename, transfer and Search Again.
- Spotlight (This Mac scope) is only used when it can narrow the search (`spotlight_ok`).
- Scope bar ▸ **Add Filter** (Favorites, To AI, tags with counts, Modified, Size, Recent Searches); the
  field completes from the last 15 searches.

## 6ai. Photo Browser for Mac AI models, and pictures made on the Mac — `mac/ai_models.py`, `mac/local_ai.py`, `mac/ai_models_window.py` (Nov 14, 2026)

**The ask.** "Local AI image generation: train a model on 5–500 photos of a person, object etc., then generate
brand-new images from it" — and to use Seedream 5.0 Pro and Nano Banana Pro with it too. The Mac is a late-2020
M1 mini with **16 GB**.

**What the research found** (four threads, ~80 sources, Nov 2026; nothing was run on a Mac):
- **Engine.** The PyTorch/MPS trainers are experimental or documented as not working for current models on
  Macs (SimpleTuner: "Apple GPUs do not currently work for training Flux"; ai-toolkit "experimental";
  musubi-tuner's MPS path "not tested"). The MLX route works: **mflux** (MIT, `mflux-community/mflux`, 0.24.0,
  27 Oct 2026) generates *and* trains from one pip-installable package. Draw Things also trains (and has an
  official `draw-things-cli train lora` since Mar 2026) but is GPL-3 with a rule against bundling, and writes
  its own `.ckpt`.
- **Model.** mflux 0.24.0 no longer trains FLUX.1; it trains Z-Image and **FLUX.2 klein** base 4B/9B (and a few
  others). klein 4B is Apache-2.0, ungated, 4 steps when distilled, and takes reference images. The 2026 recipe
  everywhere is "train on the undistilled base, generate on the distilled sibling".
- **Memory.** The only guidance for *training* klein 4B on a Mac starts at **32 GB** (512 px, 8-bit, gradient
  checkpointing). No measured training time or peak exists for any named Mac. *Generating* with klein 4B at
  4-bit loads 3.3–4.3 GB and peaks about 10 GB at 1024 px (measured on 64 GB Macs; 27–30 s a picture on an
  M1 Max). So a 16 GB M1 can generate, not train.
- **Method.** 15–40 curated photos beat hundreds for one subject (BFL: 10–15 for a character, 20–40 for a
  style; gains flatten past 40–50). With too few photos — or no way to train — reference-image generation is
  the alternative; a trained LoRA is still better for fine likeness reused many times.
- **Seedream / Nano Banana** are cloud models: they can't run on a Mac at all. Astria already carries them
  (and "Nano Banana Pro", tune 3618064 — added to both apps' model lists here; there is no "Nano Banana 2 Pro").

**So, what a "model" is here** — `ai_models.py`: a person / pet / object / style kept as its **best varied
photos** (`~/Library/Application Support/Photo Browser for Mac/AI/Models/<name>/`: `model.json` + `photos/001.jpg…`,
copies at ≤ 1536 px). `curate` reads the 5–500 offered once: unreadable and tiny (< 384 px) out; blurred out
(variance of the Laplacian under a quarter of the set's median — judged against the set, so a soft shoot isn't
all "blurred"); of near-copies (dHash within 6 bits) the best stays; then farthest-first on a small colour
descriptor, tempered by quality, until 30 are kept (100 for a style). The order is the order to use them in.
A person needs the "this is me, or someone who has agreed" tick, kept with the model.

**The engines a model is drawn with** (`ModelsWindow`):
1. **On this Mac** — `local_ai.py`. `plan()` by memory: < 16 GB not offered; 16 GB → 4-bit, `--low-ram`, 2
   references, 768 px; 24 GB → 8-bit, 3 references; 32 GB+ → 8-bit, 4 references (training would fit there —
   not built). First use, after a prompt that says what comes down: `uv venv --python 3.12` + `uv pip install
   mflux==0.24.0` into `…/AI/env` (a frozen app has no Python of its own to run it with; uv must be installed
   — the window gives the one-line command), then `mflux-save --model flux2-klein-4b --quantize N --path
   …/AI/engines/FLUX.2-klein-4B-mflux-qN` (about 17 GB down once, ~4 GB kept at 4-bit). A batch is one child
   process: `mflux-generate-flux2[-edit] --model <that folder> --base-model flux2-klein-4b --prompt … --steps 4
   --seed a b c --width W --height H --output "… {seed}.png" [--low-ram] [--image-paths refs…]`, run with
   `HF_HUB_OFFLINE=1`, kept awake, progress read off tqdm's "n/4 [", Stop = terminate. **Every flag is from
   mflux 0.24.0's own parser (read from the sdist); the version is pinned because they change.** References
   are resized to the picture's size first (each adds to memory). Results go through `astria.save_created`
   — the same "AI" folder, JPEG, EXIF as cloud results, written the drive's way — and get IPTC Digital Source
   Type `trainedAlgorithmicMedia` via ExifTool when it's there.
2. **Seedream / Nano Banana (Astria)** — opens Create with AI (`Pane.ai_create(folder, settings)`) with the
   model's first 10–14 photos as references. Nothing new to maintain: same window, history, recovery.
3. **A trained model (Astria)** — "Train on Astria…" = the iPhone's `createTune` ported
   (`astria.Client.create_tune`: Flux LoRA, `branch` flux1, `model_type` lora, token `ohwx<name>`); the whole
   curated set at 1024 px. An ambiguous upload is *not* retried (a second tune is a second charge). The tune
   id is kept on the model; when ready it's an engine here and a tune in Create / Edit everywhere.

**Unverified — to check on the Mac itself:** that `uv` + mflux install cleanly; that `mflux-save` of klein 4B
completes in 16 GB (it loads the full model once — the heaviest step). If it doesn't, a Mac under 24 GB falls
back by itself (`fly_mode`): batches run as `--model flux2-klein-4b --quantize 4 --small-text-encoder` (mflux's
experimental Qwen3-0.6B encoder + adapter: 3.3 GB loaded instead of 4.3), quantised as each batch starts, and
offline only after the first batch has fetched the small encoder; the real seconds per picture on a base M1 (expect minutes); that a model
saved by the text-to-image class loads in the edit command. Tested here against stand-in commands that check
the arguments the way mflux's parser does.

**Not built, on purpose:** local LoRA training (`mflux-train --config train.json`, checkpoint zips holding
`NNNNNNN_adapter.safetensors`) — this Mac can't run it and it couldn't be tried; a local captioner; face
similarity scoring. **Real people:** the consent tick is recorded, likeness models stay on the Mac unless the
person sends them to Astria themselves, outputs are labelled AI-made; nothing here is aimed at, or tuned for,
sexual imagery of real people (an offence to create without consent in England and Wales since Feb 2026;
publishing is a US federal offence; the model licences forbid it too).

## 6aj. Photo Browser for Mac's Astria.ai Browser, rebuilt — `mac/astria_browser.py`, `astria.save_download` (Nov 15, 2026)

The first browser (in `ai_window.py`) built a widget per prompt and a widget per image, 25 prompts at a time
behind "Show More", searched only prompt + model, saved by **re-encoding** every picture to JPEG (so whatever
metadata the file came with was dropped, PNGs became JPEGs), and didn't tag what it saved.

- **One painted surface** (`BrowserView`, a `QAbstractScrollArea`): sections (a prompt's heading + its tiles) are
  laid out as numbers and only what's on screen is painted; thumbnails are requested from paint, so only what's
  seen is fetched (6 at a time, disk cache as before, 1,500 kept in memory). 800+ pictures scroll like 8.
  "All Pictures" is the same view with one heading-less section. Items carry their section and place
  (`Item.sec`, `Item.n`) so hit-testing and `item_rect` are arithmetic.
- **Listing**: `Client.prompt_page(offset)` a page at a time, shown as it arrives; the listing and tunes are
  kept in `~/Library/Caches/PhotoBrowser/astria-listing.json`, so the window opens full and refreshes behind.
  A read from the newest right to the end removes what wasn't seen (deleted on Astria); a partial read never
  removes anything. `MAX_PAGES` (60 × 50) then **Load Older**. If `/prompts` isn't answered the old per-tune
  assembly (`list_prompts`) is the fallback. Pictures are known by their URL without its query (`_key`) —
  Astria's links carry a signature that changes.
- **Search** reuses `search_query` (tokens, folding, `date_range`) over prompt + model + date words + id.
- **Selection**: click / ⌘-click / ⇧-click (anchor in the flattened order) / the corner circle / a heading's
  Select All / ⌘A; arrows move, Space or Return opens the viewer.
- **`ViewerWindow`**: full picture, ← →, neighbours pre-fetched, last 8 full pictures kept so a download from
  the viewer doesn't fetch again.
- **`Destination`** (store key `browser_dest`: mode `current` | `ai` | `fixed` + path; `browser_recent`):
  "current" is resolved when a download starts, from `AIHooks.current_folder` — the pane's live location — so
  it follows the folder Photo Browser for Mac is in; a fixed folder that's gone (drive unplugged) falls back to current.
- **Downloads**: 4 workers; `_PLACE_LOCK` around naming (two pictures of one prompt were racing for the same
  name); failures kept for Retry; a batch over 50 asks first; at the end of a batch the `saved` map is stored
  and `AIHooks.add_tags(paths, ["AI"])` tags them (the shared tag store, so the iPhone sees it).
- **`astria.save_download` — the file as it came.** The bytes are written unchanged (extension from what they
  are), then metadata is *added where missing*: EXIF UserComment `AI-generated · Prompt: …` (the apps' own
  convention), ImageDescription + XMP `dc:description` = the prompt (what the iPhone, Finder and Photos show as
  the caption), Software / `xmp:CreatorTool` = `PhotoBrowser AI — <model>`, DateTimeOriginal/CreateDate = when
  it was made, `Iptc4xmpExt:DigitalSourceType` = trainedAlgorithmicMedia. With ExifTool: one call using its
  "`-TAG-=` then `-TAG=value`" form, which writes only where the tag doesn't exist. Without: `_jpeg_with`
  splices a merged EXIF segment (and an XMP packet if there's none) into the JPEG's segment list, `_png_with`
  inserts `eXIf` / XMP `iTXt` before `IDAT` — the compressed picture is never decoded. Other formats without
  ExifTool are left exactly as they came (reported as "kept"). Checked against real ExifTool 12.76: pixels
  identical, a file's own Make / Software / date / GPS / ICC all still there, ours added.
- `save_created` (Create/Edit results) still re-encodes to JPEG as before — those are new files Photo Browser for Mac
  makes from results, with the source photo's EXIF; only browser downloads are "as Astria made them".

## 6ak. The Mac app becomes Photo Browser for Mac; themes, Find Duplicates and a usability pass (Nov 15, 2026)

### The rename — `mac/app_identity.py`

The Mac app was **Safe Finder** until now. It's **Photo Browser for Mac**: in the app (title, menus, messages),
its launcher (`Photo Browser for Mac.command`), its build (`build_app.sh` → `Photo Browser for Mac.app`, bundle id
`com.photobrowser.mac`, category Photography), its main module (`photo_browser.py`, was `safe_finder.py`), the
iPhone app's wording ("Sync Tags with Photo Browser for Mac"), and every doc. The earlier, smaller PySide6 app
that used to have this name is now **the bulk editor** (`mac/bulk_editor/`, "Photo Browser Bulk Editor",
`./run.sh --bulk-editor`); `run.sh` opens the app.

**Why a module for a name.** The name wasn't only text. It was the folder in `~/Library/Application Support`
(tags of files on the Mac's own disk, AI models, watermarks, folder covers, Real-ESRGAN, **the downloaders'
saved logins** — Qt keeps a named WebEngine profile under the application's name), the settings file, the
Keychain service of the Astria key, the logs folder, the thumbnail cache, two hidden folders on the drive, and
`"by"` in the shared files. Changing the string alone would have started the app from nothing. So
`app_identity.py` holds the name and **carries everything over**:

- `support()` / `logs()` / `web_cache()` / `thumb_cache()` return the new folders; the first call in any process
  *renames* the old folder to the new name (`_adopt`), and if both exist (an old build run again later) moves in
  only what the new one lacks. Nothing is deleted or overwritten. `photo_browser.main` calls `carry_over()` before
  `QApplication` exists — Qt would otherwise create the new profile folder first.
- `settings()` replaces every `QSettings("PhotoBrowser", "SafeFinder")`; the first call copies the old values in.
  (The new key is `PhotoBrowserForMac` — `PhotoBrowserMac` was already the bulk editor's.) Remembered places
  spelled `safe-finder://…` are read as `photo-browser://…` (`current_url`).
- The Astria key: read from the new Keychain service, else from the old one and re-saved under the new
  (`astria.get_key`). Passes' token: the old service is still read.
- On the drive: `.Photo Browser Staging` / `.Photo Browser Checksums` are the new names; the old
  `.Safe Finder …` folders are still recognised everywhere they were skipped, an old staging folder is used as it
  is (its journal may name a cut-off file), and the checksums folder is renamed the first time it's used
  (`clone_drive.sums_folder`). Shared files say `"by": "Photo Browser for Mac"`; `SharedTags.swift` accepts both.
- AI models made before the rename (`"format": "safe-finder-ai-model"`) still load, and are re-saved in the new
  format. `SAFE_FINDER_*` environment switches still work as `PHOTO_BROWSER_*`.
- `build_app.sh` removes an old `Safe Finder.app` once the new app is installed (it would keep running stale code
  against the same data). macOS asks again for Desktop / Documents / Downloads / removable volumes — to it, a new
  bundle id is a new app.

Left as they were, on purpose: `safefinder-capcut` (a record's format id) and the `Application Support/SafeFinder`
folder the Passes tool uses. **Rule from here: never write the app's name, a `QSettings(...)` or a Library path
by hand — use `app_identity`.**

Sandbox-tested with a fake home holding every old item (`scratchpad/rename_t/migrate_test.py`); **not run on a
Mac**: the Keychain move, and that Qt's WebEngine profile path is `Application Support/<app name>/QtWebEngine`
(if a login is missing after the rename, that folder is where to look).

**The icon** — `mac/photo_browser_icon.png`, drawn by `mac/make_icon.py` (Pillow, 4× supersampled): the iPhone
icon's wheel of colours as what the app shows — a 3 × 3 grid of photo tiles — with the folder as the middle tile,
on a macOS-shaped plate (a superellipse filling Apple's 824-px grid, with its soft shadow). Checked down to 16 px.

### Edit / Create with AI: the results window closes

Save (and Save All) saved and left the window up; Run Again opened the form and left it up too. Now **Save
closes the window** and the main window says what was saved; it stays only when something couldn't be written
(or, for several photos, when a failed one is still there to Try Again). **Run Again closes it too**; kept
results that weren't saved are asked about once — *Save and Run Again* / *Don't Save* / Cancel, with "Do this
every time" (`ai/run_again_unsaved`). They cost credits, so they're never thrown away without the person having
said so at least once.

### Themes — `mac/themes.py`, `mac/theme_window.py`, `AppTheme.swift`

Forty presets in five sets, the same in both apps: a new **Thanksgiving** set (7), six more **Christmas** themes
(12 now), and a **Holiday** set (8: Holiday Lights, Festival of Lights, Kwanzaa, Winter Solstice, Sugar Plum, Hot
Cocoa, Midnight Toast, First Frost). `AppTheme.groups` was generated from `themes.PRESETS` — keep them in step.
On the Mac also:

- **My Themes** (`my_themes` setting; `themes.with_saved`): the custom look saved under a name.
- **Follow the Seasons** (`themes.season` / `seasonal`): October → Halloween; November 1 to Thanksgiving Day (the
  fourth Thursday) → Thanksgiving; then to December 25 → Christmas, Holiday or both (`theme_december`); to
  January 1 → Holiday. The day's theme is `pool[date.toordinal() % len(pool)]` — the same all day, another
  tomorrow. `chosen_look()` is the person's theme, `current_look()` what's on; choosing by hand turns the
  seasons off (otherwise the choice would appear to do nothing). A timer looks every ten minutes for a new day.
- **Surprise Me**; the Theme menu has a submenu per set ("— in season" beside the one that is); the chooser
  scrolls and is a sheet over its window (`open()`, not `exec()`).
- **Contrast floors** in `derive`: text ≥ 7:1, grey text ≥ 4.5:1 and hints ≥ 3:1 against *every* stop of the
  background and the header and sidebar (moved toward white or black just far enough — `readable`); the text on
  the accent is whichever of black and white reads better on both accent shades. Six presets had grey text under
  4.5:1 on their header before. (Candy Corn's lightest stop still gives white text only 4:1 — it's the iPhone's
  colours.)

#### More themes, wallpapers and typefaces (Nov 17, 2026)

"Add in 20 more themes. Also add in more Christmas themes with Santa wallpaper, snowflake wallpaper, candy cane
wallpaper, Christmas tree wallpaper, etc. and add in more font options." Both apps, kept identical (a script
compared the two lists value by value: 70 looks, same groups, order, colours, accents, typefaces, wallpapers).

- **20 themes**: Everyday + Slate, Espresso, Nordic, Charcoal and Gold, Lavender Mist, Mint, Sand, Typewriter; a new
  **Nature** set (Aurora, Desert Dusk, Deep Sea, Mountain Lake, Lavender Field, Cherry Blossom) and **Vivid** set
  (Neon Night, Synthwave, Citrus, Electric Blue, Tropical, Coral Reef). Every one checked against `derive`'s floors
  (text 7:1, grey text 4.5:1 on every stop, header and sidebar); three gradients were darkened at their light end
  to get there.
- **10 Christmas wallpaper themes**: Santa Claus (Santa), Let It Snow (snowflakes), Snowfall (blue snowflakes on
  white), Candy Cane Lane (candy canes), Christmas Tree Farm (trees), Deck the Halls (ornaments), Wrapped Presents,
  Holly Jolly (holly), Gingerbread Village (gingerbread men), Starry Christmas (stars). They're in the Christmas
  set, so Follow the Seasons wears them too. Any custom look can take a wallpaper (Mac: Custom ▸ Wallpaper; iPhone:
  Appearance ▸ Wallpaper), and My Themes keep it.
- **Wallpapers — one drawing, two apps** (`mac/wallpapers.py`): each motif is plain shapes (filled polygons and
  circles, strokes — a dashed one for a candy cane's stripes) in its own −1…1 box, scattered on a jittered grid
  into a square tile at set sizes and angles; a motif crossing an edge is placed again across it, so tiles meet
  without a seam. The Mac paints the tile with Qt into a pixmap at the screen's pixel ratio, **fades the finished
  tile as one layer** (faded shape by shape, Santa's beard showed through his face) and tiles it under the items in
  `BoxSelect.paintEvent` (both file views), fixed to the view. The iPhone gets the same shapes from the generated
  `PhotoBrowser/Wallpapers.swift` — a JSON string read once (a literal of ~20,000 numbers would cost the compiler
  minutes), drawn tile by tile by a `Canvas` (`WallpaperView`) with `.opacity` on the layer, under
  `AppTheme.backgroundView`. `AppTheme.wallpaper` is optional, so saved themes decode as before. **Change a drawing
  in wallpapers.py, then run `python3 mac/wallpapers.py --swift`.**
- **Readability**: each pattern has a strength (0.30–0.42); `derive` adds the pattern's colours over each background
  stop (at 60 % of that strength — the motifs are sparse) to the grounds text must read on.
- **14 typefaces** (27 in all) on both: Baskerville, Didot, Gill Sans, Optima, American Typewriter, Palatino, Cochin,
  Bodoni 72, Charter, Trebuchet, Avenir Next Condensed, Chalkduster, Party LET, Savoye LET — all shipped with macOS
  and iOS (iPhone by PostScript name, regular + bold face; a name iOS doesn't know falls back to the system font as
  the existing families do).

#### Fourteen more Christmas looks (Dec 10, 2026)

"Add more Christmas themes to the app." Both apps, appended to the Christmas set in the same order (a script compared
the two lists by name, value by value: 84 looks, no differences apart from "Photo Browser", which the iPhone keeps as
`AppTheme.standard` outside `groups`). Red Velvet, Frosted Pine (light), Golden Ornaments (ornaments), Peppermint
(light), Tartan, Silent Night (stars, Savoye), Reindeer Games, Frosty (light, blue snowflakes), Christmas Morning
(light, presents), Ice Palace (snowflakes), Elf, Sleigh Ride (Santa), Yule Log (holly), Sugar Cookie (light,
gingerbread). **Every accent is one `derive` leaves alone** (accent text = the accent itself), so the iPhone — which
tints with the raw accent — shows what the Mac shows: four accents were moved to the value `derive` would have
lifted them to, and Elf lost its candy canes (white stripes over a mid green pushed every light accent to plain
white) for a gold accent. No new wallpapers or typefaces; Follow the Seasons and Surprise Me take them up by
themselves. Untried on a device or screen — nothing here renders Qt or SwiftUI.

Tested on the Mac (offscreen): every pattern drawn alone and tiled (seams checked), the window in Santa Claus, Let It
Snow, Candy Cane Lane and Christmas Tree Farm, the chooser (swatches with their wallpapers, Custom ▸ Wallpaper, My
Themes keeping it, 27 typefaces), the earlier theme tests. **The iPhone side isn't compiled** (no Xcode here):
`Wallpapers.swift`, the `AppTheme` additions and the Appearance picker need a build.

### Find Duplicates — `mac/duplicates.py`, `mac/duplicates_window.py`

What the first version couldn't do: say *which* copy to keep except in identical groups, look across two
folders, find copies of anything but pictures with readable dimensions, or keep what was said about a copy.

- **Keep rules** (`keeper(paths, rule, pixels, dates, prefer)`): best / largest / resolution / oldest / newest,
  ties falling to the old order (most tags, plain name, oldest, shortest path); a **preferred folder** beats the
  rule. The window shows the copy the rule would keep with a **Keep** mark before anything is ticked — a rule
  nobody can see is a rule nobody trusts. Select Extra Copies takes a scope: identical / exact / every group
  shown; a copy kept by one group is never ticked by another.
- **Inheritance**: before the Trash, each kept copy takes the going copies' tags and labels
  (`DupHooks.inherit` → `TagStore.carry` + `carry_labels`, both additive) — asked with a tick in the confirmation.
- **Strictness** (4 / 6 / 8 bits): `bands_for(t)` generalises the pigeonhole banding (t + 1 bands); candidates
  within a band are compared with numpy (`bitwise_count`, or a byte table before numpy 2) — 4,000 hashes at 8
  bits in 0.13 s. Still single-linkage, so Loose can chain; each similar group says how alike it is (`spread`).
- **By bytes**: same size + `quick_signature` (SHA-1 of the first and last 64 KB) groups files with no readable
  dimensions and — with *Other files too* — non-media; the Identical check then proves it. JSON sidecars and
  `Thumbs.db`-style junk are never listed.
- **Several folders as one** (`scan` takes a list; "similar name" stays per folder).
- Per-copy dimensions (read in the background with the dates), sorting, and the totals line.

Not done: look-alike *videos* (it would need a frame from each; durations alone make false groups of same-length
clips).

### The usability pass — `mac/ui_extras.py`, `mac/menubar.py`, `photo_browser.py`

Two looks at the app before changing anything: Apple's Human Interface Guidelines and what's known to make
file and photo browsers pleasant (feedback over alerts, undo over confirmation, real empty states, a searchable
command list, standard keys, native menu roles), and a screen-by-screen audit of this app run offscreen (about
fifty screenshots, both appearances, the contrast of every theme, every menu dumped). What came of it:

- **Toast** (`ui_extras.Toast`, `Pane.note`) for results, with Undo / nothing; `_airdrop_noted` keeps progress
  lines (ending "…") on the status line and sends everything else to the toast as well.
- **Undo** (`ui_extras.UndoStack` on the window; `Pane._renamed`, `_undoable`): renames go back through
  `rename_tools.apply_bulk` with the pairs reversed — so tags, labels and `renames.json` follow; tags and labels
  record exactly the items they changed.
- **Empty states** (`ui_extras.EmptyNote`, `Pane._update_empty`): shown only once the folder's listing has
  arrived (`directoryLoaded`), so a folder that's still loading doesn't flash "empty"; the note lets the mouse
  through, so drops and right-clicks still reach the view.
- **Find a Command…** (`ui_extras.CommandPalette` over `menu_commands(menuBar())`), **Help window**
  (`HelpWindow`: the README's "The app" section through `QTextDocument.setMarkdown` with `MarkdownNoHTML` — the
  guide writes `<name>` as words, which HTML swallowed 90% of — and the shortcuts from the same action list),
  **Welcome** (once; `welcomed`), **About**.
- **Menus**: the right-click menu rebuilt in groups (`Pane._item_menu`), duplicates gone from the empty-space
  menu, Trash on its own; the Photos menu in submenus; Favorite / To AI retitle themselves; both Sort menus offer
  the same things; `NoRole` on every action so macOS doesn't move one to the app menu because of a word in it
  (About and Quit have their roles).
- **Keys**: ⌘O, ⌘W, ⌘Q, ⇧⌘G, ⌘R, ⇧⌘., ⌘?, ⌥⌘C, ⇧⌘P, mouse back/forward. One binding per key still holds (checked:
  no duplicates among 143 commands).
- **Stylesheet**: `QMenu::item:disabled`, a Disabled palette group, checkbox / radio indicators (the tick is a
  small generated PNG — `ui_mark` — since a stylesheet can colour the box but not draw the mark), `:default` and
  `:focus` on buttons, 28-px header tools, taller path-bar crumbs.
- **Layout**: pane title never under 70 px, search field 90–190 px, New Folder / Tags then the view buttons
  step aside as a pane narrows (`Pane.resizeEvent`), the window's minimum width grows in Split View; list columns
  "Kind" and sizes via `human()`; column widths and the sidebar's width are saved; window title = the folder
  (`setWindowFilePath`).
- **Accessibility**: header tools, sliders and the search field have accessible names (there were none).

Left for another day (noted by the audit, not done): a Settings window, undo for the Trash (Put Back), sidebar
keyboard focus, Finder's Return-renames convention (Return opens here, F2 renames — kept), drag images with a
count badge, native unified toolbar. **Not seen on a Mac**: all of it was run with Qt's offscreen platform on
Linux — menu roles, sheets, the title-bar proxy icon and the Help window's fonts are the things to look at first.

## 6al. Mac: the viewer's look, the downloaders reviewed, Places, People (Nov 15, 2026)

Four things asked for together; three were researched first (a code review of every downloader plus what
gallery-dl / yt-dlp / cyberdrop-dl do; offline place naming and maps; on-device face grouping), then built.

### The viewer — nothing but the picture (`mac/media_viewer.py`, `_Chrome`)

The bars above and below the picture stay where they are — a Qt widget laid *over* the Mac's native video view
is never seen, which is why they aren't overlays — but they no longer look like bars: the stage's own black, no
borders, and what's on them is see-through. `_Chrome` gives each bar an opacity: `REST` (0.62) while the mouse
is elsewhere on the window, full under the mouse, and 0 once the mouse has rested `IDLE_SECONDS` (2.6 s) — with
the pointer hidden too. Moving the mouse brings them back (140 ms; they leave over 650 ms). Rules that matter:
the picture never moves when they fade (so no re-fit); arrow keys don't wake them (flipping through photos would
flash the controls every time); a note written on the top bar holds it for as long as the note shows; they don't
fade while a menu is open, a slider is held, or the mouse is on a bar; ⋯ ▸ Keep Controls Visible turns it off
(`viewer/keep_controls`). **The mouse is polled, not listened for** (a 200 ms timer on `QCursor.pos()`): the
native view doesn't pass hover on. The scrubber is a 3-px line whose knob shows under the mouse; resolution/HDR
are plain text; the Info panel and menus are quieter; on a Mac the title bar asks for no background
(`Qt.WindowType.NoTitleBarBackgroundHint`, Qt 6.9+; `PHOTO_BROWSER_VIEWER_TITLEBAR=plain` to keep the usual
one). Not seen on a Mac: the title-bar hint and how the opacity effect sits with the native view.

### The downloaders, reviewed (`mac/net_fetch.py`) — see also §7

**A real bug, in every plain-request download**: `urllib`'s `read(n)` returns what arrived and says nothing when
the server hangs up early, so a 5 KB piece of a 1 MB file was saved, recorded as downloaded (SimpCity even stored
its size and SHA-256) and never fetched again. Reproduced against a local server; fixed in one place every
downloader goes through — `simpcity.fetch` is now a thin wrapper over `net_fetch.fetch_to_file`:

- bytes written are checked against `Content-Length`; `IncompleteRead` / resets are errors;
- a cut-off transfer **resumes** (`Range` + `If-Range` with the strong ETag or Last-Modified; a 200 starts over);
- timeouts, resets, truncation — and 429 / 5xx unless the caller has its own tuned waits (`busy=False`, as
  SimpCity's `BUSY_WAITS` loop does) — are retried with exponential backoff and full jitter, obeying
  `Retry-After`; `stop()` ends a transfer or a wait at once (Stop used to wait out a 40 s sleep);
- an HTML or JSON error body saved under a media name is refused (`looks_like_page`);
- a redirect to another host is followed **without** `Cookie` / `Authorization` (urllib forwards them).

Also fixed: taylorpictures.net's window waiting forever on an album after a dropped connection (`IncompleteRead`
escaped `one()` → `pool.map` → `work()`, which then never emitted `dl_done`); a failed copy onto the drive
leaving a partial that later counted as downloaded (`net_fetch.put`: whole or removed, size checked, exFAT's
no-rename rule kept); Instagram / Facebook cookies sent to whatever host a file was on (`_tries(url)`: the site's
own hosts only); an unreadable record silently replaced by an empty one (`keep_backup` before every save,
`load_json` restores from `.bak` and keeps the damaged file as `.damaged` — `Record.state` says which);
TikTok's listing dying on a truncated answer; long names losing their extension (Taylor) or counted in
characters rather than bytes (zip members); an `or`/`if` precedence slip in `filehosts._open`; a caption temp
file leaked when ExifTool raised.

**Looked at and left alone, on purpose**: the visible-browser model (checks and logins answered by the person),
gofile only through its own site, DRM refused, every pacing value tuned on real runs (`facebook._Reader`,
SimpCity's `PAGE_GAP` / `LIMIT_WAITS`, lane counts), `Dedup`, the merge-on-save records, TikTok listing the
whole profile for likes, the page scripts identical in Swift and Python.

**Recommended, not done** (each is real work with a real site to test against): a failure ledger with **Retry
Failed** in every window (`net_fetch.RunLog` is the start), per-host limits with a shared pause on 429, a
"session may have expired" pause after repeated 401/403, one `LaneRunner` for the three near-identical queue
loops, a free-space check before big videos, a sweep of stale temp folders, re-resolving a TikTok / Instagram
media address that has gone stale. Nothing that evades a site's limits was considered.

### Places (`mac/geo_names.py`, `mac/places.py`, `mac/places_window.py`, `mac/geo/`)

Before: a Location filter per folder, each ~1 km bin named by Apple's geocoder at one request every 1.2 s, 60 a
pass — a well-travelled folder took several visits to name, and nothing could be searched or seen across the
library.

- **Offline names.** `geo/places.npz` (2.5 MB, built by `make_geo_data.py` from GeoNames `cities1000`, CC BY 4.0
  — credited in About and the README): 171,939 places as unit vectors; a point's nearest is the largest dot
  product, with the top eight then measured in float64 (float32 dots can't separate places 2 km apart — the
  first cut put Passy's photos in the wrong arrondissement). 1 ms a point, no grid, no antimeridian case.
  Neighbourhood rows roll up at build time (`parent`: the most populous place in the same region, ≥ 5× bigger,
  ≥ 300k people, within 0.008·√population km) so the label is "Paris, France" with "Paris 16 Passy" kept as the
  district — both searchable. Labels as the iPhone writes them. A point over 100 km from any place has no town.
- **Three layers, in this order**: the iPhone's names (the drive's `places.json`), Apple's asked from this Mac
  (now optional — *Refine Place Names with Apple*, `places/refine`), the table's. **Offline names are never
  written into the index** (`_offline` is memory only): written, they'd pass for refined ones and `locate`
  would never better them. `_refined` is what "has a geocoder's name" means now.
- **The whole library from the indexes**: `Places.everything` / `summary` / `files_at` list every file whose GPS
  was ever read — months of the iPhone's work — without opening a photo; `scan` reads the rest. Own-index keys
  are drive-relative with no drive recorded, so a path is offered under each connected drive and the collection
  scanner (which stats every path anyway) drops the ones that aren't there.
- **Search** (`Query`): `place:` `city:` `state:` `country:` `near:"name"` (`~50km`) `is:located`; a plain word
  also matches a known place's text (`_words_in_places`) — but only `place:` and kin read a photo's GPS
  (`bin_now`), a plain search never does. `Query.needs_tags()` now means "needs the file's path": the scanner
  only passed paths for tag searches, which is why the first `place:` search matched nothing.
- **Filter**: Country ▸ State ▸ City; `@cc:FR` / `@region:US.NY` choose a whole country or state
  (`place_filter_name`). Hierarchy is by ISO code from the offline place, whatever the label's source — GeoNames
  and Apple spell countries differently.
- **The window** (Go ▸ Places…, ⇧⌘L): list + a map drawn with QPainter in Web Mercator from Natural Earth
  outlines (`geo/world.json.gz`, public domain; 110m below zoom 3.2, 50m above) — no tiles, no map service: OSM's
  tile policy forbids bundling, and where the photos were taken shouldn't be told to a tile server by panning.
  Photos gather per 54-px cell into counted circles; the world is drawn three times side by side so the date
  line needs no special case; `fit` finds the smallest longitude span as the complement of the biggest gap.
- `COLLECTIONS` / `Collection` / `ListScanner` in `photo_browser.py`: a made-up location whose files come from a
  list — Places (`PLACE`) and People (`PERSON`) are both that, so the viewer, tags, Trash all work on them.

Not done: photo thumbnails on the map, "nearby photos" from one photo, GPS from MKV/AVI. Not seen on a Mac.

### People (`mac/faces.py`, `mac/people.py`, `mac/people_window.py`)

The iPhone's Find People compares generic *image* feature prints of unaligned crops, first face of a cluster as
its only representative, the name as the key — it groups look-alike *pictures* more than people. The Mac's is
built the way face grouping is actually done:

- **Detector** YuNet (MIT, 232 KB) and **embedder** SFace (Apache-2.0, 37 MB, 128-d, LFW 99.4%) — OpenCV's
  models, run directly in onnxruntime with the pre/post-processing in numpy + Pillow (grid-cell decode with
  `score = √(cls·obj)`, greedy NMS; Umeyama similarity to the ArcFace template; Pillow's half-pixel shift), checked
  against `cv2` to 1e-4 px and cosine 0.9997. **Detector input is BGR, embedder RGB, both 0–255 unscaled.**
  InsightFace's models are better and were rejected (non-commercial licence); Apple's Vision has no public
  face-identity API (the iPhone's feature print isn't one).
- **Two detection passes**: whole photo at 640, and — when its long side is over 960 — 640-px tiles of the photo
  at 1280, faces cut by a tile's inner edge dropped, the lot merged by NMS. One scale isn't enough: at 640 a
  97-px face in a 12 MP frame is missed; at 1280 a frame-filling close-up is.
- **Models aren't shipped**: downloaded on first use from OpenCV's Hugging Face pages, SHA-256 checked, into
  `…/People/models`. `onnxruntime` is a new requirement (launcher and build updated).
- **Grouping** (`Store.cluster`, numpy only, incremental): join the person a face is most like *on average*
  (face · the person's un-normalised mean ≥ 0.42, 0.05 clear of the runner-up); group the rest by neighbours of
  core faces (≥ 2 neighbours at ≥ 0.50); **`_split` every group** — 2-means, and if the halves are less than 75%
  as like each other as like themselves they're two people. That last step came from a test: one pair at exactly
  0.50 chained two people whose faces averaged 0.36 alike. The normalised-centroid score that most code uses
  flatters (a stranger at 0.36 scores 0.50 against a tight person), hence means, not centres. Weak faces
  (quality < 0.45: small, soft, turned) join but never start a person; `MIN_GROUP` 3. 20,000 faces group in ~1.5 s.
- **What the person says stands**: `confirmed` faces never move, `rejects` (face, person) are never proposed
  again, `apart` (person, person) is never asked again, merges are final; a person has an id — the name is just
  a column (renaming onto a taken name merges, after asking). A photo looked at again keeps a confirmed face's
  person when a face is found in the same spot.
- **Storage**: SQLite (WAL) in `~/Library/Application Support/Photo Browser for Mac/People/` — on the Mac, not
  the drive: it's biometric data, and WAL on a removable drive is fragile. Embeddings as float16 (25 MB per
  100k faces). Boxes are fractions of the EXIF-upright picture, top-left origin.
- **The window**: see `people_window.py`'s notes. The store's `changed` fires on whichever thread changed it —
  it goes through a signal (a `QTimer.start` from the scan thread logged "Timers cannot be started from another
  thread"). `Query._people` and `_people_do` only touch the store when its file exists: People costs nothing,
  and creates nothing, until it's used.
- **Privacy**: nothing leaves the Mac; the only network use is the model download; the app never names anyone;
  Forget All Face Data deletes everything; nothing about faces is written to the drive. Sharing with the iPhone
  is by **Tag Their Photos** (the name as an ordinary tag, which already syncs) — the iPhone's `people` store
  uses "path#index" ids the Mac can't produce.

Tested here on one real face (a public-domain portrait: found at every size, 0.87–0.99 alike under lighting,
tilt, mirroring, JPEG) and on synthetic embeddings for the grouping logic. **The thresholds are untried on a
real library** — `people.TUNING` is the one place to turn them, and "Same Person?" / Review Suggestions are how
a too-cautious setting shows up. Not done: faces in videos, Apple's Vision as a faster detector, the viewer
drawing face boxes, undo for merges.

## 6am. Mac: the photo editor, collages, Stitch Videos, Receive from iPhone, frame stepping (Nov 15, 2026)

Five additions to Photo Browser for Mac. User-facing descriptions are in `mac/README.md` (which is also the
in-app guide); this is how they're built and what must stay true.

### The photo editor (`mac/photo_edit.py`, `mac/photo_text.py`, `mac/photo_editor_window.py`)

Asked for: "advanced photo editing… what apps like Hypic and Facetune are able to do", HEIC handled properly,
all metadata and tags passed on, three save choices, at least 40 filters, text overlays.

- **One description, two sizes.** Everything is a `photo_edit.Edit` (plain dataclasses → dict, so an undo step
  is a dict and equality is `==`): `Geometry` (quarter turns, flips, straighten, crop as fractions), a look and
  its amount, `adjust` (−100…100 by key, plus `hsl` by band), `strokes`, `face`, `Focus`, `Frame`, `texts`.
  The window renders it on a 1,280 px copy; saving runs the same functions on every pixel. **Radii are
  fractions of the long side** so both look alike — keep it that way when adding an effect (a radius in pixels
  would look different on screen and in the file). Sharpen and grain are finer than a preview can show.
- **Fixed order**: strokes → face → geometry → look → adjustments → focus blur → frame → text. Strokes are
  stored in the *original's* coordinates (`to_original` maps a canvas point back through the crop, straighten,
  flips and turns), so cropping after retouching leaves the retouching where it was. Text is positioned in
  fractions of the final (framed) picture.
- **Filters are recipes** (`LOOKS`: 52 `Look(name, group, recipe)`), run through `apply_adjust` — a filter
  can't do anything the sliders can't, plus a few recipe-only keys (`mono`, `mix`, `duo`, `tint_hue`,
  `fade_rgb`, `chroma`, `scan`, `flash`). Add a look by adding a line.
- **Arithmetic**: float32 RGB 0…1 in the photo's own colour space; exposure and white balance in linear light;
  highlights/shadows by a blurred-luminance mask and a luminance ratio; clarity/texture/sharpen as luminance
  differences added to all channels; vibrance weighted by (1 − saturation) and eased on skin hues; dehaze by
  the dark-channel prior; noise reduction and skin smoothing by a guided filter (`guided`, Gaussian windows).
  `gauss` blurs wide radii on a reduced copy (cost independent of radius). numpy and Pillow only — no OpenCV,
  no SciPy. `max3` / `min3` exist because `arr.max(axis=2)` is ten times slower on a 3-long axis.
- **Brushes** (`apply_stroke`): a soft mask drawn with Pillow along the stroke, then the effect under it. Heal
  hands the mask to `inpaint.remove_region` (Remove Objects' fill). Reshape and the face warps build one
  backward map (`_Warp`: `push`, `bulge`) and resample **once** — pushing pixels step by step would blur.
- **Face** (`apply_face`): Smooth Skin uses a skin-colour mask (Cb/Cr), no model. The rest use
  `faces.detect`'s five points (the People feature's YuNet — the editor offers the same download): eye bulge,
  jaw / nose / mouth-corner pushes scaled by the distance between the eyes; eye and teeth masks from
  saturation and brightness inside small ellipses (the teeth mask excludes "red well over green" — lips).
  Five points can't give a real jawline; the sliders are deliberately small. No face data is stored.
- **Text** (`photo_text.py`) is drawn with Qt, because the fonts are the Mac's: `paint(painter, layer, w, h)`
  is the same call for the preview and for the file. The fill is drawn as *text*, not outlines, so **emoji
  keep their colour** (stickers are emoji layers); outline, shadow and glow come from the text's path, blurred
  with `photo_edit.gauss`. `onto_array` runs on the main thread at save.
- **The window**: a worker thread (`_Renderer`) with a one-slot queue — only the newest request matters; each
  stage's result is kept and keyed by its inputs, so moving a slider re-does only what follows it; a rough
  520 px picture first while a slider is down. Retouch states are snapshotted per stroke (undo is instant).
  The Crop tab shows the photo uncropped under the box; the brush tabs show it without the frame.
- **Saving** = `batch_crop.open_upright` → `photo_edit.render` → text → `batch_crop.encode_like` →
  `write_beside(path, data, "edited")` or `write_in_place`. That path is what keeps the format (HEIC → HEIC
  via pillow-heif, quality 92), the ICC profile, EXIF (orientation set to 1, pixel size corrected), GPS, XMP,
  file dates, permissions and xattrs — **don't write an edited photo any other way**. `Pane.edit_photo`'s
  `done` carries the tags (`tag_store().carry`) and adds `edited` (+ `cropped`, `upscaled`).
- **Save and Upscale**: `UpscaleChoice` asks (keep / overwrite, model from `ai_upscale.photo_models`, 2/3/4×,
  texture), the edit is saved, then `upscale_window.UpscaleRun` runs on the saved file in place
  (`UpscaleRun` and `ai_upscale.upscale` now take a `factor`).
- **HDR**: a PQ/HLG photo (`thumb_color.curve_of`) is tone-mapped to standard range on opening and saved
  without its HDR profile; the window says so. An iPhone HEIC's gain map is not carried (Pillow doesn't
  read or write it) — the saved photo is its standard-range picture.
- Tested here: every look and slider (finite, in range, changes the picture), the window through every tab
  offscreen, JPEG save-as-new and HEIC overwrite with EXIF / GPS / ICC / dates compared by ExifTool, Save and
  Upscale against a stand-in engine, the face tools on one public-domain portrait. **Not tested: on a Mac** —
  the look of the Mac's fonts and emoji, pinch-zoom, a real Upscayl engine, memory on 48 MP photos (≈3 GB
  while saving; float32 copies of the whole photo).

### Collages (`mac/collage.py`, `mac/collage_window.py`)

`layouts(n)` generates them: every composition of n into 1–4 bands of up to 4 (5 in a single strip) cells, as
rows and as columns, plus weighted variants ("large" for a lone photo, "evened" for uneven bands) and the
one-large-with-an-L for 6 and 8 — deduplicated, ranked most-balanced first, capped at `MOST_LAYOUTS` (40).
Cells are unit-square rects, so a layout fits any of the 32 `SHAPES`. `render` cover-fits each photo
(`crop_box`, with a per-cell `View` for slide and zoom — clamped inside the photo: a float that lands a hair
outside makes Pillow refuse the box). Photos are converted to standard colours (`thumb_color.standard`) since
they may differ in profile; the collage is sRGB. `oldest()` picks the earliest capture date (else file date)
and the earliest photo that has a place; `save` writes them as EXIF and sets the file's dates
(`clone_drive.set_dates` — creation and modification together, #6ac), through `net_fetch.put`.
`Pane.make_collage` carries every source's tags and adds `collage`.

### Stitch Videos (`mac/video_stitch.py`, `mac/stitch_window.py`, `mac/stitch_helper.swift`)

Asked for: "The resulting video takes the oldest date of the combined videos… also inherited other metadata
like places location and tags."

- `probe` (ffprobe + `media_info.video_info` for the capture date and place) → `plan`: **stream copy** when
  every clip's `kind()` matches (codec, shown size, turn, pixel format, frame rate, time base, audio codec /
  rate / channels) and the codec is H.264 or HEVC — ffmpeg's concat demuxer, `-c copy`, `-tag:v hvc1` for
  HEVC; otherwise a `filter_complex` (scale-to-fit + pad, `fps`, `setsar`, silence via `anullsrc` for clips
  without sound, `concat`) into libx264 crf 17 (videotoolbox when ffmpeg has no libx264), or 10-bit libx265 /
  hevc_videotoolbox when every clip is the same HDR curve. A copy join that ffmpeg rejects is retried
  re-encoded. The result's length is checked against the clips' sum.
- **Inheritance** (`inherit`, `_metadata_args`, `finish`): the oldest *dated* clip wins (a clip whose date is
  only its file's doesn't beat one that knows when it was shot). ffmpeg itself writes `creation_time`,
  `com.apple.quicktime.creationdate` and the ISO 6709 location (`use_metadata_tags`), so the date and place
  don't depend on ExifTool; with ExifTool, the oldest clip's make / model / title / description / keywords are
  copied and the date and place are written again in the tags the iPhone reads
  (`metadata_edit.date_args` / `place_args`). xattrs from the oldest clip (not the tag marker, not on exFAT);
  file dates by `set_dates`. `Pane.stitch_videos` carries every clip's tags and adds `stitched`.
- Written to a hidden sibling and renamed when whole (straight to its name on exFAT); Stop or a failure
  removes it. Never over an existing file ("name (stitched) 2.mp4").
- `stitch_helper.swift` is the no-ffmpeg path (AVMutableComposition; passthrough when sizes and transforms
  match, else a video composition fitting each clip to the first one's frame). **It has never been compiled**
  — written in a Linux sandbox. It is a separate file from `video_helper.swift` on purpose: if it doesn't
  build, only this fallback is lost. ffmpeg is tried first.
- Tested here with ffmpeg on generated clips: copy join, mixed re-encode, date / place / make-model / tags,
  ordering, stop. Not tested: real iPhone clips (rotation metadata through a copy join, HDR, spatial audio).

### Receive from iPhone (`mac/airdrop_receive.py`, `mac/airdrop_window.py`)

Asked for: "easily receive Airdropped photos/videos and add them to the existing "From iPhone" folder".

- macOS gives an app no AirDrop hook and no choice of folder: files land in `~/Downloads`. What marks them is
  `com.apple.quarantine`, whose third field is the receiving agent — **`sharingd`** for AirDrop. `find()`
  lists the photos/videos in Downloads with that agent (or all of them, when asked), skipping anything that
  changed in the last two seconds.
- "From iPhone" appears nowhere in the code before this — it's a folder on the person's drive.
  `find_destination` takes the remembered path, else a folder of that name (case- and space-blind) at or above
  the pane's folder, else at the drive's top, then two levels down; it **never creates one** (the window
  offers to, via `spare_folders.make_dir`). The Mac's own disk is never scanned for it.
- `receive`: `net_fetch.put` → **read back, SHA-256 against the original** → `clone_drive.put_dates` → only
  then the original to the Trash (`MainWindow.trash_item`) or left. Same name + same content = skipped
  ("already there", and the original still goes); same name, different content = "name 2.ext".
- `Watcher` (in `MainWindow`): a `QFileSystemWatcher` on Downloads plus a 30 s tick; announces each arrival
  once (`Pane.airdrops_arrived` → a toast with "Move to “From iPhone”", or the move itself with
  `airdrop/auto`).
- Tested here with a stand-in Downloads folder and a faked agent (Linux has no quarantine notes).
  **Unverified on a Mac**: that `sharingd` is the agent on the person's macOS, the Downloads permission
  prompt, and the watcher's timing during a large AirDrop. If nothing is listed, "Show every photo and video
  in Downloads" still works.

### The viewer: frame by frame, Use as Album Cover (`mac/media_viewer.py`)

`,` and `.` already stepped a frame; now there are buttons beside Play (auto-repeat), ⇧← / ⇧→, and the time
shows to the millisecond after a step (`_exact_time`, cleared on play or a new item). `Hooks.set_cover(path,
seconds)` → `Pane.cover_from_viewer`: a photo as it is, a video's current frame through
`frame_export.frame_image`. The context menu's "Use as Cover of …" is now "Use as Album Cover" (the iPhone's
words), and it's in the Photos menu.

## 6an. Mac: HDR gain maps kept through edits; a review pass over the week's features (Nov 15–16, 2026)

### HDR gain maps (`mac/gainmap.py`, `mac/gainmap_helper.swift`, `batch_crop.encode_like(gain=…)`)

Asked: "an iPhone photo's HDR gain map is not carried into the edit — can this be fixed?" Yes, on a Mac.

- An iPhone photo's HDR is an auxiliary image (`urn:com:apple:photo:2020:aux:hdrgainmap`: 8-bit grey, half the
  picture's width and height, stored the same way round as the picture) plus the headroom in Apple's maker
  note (keys 33 and 48) and a little XMP on the map itself. Pillow reads and writes none of it.
- **Reading is Python**: `gainmap.sniff` (HEIC: the URN in the `meta` box; JPEG: MPF + the gain-map XMP),
  `gainmap.read` (pillow-heif's `get_aux_image` — already upright; a JPEG's map is the file's second picture,
  turned by the EXIF orientation). Both checked here on real iPhone HEICs and an ImageIO-written JPEG.
- **Writing is ImageIO** (`gainmap_helper.swift`, its own file, built on first use): the edited pixels arrive
  as an uncompressed TIFF (one encode, not two), `CGImageDestinationAddImage` with the *original's*
  properties (orientation 1, sizes fixed — MakerApple travels in them), then
  `CGImageDestinationAddAuxiliaryDataInfo` with the original's own aux dictionary, its data and description
  replaced (rows padded to a multiple of 4, every description key set — an incomplete one is dropped
  silently), its `CGImageMetadata` reused (it can't be rebuilt by hand); the result is reopened to check the
  map and the headroom went in. Written from Apple's docs and working open-source code — **never compiled**
  (no Swift here). If it doesn't build or fails, `encode_like` falls back to the plain save and
  `Source.gain_kept` is False; nothing is lost but the HDR.
- **`encode_like(src, im, gain=…)`** is the one door: `"same"` (tone edits, upscales: the map as it is, at
  half the new size), `"local"` (things were removed: the map is filled in wherever the picture changed a
  lot — `gainmap.filled`, from the rim inwards), or a function doing to the map what was done to the picture
  (`batch_crop.render` turns and crops it; the editor uses `photo_edit.gain_through` → `plane_through`:
  reshape strokes, heal fills, face warps, geometry, a frame's margins at zero). `None` (the default, and
  `social.py`'s upscales) leaves it out. **A caller that moves pixels must say how** — "same" on a rotated
  picture would put the highlights in the wrong place, which is worse than no HDR.
- iOS 18+ photos carry both Apple's map and an ISO 21496-1 one; the Apple one is read and written (what
  Apple's own editor does on a crop). An ISO-only file is tried through the helper on macOS 15+, and saved in
  standard range when its format isn't 8-bit grey.
- Not kept: a PQ/HLG photo's range (no gain map — tone-mapped as before); collages (photos with different
  headrooms); depth and portrait mattes.

### The review pass

Three read-only reviews of everything added on the Mac since Nov 8 (about a hundred findings), then fixes.
What changed, by area — details are in the commit messages and the code's own comments:

- **Photo editor**: Auto on a mostly-white picture; short Reshape drags; transparent PNGs (text, borders,
  warps follow the alpha — `plane_through` again); tight crops previewed from a larger copy (`_fine` →
  "close"); Display P3 shown in the screen's colours (`screen_transform`; the file keeps its own); saves can
  be stopped; redo isn't lost by a press that changes nothing (`_can_redo`); ⌘S guard; Save and Upscale never
  remembers Overwrite; CMYK / grey-with-colour profiles; `turned_size` rounds like `apply_geometry`. **New**:
  Copy / Paste Edits and My Looks (`transferable`, `with_pasted`, `apply_to_file`, `PasteRun`,
  `Pane.paste_edits`), a histogram.
- **Stitch Videos**: per-clip trim (`Clip.start/end`; concat `inpoint/outpoint` or input `-ss/-to`); Add
  Clips; mixed HDR + standard clips tone-mapped (`zscale` + `tonemap`) and tagged bt709; `kind()` compares
  profile, level and colours but treats 29.97 and 30 fps as one (`rate_class`); `.mov` output is `-f mov`; a
  wrong-length copy join is retried re-encoded with the chosen size and rate (`fallback`); sound found
  without ffprobe; the joiner is looked for off the UI thread.
- **Collage**: `oldest()` ranks a real capture date before a file date; save works from a snapshot; only the
  pixels needed are read (`needed_side`); `clamped` views.
- **Receive from iPhone**: `targets()` — files sharing a stem share a suffix (Live Photo pairs, `.AAE`);
  read-back with `F_NOCACHE`; no waiting on old files; one receive at a time; the watcher is off until the
  window is first opened.
- **Menus / palette / undo** (`menubar.py`, `ui_extras.py`): commands are disabled only while their menu is
  open (`rest` on `aboutToHide`) and each `run` re-checks — a disabled `QAction` has a dead shortcut, and
  enable checks only ran on `aboutToShow`; `menu_commands` records `can_run` and re-enables; the palette runs
  the clicked row; a toast's Undo is `undo_this(item)`; quitting asks when other windows are busy
  (`busy_windows`: any top-level with `running` / `saving` / `working` / `busy` true — name a new long job's
  flag one of these).
- **Search**: `-in:` `-ext:` `-kind:`; unreadable terms shown; `NAMES.stamp()`.
- **Themes**: `readable` falls back to the better of black and white; `accent_text`; `from_json` guards.
  Candy Corn's own stops still can't give 4.5:1 with any one text colour (it mirrors the iPhone's theme).
- **AI results**: a failed save keeps tiles saveable (`saved_to`) and the pending job; "discard" is never
  remembered.
- **Shared files**: `folder-covers.json`, `folder-options.json` and `astria.json` are read through
  `net_fetch.load_json` (.bak, .damaged) and backed up before a write; folder options round-trip unknown keys.
- **net_fetch**: 206 validation, `read1` + stall rule, `.part` + `.part.json` kept for the next run,
  compressed bodies unpacked, cookies not carried to another port. Callers with per-run temp names
  (SimpCity, social) don't resume across runs yet.
- **Places**: names asked for once at the end of a full read; circular mean of longitudes; places keyed by
  (label, country, region); any exception from a metadata read is "no data".
- **People** (`people.py`, `faces.py`, `people_window.py`): read errors don't wipe faces; `renamed` is safe
  for chains and swaps and indexed; rejects / confirmed faces survive rescans and grouping; grouping in
  bounded blocks; Group Again off the UI thread; Forget All cleans thumbnails and the WAL; 4 tiles, not 9.
- **Clone Drive**: checksums appended as the run goes; "ours to replace" needs the checksum record to match;
  conflicts counted; `forget_checksum` (called by `batch_crop.write_in_place` and `metadata_edit.write`).
- **Find Duplicates**: Best = pixels, size, then the ties; exact scope skips `identical is False`; name-only
  groups are never bulk-ticked; a copy isn't trashed when its keeper has gone.

### 6an-2. The items left undone, done (Nov 15, 2026)

One at a time, each tested and pushed by itself.

- **Undo for Move to Trash; child processes** — `MainWindow.trash_to` says where in the Trash an item went, so
  the toast's Undo (and ⌘Z) puts it back with its tags and labels; `mac/children.py` tracks every long-running
  program the app starts (ffmpeg, mflux, the Swift helpers — `OWN_GROUP`, `track` / `tracked`, `stop`,
  `wait_or_stop`, `stop_all` at quit and at exit), so quitting never leaves one writing a hidden file.
- **Video upscale** (`video_tools.upscale`) — what AVFoundation can't open (WebM, MKV, AVI) goes to ffmpeg
  instead of failing (`by_helper` → `by_ffmpeg`); a `.mp4` name gets an MP4 inside (the helper's QuickTime file
  repacked with `-c copy`); Opus / Vorbis / PCM sound becomes AAC rather than failing the encode
  (`MP4_AUDIO`, `audio_codec`); an in-place upscale keeps creation *and* modification dates (`_put_dates` →
  `clone_drive.put_dates`); why a run failed is kept (`said` → `problem`) and shown; the sheet always hears the
  end (`try/finally` round the worker).
- **Batch rename** (`rename_tools.apply_bulk`, `_units`) — the renames are made in an order in which each new
  name is free when its turn comes (paths), so there is **one rename and one journal line per file**; only names
  that go round in a circle (a swap) use a passing name, for one item of the circle, and a circle that can't be
  completed is put back whole. Renumbering 6,000 photos is 6,000 journal lines, not 12,000 — the old way
  overran `KEEP` (20,000) at 10,000 files and cut the batch in half. The journal never cuts into the batch being
  noted and tolerates a bad `"at"`. Names are compared NFC + case-folded (`_key`) and by `samefile`, so macOS's
  decomposed "é" isn't "already taken" by itself; a plan reads each folder once (`listing`).
- **Find Duplicates** — "exact" also needs the first and last 64 KB to agree (same size + same dimensions isn't
  rare among one camera's photos); a numbered series is not a "similar name" group unless the plain name is
  among them or one says "(1)" / "copy" (`named_as_copies`; a date keeps its last part); before the Trash a
  ticked copy is left alone if it or the copy that was to stay changed since the scan (`Group.stamps`,
  `Group.changed`); ▸ **In the N Groups Listed** ticks only groups that have been put on screen (`Group.bulk`);
  the keep rule uses pixel sizes only when known for every copy; a read error isn't cached as "not a picture"
  (`_dhash` → transient); the cache holds a million entries and drops this run's last; `add()` looks up a
  group by one member instead of comparing with every group.
- **People** — faces follow a photo moved by a transfer (`_carry_tags` → `store.renamed`) and leave with copies
  trashed from Find Duplicates; `Store.note_drive(id, root)` (called from the sidebar's `rebuild` via
  `_people_drives`, with the id in the drive's shared tag file) re-roots a drive's faces when it comes back
  under another name — not while the old place is still mounted (a clone beside its original).
- **Places** — a clicked circle's own photos (`@bins:<bin>;<bin>…` as a PLACE collection argument, up to
  `MOST_BINS` spots; a circle that is one whole place still uses its label); town names biggest first, none
  drawn over another, across the date line too; `near:france` / `near:california` mean *in* (`geo_names.
  wide_place`), `-near:` excludes (`Query.not_near`), and `near:` no longer takes the start of some other town's
  name (`find(prefix=False)` — the map's search box still does).
- **Heal is saved as shown** — the fill is decided once, on the copy shown at rest (`photo_edit.guide_of`,
  `GUIDE` = the window's `PREVIEW`), and carried to the full photo along the same matches
  (`inpaint.remove_region_as`: `_solve` on the guide, `_to_full` onto the photo — its own detail, the guide's
  structure); the close-up preview the same way, the rough one by shrinking the fine one (`_Renderer._stroked`).
  **Whoever renders strokes on the full photo passes `guide=pe.guide_of(image)`** (`render`, `retouched`) — the
  editor's save does. A Heal also writes back only the pixels it changed (`_paste`), not an 8-bit rounding of
  the whole region round it.
- **Edits can be opened again** (`mac/edit_history.py`) — Save as New keeps the `Edit` JSON on the Mac
  (`Application Support/…/Edits`, one small file per edited copy, found by the copy's path, at most 3,000); the
  editor opened on such a copy offers **Edits ▾ ▸ Edit Again from the Original**: the original opens with every
  slider, the crop, strokes and text as left, and the Save button becomes **Update the Edited Copy** (writes
  over the copy with `write_in_place`; the original is never touched). A record applies only while the copy and
  the original are both as they were (size + modified date) — otherwise "again" would quietly undo whatever
  changed them. Not kept for Overwrite Original or Save and Upscale. A renamed or moved copy loses its record.

**Still not done:** a crash-recovery note for a rename interrupted mid-swap (a passing name is visible and says
what it is); country by polygon rather than nearest town; Undo of a Trash doesn't give People's faces back (the
next scan finds them, without names confirmed since); "Candy Corn" can't reach 4.5:1 with one text colour.
None of this ran on a Mac: tested on Linux with ffmpeg and offscreen Qt; the Swift helpers were not compiled.

## 6ab. Photo Browser for Mac Upscale Video (1080p / 4K) — `mac/video_tools.py`, `mac/video_upscale_window.py`, `mac/video_helper.swift` (Nov 10, 2026)

The iPhone's video upscale (`MediaEditing.upscaleVideo`, §6f) on the Mac: right-click videos ▸ **Upscale Video…**
(Photos menu too). The window: **1080p or 4K** (short side 1080 / 2160 — never down; videos already that size
are counted and left), **frame rate** (the video's own, 30 or 60 — retimed as on the iPhone: frames repeated or
dropped, nothing interpolated), and **Replace the video** or **As a new video beside it** ("name (1080p).mp4",
never over a file). One at a time, a bar that follows the encoder, Stop leaves nothing behind.

- `video_tools.upscale(path, target, fps, out, progress, stop)`; `upscale_1080` (the downloaders') is now a call
  to it. **Helper** (AVFoundation, `video_helper upscale <in> <out.mov> <short> [<fps> [progress]]`): the
  iPhone's own composition code, H.264 highest quality, HEVC for HDR so it stays HDR; prints `progress <0–1>`
  lines then the outcome (callers read the *last* line). **ffmpeg** otherwise: Lanczos, x264 CRF 17 — or, for a
  PQ/HLG source (ffprobe `color_transfer`), 10-bit HEVC with the HDR curve and BT.2020 tags kept (libx265, else
  `hevc_videotoolbox`); `-progress pipe:1` drives the bar.
- In place: written beside under a hidden name, the original's extended attributes copied on (`_keep_attributes`
  — the carried tags, "where from"), `os.replace`, dates put back. A WebM/MKV can't be replaced in place (what
  comes out is an MP4) — always saved as new.
- Results are tagged "upscaled"; a new video gets its original's tags (`carry`).

Tested with ffmpeg here (640×360 → 1920×1080 new, portrait → 2160×3840 at 60 fps in place, creation_time and
audio kept, already-1080p skipped, stopped mid-run leaves no file) and the window offscreen. The helper's new
arguments are read, not built.


### 6ab-2. Faster, and safe for a long 4K upscale (Dec 22)

"I am about to upscale a 4 GB 1080p video to 4K and I don't want it to take hours, and I don't want it to crash the
app." The work was already a separate program (the helper or ffmpeg — a failure there can't take the app down);
what made it slow or fragile, and what changed:
- **ffmpeg encoded on the processor first** — x264 "medium" at 4K, a few frames a second (hours for a long video);
  the Mac's video hardware was only the fallback. Now `encoders()` puts **VideoToolbox first** on a Mac (constant
  quality, Apple silicon; then a bit rate, Intel), then x264 **"faster"** CRF 18 (measured here: 25 % quicker than
  medium CRF 17 and 12 % smaller; the hardware encoder is the real gain and couldn't be measured off a Mac), with the
  Mac's decoder too (`-hwaccel videotoolbox`, falls back by itself). Scaling is ~10 % of the time; encoding the rest.
- **4K is HEVC** (helper: `codec` "hevc" → `AVAssetExportPresetHEVCHighestQuality`; ffmpeg: `hevc_videotoolbox`,
  `hvc1` tag) — half the size of H.264 at the same quality, so half the writing; H.264 when this Mac can't (an
  attempt that fails before `EARLY` (2 %) goes on to the next way — one that fails further in never starts hours of
  work over). 1080p stays H.264. HDR as before (HEVC 10-bit).
- **No "faststart"** on the encode or the MP4 repack: it rewrites the whole file a second time (for web streaming).
  The helper still writes a .mov repacked into .mp4 by stream copy — AVFoundation writing MP4 directly may drop the
  QuickTime capture date, untested, so the proven way stays (a minute or two of copying beside the encode).
- **Room first** (`estimate`: length × `MBPS` — 4K HEVC ≈ 45 Mb/s; `VideoUpscaleDialog._room`): when a drive hasn't
  the room (+15 % and 2 GB), the window asks before starting — a full drive used to fail the video at the very end.
  The window says about how big the result will be.
- **The Mac is kept awake** for the run (`clone_drive.keep_awake`, caffeinate) — a sleeping Mac paused it.
- **The window is its own window, not a sheet** — the app stays usable; Quit asks while it runs (`busy_windows`).
- A run cut off by a crash or power cut left a hidden multi-gigabyte `.name.upscaling.mov`; the next upscale of that
  video clears it first.
Tested off a Mac with ffmpeg: 1080p → 4K with sound and capture date kept, an encoder that fails at once handing on
to the next, Stop leaving nothing behind, the room question. **The helper's HEVC path and VideoToolbox are untested
here** (they need a Mac); the helper is rebuilt by itself because its source changed.
## 6ac. Clone Drive to a New SSD — `mac/clone_drive.py`, `mac/clone_window.py` (Nov 10, 2026)

"Ensure that I can safely transfer all of my data to a new APFS SSD without data or metadata loss." The
existing engine (`safe_transfer.py`) is built for *putting things on exFAT* — it adjusts names, drops
dot-files, and deliberately doesn't flush; a whole-drive move wants the opposite. So a separate tool:
File ▸ **Clone Drive to a New SSD…**, or `python3 mac/clone_drive.py OLD NEW [--apply | --verify [--deep [--repair]]]`.

- **The old drive is only read.** Everything is copied to the same relative path under the same name:
  files, empty folders, links, **every dot-file** — `.Photo Browser Metadata` (the app's backup +
  `shared-tags.json` + `renames.json`), the download records, `.Trash` (the app's Recently Deleted).
  Left out (and counted): `.DS_Store`, `._*` companions, `.Spotlight-V100`, `.fseventsd`, `.Trashes`,
  `.TemporaryItems`, `$RECYCLE.BIN`, `System Volume Information`, and the exFAT workarounds `.Spare Folders` /
  `.Photo Browser Staging`.
- **Each file**: read once with its BLAKE2 taken as it's read → written as `.<name>.cloning` → fsync → **read
  back from the drive** (`F_NOCACHE`) and compared → attributes, permissions, dates put on → renamed. So a file
  under its real name is whole and checked. One retry, then it's a listed problem.
- **Metadata** (`copy_meta`): extended attributes through libc (`shared_tags.xattr_*` — on an exFAT source
  macOS serves the `._` companions' contents as attributes, so they become real ones), mode (not from
  exFAT/FAT/NTFS, which have none), mtime/atime to the nanosecond, **creation date via `setattrlist`
  (`ATTR_CMN_CRTIME`)** — `utime` can't set it, and the app falls back on it — then the user flags
  (hidden/locked; after the rename, a locked file can't be renamed). Folders get theirs last, deepest first
  (filling a folder changes its date). Not carried: `com.apple.quarantine`, `provenance`, `macl` (the system's).
- **Re-runs**: a file there with the same size and mtime is left (its attributes topped up if one is missing);
  same size, other mtime → hashed, and if equal only the metadata is put right; **different and older than the
  old drive's** → brought up to date (our earlier copy of a file that has since changed — the app's backup after
  "Back Up Metadata Now"); **different and as new or newer** → reported, never overwritten. Temp files of a cut
  run are cleared first.
- **`compare`** afterwards: every item present, same kind and size, mtime, creation date, attributes; `--deep`
  reads every byte of both. `recopy` (the window's "Copy N Different Files Again", `--repair`) replaces a copy
  whose contents differ — only where it's ours (the original's size and date) — and puts the folder's date back.
- **Report** to the window and `~/Library/Logs/Photo Browser for Mac/clone-<time>.txt`, ending with the iPhone steps.
- **The phone's side.** What the app keeps on the phone is path-keyed. (1) Before cloning: Drive Health ▸ Back
  Up Metadata Now — `metadata.json` there is drive-relative and covers every re-keyed store (checked against
  `applyRemap`'s list; not the Recently Deleted records, so empty that first). (2) **"Give the New Drive the Old
  Drive's Name…"** (`swap_names`: `diskutil rename` old → "<name> (old)", new → "<name>"): `chooseFolder` →
  `rekeyRootIfRemounted` re-keys everything when the path after the mount id is unchanged, and Photo Browser for Mac's own
  `/Volumes/<name>/…` records keep working. (3) Whatever the path is, Drive Health ▸ Restore from the Drive's
  Backup merges the copied backup under the new root (adds only), and tags/Favorites/To AI come from
  `shared-tags.json` (its `id` is copied, so the phone's sync base still matches).
- The destination must not be exFAT/FAT (refused; `--allow-exfat` on the command line).

Tested on a mock drive (Linux: user xattrs stand in; `setattrlist` and `diskutil` are macOS-only and unrun
here — the comparison reports a creation date that didn't take, so it can't fail silently): cut mid-file and
carried on, hidden records in / junk out, dates and attributes equal, a flipped byte found by `--deep` and
re-copied, a missing file / changed date / lost attribute repaired by a re-run, the old drive's newer backup
brought across, a file changed on the new drive left alone; the window offscreen.

**Nov 11, 2026 — "NOT KEPT: Keri/Stories — modification date, creation date … and 150 more".** The first real
clone's comparison listed ~350 of these, and the wording read as if the *items* hadn't been kept. They had: the
comparison's `metadata` list is items that are there, same kind and size, whose dates or attributes differ.
- **A real fault behind some of them: creation dates.** `copy_meta` ran `utime` → `set_birth` → `utime` again
  ("in case setting the creation date touched the others"). macOS pulls an item's creation date back to its
  modification date whenever the modification date *alone* is set to something earlier (the `touch` trick;
  HFS+ did it and APFS kept it — §7 notes the same for uploads). So every file created after it was last
  modified — anything downloaded or copied with its date kept — lost its creation date to that last `utime`.
  Now `put_dates`: `utime`, then **one `setattrlist` with creation + modification + access together**
  (`set_dates`; the clamp doesn't apply when the creation date is in the same call), `set_birth` alone as the
  fallback, **nothing after it**, and the result read back with `lstat` — what the drive says is what's
  reported, not the calls' return values. Don't put a bare `utime` after a creation date again.
- Other honest causes, now said in the report (`DETAILS_NOTE`): a folder's modification date moves when
  anything is added to or removed from it afterwards (the report had "9 items on the new drive that the old
  one doesn't have" — the drive was in use); folders get their dates last, so a stopped clone hasn't dated them.
- **Match Dates and Attributes** (window button after a comparison; `--verify --match-dates`;
  `match_details`): the old drive's dates and attributes put on those items, files first, then folders deepest
  first. No contents touched. A file whose modification date differs is read on both drives first — only an
  identical one gets the old dates; one changed on the new drive is left and said so. Then compared again.
- A Clone re-run now also puts a lost creation date right on a file that's already there (`_same_already`
  compares it alongside the attributes).
- Report lines now read "COPIED, but not with the same <what>: <item>".
Checked here with a stand-in for macOS's rule (modification date set alone → creation date clamped): the old
order loses the creation date, both new routes keep it. `setattrlist` itself is still unrun here.

**Nov 14, 2026 — what else a clone needed.** Looked for what a careful macOS copy does that this didn't:
- **APFS doesn't checksum file contents** (only its own records), so a file that goes bad on the SSD reads
  back wrong without any error. The clone already computes a BLAKE2 of every file it writes; it now keeps
  them on the new drive — `.Photo Browser Checksums/checksums.tsv` (digest, size, mtime ns, path; in
  `SKIP_AT_ROOT`, so it's never cloned or compared). `check_drive` (window: **Check Files**; CLI `--check`)
  reads the drive again: same size and date but different contents = DAMAGED; a different size or date =
  edited (counted apart); no entry = new. **Record New Files** / `--record` hashes the last two so later
  checks cover them. A deep comparison records what it read too (`compare(collect=)`), which is how a drive
  cloned before this gets its checksums. Nothing but the checksum file is ever written.
- **Sleep**: a clone runs for hours and a dozing Mac unmounts the drives. `keep_awake()` runs
  `caffeinate -i -m -s -w <pid>` for the length of a clone, comparison or check.
- **ACLs**: `copy_acl` = `copyfile(3)` with `COPYFILE_ACL` only (unrun here; failures ignored — a photo
  drive rarely has any).
- A clone **stopped by hand** now dates the folders it reached (they were left with today's date until the
  next full run — one source of the "not the same dates" list).
- The report **names** what's only on the new drive (first 40; a folder counts once).
- Looked at and left: hard links and sparse files (copied as ordinary files — more room, nothing lost),
  parallel copying (the read-back check is the bottleneck by design).


## 6s. Photo Browser for Mac Edit Metadata — `mac/metadata_edit.py`, `mac/metadata_window.py` (Nov 3, 2026)

Bulk metadata for any number of photos and videos (or everything under picked folders — `media_in`: hidden
items, `._` files and app/library bundles skipped; GIF/WebM/AVI/MKV… counted as can't-hold). Entry points:
right-click ▸ Edit Metadata… / …of N Items… / …of Everything Inside… / …of Everything Here… (empty space),
Photos ▸ Edit Metadata… ⌘I (`menubar.editable()`), all through `Pane.edit_metadata`.
- **Reading** is ExifTool kept running (`simpcity.ExifSession`), 100 files a `-j` call, with `-api QuickTimeUTC` —
  a session of its own *without* error lines (one printed mid-answer would break the JSON); writing has another,
  `ExifSession(…, errors=True)` — the new flag keeps ExifTool's `Error:` lines, which say why a file failed. GPS and
  rating asked with `#` (numbers), a positive GPSLatitude/Longitude signed by its Ref (the EXIF tags are unsigned;
  GPSPosition is read first). `info_from` takes the iPhone's orders: a photo's date DateTimeOriginal → CreateDate →
  DateCreated → ModifyDate (zone from the value or OffsetTimeOriginal), a video's Keys CreationDate → QuickTime
  CreateDate; a photo's caption IPTC → ImageDescription → UserComment → XMP. One IPTC keyword holding a comma
  stays one (ExifTool answers a one-item list as a plain string); only a video's Keys:Keywords string is split.
- **The plan** (`plan` → one `Change` per file, with `notes` for what a file can't take) is pure — the window
  re-plans on every edit. Dates are written like the downloaders (`social.write_meta`): EXIF DateTimeOriginal /
  CreateDate / ModifyDate + OffsetTime*, or QuickTime Create/Modify/Track/Media dates + `Keys:CreationDate` with
  its zone. The zone is the file's own, else this Mac's for that day; the QuickTime dates are handed over as this
  Mac's wall-clock time *for the same moment* (ExifTool assumes local time under QuickTimeUTC), so they never
  disagree with the creation date — no reliance on ExifTool parsing a zone on a QuickTime date. Place: EXIF GPS +
  refs / `Keys:GPSCoordinates` + `UserData:GPSCoordinates` (ISO 6709 "lat, lon, 0"); removing a photo's is
  `-GPS:all=`. Text fields: `PHOTO_TAGS` / `VIDEO_TAGS` (+ `*_CLEAR` for older places on removal). Keywords are
  worked out per file and written whole (first `-IPTC:Keywords=` replaces, the rest add); IPTC goes in UTF-8.
  Rating `XMP-xmp:Rating`. "Set to" steps only over the files it dates (only-missing leaves no gaps). File dates
  follow only when they differ (`Info.mtime`).
- **Writing** (`write`): `-m -overwrite_original_in_place` (inode and xattrs kept — the tag marker survives), `-P`
  unless the file dates follow (then `-FileModifyDate`/`-FileCreateDate` on the Mac + `os.utime`, as
  `simpcity.apply_date`). A caption goes through a temp file (`-TAG<=file`): ExifSession sends one argument per
  line. The timeout scales with size (`120 s + size / 4 MB/s`) — the session kills a call that runs out, and an
  in-place write cut off mid-copy would damage the file. Strip is its own command first: `-all= -tagsFromFile @
  -ColorSpaceTags -Orientation` + the capture date; never on RAW/TIFF (`NO_STRIP`). `outcome` reads "N image files
  updated / unchanged" and ExifTool's `Error:` line (the path trimmed off).
- **Other Tags** (`parse_custom`): `Group:Tag=value`; refused: FileName/Directory/TestName/HardLink/SymLink, file
  permissions/dates, Geotag…, `all`, and bare ExifTool option names — nothing typed can move a file or read as an
  option. Values are one line.
- After a write the pane drops `media_info`'s cache for the files (`media_info.forget`) and, only when orientation
  could have changed (strip, or an Orientation tag), their thumbnails.
- **Verified against a fake ExifTool only** — exiftool.org couldn't be reached from where this was written. The
  tag forms are the ones the downloaders already use in production; the rest (`-GPS:all=`, `-tagsFromFile @
  -ColorSpaceTags -Orientation`, list-tag assignment, `UserData:GPSCoordinates`, the `*_CLEAR` tags) are standard
  ExifTool usage worth one real run on a copy before trusting on the library.

## 6a. WebM playback — `WebMPlayer.swift`

AVPlayer, AVAssetImageGenerator and QuickLook can't open WebM on iOS; WebKit can (VP8/VP9/AV1,
iOS 17+). `.webm` is classified as video (`webVideoExtensions`) and:
- **Viewer:** `PageView` routes it to `WebMPage` — a `WKWebView` with WebKit's own controls
  (autoplay, loop, inline) plus the viewer's swipes (L/R next/prev, down close, up info) added as
  simultaneous `UISwipeGestureRecognizer`s. The AVPlayer-only extras (frame step, slo-mo, zoom,
  frame capture) don't apply to WebM.
- **Bytes:** served by `WebMMediaSchemeHandler` (`pbmedia://media/<name>`), not `file://` — the
  web-content process can't be relied on to read a security-scoped file on the external drive,
  and copying a big video into the sandbox first is slow. It answers Range requests with bounded
  206 slices (8 MB) and plain requests with a chunked 200, all file I/O on a background queue.
- **Posters:** `Thumbnailer.generate` → `WebMPoster.poster` (nonisolated entry, hops to main):
  one offscreen `WKWebView` at a time, parked invisibly in the key window (WebKit may not load
  media outside a window), autoplays muted, seeks ~1 s (10 % of short clips), draws the frame to a
  canvas → JPEG data URL; 15 s timeout. Cached like every other thumbnail.
- Other AVFoundation features (Video Editor import, trim, bulk rotate, frame export, duration
  badge) don't support WebM.

## 6f. Home-wide filters, Any-tag matching, upscale queue (Oct 23, 2026)

- **Home looks through the whole drive.** At the root, a Type / Format / Resolution / Year / Location /
  Edited / Categories filter switches `filteredRaw` to `deepMedia` — every file in `library.index`, in
  the current sort — instead of the top level's own listing (`deepFilterActive`; tags, age, favorites
  and search already covered the subtree). The loaders follow: specs/places/capture dates run over
  the deep list (missing entries only, merged in), the Year menu at Home triggers a drive-wide
  capture-date pass (`deepYearsRequested`, mostly cache hits — the index build prewarms them), the
  Location menu at Home reads the whole drive's places (ceiling 200k files instead of 8k), and
  Categories at Home stat every folder in the index (`deepGalleryFolders`, via `labeledEntries`) so
  galleries two levels down are found (from the index's own `gallery.json` entries — no stats).
  First passes over an unindexed set (resolution, places) are slow by nature; repeats are cached.
  **The pass runs off-main** (Oct 23, later the same day): doing the sift + sort of 100k entries
  inside `filtered` on the main actor froze the grid, so `deepKey` drives a `.task` that snapshots
  the inputs (`DeepInputs`) and runs `deepFilter` detached; `filteredRaw` just returns
  `deepResults`. A banner under the chip bar (and the empty state) shows "Filtering the whole
  drive…" / "Reading capture dates / resolutions / places across the drive…" (`deepFiltering`,
  `deepStatus`) while it works; Home's years list is computed off-main too (`deepYears`).
  **The grid pages large results**: `displayed` is the first `visibleLimit` (400) of `filtered`
  and a footer that appears at the end draws the next page — a `ForEach` over tens of thousands
  of tiles re-diffed on every re-render is what made the result view lag. `filterSignature`
  (filters + sort, no counts) resets the page; All/None and drag-select still cover the whole
  `filtered`.
- **Match any.** The Tags chip's picker (`tagMatchAny`) switches `taggedPaths(under:tags:any:)` from
  "every tag" to "at least one"; the counts then are each tag's own (`tagCounts(under:)`), i.e. what
  choosing it adds. The header joins the tags with "or".
- **Tags from a long-press.** `tagMenu(for:)` serves both the thumbnail context menu and the
  selection bar: "Add Tag…" (one prompt, `tagTargets` says which items) first, then every tag
  alphabetically with a check when all targets carry it; `.menuOrder(.fixed)` stops iOS reversing the
  order when the selection-bar menu opens upward (which put "Add Tag…" at the bottom).
- **Search results select.** The navigation bar hides behind the active search field, taking the
  Select button with it; the chip bar now carries Select / Done / All while a search is submitted.
- **Upscales in the background.** `Library.enqueueUpscale` (`UpscaleQueue.swift`) runs one batch at a
  time as an activity (the progress pill), so the user keeps browsing; 1080p / 4K video upscales ask
  for the frame rate first (`askUpscale` → the Frame Rate alert → 30 / 60 / source; `MediaEditing.
  upscaleVideo(frameRate:)` and `enhanceVideo(frameRate:)` retime the composition — 60 from 30 repeats
  frames, no interpolation). Every upscaled item gets the "upscaled" tag; the in-place re-encode
  keeps its labels, caption and tags. Duplicate now returns (original, copy) pairs and
  `duplicateMetadata` carries every path-keyed store over to the copy.

## 6d. Appearance — `AppTheme`, `AppearanceView`, `Library.theme` (Oct 21, 2026)

Settings ▸ Appearance. `AppTheme` is one `Codable` value: `background` (`.solid(RGB)` or
`.gradient([RGB], Direction)`), `accent` (RGB), `typeface` (`FontChoice`: the four system designs
plus nine iOS families by PostScript name), `light`. `Library.theme` holds it (`photoBrowser.theme`
JSON; `setTheme` saves and pushes the family into `UINavigationBar.appearance()` — the proxy only
reaches bars made afterwards, so an existing title changes after a relaunch). Where it shows:
`AppGradient` (the background under every browsing screen, now reading the theme), the app root
(`.preferredColorScheme`, `.tint`, `.fontDesign`, `.environment(\.font)` for custom families), the
chip bar (`chip()` → `theme.font(.subheadline)`) and every former `Color.accentColor` in
`FolderView`. System designs reach every label through `.fontDesign`; a custom family reaches
titles, chips and un-styled text only — smaller labels keep the system font on purpose. Presets live
in `AppTheme.groups` (Everyday, Halloween, Christmas); `matchingPreset` names a custom choice that
equals one. The viewer stays black regardless.

## 6e. Multi-select responsiveness — `Memo` (Oct 21, 2026)

Every selection tap re-renders `FolderView`, and `filtered` (the whole filter/sort pipeline),
`igBubbles`, `tagOptions`, `locationOptions`, `availableYears` and `categoryOptions` were all
computed properties — recomputed per render, `filtered` twice (grid + the toolbar's All/None
label). They are now memoized in `Memo<T>` objects (`Models.swift`: a one-slot cache in a plain
class held by `@State`, refilled inside `body` without triggering another render) keyed on
everything they depend on: `entriesVersion` (bumped at every `entries =`), the library counters
(`changeToken`, `labelsVersion`), every filter/mode, and the counts of the derived dictionaries
(`fileSpecs`, `captureDates`, `placeLabels`, …). If a list ever looks stale, the key in
`filterKey` is missing an input — add it there rather than removing the memo.

**Cell frames out of @State (Oct 23).** Every visible tile publishes its frame through a preference
(for drag-select hit-testing), and that preference fires on every scroll tick. It used to land in a
`@State` dictionary, so each tick re-ran the whole `FolderView` body — every filter, memo key and the
grid — which made scrolling and anything timed against it sluggish in every folder. The frames now
live in a plain reference (`CellFrameStore`, `frameStore`), read only by `dragIndex(at:)` and the
auto-scroll step (which also uses the drag's index map instead of a linear search per visible cell).

## 6g. Safety, main-thread and viewer pass (Oct 25, 2026)

Implemented from the improvement report's top items.

- **No Tags showed tagged files as untagged (and dropped their hearts).** No Tags is built from the
  whole-drive `index`, and the index was only rebuilt at launch: a file moved or renamed mid-session
  kept its old path there while its tags, favorite and caption followed it to the new path, so No
  Tags listed the stale path as "untagged" with no labels. The index now follows every change
  (`noteIndexChange` re-reads the folder a `contentDidChange(under:)` names; `remapIndex` moves
  entries with `itemsMoved`), its walk spells every path under the root's own spelling (the
  enumerator can return `/private/var/…` for `/var/…`), and label lookups compare via
  `Library.canonicalPath`. Launch re-walks only folders whose modification date moved
  (`incrementalWalk`); a full walk still runs on exFAT, every sixth walk and after three days,
  because a file edited in place keeps its folder's date. The snapshot moved to Application Support.
- **Every Delete is reversible.** `Library.trashItems` is the one Delete (grid, viewer, Find
  Duplicates, Compare PNGs, Clean Up); the viewer used to delete for good and also delete the iOS
  Photos original. `restoreTrashed` copies labels onto a renamed restore.
- **DriveWriter sweep.** Frame export (`writeDataSync`), audio extraction, trim and combine (export to
  `DriveWriter.tempURL` then `commit`), metadata backups and `DriveWriter.copyItem` (temp + rename)
  no longer write straight to a final drive path; the photo editor's temp is `.pbtmp_…` and flushed.
- **Main thread.** `MetadataLoader` is `nonisolated` (its cache lookups no longer hop to main from
  the bulk passes); the bulk loaders in `Library` are `@concurrent`; `cachedCaptureDates` /
  `cachedMediaSpecs` answer the known files in one pass so tasks start only for misses; the folder's
  re-sorts and Live Photo pairing run detached.
- **Grid.** `EntryCell` is `Equatable` (wrapped in `.equatable()`), so a selection tap redraws the
  tiles that changed; tiles draw `Thumbnailer.cached(for:)` on their first frame; auto-picked folder
  covers are encoded off-main and published in one batch every 300 ms.
- **Saves.** Per-tap stores save through `scheduleBulkSave`; bulk favorite/To AI/caption use the batch
  setters (`setFavorite(_:for:)`, `setAI`, `setCaptions`); the remaining `UserDefaults` stores moved to
  `FilePrefs`.
- **Viewer.** Opens on the grid tile, decodes at the screen's native size (`fitPixels`), and swaps in
  a sharper decode (≤ 24 MP) once a zoom settles past 1.3×; the video the viewer opens on shows its
  tile as a poster until `isReadyForDisplay` — only that one (Oct 30): after a swipe a video starts on
  black and its own first frame, because the small tile (a frame Quick Look picked, not the first)
  stretched full-screen and cross-faded into a different picture made every swipe look smeared. A
  bottom bar carries Share, Favorite, Info and Delete.
- **Tile menus are built with the tile** (Oct 30). SwiftUI evaluates `.contextMenu`'s items whenever it
  builds a tile, not when the menu opens — so the Tags submenu's `library.allTags` (a pass over every
  tagged file, twice) ran for each tile that scrolled into view, and grew with every tagged download.
  The tag names are memoized on `labelsVersion` (`FolderView.tagNames`); keep per-tile menu work O(1).
- **Status.** Confirmations are toasts (`showToast`); failures are notices titled with what failed;
  the activity pill opens a sheet with each job's progress and Stop (upscales); a "Drive disconnected"
  banner shows when the drive vanishes mid-session (checked every 4 s) and clears when it returns.

**Follow-up (Oct 25): dull tiles, sort order, HDR screenshots.**
- *Dull, shadowed tiles* had two causes. `isDimmedHidden` drew any file with size 0 at 45%, including
  files whose size was never read (every file in a folder over 8,000 items; any file the drive
  refused to stat) — it now makes `applyHidden`'s exemption. And HDR stills (the 10-bit PQ HEICs that
  crop/rotate, the photo editor and frame capture save) came back from ImageIO in their HDR colour
  space and were cached as HDR-tagged JPEGs that drew flat and dark: thumbnails now decode with
  `kCGImageSourceDecodeRequest: DecodeToSDR`, anything still HDR (an HDR video's QuickLook poster) is
  redrawn as 8-bit Display P3 (`Thumbnailer.standardRange`), and a cached thumbnail found HDR-tagged
  is deleted and regenerated — only those. Storage ▸ Clear Caches rebuilds the rest if one slips by.
- *Default didn't sort by capture date.* `sortEntries(.smart)` orders files by modified date (when they
  landed on the drive); only a plain folder of ≤ 8,000 items re-sorted by capture date, after a flash.
  Every list now sorts with `Library.sortEntriesByCapture` — the dates already in the persisted store
  (filled for the whole drive by the index build), no file reads — so Favorites, Tags, No Tags,
  search, Home's filters and a folder's first paint are in capture order; huge folders look their
  dates up through the index (`knownCaptureDates(forUnstattedEntries:)`). Files with no embedded date
  still use their modified date.
- *HDR screenshots a little too bright.* A captured frame keeps none of the Dolby Vision metadata the
  player tone-maps with, so highlights showed at full strength. Screenshots (not bulk frame export)
  now ease highlights to 3× SDR white with `CIToneMapHeadroom` (iOS 18+) and trim 0.15 EV (0.3 EV on
  iOS 17): `FileActions.hdrFrameHeadroom` / `hdrFrameExposureTrim` to tune.

#### 6at Viewer: Edit with AI, the highlight follows; Split View: Swap Sides (Mac, Nov 20, 2026)

- **Viewer ⋯ ▸ Edit with AI…** (photos; `media_viewer.Hooks.edit_with_ai` → `Pane.ai_edit`): the photo on show
  opens in the Edit with AI form, as from the right-click menu. A slideshow stops for it.
- **The highlight follows the viewer.** `Hooks.shown(path)` is called from `MediaViewer.show_current`, and
  `Pane._follow_viewer` moves the pane's selection (and scrolls) to that file — so stepping with ← → and closing
  the viewer leaves the last file looked at highlighted, not the one it was opened on. Only when the file is in
  the listing on show: a folder listing checks the file's folder first (`QFileSystemModel` has an index for any
  path on disk, which would otherwise "select" a file that isn't there), a collection asks its own model; a pane
  that has gone elsewhere is left as it is.
- **Split View ▸ Swap Sides** (`MainWindow.swap_sides`; a ⇄ button in each pane's header, shown only in Split
  View — glyph "swap"; View ▸ Swap Sides ⇧⌘\): what the left pane shows goes to the right and the right's to the
  left — folders, collections, and a search (its `SearchRun` is handed over with it). FROM stays the left pane and
  TO the right, so a transfer set up one way round is turned round with one press. A single highlighted file stays
  highlighted on its new side; the toast offers Swap Back; the same place on both sides is said, not swapped.

Tests: `ui2/t_viewer_swap.py` in the session scratchpad.

#### 6au Viewer: an HDR photo is shown once, in HDR; the Astria.ai Browser's way back (Mac, Nov 20, 2026)

- **HDR photos no longer flash a standard-range version first.** The viewer used to put Qt's picture up at once
  (standard range, not colour-managed) and swap macOS's HDR picture in when `viewer_surface` had read it — a
  dimmer, differently coloured version, then a jump. Now, with the native surface there (`self.hdr`), a photo
  that is HDR — or not yet known not to be — is **held** (`MediaViewer._held`, `HDR_HOLD_MS` 900): the image stage
  stays empty, `_image_ready` doesn't show Qt's picture for it, and the photo appears when `_hdr_shown(True)`
  switches to the HDR stage. An ordinary photo is released the moment `_hdr_ready` says so (the check reads the
  file's first megabyte on a worker thread and is asked ahead for the neighbours, `_check_hdr`, so stepping
  doesn't wait). Fallbacks, all ending in Qt's picture as before: the hold running out (a slow drive, a huge
  photo — the HDR picture still takes over when it comes), macOS unable to read it (`_hdr_failed`), the surface
  not built yet (`show_picture` False), or no surface at all (other systems). A slideshow's time on an HDR photo
  starts when it appears. Tested with a stand-in surface (`hdr_hold/t.py`); **not seen on a Mac** — if a held
  photo ever shows black for the whole 0.9 s, that's `viewer_surface` taking that long and worth a look.
- **Astria.ai Browser ▸ a picture ▸ back.** The picture view is its own window; on a small display it opened
  taller than the screen, its title bar out of reach, and nothing in it led back. It now has a **‹ Back to
  Astria.ai Browser** button at the top of its side panel, Esc / ⌘W / ⌘[ / ⌫ and a double-click on the picture all
  go back (`ViewerWindow.back` raises the browser), and it's never sized past the screen it opens on.

#### 6av Favorites shared between the apps — folders and files — checked end to end (Nov 23, 2026)

Asked: "double check and ensure Folder favorites and Content favorites are shared across the two apps." Both are
one thing on both sides: a path in `Library.favorites` (iPhone) / a key in `labels` (Mac), whether it names a
folder or a file; the drive's `.Photo Browser Metadata/shared-tags.json` carries them (`labels`, §6h). The read
through, both ways:

- **iPhone → drive**: every favorite under the root goes in, folders included (`isShared` only leaves out hidden
  paths); every setter reaches `noteTagsEdited()` — `toggleFavorite`, `setFavorite`, and moves / prunes /
  restores through `persistAllPathKeyed`. Swift compares strings by canonical equivalence, so a name spelled
  decomposed on one side and precomposed on the other is the same key there; the Mac folds keys to NFC.
- **Mac**: `taggable` takes folders; the heart is drawn on folder tiles; `LabelScanner` lists folders and files;
  rename (`renamed`), transfers (`placed` holds every file *and* folder), Duplicate and WebP→JPEG carry labels.
- **Two things were wrong, both fixed:**
  1. **Undo of a trashed folder lost the hearts inside it** (Mac). `TagFile.keys_under` listed only *tagged*
     items, so a file that was a Favorite and nothing else wasn't remembered by `_said_about`. It lists labelled
     keys too now.
  2. **A shared file that couldn't be read for a moment was replaced** (both apps). The iPhone's
     `SharedTags.sync` took a failed `Data(contentsOf:)` for "no file yet" and wrote its own copy under a new
     id — whatever the Mac had added since the last sync (tags, Favorites, To AI) was gone; the Mac's `TagFile`
     took an `OSError` for "damaged" and started afresh on the next save. Now: iPhone — if the file is there
     (`Library.existsOrDamaged`) it must be read (one retry), else the sync fails and is tried again later; a
     strict-decode failure falls back to `lenientFile` (keeps every well-formed entry), and only a file that
     isn't JSON at all is started afresh, with the bytes kept beside it as "shared-tags unreadable.json". Mac —
     `TagFile.unread`: what was read before stays, and `save` refuses (an `OSError` the callers already show)
     until the file reads again.
- Tested on the Mac side against a file shaped as the iPhone writes it (`fav_t/t.py`: folder and file hearts in,
  out, renamed, trashed + undone, moved, the unreadable moment). **The Swift is not compiled or run.**

#### 6aw Cache All Thumbnails (iPhone): four things that were off (Nov 23, 2026)

"Ensure that Cache All Thumbnails is working properly — something feels off." Read end to end
(`Library.startThumbnailCaching` → `cacheAllThumbnails` → `Thumbnailer.precache`, against what a tile does:
`thumbnail(for:)` → `produce`). What was wrong:

1. **HDR items were cached, then thrown away.** `precache` wrote whatever `generate` returned; `produce` stores
   `standardRange(made)` and *deletes* an HDR-tagged JPEG when it meets one on disk ("saved before thumbnails
   were tone-mapped"). So every HDR video poster and un-tone-mapped HDR photo the pass made was deleted and made
   again the first time its folder was opened. `precache` now stores the same standard-range JPEG, and replaces
   a stored one of the old kind (`storedIsUsable`, header only) instead of counting it as done.
2. **The biggest folders never used the pass's work.** A folder over 8,000 items is listed without a stat per
   file (`Library.listing`: `size: 0, modified: .distantPast`), so a tile's key there —
   `sha(id|distantPast|0)` — is never the key `precache` stores under (`sha(id|mtime|size)`). Those folders went
   on generating every tile. `produce` now resolves the **disk** key from the file itself for such an entry
   (`statless` → `fileStamp(of:)`, one stat, off-main; the memory key stays the entry's), and takes over a
   thumbnail the folder made earlier under the date-less key when it's newer than the file (else drops it —
   that key never noticed an edit).
3. **The pill never showed progress.** Discovery is interleaved with the work, so "the walk finished" is only
   true at the very end: the fraction was -1 (a spinner) for the whole run, then ~100%. The fraction is now
   measured against the drive index's count (`expected`, held ≤ 0.99 until the walk's own total is known); with
   no index yet it is the spinner as before. Still no file counts in the pill.
4. **"All thumbnails are cached" when some weren't.** A file `generate` gave up on was skipped silently and
   tried again on every later pass. Now: videos QuickLook refuses fall back to an `AVAssetImageGenerator` frame
   (time-boxed, 12 s — in `generate`, so tiles get it too); files that still fail are tried once more at the end,
   one at a time (QuickLook drops requests under load); and the result says how many were skipped, if any. PDFs
   are cached too (tiles show them).

**The Mac (same day): thumbnails are cached, and there's a Cache All Thumbnails there too.** Checked first:
everything the Mac makes reaches its disk cache — `_ThumbJob` (PIL/Qt), `_QuickLookRunner` (both `_save_thumb`)
and `_FrameRunner` (the helper writes straight to `thumb_file(key)`) — in Application Support ▸ Thumbnails, read
back by the next launch without touching the photo (`thumbs_t/t_mac.py` does exactly that with two `Thumbnails`).
What was missing was a way to make them ahead: **View ▸ Cache All Thumbnails…** (the drive the pane is on; on
the Mac's own disk, the folder on show — never the whole Mac) and right-click a folder ▸ **Cache Thumbnails…**
(`Pane.cache_thumbnails` → `mac/thumb_cache_window.py`). A worker thread walks (hidden folders and dot-files
out) and decides *off the window's thread* which files have no thumbnail yet (`thumb_key` + `thumb_file`, both
pure); the window feeds those to `Thumbnails.warm` 48 at a time while fewer than 96 are waiting, on lanes
widened for the run (`set_warm_lanes`, given back after). `Thumbnails` gained `warm_failed`, `warm_lanes`,
`set_warm_lanes`, `cancel_warm(everything=)`. Stop drops what hasn't started; a helper that never answers is
given up on after 4 minutes of nothing finishing; one run at a time. The Mac's key is the **full path** + mtime
(the iPhone's is parent + name), so renaming a folder re-makes its thumbnails on the Mac — known, left.

Rules that follow: **`precache` must store exactly what `produce` would** (key, standard range, JPEG 0.8), and
**an `Entry` with no size/date is not a key** — anything keyed `path|mtime|size` from a huge-folder entry must
stat first. Not compiled or run here.

## 7. Downloaders (from the broader project + this session)

> **Nov 15, 2026 — every downloader's plain requests go through `mac/net_fetch.py`** (length-checked, resumable,
> retried with backoff, cookies kept to their host). A download cut short used to pass for a finished file. See
> §6al for the review: what was fixed, what was deliberately left, and what's still recommended.

The app has several **download-only, opt-in** importers. All are best-effort, `nonisolated`,
and treat reverse-engineered protocols as fragile (failures surface as notes, never crashes).

### 7.1 Link downloader — `LinkDownloadService.swift`
Paste an album/file link; the host picks a resolver → list of direct media URLs → streamed to
disk byte-for-byte (EXIF/HDR preserved). Hosts: pixeldrain, gofile, cyberdrop, **bunkr family**,
pixl (Chevereto), plus a generic scraper.
- **Cloudflare 522 handling (this session):** 522 ("origin timed out") and the other transient
  codes (408/425/429, 5xx, 520–524) now retry with **exponential backoff + jitter** (up to 5
  attempts), honoring `Retry-After`. `isTransient(_:)` classifies them. Scrape/generic hosts use
  a gentler concurrency (6) than the clean APIs (12) to avoid amplifying origin timeouts.
- **bunkr family** = bunkr + `turbo.` + `goonbox` + `cuckcapital` (`isBunkrFamily`). These route
  through the **WebKit** downloader below (their CDN fingerprints the client and 403s non-browser
  requests).

### 7.2 bunkr WebKit downloader — `BunkrWebDownloader.swift`
Downloads each file through a `WKWebView` (the only client whose TLS/HTTP fingerprint clears
bunkr's DDoS-Guard CDN): load the file's hub page, click bunkr's own Download control so its JS
mints an authorized CDN URL in-session, capture via `WKDownload`. Includes a visible
"unlock" browser step and a **transient-retry pass** (522/timeout/5xx retried across passes;
403/challenge/empty are terminal). `bunkrTestCap` is now effectively unlimited (was a diagnostic
cap of 3).

### 7.3 MEGA — `MegaDownloader.swift` / `MegaCrypto.swift`
Pure-Swift MEGA folder-link downloader (no SDK). Hardened for: **discovery** (a `k` node field
can carry multiple `handle:key` pairs — try all, validate via attribute decryption, so folders of
N don't under-report as N-2), per-file **retry** (`downloadFileWithRetry`, range/whole fetch
retries), a **two-pass gap-fill** and disk-truth final counts (was stopping ~95%), **EXIF/date
preservation** (`applyFileDate`), and higher concurrency. Everything is off-main; AES ECB/CBC/CTR
via CommonCrypto (bridging header), which CryptoKit can't do.

### 7.4 Instagram / Facebook — `InstagramService.swift` / `FacebookService.swift`
If an account is **public**, downloads without using the user's cookie. Meta anti-automation
mitigations: human-like pacing/headers while still downloading reasonably fast.

**Only new content, never a second copy (Oct 28, 2026)** — Instagram and TikTok alike. After
"Reconnect Profile Folders" a record can come back from a backup older than the files in its folder
(or be rebuilt from them), and "Get New" used to dedup against the record alone: everything downloaded
since that backup came down again — Instagram even saved it beside the original as "name 1.jpg". Now:
- **Every run skips the record's ids *and* what's in the folder** — `Library.postIDsOnDisk(in:tiktok:)`
  (`ProfileReconnect.swift`) reads the post ids from the downloaders' file names in the folder and its
  subfolders (highlights, Stories, folders the user sorted things into, DUPLICATES), 3 levels, hidden
  and `@` folders skipped; for Instagram both forms of `<stem>_<n>` are taken (carousel item, or a
  shortcode that ends in `_<digits>`). Used by the single Instagram run (`InstagramImportView`), the
  bulk run (`startBulkInstagramDownload`), the stories sweep (`AllStoriesView.fetchStories`) and TikTok
  (`TikTokImportView`, which also writes the found ids into the record first — `addKnownTikTokIDs`;
  Instagram's `InstagramApply.apply` already stores `already ∪ newIDs`). The stop-early paging and
  TikTok's full-scan check see the true set, so a reconnected profile pages only to its newest post.
- **A file already in place is never fetched again.** Instagram's `download(jobs:)` drops a job whose
  `<name>.jpg/.mp4` exists (not on Re-download Entire Profile) and records its id as done; TikTok
  doesn't enqueue a video or slideshow image whose file exists (filing already dropped a landed dupe).
- **One folder per profile.** Starting a download where the profile already lives reuses its folder,
  whatever it's called or however it's capitalised: `resolveIGDestination` (now records-only, no drive
  I/O, also used by the single run) and `tiktokDestination(in:handle:)`; TikTok from *inside* its
  `@handle` folder used to make `@handle/@handle` and download the whole profile again — it now runs
  in place, prefilled ("Get New TikTok Videos" shows there too).

**When Instagram refuses the app's requests — the logged-in browser takes over (Oct 28, 2026).**
"Couldn’t open @jenselter" for a public profile while logged in: Instagram ties a login to the browser
that made it, and the app's own `URLSession` calls (fixed cookie header, its own TLS stack, the desktop
app id with an iPhone UA, an old `X-ASBD-ID`) can be answered 401/403 "log in", or with the login page,
even though the session is fine. Now:
- **`apiData` asks again from the browser** when a call is refused (400/401/403, `require_login`,
  a checkpoint, "useragent mismatch", HTML where JSON belongs): `InstagramWebFetcher` keeps a hidden
  `WKWebView` (the login's cookie store and UA, parked behind the app like `TikTokWebFetcher`) on
  `www.instagram.com/robots.txt` — same origin as the API, no Instagram script running — and sends the
  call with `fetch(…, {credentials: 'include'})` plus the headers the web app adds (CSRF from the
  cookie, `X-IG-WWW-Claim` kept in sessionStorage, the app id read from the home page Instagram serves
  that browser). Once the browser is let in, every call goes that way for the rest of the app run
  (`APIRoute`); the plain path stays first otherwise because it keeps working in the background, which
  the web view doesn't. All `api/v1` calls (profile, feed, tagged, clips POST, stories, reels tray,
  highlights, media info) go through `apiData`.
- **The real reason is shown.** `lookupProfile` returns the profile or a sentence: no such account
  (`web_profile_info` 404), or Instagram's own message and status with what to do (log in again,
  finish the "is this you?" check, wait out a limit). `run` puts it in `note`; the import view shows it
  instead of the generic line, and its login button stays available while logged in ("Log in to
  Instagram again") since a dead or challenged session still has its cookie.
- **Exclusive (subscriber-only) content** comes from the same session: posts without a shortcode are
  keyed by pk, separately-keyed exclusive story reels come from the reels tray, and media that a public
  profile's anonymous download is refused (subscriber-only media is gated even there) is fetched again
  with the session — now including the DASH video+audio pair (`dashPair`), so an exclusive video keeps
  its best rendition rather than dropping to the progressive stream.

### 7.4e Instagram / Facebook in Photo Browser for Mac — `mac/social_downloader.py`, `mac/instagram.py`, `mac/facebook.py`, `mac/social.py`, `mac/video_tools.py`, `mac/video_helper.swift`, `SocialRecord.swift` (Nov 2, 2026)

**Ports, not new designs.** `instagram.py` is `InstagramService` (feed / usertags — only the tagged carousel
items — / clips / stories from every reel source incl. the subscriber reel in the tray / highlights; the
15-in-a-row + two-weeks-before-the-last-run stop; DASH taller than progressive → mux, else best progressive;
largest image candidate; `<code>` / `<code>_<n>` / pk names; `Stories/`, a sanitized folder per highlight).
`facebook.py` is `FacebookService` (albums tab tokens walked to the end, `pb.`/`t.` walked with the 30-known
early stop, the videos tab, the photo page's `nextMediaAfterNodeId` chain, the alternate `photo.php` form for a
shell page, one `window.location.replace` hop; `FB_<id>.<ext>`). `ids_on_disk` = `postIDsOnDisk` (3 deep, `@`
and hidden folders skipped, id and whole stem) / `existingMediaIDs`. Destination = the iPhone's: `<person>/<handle>`
(`resolveIGDestination`) / `<person>/<sanitize(name)>` — plus "the folder whose record names the profile". A
person folder merely named like the handle ("Jane" for @jane) is *not* the profile's (that was a bug in the
first cut); one named so that already holds post files is (pre-record iPhone folders).

**Transport: the logged-in browser.** Every call is a `fetch(..., {credentials:'include'})` from a hidden
`QWebEnginePage` on `robots.txt` of the site (same origin, no site script) — Instagram with the web app's
headers (`API_JS`, the iPhone's `InstagramWebFetcher` script; the app id read from the home page), Facebook a
plain HTML GET (`PAGE_JS`). `runJavaScript` can't await, so a start script stores the answer under an id and a
result script is polled. Media comes from the CDN with `urllib` (the browser's UA, the site as Referer) —
logged out first, with the cookie store's cookies on refusal (private profiles). Calls are spaced (≈0.6 s IG,
≈0.35 s FB, jittered) and back off on 429/5xx (5/15/45 s). Nothing answers a check or fills a login: the
window shows the login page and waits for the session cookie (`sessionid` / `c_user`).

**Generators.** `instagram.run` / `facebook.run` yield `api`/`page` (answered `(status, text[, final url])`),
`sleep`, `note`, `profile`, and `emit` (items handed to the four download lanes while the crawl goes on). The
window's `_Runner` answers them; tests drive the same generators with canned answers.

**The profile address (Nov 2, 2026).** `start_url` turns whatever is typed or pasted into
`https://www.facebook.com/<path>` — "facebook.com/name" without a scheme used to be glued onto the host
(www.facebook.com/facebook.com/name → 404), and "https://facebook.com/name" (no www) was read cross-origin from
the www page, which the browser refuses (status 0, which the reader called "slow down"). Any facebook.com /
fb.com host becomes www, tracking parameters go (profile.php keeps `id`), a bare id becomes profile.php?id=.
The iPhone's `FacebookService.normalizedProfileURL` does the same. Status 0 is now "couldn't reach it" with the
browser's error, retried once; a 404 says there's no page at that address; the hidden page counts as ready
only when it's on the site's own host (a failed load is retried).

**"Waiting for a login" when logged in (Nov 2, 2026).** The window knew a login only from the cookie
store's `cookieAdded` — and the one `loadAllCookies()` made as the window opened, before any page had
loaded with the profile, didn't report the cookies saved in an earlier session (a login made in that very
window worked, which is why the first run did). Now `loadAllCookies()` is asked again once the hidden page is
up and every 3 s while waiting, and the site's own page is asked too (`_check_page_login`: Facebook's
`c_user` and Instagram's `ds_user_id` are readable by the page; `KINDS[..]["page_cookie"]`). After 30 s of
waiting the log says which of the two (the hidden page, the login) it's still missing.

**Facebook: every photo, small ones 2×, upload dates (Nov 2, 2026).** The tagged set (`t.`) is always walked
— the "Tagged posts" option is Instagram's only (hidden for Facebook). A photo page that comes back without
an image, a video or a next pointer is a rate-limit shell: read again after 5/15/45 s (`BACKOFF`) before the
walk gives up — and then the walk is "not to the end". `_walk` returns (how many, finished): finished = no
next photo, back round to one read, or caught up. Early stop (30 known in a row) applies only to a set the
record's `walked` names; the window (`_walked`, at the end of a run) sets it when the set finished *and* every
id it handed over is in `done_keys`, and clears it otherwise (stopped, login wall, a download that failed, a
crash) — so an interrupted or partly failed run is followed by a full walk, never by an early stop above
the gap. A set page with no first photo isn't "finished" (a bad answer mustn't mark a set done).
"Check every photo again" (`Options.full`) disables early stop for a run. `created(page, id)` takes the
`created_time`/`creation_time`/`publish_time` nearest the media's own `"id":"<id>"` (within 4000 characters;
comments' and other posts' times come first on some pages), ignoring anything before 2004 or in the future;
with none, the photo's other page form (`photo.php`) is read for it. `write_meta` adds `OffsetTime*` to the
EXIF dates; the file's mtime is the upload time (macOS moves the creation date back with it).
`Options.upscale_under` (Facebook: 200 KB, `SMALL_PHOTO`) upscales smaller photos 2× whatever "Upscale
photos 2×" says — Real-ESRGAN when "with Real-ESRGAN" is ticked (enabled for Facebook always), else Lanczos —
tagged "upscaled" and counted in the closing line (`Settled.small`), as are files whose page had no date.

**A download** (`social.settle`, worker thread): temp folder → (DASH halves → `video_tools.mux`) → WebP/HEIC
→ JPEG for Instagram's `.jpg` names → optional 2× (Lanczos + UnsharpMask, or `ai_upscale` when chosen) / 1080p
(`video_tools.upscale_1080`; the heavy ones one at a time) → ExifTool: EXIF dates, GPS, Artist, IPTC
Caption-Abstract (through a file — ExifTool's `-@` takes one argument per line) / By-line / Keywords
"Instagram"; for video QuickTime dates, `Keys:GPSCoordinates`, `Keys:Description` → file dates → placed (temp →
fsync → rename; never over an existing file — that one counts as done). A post is recorded done only when every
file of it settled (a carousel's last item may still be downloading); the record and tags are saved every 25
files and at the end.

**The shared record** (`.instagram.json` / `.facebook.json`): `{format, version, handle|profile_name,
user_id|profile_id, profile_url, full_name, last_updated, downloaded: [ids], photos, videos}`; a save re-reads,
unions ids, adds this run's counts, keeps unknown fields. iOS (`SocialRecord.swift`): the single, bulk and
stories-sweep Instagram runs and the Facebook run union its ids into `already` (read off-main) and save after;
a folder with no phone record takes `instagramInfo` / `facebookInfo` from it (the profile id and last update),
so "Get New" from the phone is incremental on a Mac-made folder. Both apps tag "instagram"/"facebook" now
(`InstagramApply.apply`, the stories sweep, `FacebookImportView`). Not adopted: the phone doesn't list a
Mac-made folder as an Instagram folder (bubbles, sweep) until it has downloaded into it once.

**Video helper**: `video_helper.swift` = `InstagramService.mux` + `MediaEditing.upscaleVideo` as a CLI
(`-parse-as-library`, async `@main`), built like `thumb_helper` into ~/Library/Caches/PhotoBrowser. ffmpeg
fallback: `-c copy` mux; `scale=1080:-2` / `-2:1080` + libx264 CRF 17 (videotoolbox if libx264 is missing),
`-map_metadata 0`. Not covered offscreen: the Swift helper and real Qt WebEngine (the tests stand them in).

**Speed without pushing harder (Nov 3, 2026)** — `facebook._Reader`, `_walk(resume=)`, `album_ends`. Asked for
more speed "while still not getting throttled, rate limited, or seen as a bot". The reads stay what they
were — the logged-in browser's own `fetch()` of Facebook's own pages, nothing disguised — and the gains are
from reading less and waiting smarter: (1) **albums resume**: an album walked to its end with everything
downloaded is stored as {head, tail} in the record's `albums` (merged like `walked`; the iPhone keeps unknown
keys); next run reads its set page, walks from the front only until the old head (new at the front), then
jumps to the old tail and follows on (new at the end) until it comes round to the front — an unchanged album
is 2 reads instead of N; a tail that won't load means a full walk; `full` ignores it. (2) `KNOWN_RUN` 30 → 12
for uploads/tagged already walked to the end. (3) **AIMD pacing**: gap × 0.9 per quick whole page down to
0.25 s, × 1.5 for a page over 3 s, × 2 + 0.5 at a 429/5xx or an empty shell, ≤ 8 s; hard ceiling of 50 reads
in any 60 s (≈ the old fixed pace — the ceiling, not the gap, bounds the rate). (4) The window polls the
hidden page for an answer every 40 ms (was 100 + 150 ms) — up to ~150 ms of dead time per read. (5) Files
6 at a time (was 4): those come from Facebook's photo/video CDN, not its pages. The log ends with pages read.


**Nov 9 — "it can't find accounts".** `run` trusted `web_profile_info`'s 404 as "no such account", and its only
fallback was `web/search/topsearch/`, which the site no longer uses — so real, public, correctly spelled handles
came back "Instagram has no account named @…" whenever `web_profile_info` was throttling (it answers 404 or
`"user": null` then). `app_id_from` also took any `X-IG-App-ID` the home page named, another app's included.
Now `look_up` tries four ways — `web_profile_info` (declared web app id, then 936619743392459), the profile page
(`ids_in_page`: an id written beside the handle, `profilePage_<id>`, `profile_id`… each confirmed by
`users/<id>/info/` because the page also names the viewer), `fbsearch/web/top_serp/`, topsearch, `users/search/` —
taking an exact username match only, and says "no account" only when the profile page itself is Instagram's
"Sorry, this page isn't available"; otherwise the problem line lists each step's answer. The iPhone's
`InstagramService.resolveProfile` still has the old two-step lookup — port `look_up` if it shows the same symptom.
Same day, a real run: `web_profile_info` answered **429** to the very first call, and the old retry (5/15/45 s on
the same endpoint, then the same again for every step) sat waiting. Lookup steps now never wait a 429 out — they
move to the next way (`call(retries=0)`); the profile page goes first; an id written beside the handle in it
(`ids_beside`) is taken even if `users/<id>/info/` is throttled; all ways throttled → one 60 s pause + one retry, then
a plain "Instagram is limiting requests from this account — wait 10–15 minutes" (pressing Download again and again
keeps such a limit going). Login problems are said once. The crawl's backoff became 15/45/120 s.
Then the same handle came back "no account" in a second: the profile-page step trusted "Sorry, this page isn't
available" / "httpErrorPage" anywhere in the HTML — but **every Instagram page carries those strings** in its
built-in translations and scripts, existing accounts' included. Now `page_missing` reads only the page's
`<title>` ("Page not found") or a 404, and "no account" needs two witnesses — that and `web_profile_info`'s 404 —
with every other way tried first; pages (the profile page, the home page) are fetched plainly, without the API
headers (`call(page=True)` → app id "" → `API_JS` sends only an HTML Accept). The test's fake pages now carry that
boilerplate, so this can't pass unnoticed again.
Then the real answers (a log for an account the person had open): profile page HTTP 200 with no id in its raw HTML,
`web_profile_info` 404, `fbsearch` 404, topsearch 404, `users/search` 400 — every internal read refused, from a bare
`robots.txt` page. So the reads no longer depend on them: **the window opens the real pages** (a `("visit", url,
scroll, press)` request; `SocialWindow._visit` loads it in the visible browser, the social profile now carries
fanfix.HOOK_JS on instagram.com pages (`WATCH_HOST`), drains the page's own data answers, scrolls to the end when
asked, presses "View story" when asked, and returns them with the final HTML). `look_up` starts there
(`profile_from_page` — `profile_in` now looks 120 deep: the page's data is wrapped in ScheduledServerJS/__bbox/Relay
layers); the API is then asked from that real page (`api_page`); a refused posts / tagged / reels feed is read from
its page scrolled to the end (`_watch`/`posts_in`, owner-checked); refused stories from /stories/<handle>/ and
highlights from the profile page's list + /stories/highlights/<n>/ (`reel_items_in`, `highlights_in`). Tested with
the real window against a local stand-in where every /api/v1/ read is 404 (embedded profile data, posts loaded by
the page as it scrolls, tagged and reels tabs, story pages that load only after "View story"): account, 4 posts
(not a suggested one), tagged, reel, 2 stories, 2 highlights into their folders. Untested on instagram.com itself.
Next real log: the window opened the profile (the person could see it), the page loaded **42 answers, and none was
recognised as the account** — so it fell back to the refused API again. Two likely misses, both fixed: the watcher
dropped fetch/XHR answers labelled JavaScript (Meta sends GraphQL that way, `for (;;);` first — `HOOK_JS` now keeps
them, `documents` strips the guard), and the id may sit under `strong_id__` (`_USER_ID_KEYS`). And the lookup no
longer *needs* the number: when the page plainly is the account's (`page_names`: its title "(@handle)" or its
`instagram://user?username=` link) it's found by handle (`instapp:owner_user_id` if the page has it), and everything
is read from the pages — posts/tagged/reels (`_watch`, which learns the number from the account's own posts),
stories from /stories/<handle>/, highlights from the profile page's list; owner checks go by username first
(`_owned`, `_theirs`). Whenever the page's data didn't name the account, what it loaded is saved to
`~/Library/Logs/Photo Browser for Mac/instagram-<handle>-<time>.json` (`dump_visit`) and the log says where — the next fix comes
from Instagram's real answers.
**Then: the iPhone's own route, ported.** The person: "it downloaded some posts and then got rate limited; it couldn't
find highlights — the iOS app does it nearly perfectly." The iPhone's `InstagramService.apiData` makes every call
**directly** (URLSession) with the login's cookies and the site's own headers — Referer = the profile page, Sec-Fetch
same-origin, X-IG-App-ID 936619743392459, X-ASBD-ID, X-IG-WWW-Claim 0, X-CSRFToken — and only on a refusal
(400/401/403/login page, `isRefusal`) asks again from its `InstagramWebFetcher` page, which then takes over; it paces
with `Pacer(baseMS: 170, jitter: 0.5)` + rare pauses + a 2.5 s-per-429 penalty, retries after 2 s × attempt, and gets
highlights from `highlights_tray` + `reels_media`. Photo Browser for Mac had copied only the fallback (every call a fetch from a
bare robots.txt page — Referer robots.txt) with slow, heavy pacing, and the page-reading workaround made the page fire
its own GraphQL on top (more rate limit). Now: `SocialWindow._api` → `_direct` (urllib on a worker thread, the browser's
cookies incl. HttpOnly, the browser's UA = the login's) → on `ig.is_refusal` the in-page fetch (now with
`referrer` = the profile page) and `via_browser` from then on; `_Calls` paces like `Pacer`; `look_up` is the iPhone's
order (profile info → topsearch/top_serp/users search → the profile page's HTML ids) with the page opened in the window
only last. Tested with the real window against a stand-in whose API answers only iPhone-shaped requests (404 to a
robots.txt Referer): 11 of 11 calls answered, no page opened, posts (2 pages), tagged, reel, 2 stories and both
highlights in 3 s; against the all-refusing stand-in the page fallback still gets all 11 files.
Checked with a scripted Instagram: throttled / null-user / missing / logged-out / foreign app id lookups, and a full
crawl (two feed pages, carousel `_1…_3`, DASH-over-progressive with audio, tagged carousel → only the tagged slide,
reels without the feed's duplicate, stories incl. a subscriber reel without the duplicate, two highlights into
their own folders), second run downloads nothing.

**Then: a false switch to the page.** The next log: profile info throttled (429), then "Instagram refused Photo Browser for Mac's
own requests — asking from the logged-in page from now on", and every feed after that came back "asked for a login".
The switch came from `users/search/` — a phone-app endpoint the site never calls, which answers 400 to anything — and
`_api` flipped to the page whenever the page's answer wasn't a refusal (its 404 counted). Now, as on the iPhone: the
page takes over only when it brings back data (2xx JSON); a page refused later sends the call straight back to the
direct route; `users/search/` is gone from `look_up`; a throttled lookup uses the folder record's `user_id` at once
(the iPhone's `knownUserID`) instead of searching on into the limit; and a feed that fails because of the limit is
reported ("will come next time") rather than read by scrolling the profile page, which only adds to it. Checked
against a stand-in of that log (lookups 429, a search 400 to direct asks, the page's feed asks told to log in): no
switch, every feed direct, all 10 files; with the number already in the record, the lookup stops after its throttled call and goes straight to the feeds.

### 6ao. Set Dates from File Names / Restore Capture Dates — `mac/name_dates.py`, `mac/name_dates_window.py` (Nov 16, 2026)

"Some files have the filename name_year_month_day_filename.extension like johnmeier_2026_11_16_4398yr.mp4 or
something_2025_12_16_4389348934_3498349834.jpeg. Create a function in the Mac app that parses the date and sets it
to the new date of the file. Also look at the similar function in the iOS app and bring over those features."

- **Where**: right-click photos, videos or folders ▸ **Dates ▸ Set Dates from File Names… / Restore Capture Dates…**;
  Photos ▸ the same two (the selection, else the folder shown). Folders are walked; every photo and video in them,
  WebM/GIF/MKV included (they get file dates only).
- **Reading the name**: the Mac's one parser, `metadata_edit.date_from_name` — `name_YYYY_MM_DD_<id>`, with or
  without a time after it (`_14_30_05`), IMG_/PXL_/VID-…-WA, "Screenshot … at 10.15.30", a Unix time, or a
  strptime pattern typed in the window. A date with no time is **noon** (no zone moves its day); digits after the
  date that aren't a real time are an id; a date in the future or one that doesn't exist (month 13) isn't one.
- **What's set**: the file's own **created and modified dates, together** (`name_dates.set_file_dates` →
  `clone_drive.set_dates` — never a bare `utime` after a creation date). Optionally the **capture date inside**
  (`embed`: never / where there isn't one — the default for names / always), written by `metadata_edit.write`
  (ExifTool in place; the tags the iPhone reads). Only files whose date differs are touched; the list shows each
  file, the date found, where from, and the file's date now before anything changes.
- **The iPhone's Restore Capture Dates** (`FileActions.restoreCaptureDates`), brought over: the name first, else
  the capture date inside (ExifTool: DateTimeOriginal, CreateDate, the QuickTime dates…); file dates only by
  default, as on the iPhone; its summary ("Restored N of M… from the file name… had no date… couldn't be
  written"). Not brought over: the iPhone's last source, the originating Photos asset — the Mac has no Photos
  link for drive files.
- **Undo** (toast / ⌘Z): every changed file's dates before (access, modified, created) are put back; a capture
  date written inside stays, and the undo line says so.
- **iPhone fix** (`MetadataLoader.dateFromFilename`): a date followed by digits that weren't a real time
  (`_2026_11_16_4398yr`: "43" taken as the hour) gave **no date at all**, so Restore Capture Dates skipped exactly
  these files; now the date alone, at noon. (Written, not compiled here.)
- **ExifTool session fix** (`simpcity.ExifSession`, used by Edit Metadata, the downloaders and this): ExifTool
  prints nothing after a bare `-execute` when `-q` is among the arguments — so every kept-open read with `-q`
  (all of Edit Metadata's) waited out its whole timeout (two minutes and more) before falling back to a one-off
  run. Each command is now numbered (`-execute<N>`, which ExifTool always answers with `{ready<N>}`), and a call
  waits for its own number only. Reads went from ~8 s (the test timeout) to milliseconds.

Tested on Linux with ExifTool 12.76 (both example names, the usual camera names, future/impossible dates, a
WebM, embedding, Restore from the date inside, Undo) and the window offscreen; creation dates (`setattrlist`)
are macOS-only and weren't exercised.

### 6ap. Folder birthdays (Age) in Photo Browser for Mac, shared with the iPhone — `mac/birthdays.py`, `mac/birthday_window.py`, `PhotoBrowser/SharedBirthdays.swift` (Nov 16, 2026)

"Add the birth date feature to the Mac app and have it synchronized with the iOS app." Until now a folder's
birthday lived only on the phone (`Library.folderBirthdays`, `FilePrefs`, by absolute path).

- **The shared file**: `<drive>/.Photo Browser Metadata/birthdays.json` —
  `{"format": "photobrowser-birthdays", "birthdays": {"<folder, drive-relative>": {"date": <Unix time | null>,
  "at": <when set>}}}`. `null` = removed (kept, with its time, so the other side's older copy can't bring it back).
  For each folder the entry set later wins; a tie keeps the side merging. Same shape as `folder-options.json`.
- **iPhone** (`SharedBirthdays.swift`): `Library.birthdayStamps` (path → when set/removed, `FilePrefs`
  `photoBrowser.birthdayStamps`) is stamped by `setBirthdays` (removals too), re-keyed with the birthdays
  (`applyRemap`, `migrateMetadata`, pruned with them) and saved in `persistAllPathKeyed`; `syncBirthdays()` runs in
  `syncDriveTags` after `syncFolderOptions` — drive opened or back, foreground, and a second after a change
  (`scheduleTagSync(after: 1)`). Birthdays set before this have no stamp and count as time 0, so the first sync
  puts them all on the drive and anything set since, on either side, wins over them. (Written, not compiled.)
- **Mac** (`birthdays.py`): reads the shared file — and, until the phone has written it, the birthdays in the
  phone's metadata backup on the drive (`metadata.json` → `folderBirthdays`, as time 0), so existing birthdays
  show at once; folders not on such a drive are kept in the Mac's settings. A birthday chosen on the Mac is noon of
  that day (no zone moves it a day back). Age = whole calendar years from the nearest birthday above the file to
  when it was taken (the iPhone's `birthdayForFile` + `ageBetween`); none before the birthday.
- **Where on the Mac**: right-click a folder ▸ **Set Birthday…** (or "Birthday: 4 Jun 1998…" when it has one) — a
  calendar, Save, Remove Birthday; undoable. The viewer's **Info ▸ Age** ("25 · born 4 Jun 1998"). **Go ▸ Folder
  Birthdays…** — every folder with one on the connected drives, its age today; Show, Change…, Remove. A rename made
  on the Mac carries the birthday (`rename_tools._folder_choices` → `Birthdays.renamed`, which also writes the old
  name as removed so the phone's copy follows).
- Not brought over from the iPhone: its Age sort/filter and the Folder Birthdays *mapping* screen (matching
  folders to people from Access Kardashian).

Tested on Linux: the store (backup fallback, nearest birthday, ages around the day, removals, merge, rename,
off-drive folders), the window offscreen, and the iPhone's merge simulated step for step in Python against the
Mac's store on one drive (old birthdays out, Mac change and removal in, phone change out, no needless rewrite).

#### 7.4g-2 Depop: sold items too (Nov 16, 2026)

"Update the Depop downloader to also be able to find sold items within a user's shop." Depop publishes no address
for a shop's sold items (its help pages only describe the shop's **Sold** tab), so nothing is guessed:

- **The page's own Sold tab is clicked** (`depop.SOLD_TAB_JS`: an `a` / `button` / `[role=tab]` reading "Sold",
  "Sold items" or "Sold (123)") — by **Sold Items** (top of the window), or by **Load Whole Shop** when **Include
  sold items** is ticked (default; remembered): it reads the listings for sale to the end, then opens the Sold tab
  and reads that to the end too (`phase`: selling → sold → done). No Sold tab on the page: said, and left to the
  person to open in the page.
- **Which listings are sold**: their data says so (`status` SOLD/sold_out, `sold` / `isSold` / `is_sold`, a
  `sold_at`-style date); or the tile wears Depop's "Sold" badge (`DOM_JS` → `sold`); or the listing was **first
  met while the Sold tab was open** (`Shop.sold_view` — the sold list needn't carry a status). The tab counts as open
  while the page marks it (`aria-selected` / `aria-current` / an active class / "sold" in the address), or after
  this window clicked it until the page goes elsewhere (`sold_url`). Listings already known stay as they were.
- **The grid**: a yellow **SOLD** band on sold listings' tiles; **Show: Everything / For sale / Sold**; Select All
  and double-click (whole listing) take only what's shown. The status line counts both ("12 for sale and 9 sold").
- **Downloads**: the same largest-version rule and names; sold listings' photos are tagged **"sold"** as well as
  "depop" (`depop.SOLD_TAG`). A sold listing's own page is read for its other photos the same way.

Tested against the stand-in shop with a Sold tab whose first page of listings has no status at all (taken as sold
because the tab was open), later pages saying SOLD, "Sold" badges on tiles, and two listings for sale whose data
already says SOLD; the earlier test (sold items off) still passes. **Not run against depop.com.**

#### 7.4g-3 Depop: choose how photos are upscaled (Nov 16, 2026)

"The Depop upscaling looks bad. Can you give the user the option to choose the type of upscaling?" It was fixed:
2× with Real-ESRGAN's preferred model and **no texture kept** (plastic skin and fabric), or — without an AI
upscaler — Lanczos plus an unsharp mask, which makes a compressed shop JPEG's blocks and halos louder.

- **`mac/upscale_methods.py`** (no Qt): `methods(engine)` — every photo model of the installed upscaler as
  `ai:<model>` (Upscayl Standard, High Fidelity, Remacri, UltraSharp… — `ai_upscale.photo_models`, labelled by
  `MODEL_NOTES`), then three plain ones: **Clean** (Lanczos, then the brightness smoothed with `photo_edit.guided`
  — edge-keeping, so JPEG blocks and ringing go and edges stay — and a gentle sharpen; the default without an AI
  upscaler), **Sharp** (the old fallback) and **Soft** (bicubic, nothing added). `upscale_file(path, method,
  factor, texture, engine)` writes in place through `batch_crop.encode_like` (format, EXIF, dates kept); an AI
  method whose upscaler fails falls back to Clean.
- **The window**: Upscale (on/off) · the method · **2× / 3× / 4×** · **Texture kept** 0–60% (AI only — blends the
  plain enlargement back in, ai_upscale's `texture`) · **Preview…**: the first selected photo, fetched at its
  largest, enlarged plainly and as chosen, side by side at 100% (`UpscalePreview`, the two sides scroll together).
  All remembered (`depop/upscale*`). The log names the method on each file ("upscaled 3× (Soft)").
- **`social.Options`** gained `method` / `factor` / `texture`; `social.settle` uses `upscale_methods` when a method
  is set, so the other downloaders can offer the same choice later (they keep their old behaviour until then).

Measured on a picture shrunk to half, saved as a quality-55 JPEG and enlarged back: Clean 31.3 dB, Soft 31.2,
Sharp 30.6 (PSNR against the original). Window tested with and without the (stand-in) AI upscaler.

### 7.4h Exclusive (subscriber-only) content in the Mac's Instagram and Facebook downloaders (Nov 16, 2026)

"Ensure the Facebook and Instagram downloaders are able to download 'Exclusive' posts/content that the user is
subscribed to. Tag that content with 'exclusive'." Both sites deliver subscriber-only content to a logged-in
subscriber like any other — the work is finding it, knowing it's exclusive, and never taking a locked preview.

- **Instagram** (`instagram.exclusive`): a post or reel from the API feeds that has **no shortcode** (Instagram
  gives Exclusive posts none — the iPhone app found that, which is why a key falls back to the pk), or whose own
  keys say "subscribers" (`social.is_exclusive`); every item of a creator's subscriber-only **story reel** (the
  tray's other reel for the same user, `subscriber_reels` — already downloaded, now marked).
- **Facebook**: the iPhone's `collectSubscriberHub`, ported — the creator's **Subscriber Hub** at the addresses
  the iPhone tries (`facebook.hub_urls`; a candidate that redirects to the login page is skipped and the login-wall
  flag reset, so it doesn't end the run), every set on it walked whole, the photos and videos on its first page
  read one by one; plus any photo whose own page labels it for subscribers (`social.exclusive_in_text`, within
  6,000 characters of its id). Always on (the iPhone has a toggle, off by default): it costs at most four page
  reads when there's no hub.
- **Tagging**: `social.Item.exclusive` → the window adds "exclusive" beside "instagram"/"facebook"; a file
  downloaded before (untagged) is tagged when a run meets it again — the run yields `("tag", paths, tags)`,
  `SocialWindow._tag_existing`. The summary line counts both.
- **Detection rules** (`social.py`, no single undocumented key trusted): a key on the post's *own* object (never a
  nested person: `is_subscribed` / `fan_club_info` there describe the viewer or the creator and are true of
  every post) whose name says subscribers-only / exclusive / fan-club content and whose value is true or names
  subscribers; an audience/privacy key whose value is "subscribers"; viewer-state, button and count keys never
  count. Close Friends ("besties") and paid partnerships (ads) are not exclusive. **Locked** (`is_locked`: a lock
  flag, or "can the viewer see" false) → skipped and counted in the log, never downloaded as the post.

Tested with scripted Instagram and Facebook answers (exclusive by missing shortcode, by key, by audience, a
locked preview, viewer-only keys, a subscriber story reel, a hub with a set, photos and a video, a hub address that
asks for a login, earlier downloads re-tagged). **Not run against the real sites** — the field names Meta uses are
undocumented; if a subscribed creator's exclusive posts come down untagged, a troubleshooting dump of one would
show the key to add.

### 7.4h-2 Facebook: the Subscriber Hub for real, Only exclusive, no hang on long runs (Nov 17, 2026)

"The Facebook downloader is not downloading photos and videos from the Subscriber Hub and tagging them with
'exclusive'. Add an option to just download the exclusive items, but ensure they are captured when doing a sweep
of the full profile as well. After a while the downloader freezes the entire app… sometimes it runs 2–3 hours.
See if it can be sped up."

**Why the hub came up empty.** (1) It was read with a plain `fetch()` of guessed addresses — but a hub's posts are
drawn by Facebook's own scripts (GraphQL answers while it scrolls), so the HTML a fetch gets holds next to nothing;
(2) Facebook publishes no hub address — the guesses were the iPhone's, untested; (3) it came *last*, after a sweep
of 2–3 hours, so a run that hung or was stopped never got there. Now (`facebook._hub`, module notes):
- **First**, in every run; everything it finds goes in `seen`, so the sweep never takes it again untagged (and an
  earlier download met there is tagged, `("tag", …)`). **Only exclusive** (window checkbox, `Options.exclusive_only`,
  `facebook/exclusive_only` setting) stops after it — a quick run; it greys out "Check every photo again".
- **Found as the person finds it**: the profile is opened in the window's browser and its tabs read
  (`("visit", url, False, press, find)` → `"links"`, `LINKS_JS`); `tab_links` takes one named for subscribers —
  "Subscriptions", "Exclusive", "Subscriber hub", "Supporters" (never the "Subscribe" sign-up) — or with such an
  address; a second look presses "More" (`press` now also matches `[role=tab]`). Reports (Social Media Today) put
  subscriber posts in a separate tab of the creator's profile with a purple crown badge.
- **Read through the page**: the hub is opened in the browser and scrolled to its end; the watcher (fanfix.HOOK_JS)
  now goes into Facebook pages too — **only those the run opens**, marked `#pbwatch` (`WATCH_MARK`; Facebook's
  own feed left open would fill its box). `hub_media` takes sets (`pcb.` posts, albums), photos, videos and reels from
  every answer and the HTML, whitespace-tolerant. The profile and cover pictures (`header_ids`) and the profile's
  public albums are left out — they're on every page of the profile.
- **A guessed address** (`hub_urls`, now also `/subscriptions` and `?sk=exclusive_content`) counts only if a quick
  read is there, the page stays on a subscriber address (not sent back to the timeline) and its data says
  subscribers (`social.exclusive_in_text`). Nothing found → what Facebook showed is saved to
  `~/Library/Logs/<app>/facebook-hub-<name>-<time>.json` (stays on the Mac) for the next fix.

**Why it hung, and what changed** (`social_downloader.py`). Measured here: reading a 3 MB photo page costs ~60 ms
of regular expressions — not a hang alone, but all of it, and every page's JSON decode, ran on the window's thread
between reads; and every 25 files the window rewrote the whole drive's tag table **three times** (once per tag) and
the record, also on the window's thread — on a big drive's table that's seconds each time, so as downloads piled up
the window was busy more than not, and the reads (which wait on the window) slowed with it.
- **The run on its own thread** (`_Runner`: a one-thread pool steps the generator; requests go to the window by the
  bridge signal; `_Later` decodes a page's JSON on the run's thread). Log lines are batched (up to 500 per hop) — a
  request answered at once no longer nests a call inside a call. Instagram runs the same way.
- **Saves**: every 45 s or 300 files (`SAVE_SECONDS`, `SAVE_EVERY`), one `TagStore.add_each({path: [tags]})` — a
  single write of each tag table whatever tags differ.
- **Long-run hygiene**: the window's browser is blank during a Facebook run (`_park` — Facebook's feed with autoplay
  grows by gigabytes in hours) and back home after; the hidden page the reads come from is loaded afresh every 400
  reads (`FRESH_EVERY`, `_fresh_api`).
- **A trail if it ever happens again**: the log also goes to `~/Library/Logs/<app>/facebook-downloads.log` (last
  ~5 MB, written twice a second), and a half-second heartbeat (`_beat`) logs any time the window was held up over
  3 s and what the run was doing.
- **Faster**: the per-minute ceiling now adapts — 50 to start, +5 after every 120 quick whole answers in a row, up to
  75; any trouble drops it 10 below 50 (to no less than 30), to be earned back (`_Reader.ceiling`). Most of a long
  run's time was reads (one per photo) plus the window's stalls; the stalls are gone and the reads go up to half as
  fast again while Facebook is answering well. Second runs stay short (sets walked before stop early).

Tested here: scripted Facebook answers (tab on the front / under More / none; hub answers with a post set, photos,
a video, the profile picture and its album; guesses refused when sent to the timeline or with nothing saying
subscribers, taken when they do; Only exclusive; an earlier download re-tagged; the sweep not re-taking hub items;
the ceiling); the window with a scripted run (3,000 log lines in a row, 2 s of the run's own work while the window's
timer kept ticking, downloads, one combined tag save, the log file); the browser side against a local mock served
as www.facebook.com (tabs found, the watcher catching a page's own data answer, `#pbwatch` kept out of addresses).
**Not run against facebook.com** — whether the hub tab is named as guessed, and what a scrolled hub loads, needs a
subscribed account; if it still finds nothing, the saved `facebook-hub-*.json` holds the answer.

### 6aq Photo Browser for Mac's caches persist: thumbnails, folder covers, video lengths (Nov 18, 2026)

"Ensure that thumbnails and folder/album covers are cached for the Mac app."
- **Thumbnails** already had a memory cache (3,000 / 600 MB) over a disk cache keyed by path + modified time, written
  by all three makers (Pillow/Qt, the frame helper, Quick Look). But the disk cache was in `~/Library/Caches`, which
  macOS empties when the disk runs low — the iPhone app moved out of Caches for that reason — and it had no limit.
  Now: `app_identity.thumb_cache()` = `Application Support/Photo Browser for Mac/Thumbnails`, the old Caches folders
  carried over by renaming (same disk: instant; `_adopt` now runs once per *pair* of folders, so both old places come
  over); `prune_thumbs` keeps it under `thumbs/limit_gb` (20 GB, ~500,000 thumbnails) — least recently used first, a
  thumbnail's modified time moved to "now" when it's used (at most every two weeks, `_mark_used`); once a day, a minute
  after launch, on its own thread (`prune_thumbs_later`). Stray `.part` files go too.
- **Folder covers.** A chosen cover's picture was already cached (its thumbnail). But the *automatic* cover — the
  first photo or video in the folder, found by scanning it up to three levels down — was known only for the session,
  so every launch scanned every folder on screen again, on the external drive. **Video lengths** on tiles likewise.
  Now `_Facts(kind="cover" | "duration")` keeps what it finds in `Application Support/…/facts.sqlite`
  (`mac/facts_store.py`: SQLite, WAL, written every 5 s and at quit, trimmed to 400,000 rows oldest first) and reads
  it back synchronously on the next launch — so the cover is there on the first paint. Safe because every key carries
  a modified time: (folder, the folder's mtime), (video, its mtime). A cover is checked when handed out (`valid`: the
  picture still there with the same mtime — a photo deep in a subfolder can change without the folder's time
  changing). "Nothing found" isn't kept (it may have been a slow drive), so an empty folder is simply asked again.
- Tested here: the store across restarts and its trimming; a folder scanned once and answered on the next "launch"
  with no scan; a changed cover picture looked for again; empty folders not kept; a video length kept; the trim
  (least recently used out, under the limit nothing); the Caches folder moved to Application Support; the window
  storing a cover.

### 6ar Highlight folders on the Mac — `mac/highlights.py`, `mac/highlight_strip.py`, `FolderOptions.swift` (Nov 19, 2026)

"Look into the 'highlight' folders in the iOS app and see how they can best be implemented in the Mac app."

**What they are on the iPhone** (`FolderView`): some folders are drawn as round **bubbles** above a folder's grid
instead of as tiles — `isBubbleFolder`: a downloaded profile's folder (Instagram, Facebook, TikTok, OF), an Instagram
profile's highlight folders ("Stories", one per highlight — `instagramHighlights`), and any folder the person turned
into an **album highlight** (`albumHighlights`, long-press ▸ Turn into Album Highlight). A **Reviews folder**
(`reviewsFolders`) shows nothing but its subfolders as large bubbles. Order: Stories, the profiles, then the order
dragged (`bubbleOrders`), A–Z at Home. All of it lived on the phone (`FilePrefs`) and in its drive backup only.

**The Mac's version.**
- **Which folders** (`highlights.Highlights.listing`, off the window's thread): profile folders by their shared record
  file (`.instagram.json` / `.facebook.json` / `.tiktok.json`), else the iPhone's backup
  (`.Photo Browser Metadata/metadata.json`); Instagram highlights = the backup's, and any folder directly inside an
  Instagram profile folder (not DUPLICATES / AI / Screenshots / "… Frames"); album highlights and Reviews folders from
  the drive's `folder-options.json` (`highlight`, `reviews` — the Videos-at-the-Top file, same ± stamps), else the
  backup. So the phone's existing highlights show on the Mac today, and a choice made since wins over the backup
  (that's how Remove from Highlights sticks). Off a drive: the Mac's settings.
- **How they look** (`HighlightStrip`, painted, in the pane above the file view): the folder's cover (the shared
  folder covers) in a ring — warm gradient, Facebook blue, TikTok cyan→red — with the label (`@handle` / the profile's
  name / the folder's name). One line when they fit, two at most (it scrolls). A click opens; right-click: Open, Show
  in the List, Remove from Highlights, Reviews Folder, Choose Cover…. The folders stay in the file list too — it is a
  file manager: nothing a list shows should go missing. A Reviews folder shows large bubbles and nothing else, with
  **Show Files** for the ordinary listing.
- **Making them**: right-click a folder ▸ Turn into Album Highlight / Remove from Highlights / Reviews Folder; File ▸
  New Reviews Folder…; the same in the menu bar; View ▸ Show Highlights turns the strip off. All undoable.
- **Several at once** (Dec 2, 2026 — "multi select folders/albums and turn them all into highlight albums"):
  select folders ▸ right-click ▸ **Turn N Folders into Album Highlights** / **Remove N from Highlights** (Photos ▸
  Turn into Album Highlights / Remove from Highlights take one folder or many). `Pane.highlightable(paths, on)`
  says which would change — plain folders, or the person's own highlights; a profile's folder or an Instagram
  highlight is a bubble by what it is and is left out, and a selection with a file in it isn't offered —
  `Pane.set_highlights` does them with **one undo step**. iPhone: selection bar ▸ More ▸ the same two commands
  (`FolderView.bulkAlbumHighlight` → `Library.setAlbumHighlights(_:for:)` — one change to each store, one save,
  one sync; `setAlbumHighlight` is now that with one folder), covers seeded from each folder's first item one
  folder at a time. The Swift isn't compiled.
- **Shared both ways**: `FolderOptions.swift` now reads and writes all three choices (`readAll` / `writeAll`, other
  keys kept), `Library.albumHighlightStamps` / `reviewsStamps` (path → ± stamp; a mark older than the stamps counts as
  on at time 1) are stamped in `setAlbumHighlight` / `setReviewsFolder`, re-keyed, moved and pruned with the rest, and
  `syncFolderOptions` merges them in and out. **Any new setter of these on the iPhone must stamp them.**
- **Not done**: dragging bubbles into an order on the Mac (the phone's order is followed from its backup); telling the
  iPhone that a folder the *Mac* downloaded is an Instagram highlight (its reconnect does that).

Tested on the Mac side: the listing rules (profiles by record and by backup, order, labels, Instagram's highlights,
Reviews, the top level, a change here beating the backup, off-drive); the window (strip above the files, a new
highlight and its undo, a click opening a Reviews folder with only bubbles, Show Files, no strip in plain folders,
View ▸ Show Highlights). **The Swift isn't compiled.**

### 6as Undo for crops and edits on the Mac — `mac/edit_undo.py` (Nov 19, 2026)

"Add an 'undo' button/function for things like cropping, bulk cropping, and editing." Until now Edit ▸ Undo covered
renames, tags, labels, dates and the Trash; anything that rewrote a photo's pixels in place was final.

- **One hook covers them all.** Every in-place photo change ends in `batch_crop.write_in_place(path, data, label=…)`
  — Crop…, batch crop, Rotate, the photo editor's Overwrite Original and Update the Edited Copy, Paste Edits, Erase
  Area / Remove Objects / Remove Watermark with Replace, AI Upscale in place. Before the bytes are replaced,
  `edit_undo.before_write` copies the photo as it is into `~/Library/Application Support/<app>/Undo` (on the Mac,
  never the drive), and `after_write` notes the SHA-1 of what was written.
- **One step per job.** Writes with the same label from the same thread are an `Operation`; a loop over many photos
  runs inside `edit_undo.batch()` (`batched(work)` as the thread's target — crop window, erase window, Paste Edits,
  Rotate; the AI upscale's lanes share a named group) so a slow batch stays one step. Without one, a step ends
  after 8 s with no further write (`QUIET`) — the Remove Watermark window, which saves photo by photo, may make
  more than one step.
- **In the window**: `MainWindow._collect_edits` (every 0.5 s) takes finished steps (`drain`) and pushes each on the
  undo stack — Edit ▸ Undo / ⌘Z says "Undo Crop of 12 Photos" — and the toast gets an **Undo Crop** button (on the
  feature's own result line when it has just been said).
- **Undoing** (`restore`, on a thread): each photo's kept bytes go back the way an edit is written (same name,
  attributes, dates — an in-place edit never changed the dates, so it's byte for byte what it was). A photo that
  isn't what the edit left any more (SHA-1) — edited again since — is left alone and counted, never overwritten;
  undo the later edit first and it goes back step by step. The tags the edit added ("cropped", "edited",
  "retouched", "upscaled") come off where the photo didn't have them before; thumbnails are made again.
- **Limits**: originals up to 6 GB together (oldest steps' go first; their undo then says the original is no longer
  kept); everything is cleared at launch, like the undo stack itself. Files in the Mac's temp folder are skipped — the
  downloaders upscale what they've just fetched there. **Videos**: a rotate is undone by turning it back (lossless);
  an Upscale Video that replaces isn't kept (gigabytes) — use Save as New for those. Metadata edits aren't covered.

Tested: the engine (a batch = one named step, dates kept, handed out once, a later edit is its own step, a photo
edited again is left alone, undo in order restores byte for byte, a failed write keeps nothing, two lanes in one
named batch, the oldest step dropped when the store is full, temp-folder files skipped); the window (Rotate of 3
through the app's own command → step + toast button; a batch crop tagged "cropped" → ⌘Z puts the crop back and takes
the tag off; ⌘Z again puts the rotate back: every photo byte for byte with its date).

#### 6aq-2 Export All Frames makes the thumbnails as it goes (Nov 18, 2026)

"When exporting all frames, ensure that the thumbnails are cached as the frames are being exported, so once the
export is done all of the thumbnails are ready to be viewed."
- `frame_export.export_all(..., on_frames=)`: while the export runs, every `WATCH_EVERY` (1.5 s) the folder is
  looked at for frames that are written — `ready_frames`: named "<folder> <i>" with i at least four behind the
  count (the helper encodes two while it reads the next), left alone for `SETTLED` (2 s; a frame written straight
  to its name on exFAT or by ffmpeg may still be growing), never a `.part` or an empty file — and the rest at the
  end, each frame once, in order. The helper never changes a frame's dates after writing it, so its cache key holds.
- `FramesWindow(warm=, warm_left=)` hands them (through its bridge, on the window's thread) to
  `Thumbnails.warm(paths)`: the very `_ThumbJob` the views use, so key and picture are identical, in a pool of its
  own with two threads (beside the export, never ahead of the views), `WARM` jobs never skipped by a listing change
  nor treated as on-screen by the frame helper; written to the disk cache only — memory keeps what's on screen —
  unless a tile asks meanwhile (`_wanted`), and a tile asking for one still waiting takes it back (`tryTake`) into
  the views' pool. After the export the window counts down "Making thumbnails — N to go…", then "Thumbnails ready."
- Tested here: which frames count as written (behind the count, settled, no `.part`/empty, once each, in order); a
  real ffmpeg export handing frames over during the run (16 batches for 900 frames) and all at the end; the warm
  queue putting every thumbnail on disk under the views' key without filling memory, a tile then served from disk
  in ~10 ms; the window end to end (360 frames → 360 thumbnails, "Thumbnails ready."). Not run with the Swift helper
  (no Mac here) — its frames are HEIC at 1.5×, slower to shrink than the test's JPEGs, which is what the countdown
  is for.

#### 7.4b-3 / 7.4d-2 TikTok and SimpCity, faster (Nov 18, 2026)

"Speed up the TikTok downloader for Mac. It takes way too long. Also speed up the SimpCity downloader."
Where the time went, and what changed:
- **Pauses counted from the wrong moment** (both). tikwm requests were 1.1 s apart *after each answer* and
  SimpCity's pages 2 s + up to 1 s after each read, so the server's own time was added to every gap. Now the gap
  runs from the previous request's **start** — `tiktok.Resolver.pace` (`GAP` 1.05 s: still one request a second, the
  free limit) and `_pages` (`PAGE_GAP` 1.2 s + up to half that again, from the read's start). A resolver answering in
  0.6 s: 24 requests in 25 s instead of ~40; SimpCity pages that take 1.5 s to show: read ~1.6 s apart instead of
  3.5–4.5. SimpCity's "too many requests" handling is unchanged (wait `LIMIT_WAITS`, double the gap), and the gap
  now eases back (×0.75) after `EASE_AFTER` (20) clean pages instead of staying doubled for the rest of the thread.
- **TikTok's HD lookups waited for the whole listing.** A video the listing gives no HD address for is looked up
  alone; those all came after the last page, so their downloads started late. Now `HD_BETWEEN` (3) are looked up
  between listing pages (`list_posts(between=…)`) — the first such video was handed to the downloads after 1.7 s
  in the test instead of after the listing — and the rest after.
- **More at once**: TikTok 4 → 8 download lanes; SimpCity 6 → 8 lanes (hidden pages).
- **One ExifTool was the queue** (both): every finished file's date/caption went through one kept-open ExifTool,
  one file at a time — and a video's write rewrites the file. `simpcity.ExifPool` (3 sessions, any free one;
  same calls as `ExifSession`) is used by both windows.
- **Saves** (both): every 20 files the window wrote the record and the drive's whole tag table (SimpCity twice, once
  per tag) on its own thread. Now every `SAVE_SECONDS` (60) or `SAVE_EVERY` (300) files, SimpCity's two tags in one
  `TagStore.add_each`.
- The window's `sleep` request now wakes when the time is up, not on the next half-second tick.
Not changed: SimpCity still reads the thread's pages before downloading (the record works out what's new from the
whole read; a thread read before starts from the page it reached, so later runs read little).

Tested here: the TikTok unit tests and the end-to-end run against the mock tikwm (86 files, record, likes, tags; a
second run "No new videos"); the pacing with a 0.6 s resolver; SimpCity's `_pages` driven with simulated 1.5 s reads
and a "too many requests" (gap doubled, eased back after 20 pages; 40 pages in 130 s instead of ~188); the ExifTool
pool with the real ExifTool (each photo its own date); the combined tag save; both windows opening. **Not run
against tikwm.com or simpcity.cr** — if SimpCity now says "too many requests" more often, the gap backs off by
itself; `PAGE_GAP` is the one number to raise.

#### 7.4b-4 tikwm's check, shown whatever it says (Nov 18, 2026)

A real run: plain requests to tikwm.com answered with Cloudflare's check (then HTTP 403), the request went to the
window's browser — and the run either ended with "tikwm.com is asking for a quick check" or gave up after ~53 s
without ever showing the page. The window showed its browser only when the page's text held one of a few words
("verify", "human", "checking", "just a moment"…); Cloudflare's newer page ("Performing security verification", or
a box with no words) matched none, so the person never saw it. Now **any page that isn't tikwm's JSON answer after
`CHECK_AFTER` (8 s) is shown** for the person to answer, and when a read gives up the log says what the page said.
**Not done, on purpose:** changing the browser's User-Agent to hide that it's Qt WebEngine (the permission check
refused it as disguising the client to get past bot detection). If tikwm's check can't be passed in the window
itself, the iPhone app's TikTok download is the other way in.

#### 7.4e-2 Instagram and Facebook, faster without pushing Meta (Nov 18, 2026)

"Speed up the Instagram and Facebook downloaders for Mac too, without getting rate limited by Meta." The rule kept:
**the requests Meta counts — Instagram's API, Facebook's pages — are not made any faster than their limits.**
Instagram's API pacing stays the iPhone's (`_Calls`: 0.17 s ± half after each answer, rare longer pauses, +2.5 s per
"slow down"); Facebook stays under its per-minute ceiling (50, earned up to 75, cut at any trouble). What changed is
everything around them:
- **Facebook reads at an even pace** (`_Reader._wait`): spacing from the last read's *start*, the larger of the eased
  gap and the ceiling spread over the minute (60 / ceiling) — before, each read waited for the answer and then a
  pause, which ran well under the ceiling (~44 a minute at 1 s answers; now ~48–55, never over the ceiling). A 429,
  a 5xx or an empty shell still doubles the gap and lowers the ceiling.
- **Facebook skips most of the uploads walk** when every album was just walked to its end in the same run: the
  uploads set (`pb.`, Facebook's newest ~100) is made of album photos, so it's read only until `KNOWN_RUN` (12) in a
  row are ones just read — ~12 pages instead of ~100 on a first run. Not recorded as walked (`out.sets` → False),
  and an album that didn't finish means the uploads are read whole as before.
- **Downloads** (both, Meta's CDN — not counted with the API): 8 lanes (were 6); dates and captions through
  `simpcity.ExifPool` (3 ExifTools); a DASH video's picture and sound fetched at the same time (`social.download`)
  instead of one after the other — Instagram's best videos come that way.
Tested: the reader with 1 s answers (an even pace at the ceiling, never over it, trouble still slows it); the
uploads shortcut and its fallback; a DASH download with both halves at once; the earlier Facebook, Instagram and
exclusive tests. **Not run against Meta's sites.**

#### 7.4e-3 Instagram: "nothing new" for a folder of 897 posts (Nov 19, 2026)

A real log from the Mac: `web_profile_info` answered 429 three times, both searches 404, the profile page 200 — then
`Stopped: AttributeError: 'dict' object has no attribute 'lower'` and "nothing new". Three things were wrong, in
`mac/instagram.py` and `mac/social_downloader.py`:

- **The crash.** Reading the profile page's data (`profile_in`), an object's `"username"` was itself an object and
  `.lower()` was called on it. Every username / handle / name read now goes through `uname` / `text_of` (a string or
  nothing), each post is turned into downloads inside its own guard (`ODD` — one in a shape not seen before is left
  out and said once, the rest go on), and a run that does stop on an error writes the traceback to
  `~/Library/Logs/<app>/instagram-downloads.log` and says so in the window.
- **The lookup wasn't needed.** The feeds take the account's number, and asking who `@handle` is costs the call
  Instagram limits hardest (plus ~45 s of backing off here). `ig.known_user_id(folder, handle, record)` — the
  folder's `.instagram.json` `user_id`, else the iPhone's backup on the drive (`metadata.json` →
  `instagramFolders[rel].userID`, by folder, else by handle) — and `run` then makes no lookup call at all. The
  name/picture/privacy come from the first feed page's posts (`_meet`); a renamed account (same number, new
  username) is said and still downloaded; a number read off the page unconfirmed (`Profile.sure` False, taken when
  throttled) that turns out to be someone else's is dropped and the page read instead. A number learnt mid-run is
  yielded again as `("profile", …)` and saved in the record, so the next run is a known-number run.
- **Limited meant "next time".** A feed that answered "wait a few minutes" was skipped entirely. Now the newest posts
  still come: the page the lookup opened is read for posts straight away (`Profile.page` → `from_page`), and a
  limited tab's page is opened once **without scrolling** (one page load, as a person glancing at the profile).
  The run ends with "only the newest posts were checked — wait 10–15 minutes" (`LIMITED`). Still never: scrolling
  whole tabs or retrying harder against a limit.

Also: a throttled lookup goes page → (two id confirmations at most) → opened page → searches, instead of spending
counted calls on searches first; and **a scrolled page stops once it shows what's already here** — the visit request
takes a 7th element `stop` (`ig.Enough(already)`: 30 known shortcodes in a row, read by regex from the raw answers
on the window's thread, no JSON parsing), on updates only (`since > 0`; a first download still reads to the end).

Not run against instagram.com (scripted answers and a local mock page in the real window only:
`ig/test_ig.py`, `ig/test_new.py`, `ig/t_win.py` in the session scratchpad). The 404s from both searches in the log
suggest those endpoints are gone from the site; they're kept as the last resort because they cost one call each.


#### 7.4e-4 Instagram: Stories only (Mac, Dec 19, 2026)

A **Stories only** box beside "Stories and highlights" (setting `instagram/stories_only`; `social.Options.stories_only`):
the run looks the profile up (no call when its number is known), skips the profile page's newest posts and the
posts / tagged / reels tabs, and takes the current stories — every reel source, subscriber-only ones too — and
each highlight, as a full run does. While it's ticked Tagged posts and Stories and highlights stand aside and the
button reads **Get New Stories** (`_stories_only_shown`). Such a run saves the record **without moving
`last_updated`** (`Record.save(stamp=False)`): both apps take it as when the posts were last gone through. (A
later full run wouldn't miss posts either way — the walk only stops at posts already downloaded — but the 14-day
floor is measured from it.) Checked against a stand-in that answers every request: no `feed/user`, `usertags` or
`clips` request is made. Not run against Instagram.
#### 7.4h-3 The first real hub run (Nov 17, evening)

A run on a subscribed creator's profile found the hub — Facebook names the tab **"Supporters"**
(`<vanity>/supporters/`, with click-tracking `__cft__`/`__tn__` and a `#?…` fragment on the link) — and showed two
faults:
- **It walked a public album as "exclusive".** A subscriber post of one photo links it as
  `photo/?fbid=…&set=a.<Timeline album>`; the hub reader took every `set=` on the page for a subscriber set and
  walked the album — the creator's whole timeline, each photo tagged "exclusive". Now only posts' photo sets
  (`pcb.`) are walked from the hub; album links are counted in the log and their photos, listed by id on the hub,
  are read one by one. (Photos tagged "exclusive" by that run may be wrong: remove the tag from the folder's
  photos and run Only exclusive again — it tags the real ones.)
- **The window stalled 3–6 s again and again (once 38 s).** Each earlier download met in the hub (or in that
  album) was tagged on the spot: `_tag_existing` → `TagStore.add` → a write of the drive's whole tag table on the
  window's thread, once per photo. Now they wait in `retag_pending` for the periodic save (`_save`: one
  `add_each` with the new files' tags; every 90 s now, `SAVE_SECONDS`). The window also times its own work
  (`_on_window`, every bridge callback, and `_save`) and logs any step over a second by name — the heartbeat
  alone only said the window was held up "while: page …", which was the run's last request, not the cause.
- **A short hub read found 5 photos, a long one 87.** The hub's posts arrive slowly; the scroll now waits
  `HUB_PATIENCE` (12) quiet steps instead of 6, and new data answers count as the page still loading
  (`_visit(..., patience)`; Instagram keeps 6).
- The tab's address is cleaned (tracking parameters and fragment off) before it's opened and logged; the answers
  read from the hub are let go before the walks (`texts`, `visits`).

### Photo Browser for Mac: To Delete, beside Favorite (Nov 16, 2026)

"Add a 'To Delete' button/tag next to the Favorite button. This then applies the 'to-delete' tag to the item."
A **tag**, not a label: tags already reach the iPhone through the drive's shared tags, so nothing new is shared.
Nothing is deleted by it — it marks things to go through later (sidebar ▸ Tags ▸ to-delete, or `tag:to-delete`).

- **Viewer**: a bin between ♡ and ✦ (`MediaViewer.del_btn`, `toggle_to_delete`, ⇧⌘X); red and filled when the
  item is marked; `Hooks.set_to_delete`.
- **Main window**: right-click ▸ To Delete / Not To Delete under Favorite; Photos ▸ To Delete (⇧⌘X) in the menu
  bar under Favorite; `Pane.set_to_delete(paths, on)` — undoable (toast Undo, ⌘Z). A selection that all has it
  takes it off.
- **Tiles**: a red disc with a white bin beside the heart (`marks_of`, `draw_labels`).
- `TO_DELETE_TAG = "to-delete"` in both `photo_browser.py` and `media_viewer.py` (the viewer is imported lazily).

### 7.4h-4 Facebook: profiles with no Subscriber Hub — the run goes on, and the hub is a choice (Nov 23, 2026)

"The Facebook downloader breaks for people who don't have exclusive content / a subscriber hub. Have the
downloader proceed if there is no subscriber hub, or give the user the option to select or unselect subscriber
hub content." Both. (The Mac's downloader: since Nov 17 the hub is read *first*, so anything wrong in it stood in
front of every photo. The iPhone's has had `includeSubscriberHub` all along and reads the hub beside the rest.)

What stood in the way on a profile with no hub, from reading `_hub` / `run`:

- **Guessed addresses.** With no subscriber tab on the profile, `hub_urls` are tried. A guess was *opened and
  scrolled to its end* (`HUB_PATIENCE`, up to 15 minutes) as soon as a plain read stayed on a subscriber-looking
  address — and Facebook answers `?sk=subscriber_hub` / `?sk=exclusive_content` with **the ordinary profile under
  the same address**. That is the whole public timeline, scrolled before a single photo was downloaded, possibly
  three times over. Now a guess gets **a first look without scrolling** (`("visit", url, False)`) and is read to
  its end only if what that shows says subscribers (`social.exclusive_in_text`); otherwise "nothing on it says
  subscribers — not the hub". A tab the profile itself shows is opened as before.
- **Anything going wrong in the pass ended the run.** An exception in `_hub` ended the generator; a login page
  behind a wrong address could leave `reader.wall` set, and `run` returned "Facebook asked for a fresh login"
  with nothing downloaded. Now: `_hub` is called inside `try` (the error is noted, "carrying on with the photos"),
  and a wall that appeared in a pass that found no hub is cleared — the profile itself had just opened.
- **Every run paid for it.** Two browser visits and up to seven counted reads on each run of each profile. `_hub`
  now returns **None for "there's none"** (a number, 0 included, when there is a hub); `Outcome.hub` is "none" /
  "found"; the window keeps it in the profile's record (`hub`: `{"state", "at"}`) and `run` doesn't look again
  for `HUB_RECHECK` (14 days) unless `opts.full` ("Check every photo again") or `opts.exclusive_only` asks.
- **The choice.** `social.Options.exclusive` (default True) ← the window's new **Exclusive content** box
  (`facebook/exclusive`, remembered). Off: no visit, no guess — "isn't asked for — straight to the photos".
  Unticking it unticks and greys "Only exclusive".

Tests (scratchpad `fb3/`): `t_nohub.py` — a profile with no hub downloads its photos; the profile-under-the-same-
address guess is looked at once and never scrolled; an error and a wall in the pass don't end the run; unticked
means no look, even where there is a hub; "none" is remembered, re-looked on full / only-exclusive / after two
weeks; `t_box.py` — the box, its hold on "Only exclusive", the option reaching the run, the record. The earlier
`fb2/t_hub.py`, `t_win.py`, `t_visit.py` still pass. **Not run against facebook.com** — which of the above was
the break on the real profile isn't known; if a run still stops, the log (`facebook-downloads.log`) has the line.

### 7.4h-5 Instagram and Facebook on the Mac, a little faster (Nov 24, 2026)

"Speed up the Instagram and Facebook downloaders slightly." Within the standing rule — **Meta's counted requests
are never made faster than their limits** — so nothing here raises a ceiling or shortens the gap between API calls
or page reads:

- **Downloads wider**: `LANES` 8 → 12 (the files come from Meta's CDN, not the pages or the API; the iPhone runs
  16). This is where both downloaders spend most of a run.
- **Dates and captions written wider**: `EXIF_SESSIONS` 3 → 4 (`simpcity.ExifPool`).
- **Facebook earns its faster pace sooner**: `EASED_AFTER` 120 → 90 quick answers in a row per step. The pace
  still starts at `PER_MINUTE` (50), still tops out at `FAST_PER_MINUTE` (75), and is still cut at the first slow
  answer or refusal — it just gets from 50 to 75 in about 450 good reads instead of 600.
- **A page that's only opened is given up on waiting for sooner**: a visit without scrolling (a profile's front
  page, a first look at a guessed hub address) counts as drawn after 3 quiet looks 0.8 s apart (2.4 s; was 4 × 1 s
  — `SETTLE_TICKS`, `SETTLE_MS`). Nothing is asked during that wait; it only watched.

Left alone on purpose: Instagram's `GAP` between API calls, the scroll step (1.3 s — scrolling is what makes the
page itself ask for more), `KNOWN_RUN` / `SEEN_RUN` (how many already-downloaded posts in a row end a walk: fewer
would be faster and could miss a post). Not measured against the real sites.

### 7.4j WeAreHairy in Photo Browser for Mac — `mac/wearehairy.py`, `mac/wearehairy_downloader.py` (Nov 30, 2026)

**Asked for:** a downloader for WeAreHairy.com for content the person has through their own membership: enter a
model's address (`…/models/mia-sanders`) and take all her photo sets and movies; and/or an in-app browser to go
to a model's page and download everything, with buttons for individual photo sets and movies; each photo set in
a folder named for the set; every file keeping its own EXIF date and data, or the posting date; and the photos
in their **"Super Hi-Res"** versions.

**Whose content, and how.** A membership site, so the same rules as the Fanfix downloader (§7.4f): the window
holds **a browser the person signs in to themselves** (its own lasting profile; the app never sees a password),
pages are read in that browser, and **every file comes down by that browser's own download** — the file the
membership is served, with the session the site gave. Nothing is requested any other way, nothing is dressed up
as another client, and what the site only streams (HLS / DASH, `blob:` players) or protects is counted and left.
Paced: pages one at a time, no faster than one every 1.5 s; three files at once.

**Written without the site to try it on** — that shapes the design. Nothing is keyed to the site's class names
or API. `HARVEST_JS` runs in a page and returns plain facts (headings, every link with its words and the picture
inside it, every picture, every video source, dates shown, the "next" link), and `wearehairy.py` reads them by
what things *are*:

- **A model's page** (`read_listing`): links that lead further in under `/models/<her>/…` (on any other page:
  links with a picture in them) — each a photo set or a movie by its words (`kind_of`: "movie", a running time,
  "12 photos"…), with the date its tile shows. Size choices and a set's own further pages are not sets. Her
  name is her address's (`name_from_slug`) unless a heading is just her name — a "More from Mia" heading once
  became her folder.
- **A set's page** (`read_set`): the photos are the links straight to picture files (how a gallery links its
  full sizes), else the large pictures shown; videos are files only; **zips** are `.zip` links *and* links
  worded "download"/"zip" with no file name in their address (what comes down says what it is —
  `kind_of_file`); **sizes** are links worded "Super Hi-Res", "Hi-Res", "Medium"….
- **Super Hi-Res** (`SIZE_WORDS`, `best_size`): the largest size named is what's taken. The page's Super Hi-Res
  version is read in turn when there is one; a zip is used when it's the largest thing on offer (named Super
  Hi-Res, or at least as large as the page read) — a "Medium" zip beside a Super Hi-Res page is left alone and
  the page's photos taken singly, through all its pages. A movie keeps its best file (`best_video`: 4K > 1080 >
  720…, MP4 before another format, a trailer only when it's all there is).

**The window**: an address field (a model's address, or just her name), the browser, and beside it the sets the
page lists (kind, date, "✓ here"). **Download All** follows the listing's further pages and takes every set not
taken before; **Download Selected** and **Download This Photo Set / This Movie** (when the browser is on a
set's own page) take those — and, being asked for by name, go through a set again and fetch whatever isn't in
its folder. Sets' pages are read in a second, unseen page of the same browser (`_read`), so the one on screen
stays where the person left it. `running` is set, so Quit asks.

**Downloads are begun one at a time** (`_start_gate`, `_WAITING`): a download link is often sent on to another
address, so a download can't be matched to its job by address (Fanfix's and Depop's way) — instead only one is
ever waiting to start, and the next download Chromium announces is that one. They then run three abreast.
A file that arrives as a web page ("join to see this") is refused and said: "are you signed in?".

**Where, and dates**: `<folder>/<Model>/<Set Title>/<the file's own name>`, movies in
`<folder>/<Model>/Movies/<Title>.<ext>`; never over a file that's there; tagged "wearehairy". Files are never
re-encoded. A file with its own capture date keeps it, untouched; one without gets the set's posting date
written in, and the file's dates follow (`simpcity.apply_date`; without ExifTool only the file's dates are
set). A zip is unpacked flat, pictures and videos only, nothing outside its folder (`unpack`). The record is
`<Model>/.wearehairy.json` (read with `net_fetch.load_json`, which returns `(doc, how)` — taking it for the
document alone meant the record was never read back; the pretend-site test caught it).

**When a page reads as nothing**: **Save Page Report…** writes what `HARVEST_JS` saw and how it was read — the
file to send back so the reading can be fitted to the site's real pages.

**Tested** against a pretend site (`wah/mock.py` in the session's scratch tests): signed out → refused and
said; signed in → the Super Hi-Res photos across two pages, a Super Hi-Res zip behind a redirect, the 1080p
movie, dates, the record, tags, a second run fetching nothing. **Never run against wearehairy.com.**

### 7.4j-2 WeAreHairy: read by the site's real layout; the list is the page; its own buttons pressed (Nov 30, 2026)

**Reported:** "it is downloading the wrong sets and not what is selected" and "the list of sets/movies keeps
getting appended to. Have it cleared and updated based off of the current screen." (A login was offered for
testing and declined — a password isn't something to pass around, and it wasn't needed: the site's *public*
pages, fetched once each, showed the layout the first version had guessed at.)

**What the real pages are** (a model's page, a photo set's, a movie's — public, signed out):

- A listing's sets are **cards**: `[data-post-id]` → a link to `/models/<her>/<set>` with the title, an icon
  (`bi-camera-fill` photo set, `bi-play-fill` movie), and two `<small>`s — "110 photos" / "14:17", and the date.
- **A set's page has no heading of its own.** Every `<h1>` on it is the tile of *another* set ("More from …").
  Its title and date are in a breadcrumb `<h6>`: `… » Model » Title <span>Apr 22, 2021</span>`.
- **Sizes are zip buttons**: `a._zip_generate` — "Standard Res 1024 pixels", "Hi-Res 1600 pixels", "Super Hi-Res
  3000+ pixels" ("Generate zip files on the fly"). **A movie's are links** worded "1920I - Full HD Download",
  "1040I - HD Download", "480I - SD Low Download" — with the same zip-file icon. Signed out, all lead to `/join`.
- The gallery is `.grid a.grid-item[data-src]` (previews). The page's other-language copies are
  `/de/models/<her>/…` — under `/models/<her>` too.

**Why it went wrong.** `read_set` took a page's title from its first `<h1>` — a *neighbouring set's* — so sets
were named and filed as each other; with no links to picture files on the page it fell back to "the large
pictures shown" (other sets' covers); and the language links counted as six more "sets" of hers. The list
itself was a generic sweep of the page's pictured links, so it held whatever the page linked.

**Now** (`wearehairy.py`: `_read_cards`, `_read_set_site`, `where`, `best_button`, `video_rank`):

- **The list is the page's cards, and only that.** A model's page → her sets (same language as the page); a
  set's own page → that one set (selected); any other page → the cards it shows, each filed under its own
  model (`SetRef.model`). `_leaving` empties the list the moment the browser leaves a page; `_arrived` fills
  it from the new one; a 2.5 s watch reads the page again (a pager or filter that changes it without loading)
  and the list is rebuilt only when what it would show has changed (`_shown`) — it replaces, never extends.
  **Photo sets / Movies** boxes narrow it (and Download All). The log starts fresh with each run.
- **A set's title, date and model come from its breadcrumb** (`own`), never from an `<h1>`.
- **Downloads press the site's own buttons** (`click_js`, `_click_fetch`, the reader page): the set's largest
  zip button — Super Hi-Res — or the movie's largest "… Download" link (the number it leads with: 1920 > 1040
  > 480). The site then does what it does for a member, and the download that follows is taken. Nothing of
  the site's addresses is built here. A zip is made on request, so its download may take five minutes to start
  (`ZIP_START_S`); meanwhile the page is looked at every few seconds for a link to a finished file
  (`READY_JS`) or for having been sent to Join. Buttons that lead to `/join` = signed out, said as such.
  Which buttons are a movie's and which a set's is decided by the page ("Rate this Movie:" / "Rate this Photo
  Set:"), not the icon.
- The reader page (`_Reader`) opens a "new window" in itself and passes over a page's alerts, so a button that
  pops its file open or asks "are you sure?" still works out of sight.
- Download All re-reads the model's listing from its first page and follows it — by its next link, or by
  pressing the pager's own Next (`NEXT_JS`) when it isn't made of links. On a page that isn't a model's it
  takes what that page lists and goes no further.
- The first version's general reading stays as the fallback for a page that has none of the site's marks.

**Tested** by serving the site's saved public pages back locally (every outside address cut off) — her 37
tiles read as 18 photo sets and 19 movies with their titles, counts and dates; a set's own title and date; its
three size buttons; signed out refused — and a pretend signed-in copy of the same markup whose buttons work
the way a membership's plausibly do (zip built on request then navigated to; movie links redirecting to
files): Super Hi-Res asked for and unpacked into the right folder, the Full HD movie filed under Movies, only
the selected set opened. **What a signed-in page really does when its button is pressed has still not been
seen** — if a set says the site didn't start a download, Save Page Report… on that set's page is what's needed.

### 7.4j-3 WeAreHairy: "no size buttons were found" on a signed-in set (Nov 30, 2026)

**Reported**, with a Save Page Report: "Download still isn't working. 'no size buttons were found on its
page'". The report was of the *model's* page (the page in the browser when the button was pressed) — it read
correctly (37 cards, signed in: "Favorites" in the menu) and held nothing about the set that failed. Two things
followed from that.

**The likely cause, fixed.** The button harvest skipped any element with `b.closest("[data-post-id]")`, meant
to leave out the buttons inside other sets' tiles. `closest` includes the element itself — and the public page
already shows the site putting the post's id *on* its own controls (the Favorites link is
`<a … data-post-id="11976">`). A signed-in page's zip buttons need that id to ask for the zip, so they almost
certainly carry it, and were skipped as tiles. Giving the pretend signed-in page that attribute reproduces the
reported message exactly with the old code. Now a **tile** is what it is — an element with a post id holding a
link to a set, a picture, and at most six links (`isTile` / `inTile`) — and only buttons *inside* one are left
out; the cards harvest uses the same test, so a wrapper that carries the page's id isn't a card either.

**More forgiving about what a size button is**: any `a`, `button`, `[role=button]`, `[onclick]`,
`[data-format]` or `[data-size]` worded as a size ("Super Hi-Res", "… pixels", "1920I", "Full HD") counts, with
or without a zip class or the word "download"; each button's `data-*` attributes go into the report. A page
whose buttons aren't there yet is read again (three times, 1.5 s apart — `_reharvest`) before it's given up on.

**The failing page reports itself** (`_keep_failed`): a set that gives nothing to press has what its page held
written to `<logs>/wearehairy-failed-page.json` at once (the log says where) and included in Save Page Report…
as `failed_set_page`, whatever page the browser is on — the report no longer depends on the person finding and
opening the right page.

### 7.4j-4 WeAreHairy: the Super Hi-Res zip that never starts (Nov 30, 2026)

**Reported:** "Movie downloads work. The photo sets do not work. It just says asking for the Super Hi Res zip
and then stalls." So the button is found and pressed (§7.4j-3 held), a movie's link — a plain address — comes
down, and the zip, which the site *builds when asked*, doesn't. What a signed-in page does between the press and
the download has never been seen here, so this is three changes that each remove a way it could fail, plus the
means to see which it was if it still does.

- **The working page is shown, and the press is a real click.** The reader was a page with no view: to the
  browser that's a background tab (timers slowed — to one a minute once it's been hidden five minutes, which a
  long run always has — and animation frames never run), and `element.click()` is not a person's press (no user
  activation; `isTrusted` false). A "build my zip, then send me to it" button can depend on either. The reader
  now has a `QWebEngineView` of its own, shown small in the side panel while a run is on (`READER_ZOOM`), and
  `_begin_click` brings the button into view (`spot_js`), sends it a real mouse press and release where it is,
  and checks the page heard it (`__pb.clicked`); only if it didn't is the scripted `click()` used.
- **What the site answers is watched** (`WATCH_JS`, put into the page just before the press): each request the
  page then makes of its own site and the start of each answer, any window it tries to open, what it's saying
  (a dialog, a notice — `READY_JS`), and its alerts (`_Reader.said` → the log). Nothing is altered or sent
  anywhere; the notes stay in the page.
- **A zip the site has built and named but not started is taken** (`file_named`): when the answer to the
  page's own request carries the address of a `.zip` (or the page opens a window on one) and no download has
  begun, that address — the site's own answer to the person's own press — is downloaded by the reader. The
  wait is ten minutes (`ZIP_START_S`) and counts aloud ("waiting for its Super Hi-Res zip — 45 s"), so a slow
  build doesn't read as a stall.
- **If nothing comes, the reason is said and kept**: the failure line carries `what_happened` ("the site
  answered 500 at /…", "the page asked the site for nothing after the press", "the page says “…”"), and the
  page plus `after_press` (addresses cut at their `?`, so no signed link is written out) goes to
  `<logs>/wearehairy-failed-page.json` and into Save Page Report….

Tested on the pretend signed-in page: the press arrives as a trusted click; and with the pretend site made to
build the zip, name it in its answer and never navigate — the stall — the set still comes down.

### 7.4k Nebraska Volleyball photos in Photo Browser for Mac — `mac/nebraska_volleyball.py`, `mac/nebraska_volleyball_window.py`, `mac/nebraska_volleyball_galleries.json` (Dec 1, 2026)

**What was asked.** One button that goes through every Nebraska volleyball photo gallery named in a research
report (January 2023 – November 2026) and puts every photo, at its highest resolution, into a single
`Nebraska Volleyball` folder — tagged "volleyball", EXIF and dates kept, a missing date taken from the gallery or
the match, captions kept or set.

**The list is data.** `nebraska_volleyball_galleries.json` holds the report's 440 galleries (table rows only — the
report's prose also names look-alike football and soccer galleries, which are not in it): `url`, `date` (the match
or event), `event`, `outlet`, `group` (`nebraska` 104 · `opponent` 52 · `archive` 12 · `media` 272), `status`
(`confirmed` / `index` / `seen` / `dead`) and the photo `count` where the report gives one (209 galleries, 7,736
photos). 27 are `dead` and are skipped unless "Try links the list calls dead" is on. Adding a gallery is adding a
line. The file also names Nebraska's own gallery feeds (`feeds`) and the archive's Volleyball listing
(`archive_listing`).

**Command.** File ▸ Download ▸ **Download Nebraska Volleyball Photos…** and a folder's right-click ▸ Download ▸
(`open_nebraska_volleyball`). The folder is `Nebraska Volleyball` at the top of the drive the command was run on
(`nv.home` — or the folder itself when run inside one of that name; **Change…** picks another, remembered in
`nebraska/folder`). One window at a time.

**Reading a gallery — by what the page is, never by one site's markup** (`read_page`; every reader was checked
against a real public page of its kind):

| Kind of site | How its photos are found |
|---|---|
| huskers.com and the school sites on the same platform (Stanford, Northwestern, Penn State, Iowa, Missouri, Texas A&M…) | The page's data names its gallery (`website-api/galleries/<slug>/images`); that address on the same site returns the photos 24 to a page with `caption`, and each photo's `url` is a resizer address whose last part is the base64 of **the original's address** (`imgproxy_source`). A recap with a slider has its photos in `__NUXT_DATA__` (`revive` → `embedded_photos`, the article's content blocks only — the same data holds every sport's banner). |
| Hail Varsity (WordPress) | schema.org `ImageGallery` in the page: `contentUrl` + `caption` per photo (`ld_photos`). |
| The newspapers (BLOX: Daily Nebraskan, World-Herald, Journal Star, student papers) and Sports Illustrated | One `<figure>` per photo with its `<figcaption>` (`figure_photos`). Where three or more figures have captions, the ones without are related-story tiles and are left out (a World-Herald page had 53 photos and 30 tiles). |
| The university archive (ucommphotos.unl.edu) | A tag page lists its photos; a single photo's page stands for its set, found by walking the archive's Volleyball listing for files shot the same day (the archive names files `YYMMDD_…` — `shoot_day`). Each photo's own page gives the file and the full caption (the grid's `alt` is cut off). |
| Sidearm school sites (Creighton, Ohio State, Michigan, Minnesota…) and anything else built by script or refusing a plain request | Read in the window's browser (below): what the page shows plus the data it was sent (`answer_photos`: any record with a picture's address, the caption beside it; fewer than three in one answer is page furniture). |

`read_page` takes the first way that finds a gallery's worth (three or more), else the one that found most.

**Highest resolution** (`Bag`, `bare`, `Run.fetch`). Every address a photo is offered at is kept under one identity.
Tried first: the original the address itself points to — the resizer's source, an upload path with its transform
segments dropped, a Drupal style's file, WordPress's `-300x200` suffix or a `?resize=`/`?width=` query left off —
then the widest size the page lists. What comes back is opened and measured (`measure`, Pillow `verify`); if the
"original" is narrower than a size the page listed, that one is fetched too and the larger kept. Pictures under
420 px on their long side are thumbnails and are left out (and remembered, so they aren't asked for again).
**Nothing is re-encoded** — on huskers.com the resizer's 1980-px copy has its metadata stripped, while the
original it names is the photographer's file with camera, capture time and caption inside, so the original is
both the largest and the only one with its EXIF.

**Dates and captions** — keep, else fill in. `keep_caption`: a caption the file carries (IPTC Caption-Abstract,
EXIF ImageDescription, XMP description) is left alone; otherwise the gallery's caption for that photo is written
to those tags (ExifTool, `-E` so line breaks survive; IPTC only for JPEG/TIFF). Then `simpcity.apply_date`: the
file's own capture date is kept; otherwise the match date from the list (noon), else the gallery's publishing
date, is written; file dates follow. Without ExifTool nothing can be written into a file — the window says so and
only file dates are set.

**Names and the record.** `<date> <event> - <outlet> NNN.ext` (`Gallery.stem`), numbered in gallery order, so the
one folder sorts by match and then by source. `.nebraska-volleyball.json` in the folder maps each photo's identity
to its file and marks galleries read to the end; a rerun fetches only what's new, a gallery with a failed photo
is read again, and `social.place` never overwrites. Saved every 60 s and after each gallery (`.bak` kept).

**Manners.** Requests say who they are (`HEAD`: the app's name, "personal photo downloader") — never a browser's
name. Pages of one site are 2.5 s apart from each request's start, 429/5xx back off (`net_fetch`), photos four at
a time. A site that refuses a plain request (`REFUSED`) is remembered for the run (`Run.walled`) and read in the
browser from then on.

**The browser** (`_Browser` / `_Ask`, the window's right-hand panel — shown only while a site needs it). `page`:
the address loaded in a persistent-profile `QWebEngineView`, scrolled to its end until nothing changes for three
looks, then the rendered page and what `fanfix.HOOK_JS` kept are handed to the same `read_page`. `data`: one
address by the browser's own download (`QWebEnginePage.download`) — photos and gallery data a walled site won't
give a plain request. A site's check ("verify you are human", `CHECK`) is **the person's to answer** in that
panel; the run waits up to four minutes and then reports the gallery as unread. Nothing is answered or skipped in
code.

**Newer than the list** (`newer`, on by default): Nebraska's gallery feeds are asked for volleyball galleries
published after the list's `read` date — the NCAA Tournament, next season — and those are added to the run
(dated by the day in Lincoln they went up).

**Tested.** The readers against saved real pages of each kind (16/16 and 24/24 photos from the site data, 11 from
a recap, 40 from Hail Varsity, 17 and 53 from two newspapers, 60 from SI, the archive's grids and photo page). A
real run of three photos each from huskers.com, Hail Varsity and the archive: originals came down with their own
capture times and captions, a second run fetched nothing. The window end to end against two pretend sites — one
plain (missing date and caption written, own ones kept, a smaller "original" replaced by the widest listed, a
404 photo reported), one that answers only a browser and builds its gallery by script (read and downloaded
through the panel) — plus rerun, Download Selected, tags, the record.

**Not tested / known limits.** No full run was made — only those nine real photos. The Sidearm sites answered
this sandbox with their bot check, so their real gallery data has **not been seen**: that reader is generic and
may need fitting after a first try. On3 answered 403 and the Journal Star 429 to a plain request; they go to the
browser panel, where a check may need answering, and some galleries (subscriber-only pages, the 39 "seen only"
links, photo stores behind a CAPTCHA) may stay unread — they're listed in the window with the reason and
**Open Gallery Page**. Dropping a resize query to get an original is verified for huskers-style sites and the
archive; for the newspapers and SI it's tried and falls back to the widest listed size. A single archive photo
page reaches the rest of its set only through the Volleyball listing and the file-name day.

## 7.4k-2 Nebraska Volleyball: three galleries at once, up to three browsers (Dec 1, 2026)

**Asked for:** "Roughly 240 of the Nebraska Volleyball galleries have been downloaded. Update the Mac app
functionality to download multiple galleries in parallel - opening up up to 3 browsers in parallel if needed - to
speed up downloads."

**The engine** (`nebraska_volleyball.Run.run`): galleries go to a pool of `GALLERIES` (3) workers, started in the
list's order; each still fetches its photos `LANES` (4) at a time. Nothing about how a *site* is asked changed:
`_pace` is per host and shared by every worker, so three galleries from one site wait their turn at its pages
(`PAGE_GAP`) and photos (`PHOTO_GAP`) — the speed comes from different sites side by side and from photos,
captions and dates being done in parallel. What had to be made safe for that: the ExifTool side is a
`simpcity.ExifPool` of one session per worker (a single session made the galleries take turns writing dates and
captions), the archive's listing is walked once under a lock (`archive_lock`), and record saves are one at a time
(`Record.saving` — galleries finishing together otherwise raced on the `.bak` and the write).

**The browsers** (`nebraska_volleyball_window._Slot`): the window now has `BROWSERS` (3) slots, each a
`QWebEngineView` on the shared profile with its own ask, timer and state; asks from the workers queue and go to the
first free slot (`_dispatch`). A slot's view is shown only while it reads a page (an unseen page is a background
tab — slowed timers), stacked in a vertical splitter in the right-hand panel; the note above them says how many are
reading and, when a site shows its check, which needs answering. A browser download goes to the slot whose page
asked for it (`QWebEngineDownloadRequest.page()`), else the slot waiting for one. The status line reads "N of M done
— reading … and 2 more". The page probe no longer throws on a page with no document yet.

Tested offscreen against pretend sites: nine galleries (six plain with slow photos, three that answer only a
browser and build their gallery by script) — all 33 photos, 12 photos in flight at once (one gallery's limit is 4),
three browsers reading at once, the record whole with every photo and gallery, about 8 s instead of the serial ~15;
the earlier window test passes unchanged. Not run against the real sites.

## 7.4k-3 Caitlin Clark photos — the Nebraska engine as collections (Dec 11, 2026)

**Asked for:** "Similar to the Nebraska Volleyball functionality, can you do deep research and locate high-res Iowa
Hawkeyes and Indiana Fever photo galleries that feature Caitlin Clark?"

**The list** — `mac/caitlin_clark_galleries.json`. **Only galleries with confirmed, high-res photos of her** (Dec 11,
asked: "I only want the galleries if they have confirmed high-res photos of Caitlin Clark"; "also check for off the
court photo galleries … but they must be high res"): 410 galleries, 14,548 photos. Each gallery was read photo by photo
with its captions — Gannett's from the page's `ImageObject` data, Iowa's and the opponents' from the gallery store, the
Daily Iowan's from its media library, the rest from the page — and kept only when **captions name her** (`clark`: how
many; `"title"` for a captionless gallery whose own title names her — one gallery) **and her photos measure ≥ 1920 px on
the long side** (`px`: the largest of two of her photos, measured from the start of each file as the downloader would
fetch it). Groups: `iowa` 96 (median 2500 px), `media` 83 (Hawk Central, SI — 4212 px), `fever` 202 (IndyStar, Hawk
Central, AJC, USA Today — 4908 px), `usa` 3, `off` 26 (off the court: media days, the food pantry event, John Deere and
golf outings, the WNBA Draft, the backpack giveaway, the jersey retirement ceremony, the Gatorade shoot, the Dowling
Catholic Hall of Fame, the Pacers guest-photographer night, the signature shoe and its pop-up shop, the Chiefs game with
Taylor Swift — 5536 px). 37 Fever galleries of games she sat out are kept (`sat_out`) because their captions name her.
**Left out**: 210 too small (all of The Gazette, ~1750 px, and the Daily Iowan, 1500 px; Fieldhouse Files' 1000-px
uploads), 73 whose captions never name her (opponents' sites caption their own players), 70 unreadable (On3 refuses
any plain look; a few pages failed), her high-school playing galleries and nine Fever pages about others. To loosen the
size rule, change `HIGH` in the build and rerun it — the measurements are kept per gallery.

**How it was found** (enumerated where a source publishes an index, searched where it doesn't):

| Source | How |
|---|---|
| hawkeyesports.com | Iowa's platform API (`/website-api/articles?filter[type]=gallery&filter[sports.id]=21`, women's basketball): every gallery. **Iowa's gallery posts stop on March 9 2024, site-wide** — the Big Ten final, the NCAA run, the Final Four and the jersey retirement have none of Iowa's own. |
| Opponents on the same platform | The same API on huskers.com, gopsusports.com, nusports.com, purduesports.com, lsusports.net, hokiesports.com (and four more that had none): their women's basketball galleries naming Iowa, Nov 2020 – Apr 2024. |
| Daily Iowan | Its WordPress search API. Its galleries are SNO slideshows: read through the media API (above). |
| The Gazette | Its BLOX search, `f=json`. Its largest file is the `.preview.jpg` (~1760 px); there is no `.image.jpg`. |
| Hawk Central / IndyStar (Gannett) | The sites' own search pages (`/search/?q=…&page=N`), per opponent and event; Gannett's sitemaps list stories only. Originals at `/gcdn/authoring/…` are full size (3395×2263 seen). **Both refuse Python's plain request (402/403) — the run reads them in the window's browser.** |
| Fieldhouse Files (Substack) | Its sitemap. Pictures are Substack resizer addresses naming the original last (`/image/fetch/<transforms>/<encoded original>` — `bare` unwraps it now). |
| On3, SI, AJC, Indianapolis Recorder, opponents' student papers, Dallas Morning News, WNBA.com and others | Web search (three research agents, links taken only as they appeared in results), then fetched and read like the rest. Wire-photo re-hosts (TV-station AP galleries, a news agency's) and stock sites were left out. |

**The engine** (`nebraska_volleyball.Collection`): folder, tag, record, list file, groups and the "newer than the list"
feed are a collection's (Nebraska's own values unchanged — its settings keys stay `nebraska/…`); the window
(`NebraskaVolleyballWindow(…, coll=)`) shows **Also games she didn't play** when a list has `without` galleries and the
feed box only when it has feeds. Menus: File ▸ Download ▸ and a folder's Download ▸ **Download Caitlin Clark
Photos…** (`open_caitlin_clark` → `open_gallery_collection`). Not Her updates the record of the collection the folder is in.

**Tested.** Every gallery's captions and two of her photos' real sizes (above). Real photos through the engine: Iowa's gallery
store (2500×1406, camera capture time and caption), the Daily Iowan (1500×1000 Canon EOS R5 originals with capture
times and captions), Fieldhouse Files (the uploaded 1000-px originals), the Gazette (1763-px previews). Both windows
opened offscreen: Nebraska's unchanged (413 galleries, 7,736 photos named), Clark's five groups. **Not run as a whole**;
Hawk Central and IndyStar galleries go through the window's browser (they refuse the engine's request) and that path
was not exercised against them. **Dec 11:** they refuse with **HTTP 402**, which `REFUSED` didn't list — so every
IndyStar gallery failed "couldn't be read — HTTP 402" instead of going to the browser; 402 is in it now. 2024–25 IndyStar coverage is what its search returns — some games may have no gallery
listed.

### 7.4l Threads profiles in Photo Browser for Mac — `mac/threads.py`, `mac/threads_downloader.py` (Dec 4, 2026)

**Asked for:** "add the ability to download all photos/videos from a Threads profile as well."

Mac only (the iPhone app has no Threads downloader). Right-click a folder ▸ Download ▸ **Download Threads
Profile…** (File ▸ Download ▸ too; on a folder that already holds one it reads "Get New Threads Posts from
@handle…"). **Never run against Threads** — written from what is publicly known of its data and tested on a
pretend site; expect a round of fitting (Save Page Report… is there for it).

**How it reads a profile — the Depop / Fanfix way, not the Instagram API way.** Nothing here asks Threads
anything. The window holds a real browser with its own lasting profile ("threads"); the person signs in there
(Threads shows only a profile's first posts to someone signed out). `fanfix.HOOK_JS` is put into every page and
keeps a copy of each data answer the page itself receives — the data written into the page
(`<script type="application/json">`) and the answers to its own requests as it's scrolled (Meta's `for (;;);`
guard and several-documents-in-one answers are `fanfix.documents`' business). `threads.Reader.read_text` looks
through those for **things shaped like a post**, wherever they are and whatever address they came from. A Threads
post is an Instagram media object — `code`, `pk`, `taken_at`, `user.username`, `caption.text`,
`image_versions2.candidates`, `video_versions`, `carousel_media`, `text_post_app_info.share_info` — so
`instagram.media` picks the best of each (largest photo; best video, DASH halves when better). **What a post is
comes from what it holds, not its type number**: `carousel_media` → several, `video_versions` → a video, picture
candidates → a photo, none → words only, nothing to download.

**Only the profile's own posts.** A profile's pages load other people's posts too (the post a reply answers, a
quoted post, suggestions). A post is taken when its own `user` is the profile's — by name, else by number (learnt
from its posts, kept in the record); a post that names no one is taken only on the profile's own listings (main,
Media), never among replies. `posts_in` stops at the outermost post, so a quoted or passed-on post inside another
is never a find of its own. **Reposts** are off unless ticked: then the profile's (empty) repost gives the post it
passed on (`share_info.reposted_post`), or the Reposts tab's own listing does, into `Reposts/` inside the profile's
folder under the original poster's name.

**The run** (`ThreadsWindow`, a timer every 1.5 s — one scroll step per tick, `fanfix.SCROLL_JS`, the pace the
Instagram page visits use):
1. the profile's main page is opened and left to settle; its **tab links are read from the page**
   (`STATE_JS` → `tabs_shown`: anything of the form `/@handle/word`), not assumed. No links at all → the usual
   addresses for Media and Replies are tried and dropped quietly if the page doesn't stay on them (`guessed`);
2. tabs in the order **Media → Threads → Replies (→ Reposts)**. Media first because it holds only posts with
   pictures — the fewest pages for the most files;
3. a tab ends when it stops giving: `IDLE_TICKS` (8) steps in which the scroll didn't move, the scrolled part grew
   no taller, and no post not met before arrived (`Reader.every` — anyone's, words-only too, so a long run of text
   posts isn't mistaken for the end, and a page's own polling isn't mistaken for news);
4. or **earlier, at posts already known**: `SEEN_RUN` (30) posts with pictures in a row that were downloaded
   before or met in an earlier tab (`Reader.begin_tab` / `enough`). Allowed on every tab of a later run; on a
   first run only after some tab has been read to its very end (so on a first run Media is read whole, and
   Threads then stops as soon as it shows nothing Media didn't). "Go through the whole profile again" turns it
   off;
5. downloads run alongside (4 lanes, `social.settle` — the Instagram path: WebP/HEIC → the JPEG its name says,
   date / caption / poster / "Threads" keyword by ExifTool, file dates, never over a file that's there).

Answers are parsed on one reading thread (`reads`, a pool of 1 — the `Reader` isn't shared), never on the
window's; `begin_tab` is only called when no parse is in flight.

**Things the page may do, and what the window does**: a check or `/login` → says so and waits (never answers
it); the page leaves Threads altogether (signing in "with Instagram" does) → waits, reloads nothing; back on
Threads but not on the tab (the home feed after a sign-in) → the tab is opened again, three times at most; while
it's elsewhere, answers are read by the strictest rule (only posts naming the profile as poster). A tab that ends
while the page shows a sign-in link is logged once and the profile is **not** marked gone through.

**Files and the record.** `<folder>/Threads/<handle>/<code>.jpg`, `<code>_1.jpg`, `_2.mp4`… — numbered by place in
the post whichever kinds are ticked, so a name always means the same picture. Not `<folder>/<handle>`: that's
where the same person's Instagram posts are, under look-alike names. `.threads.json` (`social.Record`,
`photobrowser-threads`): `handle`, `user_id`, `downloaded` (post keys), `walked` (when the profile was last gone
through to the end — what lets later runs stop early). **A post goes into the record only when every one of its
files is in** (`left`), so a carousel cut short is finished next time; a file deleted on purpose isn't fetched
again. `walked` isn't set after a stop, a sign-in wall, a tab that wouldn't open, or a failed file other than a
404/410. Tagged "threads" (+ "upscaled"); saved every 60 s.

**Requests for files** say what they are (`threads.HEAD`: the app's name — never a browser's) and carry no
cookie; a file the picture server won't give to that is downloaded by the window's own browser
(`fx._Job` / `page().download`, as Depop does) and from then on all are.

**Save Page Report…** writes `threads-page-report-<time>.json` to the logs folder: for each answer the page
loaded, where it came from (host + path, no query), and the **layout** of its posts (`threads.shape`: keys, kinds
of value, lengths — never a value, so no words, addresses or tokens from the signed-in page). That file is what
to send when a profile comes up empty.

Tested: `t_core` (73 checks — handles, tabs, media by shape, ownership, replies / quotes / reposts, odd shapes,
"enough", names, the record, the report holding no values) and the window offscreen against a pretend Threads
(tabs as links, first posts in a data blob, the rest by `for (;;);`-guarded and plain answers on scroll, a
polling request, one photo only a browser gets): 76 files from 56 posts, nothing of anyone else's; a later run
takes the 2 new posts in 10 data requests instead of 14+; whole-again re-reads everything and re-fetches nothing;
reposts; signed out then signed in (landing on the home feed once); stop part-way then again; photos only.

**Not known until it meets the real site:** whether the posts really arrive in these shapes on today's Threads;
whether the tabs are plain links at `/@handle/media`, `/replies`, `/reposts`; what the signed-out wall looks like
(the rule is only "a link to /login is on the page"); how fast Threads tolerates being scrolled; whether the
picture server serves a client that names itself (the browser fallback is there if not). Meta's terms don't allow
automated collecting — this reads only what the person's own signed-in browser is shown, at a person's pace.

### 7.4i Google Drive in Photo Browser for Mac — `mac/gdrive.py`, `mac/gdrive_window.py` (Nov 20, 2026)

**Asked for:** "similar to the iOS app, add a Google Drive downloader… one or more files or complete folders… It
should retain all exif data and dates." Right-click a folder ▸ Download ▸ Download from Google Drive… (menu bar:
Download ▸).

**Not the iPhone's way, on purpose.** The iPhone (`GoogleDriveBrowserView`) shows drive.google.com in a `WKWebView`
with Safari's User-Agent and downloads with that session's cookies. The Mac does **not** sign in to Google in an
embedded browser or present itself as another browser: Google refuses sign-in in embedded views, and getting past
that would mean disguising the client. Instead it's Google's documented route for desktop apps — **OAuth 2.0 in the
Mac's own browser** (loopback `http://127.0.0.1:<port>` + PKCE S256, `Auth.sign_in`), scope **`drive.readonly`**,
then the **Drive API v3**. The cost is a one-time setup: the person makes their own Google Cloud OAuth client
("Desktop app") and pastes its ID and secret (`SETUP_STEPS`, shown by Set Up…). No client is shipped in the repo —
a shared one would need Google's verification for a restricted scope. Don't "simplify" this back to cookies.

- **Three levels** (`gdrive.py` header): signed in (everything the account sees); an **API key** only (items shared
  "anyone with the link", folders included); **nothing** (one public *file* by Drive's public download address —
  `public_item` / `public_download`, the confirm page followed once; no folder listing, date only if the answer has
  `Last-Modified`).
- **Secrets**: client secret and refresh token in the Keychain (`app_identity.keychain_services("Google Drive")`,
  accounts `client-secret` / `refresh-token`); a 0600 file off the Mac. Settings (`gdrive.json` in
  `app_identity.support()`) hold only the client id, API key and the account's address. Sign Out revokes the token.
- **"Access blocked: <project> has not completed the Google verification process — Error 403: access_denied"**
  (met on the first real sign-in, Nov 20): the address signing in isn't in the project's **Test users** — the
  owner's isn't either until added (Audience ▸ Test users). Google shows it in the browser and **sends nothing
  back to the loopback listener**, so the app can't detect it: the window shows `BLOCKED_HELP` and an "Open Test
  Users Page" button (`AUDIENCE`) while a sign-in is waiting and after one that was cancelled or timed out
  (`unfinished`), and the setup steps say it in capitals. After the address is added, Google's "hasn't verified
  this app" warning (Continue) is the expected page.
- **A project left in "Testing" loses its refresh token after 7 days** — `invalid_grant` becomes `NeedsSignIn`
  with those words; the window shows signed out and says why.
- **Planning** (`Client.plan`): folders walked to the bottom (`files.list`, 1000 a page, `supportsAllDrives`),
  the tree rebuilt under the destination; Google's own documents counted and left (`Item.is_doc` — no bytes to
  fetch, and exporting would be a conversion, not the file); a shortcut followed to its target (`_through`), a
  shortcut loop walked once (`seen`); names through `net_fetch.safe_name`; two Drive files of one name in one
  folder both come ("name", "name 2"). **Already here** = same size and (same date, or same MD5) — and the
  numbered names an earlier run gave are checked too (`here_as`, each file on the drive answering for one Drive
  file), so a second run of a folder with same-named files downloads nothing.
- **Downloading** (`Client.download`): `files/{id}?alt=media` — **Drive's bytes, never re-encoded, so EXIF / GPS /
  profiles are whatever was uploaded** — through `net_fetch.fetch_to_file(…, any_kind=True)` (new flag: a Drive
  holds text and HTML files too, so the "this is a web page" refusal is off; what arrived is checked against
  Drive's **size and MD5** instead), then `net_fetch.put` (whole or absent, never over something). 403 rate limits
  are retried with backoff; other refusals are put in words (`explain`, `REASONS`: flagged as abuse, download
  quota, not shared…). Four at a time (`LANES`).
- **Dates** (`put_dates` → `clone_drive.set_dates`, one `setattrlist`): modified = Drive's `modifiedTime` (the
  file's own mtime as uploaded), created = min(`createdTime`, `modifiedTime`) — a 2019 photo uploaded in 2023 isn't
  born in 2023. Folders are dated last (`date_folders`), deepest first, after their contents are in.
- **Window** (`gdrive_window.py`): a lazily read, tickable tree (a ticked folder stands for everything in it —
  `picked()` doesn't descend into one); links added on top and kept across place changes; listing, sign-in and the
  run on worker threads, handed back through `_Bridge`; an answer for an older listing is dropped (`serial`);
  `running` set during a run (Quit asks); result as a toast in the main window with Show. No tag is added.
- **Tests** (scratchpad, against a stand-in Google — OAuth, Drive API, public address): the engine (sign-in round
  trip with PKCE, paging, places, whole-folder plan, bytes + EXIF identical, dates, skip / "name 2", checksum
  mismatch refused, rate-limit retry, token refresh, expired sign-in, key-only, no-setup public file with confirm
  page, revoke) and the window offscreen. **Never run against Google** — the consent page, real quotas and the
  console's current wording are unverified.

### 7.4g Depop shops in Photo Browser for Mac — `mac/depop.py`, `mac/depop_downloader.py` (Nov 16, 2026)

"Add the ability to download photos from Depop stores. The user should be able to select one or more photos, and
then it downloads the highest quality version of that. The user is also given the option to upscale all of the
photos." Mac only (it needs a real browser; the iPhone has no Depop screen). Right-click a folder ▸ **Download ▸
Download from Depop…** (the menu bar's Download menu too; "Get More from <shop> on Depop…" on a folder a shop
was downloaded into).

- **The window**: the shop's own page in a browser on the left (a lasting profile, "depop"); every photo found,
  as a grid of tiles, on the right. Type a shop's name / paste its link (a listing's link opens its seller's
  shop), or browse to a shop in the page — the URL names the shop. Click / ⌘-click / ⇧-click / drag tiles,
  double-click = the whole listing, Select All. **Download N Photos** fetches the ones picked.
- **Reading a shop asks Depop nothing itself.** `fanfix.HOOK_JS` (the watcher written for Fanfix) is injected at
  document creation and keeps every data answer the page receives; `depop.Shop.read_text` looks through them for
  *anything shaped like a listing* — a dict with a `slug` and pictures — instead of expecting one answer from
  one address. Depop's private web API has changed version more than once; this doesn't care which is live. The
  page's picture tags are read too (`DOM_JS` → `read_shown`: an `<img>` inside a link to `/products/<slug>/`).
  **Load Whole Shop** scrolls the page so the site loads the rest itself. With "Get each listing's other photos
  too" ticked, the page `fetch()`es each listing's own page — one every `PAGE_GAP` (1.6 s), once — and its data
  (or, failing that, its picture tags up to the first other listing) fills in what the tile didn't show.
- **Whose listing**: a slug starts with its seller's name, so "likes", "similar items" and other sellers'
  listings are left out (`Shop._ours`); `…/U<n>.jpg` (a seller's own picture) is never a listing photo.
- **The highest quality version** (`depop.fetch_best`): a photo lives at `…/<photo>/P<n>.jpg`; the data names
  some versions by width. P0 is fetched and **measured**; the widest named version is fetched only if it claims
  more width than P0 turned out to have; whichever has more pixels is kept. No P0 → P8 → whatever was seen.
  Usually one request per photo. The log says which version each file is.
- **Upscale every photo 2×** (remembered): `social.settle` with `Options(photos_2x=True, ai=…)` — Real-ESRGAN
  through the engine AI Upscale uses (`ai_upscale.find_engine`) when there is one, else Lanczos + a light
  sharpen; one at a time (`heavy`). Upscaled files get the "upscaled" tag as well as "depop".
- **Where**: `<folder>/Depop/<shop>/<listing slug>_<n>.jpg` (the folder itself when it's already that shop's);
  the listing's words and date into the file (ExifTool) and on its dates; `.depop.json` (`social.Record`,
  `photobrowser-depop`) keeps the shop and the photos in, so they're ticked in the grid and never fetched twice.
- **Pictures** come by plain request (`net_fetch`, no cookies); if the picture server turns that away, the same
  address is downloaded by the window's Chromium (`fanfix_downloader._Job` / `_on_download`, reused) and from
  then on everything is.
- Depop's terms forbid scraping. This is a person looking through a shop in a browser and saving the photos they
  pick: nothing is asked that the page doesn't ask, bot checks are answered by the person in the page, listing
  pages are read slowly, and only public listing photos are taken.

Tested against a stand-in shop (`PHOTO_BROWSER_DEPOP_TEST` points the module at it — inline data, scrolled data
requests, listing pages, a photo with no P0, one whose P0 is the smaller, a guarded picture host): 27 of 27
photos found in order, six picked and saved at the right sizes, with and without upscaling. **Not run against
depop.com** — its real pages may hold listings in a shape this doesn't recognise; the picture tags are the
fallback, and the window says "nothing found yet" rather than guessing.

### 7.4f Fanfix in Photo Browser for Mac — `mac/fanfix.py`, `mac/fanfix_downloader.py` (Nov 7, 2026; reworked the same day)

The person's own purchased content from Fanfix creators (subscriptions, bought posts and messages), for a
personal archive. Mac only (no iPhone twin yet); `.fanfix.json` uses `social.Record`'s shape so one could
share it later.

**Why the rework.** The first version "didn't work" on the real site. Three things it did could each fail there,
and none showed up on its friendly mock: (1) it downloaded files with Python's `urllib` and copied cookies — but
Fanfix sits behind Cloudflare, whose clearance is bound to the browser, so a request outside it gets the 403 "Just
a moment…" page (and a 200 HTML page over 512 bytes would even have been kept as a ".jpg"); (2) it kept only
`application/json` answers — but app.fanfix.io is a Next.js App Router site (its robots.txt lists
`/*/opengraph-image`), which draws pages from React Server Components streams (`text/x-component`) and inline
`self.__next_f.push([1,"…"])` scripts, none of which was read; (3) it treated `isPurchased: false` as locked —
which every subscription post says — and opened creators at `/<handle>` instead of `/@<handle>`. The person
pointed at **fanripper** (github.com/SatyamHitman/fanripper) as a downloader that works: that repo holds only docs
and a proprietary licence that forbids reverse-engineering "by a human or an automated/AI system", so its code
was not unpacked or read. What its docs describe was taken as the model instead: it **works through the browser
the person is already logged into** — save what's shown, crawl what the account can open, download in that
browser. From this sandbox Fanfix's own servers couldn't be studied either (the login page is a Cloudflare
challenge; probing its back ends was refused), so the rework is built to work without knowing Fanfix's shapes.

**Everything through the browser.**
- *What's there* (`HOOK_JS`, a `QWebEngineScript` at `DocumentCreation` in the main world of the persistent
  "fanfix" profile): wraps `fetch`/`XMLHttpRequest` and keeps every **data** answer — JSON, `text/x-component`,
  `text/plain`, or anything starting like JSON/an RSC row; pictures, video, scripts, styles and HTML are never
  copied — plus the page's inline data (`inline()`: `__NEXT_DATA__`/JSON scripts, and every `__next_f.push([1,…])`
  chunk joined; re-run at each drain, since a streamed page keeps adding scripts; each script read once).
  `documents()` turns an answer into JSON values: whole, else every value starting a line or an RSC row
  (`4:[…]`, `1:I[…]`, `2:HL[…]`; `T…` text rows skipped) via `raw_decode`; XSSI guards dropped; Firestore typed
  values made plain (`plain()`: `{"stringValue"}`→str, `mapValue`/`arrayValue`, documents → fields + id +
  createTime) — the DuckDuckGo tracker data lists a `fan-fix` Cloud Functions host, so Firebase is plausible.
- *What's shown* (`DOM_JS`, every scroll step): full-size `<img>` (largest `srcset` entry; ≥ 320 px; not wider
  than 2.5:1; not in `header`/`nav`/`footer`; no avatar/banner/cover/logo words; blur on it or an ancestor noted)
  and `<video>` with a real address (`blob:` ones only counted), each with its card's `/@creator` link and
  `<time datetime>`. Kept by address in the window; at the end `from_page` takes what the data didn't name —
  `Haul.knows`: the address without its query, or the **last id-like path segment** (UUID / long hex / long
  digits / 20+ chars), so another size of a known picture isn't saved twice. A server-drawn page with no data
  at all (a Gallery) is saved this way, sorted by each card's creator.
- *The files* (`_browser_fetch` → `_begin_download`): a worker thread asks the GUI thread (the existing signal
  bridge) to call `QWebEnginePage.download(url, name)`; the profile's `downloadRequested` (`_on_download`, one
  module-level handler; jobs matched by encoded URL, then by URL without query) sets the temp folder and name and
  accepts; `isFinishedChanged` completes the job. The worker gives up after 40 s unstarted / 120 s without bytes,
  or on Stop/close. 404 and 403 end at once ("The server does not have the requested data" / "Access forbidden
  by the server"). Only if the browser fails is the old plain request tried. Every download is sniffed
  (`sniff`): a web page is refused ("the server sent a web page…"), a playlist is read as a stream.
  Four lanes (paced like a person).

**Locked or open** (`_access`): `isPurchased`/`isUnlocked`/`hasAccess`/`canView`… true → open, and it **beats**
`isLocked: true` (a bought pay-per-view stays "locked" on many sites); `isLocked`/`blurred`/`paywalled` true or
`hasAccess`/`canView` false → locked; "not purchased" counts only with a price > 0. A child's word beats its
post's. Only-a-teaser addresses (blur/preview/teaser/lqip) still count as locked.

**Addresses**: media extension as before, or — in a dict whose type/mime says image/video — any http(s) string
under a url/src/file/playback-like key (Cloudflare Images, signed storage links); `/_next/image?url=` and
`/cdn-cgi/image/<opts>/<url>` unwrapped. A video named with only its poster is counted ("came with no address —
play one and press Download again"), less the videos the page harvest supplied. Dates also from `{seconds:…}`
and nanosecond ISO strings.

**DRM, never worked round**: playlists as before (`drm_in`); and now an MP4 that comes down encrypted —
`mp4_protected` walks `moov`→`trak`→…→`stsd` for `encv`/`enca`/`encs`/`enct` sample entries and `pssh` boxes
(a structured walk, not a byte search: four random bytes in sample tables would false-positive) → deleted,
"protected by DRM — not downloaded".

**Window**: Creator field (Return opens it) + Open Creator (`/@handle`), **Home Feed** (`/home`), **Purchases**
(`/gallery` — robots.txt confirms both routes), **Messages**; Download reloads the page and scrolls it as before
(drain → harvest → scroll per 1.2 s tick). A Cloudflare check on the page ("Just a moment…" title) is waited for
up to 3 min without counting as the end; landing on `/login` stops with "log in first". Off a creator page the
creator comes from the posts/cards (the field only if typed). "Save Troubleshooting File" is always on after a
run: counts by answer kind, every item found (key, address, creator, date, from-page), every failure with its
reason, what the page showed, the log, and the answers.

**Tested** against a hard local mock (`/@jane` as a Next.js page: inline RSC split across two pushes, an RSC
fetch, a Firestore `runQuery` XHR; files only for requests carrying `Sec-Fetch-Dest` + the HttpOnly session
cookie, else a 403 "Just a moment…" page; a WebP behind `.jpg`; a bought PPV `isLocked`+`isPurchased`; an unbought
one; a video whose address only the player builds; an extension-less image; an `encv` MP4; HLS on an open CDN;
avatar/banner): the committed first version got 1 of 8 (no date, no caption) and a 403; the rework gets **8 of
8, every file through Chromium** (no Python request to the gated hosts), the WebP as a real JPEG, DRM refused, the
locked one left out, second run "nothing new". Home Feed (two creators in one JSON answer) and a server-drawn
Gallery (no data) sort into `kim/` and `jane/`, dated. Stop ends in ~1 s with no threads or jobs left. **Still
untested on real Fanfix** (no account here): if a run misses something, the troubleshooting file shows which
answers came in and what the page showed.

**Nov 8 — what the real site sends** (from the person's troubleshooting file of a real chat; all of this is
now in `fanfix.py`, and `extract` reads it first — the shape-guessing walk only runs on a document with no Fanfix
asset objects in it):
- **Data comes from Next.js server actions**: POSTs to the page's own address with a `Next-Action` header,
  answering `0:{"a":"$@1",…}` + `1:{"ok":true,"data":{"hasMore":…,"messageChannels"|"messages":[…]}}`. A page's
  first data is inline (`self.__next_f`); `?_rsc=` fetches are only prefetched page shells. The hook now records
  each request's method, body (the action's arguments) and action id into the troubleshooting file.
- **Fanfix's media object** (`_is_asset`): `{id, type, mimeType, name, sourceUrl, thumbnailUrl,
  durationInSeconds, removedByModeration, manifests: {fairplay: {url}, widevine: {url}}}`, wrapped as
  `{id, order, showAsset, asset}` in a message's `messageAssets` (posts presumably alike). Messages: `{id, content
  (HTML), senderUserId, unlockPriceInCents, unlockedAt, createdAt, messageAssets, parent}`; the chat's props
  `{channelId, viewerUserId, partnerUsername, partnerAvatarUrl, … initialMessages, initialHasMoreOlder}`.
- `_take_asset`: a **free** message's photo has its original in `sourceUrl` (`…_original.heic` / `_original.jpg`,
  often WebP behind .jpg) — taken, named by the asset id, dated from the message, captioned with its text (HTML
  stripped, `clean_text`), creator = `partnerUsername`. A **bought pay-per-view** (`unlockedAt` set) delivers *every*
  asset — photos too — with an empty `sourceUrl` and only FairPlay/Widevine manifests: **DRM-protected, counted
  (`Haul.drm`) and never downloaded** (fanripper decrypts these; Photo Browser for Mac doesn't and won't). **Not bought**
  (`unlockPriceInCents` > 0, `unlockedAt` null): `showAsset: false` + `…_blurred.jpg` → locked. Left out too:
  `removedByModeration`, the account's own uploads (`senderUserId == viewerUserId`), audio.
- **Why it saved avatars "over and over"**: the old walk took each Messages-list chat (`{id, name, imageUrl,
  ownerId, lastMessage}`) as a photo — its avatar, named by the chat id — and the same avatar again elsewhere under
  a URL hash; and it took the chat's props (`partnerAvatarUrl`) for one avatar and never looked inside, where all
  31 messages were. Now: `static.fanfix.io/Public/<user>/…` is people's own pictures (`is_profile_picture`),
  `…_thumbnail` / `_blurred` / `_preview` names are never content (`not_content`), a dict holding a list of objects
  is never one photo (`_container`), a chat-list entry's `imageUrl` and anything inside a link to `/@someone` are
  avatars, and inside React element props the guessing walk only takes objects with an id or media type
  (`_Ctx.element`). `tokens` matches pictures by the last UUID in the path, so a thumbnail and its original are one.
  Checked on the real file: 4 free originals found, 7 DRM, 6 locked, 0 of 44 profile pictures, all 9 of the old
  version's downloads recognised as avatars.
- **Chats are read upward** (`scroll_js(-1)` on `/messages/<id>`): older messages load when the chat reaches its
  top (`initialHasMoreOlder` / a non-empty `messages` page's `hasMore` → `Haul.older`; once false, 2 quiet steps end
  the chat). **Messages ▸ Download** (`chats_page`) reads the list (`messageChannels` → `Haul.channels`) and then
  each chat in turn (`_page_done` → `_open_page`), every chat into its creator's folder; the page harvest runs per
  page with that page's creator.
- **Cleanup** (`_offer_cleanup`): files in the right-clicked folder or its record-holding subfolders that the
  Fanfix record lists as downloaded *and* whose name is a chat id or an avatar's URL hash seen in the run
  (`Haul.avatar_keys`) are offered for the Trash (Qt's `QFile.moveToTrash`) after a question listing them — plus a
  folder left with nothing else; tags forgotten. Nothing else is touched.
- Tested on the real troubleshooting file and on a chat mock shaped like it (3 pages of history behind a
  server action, free / bought-DRM / locked / own / moderated / voice assets, two chats): every free photo and
  video of both chats, dated, all through Chromium; both older pages requested; DRM 3, locked 2; the old avatars
  (and a folder made for one) trashed after the question, the person's own file left alone.

### 7.4d SimpCity threads — `SimpCityService.swift` / `SimpCityRecord.swift` / `SimpCityHosts.swift` / `SimpCityImportView.swift`, `mac/simpcity.py` / `mac/filehosts.py` / `mac/simpcity_downloader.py` (Oct 28, 2026)
"Download from SimpCity…" on a person's folder (iPhone: the download menu; Photo Browser for Mac: right-click a
folder, or the empty area of one): paste a `simpcity.cr/threads/…` address; every page is read, each
goonbox.cr image is saved full-size and — with **Download videos** on — each turbo.cr video and every
video the posts link on pixeldrain, gofile, cyberdrop, bunkr, filester and fileditch, into
`<person>/simpcity`, tagged "simpcity". Neither app ever fetches what the other already has, and a video
posted on several hosts is fetched once.
- **One record, on the drive.** `<person>/simpcity/.simpcity.json` (`format: photobrowser-simpcity`):
  `items` (`goonbox:<id>` / `turbo:<id>` → file, post id, post time), `threads` (address → title, last
  page read, when), `failed` (not downloaded yet — retried by the next run even when it doesn't re-read
  that page). Both apps read it before a run and merge it on every save (handled as plain dictionaries,
  so neither drops the other's fields). Files are `<id>.<ext>`, so a file already in the folder counts as
  done even if the record lost it; one deleted from the folder stays deleted. "Get New" starts at the
  last page read ("Read every page again" for all).
- **Real browser, by necessity.** simpcity.cr sits behind DDoS-Guard and shows thread content only to
  logged-in members (logged out, a thread is the login page); goonbox.cr is behind Cloudflare; the
  bunkr-family file servers turn away non-browser clients (§7.1). So pages are read in WebKit (iPhone)
  / Qt WebEngine (Mac) with a persistent cookie store, in a view the person can see: they log in once and
  answer any "you're human?" check there. Nothing works around a check — a check a hidden page meets is
  shown to the person (iPhone: only while the SimpCity screen is open; with it closed, the run stops
  with the record saved and says so). Files are fetched by the browser too (`WKDownload`; Chromium's
  `page.download`, with a plain-request fallback that carries the browser's cookies and UA).
- **Reading a page** (`EXTRACT_POSTS_JS`, kept byte-identical in Swift — a test checks): XenForo
  `article.message` posts, the post time from `time[data-time]` (else `datetime`, whose `-0400` offset
  Safari can't parse without a colon), links/`data-url`/`img`/iframes inside `.message-userContent`,
  skipping quotes and signatures, unwrapping `/redirect/?to=<base64>`; the last page from the page nav.
  A read only counts once the view is on *that* page (else it can return the page before).
  **Answers travel as JSON text** (`json_call`: `JSON.stringify` inside a try, `{error}` when the script
  throws) — an object handed through Qt's `runJavaScript` can arrive as nothing, which made every read
  time out ("Couldn't read page 1", Oct 28). **A page still loading after 12 s is read as it stands**:
  SimpCity's tracking scripts can keep a page from ever reaching `complete`. Posts are
  `article.message, .message--post, li.message` (the old crawler's proven selector). A "checking your
  browser" page counts only when no forum page (`.p-body`) is under it. A failed read says what the page
  showed (title, address, posts, page, load state — `describe_page`).
- **goonbox → full size**: its viewer is a script app over a JSON API — `GET /api/images/<id>` →
  `image.original_url` (found by the earlier crawler; the post's `img` is a thumbnail with a different
  UUID, so the full file can't be derived). Asked with `fetch` from a goonbox page in the lane, so one
  page load serves every image after it. Fallback: what the page shows once built (download link,
  `og:image`, the largest picture), thumbnails (`.md.`/`.th.`/`/thumbs/`) never taken.
- **turbo**: posts carry `turbo.cr/embed/<id>`; the player is built by script, so the lane page (muted
  autoplay allowed) is nudged to play and the mp4 it loads is taken (`<video>`, or the page's resource
  timing). HLS-only (m3u8) players aren't handled. goonbox albums (`/a/<slug>`) aren't expanded.
- **Downloads: a plain request first, the browser second** (Oct 28). The image server
  (`simp*.cuckcapital.cr`) answers plain requests — the earlier crawler fetched it with `requests`, no
  Referer or login — so `simpcity.fetch` / `SimpCityDownloader.fetch` (20 s to answer, 10 min a file)
  goes first, with the goonbox page as Referer; only a refusal falls back to the browser (Chromium
  `page.download` from the window's page, matched by address as well as name, 20 s to start; WebKit
  `WKDownload` on the iPhone). The first Photo Browser for Mac runs had it the other way round: Chromium's
  download never reported back from a view-less lane page, so every file waited out a 30 s watchdog
  ("pretty slow"), and the fallback then asked the browser profile for its User-Agent **from a worker
  thread** — Qt WebEngine objects belong to the GUI thread, and the call hung (Erin Gilfoy: 809 files,
  nothing in 5 minutes). Everything a worker needs (UA, cookie header) is now read on the GUI thread
  first. A failed download is logged with the address and why (the first three per server), and the
  summary counts failures by server with the last reason. The first three resolved addresses are logged.
  **The image servers need goonbox's Referer** (checked Oct 28): `simp1/simp2/simp6.cuckcapital.cr`
  answer a request without one with 403 `{"success": false, "message": "not allowed"}` — even a signed
  `/panda/…?s=` address — and serve the original (unsigned `original_url`) to one with
  `Referer: https://goonbox.cr/`. The plain request sends it (`simpcity.REFERER`); Chromium's own
  downloads send none, so Photo Browser for Mac's profile has a request interceptor (`_Referer`) that adds it for
  those hosts. A browser download that comes back **interrupted** can stay "resumable" and never count
  as finished — with only a "never started" watchdog that hung the run (Erin Gilfoy, second try) — so an
  interruption or cancel now ends it, and a started download has a limit too (2 min a photo, 15 a video).
  HTTPS for the plain request falls back to the Mac's `/etc/ssl/cert.pem` when Python has no
  certificates of its own (`ssl_context`).
  **Nothing may wait forever, and the log says what's happening** (third Erin Gilfoy try: files resolved,
  0% for minutes, nothing logged — the lanes were most likely queued behind a kept-open ExifTool that
  never answered, the one piece only tested against a stand-in). `ExifSession` now reads with `select`
  and a 30 s limit (`TIMEOUT`); a silent ExifTool is killed and the call made with a one-off ExifTool,
  and after two failures the run stays one-at-a-time (said once in the log). Every saved file gets a log
  line (name, size, which date, upscaled); a worker step still running after 60 s logs "still working
  on …" with what it is; the progress bar ("N of M") sits beside the status line.
- **Reading long threads without tripping SimpCity's rate limit** (Oct 28: a 60-page thread read back to
  back got "too many requests"). Pages are read `PAGE_GAP` (2 s) apart plus up to 1 s of jitter.
  `EXTRACT_POSTS_JS` reports `limited` — the navigation's HTTP status is 429
  (`performance` navigation timing `responseStatus`; Chromium only), or the page says "too many
  requests / rate limited / error 1015 / slow down / must wait at least" with no posts on it (a post
  that merely mentions a rate limit doesn't count; a DDoS-Guard check is still a check for the person).
  A limited page is waited out (`LIMIT_WAITS` 30/60/120/240/300 s) and read again, and the gap doubles
  for the rest of the run (to `MAX_GAP`, 12 s). When the waits run out — or a page won't load, or Stop —
  the read is **cut short but kept**: what pages first…N hold is downloaded, and a read from page 1
  records `threads[…].resume = N` so the next run carries on from page N (`full_read` / `fullRead`
  covers misdated entries, the host-link re-read and a resumed read alike); `hosts` and the misdated
  clean-up (`redate(read_all)`) only count a read that got to the end. Files found before a Stop are
  kept in `failed` for the next run (they used to be dropped with the pages they came from). Nothing
  read at all → "SimpCity says too many requests — wait a few minutes".
- **Lanes** (Mac 6, iPhone 4), each its own hidden page, so a check shown in the visible view never swaps
  a page under a lane; an answer is only accepted from the lane's own page (`href` contains the id).
  Polls run every 250 ms (80 ms for the goonbox API answer), and the Mac keeps **one ExifTool open for
  the whole run** (`ExifSession`, `-stay_open`) — a fresh process per read/write had cost about a second
  a file.
- **Dates.** A file that carries its own capture date keeps it (the fields the app sorts by:
  EXIF DateTimeOriginal/Digitized/TIFF DateTime; a video's creation date). Otherwise the post's date is
  written into it — iPhone: `CGImageDestinationCopyImageSource` (metadata only, no re-encode; JPEG/PNG/
  HEIC/TIFF — GIF/AVIF get file dates only) and a passthrough remux for video, on the temp copy
  before it goes to the drive; Mac: ExifTool (EXIF dates; QuickTime + `Keys:CreationDate` for video),
  file dates only when ExifTool isn't installed. File dates follow the capture date either way.
  **The post time is `data-timestamp`** (XenForo 2.2+), else the ISO `datetime`, else an all-digits
  `data-time` (older XenForo). The first downloads (Oct 28) read 2.2's `data-time` — a label like
  "12:34 PM" — as a number and wrote 12 s after 1970 (12/31/1969 in US time) into 33 files. Now a time
  before 2000 is no date, an embedded date up to 1970 doesn't count as the file's own, and a record with
  such entries (`misdated`) has the thread read from page 1 again: `fixes` rewrites those files with
  their post's real date where they lie, and `redate` corrects (or, post gone, zeroes) the record.
- **Photos: WebP → JPEG, small → 2×.** A WebP becomes a JPEG (quality 95, transparency on white, EXIF
  and colour profile kept; animated WebP left alone), and a JPEG/PNG/WebP under 250 KB is upscaled 2×
  with Lanczos (Mac: Pillow `LANCZOS`; iPhone: `CILanczosScaleTransform`) and tagged "upscaled" like the
  app's own upscales — on the temp copy, before the date rule (`prepare_image` / `prepareImage`).
  Record entries carry `made: 2` once under these rules; earlier ones still in the folder are brought up
  to them once, beside the new downloads (`fix_file` / `fixFile`: a copy prepared and committed back,
  the tag attribute kept; a WebP's new `.jpg` takes its tags — Photo Browser for Mac `carry`+`forget`, iPhone
  `itemMoved` — and the `.webp` goes).
- **Videos: WebM → MP4 (Mac only, Nov 2, 2026).** `simpcity.prepare_video` → `video_tools.webm_to_mp4`:
  ffmpeg, `-map 0:v:0 -map 0:a:0?`, `scale=trunc(iw/2)*2:trunc(ih/2)*2` (H.264 needs even sizes), libx264
  `veryfast` CRF 18 `yuv420p` (else `h264_videotoolbox -q:v 65`), AAC 192k, `-map_metadata 0`, `+faststart`;
  one conversion at a time (a semaphore — each uses every core). A file named `.webm` that's really an MP4
  (`ftyp`, no EBML header) is just renamed. In `_settle` it runs *after* the size/SHA-256 are taken — the
  record keeps the host's file's, so the same video on another host still matches — and before the date
  rule (ExifTool can write an MP4's QuickTime dates, not a WebM's). Earlier WebMs in the folder (either
  app's) go through `fixes(webm=True)` → `fix_file(webm=True)` (converted from the drive into the temp
  folder, dated, placed as `<stem>.mp4`, the WebM removed, tags `carry`+`forget`); `Record.refile` updates
  the entry keeping its `size`/`sha256`/`via`/`name` (the old `add` dropped them). One that won't convert
  is kept and marked `mp4: "failed"` so it isn't retried every run. No ffmpeg: nothing changes, one log line.
  The iPhone can't do this — AVFoundation has no WebM reader (the app plays WebM through WebKit) — so its
  WebM downloads wait for Photo Browser for Mac's next run on that folder.
- **Videos on file hosts** (Oct 28, `filehosts.py` / `SimpCityHosts.swift`, kept in step — same keys,
  ids and preference order; the page scripts byte-identical). A post's host link is a `Link` (a file or
  a folder: `pixeldrain /u/ /l/`, `gofile /d/`, `cyberdrop /a/ /f/ /e/`, `bunkr(.cr/.ws/.ru/…) /a/ /f/ /v/
  /i/`, `filester(.gg/.me) /d/ /f/`, fileditch `file.php?f=…`, `fileditchstuff` direct links,
  `fileditchvids.st`). Links are **listed before any download** — the lanes take them first — into the
  videos in them (`Remote`: name, and for most hosts the exact size; pixeldrain also the SHA-256);
  photos, archives and anything else in a folder are left alone. Saved as `<host>-<file id>.<ext>`,
  keyed `<host>:<file id>`. How each host is read: pixeldrain's public API (`/api/file/<id>/info`,
  `/api/list/<id>`, file `/api/file/<id>?download`); **gofile only through its own site** (below);
  cyberdrop's album page `/f/<id>` links → `api.<host>/api/
  file/info/<id>` → `auth_url` (asked just before the download — it doesn't last); bunkr's album
  `albumFiles` list (or `/f/` links) / a file page's `data-file-id` → `apidl.bunkr.ru/api/_001_v2`
  (base64 XOR'd with `SECRET_KEY_<ts/3600>`, the maintenance clip refused), also just before the
  download. **filester and fileditch have no public API** (filester's REST API wants an account key;
  fileditchfiles.me is behind Cloudflare), so their pages are read in a lane: `HOST_PAGE_JS` takes the
  video a page plays (muted autoplay), has loaded, or links, and — on a folder — the pages of the files
  in it; a file page showing nothing gets its **Download button pressed** once (`CLICK_DOWNLOAD_JS`,
  never "app"/"premium"/sign-up buttons) and the file it then plays, links, or hands the browser is
  taken by address (Photo Browser for Mac: `downloadRequested` from that lane page, cancelled; iPhone: the lane's
  navigation delegate). A host whose API answers with a check page, or fails, goes the same way (a
  folder's page is listed; a file's page is read at its turn). The browser download of a host file
  carries its page as Referer (Photo Browser for Mac: the interceptor's `by_url`; iPhone: the request) and gofile's
  cookie. A dead link (404 / "not found") is done; a folder that couldn't be listed is tried again next
  run; a failed video's link stays not done and is listed again (a video it no longer holds is done).
- **gofile: the site's own listing, never our own request** (Oct 28, after the first real run: every
  folder answered `401 error-notPremium`, then `429 error-rateLimit`). The website token is made by the
  site's `wt.obf.js` with a secret gofile **rotates server-side**, and its `core/wt.js` says a request
  signed with a retired secret gets the **IP banned on the spot** (the page itself refuses to sign after 6
  hours open). A re-implemented token (the fixed salt `LinkDownloadService` also had — now removed there
  too; its gofile links return a note) is exactly that. So: `CAPTURE_JS` / `captureScript` is injected
  before the page's own scripts (Photo Browser for Mac: a profile `QWebEngineScript` at DocumentCreation, main
  world; iPhone: a `WKUserScript` at document start) and, on gofile only, keeps the answers of the site's
  own `/contents/` calls (`fetch` and XHR; it only reads them — the site still gets its answer, tested in
  Chromium); `HOST_PAGE_JS` turns them into files with name, exact size and id (and reports each call's
  status as `api`). gofile folders get **one lane, one folder at a time, 2 s apart**; a `429`/
  `error-rateLimit` means one 60 s wait and one more try, then gofile is left for the next run; a refusal
  (`401`, `error-notPremium`, …) stops gofile at once (`api_trouble` / `apiTrouble`). Downloads carry the
  site's own `accountToken` cookie (the browser profile's cookie jar). A folder over 100 files only gets
  what the site lists on its first page.
- **pixeldrain's hotlink lock.** pixeldrain marks much-downloaded files `availability:
  file_rate_limited_captcha_required` and answers a plain (or Chromium) download with 403 "hotlinking is
  only supported when either the uploader or the downloader has a paid subscription". Such a file is
  `locked`: it is ranked last when grouping copies and never claims its size, so any other host's copy
  (or turbo, or a browser-read host) is downloaded instead and the pixeldrain one recorded `same_as`. One
  no other host has is never fetched directly; after the lanes finish, each opens **in the visible
  window** (Photo Browser for Mac) / on the SimpCity screen (iPhone, only while it's open — otherwise the run's note
  says to open it), the person presses Download and answers pixeldrain's captcha, and the download that
  starts there is taken as it is (its `cap_response` address works once) — Photo Browser for Mac: the view page's
  `downloadRequested`; iPhone: the page's navigation delegate turns it into a `WKDownload` that
  `SimpCityFileDownload.adopt` saves. Nobody pressing Download within 4 minutes ends the step; that video
  and the rest are kept for the next run (reported as waiting, not failed).
- **Gone means gone**: a 404 page that says "removed by the original uploader / an Admin" (bunkr) is
  reported as deleted, not retried.
- **One video, one copy** (`Dedup`, both apps; thread-safe). The same clip is routinely posted on
  gofile + pixeldrain + bunkr at once. Three checks, all by the bytes as downloaded (the record's `size`
  and `sha256` are taken **before** the date is written into the file, so another host's copy compares
  equal): (1) **sizes up front** — the hosts that say a size (pixeldrain, gofile's listing, cyberdrop, bunkr albums)
  are grouped by exact size (≥ 1 MB; two different videos of one exact size that big don't happen), the
  copy on the preferred host (pixeldrain > gofile > cyberdrop > turbo > filester > fileditch > bunkr) is
  queued and the others **wait on it**: recorded `same_as` it once it's saved, tried in its place if it
  fails (and then the failed one is recorded as the mirror that worked); a size equal to a video
  downloaded before is `same_as` at once; (2) **as a download starts** — the size the server gives
  (`Content-Length`; Chromium's `totalBytes`; on the iPhone a one-byte `Range` request first, headers
  only) is checked the same way, which catches turbo and the browser-read hosts; (3) **once it's in** —
  its SHA-256 against every video kept (pixeldrain's own hash counts too); a match is deleted and recorded
  `same_as`. Videos recorded before sizes were kept seed the check with their file's size (right whenever
  their own date was kept). A host link that answers with a photo/archive is `skipped` ("not a video").
- **Download videos** (Photo Browser for Mac checkbox, `QSettings`; iPhone toggle, `photoBrowser.simpCityVideos`;
  on by default). Off: turbo items are noted in `failed` with `skipped`, host links in `links` with
  `skipped` — so a later run with it on gets them without reading the thread again. A thread read before
  host links were collected (`threads[…].hosts` unset) is read from page 1 once when videos are on; a
  run that reads to the end (from page 1, or on top of such a read) sets it.
- **Record additions** (both apps merge them; the merge is additive like the rest): `links` (link key
  `<host>:<file|folder>:<id>` → url, post, posted, `files` (its videos' keys), `done`, `why`/`gone`/
  `skipped`; done on either side wins), item fields `size`, `sha256`, `via` (the link key), `name`,
  `same_as`, `skipped`. An older app that drops `links` only costs a re-listing.
- **Tags**: iPhone `library.addTag("simpcity", to:)` every 20 files and at the end; Photo Browser for Mac the
  shared tag store (`tag_store().add`) the same way.

**Download failures fixed (Nov 3, 2026).** Every browser fallback for a file-host or turbo video failed
"The file was blocked due to local policy": that's Chromium's `net::ERR_BLOCKED_BY_CLIENT` → `FILE_BLOCKED`,
which the network stack raises when a request's Referer says more than its referrer policy allows — a full
page address (`https://bunkr.cr/v/…`, `https://gofile.io/d/…`) on a cross-site request. goonbox's
`https://goonbox.cr/` (an origin) always passed. The interceptor now gets `simpcity.referer_origin(referer)`;
plain requests keep the full page. Also: a plain download refused as busy (503 — turbo's CDN under load —
429, 502, 504) is asked again after 5/15/40 s (`BUSY_WAITS`) before the browser; a file whose server answers
404 to the plain request and fails in the browser too is recorded `skipped: "gone from its server (HTTP 404)"`
instead of being retried every run (`gone_keys`); the saved cookies are asked for again as a run starts (gofile's
guest-account cookie was missing from plain downloads, which got its page); a host folder page that didn't load
is read once more after 10 s; the ExifTool session allows 60 s an answer and falls back to one-per-file only
after three failures in a row (a success resets the count); bunkr's Referer/Origin are `get.bunkrr.su` (its
download site, as gallery-dl uses — `dl.<domain>` got the file server's 403), on both apps.

**Zips on file hosts (Nov 3, 2026, Mac only).** A post's `pixeldrain.com/u/…` that is a zip (and zips on
cyberdrop and bunkr — the hosts whose APIs/pages say a file's name or type up front; gofile/filester/fileditch go
through the shared page script, which lists videos only and is kept identical to the Swift copy) is a `Remote` with
`archive` (`fh.is_archive`: `.zip` or a zip MIME type). Its `Item` is not a `video` (kept out of `Dedup` size and
hash claims — its contents are checked one by one); the download's content-type check lets a zip through for a
zip item only. In its lane, `_keep_zip` → `_settle_zip` on a worker thread → `sc.unpack`: zipfile, only each
member's base name used (no zip-slip), `__MACOSX`/`._`/dot files skipped, encrypted members (flag bit 0) noted and
left, a member claiming > 400× growth over 50 MB refused, 64 GB total cap, one nested zip level; every extracted
file gets a unique work name (a nested zip unpacks into the same work folder — the first version reused `0.jpg`
and lost a file). Each member: SHA-256 against `Dedup` for videos, `prepare_image`, `prepare_video`, `apply_date`
(post time), `place` as `<host>-<id>-<path with "/"→"_">` (unique within the zip). Recorded with `add_archive`:
`file` empty (so `fixes`, `seed` and the iPhone skip it), `files` the members, `archive: true`; `scores()` gives
every member the post's score. Old links: `LINK_RULES = 2` is written by `note_link`; a done link with no files
and no `rules` (listed when only videos counted) is listed once more. A stop mid-unpack records nothing — the zip
comes again next run. The iPhone still lists videos only (its `Archiver` could unpack, but its downloads run on
`URLSession` into the drive and weren't changed).

**pixhost (Nov 2, 2026).** pixhost.cc (also .to, .org and pixho.st — the API serves all three) is read with plain
requests, no browser. A posted image is its show page `/show/<dir>/<id>_<name>`, usually wrapping its thumbnail
`t<N>.<domain>/thumbs/<dir>/<id>_<name>`; the original is `img<N>.<domain>/images/<dir>/<id>_<name>` on the
same server N (checked live: t80 → img80). Kind `pixhost`, key `pixhost:<id>` (the numeric token), file
`pixhost-<id>.<ext>`; a photo kind (`IMAGE_KINDS` / `imageKinds`), so "Download videos" off doesn't hold it
back and the photo rules (WebP → JPEG, 2× under 250 KB) apply. `collect` keeps one item per image and the
file's address when a thumbnail or file link is in the post (`pixhost_link`), else the show page. Resolving
(`pixhost_resolve` / `pixhostResolve`): the file address is used only when it answers 200 with an `image/*`
type to a request that **refuses redirects** — a wrong server redirects to `pixhost.to/image/removed.png`,
which would otherwise be saved as the photo; else the show page's `<img id="image" class="image-img" src>`,
accepted only as an `/images/` original (a logo, an ad or a thumbnail is never taken); a removed image's show
page is a 404. Galleries (`/gallery/<id>`, collected by `galleries` / `collectGalleries`) are listed before the
downloads: every show link and thumbnail on the page (and its `?page=` links, should a big gallery be split)
becomes an item with the post that linked the gallery; the record keeps them under `galleries` (`files` once
listed, else `why` — retried next run even when its page isn't read again; listed on either side wins a
merge). Checked against gallery-dl's public test image and gallery.

**Reaction scores (Nov 2, 2026).** `EXTRACT_POSTS_JS` (both copies) also reads each post's reactions from
XenForo's reactions bar: the `<bdi>` names shown, plus a bare "You" (the visitor isn't a `<bdi>`), plus
"and N others" (thousands separators stripped); a bar without the link is 0; no bar at all is -1 (not a
reading — left out, so a markup change can't write zeros). This is the *post's* count, not the "Reaction
score" in the member sidebar (that member's lifetime total). `reactions(posts)` keeps only posts holding a
link the downloader takes (a chatty thread's other posts would bloat the record); the record stores them by
post under `reactions` (`{"score", "checked"}`; merge: newer `checked` wins per post), and
`Record.scores()` gives file → score (a `same_as` copy's post counts for the kept file; the highest wins).
Every page read (download runs on both apps) notes the scores it saw. **Get Reaction Scores** (Photo Browser for
Mac's right-click on a person folder or its `simpcity` folder, shown only where a record is —
`simpcity_scores_folder`) opens the window with `scores_only`: `_score_crawl` reads every page of every
thread in the record through the same paced loop as a download (`_pages`, which `_crawl` now uses too),
saves every 20 pages, and keeps a stopped thread's page in QSettings (`scores/<folder>|<thread id>`) to
carry on there. **Sorting:** Photo Browser for Mac's "Reaction Score" sort key (highest first from the menu; unscored
files last) reads `simpcity.folder_scores` (parsed once per record change, re-stat at most every 2 s) and
draws the score on tiles and list rows while it's the sort; a finished run emits `tag_events().scores` and
panes sorted by it re-sort. The iPhone's "Most reactions" (`SortKey.reactionsDesc`, offered in a folder
holding a record) loads `SimpCityScores.scores(for:)` off-main for the files shown (`reactionsVersion`
keys the memo) and shows a 👍 count on tiles while sorting by it.

#### 7.4d-2b "Nothing new" on a new folder's first download (Mac, Dec 22, 2026)

A new folder, a pasted thread, Download → "Nothing new in the thread." The window's browser opens on SimpCity's home
page; `_read` asks it to load page 1 and reads it every 250 ms until it's "page 1, finished" — and the first read
came while the view still held the home page, which is exactly that (no page number = 1, loaded, no posts). A folder
downloaded before opens on its thread, so the read was right by luck. `_read` now accepts a read only when it is of the
thread asked for (`showing`: same thread number — a changed slug or domain still counts) or of somewhere the browser
went *from* where it was (a login page it was sent to keeps working). Checked against each case as a function (home
still shown, the thread, a renamed slug, another thread left over, the login page); not run against SimpCity.

#### 7.4d-3 Videos only, a smallest file size, and videos already in the folder (Mac, Dec 19, 2026)

The window's "Download videos and zips" tick became **Download: Photos, videos and zips / Photos only / Videos
only** (`KINDS`, setting `kinds`; an old `videos=false` reads as Photos only) and a **Smallest file** box (MB,
"Any size" = 0; setting `min_mb`). Mac only at the time — the iPhone had neither, and read what's left out as
"try again"; it has both since §7.4d-4.

- **Nothing left out is lost.** Videos only notes goonbox/pixhost photos in `failed` (`skipped`) — the same
  way Photos only notes videos — and pixhost galleries as unlisted (`note_gallery(…, None, why)`, so
  `galleries_todo` lists them later). **Zips wait too**: they hold photos, and taking only a zip's videos would
  record the zip done with its photos gone — so with photos off a zip isn't fetched and its link stays not
  done (`Planned.later`).
- **Smallest size** applies to every file kept, photos and videos and the files inside a zip. It's checked at
  three points: the host's size up front (`host_items`), the download's first answer (`_checker` →
  `TooSmall`, before a byte is read), and the file once in (`_settle`, for a server that gave no length). A file
  left out is `failed` with `small: <bytes>` (`Record.note_small`): a later run with the same or a larger
  minimum skips it without fetching (`too_small`), a lower one gets it. Zip members under it are dropped and
  the zip recorded done (a zip with nothing big enough is `skipped`). A large minimum still looks at each
  photo once (its size isn't known until its download starts) — the tooltip suggests Videos only with it.
- **Already in the folder** (`simpcity.FolderVideos`): the person folder's videos, every subfolder (hidden
  folders out), the record's own files left to `Dedup`, scanned once a run (sizes only). A download is that
  video when its **exact size** (≥ 1 MB, `Dedup`'s rule) matches — up front or at its first answer — or, once
  in, when its **size is within 1 % and its length within 0.1 s** (`NEAR_SIZE`, `NEAR_LENGTH`; picture size
  equal when both can be read). Lengths are read (`video_shape`: the MP4/MOV boxes via `media_info`, else
  ffprobe) only for videos whose size is near; a video whose length can't be read is never taken as a match.
  Recorded `add_present` (`skipped` + `same_file` + `how` — done, so neither app fetches it again) and logged
  with the file it matched. Videos saved during the run join (`FolderVideos.add`), so two copies in one run
  are compared too. A WebM already converted to MP4 isn't caught (the sizes differ) — that's `Dedup`'s record.

**Dec 20 — the minimum, again; tags from the posts' words; hotlinked pixeldrain.**
- **Files under the minimum got through**: a WebM above it was converted to an MP4 below it. The size is now checked
  once more on the file as it will be saved (after WebP → JPEG and WebM → MP4; `TooSmall(size, "as an MP4")`, zip
  members too), and the box counts megabytes as Finder does (`simpcity.MB` = 1,000,000 — it was 1,048,576).
- **Tags by the posts' words** (the window's Tags line, remembered per person folder — `autotags/<folder>`): each tag
  is also the word or phrase looked for (`tag_words`; whole words, case- and accent-blind — `tags_in`). The Mac
  reads pages with `POSTS_JS` = the shared `EXTRACT_POSTS_JS` (unchanged, still identical to the iPhone's) plus each
  post's `parts` — its text and links in order, quotes and signatures left out, a link's own words as `l`.
  `near_texts`: one group of links (nothing written between them) takes the whole post; with several groups each
  takes the text just before it (a label), a first group with nothing before it the text after it, the last group
  also the caption after it — within `NEAR_CHARS` — and always its link's own words. Carried on `Item.near` /
  `Link.near` / a gallery's `near` (several posts of one file add up; a copy of the same video posted elsewhere adds
  its words too) and put on with the `simpcity` tag at the next save.
- **Get Reaction Scores and Tags…** (was Get Reaction Scores): the window waits for Start so tags can be typed; with
  tags it reads every page from 1 (the scores run's saved place is for scores alone), collects the same words and
  maps them onto the files already downloaded through the record (`downloaded_tags`: a media key's file, a link's
  `files`, a gallery's `files`, a zip's files, `same_as`, `same_file`), then one `add_each`. Tags are only added,
  never taken off. The scores are read and saved as before.
- **Hotlinked pixeldrain files stay the person's to fetch.** Their captcha is pixeldrain asking that a person is
  downloading; it is never answered in code (the same rule as every check page). Each opens in the window; the
  download it starts is caught (`_person`).

**Dec 21 — downloads per site, as fast as each allows** (`simpcity.SiteGates`, `SimpCityWindow._pump`). Reading the
thread's pages is unchanged (paced, one browser — SimpCity limits it). What changed is everything after:
- **Lanes only resolve.** Each of the 8 lanes (a hidden page) works out a file's full-size address and hands it to
  the scheduler (`_enqueue`), then takes the next — it used to wait out the whole download, so a lane on a long
  turbo video held up eight photos behind it. A lane runs ahead only so far: a site's resolved files waiting to
  start are kept to its number at once + 2 (`_ready_room`; some hosts' addresses don't last).
- **Each site its own number at once and its own gap between starts** (`SITE_POLICY`: goonbox 6→12 at 0.12 s, pixhost
  4→8, turbo 4→8, pixeldrain 2→3 at 1 s, gofile 1→2 at 2 s, bunkr / cyberdrop 2→4, filester / fileditch 2→3; others
  2→4), and `ALL_AT_ONCE` (14) over them all. `_pump` starts whatever has room, oldest first, so sites take turns.
- **Learnt as it goes (AIMD + a speed check):** after 3 × its number of good downloads in a row a site gets one more
  — only while its measured speed (bytes a second over 90 s, all its downloads together) rose by a tenth with the
  last one added; when it didn't, that's its ceiling for the run. A "busy" answer (429 / 503 / 502 / 504), even one
  a retry got past (`_download` reports it as met), halves the site's number, lowers its ceiling and pauses it
  10 s (doubling to 120); three other failures in a row take one away. What changes is logged.
- Measured with stand-in sites (120 files in post order — photos, turbo videos, pixeldrain and bunkr — goonbox's
  API at 0.3–0.9 s, videos 4–8 s): **45.9 s before, 27.3 s after**, with fewer at once on the strict hosts. A
  stand-in pixeldrain answering 429 twice was backed off to 1 at a time with a pause, and the run ended clean.
  Not run against the real sites — their real limits are what the starting numbers guess.
- Not done, on purpose: splitting one file into ranges fetched side by side (aria2-style) — it multiplies the
  requests a host sees per file, the surest way into its limits.

**Dec 21 — the SimpCity downloader's leftovers on the Mac.** Every download lands in a temporary folder on the
Mac (`tempfile.mkdtemp(prefix="simpcity-")`) and is copied to the drive when whole; what never got there — a failed or
stopped download's piece (`net_fetch` keeps `<file>.part` to resume; a half video is gigabytes), a Chromium download
cut off, a window closed mid-run (the folder was only deleted when closed *idle*), a quit or a crash — stayed until
macOS cleared it. Now: a run's end (or stop) empties the window's folder (`simpcity.empty_dir`), a window closed
mid-run deletes it when the run stops (`_drop_tmp`, also on quit), and **at every launch** `simpcity.sweep_temp`
deletes leftover `simpcity-…` folders (never one this app has open — `LIVE_TEMP` — nor one written to in the last 10
minutes) and the SimpCity browser's page cache when over 512 MB (`clear_download_leftovers_later`;
`<Caches>/Photo Browser for Mac/QtWebEngine/simpcity` — its login and cookies are in Application Support and kept),
saying how much it freed; its cache is also capped at 256 MB and cleared after each run. **Only SimpCity's**: the
person asked that nothing else be cleaned — not the thumbnails (19 GB on their Mac; capped at 20 GB by
`prune_thumbs`), not the downloaders' records, not the other downloaders' browsers or temporary folders.

**Dec 21 — Get Tags** (the button beside the Tags line; `SimpCityWindow.get_tags` → `_score_crawl` → `_tags_done`):
the thread in the address box (or, with none, every thread in the folder's record) read from page 1 at the usual
pace, its posts' words matched (`near_texts` / `tags_in`) and the files **already downloaded** tagged through the
record (`downloaded_tags`) — nothing is downloaded or fetched but the pages. The reaction scores are noted on the
way, as Get Reaction Scores and Tags does (that window keeps its own Start). Tags are only added. Checked offscreen
with a stand-in thread page and a stand-in tag store: three files tagged, no download made.



#### 7.4d-4 The iPhone gets the Mac's downloader, and the threads are shared (Dec 31, 2026)

**What was asked.** "Update both the Mac and iOS apps. The iOS app should get the simpcity downloader functionality.
Also, the cached simpcity URLs should be stored both on the Mac and the SSD, so that the URLs can be shared and
sync'd between iOS and Mac."

**Read as:** the iPhone's downloader was behind the Mac's (§7.4d-3 and the Tags line were Mac only) — bring it
level; and the thread addresses each app remembers per folder ("people's pages/threads", the owner's words on
Dec 21) get one list both apps read and write, kept in two places.

##### The shared list — `mac/simpcity_threads.py`, `mac/simpcity_threads_window.py`, `SimpCityThreads.swift`, `SimpCityThreadsView.swift`

Until now a thread's address lived only in the folder's own record (`<person>/simpcity/.simpcity.json`): nothing
listed the folders that had one, a folder not downloaded yet had nowhere to keep an address, and the Tags line was
in the Mac's settings alone. Now:

    <drive>/.Photo Browser Metadata/simpcity-threads.json
    {"format": "photobrowser-simpcity-threads", "version": 1,
     "folders": {"<person folder, drive-relative>": {
         "threads": {"https://simpcity.cr/threads/name.123/": {"title": "…", "pages": 41, "read": 1766…,
                                                              "at": 1766…, "gone": true}},
         "tags": {"value": "beach, gym", "at": 1766…}}}}

- **On the drive** — the iPhone reads and writes it directly (`SimpCityThreads`, like `FolderLinks`: re-read, change
  one entry, write; a file that is there and can't be read is never written over).
- **On the Mac** — the same folders by drive name, in `Application Support/…/SimpCity/threads.json` (not Caches,
  and not swept by the temporary-file cleaning of Dec 21). `Threads.sync(base)` merges the two and writes
  whichever is behind, on every read and every change: a drive that lost its file gets the list back, and the list
  can be looked at with the drive unplugged (greyed in the window).
- **The later one wins, thread by thread** (`at`): added, read further, or taken off the list — a removal is kept
  as `"gone": true` so it crosses too, and adding the thread again later puts it back. A page count never goes
  backwards and a title is never lost to an empty one (`_newer` / `newer`). The Tags line has its own `at`; cleared
  on purpose is `""`, which is not "never set".
- **What goes in**: addresses, titles, the last page read, when, and the Tags line. No cookies, no login, nothing
  from a page. What was downloaded, what failed and where a read stopped stay in each folder's record, as before.
- **How folders get on it**: a run notes its thread when it starts and again with the title and pages once they are
  read; opening the downloader on a folder joins that folder's record to the list (dated as the record dates it, so
  it never undoes a later change); **Find Threads on the Drive** reads every record (Mac: a walk of the folders,
  `WALK_DEPTH` 8, hidden ones skipped; iPhone: the "simpcity" folders its drive index knows).
- **Renames** carry a folder's threads (Mac `rename_tools` → `Threads.renamed`; iPhone `itemsMoved` →
  `SimpCityThreads.moved`); the old place keeps tombstones so the other copy lets go of them.
- **Local Folders** (§13): the file is one more root record merged at Sync Now (`mergeRootRecord`).

Screens. Mac: **File ▸ Download ▸ SimpCity Threads…** — search, Get New… (the downloader on that folder with the
thread filled in), Open Thread, Copy Address, Show Folder, Add Thread…, Remove from List (Undo), Find Threads on the
Drive. The downloader's address field offers a folder's several threads as it's typed. iPhone: a folder's download
menu ▸ **SimpCity Threads…** — the same list; tap = the downloader on that folder, swipe = off the list, ⋯ = Add
Thread for this folder / Find Threads on the Drive. The downloader's screen opens with the thread asked for, else the
record's last, else the list's; a folder with several has a menu beside the address.

##### The Mac's options on the iPhone — `SimpCityExtras.swift`, `SimpCityService.swift`, `SimpCityRecord.swift`, `SimpCityImportView.swift`

| Mac | iPhone, now |
|---|---|
| Download: everything / Photos only / Videos only | the same (`SimpCity.Kinds`; the old "Download videos" switch off reads as Photos only). Left-out kinds are noted in `failed` with `skipped`, as the Mac notes them; with photos off, pixhost galleries are noted, not listed |
| Smallest file (MB, Finder's megabytes) | the same (`minBytes`; `Skip.tooSmall` → `Record.noteSmall`, not fetched again while the minimum stays — `tooSmall`). With a minimum set every file's size is asked first (`fetch(probeAll:)`), and what's downloaded is checked again |
| Videos already anywhere in the person's folder | the same (`SimpCity.FolderVideos`: the exact size as a download starts, size ±1 % + length ±0.1 s once it's in; lengths by AVFoundation, time-boxed; `Record.addPresent`) |
| Tags by the posts' words, Get Tags | the same (`postsScript` = the shared script + `parts`, **identical to the Mac's `POSTS_JS`**; `nearTexts`, `tagWords`, `tagsIn`, `downloadedTags`; the Tags line is the folder's, from the shared list) |
| Downloads per site (`SiteGates`) | a smaller version (`SimpCity.SitePacer`): so many at once and so far apart per site, half as many after a pause on 429 / 502 / 503 / 504, one more while it delivers — sized for four lanes; the lanes still resolve and download |
| Reaction scores | already there (every page read notes them); Get Tags notes them too |
| Zips unpacked; WebM → MP4 | **still Mac only** (AVFoundation can't open WebM; the Mac's next run converts what the iPhone saved) |

`run`'s page loop moved into `readPages` so Get Tags (`readForTags`) reads at the same pace with the same waits.

##### What was run, and what wasn't

- `sh mac/tests/simpcity/run.sh`: the Mac's store (23 checks: both copies, the later one wins, removal and putting
  back, a record's older word, renames, Find on the Drive, a damaged file kept aside) and its window headless (13).
- With `SWIFTC` set, the iPhone's `SimpCityThreads.swift` and `SimpCityExtras.swift` are **compiled and run on
  Linux** against cases the Mac's Python makes (38 checks): the words beside each link, the tags they give, the
  megabytes and the "busy" answers come out the same on both; each app reads the list the other wrote, in the same
  order, with the same thread offered; changes made by one are seen by the other (add, put back, remove, Tags line,
  rename); `FolderVideos` and `SitePacer` behave as written above.
- The iPhone's page script is checked character for character against the Mac's.
- **Not run**: the iPhone's downloader with these changes, its two screens, and anything against SimpCity or the
  file hosts (never probed from here). None of it has been built in Xcode or run on an iPhone.
- **A second pass** type-checked the downloader, the record and both screens with Swift 6.2 against stand-ins
  (clean, also through SIL; nine planted type errors all caught) and ran the iPhone's record code and
  `mac/simpcity.py` over one scenario in five modes (all / photos / videos / two minimum sizes): the saved
  `.simpcity.json` came out the same. What it found, fixed before this went in: `SimpCityService.swift` used
  AVFoundation without importing it (a build error under member-import visibility); the new rules were
  main-actor-isolated for want of `nonisolated extension`; `hostItems` lacked the Mac's two up-front checks, so a
  host video known to be under the minimum was resolved again every run — and a *locked* pixeldrain one had its
  captcha asked for and was then dropped (now `hostItems(minBytes:present:)`, the same five modes give the same
  list on both); a "busy" answer was forgotten when WebKit then fetched the file; the wait for a site's turn was
  rounded up to half a second; the list screen built a folder's path from its composed name (now walked as the
  drive spells it, `SimpCityThreadsView.stored`); a stat under `FolderVideos`' lock.

#### 7.4d-5 iPhone: a saved video no longer plays on the screen (Dec 31, 2026)

**Asked for:** "when videos are saved it briefly plays them on the screen — I don't want that."

**Why it happened.** The page scripts start a host's video, muted (`v.play()` in `mediaScript` and
`hostPageScript`), because turbo's player — and several file hosts' — only fetch the file once it plays; the
address is then read off the element. On an **iPhone**, a `<video>` without the `playsinline` attribute doesn't
play in its page: WebKit opens the full-screen player, over the whole app, however hidden the web view is
(`allowsInlineMediaPlayback` only *allows* inline play; the element still has to ask for it). The download began a
moment later and the player went away — the flash.

**The fix** is `SimpCityPage.inlineVideoScript`, a user script injected at document start into every frame of
every downloader page, before the site's own scripts: each video is marked inline (those there, those added later
— a `MutationObserver` — and any about to play, by wrapping `HTMLMediaElement.prototype.play` and listening for
`play`), and a page's own request to go full screen does nothing. Picture in Picture is off too. **The page
scripts themselves are unchanged and still word for word the Mac's** — this is beside them, and iPhone-only (Qt's
browser has no such player).

Run here: the script against a stand-in page in Node (a video there, one added later, one inside something added
later, `play()`, a full-screen request, one that starts itself) — 6 checks. Not run on an iPhone.

### 7.4c taylorpictures.net — `TaylorGallery.swift` / `TaylorBrowserView.swift` (Oct 21, 2026)
Listing: the first page's pager gives the page count (`pageCount(in:pattern:)`), and the rest of a
section's album pages or an album's image pages are fetched six at a time (`fetchPages`) in page
order — it used to be one round trip per page. `images(inAlbum:onPage:)` streams each page's new
images so the album grid fills while listing. Downloading: 8 images in flight (was 4); the album
folder is **reused** and images already there are skipped, so running an album again only fetches
what's missing (it used to make "Title 1" folders and "name 1.jpg" copies); cancellation stops
cleanly. The browser has a `TaylorDownloads` queue (`@Observable`, app lifetime): albums are queued
from an album's page, a row's ↓ button, a swipe, or ⋯ ▸ "Download N Albums Here/Shown"; they come
down one after another under a `BackgroundTaskHolder`, progress shows in a bottom bar and as an
app-wide activity pill, the folder behind reloads after each (`onFinished`), and the browser is
never dismissed for you. Album lists are searchable (title or id). Everything heavy runs through
`Task.detached` (constraint 13).

**Photo Browser for Mac twin + shared record (Nov 3, 2026)** — `mac/taylor.py`, `mac/taylor_window.py`,
`TaylorRecord.swift`. The Mac ports the parsers pattern for pattern (including `decode`'s short entity list
and `stripTags` without collapsing whitespace — so both apps name an album's folder identically and the Mac
finds folders the iPhone made before the record existed). Same paging (pager → rest six at a time; no pager
→ page until nothing new), same full-size rule (drop `thumb_`), same agent (the site varies on it).
- **`<Taylor folder>/.taylorpictures.json`** — `{"version":1,"albums":{"<id>":{title, folder (relative),
  files, total, downloaded}}}`, read-merged-written by both (`Record.note` / `TaylorRecord.note`, files
  unioned, larger total). The iPhone folds its ids into `downloadedTaylorAlbums` when the browser opens
  (`markTaylorAlbumsDownloaded`) and notes each album it finishes (total = downloaded + failed, as its
  "downloaded" counts files already there).
- **"Already here"** (`match`): (1) same file name in the album's folder (record's folder, else a folder
  named like the album anywhere under the root); (2) same name elsewhere — only when the thumbnail's dHash is
  within 10 bits of that file's, or, with no fingerprints yet, when the name is distinctive (≥ 6 chars, not
  `001`/`IMG_0042`/`image12`) and unique in the folder; (3) any photo whose dHash is within 5 bits of the
  thumbnail (renamed copies) — through the duplicate finder's bands. Site thumbnails are ~100 px; dHash at
  9×8 is the same for a thumbnail and its original to a bit or two, but 5 is kept tight because an event's
  burst shots sit close together. Generic names alone never count.
- **Check Albums Here** is by name only (no thumbnails fetched — a big section is thousands), stored per
  (root, album) in `~/Library/Caches/PhotoBrowser/taylor/checks.json`; an album's page re-checks by picture
  and overwrites it, and a finished download sets it to everything it accounted for.
- Downloads go through `gallery.get` (the same fetch as pages — testable with a fake site), bytes → temp on
  the Mac → `sc.apply_date` (album date only when the photo has none) → `social.place` (exFAT: straight in,
  never over a file). A section's year (a "2023" section title) is carried down to date "M/D" album titles
  — the iPhone's download only uses full dates in the title; its cross-reference used the year.

**The first pass (Nov 3, 2026)** — `SiteIndex`, `cross_reference`, `TaylorWindow.start_pass`. Asked for:
"first do a pass of the entire Taylor Swift folder to determine which photos already exist there that also
exist on taylorpictures.net". It runs by itself the first time the window opens on a folder (no saved
comparison for it), in four stages: walk every section breadth first (each once — the iPhone index's
`visited` lesson), read every unread album (4 at a time, each album's pages 6 at a time, saved every 25 —
resumable across Stop and quitting), optionally every thumbnail's dHash (6 at a time, saved every 1,000;
off by default — a big site is hundreds of thousands of thumbnails), then `match` per album against the
`LocalIndex` (waiting for the local fingerprints only when picture matching is on). The `Summary` (per
album [total, have], your photo → albums) is saved per folder (`xref-<sha1(root)>.json`) and seeds the
per-album checks, so the Here column is filled everywhere at once on later opens; "Check Again" re-walks
the sections and reads only new albums. Photos are stored as thumbnail paths (the full path and name are
derived) to keep `site.json` small. "Albums With Photos to Get" is a virtual section (trail id -2) built
from the summary. "Tag Them…" adds "taylorpictures.net" through the shared tag store, only on request.

**Photo Browser for Mac's networking (Nov 3, 2026).** The first Mac build said "Couldn't reach taylorpictures.net" for every
failure, and differed from the iPhone in three ways: no `Accept` header, any non-2xx answer thrown away (the
iPhone reads a page whatever its status — `fetchHTML` ignores it), and Python's TLS, which — unlike Apple's —
doesn't fetch a missing intermediate certificate. `taylor._http_get` now sends the iPhone's headers (gzip
accepted), takes a page by its content (`_is_page`: Coppermine links) whatever the status (pictures still need
2xx), and on failure makes the same request through URLSession (`video_helper fetch`) — sticky once it's what
works. `unreachable()` carries each side's reason into the message. The site couldn't be reached from where
this was written, so the cause on the user's Mac was not confirmed; the message now names it.

### 7.4c-2 taylorpictures.net on the Mac: one fixed folder, photos fetched whole, what's new, a preview — `mac/taylor.py`, `mac/taylor_window.py` (Nov 30, 2026)

**Asked for:** "improve the taylorpictures.net browser/downloader for the Mac app. The "Taylor Swift" folder is
only going to be at one place/the same location on the SSD - it's at the root folder. So for example,
/Extreme SSD/Taylor Swift."

**The folder is one fixed place** (`taylor.home(near, remembered)`): `Taylor Swift` at the top of the drive.
Before, the window opened on whatever folder was right-clicked (and the menu command was disabled away from a
folder) — so the wrong folder could be compared and downloaded into. Now the command works from anywhere:
the drive `near` is on when that's an external drive that has the folder, else the plugged-in drive that has
it (`/Volumes/*/Taylor Swift`), else that drive's top with the folder made by the first download, else the one
remembered. `Pane.open_taylor(near=None)`; the menu command is always on.

**A photo is fetched until it's whole** (`fetch_image`, `whole`): each photo used to be asked for once, and
anything over 256 bytes that wasn't a web page was kept. Now three tries with a growing pause (0.8 s, 2.4 s;
Stop is heard between), and the bytes must begin as a JPEG / PNG / GIF / WebP and end as one (the end marker
within the last 64 KB; a WebP as long as its header says) — a download cut short was the failure that left a
half-grey photo in the folder under the right name, where "never over a file that's there" then kept it.
`Outcome.reasons` says why per photo.

**Failures are kept, not just reported**: an album whose run had failures stays in `TaylorWindow.failed` and
on a **Try N Failed Albums Again** button — a download skips what's in the folder, so only the missing
photos are fetched. The window has `running` (a download, a queue, or the whole-site pass), so Quit asks.

**Just some photos** (`download_album(only=…)`): the photos selected in an album's grid (**Download N
Selected**) or the one in the preview. The record's `total` stays the album's, so it reads "2 of 120", and
the per-album check is dropped rather than claiming the album done.

**A photo you don't have opens in the window** (`Preview`), not on the site: full size (fetched like a
download, the last six kept), ← → / Space through the photos the grid is showing, **Download This Photo**, or
Show in Folder once it's here; Open on Site is still there.

**What's new on the site.** A walk stamps each album it first meets (`seen`; a first walk stamps nothing —
everything would be new) and now reads the sections **from the site, not from the window's memory**
(`Gallery.browse(fresh=True)`: Check Again in a window left open used to re-walk what it already had and
find nothing). **Newest Albums** lists the latest 300 by id (Coppermine numbers albums as they're made), ●
on those first met in the last 30 days, the button saying how many. Each later pass also **re-reads the
newest 150 albums' photo lists** (`refresh_recent`) — recent albums are the ones still being added to, and
an album read once was never read again; a list is replaced only by a longer one the site actually sent.

**Return in the search field searches the whole site** (`SiteIndex.find`: every word, in title, section or
id, accents ignored) — before, the field only filtered the list on screen. Results are a list like the
to-get lists (`open_to_get("find:…")`; `list_kind` is what Back from an album returns to).

**Downloads are tagged "taylorpictures.net"** (`Outcome.new_paths` → `TaylorHooks.tag`) — the tag Tag Them…
gives the photos you already had, and what every other downloader does with its files.

**Not checked:** against the real site (tests use a pretend one — `fake.Site` in the session's scratch
tests), and not on a Mac.

### 7.4b TikTok — `TikTokService.swift` / `TikTokWebFetcher.swift` / `TikTokChallengeView.swift`
Profiles are listed and resolved through the public **tikwm.com** resolver (no login, no
request signing): `user/posts` pages the whole profile, the single-video endpoint gives the HD
watermark-free URL; the files themselves come straight from TikTok's CDN on a background
`URLSession`. **Oct 20, 2026: tikwm put its site and `user/posts` behind a Cloudflare *managed*
challenge ("Just a moment…", HTTP 403 + HTML) — only the single-video endpoint and the
`/video/media/…` redirects still answer plainly.** The first listing request of every run now
hits it. Handling: a plain request that gets 403/HTML goes to the hidden `WKWebView`
(`TikTokWebFetcher.fetchJSON`), which runs the challenge and banks `cf_clearance` + the UA it was
issued for, so the rest of the run uses `URLSession` again. When the challenge wants a tap
("Verify you are human") the hidden view can't give it one: the URL stays as
`pendingChallenge`, the import view says so and opens `TikTokChallengeSheet` — the same web
view, visible — and the moment the page turns into JSON the clearance is banked and the
download runs again by itself. The hidden view is kept **full-size behind the key window's root
view** (a 2-px view reads as no browser; a view outside any window gets its JS timers
suspended). If tikwm ever hard-blocks or moves the listing behind a login, that endpoint is the
only piece to replace — the resolve and download paths are unaffected.

**Download speed (Oct 21, 2026) — two lanes in `BackgroundDownloader`.** A background
`URLSession` runs out of process under the system's scheduling: a few transfers at a time, each
paced, so a profile of hundreds of videos crawled even with the app open. Now, while the app is
on screen, `enqueue` hands downloads to an in-process `fast` session (10 connections per host,
no system pacing); on `scenePhase == .background` `setForeground(false)` stops every fast task
with its resume data and re-queues it on the background session (`downloadTask(withResumeData:)`,
TikTok's CDN serves ranges), so "keeps going when you close the app" still holds; a fast task that
fails for a network reason gets one retry on the background session. Both lanes land files in the
same inbox; the downloader posts `BackgroundDownloader.landed` and the app files them at once.
`Library.processPendingTikTok` now does the inbox → drive moves in a detached task
(`fileTikTokRecords`) and applies captions / likes / the profile record on the main actor
(`applyFiledTikTok`), one pass at a time (`filingTikTok`), re-running if more landed meanwhile —
copying a video onto the drive used to block the UI. The listing and per-video HD resolve are
still paced at ~1 request/s: that is tikwm's limit, not ours.

### 7.4b-2 TikTok in Photo Browser for Mac, and the shared record — `mac/tiktok.py`, `mac/tiktok_downloader.py`, `SocialRecord.swift` (Nov 10, 2026)

Right-click a folder ▸ Download ▸ **Download TikTok Profile…** / **Get New TikTok Videos**. A port of
`TikTokService`: the same tikwm calls (`user/posts` 35 a page, ~1 a second; `hd=1`; the single-video endpoint
for a post the listing gives no HD address; Referer/Origin/X-Requested-With; `code != 0` retried with a
growing pause over both hosts), the same names (`<post id>.mp4`, `<post id>_<n>.jpg`) in the same `@handle`
folder. Each file through `social.settle` (date into the file and as its dates, caption, `@handle`), checked to
be a video/photo and not a block page (`tiktok.fetcher`), tagged "tiktok".

- **Finding the iPhone's folders** (`profile_of`, first that applies): the shared record; the app's backup on
  the drive (`.Photo Browser Metadata/metadata.json` → `tiktokFolders`: handle, ids, and `tiktokLikes`) — so a
  renamed folder is still recognised; an `@name` folder holding files named like TikTok ids (15–20 digits —
  `ProfileReconnect.classifyTikTok`'s rule). `destination` = the folder itself, else the child that is that
  handle's (any name or case), else a new `@handle`. "Already downloaded" = the record's ids ∪ the backup's ∪
  the ids in the file names.
- **The shared record, `.tiktok.json`** (`photobrowser-tiktok`; `SocialRecord.Kind.tiktok`): `handle`,
  `author_id`, `nickname`, `downloaded` (only ever added to), `profile_video_count`, **`likes`** (post id →
  count) and `likes_updated`. The iPhone now reads it at the start of a run (ids count as downloaded; a folder
  Photo Browser for Mac made is adopted — `Snapshot.tiktokInfo`; its likes go through `applyTikTokLikes`), writes ids +
  likes after listing and as each download is filed (`applyFiledTikTok`), and tags its TikTok files "tiktok".
- **Likes on every run.** The iPhone stops paging after 15 posts it already has; Photo Browser for Mac lists the whole
  profile every time (asked for: "every time it runs it should recalculate the number of likes"), so `likes`
  is rewritten for every post still on TikTok (a deleted post keeps its last count). Shown in the viewer's Info
  and sorted by "Reactions / Likes" (`reaction_score` falls back to `tiktok.likes_of`).
- **Cloudflare.** A 403 / HTML answer hands the same URL to a Qt WebEngine page at the bottom of the window
  (`Resolver.browser`): polled until its text is JSON; shown, with a sentence, only when a check has been up for
  a few seconds. Its `cf_clearance` + User-Agent then go on the plain requests (they only work together); two
  blocks *with* a clearance and the rest of the run stays in the browser.

Tested against a stand-in tikwm (80 posts: slideshows, SD-only posts, every 5th call rate-capped; and a mode
that blocks plain requests until a browser has run its challenge): recognition by all three rules, the run,
record and likes; the window offscreen incl. the browser fallback. Not run against the real tikwm from here.


**Dec 11 — "Access to www.tikwm.com was denied … HTTP ERROR 403" after the check.** The browser fallback opened the
API address itself as a page (`view.load(…/api/user/posts?…)`): a navigation can't carry the headers tikwm's own
pages send with that request (`X-Requested-With`, its `Origin`), and after Cloudflare's check tikwm answered the
bare navigation with an empty 403, which Chromium draws as that message. Now `_browse` opens **tikwm.com's own page**
(the person answers any check there), then asks the same address **from that page** with its `fetch` and those
headers (`_STATE_JS`, `_ASK_JS`) — the request the plain path makes, carried by the browser that passed the check.
If tikwm refuses even that, it is said once ("turned the request down from its own page too … try again later",
`Resolver.refused`) and the listing stops — nothing tries to get past it. Tested against a pretend tikwm only (one
that 403s a navigation and answers the page's request; one that refuses both). The iPhone's
`TikTokWebFetcher.swift` still opens the API address as a page.

### 7.4a MPEG-TS → MP4 — `TSRemuxer.swift`

**iOS cannot play a `.ts` file.** AVFoundation has no file-level MPEG-2 transport-stream demuxer
(it only consumes TS inside a live HLS session), so `AVURLAsset` on a `.ts` reports no tracks.
The HLS downloader's old TS→MP4 step was an `AVAssetReader` passthrough — it silently failed on
every TS stream and the download was saved as an unplayable `.ts` (adultdvdempire.com was the
report; passes.com-style TS-HLS was the same). FFmpegKit isn't linked.

`TSRemuxer` is a pure-Swift demuxer feeding `AVAssetWriter` as **passthrough** (no re-encode):
- Walks 188-byte packets (resyncs on a lost boundary), PAT → PMT → PIDs; refuses scrambled
  streams. Video: H.264 (`0x1B`) / HEVC (`0x24`); audio: **AAC/ADTS (`0x0F`) only** — MP3 /
  AC-3 / LATM are noted but not written, so the video still saves (silent) instead of failing.
- Reassembles PES per PID, reads PTS/DTS, unwraps the 33-bit clock (`TSWrap`), re-bases to the
  earliest timestamp and applies a shared **discontinuity offset** when video DTS goes backwards
  or jumps > 10 s, so the writer always sees monotonic DTS.
- Video: Annex-B NALs → 4-byte length-prefixed samples; SPS/PPS(/VPS) collected into the format
  description (`CMVideoFormatDescriptionCreateFromH264/HEVCParameterSets`), AUD/filler/parameter
  NALs stripped from samples, IDR/CRA/BLA marked sync via `kCMSampleAttachmentKey_NotSync`, and
  **nothing is emitted before the first sync frame**. Durations = one-sample look-ahead on DTS.
- Audio: each ADTS frame → one 1024-sample packet; `CMAudioFormatDescriptionCreate` with an
  AudioSpecificConfig cookie built from the ADTS profile/rate/channels. Frames spanning a PES
  boundary are carried over (`audioLeftover`); timing runs from the PES PTS by frame count.
- Three passes over the file: a bounded **probe** (formats + first timestamps), then all video,
  then all audio — same shape as the fMP4 mux (`pump` with the once-only continuation resume).
- Wired in `WebVideoDownloader` (HLS and direct-`.ts` paths) between FFmpegKit and the old
  AVFoundation fallback; a `.ts` that still can't convert is saved with a note.
- **Convert to MP4** (long-press a `.ts`, or select several → More) runs
  `TSRemuxer.convertInPlace`: sibling `.mp4` with the same name, modification date kept, the
  `.ts` removed on success, metadata re-keyed via `library.itemMoved`.

### 7.5 In-app browser downloads — `WebBrowserView.swift`
Long-press to save; `bestImgSrc` prefers the anchor's (base-aware) href so it grabs the full-size
image behind a thumbnail; captures the blog post **date** and keeps it with the photo
(`precedingDate`/`dateForImageURL`/`parseCaptureDate`; lightbox/fancybox handling).

### 7.6 Receive from the Mac — AirDrop archives (`ArchiveIntake`, `ReceivedArchivesView`, `mac/airdrop_to_iphone.py`) (Oct 22, 2026)

**Why.** Galleries downloaded on the Mac (`mac/pornpics_*.py`) used to reach the drive only by
plugging the SSD into the Mac (Photo Browser for Mac). AirDrop lets the SSD stay on the phone — but AirDrop
can't hand a folder to an iOS app, a Mac folder arrives on iOS as a zip, and a plain zip is claimed
by Files and every zip-capable app, so the phone would ask "which app?" each time.

**The route.**
- The Mac tool zips each folder into `<Name>.pbgallery` with the folder itself at the archive's top
  level (`Name/…`). Media is *stored* (already compressed), sidecars deflated, mtimes kept, Finder
  junk / `.part` skipped; archives land in `~/Library/Caches/PhotoBrowser/AirDrop/`. It then opens
  the Mac's AirDrop window through `airdrop_helper.swift` (NSSharingService; built once with
  `swiftc` — stock Python can't reach AppKit) and falls back to `open -R` + "Share ▸ AirDrop" when
  swiftc is missing. Exit codes: 0 sent, 3 cancelled, 2 unavailable. The pornpics browser's
  "AirDrop to iPhone" button, the star downloader's `--airdrop` (the galleries that got new photos
  this run + `pornstar.json`, as one archive of the star folder; `--airdrop-all` for all) and Photo Browser for
  Mac's "AirDrop to iPhone…" context item all call `archive_items`/`archive_folder` + `send` on
  a thread. `build_app.sh` bundles the tool and the helper source.
- `Config/Info.plist` declares the exported type `jayymei.PhotoBrowser.gallery-archive`
  (`.pbgallery`, conforms to `public.data`/`public.archive` — deliberately *not* `public.zip-archive`,
  so no other zip app claims it) as Owner, and `public.zip-archive` as Alternate (a folder
  AirDropped straight from Finder still works, via a chooser). An opened file reaches
  `PhotoBrowserApp.onOpenURL` as a `file://` URL (iOS copies it to `Documents/Inbox`) →
  `Library.receiveArchive` → `ArchiveIntake.stage` moves it into Application Support/
  `receivedArchives` (excluded from backup). The Inbox is also swept on launch/foreground
  (`refreshPendingArchives`), so an archive opened while the app wasn't running is picked up, and
  staging is the queue (`Library.pendingArchives`), so archives survive a crash or a dismissed sheet.
- `ReceivedArchivesView` (root-level sheet, `library.receivedSheetShown`) lists the batch — several
  archives arrive from one AirDrop — with a peek of each (`Archiver.peek`: single top folder,
  photo/video counts, size; central directory only, file mapped), one destination (`FolderPicker`;
  default: last used → the folder open in the app → root), and Merge / Keep both. Unpacking runs
  one archive at a time from `Task.detached` (constraint 13) under a `BackgroundTaskHolder`;
  `Archiver.unzip(dropTopFolder: true)` strips the single top folder so the result is
  `<dest>/<Name>/…`, never `Name/Name/…`. Success deletes the staged archive; failure keeps it listed
  (and removes a folder *we* created, never a merged-into one). "Later" keeps the queue; Settings ▸
  "Received Archives (N)" (shown only when non-empty) reopens the sheet after dismissing Settings —
  one modal at a time, hence the 0.6 s delay. `lastArchiveDest` remembers the destination.
- Share Extension: `NSExtensionActivationSupportsFileWithMaxCount` (20) plus archive detection
  (`UTType.zip` or the custom type, or a `.pbgallery` name) copies each archive to
  `share_<id>/<original name>` in the App Group (its own folder so the name survives — it names the
  unpacked folder) and records `PendingShare(kind: .archive)`. The extension now records *every*
  usable item in a share (archives, photos, links) instead of the first. `Library.refreshPendingShares`
  pulls `.archive` items out of the stash (`StorySharing.save` keeps the rest) and stages them
  through `receiveArchive`, which removes the emptied `share_<id>` folder.
- `Archiver` changes shared with "Extract Here": the archive is now `Data(.mappedIfSafe)` (a multi-GB
  archive no longer sits in memory whole), `__MACOSX/`, `.DS_Store` and `._*` are skipped, and the
  folder view's extraction passes `dropTopFolder: true` too (a Finder zip used to unpack as
  `Name/Name/…`). `.pbgallery` files on the drive get "Extract Here" like zips.

**Any file (Oct 22).** The Alternate document type is now `public.data`, so every AirDropped or
Files-opened file — a Finder folder (a zip), a PDF, a video, a document — offers Photo Browser.
`ArchiveIntake.Received.isArchive` (extension or `Archiver.isZip`) decides the path: archives unpack
as above; any other file is placed in the destination as it is by `DriveWriter.moveItem` (copy +
delete across volumes, so a failed copy leaves it staged), skipped when an identical file (same
name and size) is already there, numbered when a different same-named file is — nothing on the
drive is overwritten. The Share Extension's last branch takes any real file (`conforms(to: .data)`,
not text/url) the same way. What this can't reach: loose photos/videos AirDropped to an iPhone go
straight to the Photos app, before any app is asked.

**Gotchas.** The "Open with" tap on the phone can't be avoided (iOS asks before opening any received
file in an app; with `.pbgallery` the app is the only choice). `canPerform(withItems:)` is false with
AirDrop off/unavailable → exit 2 → Finder fallback. The custom UTI must stay listed under
`CFBundleDocumentTypes`, not only exported — iOS ignores an exported-only declaration for opening.

### 7.4m Download from a Link (Mac) — `mac/link_download.py`, `mac/link_download_window.py` (Dec 10, 2026)

"For all of the site downloaders that are built into the simpcity downloader for Mac (bunkr, gofile, etc.) create
an all-in-one downloader that allows the user to manually enter in any URL, it analyzes that, and downloads to the
current folder. Downloads should keep the original file names, and any and all EXIF/date data. Optionally … give
the user the option to set the date before downloading."

Right-click a folder ▸ Download ▸ **Download from a Link…** (also the menu bar's Download menu). Paste one link or
several, press **Look**, untick what isn't wanted, optionally **Set the date**, press **Download**.

- **What a link is** (`link_download.what`): a SimpCity thread (pointed at Download from SimpCity — that reads a whole
  thread into a person's folder), a goonbox / turbo / pixhost link, a pixhost gallery, a pixeldrain / gofile /
  cyberdrop / bunkr / filester / fileditch file or folder (`filehosts.classify(…, every=True)`), a file's own address
  (by its extension), else **any page** — read in the window's browser (`ALL_FILES_JS`: what it plays, pictures shown
  large, links to files or marked as downloads) with the host / goonbox / turbo / pixhost links on it listed in turn
  (one level deep; other pages aren't followed).
- **Every kind of file**: the SimpCity downloader lists only a link's videos and zips; `filehosts.expand(…,
  every=True)` (and `classify`, `_pixeldrain_remote`, `_cyberdrop`, `_bunkr`) takes photos and anything else too. The
  default stays as it was, so SimpCity runs are unchanged. gofile's folder is read from the listing its own site
  fetches (`CAPTURE_JS`), every file in it with its name and size — still only through its own site, never a
  request signed here.
- **The machinery is SimpCity's**: `LinkWindow` subclasses `SimpCityWindow` but runs only `QMainWindow.__init__`,
  then sets what the inherited methods use (`handle`, `_poll`, `_host_url`, `_host_file`, `_resolve`, `_download`,
  `_browser_download`, `_take`, `_ask_person` …). Same browser profile (a check answered or a login made in either
  window counts in both), four hidden lanes, a plain request first and Chromium's own download when a server turns
  that away, a locked pixeldrain file shown to the person. Overridden: `_checker` (any file but a web page — no
  video-only rule, no duplicate-video check), `_take` (notes the server's name for the download), and goonbox, whose
  API's `original_filename` is kept (`_goonbox_named`). **A change to those SimpCity methods reaches this window too.**
- **Kept as it came**: no WebP → JPEG, no upscale, no WebM → MP4, zips not unpacked, nothing re-encoded — so EXIF,
  QuickTime dates, GPS and everything else inside is the host's. Not recorded in any `.simpcity.json`.
- **Names** (`original_name`): the host's listed name (pixeldrain, cyberdrop, bunkr's `original`, gofile, goonbox's
  `original_filename`), else the name the server gave the browser download, else the address's last part, else the
  id; `net_fetch.safe_name`; an extension added from the first bytes (`sniff_ext`) only when there's none. The same
  name and size already in the folder = **Already here** (unticked when known up front); another file of the same
  name = "name 2.ext". Never written over. **What came from where** is kept in the folder's hidden `.link-downloads.json` (`Record`: the link's
  key → the file it became; `net_fetch.load_json`, backed up and merged before each save), so the same link looked
  at again lists its files as Already here — even one whose date was written in since (its bytes no longer match
  the server's: without the record it came down again as "name 2"). Select All leaves those unticked.
- **Dates** (`settle`, `write_date`): without a chosen date, a file's created/modified dates follow the capture date
  inside it (ExifTool), else they're the download's. With **Set the date**: *only on files without a date of their
  own* (default — their own wins) or *on every file* — EXIF `DateTimeOriginal` / `CreateDate` / `ModifyDate` (+ XMP
  `DateCreated` when replacing), or a video's QuickTime dates (MP4 / MOV / M4V / 3GP), with ExifTool in the Mac's temp
  folder before the file reaches the drive; created + modified set together (`clone_drive.set_dates`). Files
  ExifTool can't write (zips, PDFs, GIF, WebM, MKV) and every file without ExifTool get the file dates only.
- **Tags**: "Tag with the site's name" (on by default) tags each file with the host ("bunkr", "gofile") or the page's
  site. Settings in `app_identity.settings()` under `link_download/`.
- **Never run against any of these sites from here** — the readers are SimpCity's, proven there; the any-page reader
  (`ALL_FILES_JS`) and the every-file listings are new and untried on real pages.

**Dec 11 — "bunkr and gofile don't work" (§7.4m-2).** Tested against pretend bunkr and gofile servers on this
machine (TLS, the hosts mapped to 127.0.0.1 in Chromium and Python), with plain requests refused the way the real
sites refuse them. What was wrong, and what's done now:

- **A bunkr slug with a dot was cut at it** (`/f/Beach-Day-AbCd1234.jpg` → `/f/Beach-Day-AbCd1234`, a 404): every
  file page asked for was the wrong one. `filehosts._BUNKR` (and `SimpCityHosts.swift`) take the dots now; a trailing
  full stop is dropped. (It hit the SimpCity downloaders on both apps too.)
- **The browser fallback looked only for videos** (SimpCity's `HOST_PAGE_JS`), so a bunkr photo could never be found
  once bunkr turned plain requests away. The window has its own `_host_url` / `_host_file`: any file a page plays,
  links or shows (`best_on_page`).
- **bunkr in the browser**: an album is read in its `?advanced=1` view and its own list (`albumFiles` — id, original
  name, size) is taken first (`bunkr_remote`); a file page gives its `data-file-id`. With the id, bunkr's download API
  is asked plainly (`bunkr_file_url`), and when that's refused, **by bunkr's own download page** loaded in the lane
  (`get.bunkrr.su/file/<id>`, `_bunkr_api` — the request its Download button makes, answered by `bunkr_answer`).
- **gofile folders inside the folder** were skipped (only files were taken from its listing): they're read in turn
  (`ALL_FILES_JS` → `folders`, `_look_folder`, up to 8 deep) and rebuilt under the destination (`Entry.subdir`,
  `settle` makes the folder with `spare_folders.make_dirs`; the record keeps the path inside the folder). A folder
  with a password is said to be one; a listing that comes back empty says what gofile's own requests answered.
- **Copy Log** puts the whole log on the clipboard; a page with nothing on it now says so.

Still untried on the real sites: bunkr's current page layout (`albumFiles`, `data-file-id`, the API at
`apidl.bunkr.ru/api/_001_v2`) and gofile's current listing (`/contents/`, `children[].link`, `code`) are as the code
already assumed — if either has changed, the log (Copy Log) shows which step came back empty.

**Dec 14 — faster and steadier (§7.4m-3).** Tested against the same pretend sites (a page linking to a bunkr album
and a gofile folder, plain requests refused, one photo's server refusing its first two requests):
- **Look works side by side** (`LOOKERS` = 4): a shared queue (`look_queue`, `_looker`) drained by four lanes; a
  page's own links go on the queue (one level, each once — `looked_urls`) instead of being looked at one after
  another; each address's count is kept by `look_counts`.
- **"Already here" lists a folder once per Look** (`link_download.FolderIndex`), where `already_here` read the whole
  folder again for every file listed.
- **Six downloads at once, at most four from one site** (`LANES`, `PER_HOST`, `_next_entry`).
- **Each file is tried twice in a run** (`TRIES`, `_fetch_one`), its address asked for afresh the second time
  (bunkr's last minutes); a web page where the file belongs (a 403/429 refusal page, a check) is a try that
  failed, not a final answer — it had been final, so such a file was never retried. Not again after a 404 or for
  a locked pixeldrain file. Then **one more pass** for what still failed, after everything else; **Try Failed
  Again** afterwards.
- **Each row shows its progress and speed** (`_download` — SimpCity's, with `progress`); "Downloading in the
  browser…" when it has gone to Chromium.

### 7.4n HotWifeRio on the Mac — `mac/hotwiferio.py`, `mac/hotwiferio_downloader.py` (Dec 21, 2026)

"The iOS app has specific download functionality for hotwiferio.com — build similar but more advanced into the Mac
app: an in-app browser to log in (an old-school popup asks for the username and password), videos at the highest
quality, the photos / gallery ZIPs (unpacked, the zip deleted), and all metadata — post date, caption, tags."

**What the iPhone has** (`WebBrowserView.swift`): its general browser answers the Basic box (`didReceive
challenge`), keeps the login per host for its own downloads, and reads hotwiferio's `.update_date` /
`.update_description` to date and caption a long-pressed download (`pageMediaInfo`, `parseCaptureDate`). One file at a
time, by hand; no tags.

**The site, from its public pages** (the members' area was never seen — it needs the person's login): Elevated X.
Tour `/newtour/`, members `/newmembers/` behind `WWW-Authenticate: Basic realm="RESTRICTED"`. An update is a
`.update_block` (its own page) or `.update_details[data-setid]` tile (`set-target-<id>` on its pictures); title
`.update_title` / `a.upmg`, date `.update_date` ("12/13/2026"), description `.update_description` /
`.latest_update_description`, counts `.update_counts`; tags are `categories/<tag>.html` links (commented out on the
tour); listings go on in `updates/page_N.html` behind a `.see_more_button`.

**Built:**
- **Sign-in.** QtWebEngine shows no box of its own for Basic auth — `authenticationRequired` is answered by the window
  (`LoginBox`: username, password, **Remember on this Mac**). A remembered login (Keychain, service
  `app_identity.keychain_services("HotWifeRio")`, account `login`, value JSON) is given at once, up to
  `AUTO_LOGINS` times in `AUTO_WINDOW` s — asked more than that, it wasn't accepted, and the box comes up saying so.
  The secret goes into `security -i` on its input as hex, never on a command line. Login… edits or forgets it.
- **Reading by what things are** (`HARVEST_JS` → `read_listing`, `own_update`, `candidates`, `related`): every link,
  download menu `<option>`, `<video>`/`<source>` and media address in a script; a file is a video / zip / photo by
  its extension (a `download.php?file=…` script by the file its query names). An update's other pages (`_vids` /
  `_highres`, `gallery.php?id=…`) share its slug or set id and are read too; a gallery's Next is followed when it has
  no zip (`gallery_next`, ≤ `MOST_PHOTO_PAGES`). A page is an update's own only when the blocks without another
  address are **one** update (`ids`), or it offers files — a listing with one tile isn't.
- **Highest quality** (`rank`, `best`): not a trailer/preview → height from the words and address (2160/4K > 1440 >
  1080/Full HD > 720/HD > 540 > 480/SD > 360 > mobile; "high"/"original" with no number = 900, "medium" 400) → the
  size the link states → MP4 > MOV/M4V > MKV > WebM > WMV/AVI. Only the best is downloaded; when the best level is in
  parts (Part 1, Part 2…) every part comes, in order. Zips the same way (high-res over low-res).
- **Zips**: downloaded to the Mac, unpacked with `wearehairy.unpack` (photos and videos only, flat, names kept, never
  outside its folder), **the zip deleted**, each file put into the update's folder.
- **Metadata** (`_settle`): `simpcity.apply_date` (a photo's own EXIF date kept; else the post date into EXIF /
  QuickTime; created + modified follow) then `hotwiferio.describe`: caption (description, else title) where both apps
  read it — IPTC Caption-Abstract / EXIF ImageDescription / XMP description, a video's QuickTime description
  (Keys / ItemList / UserData: AVFoundation's `commonKeyDescription`) — never over a caption the file has; the title
  (XMP / QuickTime); the site's tags as XMP subject (+ IPTC keywords). Then Photo Browser tags: "hotwiferio" + the
  site's (`tags.add`).
- **Where**: `<folder>/<YYYY-MM-DD> <Title>/`, the video named like the folder (" - Part N"), photos under their own
  names; nothing overwritten. Record `<folder>/.hotwiferio.json`: updates by set id (else slug) with url, title,
  date, caption, tags, folder, files, complete, failed; `aliases` so a page without the set id finds the tile's
  entry (`Record.key_of` — without it Download This Update fetched the zip again).
- **Runs**: Download This Update / Selected (looked at again, only what's missing fetched; skipped outright when every
  recorded file is there) / All (listing pages followed until one brings nothing new; whole updates skipped). Pages
  one at a time, ≥ `PAGE_GAP` apart, in an unseen second page of the same profile; files three at a time through
  `net_fetch.fetch_to_file` (resumable, length-checked) into the window's own `hotwiferio-` temp folder (emptied at
  a run's end, removed on close / quit), then `social.place` onto the drive. **The login is sent only to
  hotwiferio.com and only over https** (`_headers`; an http address of the site is upgraded — `SECURE`), and
  `net_fetch` drops it on a redirect elsewhere. A 401/403 or a page where the file belongs → the browser's own
  download (`_fetch_browser`, one begun at a time like WeAreHairy's).

**Tested** against a pretend Elevated X members site on this machine (Basic auth, a listing with See More, a page with
a 480p / 1080p download menu and a 1080p trailer, low- and high-res zips — one holding `../evil.jpg` and a text file —
a video in two parts, a two-page gallery with no zip), through the real window offscreen: the box was asked once and
the login kept; only the 1080p video, the high-res zip and both parts came down; the zip was unpacked (text left out,
`evil.jpg` inside the folder) and gone; dates (a photo's own 2005 date kept), caption with quotes/accents, title and
keywords inside the files; tags "hotwiferio" + the site's; Download This Update afterwards fetched nothing. **Never
run against the real members' area** — if an update reads as empty or the wrong file is picked, Save Page Report…
(the page's links and words, nothing of the account) is what's needed.

**Dec 21, later — scrolling, captions in the viewer, folder covers.** "The scrolling doesn't work on the in-app
browser. I'm not seeing the caption downloaded or displayed in the video viewer's Info. Use the update's thumbnail
from the site as the folder's thumbnail."
- **Captions in the Mac viewer's Info**: `media_info.video_info` read no caption at all (only size, length, dates,
  place) — so no video's caption ever showed. It now reads `caption` / `title` where AVFoundation's common keys find
  them: QuickTime keys (`com.apple.quicktime.description` / `.title`), an iTunes-style `ilst` (`desc`, `ldes`,
  `©des`, `©cmt`, `©nam` — `_itunes_items`), the user-data text atoms (`©des`, `©cmt`, `©nam`) and 3GPP's
  `dscp` / `titl` (what ExifTool writes for `UserData:Description`). Info shows Title too when it differs. Each place
  tested alone.
- **The site's caption wins** (`describe`): a file's own caption was being kept — a video that came with an
  encoder's or camera's description never got the update's. Now the update's words replace whatever the file
  carried, unless the file already says them. **Download This Update / Selected on an update already here writes the
  caption and tags again** on every file (and sets the cover) — how earlier downloads are brought up to date.
- **Folder covers** (`_cover`): the update's picture is read off the page — the large picture a fancybox link round
  its thumbnail names, else the largest of Elevated X's `src0_1x … src0_4x` (`thumbIn` in `HARVEST_JS`,
  `Update.thumb`; a listing tile's carries over when the update's own page has none), downloaded with the login and
  set as the folder's cover through `folder_covers.set` (so the iPhone shows it too, `folder-covers.json`) — never
  over a cover someone chose (`chosen`). Download All gives updates downloaded before this their cover from the
  listing's tile without reading their pages or fetching any file again. `covered` → `covers_changed()`.
- **Scrolling**: not reproduced (the harvest every 2.5 s measures 3–9 ms even on a 300-tile page; the tour's age
  popup is `display:none!important`). Two likely causes are covered: `SCROLL_FIX_JS` (a profile script, application
  world, every frame) gives `overflow-y:auto` back to an `html` / `body` that switched scrolling off while the page is
  taller than the window — tested on a page locked that way; and the browser gets its focus back after the sign-in
  box (`_auth`). Save Page Report… now carries the page's scroll state (`scroll`: heights, position, overflow of
  html/body, frames) — if it still won't scroll, that report says why.

**Dec 21, later still — "the caption in `update_description` still isn't in Info; the folder's thumbnail isn't the
one on the site".** The person's folder was named "ITALY TRIP #2" with no date in front: the update's own page had
been read for nothing — no date, no caption. A members' update page needn't hold an `.update_block`; its words sit
loose on the page, and below them are other updates' tiles ("More Updates"). Now:
- **An update's own page is read whole as well as by its block** (`own_update`): the page's own date, description
  (`.update_description` first) and tags fill whatever the block lacks — the longer caption wins — and **page-wide
  reads skip other updates' tiles** (`first` with `TILES` in `HARVEST_JS`), so a tile's longer description below
  is never taken. Its other pages (videos / photos page) can add date and caption too (`_take`).
- **The cover is the listing's picture**: on the site an update's tile and its own page show *different* pictures
  (the tour: tile 5517, page's large 5513). `thumbIn` takes a tile's `img.update_thumb` (largest `src0_Nx`) before
  anything; every listing read notes its tiles' pictures in the record (`note_thumbs` → `thumbs`), and an update gets
  the one a listing showed (`thumb_seen`) before its own page's.
- **Covers this downloader set are replaced, chosen ones never**: the record notes the cover's URL and the cover
  store's stamp (`note_cover`: `cover`, `cover_at`); a chosen cover is ours when its stamp matches — or, for the
  version that didn't note them, when its folder is in the record and it was set after `UNNOTED_COVERS_FROM`.
- **A folder already downloaded stays where it is** (`Record.folder_of`): the dated name is only for new folders —
  otherwise a corrected date would have meant downloading the update again into a new folder.
- **The log says what was read and written**: per update the date, the caption's start, the tags (or "none
  found"), then "the caption is in N" files (`says` reads it back) — and why when none (no ExifTool).
Tested on a pretend page shaped like that (no block, words loose, a "More Updates" tile with a longer description,
a large picture of its own): date, caption and tags right, the old folder kept (nothing downloaded), the caption
written and read back by the viewer's Info (`media_info`), the wrong cover replaced by the listing's picture.

**Dec 21, last — "all downloads go into one folder, and a new set overrides the old".** The record names an update by
its set id, else by its page's name (`Update._slug`). The members' update pages are evidently addressed by a script
with the update in its query (`update.php?scene=…`-like, with no `id=`), so the page name was the script's — the same
for every update. Every update then found the first one's entry, and the new "reuse the folder already downloaded"
step put each set into that one folder: its video went in beside the others, its photos (`001.jpg`…) were skipped as
"already here", and the entry's title, caption and cover were written over. Now:
- **A page name that says nothing of the update is never a name** (`GENERIC_PAGES`): such an address is named by its
  whole path and query (`url:/newmembers/update.php?scene=…`, with `type` / `page` / … dropped — `VARYING_PARAMS` — so
  the videos and photos pages of one update still agree).
- **A record entry is only an update's when it agrees** (`Record._agrees`): found under the update's own set id, or
  with the same page or the same title; never through an alias alone. And a recorded folder is reused only when it's
  named for this update; a new one gets " 2"… if another update already has the name (`_new_folder`).
- **Repair**: entries an earlier version kept under such a name are set aside when the record is read
  (`Record.shared`, kept in `set_aside`) — their updates are looked at afresh, each into its own folder, and the update
  the shared folder is named for keeps it. Nothing is deleted: at the run's end the log names the files in the shared
  folder that are now also in their own update's folder (`_say_leftovers` — a video named for that update and of
  nearly the same size, or a file of the same name and the same bytes) for the person to trash.
Tested with three updates all at `update.php?scene=…`, each with a zip of `001.jpg` / `002.jpg`: three folders, each
with its own photos, video, caption and cover; and from the broken state (one entry for all, one folder holding the
first set's photos and all three videos): the second and third downloaded into their own folders, the first left in
its own, and the log naming exactly the two stray videos.

**Dec 22 — the blog's photos.** "Add downloading individual photos from the blog
(`/newmembers/blog/blog.html`); the blog text as the photos' captions; `.blog_date` ('12/12/2026 10:19am') as their
EXIF date; the highest quality; several photos on one page picked at once — across entries, each with its own
entry's caption." On a page with `.blog_entry` blocks the window's list is the page's photos (`hotwiferio.read_blog`,
`Window._fill_blog`): a little picture of each (fetched with the login, three at a time — `_ask_thumb`), its entry's
date and the start of its words, "✓ here" for ones taken; any number picked (⌘ / ⇧-click, ⌘A) → **Download N Selected
Photos**, or **Download All N**. Update-only controls step aside on a blog page.
- **Which words and date are whose** (`HARVEST_JS` `blog`): an entry's words are its text with links, pictures and
  scripts taken out (HTML entities decoded); its date is the `.blog_date` in the smallest box holding that entry and no
  other, else the nearest one before it on the page — so posts laid out side by side in one box still get their own.
- **Highest quality** (`BlogPhoto.sources`): the link's own address (the full picture), then the shown picture with
  its `_thumb` ending off (`unthumbed`), the shown picture itself only as a last resort; every one that comes is
  measured and the most pixels kept. A photo saved from the fallback is named after that file, not the broken link.
- **Metadata**: the entry's date is written as the capture date **over any the photo carried** (`write_date` — the
  person asked for the blog's date), with created / modified following; the entry's words as its caption
  (`describe`: IPTC / EXIF / XMP); tags "hotwiferio" + "blog". Into `<folder>/Blog/`; the record's `blog` table (key =
  the photo's address) skips what's here.
Tested on a pretend blog with that markup: two entries (one boxed with its date, one beside it with its date before
it), a photo with only a thumbnail, one whose full link is broken; two photos from different entries picked and
downloaded, then Download All taking the other two — every photo 1600×1200 (never the 160×120 thumbnail), each with
its own entry's date and words. Not run against the real blog.

**Dec 22, later — "it's not picking up the blog".** The window said "Sign in to the members' area" on the signed-in
blog — what it says when a page's read comes back empty. Read against the public blog's own HTML
(`/newtour/blog/blog.html`, the same template): a post is `.blog_details` (title link + `.blog_date`) followed by
`span.news_info > .blog_entry` (the photos; on the tour no words). Found and fixed:
- **The sign-in box held the page.** The remembered login was given at most 4 times in 15 s before the box came up
  ("not accepted"); a page whose pictures and scripts each ask once went past that, the box opened over the browser
  and the page waited behind it — so it was never read. Now the login is given to every address that asks; only the
  **same address** asking again within `AUTO_WINDOW` (`AUTO_LOGINS` = 2 for one address) means it wasn't accepted,
  and only one box is ever open (`_box_open`; asks meanwhile are answered or wait).
- **A page that never says it has finished** (an advert, a tracker, a video) was never read: reads waited for
  `loadFinished`. After `LOAD_PATIENCE` (4 s) a loading page is read anyway, and again every 2.5 s (`_still_loading`).
- **Pages are read in a script world of their own** (`WORLD` = QWebEngineScript.ApplicationWorld): the page's old
  libraries can't change what JSON, arrays or elements do to the read (tested with a page making `Array.toJSON`
  return garbage and `Element.remove` throw). Each part of `HARVEST_JS` is guarded (`errors` in what comes back,
  said in the log once per page), and the blog part no longer reuses the page's `links` name (a `var` there had
  replaced the page's list of links with the last entry's).
- **Titles**: the post's title is the nearest `.blog_details` before its entry (its link's words), and a post with no
  words of its own takes its title as its caption (the photo's title too).
- The headline says what happened: "This page couldn't be read — reload it…" / "No updates or blog photos on this
  page" instead of "Sign in" on a signed-in page.
Tested in the real window offscreen with the public blog's HTML (its own scripts' alerts silenced — the test server
has none of the site's script files) and that sabotaging script: 15 posts, each photo with its own date and title.

**Dec 22 — no date in the folder's name.** "The date should not be in the name of the folder — just the video's /
gallery's name." `Update.folder_name` is the title alone, for the folder and its video ("FIVE LOADS/FIVE LOADS.mp4");
two updates of one title get " 2" (`_new_folder`). Folders an earlier version named "<date> <Title>" are still found
and used (`folder_of` + the title check), and a video already in one under its dated name isn't fetched again
(`_here_dated` — measured: a run over such a folder fetched the video twice before it). The leftovers check reads
names with or without the date. Existing folders are not renamed by this.
**Then "Rename existing folders"**: the window's **Remove Dates from Names…** (shown while the record holds a folder
named "<date> <Title>"; `undate_names`, `_undate_plan`) lists every folder → its title alone — and the files inside
named the same way ("<date> <Title>.mp4", "… - Part 1.mp4") — before anything changes; a name already taken is left
and said. The renames go through `rename_tools.apply` (tags, labels, folder covers, birthdays, folder options, item
covers follow; the renames journal tells the iPhone), and the record's `folder` / `files` are brought along. Tested:
two folders and their videos renamed, a tagged video's tags and a folder's chosen cover kept, the one whose title was
taken left as it was.

**Dec 22 — blog 404s, and picking in the page.** Every blog photo failed with "HTTP 404; HTTP 404". The blog page
carries `<base href="…/newmembers/">` (the tour's: `/newtour/`), so its `content/contentthumbs/news-N.jpg` links mean
`/newmembers/content/…`; the page read resolved them against the page's own address (`/newmembers/blog/content/…`,
404 — measured on the tour: the base's address 200, the page's 404). `HARVEST_JS`'s `abs` resolves against
`document.baseURI` now — for every link it reads, not only the blog's. **Picking in the page itself** ("multi-select
them in-line on the blog, not on the files list"): `PICK_JS`, run in the window's own script world every
`PICK_MS` (500 ms) while a blog page is shown, marks each photo of a `.blog_entry` (a round tick in its corner, a blue
ring when picked, green ✓ when already downloaded); a click on a photo picks it instead of opening it (⇧-click a run,
⌥-click opens it); a bar at the bottom of the page has the count, Select All, Clear and Download. The page and the list
stay in step both ways (`_poll_picks` / `_picks_in` by the page's `rev`; `_list_picked` → `__pbBlog.set`); the page's
Download runs Download Selected. Photos are named by the same address the page read gives them (link if a picture,
else the picture). Tested in the window on the public blog's HTML served with a members' base: three photos picked in
the page (one by ⇧-click range), the list followed, a change in the list showed on the page, the page's Download
fetched four photos at full size (1600×1200) from `/newmembers/content/…` with their dates and titles.

**Dec 22, later — "random photos of women added into each one".** Every post got an extra picture that isn't the
post's. Not seen on the members' blog; taken to be a picture inside a link to *another page* (an advert or a sister
site's banner put in each post) or one standing alone — the reader took any picture in a post. A blog photo is now a
**link straight to a picture** (`how` "link" in the page read: the post's own `<a href="…news-N.jpg">`); the others are
taken only in a post with no picture links at all, and then only from the blog's own folder (`BLOG_PICTURES`,
`/content/contentthumbs/news-`). The ticks in the page go only on the photos the list has (`PICK_JS` is handed the
list's names, `want`; one marked before and no longer listed is unmarked). **What an earlier version took** is found on
the page (`not_blog`: pictures in the posts that aren't taken now, recorded as downloaded) and offered by **Remove N
Extra Photos…** — each named, with why, to the Trash through the pane's `_trash_now` (Undo), and out of the record.
Tested with an advert (picture linking to another site) and a lone picture added to every post of the public blog's
HTML: 15 photos listed and ticked, neither extra; one taken earlier offered, moved to the Trash, the real one kept.
If extras still appear, Save Page Report… on the blog shows what they are.




---

## 8. Cross-cutting concurrency & sessions

- **AI**: dedicated `apiSession`/`downloadSession`; result images downsampled off-main; uploads
  at `.utility` (see 1.1, 1.9).
- **Directory reads / scans**: coordinated + lazy for large folders (see 3).
- General rule (from `CLAUDE.md`): heavy I/O runs `nonisolated`/`Task.detached`; bounded fan-out
  (`maxConcurrent` task-group pattern); never block the main actor on a slow external drive.

---

## 9. Hard-won constraints discovered in this work (add to the list in CLAUDE.md mentally)

1. **exFAT/iOS: never stat every file up front.** For folders with tens of thousands of entries,
   a per-file `resourceValues` loop before painting hangs the grid; the Files app is lazy. Build
   large folders from the enumeration and defer per-file metadata (3.2).
2. **`NSFileCoordinator` coordinated reads** are needed to see another app's changes on an
   external volume, but pair them with plain/enumerator/POSIX fallbacks (3.1).
3. **`opendir` errno on the iOS file provider is not diagnostic** (returns EINVAL for valid
   folders). Judge readability by `FileManager`, not POSIX.
4. **exFAT copies from macOS**: finish the copy → `sync` → **eject** before unplugging, or the
   directory table isn't flushed and iOS reads stale/partial. macOS also writes `._` AppleDouble
   sidecars (count/inflate directories; hidden by the app but they matter for entry counts).
5. **Astria**: LoRAs are architecture-specific (Flux only composes Flux LoRAs); partner models
   are FaceID-only (~3 images); `prompt[resolution]` is Flux-incompatible; LoRA/PTI tunes require
   `"<token> <class>"` in the prompt; FaceID tunes reject a token (1.4, 1.6).
6. **Local notifications** can't be posted while suspended — use a time-triggered fallback for
   long jobs, re-armed as a dead-man's switch so it never fires while the job is alive (1.10).
7. **A `.sheet` on the root view can't present over the viewer's full-screen cover** (UIKit
   refuses a second presentation from the same hosting controller). Anything that must appear
   "wherever the user is" goes through `ModalPresenter` onto the top-most controller (1.9).
8. **Astria fills `images` progressively** — wait for `num_images`, never take the first
   non-empty array (1.9a).

---

## 10. Where to look (quick index)

| Area | Files |
|---|---|
| Astria client/config/generation | `AIExtend.swift` |
| AI pickers / tune-base model | `AIGenerators.swift` |
| Edit / Create with AI UIs | `AIEditView.swift`, `AICreateView.swift` |
| Create a tune | `CreateTuneView.swift` |
| AI results review | `AIResultsView.swift` |
| AI live activity / notifications | `AILiveActivity.swift` |
| AI jobs, durability, state | `Library.swift` |
| Top-most modal presentation (AI results / creator) | `ModalPresenter.swift` |
| Astria.ai Browser (past generations, save anywhere) | `AstriaBrowserView.swift` |
| Find duplicates | `DuplicatesView.swift`, `PerceptualHash.swift` |
| Compare PNGs (PNG ↔ original/PNG matches, hide or delete) | `PNGMatchesView.swift` (`PNGMatching`, `PNGMatchScanCache`), `PhotoBrowserTests/PNGMatchingTests.swift` |
| Storage / Drive Health | `StorageView.swift`, `DriveHealthView.swift`, `DriveRepair.swift` (rebuild, header probe), `MetadataSnapshot.swift` (backup/restore, orphan audit) |
| Directory reading / large folders | `Library.swift` (`coordinatedContents`, `listing`) |
| Folder filters | `Models.swift` (`FormatFilter`), `FolderView.swift` |
| Folder tags (+ "also the items inside?") | `FolderTags.swift`, `FolderView.tagMenu`, `FolderInfoView`, `mac/photo_browser.py` (`ask_inside`, `tag_items`) |
| Batch crop (one crop on many, "cropped" tag, Last Crop) | `BatchCrop.swift` (`CropSpec`, `BatchCropView`), `PhotoEditorView.swift` (`CropOverlay`), `mac/batch_crop.py`, `mac/crop_window.py` |
| Folder Birthdays mapping (bulk) | `BirthdayMappingView.swift`, `Library.setBirthdays` |
| Move/copy duplicate detection | `DuplicateDetection.swift`, `FileActions.moveItems/copyItems`, `PhotoBrowserTests/` |
| Pure File Transfer mode | `Library.pureTransferMode`, `ContentView.swift` (`PureTransferToggle`), `Thumbnailer.diskCacheEnabled` |
| Downloaders | `LinkDownloadService.swift`, `BunkrWebDownloader.swift`, `MegaDownloader.swift`, `InstagramService.swift`, `FacebookService.swift`, `WebBrowserView.swift` |

## 11. Video editor — `PhotoBrowser/VideoEditor/` (CapCut-parity module, Phase 1)

A non-destructive, drive-resident video editor built to the "Video Editor Module PRD (CapCut
parity)". Phase 1 delivers the storage model and a complete cut-and-export loop: import → main-track
timeline (split / trim / delete / copy / reorder / speed / volume / opacity / crop / rotate / mirror /
canvas transform / ratio / background) → AVPlayer preview → `AVAssetWriter` export into
`VideoEditor/Exports/`. Later phases add transitions, overlays, the audio stack, text/stickers,
keyframes, masks, chroma key and effects — all as **additive** schema fields.

### 11.1 Where things live (one type per responsibility, ARC-1)

| File | Role |
| --- | --- |
| `VEModel.swift` | `project.json` document (`VEProject`, `VEClip`, `VEMediaSource`, …), `VETime` (integer **microseconds**), `JSONValue` + `VEDynamicKey` for unknown-key preservation, `VECanvas` maths, `VENames` sanitising, `VEError` (the only user-facing error model). |
| `VEDriveStore.swift` | `VEDriveLayout` (every path under `<DriveRoot>/VideoEditor/`), `VEDriveStore` (coordinated reads/writes, atomic document save with `.bak`, free space / read-only / FAT32 queries, `drive://` ↔ absolute resolution), `VEDriveMonitor` (2 s reachability poll + error-driven loss), `VEEditorSettings` (`settings.json`, replaces UserDefaults), `VELog`. |
| `VEDocument.swift` | `VEDocument` (undo stack of 200 state snapshots, transactions for gestures, 500 ms/2 s autosave, lock heartbeat, `.bak` recovery, "Rebuild from media"), `VEProjectCatalog` (list/rename/duplicate/delete/sizes/clear caches). |
| `VEMediaService.swift` | Probe by format descriptions (unsupported codecs named), identity (size + mtime + SHA-256 of first/last MiB), import by reference or chunked copy with progress, relink search, throughput measurement, thumbnails (poster + 1 fps strips of 60 frames), waveforms (`.pk`, 10 ms Int16 min/max), 720p proxies. |
| `VECompositionBuilder.swift` | Project → `AVMutableComposition` (A/B main video tracks, A/B embedded-audio tracks, one track per audio lane), `AVMutableVideoComposition` with `VEInstruction`s, `AVMutableAudioMix`; `VELayerMath` (crop → fit → scale → rotate → flip → position, shared with the on-canvas gizmo). |
| `VECompositor.swift` | The one `AVVideoCompositing` renderer (Core Image on a Metal `CIContext`) for preview, export and covers — `VECompositor` (8-bit BGRA, sRGB) and its subclass `VECompositorHDR` (10-bit sources, RGBAh working format, 64-bit half output in BT.2020/HLG); `VEImageCache` for stills/GIF frames; `VEFrameRenderer`. |
| `VEFilters.swift` | `VEFilterCatalog`: the Filters tool's presets as pure `CIImage → CIImage` looks (`VEFilterDef`), mixed with the original at `VEFilter.intensity` via a dissolve. The compositor applies a clip's filter in source pixels, after crop and before placement. |
| `VEExportService.swift` | EXP-3 tiers, pre-flight (missing media, 1.5× space, FAT32 4 GiB, read-only), reader → writer pipeline on a dedicated queue (HEVC Main 10 + BT.2020/HLG tags for HDR), `VEExportMetadata` (the sources' metadata with the **oldest capture date** as the file's creation date, also set as the file-system dates), `renders/` → `Exports/` rename, background task + "export interrupted" notification, optional Photos copy. |
| `VEPlayback.swift` | `VEPlayback` (item swap keeps the playhead, coalesced zero-tolerance seeks ≤ 60/s, frame step, stall → proxy), `VEPreviewView` (player layer + pinch/drag/twist gizmo with centre-line and right-angle snapping). |
| `VETimelineView.swift` | UIKit timeline: fixed centre playhead, pinch zoom (1 min/screen … 20 pt/frame), ruler, filmstrips + waveform overlay, badges, trim handles with ripple and snapping, long-press reorder, cover/add tiles, cut handles. |
| `VEEditorSession.swift` | All edit commands, timeline delegate, import flow, derived-asset queue (2-wide, thermal-aware), relink, cover regeneration, drive-loss wiring; `VEThumbStore`. |
| `VEEditorView.swift` | The screen, tool bars, tool sheets (✓/✕ = one undo step; Speed, Volume, Opacity, Duration, Edit, **Filters**, Ratio, Canvas), project settings (incl. the HDR mode), cover sheet, drive-lost sheet. |
| `VECropScreen.swift`, `VEImportPicker.swift`, `VEExportSheet.swift`, `VEProjectsView.swift`, `VEHost.swift` | Crop UI, Drive/Files/Photos picker, export sheet + progress + completion, Projects screen, host adapter and entry points. `VEHost` shows a **determinate opening screen** (`VEOpenProgressView`): drive check → read/create project → per-file asset warm-up (existing projects) or the launch items' import (new projects) → preview build, so "Edit in Video Editor" never shows a black "Opening…" screen followed by a second "Importing…" pop-up. |

### 11.2 Rules that must survive future changes

- **Nothing in the sandbox.** Every write goes through `VEDriveLayout` paths and `VEDriveStore`
  (`assertUnderDrive` fires in Debug). Preferences live in `settings.json` on the drive. The only
  sandbox state is the host's bookmark. The Photos picker copies its temp file onto the drive
  *inside* the `loadFileRepresentation` handler (iOS deletes it when the handler returns).
- **Sources are never touched.** Drive-native files are referenced as `drive://…` with an identity
  record; moved files relink by identity on open. Files from outside the drive are copied into
  the package's `media/`.
- **Document saves are atomic** (`project.json.tmp` → replace, previous kept as `project.json.bak`)
  and never in place. Unknown JSON keys round-trip untouched (`extra`).
- **One compositor.** Preview, export and covers all render the same `VEInstruction` graph; export
  never consults any live UI state. Stills occupy *empty* time on video track A and are drawn by the
  compositor from the file (`VELayerSpec.imageURL`) — no bundled blank video. If a device ever
  refuses to call the compositor for an instruction with no source tracks, the fallback is a
  one-frame placeholder insert; nothing else needs to change.
- **Colour space follows the media (CAN-7).** `VEProjectSettings.hdrMode` is Auto / On / Off and
  `refreshHDR()` resolves it into `settings.hdr` (Auto = any HLG/PQ video *on the timeline*;
  re-resolved on every import, relink, settings change and on open). SDR projects declare BT.709
  on the video composition, so AVFoundation tone-maps HDR sources before the compositor sees them.
  HDR projects declare BT.2020/HLG and use `VECompositorHDR` (`supportsHDRSourceFrames`, 10-bit
  source formats, RGBAh working format, `kCVPixelFormatType_64RGBAHalf` output rendered into the
  `itur_2100_HLG` colour space); SDR clips and stills are lifted to standard white. Export of an
  HDR composition is HEVC Main 10 with BT.2020/HLG colour tags and a 10-bit 4:2:0 reader output;
  the export sheet's HDR toggle (default = the project's state) can force SDR instead. HDR sources
  no longer force proxies, and the proxies made for them use the 1080p **HEVC** preset (the H.264
  presets tone-map to SDR).
- **Orientation comes from the decoded track, not the source record.** A custom compositor
  receives raw, un-rotated frames; the builder reads `preferredTransform` from the track it
  actually inserted (original *or* proxy — `AVAssetExportSession` keeps the rotation flag rather
  than baking it in) and the compositor orients, then scales to the recorded display size. This
  is what fixed "portrait clip sideways and squished" when the preview was on proxies.
- **Progress is generation-stamped.** `VEEditorSession.importAndWait` tags each import; only its
  own ticks update the overlay and only it may clear it (ticks are separately enqueued main-actor
  tasks, so a late one used to leave "Importing…" up forever). `importFiles` reports per-file
  stages (identity → probe → copy) so a single file still moves the bar.
- **`@concurrent` on the heavy async entry points.** The target builds with
  `SWIFT_APPROACHABLE_CONCURRENCY` (NonisolatedNonsendingByDefault): a plain `nonisolated async`
  function runs on whatever actor *called* it, and the session, playback and export job call these
  from the main actor. `VEMediaService` (probe/import/copy/thumbs/waveform/proxy/frame),
  `VEAssetCache.asset(for:)`, `VECompositionBuilder.build`, `VEExportService.run`,
  `VEExportMetadata.collect` and `VEFrameRenderer.image` are `@concurrent` so they always run on
  the cooperative pool. Keep that attribute on anything new that touches the drive or AVFoundation.
- **Tool sheets are transactions.** `beginTool` → live `updateTransaction`s → `confirmTool` pushes
  one undo entry; `cancelTool` restores the pre-sheet state. Gestures (trim, canvas moves) use the
  same transaction API, so every PRD "one undo step" rule holds.
- **Drive loss.** `VEDriveMonitor` pauses playback and shows the blocking sheet; the document stays
  in memory and saves on reconnect. Any I/O error that is `ENODEV`/`EIO`/`ENXIO` counts as loss.
- **Concurrency.** `VEDriveStore`, `VEMediaService`, `VECompositionBuilder`, `VECompositor` and
  `VEExportService` are `nonisolated`; the document, session and views are `@MainActor`. The
  export pump runs on its own `DispatchQueue` so blocking on the writer never starves the
  cooperative pool.

### 11.3 Not yet built (by PRD phase)

Phase 2: transitions (the cut handles are drawn but tell the user they're coming), overlays, the
audio menu (music/SFX/voiceover/extract audio/fades UI), text, EXP-9 audio-only export. Phase 3:
keyframes, masks, chroma key, adjust/LUTs, effects, canvas images/eyedropper, replace, GIF
export (filters and HDR were brought forward and are built — see above). Phase 4: frame
blending, iPad two-pane, loop, beat detection. The schema already carries placeholders for all of
these (`tracks.overlays/audio/text/…`, `adjust`, `mask`, `chromaKey`, `animation`, `keyframes`,
`transitions`, `beats`).

### 11.4 Tests

`PhotoBrowserTests/VideoEditorTests.swift` covers the document round-trip, time mapping, canvas
sizes, placement maths, names/paths, the sandbox audit, undo/redo and recovery. Render and
performance tests need a device (custom compositors don't run in the Simulator).

## 11b. iOS 27 (27.0 Sep 15, 2026 … 27.2.1 Nov 9, 2026) — what it changes for this app (Nov 14, 2026)

Researched from Apple's release notes and documentation, forum threads and the usual developer blogs.
27.2.1's own note is only "bug fixes and security updates"; nothing in 27.2/27.2.1 is itemised for external
storage, Photos, video or SwiftUI.

**Already in order** (checked): the app uses the scene life cycle and a generated launch screen (both
*mandatory* once built with the iOS 27 SDK — an app without them fails to launch); it doesn't set
`UIDesignRequiresCompatibility` (ignored from the 27 SDK on); no `TabView`, `canOpenURL`, `BGTaskScheduler`
or `layoutMargins` use (UIKit's default view margins are zero on 27.1+).

**Done.**
- **`@State` is a macro in Xcode 27**: a property with a default value may no longer also be assigned in
  `init`. One place did both — `ViewerView.chromeHidden` — and would have stopped the build. Now declared
  without a default. (All 28 other `_x = State(initialValue:)` sites declare no default.) Keep it that way.
- **Video stops after Notification Center.** On iOS 27, anything that makes the app inactive without
  backgrounding it pauses `AVPlayer` and leaves it paused. `VideoPage` notes it was playing in
  `willResignActive` and resumes in `didBecomeActive` (not after a real trip to the background), and
  otherwise makes the play button show the truth.
- **Main-thread work.** Apple restates that with this project's settings an unannotated `nonisolated async`
  function runs on the caller's actor. Audited all 166: most hop with `Task.detached` inside or only await
  the network. Five did their file work inline and were awaited from the main actor — now `@concurrent`:
  `FileActions.scanTransferItems` (the whole source drive walked on the main thread while "Scanning…"
  showed), `FileActions.assetsAlreadyInFolder`, `PhotosBackupImporter.scan`,
  `DuplicateDetection.DestinationIndex.build`, `InstagramService.copyToTemp`.
- The read-only-drive message adds, on iOS 27, that some exFAT drives have been mounting read-only there
  (reported through 27.0.1, unacknowledged; APFS unaffected).

**Known, not done — each needs a build and a device, not a guess:**
- `CLGeocoder` is deprecated since iOS 26 (still works). Replacement: `MKReverseGeocodingRequest(location:)`
  → `mapItems` (iOS 26+). The app's "City, ST" label needs locality / administrative area / country from the
  result, and `MKMapItem`'s new address accessors weren't verified — don't write that blind.
- `BGContinuedProcessingTask` (iOS 26+) would let a drive transfer or a long download keep running in the
  background with a Live Activity — the real answer to constraint #7. Needs the identifier in
  `BGTaskSchedulerPermittedIdentifiers` (a wrong or missing one is a **crash** at `register`), progress
  reporting, one handler per exact identifier, submission from the foreground on a user action; on iOS 27
  `submit(_:)` is deprecated for `submitTaskRequest(_:) async throws` (not from the main thread).
- `AVAssetExportSession`'s `outputURL` / `outputFileType` / `progress` / `cancelExport`, and
  `AVAssetReader/Writer` start/append calls, are deprecated at 27.0 (`export(to:as:)` and
  `states(updateInterval:)` replace the first, iOS 18+). `PHAssetResource.originalFilename` → `filename`.
  All still work; they're warnings.
- `LazyVGrid` can hop when scrolling up on iOS 27 with several grids in one `ScrollView` or per-cell
  geometry feeding state (FB23182374, open). The main grid is one grid, but every cell publishes its frame
  through `CellFramesKey` in the *viewport's* coordinate space, so all visible cells re-report on every
  scroll frame. Measuring in the content's space (plus one scroll offset) would stop that; it touches
  drag-select and auto-scroll, so it wants testing on a device.
- `volumeAvailableCapacityKey` is truncated to three significant digits on iOS 27 (it reads slightly low —
  harmless for the free-space checks).

## 12. exFAT write durability — `DriveWriter` (the "AI folder corruption" fix)

> **Oct 20, 2026 — the library moved to a 4 TB APFS SSD** (copied with Carbon Copy Cloner, metadata
> restored from the phone's backup). Everything in this section and §3.5/§3.6 is exFAT-specific and
> now dormant: `DriveWriter.configureForVolume` picks `.barrier` on APFS, `SpareFolders.pool/remaining`
> return nil unless `syncMode == .full`, Drive Health hides the New-folders section and the 2.2 TB
> advice, FolderView's "can't read this folder" text points at First Aid instead, and Photo Browser for Mac
> (`spare_folders.on_exfat`, cached per volume) neither takes spares nor adjusts names on an APFS
> destination (`plain_name` only caps 255 UTF-8 bytes). Keep the code — the exFAT drive still exists
> as the old copy.

**Symptom (Oct 2026).** `fsck_exfat` on the SSD kept finding `Cluster chain for /X/AI overlaps a
previously allocated cluster`, `Directory /X/AI has zero length` and `Found an unexpected critical
primary directory entry in /X/AI` — mostly in the "AI" subfolders where Astria results are saved,
plus the occasional download folder.

**Root causes (all in our code).**

1. `AIExtend.saveToAIFolder` / `saveGeneratedToFolder` created the "AI" folder with a bare
   `createDirectory` (no flush) and then wrote the JPEG **straight to its final path** with
   `CGImageDestinationCreateWithURL`, then `setAttributes` — three unflushed directory mutations
   per image, none of them atomic.
2. "Keep all" in `AIResultsView` fired one detached task per image, so several writers created
   the same brand-new folder and chose the same "unique" file name at once (the second write
   clobbered the first) while mutating one exFAT directory concurrently.
3. The foreground recovery pass (`resumePendingAIEdits`) ended its `BackgroundTaskHolder`
   **before** saving the images, so a quick app switch suspended the app mid-write.
4. Dozens of other places created drive folders with a bare `createDirectory` — the folder's
   cluster allocation and the parent's new entry sat in the drive's cache until an unplug.

**Fix.**

- `DriveWriter.createDirectory(at:)` — creates the missing levels (it used to flush each new
  directory and its parent; that turned out to be the cause, see "Correction" below). Every drive-folder creation in the app
  (download services, import views, FileActions, Library, the video editor) now uses it; only
  container-side caches (Thumbnailer, DownloadLog, BackgroundDownloader inbox, dup-scan caches)
  keep the plain call. `FileActions.createFolder` (the user's New Folder) uses it too.
- `DriveWriter.shared.writeData(_:to:dates:)` now creates the parent folder inside the actor and
  stamps creation/modification dates on the temp, so the final entry is written exactly once.
  `writeDataUnique(_:named:in:dates:)` picks the non-colliding name **and** writes in one actor
  turn (no suspension between) — concurrent savers can't collide. `writeDataSync` is the same
  temp → fsync → rename recipe for callers that can't await (screenshots).
- The AI saves encode to `Data` in memory and go through `writeDataUnique`; both save functions
  are `async`. `AIResultsView` holds one background window while any save is in flight; the
  recovery pass keeps its window open until the images are on the drive (`defer { bg.end() }`).
- TikTok inbox filing flushes each placed file; the video editor's chunked import copy and the
  Photos-picker staging copy write into a hidden `.pbtmp_` sibling and rename.

**Correction (Oct 10, 2026): never flush a folder.** Folder flushes (`F_FULLFSYNC` on a
directory fd) were themselves breaking folders. Every folder iOS refused to open had been flushed
as a directory right after it was created or while it grew: the AI / Screenshots / Duplicate PNGs
helper folders (flushed at creation and after every commit), the Kardashian member folders (a parent
flush after each of 46k photos), Force Refresh (`thoroughContents` flushed the folder it re-read),
and Photo Browser for Mac v1 on the Mac (flushed each new folder and after every file). The copy rebuild,
which never flushes a folder, produced folders iOS reads. The drive root, flushed on every
backgrounding, stayed fine because, unlike other folders, it has no record inside a parent folder.
Taken together, this points to Apple's exFAT driver writing a stale copy of a flushed folder's own
record into its parent (fsck: "Directory /X/AI has zero length"). `DriveWriter.fullSync` now refuses directories (so
`fullSyncFileAndParent`, `commit`, `createDirectory`, `thoroughContents`, the unzip paths and every
other caller only flush files), and `quiesce` uses a whole-volume `sync()`. The Mac tools
(`safe_transfer.py`, `safe_copy_to_ssd.py`, `rebuild_exfat_folders.py --move`) dropped their
folder flushes too. To confirm on a broken folder: `sudo python3 mac/exfat_inspect.py <folder>`
before rebuilding it (look for `own-entry:` findings: dir-length, valid-length, alloc-flags,
chain).

**Same day, contradicting test:** the user moved (same-drive rename, via the fixed Photo Browser for Mac) the
files of a broken folder into a brand-new, never-flushed folder, and the new folder became
unreadable too. So the folder flush is at most part of it — the damage can travel with the moved
items' own records (or renaming into a folder triggers it). Response, pending inspector output:
the Mac tools now write exactly like the copy rebuild, the one proven method — `safe_transfer.py`
creates every file fresh under its final name (no staging rename, no same-drive rename: a "move" on
the SSD is a fresh copy + Trash), with no fsync at all, `sync()` between items, and a journal in
`.Photo Browser Staging/in-progress.txt` so a file cut off by a crash is deleted on the next run;
`rebuild_exfat_folders.py --move` became `--low-space` (fresh `copy2` copies into hidden
`.<name>.fresh`, each original deleted only after its copy hashes equal and the batch was synced +
`F_FULLFSYNC`'d via a small journal file). The iOS app is unchanged beyond the directory-flush rule
until the inspector shows which record is bad.

**Inspector results (Oct 10) rule out two more theories.** The new unreadable folder (37 items, one
cluster) is structurally clean, its own record and every item's record included — so neither the
flush nor the moved files' records are visibly bad. Location first looked ruled out — but that
run used an outdated list of folders the rebuild had already fixed. With Drive Health's current
list, **all 9 unreadable folders store their contents past 2.20 TB** (2^32 × 512-byte blocks; the
8 TB SSD has data out to 3.94 TB), while every folder the copy rebuild fixed landed below it — and
the one listed folder still broken after a rebuild (Porn/Japanese) is at 2.29 TB. ~200 readable
folders also sit past the line, so the theory under test is a reader that wraps 32-bit block
numbers: a read past 2.20 TB lands 2.20 TB earlier, and what happens to be there decides the
outcome — other files' bytes → EINVAL, zeros → an *empty* folder (Drive Health never flags empty
folders; the Oct 6 "new Finder folders show empty in Files" report fits), another folder's
contents → wrong items. `exfat_inspect.py` now reads those exact spots and predicts each folder's
iPhone view, so the prediction can be checked on the phone. Result: all 9 predicted to fail, but
so were 129 of the 163 other folders past the line that Drive Health reads fine — a plain read
wrap is out. Two refinements are now reported: a **same-ID test** (if iOS derives an item's ID
from a 32-bit block number, a folder past the line shares its ID with whatever item's data starts
exactly 2.20 TB earlier, and only folders with such a twin would break) and a **recency** check
(all 9 were created Oct 5–10, the days directory-flushing writers were in use: is any other folder
that new and past the line readable?). Results: no twins (0 of 9), and 102 folders created since
Oct 5 sit past the line and open fine — so neither explains it. What the 9 do share: every one was
written by a tool that flushed folders at the time (the iOS app from Oct 5 — Kendall, Kylie, Kari
Diviney/Duplicate PNGs; `safe_copy_to_ssd.py` / Photo Browser for Mac Oct 8–10 — the Porn folders; Japanese
is the "NewFolder" of the move test, made by a Photo Browser for Mac window that may still have been running
the old code). The checker now adds the places a flush could leave a mark that it hadn't read: the
FAT entries of each folder's clusters (contiguous folders shouldn't need any), clusters shared with
a file (cross-links), and the writer fingerprint of each folder's own record (attributes, 10 ms
fields, UTC offsets, timestamp pattern), compared against folders made in the same days.
Result (Oct 10): no cross-links, and the folders' FAT entries look like everyone else's. The one
difference is the record's dates: 8 of the 9 were modified after they were created, versus 9% of
the 508 folders made in the same days (87% of those carry an older modified date — copies that
keep the source's date, like the copy rebuild). That is the signature of a folder a tool kept
writing into over time (the app's downloads/rebuilds, Photo Browser for Mac's copies), consistent with the
flush explanation but not proof of it. Kendall and Kylie are also the drive's only folders over
one cluster (~10,000 items), so their straddling entry sets can't be compared with anything.

**Oct 11 — the rebuild test points back to location.** The copy rebuild (fresh files, no fsync) of
the 7 small folders fixed none of the 5 whose copies landed past 2.20 TB (2.97–3.83 TB) and stopped
the errors for the 2 that landed below it (1.08, 1.19 TB) — which also kills the flush explanation.
On the phone: `Porn/Sasha Grey/Sasha Grey` (past the line, predicted "wrong items") shows *older*
content; `Leaks` and its subfolders (past the line) show nothing; `JRG` (list below, photos past)
displays fine. And the earlier objection — "~160 other folders past the line aren't in Drive
Health" — was Drive Health's blind spot: it only flags folders whose read *errors*; one that reads
as empty passes, and its subfolders are never reached. Another user reports the same pair of
symptoms ("Invalid argument" or an empty folder under Apple's exFAT driver, fine under exfat-fuse)
on a 24 TB drive. Working model: the iPhone's driver reads directory clusters past 2^32 × 512 bytes
from the wrong place; file data is read correctly.

The fix is `mac/relocate_folders.py`: for every folder whose list reaches past the line (minus a
1 GB margin), copy the list into free clusters below it (first fit, at least 1 GB under the line),
mark the copy contiguous (NoFatChain, plus a valid FAT chain for readers that follow the FAT anyway),
repoint the folder's stream extension and recompute its entry-set checksum, then free the old
clusters. Lists with deleted entries are compacted (live sets byte-identical, verified) — Kendall's
46k live + 46k deleted sets fit in half the space, leaving room to grow. Dry run by default;
`--apply` unmounts first (so macOS can't write cached changes afterwards), refuses unless
`fsck_exfat -n` is clean and no folder has a broken chain, checks the chosen clusters against every
file's and folder's clusters (not just the bitmap), writes an undo file of every byte it changes
(except the copies, which land in free space), writes in a crash-safe order (copy → FAT → mark used
→ repoint → free old, with F_FULLFSYNC between phases and VolumeDirty set meanwhile), re-reads every
moved folder, runs `fsck_exfat -n` again and remounts. Tested on mkfs.exfat images built with a
test writer that places folders at chosen clusters — including a sparse 2.5 TB image with 1 MB
clusters and the real line — with exfatprogs' `fsck.exfat` clean before and after, every file
byte-identical, nested moves inside a compacted parent, `--only`, and refusals (damaged drive,
"free" cluster in use) leaving the image untouched; `--undo` restores the original tree. Hidden
(dot) folders are left alone unless `--include-hidden`; the drive's top-level list isn't moved.
Because nearly all free space is past the line, new folders (from the Mac or the iPhone) keep
landing there, so rerun it after adding folders; the lasting fix is partitions under 2.2 TB or APFS.
First real run (Oct 11) stopped while planning — nothing written — with "not enough free space"
for a 7-cluster list: the free space below the line is mostly gaps left by deleted photos, and the
tool insisted on one unbroken stretch. Now lists are placed biggest first, contiguous when a stretch
exists and otherwise gathered from the gaps and chained in the FAT (NoFatChain cleared); compacted
lists shrink to what their live entries need plus one cluster (Kendall 14 → ~7); the dry run reports
the free space below the line and its largest gap and refuses up front if the total isn't enough.
A folder path (rather than the SSD's root) limits the run to that folder and its subfolders — the
user ran it on one folder expecting exactly that, and it had planned the whole drive.
The first whole-drive dry run: 179 lists past the line (all of `Leaks`, Kendall, Kim, Kylie,
iMessage, the rebuilt Porn folders, parts of `_CCC SafetyNet`), 598 MB free below the line in 562
gaps (largest 3 MB), 209 MB needed — so the multi-cluster lists land in 3–5 pieces. Compaction now
also keeps every entry set inside one cluster (unused 0x05 filler entries before a set that wouldn't
fit), since sets split across non-adjacent pieces were among the few oddities of Kendall and Kylie
and no readable folder on the drive has one.

**Confirmed (Oct 11).** A trial on the 7 lists under `_CCC SafetyNet/…/Leaks Old`, then the whole
drive (179 lists): macOS's `fsck_exfat` clean before and after, and on the iPhone every folder
loads — Kendall, Kylie, Kim, iMessage, all of `Leaks`, the Porn folders. The location of a folder's
list was the whole story. Keep doing: after adding folders, a dry run of `relocate_folders.py`
(read-only) and `--apply` when it lists anything; new lists grow into free space that is almost
all past the line.

**New folders from spares (Oct 11).** To keep new folders below the line without the Mac tool every
time: neither macOS nor iOS lets a program pick where a new folder's list goes, but a rename or move
within the volume never moves it. `relocate_folders.py --spares N` (mounted: makes the shortfall of
empty folders in `<drive>/.Spare Folders`; then unmounted: moves their lists — and the pool's — below
the line like any other) keeps a stock of ready folders. Every folder the iOS app creates on the drive
goes through `DriveWriter.createDirectory`, which now renames a spare into place (`SpareFolders`,
POSIX `rename` so it can never become a copy; creation/modification dates reset to now); with none
left it makes the folder the usual way and bumps `photoBrowser.foldersWithoutSpare`, which Drive
Health ▸ New folders shows next to the spares left (orange under 10) with "I've Run the Fix on the
Mac" to clear it. `DriveWriter.copyItem` of a folder onto the drive builds it folder by folder with
`createDirectory`, and `DriveWriter.moveItem` (used by FileActions' move fallbacks) does cross-volume
moves through that copy — `FileManager.moveItem` across volumes would make the folders anew. Photo Browser for
Mac does the same through `mac/spare_folders.py`: New Folder and every folder of a copied tree
(including the hidden ".incoming" build folder, which is then renamed into place) take a spare; the
confirmation says how many new folders a transfer makes and whether the spares cover them, and the
result says how many were made without one plus the command that fixes them. Each spare costs one
cluster (1 MB) of the limited free space below the line (~390 MB after the first relocation).
Also a controlled test: `mac/ios_folder_test.py` makes five tiny folders at the drive root that differ only
in how they were written (empty mkdir; fresh file; file moved in; hidden-then-renamed like the
rebuild; macOS `cp` with xattrs, so a `._` file). The iPhone's Drive Health says which fail, and
`exfat_inspect.py --dump` prints each one's raw records field by field for a byte-level diff. The
checker also now flags non-zero bytes after a folder's end-of-directory marker (`after-end-bytes`).

**What this does not cover.** A cable pulled during an active write can still tear the FAT —
exFAT has no journal, which is why "Prepare Drive for Removal…" exists. The fixes shrink the
window to a single in-flight, fsync'd entry and make every folder/file either fully present or
absent. Run Drive Health's deep check after any repair session.

---

## 13. Local Folders — Sync to Local Folder / Retrieve from Local Folder — `LocalSync.swift`, `LocalSyncView.swift` (Dec 6, 2026)

**Asked for:** "Sync to Local Folder… takes a given folder (including its subfolders, thumbnails, tags, social
media downloader info, and all metadata) and clones it to a local iOS folder… viewed and used even if there is no
SSD plugged in… a reciprocal Retrieve from Local Folder that pulls all recent changes made to the local folder onto
the matching folder on the SSD — new subfolders, new tags/metadata, new content downloaded, photos that were
edited, as well as photos that were deleted, or in Harper Murray's case photos that were deemed not her… you also
have to sync the JSON file locally… it updates the SSD and then subsequently the Mac app."

**Not compiled, not run** — written without a Swift toolchain; the comparison and merge rules were checked in a
Python model of the same logic (46 cases). Expect a build pass to find slips.

### 13.1 The idea: the iPhone holds a second, small drive

`Documents/Local Folders` in the app's container is opened as the app's **root**, exactly as the SSD is
(`Library.openLocalFolders` → `chooseFolder`). A synced folder sits there under the path it has on the drive
(`People/Harper Murray` → `Local Folders/People/Harper Murray`). So nothing had to be taught about "local mode":
the grid, viewer, editor, tags, Favorites, Clean Up, Not Her, the downloaders, Recently Deleted
(`Local Folders/.Trash`) and the shared records (`Local Folders/.Photo Browser Metadata/…`) all work there because
they only ever knew "the root". The same relative path on both sides is what makes records kept by
drive-relative path (folder links, the tags a file carries in its attribute) mean the same thing on each.

Getting there and back: the first screen and the waiting-for-drive screen show **Open Local Folders** once a
folder is kept; a folder's ⋯ ▸ Drives & Backup… has **Local Folders…** (the list: size, last synced, Remove from
This iPhone) and, at the local root, **Reopen the Drive** (`reopenDrive`: the drive's bookmark is put aside in
`photoBrowser.driveBookmark` when Local Folders is opened). `rekeyRootIfRemounted` now remembers the last path
**per root** (`photoBrowser.rootPathsByID`, keyed by `LocalSync.rootID`) instead of only for the root opened last
— with two roots to switch between, the drive can remount while the other is open, and the local root's container
path changes with a reinstall (it has one fixed id).

### 13.2 What "changed" is measured against

Per pair, in `Local Folders/.Photo Browser Sync/<id>/`: `pair.json`; `manifest.json` (every file and folder, size
+ modification time, **as the two sides last agreed**); `base-local.json` / `base-drive.json` (each side's app
metadata then, a `MetadataSnapshot` relative to the folder). Without a base, "missing here" can't be told from
"new there" and a deletion could never travel.

`LocalSync.plan` (pure; modelled in Python) per path, `same` = same size and time within 2.5 s:

| here | drive | base | means | done |
|---|---|---|---|---|
| file | – | – | new here | copied to the drive |
| – | file | – | new on the drive | copied here (Sync) |
| edited | = base | yes | edited here | drive's → Recently Deleted, this one copied |
| = base | edited | yes | edited on the drive | replaced here (Sync) |
| – | = base | yes | deleted here | drive's → **Recently Deleted** |
| = base | – | yes | deleted on the drive | removed here (Sync) — to this iPhone's Recently Deleted (§13.2d) |
| edited | edited | any | both changed | both kept: this side's as "name (local copy)" |
| – | edited | yes | deleted here, edited there | the drive's is kept and comes back |
| edited | – | yes | edited here, deleted there | ~~goes back to the drive~~ removed here too (Sync; §13.2d) |

A whole folder removed on one side with nothing changed in it on the other goes as one item. A downloader's hidden
record (`.instagram.json`…) both sides wrote to is **joined** (`joinedRecord`: ids only ever add up), not kept
twice.

### 13.3 The two commands

- **Retrieve from Local Folder** — only the left column's changes go to the drive. Afterwards the manifest becomes
  *this side's listing* (what changed here has been taken; what the drive changed is still seen next time).
- **Sync to Local Folder** — a Retrieve first, **so nothing done locally is ever overwritten**, then the local copy
  is made to match the drive. The manifest becomes what both sides now share.

Both first compare and show what they will do (`LocalSync.Plan.summary`, `.localSyncPrompt`); a run with only notes
to bring into step doesn't ask. Order of a run (`performLocalSync`): conflict renames → drive's Recently Deleted
(`trashItems`, in hundreds) → copies to the drive (`DriveWriter.createDirectory` / `copyItem`: hidden temporary
name, then renamed; dates kept) → (Sync) copies and removals here → metadata → `refusals.json` /
`folder-info.json` → manifest and bases → `syncDriveTags()`.

### 6bv. The Mac window remembers where a folder was scrolled (Dec 7)

Scroll halfway down a folder, open a folder inside it, come back: it is where it was left, not at its top.
`Pane.go` notes the view's scroll value for the folder being left (`_scroll_at`, the last 500 folders, this
session) and, on arriving **by Back / Forward or up from a folder inside** (`leaving` starts with the new path),
asks for it back; arriving any other way starts at the top, and so does a folder about to reveal a file. The
listing arrives and is laid out over a moment, so `_restore_scroll` (a 50 ms timer) waits until the scroll bar is
long enough, sets the value, holds it for six beats while the layout settles, then lets go — at once if the person
scrolls meanwhile; after three seconds it settles for as near as the listing allows. Search results and
collections aren't covered. Run under Qt offscreen with a real `Pane`: Back, Forward and up-to-parent all returned
to the exact value; a fresh visit started at 0.

### 6bw. Media Types — Selfies, Live Photos, Portraits, Panoramas, Slo-Mo, Bursts, Screenshots, Screen Recordings, RAW (Dec 7)

The Photos app's Media Types as a filter in both apps. Photos keeps these as flags in its own library; a file on
the drive has only what's inside it, so **each type is read from the marks an iPhone leaves in the file** — the
same rules in `mac/media_types.py` and `PhotoBrowser/MediaTypes.swift` (**keep the two in step**; the keys are the
same: `selfie live portrait panorama slomo burst screenshot screenrec raw`):

| Type | Told by |
|---|---|
| Selfies | the front camera: Exif LensModel says "front" (or "TrueDepth"), Apple's maker note tag 46 is 6, or a video's `com.apple.quicktime.camera.lens_model` / `.camera.identifier` says so |
| Live Photos | a same-named movie beside the still carrying the still's identifier (maker note 17 ↔ `content.identifier`) — names alone never pair |
| Portraits | Exif CustomRendered 7 / 8 (Apple's Portrait HDR / Portrait), or maker note tag 20 = 2 |
| Panoramas | Exif CustomRendered 6; else a photo *with a camera make* ≥ 2 : 1 and ≥ 4,000 px along |
| Slo-Mo | a video at ≥ 100 frames a second (120 / 240 as recorded) |
| Bursts | Apple's maker note carries a burst identifier (tag 11) |
| Screenshots | Exif UserComment "Screenshot" (what iOS writes); a name with "screenshot" / "screen shot"; or a PNG with no camera that is exactly an iPhone / iPad screen size or carries macOS's `kMDItemIsScreenCapture` attribute. A screenshot is never also one of the camera types |
| Screen Recordings | named `ScreenRecording_…` / `RPReplay_…` / `Screen Recording …`; or no camera named in it and exactly a device's screen size (±1 px on an odd side) |
| RAW | the extension (DNG / ProRAW and cameras' own) — no reading needed |

Nothing is guessed from how a picture looks; **a file whose marks were stripped (a re-encode, a messaging app, a
rendered export — a slo-mo exported "rendered" is 30 fps) is none of these.** 768×1024, 1536×2048 and 1080×1920
are left out of the screen sizes on purpose (any picture might be those), and a PNG with the AI-made comment is
never a screenshot. This is a different, stricter rule than the old Type ▸ Screenshots ("any PNG"), which stays.

- **Mac**: funnel ▸ **Media Type: …** (one at a time, a chip when on, in `filter_summary` / `any_filter` /
  `clear_filters`), files only like Type. Read off the window's thread and kept between launches —
  `photo_browser.media_kinds()` = `_Facts(kind="media-types", lookup_off_thread=True)`, by path + modified time;
  the listing catches up on the specs' timer (`Pane._media_in`). **… in Subfolders Too** runs the scoped search
  `is:selfie` / `is:live-photos` / `is:slo-mo` / `is:screen-recording` … (`Query.media`, `media_kinds_now` — read
  on the search's thread; `-is:…` for not; `needs_tags` / `wants_folders` know about it, or the walk never hands
  the path over). `media_info.video_info` now also keeps a video's `make`, `lens`, `camera_id`
  (`CAMERA_KEYS`). `media_types.read` returns None only when the file can't be opened (not kept, asked again);
  `()` is "read, none of them" and is kept.
- **iPhone**: a **Media Type** chip after Year (`FolderView.mediaType`, `fileMediaTypes`); folders and files not
  read yet are hidden, as under the resolution filters; **at Home it looks through the whole drive**
  (`deepFilterActive`, `DeepInputs.mediaType`). Read in batches (300, or 1,500 drive-wide, with a count in the
  status line) by `MediaTypes.types(for:)` — eight at a time, each time-boxed, kept in Application
  Support/`mediaTypes.json` keyed `path|mtime|size`. RAW is filtered by extension without reading anything.
  It applies to a folder's own listing and to Home, not inside tag / Favorites / search results (like the
  resolution filters).

Tried: the rules on made-up photos (Pillow-written Exif with hand-built Apple maker notes) and on real videos
made by ffmpeg (120 fps, QuickTime make / lens keys, a Live Photo made by `live_photo.make`), and the Mac pane's
filter, chips and search under Qt offscreen. **Not tried: any real iPhone file** — the maker-note tag numbers
(11, 17, 20, 46) and the QuickTime camera keys are from ExifTool's tables, not from files I could read here — and
the Swift is uncompiled. If a type comes up empty on real photos, that mark is the first thing to check
(`exiftool -a -G1 -s file`).

### 6bx. Astria results edited in the full photo editor before they're saved (Mac, Dec 8)

Every result tile in Edit with AI / Create with AI (and the batch window) has a **pencil** top left; it, or
right-click ▸ **Edit in Photo Editor…**, opens the result in the whole photo editor (`photo_editor_window
.EditorWindow(..., draft=…)`). The result isn't on the drive yet, so the editor works in **draft mode**: the
bytes are written to `Application Support/…/AI Drafts/<id>.<ext>` (the Mac only — removed when the editor
closes), and its one button, **Use This Edit**, renders as any save would (`batch_crop.encode_like`, the result's
own format) but writes nothing — the picture goes back as bytes (`draft(data, tags)`) and replaces the tile's
`data`. Overwrite / Save and Upscale are hidden; edit history isn't kept (there's no copy to open again).

The tile then reads **Edited** (orange pencil), the viewer's temporary copy is written again
(`_Reviewed._forget_shown`), and **Save / Save All / the viewer's Save** write the edited picture through the
same `save_edit` / `save_created` (the prompt as typed and the model added as for any result). The edit's tags
("edited", plus "cropped" for a crop) go on once the file exists — `_Result.on_saved`, a tick after the
photo's own tags are carried over so they aren't replaced. Right-click ▸ **Take Back the Edit** returns to
Astria's picture (`_Result.original`). Editing again starts from the edited picture.

Not kept across a quit: a result's edit lives in the window; the pending record that recovers unsaved results
after a crash holds Astria's pictures, not the edits. Tried under Qt offscreen (a JPEG result, a crop + exposure
edit handed back, tags at save, take back); not on a Mac with a real Astria result.

### 6by. Smart Merge — folders holding the same content, gathered into one (Mac, Dec 8)

Tools ▸ **Smart Merge Across the Drive…** (the whole drive the shown folder is on — `Pane.merge_root`) or
**Smart Merge Folders Inside…** (a folder, also on its right-click menu). `content_merge.scan` walks it once:
each folder's own photos and videos (`read_folder`; hidden folders, Recently Deleted, Duplicate PNGs,
.Live Photo Originals and VideoEditor skipped), sizes first — only sizes met in more than one folder are read, and
only their first and last 64 KB (`duplicates.quick_signature`). Two folders are **the same content** when they
share ≥ `MIN_SHARED` (3) files that are ≥ `MIN_SHARE` (30 %) of the smaller one's, or ≥ `MANY` (100) outright; a
file in more than `COMMON` (25) folders (a logo) isn't evidence. Pairs are joined into groups (union–find).

**The recommendation** (`recommend`): a folder holding a downloader's record (`.instagram.json`, `.simpcity.json`
… — new downloads arrive there) first, then a name that isn't a copy's (`copy`, `backup`, `old`, `(1)`, " 2" …),
then the most files, then nearer the top; the card says why. The person can pick another folder of the group
(radio buttons), **Merge Into Another Folder…** (any folder), untick a folder (left out) or the group (left alone);
the plan is worked out again on every change (`plan`) and Details lists every file. **No group is ticked to begin with** (`Group.chosen` False — Dec 8): an unticked card still says what merging it would do; **Select All / Deselect All** (`ContentMergeWindow.toggle_all`) ticks every group found, the ones not shown yet behind Show More too — their plans are worked out as recommended (`_plan_of`, kept in `plans_known`), and a group merged before its card was shown says so when it is (`Group.merged`).

**What a merge does** (`Pane.content_merge` → `merge`): the sources' own files the destination lacks are **moved**
through `rename_tools.apply` (tags, labels, covers, the iPhone's rename journal) — a taken name gets " 2", a Live
Photo's still and movie one name together; a copy the destination already has passes its tags and labels to the
kept one (`TagStore.carry` + `carry_labels`) and goes to the **Trash** — but only after both are read whole and
match by SHA-256 (`verify`; a pair that doesn't is moved in instead — `settle`); a source left empty (nothing but
`.DS_Store` and the copies) goes to the Trash **as a folder**, so Undo puts it back whole. Folders with subfolders
or other files stay; subfolders are never moved. Copies can instead be left where they are (the window's first
menu). **Every Trash item is listed with its reason before the person agrees** (`Plan.removals` → the
confirmation's Show Details), and **one Undo** puts the Trash back, then moves the files back
(`_trash_now(…, also=undo_moves)`; with nothing trashed, `_undoable`).

Tried under Qt offscreen on a made-up drive (two groups; a changed destination; record-holding folder
recommended; a taken name; tags passed on; Trash + Undo restoring both folders exactly). Not tried on the real
SSD: a full read of a big drive's folders is size-only and fast, but the 64 KB reads of every colliding size
may take minutes — Stop is there.

### 6bz. The folder header — a band coloured from the folder's cover (Mac, Dec 8)

`mac/folder_header.py` (`FolderHeader`), between the pane's toolbar and its highlight bubbles: the cover (92 pt,
rounded, a soft shadow), the folder's name, a line of counts (its own photos, videos, folders and bytes —
`count_here`, on a worker thread), **Play** (a slideshow of the listing's photos and videos in the order shown —
`Pane._header_play` → `view_media` + `toggle_slideshow`), **Shuffle** (the same, shuffled), Favorite (the shared
label) and ⋯ (the folder's empty-space menu, `Pane._here_menu`, now shared with the right-click). **The band is the
chosen theme's colours, not the cover's** (Dec 8 — taking the colour from the cover clashed with the themes):
`band_colours(theme)` lays the theme's accent over its background, as much of it (34 % down to 5 %) as still
leaves the theme's text at 7:1; Play is the theme's accent with its on-accent text. Underneath, the header paints
the listing's own top edge (`listing_top`: the content colour, or — for a gradient theme — that gradient's colours
along the listing's top edge, read from `content_css`), so the tint fades out with no seam on any theme. Fades in on a folder change (off
with Reduce Motion). Only real folders (not search results or collections). The highlight bubbles stay right
under it, unchanged.

**Off: View ▸ Folder Header** (`folder_header.ENABLED_KEY` = `view/folder_header`, every window) — the window is
then exactly as before. Taking it out of the code: revert the commit that added it (the only other change is
`context_menu`'s folder branch moved into `_here_menu`). Tried under Qt offscreen, dark and light themes, with
real JPEGs; not on a Mac.

### 6ca. The browse page — tiles before you type (Mac, Dec 8)

`mac/browse_page.py` (`BrowsePage`): clicking into the empty search field (or ⌘F, or **Go ▸ Browse… ⌥⌘B**) lays
a page over the listing (`Pane.show_browse` / `_place_browse` — between the toolbar and the path bar; the stack,
bubbles and header underneath are untouched). On it:

- **Albums and highlights** — an **Albums** tile (`_browse_albums`: the drive's top as icons, every folder) and the
  drive's highlight folders as their bubbles (a second `highlight_strip.HighlightStrip`, read through
  `highlights.default(...).listing(drive)` on a worker thread; click opens, right-click is the bubble's menu);
- **Recent searches** (`_recent_searches`) as pills;
- **Media Types** — the nine of §6bw, each `is:<type>`;
- **Years** (this year and the nine before — `year:N`; not checked for photos, so a year may come up empty),
  **Places** (the place index's most-photographed, `places.summary([drive])`, thread — `place:"<town>"`),
  **People** (named, not hidden, most photos first — only when `people.sqlite3` already exists) and **Tags**
  (`tag_store().counts()`, most used — `tag:<name>`).

Every tile searches **the whole drive** (`_browse_search` ticks the drive scope, then `run_search`). Typing,
Escape, ✕ and going anywhere (`location_changed`) put the listing back. Tiles are painted (`Tile`: rounded, hover
lightens, Tab-reachable with a focus ring), colours from a fixed palette white reads on (`PALETTE`; one word →
one colour, `colour_for`), flowing to the width; the page fades in (off with Reduce Motion).

**Back to it** (Dec 8): wherever a tile, Albums or a highlight leads, a **‹ Browse** button sits beside Back /
Forward and **Back** itself returns to the page (`_from_browse_to` remembers the one latest place and where the page
was opened — `_from_browse`; `back_to_browse`; gone once that place is left), and clearing the search field on a
tile's results brings the tiles back. The page opens only when the person goes to the field (a click, Tab, ⌘F —
`event.reason()`), never when a window opening puts focus there.

**Off: View ▸ Browse Page When Searching** (`view/browse_page`): the search field is then exactly as before (Go ▸
Browse… still opens it on purpose). Taking it out of the code: revert its commit. Tried under Qt offscreen
(dark and light, highlights from `folder-options.json`, tags, recent searches; Albums, typing, a tile's search,
the switch); places and people with real data not tried.

### 6cb. Reframe — moving the camera after the photo was taken (Mac prototype, Dec 9)

The Mac build of `docs/reframe-plan.md` Phase 1: right-click a photo ▸ Edit ▸ **Reframe…**, Photos ▸ Retouch ▸
Reframe…, or the viewer's ⋯ (`Pane.reframe`, `Hooks.reframe`). `mac/reframe.py` does the work (no Qt),
`mac/reframe_window.py` is the window. The iPhone is a "maybe" for later.

- **Depth**: Depth Anything V2 Small as ONNX (`reframe.MODEL`: 99,060,839 bytes, SHA-256 `afb6a5c2…`; Apache-2.0 —
  only the Small model is), downloaded after asking into Application Support/…/Reframe Models, SHA-checked; input
  518 px on the short side, ImageNet normalisation, output relative inverse depth. `distances` maps it to 1…`FAR`
  (8). Focal length from EXIF 35 mm equivalent (`focal_px`), else a 65° view. **The photo's own depth**
  (`own_depth`, pillow-heif's `depth_images`) is offered as an unticked "Use the photo's own depth" — never tried
  on a real Portrait HEIC (no pillow-heif here), so it isn't the default.
- **Render** (`render`): every pixel a point; projected into the new camera; nearest kept per pixel
  (`np.minimum.at`, each point covering 2 × 2 so stretched surfaces don't crack); each covered pixel then looks back
  into the photo (bilinear colour) and is a hole unless the distance there agrees (`AGREE` 6 %) — that's the cut
  at every depth edge, no rubber sheet. One-pixel cracks in smooth surfaces are closed. Depth is enlarged with
  edges **snapped** (`upsample`): a pixel at an edge takes the near or far side, never a distance between.
- **The move** (`View`): the camera orbits the subject (`pivot_of`: the 35th percentile of the middle half), and
  **x / y are measured by what they do on screen** — how far the farthest things slide past the subject, as a
  share of the width (`_camera`) — so a long lens and a wide one move alike (in plain pivot units a 150 mm photo
  lost a third of its picture to a 5 % step). z steps towards the subject. **`BUDGET` 8 %** of the picture made up
  at most: 12 % left visible bands at the subject's edge.
- **Fill — only the holes** (`fill`): PatchMatch (`inpaint.filled_region`, new: unblended, no growing). Holes are
  grown 2 px per 1000 **only over the background beside them** (the photo's own halo), never into the subject's
  outline. A hole whose far side (`_farthest`, which also reaches across a wide strip at the picture's edge) is
  behind the subject is filled with **`avoid`** = everything nearer (new in `inpaint`: those pixels are never a
  source) and the holes not yet filled — before that, a cat's fur filled the sky beside it. Then `_matched` moves
  each fill's local average to a smooth fill from the hole's own background edge (worked ≤ 600 px), so copied
  sky from further off doesn't glow. Measured: Remove Objects' output is byte-identical with the changed
  `inpaint` (`avoid` None takes the old path).
- **The window**: drag (things follow the hand), scroll / pinch to step in or back, arrows nudge (⇧ bigger);
  holes as a checkerboard while moving, filled in at 900 px half a second after it stops (`_Worker`: latest ask
  wins, a new ask stops the fill); **How far** meter; past the budget the move is bisected back to the limit with an
  orange edge; Show Holes (H), Compare (Space), Reset (⌘0). **Save as New** fills again at full size (up to 24 MP),
  saves with `batch_crop.encode_like(…, gain=reframe.gain_through(…))` — the HDR gain map goes through the same
  camera, its holes from what's around (`gainmap.filled`) — + `write_beside` "(reframed)"; tags carried + "reframed".
  `running` / `saving` make Quit ask.
- **Measured here** (Linux CPU, a 1795 × 2397 telephoto cat photo from Wikimedia Commons): depth 0.9 s; renders
  0.06 s at 480 px, 0.2 s at 900 px, 2 s at full size; fill 4 s at preview size, 5–7 s at full size; holes 5 % at a
  2.5 % slide. `fill` checks the kept pixels are exactly the warp's before it returns (raises otherwise).
- **Not done / not tried**: never run on a Mac or with a real Portrait HEIC; no Vision subject mask for hair and
  fur edges (the remaining soft band at the subject's outline); no Astria Flux / Seedream fill (Phase 2); no grain
  laid over fills (PatchMatch copies the photo's own); the move isn't written into the file's metadata.

#### 6cb-2. Camera angle and height — people photographed from above (Dec 9, later)

The use case: a photo taken from above, looking down at someone, makes them look shorter — their head nearer the
camera than their feet, their legs foreshortened. **Most of that is the camera's tilt, not its height**: a camera
turned back to level sees a standing person (near enough a vertical plane) at one scale from head to feet,
wherever it stands. So the main tool is a turn, which needs no depth and invents nothing:

- **Camera Angle** slider + **Level** (`View.tilt`, degrees turned up). Level uses the iPhone's own reading:
  `reframe.gravity` reads Apple's maker note tag 0x0008 (`"Apple iOS\0"`, 00 01, byte order, then an IFD whose
  offsets count from the note's start; three signed rationals) — gravity in the phone's axes, x right, y top, z out
  of the screen (ExifTool names the axes reversed and calls it acceleration: the same numbers). `looked_down` =
  asin(−z/|g|): the back camera looks along −z. **Checked on a real iPhone 13 Pro photo** (the MIT-licensed sample
  in the `heic` crate): 6.2° *up*, and its horizon does sit below the middle. Roll is read but not applied — its
  sign has no real photo to check it against. Without the reading, the slider is set by eye.
- **Up/down is now a camera height** (`_camera`): the camera keeps its angle, steps down, and the picture's centre
  is shifted so the subject stays put (a shift lens). Left/right still orbit. Drag up = lower the camera.
- **Crop the Edges** (default on, `reframe/crop`): what the new camera sees past the photo's edges is cropped, not
  made up — `crop_box`: the largest box of the photo's shape clear of `_beyond` (each pixel's line of sight taken
  back into the photo at the nearest, subject and farthest distances — checked at the subject's alone, a lowered
  camera's top strip was filled with her hair). Only holes inside the box count towards `BUDGET` and are filled;
  the window dims the rest. Off, the wedges are filled and only a small turn fits.
- **Measured** on a ray-traced scene with exact geometry (a 1.7 m board of ten 17 cm bands on a checkered floor
  before a wall, shot from 1.7 m looking down 25°, 26 mm-equivalent): as taken the top band was 1.85× the bottom
  one and height/width 3.14 (true 3.40); levelled 25° every band is 101–102 px (a level camera's are 102) and
  height/width 3.41, 77 % of the picture kept, 0.1 % made up; levelled + lowered, 3.41–3.42. Through the window
  with an iPhone-style maker note (looking down 25°): Level read 25°, the saved photo's bands 99–101 px — with the
  depth model's estimate, not the true depth (a turn doesn't need it).
- **Fixed on the way**, by a real photo of a standing woman (pakutaso.com, free stock, shot at chest height):
  `pivot_of` took the 35th percentile of the middle — the wall behind a slim figure — so every step moved her ten
  times too far; now the 10th. A lowered camera magnifies the floor near it, which the 2 × 2 splat cracked into
  streaks: each point now covers the patch out to its same-surface neighbours (up to `SPAN` 12 px) — a mesh's
  coverage, still cut at depth edges. A hand or a soft outline gets a distance between her and the wall and was
  copied into the wall as a skin-coloured ghost: "nearer" is now also anything `BEHIND` (1.15×) nearer than the
  background beside it. Still visible at the larger moves: a faint pale trace along a leg, a fleck at fingertips.

**HDR** (asked for, Dec 9):
- **Gain-map photos** (iPhones since the 12): the map goes through the same camera and crop
  (`gain_through(…, box)`); measured on the iPhone 13 Pro sample, the moved map lines up with the moved picture's
  brightness r = 0.77–0.81 (the original pair: 0.76; a map only cropped, not moved: 0.73). Writing it back needs
  `gainmap_helper.swift`, **still never compiled** — so on a Mac without it (and here) `hdr == "lost"` and Save
  asks before saving in standard range ("The original keeps its HDR either way").
- **10/12-bit HEICs (PQ / HLG)**: moved and filled at their own depth — `reframe.deep_picture` (16-bit values as
  floats), `fill` works at 0…255 floats (`inpaint.filled_region(as_float=True)`) and puts them back unrounded,
  clamped to the picture's own range (an overshoot had made the brightest pixel brighter than the original's), and
  `batch_crop.encode_deep_like` (split out of `_render_deep`, which now shares `_encode_deep`) writes them with the
  photo's colour description. Measured on a 10-bit PQ HEIC made here: saved 10-bit, transfer 16 (PQ) kept, 659
  distinct green levels (the original 562 — more than 8 bits hold).

#### 6cb-3. Edges round a person (Dec 9, later — after the owner's screenshots: a blocky halo round a head, pale and dark outlines along legs)

Four causes found and fixed, each measured:
- **A ring of holes round every outline, even for a turn alone** (which uncovers nothing): a point covers 2 × 2
  px, so a person spread a pixel onto the wall, and the wall pixel under it looked back at her distance, didn't
  agree and became a hole — then grown and filled. Now a pixel that doesn't agree **looks again** at the distance
  the photo shows there (twice at most); one that truly was hidden still doesn't agree. A 10° turn of a real photo:
  holes inside the kept picture 0.00 %; against the exact warp, error in the edge band 2.62 → 0.72 levels, pixels
  off by more than 24 levels 0.12 % → 0.01 %.
- **Colour bled across edges**: each pixel now takes its bilinear colour only from the source pixels at the
  distance it wants (`_bilinear_at`).
- **Squares in the fill**: `_farthest` was worked on a coarse grid (holes' edges, so fills, came out blocky) — now
  exact, a separable sparse-table max (`_max_along`); and a hole running thinly round a person spans the picture, so
  inpaint shrank it to `HOLE_MAX` and it came back in squares — holes are now filled **a `TILE` (240 px) at a time**
  at full size, sources within `REACH` (half a tile — new `reach` in `inpaint`, Remove Objects keeps 1.5 and is
  byte-identical). Thin holes (narrower than two depth pixels) get a smooth fill from their background side
  (`_smooth_fill`), wide ones patches — measured the same, and much faster (preview fill 0.9 s at 480 px).
- **Measured against a known answer** (`rf_truth`, scratch): the soft-edged cat composited over the beach photo; the
  depth model run on the composite, its outline kept but the layers made flat, so the true new view is the two
  layers moved and composited again. Error (levels, 0–255) in the 10 px band round the outline, side step + lower /
  lower + level: the Dec 9 commit 9.35 / 13.27; now **8.72 / 12.94**. Tried and **left off** because they measured
  worse: placing the edge by colour (`EDGES = "means"`: 9.45 / 13.80; `"guided"`, He's guided filter: 8.93 / 13.37)
  and separating edge pixels into their two sides' colours (`SEPARATE`: 10.84 / 15.20 with "means"). They stay in
  `layers` behind those switches. The cleared strip beside an outline (`HALO`) barely matters (0.5–4 depth pixels:
  8.72–10.43); 1.
- **What's left**: the outline is where the depth model puts it (~518 px across), so at a soft edge — hair — pixels
  of wall move with her and pixels of hair stay on the wall: a faint pale or dark trace. No edge trick fixed that on
  the ruler; it needs the person's own outline — a matte (Apple Vision's subject mask on the Mac through a Swift
  helper, or a matting model) — and the two layers composited with it.

#### 6cb-4. Layers: the subject cut out, the background filled by LaMa (Dec 9, later — "no traces at all")

The owner's bar: no dark or pale trace at any edge. Edge tricks on one layer couldn't reach it (§6cb-3), so Reframe
now works the way compositing does:

- **The cut-out** (`mac/matte.py`): BiRefNet *lite* (MIT; onnx-community's ONNX, 224 MB, SHA `5600024376f5…`, fixed
  1024²) gives each pixel's share of the subject, hair strands included; **her own colours** at the soft edge by
  Forte & Pitié's blur-fusion estimate (`foreground`: radius 2.5 % of the long side, then 3 px) — without it a strand
  keeps the sea it was seen against.
- **Two layers** (`reframe.Layered`): the subject (`F·a`, `a`; its depth carried smoothly past its outline) and the
  background with everything the matte touches taken out, grown by `BG_CLEAR` depth pixels for an out-of-focus
  haze (its depth carried in under the subject). Each layer is moved by its own depth and the subject laid over the
  background with its matte (`_render_layered`) — a strand is half hair and half what's behind it *now*.
- **What's behind her is filled before anything moves** (`ensure_behind`), only as far in as the move uncovers
  (`reach`: each line of sight followed to her nearest and the background's farthest distance), kept between moves,
  marked so it counts as made up. **Filled by LaMa** (`mac/lama.py`; big-lama, Apache-2.0, Carve's ONNX, 208 MB,
  SHA `1faef5301d78…`, fixed 512²) in windows at the photo's own resolution — never shrunk — each starting at the
  topmost pixel still to fill and centred on the strip below it. Patches copied there (PatchMatch, whole or in
  tiles) left seams, a halo round feet and a faint outline; LaMa carries a sea's bands through. The background's
  own gaps: LaMa for anything wider than two depth pixels, a smooth fill for slivers (branches).
- **A turn alone stays one layer** (`Layered.plain`): nothing parts, so the single layer is exact (layers measured
  1.20 levels off the exact warp at edges, one layer 0.72) and nothing is made up.
- **Bugs met**: black copied into a hole beside a cat's shoulder — the background left empty under the opaque
  subject was read as background; such holes are `Rendered.hidden` and never a source (LaMa or patches). A composite
  is clamped to the photo's own darkest/brightest (a PQ HEIC's brightest had risen 0.688 → 0.712).
- **Memory**: onnxruntime's pool kept 7.4 GB after one cut-out; sessions now give memory back
  (`session_for`: pool off; `release()` after each photo / fill) — held 1.2 GB after a whole reframe; the cut-out's
  peak while it runs is ~7 GB (the model's own at 1024²). On a Mac, Core ML is asked for first (not tried here).
- **Measured** (the known-answer scene, levels in the 10 px band round the outline — side step / lowered + level):
  version the owner tested 9.35 / 13.27, made-up 28.3 / 20.3, badly wrong 10.3 % / 15.9 %; now **7.24 / 11.35**,
  made-up **16.0** / 22.9, badly wrong **7.3 % / 13.6 %** (the lowered view's made-up area is a girl's arm hidden behind
  the cat — unknowable). With the true matte instead of BiRefNet's: 8.04 / 11.73 — the model's cut-out is as good as
  the truth here. On real photos (beach, hair against the sea, out-of-focus legs): no fringe, ghost, halo or seam
  left at the sizes checked. **Times here** (Linux CPU): cut-out 14 s, full-size save of a 4.3 MP photo 60 s.
- **Not tried**: a Mac, Core ML, 12–48 MP photos, the portrait BiRefNet (490 MB) for the finest flyaway strands, a
  Seedream / Flux fill on Astria. Three models now download together on first use (~530 MB, asked once).

### 13.2b Kept in step by themselves (Dec 7; never compiled or run)

- **When**: the app coming to the front with the drive open (`PhotoBrowserApp`, 5 s later — which is also
  "the app loads with the SSD plugged in"), a change under a kept folder on the drive
  (`contentDidChange(underFolders:)` → `noteLocalPairsTouched`; the bare `contentDidChange()` too), and a tag
  or label edit (`noteTagsEdited`, 15 s later). `scheduleLocalAutoSync` puts a pending run off again on each
  ask, so a burst is one run; runs keep 30 s apart; **asks made during a run are dropped** — a run writes
  files, tags and the shared files itself, and must not start the next one. (Don't hook `syncDriveTags`'s
  end: its delayed runs come after a sync's own writes and would loop.)
- **What** (`autoSyncLocalPairs`): for each pair of this drive, `prepareLocalSync(…, mode: .both, quiet: true)`
  then `performLocalSync(…, removing: [], quiet: true)` — local changes onto the drive, the drive's onto the
  local copy, the notes merged — saying nothing when the two were already in step.
- **Never automatic: taking anything off the drive.** A pair whose plan has removals isn't run at all; the
  plan waits in `Library.localSyncPending` and the folder screen puts up the usual review
  (`LocalSyncReview`). Once a pair's removals have been shown in a session (`localAutoAsked`) they aren't put
  up again by themselves: the rest of the pair is done and the removals wait for a Sync / Retrieve the person
  starts.
- Local Folders ▸ **Keep in Step Automatically** (`localAutoSyncOn`, on by default) turns it off. Pure File
  Transfer mode and Local Folders being the open root also stand it down.

### 13.2c Moves, and Sync as a button (Dec 10; never compiled or run)

The owner: "the local sync isn't picking up new subfolders… make it run manually — add a sync button."

- **Why new subfolders didn't reach the SSD.** The plan does list a new local folder (`driveFolders`), but the
  usual way one comes about — make a subfolder, move photos into it — read as *the photos deleted from their old
  place* plus *new photos in the new one*. Anything that leaves the drive waits for the review, and a run by itself
  with anything to review isn't run at all (§13.2b): the whole run — new folders included — waited for a review
  that, unanswered, never came.
- **Moves are moves now** (`LocalSync.matchMoves`, `Plan.driveMoves` / `localMoves`, `LocalSync.move`): a file gone
  from one place (deleted here, or inside a folder deleted here) and a new one elsewhere with the same size and
  time — the only such pair on both sides, else matched by name too — is moved the same way on the other side, its
  tags with it (`itemMoved`). Done first in a run (step 1b), so a folder everything moved out of is empty before it
  is ever offered for removal (its review line says so); nothing leaves the drive for a move, so no review. The same
  the other way in a Sync: moved on the drive → moved here, not copied again.
- **Sync is the person's to start.** `localAutoSyncOn` is off by default under a new key (`localAutoSyncChosen` —
  everyone starts off, whatever the old switch said; "Also Sync by Itself" in Local Folders turns it back on). The
  **Sync button** (⟳ in the toolbar of a kept folder or anything inside it, and at the top of Local Folders for all
  of them; Local Folders ▸ Sync All Now): `Library.syncLocalNow` — from the iPhone's own copies it reopens the drive
  first; one folder's plan is shown as ever, several are done at once when nothing would leave the drive and the
  first with removals is put up for review. Plans go out through `localSyncPending` (the screen that pressed Sync
  may be gone once the drive is reopened), picked up by `onChange(of: …id)` and now `onAppear` too.

### 13.2d A true sync: what the drive no longer has goes here too (Dec 12; never compiled or run)

The owner: "I need there to be a true sync between the local folders and the drive. If items are no longer belonging
on the drive, they should be removed from the local drive. Also when items are deleted from the drive, they should
also be deleted from their local counterparts."

The plan already removed a file the drive had deleted — but only when the copy here was exactly as last agreed.
Three ways it fell short:

- **A file deleted (or moved out of the folder) on the drive came back** when its copy here had changed at all since
  the last sync: it read as "edited here after the drive lost it" and was copied back to the drive. Now in a Sync
  **the drive's deletion wins**: anything the drive no longer has that both sides had agreed on goes from here too,
  edited or not (`Plan.localDeletesEdited` counts the edited ones, and the question says so). Retrieve on its own
  leaves such a file be — it never sends back what the drive no longer has; the next Sync removes it. Only a file
  that is **new here** (never on the drive) still goes to the drive.
- **A folder deleted on the drive stayed here** when anything in it had been touched here: it was then handled file
  by file and the emptied folder was never removed. Now a folder goes as one item unless something *new* sits in it
  (`nothingNew`, where it was `untouched`), and any folder the drive no longer has that this run leaves empty — or
  that already was — is removed too (`removeEmptied`, deepest first, after its files).
- **Removals here were final** (`removeItem`). Now they go to the local copies' own **Recently Deleted**
  (`LocalSync.trash` = `.Trash` in the local root, `toRecentlyDeleted`, recorded with `recordTrashed` — the same list
  the Recently Deleted screen shows, restored by its Restore and purged after 30 days). An edit made here to
  something the drive deleted can be had back from there.

The run's result says how many went ("… the drive no longer has went to this iPhone's Recently Deleted"). Nothing
about the drive's side changed: what leaves **the drive** is still listed and agreed to first (§13.3a).

### 13.2e De-sync (Dec 12; never compiled or run)

The owner: "Create a 'de-sync' option that deletes the local iOS folders."

**De-sync from This iPhone…** — a kept folder's long-press menu (from the drive or from the local copies), the
Drives & Backup menu inside a kept folder, Local Folders' ⋯ on each folder, and **De-sync All…** in Local Folders.
It deletes the iPhone's copy and stops keeping the folder (`Library.desync` → `LocalSync.remove(withFiles: true)`,
its manifest and bases with it); **the drive is never touched**. The old "Remove from This iPhone…" was the same
deletion, harder to find and with a blanket warning.

Asked first, in `DesyncSheet` (`desyncPrompt`, a `DesyncRequest`): what goes and its size; then, checked before a
button does anything, **what changed here and hasn't reached the drive** — `LocalSync.unsent(pair)`: the copy
scanned against its manifest (new / edited / deleted files since the last agreement; no drive needed; nil = the copy
couldn't be read, said as such). With anything pending it offers **Sync First** (`syncLocalNow`, which reopens the
drive from the local copies) and the button reads **De-sync Anyway**. Tags, Favorites and captions under the local
paths are forgotten with the copy (`forgetMetadata`); the drive's own are untouched. Browsing the copy at the time
steps back out of it (`path`). The deletion is final, not via Recently Deleted: a de-sync is for freeing the space.
`keptPair(for:)` finds the pair from either root's path.

### 13.2f Sync Now — a true two-way sync, one button a folder, never automatic (Dec 30)

**What was asked.** "Do deep research on how the offline sync can be improved… I want it to be a true seamless sync.
I don't want it to be automatic though, I want there to be a button that says Sync Now when the SSD is plugged in for
each folder. Make it a true two way sync. Also, some of the offline folders are showing as taking up 0kb on the device
even though they are actually taking up lots of space."

The research is `docs/local-sync-research.md` (how Unison, rclone bisync, Syncthing, Dropbox and others reconcile two
sides; what iOS allows with an external drive; how a manual sync should be presented; thirteen checks for a real
iPhone). What follows is what it led to. **Where this section and §13.2b–§13.2d disagree, this one is the app.**

#### The 0 KB folders — and that the sync had stopped syncing

One fault, seen from two sides. `LocalSync.scan` walked with `FileManager.enumerator(at:)` and kept an item only when
its path *string* began with the folder's. An iPhone spells the app's container both `/var/mobile/…` and
`/private/var/mobile/…`, and the enumerator's items needn't be spelled the way the folder's URL was — then no path
began with the folder's, every file was left out, and a full local copy scanned as **empty**. An empty copy is
treated (rightly) as "never synced", so from the *second* sync of a folder on: the record of the last sync was
ignored, the plan was "copy everything from the drive", every copy was refused (the file is there), the folder's
stored figures were recomputed from the empty list — **0 files, 0 KB** — and the manifest was rewritten empty.
Nothing changed on the iPhone reached the drive. The Local Folders list showed that stored figure; it never measured.

- `scan` / `scanSpelled` now **build each path from the names walked through** (`contentsOfDirectory`, folder by
  folder) — nothing compares path strings — and still throw when any part can't be read.
- A folder's size is **measured from its files** (`LocalSync.measure`: `totalFileAllocatedSize`, the space really
  taken) whenever its row or bar is on screen (`Standing`) and after every sync; a copy that can't be read says
  "size unknown", never 0.
- Folders caught by the bug have an empty manifest. Their next Sync Now is a first meeting: what either side has, both
  get; **nothing is removed** (a file deleted on the iPhone meanwhile comes back from the drive — the safe direction);
  files both have are recognised as the same (below) and nothing is copied twice.

This is a diagnosis from the code and Apple's documentation that fits what was seen ("some folders": one synced once
still showed its size). It has not been watched happening on a device.

#### The rules, the same both ways (`LocalSync.plan`)

| this iPhone | the drive | what Sync Now does |
|---|---|---|
| new | — | copies it to the drive |
| — | new | copies it to this iPhone |
| changed | as it was | replaces the drive's — its older version to the drive's Recently Deleted, **shown first** |
| as it was | changed | replaces this iPhone's — its older version to the iPhone's Recently Deleted (it used to be erased) |
| changed | changed | the same bytes → nothing; a downloader's record → joined; else **both kept** ("name (local copy)") |
| deleted | as it was | to the drive's Recently Deleted, **shown first** |
| as it was | deleted | to this iPhone's Recently Deleted, **shown first** (it used to go with only a count) |
| deleted | changed | the change wins: it comes back |
| changed | deleted | the change wins: it goes back (**it used to be deleted here** — "the drive decides", §13.2d) |
| moved / renamed | as it was | moved the same way there, and the other way round |

**A deletion only ever travels to a file the other side left exactly as it was.** That is the rule every careful
synchronizer shares (Unison stops and asks, rclone bisync keeps the changed file, Syncthing keeps it as a conflict
copy), and it closed a real hole: a replace whose copy failed left "edited here, gone from the drive", which the old
rule answered by deleting the edit.

- **The same file under two times isn't a conflict** (`identicalPairs`, `sameContent`): files of one name and size
  whose times differ are read — whole up to 48 MB, three 4 MB samples beyond — and when they are the same bytes only
  this side's time is set to the drive's (`retimes`). Saying "the same" never removes or replaces anything.
- **A folder renamed or moved is one move** (`foldFolderMoves`): when every file under a folder that is gone on one
  side was matched as a move to the same place under one new folder, the folder itself is renamed on the other side —
  its subfolders and notes with it, and no emptied folder left to be asked about (on the drive that husk had held a
  rename up at the review).
- A folder deleted on one side goes as one item only if nothing inside changed on the other; otherwise its files
  decide one by one, and a folder the run leaves empty here is simply taken away (`localHusks`, `holdsNoFiles`).
- **Names**: paths are kept precomposed (NFC) with each side's own stored spelling beside them (`scanSpelled`,
  `actual`) and every file operation uses the side's own — Swift already calls "é" either way the same String, but the
  *bytes* handed to the file system were whichever side's were in hand. A new name the drive already has in other
  capitals is set aside and said (`setAsideCaseClashes`, only when the drive doesn't tell capitals apart); a rename
  that changes only capitals goes by way of a third name (`move`).

#### What keeps it safe

- **Everything that would be removed is shown first — from either side** (`LocalSyncReview`): from the drive, older
  versions on the drive, and now from this iPhone too, each with its reason and a tick. Only ticked items go, only to
  that side's Recently Deleted. `performLocalSync(_:removing:removingHere:)` has no defaults that remove.
- **Most of a folder about to go is said, and nothing starts ticked** (`alarm`): when more than half the files the
  two sides agreed on (and at least ten) would leave one side — what a drive that came up without its files, or a
  folder emptied by accident, looks like (rclone bisync's `--max-delete` is 50 % for the same reason).
- **A drive that stops answering is never read as "deleted"** (`driveAnswers`, `Outcome.lostDrive`): the drive's
  folder is asked for before anything is taken as gone, and a drive lost mid-run ends the run with *nothing* written
  down as agreed — the next Sync Now looks at the two sides as they are and carries on. (The old code checked
  `fileExists` after trashing: on a pulled drive every file "was gone".)
- **Stopping anywhere is safe.** Moves first, then what leaves (only ever into a Recently Deleted), then copies (each
  under a hidden name until whole). A cut-off copy left behind is swept at the start of a later run (`sweep`: older
  than an hour by when it was made). The manifest is written last, only for what succeeded, and the one before is
  kept (`manifest-before.json`).
- Every copy is checked for size and given both dates — modification first, then creation (a copy between volumes
  carries only the first, and setting it drags the second back).
- Free space is checked on both sides before anything starts. The screen stays awake while a sync runs.

#### The engine can be run

`LocalSync.execute(plan, removing:, removingHere:, signal:, hooks:)` is the whole of the file work with no app in it:
the app hands it four hooks (`trashOnDrive` → `trashItems`, `moved` → `itemMoved`, `trashedHere` → `recordTrashed`,
progress). So it was compiled with a Swift 6.2 toolchain on Linux, with stand-ins for the app's own types, and **run
against real folders: 56 checks** — the first sync and the one after it (the 0 KB ground), both directions in one
press, edits, conflicts, identical files, every delete case, moves, folder renames on each side, a folder deleted
while it gained files on the other, the alarm, the cable pulled mid-run, Stop, a lost record, accented names spelled
two ways, capitals, cut-off copies — and **240 rounds of random adds, edits, deletes, moves and folder renames on
both sides**, each of which must end with the two sides identical, nothing left to do, no failed step, and nothing
added or edited lost. Change a rule in `plan` only against that: the harness is in the repository —
`SWIFTC=/path/to/swiftc sh docs/local-sync-tests/run.sh` (`Stubs.swift`, `Tests.swift`; not part of the app).

**What that does not cover**: anything iOS-specific (the two spellings of the container, a drive that doesn't tell
capitals apart, exFAT, a real cable), the app's side of a run (`performLocalSync`: the notes, the records, the
caches), and every screen — those are type-checked against stand-ins and read, never run.

#### The screens — one verb

- **Sync Now, per folder, when its drive is connected.** In Local Folders each row has its own button, the folder's
  measured size and a line saying where it stands, with a mark that isn't only a colour (`LocalSync.Standing`:
  "In step" · "3 to the drive · 1 to this iPhone" · "2 to review" · "4 changes here waiting for the drive" ·
  "can't be read"). At the foot of a kept folder's own screen — on the drive or among the iPhone's copies — the
  same line and button (`KeptFolderBar`); at the top of the iPhone's copies it is Sync All Now. A kept folder's
  long-press and ⋯ menus say Sync Now too. Sync to Local Folder remains for a folder not kept yet.
- **Nothing syncs by itself.** "Also Sync by Itself" is gone, with `autoSyncLocalPairs` and its schedule. What still
  happens unasked is read-only: when a row or bar is on screen, or the app comes forward, where each folder stands
  is worked out again (`keptFoldersMayHaveChanged`, `refreshLocalStanding`, off the main actor) so the line under
  the button is true.
- **No question when nothing is removed** — pressing the button was the asking. The sync runs, shows how far it has
  got in the row and the bar, and says what it did. (The first time a folder is kept there is one question: what it
  will take on the iPhone.) Only a run that would remove something stops for the review.
- **Retrieve from Local Folder is no longer offered** (Sync Now does both directions); `Mode.retrieve` is still in
  the engine.
- Several folders (`Sync All Now`): one after another; one that needs its review waits for the answer and the next
  follows (`localSyncQueue`, `advanceLocalSyncQueue`, `localSyncAnswered`). Pressed among the iPhone's copies, the
  drive is opened for the run and the copies shown again afterwards, in the folder it was pressed in
  (`localSyncReturnsToLocal`, `localSyncReturnPath`).
- **One sync at a time** (`Library.localSyncBusy`: from the press until the last folder is done and every review
  answered). The buttons stand down while it is set, the bar says "Comparing with the drive…", De-sync and
  switching between the drive and the iPhone's copies wait. A plan that needs asking goes to `localSyncPending` and
  is shown by **the screen in front** (`FolderView.takeWaitingSync` — the top of the stack, looked at again whenever
  the plan, the stack or the Local Folders sheet changes; that sheet shows it itself while it is up). Busy with
  nothing behind it (a question that vanished with its screen) lets go by itself (`releaseLocalSyncIfIdle`).
- **The drive is looked for** every four seconds while a bar or the list is on screen (`watchKeptDrive`: the bookmark
  resolved and one `stat`, off the main actor) — iOS says nothing when a drive is plugged in — so the button appears
  when it can be used. Where a folder stands is worked out one folder at a time whoever asks (`localStandingWork`),
  and a row keeps what it said until the new answer is in.
- A folder kept for the first time is written down **before** its first file is copied, with an empty record: a first
  sync cut short leaves a row (finish it with Sync Now, or De-sync it), not gigabytes nothing knows about.
- Should something else be opened while a sync's files are going, nothing is taken off the drive from then on
  (`trashForSync` checks the open root — `trashItems` works on whatever is open), and the notes and the record are
  left for the next Sync Now.

#### Known limits

- A move is matched by size and time (and name when several share them), not by reading the files; a match must be
  the only one of its kind or it stays a copy plus a reviewed removal.
- A file whose time alone changed on one side (same size) is copied again without being read — safe, but an exFAT
  drive whose times all shifted by an hour would re-copy what it holds.
- There is no "last sync" page to reopen: what a run did is said once.
- A row's line counts files only: a folder whose only changes are tags, Favorites or captions reads "In step" until
  Sync Now carries them.
- Was read line by line and type-checked against stand-ins by a second pass, which found — and this fixed — a second
  Sync Now starting during a compare, a review lost when the root changed under its sheet, a row left on
  "Checking…", the drive's arrival going unnoticed among the iPhone's copies, and moves re-keyed one at a time.
- A long sync wants the app left open: whether iOS lets an external drive be read in the background isn't documented.

### 13.3a Nothing leaves the drive without being shown first (Dec 6, later the same day)

**Asked for:** "before EVER deleting something from the SSD when sync'ing, confirm with the user first. Show them
everything that you are deleting and explain to them why they are being deleted."

A plan that would take **anything** off the drive never gets the short question. It gets `LocalSyncReview`, a
sheet that lists every such item — one row each, never a count — with its path, its size and **why**
(`LocalSync.explain`, from what is actually known):

| what is known | what the row says |
|---|---|
| the photo is in the local root's `refusals.json` (`refusedPhotos`) | "You marked it “Not Harper Murray” on this iPhone, which takes it out of her folder." |
| it is in this iPhone's Recently Deleted (`Library.trash`) | "You deleted it on this iPhone on <date>…" |
| a file new locally has its size and time | "It was moved or renamed on this iPhone to “…”. That copy goes to the drive under its new name; this one would go." |
| a whole folder is gone locally, nothing in it changed on the drive | says so, with the number of files — and a list that opens onto every file in it |
| it was edited locally | under its own heading, "Older versions that would be replaced": the drive's older version makes way |
| none of these | only what is certain: "It is no longer in the local copy — deleted, moved or renamed on this iPhone since the last sync (<date>)." |

Every row has a tick (all on to begin with; Tick All / Untick All). The answers are **Remove N from the Drive and
Continue** (the ticked ones, to the drive's Recently Deleted — never further), **Continue Without Removing
Anything** (the rest of the sync goes ahead), or **Cancel**. The sheet can't be swiped away, and closing it any
other way counts as Cancel.

It is enforced where the removing is done, not just in the screens: `performLocalSync(_:removing:)` has no
default — it takes the set of paths agreed to and sends nothing else to Recently Deleted. A caller that hasn't
shown the sheet passes `[]`. What isn't agreed to stays on the drive untouched, keeps its place in the old
manifest (so it isn't mistaken for something new), and is asked about again at the next sync.

Not a deletion, and said in the "rest of this sync" line instead: a downloader's record both sides added to is
rewritten on the drive as the two joined.

### 13.4 Metadata

The app's notes live in `Library`, keyed by absolute path — so both sides' notes are in the same stores, under two
prefixes. `makeMetadataSnapshot(root:)` (the backup's format) taken for each folder gives two comparable,
folder-relative snapshots; they and the two bases go through JSON into `LocalSync.merged(base:mine:theirs:)`:
objects key by key, lists of text as sets, mine wins where both changed (nil = removed).

    forDrive = merged(base-local, local, drive)                       what changed here, onto the drive's
    forLocal = merged(base-local, local, merged(base-drive, drive, local))     (Sync) the drive's changes, mine on top

`replaceMetadata(under:with:was:)` puts a merged snapshot in place of what the stores held under that folder
(the list of stores mirrors `restoreMetadata` — **a new path-keyed store must be added in both**), and stamps
birthdays / highlights / Reviews folders that changed, so the drive's later-wins files (`birthdays.json`,
`folder-options.json`) take the change. Then `persistAllMetadataNow()` → `noteTagsEdited()` and a `syncDriveTags()`
write tags and Favorites / To AI into `shared-tags.json` — **that is how something decided offline reaches Photo
Browser for Mac.**

Outside the generic merge (`LocalSync.unmergedKeys`): folder covers, items' own thumbnails and "Videos at the Top"
go by their stamps, as they do with the Mac (`syncChosenPictures`: the later choice is given to the other side,
each side keeping its own copy of the picture; an automatic cover is never pushed onto the drive); Messages
archives and Access Kardashian state (kept by name) aren't carried.

**Not Her.** Deciding it in the local root trashes the photo there, takes the tag off, and writes
`Local Folders/.Photo Browser Metadata/refusals.json`. On Retrieve: the deletion sends the drive's photo to
Recently Deleted; the tag's removal crosses in the snapshot merge and from there into `shared-tags.json`; and
`mergeRootRecord` lays the local `refusals.json`'s changes over the drive's (three-way, base in
`.Photo Browser Sync/base-refusals.json`) — so Identify Players, Find Jersey Number and the downloader on the Mac
know. `folder-info.json` goes the same way.

**Her other copies on the drive (Dec 6, later).** Asked for: "A Not Her decided locally should take her copies
off an SSD once the local folder is sync'd back to the SSD." Decided on the drive itself, `Library.notHer` takes
her tag off every copy that carries it and removes the copies sitting in another of her folders; a decision made
in the local root could only do that to the copies *there*. So when it comes back:

- `LocalSync.newRefusals` — the pictures in the local root's `refusals.json` that neither the base nor the
  drive's own file has: the decisions the drive hasn't heard of.
- For each, the drive's files that carry her tag (`Library.tags`, any way it's written) are checked for the same
  picture (`Refusals.copies`: picture length first, then the picture key — the test `notHer` uses).
- **Her tag comes off every such copy** (`removeTag`, after the snapshot merge; from there into
  `shared-tags.json` and the Mac).
- **A copy in another folder of hers would be removed too** — and, being a removal from the drive, it is put in
  the review sheet like any other (`LocalSync.adding` → a `Removal` with `outside`), with its reason: "It is the
  same picture as one you marked “Not Harper Murray” on this iPhone, and it sits in another of her folders…".
  Ticked, it goes to Recently Deleted; unticked, it stays — without her tag.

It happens once: the run that carries the decision also brings the two `refusals.json` into step, so the next
run finds nothing new. A sync that is cancelled changes nothing and finds them again.

### 13.5 Thumbnails

Nothing is copied and the cache is untouched: a thumbnail's key is parent folder + file name + modification time
+ size (`URL.thumbCacheID`), all of which a copy keeps — the local copy shows the drive's cached thumbnails at
once. `Thumbnailer.duplicateThumbnails` covers files whose time drifted; capture dates / media specs are
duplicated (`MetadataLoader.duplicateStores`).

### 13.6 What is deliberately careful

- A side that can't be read in full **stops the run before anything changes** (`scan` throws) — a half-listed
  folder would read as deletions.
- A pair whose local copy has vanished (or is empty) is compared **with no base**: everything comes back; nothing
  is trashed on the drive. With no base at all nothing is ever deleted on either side.
- Nothing leaves the drive except through Recently Deleted (30 days).
- An operation that fails (or a run that is stopped) keeps its place in the old manifest: retried next time.
- No local `refusals.json` means "nothing changed here", never "everything was removed here".
- The local root is kept out of iCloud/iTunes backups (`ensureRoot`): the drive is the master copy.

### 13.7 Known limits

A folder renamed or moved **on the drive** after pairing is no longer found (remove the local copy, sync again);
nested pairs are refused; the whole drive can't be a pair; a rename on one side travels as delete + add (the file
is copied again); iOS may stop a very long copy when the app is left in the background (it resumes on the next
run — nothing is half-written).

---

### 6cc. A tidier sidebar, items hidden from the app, and Find Duplicates faster (Mac, Dec 21)

**The sidebar folds** (`Sidebar.toggle_section`): a click on a section's heading (Shortcuts, Locations, Library, HDR
Videos, Labels, Tags, Empty Folders) folds it away or opens it again — Finder's way, the chevron shown on hover and
always while a section is folded. Remembered (`sidebar/collapsed`, by each heading's lasting name — `SECTION_ROLE` —
not its title, which carries a count); HDR Videos and Empty Folders (long lists) start folded (`FOLDED_AT_FIRST`).
Right-click a heading ▸ Collapse All Sections / Expand All Sections. A rebuild keeps what's folded (`_apply_folding`,
never `expandAll`).

**Hide from Photo Browser** (`mac/hidden_items.py`; right-click ▸, Tools ▸ ⇧⌘J; Find Duplicates' and Find
Duplicate PNGs' **Hide**): a file or folder kept on the drive and out of sight in the app — never moved, never
deleted. Kept as `folder_options`' fourth option, `hidden` (drive-relative path → stamp, + hidden / − shown again,
later wins; `FolderOptions.set_many` writes many in one go); the iPhone's `FolderOptions.writeAll` keeps keys it
doesn't know, so the record survives the iPhone's saves (the iPhone doesn't honour it yet — its own Hide is per
device). `PaneModel.filterAcceptsRow` leaves hidden items out of folders, searches and collections unless View ▸
**Show Hidden Items** (`hidden/show`) — the cache per drive is trusted for `FRESH` s, so a listing costs one set
lookup a row. **Library ▸ Hidden Items** (`HIDDEN` collection) lists them, to show again; undoable (⌘Z); renames
carry the mark (`rename_tools._hidden_marks`, folders through `_folder_choices`). Find Duplicates and Find Duplicate
PNGs never offer a hidden item again (`media_files`, `png_duplicates.scan`). A move to another folder (not a
rename) doesn't carry it yet.

**Find Duplicates — what was slow, and what changed** (`mac/duplicates.py`, `mac/duplicates_window.py`):
- The look-alike fingerprints (dHashes) lived in **one JSON file in ~/Library/Caches** — read whole and written whole
  at every look (tens of MB for a big library), and **in Caches, which macOS empties when space runs low** — every
  fingerprint then made again, every photo decoded again. Now **SQLite in Application Support** (`HashCache`,
  `dhash.sqlite`; looked up one by one, written 2,000 at a time; 64-bit hashes stored signed — `_signed`; NULL = not
  a picture). The old JSON is read in once and removed.
- **Exact matches come first** (`scan(early=…)`): they're known after a size + dimensions + first/last bytes pass —
  seconds — while fingerprinting every photo is most of a first look. The window shows them at once ("N exact groups
  shown — Comparing photos… 1,200 of 9,000"); the full list replaces them, ticks kept. Anything trashed or hidden
  meanwhile stays out (`gone`).
- **The last look is shown the moment the window opens** (`keep_last` / `last_look`, `duplicates-last.json` on the
  Mac, 12 looks by folder set + options): only copies still there, unchanged (`Group.changed`) and not hidden —
  then replaced by the fresh look.
- Measured here (200 photos + 60 copies, a fake drive): first look 0.27 s with the exact groups at 0.07 s; the second
  0.07 s. Not measured on the real library.
- **Considered and not done**: hashing HEICs from their embedded thumbnail (or the app's thumbnail cache) would skip
  most of the decoding, but a thumbnail's orientation and tone mapping can differ from the photo's and the cache
  would mix both kinds of hash — it needs measuring on real iPhone HEICs first.
- **Hide** beside Move to Trash: no question asked (nothing is lost) unless every copy of a group is ticked; the
  copies leave the groups; ⌘Z in the main window takes it back (`DupHooks.hide` → `Pane.set_app_hidden(quiet=True)`).
  The status line says what each choice means.
- **Find Duplicate PNGs**: **Hide** beside Move to Duplicate PNGs (`PngHooks.hide`) — the PNG stays where it is.

### 6cd. Liquid Glass on the Mac, and a slightly better look (Dec 21)

**What Apple asks** (HIG Toolbars and Sidebars; WWDC25 sessions 310 "Build an AppKit app with the new design" and 356
"Get to know the new design system"): controls float on a glass layer above the content; related toolbar items
share one glass group, while titles and status text stay off the glass; capsules (radius = half the height) for
buttons and fields; corners concentric with what holds them (inner radius = outer − padding); the sidebar is a glass
panel floating inset in the window, its old "sidebar material" no longer needed; fewer hard dividers; colour kept
for what's chosen.

**What was done** (`mac/glass.py`, on by default; Settings ▸ Look ▸ **Liquid Glass** turns it off — the look before,
exactly; `THEME.glass`, the rules appended in `apply_theme`):
- **The sidebar is an inset panel** (`QFrame#SidebarGlass`, radius 14, 8 px in from the window) and its row highlights
  are concentric with it (`glass.ROW`, 8).
- **The header's tools are grouped in glass capsules** (`Pane._glass_group`): Back / Forward; Filter, Sort, New
  Folder, Tags; the three views (a segmented capsule, the chosen one tinted with the accent); Swap / Split. The
  title, the From/To chip and the search field stay out of the groups.
- **Capsule buttons**, a capsule search field, rounder menus and tooltips, softer dividers (hairlines at 6–7 % instead
  of the border colour) on the header, path bar, status bar and action bar.
- **The toast is a floating glass capsule** (`glass.toast_sheet`).
- The glass is imitated, not real: Qt has no live blur or refraction behind a widget, so it's the theme's own colour
  lit from above (a gradient) with a fine bright edge. Nothing is drawn over photos or videos.

**Next, if wanted** (not done — they need a Mac to try): real glass through the Swift library the viewer already uses
(`NSGlassEffectView` on macOS 26, `NSVisualEffectView` before) behind the sidebar, which also needs every Qt widget
above it see-through; the listing scrolling *under* a see-through header (Apple's scroll edge effect) rather than
stopping at it.

### 6cl. Rename as IMG_ and MOV_ by Date — a folder's files given camera names, oldest first (Mac, Dec 31)

**What was asked.** "Create a function in the Mac app that renames all files in a folder. All videos are renamed to
MOV_*, starting with MOV_0001 for the oldest videos, and IMG_* for images, with the oldest ones starting at IMG_0001.
All EXIF data, tags, and original dates and metadata are retained."

**Where.** Right-click a folder (or the empty area inside one) ▸ **Rename as IMG_ and MOV_ by Date…**, and File ▸ the
same. `rename_tools.camera_plan(folder)` makes the plan, `rename_window.CameraRenameDialog` shows it — every new
name beside the name it replaces, with the date it was ordered by — and `Pane.rename_camera_style` applies it
through `apply_bulk`, as every other rename.

**The order** is the capture date inside each file (`facts`: a photo's EXIF, a video's own creation date), else the
file's modification date; two of one second go by the names they have. The window says how many had no date inside.
Photos and videos are numbered separately, four digits (more when a folder holds over 9,999). Extensions stay as
they are, capitals included.

**Nothing but names changes** — which is what keeps everything: a rename leaves a file's bytes (its EXIF, GPS,
captions, everything inside), its created and modified dates and its extended attributes exactly as they were, and
`apply_bulk` re-keys what the app keeps by path (tags, Favorites / To AI, a video's cover, hidden marks, People) and
writes the drive's `renames.json` for the iPhone. The test checks it by SHA-256, both dates and the EXIF read back.

**What belongs together stays together** (the part a plain "number everything" gets wrong):
- a **Live Photo's movie** takes its photo's name (`IMG_0005.HEIC` + `IMG_0005.MOV`) and isn't counted as a video —
  by matching identifiers (`live_photo.motion_for`), never by name alone; the live index learns the new names at once;
- a **RAW and its JPEG** (photos of one name) share a number, placed by the date inside whichever can be read;
- an edit's **sidecar** (`.aae`, `.xmp`, `name.jpg.xmp`) and a **video's cover picture** (`clip-Cover.jpg`,
  `item_covers.sidecars`) go by the new name of what they belong to.
Documents, hidden files, records and folders are left alone; "Folders inside too" numbers each folder by itself.

**Safe to run again, and in the wrong order**: a file already rightly named isn't touched; names that trade places
(old camera names out of date order) are traded by `apply_bulk`'s passing names; a new name held by something that
isn't a photo or video stops the plan before anything is renamed. One Undo puts every name back.

**A caution it says, not a refusal**: a folder holding a downloader's record (`RECORD_NAMES`) is a download folder —
those know their files by name, so a later Get New may fetch a renamed one again.

Run here: `python3 mac/tests/rename/test_camera_names.py` (20 checks on real files) and `test_camera_window.py`
(9, headless). Not run on a Mac: creation dates (Linux has none to compare — macOS keeps them across a rename),
real HEIC Live Photos, and the menus.

### 6ck. Find Screenshots — every screenshot in folders and the folders inside them (Mac, Dec 29)

**What was asked.** "Also create the ability to find all Screenshots in folders + subfolders."

Find RAW Photos' twin (§6ci), and now one function for both — `Pane.find_media(folders, kind)` with the table
`Pane.FINDS` (`find_raw`, `find_screenshots` call it): right-click a folder ▸ **Find Screenshots**, a folder's
background ▸ Find Screenshots in This Folder, several folders selected ▸ **Find Screenshots in These N Folders**
(looked at as one — and Find RAW Photos takes several now too), Tools ▸ Find Screenshots. A results page named
"Screenshots — “Folder” and the folders inside it", a closing toast with the count and what they come to, Back to
return, the field showing `is:screenshot` to narrow.

- **What a screenshot is** is the Media Type filter's own rule, unchanged (`media_types.photo_types`, §6bw — the
  iPhone's `MediaTypes.swift` goes by the same): the "Screenshot" note an iPhone or iPad writes into its own; a name
  that says so ("Screenshot 2026-01-04 at 10.12.31.png", "Screen Shot…"); a PNG with no camera in it at exactly a
  screen's size; macOS's own screen-capture mark. A picture made by AI at a screen's size isn't one, nor a graphic at
  some other size, nor a **screen recording** (that is `is:screen-recording`).
- **What it opens.** Unlike RAW, a screenshot can't always be told by its name, so a photo's header is read — once:
  the answer is kept in the facts store ("media-types", by path and modified time), so a second Find of the same
  folder is only the walk. Three things are now said without opening anything (`Query._matches_media`): a **video is
  never** a screenshot, a Live Photo, a portrait, a panorama, a burst or RAW (`media_types.ONLY_PHOTOS` — it used to
  have its `moov` parsed to find that out), a **photo is never** a slo-mo or a screen recording (`ONLY_VIDEOS`), and
  a photo **called** a screenshot is one (`media_types.named_screenshot` — `photo_types`' own first rule). A file
  that is neither is none of them.
- Measured here on made-up files: the four kinds found in a folder and two levels down, nothing hidden, none of the
  five look-alikes (a camera photo, a graphic, an AI picture at a screen's size, a recording, a text file called
  Screenshot); only the five photos whose names don't say were opened; several folders as one. Untried on a real
  library — how long the first Find of a hundred thousand photos takes on the SSD isn't known (a header read each).

### 6cj. Locations and street names in the search (Mac, Dec 29) — `mac/streets.py`, `mac/streets_window.py`

**What was asked.** "Add locations and street names to the search functionality."

**Where it stood.** The search already knew *towns*: `place:` / `city:` / `state:` / `country:` / `near:` /
`is:located`, and a plain word matched a place "already read" (§6al). Two things were missing. Nothing knew a
**street**; and a plain word only found photos whose GPS had been read some time — by the iPhone (the drive's
`places.json`) or by an earlier `place:` search — with no way to simply have a folder read, and nothing in the search
field to say any of it existed.

**What there is now.**

- **Tools ▸ Read Locations and Street Names…** (also a folder's right-click, and the search filters' Street menu;
  `Pane.read_streets`, `streets_window.StreetsWindow`) for a folder and everything inside it, with two buttons:
  - **Read Locations** — the GPS inside each photo and video, read once (`Streets.scan(naming=False)`). It fills
    `places`' index by the same read (`bin_now`), so plain words then find photos by town, and files `places` already
    knows to have no location aren't opened. **Nothing leaves the Mac.**
  - **Read Locations and Name Streets** — the same, then each spot's street, neighbourhood, landmarks and postcode.
- **A spot** is a file's GPS to three decimals (`spot_of`: about 110 m), where a `places` bin is two (about 1 km — a
  town's worth). Each spot is named once, however many photos were taken there.
- **The names come from Apple's geocoder** — `geocode_helper.swift` run with `streets` (thoroughfare, subLocality,
  areasOfInterest + inlandWater + ocean, postalCode, and the placemark's own name when it isn't just the address).
  There is no street table small enough to ship (the offline town table is 20 MB; the world's streets are tens of
  gigabytes), and this is the geocoder the place names already use. **What is sent is said in the window before
  anything is**: a spot's coordinates rounded to three decimals — never a photo, a file name or a date — and only when
  the person presses that button. A search never asks the geocoder anything.
- **House numbers are not kept**: a spot is a hundred metres across, and a number would claim more than is known.
- **Kept on the Mac only** (`Application Support/…/streets.json`: `fileSpots` keyed as `places` keys files, `spots` →
  [street, neighbourhood, landmarks, postcode, name]). Never on the drive: it is a list of where photos were taken, to
  the street. The feature costs nothing until used — `streets.in_use()` is checked before the file is ever loaded.
- **The pace is Apple's**: one request every 1.2 s (the helper's), the most-photographed spots first, saved every 25,
  with the time left shown. A refusal (throttled, offline) is waited out 20 s and the same spot asked again, three
  times; then the run ends and says so — what was named is kept and the next run goes on from there (the button then
  reads **Name the Rest**). `caffeinate` while it names; `running` so Quit asks.

**The search** (`photo_browser.Query`, `STREET_KEYS`):

| typed | finds |
|---|---|
| `street:rivoli` · `street:"abbey road"` (also `road:`, `address:`) | photos taken on that street |
| `area:soho` (also `neighborhood:`, `district:`) | …in that neighbourhood |
| `landmark:louvre` (also `poi:`, `venue:`) | …at that landmark, park, water or named place |
| `zip:75001` (also `postcode:`) | …in that postcode (by its start, spaces ignored) |
| `place:rivoli` · `location:…` | any of the above, or the town / region / country as before |
| `rivoli` · `"abbey road"` | files called that **and** photos taken there — when some street already read has the word |

`street:` and its kin read a file's GPS if it never was (`spot_now`, as `place:` does) but only ever *look up* names;
a plain word reads nothing. A search for a street before any was read says so in the empty pane ("No Street Names
Yet", with the command's name) instead of a bare "No Results".

**Suggestions** — what makes locations findable without knowing the syntax. The search field's completer offered
only recent searches; it now also offers every place with photos and every street and landmark read, written as the
search writes them (`place:"Paris, France"`, `street:"Rue de Rivoli"`) — type "rivo" and it is there
(`Pane._fill_suggestions`; gathered off the window's thread on the field's focus, `_load_where`, good for 90 s). The
filters menu has **Place ▸** (Has a Location / No Location, the places with the most photos) and **Street ▸** (the
streets, Landmarks ▸, and the Read… command). The field's tooltip lists the place and street words. The viewer's Info
has a **Street** row under Place when the spot was named.

**Measured here** (a stand-in geocoder answering from a table; photos given GPS with ExifTool): 26 engine checks —
Read Locations asks the geocoder nothing; four spots take four requests, none with more than three decimals, the
most-photographed first; a second run reads and asks nothing; a refusal is waited out and asked again; a geocoder
that keeps refusing ends the run with its reason; Stop; every key in the table above, negation, phrases — and 23
window checks (the buttons, Stop then Name the Rest, the suggestions, the menus, nothing written to the drive).
**Not run on a Mac**: the helper's `streets` mode (it type-checks against stand-ins for CoreLocation), how often
Apple throttles a long run, and what `areasOfInterest` really holds for ordinary streets.

**How long it takes**: about a spot a second, and a photo library's spots are far fewer than its photos (a day in
one place is a handful). A library taken at 5,000 different spots is about an hour and three quarters of naming, in
the background, stoppable.

### 6ci. Find RAW Photos — every RAW photo in a folder and the folders inside it (Mac, Dec 29)

**What was asked.** "Add the ability to find all RAW photos in a given folder + its subfolders."

Right-click a folder ▸ **Find RAW Photos** (a folder's background ▸ Find RAW Photos in This Folder; Tools ▸ Find RAW
Photos for the selected folder, else the one on show) — `Pane.find_raw`. The answer is an ordinary **results page**
(so everything a results page does works on it: select all, move, tag, Show in Enclosing Folder, sort by size), titled
"RAW Photos — “Folder” and the folders inside it", with a toast when the looking is over: "214 RAW photos in “Trip”
and the folders inside it — 6.2 GB in all." Back returns. The search field shows `is:raw` scoped to that folder, so
it can be narrowed on the spot (`is:raw in:day2`, `is:raw date:2024`).

- **RAW is told by the extension alone** (`media_types.RAW_EXTS`: DNG — which is what an iPhone's ProRAW is — and
  cameras' own: CR2, CR3, NEF, ARW, RAF, RW2, ORF, SRW, PEF, SR2, 3FR, ERF, NRW, RAW). `Query._matches_media` used to
  read every photo's header for `is:raw` as it does for `is:selfie`; RAW now opens no file, so a folder of a hundred
  thousand files is one walk.
- `kind:raw` (and the Kind menu's "RAW photos") knew eight of those extensions; it knows all of them now
  (`KIND_EXT["raw"]`).
- `SearchRun` carries a `named` title and a `done(count, bytes)` told once — how a command gives its results page a
  name and a closing line; `find_media` (§6ck) is what uses them.

### 6ch. Clip Video — a stretch of a video as a new one: cropped, sized, with stickers (both apps, Dec 23)

**What was asked.** "A video clipping feature to both the iOS app and Mac app… clip portions of videos — there should
be no limit to the length of the clip, the user should be able to freestyle crop the clip as they please, select the
output resolution and FPS, and add stickers to the video (the same sticker functionality from the photo editor). The
clip editor should have a slick UI/UX and should be easy to use."

**What it is, on both.** One screen: the video playing with everything drawn *on it* (the crop box; the stickers), a
filmstrip under it with two yellow ends for the stretch, and the choices beside / under it. Save writes a **new
video beside the original** — "<name> (clip).<ext>", never over a file that's there; the original is never touched.
The clip keeps the video's capture date and details and both file dates, gets the video's tags, and the tag
**"clipped"** (`video_clip.TAG` / `VideoClip.tag`). The same choices on both: any stretch (shortest 0.1 s, longest the
whole video), a crop that is free or held to a shape, the shorter side (As Cropped / 720p / 1080p / 1440p / 4K — larger
than the video is allowed), the frame rate (the video's own / 24 / 25 / 30 / 50 / 60), sound on or off.

**Where.** Mac: right-click a video ▸ Edit ▸ Clip Video…, Video ▸ Clip Video…, the viewer's ⋯ (opens on the moment the
video is at — `Hooks.clip_video`). iPhone: the viewer's ⋯ ▸ Clip Video… (likewise) and a video's long-press ▸ Clip
Video…; not for WebM (AVFoundation can't open it), not in Pure File Transfer mode.

**The arithmetic is shared** (`mac/video_clip.py` ↔ `VideoClip` in `PhotoBrowser/VideoClipEditor.swift` — keep the two
in step): the crop is **fractions of the picture as shown** (after the video's own turn), top-left origin;
`crop_pixels` / `cropPixels` makes it whole even pixels inside the picture; `out_size` / `outSize` brings it to the
shorter side asked for **by the shape as drawn, not as its whole pixels came out** — a 9:16 box on a 1080-line video
is 607.5 wide and is cut as 608, and 1080p of *that* came out 1080 × 1918 until the size was worked from the fractions
(found by the window's test). **Stickers are placed as fractions of the cropped picture**, so the Stickers side shows
the clip as it will be and a sticker stays where it was put when the size changes.

#### 6ch-1. The Mac — `mac/video_clip.py` (engine), `mac/clip_window.py` (window)

- **One ffmpeg pass** (`command`): `-ss` / `-t` before the input (exact to the frame — checked: the clip's first frame
  is the video's frame at the start asked for, and differs from the next one), `crop`, `scale` (Lanczos), `fps`, and
  the stickers as **one transparent PNG the clip's own size** laid over (`overlay`). Encoders are
  `video_tools.encoders`' ladder (the Mac's video hardware first, HEVC over 1080p and for HDR), run through
  `video_tools._stream` with its EARLY rule (a failure in the first 2 % hands on to the next encoder; a late one
  doesn't restart), started through `children`. Written as a hidden `.<name>.clipping.mp4` and renamed, so the clip
  only ever appears whole; Stop leaves nothing behind.
- **A sticker's colours come out as drawn.** The PNG is RGB; the video is YUV. The sticker picture is converted **by
  the video's own matrix** (`matrix_for`: its tag, else BT.709 for HD and BT.601 below — what a player assumes) and the
  video's own numbers are **never converted**. Measured: a (230, 40, 110) square comes back (230, 38, 110) on a BT.709
  video and (228, 38, 110) on an untagged 640 × 480 one; a half-clear one blends to within 5 of the arithmetic; the
  picture round the stickers is unchanged (mean difference < 1 of 255).
- **HDR.** Without stickers and with Keep HDR an HDR video stays HDR (10-bit HEVC, its own primaries / curve / matrix).
  **With stickers it is brought to standard range** — a sticker is a standard-range picture and ffmpeg has no way to
  lay it into PQ / HLG at "ordinary white" — through `frame_export._ffmpeg_filters` (`hdr_lut`, never `zscale`), the
  stickers laid over in RGB, then BT.709. The window says so.
- **The window.** The picture is **the player's own frames painted by the window** (`QMediaPlayer` → `QVideoSink` →
  `_Canvas`): a video *widget* can't be drawn over, and a crop box and stickers have to be. Without Qt's player the
  frames are ffmpeg stills (no playing, all else the same). Two sides: **Trim and Crop** (the whole picture, the box
  with corners / sides / middle to drag — `batch_crop`'s `moved` / `side_moved` / `resized`, the photo crop's own) and
  **Stickers** (the cropped picture; `photo_text` layers — the photo editor's packs, sayings, logos, the person's own
  through `sticker_window.StickerPicker` / `StickerMaker`, emoji, plain text, the Snapchat caption — with one blue dot
  that sizes and turns). The strip (`_Strip`) draws ffmpeg stills (`frame_export.frame_image`, the next key frame when
  they're far apart), two ends, the playhead; **Zoom the strip to the stretch** shows the stretch and a little each
  side, for setting ends finely in a long video. Play goes round the stretch. Start / End can be typed (1:02.50).
  Keys: Space, I / O (set an end where the video is), ← → a frame, ⇧← → a second, ⌫, ⌘Z / ⇧⌘Z — **⌘Z is claimed from
  the menu bar** (`ClipWindow.event`, the viewer's way, §6bd-2) or it would undo something in the main window.
  `running` is set while it saves (Quit asks); a free-space check before a save that may not fit; `caffeinate`.
- **Measured here** (ffmpeg 6, synthetic clips): 17 engine checks (`the stretch`, crop, sizes incl. 4K, 60 fps, sound
  off, both sticker colours, a sideways video, HDR three ways, Stop, a plan past the end put right, progress) and 26
  window checks driven by real mouse events (drag the ends, click to look, I / O, typed times, drag a corner / a side /
  the middle, a shape, undo / redo, four kinds of sticker, drag one, size it by the dot, sliders, save → 1080 × 1920 at
  60 fps with sound, Stop). **Not run on a Mac**: VideoToolbox encoding, HDR on a real iPhone video, how smoothly
  `QVideoSink` plays 4K.

#### 6ch-2. The iPhone — `PhotoBrowser/VideoClipEditor.swift` (never compiled or run)

- **`VideoClip`** (`nonisolated`; reading and export `@concurrent` — CLAUDE.md constraints 1 and 13). The export is one
  `AVAssetExportSession` over an `AVMutableComposition` holding just the stretch (and its sound, if wanted).
  **Without stickers** the frame is only moved by a layer instruction — the track's own turn, brought to the origin,
  the crop's corner to the origin, the scale — `MediaEditing.upscaleVideo`'s path. **With stickers** each frame goes
  through Core Image (`AVMutableVideoComposition(asset:applyingCIFiltersWithHandler:)`, `enhanceVideo`'s path):
  cropped *by fractions of the frame it is handed* (so it holds whatever size the frame arrives at), scaled (Lanczos),
  and one ready-made picture of every sticker laid over it.
- **That picture is the photo editor's own work**: `EditPipeline.stickerStage` (made non-private for this) over a clear
  picture the clip's size, rasterised once. So a sticker — its place, turn, opacity, shadow or glow, a Snapchat
  caption's bar at the clip's own width — is drawn on a video exactly as on a photo. The screen uses the photo
  editor's own `StickerItem` / `TextOverlayItem` and its own overlays, `StickerOverlay` / `TextOverlay` (no longer
  `private`), pickers (`ChristmasStickerPicker`, Cheeky, `StickerMakerView`, From Photos) and its Cut Out, Effects,
  Opacity, Shadow / Glow controls. **A change to how a sticker is handled or drawn in the photo editor reaches the
  clip editor too.**
- **HDR** (most iPhone video): the Mac's rule, `VideoClip.keepsHDR` — kept only when Keep HDR is on **and nothing is
  drawn on the clip** (BT.2020 with the video's own curve, HEVC, the layer-instruction path that `upscaleVideo`
  already keeps HDR through). With stickers or words, or Keep HDR off, the clip is BT.709, said outright in the
  composition's colour properties. Keeping HDR *through* the Core Image path was written first and taken back before
  it shipped: `MediaEditing.enhanceVideo` already refuses HDR on that path ("Core Image would tone-map"), and a clip
  that came out half HDR, half not would be worse than one that is plainly standard range. It can be opened up once
  someone has looked at it on a real iPhone. HEVC also for anything over 1080p or longer than 4096 on a side.
- **The screen.** Top: Cancel · the clip's size, rate and length · Save. The picture: on **Crop** the whole video with
  `CropOverlay` (the photo editor's box; Freeform, Original, 1:1, 4:5, 9:16, 16:9, 3:4, 4:3); on every other side **the
  clip as it will be** — the player sized and offset so only the crop shows (`croppedPicture`), stickers and words on
  it, theirs to move on Stickers / Text. Under it: play (round the stretch), frame back / forward (hold to repeat),
  the time, mute; `ClipStrip` — one gesture over the whole strip that decides as it begins whether it has the start,
  the end or the playhead (and keeps the finger's offset from the edge, so an end doesn't jump under it); Start and
  End with a frame earlier / later each. Panels: Trim (Start Here, End Here, Whole Video, Zoom Strip), Crop, Stickers,
  Text, Output (Size, Frames, Sound, Keep HDR). `ClipPlayback` seeks exactly and **one seek at a time**, always the
  latest asked for.
- **Saved through `DriveWriter`** (`uniqueURL` → `tempURL` → `commit`), a `BackgroundTaskHolder` held across it, Stop
  in the progress card. Then `copyTags`, "clipped", "cropped" if it was (`CropSpec.isTrim`), `markEditedInApp`,
  `contentDidChange(under:)`, a toast.

#### 6ch-3. A read-through before it shipped, and what it changed

The iPhone file can't be built here, so it was read line by line against the app's own declarations and run through
a Swift 6.2 type-checker and SIL diagnostics **against hand-written stand-ins for Apple's frameworks** (which proves
the file agrees with itself and with the app's types — not that every Apple signature is right). No compile errors;
these were found and fixed, on the Mac too where it had the same arithmetic:

- **No limit on the longer side.** A thin strip at "4K" asked for 38,400 × 2,160. `out_size` / `outSize` now holds the
  longer side to 8192 (`LONGEST` / `VideoClip.longest`), and anything longer than 4096 goes to HEVC whatever its
  shorter side (H.264 won't take it).
- **A capture date could be stripped and not put back** (iPhone): the creation-date items were removed before it was
  known the date could be read. Now it is read first (as a date, else as its text) and removed only to be re-stamped.
- **The clock mis-rounded** (both): 7.996 s read "0:07.00". Worked in hundredths now.
- **The End handle showed a frame that isn't in the clip** (both): it looks at the last frame before the end.
- **A cancelled touch on the strip kept its hold** (iPhone): `@GestureState touching` lets `hold` go when a touch ends
  without `onEnded`, or the next touch moved whichever end the last one had.
- **Looping** (iPhone): one rewind at a time (`rewinding`), and the video running out is told by
  `AVPlayerItemDidPlayToEndTime`, not by the player standing still (iOS pauses a player for its own reasons).
- **The screen was redrawn 30 times a second while playing** (iPhone): only `ClipStrip` and `ClipTime` read the
  position now.

Still for a device to say: the look of an HDR video brought to standard range by the composition's colour properties,
whether a paused picture survives switching to and from Crop (it is asked for again — `onChange(of: tab)`), and a
cut-out sticker's Vision pass running on the main actor at Save (the photo editor's own pattern).

#### 6ch-4. What is different between the two, on purpose

| | Mac | iPhone |
|---|---|---|
| Undo | ⌘Z / ⇧⌘Z, 60 steps | none (each control is its own way back) |
| Text | the photo editor's sticker kinds + plain text + caption | the photo editor's fonts and effects + caption |
| Typed Start / End | yes | frame-at-a-time arrows instead |

### 6cg. Identify Outfits — Taylor Swift's tour bodysuits (Mac, Dec 23)

"A function that views photos and videos and identifies what Taylor Swift is wearing so that we can automatically
tag [them]. Similar to the Nebraska volleyball function, but more advanced" — the Lover bodysuit (its colour
variants), the Midnights bodysuit and the Reputation bodysuit of The Eras Tour, and the Reputation Stadium Tour's;
"then, like the volleyball functionality, it should ask the user to confirm". Right-click a folder ▸ **Identify
Outfits…** / Tools ▸ Identify Outfits… (`mac/outfits.py`, `mac/outfits_window.py`, `Pane.identify_outfits`).

**Tags** (`outfits.OUTFITS`): Lover → "Lover Bodysuit" + "The Eras Tour"; Midnights → "Midnights Bodysuit" + "The
Eras Tour"; Reputation (Eras) → "Reputation Bodysuit" + "The Eras Tour"; Reputation (2018) → "Reputation Tour".
Spelt as the iPhone's Taylor Swift labels are ("The Eras Tour", no apostrophe). They are *tags* (shared with the
iPhone through the drive); the iPhone's fixed "Taylor Swift Labels" are a separate, phone-only store.

**How it reads a picture** — clothes, never a face (the face *finder* only says where a body is):
- CLIP ViT-B/16, the image half, by onnxruntime (345 MB, fetched on first use from a pinned revision, SHA-checked).
  **The quantized model was measured and left** (act accuracy 80 % against 87 %).
- Per photo up to four readings: the whole picture (set on a black square — nothing cut off) and the body under
  each of the three largest faces (`bodies`: 5.2 face-heights wide, 8 tall). Each compared with its own kind
  (`References.sets`): its `K` = 7 nearest references vote by how alike they are (above `FLOOR`), mixed 75 / 25 with
  **words** (CLIP's text half over `PROMPTS`, embedded when the reference file is made — no text model or tokenizer
  on the Mac), and scaled down when even the nearest reference is unlike it (`FAMILIAR`).
- A photo's score per outfit = half the whole picture's reading + half its best body's (`score`): a body alone can
  be a dancer's, the whole picture alone only the stage. No body found → the whole picture × `NO_BODY`.
- **The tour** (`tour_of`): a folder or file named for a tour rules the other tour's outfit out; for the Reputation
  tour (one outfit) it also speaks for it. An "Eras Tour" name does **not** raise an Eras outfit — most photos there
  show the other acts, and the boost had pushed a wrong one to the edge of Sure. A date inside a tour's run only
  supports (a saved picture's date may be the day it was saved).
- **Videos**: `FRAMES` = 4 frames (`frame_export.frame_image`); the outfit is the mean of its two best frames.
- Features are kept on the Mac (`Outfits/features.sqlite`, by path + modified time + size): a second look is instant.

**References** (`mac/outfit_refs.npz`, 1.1 MB — numbers only; made by `mac/make_outfit_refs.py`): 434 freely
licensed Flickr photos (`outfit_refs_sources.json` credits each: one photographer's whole Eras show by set, and
four people's 2018 shows), labelled **by hand** from contact sheets — 42 Lover, 29 Midnights (the bodysuit, with or
without the fringed jacket; the coat and T-shirt dress are "other"), 30 Reputation (Eras), 12 Reputation tour, 321
"other" (the tour's other acts, dancers, far stage shots, crowds, venues).

**The person's word, and learning from it** (`Learnt`, on the Mac): Yes / No per photo or for a selection (kept by
folder in `jersey.Decisions`, slot `outfit:<key>`); a confirmed photo's readings join that outfit's references, a
turned-down one's join "other"; **Find Again** then goes by them. Tag = Sure + confirmed (+ Likely not answered, if
ticked) through `Pane.retag` (one undo); a turned-down photo loses the outfit's own tag, never a tour's.

**§6cg-2 — measures (change `K`, `FLOOR`, `WORDS`, the mix or a band only against these).**
*One show, blocks held apart* (each act's photos cut in four by time; a photo is read without its own block or its
three neighbours): act from the whole picture 82 %, from bodies 85 %, both 87.5 %. The shipped scoring, found / wrong:

| | Lover (42) | Midnights (29) | Reputation Eras (30) | Reputation tour (12) |
|---|---|---|---|---|
| Sure ≥ 0.60 | 32 / 0 | 2 / 0 | 11 / 1 | 2 / 0 |
| Likely ≥ 0.45 | 40 / 2 | 16 / 0 | 21 / 4 | 4 / 0 |
| Check ≥ 0.35 | 42 / 5 | 20 / 2 | 22 / 6 | 8 / 1 |

(at 0.25 the wrong ones were 27 / 18 / 14 / 3 — why `CHECK` is 0.35). Words alone: far worse (Reputation tour: 80
wrong) — they only steady the references.
*Other shows* (62 photos never used as references: Wembley 2024, a tribute performer in the Lover design, crowds,
venues, merchandise, museum pieces; plus a video cut from four of them), through the real engine and window: 10 of
12 Lover bodysuits and the video found (5 Sure — all three real Wembley ones), 1 wrong of 51 (an orange two-piece,
Likely; at `CHECK` 0.25 a silver dress and a red outfit came too), **none among the 43 crowd / venue / merchandise
shots**. After nine Yes / No
answers, Find Again found the one missed (98 %) and kept the turned-down ones down. 0.7 s a photo on four cores.

**Honest limits.** Midnights and the 2018 Reputation bodysuit are mostly Likely / To Check until confirmed ones
teach it; the Lover colour variants and the gold Reputation variant are only in the words, not the references;
nothing independent was available to test Midnights or either Reputation outfit on other shows; never run on the
person's library or on a Mac (the download, the window on macOS, speed on Apple silicon).

**§6cg-3 — more references, and a classifier in place of the votes (Dec 24).** The owner named the Lover bodysuit's
versions (cotton-candy pink-and-blue, blue-and-gold, purple with tassels, hot pink / magenta, tangerine
orange-and-pink), gave 7 photos of them and 7 of the Midnights bodysuit (navy with silver stars and a moon,
scalloped blue, dark sequins with fringe, one from behind), and asked for more references.
- **What §6cg's scoring made of those 14**: Lover 5 Sure, the blue-and-gold one missed, the purple one To Check;
  **Midnights 1 of 7 found**, 2 taken for other outfits, 4 missed. Adding them as references barely helped: each
  judged without itself, the purple Lover came out *Midnights* (Likely) and Midnights stayed mostly missed —
  a close-up's nearest neighbours are other close-ups, whatever is worn.
- **Found on Flickr** (any licence — numbers only, pages credited; `licence` "not stated" in the sources): one
  Munich 2024 set with 11 close-ups of the **blue-and-gold** Lover bodysuit, 15 close-ups of other outfits, and 88
  crowd / venue / merchandise shots (all "other"). Nothing for the other Lover colours or for Midnights; Wikimedia
  refuses this machine (its robot policy wants contact details) and Openverse was throttled.
- **The classifier** (`outfits._train`, numpy softmax regression on the same 512 numbers, one for whole pictures and
  one for bodies; `PROBE_C` 1, rarer classes weighted by count^-0.5; made at each look, the person's answers in it
  at `LEARNT_WEIGHT` 3). Bands for its probabilities: Sure ≥ 0.80, Likely ≥ 0.60, Check ≥ 0.35. The words are no
  longer used. Measures (562 reference photos; 60 Lover, 36 Midnights, 30 + 12 Reputation, 424 other):

| | votes + words (§6cg) | classifier |
|---|---|---|
| owner's 7 Lover, each without itself | 5 Sure, 1 Check, **1 called Midnights** | 4 Sure, 3 Likely — all Lover |
| owner's 7 Midnights, each without itself | 2 Check, **5 missed or wrong** | 2 Sure, 2 Likely, 3 Check — all Midnights |
| the same without any photo of their version | — | all 14 still right (4 Sure / 5 Likely / 5 Check) |
| first show, blocks apart, Sure: found / wrong | 32·0 / 2·0 / 11·1 / 2·0 | 27·0 / **19·0** / 17·0 / 5·0 |
| … Likely or better | 39·2 / 14·0 / 21·4 / 4·0 | 34·0 / 23·0 / **28·0** / 7·0 |
| … Check or better | 42·7 / 21·2 / 22·6 / 8·1 | 41·3 / 28·7 / 28·4 / 8·0 |
| other shows' 114 photos in four folds: 11 blue-and-gold | 1 Sure, 3 Likely | 9 Sure, 1 Likely, 1 Check |
| … their 103 non-outfit photos wrongly found | 3 | 0 Sure, 4 Likely, 7 Check |
| the 62-photo folder + video, real engine and window | 10 of 12 (5 Sure), 1 wrong | **12 of 12 + the video (12 Sure)**, 1 wrong (Check) |

  (columns of the first-show rows: Lover / Midnights / Reputation Eras / Reputation tour; `PROBE_C` 0.3 found a
  little less and 3–10 put non-outfits at Sure.)
- **Versions are not named** unless one clearly leads (`variant`, `VARIANT_NEAR` / `VARIANT_LEAD`): for one photo
  three different versions' references tied at 0.91 — the numbers hardly carry the colours, the classifier's
  "Lover" does.
- **Still thin**: Midnights rests on one show's wide shots and the owner's 7; purple, hot pink and tangerine Lover
  on the owner's 1–2 each; both Reputation outfits as before.

**§6cg-4 — the owner's further photos (Dec 24, later).** Three more batches: 23 Lover and 16 Midnights (one a
byte-for-byte repeat, counted once) — **30 Lover** in all (pink-and-blue 11, blue-and-gold 7, hot pink 7, purple
with tassels 3, tangerine 2) and **23 Midnights** (blue with cut-outs and crossed straps 8, navy with silver stars
and a moon 6, bright blue with fringe 4, dark sequins with fringe 2, scalloped blue 1, from behind and unclear 2):
front, side and back views, day and night, close and full length. `make_outfit_refs.py` now reads only photos
whose rows aren't in the file yet (`--all` reads everything). 601 reference photos: 83 Lover, 52 Midnights, 30 + 12
Reputation, 424 other. Measured through the engine's own classifier and scoring (`References(without=…)`):
- **The owner's 53, each judged without itself**: Lover 24 Sure / 4 Likely / 1 Check, **1 wrong**; Midnights 16
  Sure / 5 Likely / 1 Check, **1 wrong**. The two wrong are the hardest light: a blue-and-gold Lover in rain under
  gold light (Midnights, 0.59) and a dark-sequin Midnights on a chair under red light (Lover, 0.74) — neither Sure.
- **Each version with every photo of that version left out** (a version never seen): pink-and-blue 10 Sure + 1
  Likely of 11; hot pink 6 + 1 of 7; tangerine 2 of 2 Sure; purple 1 / 1 / 1; Midnights cut-outs 5 Sure + 2 Likely
  of 8 (1 wrong), bright blue 4 of 4 Sure, stars-and-moon 3 / 2 / 1 of 6, scalloped 1 of 1 Sure. **Blue-and-gold is
  the one that needs its own examples**: of 18, 2 Sure / 4 Likely / 5 Check, 5 missed, 2 called Midnights.
- **Other shows in four folds**: the 11 blue-and-gold 8 Sure + 3 Likely; of 103 non-outfit photos 0 Sure, 2 Likely,
  8 Check (was 4 Likely, 7 Check). **First show, blocks apart** (Lover / Midnights / Reputation Eras / tour) — Sure
  29·0 / 20·0 / 16·0 / 5·0; Likely or better 33·0 / 24·0 / 27·0 / 8·0; Check or better 42·2 / 28·5 / 28·4 / 9·0.
- **The 62-photo folder + video, real engine and window**: 12 of 12 Lover and the video, **all Sure**; 1 wrong (the
  orange two-piece, Check).
- `PROBE_C` tried again at 0.5 / 1 / 2 / 4 on the 53: 1 stays (2 and 4 put wrong ones and non-outfits at Sure).
  Making the classifier takes 0.3 s (the "5 s" noted before was this machine busy).

**§6cg-5 — the owner's third round (Dec 24, later still).** Four more messages: tangerine (9 new), purple with
tassels (9 new), a Lover mix (12 new) and — the first of them — the **Reputation (Eras) bodysuit**, 8 with red
snakes and 5 with the gold ones, plus 2 more Midnights. Three were repeats of earlier ones (told by the bytes, or
by the picture when the format differed) and counted once. The owner's photos now: **60 Lover** (pink-and-blue 20,
purple 12, tangerine 12, blue-and-gold 8, hot pink 8), **25 Midnights** (cut-outs 9, stars and moon 6, bright blue
5, dark sequins 2, scalloped 1, from behind 2), **13 Reputation**. 646 reference photos: 113 Lover, 54 Midnights,
44 + 12 Reputation, 423 other.
- **Each of the 98 judged without itself**: Lover 54 Sure / 4 Likely / 2 Check, **none wrong** (pink-and-blue 20 of
  20 and hot pink 8 of 8 Sure, tangerine 11 + 1, purple 10 / 1 / 1, blue-and-gold 5 / 2 / 1); Midnights 18 / 4 / 1,
  2 called Lover (a cut-out close-up, the red-lit dark-sequin one); Reputation 9 Sure + 1 Likely, 2 missed (a far
  one under a caption, one in smoke), 1 called Midnights (a close-up from behind, no face, in front of a crowd).
- **A version never seen** (all its photos left out): purple 10 Sure + 1 Likely of 12, tangerine 8 / 3 / 1 of 12,
  red-snake Reputation 7 Sure of 9, gold-snake 2 / 1 / 1 of 5; blue-and-gold still the one that needs its own
  (8 Sure / 2 Likely / 8 Check of 19).
- **A label of mine was wrong, and the classifier said so**: a Munich photo marked "other" from a thumbnail came out
  Reputation at 0.95 — it is the Reputation bodysuit, in daylight at another show (relabelled). The other 13
  non-outfit photos it flags are truly not the bodysuits (a LEGO model of the Lover stage, close-ups of the red and
  gold-fringe dresses, pageant sashes): of 102, **0 Sure, 3 Likely, 10 Check**.
- **First show, blocks apart** (Lover / Midnights / Reputation Eras / tour): Sure 29·0 / 19·0 / 17·0 / **2·0**; Likely
  or better 35·0 / 24·0 / 27·1 / 8·0; Check or better 42·3 / 28·5 / 28·8 / 9·0. **The 2018 Reputation tour outfit
  lost ground at Sure (5 → 2)**: its 12 references are now 2 % of the outfit photos. `PROBE_C` 0.5 and class power
  0.75 / 1 were tried and change little; it needs photos of its own.
- **The 62-photo folder + video**: 12 of 12 Lover and the video Sure; the orange two-piece is now *Likely* (0.65,
  was Check) — the tangerine references pull at it. Not Sure, so not tagged unasked.

**§6cg-6 — the owner's fourth round, and no-body photos never Sure (Dec 24, last).** Six more messages, 64 new
photos after 10 repeats (found by the picture now — `add_batch.py` in the session's scripts compares a 32×32 grey
copy, since a repeat often arrives re-compressed): Midnights 13, Reputation (Eras) red 15 and gold 4, Lover 16, and
the first of the **2018 Reputation tour — 16, in three black looks**: large sequins with one sleeve (6), long
sleeves and a hood (4), and a long-sleeved one with a leather corset waist (6; daylight, a band behind her — looks
like a festival stage, filed as "Reputation Tour" because the owner sent it as that; asked, not yet answered). The
owner's photos now: **76 Lover, 38 Midnights, 32 Reputation (Eras), 16 Reputation tour = 162**; 710 reference
photos (129 / 67 / 63 / 28, 423 other).
- **`NO_BODY` 0.85 → 0.79, under `SURE` on purpose.** Held out, a dark silhouette from the 1989 set (no face, so no
  body crop) read Reputation at 0.96 × 0.85 = 0.82, *Sure* — the first wrong Sure on the first-show test, brought
  on by the new dark, rainy, far-off Reputation examples. A photo judged by the whole picture alone now tops out at
  Likely. Measured both ways on the same classifiers: the wrong Sure goes; the cost is 5 from-behind Midnights
  photos Sure → Likely (10 of the owner's 162 have no body found); nothing else moves.
- **Each of the 162 judged without itself** (with the cap): Lover 70 Sure / 1 Likely / 4 Check, 1 called Midnights
  at Check (blue-and-gold); Midnights 19 / 15 / 2, 2 called Lover (the cut-out close-up at Likely, the red-lit dark
  sequins at Check); Reputation (Eras) 21 / 3 / 3, 4 missed (dark, far, smoke), 1 called the 2018 one at Check;
  Reputation tour 12 / 1 / 1, 2 of the one-sleeve look called Midnights at Check.
- **First show, blocks apart**: Sure 28·0 / 18·0 / 20·0 / **8·0** (the 2018 outfit was 2 of 12 Sure, now 8);
  Likely or better 35·0 / 25·2 / 26·3 / 8·0. The wrong Likelies are look-alikes worth knowing: **the blue 1989
  two-piece reads as the blue-fringe Midnights** (2, at 0.63–0.66 — the new from-behind Midnights examples pull at
  it), and a wide shot of the Reputation set with her too small to see (labelled "other"; it *is* that set).
- **Non-outfit photos from other shows**: of 102, 0 Sure, 2 Likely, 12 Check. The 62-photo folder + video and the
  window run as before (12 Lover + the video Sure, the orange two-piece Likely at 0.63).
- **A version never seen** is weakest for the black ones: red-snake Reputation with all 24 left out → 7 Sure, 8
  called something else (5 Midnights); the corset look → 3 Likely, 3 Check; the one-sleeve look → 1 Sure, 3 wrong.
  Black sequins under stage light have little of their own to go by — each version needs its own examples, as
  blue-and-gold Lover did.

**§6cg-7 — what's tagged already is left out of a Find (Dec 24).** The owner's ask: photos confirmed and tagged
shouldn't come up again in later Finds, unless asked for. And the leather-corset look stays "Reputation Tour"
(the owner's word).
- **The rule** (`outfits.settled`): a file is settled when it carries an outfit's **own tag** — the first of its
  tags: "Lover Bodysuit", "Midnights Bodysuit", "Reputation Bodysuit", "Reputation Tour" — whichever outfit this
  Find would have called it (one photo, one bodysuit: a photo tagged Lover isn't offered again as a To Check
  Midnights). Read from the **real tags**, not from the answers: tagged by hand counts, and an Undo of the tagging
  brings the photos back. "The Eras Tour" alone settles nothing.
- **Left out means not read** (`scan(skip=, left_out=)`): later Finds on a big folder are quicker by what's done.
  The window gathers the tagged files once on its own thread as Find starts (`OutfitHooks.tagged_under` →
  `TagStore.under`, the tag file alone) and hands the worker a set; paths are compared composed
  (`same_file_key` — a walk on a Mac gives names decomposed, the tag file keeps them composed).
- **Already tagged too** (a tick box beside Find, off each time the window opens) goes through everything again.
  The status says how many were left out and names the box.
- **A No on a tagged photo**: not settled while its tag is on, so it isn't silently skipped — and `to_untag` now
  goes by the answers kept, not by what the Find listed. Before, a photo turned down was learnt from, was then no
  longer found, and its outfit tag could never be taken off by Tag.
- Tried in the window on the 62-photo folder: Find 14 → Tag 13 → Find again "Nothing new was found. 13 already
  tagged were left out…" → box ticked, 13 back → No to a tagged one, next Find leaves out 12 and Tag takes its
  "Lover Bodysuit" off though it isn't listed → Undo of the tagging, nothing left out. Also holds in a new
  window (the tags are on the drive).

**§6cg-8 — a faster Find (Dec 25).** The owner: 15,000 photos and videos, "much faster", and a choice of photos,
videos or both. **Where the time went** (this 4-core machine, 40 of the owner's photos): 589 ms a photo — the
model 401 (2.1 pictures a photo: the whole and its bodies), finding the bodies 109, opening 43, sizing 36.
- **What didn't help**: bigger batches (163 → 158 ms a picture; the model just scales with cores, 214 → 163 ms
  from 3 threads to 4), and two sessions side by side (150). On the processor the model is the wall.
- **Side by side** (`scan`): `workers` threads open files, find bodies, cut and size (`prepare_file`,
  `bodies_ready` — Pillow, ffmpeg and the face finder release Python's lock), one thread runs the model `BATCH`
  pictures at a time and judges. Alone worth 1.09–1.16× here (the model already had every core); more where
  there are more cores than the model uses. Model threads = the Mac's fast cores (`cores`, `sysctl
  hw.perflevel0.physicalcpu` — spread over the slow ones as well it runs slower), was at most 6.
- **In two steps** (`SKIP_BODIES` 0.004): a picture goes through whole first; only one that reads at least the cut
  for some outfit has its bodies found and read. **Measured before choosing** (every reference photo, 5 folds):
  of 277 true finds the lowest whole-picture readings were 0.008, 0.014, 0.025 (all To Check) — a cut of 0.005
  loses none, 0.01 loses one — while 212 of the 423 *other* photos (themselves concert photos; a mixed folder has
  far more) read under it and are done at half the work. Such a picture is kept `partial` (`Features.partial`,
  `"p"` in `Kept`), and a later look whose classifier reads it higher (the person's answers teach it) goes back
  for the bodies (`"full"`). The 62-photo folder: 38.7 s → 26.6 s (**1.45×**), the same 13 findings to the third
  decimal; kept-partial → usual cut gives what a fresh look gives; a third look reads nothing (0.0 s).
  **Don't raise the cut without that measure** — what it risks is exactly the far-off figure the bodies are for.
- **Videos**: `frame_export.frame_image(…, longest=)` has ffmpeg make the frame small itself and asks it first — a
  4K frame written whole as a PNG and read back cost more than the frame: 866 → 464 ms each here. Several videos
  at once on the workers. Six clips 15.7 → 11.9 s here (every frame a bodysuit, so no step saved).
- **The Mac's graphics chip** (`Engine`, `choose`, `_core_ml_sessions`): Core ML through onnxruntime, as
  `lama.py` / `matte.py` already ask for it — but **only after a trial on that Mac**: the same eight made-up
  pictures through both; Core ML is used if every row is ≥ `AGREE` (0.995) like the processor's (the references
  were made on the processor) and it took ≤ `FASTER` (0.8) of the time. The verdict is kept
  (`Outfits/engine.json`, by onnxruntime's version); "trying" is written first, so a trial the app died in is not
  tried again; `TRIAL_PATIENCE` 180 s. Core ML wants fixed shapes: batch pinned at `CORE_ML_BATCH`, short batches
  filled out. `PHOTO_BROWSER_OUTFIT_CPU=1` keeps it off. **Tried here only with stand-ins** (right and fast →
  used; wrong numbers, no faster, never comes back → the processor; first way refused → the next; verdict kept) —
  **never on a Mac**: whether Core ML takes this model, and how much faster it is, isn't known.
- **The window**: Look at: Photos and Videos / Photos Only / Videos Only (`outfits/kinds`; `files_under(root,
  kinds)`); the status counts, gives the rate and about how long is left, and ends with "Looked at N files in S s
  (R a second, on the processor / the Mac's graphics chip)" — what to quote when saying how it went.
- What a second look costs was already nothing (`Kept`), a stopped look carries on where it stopped, and what's
  tagged is left out (§6cg-7) — so the long look is the first one only.

**§6cg-9 — for the owner's Mac, and Leave Out… (Dec 25, later).** The Mac is a **Mac mini M1 (late 2020)**: 4 fast
cores + 4 slow, an 8-core graphics chip, a Neural Engine, 16 GB. The asks: quicker on that Mac; leave out certain
videos (some are hours long — the concert film); filter videos by length and date; leave out subfolders.
- **Video frames at the next key frame** (`frame_export.frame_image(near=)`, `outfits.NEAR_FROM` 60 s): asking
  ffmpeg for the exact moment makes it decode every frame from the key frame before — on a downloaded video,
  whose key frames are 8–10 s apart, most of the cost. `-skip_frame nokey -ss T` decodes one. A 4K clip with
  x264's usual key frames: 730 → 376 ms a frame here (1,168 two versions ago). Nothing comes when no key frame
  follows the moment (the last stretch): then the exact frame, as before. Only for videos of a minute or more — a
  short clip has one key frame and every try would fail first. **`-noaccurate_seek` was tried for "the key frame
  before" and is slower than the exact seek on ffmpeg 6.1 (3.1 s against 0.8 s)** — don't.
- **The graphics-chip trial tries the M1's two ways** (`_core_ml_sessions`): the graphics chip alone
  (`CPUAndGPU`, first — quick to get ready) and everything (`ALL`, the Neural Engine too); of those that agree
  with the processor and beat it, **the fastest**. In groups: when an onnxruntime refuses a group's options
  (the kept-on-disk Core ML model, `ModelCacheDirectory`) the next group asks for less; once a group is
  understood the later ones aren't tried. `TRIAL_PATIENCE` 300 s, and what has passed by then is used even if
  the trial is still at it. The processor's copy of the model is let go when the chip is used. The verdict's key
  gained a "|2" (the list changed). Still stand-ins only — 13 checks, all pass; **not run on the Mac**.
- On the processor an M1 runs the model on its 4 fast cores (`cores`) and 4 files are made ready beside it; on
  the chip, 7.
- **Leave Out…** (`outfits.LeaveOut`, `outfits_leave.LeaveOutDialog`; kept by folder on the Mac in
  `Outfits/leave-out.json`, paths relative to the folder looked at, composed):
  - **Folders**: a tree of the subfolders, a tick each; unticked = not gone into (`files_under(leave=)` prunes the
    walk — nothing inside is listed, let alone read).
  - **Videos**: every video under the folder with its length and date, listed off the window's thread; lengths
    kept (`Kept.length`, table `d`); the list opens longest first — the film is on top — and sorts by any
    heading (cells sort by seconds / time, not words); a tick each; search by name or folder; Show: All / Left
    Out / Looked At; each one left out says why (you chose · its folder · longer than N min · its date).
  - **Two rules** that also cover videos added later: leave out videos longer than N minutes; only videos dated
    from / up to a day (when it was taken, else the file's — `taken_of`). Applied by `by_the_clock` before a
    Find starts (lengths read eight at a time; a video whose length can't be told is looked at).
  - A right-click on a result: Leave This Video / Its Folder Out of Finds. What's left out comes off the list at
    once; after a Find the status says what was ("Left out by your choice: 1 folder, 1 video, 1 video over 20
    min…"). Nothing is touched on the drive.
  - Why a long video is worth leaving out though it costs no more than a short one (four frames either way):
    four frames of a three-hour film say nothing about it, and tagging the film as one outfit would be wrong.
  - Tried: 12 engine checks (folders, folders inside folders, named videos, each rule, both, kept and read
    back, a Find with all four) and 19 in the windows (the dialog's tree, list, sorting, search, reasons, round
    trip, Look at Everything; the Find's status; both right-click actions).

### 6cf. Find iOS Errors (Mac, Dec 22)

"Some photos have wording on them that says iOS can't supply the full resolution. Find all of these photos in a given
folder, and put them in an 'iOS Errors' folder." Such a photo is iOS's stand-in — a small copy of the picture with a
black band across the bottom saying "iOS cannot supply the full resolution image" (what an app gets from the Photos
library when the original is in iCloud and can't be had). Right-click a folder ▸ **Find iOS Errors…** / Tools ▸ Find
iOS Errors… (`mac/ios_errors.py`, `mac/ios_errors_window.py`, `Pane.find_ios_errors`).
- **The band** (`band`, on a copy ≤ 640 px): black rows right against the bottom (or top) edge, 3–30 % of the height,
  black **at the band's own level** (`deep`: iOS's black is true black — a night photo above it isn't more band), with
  1–3 lines of white text centred in it and black margins round them, and a picture beyond it (a row or two blended by
  resizing skipped). A letter's tail doesn't split a line (gaps under a sixth of its height).
- **The words decide** (`says_ios`, letters only, forgiving a reader's slips — "jiOS", "jOS"): each line read by
  PaddleOCR (`jersey.PictureReader._read`, white on black and inverted; the models Find Jersey Number downloads, 15 MB,
  SHA-checked), else Apple's reader on the band (`jersey.vision`, `ocr_helper.swift` — never compiled). A band saying
  something else (a film's subtitle) is left alone and counted. With nothing to read the words, a band is listed
  **unticked** as "Check".
- **The window**: whole-picture tiles (not the app's square tiles, which crop the band off — `whole_picture`, made on
  the looking thread), sure ones ticked; Look in the folders inside too; into one "iOS Errors" folder in the chosen
  folder, or one beside each photo. **Move N to iOS Errors** is the confirmation: moved through `rename_tools.apply`
  (tags, labels, the iPhone's renames journal), folders made with `spare_folders.make_dir`, never onto another file
  ("name 2"); one Undo (`put_back`, emptied folders removed).
Tested on drawn photos in iOS's layout (portrait two lines, landscape one line, a small PNG, a dark night photo): all
four found and read; a subtitle band, a plain black bar and an ordinary photo left out; moved with tags, Undo put them
back. **Not tried on the person's real stand-ins** (their screenshot couldn't be read from here) — if one is missed,
its band's shape is the thing to look at.

**Dec 22, later — "it found 0" on a real stand-in** (180 × 320 JPEG, the words two lines of ~6 px). Two rules were
fitted to the drawn tests, not to a real one: a row of the band could be at most 18 % grey — at that size the words
are mostly their soft edges (up to 26 % in a row) — and the band's edge rows had to be free of words, while JPEG
ringing put a speck of white (2 %) in the very bottom row. Now a band row is ≥ 50 % dark, ≤ 40 % grey and ≥ 45 %
**true black** (the night-photo guard does the rest), and a row of words is one lit like the band's busiest rows
(≥ a quarter of the most-lit row), not a speck. Measured on the person's picture at 180, 360, 720, 1080 and 1440 px,
JPEG quality 60 / 92 and PNG: every one found and read ("iOS cannot supply the full resolution image"); the drawn
cases unchanged (subtitle, black bar, ordinary photo still left out). Below ~150 px wide the words have no white
pixels at all and can't be read — such a file isn't found.

### 6ce. Different photos called the same; the sidebar's Tags follow the folder; sort by video length (Dec 22)

"The Find Duplicates functionality isn't working — IMG_8999.png ↔ IMG_2221.HEIC, 'Same picture': two different
photos that look different." · "Navigating into a subfolder, the Tags on the left should show that folder's tags;
clicking one narrows to what has it, and several can be chosen." · "In the folder filters, sort videos by length."

**The same picture, looked at closely** (`duplicates.fingerprint` / `same_picture` / `Fingerprints`, both apps). The
look-alike test was the 64-bit dHash alone: a 9×8 grey sketch. Two photos taken from the same spot — the same white
door, the person in another outfit or pose — sketch alike (the screenshot's pair measured 8 bits apart from its
thumbnails; ≤ 7 at full size). Now a hash match is a candidate, then both pictures are drawn at 32×32 grey, each
evened out (mean 0, spread 1 — so size, brightness, contrast, colour and an HDR tone-map don't count), and must
correlate ≥ 0.97 with ≤ 2 % of cells more than 0.8 apart. Measured on the three photos cut from the screenshot and
on copies of each (half size, gamma 0.8, brighter + flatter, warmer, JPEG 40, 1 % crop): the false pair 0.91 / 6.7 %,
the others 0.73 / 22 %; every copy ≥ 0.99 / ≤ 0.1 % — a wide margin both ways.
- **Find Duplicate PNGs**: every look-alike is confirmed (`png_duplicates.scan`; a RAW through its preview —
  `raw_fingerprint`, the same three ways as `raw_hash`); one turned down is "Same name, different picture" if the
  names line up, else not listed; one that can't be looked at closely is listed but never ticked
  (`Match.close`, "Looks alike (couldn't be compared closely)"). The iPhone's Compare PNGs does the same
  (`PerceptualHash.fingerprint` / `samePicture`, `PNGMatching.confirmed`; its remembered scans moved to
  `pngMatchScans2` so an old scan's bad pair isn't shown again) — **keep the numbers and steps in step**.
- **Find Duplicates' Visually similar**: at **Strict and Normal** a pair joins a group only when confirmed
  (`similar_clusters(…, confirm=)`); **Loose** stays the hash alone — other shots of a scene, crops and edits, for
  whoever wants them. Last looks made before are not shown (`LOOK_VERSION`).

**The sidebar's Tags follow the folder** (`Sidebar.show_tags_for` / `_fill_folder_tags`, `Pane.tag_filter`). While
the active pane shows a folder, the section is "Tags in <folder>": every tag on anything in it or in the folders
inside, with how many items carry it — read from the tag file alone (`TagStore.under`: a prefix match on its keys,
no file opened), so it follows each folder change at once. A click narrows the listing (`FILTER_ROLE` "tag" →
`Pane.toggle_tag_filter`): the files carrying the tag and every folder holding one (`_apply_tag_filter` →
`PaneModel.tag_hits`); more tags narrow further — a file must carry them all, or any with **Matching: Any Tag** (a row
once two are chosen; right-click too) — **Show Everything** clears; a chosen tag is ticked and bold, and clicked again
it's off. The chosen tags are a chip (`active_filters`, "#beach + #sunset"), in the status line and Clear Filters.
They stay while going into folders inside (the narrowed view continues) and go when going anywhere else
(`_tag_filter_follow`). In a collection or a search the section is every tag again and a click shows its files, as
before; right-click a folder's tag ▸ Show Every File Tagged … Everywhere for that. Files dropped on a tag still get it.

**Sort ▸ Video Length** (`SORT_KEYS` "length", `PaneModel._make_key`): videos first, by how long they run (either
way), then the other files by name; folders on top as always. Lengths are the tiles' own (`facts()[0]`, kept between
launches); one not read yet sorts as unknown and the order catches up when it's in (`lengths_waiting`,
`PaneModel.lengths_in` on the facts' `ready`).

Tested: the duplicates on the screenshot's three photos (no match left; the true copy found and ticked; Find
Duplicates Normal grouping only the copies, Loose still the near shot); the tags in a real window offscreen (Tags in
Trip with counts; beach → the beach file and the folder holding one; + sunset → only the file with both; Any → either;
into a folder inside → kept; elsewhere → cleared; on and off again → everything); Video Length 9 s / 5 s / 2 s then
the photo, and reversed. The iPhone's Swift is not compiled here.

## 14. iPhone app — UI/UX, look, performance and usability: research, audit, and what was done (Dec 6, 2026)

**Asked for:** "Do deep research on how to improve the UI/UX, look and feel, performance, and usability of the iOS
app. Don't change how thumbnails are cached though."

The thumbnail cache (`Thumbnailer`: keys, disk location, what is stored, Cache All Thumbnails) was **not touched**.
Nothing here was compiled or run; no measurement was possible without a device, so only changes that are safe by
construction were made, and everything that needs a profile or a look is listed as *to do on a device*.

### 14.1 What Apple's current guidance asks for

- **Performance** (Xcode docs "Understanding and improving SwiftUI performance"; WWDC25 "Optimize SwiftUI
  performance with Instruments"): the SwiftUI instrument flags view bodies over 0.5 ms (orange) / 1 ms (red); the
  usual causes are work done in `body` and views that depend on more state than they draw. `@Observable` narrows
  updates to the properties a view actually reads. Its Cause & Effect graph shows which state change re-ran which
  body.
- **Images** (`UIImage.preparingForDisplay`, `preparingThumbnail(of:)`): an image is decoded lazily, the first
  time it is drawn — on the main thread, mid-scroll, unless it was prepared off it first.
- **Design** (HIG Toolbars / Tab bars; "Adopting Liquid Glass"): with colourful content keep bars monochrome; let
  the system draw bar backgrounds; use glass on the few most important controls only; hide chrome when content is
  the point; test with Reduce Transparency, Increase Contrast and Reduce Motion.
- **Feedback** (HIG Feedback / Loading): status belongs beside the item it describes; a spinner beats a blank
  screen; say what is happening rather than "Loading"; confirm destructive actions and make them easy to undo.
- **Accessibility** (HIG Accessibility; SwiftUI "Accessible appearance"): every element has a label (decorative
  images hidden), text scales, motion has a non-moving alternative.

### 14.2 Audit: what the app already does well

Equatable grid tiles (a tap redraws one tile), a memoised filter (`filteredMemo`), paged grids, thumbnails
shown from memory on a tile's first frame, bounded prefetch, time-boxed metadata reads off the main actor, lazy
toolbar submenus, haptics in one place (`Haptics`), toasts announced to VoiceOver, 18 `ContentUnavailableView`
empty states, deletes that are always recoverable (Recently Deleted), activities with progress and Stop.

### 14.3 What was found, and done

| Found | Done |
|---|---|
| A grid tile said nothing to VoiceOver — a thumbnail has no words — so a folder of photos read as empty | `EntryCell` is one accessibility element: name, kind (Photo / Live Photo / Video + length / Folder…), Favorite, To AI, AI-generated, selected (`spokenName`) |
| Viewer's close button unlabelled | labelled |
| No use of Reduce Motion anywhere | the banner, toast and activity pill fade instead of sliding (`ContentView.arriving`); GIF folder covers stay still (as on the Mac) |
| A custom item thumbnail was read and decoded on the main thread, inside the tile's task | through `CoverImageLoader` (detached) |
| Scrolling search results left the keyboard up | `.scrollDismissesKeyboard(.immediately)` on the grid |
| Nothing showed which folders are also on the iPhone, or that the local root is open | an iPhone badge on those folders' tiles; the local root is titled "On This iPhone" |

(Considered and dropped: turning autocorrect off for the search field — the modifier would have reached every
other text field of the screen, captions and names included.)

### 14.4 To do on a device (in this order)

1. **Profile the folder screen with the SwiftUI instrument.** `FolderView` is one 4,000-line view with about a
   hundred `@State` values: any of them changing re-runs the whole body (the tiles are spared by `.equatable()`,
   the rest is not). If the Long View Body Updates lane shows it, split the chip bar, the toolbar and the host of
   sheets into child views that take only what they draw.
2. **Check for image decoding on the main thread while scrolling** (Time Profiler: `ImageIO` / `CGImage` decode
   under a `CA::Layer` commit). If it shows, prepare thumbnails for display as they are *handed out* — that is a
   change to how they are delivered, not to how they are cached.
3. **Two `GeometryReader`s per tile** (one sizing the picture, one publishing the tile's frame for drag-select).
   Measure before changing: the first could become an overlay on the square, the second `onGeometryChange`.
4. ~~**Liquid Glass (iOS 26+)**~~ — **done Dec 12 (§14.5)**; still needs eyes on a device: with busy photos behind,
   glass can cost legibility.
5. **Dynamic Type**: 46 fixed point sizes. The tile badges (9–11 pt) are right to stay fixed; the panels and
   sheets should be walked through at the largest sizes.
6. **Undo in the toast**: a delete, move or tag says what it did; "Undo" there (the Mac app has it) would be
   quicker than a trip to Recently Deleted. Needs care: several screens post their own confirmation.
7. **Increase Contrast / Reduce Transparency**: the dark-glass capsules over photos haven't been checked.

### 14.5 Liquid Glass and transparency (Dec 12; never compiled or run)

The owner: "add more UI elements of Liquid Glass and transparency to the iOS app."

`PhotoBrowser/Glass.swift` — one place for it, so iOS 17–25 keep exactly what they drew before:
- `glassSurface(_ shape:, interactive:, tint:, fallback:)` — the system's glass (`glassEffect`, iOS 26), else
  `fallback` (each surface's old material). `interactive` for controls: the glass answers a touch.
- `glassOverMedia(_:)` — over a photo or video: **clear** glass with a dark tint (Apple's variant for media-rich
  backgrounds, so white symbols stay legible), else the dark capsule it was.
- `GlassGroup` — `GlassEffectContainer` (iOS 26): neighbouring glass drawn in one pass and blended; spacing 4, under
  the layouts' own gaps, so buttons stay separate.
- `translucentSheet()` — a sheet over a photo lets it show through: the list's opaque background hidden, then the
  system's glass sheet (iOS 26) or an ultra-thin material (before).

Given glass: the viewer's Close / ⋯ / Share / Favorite / Info / Delete buttons (the bottom four as one group), its
toast, the video's Age / resolution badges, the folder screen's chip bar (one group; Favorites, To AI, Edited, Clear
and every filter chip), its seven progress cards, the **selection bar** (now a floating glass bar inset from the
edges, where it was a flat strip), the activity pill, toasts, the drive-disconnected banner, the Pure File Transfer
card; the info panel is a translucent sheet. **Left as they are, on purpose**: the grid tiles' name capsules and
badges (hundreds on screen — each glass surface is a rendering pass; Apple: glass on the few most important
controls), the Home haze (a full-screen blur by design), the video editor's dark bar. System bars get glass by
themselves on iOS 26 — never give them an opaque `toolbarBackground`.

Sources: Apple — Understanding and improving SwiftUI performance; WWDC25 session 306; UIImage
`preparingForDisplay()` / `preparingThumbnail(of:)`; HIG Toolbars, Tab bars, Feedback, Loading, Accessibility;
Adopting Liquid Glass; SwiftUI Accessible appearance.

### 14.6 Home's highlight folders scroll with the page (Dec 31, 2026)

**Asked for:** "for the highlight folders on the home page, right now they are fixed and always visible. They
should be fixed to the top of the page, so when the user scrolls down the list of folders, the highlight folders
eventually disappear."

Home's bubbles (`albumHighlightGrid`) were a band in the fixed column above the list — header, bubbles, filter
chips, then the scrolling grid — so they kept their room however far down the folders one was. They are now the
**first thing inside the grid's own scroll view** (`FolderView.grid`, `bubblesScrollWithPage` = `showBubbles &&
wrapsBubbles && isRoot`): at the top of the page when it is at its top, gone once it is scrolled. The filter chips
stay fixed, now directly under the header. A side effect worth having: inside a scroll view the bubble grid is
lazy (only the rows on screen are made) — it wasn't in the fixed column (see `largeHighlightGrid`'s note on why
that mattered).

Home only, as asked. Elsewhere nothing changed: an album-highlight folder (HD/, Hilary Duff/) keeps its own
height-bounded scroller, a profile folder its drag-arranged row, a Reviews folder its full-page grid. Drag-select
is unaffected (it goes by the photo tiles' published frames; a bubble has none). Not compiled or run.

---

## 15. Videoza — a separate video-editing app that works with Photo Browser (Dec 31, 2026)

**Asked for:** "build a completely separate iOS app, that seamlessly integrates with the iOS Photo Browser … called
Videoza … similar to CapCut" — split, delete, slow motion, speed-up, body editing and contorting, makeup, hair
colour, the photo editor's stickers, text, sound, colour adjustments, upscaling, several clips into one,
de-fisheye, filters, export options (resolution, file name, tags, FPS), a cover; *Send to Videoza* from the viewer,
a video, or a selection; nothing about the sources altered; the result carrying every source's tags and its
source's metadata and dates; Save to Photos / Files / Photo Browser (choosing the folder there).

**Everything about the app is in [`docs/videoza.md`](videoza.md)** — what is forked, what is shared, the hand-over,
how a frame is drawn, the rules for changing it, what was run and what never has been. CapCut's features are in
[`docs/videoza-capcut-research.md`](videoza-capcut-research.md). The short of it:

- **Its own project** (`Videoza/Videoza.xcodeproj`); `PhotoBrowser.xcodeproj` is untouched. The editor engine is a
  **fork** of `PhotoBrowser/VideoEditor/` (`Videoza/Videoza/Engine/`) — a fix in one is not in the other. A dozen
  Photo Browser files are built into Videoza **by reference** (stickers, text, body / face / makeup / skin,
  `DriveWriter`, `VideozaLink`), with `PhotoBrowser/Stickers` and `Fonts` as resources: a change to any of them
  reaches Videoza, and one that pulls in another Photo Browser type breaks Videoza's build until that file is added
  to its "From Photo Browser" group or stood in for in `VZShims.swift`.
- **Photo Browser's side** is `VideozaLink.swift` (the format, built into both apps) and `VideozaBridge.swift`:
  `Library.sendToVideoza(_:)` (viewer ⋯, a video's long-press, selection bar ▸ More), `handleVideozaURL` (first in
  `onOpenURL` — it shares the `photobrowser` scheme with the Share Extension), `videozaCameForward()` (on every
  foreground: tells Videoza which drive folder is open here, offers a finished video still waiting),
  `VideozaReceiveSheet` → `fileVideozaResult` (`DriveWriter.moveItem`, `addTag`, dates put back,
  `setItemThumbnail`). Both sheets go up through `ModalPresenter`, so they show over the viewer too.
- **Sending is reading**: no code path on either side writes to a video that is sent. Same drive folder in both apps
  (a marker file proves it) → the videos are named, not copied; otherwise Photo Browser asks before copying into
  the app group's folder.
- **Run here:** the model, the notes and the hand-off format (`sh Videoza/tests/model/run.sh`, 165 checks) and this
  app's file work for the hand-over against real folders (`sh Videoza/tests/handoff/run.sh`, 31 checks — sources
  checked untouched). **Never run:** the app itself, in Xcode or on an iPhone.

### 15.1 Background-only filter, face sizes, slimmer arms / neck / ankles; interface research (Dec 31, 2026)

**Asked for:** research into a slicker, more intuitive Videoza; "isolate a body and apply a filter to just the
background"; noses, lips and eyes bigger or smaller; ankles, arms and necks skinnier.

- **Background ▸ Filter** (`VZBackdrop.kind == "filter"`, `filter`, `filterAmount`): the frame is given one of
  `VEFilterCatalog`'s looks and the people — Vision's person segmentation, per frame — are laid back over it as
  shot. Applied before the clip's own Filter and Adjust, which still cover everything.
- **Eye size / Nose size / Lip size**: one slider each, smaller left, bigger right. The warp is the photo editor's
  (`BodyWarp.field`); its `nose` runs the other way (up = smaller), so `VZRetouchRender` hands it `-shape.nose`.
- **Slim arms / Slim neck / Slim ankles**: the photo editor already had all three warps; Videoza's Body panel
  lacked the ankles slider and labelled the other two only "Arms" and "Neck". A slimmer neck needs the chin, so
  `needsFace` now counts it.
- **Every shape slider says which way is which** under its two ends (`VZKnob.low` / `.high`).
- **Research** → [`docs/videoza-ux-research.md`](videoza-ux-research.md): four steps — clear the functional slips,
  thirteen small jobs (44-pt touch areas, a rename table for colliding names, spoken labels…), four rebuilds
  (group the clip row's twenty tools to about nine; let the preview take the spare height and panels scroll; one
  way to end every panel with a per-slider reset and a before/after; music, text and effects drawn on the timeline),
  then glass, motion, tips and accessibility. **All fifteen of its functional slips, and the smaller ones, were
  fixed the same day** (`docs/videoza.md` §8 lists them); the look-and-feel steps have not been built.

### 15.2 Videoza: sliders followed live, a zoom for the preview, exports that survive leaving the app, HDR stickers (Jan 1, 2027)

Asked for: body adjustments shown as they are made ("right now it's laggy"); zooming the preview without cropping
the video; a faster export that lets the person leave the app; stickers that don't look faded on HDR video; and
research into what else could be better. Detail in `docs/videoza.md` §6 and §6b; the research and what was left
unbuilt in `docs/videoza-performance-research.md`.

- **Why it lagged.** Not mainly the warp: *every* step of a slider rebuilt the whole composition and gave the
  player a new item. Looks now reach the compositor directly (`VZLive`) and the current frame is drawn again in
  place (`VEPlayback.redraw`); only a change to the timeline's structure rebuilds. The same fixed a sticker or
  clip dragged on the canvas, a filter's strength, opacity, the crop. The warp itself moved to the graphics chip
  behind a self-test (`VZKernels.meshCheck`); Vision is handed one small drawing instead of three full ones.
- **Zoom** is a transform of the preview's own view — two fingers, up to 8×, two taps back. A magnifier button
  gives the gestures to the view when something is selected.
- **Export.** iOS stops an app's chip and encoder the moment it leaves the front, on every iPhone so far. So an
  export is written in stretches, held at a frame on `willResignActive`, carried on at `didBecomeActive`, and
  joined without re-encoding. A continued-processing task is asked for only where iOS offers the chip in the
  background. Faster through the chip warp, the single Vision drawing, shared contexts and no second write of
  the file.
- **HDR.** Standard-range pictures are raised to HLG reference white by a factor measured on the device.
- **Also:** Compare (hold) in retouch panels; "No face / body found in this frame" under the shaping sliders.

The model test has 88 checks. **None of the above has run on an iPhone** — `docs/videoza.md` §9 lists what to
look at first and what each outcome means.

### 15.3 Videoza after its first build: the two broken layouts, Liquid Glass, and nine more things (Jan 1, 2027)

The owner built Videoza and sent two screenshots — the first time it had run. Home's project covers spilled over
their tiles and each other; in the editor Close, the project's name and Export were drawn over one another, with
a black band under the tools. Asked for with them: a sleeker, more CapCut-like design with Liquid Glass; the order
of several videos chosen before they are sent from Photo Browser; Reorder Clips in the editor; the export's size
and time said up front; better body, makeup and hair tools; removing unwanted objects (HDR-safe); more audio,
with the original sound replaceable and thirty generic music tracks; and a change of camera angle. Detail:
`docs/videoza.md` §5, §6c, §7; design research: `docs/videoza-design-research.md`.

- **The two layouts.** Covers: a picture filled to a frame was in a *stack* with the frame's shape, asked for more
  room than the frame, and the stack grew — now it is an overlay of the shape, cut to it. Header: on iOS 26 every
  navigation-bar item becomes a glass capsule of its own and a long title is given no room; the editor now draws
  its own bar (✕ · name · resolution · Export), which can't overlap. The picture takes the height the rows below
  leave (it was a fixed 38 %).
- **Look.** `VZGlass.swift`: glass on the controls that float (iOS 26; the old material before), never on tiles,
  lists or panels. Tool buttons CapCut's way (symbol over label, a back button pinned at the row's left, Retouch
  a level down). Home tiles 3:4 with the name over a shade.
- **Order before sending** (Photo Browser, `VideozaOrderSheet` in `VideozaBridge.swift`): more than one video →
  a list to drag into order (or Oldest / Newest First, By Name, Reverse), then the send as before. The order is
  the timeline's: `VideozaSend.plan` → `Handoff.items` → Videoza's intake all keep it. Sending still only reads.
- **In Videoza**: Reorder Clips; "≈ size · about time" on the export sheet; Remove (with Follow); Camera; body
  presets and five new body / face values; five new makeup values and four looks; hair by colour, highlights,
  shine, under-eye; Audio with Replace the Sound, looping, per-sound tracks and thirty generated pieces.
- **The music** is made by `mac/videoza_music.py` (numpy + ffmpeg): every note from seeded random choices and
  synthesised instruments, so it is nobody's recording — nothing to license. Never edited by hand.

Tests: model 165, hand-over 51. **None of this round has run on an iPhone.**

### 15.4 Videoza: exporting in the background, an export queue, and the design research built out (Jan 1, 2027 (third round))

Asked for: the ideas in `docs/videoza-design-research.md` committed, and exports that carry on in the background
(iOS 26's continued processing task, with the Background GPU Access capability). Detail: `docs/videoza.md` §6b.

- **Background export.** A continued-processing task is asked for at the start of every export on iOS 26 — with
  the graphics chip where the device offers it (asked at run time), without it otherwise — and the entitlement
  is in `Videoza.entitlements`. Leaving the app: with the chip the export carries on; without it a plain project
  carries on on the processor (`VZRenderMode`), slower; a retouched project, an older iOS, or a refusal holds at a
  frame and resumes (the stretches of §15.2 are the checkpoints). The Live Activity shows percentage and time
  left; notifications say paused, finished, saved to Photos.
- **A queue** (`VZExportCenter`): an export no longer belongs to the editor. Hide the progress screen and keep
  editing or close the project; queue another; Home lists them all and a finished one keeps its ways out there.
- **Design.** The last of the research's twelve changes: glass only over the video (clear, with a dark layer
  beneath — Apple's arrangement) and solid controls on the editor's opaque rows, neighbours in one container;
  the transport row in CapCut's order; text and stickers above the main track and a music strip below; larger
  tool symbols and labels; stepped Resolution / Frames / Quality on the export sheet; Export the one tinted
  control.

What cannot be promised: iOS may pause a background export when the iPhone is short of resources, and a
force-quit ends it. **Not run on an iPhone** — including whether the build signs with the new entitlement.

### 15.5 Videoza: a blur that can be barely there, a better outline and body, and Reverse (Jan 1, 2027, fourth round)

Asked for: more granularity in the background blur ("just barely blurred"), better body recognition, and the
ability to reverse clips. Detail: `docs/videoza.md` §6d.

- **Blur.** A new scale for the slider — a curve with no floor (`VZBackdrop.blurSigma`, `blurCurve` 2) — and five
  named steps, Barely to Most. Clips blurred before keep their old scale, and so their look, until touched.
- **The outline of people.** It is made grey where it is made (Vision's one-channel outline is read by Core Image
  as red only, which the blend and the mask arithmetic may take for a fraction of itself — quite possibly why
  people were blurred with their background); its edge is enlarged smoothly and drawn in for the background
  tools; the background is blurred without the people in it, so no ghost of them is smeared round their edge;
  Settings ▸ Background ▸ Finer outline of people in exports for Vision's most careful outline (slow, off).
- **The body** (`VZBodyFinder`): the same person kept to from frame to frame when there are several; a closer
  second look at a person who is small in the frame; a joint that drops out carried over for a few frames; each
  joint steadied by how far it moved. Photo Browser's own finder is untouched.
- **Reverse**: tool bar ▸ Reverse. A reversed copy of the video is written once into the project (picture only —
  a reversed clip is silent), and the clip plays from it; trim, split, freeze frame and a followed Remove region
  know which way the clip runs; a project that has lost the copy makes it again on opening, and an export waits
  for it rather than write the clip forwards.

Run here: the model test (**184 checks**, with the blur's scale and a reversed clip's arithmetic) and the
hand-over test (51); every Swift file parses. **None of it has been run on an iPhone.**

### 15.6 Videoza: AI Director — video generation and editing through Astria (Jan 1, 2027, fifth round)

Asked for: a native "AI Director" in Videoza on the owner's Astria.ai account — edit a clip or part of one by
instruction, new footage from words or pictures, extension, transitions, B-roll, frame editing; Seedance 2.6 the
default, the edit models and Seedream 5.5 selectable, the model list live; generations that survive leaving the
app; nothing overwritten; spending safeguards. **The whole account is `docs/videoza-ai-director.md`.**

- **Researched first, and nothing invented**: Astria's own CLI and its tests, its live catalog (all seven models
  are there), its documentation and workflows, and Photo Browser's integration. Three things the brief hoped for
  are in none of them and so are not assumed: a model's allowed lengths, a price before running, a way to stop a
  generation.
- **Built**: the core (catalog-driven controls, the request's form, jobs and their store, prompt preparation,
  long stretches in pieces, cost memory, reading refusals) — Foundation only and **tested here** (167 + 38
  checks); files sent by Astria's direct upload through iOS background transfers; one paid request per job with
  an idempotency key and an "unknown" state that is never resent by itself; recovery at launch and on coming
  forward, a background refresh, notifications; the Keychain; the Create screen, the queue and history, Review
  with side-by-side and slider comparison; replace / insert / swap / B-roll / revert as single undo steps, with
  the original's sound linked to the AI clip.
- **Not built** (and said so in the app where it matters): a true overlay track and local masked compositing
  (the engine draws one video at a time), a Live Activity (needs a widget-extension target), a conversational
  assistant.
- **Photo Browser is untouched**; its key is not reused (it is in Photo Browser's own settings — Videoza's is in
  the Keychain and is typed once).

Never run on an iPhone, and nothing was sent to Astria.

**Two read-throughs** (engine; screens) found no compile error and these faults, all fixed:

- *Money.* "Try again" after a failed preparation could send a new-footage request without its reference files
  (now only a job whose files were gathered can be picked up — `staged`, `canRetry` — and the request is checked
  again as it is sent); after a relaunch, a tick or an early event could start a second upload of a file iOS was
  still sending, and the first one finishing would then be taken for the second (nothing starts until
  `reconcile` is done, early events are kept, and an upload is matched by a token); "Generate again" on a failed
  row and "Send again" didn't ask (they do); removing a job while its paid request was out would have lost the
  answer (refused for that moment); two pieces of one long edit could adopt the same prompt when looked for
  (ids already held are excluded).
- *Recovery.* A download that finished while the app was closed was fetched twice; no background refresh was
  asked for when leaving during the upload; background-task windows had no expiry handler; a prompt that never
  settles, and a lost request, were asked about for ever (a day; about forty looks); an upload refused by the
  storage is tried once more with a new address; iOS's "finished" could arrive before the handler was stored.
- *Media.* A re-encoded upright video would have been boxed into a landscape size by the size-named presets
  (now an explicit render size); HEIF, AVIF and GIF had no content type.
- *Timeline.* B-roll laid over an AI clip lost the original's sound; reverting one half of a split AI clip
  brought back the whole original; the video an AI clip depends on wasn't counted as in use; applying a result
  twice copied it twice.
- *Screens.* With "Ask before sending" off, Generate gave almost no sign; a stopped uncertain job was labelled
  as being looked for and could be re-sent; a finished generation said nothing outside the editor (a banner is
  now shown over any screen); the editor kept playing under the sheet, and "Edit a frame" read a moving playhead
  (it is paused, and the frame is chosen and shown on the screen); Review's original pane didn't play; sound
  controls offered choices a placement didn't honour; "Put all on the timeline" broke when a piece had been made
  again; references added for one kind of job were sent unseen with another; the cost memory never matched the
  default size; presets and extensions failed with preparation off; hand-edited words silently stopped following
  the box (now said, with a way back) and were dropped by a follow-up (now kept); new footage sent the project's
  shape while showing "Auto"; review screens were built for every row.

### 15.7 Videoza: a soft preview and sliders under the home bar (Jan 1, 2027)

Reported from the iPhone. **Low-quality preview**: a retouched clip was worked at 960 pixels and enlarged — it
is now worked as large as the preview draws (`VZFX.side`), a little less while playing — and footage was being
played from 720p stand-ins on any drive under 80 MB/s, which is now decided by what the video actually needs
against what the drive gives (`needsProxy`), with 1080p stand-ins and the old ones dropped. **Sliders that
couldn't be moved**: a tool panel's ✕ / ✓ row is now under its controls, not over them, and the editor defers
iOS's bottom-edge gestures. Detail: `docs/videoza.md` §6f. Not run on an iPhone.

### 15.8 Videoza: the cut-off panels, properly; AI Director where it can be seen (Jan 1, 2027)

A second screenshot showed the Adjust panel lying over the timeline and running off the bottom. The cause was
not where the rows were (§15.7) but a **squeezable panel**: `.frame(minHeight: 72)` lets SwiftUI give a view 72
points however much it holds, the picture above took the rest, and the panel's controls were drawn centred on a
slot a third their height. The tool area is now `.fixedSize` (never squeezed), the panel is told how much room
the screen has and scrolls within it, and the picture gives up a little more room while a panel is open. The
crop screen is protected the same way. And **AI Director has a button in the editor's top bar** — it had been
only in the bottom tool rows, and wasn't found. Detail: `docs/videoza.md` §6f. Not run on an iPhone.

### 15.9 Videoza AI Director: the first real run, and the download that failed (Jan 1, 2027)

The owner's first AI edit went all the way through at Astria — key, upload, the one paid request, polling — and
then failed at the download: "isn't a video that can be opened". The code had taken the first entry of the
prompt's `images` as the video; Astria lists everything a prompt made there, which for a video can include a
picture. Now the entries are sorted by what they say they are, what is fetched is judged by its own first bytes
and named for what it is, a picture that arrives for a video job is set aside while the prompt is asked about
again, and a failure says what came back. Try Again on the failed job fetches the video at no cost. Detail:
`docs/videoza-ai-director.md` §11. Tested here (180 checks); the fix itself has not been run on the iPhone.

### 15.10 Create AI Video: photos and videos from Photo Browser as references for a new AI video (Jan 1, 2027)

Asked for: *in Photo Browser, select a combination of photos and videos → Videoza; trim the reference videos
there if needed; a brand new AI video that can be downloaded.*

- **Photo Browser**: **Create AI Video…** — selection bar ▸ More, a photo's or video's long-press, the viewer's ⋯
  (`Library.createAIVideo`, `VideozaBridge.swift`). The same hand-off as Send to Videoza with
  `Handoff.purpose = "ai"` (optional; older builds unaffected). Photo Browser sends nothing to Astria — it names
  or copies the files for Videoza, as before, and only reads them. Not offered in Pure File Transfer mode, nor for
  a WebM.
- **Videoza**: a project whose *media* are the references and whose timeline is empty; AI Director opens by
  itself with them filled in; tap a reference video to **trim** it (the file is never cut — the stretch is cut
  out when the generation is sent); Generate as always (the model, the size and what is sent are shown first,
  one generation, asked before sending). On Review the new video goes on the timeline, or straight out: **Save to
  Photo Browser** (with the references' tags + "AI"), Save to Photos, Share.

Detail and what was checked: `docs/videoza-ai-director.md` §12. **None of its screens has been run.**

### 15.11 Mimic All Metadata, Make HDR, and videos in the Astria.ai Browser (Jan 2, 2027)

> **Make HDR was removed the same day (§15.12)** — everything below about it is history. The picker now offers
> videos only.

Asked for: *(1) in Videoza, a generated video can be edited — upscaled, its frame rate changed — before it is sent
to Photo Browser; once received there, two options: **Mimic all metadata** (pick an existing file; the new file
inherits its dates, locations, tags, all metadata but the file name) and **Make HDR** (the same file's HDR
colours and tone map applied to the new file). (2) In Photo Browser, videos can be downloaded from the Astria.ai
Browser, with the same two options.*

**The two options are one piece of code** — `MediaMimic.swift` (the engine, the two switches as a Form section
`MimicOptions`, the file chooser `MimicFilePicker`, and `Library.applyMimic`) over `MimicMath.swift` (the
arithmetic, Foundation only, **compiled and run on Linux**: `sh docs/mimic-tests/run.sh`, 31 checks). They are
offered in two places: `VideozaReceiveSheet` (a video arriving from Videoza) and the Astria.ai Browser's video
sheet.

**How it is done, and why that way**

- **The video is in its folder first, as it arrived.** What was asked is then done to it there, as an activity:
  a new version is written beside it as a hidden temporary file and swapped in. Whatever fails — the reference
  can't be read, the iPhone can't write the file, Stop is pressed — leaves the video as it arrived, and a notice
  says which part wasn't done. (The other order — make the new version, then file it — loses the video when the
  making fails.)
- **Mimic All Metadata never re-encodes.** It is a pass-through export: the video's own picture and sound data
  are carried across untouched and only what is written *about* it changes. From a reference **video**: every
  item its container holds (`carried(fromVideo:)` — each metadata format the file has), its date and place
  written again under both names a reader looks for. From a reference **photo**: when (in the clock it was taken
  by — `OffsetTimeOriginal`), where (with the height), the camera's make, model and software
  (`carried(fromPhoto:)`). Then the reference's two **file dates**, its **tags** (joined with any the video has)
  and its **caption** (`applyMimic`).
- **What is deliberately not copied**: a Live Photo's pairing (`MimicMath.drops` — copied, the new video would
  claim to be that photo's moving half), and Favorite / To AI (the person's marks on *that* file, not facts
  about it). The video's "AI-made" mark in the app stays.
- **The ending can change.** A video's details live in its container, and an MP4 has nowhere for most of what a
  QuickTime movie carries. So an MP4 mimicking a `.mov` becomes a `.mov` (a re-wrap, not a re-encode); an HDR
  result is always a `.mov`. Its *name* is kept; the path-keyed stores follow (`itemMoved`). If a container still
  refuses some item, the export is tried once more with the date and place alone, and the notice says so.
- **Make HDR** needs the chosen file to be an **HDR video** (HLG or PQ; the switch says so otherwise). The picture
  is encoded again — 10-bit HEVC, BT.2020, the reference's own curve — through Core Image in half-float linear
  light (`HDRMaker`). The **tone** is the reference's, in two measured numbers: `white`, where an HDR curve's
  paper white lands in Core Image's light (measured on the device, as Videoza's `VZHDR` does — not a constant),
  and `peak`, how bright the reference ever gets (twelve of its frames, read small; all but the brightest
  thousandth). The new video is multiplied by `white` everywhere, so its white sits on the reference's, and its
  highlights — only what is above half-way in linear light — are stretched smoothly until its own white reaches
  the reference's peak (`MimicMath.Tone`; never past 6×). Faces and midtones keep the brightness they had. A
  reference that never goes above its white stretches nothing. **It is called HDR only if the file that was
  written says so itself** (its track's transfer function is read back); otherwise the video is left as it was.
- **A video that is HDR already is not made HDR again** (its light would be raised twice): that part is left
  alone, said in a note, and anything else asked for is still done. A reference whose picture can't be measured
  is not guessed at — Make HDR fails and the video stays as it was. A reference that never goes above its own
  white gives HDR's colours at the brightness the video had, and the note says nothing was made brighter.
- **The video is never put at risk while this is done.** The new version replaces it in one step
  (`replaceItemAt`) or not at all — never "remove, then move", because by then it can be the only copy there is
  (Videoza's hand-over has been cleared). If it was moved or deleted meanwhile, nothing is put back in its old
  place. Its own file dates are put back on the new version unless it is taking another file's.
- **What Make HDR is not**: it does not copy Dolby Vision's frame-by-frame data (that belongs to the reference's
  own frames) and it does not widen colours — hue and saturation are as they were; it is the brightness range
  and the HDR container that come from the reference.

**The Astria.ai Browser's videos** (`AstriaBrowserView.swift`, `AIExtend`): Astria lists everything a prompt
made in `images` — a video prompt's video is there, possibly beside a picture. Each entry now has a kind
(`AstriaPrompt.kinds`: what Astria says of it, else its address's ending). An entry that says nothing is asked
for **its first bytes only** (`AIExtend.leadingBytes`: a range request, read off the stream and stopped —
`videoEnding(ofLeading:)` then tells a video from HEIC / AVIF / M4A, which share its container) before anything
is fetched: taken for a picture, a video would have been downloaded whole, three times, to find out. What is
learnt is kept across launches by the video's poster, which has **its own file** (`<key>.video.jpg` — sharing the
picture thumbnail's file made a video found once pass for a picture ever after). A video is a tile with a play mark (its first frame read
from Astria, cached like a thumbnail), opens in a sheet — a player, the folder, the two options — and
**Download** fetches it to a temporary file (`downloadVideo`: streamed to disk; **named for what it is by its
own first bytes**, and refused if those aren't a video's), files it through `DriveWriter` (`placeVideo`, never
over a file), marks it AI-made with its model and prompt, and then writes inside it either the other file's
details (mimicking) or when it was made and "AI-generated · Prompt: …" (a pass-through re-wrap — a saved picture
is marked the same way). Select-mode saves take videos too, as they are. Read-only over the network, as before.

**Videoza: Edit It First…** (`docs/videoza-ai-director.md` §13): on a result's Review, the video goes into the
editor — on the open project's timeline when that is empty, else in a project of its own (`VZLaunch.ai`) — to be
trimmed, retouched, exported larger (up to 4K) or at another frame rate, and sent on from Export's last screen
with Save to Photo Browser.

An independent read before it was committed found no compile error and a dozen faults of behaviour — the three
that mattered are the ones described above (the poster's file, Make HDR on a video that is HDR already, the
swap that could lose the only copy); all are fixed except two left as they are: nothing marks a video "busy"
during a long HDR encode (moved meanwhile, the new version is simply not placed), and whether an MP4 keeps a
reference's camera details through a pass-through can only be seen on the iPhone.

**Not run**: none of the screens, the exports, or Make HDR's picture. The two things most likely to need a look
on the iPhone: whether `AVAssetExportPresetHEVCHighestQuality` writes HLG for a standard-range source given HDR
colour properties (if not, Make HDR reports "wrote the video in standard range" and changes nothing), and how
the stretched highlights look on a real clip (the curve's knee and the 6× ceiling are `MimicMath.knee` /
`mostGain`).

### 15.12 Make HDR taken out; the Mimic picker shows videos only, by date, with lengths; AI Director on Videoza's first screen (Jan 2, 2027)

The owner ran §15.11 on the iPhone and asked for three changes.

- **Make HDR is removed** from Photo Browser — "it doesn't work well". The switch, `HDRMaker` (the measured
  white, the frame sampling, the Core Image curve), the HDR path of `MediaMimic.make`, and the tone curve in
  `MimicMath` with its tests are all gone; what §15.11 says of Make HDR describes code that no longer exists.
  **Mimic All Metadata is unchanged** and is now the only option (`MimicOptions`: one switch and the video it
  copies from). It was never more than a pass-through, and now nothing in `MediaMimic.swift` re-encodes a
  picture. Don't bring Make HDR back unasked.
- **The Mimic picker** (`MimicFilePicker`) **shows only videos** — a photo is no longer offered (the engine can
  still read one; nothing reaches it) — **newest first**, by the date each was taken where the app already knows
  it (`MetadataLoader.cachedCaptureDates`: no file is opened to find out), else its file's date, settled once
  when the folder is listed so the order doesn't move under the finger. Each tile (`MimicVideoTile`) has **the
  video's length** on it (`MetadataLoader.mediaSpec`, the store the grid's own tiles use) and the date it is
  ordered by under it — two takes of one scene are told apart by those.
- **Videoza's first screen has an AI Director card** under New Project (`VZHome.aiDirector`): the card opens a
  new project with AI Director on its Create screen (`VZLaunch.aiNew` → `VZEditorHost.startAI`); once anything
  has been generated a **Queue** button beside it ("2 ready", with a green dot; "1 working") opens the queue with
  no project behind it — the same screen Settings ▸ Generations shows, from which a result is reviewed, saved, or
  opened with Edit It First. A project made that way and left empty is removed on closing **unless AI Director
  is making, or has made, something for it** (`closed`: `hasGenerations` — before, a project would have been
  deleted under a generation that was still running); opened again with an empty timeline it goes back to the
  queue while its video is being made or is waiting.

`sh docs/mimic-tests/run.sh`: 16 checks (the fifteen tone-curve checks went with the curve). Not run on the
iPhone: the picker's new tiles and order, and the card.

