# Videoza — AI Director (Jan 1, 2027)

AI video generation and editing inside Videoza, through the owner's own Astria.ai account: select a clip (or a
stretch of one, or nothing), say what is wanted, and a video model makes it; the result is looked at beside the
original and put on the timeline without the original ever being changed.

**Nothing here has been run on an iPhone, and nothing has been sent to Astria** (no key was available, and no
credit was to be spent). What *was* run is said in §9. Read §10 before trying it for the first time.

Code: `Videoza/Videoza/AI/` (ten files). Tests: `sh Videoza/tests/ai/run.sh` (the core, against made-up Astria
answers) and the AI part of `sh Videoza/tests/model/run.sh` (the timeline arithmetic).

---

## 1. Where every fact about Astria comes from

Read on Jan 1, 2027; nothing is assumed from Photo Browser's *image* integration beyond what the sources below
confirm for video.

| Source | What it settled |
|---|---|
| Astria's own command-line tool (`github.com/astriaai/cli`, one file, with its tests) | the request as it is really sent: field names, direct upload, `Idempotency-Key`, polling, how "done" is told, the Variate workflow |
| The live catalog, `GET https://api.astria.ai/cli/models` (no key needed; 84 video variants in 35 families) | which models exist and what each takes — every control on the screen comes from it |
| The written documentation (`docs.astria.ai`: overview, video, prompt create / retrieve) | error codes, the two-modes rule, `prompt_expansion`, 30-day retention |
| Astria's workflows (`github.com/astriaai/skills`) | that video results come back in `images[]`; idempotency semantics |
| Photo Browser's integration (`PhotoBrowser/AIExtend.swift`, `mac/astria.py`) | the headers Astria's front door wants, the error classifier, "look for it before sending again" |

**Confirmed and used**

- `Authorization: Bearer <key>`, `Accept: application/json`, a `User-Agent` that says what the client is.
- **Files go ahead of the request** (Astria's own way — its tool never puts a file in the request, and the API
  gives up on a request after 30 s): `POST /api/direct_uploads` with
  `{"blob": {filename, byte_size, checksum (base64 MD5), content_type}}` → `signed_id` + `direct_upload {url,
  headers}` → `PUT` the raw bytes to that address with exactly those headers and no key → the file is named in a
  request by its `signed_id`. So **no footage is ever at a public address**, and the upload is a plain file `PUT`
  — exactly what iOS's background transfers do best. Astria's tool allows 100 MB a file.
- **The request that costs money**: `POST /tunes/{default_tune_id}/prompts` (the tune is the catalog's default
  *image* model — video models have no tune of their own; with no catalog it is `POST /prompts`, as Astria's tool
  does), a form of plain strings: `prompt[video_model]` (the **family**, e.g. `seedance26`),
  `prompt[video_resolution]`, `prompt[video_prompt]`, `prompt[video_duration]`, `prompt[aspect_ratio]`,
  `prompt[num_images]=1`, `prompt[seed]`, `prompt[video_audio]` + `prompt[generate_audio]`,
  `prompt[prompt_expansion]`, `prompt[video_first_frame]`, `prompt[video_last_frame]`,
  `prompt[image_references][]`, `prompt[video_references][]`, `prompt[audio_references][]`.
- `@Video1`, `@Video2`… and `@Audio1`… name the videos and sounds sent, by their order.
- **Done / failed**: a prompt (`GET /prompts/{id}.json`) is done when `images` is not empty — videos come back
  there too — and failed when it carries `user_error`. Cost is `cost_mc` (thousandths of a cent).
  **`images` is everything the prompt made, not "the video"** (learned from the first real run, §11): for a video
  it can hold a picture as well — and the first entry is not promised to be the video.
- Balance: `GET /users` → `usd_balance_mc`.
- `Idempotency-Key` on every write: a repeat with the same key is answered with the request already accepted.
- Astria's own writer of edit prompts: `POST /variate/prompt` (`brief`, `tune_ids`) → `video_prompt`.
- The seven models asked for are all in the live catalog, as the owner named them:

| Family | Sizes | Takes | Limits |
|---|---|---|---|
| `seedance26` Seedance 2.6 | 720p · 1080p · 4k | words; up to 10 videos and 10 sounds as references; first / last frame; pictures | reference videos ≤ 30 s in all; frames **or** references, not both |
| `seedance25_edit` Seedance 2.5 Edit | 480p · 720p · 1080p | one clip to change | clip 4–30 s |
| `seedance25_draft` Seedance 2.5 Draft | (none — takes no size) | as Seedance 2.6 | as Seedance 2.6 |
| `kling40_edit` Kling 4.0 Edit | 720p · 1080p · 4k | one clip to change | clip 3–30 s |
| `wan30_edit`, `wan30_prime_edit` | 480p · 720p · 1080p | one clip to change | clip ≤ 15 s |
| `seedream5.5` Seedream 5.5 (image, tune 6000082) | 1K · 1.5K · 2K · 3K | a frame to change | — |

**Not confirmed by any source — so not assumed** (each is said on the screen where it matters)

- **A model's allowed output lengths.** The catalog has no such field; the documentation covers older models
  only. The "4–30 s for Seedance 2.6" in the request could not be confirmed. The Length control therefore offers
  "Model's own" and a free number, and says that a length a model doesn't take is refused before anything is made.
- **A price before a generation is run.** There is none for these models and no way to ask. The only honest
  estimate is what *this account's own* earlier generations cost (`VZAICosts`), shown as that; otherwise the
  screen says the cost appears when Astria accepts the generation.
- **Stopping a generation.** There is no cancel. Archiving "does not refund"; what deleting a running prompt does
  is not stated. So Stop, after submission, says plainly that Astria will finish and charge.
- **Progress.** No percentage, no status word. States are shown, never a made-up bar.
- An `@Image1` name for pictures (doesn't exist in any source — not used); how long a `signed_id` stays good;
  how long the server remembers an idempotency key; what the REST API answers when the balance is too low (the
  classifier recognises 402 and the words "insufficient", "balance", "credit"); the exact shape of a 422.

---

## 2. The shape of it

```
VZAIDirectorSheet ──▶ VZAIFormModel ──▶ VZAIDraft ──▶ VZAIDirector.start
                                                          │
   preparing   VZAIStaging: files gathered into the job's own folder (VZAIMedia cuts the stretch)
   uploading   VZAIClient.ticket → VZAITransfers.upload (iOS background PUT), per file
               then ONE VZAIClient.create            ← the request that costs money
   submitted / queued / generating   VZAIClient.prompt, at growing intervals
   downloading VZAITransfers.download (iOS background)
   ready ──▶ VZAIReviewView ──▶ VEEditorSession.aiApply ──▶ VZAITimeline (one undo step) ──▶ applied
```

| File | What it is | Runs where |
|---|---|---|
| `VZAICore.swift` | catalog, request → form, job, store, prompt preparation, long-stretch plan, cost memory, reading answers and refusals | Foundation only — **compiled and tested on Linux** |
| `VZAIClient.swift` | every call to Astria, behind a `VZAITransport` the tests replace; the gate that spaces calls | Foundation only — **tested** |
| `VZAITimeline.swift` | a result on the timeline: replace a stretch, insert, swap, B-roll, revert; the linked original sound | Foundation only — **tested with the model** |
| `VZAIDirector.swift` | the job manager: one for the app, alive from launch | iOS |
| `VZAITransfers.swift` | the background `URLSession`; MD5; the ordinary session | iOS |
| `VZAIMedia.swift` | cutting a stretch out of the original, frames, shot changes | iOS (AVFoundation) |
| `VZAIKeychain.swift` | the key | iOS |
| `VZAIApply.swift` | the editor's side: copy a result into the project, apply, revert, a drawn timeline frame | iOS |
| `VZAIDirectorView.swift` | the Create screen | iOS |
| `VZAIQueueView.swift` | queue, history, review, At Astria, Settings | iOS |

Outside `AI/`: `VECompositionBuilder` plays a clip's linked original sound; `VEEditorView` has the two tool
buttons, the sheet and "Original"; `VideozaApp` has an app delegate; `VZHome`'s Settings has the section;
`Config/Info.plist` has the refresh identifier and the `fetch` mode. **Photo Browser is not touched**, and the two
apps share nothing at run time for this.

---

## 3. The key

In this iPhone's Keychain only (`VZAIKeychain`: generic password, service `<bundle id>.astria`, accessible after
first unlock, this device only). Never in code, a settings file, a project, a log or a backup that leaves the
phone. Typed once in **Settings ▸ AI Director**. Photo Browser's key can't be read from Videoza (it is in Photo
Browser's own settings, and the two apps share only a folder — no place for a secret), so it is entered again.
The key is sent to `api.astria.ai` only; a file's upload address and a result's address carry their own
permission and are used once and kept nowhere. Nothing in `AI/` logs anything.

---

## 4. Leaving the app — what carries on, honestly

The owner's requirement: start a generation, leave, lock the phone, come back to a result.

- **The generating is Astria's.** Nothing on the phone has to run.
- **The upload and the download are iOS's own background transfers** (`VZAITransfers`, a background
  `URLSession`): they carry on with Videoza suspended, the phone locked or the app closed, and iOS wakes the app
  when one finishes (`VZAppDelegate.application(_:handleEventsForBackgroundURLSession:)`).
- **Asking Astria "is it done?" is the one thing a suspended app cannot keep doing**, and Astria has no way to
  tell a phone (its callback wants a public server — which would mean a backend, and the brief was none). So the
  job is asked about: while Videoza is in front (every 5 s, growing to a minute); whenever iOS grants a
  **background refresh** (`BGAppRefreshTask`, `VZAIDirector.backgroundRefresh` — iOS decides when, and on a
  phone where the app is rarely opened it may not); and **always the moment the app comes back**
  (`cameForward`). In the worst case the result is fetched when you open the app — the generation itself was
  never waiting on the phone.
- **Every step is on disk before the next begins** (`VZAIStore`, `Application Support/AIDirector/jobs.json`,
  atomic, with a copy of the write before). A job closed at any point is picked up (`reconcile`): a prepared
  file is uploaded again, a finished upload is sent, an outstanding prompt is asked about, a download whose
  address has gone stale is asked for afresh.
- A notification says when a result is ready (if the app isn't in front; off in Settings).

**Not built: a Live Activity / Dynamic Island.** It needs a widget-extension target, which cannot be added and
checked without Xcode, and without a push server it could not *change* while the app is suspended — it would
show "Generating…" until the app next ran, which is what the notification already tells, truthfully.
`BGContinuedProcessingTask` (used by Videoza's exports) is not used here either: it is for work the phone does,
and the only local work — cutting the stretch out — takes seconds and is covered by an ordinary background-task
window.

---

## 5. Money

- **One generation per press.** Never several versions.
- **One paid request per job, ever, unless the person says otherwise.** The job's `Idempotency-Key` is made when
  the job is; `sendStarted` is written to disk *before* the request leaves; the prompt id is written the instant
  the answer arrives. `VZAIClient.create` returns one of four things:

| Outcome | Means | What happens |
|---|---|---|
| accepted | Astria has it | id and cost saved; followed |
| refused | Astria (or its door) said no — 422, 401, balance, 429 | nothing was started; said in words, with what to do. A 429 is waited out and sent then (same key) |
| not sent | it never left the phone | sent when there is a connection (same key) |
| unknown | it left, and no trustworthy answer came (timeout, connection lost, 500, a gateway's 502–504) | **never sent again by itself.** Astria is looked through for it (by its words and its seed); the row offers *Look again* and *Send again* — the second with the same key, which Astria answers with the request it already has |

- A job found after a relaunch with `sendStarted` set and no id is treated as *unknown*, not resent.
- **Nothing is started, and no transfer's news acted on, until the launch's look at what iOS still has in hand
  is finished** (`reconcile`, `ready`): early news is kept in order. An upload's finish counts only for the
  upload the file is *now* waiting on (a token from its id, in the task's description) — so a file that was
  started again can't be taken for arrived when its first attempt lands.
- **Try again** is offered only for a job whose files were gathered (`staged`) and that never reached Astria: it
  is the same job with the same key. A job that failed while its files were being gathered has nothing to send
  and is started afresh from Create. **Generate again** and **Send again** are new or possibly-new charges and
  ask first, everywhere.
- A second tap on Generate within a few seconds is not a second job.
- Asking before sending is on by default (Settings, Advanced), and is **always** asked when one press would be
  several generations (a long stretch in pieces), with the count.
- The balance is shown on the Create screen and in Settings; the actual cost on the job as soon as it is accepted.
- `VZAIGate` spaces every call and holds them all when Astria answers 429.

---

## 6. Quality, and what is sent

- **The original is what is cut from — never a proxy.** `VZAIMedia.extract` reads the project's source file.
- A whole video in standard range is sent **as it is** (no decode, no encode). A *stretch* is cut on the exact
  frames and encoded once at the system's highest quality, the right way up, at a size said outright (the
  video's own, or Advanced ▸ *Largest size sent*) — not with one of the size-named presets, which fit an upright
  phone video into a landscape box. Advanced offers "Untouched data" instead, which is not re-encoded but can
  begin up to a key frame early. Astria takes 100 MB a file: a stretch over that is stopped before anything is
  sent, with what to change.
- **HDR is sent as standard range**, and the screen says so: the models are standard range and return standard
  range. On an HDR timeline the result is shown at ordinary brightness (`VZHDR`), and Apply says so.
- **The sound stays on the phone** unless "Send the clip's sound too" is turned on. "Keep original sound" (the
  default) makes the AI clip *carry a link* to the original's sound (`VZAISound`, played by the builder on a
  track of its own): it moves, trims, splits and changes speed with the clip, so it cannot drift.
- A result of another length than its stretch is, by default, retimed to fit it (nothing after it moves, and the
  sound stays in step); Review shows both lengths and lets that be turned off.
- Text, captions and stickers put on in Videoza are drawn over whatever is under them, so they survive an edit
  untouched. **Captions or logos burnt into the footage itself are part of the picture sent** — see §8.
- A transition and an extension are made from frames of the **timeline as drawn** (looks, crop and all —
  `aiTimelineFrame`), not from the camera file, so what is generated joins what the viewer sees. The frame each
  shares with its neighbour is left out so it isn't seen twice.

---

## 7. Nothing is overwritten

A result is another file (`media/AI ….mp4` in the project); the clip that shows it remembers, whole, the clip it
took the place of (`aiOriginal`). **Original** in the clip's tools puts that back at any time; every apply is
one undo step. A job's own files (what was sent, what came back) stay in AI Director until it is discarded, so a
result can be applied again, and a follow-up ("make the snowfall lighter") is generated **from the original
stretch again** with every instruction said in order — never from a generated copy.

A generation that finishes while the project is being edited is never applied by itself. When it is applied it
is checked against the project *as it is then*: if the clip has gone, been replaced or been trimmed past the
stretch, Replace is refused in words and Insert is offered; if it was only trimmed or split, the part still
showing is replaced by the matching part of the result.

---

## 8. What was asked for and is not built, or is built differently

| Asked | What there is | Why |
|---|---|---|
| Insert **as an overlay** / B-roll *above* the timeline | B-roll **covers the picture** from the playhead for its own length while the original's sound carries on | Videoza's engine draws one video per moment: it has no second picture track (picture-in-picture is in the "not built" list of `docs/videoza.md`). A cutaway over continuing sound is what B-roll is; a true overlay needs that engine work first |
| Local masks / tracking to confine an edit; keeping burnt-in captions and logos | not built — the object workflows are ways of *saying* an edit | the same missing piece: laying the AI picture over the original only inside a mask needs two pictures composited per frame. The edit models take words, not masks. Said on the screen; nothing is presented as masked |
| Live Activity / Dynamic Island | not built | §4 |
| Save to the project library | a result stays in AI Director's history, from where it can be inserted at any time | Videoza has no library of unused media to save into |
| Follow-ups that refer to earlier generations | built, as instructions said in order about the original | deliberate — §7 |
| Segments chosen by "subject and motion continuity" | pieces end at shot changes found on the phone, else evenly | shot changes are what can be measured reliably; overlapping reference footage between pieces was not tried |
| A future conversational assistant | not built; the seams are there (`VZAIRequest` / `VZAITimeline` are plain values and pure functions a planner could drive) | out of scope for this pass |
| Upscaling a result at Astria (`enhance_video`) | not built | a second paid prompt; easy to add once the first path is proven |

---

## 9. What was run

On Linux, Swift 6.2, the app's own compiler flags, **no network**:

- `sh Videoza/tests/ai/run.sh` — **167 checks**. The catalog read from a copy of Astria's real list (the six
  families' sizes, limits and flags; the built-in list agrees with the live one field by field); a request's form,
  field by field, for an edit, new footage and a frame; every pre-send refusal; the prepared words; the
  long-stretch plan (pieces always join up and stay within limits; cuts are found, a pan isn't one); reading
  prompts, upload tickets, the balance and eleven kinds of refusal; **every outcome of the paid request** against
  written answers — accepted, 422, offline, timeout, connection lost, 504, 500, 429, a success that names no
  prompt, no key — and that the key is never in an address; finding a lost request by words and seed; the gate;
  the store across a "relaunch", with a damaged entry, and with its file deleted; cost memory.
- `sh Videoza/tests/model/run.sh` — **227 checks**, 43 of them AI Director's: replacing a stretch (pieces, fades,
  transition, looks, linked sound), other lengths fitted and not, all four sound modes, a whole clip, a clip at
  speed, a clip trimmed since, four refusals, insert, B-roll, swap, revert, a long edit's three pieces, and a
  project with AI clips saved and read back.
- Every Swift file parses. Two independent read-throughs of the iPhone-only code were made (one of the engine,
  one of the screens). Neither found a compile error; between them they found some thirty faults of behaviour,
  all fixed — listed in `docs/feature-notes.md` §15.6. The three that mattered most were about money: a "Try
  again" that could have sent a request without its reference files; a race after a relaunch that could have
  named a file whose upload hadn't finished; and two one-tap paid actions that didn't ask.

**Not run, because it can't be here:** anything with AVFoundation, URLSession background transfers, the Keychain,
SwiftUI, or Astria itself.

---

## 10. First time on the iPhone — in this order

1. **Does it build?** New in the project: an app delegate (`VZAppDelegate`), the `fetch` background mode and a
   second permitted task identifier in `Config/Info.plist`. Nothing needs adding in Xcode.
2. **Settings ▸ AI Director**: paste the key, *Check the Connection* → a balance. This is a free call and proves
   the key, the headers and the front door.
3. **The model list** should say "N from Astria" after a moment (free; no key involved).
4. **The cheapest real test**: a 4–5 s stretch, *Edit clip*, **Seedance 2.5 Draft** (Astria's own "for quick
   iteration" model; it takes no size), "make it snow". Watch the row: Preparing → Uploading (a real bar) →
   Sent to Astria → Generating → Downloading → Ready. The cost appears at "Sent".
   - If it stops at **Uploading** with "Astria's storage refused the file": the direct-upload step — the
     likeliest place for a first-run surprise (the headers it wants, or the `.mp4` cut).
   - If it is **refused** with Astria's words about a field: that is the form — the message says which field.
   - If the row says it was sent and **no answer came back**: that is the "unknown" path doing its job — *Look
     again* first.
5. **Leave the app** during Generating; come back later. It should be Ready (or become so within seconds).
6. **Review**: side by side and the slider; then *Replace the original stretch*. Play the timeline: the new
   picture with the original sound, in step. *Original* in the clip's tools puts it back. Undo works.
7. Then the rest: a real edit model at 720p; a stretch longer than the model takes (it should ask about pieces
   first); new footage; a transition; a frame through Seedream 5.5.

The numbers most likely to need a second look once real answers are seen: whether `prompt[num_images]=1` and a
tune in the address suit a video with no first-frame image; what a model's refused length looks like; how fast
iOS grants background refreshes.

---

## 11. The first real run (Jan 1, 2027) — and what it taught

The owner ran an edit on the iPhone. **The whole path to Astria worked first time** — the key, the cut, the
direct upload, the one paid request, the polling: Astria made the video. The download then failed with "What came
back from Astria isn't a video that can be opened."

**Why.** The code took `images[0]` as the result and named the file by the address's ending (or `.mp4`). What
Astria lists in `images` is *everything the prompt made*; for a video prompt that can include a picture (the
frame the video starts from), and nothing promises the video comes first. The file fetched wasn't a video; five
tries fetched the same entry five times.

**What is done now** (`VZAIReply.candidates` / `key` / `sniff`, `VZAIDirector.take` / `finish`; 13 new checks):

- Entries are sorted by what they are *said* to be — a stated `content_type`, else the address's ending: for a
  video job, videos first, then entries that say nothing; an entry that says it is a picture is never the video.
- What is fetched is then judged **by its own first bytes** (`sniff`: MP4 / QuickTime / WebM / JPEG / PNG / WebP /
  GIF / a page of text), not by its name — and the file is named for what it is, since the system opens a file by
  its ending.
- A picture that arrives for a video job is not a failure: it is set aside (remembered by a hash of its address
  without the signed part — never the address) and the prompt is asked about again, for another entry or for the
  video when Astria lists it ("Astria has the first picture; the video isn't listed yet").
- A page or a message where a file should be is tried again a few times, then said as that; a WebM (which an
  iPhone can't open) is said as that. Every failure now says **what** came back and how large it was, so the next
  surprise names itself.
- **Try again** on a job that failed this way looks at the prompt afresh — with the new code it takes the video.
  It costs nothing: the generation already exists at Astria.

Not confirmed even now: what exactly `images` held in that run (the new messages will say, if it happens again).

---

## 12. Create AI Video — from Photo Browser (Jan 1, 2027)

The owner asked for a way in from Photo Browser: *select a combination of photos and videos, send them to
Videoza, trim the reference videos there if needed, and make a brand new AI video that can be downloaded.* (The
original brief said not to touch Photo Browser; this request lifted that for this one thing. The two apps still
share no code beyond `VideozaLink.swift`, and Photo Browser sends nothing to Astria and knows nothing of it.)

**Photo Browser** (`VideozaBridge.swift`): **Create AI Video…** in the selection bar ▸ More (photos and videos
together, in selection order), a photo's or video's long-press, and the viewer's ⋯ menu — `Library.createAIVideo`.
It is *Send to Videoza* with one more field: `VideozaLink.Handoff.purpose = "ai"` (optional, last — an older
build of either app reads and writes hand-offs as before; an older Videoza would open these as clips on a
timeline). Several items are listed first in the same order sheet (its words changed: the order is the order
they are numbered in, @Video1, @Video2…). Named where Videoza shares the drive folder, copied into the apps'
shared folder otherwise, exactly as before. **Sending is reading.**

**Videoza** (`VZHost.receiveReferences`):

- A project is made ("AI Video …") and the items become its **media — not clips**: the timeline is left empty
  (`VEEditorSession.aiImportReferences`: the ordinary import, then `document.updateMedia`, which is not an undo
  step — an undo must not take away what the project was made from). Which media are the references, in order,
  is a note beside the edit (`VZNotes.aiReferences`, in `extra.vz`), with each one's tags and place as for any
  hand-off.
- The editor opens **with AI Director up, on its Create screen** (`VEEditorView(opensAI: .new)` — set outright,
  not through `openAI()`, which goes to the queue whenever *any* result is waiting: from the second use on the
  references would never have been seen). Opened again later with its timeline still empty: the queue if its own
  result is waiting, the Create screen if nothing has been made from it yet, otherwise just the editor.
- `VZAIFormModel` sees the note — however the sheet was opened, whenever it isn't on a clip — and fills
  **References** itself (`readReferences`): a photo as an upright JPEG of our own; a video **read where it is**
  (`VZAIPicks.reference(video:)` — not copied). **Generate waits** until they are in (`problems`). They are kept
  as the Create screen last had them while the app runs (`VZAIKept`): closing the sheet doesn't undo a trim or
  bring back one that was taken out. New footage starts in the shape of the first thing sent, not of an empty
  project's canvas. One photo and nothing else
  starts as *Animate pictures* with it as the first frame; anything else as *New footage* with pictures and
  videos as references. Switching between the two keeps a lone picture in play.
- **The model**: if the one last used for new footage can't take what was sent (a draft model takes no video),
  the first featured model that can is chosen — and the model's own card says so, in orange, before anything is
  asked of it (`takeReferences`). A model the person then picks by hand is left alone, and the ordinary checks say why it
  can't be used. Nothing is sent until Generate, and the confirmation names the model.
- **Trimming** (`VZAITrimSheet`): tap a reference video → it plays its chosen stretch round and round over a
  two-handle bar; **Whole video**, and **Shorten to N s** when it is over what the model takes (the model's limit
  for one video, and what the other videos leave of its limit for them all — `trimLimit`). The line under the
  strip adds the lengths up against the model's total. The file is never cut: `VZAIPicked.start` / `seconds` /
  `full`, and every reference video is now staged as a **stretch** (`VZAIDraft.Stage.stretch`) — cut out into
  the job's own folder, brought to standard range and to "Largest size sent" on the way, passed through untouched
  when it is the whole of a standard-range file. (Before, a reference video was copied as it was — an HDR or
  very large one went as it was, or was refused for its size.) A reference is always cut **on its frames**
  (`d.cut = .exact`, whatever "Footage sent" says for edits — the trimmer promises only the stretch shown goes),
  and "Largest size sent" is now shown under Advanced for new footage with videos. Videos picked from Photos in
  AI Director are trimmed the same way.
- **The new video**: on Review, **Insert at the playhead** puts it on the (empty) timeline for the editor and
  its export, and **Keep it** has **Save to Photo Browser** (`VZSaver.handOver`: the file as it is — no export,
  nothing re-encoded — copied into the shared folder as a `VideozaLink.Result`; its tags are the references'
  tags joined, plus "AI"; the folder they came from is offered first), beside Save to Photos and Share.
- **What a result carries is written on its job when the job is made** (`VZAIJob.carryTags` / `carryOrigins` /
  `carryFolder`, from `VZNotes.aiTags` — the clip's own video for a job on a clip, else the project's
  references): a generation takes minutes, and the result may be kept from Home's queue with no project open.
  Put on the timeline instead, the media it becomes is noted with the same tags (+ "AI") in `aiApply`, so an
  ordinary export carries them too. A result handed to Photo Browser is marked (`handed`) and no longer counts
  as "waiting for review".

An independent read of the change before it was committed found no compile error and eleven faults of behaviour
— the first of them that AI Director would have opened on its queue, without the references, from the second
use on; all but two small ones (a project left behind by an import cancelled at the wrong instant, which the
ordinary hand-off has too; trims not kept once the app is closed) are fixed above.

**Checked here**: the hand-off format (`purpose` kept through a write and a read; an older hand-off without it
still read; a photo copied like a video and left as it was) — `Videoza/tests/handoff`, 57 checks; the notes
(`aiReferences`, `aiTags`, `aiOrigins`, saved and opened) — `Videoza/tests/model`, 236 checks. **Not run**: every
screen of it — the menu entries, the project made from references, AI Director opening by itself, the trimmer,
Save to Photo Browser. Whether Astria's models take *pictures and videos together* as references in one request
is what the catalog says of each family (`supportsImageReferences`, `maxReferenceVideos`) — not tried.

---

## 13. Edit It First — a generated video into the editor before it goes anywhere (Jan 2, 2027)

The owner wanted to change a generated video — trim it, upscale it, give it another frame rate — *before* it is
sent to Photo Browser. The editor and its Export already do all of that (Export's Resolution goes to 4K and says
when it is an enlargement; its Frame rate is there too); what was missing was a plain way from a result to them.

- Review ▸ **Keep it** ▸ **Edit It First…** (`VZAIReviewView.editFirst`).
  - The open project has nothing on its timeline (it was made by Create AI Video for this video): the result is
    put on it (`aiApply(.insertAtPlayhead)`) and the sheet closes.
  - Otherwise — a project with other clips, or no project open (Settings ▸ Generations) — it opens **in a project
    of its own**: `VZWorkspace.pendingAIEdit` is set to the job, `VZAIReviewHooks.leave` closes the sheet and the
    editor under it (`VEEditorView.close`), and Home, once nothing is open, launches `VZLaunch.ai(job)`
    (`VZEditorHost.editResult`: a bare project, the result as its one clip through the same `aiApply`).
- Either way the project's copy is noted with what the result was made from (`carryTags` + "AI"), so **Export ▸
  Save to Photo Browser** carries those tags — and the result itself stays in the queue as it was.
- In Photo Browser the arriving video can then be **made like another file** — Mimic All Metadata, Make HDR
  (`docs/feature-notes.md` §15.11).

Not run.

---

## 14. AI Director on the first screen (Jan 2, 2027)

Asked for: *an AI Director button on the main page of the app.* Until now AI Director could only be reached
from inside a project (or, for its queue, through Settings).

- `VZHome.aiDirector`, a card under New Project. Tapping it launches `VZLaunch.aiNew`: a bare project ("AI Video
  <date>") with the editor opening on AI Director's Create screen (`VZEditorHost.startAI`, `opensAI = .new`) —
  AI Director works on a project, so one is made for the video rather than the form being rebuilt without one.
- Beside it, once there is any generation, **Queue** — how many are ready (a green dot) or working — opens
  `VZAIQueueView(session: nil)` in a sheet. **Edit It First** there closes the sheet and opens the result in a
  project of its own (`hooks.leave`, `pendingAIEdit`; `openPendingAI` closes this sheet as it closes Settings).
- A project made from the card and closed with nothing in it is removed like any empty new project — **unless a
  generation belongs to it** (`closed`: `hasGenerations`). Opened again with nothing on its timeline, it opens
  on the queue while its video is being made or is waiting to be looked at.

Not run.

